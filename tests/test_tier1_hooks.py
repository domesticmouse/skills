from __future__ import annotations

import ast
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENTS_DIR = (
    REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "templates"
)
HOOKS_JSON = AGENTS_DIR / "hooks.json"
HOOKS_DIR = AGENTS_DIR / "hooks"
BLOCK_HOOK = HOOKS_DIR / "block_pcb_text_patch.py"
VISUAL_QA_HOOK = HOOKS_DIR / "visual_qa_gate.py"

ALLOWED_PRE_TOOL_KEYS = {"decision", "reason", "permissionOverrides", "overwrite"}
ALLOWED_POST_TOOL_KEYS = {"overwriteResult"}
ALLOWED_STOP_KEYS = {"decision", "reason"}

EXPECTED_CONTINUE_REASON = (
    "Modified KiCad design files have not been rendered and visually inspected. "
    "Run kicad-visual-qa (or sch_check.py / pcb_check.py) and inspect the "
    "rendered output with read_file before finishing."
)

# Stdlib modules permitted in self-contained hook scripts (Python 3.9+ compatible).
ALLOWED_STDLIB_MODULES = {
    "__future__",
    "fcntl",
    "hashlib",
    "json",
    "os",
    "pathlib",
    "re",
    "shlex",
    "sys",
    "tempfile",
    "time",
    "typing",
}


def _run_hook(
    script: Path,
    payload: dict | str,
    extra_args: list[str] | None = None,
    cwd: Path | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict]:
    cmd = [sys.executable, str(script)] + (extra_args or [])
    stdin_data = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        cmd,
        check=False,
        input=stdin_data,
        text=True,
        capture_output=True,
        cwd=str(cwd or AGENTS_DIR),
        timeout=5,
    )
    parsed = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc, parsed


def _pre_tool_payload(
    tool_name: str,
    args: dict,
    cwd: str = "/tmp",
    artifact_dir: str = "/tmp/artifacts",
) -> dict:
    return {
        "conversationId": "conv-test-001",
        "workspacePaths": [cwd],
        "artifactDirectoryPath": artifact_dir,
        "hookEventName": "PreToolUse",
        "cwd": cwd,
        "stepIdx": 1,
        "toolCall": {
            "id": "toolu_01",
            "name": tool_name,
            "args": args,
        },
    }


def _post_tool_payload(
    tool_name: str,
    args: dict,
    cwd: str,
    artifact_dir: str | None = None,
    error: str | None = None,
    conversation_id: str = "conv-test-vqa",
) -> dict:
    payload: dict = {
        "conversationId": conversation_id,
        "workspacePaths": [cwd],
        "hookEventName": "PostToolUse",
        "cwd": cwd,
        "stepIdx": 2,
        "toolCall": {
            "id": "toolu_02",
            "name": tool_name,
            "args": args,
        },
    }
    if artifact_dir is not None:
        payload["artifactDirectoryPath"] = artifact_dir
    if error is not None:
        payload["error"] = error
    return payload


def _stop_payload(
    cwd: str,
    artifact_dir: str | None = None,
    continuation_active: bool | None = False,
    termination_reason: str = "NO_TOOL_CALL",
    conversation_id: str = "conv-test-vqa",
) -> dict:
    payload: dict = {
        "conversationId": conversation_id,
        "workspacePaths": [cwd],
        "hookEventName": "Stop",
        "cwd": cwd,
        "executionNum": 1,
        "terminationReason": termination_reason,
        "fullyIdle": True,
    }
    if artifact_dir is not None:
        payload["artifactDirectoryPath"] = artifact_dir
    if continuation_active is not None:
        payload["continuationActive"] = continuation_active
    return payload


class TestBlockPcbTextPatchHook(unittest.TestCase):
    def test_denies_edit_file_on_kicad_pcb(self) -> None:
        payload = _pre_tool_payload(
            "edit_file",
            {"Path": "/workspace/board.kicad_pcb", "Target": "a", "Replacement": "b"},
        )
        proc, out = _run_hook(BLOCK_HOOK, payload)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(set(out.keys()).issubset(ALLOWED_PRE_TOOL_KEYS))
        self.assertEqual(out.get("decision"), "deny")
        reason = out.get("reason", "").lower()
        self.assertIn("pcbnew", reason)
        self.assertTrue(
            "layout" in reason or "generator" in reason or "script" in reason
        )

    def test_denies_write_file_on_kicad_pcb_various_path_keys(self) -> None:
        for key in ("Path", "path", "TargetFile", "file_path"):
            with self.subTest(arg_key=key):
                payload = _pre_tool_payload(
                    "write_file",
                    {
                        key: "/workspace/sub/my-board.kicad_pcb",
                        "Content": "(kicad_pcb)",
                    },
                )
                proc, out = _run_hook(BLOCK_HOOK, payload)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(out.get("decision"), "deny")
                self.assertTrue(set(out.keys()).issubset(ALLOWED_PRE_TOOL_KEYS))

    def test_allows_edit_and_write_on_kicad_sch(self) -> None:
        for tool in ("edit_file", "write_file"):
            with self.subTest(tool=tool):
                payload = _pre_tool_payload(
                    tool,
                    {"Path": "/workspace/board.kicad_sch", "Content": "(kicad_sch)"},
                )
                proc, out = _run_hook(BLOCK_HOOK, payload)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(out, {})

    def test_allows_edit_on_python_layout_script(self) -> None:
        payload = _pre_tool_payload(
            "edit_file",
            {"Path": "/workspace/scripts/layout_pcb.py"},
        )
        proc, out = _run_hook(BLOCK_HOOK, payload)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out, {})

    def test_denies_in_place_text_patchers_on_kicad_pcb(self) -> None:
        blocked_commands = [
            "sed -i '' 's/foo/bar/' board.kicad_pcb",
            "sed -i 's/foo/bar/' path/to/board.kicad_pcb",
            "sed --in-place 's/foo/bar/' board.kicad_pcb",
            "sed -Ei 's/foo/bar/' board.kicad_pcb",
            "perl -pi -e 's/foo/bar/' board.kicad_pcb",
            "perl -i.bak -pe 's/foo/bar/' board.kicad_pcb",
            "perl -p -i -e 's/foo/bar/' board.kicad_pcb",
            "echo patching && sed -i '' 's/a/b/' board.kicad_pcb",
        ]
        for cmd in blocked_commands:
            with self.subTest(cmd=cmd):
                payload = _pre_tool_payload("run_command", {"CommandLine": cmd})
                proc, out = _run_hook(BLOCK_HOOK, payload)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(out.get("decision"), "deny")
                self.assertTrue(set(out.keys()).issubset(ALLOWED_PRE_TOOL_KEYS))

    def test_allows_legitimate_commands_on_kicad_pcb_and_sed_on_sch(self) -> None:
        allowed_commands = [
            "python3 scripts/layout_pcb.py board.kicad_pcb",
            "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 scripts/route_pcb.py",
            "kicad-cli pcb drc board.kicad_pcb --format json",
            "sed -n '1,20p' board.kicad_pcb",
            "sed -i '' 's/old/new/' board.kicad_sch",
            "perl -pi -e 's/old/new/' board.kicad_sch",
            "git diff board.kicad_pcb",
        ]
        for cmd in allowed_commands:
            with self.subTest(cmd=cmd):
                payload = _pre_tool_payload("run_command", {"CommandLine": cmd})
                proc, out = _run_hook(BLOCK_HOOK, payload)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(out, {})

    def test_fails_open_on_malformed_stdin(self) -> None:
        proc, out = _run_hook(BLOCK_HOOK, "{not-valid-json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out, {})


class TestVisualQaGateHook(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name) / "ws"
        self.artifacts = Path(self.tmpdir.name) / "artifacts"
        self.workspace.mkdir()
        self.artifacts.mkdir()
        self.sch = self.workspace / "board.kicad_sch"
        self.pcb = self.workspace / "board.kicad_pcb"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _state_path(self) -> Path:
        return self.artifacts / "scratch" / "visual_qa_gate_state.json"

    def test_stop_allows_when_no_design_files_modified(self) -> None:
        # Existing untouched file in workspace must not trigger false positive.
        self.sch.write_text("(kicad_sch (version 20250114))\n", encoding="utf-8")
        proc, out = _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "git status"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out, {})

        proc, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out, {})

    def test_full_lifecycle_dirty_rendered_inspected(self) -> None:
        self.sch.write_text("(kicad_sch (version 20250114))\n", encoding="utf-8")

        # 1. Direct write_file marks schematic dirty.
        proc, out = _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out, {})
        self.assertTrue(self._state_path().exists())

        # Stop while dirty -> continue.
        proc, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(set(out.keys()).issubset(ALLOWED_STOP_KEYS))
        self.assertEqual(out.get("decision"), "continue")
        reason = out.get("reason", "")
        self.assertIn("board.kicad_sch", reason)
        self.assertIn("dirty", reason.lower())

        # 2. Reading a non-image file does not mark inspected.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

        # 3. Render command transitions dirty -> rendered.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {
                    "CommandLine": f"kicad-cli sch export pdf {self.sch} -o /tmp/board.pdf"
                },
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Still not inspected -> Stop returns continue.
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

        # 4. Bare PDF does NOT satisfy schematic Visual QA; zoomed crop PNG does.
        pdf_art = self.workspace / "board.pdf"
        pdf_art.write_bytes(b"%PDF-1.4\n")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(pdf_art)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

        crop_dir = self.artifacts / "crops" / "board"
        crop_dir.mkdir(parents=True, exist_ok=True)
        crop_png = crop_dir / "stage_01.png"
        crop_png.write_bytes(b"\x89PNG\r\n\x1a\n")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(crop_png)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

        # Subsequent read-only Q&A turn (zero tool calls) after normal inspection returns {}.
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

        # 5. Re-editing the schematic resets it back to dirty.
        self.sch.write_text(
            "(kicad_sch (version 20250114) (edited))\n", encoding="utf-8"
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "edit_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

    def test_run_command_modification_and_pcb_check_save_board(self) -> None:
        self.pcb.write_text("(kicad_pcb (version 20250114))\n", encoding="utf-8")

        # Establish baseline via an unrelated read_file.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(self.workspace / "scripts" / "layout_pcb.py")},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )

        # Simulate layout_pcb.py modifying board.kicad_pcb.
        self.pcb.write_text(
            "(kicad_pcb (version 20250114) (updated 1))\n", encoding="utf-8"
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "python3 scripts/layout_pcb.py"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

        # Simulate pcb_check.py running (--save-board also updates pcb file, AND renders it).
        self.pcb.write_text(
            "(kicad_pcb (version 20250114) (updated 2))\n", encoding="utf-8"
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {
                    "CommandLine": f"python3 .agents/skills/kicad-pcb-layout/scripts/pcb_check.py {self.pcb}"
                },
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Rendered, not yet inspected.
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

        # Inspect PNG render.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": "/tmp/kicad-visual-qa/board/3d_top.png"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_failed_render_command_does_not_mark_rendered(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Render fails with error on raw kicad-cli -> should remain dirty.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {
                    "CommandLine": f"kicad-cli sch export pdf {self.sch} -o /tmp/board.pdf"
                },
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
                error="exit status 1",
            ),
            ["--event", "post-tool"],
        )
        # Reading an image when state is still dirty (never rendered) must not mark inspected.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": "/tmp/stale.png"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

    def test_netlist_export_does_not_count_as_visual_render(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {
                    "CommandLine": f"kicad-cli sch export netlist {self.sch} -o /tmp/net.xml"
                },
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": "/tmp/other.png"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

    def test_stop_allows_when_continuation_active_is_true(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
                continuation_active=True,
            ),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_stop_defaults_continuation_active_to_false_when_omitted(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
                continuation_active=None,
            ),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

    def test_stop_allows_on_user_canceled_even_when_dirty(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
                termination_reason="USER_CANCELED",
            ),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_multiple_files_blocks_until_all_inspected(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        self.pcb.write_text("(kicad_pcb)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.pcb)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Render and inspect schematic only; PCB remains dirty.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": f"python3 sch_check.py {self.sch}"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        crop_dir = self.artifacts / "vqa" / "board"
        crop_dir.mkdir(parents=True, exist_ok=True)
        sch_crop = crop_dir / "stage_01.png"
        sch_crop.write_bytes(b"\x89PNG\r\n\x1a\n")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(sch_crop)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")
        self.assertIn("board.kicad_pcb", out.get("reason", ""))
        self.assertNotIn("board.kicad_sch", out.get("reason", ""))

        # Now render and inspect PCB via visual_qa.py.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": f"python3 visual_qa.py pcb {self.pcb}"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        pcb_img = crop_dir / "3d_top.jpg"
        pcb_img.write_bytes(b"\xff\xd8\xff")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(pcb_img)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_render_command_variants(self) -> None:
        cases = [
            (".kicad_sch", "kicad-cli sch export svg board.kicad_sch", "stage_01.png"),
            (
                ".kicad_sch",
                "python3 .agents/skills/kicad-schematic-author/scripts/sch_check.py board.kicad_sch",
                "tile_r1c1.png",
            ),
            (
                ".kicad_sch",
                "python3 .agents/skills/kicad-visual-qa/scripts/visual_qa.py sch board.kicad_sch",
                "dense_u1.png",
            ),
            (
                ".kicad_pcb",
                "kicad-cli pcb render board.kicad_pcb -o /tmp/top.png",
                "top.png",
            ),
            (
                ".kicad_pcb",
                "kicad-cli pcb export svg board.kicad_pcb -o /tmp/top.svg",
                "top.svg",
            ),
            (
                ".kicad_pcb",
                "kicad-cli pcb export pdf board.kicad_pcb -o /tmp/top.pdf",
                "top.pdf",
            ),
            (
                ".kicad_pcb",
                "python3 .agents/skills/kicad-visual-qa/scripts/visual_qa.py pcb board.kicad_pcb",
                "3d_top.png",
            ),
            (
                ".kicad_pcb",
                "python3 .agents/skills/eurorack-module/scripts/gen_panel.py panel.json --out board.kicad_pcb --svg-out preview.svg",
                "preview.svg",
            ),
        ]
        for idx, (ext, cmd, art_name) in enumerate(cases):
            with self.subTest(cmd=cmd):
                art = self.artifacts / f"case_{idx}"
                art.mkdir()
                target = self.sch if ext == ".kicad_sch" else self.pcb
                target.write_text(f"(design {idx})\n", encoding="utf-8")
                _run_hook(
                    VISUAL_QA_HOOK,
                    _post_tool_payload(
                        "write_file",
                        {"Path": str(target)},
                        cwd=str(self.workspace),
                        artifact_dir=str(art),
                    ),
                    ["--event", "post-tool"],
                )
                _run_hook(
                    VISUAL_QA_HOOK,
                    _post_tool_payload(
                        "run_command",
                        {"CommandLine": cmd},
                        cwd=str(self.workspace),
                        artifact_dir=str(art),
                    ),
                    ["--event", "post-tool"],
                )
                render_file = art / "board" / art_name
                render_file.parent.mkdir(parents=True, exist_ok=True)
                render_file.write_bytes(b"render-bytes")
                _run_hook(
                    VISUAL_QA_HOOK,
                    _post_tool_payload(
                        "read_file",
                        {"Path": str(render_file)},
                        cwd=str(self.workspace),
                        artifact_dir=str(art),
                    ),
                    ["--event", "post-tool"],
                )
                _, out = _run_hook(
                    VISUAL_QA_HOOK,
                    _stop_payload(cwd=str(self.workspace), artifact_dir=str(art)),
                    ["--event", "stop"],
                )
                self.assertEqual(out, {})

    def test_fallback_to_tmp_when_artifact_directory_absent(self) -> None:
        conv_id = f"conv-fallback-{os.getpid()}-{time.time_ns()}"
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        try:
            _run_hook(
                VISUAL_QA_HOOK,
                _post_tool_payload(
                    "write_file",
                    {"Path": str(self.sch)},
                    cwd=str(self.workspace),
                    artifact_dir=None,
                    conversation_id=conv_id,
                ),
                ["--event", "post-tool"],
            )
            _, out = _run_hook(
                VISUAL_QA_HOOK,
                _stop_payload(
                    cwd=str(self.workspace),
                    artifact_dir=None,
                    conversation_id=conv_id,
                ),
                ["--event", "stop"],
            )
            self.assertEqual(out.get("decision"), "continue")
        finally:
            fallback_file = (
                Path(tempfile.gettempdir()) / f"visual_qa_gate_{conv_id}.json"
            )
            if fallback_file.exists():
                fallback_file.unlink()

    def test_stop_clears_pending_files_on_allow_for_subsequent_qa_turns(self) -> None:
        self.sch.write_text("(kicad_sch (version 20250114))\n", encoding="utf-8")
        for case_name, stop_kwargs in (
            ("continuation_active", {"continuation_active": True}),
            ("user_canceled", {"termination_reason": "USER_CANCELED"}),
            ("error", {"termination_reason": "ERROR"}),
        ):
            with self.subTest(case=case_name):
                art = self.artifacts / f"qa_{case_name}"
                art.mkdir()
                _run_hook(
                    VISUAL_QA_HOOK,
                    _post_tool_payload(
                        "write_file",
                        {"Path": str(self.sch)},
                        cwd=str(self.workspace),
                        artifact_dir=str(art),
                    ),
                    ["--event", "post-tool"],
                )
                # First stop allows turn to end and must clear pending files.
                _, out1 = _run_hook(
                    VISUAL_QA_HOOK,
                    _stop_payload(
                        cwd=str(self.workspace), artifact_dir=str(art), **stop_kwargs
                    ),
                    ["--event", "stop"],
                )
                self.assertEqual(out1, {})

                # State preserves baseline SHA-256 while clearing pending files.
                state_data = json.loads(
                    (art / "scratch" / "visual_qa_gate_state.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(state_data["files"], {})
                self.assertIn(os.path.realpath(str(self.sch)), state_data["baseline"])

                # Subsequent read-only Q&A turn (zero tool calls) must return {}.
                _, out2 = _run_hook(
                    VISUAL_QA_HOOK,
                    _stop_payload(
                        cwd=str(self.workspace),
                        artifact_dir=str(art),
                        continuation_active=False,
                        termination_reason="NO_TOOL_CALL",
                    ),
                    ["--event", "stop"],
                )
                self.assertEqual(out2, {})

    def test_stop_reason_lists_every_blocking_file_and_status(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        self.pcb.write_text("(kicad_pcb)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.pcb)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": f"python3 sch_check.py {self.sch}"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")
        reason = out.get("reason", "")
        self.assertIn("board.kicad_sch", reason)
        self.assertIn("rendered", reason.lower())
        self.assertIn("zoomed crop", reason.lower())
        self.assertIn("board.kicad_pcb", reason)
        self.assertIn("dirty", reason.lower())

    def test_parallel_post_tool_calls_do_not_clobber_state(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        self.pcb.write_text("(kicad_pcb)\n", encoding="utf-8")
        # Establish baseline first.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "git status"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Launch four parallel write_file PostToolUse processes for distinct design files.
        design_files = [self.workspace / f"board_{i}.kicad_sch" for i in range(4)]
        for df in design_files:
            df.write_text(f"(kicad_sch {df.name})\n", encoding="utf-8")
        # Establish baseline first so only direct write_file calls mark them dirty.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "git status"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        procs = []
        for df in design_files:
            payload_str = json.dumps(
                _post_tool_payload(
                    "write_file",
                    {"Path": str(df)},
                    cwd=str(self.workspace),
                    artifact_dir=str(self.artifacts),
                )
            )
            proc = subprocess.Popen(
                [sys.executable, str(VISUAL_QA_HOOK), "--event", "post-tool"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=str(AGENTS_DIR),
            )
            assert proc.stdin is not None
            proc.stdin.write(payload_str)
            proc.stdin.close()
            procs.append(proc)
        for proc in procs:
            proc.wait(timeout=5)
            err = proc.stderr.read() if proc.stderr is not None else ""
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()
            self.assertEqual(proc.returncode, 0, err)
        state_data = json.loads(self._state_path().read_text(encoding="utf-8"))
        for df in design_files:
            self.assertIn(os.path.realpath(str(df)), state_data["files"])

    def test_unchanged_sha256_with_bumped_mtime_does_not_mark_dirty(self) -> None:
        self.sch.write_text("(kicad_sch (version 20250114))\n", encoding="utf-8")
        # Establish baseline.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "git status"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Bump mtime without changing content.
        st = self.sch.stat()
        os.utime(self.sch, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "python3 scripts/gen_sch.py"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})
        state_data = json.loads(self._state_path().read_text(encoding="utf-8"))
        self.assertEqual(
            state_data["baseline"][os.path.realpath(str(self.sch))]["mtimeNs"],
            self.sch.stat().st_mtime_ns,
        )

    def test_ignores_backups_and_history_dirs_and_prunes_deleted_files(self) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        # Establish baseline.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "git status"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Create files inside *-backups and .history directories -> must be ignored.
        backup_dir = self.workspace / "envelope_follower-backups"
        history_dir = self.workspace / ".history"
        backup_dir.mkdir()
        history_dir.mkdir()
        (backup_dir / "old.kicad_sch").write_text(
            "(kicad_sch backup)\n", encoding="utf-8"
        )
        (history_dir / "hist.kicad_pcb").write_text(
            "(kicad_pcb hist)\n", encoding="utf-8"
        )

        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "echo scan"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

        # Mark self.sch dirty, then delete it -> next scan must prune it from files and baseline.
        self.sch.write_text("(kicad_sch modified)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        self.sch.unlink()
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "rm board.kicad_sch"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        state_data = json.loads(self._state_path().read_text(encoding="utf-8"))
        self.assertNotIn(os.path.realpath(str(self.sch)), state_data["files"])
        self.assertNotIn(os.path.realpath(str(self.sch)), state_data["baseline"])
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_nonzero_check_and_chained_commands_transition_to_inspected(self) -> None:
        self.sch.write_text("(kicad_sch v1)\n", encoding="utf-8")
        # Establish baseline.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": "git status"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Chained generator + sch_check.py that exits non-zero (e.g. ERC warning under --strict).
        self.sch.write_text("(kicad_sch v2)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {
                    "CommandLine": f"python3 scripts/gen_sch.py && python3 sch_check.py {self.sch} --strict"
                },
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
                error="exit status 1",
            ),
            ["--event", "post-tool"],
        )
        state_data = json.loads(self._state_path().read_text(encoding="utf-8"))
        self.assertEqual(
            state_data["files"][os.path.realpath(str(self.sch))]["status"], "rendered"
        )

        # Inspect fresh zoomed crop PNG -> clears to inspected.
        crop_dir = self.artifacts / "board"
        crop_dir.mkdir(parents=True, exist_ok=True)
        crop_png = crop_dir / "stage_01.png"
        crop_png.write_bytes(b"\x89PNG\r\n\x1a\n")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(crop_png)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_schematic_rejects_full_sheet_and_stale_crops_accepts_fresh_zoomed_crop(
        self,
    ) -> None:
        self.sch.write_text("(kicad_sch)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.sch)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "run_command",
                {"CommandLine": f"python3 sch_check.py {self.sch}"},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )

        crop_dir = self.artifacts / "vqa" / "board"
        crop_dir.mkdir(parents=True, exist_ok=True)
        pdf_f = crop_dir / "board.pdf"
        full_sheet = crop_dir / "full_sheet.png"
        full_short = crop_dir / "full.png"
        manifest_full = crop_dir / "overview.png"
        stale_crop = crop_dir / "stage_01.png"
        fresh_crop = crop_dir / "dense_u1.png"

        for f in (pdf_f, full_sheet, full_short, manifest_full, stale_crop):
            f.write_bytes(b"data")
        # Mark overview.png as kind == "full_sheet" in sibling manifest.json.
        (crop_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "mode": "sch",
                    "source": str(self.sch),
                    "images": [
                        {
                            "name": "overview",
                            "kind": "full_sheet",
                            "path": str(manifest_full),
                        },
                        {
                            "name": "dense_u1",
                            "kind": "dense_pin",
                            "path": str(fresh_crop),
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        # Backdate stale_crop by 60 seconds so it is older than dirtyAt.
        old_ts = time.time() - 60.0
        os.utime(stale_crop, (old_ts, old_ts))

        for rejected in (pdf_f, full_sheet, full_short, manifest_full, stale_crop):
            with self.subTest(rejected=rejected.name):
                _run_hook(
                    VISUAL_QA_HOOK,
                    _post_tool_payload(
                        "read_file",
                        {"Path": str(rejected)},
                        cwd=str(self.workspace),
                        artifact_dir=str(self.artifacts),
                    ),
                    ["--event", "post-tool"],
                )
                _, out = _run_hook(
                    VISUAL_QA_HOOK,
                    _stop_payload(
                        cwd=str(self.workspace), artifact_dir=str(self.artifacts)
                    ),
                    ["--event", "stop"],
                )
                self.assertEqual(out.get("decision"), "continue")

        # Fresh zoomed crop PNG clears the schematic.
        fresh_crop.write_bytes(b"\x89PNG\r\n\x1a\n")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(fresh_crop)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_timestamp_verified_read_clears_dirty_directly_without_render_command(
        self,
    ) -> None:
        self.pcb.write_text("(kicad_pcb)\n", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(self.pcb)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        # Without any intermediate render command, reading a fresh matching SVG clears dirty -> inspected.
        panel_svg = self.workspace / "board-panel.svg"
        panel_svg.write_text("<svg/>", encoding="utf-8")
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(panel_svg)},
                cwd=str(self.workspace),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})

    def test_symlink_normalization_matches_workspace_manifest_and_clearing(
        self,
    ) -> None:
        # Simulate macOS /tmp <-> /private/tmp symlink mismatch across workspace, manifest, and read_file.
        link_ws = Path(self.tmpdir.name) / "ws_link"
        os.symlink(self.workspace, link_ws)

        real_out = Path(self.tmpdir.name) / "renders_real"
        real_out.mkdir()
        link_out = Path(self.tmpdir.name) / "renders_link"
        os.symlink(real_out, link_out)

        self.sch.write_text("(kicad_sch (version 20250114))\n", encoding="utf-8")
        link_sch = link_ws / "board.kicad_sch"

        # 1. Write via symlinked path -> stored under canonical realpath.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "write_file",
                {"Path": str(link_sch)},
                cwd=str(link_ws),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        state_data = json.loads(self._state_path().read_text(encoding="utf-8"))
        real_sch_key = os.path.realpath(str(self.sch))
        self.assertIn(real_sch_key, state_data["files"])
        self.assertEqual(len(state_data["files"]), 1)

        # 2. Manifest uses canonical realpaths while read_file uses symlinked paths.
        full_img = real_out / "overview.png"
        crop_img = real_out / "stage_01.png"
        full_img.write_bytes(b"\x89PNG\r\n\x1a\n")
        crop_img.write_bytes(b"\x89PNG\r\n\x1a\n")
        (real_out / "manifest.json").write_text(
            json.dumps(
                {
                    "mode": "sch",
                    "source": real_sch_key,
                    "images": [
                        {
                            "name": "overview",
                            "kind": "full_sheet",
                            "path": os.path.realpath(str(full_img)),
                        },
                        {
                            "name": "stage_01",
                            "kind": "stage",
                            "path": os.path.realpath(str(crop_img)),
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

        # Reading full_sheet via symlink path is still rejected by manifest kind check.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(link_out / "overview.png")},
                cwd=str(link_ws),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out.get("decision"), "continue")

        # Reading zoomed crop via symlink path matches manifest realpath and clears pending state.
        _run_hook(
            VISUAL_QA_HOOK,
            _post_tool_payload(
                "read_file",
                {"Path": str(link_out / "stage_01.png")},
                cwd=str(link_ws),
                artifact_dir=str(self.artifacts),
            ),
            ["--event", "post-tool"],
        )
        _, out = _run_hook(
            VISUAL_QA_HOOK,
            _stop_payload(cwd=str(self.workspace), artifact_dir=str(self.artifacts)),
            ["--event", "stop"],
        )
        self.assertEqual(out, {})


class TestHooksSchemaAndConstraints(unittest.TestCase):
    def test_hooks_json_matches_antigravity_schema_and_scripts_exist(self) -> None:
        self.assertTrue(HOOKS_JSON.exists(), f"Missing {HOOKS_JSON}")
        config = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        self.assertIsInstance(config, dict)
        self.assertGreaterEqual(len(config), 2)

        valid_events = {
            "SessionStart",
            "PreToolUse",
            "PostToolUse",
            "PreInvocation",
            "PostInvocation",
            "Stop",
        }
        grouped_events = {"PreToolUse", "PostToolUse"}
        flat_events = {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}

        seen_commands: list[str] = []
        for hook_name, spec in config.items():
            self.assertIsInstance(hook_name, str)
            self.assertIsInstance(spec, dict)
            for key, value in spec.items():
                if key == "enabled":
                    self.assertIsInstance(value, bool)
                    continue
                self.assertIn(key, valid_events, f"Unknown event {key} in {hook_name}")
                self.assertIsInstance(value, list)
                if key in grouped_events:
                    for group in value:
                        self.assertIsInstance(group, dict)
                        self.assertIn("matcher", group)
                        self.assertIn("hooks", group)
                        self.assertIsInstance(group["matcher"], str)
                        self.assertIsInstance(group["hooks"], list)
                        for handler in group["hooks"]:
                            self._assert_handler(handler)
                            seen_commands.append(handler["command"])
                elif key in flat_events:
                    for handler in value:
                        self._assert_handler(handler)
                        seen_commands.append(handler["command"])

        # Verify both hook scripts are wired and executable from .agents/ CWD.
        self.assertTrue(
            any("block_pcb_text_patch.py" in c for c in seen_commands),
            "block_pcb_text_patch.py not registered in hooks.json",
        )
        self.assertTrue(
            any(
                "visual_qa_gate.py" in c and "--event post-tool" in c
                for c in seen_commands
            ),
            "visual_qa_gate.py --event post-tool not registered in hooks.json",
        )
        self.assertTrue(
            any(
                "visual_qa_gate.py" in c and "--event stop" in c for c in seen_commands
            ),
            "visual_qa_gate.py --event stop not registered in hooks.json",
        )

        # Execute each configured command from AGENTS_DIR (per docs/hooks.md CWD contract).
        for cmd in seen_commands:
            parts = shlex.split(cmd)
            # Replace python3 with current interpreter for KICAD_PYTHON test parity.
            if parts[0] == "python3":
                parts[0] = sys.executable
            script_path = (AGENTS_DIR / parts[1]).resolve()
            self.assertTrue(
                script_path.exists(),
                f"Hook command {cmd!r} targets missing script {script_path}",
            )
            proc = subprocess.run(
                parts,
                check=False,
                input="{}",
                text=True,
                capture_output=True,
                cwd=str(AGENTS_DIR),
                timeout=5,
            )
            self.assertEqual(
                proc.returncode, 0, f"Command {cmd!r} failed: {proc.stderr}"
            )
            self.assertIsInstance(json.loads(proc.stdout), dict)

    def _assert_handler(self, handler: dict) -> None:
        self.assertIsInstance(handler, dict)
        self.assertIn("command", handler)
        self.assertIsInstance(handler["command"], str)
        if "type" in handler:
            self.assertEqual(handler["type"], "command")
        if "timeout" in handler:
            self.assertIsInstance(handler["timeout"], int)
            self.assertGreater(handler["timeout"], 0)

    def test_hook_scripts_are_self_contained_stdlib_only(self) -> None:
        for script in (BLOCK_HOOK, VISUAL_QA_HOOK):
            with self.subTest(script=script.name):
                self.assertTrue(script.exists(), f"Missing {script}")
                source = script.read_text(encoding="utf-8")
                self.assertIn("from __future__ import annotations", source)
                tree = ast.parse(source, filename=str(script))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            top = alias.name.split(".")[0]
                            self.assertNotEqual(top, "kicad_hw")
                            self.assertIn(
                                top,
                                ALLOWED_STDLIB_MODULES,
                                f"Disallowed import {alias.name!r} in {script.name}",
                            )
                    elif isinstance(node, ast.ImportFrom):
                        self.assertEqual(
                            node.level, 0, f"Relative import in {script.name}"
                        )
                        top = (node.module or "").split(".")[0]
                        self.assertNotEqual(top, "kicad_hw")
                        self.assertIn(
                            top,
                            ALLOWED_STDLIB_MODULES,
                            f"Disallowed import {node.module!r} in {script.name}",
                        )

    def test_hook_execution_latency_under_50ms(self) -> None:
        # Measure median subprocess latency across 3 runs (warm OS page cache).
        payload = json.dumps(
            _pre_tool_payload("edit_file", {"Path": "/tmp/a.kicad_sch"})
        )
        for script, extra in ((BLOCK_HOOK, []), (VISUAL_QA_HOOK, ["--event", "stop"])):
            with self.subTest(script=script.name):
                timings_ms: list[float] = []
                for _ in range(3):
                    t0 = time.perf_counter()
                    proc = subprocess.run(
                        [sys.executable, str(script)] + extra,
                        check=False,
                        input=payload,
                        text=True,
                        capture_output=True,
                        cwd=str(AGENTS_DIR),
                        timeout=5,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    self.assertEqual(proc.returncode, 0)
                    timings_ms.append(elapsed_ms)
                timings_ms.sort()
                median_ms = timings_ms[1]
                self.assertLess(
                    median_ms,
                    50.0,
                    f"{script.name} median latency {median_ms:.1f} ms exceeded 50 ms (runs: {timings_ms})",
                )


if __name__ == "__main__":
    unittest.main()
