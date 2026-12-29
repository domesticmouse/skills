"""Tier 2 live toolchain & read-only envelope-follower integration tests for kicad_hw."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_AGENTS_LIB = str(
    Path(__file__).resolve().parents[1]
    / "packs"
    / "hardware"
    / "skills"
    / "setup-hardware-skills"
    / "scripts"
)
if _AGENTS_LIB not in sys.path:
    sys.path.insert(0, _AGENTS_LIB)

REPO_ROOT = Path(__file__).resolve().parents[1]
EF_SCH = REPO_ROOT / "envelope-follower.kicad_sch"
EF_PRO = REPO_ROOT / "envelope-follower.kicad_pro"


class TestTier2ToolchainAndBenchmarks(unittest.TestCase):
    def test_kicad_cli_version_and_stderr_separation(self) -> None:
        from kicad_hw import toolchain

        cli = toolchain.find_kicad_cli()
        if cli is None:
            self.skipTest("kicad-cli not available")

        res = toolchain.run_kicad_cli(["--version"], check=True)
        self.assertEqual(res.returncode, 0)
        self.assertTrue(res.stdout.strip())
        # Benign macOS wx/fontconfig warnings must not pollute cleaned stderr
        self.assertNotIn("couldn't be created (error 17: File exists)", res.stderr)
        self.assertNotIn("Fontconfig warning:", res.stderr)

    def test_kicad_python_imports_pcbnew(self) -> None:
        from kicad_hw import toolchain

        kpy = toolchain.find_kicad_python()
        if kpy is None:
            self.skipTest("KICAD_PYTHON with pcbnew not available")

        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe_pcbnew.py"
            probe.write_text(
                "import pcbnew\nprint(pcbnew.Version())\n", encoding="utf-8"
            )
            res = toolchain.run_kicad_python(probe, check=True)
            self.assertEqual(res.returncode, 0)
            self.assertTrue(res.stdout.strip())

    def test_find_ngspice_and_kicad_happy_scripts(self) -> None:
        from kicad_hw import toolchain

        ngspice = toolchain.find_ngspice()
        if ngspice is None:
            self.skipTest("ngspice not available")
        self.assertTrue(ngspice.exists())

        analyze_sch = toolchain.find_kicad_happy_script("kicad", "analyze_schematic.py")
        if analyze_sch is None:
            self.skipTest("kicad-happy kicad skill not installed")
        self.assertTrue(analyze_sch.is_file())

    def test_export_netlist_envelope_follower_readonly(self) -> None:
        from kicad_hw import netlist, toolchain

        if toolchain.find_kicad_cli() is None:
            self.skipTest("kicad-cli not available")
        if not EF_SCH.is_file():
            self.skipTest("envelope-follower.kicad_sch not present")

        nl = netlist.export_netlist(EF_SCH)
        self.assertIn("U1", nl.components)
        self.assertIn("U2", nl.components)
        self.assertIn("C1", nl.components)

        u1 = nl.components["U1"]
        self.assertEqual(u1.value, "TL074H")
        self.assertEqual(u1.footprint, "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm")
        self.assertEqual(u1.properties.get("LCSC"), "C2878713")
        # Multi-unit IC pins resolved across units (power pin 4, output pin 1, etc.)
        self.assertIn("4", u1.pins)
        self.assertIn("11", u1.pins)
        self.assertGreaterEqual(len(u1.pins), 10)
        self.assertGreater(len(nl.nets), 10)

    def test_read_envelope_follower_kicad_pro_readonly(self) -> None:
        from kicad_hw import fab_presets

        if not EF_PRO.is_file():
            self.skipTest("envelope-follower.kicad_pro not present")

        rules = fab_presets.read_kicad_pro_rules(EF_PRO)
        self.assertIsNotNone(rules.min_track_width_mm)
        self.assertIsNotNone(rules.min_clearance_mm)
        self.assertIsNotNone(rules.min_via_diameter_mm)
        self.assertIsNotNone(rules.default_via_diameter_mm)
        self.assertIn("Default", rules.net_classes)


if __name__ == "__main__":
    unittest.main()
