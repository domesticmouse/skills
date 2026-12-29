"""Tier 2 (live KiCad 10 toolchain) tests for the ``eurorack-module`` skill.

Verifies:
- ``eurorack_mech.py --verify-catalog`` resolves all 7 Mechanical Anchor footprints
  in local KiCad 10 ``pcbnew`` (works under both system ``python3`` and ``KICAD_PYTHON``)
- ``gen_panel.py`` emits valid FR4 (1.6 mm) and aluminum (2.0 mm, single-sided, NPTH-only)
  front-panel ``.kicad_pcb`` files in panel-first and PCB-first modes
- Generated panels pass BOTH ``eurorack_lint.py`` AND ``kicad-cli pcb drc``
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENTS_LIB = (
    REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
SKILL_DIR = REPO_ROOT / "packs" / "hardware" / "skills" / "eurorack-module"
SCRIPTS_DIR = SKILL_DIR / "scripts"

if str(AGENTS_LIB) not in sys.path:
    sys.path.insert(0, str(AGENTS_LIB))

from kicad_hw import toolchain

HAS_KICAD_CLI = toolchain.find_kicad_cli() is not None
HAS_KICAD_PYTHON = toolchain.find_kicad_python() is not None


@unittest.skipUnless(
    HAS_KICAD_CLI and HAS_KICAD_PYTHON,
    "Requires local KiCad 10 (kicad-cli + KICAD_PYTHON)",
)
class TestTier2EurorackModule(unittest.TestCase):
    def test_verify_catalog_resolves_all_7_footprints(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "eurorack_mech.py"),
                "--verify-catalog",
                "--json",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            proc.returncode, 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
        )
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["results"]), 9)
        for item in data["results"]:
            self.assertTrue(item["ok"], f"Failed to resolve {item}")

    def _check_drc_clean(self, pcb_path: Path) -> None:
        drc_json = pcb_path.with_suffix(".drc.json")
        res = toolchain.run_kicad_cli(
            [
                "pcb",
                "drc",
                "--format",
                "json",
                "--severity-error",
                "-o",
                str(drc_json),
                str(pcb_path),
            ]
        )
        self.assertEqual(res.returncode, 0, f"kicad-cli drc failed: {res.stderr}")
        report = json.loads(drc_json.read_text(encoding="utf-8"))
        error_violations = [
            v for v in report.get("violations", []) if v.get("severity") == "error"
        ]
        self.assertEqual(
            error_violations,
            [],
            f"DRC errors on {pcb_path.name}: {json.dumps(error_violations, indent=2)}",
        )

    def test_generate_fr4_and_aluminum_panels_pass_lint_and_drc(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for material in ("fr4", "aluminum"):
                spec_path = td_path / f"panel-{material}.json"
                pcb_out = td_path / f"mod-{material}-panel.kicad_pcb"
                svg_out = td_path / f"mod-{material}-panel.svg"

                spec_data = {
                    "name": f"mod-{material}",
                    "hp": 8,
                    "material": material,
                    "pcb_origin": [0.3, 9.25],
                    "pcb_size": [39.7, 110.0],
                    "controls": [
                        {
                            "ref": "RV1",
                            "part_id": "RD901F-40-00D",
                            "x": 20.15,
                            "y": 32.0,
                            "label": "LEVEL",
                        },
                        {
                            "ref": "D1",
                            "part_id": "LED_D3.0mm",
                            "x": 20.15,
                            "y": 55.0,
                            "label": "SIG",
                        },
                        {
                            "ref": "SW1",
                            "part_id": "Toggle_SPDT_Submini",
                            "x": 20.15,
                            "y": 75.0,
                            "label": "MODE",
                        },
                        {
                            "ref": "J1",
                            "part_id": "WQP-PJ398SM",
                            "x": 12.0,
                            "y": 105.0,
                            "label": "IN",
                        },
                        {
                            "ref": "J2",
                            "part_id": "WQP-PJ398SM",
                            "x": 28.3,
                            "y": 105.0,
                            "label": "OUT",
                        },
                    ],
                    "silkscreen": [
                        {"text": "TEST MODULE", "x": 20.15, "y": 14.0, "size_mm": 1.6},
                    ],
                }
                spec_path.write_text(json.dumps(spec_data), encoding="utf-8")

                gen = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "gen_panel.py"),
                        "--panel-spec",
                        str(spec_path),
                        "--out",
                        str(pcb_out),
                        "--svg-out",
                        str(svg_out),
                        "--json",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    gen.returncode,
                    0,
                    f"{material} gen_panel failed: {gen.stderr}\n{gen.stdout}",
                )
                self.assertTrue(pcb_out.is_file())
                self.assertTrue(svg_out.is_file())

                # Verify eurorack_lint passes with 0 errors
                lint = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "eurorack_lint.py"),
                        str(pcb_out),
                        "--hp",
                        "8",
                        "--material",
                        material,
                        "--panel-spec",
                        str(spec_path),
                        "--json",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    lint.returncode,
                    0,
                    f"{material} eurorack_lint failed: {lint.stdout}\n{lint.stderr}",
                )

                # Verify kicad-cli pcb drc passes with 0 error violations
                self._check_drc_clean(pcb_out)

    def test_place_anchored_and_pcb_first_panel_alignment(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ctrl_pcb = td_path / "ctrl.kicad_pcb"
            panel_pcb = td_path / "ctrl-panel.kicad_pcb"
            build_script = td_path / "build_ctrl.py"

            # Build a tiny control PCB via PcbBuilder + place_anchored under KICAD_PYTHON
            build_script.write_text(
                f"""from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, {str(AGENTS_LIB)!r})
from kicad_hw import toolchain
toolchain.add_skill_scripts("kicad-pcb-layout", "eurorack-module")
import kicad_pcb_builder as kpb
import eurorack_mech

b = kpb.PcbBuilder({str(ctrl_pcb)!r}, fab_preset="jlcpcb-2layer-std", create_new=True, seed_pro=True)
b.set_board_outline(0.0, 0.0, 39.7, 108.0)
eurorack_mech.place_anchored(b, "RV1", "RD901F-40-00D", 19.85, 25.0, rot=0.0, side="F", board_only=True)
eurorack_mech.place_anchored(b, "J1", "WQP-PJ398SM", 11.7, 90.0, rot=0.0, side="F", board_only=True)
eurorack_mech.place_anchored(b, "J2", "WQP-PJ398SM", 28.0, 90.0, rot=0.0, side="F", board_only=True)
b.save()
""",
                encoding="utf-8",
            )
            res = toolchain.run_kicad_python(build_script)
            self.assertEqual(
                res.returncode, 0, f"build_ctrl failed: {res.stderr}\n{res.stdout}"
            )
            self.assertTrue(ctrl_pcb.is_file())

            # Derive front panel from control PCB (PCB-first mode)
            gen = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    str(ctrl_pcb),
                    "--hp",
                    "8",
                    "--material",
                    "fr4",
                    "--offset-x",
                    "0.3",
                    "--offset-y",
                    "10.0",
                    "--out",
                    str(panel_pcb),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                gen.returncode,
                0,
                f"PCB-first gen_panel failed: {gen.stderr}\n{gen.stdout}",
            )
            self.assertTrue(panel_pcb.is_file())

            # Verify alignment <= 0.05 mm between control PCB and derived panel
            lint = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "eurorack_lint.py"),
                    str(ctrl_pcb),
                    "--hp",
                    "8",
                    "--panel",
                    str(panel_pcb),
                    "--offset-x",
                    "0.3",
                    "--offset-y",
                    "10.0",
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                lint.returncode,
                0,
                f"Alignment lint failed: {lint.stdout}\n{lint.stderr}",
            )
            self._check_drc_clean(panel_pcb)

    def test_generated_fr4_and_aluminum_panels_with_rev_pass_strict_lint_and_dfm(
        self,
    ) -> None:
        dfm_lint_script = (
            REPO_ROOT
            / "packs"
            / "hardware"
            / "skills"
            / "kicad-pcb-layout"
            / "scripts"
            / "pcb_dfm_lint.py"
        )
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for material in ("fr4", "aluminum"):
                spec_path = td_path / f"panel-{material}-rev.json"
                pcb_out = td_path / f"mod-{material}-rev-panel.kicad_pcb"
                spec_data = {
                    "name": f"mod-{material}-rev",
                    "hp": 8,
                    "material": material,
                    "rev": "Rev 1.0",
                    "pcb_origin": [0.3, 9.25],
                    "pcb_size": [39.7, 110.0],
                    "controls": [
                        {
                            "ref": "RV1",
                            "part_id": "RD901F-40-00D",
                            "x": 20.15,
                            "y": 32.0,
                            "label": "LEVEL",
                        },
                        {
                            "ref": "J1",
                            "part_id": "WQP-PJ398SM",
                            "x": 12.0,
                            "y": 100.0,
                            "label": "IN",
                        },
                        {
                            "ref": "J2",
                            "part_id": "WQP-PJ398SM",
                            "x": 28.3,
                            "y": 100.0,
                            "label": "OUT",
                        },
                    ],
                    "silkscreen": [
                        {"text": "TEST MODULE", "x": 20.15, "y": 14.0, "size_mm": 1.6},
                    ],
                }
                spec_path.write_text(json.dumps(spec_data), encoding="utf-8")

                gen = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "gen_panel.py"),
                        "--panel-spec",
                        str(spec_path),
                        "--out",
                        str(pcb_out),
                        "--json",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    gen.returncode,
                    0,
                    f"{material} gen_panel failed: {gen.stderr}\n{gen.stdout}",
                )
                self.assertTrue(pcb_out.is_file())

                # eurorack_lint --strict must pass with 0 errors and 0 warnings (SILK-REV & EU-007 clean)
                elint = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "eurorack_lint.py"),
                        str(pcb_out),
                        "--hp",
                        "8",
                        "--material",
                        material,
                        "--panel-spec",
                        str(spec_path),
                        "--strict",
                        "--json",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    elint.returncode,
                    0,
                    f"{material} eurorack_lint --strict failed: {elint.stdout}\n{elint.stderr}",
                )

                # pcb_dfm_lint --strict must also pass SILK-REV cleanly
                dfm = subprocess.run(
                    [
                        sys.executable,
                        str(dfm_lint_script),
                        str(pcb_out),
                        "--strict",
                        "--json",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    dfm.returncode,
                    0,
                    f"{material} pcb_dfm_lint --strict failed: {dfm.stdout}\n{dfm.stderr}",
                )

                self._check_drc_clean(pcb_out)

    def test_generated_panel_control_labels_match_svg_and_pass_strict_lint_and_dfm(
        self,
    ) -> None:
        import re

        from kicad_hw import sexp

        dfm_lint_script = (
            REPO_ROOT
            / "packs"
            / "hardware"
            / "skills"
            / "kicad-pcb-layout"
            / "scripts"
            / "pcb_dfm_lint.py"
        )
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            spec_path = td_path / "panel-labels.json"
            pcb_out = td_path / "labels-panel.kicad_pcb"
            svg_out = td_path / "labels-panel.svg"

            spec_data = {
                "name": "labels-mod",
                "hp": 4,
                "material": "fr4",
                "rev": "Rev 1.0",
                "pcb_origin": [0.3, 9.25],
                "pcb_size": [19.4, 110.0],
                "controls": [
                    {
                        "ref": "RV1",
                        "part_id": "RD901F-40-00D",
                        "x": 10.0,
                        "y": 32.0,
                        "label": "GAIN",
                    },
                    {
                        "ref": "J1",
                        "part_id": "WQP-PJ398SM",
                        "x": 5.1,
                        "y": 98.0,
                        "label": "IN",
                    },
                    {
                        "ref": "J2",
                        "part_id": "WQP-PJ398SM",
                        "x": 14.9,
                        "y": 98.0,
                        "label": "OUT",
                    },
                ],
                "silkscreen": [
                    {"text": "ENV", "x": 10.0, "y": 14.0, "size_mm": 1.8},
                ],
            }
            spec_path.write_text(json.dumps(spec_data), encoding="utf-8")

            gen = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--out",
                    str(pcb_out),
                    "--svg-out",
                    str(svg_out),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                gen.returncode, 0, f"gen_panel failed: {gen.stderr}\n{gen.stdout}"
            )
            self.assertTrue(pcb_out.is_file())
            self.assertTrue(svg_out.is_file())

            # Extract F.SilkS gr_text entries from generated .kicad_pcb
            root = sexp.load_file(pcb_out)
            pcb_front_texts: list[tuple[str, float, float]] = []
            for gr_txt in sexp.find_all(root, "gr_text"):
                lyr = sexp.atom(gr_txt, "layer", "") or ""
                if lyr in ("F.SilkS", "F.Silkscreen") and len(gr_txt) >= 2:
                    at = sexp.find_first(gr_txt, "at")
                    tx = float(at[1]) if at is not None and len(at) >= 3 else 0.0
                    ty = float(at[2]) if at is not None and len(at) >= 3 else 0.0
                    pcb_front_texts.append((str(gr_txt[1]), tx, ty))

            # Extract <text> entries from generated SVG
            svg_matches = re.findall(
                r'<text x="([0-9.]+)" y="([0-9.]+)"[^>]*>([^<]+)</text>',
                svg_out.read_text(encoding="utf-8"),
            )
            svg_front_texts = [(txt, float(x), float(y)) for x, y, txt in svg_matches]

            # Exact 1:1 parity between SVG preview and .kicad_pcb F.SilkS
            self.assertEqual(len(pcb_front_texts), len(svg_front_texts))
            self.assertEqual(
                {t[0] for t in pcb_front_texts}, {"ENV", "GAIN", "IN", "OUT"}
            )
            for (ptxt, px, py), (stxt, sx, sy) in zip(
                sorted(pcb_front_texts), sorted(svg_front_texts)
            ):
                self.assertEqual(ptxt, stxt)
                self.assertAlmostEqual(px, sx, places=2)
                self.assertAlmostEqual(py, sy, places=2)

            # Passes eurorack_lint --strict, pcb_dfm_lint --strict, and kicad-cli pcb drc
            elint = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "eurorack_lint.py"),
                    str(pcb_out),
                    "--hp",
                    "4",
                    "--material",
                    "fr4",
                    "--panel-spec",
                    str(spec_path),
                    "--strict",
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                elint.returncode,
                0,
                f"eurorack_lint --strict failed: {elint.stdout}\n{elint.stderr}",
            )

            dfm = subprocess.run(
                [
                    sys.executable,
                    str(dfm_lint_script),
                    str(pcb_out),
                    "--strict",
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                dfm.returncode,
                0,
                f"pcb_dfm_lint --strict failed: {dfm.stdout}\n{dfm.stderr}",
            )

            self._check_drc_clean(pcb_out)

    def test_fr4_pth_gnd_pour_qr_flags_and_aluminum_npth_only(self) -> None:
        from kicad_hw import sexp

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            spec_path = td_path / "panel.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "name": "fr4-opts",
                        "hp": 6,
                        "rev": "Rev 1.0",
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 15.0,
                                "y": 32.0,
                                "label": "GAIN",
                            },
                            {
                                "ref": "J1",
                                "part_id": "WQP-PJ398SM",
                                "x": 10.0,
                                "y": 95.0,
                                "label": "IN",
                            },
                            {
                                "ref": "D1",
                                "part_id": "LED_D3.0mm",
                                "x": 20.0,
                                "y": 95.0,
                                "label": "SIG",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            # 1. Default FR4: PTH GND rings on RV1/J1, NPTH on D1, F.Cu+B.Cu GND zones, rear B.SilkS QR
            fr4_default = td_path / "fr4-default.kicad_pcb"
            gen_def = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--material",
                    "fr4",
                    "--out",
                    str(fr4_default),
                    "--blank-front",
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gen_def.returncode, 0, gen_def.stderr)
            root_def = sexp.load_file(fr4_default)
            zones_def = sexp.find_all(root_def, "zone")
            self.assertEqual(
                len(zones_def), 2, "Default FR4 must emit F.Cu + B.Cu GND zones"
            )
            pth_count = 0
            for fp in sexp.find_all(root_def, "footprint"):
                for pad in sexp.find_all(fp, "pad"):
                    if len(pad) >= 3 and pad[2] == "thru_hole":
                        pth_count += 1
            self.assertEqual(
                pth_count, 2, "Expected PTH GND rings on RV1 and J1 (LED stays NPTH)"
            )
            front_texts = [
                t
                for t in sexp.find_all(root_def, "gr_text")
                if (sexp.atom(t, "layer", "") or "") in ("F.SilkS", "F.Silkscreen")
            ]
            self.assertEqual(
                front_texts, [], "--blank-front must suppress all F.SilkS text"
            )
            back_rects = [
                r
                for r in sexp.find_all(root_def, "gr_rect")
                if (sexp.atom(r, "layer", "") or "") in ("B.SilkS", "B.Silkscreen")
            ]
            self.assertEqual(
                len(back_rects), 1, "Default FR4 must emit rear B.SilkS QR placeholder"
            )
            self._check_drc_clean(fr4_default)

            # 2. FR4 with --no-gnd-pour --no-qr: plain NPTH, zero zones, zero QR
            fr4_plain = td_path / "fr4-plain.kicad_pcb"
            gen_plain = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--material",
                    "fr4",
                    "--no-gnd-pour",
                    "--no-qr",
                    "--out",
                    str(fr4_plain),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gen_plain.returncode, 0, gen_plain.stderr)
            root_plain = sexp.load_file(fr4_plain)
            self.assertEqual(len(sexp.find_all(root_plain, "zone")), 0)
            for fp in sexp.find_all(root_plain, "footprint"):
                for pad in sexp.find_all(fp, "pad"):
                    self.assertNotEqual(pad[2], "thru_hole")
            self.assertEqual(
                [
                    r
                    for r in sexp.find_all(root_plain, "gr_rect")
                    if (sexp.atom(r, "layer", "") or "") in ("B.SilkS", "B.Silkscreen")
                ],
                [],
            )

            # 3. Aluminum: strictly single-sided NPTH-only (zero thru_hole, zero zones, zero B.SilkS)
            alu_pcb = td_path / "alu-panel.kicad_pcb"
            gen_alu = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--material",
                    "aluminum",
                    "--out",
                    str(alu_pcb),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gen_alu.returncode, 0, gen_alu.stderr)
            root_alu = sexp.load_file(alu_pcb)
            self.assertEqual(len(sexp.find_all(root_alu, "zone")), 0)
            for fp in sexp.find_all(root_alu, "footprint"):
                for pad in sexp.find_all(fp, "pad"):
                    self.assertNotEqual(pad[2], "thru_hole")
            for tag in ("gr_text", "gr_rect", "gr_line"):
                for item in sexp.find_all(root_alu, tag):
                    lyr = sexp.atom(item, "layer", "") or ""
                    self.assertNotIn(lyr, ("B.Cu", "B.SilkS", "B.Silkscreen"))

    def test_gate5_end_to_end_panel_round_trip(self) -> None:
        """Gate 5: gen_panel --blank-front --spec-md -> audit/import SVGs -> release_pack --assembly bare-pcb."""
        import importlib.util
        import zipfile

        brutalist_scripts = (
            REPO_ROOT
            / "packs"
            / "hardware"
            / "skills"
            / "eurorack-brutalist-panel"
            / "scripts"
        )
        release_script = (
            REPO_ROOT
            / "packs"
            / "hardware"
            / "skills"
            / "jlcpcb-release-pack"
            / "scripts"
            / "release_pack.py"
        )
        kicad_py = toolchain.find_kicad_python()
        self.assertIsNotNone(kicad_py)
        assert kicad_py is not None

        if str(brutalist_scripts) not in sys.path:
            sys.path.insert(0, str(brutalist_scripts))
        import audit_panel_svgs as aps  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory(prefix="test_gate5_panel_") as td:
            td_path = Path(td)
            spec_path = td_path / "panel.json"
            panel_pcb = td_path / "gate5-panel.kicad_pcb"
            spec_md = td_path / "panel_svg_spec.md"

            spec_path.write_text(
                json.dumps(
                    {
                        "name": "gate5-panel",
                        "hp": 6,
                        "material": "fr4",
                        "rev": "Rev 1.0",
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 15.0,
                                "y": 32.0,
                                "label": "LEVEL",
                            },
                            {
                                "ref": "J1",
                                "part_id": "WQP-PJ398SM",
                                "x": 10.0,
                                "y": 95.0,
                                "label": "IN",
                            },
                            {
                                "ref": "J2",
                                "part_id": "WQP-PJ398SM",
                                "x": 20.0,
                                "y": 95.0,
                                "label": "OUT",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            # Step 1: gen_panel.py --blank-front --spec-md (FR4)
            gen = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--material",
                    "fr4",
                    "--blank-front",
                    "--spec-md",
                    str(spec_md),
                    "--out",
                    str(panel_pcb),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                gen.returncode, 0, f"gen_panel failed: {gen.stderr}\n{gen.stdout}"
            )
            self.assertTrue(panel_pcb.is_file())
            self.assertTrue(spec_md.is_file())

            # Step 2: audit_panel_svgs normalize + optional Pillow/NumPy audit + import_panel_svgs.py
            parsed_spec = aps.load_panel_spec(spec_md)
            w_mm = parsed_spec["canvas"]["width_mm"]
            h_mm = parsed_spec["canvas"]["height_mm"]
            w_pt = w_mm / aps.PT_TO_MM
            h_pt = h_mm / aps.PT_TO_MM

            raw_silks = td_path / "raw_silks.svg"
            raw_mask = td_path / "raw_mask.svg"
            norm_silks = td_path / "norm_silks.svg"
            norm_mask = td_path / "norm_mask.svg"

            # Place clean silk bar at y=58..61 mm and mask bar at y=68..71 mm (far from all holes & >=7 mm apart)
            y_s = 58.0 / aps.PT_TO_MM
            h_bar = 3.0 / aps.PT_TO_MM
            y_m = 68.0 / aps.PT_TO_MM
            x_bar = 6.0 / aps.PT_TO_MM
            w_bar = 18.0 / aps.PT_TO_MM

            raw_silks.write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_pt:.4f}pt" height="{h_pt:.4f}pt">\n'
                f'  <rect x="0" y="0" width="{w_pt:.4f}" height="{h_pt:.4f}" fill="none" stroke="#000"/>\n'
                f'  <rect x="{x_bar:.4f}" y="{y_s:.4f}" width="{w_bar:.4f}" height="{h_bar:.4f}" fill="#000000"/>\n'
                f"</svg>\n",
                encoding="utf-8",
            )
            raw_mask.write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_pt:.4f}pt" height="{h_pt:.4f}pt">\n'
                f'  <rect x="0" y="0" width="{w_pt:.4f}" height="{h_pt:.4f}" fill="none" stroke="#000"/>\n'
                f'  <rect x="{x_bar:.4f}" y="{y_m:.4f}" width="{w_bar:.4f}" height="{h_bar:.4f}" fill="#c89b3c"/>\n'
                f"</svg>\n",
                encoding="utf-8",
            )

            s_stats = aps.normalize_svg_to_mm(
                raw_silks, norm_silks, "#000000", w_mm, h_mm
            )
            m_stats = aps.normalize_svg_to_mm(
                raw_mask, norm_mask, "#c89b3c", w_mm, h_mm
            )
            self.assertEqual(s_stats["stroked_nodes"], 0)
            self.assertEqual(m_stats["stroked_nodes"], 0)

            has_pil_np = (
                importlib.util.find_spec("PIL") is not None
                and importlib.util.find_spec("numpy") is not None
            )
            if has_pil_np:
                from PIL import Image, ImageDraw

                px_per_mm = 10.0
                cw, ch = round(w_mm * px_per_mm), round(h_mm * px_per_mm)
                s_png = td_path / "silks.png"
                m_png = td_path / "mask.png"
                s_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
                ImageDraw.Draw(s_img).rectangle(
                    [60, 580, 240, 610], fill=(0, 0, 0, 255)
                )
                s_img.save(s_png)
                m_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
                ImageDraw.Draw(m_img).rectangle(
                    [60, 680, 240, 710], fill=(200, 155, 60, 255)
                )
                m_img.save(m_png)
                metrics = aps.run_clearance_audit(
                    parsed_spec, s_png, m_png, px_per_mm=px_per_mm
                )
                self.assertGreater(metrics["silks_foreground_px"], 0)
                self.assertGreater(metrics["mask_foreground_px"], 0)

            imp = subprocess.run(
                [
                    str(kicad_py),
                    str(brutalist_scripts / "import_panel_svgs.py"),
                    "--pcb",
                    str(panel_pcb),
                    "--silks-svg",
                    str(norm_silks),
                    "--mask-svg",
                    str(norm_mask),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                imp.returncode,
                0,
                f"import_panel_svgs failed: {imp.stderr}\n{imp.stdout}",
            )

            # Step 3: release_pack.py --assembly bare-pcb --allow-draft (exports Gerbers + routed Excellon)
            rel_out = td_path / "release_out"
            rel = subprocess.run(
                [
                    sys.executable,
                    str(release_script),
                    str(panel_pcb),
                    "--assembly",
                    "bare-pcb",
                    "--visual-qa-passed",
                    "--allow-draft",
                    "--out",
                    str(rel_out),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            has_kh = (
                toolchain.find_kicad_happy_script("kicad", "analyze_pcb.py") is not None
            )
            if has_kh:
                self.assertEqual(
                    rel.returncode,
                    0,
                    f"release_pack bare-pcb failed: {rel.stdout}\n{rel.stderr}",
                )
            else:
                self.assertIn(
                    rel.returncode,
                    (0, 1),
                    f"release_pack crashed: {rel.stdout}\n{rel.stderr}",
                )

            zips = list(rel_out.glob("*gerbers.zip"))
            self.assertEqual(
                len(zips),
                1,
                f"Expected 1 gerber zip in {rel_out}: {list(rel_out.iterdir())}",
            )
            with zipfile.ZipFile(zips[0], "r") as zf:
                names = zf.namelist()
                # Paste layers MUST be omitted in bare-pcb mode
                paste_files = [
                    n for n in names if "Paste" in n or n.endswith((".gtp", ".gbp"))
                ]
                self.assertEqual(
                    paste_files,
                    [],
                    f"Paste layers must be omitted in bare-pcb mode: {paste_files}",
                )

                # Routed oval slots (G00 / M15 / G01 / M16) MUST appear in -NPTH.drl
                npth_drls = [n for n in names if n.endswith("-NPTH.drl")]
                self.assertEqual(len(npth_drls), 1, f"Missing -NPTH.drl in {names}")
                drl_text = zf.read(npth_drls[0]).decode("utf-8", errors="replace")
                for gcode in ("G00", "M15", "G01", "M16"):
                    self.assertIn(
                        gcode,
                        drl_text,
                        f"Routed oval slot G-code {gcode!r} missing from {npth_drls[0]}",
                    )


if __name__ == "__main__":
    unittest.main()
