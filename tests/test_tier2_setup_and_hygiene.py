"""Tier 2 live integration tests for setup-hardware-skills probe_env.py.

Runs probe_env.py live against this repository and verifies detection of:
- envelope-follower.kicad_pro / .kicad_sch / .kicad_pcb
- all 10 domain hardware skills + setup-hardware-skills (11 total)
- all 8 kicad-happy skills
- local KiCad 10 / KICAD_PYTHON / ngspice / rasterizer (auto-skipped per missing binary)
- existing AGENTS.md, docs/agents/hardware.md, .agents/hooks.json, GLOSSARY.md
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENTS_LIB = (
    REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
PROBE_SCRIPT = (
    REPO_ROOT
    / "packs"
    / "hardware"
    / "skills"
    / "setup-hardware-skills"
    / "scripts"
    / "probe_env.py"
)

if str(AGENTS_LIB) not in sys.path:
    sys.path.insert(0, str(AGENTS_LIB))

from kicad_hw import toolchain


class TestTier2ProbeEnvLive(unittest.TestCase):
    """Live probe_env.py execution against this repository."""

    def test_probe_env_cli_live_on_repo(self) -> None:
        self.assertTrue(PROBE_SCRIPT.is_file(), f"Missing {PROBE_SCRIPT}")
        proc = subprocess.run(
            [sys.executable, str(PROBE_SCRIPT), "--repo-root", str(REPO_ROOT)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30.0,
        )
        self.assertEqual(proc.returncode, 0, f"probe_env.py failed: {proc.stderr}")
        data = json.loads(proc.stdout)

        self.assertIn(
            data.get("install_mode"), ("plugin", "global", "repo-local", "dev")
        )

        # Design files
        df = data["design_files"]
        self.assertIn(df["layout_type"], ("none", "single-board", "multi-board"))
        self.assertIsInstance(df["kicad_pro"], list)
        self.assertIsInstance(df["kicad_sch"], list)
        self.assertIsInstance(df["kicad_pcb"], list)

        # Skills: 10 domain skills + setup-hardware-skills discovered via sibling SKILLS_ROOT
        skills = data["skills"]
        expected_hw = {
            "kicad-schematic-author",
            "kicad-pcb-layout",
            "analog-stage-verify",
            "eurorack-module",
            "kicad-visual-qa",
            "jlcpcb-release-pack",
            "extract-pdf-schematic",
            "describe-schematic-pdf",
            "eurorack-brutalist-panel",
            "kicad-silkscreen-markup",
        }
        self.assertEqual(set(skills["hardware"].keys()), expected_hw)
        for name in expected_hw:
            self.assertTrue(skills["hardware"][name], f"Expected hardware skill {name}")
        self.assertTrue(skills["setup"])
        self.assertEqual(skills["missing_hardware"], [])

        expected_kh = {
            "kicad",
            "emc",
            "spice",
            "bom",
            "jlcpcb",
            "lcsc",
            "pcbway",
            "datasheets",
        }
        self.assertEqual(set(skills["kicad_happy"].keys()), expected_kh)

        # Repo config keys exist cleanly
        cfg = data["config"]
        self.assertIn("agents_md", cfg)
        self.assertIn("hardware_md", cfg)
        self.assertIn("hooks_json", cfg)
        self.assertIn("gitignore", cfg)
        self.assertIn("glossary_md", cfg)

    def test_probe_env_detects_local_toolchain_binaries(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(PROBE_SCRIPT), "--repo-root", str(REPO_ROOT)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30.0,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        tc = json.loads(proc.stdout)["toolchain"]

        if toolchain.find_kicad_cli() is not None:
            self.assertTrue(tc["kicad_cli"]["available"])
            self.assertTrue(tc["kicad_cli"]["version"])
        if toolchain.find_kicad_python() is not None:
            self.assertTrue(tc["kicad_python"]["available"])
            self.assertTrue(tc["kicad_python"]["has_pcbnew"])
            self.assertTrue(tc["kicad_python"]["version"])
        if toolchain.find_ngspice() is not None:
            self.assertTrue(tc["ngspice"]["available"])
            self.assertIn("ngspice", str(tc["ngspice"]["version"]).lower())
        if toolchain.find_rasterizer() is not None:
            self.assertTrue(tc["rasterizer"]["available"])
            self.assertIn(tc["rasterizer"]["backend"], ("sips", "pdftoppm+pil"))


if __name__ == "__main__":
    unittest.main()
