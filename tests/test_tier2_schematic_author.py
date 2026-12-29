"""Tier 2 live KiCad 10 round-trip tests for the kicad-schematic-author skill.

Auto-skips if kicad-cli or KiCad 10 symbol libraries are unavailable.
Runs under both system python3 and KICAD_PYTHON.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_AGENTS_LIB = str(
    REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
SCRIPTS_DIR = (
    REPO_ROOT / "packs" / "hardware" / "skills" / "kicad-schematic-author" / "scripts"
)
for _p in (_AGENTS_LIB, str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class TestTier2SchematicAuthorRoundTrip(unittest.TestCase):
    def _require_kicad_toolchain(self) -> None:
        import kicad_sch_builder as ksb
        from kicad_hw import toolchain

        if toolchain.find_kicad_cli() is None:
            self.skipTest("kicad-cli not available")
        try:
            ksb.resolve_symbol_library("Device")
        except FileNotFoundError:
            self.skipTest("KiCad 10 symbol libraries not available")

    def test_live_inspect_tl074_extends_chain(self) -> None:
        self._require_kicad_toolchain()
        import kicad_sch_builder as ksb

        sym = ksb.inspect_symbol("Amplifier_Operational:TL074")
        self.assertEqual(sym.lib_id, "Amplifier_Operational:TL074")
        self.assertGreaterEqual(len(sym.units), 5)
        u1_pins = {p.number for p in sym.pins_for_unit(1)}
        self.assertEqual(u1_pins, {"1", "2", "3"})
        u5_pins = {p.number for p in sym.pins_for_unit(5)}
        self.assertEqual(u5_pins, {"4", "11"})

    def test_synthetic_schematic_passes_sch_check_and_renders_pdf(self) -> None:
        self._require_kicad_toolchain()
        import kicad_sch_builder as ksb

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sch_path = tmp_dir / "divider.kicad_sch"
            out_dir = tmp_dir / "check_out"

            r_part = ksb.PartSpec(
                footprint="Resistor_SMD:R_0603_1608Metric",
                mpn="RC0603FR-0710KL",
                manufacturer="YAGEO",
                lcsc="C25804",
                feeder_class="basic",
            )
            b = ksb.SchematicBuilder(
                "divider",
                title="Synthetic Voltage Divider",
                rev="1.0",
                date="2026-12-21",
                paper="A4",
            )
            # Simple ERC-clean voltage divider: +5V -> R1 -> MID -> R2 -> GND, with PWR_FLAG on +5V and GND
            r1 = b.add_symbol("Device:R", "R1", "10k", 101.6, 63.5, rot=0, part=r_part)
            r2 = b.add_symbol("Device:R", "R2", "10k", 101.6, 81.28, rot=0, part=r_part)

            p_vcc = b.add_power("power:+5V", 101.6, 53.34)
            p_gnd = b.add_power("power:GND", 101.6, 91.44)
            f_vcc = b.add_power("power:PWR_FLAG", 88.9, 53.34)
            f_gnd = b.add_power("power:PWR_FLAG", 88.9, 91.44)

            # Wire +5V + PWR_FLAG to R1 pin 1
            r1_p1 = r1.pin("1")
            b.add_wire(*p_vcc.pin("1"), *r1_p1)
            b.add_wire(*f_vcc.pin("1"), *p_vcc.pin("1"))
            b.add_junction(*p_vcc.pin("1"))

            # Wire R1 pin 2 to R2 pin 1 and label MID
            r1_p2 = r1.pin("2")
            r2_p1 = r2.pin("1")
            b.add_wire(*r1_p2, *r2_p1)
            mid_y = round((r1_p2[1] + r2_p1[1]) / 2.0 / 1.27) * 1.27
            b.add_wire(101.6, mid_y, 114.3, mid_y)
            b.add_junction(101.6, mid_y)
            b.add_label("V_MID", 114.3, mid_y)

            # Wire R2 pin 2 to GND + PWR_FLAG
            r2_p2 = r2.pin("2")
            b.add_wire(*r2_p2, *p_gnd.pin("1"))
            b.add_wire(*f_gnd.pin("1"), *p_gnd.pin("1"))
            b.add_junction(*p_gnd.pin("1"))

            b.write(sch_path, strict_bom=True, scaffold_pro=True)
            self.assertTrue(sch_path.is_file())
            self.assertTrue((tmp_dir / "divider.kicad_pro").is_file())

            # Run sch_check.py end-to-end
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sch_check.py"),
                    str(sch_path),
                    "--strict-bom",
                    "--svg",
                    "--out-dir",
                    str(out_dir),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            data = json.loads(proc.stdout)
            self.assertEqual(data["lint"]["error_count"], 0)
            self.assertEqual(data["erc"]["error_count"], 0)
            pdf_path = Path(data["pdf"])
            self.assertTrue(pdf_path.is_file())
            self.assertGreater(pdf_path.stat().st_size, 500)
            self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))
            self.assertTrue(data["svgs"])
            for svg_p in data["svgs"]:
                self.assertTrue(Path(svg_p).is_file())

            # Default run must auto-emit zoomed crop PNGs (excluding full_sheet.png)
            self.assertIn("crops", data)
            self.assertTrue(
                data["crops"], "Expected zoomed crop PNGs from default sch_check.py run"
            )
            for crop_p in data["crops"]:
                cp = Path(crop_p)
                self.assertTrue(cp.is_file(), f"Missing crop PNG: {cp}")
                self.assertNotEqual(cp.name, "full_sheet.png")
                self.assertTrue(cp.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

            # Human-readable stdout must print crop paths
            proc_txt = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sch_check.py"),
                    str(sch_path),
                    "--strict-bom",
                    "--out-dir",
                    str(tmp_dir / "check_txt"),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_txt.returncode, 0, msg=proc_txt.stderr)
            self.assertIn("Crop:", proc_txt.stdout)

            # --no-crops escape hatch must skip zoomed crop generation
            no_crops_dir = tmp_dir / "check_no_crops"
            proc_nc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sch_check.py"),
                    str(sch_path),
                    "--strict-bom",
                    "--no-crops",
                    "--out-dir",
                    str(no_crops_dir),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                proc_nc.returncode,
                0,
                msg=f"STDOUT:\n{proc_nc.stdout}\nSTDERR:\n{proc_nc.stderr}",
            )
            nc_data = json.loads(proc_nc.stdout)
            self.assertEqual(nc_data["crops"], [])
            self.assertFalse((no_crops_dir / "crops").exists())

    def test_rotated_symbols_centered_labels_and_pwr_flag_pass_erc(self) -> None:
        self._require_kicad_toolchain()
        import re

        import kicad_sch_builder as ksb

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sch_path = tmp_dir / "rotated.kicad_sch"
            out_dir = tmp_dir / "check_out"

            r_part = ksb.PartSpec(
                footprint="Resistor_SMD:R_0603_1608Metric",
                mpn="RC0603FR-0710KL",
                manufacturer="YAGEO",
                lcsc="C25804",
                feeder_class="basic",
            )
            b = ksb.SchematicBuilder(
                "rotated",
                title="Rotated Symbols & PWR_FLAG ERC Check",
                rev="1.0",
                date="2026-12-21",
                paper="A4",
            )

            # Chain +5V -> R90 (rot=90) -> R270 (rot=270) -> R180 (rot=180) -> RMY (mirror="y") -> GND
            r90 = b.add_symbol(
                "Device:R", "R90", "10k", 76.2, 63.5, rot=90, part=r_part
            )
            r270 = b.add_symbol(
                "Device:R", "R270", "10k", 101.6, 63.5, rot=270, part=r_part
            )
            r180 = b.add_symbol(
                "Device:R", "R180", "10k", 127.0, 81.28, rot=180, part=r_part
            )
            rmy = b.add_symbol(
                "Device:R", "RMY", "10k", 127.0, 101.6, rot=0, mirror="y", part=r_part
            )

            p_vcc = b.add_power("power:+5V", 63.5, 53.34)
            f_vcc = b.add_power("power:PWR_FLAG", 50.8, 53.34)
            p_gnd = b.add_power("power:GND", 127.0, 114.3)
            f_gnd = b.add_power("power:PWR_FLAG", 114.3, 114.3)

            # +5V + PWR_FLAG -> R90 pin 1 (left pin at rot=90)
            b.add_wire(*f_vcc.pin("1"), *p_vcc.pin("1"))
            b.add_wire(*p_vcc.pin("1"), 63.5, 63.5)
            b.add_wire(63.5, 63.5, *r90.pin("1"))
            b.add_junction(*p_vcc.pin("1"))

            # R90 pin 2 -> R270 pin 2 (left pin at rot=270)
            b.add_wire(*r90.pin("2"), *r270.pin("2"))
            b.add_label("NODE_A", 88.9, 63.5, justify="center")

            # R270 pin 1 -> R180 pin 2 (top pin at rot=180)
            b.add_wire(*r270.pin("1"), 127.0, 63.5)
            b.add_wire(127.0, 63.5, *r180.pin("2"))

            # R180 pin 1 -> RMY pin 1 (top pin at rot=0, mirror="y")
            b.add_wire(*r180.pin("1"), *rmy.pin("1"))

            # RMY pin 2 -> GND + PWR_FLAG
            b.add_wire(*rmy.pin("2"), *p_gnd.pin("1"))
            b.add_wire(*f_gnd.pin("1"), *p_gnd.pin("1"))
            b.add_junction(*p_gnd.pin("1"))

            # Exercise centered text and global label emitters (connected to NODE_A via stub)
            b.add_text("CENTERED NOTE", 101.6, 38.1, justify="center")
            b.add_wire(88.9, 63.5, 88.9, 50.8)
            b.add_junction(88.9, 63.5)
            b.add_global_label(
                "GLB_NODE", 88.9, 50.8, shape="passive", justify="center"
            )

            b.write(sch_path, strict_bom=True, scaffold_pro=True)
            sch_text = sch_path.read_text(encoding="utf-8")
            self.assertNotIn("justify center", sch_text)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sch_check.py"),
                    str(sch_path),
                    "--strict-bom",
                    "--svg",
                    "--out-dir",
                    str(out_dir),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            data = json.loads(proc.stdout)
            self.assertEqual(data["lint"]["error_count"], 0)
            self.assertEqual(data["erc"]["error_count"], 0)

            svg_text = Path(data["svgs"][0]).read_text(encoding="utf-8")
            # PWR_FLAG value hidden by default; rail symbols remain visible
            self.assertNotIn(">PWR_FLAG<", svg_text)
            self.assertIn(">+5V<", svg_text)
            self.assertIn(">GND<", svg_text)

            # R180 and RMY right-side labels must extend right of their symbol bodies (x=127.0)
            for ref in ("R180", "RMY"):
                m = re.search(
                    rf'<text x="([0-9.]+)" y="([0-9.]+)"[^>]*>{ref}</text>', svg_text
                )
                self.assertIsNotNone(m, msg=f"Missing {ref} text in SVG")
                self.assertGreater(
                    float(m.group(1)),
                    127.0 + 1.905,
                    msg=f"{ref} label collided with body",
                )


if __name__ == "__main__":
    unittest.main()
