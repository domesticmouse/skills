"""Tier 1 unit tests for setup-hardware-skills and cross-suite skill hygiene.

Pure Python 3.9+ stdlib-only (<2 s, zero external binaries).
Covers:
- probe_env.py synthetic single-board, multi-board, and missing-tool probing
- Idempotent merge helpers for AGENTS.md, docs/agents/hardware.md, .agents/hooks.json
- Cross-suite hygiene gate across all 11 hardware pack SKILL.md files
- Repo wiring for AGENTS.md and docs/agents/hardware.md
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "packs" / "hardware" / "skills"
SETUP_SCRIPTS = SKILLS_ROOT / "setup-hardware-skills" / "scripts"
AGENTS_LIB = SETUP_SCRIPTS

ALL_ELEVEN_SKILLS = (
    "analog-stage-verify",
    "describe-schematic-pdf",
    "eurorack-brutalist-panel",
    "eurorack-module",
    "extract-pdf-schematic",
    "jlcpcb-release-pack",
    "kicad-pcb-layout",
    "kicad-schematic-author",
    "kicad-silkscreen-markup",
    "kicad-visual-qa",
    "setup-hardware-skills",
)

if str(SETUP_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SETUP_SCRIPTS))


EXPECTED_FRONTMATTER: dict[str, dict[str, object]] = {
    "kicad-schematic-author": {
        "name": "kicad-schematic-author",
        "description": (
            "Author or modify KiCad 10 schematics programmatically via Python scripts. "
            "Use when generating .kicad_sch files, extracting .kicad_sym pin coordinates, "
            "attaching LCSC/MPN/Feeder Class properties, or running schematic lint and "
            "ERC Inner-Loop Checks."
        ),
        "disable-model-invocation": None,
    },
    "kicad-pcb-layout": {
        "name": "kicad-pcb-layout",
        "description": (
            "Lay out, route, or edit KiCad 10 PCBs programmatically via pcbnew. "
            "Use when placing footprints with Schematic Parity and Fab Presets, "
            "enforcing decoupling/keepout/no-via-in-pad DFM rules, adding fiducials, "
            "or running PCB DRC Inner-Loop Checks."
        ),
        "disable-model-invocation": None,
    },
    "analog-stage-verify": {
        "name": "analog-stage-verify",
        "description": (
            "Verify cross-stage analog boundaries and run full-chain ngspice transient "
            "benches with explicit Model Fidelity. Use when adding or modifying analog "
            "stages, rescaling pots or dividers, swapping diodes or op-amps, or signing "
            "off analog headroom and settling behavior."
        ),
        "disable-model-invocation": None,
    },
    "eurorack-module": {
        "name": "eurorack-module",
        "description": (
            "Design 3U Eurorack modules and front panels. Use when placing controls by "
            "Mechanical Anchor, previewing or generating FR4/aluminum front panels, "
            "linting Doepfer power and 3U rail clearances, or configuring pure-analog "
            "2-layer EMC suppressions."
        ),
        "disable-model-invocation": None,
    },
    "kicad-visual-qa": {
        "name": "kicad-visual-qa",
        "description": (
            "Render and visually inspect KiCad schematics and PCBs via zoomed crops "
            "and 2D/3D views. Use after schematic or PCB edits for targeted visual "
            "checks, and at Design Review or Fab Gate for full checklist sign-off."
        ),
        "disable-model-invocation": None,
    },
    "jlcpcb-release-pack": {
        "name": "jlcpcb-release-pack",
        "description": (
            "Export, rotation-check, and package JLCPCB fabrication and assembly "
            "releases through a fail-closed Fab Gate. Use when generating Gerbers, "
            "Excellon drills, economic/standard/bare-pcb BOM/CPL bundles, or verifying "
            "CPL rotation offsets before uploading to JLCPCB."
        ),
        "disable-model-invocation": None,
    },
    "setup-hardware-skills": {
        "name": "setup-hardware-skills",
        "description": (
            "Configure hardware skill routing, Fab Preset, script directory, "
            "and workflow hooks for this repo."
        ),
        "disable-model-invocation": True,
    },
}


def _parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse minimal YAML frontmatter (supports scalar and folded >- strings)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise AssertionError("SKILL.md must start with YAML frontmatter '---'")
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise AssertionError("SKILL.md frontmatter missing closing '---'")

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    data: dict[str, object] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line.strip() or line.strip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not m:
            raise AssertionError(f"Unparseable frontmatter line: {line!r}")
        key, val = m.group(1), m.group(2).strip()
        if val in (">-", ">", "|", "|-"):
            folded: list[str] = []
            i += 1
            while i < len(fm_lines) and (
                fm_lines[i].startswith(" ") or fm_lines[i] == ""
            ):
                folded.append(fm_lines[i].strip())
                i += 1
            data[key] = " ".join(part for part in folded if part)
            continue
        if val == "true":
            data[key] = True
        elif val == "false":
            data[key] = False
        else:
            data[key] = val.strip('"').strip("'")
        i += 1
    return data, body


def _parse_glossary_avoid_terms(glossary_path: Path) -> list[str]:
    """Extract all _Avoid_ synonym phrases dynamically from GLOSSARY.md."""
    text = glossary_path.read_text(encoding="utf-8")
    terms: list[str] = []
    for m in re.finditer(r"^_Avoid_:\s*(.+)$", text, flags=re.MULTILINE):
        raw = m.group(1).strip()
        for part in raw.split(","):
            term = part.strip()
            if term:
                terms.append(term)
    return terms


class TestProbeEnvUnit(unittest.TestCase):
    """Synthetic repo probing without external binaries."""

    def setUp(self) -> None:
        import probe_env  # type: ignore[import-not-found]

        self.probe_env = probe_env

    def test_single_board_repo_and_missing_tools_warn_without_failing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".agents" / "lib").mkdir(parents=True)
            (root / "myboard.kicad_pro").write_text("{}", encoding="utf-8")
            (root / "myboard.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
            (root / "myboard.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
            (root / "scripts").mkdir()
            (root / "GLOSSARY.md").write_text(
                "# KiCad Hardware Design\n", encoding="utf-8"
            )

            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
            ):
                report = self.probe_env.probe_environment(root)

            self.assertEqual(report["design_files"]["layout_type"], "single-board")
            self.assertEqual(report["design_files"]["kicad_pro"], ["myboard.kicad_pro"])
            self.assertEqual(report["design_files"]["kicad_sch"], ["myboard.kicad_sch"])
            self.assertEqual(report["design_files"]["kicad_pcb"], ["myboard.kicad_pcb"])
            self.assertFalse(report["toolchain"]["kicad_cli"]["available"])
            self.assertFalse(report["toolchain"]["kicad_python"]["available"])
            self.assertFalse(report["toolchain"]["ngspice"]["available"])
            self.assertFalse(report["toolchain"]["rasterizer"]["available"])
            # All 4 missing tools emit warnings with remediation hints
            warn_tools = {w["tool"] for w in report["warnings"]}
            self.assertEqual(
                warn_tools, {"kicad-cli", "KICAD_PYTHON", "ngspice", "rasterizer"}
            )
            for w in report["warnings"]:
                self.assertTrue(w.get("remediation"), f"Missing remediation for {w}")
            self.assertIn("scripts", report["config"]["script_dirs"])
            self.assertTrue(report["config"]["glossary_md"]["exists"])

    def test_multi_board_repo_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".agents" / "lib").mkdir(parents=True)
            for name in ("ctrl", "io"):
                bdir = root / "boards" / name
                (bdir / "scripts").mkdir(parents=True)
                (bdir / f"{name}.kicad_pro").write_text("{}", encoding="utf-8")
                (bdir / f"{name}.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
                (bdir / f"{name}.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")

            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
            ):
                report = self.probe_env.probe_environment(root)

            self.assertEqual(report["design_files"]["layout_type"], "multi-board")
            self.assertEqual(len(report["design_files"]["kicad_pro"]), 2)
            self.assertIn("boards/ctrl/scripts", report["config"]["script_dirs"])
            self.assertIn("boards/io/scripts", report["config"]["script_dirs"])

    def test_parses_existing_hardware_md_and_hooks_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".agents" / "lib").mkdir(parents=True)
            (root / "docs" / "agents").mkdir(parents=True)
            rendered = self.probe_env.render_hardware_md(
                "eurorack",
                "jlcpcb-4layer-std",
                "boards/main/scripts/",
                existing_text="## Project notes\n\nCustom user note.\n",
            )
            (root / "docs" / "agents" / "hardware.md").write_text(
                rendered, encoding="utf-8"
            )
            hooks = self.probe_env.merge_hooks_json(
                {"custom-user-hook": {"PreToolUse": []}}, enable=True
            )
            (root / ".agents" / "hooks.json").write_text(
                json.dumps(hooks, indent=2), encoding="utf-8"
            )

            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
            ):
                report = self.probe_env.probe_environment(root)

            hw_cfg = report["config"]["hardware_md"]
            self.assertTrue(hw_cfg["exists"])
            self.assertEqual(hw_cfg["profile"], "eurorack")
            self.assertEqual(hw_cfg["fab_preset"], "jlcpcb-4layer-std")
            self.assertEqual(hw_cfg["scripts_dir"], "boards/main/scripts/")
            self.assertTrue(hw_cfg["has_project_notes"])

            hooks_cfg = report["config"]["hooks_json"]
            self.assertTrue(hooks_cfg["both_enabled"])
            self.assertEqual(hooks_cfg["unrelated_hook_keys"], ["custom-user-hook"])

    def test_probes_gitignore_missing_partial_and_complete(self) -> None:
        expected_patterns = [
            "*.lck",
            "*.kicad_prl",
            "*-backups/",
            "fp-info-cache",
            ".history/",
            "fab/",
            "analysis/**/*.cir",
            "analysis/**/*.log",
            "__pycache__/",
            "*.py[cod]",
            "datasheets/*.pdf",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".agents" / "lib").mkdir(parents=True)

            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
            ):
                # 1. Absent .gitignore
                report_missing = self.probe_env.probe_environment(root)
                gi = report_missing["config"]["gitignore"]
                self.assertFalse(gi["exists"])
                self.assertEqual(gi["path"], ".gitignore")
                self.assertEqual(gi["missing_patterns"], expected_patterns)
                self.assertTrue(
                    report_missing["config"]["suggested_defaults"]["seed_gitignore"]
                )

                # 2. Partial .gitignore with user comments and a subset of patterns
                (root / ".gitignore").write_text(
                    "# User rules\n__pycache__/\n*.lck\nfab/\n",
                    encoding="utf-8",
                )
                report_partial = self.probe_env.probe_environment(root)
                gi_partial = report_partial["config"]["gitignore"]
                self.assertTrue(gi_partial["exists"])
                self.assertEqual(
                    gi_partial["missing_patterns"],
                    [
                        p
                        for p in expected_patterns
                        if p not in ("__pycache__/", "*.lck", "fab/")
                    ],
                )
                self.assertTrue(
                    report_partial["config"]["suggested_defaults"]["seed_gitignore"]
                )

                # 3. Complete .gitignore
                (root / ".gitignore").write_text(
                    "\n".join(expected_patterns) + "\n",
                    encoding="utf-8",
                )
                report_complete = self.probe_env.probe_environment(root)
                gi_complete = report_complete["config"]["gitignore"]
                self.assertTrue(gi_complete["exists"])
                self.assertEqual(gi_complete["missing_patterns"], [])
                self.assertFalse(
                    report_complete["config"]["suggested_defaults"]["seed_gitignore"]
                )


class TestMergeHelpers(unittest.TestCase):
    """Idempotent non-destructive merge helpers."""

    def setUp(self) -> None:
        import probe_env  # type: ignore[import-not-found]

        self.probe_env = probe_env

    def test_merge_agents_md_preserves_agent_skills_and_is_idempotent(self) -> None:
        existing = (
            "## Agent skills\n\n"
            "### Issue tracker\n\n"
            "Local markdown files under `.scratch/<feature>/`.\n"
        )
        section1 = self.probe_env.format_agents_hardware_section(
            "eurorack", "jlcpcb-2layer-std", "scripts/"
        )
        merged1 = self.probe_env.merge_agents_md(existing, section1)
        self.assertIn("## Agent skills", merged1)
        self.assertIn("### Issue tracker", merged1)
        self.assertIn("## Hardware skills", merged1)
        self.assertIn("jlcpcb-2layer-std", merged1)
        self.assertIn("docs/agents/hardware.md", merged1)

        # Idempotent on second run
        merged2 = self.probe_env.merge_agents_md(merged1, section1)
        self.assertEqual(merged1, merged2)

        # Updating only ## Hardware skills preserves surrounding sections
        with_trailing = merged1 + "\n## Other team notes\n\nKeep me untouched.\n"
        section2 = self.probe_env.format_agents_hardware_section(
            "general-kicad", "pcbway-2layer-std", "hw/scripts/"
        )
        updated = self.probe_env.merge_agents_md(with_trailing, section2)
        self.assertIn("## Agent skills", updated)
        self.assertIn("## Other team notes\n\nKeep me untouched.", updated)
        self.assertIn("pcbway-2layer-std", updated)
        self.assertNotIn("jlcpcb-2layer-std", updated)
        self.assertEqual(updated.count("## Hardware skills"), 1)

    def test_render_hardware_md_profiles_and_project_notes_preservation(self) -> None:
        eurorack_doc = self.probe_env.render_hardware_md(
            "eurorack", "jlcpcb-2layer", "scripts/"
        )
        self.assertIn("`eurorack`", eurorack_doc)
        self.assertIn("`jlcpcb-2layer-std`", eurorack_doc)
        self.assertIn("`eurorack-module`", eurorack_doc)
        self.assertIn("`scripts/`", eurorack_doc)

        general_doc = self.probe_env.render_hardware_md(
            "general-kicad", "pcbway-2layer-std", "scripts/"
        )
        self.assertIn("`general-kicad`", general_doc)
        self.assertIn("`pcbway-2layer-std`", general_doc)
        self.assertNotIn("`eurorack-module`", general_doc)

        # Preserve user-authored ## Project notes verbatim across re-runs
        with_notes = (
            eurorack_doc.rstrip()
            + "\n\n## Project notes\n\n- Keep power header at bottom-left.\n- Rev B uses TL074H.\n"
        )
        rerendered = self.probe_env.render_hardware_md(
            "eurorack", "jlcpcb-4layer-std", "scripts/", existing_text=with_notes
        )
        self.assertIn("`jlcpcb-4layer-std`", rerendered)
        self.assertIn("- Keep power header at bottom-left.", rerendered)
        self.assertIn("- Rev B uses TL074H.", rerendered)
        self.assertEqual(rerendered.count("## Project notes"), 1)

        # Idempotent
        rerendered2 = self.probe_env.render_hardware_md(
            "eurorack", "jlcpcb-4layer-std", "scripts/", existing_text=rerendered
        )
        self.assertEqual(rerendered, rerendered2)

    def test_merge_hooks_json_preserves_unrelated_hooks_and_supports_disable(
        self,
    ) -> None:
        user_hooks = {
            "my-custom-linter": {
                "PreToolUse": [
                    {
                        "matcher": "write_file",
                        "hooks": [
                            {"type": "command", "command": "python3 ./hooks/my_lint.py"}
                        ],
                    }
                ]
            }
        }
        enabled = self.probe_env.merge_hooks_json(user_hooks, enable=True)
        self.assertIn("my-custom-linter", enabled)
        self.assertIn("kicad-block-pcb-text-patch", enabled)
        self.assertIn("kicad-visual-qa-gate", enabled)

        # Idempotent
        enabled2 = self.probe_env.merge_hooks_json(enabled, enable=True)
        self.assertEqual(enabled, enabled2)

        # Disable removes ONLY our two hooks
        disabled = self.probe_env.merge_hooks_json(enabled, enable=False)
        self.assertIn("my-custom-linter", disabled)
        self.assertNotIn("kicad-block-pcb-text-patch", disabled)
        self.assertNotIn("kicad-visual-qa-gate", disabled)

    def test_merge_gitignore_preserves_user_lines_and_is_idempotent(self) -> None:
        patterns = [
            "*.lck",
            "*.kicad_prl",
            "*-backups/",
            "fp-info-cache",
            ".history/",
            "fab/",
            "analysis/**/*.cir",
            "analysis/**/*.log",
        ]

        # 1. Empty / missing .gitignore
        fresh = self.probe_env.merge_gitignore(None, patterns)
        self.assertTrue(fresh.startswith("# KiCad / hardware build artifacts\n"))
        for pat in patterns:
            self.assertIn(f"\n{pat}\n", f"\n{fresh}")
        self.assertEqual(fresh, self.probe_env.merge_gitignore(fresh, patterns))

        # 2. Existing user .gitignore with comments & partial overlap
        existing = (
            "# Python & OS\n.DS_Store\n__pycache__/\n\n# Already ignored\n*.lck\nfab/\n"
        )
        merged = self.probe_env.merge_gitignore(existing, patterns)
        self.assertTrue(merged.startswith(existing))
        self.assertIn("# KiCad / hardware build artifacts\n", merged)
        # Existing patterns are NOT duplicated
        self.assertEqual(merged.splitlines().count("*.lck"), 1)
        self.assertEqual(merged.splitlines().count("fab/"), 1)
        # Missing patterns ARE appended
        for pat in patterns:
            self.assertEqual(
                merged.splitlines().count(pat), 1, f"Pattern {pat!r} count != 1"
            )

        # 3. Strictly idempotent on re-run
        merged2 = self.probe_env.merge_gitignore(merged, patterns)
        self.assertEqual(merged, merged2)

        # 4. Already complete .gitignore is untouched (no extra header)
        complete = "# Custom\n" + "\n".join(patterns) + "\n"
        self.assertEqual(self.probe_env.merge_gitignore(complete, patterns), complete)

    def test_preview_setup_zero_write_and_apply_setup_idempotency(self) -> None:
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. --preview-setup writes ZERO files and emits unified diffs + structured JSON with --pretty
            buf_txt = io.StringIO()
            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
                redirect_stdout(buf_txt),
            ):
                rc = self.probe_env.main(
                    [
                        "--repo-root",
                        str(root),
                        "--preview-setup",
                        "--profile",
                        "eurorack",
                        "--fab-preset",
                        "jlcpcb-2layer-std",
                        "--scripts-dir",
                        "scripts/",
                        "--seed-emc",
                    ]
                )
            self.assertEqual(rc, 0)
            diff_out = buf_txt.getvalue()
            self.assertIn("+++ b/AGENTS.md", diff_out)
            self.assertIn("+++ b/docs/agents/hardware.md", diff_out)
            self.assertIn("+++ b/.agents/hooks.json", diff_out)
            self.assertIn("+++ b/.agents/hooks/block_pcb_text_patch.py", diff_out)
            self.assertIn("+++ b/.agents/hooks/visual_qa_gate.py", diff_out)
            self.assertIn("+++ b/.gitignore", diff_out)
            self.assertIn("+++ b/.kicad-happy.json", diff_out)
            # Strictly read-only: 0 files created
            self.assertEqual(list(root.rglob("*")), [])

            # --preview-setup --pretty emits structured JSON
            buf_json = io.StringIO()
            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                redirect_stdout(buf_json),
            ):
                rc_j = self.probe_env.main(
                    [
                        "--repo-root",
                        str(root),
                        "--preview-setup",
                        "--seed-emc",
                        "--pretty",
                    ]
                )
            self.assertEqual(rc_j, 0)
            prev_payload = json.loads(buf_json.getvalue())
            self.assertEqual(prev_payload["mode"], "preview")
            self.assertEqual(prev_payload["changed_count"], 7)
            self.assertEqual(list(root.rglob("*")), [])

            # 2. --apply-setup writes all expected files atomically (including materialized hooks)
            buf_apply1 = io.StringIO()
            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                redirect_stdout(buf_apply1),
            ):
                rc_a1 = self.probe_env.main(
                    [
                        "--repo-root",
                        str(root),
                        "--apply-setup",
                        "--profile",
                        "eurorack",
                        "--fab-preset",
                        "jlcpcb-2layer-std",
                        "--scripts-dir",
                        "scripts/",
                        "--seed-emc",
                        "--pretty",
                    ]
                )
            self.assertEqual(rc_a1, 0)
            res1 = json.loads(buf_apply1.getvalue())
            self.assertEqual(
                res1["written"],
                [
                    "AGENTS.md",
                    "docs/agents/hardware.md",
                    ".agents/hooks.json",
                    ".agents/hooks/block_pcb_text_patch.py",
                    ".agents/hooks/visual_qa_gate.py",
                    ".gitignore",
                    ".kicad-happy.json",
                ],
            )
            self.assertEqual(res1["updated"], [])
            self.assertEqual(res1["unchanged"], [])
            for rel in res1["written"]:
                self.assertTrue((root / rel).is_file(), f"Missing {rel}")

            # 3. Double-run --apply-setup is strictly idempotent (all unchanged)
            buf_apply2 = io.StringIO()
            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                redirect_stdout(buf_apply2),
            ):
                rc_a2 = self.probe_env.main(
                    [
                        "--repo-root",
                        str(root),
                        "--apply-setup",
                        "--profile",
                        "eurorack",
                        "--fab-preset",
                        "jlcpcb-2layer-std",
                        "--scripts-dir",
                        "scripts/",
                        "--seed-emc",
                        "--pretty",
                    ]
                )
            self.assertEqual(rc_a2, 0)
            res2 = json.loads(buf_apply2.getvalue())
            self.assertEqual(res2["written"], [])
            self.assertEqual(res2["updated"], [])
            self.assertEqual(len(res2["unchanged"]), 7)

            # 4. --disable-hooks does not materialize hook scripts into a fresh repo
            with tempfile.TemporaryDirectory() as tmp2:
                root2 = Path(tmp2)
                buf_nohooks = io.StringIO()
                with (
                    mock.patch.object(
                        self.probe_env.toolchain, "find_kicad_python", return_value=None
                    ),
                    redirect_stdout(buf_nohooks),
                ):
                    rc_nh = self.probe_env.main(
                        [
                            "--repo-root",
                            str(root2),
                            "--apply-setup",
                            "--disable-hooks",
                            "--pretty",
                        ]
                    )
                self.assertEqual(rc_nh, 0)
                self.assertFalse(
                    (root2 / ".agents" / "hooks" / "block_pcb_text_patch.py").exists()
                )
                self.assertFalse(
                    (root2 / ".agents" / "hooks" / "visual_qa_gate.py").exists()
                )

    def test_optional_pdf_and_jsonschema_advisories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Case A: pdftotext, pypdf, and jsonschema all missing -> 2 advisories, 0 impact on warnings
            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
                mock.patch.object(self.probe_env.shutil, "which", return_value=None),
                mock.patch.object(
                    self.probe_env.importlib.util, "find_spec", return_value=None
                ),
            ):
                rep_miss = self.probe_env.probe_environment(root)

            self.assertFalse(rep_miss["toolchain"]["pdftotext"]["available"])
            self.assertFalse(rep_miss["toolchain"]["pypdf"]["available"])
            self.assertFalse(rep_miss["toolchain"]["jsonschema"]["available"])
            adv_by_tool = {a["tool"]: a for a in rep_miss["advisories"]}
            self.assertIn("pdf_extraction", adv_by_tool)
            self.assertIn(
                "brew install poppler", adv_by_tool["pdf_extraction"]["remediation"]
            )
            self.assertIn(
                "pip install pypdf", adv_by_tool["pdf_extraction"]["remediation"]
            )
            self.assertIn("jsonschema", adv_by_tool)
            self.assertIn(
                "pip install jsonschema", adv_by_tool["jsonschema"]["remediation"]
            )

            # Case B: pdftotext present + jsonschema present -> 0 advisories even if pypdf missing
            def _fake_find_spec(name: str):
                return object() if name == "jsonschema" else None

            with (
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_cli", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_kicad_python", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_ngspice", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.toolchain, "find_rasterizer", return_value=None
                ),
                mock.patch.object(
                    self.probe_env.shutil,
                    "which",
                    return_value="/usr/local/bin/pdftotext",
                ),
                mock.patch.object(
                    self.probe_env.importlib.util,
                    "find_spec",
                    side_effect=_fake_find_spec,
                ),
            ):
                rep_ok = self.probe_env.probe_environment(root)

            self.assertTrue(rep_ok["toolchain"]["pdftotext"]["available"])
            self.assertFalse(rep_ok["toolchain"]["pypdf"]["available"])
            self.assertTrue(rep_ok["toolchain"]["jsonschema"]["available"])
            self.assertEqual(rep_ok["advisories"], [])


class TestCrossSuiteSkillHygiene(unittest.TestCase):
    """Automated hygiene gate across all 11 packs/hardware/skills/*/SKILL.md files."""

    def test_all_eleven_skills_present_and_frontmatter_valid(self) -> None:
        import probe_env  # type: ignore[import-not-found]

        self.assertEqual(len(probe_env.HARDWARE_SKILLS), 10)
        self.assertEqual(
            set(probe_env.HARDWARE_SKILLS) | {probe_env.SETUP_SKILL},
            set(ALL_ELEVEN_SKILLS),
        )

        actual = sorted(
            p.name
            for p in SKILLS_ROOT.iterdir()
            if p.is_dir() and not p.name.startswith(".")
        )
        self.assertEqual(actual, sorted(ALL_ELEVEN_SKILLS))

        for skill_name in ALL_ELEVEN_SKILLS:
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
            fm, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            self.assertEqual(
                fm.get("name"), skill_name, f"{skill_name} frontmatter name mismatch"
            )
            self.assertTrue(
                str(fm.get("description", "")).strip(),
                f"{skill_name} empty description",
            )

    def test_all_eleven_skills_zero_hardcoded_agents_skills_paths(self) -> None:
        for skill_name in ALL_ELEVEN_SKILLS:
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            self.assertNotIn(
                ".agents/skills/",
                text,
                f"{skill_name}/SKILL.md contains hardcoded .agents/skills/ invocation",
            )

    def test_all_eleven_skills_zero_retired_skill_or_baml_leakage(self) -> None:
        forbidden_re = re.compile(
            r"\b(skidl|kicad-schematic-layout|kicad-pcbnew-layout|eurorack-panel|baml)\b",
            flags=re.IGNORECASE,
        )
        for skill_name in ALL_ELEVEN_SKILLS:
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            m = forbidden_re.search(text)
            self.assertIsNone(
                m,
                f"{skill_name}/SKILL.md leaks retired skill or baml token: {m.group(0) if m else ''!r}",
            )

    def test_all_seven_skills_frontmatter_and_word_budgets(self) -> None:
        negation_re = re.compile(
            r"(?<!-)\b(not|never|don't|cannot|can't|avoid|without)\b(?!-)",
            flags=re.IGNORECASE,
        )
        for skill_name, expected in EXPECTED_FRONTMATTER.items():
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
            fm, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))

            self.assertEqual(
                fm.get("name"), expected["name"], f"{skill_name} name mismatch"
            )
            self.assertEqual(
                fm.get("description"),
                expected["description"],
                f"{skill_name} description does not match locked spec.md frontmatter",
            )
            if expected["disable-model-invocation"] is True:
                self.assertIs(
                    fm.get("disable-model-invocation"),
                    True,
                    f"{skill_name} must set disable-model-invocation: true",
                )
            else:
                self.assertNotIn(
                    "disable-model-invocation",
                    fm,
                    f"{skill_name} must be model-invoked",
                )
                desc = str(fm["description"])
                words = desc.split()
                self.assertLessEqual(
                    len(words),
                    45,
                    f"{skill_name} description has {len(words)} words (>45)",
                )
                self.assertIsNone(
                    negation_re.search(desc),
                    f"{skill_name} description contains negation: {desc!r}",
                )

    def test_all_seven_skills_line_budget_and_no_related_skills_table(self) -> None:
        related_re = re.compile(
            r"^#{1,6}\s+Related\s+Skills\b", flags=re.IGNORECASE | re.MULTILINE
        )
        for skill_name in EXPECTED_FRONTMATTER:
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            line_count = len(text.splitlines())
            self.assertLessEqual(
                line_count,
                150,
                f"{skill_name}/SKILL.md is {line_count} lines (>150 line budget)",
            )
            self.assertGreaterEqual(
                line_count,
                40,
                f"{skill_name}/SKILL.md is unexpectedly short ({line_count} lines)",
            )
            self.assertIsNone(
                related_re.search(text),
                f"{skill_name}/SKILL.md must not contain a redundant 'Related Skills' heading",
            )

    def test_all_seven_skills_zero_glossary_avoid_synonyms(self) -> None:
        glossary_path = (
            SKILLS_ROOT / "setup-hardware-skills" / "references" / "glossary.md"
        )
        self.assertTrue(
            glossary_path.is_file(),
            "Canonical setup-hardware-skills/references/glossary.md missing",
        )
        avoid_terms = _parse_glossary_avoid_terms(glossary_path)
        self.assertGreaterEqual(
            len(avoid_terms), 10, "Failed to parse _Avoid_ terms from glossary.md"
        )

        for skill_name in EXPECTED_FRONTMATTER:
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            for term in avoid_terms:
                pat = re.compile(r"\b" + re.escape(term) + r"\b", flags=re.IGNORECASE)
                m = pat.search(text)
                self.assertIsNone(
                    m,
                    f"{skill_name}/SKILL.md uses Glossary _Avoid_ synonym {term!r}",
                )

    def test_all_eleven_skills_zero_broken_internal_paths(self) -> None:
        sibling_path_re = re.compile(
            r"(\.\./[a-z0-9-]+/(?:scripts|references|templates)/[A-Za-z0-9_.-]+\.(?:py|md|json))"
        )
        rel_path_re = re.compile(
            r"(?<![A-Za-z0-9_./-])(?:\./)?((?:scripts|references|templates)/[A-Za-z0-9_.-]+\.(?:py|md|json))"
        )
        # Project-level design scripts (not skill-internal) live under scripts/gen_sch.py, layout_pcb.py, etc.
        project_script_names = {
            "gen_sch.py",
            "layout_pcb.py",
            "route_pcb.py",
        }

        for skill_name in ALL_ELEVEN_SKILLS:
            skill_dir = SKILLS_ROOT / skill_name
            skill_md = skill_dir / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")

            for m in sibling_path_re.finditer(text):
                ref = m.group(1)
                target = (skill_dir / ref).resolve()
                self.assertTrue(
                    target.is_file(),
                    f"{skill_name}/SKILL.md references missing sibling path: {ref}",
                )

            stripped = sibling_path_re.sub("", text)
            for m in rel_path_re.finditer(stripped):
                ref = m.group(1)
                if (
                    ref.startswith("scripts/")
                    and Path(ref).name in project_script_names
                ):
                    continue
                target = skill_dir / ref
                self.assertTrue(
                    target.is_file(),
                    f"{skill_name}/SKILL.md references missing internal path: {ref}",
                )

    def test_hardware_skills_include_setup_and_kicad_happy_guards(self) -> None:
        for skill_name in EXPECTED_FRONTMATTER:
            if skill_name == "setup-hardware-skills":
                continue
            skill_md = SKILLS_ROOT / skill_name / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            self.assertIn(
                "/setup-hardware-skills",
                text,
                f"{skill_name}/SKILL.md missing /setup-hardware-skills prerequisite guard",
            )
            self.assertIn(
                "probe_env.py --pretty",
                text,
                f"{skill_name}/SKILL.md missing proactive probe_env.py --pretty setup initiation",
            )
            self.assertIn(
                "npx skills add aklofas/kicad-happy",
                text,
                f"{skill_name}/SKILL.md missing aklofas/kicad-happy install prompt",
            )

        setup_md = (SKILLS_ROOT / "setup-hardware-skills" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("missing_kicad_happy", setup_md)
        self.assertIn("npx skills add aklofas/kicad-happy", setup_md)
        self.assertIn("--preview-setup", setup_md)
        self.assertIn("--apply-setup", setup_md)
        self.assertNotIn("python3 -c", setup_md)
        self.assertIn("pdftotext", setup_md)
        self.assertIn("pypdf", setup_md)
        self.assertIn("jsonschema", setup_md)


class TestPackTemplatesAndReferences(unittest.TestCase):
    """Verify setup-hardware-skills templates, references, and self-contained packaging."""

    def test_no_duplicated_eurorack_emc_template(self) -> None:
        dup = (
            SKILLS_ROOT
            / "setup-hardware-skills"
            / "templates"
            / "eurorack-analog-2l.kicad-happy.json"
        )
        self.assertFalse(
            dup.exists(), "Do not duplicate eurorack-analog-2l.kicad-happy.json"
        )

    def test_hardware_md_template_and_design_checkpoints(self) -> None:
        import probe_env  # type: ignore[import-not-found]

        template_md = (
            SKILLS_ROOT / "setup-hardware-skills" / "templates" / "hardware.md"
        ).read_text(encoding="utf-8")

        rendered = probe_env.render_hardware_md(
            "eurorack", "jlcpcb-2layer-std", "scripts/"
        )
        for required in (
            "`eurorack`",
            "`jlcpcb-2layer-std`",
            "`scripts/`",
            "`kicad-schematic-author`",
            "`kicad-pcb-layout`",
            "`eurorack-module`",
            "`analog-stage-verify`",
            "`kicad-visual-qa`",
            "`jlcpcb-release-pack`",
            "extract-pdf-schematic",
            "describe-schematic-pdf",
            "kicad-silkscreen-markup",
            "eurorack-brutalist-panel",
            "Visual QA",
            "Inner-Loop Check",
            "Design Review",
            "Fab Gate",
        ):
            self.assertIn(
                required, rendered, f"Rendered hardware.md missing {required!r}"
            )

        for label, doc in (
            ("rendered hardware.md", rendered),
            ("templates/hardware.md", template_md),
        ):
            for required in (
                "/wayfinder",
                "Design Checkpoint",
                "Checkpoint 1",
                "Checkpoint 2",
                "Checkpoint 3",
                "Checkpoint 4",
                "analyze_schematic.py",
                "ASV-001..005",
                "pcb_check.py --placement-only --strict",
                "board_warnings",
                "docs/design-checkpoints.md",
                "/compact",
                "opt-out",
            ):
                self.assertIn(
                    required.lower(),
                    doc.lower(),
                    f"{label} missing {required!r}",
                )

    def test_setup_references_exist(self) -> None:
        refs = SKILLS_ROOT / "setup-hardware-skills" / "references"
        for name in (
            "glossary.md",
            "circuit-build-checklist.md",
            "circuit-build-tutorial.md",
        ):
            path = refs / name
            self.assertTrue(path.is_file(), f"Missing setup reference {path}")
            self.assertGreater(len(path.read_text(encoding="utf-8").splitlines()), 20)

    def test_phase_skills_encode_design_checkpoint_boundaries(self) -> None:
        sch_md = (SKILLS_ROOT / "kicad-schematic-author" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for token in ("Checkpoint 2", "docs/design-checkpoints.md", "/compact"):
            self.assertIn(
                token, sch_md, f"kicad-schematic-author/SKILL.md missing {token!r}"
            )

        euro_md = (SKILLS_ROOT / "eurorack-module" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for token in (
            "Checkpoint 3a",
            "docs/design-checkpoints.md",
            "## API Quick Reference",
            "--no-control-labels",
        ):
            self.assertIn(token, euro_md, f"eurorack-module/SKILL.md missing {token!r}")

        pcb_md = (SKILLS_ROOT / "kicad-pcb-layout" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for token in (
            "Checkpoint 3b",
            "Checkpoint 3c",
            "Checkpoint 4",
            "docs/design-checkpoints.md",
            "/compact",
            "## API Quick Reference",
            "place_silkscreen_labels",
            "--placement-only",
        ):
            self.assertIn(token, pcb_md, f"kicad-pcb-layout/SKILL.md missing {token!r}")

        jlc_md = (SKILLS_ROOT / "jlcpcb-release-pack" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for token in ("Checkpoint 4", "docs/design-checkpoints.md"):
            self.assertIn(
                token, jlc_md, f"jlcpcb-release-pack/SKILL.md missing {token!r}"
            )

    def test_setup_skill_wires_gitignore_seeding(self) -> None:
        setup_md = (SKILLS_ROOT / "setup-hardware-skills" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for token in (
            ".gitignore",
            "merge_gitignore",
            "# KiCad / hardware build artifacts",
            "*.lck",
            "analysis/**/*.cir",
        ):
            self.assertIn(
                token, setup_md, f"setup-hardware-skills/SKILL.md missing {token!r}"
            )

    def test_self_contained_packaging_kicad_hw_and_hook_templates(self) -> None:
        # kicad_hw must live inside setup-hardware-skills/scripts
        self.assertTrue((SETUP_SCRIPTS / "kicad_hw" / "__init__.py").is_file())

        # Canonical hook templates exist inside setup-hardware-skills/templates
        tpl_dir = SKILLS_ROOT / "setup-hardware-skills" / "templates"
        self.assertTrue((tpl_dir / "hooks.json").is_file())
        for name in ("block_pcb_text_patch.py", "visual_qa_gate.py"):
            tpl_file = tpl_dir / "hooks" / name
            self.assertTrue(
                tpl_file.is_file(), f"Missing canonical hook template {tpl_file}"
            )

        # No plugin-root hooks.json (hooks are repo-seeded only)
        self.assertFalse((REPO_ROOT / "packs" / "hardware" / "hooks.json").exists())

        # All 6 sibling hardware skills must carry identical _hw_path.py shims
        shims = [
            (SKILLS_ROOT / s / "scripts" / "_hw_path.py").read_text(encoding="utf-8")
            for s in EXPECTED_FRONTMATTER
            if s != "setup-hardware-skills"
        ]
        self.assertEqual(
            len(set(shims)), 1, "Sibling _hw_path.py shims must stay identical"
        )

    def test_probe_env_detect_install_mode(self) -> None:
        import probe_env  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            fake_home = base / "home"
            plugin_skills = (
                fake_home
                / ".gemini"
                / "config"
                / "plugins"
                / "domesticmouse-hardware"
                / "skills"
            )
            global_gemini = fake_home / ".gemini" / "config" / "skills"
            global_agents = fake_home / ".agents" / "skills"
            repo = base / "my-synth"
            repo_local = repo / ".agents" / "skills"
            for d in (plugin_skills, global_gemini, global_agents, repo_local):
                d.mkdir(parents=True)

            with mock.patch.object(Path, "home", return_value=fake_home):
                self.assertEqual(
                    probe_env.detect_install_mode(plugin_skills, repo_root=repo),
                    "plugin",
                )
                self.assertEqual(
                    probe_env.detect_install_mode(global_gemini, repo_root=repo),
                    "global",
                )
                self.assertEqual(
                    probe_env.detect_install_mode(global_agents, repo_root=repo),
                    "global",
                )
                self.assertEqual(
                    probe_env.detect_install_mode(repo_local, repo_root=repo),
                    "repo-local",
                )


if __name__ == "__main__":
    unittest.main()
