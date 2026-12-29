"""Tier 2 live toolchain & read-only envelope-follower integration tests for kicad-visual-qa."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_AGENTS_LIB = str(
    REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
_SKILL_SCRIPTS = str(
    REPO_ROOT / "packs" / "hardware" / "skills" / "kicad-visual-qa" / "scripts"
)
for _p in (_AGENTS_LIB, _SKILL_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCRIPT = (
    REPO_ROOT
    / "packs"
    / "hardware"
    / "skills"
    / "kicad-visual-qa"
    / "scripts"
    / "visual_qa.py"
)
EF_SCH = REPO_ROOT / "envelope-follower.kicad_sch"
EF_PCB = REPO_ROOT / "envelope-follower.kicad_pcb"


def _git_status_porcelain() -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout


def _assert_valid_png(tc: unittest.TestCase, path: Path) -> None:
    tc.assertTrue(path.is_file(), f"Missing PNG: {path}")
    data = path.read_bytes()
    tc.assertGreater(len(data), 100, f"PNG too small: {path}")
    tc.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {path}")


class TestTier2VisualQA(unittest.TestCase):
    def _require_toolchain(self) -> None:
        from kicad_hw import toolchain

        if toolchain.find_kicad_cli() is None:
            self.skipTest("kicad-cli not available")
        if toolchain.find_rasterizer() is None:
            self.skipTest("No PDF rasterizer (sips or pdftoppm+PIL) available")

    def test_sch_visual_qa_envelope_follower_default_dir_readonly(self) -> None:
        self._require_toolchain()
        if not EF_SCH.is_file():
            self.skipTest("envelope-follower.kicad_sch not present")

        import visual_qa

        before_status = _git_status_porcelain()
        default_dir = visual_qa.default_out_dir(EF_SCH)
        if default_dir.exists():
            shutil.rmtree(default_dir)

        try:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "sch", str(EF_SCH)],
                check=False,
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(
                proc.returncode, 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"
            )

            printed_paths = [
                Path(line.strip()) for line in proc.stdout.splitlines() if line.strip()
            ]
            self.assertGreaterEqual(len(printed_paths), 3)
            for p in printed_paths:
                self.assertTrue(p.is_absolute(), f"Expected absolute path, got {p}")
                self.assertEqual(p.parent.resolve(), default_dir.resolve())
                _assert_valid_png(self, p)

            manifest_path = default_dir / "manifest.json"
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["mode"], "sch")
            names = {img["name"] for img in manifest["images"]}
            self.assertIn("full_sheet", names)
            self.assertIn("stage_01", names)
            self.assertIn("dense_j4", names)

            self.assertEqual(_git_status_porcelain(), before_status)
        finally:
            if default_dir.exists():
                shutil.rmtree(default_dir)

    def test_sch_visual_qa_autodetect_ref_override(self) -> None:
        self._require_toolchain()
        if not EF_SCH.is_file():
            self.skipTest("envelope-follower.kicad_sch not present")

        with tempfile.TemporaryDirectory(prefix="vqa_sch_ref_") as tmp:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    str(EF_SCH),
                    "--out-dir",
                    tmp,
                    "--ref",
                    "J4",
                ],
                check=False,
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, f"stderr:\n{proc.stderr}")
            manifest = json.loads(
                (Path(tmp) / "manifest.json").read_text(encoding="utf-8")
            )
            names = [img["name"] for img in manifest["images"]]
            self.assertEqual(names, ["full_sheet", "ref_j4"])
            for img in manifest["images"]:
                _assert_valid_png(self, Path(img["path"]))

    def test_pcb_visual_qa_6view_pack_and_zoom_ref(self) -> None:
        self._require_toolchain()
        if not EF_PCB.is_file():
            self.skipTest("envelope-follower.kicad_pcb not present")

        import visual_qa

        before_status = _git_status_porcelain()
        default_dir = visual_qa.default_out_dir(EF_PCB)
        if default_dir.exists():
            shutil.rmtree(default_dir)

        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "pcb",
                    str(EF_PCB),
                    "--zoom-ref",
                    "J1,U1",
                    "--quality",
                    "basic",
                ],
                check=False,
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(
                proc.returncode, 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"
            )

            expected = {
                "2d_front_copper_keepout",
                "2d_back_copper_keepout",
                "2d_front_silk_assembly",
                "2d_back_silk_assembly",
                "3d_top",
                "3d_bottom",
                "zoom_j1",
                "zoom_u1",
            }
            manifest_path = default_dir / "manifest.json"
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["mode"], "pcb")
            names = {img["name"] for img in manifest["images"]}
            self.assertEqual(names, expected)

            for img in manifest["images"]:
                p = Path(img["path"])
                self.assertTrue(p.is_absolute())
                _assert_valid_png(self, p)
                self.assertGreater(img["width_px"], 50)
                self.assertGreater(img["height_px"], 50)

            printed_paths = [
                Path(line.strip()) for line in proc.stdout.splitlines() if line.strip()
            ]
            self.assertEqual(len(printed_paths), len(expected))
            self.assertEqual(_git_status_porcelain(), before_status)
        finally:
            if default_dir.exists():
                shutil.rmtree(default_dir)


if __name__ == "__main__":
    unittest.main()
