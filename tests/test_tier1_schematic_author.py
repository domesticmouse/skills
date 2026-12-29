"""Tier 1 pure-Python unit tests for the kicad-schematic-author skill.

Zero external binaries required. Runs under both system python3 and KICAD_PYTHON.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "packs" / "hardware" / "skills" / "kicad-schematic-author"
SCRIPTS_DIR = SKILL_DIR / "scripts"
GLOSSARY_PATH = (
    REPO_ROOT
    / "packs"
    / "hardware"
    / "skills"
    / "setup-hardware-skills"
    / "references"
    / "glossary.md"
)

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


SYNTHETIC_DEVICE_SYM = """\
(kicad_symbol_lib
\t(version 20241209)
\t(generator "kicad_symbol_editor")
\t(symbol "R"
\t\t(pin_numbers (hide yes))
\t\t(pin_names (offset 0))
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "" (at -1.778 0 90) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(symbol "R_0_1"
\t\t\t(rectangle (start -1.016 -2.54) (end 1.016 2.54)
\t\t\t\t(stroke (width 0.254) (type default))
\t\t\t\t(fill (type none))
\t\t\t)
\t\t)
\t\t(symbol "R_1_1"
\t\t\t(pin passive line (at 0 3.81 270) (length 1.27)
\t\t\t\t(name "~" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "1" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t\t(pin passive line (at 0 -3.81 90) (length 1.27)
\t\t\t\t(name "~" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "2" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t)
\t)
)
"""

SYNTHETIC_OPAMP_SYM = """\
(kicad_symbol_lib
\t(version 20241209)
\t(generator "kicad_symbol_editor")
\t(symbol "BaseOpAmp"
\t\t(pin_names (offset 0.127))
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "U" (at 0 5.08 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "BaseOpAmp" (at 0 -5.08 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Datasheet" "https://example.com/base.pdf" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(symbol "BaseOpAmp_1_1"
\t\t\t(polyline (pts (xy -5.08 5.08) (xy 5.08 0) (xy -5.08 -5.08) (xy -5.08 5.08))
\t\t\t\t(stroke (width 0.254) (type default))
\t\t\t\t(fill (type background))
\t\t\t)
\t\t\t(pin input line (at -7.62 2.54 0) (length 2.54)
\t\t\t\t(name "+" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "3" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t\t(pin input line (at -7.62 -2.54 0) (length 2.54)
\t\t\t\t(name "-" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "2" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t\t(pin output line (at 7.62 0 180) (length 2.54)
\t\t\t\t(name "~" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "1" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t)
\t\t(symbol "BaseOpAmp_2_1"
\t\t\t(pin power_in line (at 0 5.08 270) (length 2.54)
\t\t\t\t(name "V+" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "4" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t\t(pin power_in line (at 0 -5.08 90) (length 2.54)
\t\t\t\t(name "V-" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "11" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t)
\t)
\t(symbol "DerivedOpAmp"
\t\t(extends "BaseOpAmp")
\t\t(property "Reference" "U" (at 0 5.08 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "DerivedOpAmp" (at 0 -5.08 0) (effects (font (size 1.27 1.27))))
\t\t(property "Datasheet" "https://example.com/derived.pdf" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t)
)
"""

SYNTHETIC_POWER_SYM = """\
(kicad_symbol_lib
\t(version 20241209)
\t(generator "kicad_symbol_editor")
\t(symbol "GND"
\t\t(power)
\t\t(pin_numbers (hide yes))
\t\t(pin_names (offset 0) (hide yes))
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "#PWR" (at 0 -6.35 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Value" "GND" (at 0 -3.81 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(symbol "GND_0_1"
\t\t\t(polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27))
\t\t\t\t(stroke (width 0) (type default))
\t\t\t\t(fill (type none))
\t\t\t)
\t\t)
\t\t(symbol "GND_1_1"
\t\t\t(pin power_in line (at 0 0 270) (length 0) (hide yes)
\t\t\t\t(name "GND" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "1" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t)
\t)
\t(symbol "+12V"
\t\t(power)
\t\t(pin_numbers (hide yes))
\t\t(pin_names (offset 0) (hide yes))
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "#PWR" (at 0 -3.81 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Value" "+12V" (at 0 3.556 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(symbol "+12V_0_1"
\t\t\t(polyline (pts (xy -0.762 1.27) (xy 0 2.54) (xy 0.762 1.27))
\t\t\t\t(stroke (width 0) (type default))
\t\t\t\t(fill (type none))
\t\t\t)
\t\t)
\t\t(symbol "+12V_1_1"
\t\t\t(pin power_in line (at 0 0 90) (length 0) (hide yes)
\t\t\t\t(name "+12V" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "1" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t)
\t)
\t(symbol "PWR_FLAG"
\t\t(power)
\t\t(pin_numbers (hide yes))
\t\t(pin_names (offset 0) (hide yes))
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "#FLG" (at 0 1.905 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Value" "PWR_FLAG" (at 0 3.81 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t\t(symbol "PWR_FLAG_0_1"
\t\t\t(polyline (pts (xy 0 0) (xy 0 1.27) (xy -1.016 1.905) (xy 0 2.54) (xy 1.016 1.905) (xy 0 1.27))
\t\t\t\t(stroke (width 0) (type default))
\t\t\t\t(fill (type none))
\t\t\t)
\t\t)
\t\t(symbol "PWR_FLAG_1_1"
\t\t\t(pin power_out line (at 0 0 90) (length 0) (hide yes)
\t\t\t\t(name "pwr" (effects (font (size 1.27 1.27))))
\t\t\t\t(number "1" (effects (font (size 1.27 1.27))))
\t\t\t)
\t\t)
\t)
)
"""


class TestSymbolInspectionAndTransforms(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sym_dir = Path(self._tmp.name) / "symbols"
        self.sym_dir.mkdir()
        (self.sym_dir / "Device.kicad_sym").write_text(
            SYNTHETIC_DEVICE_SYM, encoding="utf-8"
        )
        (self.sym_dir / "OpAmp.kicad_sym").write_text(
            SYNTHETIC_OPAMP_SYM, encoding="utf-8"
        )
        (self.sym_dir / "power.kicad_sym").write_text(
            SYNTHETIC_POWER_SYM, encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_inspect_symbol_resolves_extends_and_units(self) -> None:
        import kicad_sch_builder as ksb

        sym = ksb.inspect_symbol("OpAmp:DerivedOpAmp", symbol_dirs=[self.sym_dir])
        self.assertEqual(sym.lib_id, "OpAmp:DerivedOpAmp")
        self.assertEqual(sym.extends, "BaseOpAmp")
        self.assertEqual(sym.units, [1, 2])
        u1_pins = {p.number: p for p in sym.pins_for_unit(1)}
        self.assertEqual(set(u1_pins.keys()), {"1", "2", "3"})
        self.assertAlmostEqual(u1_pins["3"].x, -7.62)
        self.assertAlmostEqual(u1_pins["3"].y, 2.54)
        u2_pins = {p.number: p for p in sym.pins_for_unit(2)}
        self.assertEqual(set(u2_pins.keys()), {"4", "11"})

        # Flattened AST must not contain (extends ...) and sub-symbols must be renamed
        ast_text = ksb.sexp.dumps(sym.ast)
        self.assertNotIn("(extends ", ast_text)
        self.assertIn('"DerivedOpAmp_1_1"', ast_text)
        self.assertIn('"DerivedOpAmp_2_1"', ast_text)
        self.assertIn("https://example.com/derived.pdf", ast_text)

    def test_inspect_symbol_resolves_project_sym_lib_table(self) -> None:
        import kicad_sch_builder as ksb

        proj_dir = Path(self._tmp.name) / "proj"
        proj_dir.mkdir()
        custom_lib = proj_dir / "MyCustom.kicad_sym"
        custom_lib.write_text(SYNTHETIC_DEVICE_SYM, encoding="utf-8")
        (proj_dir / "sym-lib-table").write_text(
            "(sym_lib_table\n"
            "  (version 7)\n"
            '  (lib (name "CustomLib")(type "KiCad")(uri "${KIPRJMOD}/MyCustom.kicad_sym")(options "")(descr ""))\n'
            ")\n",
            encoding="utf-8",
        )
        sym = ksb.inspect_symbol("CustomLib:R", project_dir=proj_dir, symbol_dirs=[])
        self.assertEqual(sym.lib_id, "CustomLib:R")
        self.assertEqual(len(sym.pins_for_unit(1)), 2)

    def test_pin_world_kicad_y_inverted_transforms(self) -> None:
        import kicad_sch_builder as ksb

        # R pin 1 is at (0, 3.81) in symbol space (Y-up)
        # rot=0: schematic Y-down -> (100, 100 - 3.81) = (100, 96.19)
        self.assertEqual(ksb.pin_world(100.0, 100.0, 0.0, 3.81, rot=0), (100.0, 96.19))
        # rot=90 CCW in symbol space -> (-3.81, 0) -> schematic (96.19, 100.0)
        self.assertEqual(ksb.pin_world(100.0, 100.0, 0.0, 3.81, rot=90), (96.19, 100.0))
        # rot=180 -> (0, -3.81) -> schematic (100.0, 103.81)
        self.assertEqual(
            ksb.pin_world(100.0, 100.0, 0.0, 3.81, rot=180), (100.0, 103.81)
        )
        # rot=270 -> (3.81, 0) -> schematic (103.81, 100.0)
        self.assertEqual(
            ksb.pin_world(100.0, 100.0, 0.0, 3.81, rot=270), (103.81, 100.0)
        )
        # mirror="x" flips Y in symbol space: (-7.62, 2.54) -> (-7.62, -2.54) -> schematic (92.38, 102.54)
        self.assertEqual(
            ksb.pin_world(100.0, 100.0, -7.62, 2.54, rot=0, mirror="x"), (92.38, 102.54)
        )
        # mirror="y" flips X in symbol space: (-7.62, 2.54) -> (7.62, 2.54) -> schematic (107.62, 97.46)
        self.assertEqual(
            ksb.pin_world(100.0, 100.0, -7.62, 2.54, rot=0, mirror="y"), (107.62, 97.46)
        )

    def test_inspect_symbol_cli_json(self) -> None:
        env = dict(os.environ)
        env["KICAD_SYMBOL_DIR"] = str(self.sym_dir)
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "kicad_sch_builder.py"),
                "inspect-symbol",
                "OpAmp:DerivedOpAmp",
                "--json",
            ],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["lib_id"], "OpAmp:DerivedOpAmp")
        self.assertEqual(data["extends"], "BaseOpAmp")
        self.assertIn("1", data["pins_by_unit"])
        self.assertIn("2", data["pins_by_unit"])


class TestSchematicBuilderAndPartSpec(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sym_dir = Path(self._tmp.name) / "symbols"
        self.sym_dir.mkdir()
        (self.sym_dir / "Device.kicad_sym").write_text(
            SYNTHETIC_DEVICE_SYM, encoding="utf-8"
        )
        (self.sym_dir / "OpAmp.kicad_sym").write_text(
            SYNTHETIC_OPAMP_SYM, encoding="utf-8"
        )
        (self.sym_dir / "power.kicad_sym").write_text(
            SYNTHETIC_POWER_SYM, encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_part_spec_feeder_class_and_multi_unit_propagation(self) -> None:
        import kicad_sch_builder as ksb
        from kicad_hw import sexp

        with self.assertRaises(ValueError):
            ksb.PartSpec(footprint="Package_SO:SOIC-14", feeder_class="invalid_tier")

        part = ksb.PartSpec(
            footprint="Package_SO:SOIC-14_3.9x8.7mm_P1.27mm",
            mpn="TL074H",
            manufacturer="Texas Instruments",
            lcsc="C2878713",
            feeder_class="extended",
        )
        b = ksb.SchematicBuilder(
            "test-proj",
            title="Test",
            instance_path="/custom-sheet-uuid",
            symbol_dirs=[self.sym_dir],
        )
        b.add_symbol(
            "OpAmp:DerivedOpAmp", "U1", "TL074H", 50.8, 50.8, unit=1, part=part
        )
        # Unit 2 omits `part` — must inherit U1's PartSpec onto every unit
        b.add_symbol("OpAmp:DerivedOpAmp", "U1", "TL074H", 88.9, 50.8, unit=2)

        ast = b.build_ast()
        placed = [
            n
            for n in sexp.find_all(ast, "symbol")
            if sexp.get_prop(n, "Reference") == "U1"
        ]
        self.assertEqual(len(placed), 2)
        for sym_node in placed:
            self.assertEqual(
                sexp.get_prop(sym_node, "Footprint"),
                "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm",
            )
            self.assertEqual(sexp.get_prop(sym_node, "MPN"), "TL074H")
            self.assertEqual(
                sexp.get_prop(sym_node, "Manufacturer"), "Texas Instruments"
            )
            self.assertEqual(sexp.get_prop(sym_node, "LCSC"), "C2878713")
            self.assertEqual(sexp.get_prop(sym_node, "JLCPCB_Class"), "extended")
            # Parameterized instance_path preserved
            inst_text = sexp.dumps(sexp.find_first(sym_node, "instances"))
            self.assertIn("/custom-sheet-uuid", inst_text)

    def test_orientation_aware_labels_and_overrides(self) -> None:
        import kicad_sch_builder as ksb
        from kicad_hw import sexp

        b = ksb.SchematicBuilder("test-proj", symbol_dirs=[self.sym_dir])
        r_part = ksb.PartSpec(
            footprint="Resistor_SMD:R_0603_1608Metric",
            mpn="RC0603FR-0710KL",
            manufacturer="YAGEO",
            lcsc="C25804",
            feeder_class="basic",
        )
        # Vertical R (rot=0): labels stacked right of body (x > sym_x)
        b.add_symbol("Device:R", "R1", "10k", 25.4, 25.4, rot=0, part=r_part)
        # Horizontal R (rot=90): labels centered above/below body (x == sym_x)
        b.add_symbol("Device:R", "R2", "10k", 50.8, 25.4, rot=90, part=r_part)
        # Explicit offset override
        b.add_symbol(
            "Device:R",
            "R3",
            "10k",
            76.2,
            25.4,
            rot=0,
            part=r_part,
            ref_offset=(0.0, -6.35),
            val_offset=(0.0, 6.35),
        )
        # Power symbol: hidden Reference
        b.add_power("power:GND", 25.4, 38.1)

        ast = b.build_ast()
        by_ref = {
            sexp.get_prop(n, "Reference"): n for n in sexp.find_all(ast, "symbol")
        }

        def prop_at(sym_node, name):
            for p in sexp.find_all(sym_node, "property"):
                if len(p) >= 2 and str(p[1]) == name:
                    at = sexp.find_first(p, "at")
                    return (float(at[1]), float(at[2]))
            raise AssertionError(f"missing prop {name}")

        r1_ref_xy = prop_at(by_ref["R1"], "Reference")
        self.assertGreater(r1_ref_xy[0], 25.4)

        r2_ref_xy = prop_at(by_ref["R2"], "Reference")
        r2_val_xy = prop_at(by_ref["R2"], "Value")
        self.assertAlmostEqual(r2_ref_xy[0], 50.8)
        self.assertLess(r2_ref_xy[1], 25.4)
        self.assertGreater(r2_val_xy[1], 25.4)

        r3_ref_xy = prop_at(by_ref["R3"], "Reference")
        self.assertAlmostEqual(r3_ref_xy[1], 25.4 - 6.35)

        pwr = by_ref["#PWR001"]
        ref_prop = next(
            p for p in sexp.find_all(pwr, "property") if str(p[1]) == "Reference"
        )
        self.assertIn("(hide yes)", sexp.dumps(ref_prop))

    def test_no_justify_center_emitted_across_all_emitters(self) -> None:
        import kicad_sch_builder as ksb
        from kicad_hw import sexp

        b = ksb.SchematicBuilder("test-proj", symbol_dirs=[self.sym_dir])
        b.add_label("SIG_CENTER", 25.4, 25.4, justify="center")
        b.add_global_label("GLB_CENTER", 38.1, 25.4, justify="center")
        b.add_text("NOTE_CENTER", 50.8, 25.4, justify="center")
        prop_node = ksb._make_property_node(
            "Value", "10k", 25.4, 25.4, justify="center"
        )

        sch_text = b.to_sexp()
        prop_text = sexp.dumps(prop_node)
        self.assertNotIn("justify center", sch_text)
        self.assertNotIn("justify center", prop_text)

        # Local label should still preserve vertical bottom alignment without "center"
        ast = b.build_ast()
        lbl = sexp.find_first(ast, "label")
        lbl_effects = sexp.find_first(lbl, "effects")
        self.assertEqual(
            sexp.dumps(sexp.find_first(lbl_effects, "justify")).strip(),
            "(justify bottom)",
        )

        # Global label and free text with justify="center" should omit (justify ...) entirely
        glb = sexp.find_first(ast, "global_label")
        self.assertIsNone(sexp.find_first(sexp.find_first(glb, "effects"), "justify"))
        txt = sexp.find_first(ast, "text")
        self.assertIsNone(sexp.find_first(sexp.find_first(txt, "effects"), "justify"))
        self.assertIsNone(
            sexp.find_first(sexp.find_first(prop_node, "effects"), "justify")
        )

    def test_rotated_symbol_label_property_rotations(self) -> None:
        import kicad_sch_builder as ksb
        from kicad_hw import sexp

        sym_r = ksb.inspect_symbol("Device:R", symbol_dirs=[self.sym_dir])
        expected_rot = {0: 0.0, 90: 270.0, 180: 0.0, 270: 90.0}

        b = ksb.SchematicBuilder("test-proj", symbol_dirs=[self.sym_dir])
        for idx, (sym_rot, prop_rot) in enumerate(expected_rot.items()):
            lbl = ksb.compute_label_placements(sym_r, 1, 50.8, 50.8, rot=sym_rot)
            self.assertEqual(lbl["ref_rot"], prop_rot)
            self.assertEqual(lbl["val_rot"], prop_rot)
            b.add_symbol(
                "Device:R", f"R{sym_rot}", "10k", 25.4 + idx * 25.4, 25.4, rot=sym_rot
            )

        ast = b.build_ast()
        by_ref = {
            sexp.get_prop(n, "Reference"): n for n in sexp.find_all(ast, "symbol")
        }
        for sym_rot, prop_rot in expected_rot.items():
            sym_node = by_ref[f"R{sym_rot}"]
            for prop_name in ("Reference", "Value"):
                prop = next(
                    p
                    for p in sexp.find_all(sym_node, "property")
                    if str(p[1]) == prop_name
                )
                at = sexp.find_first(prop, "at")
                self.assertEqual(
                    float(at[3]), prop_rot, msg=f"R{sym_rot} {prop_name} rot mismatch"
                )

    def test_180_and_mirror_flip_horizontal_justification(self) -> None:
        import kicad_sch_builder as ksb

        sym_r = ksb.inspect_symbol("Device:R", symbol_dirs=[self.sym_dir])
        # (rot, mirror, side) -> expected emitted justify token so KiCad 10 extends away from body
        cases = [
            (0, None, "right", "left"),
            (0, "x", "right", "left"),
            (0, "y", "right", "right"),
            (180, None, "right", "right"),
            (180, "x", "right", "right"),
            (180, "y", "right", "left"),
            (0, None, "left", "right"),
            (180, None, "left", "left"),
            (0, "y", "left", "left"),
            (180, "y", "left", "right"),
            (90, "y", "right", "right"),
            (270, "y", "left", "left"),
        ]
        for rot, mirror, side, expected_just in cases:
            lbl = ksb.compute_label_placements(
                sym_r, 1, 50.8, 50.8, rot=rot, mirror=mirror, label_side=side
            )
            self.assertEqual(
                lbl["ref_justify"],
                expected_just,
                msg=f"rot={rot} mirror={mirror} side={side} ref_justify",
            )
            self.assertEqual(
                lbl["val_justify"],
                expected_just,
                msg=f"rot={rot} mirror={mirror} side={side} val_justify",
            )

    def test_label_spacing_and_body_clearance(self) -> None:
        import kicad_sch_builder as ksb

        sym_r = ksb.inspect_symbol("Device:R", symbol_dirs=[self.sym_dir])
        # Device:R body is x in [-1.016, 1.016], y in [-2.54, 2.54]
        cx, cy = 50.8, 50.8

        r_lbl = ksb.compute_label_placements(
            sym_r, 1, cx, cy, rot=0, label_side="right"
        )
        self.assertAlmostEqual(r_lbl["ref_xy"][0], cx + 1.016 + 1.905, places=4)
        self.assertAlmostEqual(r_lbl["val_xy"][0], cx + 1.016 + 1.905, places=4)
        self.assertAlmostEqual(r_lbl["val_xy"][1] - r_lbl["ref_xy"][1], 2.54, places=4)

        l_lbl = ksb.compute_label_placements(sym_r, 1, cx, cy, rot=0, label_side="left")
        self.assertAlmostEqual(l_lbl["ref_xy"][0], cx - 1.016 - 1.905, places=4)
        self.assertAlmostEqual(l_lbl["val_xy"][0], cx - 1.016 - 1.905, places=4)
        self.assertAlmostEqual(l_lbl["val_xy"][1] - l_lbl["ref_xy"][1], 2.54, places=4)

        t_lbl = ksb.compute_label_placements(sym_r, 1, cx, cy, rot=0, label_side="top")
        self.assertAlmostEqual(t_lbl["val_xy"][1], cy - 2.54 - 1.905, places=4)
        self.assertAlmostEqual(t_lbl["val_xy"][1] - t_lbl["ref_xy"][1], 2.54, places=4)

        b_lbl = ksb.compute_label_placements(
            sym_r, 1, cx, cy, rot=0, label_side="bottom"
        )
        self.assertAlmostEqual(b_lbl["ref_xy"][1], cy + 2.54 + 1.905, places=4)
        self.assertAlmostEqual(b_lbl["val_xy"][1] - b_lbl["ref_xy"][1], 2.54, places=4)

        tb_lbl = ksb.compute_label_placements(
            sym_r, 1, cx, cy, rot=0, label_side="top_bottom"
        )
        self.assertAlmostEqual(tb_lbl["ref_xy"][1], cy - 2.54 - 1.905, places=4)
        self.assertAlmostEqual(tb_lbl["val_xy"][1], cy + 2.54 + 1.905, places=4)

    def test_hide_value_override_and_pwr_flag_default(self) -> None:
        import kicad_sch_builder as ksb
        from kicad_hw import sexp

        b = ksb.SchematicBuilder("test-proj", symbol_dirs=[self.sym_dir])
        b.add_power("power:PWR_FLAG", 25.4, 25.4)  # #FLG001 -> hidden by default
        b.add_power(
            "power:PWR_FLAG", 38.1, 25.4, hide_value=False
        )  # #FLG002 -> explicit visible
        b.add_power("power:+12V", 50.8, 25.4)  # #PWR001 -> visible by default
        b.add_power(
            "power:GND", 63.5, 25.4, hide_value=True
        )  # #PWR002 -> explicit hidden
        b.add_symbol("Device:R", "R1", "10k", 76.2, 25.4)  # visible by default
        b.add_symbol(
            "Device:R", "R2", "10k", 88.9, 25.4, hide_value=True
        )  # explicit hidden

        ast = b.build_ast()
        by_ref = {
            sexp.get_prop(n, "Reference"): n for n in sexp.find_all(ast, "symbol")
        }

        def value_is_hidden(ref: str) -> bool:
            sym_node = by_ref[ref]
            val_prop = next(
                p for p in sexp.find_all(sym_node, "property") if str(p[1]) == "Value"
            )
            return "(hide yes)" in sexp.dumps(val_prop)

        self.assertTrue(value_is_hidden("#FLG001"))
        self.assertFalse(value_is_hidden("#FLG002"))
        self.assertFalse(value_is_hidden("#PWR001"))
        self.assertTrue(value_is_hidden("#PWR002"))
        self.assertFalse(value_is_hidden("R1"))
        self.assertTrue(value_is_hidden("R2"))

    def test_write_auto_lints_and_blocks_hard_errors(self) -> None:
        import kicad_sch_builder as ksb

        b = ksb.SchematicBuilder("test-proj", symbol_dirs=[self.sym_dir])
        # Off-grid symbol origin (25.0 is not a multiple of 1.27)
        b.add_symbol("Device:R", "R1", "10k", 25.0, 25.4)
        out = Path(self._tmp.name) / "bad.kicad_sch"
        with self.assertRaises(ksb.SchematicLintError):
            b.write(out)
        self.assertFalse(out.exists())


class TestSchLint(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sym_dir = Path(self._tmp.name) / "symbols"
        self.sym_dir.mkdir()
        (self.sym_dir / "Device.kicad_sym").write_text(
            SYNTHETIC_DEVICE_SYM, encoding="utf-8"
        )
        (self.sym_dir / "OpAmp.kicad_sym").write_text(
            SYNTHETIC_OPAMP_SYM, encoding="utf-8"
        )
        (self.sym_dir / "power.kicad_sym").write_text(
            SYNTHETIC_POWER_SYM, encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _base_builder(self):
        import kicad_sch_builder as ksb

        return ksb.SchematicBuilder("lint-test", symbol_dirs=[self.sym_dir])

    def _complete_part(self):
        import kicad_sch_builder as ksb

        return ksb.PartSpec(
            footprint="Resistor_SMD:R_0603_1608Metric",
            mpn="RC0603FR-0710KL",
            manufacturer="YAGEO",
            lcsc="C25804",
            feeder_class="basic",
        )

    def test_clean_schematic_passes_lint(self) -> None:
        import sch_lint

        b = self._base_builder()
        r1 = b.add_symbol(
            "Device:R", "R1", "10k", 50.8, 50.8, part=self._complete_part()
        )
        p1 = r1.pin("1")
        p2 = r1.pin("2")
        b.add_wire(p1[0], p1[1], p1[0], p1[1] - 5.08)
        b.add_wire(p2[0], p2[1], p2[0], p2[1] + 5.08)
        report = sch_lint.lint_schematic_text(b.to_sexp(), strict_bom=True)
        self.assertEqual(report.errors, [], msg=report.errors)

    def test_hard_error_wire_through_pin(self) -> None:
        import sch_lint

        b = self._base_builder()
        r1 = b.add_symbol(
            "Device:R", "R1", "10k", 50.8, 50.8, part=self._complete_part()
        )
        px, py = r1.pin("1")
        # Wire passing straight through pin 1 as an interior point
        b.add_wire(px - 5.08, py, px + 5.08, py)
        report = sch_lint.lint_schematic_text(b.to_sexp())
        codes = {f.code for f in report.errors}
        self.assertIn("WIRE_THROUGH_PIN", codes)

    def test_hard_error_off_grid(self) -> None:
        import sch_lint

        b = self._base_builder()
        b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8, part=self._complete_part())
        b.add_wire(10.0, 10.0, 20.32, 10.0)
        b.add_junction(15.0, 15.0)
        b.add_label("SIG", 25.0, 25.4)
        report = sch_lint.lint_schematic_text(b.to_sexp())
        off_grid = [f for f in report.errors if f.code == "OFF_GRID"]
        self.assertGreaterEqual(len(off_grid), 3)

    def test_hard_error_missing_lib_symbol(self) -> None:
        import sch_lint
        from kicad_hw import sexp

        b = self._base_builder()
        b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8, part=self._complete_part())
        ast = b.build_ast()
        # Strip lib_symbols content
        lib_syms = sexp.find_first(ast, "lib_symbols")
        del lib_syms[1:]
        report = sch_lint.lint_schematic_ast(ast)
        self.assertIn("MISSING_LIB_SYMBOL", {f.code for f in report.errors})

    def test_hard_error_duplicate_ref(self) -> None:
        import sch_lint

        b = self._base_builder()
        b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8, part=self._complete_part())
        b.add_symbol("Device:R", "R1", "10k", 76.2, 50.8, part=self._complete_part())
        report = sch_lint.lint_schematic_text(b.to_sexp())
        self.assertIn("DUPLICATE_REF", {f.code for f in report.errors})

    def test_hard_error_bad_footprint_prefix(self) -> None:
        import kicad_sch_builder as ksb
        import sch_lint

        b = self._base_builder()
        bad_part = ksb.PartSpec(
            footprint="R_0603_1608Metric", mpn="X", manufacturer="Y", lcsc="C1"
        )
        b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8, part=bad_part)
        report = sch_lint.lint_schematic_text(b.to_sexp())
        self.assertIn("BAD_FOOTPRINT", {f.code for f in report.errors})

    def test_warning_wire_over_body(self) -> None:
        import sch_lint

        b = self._base_builder()
        b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8, part=self._complete_part())
        # Horizontal wire crossing directly through the resistor body center (50.8, 50.8)
        b.add_wire(38.1, 50.8, 63.5, 50.8)
        report = sch_lint.lint_schematic_text(b.to_sexp())
        self.assertEqual(report.errors, [])
        self.assertIn("WIRE_OVER_BODY", {f.code for f in report.warnings})

    def test_warning_label_overlap(self) -> None:
        import sch_lint

        b = self._base_builder()
        # Force Reference and Value onto identical coordinates
        b.add_symbol(
            "Device:R",
            "R1",
            "10k",
            50.8,
            50.8,
            part=self._complete_part(),
            ref_offset=(2.54, 0.0),
            val_offset=(2.54, 0.0),
        )
        report = sch_lint.lint_schematic_text(b.to_sexp())
        self.assertEqual(report.errors, [])
        self.assertIn("LABEL_OVERLAP", {f.code for f in report.warnings})

    def test_missing_bom_warning_and_strict_bom_promotion(self) -> None:
        import kicad_sch_builder as ksb
        import sch_lint

        b = self._base_builder()
        b.add_symbol(
            "Device:R", "R1", "10k", 50.8, 50.8
        )  # missing MPN/Manufacturer/LCSC
        # DNP part should NOT trigger missing BOM
        dnp_part = ksb.PartSpec(footprint="Resistor_SMD:R_0603_1608Metric", dnp=True)
        b.add_symbol("Device:R", "R2", "DNP", 76.2, 50.8, part=dnp_part)

        text = b.to_sexp()
        rep_default = sch_lint.lint_schematic_text(text, strict_bom=False)
        self.assertEqual(rep_default.errors, [])
        bom_warns = [f for f in rep_default.warnings if f.code == "MISSING_BOM"]
        self.assertEqual(len(bom_warns), 1)
        self.assertEqual(bom_warns[0].ref, "R1")

        rep_strict = sch_lint.lint_schematic_text(text, strict_bom=True)
        bom_errs = [f for f in rep_strict.errors if f.code == "MISSING_BOM"]
        self.assertEqual(len(bom_errs), 1)
        self.assertEqual(bom_errs[0].ref, "R1")

    def test_sch_lint_cli_exit_codes(self) -> None:
        b = self._base_builder()
        b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8)  # missing BOM only
        sch_path = Path(self._tmp.name) / "cli_test.kicad_sch"
        sch_path.write_text(b.to_sexp(), encoding="utf-8")

        p_ok = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "sch_lint.py"), str(sch_path), "--json"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_ok.returncode, 0, msg=p_ok.stderr)
        self.assertEqual(json.loads(p_ok.stdout)["warning_count"], 1)

        p_fail = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sch_lint.py"),
                str(sch_path),
                "--strict-bom",
                "--json",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_fail.returncode, 1)
        self.assertEqual(json.loads(p_fail.stdout)["error_count"], 1)


class TestSchCheckDiagnosticsAndNamespacing(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_run_generator_failure_prints_stderr_without_question_marks(self) -> None:
        bad_gen = self.tmp_dir / "bad_gen.py"
        bad_gen.write_text(
            "import sys\n"
            "print('partial generator stdout')\n"
            "print('ValueError: bad pin name', file=sys.stderr)\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        sch_path = self.tmp_dir / "board.kicad_sch"
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sch_check.py"),
                str(sch_path),
                "--run",
                str(bad_gen),
                "--no-crops",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Generator FAILED (rc=2)", proc.stdout)
        self.assertIn("ValueError: bad pin name", proc.stdout)
        self.assertIn("partial generator stdout", proc.stdout)
        self.assertNotIn("Lint: ?", proc.stdout)
        self.assertNotIn("ERC:  ?", proc.stdout)

    def test_missing_schematic_prints_clean_error(self) -> None:
        missing = self.tmp_dir / "does_not_exist.kicad_sch"
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "sch_check.py"),
                str(missing),
                "--no-crops",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Schematic file not found", proc.stdout)
        self.assertNotIn("Lint: ?", proc.stdout)
        self.assertNotIn("ERC:  ?", proc.stdout)

    def test_parse_erc_json_splits_library_and_electrical_warnings(self) -> None:
        import sch_check

        erc_json = self.tmp_dir / "erc.json"
        erc_json.write_text(
            json.dumps(
                {
                    "sheets": [
                        {
                            "path": "/",
                            "violations": [
                                {
                                    "type": "pin_not_connected",
                                    "severity": "error",
                                    "description": "Unconnected pin",
                                },
                                {
                                    "type": "lib_symbol_issues",
                                    "severity": "warning",
                                    "description": "Library symbol missing",
                                },
                                {
                                    "type": "lib_symbol_mismatch",
                                    "severity": "warning",
                                    "description": "Symbol mismatch",
                                },
                                {
                                    "type": "footprint_link_issues",
                                    "severity": "warning",
                                    "description": "Footprint link issue",
                                },
                                {
                                    "type": "power_pin_not_driven",
                                    "severity": "warning",
                                    "description": "Input Power pin not driven",
                                },
                                {
                                    "type": "power_pin_not_driven",
                                    "severity": "warning",
                                    "description": "Excluded warning",
                                    "excluded": True,
                                },
                            ],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        parsed = sch_check._parse_erc_json(erc_json)
        self.assertEqual(parsed["error_count"], 1)
        self.assertEqual(parsed["warning_count"], 4)
        self.assertEqual(parsed["library_warning_count"], 3)
        self.assertEqual(parsed["electrical_warning_count"], 1)
        self.assertEqual(
            {w["type"] for w in parsed["library_warnings"]},
            {"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"},
        )
        self.assertEqual(
            [w["type"] for w in parsed["electrical_warnings"]],
            ["power_pin_not_driven"],
        )

    def test_strict_gates_on_electrical_warnings_not_library_warnings(self) -> None:
        import contextlib
        import io
        from unittest import mock

        import kicad_sch_builder as ksb
        import sch_check

        sym_dir = self.tmp_dir / "symbols"
        sym_dir.mkdir()
        (sym_dir / "Device.kicad_sym").write_text(
            SYNTHETIC_DEVICE_SYM, encoding="utf-8"
        )
        b = ksb.SchematicBuilder("strict-test", symbol_dirs=[sym_dir])
        part = ksb.PartSpec(
            footprint="Resistor_SMD:R_0603_1608Metric",
            mpn="RC0603FR-0710KL",
            manufacturer="YAGEO",
            lcsc="C25804",
            feeder_class="basic",
        )
        r1 = b.add_symbol("Device:R", "R1", "10k", 50.8, 50.8, part=part)
        b.add_wire(*r1.pin("1"), r1.pin("1")[0], r1.pin("1")[1] - 5.08)
        sch_path = self.tmp_dir / "clean.kicad_sch"
        sch_path.write_text(b.to_sexp(), encoding="utf-8")

        def _make_fake_cli(violations: list[dict]):
            def _fake_run(args, **kwargs):
                out_idx = args.index("--output") + 1
                out_path = Path(args[out_idx])
                if args[:2] == ["sch", "erc"]:
                    out_path.write_text(
                        json.dumps(
                            {"sheets": [{"path": "/", "violations": violations}]}
                        ),
                        encoding="utf-8",
                    )
                elif args[:3] == ["sch", "export", "pdf"]:
                    out_path.write_bytes(b"%PDF-1.4\n")
                return subprocess.CompletedProcess(args, 0, "", "")

            return _fake_run

        # Library-only warning must pass under --strict
        lib_only = [
            {
                "type": "lib_symbol_issues",
                "severity": "warning",
                "description": "Sandbox lib",
            }
        ]
        with mock.patch.object(
            sch_check.toolchain, "run_kicad_cli", side_effect=_make_fake_cli(lib_only)
        ):
            res_lib = sch_check.run_sch_check(
                sch_path,
                strict=True,
                generate_crops=False,
                out_dir=self.tmp_dir / "out_lib",
            )
        self.assertTrue(res_lib["ok"])
        self.assertEqual(res_lib["erc"]["library_warning_count"], 1)
        self.assertEqual(res_lib["erc"]["electrical_warning_count"], 0)

        # Electrical warning passes without --strict, fails with --strict, and prints both counts
        mixed = [
            {
                "type": "lib_symbol_issues",
                "severity": "warning",
                "description": "Sandbox lib",
            },
            {
                "type": "power_pin_not_driven",
                "severity": "warning",
                "description": "Net +5V not driven",
            },
        ]
        with mock.patch.object(
            sch_check.toolchain, "run_kicad_cli", side_effect=_make_fake_cli(mixed)
        ):
            res_non_strict = sch_check.run_sch_check(
                sch_path,
                strict=False,
                generate_crops=False,
                out_dir=self.tmp_dir / "out_ns",
            )
            self.assertTrue(res_non_strict["ok"])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sch_check.main(
                    [
                        str(sch_path),
                        "--strict",
                        "--no-crops",
                        "--out-dir",
                        str(self.tmp_dir / "out_s"),
                    ]
                )
        self.assertEqual(rc, 1)
        output = buf.getvalue()
        self.assertIn(
            "0 errors, 1 electrical warnings (1 library/sandbox warnings)", output
        )
        self.assertIn("Net +5V not driven", output)
        self.assertNotIn("Sandbox lib", output)

    def test_default_out_dir_namespaced_and_prunes_stale_files(self) -> None:
        import sch_check

        d1 = self.tmp_dir / "proj_a"
        d2 = self.tmp_dir / "proj_b"
        d1.mkdir()
        d2.mkdir()
        p1 = d1 / "board.kicad_sch"
        p2 = d2 / "board.kicad_sch"
        p1.write_text("(kicad_sch)\n", encoding="utf-8")
        p2.write_text("(kicad_sch)\n", encoding="utf-8")

        out1 = sch_check.default_out_dir(p1)
        out2 = sch_check.default_out_dir(p2)
        self.assertEqual(out1.parent, Path("/tmp/kicad-sch-check"))
        self.assertRegex(out1.name, r"^board-[0-9a-f]{8}$")
        self.assertNotEqual(out1, out2)

        prune_dir = self.tmp_dir / "prune_me"
        prune_dir.mkdir()
        stale_png = prune_dir / "stale.png"
        stale_manifest = prune_dir / "manifest.json"
        keep_txt = prune_dir / "notes.txt"
        stale_png.write_bytes(b"png")
        stale_manifest.write_text("{}", encoding="utf-8")
        keep_txt.write_text("keep", encoding="utf-8")

        sch_check._prune_stale_renders(prune_dir)
        self.assertFalse(stale_png.exists())
        self.assertFalse(stale_manifest.exists())
        self.assertTrue(keep_txt.exists())


class TestSkillHygiene(unittest.TestCase):
    def test_skill_md_frontmatter_budget_and_glossary_terms(self) -> None:
        skill_md = SKILL_DIR / "SKILL.md"
        self.assertTrue(skill_md.is_file(), "SKILL.md must exist")
        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLessEqual(len(lines), 150, f"SKILL.md too long ({len(lines)} lines)")
        self.assertGreaterEqual(
            len(lines), 50, f"SKILL.md unexpectedly short ({len(lines)} lines)"
        )

        # Locked frontmatter
        fm_match = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
        self.assertIsNotNone(fm_match, "Missing YAML frontmatter")
        fm = fm_match.group(1)
        self.assertIn("name: kicad-schematic-author", fm)
        desc_lines = [
            line.strip()
            for line in fm.splitlines()[2:]
            if line.strip() and not line.strip().startswith("description:")
        ]
        desc_words = " ".join(desc_lines).split()
        self.assertLessEqual(
            len(desc_words),
            45,
            f"Frontmatter description > 45 words: {len(desc_words)}",
        )
        # Positive description (no negation)
        for neg in (" not ", " never ", " don't ", " do not "):
            self.assertNotIn(neg, " " + " ".join(desc_words).lower() + " ")

        # No redundant "Related Skills" table
        self.assertNotIn("## Related Skills", text)

        # Zero GLOSSARY.md _Avoid_ synonyms
        glossary_text = GLOSSARY_PATH.read_text(encoding="utf-8")
        avoid_terms: list[str] = []
        for m in re.finditer(r"^_Avoid_:\s*(.+)$", glossary_text, flags=re.MULTILINE):
            for term in m.group(1).split(","):
                cleaned = term.strip()
                if cleaned:
                    avoid_terms.append(cleaned)
        lower_text = text.lower()
        for term in avoid_terms:
            self.assertNotIn(
                term.lower(),
                lower_text,
                f"SKILL.md uses forbidden _Avoid_ term from GLOSSARY.md: {term!r}",
            )


if __name__ == "__main__":
    unittest.main()
