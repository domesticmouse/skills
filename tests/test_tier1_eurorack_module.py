"""Tier 1 (pure-Python, zero-binary) unit tests for the ``eurorack-module`` skill.

Verifies:
- 7-part Mechanical Anchor catalog schema and project-local catalog layering
- Pure-analog <20 kHz ``.kicad-happy.json`` suppression template
- ``hp_spec()`` Doepfer 3U envelope, rail zones, and M3 mounting slots
- ``footprint_origin_from_anchor()`` / ``anchor_from_footprint_origin()`` transforms
- Panel-first ``gen_panel.py --panel-spec ... --svg-out ...`` with zero KiCad dependency
  and red collision highlighting for overlapping knob/patch rings
- ``eurorack_lint.py`` hard errors (>110 mm height, HP width overrun, <9 mm rail
  clearance, Doepfer power pinout mismatch, missing -12V/RED silkscreen, >0.05 mm
  cutout misalignment, aluminum PTH/B.Cu violations) and warnings (reverse-polarity,
  bulk decoupling, output series resistors, tight spacing, digital/clock EMC advisory)
- ``SKILL.md`` locked YAML frontmatter, line budget, and canonical GLOSSARY terms
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "packs" / "hardware" / "skills" / "eurorack-module"
SCRIPTS_DIR = SKILL_DIR / "scripts"
REFS_DIR = SKILL_DIR / "references"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _make_synthetic_pcb(
    *,
    width_mm: float = 39.0,
    height_mm: float = 108.0,
    thickness_mm: float = 1.6,
    footprints_sexp: str = "",
    extra_sexp: str = "",
    nets_sexp: str = "",
) -> str:
    """Build a minimal KiCad 10 .kicad_pcb S-expression for Tier 1 testing."""
    default_nets = (
        '\t(net 0 "")\n'
        '\t(net 1 "+12V")\n'
        '\t(net 2 "-12V")\n'
        '\t(net 3 "GND")\n'
        '\t(net 4 "AUDIO_OUT")\n'
        '\t(net 5 "OUT_RAW")\n'
    )
    nets_block = nets_sexp if nets_sexp else default_nets
    return (
        "(kicad_pcb\n"
        "\t(version 20241229)\n"
        '\t(generator "pcbnew")\n'
        "\t(general\n"
        f"\t\t(thickness {thickness_mm})\n"
        "\t)\n"
        "\t(layers\n"
        '\t\t(0 "F.Cu" signal)\n'
        '\t\t(31 "B.Cu" signal)\n'
        '\t\t(36 "B.SilkS" user "B.Silkscreen")\n'
        '\t\t(37 "F.SilkS" user "F.Silkscreen")\n'
        '\t\t(44 "Edge.Cuts" user)\n'
        '\t\t(48 "B.Fab" user)\n'
        '\t\t(49 "F.Fab" user)\n'
        "\t)\n"
        f"{nets_block}"
        f'\t(gr_line (start 0 0) (end {width_mm} 0) (layer "Edge.Cuts") (width 0.1))\n'
        f'\t(gr_line (start {width_mm} 0) (end {width_mm} {height_mm}) (layer "Edge.Cuts") (width 0.1))\n'
        f'\t(gr_line (start {width_mm} {height_mm}) (end 0 {height_mm}) (layer "Edge.Cuts") (width 0.1))\n'
        f'\t(gr_line (start 0 {height_mm}) (end 0 0) (layer "Edge.Cuts") (width 0.1))\n'
        f"{footprints_sexp}\n"
        f"{extra_sexp}\n"
        ")\n"
    )


def _power_header_fp(
    *,
    x: float = 20.0,
    y: float = 60.0,
    pin1_net: str = "-12V",
    pin2_net: str = "-12V",
    pin9_net: str = "+12V",
    pin10_net: str = "+12V",
) -> str:
    net_ids = {"": 0, "+12V": 1, "-12V": 2, "GND": 3}

    def _pad(num: int, px: float, py: float, nname: str) -> str:
        nid = net_ids.get(nname, 0)
        return (
            f'\t\t(pad "{num}" thru_hole circle (at {px} {py}) (size 1.7 1.7) '
            f'(drill 1.0) (layers "*.Cu" "*.Mask") (net {nid} "{nname}"))'
        )

    pads = [
        _pad(1, 0.0, 0.0, pin1_net),
        _pad(2, 2.54, 0.0, pin2_net),
        _pad(3, 0.0, 2.54, "GND"),
        _pad(4, 2.54, 2.54, "GND"),
        _pad(5, 0.0, 5.08, "GND"),
        _pad(6, 2.54, 5.08, "GND"),
        _pad(7, 0.0, 7.62, "GND"),
        _pad(8, 2.54, 7.62, "GND"),
        _pad(9, 0.0, 10.16, pin9_net),
        _pad(10, 2.54, 10.16, pin10_net),
    ]
    return (
        '\t(footprint "Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical"\n'
        '\t\t(layer "B.Cu")\n'
        f"\t\t(at {x} {y})\n"
        '\t\t(property "Reference" "J_PWR" (at 0 -2 0) (layer "B.SilkS"))\n'
        '\t\t(property "Value" "Conn_02x05_Odd_Even" (at 0 12 0) (layer "B.Fab"))\n'
        + "\n".join(pads)
        + "\n\t)"
    )


def _jack_fp(
    ref: str, x: float, y: float, tip_net: str = "AUDIO_OUT", tip_id: int = 4
) -> str:
    return (
        '\t(footprint "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles"\n'
        '\t\t(layer "F.Cu")\n'
        f"\t\t(at {x} {y})\n"
        f'\t\t(property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))\n'
        '\t\t(property "Value" "AudioJack2_SwitchT" (at 0 13 0) (layer "F.Fab"))\n'
        '\t\t(pad "S" thru_hole circle (at 0 0) (size 1.8 1.8) (drill 1.1) (layers "*.Cu" "*.Mask") (net 3 "GND"))\n'
        f'\t\t(pad "T" thru_hole circle (at 0 11.4) (size 1.8 1.8) (drill 1.1) (layers "*.Cu" "*.Mask") (net {tip_id} "{tip_net}"))\n'
        '\t\t(pad "TN" thru_hole circle (at 0 3.1) (size 1.8 1.8) (drill 1.1) (layers "*.Cu" "*.Mask"))\n'
        "\t)"
    )


def _pot_fp(ref: str, x: float, y: float) -> str:
    return (
        '\t(footprint "Potentiometer_THT:Potentiometer_Alpha_RD901F-40-00D_Single_Vertical"\n'
        '\t\t(layer "F.Cu")\n'
        f"\t\t(at {x} {y})\n"
        f'\t\t(property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))\n'
        '\t\t(property "Value" "10k" (at 0 8 0) (layer "F.Fab"))\n'
        '\t\t(pad "1" thru_hole circle (at 0 0) (size 1.8 1.8) (drill 1.0) (layers "*.Cu" "*.Mask") (net 3 "GND"))\n'
        "\t)"
    )


class TestCatalogAndReferences(unittest.TestCase):
    def test_catalog_has_all_7_verified_parts_and_schema(self) -> None:
        import eurorack_mech

        cat = eurorack_mech.load_catalog()
        expected_ids = {
            "WQP-PJ398SM",
            "RD901F-40-00D",
            "LED_D3.0mm",
            "LED_D5.0mm",
            "Toggle_SPDT_Submini",
            "Toggle_SPDT_Mini_1_4_40",
            "SW_Push_12mm",
            "Doepfer_Power_2x05",
            "Doepfer_Power_2x08",
        }
        self.assertEqual(set(cat.keys()), expected_ids)

        raw = json.loads((REFS_DIR / "eurorack_parts.json").read_text(encoding="utf-8"))
        required_keys = {
            "id",
            "footprint",
            "anchor_offset_mm",
            "panel_cutout_mm",
            "nut_od_mm",
            "default_knob_od_mm",
            "min_pitch_mm",
            "mount_side",
            "verified_kicad_version",
        }
        for item in raw["parts"]:
            self.assertTrue(
                required_keys.issubset(item.keys()), f"Missing keys in {item}"
            )
            self.assertIn(":", item["footprint"])
            self.assertEqual(len(item["anchor_offset_mm"]), 2)

    def test_catalog_layering_overrides_and_adds_parts(self) -> None:
        import eurorack_mech

        with tempfile.TemporaryDirectory() as td:
            extra = Path(td) / "project_parts.json"
            extra.write_text(
                json.dumps(
                    {
                        "parts": [
                            {
                                "id": "Custom_Switch",
                                "footprint": "Button_Switch_THT:SW_Push_1P1T_NO_6x6mm_H9.5mm",
                                "anchor_offset_mm": [3.25, 2.25],
                                "panel_cutout_mm": 4.2,
                                "nut_od_mm": 0.0,
                                "default_knob_od_mm": 6.0,
                                "min_pitch_mm": 10.0,
                                "mount_side": "F",
                                "verified_kicad_version": "10.0.1",
                            },
                            {
                                "id": "WQP-PJ398SM",
                                "footprint": "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles",
                                "anchor_offset_mm": [0.0, 6.48],
                                "panel_cutout_mm": 6.5,
                                "nut_od_mm": 8.0,
                                "default_knob_od_mm": 11.0,
                                "min_pitch_mm": 12.5,
                                "mount_side": "F",
                                "verified_kicad_version": "10.0.1",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            cat = eurorack_mech.load_catalog(extra)
            self.assertIn("Custom_Switch", cat)
            self.assertAlmostEqual(cat["WQP-PJ398SM"].panel_cutout_mm, 6.5)
            self.assertIn("RD901F-40-00D", cat)

    def test_analog_2l_kicad_happy_template(self) -> None:
        tpl_path = REFS_DIR / "eurorack-analog-2l.kicad-happy.json"
        self.assertTrue(tpl_path.is_file())
        data = json.loads(tpl_path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["preferred_suppliers"], ["lcsc"])
        vo = data["analysis"]["power_rails"]["voltage_overrides"]
        self.assertEqual(vo["+12V"], 12.0)
        self.assertEqual(vo["-12V"], -12.0)
        rule_ids = {s["rule_id"] for s in data["suppressions"]}
        self.assertEqual(rule_ids, {"IO-001", "GP-001", "RP-001"})

    def test_standards_reference_exists(self) -> None:
        std_path = REFS_DIR / "eurorack-standards.md"
        self.assertTrue(std_path.is_file())
        text = std_path.read_text(encoding="utf-8")
        self.assertIn("128.5", text)
        self.assertIn("110.0", text)
        self.assertIn("-12V", text)
        self.assertIn("2.0 mm", text)
        self.assertIn("9.5 mm", text)
        self.assertIn("12.0 mm", text)
        self.assertIn("9.0 mm", text)

    def test_compact_catalog_defaults_for_jack_and_pot(self) -> None:
        import eurorack_mech

        cat = eurorack_mech.load_catalog()
        jack = cat["WQP-PJ398SM"]
        self.assertAlmostEqual(jack.default_knob_od_mm, 9.0)
        self.assertAlmostEqual(jack.min_pitch_mm, 9.5)

        pot = cat["RD901F-40-00D"]
        self.assertAlmostEqual(pot.default_knob_od_mm, 12.0)


class TestEurorackMech(unittest.TestCase):
    def test_hp_spec_doepfer_3u_envelope_and_slots(self) -> None:
        import eurorack_mech

        s8 = eurorack_mech.hp_spec(8)
        self.assertEqual(s8.hp, 8)
        self.assertAlmostEqual(s8.panel_height_mm, 128.5)
        self.assertAlmostEqual(s8.panel_width_mm, 40.30, places=2)
        self.assertAlmostEqual(s8.pcb_max_width_mm, round(s8.panel_width_mm - 0.6, 2))
        self.assertAlmostEqual(s8.pcb_max_height_mm, 110.0)
        self.assertAlmostEqual(s8.rail_clearance_mm, 9.0)
        self.assertEqual(len(s8.mounting_slots_mm), 2)
        self.assertEqual(s8.mounting_slot_size_mm, (5.5, 3.2))
        for _, sy in s8.mounting_slots_mm:
            self.assertIn(round(sy, 1), (3.0, 125.5))

        s10 = eurorack_mech.hp_spec(10)
        self.assertEqual(len(s10.mounting_slots_mm), 4)

        s4 = eurorack_mech.hp_spec(4)
        self.assertAlmostEqual(s4.panel_width_mm, 20.00, places=2)
        self.assertEqual(len(s4.mounting_slots_mm), 2)

        with self.assertRaises(ValueError):
            eurorack_mech.hp_spec(0)

    def test_anchor_transform_round_trip(self) -> None:
        import eurorack_mech

        for rot in (0.0, 90.0, 180.0, 270.0):
            ox, oy = eurorack_mech.footprint_origin_from_anchor(
                20.0, 50.0, (7.5, 2.5), rot_deg=rot, side="F"
            )
            ax, ay = eurorack_mech.anchor_from_footprint_origin(
                ox, oy, (7.5, 2.5), rot_deg=rot, side="F"
            )
            self.assertAlmostEqual(ax, 20.0, places=4)
            self.assertAlmostEqual(ay, 50.0, places=4)

        # Verify rot=90 matches KiCad CCW convention: (7.5, 2.5) -> (+2.5, -7.5)
        ox90, oy90 = eurorack_mech.footprint_origin_from_anchor(
            20.0, 50.0, (7.5, 2.5), rot_deg=90.0, side="F"
        )
        self.assertAlmostEqual(ox90, 17.5, places=4)
        self.assertAlmostEqual(oy90, 57.5, places=4)


class TestGenPanelSvgZeroKiCad(unittest.TestCase):
    def test_panel_first_svg_preview_and_collision_highlighting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            spec_path = td_path / "panel.json"
            svg_path = td_path / "panel.svg"

            # Two potentiometers only 8 mm apart (nut OD 10 mm -> hard physical overlap -> red highlight)
            spec_data = {
                "name": "test-mod",
                "hp": 8,
                "material": "fr4",
                "pcb_origin": [0.3, 9.25],
                "pcb_size": [39.7, 110.0],
                "controls": [
                    {
                        "ref": "RV1",
                        "part_id": "RD901F-40-00D",
                        "x": 15.0,
                        "y": 40.0,
                        "label": "GAIN",
                    },
                    {
                        "ref": "RV2",
                        "part_id": "RD901F-40-00D",
                        "x": 23.0,
                        "y": 40.0,
                        "label": "DECAY",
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
                        "x": 28.0,
                        "y": 105.0,
                        "label": "OUT",
                    },
                ],
                "silkscreen": [
                    {"text": "TEST MOD", "x": 20.15, "y": 13.0, "size_mm": 2.0}
                ],
            }
            spec_path.write_text(json.dumps(spec_data), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--svg-out",
                    str(svg_path),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                proc.returncode, 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
            )
            self.assertTrue(svg_path.is_file())
            svg = svg_path.read_text(encoding="utf-8")
            self.assertIn("<svg", svg)
            self.assertIn("128.5mm", svg)
            self.assertIn('stroke="#e53935"', svg)  # red collision highlight
            self.assertIn("GAIN", svg)
            self.assertIn("TEST MOD", svg)

            payload = json.loads(proc.stdout)
            self.assertGreaterEqual(len(payload["collisions"]), 1)
            self.assertEqual(payload["hp"], 8)

    def test_knob_edge_overhang_is_advisory_while_nut_edge_encroachment_is_hard_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # Case A: 4 HP (20.0 mm wide), pot with 15 mm knob at x=6.0 -> knob overhangs left edge (-1.5 mm),
            # but nut (10 mm OD -> x=[1.0, 11.0]) and cutout (7.2 mm) stay cleanly inside panel bounds.
            advisory_spec = td_path / "advisory.json"
            advisory_svg = td_path / "advisory.svg"
            advisory_spec.write_text(
                json.dumps(
                    {
                        "name": "adv-4hp",
                        "hp": 4,
                        "material": "fr4",
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 6.0,
                                "y": 40.0,
                                "knob_od_mm": 15.0,
                                "label": "FREQ",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            proc_adv = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(advisory_spec),
                    "--svg-out",
                    str(advisory_svg),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_adv.returncode, 0, proc_adv.stderr)
            payload_adv = json.loads(proc_adv.stdout)
            self.assertEqual(
                payload_adv["collisions"],
                [],
                f"Expected no hard collisions: {payload_adv}",
            )
            self.assertIn("advisories", payload_adv)
            adv_kinds = {a["kind"] for a in payload_adv["advisories"]}
            self.assertIn("panel_edge_overhang", adv_kinds)
            svg_adv = advisory_svg.read_text(encoding="utf-8")
            self.assertNotIn('stroke="#e53935"', svg_adv)

            # Case B: pot at x=4.0 -> nut (10 mm OD -> x=-1.0) encroaches left panel edge -> hard error!
            hard_spec = td_path / "hard.json"
            hard_svg = td_path / "hard.svg"
            hard_spec.write_text(
                json.dumps(
                    {
                        "name": "hard-4hp",
                        "hp": 4,
                        "material": "fr4",
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 4.0,
                                "y": 40.0,
                                "label": "FREQ",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            proc_hard = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(hard_spec),
                    "--svg-out",
                    str(hard_svg),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_hard.returncode, 0, proc_hard.stderr)
            payload_hard = json.loads(proc_hard.stdout)
            hard_kinds = {c["kind"] for c in payload_hard["collisions"]}
            self.assertIn("panel_edge_encroachment", hard_kinds)
            self.assertIn('stroke="#e53935"', hard_svg.read_text(encoding="utf-8"))

    def test_knob_ring_overlap_is_advisory_while_cutout_nut_overlap_is_hard_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Two pots 11.0 mm apart with 15.0 mm knobs: nuts (10.0 mm) clear, knobs overlap -> advisory only
            spec_path = td_path / "knob_overlap.json"
            svg_path = td_path / "knob_overlap.svg"
            spec_path.write_text(
                json.dumps(
                    {
                        "name": "knob-overlap",
                        "hp": 8,
                        "material": "fr4",
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 14.0,
                                "y": 40.0,
                                "knob_od_mm": 15.0,
                            },
                            {
                                "ref": "RV2",
                                "part_id": "RD901F-40-00D",
                                "x": 25.0,
                                "y": 40.0,
                                "knob_od_mm": 15.0,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--svg-out",
                    str(svg_path),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(
                payload["collisions"], [], f"Expected no hard collisions: {payload}"
            )
            adv_kinds = {a["kind"] for a in payload.get("advisories", [])}
            self.assertIn("knob_ring_overlap", adv_kinds)
            self.assertNotIn('stroke="#e53935"', svg_path.read_text(encoding="utf-8"))

    def test_panel_spec_rev_auto_silkscreen_fr4_aluminum_and_explicit_override(
        self,
    ) -> None:
        import eurorack_mech
        import gen_panel

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 1. FR4 with rev="1.0" -> auto-places "Rev 1.0" on B.SilkS
            fr4_path = td_path / "fr4.json"
            fr4_path.write_text(
                json.dumps(
                    {
                        "name": "mod-fr4",
                        "hp": 8,
                        "material": "fr4",
                        "rev": "1.0",
                        "controls": [
                            {
                                "ref": "J1",
                                "part_id": "WQP-PJ398SM",
                                "x": 20.0,
                                "y": 100.0,
                            }
                        ],
                        "silkscreen": [{"text": "MOD", "x": 20.15, "y": 14.0}],
                    }
                ),
                encoding="utf-8",
            )
            fr4_spec = eurorack_mech.load_panel_spec(fr4_path)
            self.assertEqual(fr4_spec.rev, "1.0")
            fr4_silk = gen_panel.resolve_silkscreen(
                fr4_spec.spec,
                fr4_spec.material,
                fr4_spec.silkscreen,
                rev=fr4_spec.rev,
                cutouts=gen_panel.resolve_controls_from_panel_spec(
                    fr4_spec, eurorack_mech.load_catalog()
                ),
            )
            rev_entries_fr4 = [
                s for s in fr4_silk if "rev" in s.text.lower() or "1.0" in s.text
            ]
            self.assertEqual(len(rev_entries_fr4), 1)
            self.assertEqual(rev_entries_fr4[0].layer, "B.SilkS")
            self.assertGreaterEqual(rev_entries_fr4[0].y, 9.0)
            self.assertLessEqual(rev_entries_fr4[0].y, 119.5)

            # 2. Aluminum with rev="v1.0" -> auto-places "v1.0" on F.SilkS (EU-007 clean)
            alu_path = td_path / "alu.json"
            alu_path.write_text(
                json.dumps(
                    {
                        "name": "mod-alu",
                        "hp": 8,
                        "material": "aluminum",
                        "rev": "v1.0",
                        "controls": [
                            {
                                "ref": "J1",
                                "part_id": "WQP-PJ398SM",
                                "x": 20.0,
                                "y": 100.0,
                            }
                        ],
                        "silkscreen": [{"text": "MOD", "x": 20.15, "y": 14.0}],
                    }
                ),
                encoding="utf-8",
            )
            alu_spec = eurorack_mech.load_panel_spec(alu_path)
            alu_silk = gen_panel.resolve_silkscreen(
                alu_spec.spec,
                alu_spec.material,
                alu_spec.silkscreen,
                rev=alu_spec.rev,
                cutouts=gen_panel.resolve_controls_from_panel_spec(
                    alu_spec, eurorack_mech.load_catalog()
                ),
            )
            rev_entries_alu = [s for s in alu_silk if "v1.0" in s.text.lower()]
            self.assertEqual(len(rev_entries_alu), 1)
            self.assertEqual(rev_entries_alu[0].layer, "F.SilkS")
            self.assertFalse(any(s.layer.startswith("B.") for s in alu_silk))

            # 3. Explicit revision label already in silkscreen[] -> skip auto-emit
            exp_path = td_path / "explicit.json"
            exp_path.write_text(
                json.dumps(
                    {
                        "name": "mod-exp",
                        "hp": 8,
                        "material": "fr4",
                        "rev": "1.0",
                        "controls": [],
                        "silkscreen": [{"text": "MOD Rev A", "x": 20.15, "y": 14.0}],
                    }
                ),
                encoding="utf-8",
            )
            exp_spec = eurorack_mech.load_panel_spec(exp_path)
            exp_silk = gen_panel.resolve_silkscreen(
                exp_spec.spec,
                exp_spec.material,
                exp_spec.silkscreen,
                rev=exp_spec.rev,
            )
            self.assertEqual(len(exp_silk), 1)
            self.assertEqual(exp_silk[0].text, "MOD Rev A")

    def test_resolve_silkscreen_control_labels_clamping_flip_dedup_and_opt_out(
        self,
    ) -> None:
        import eurorack_mech
        import gen_panel

        es = eurorack_mech.hp_spec(
            4
        )  # 20.0 x 128.5 mm, rail_clearance=9.0 -> y_band=[10.0, 118.5]
        # 1. Normal center control, top-clamped control, bottom-flip control, and edge-clamped long label
        cutouts = [
            # Normal: y=50, knob=12 -> raw_top_y = 50 - 6 - 1.2 = 42.8
            gen_panel.ResolvedCutout(
                "RV1", "RD901F-40-00D", 10.0, 50.0, 7.2, 10.0, 12.0, "GAIN"
            ),
            # Near top rail, outside clearance after clamp: y=16.5, knob=12 (r=6 -> top=10.5)
            # raw_top_y = 9.3 -> clamped to 10.0 (< 10.5, no intrusion -> stays above at 10.0)
            gen_panel.ResolvedCutout(
                "RV2", "RD901F-40-00D", 10.0, 16.5, 7.2, 10.0, 12.0, "TOP"
            ),
            # Very close to top rail: y=15.0, knob=12 (r=6 -> top=9.0)
            # raw_top_y = 7.8 -> clamped to 10.0 (> 9.0, intrudes into clearance!) -> flips below to 15+6+1.2 = 22.2
            gen_panel.ResolvedCutout(
                "RV3", "RD901F-40-00D", 10.0, 15.0, 7.2, 10.0, 12.0, "FLIP"
            ),
            # Edge column with long label: x=5.0, text="THRESHOLD" (9 chars)
            # half_w = 0.5 * (0.85 * 1.5 * 9 + 0.20) = 5.8375 -> x_min = 6.3375
            gen_panel.ResolvedCutout(
                "J1", "WQP-PJ398SM", 5.0, 95.0, 6.2, 8.0, 9.0, "THRESHOLD"
            ),
            # Empty label -> skipped
            gen_panel.ResolvedCutout(
                "J2", "WQP-PJ398SM", 15.0, 95.0, 6.2, 8.0, 9.0, "   "
            ),
        ]
        # Explicit silkscreen near left edge must NOT be clamped
        explicit = [
            eurorack_mech.SilkscreenText(
                text="RAW",
                x=1.5,
                y=115.0,
                size_mm=1.2,
                thickness_mm=0.15,
                layer="F.SilkS",
            ),
        ]

        resolved = gen_panel.resolve_silkscreen(es, "fr4", explicit, cutouts=cutouts)
        by_text = {s.text: s for s in resolved}

        # Explicit untouched
        self.assertAlmostEqual(by_text["RAW"].x, 1.5, places=3)
        self.assertAlmostEqual(by_text["RAW"].y, 115.0, places=3)

        # Normal control label
        self.assertIn("GAIN", by_text)
        self.assertEqual(by_text["GAIN"].layer, "F.SilkS")
        self.assertAlmostEqual(by_text["GAIN"].size_mm, 1.5, places=3)
        self.assertAlmostEqual(by_text["GAIN"].thickness_mm, 0.20, places=3)
        self.assertAlmostEqual(by_text["GAIN"].x, 10.0, places=3)
        self.assertAlmostEqual(by_text["GAIN"].y, 42.8, places=3)

        # Rail-clamped top label
        self.assertAlmostEqual(by_text["TOP"].y, 10.0, places=3)

        # Flipped-below label
        self.assertAlmostEqual(by_text["FLIP"].y, 22.2, places=3)

        # Horizontally clamped edge label
        expected_half_w = 0.5 * (0.85 * 1.5 * len("THRESHOLD") + 0.20)
        self.assertAlmostEqual(
            by_text["THRESHOLD"].x, round(expected_half_w + 0.5, 3), places=3
        )
        self.assertGreaterEqual(by_text["THRESHOLD"].x - expected_half_w, 0.5 - 1e-3)
        self.assertLessEqual(
            by_text["THRESHOLD"].x + expected_half_w, es.panel_width_mm - 0.5 + 1e-3
        )

        # Empty label was skipped
        self.assertEqual(len(resolved), 5)

        # Idempotency: calling resolve_silkscreen a second time does not duplicate labels
        resolved_again = gen_panel.resolve_silkscreen(
            es, "fr4", resolved, cutouts=cutouts
        )
        self.assertEqual(resolved_again, resolved)

        # Deduplication: case-insensitive trimmed text equality AND <= 4.0 mm proximity
        dedup_explicit = [
            eurorack_mech.SilkscreenText(
                text="  gain ", x=10.0, y=115.0, layer="F.SilkS"
            ),
            eurorack_mech.SilkscreenText(
                text="CUSTOM", x=10.0, y=24.0, layer="F.SilkS"
            ),  # 1.8 mm from FLIP (10, 22.2)
            eurorack_mech.SilkscreenText(
                text="TOP", x=10.0, y=10.0, layer="B.SilkS"
            ),  # B.SilkS does NOT dedup F.SilkS
        ]
        dedup_res = gen_panel.resolve_silkscreen(
            es, "fr4", dedup_explicit, cutouts=cutouts
        )
        auto_front = [
            s for s in dedup_res[len(dedup_explicit) :] if s.layer == "F.SilkS"
        ]
        auto_texts = {s.text for s in auto_front}
        self.assertNotIn("GAIN", auto_texts)
        self.assertNotIn("FLIP", auto_texts)
        self.assertIn("TOP", auto_texts)
        self.assertIn("THRESHOLD", auto_texts)

        # Opt-out via Python API
        opted_out = gen_panel.resolve_silkscreen(
            es, "fr4", explicit, cutouts=cutouts, emit_control_labels=False
        )
        self.assertEqual(opted_out, explicit)

    def test_svg_parity_and_cli_no_control_labels_opt_out(self) -> None:
        import eurorack_mech
        import gen_panel

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            spec_path = td_path / "panel.json"
            svg_default = td_path / "default.svg"
            svg_no_lbl = td_path / "no_labels.svg"

            spec_data = {
                "name": "parity-mod",
                "hp": 4,
                "material": "fr4",
                "controls": [
                    {
                        "ref": "RV1",
                        "part_id": "RD901F-40-00D",
                        "x": 10.0,
                        "y": 40.0,
                        "label": "DRIVE",
                    },
                    {
                        "ref": "J1",
                        "part_id": "WQP-PJ398SM",
                        "x": 5.0,
                        "y": 100.0,
                        "label": "AUDIO_IN",
                    },
                ],
                "silkscreen": [
                    {"text": "HEADER", "x": 10.0, "y": 14.0, "size_mm": 1.8},
                ],
            }
            spec_path.write_text(json.dumps(spec_data), encoding="utf-8")

            # Default CLI run emits control labels matching resolve_silkscreen()
            proc_def = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--svg-out",
                    str(svg_default),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_def.returncode, 0, proc_def.stderr)
            svg_text = svg_default.read_text(encoding="utf-8")

            pspec = eurorack_mech.load_panel_spec(spec_path)
            cutouts = gen_panel.resolve_controls_from_panel_spec(
                pspec, eurorack_mech.load_catalog()
            )
            expected_front = [
                s
                for s in gen_panel.resolve_silkscreen(
                    pspec.spec,
                    pspec.material,
                    pspec.silkscreen,
                    rev=pspec.rev,
                    cutouts=cutouts,
                )
                if s.layer == "F.SilkS"
            ]
            svg_texts = re.findall(
                r'<text x="([0-9.]+)" y="([0-9.]+)"[^>]*font-size="([0-9.]+)"[^>]*>([^<]+)</text>',
                svg_text,
            )
            self.assertEqual(len(svg_texts), len(expected_front))
            for (sx, sy, ssz, stxt), exp in zip(svg_texts, expected_front):
                self.assertEqual(stxt, exp.text)
                self.assertAlmostEqual(float(sx), exp.x, places=2)
                self.assertAlmostEqual(float(sy), exp.y, places=2)
                self.assertAlmostEqual(float(ssz), exp.size_mm, places=2)

            # --no-control-labels suppresses auto-emitted control labels while keeping explicit HEADER
            proc_no = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--svg-out",
                    str(svg_no_lbl),
                    "--no-control-labels",
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_no.returncode, 0, proc_no.stderr)
            svg_no_text = svg_no_lbl.read_text(encoding="utf-8")
            self.assertIn("HEADER", svg_no_text)
            self.assertNotIn(">DRIVE<", svg_no_text)
            self.assertNotIn(">AUDIO_IN<", svg_no_text)


class TestEurorackLint(unittest.TestCase):
    def _run_lint(self, *args: str) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "eurorack_lint.py"), *args, "--json"],
            check=False,
            capture_output=True,
            text=True,
        )
        data = json.loads(proc.stdout)
        return proc.returncode, data

    def test_height_width_and_rail_clearance_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb = Path(td) / "too_big.kicad_pcb"
            # Height 115 mm (>110), Width 42 mm (>39.7 for 8HP)
            pcb.write_text(
                _make_synthetic_pcb(width_mm=42.0, height_mm=115.0), encoding="utf-8"
            )
            rc, data = self._run_lint(str(pcb), "--hp", "8", "--offset-y", "5.0")
            self.assertNotEqual(rc, 0)
            codes = {f["code"] for f in data["errors"]}
            self.assertIn("EU-001", codes)  # height > 110
            self.assertIn("EU-002", codes)  # width > HP envelope
            self.assertIn("EU-003", codes)  # rail clearance < 9.0

    def test_power_pinout_mismatch_and_missing_red_silkscreen(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb = Path(td) / "bad_pwr.kicad_pcb"
            # Swapped +12V and -12V on power header, and no -12V / RED silkscreen
            fps = _power_header_fp(
                pin1_net="+12V", pin2_net="+12V", pin9_net="-12V", pin10_net="-12V"
            )
            pcb.write_text(_make_synthetic_pcb(footprints_sexp=fps), encoding="utf-8")
            rc, data = self._run_lint(str(pcb), "--hp", "8")
            self.assertNotEqual(rc, 0)
            codes = {f["code"] for f in data["errors"]}
            self.assertIn("EU-004", codes)
            self.assertIn("EU-005", codes)

    def test_panel_cutout_misalignment_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ctrl = td_path / "ctrl.kicad_pcb"
            panel = td_path / "panel.kicad_pcb"

            # Control PCB has J1 at origin (10, 80) -> anchor at (10, 86.48).
            # With offset (0.3, 9.25), expected panel cutout is at (10.3, 95.73).
            ctrl_fps = _power_header_fp() + "\n" + _jack_fp("J1", 10.0, 80.0)
            ctrl_extra = '\t(gr_text "-12V RED" (at 20 55) (layer "B.SilkS"))'
            ctrl.write_text(
                _make_synthetic_pcb(footprints_sexp=ctrl_fps, extra_sexp=ctrl_extra),
                encoding="utf-8",
            )

            # Panel has cutout shifted by 0.25 mm (>0.05 mm tolerance!)
            panel_fp = (
                '\t(footprint "Eurorack:Cutout"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 10.55 95.73)\n"
                '\t\t(property "Reference" "H_J1" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "" np_thru_hole circle (at 0 0) (size 6.2 6.2) (drill 6.2) (layers "*.Cu" "*.Mask"))\n'
                "\t)"
            )
            panel.write_text(
                _make_synthetic_pcb(
                    width_mm=40.3, height_mm=128.5, footprints_sexp=panel_fp
                ),
                encoding="utf-8",
            )
            rc, data = self._run_lint(
                str(ctrl),
                "--hp",
                "8",
                "--panel",
                str(panel),
                "--offset-x",
                "0.3",
                "--offset-y",
                "9.25",
            )
            self.assertNotEqual(rc, 0)
            codes = {f["code"] for f in data["errors"]}
            self.assertIn("EU-006", codes)

    def test_aluminum_pth_and_bcu_violation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            panel = Path(td) / "alu-panel.kicad_pcb"
            bad_fp = (
                '\t(footprint "MountingHole:BadPTH"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 15 40)\n"
                '\t\t(property "Reference" "H1" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "1" thru_hole circle (at 0 0) (size 7.0 7.0) (drill 6.2) (layers "*.Cu" "*.Mask"))\n'
                "\t)"
            )
            bad_track = '\t(segment (start 10 20) (end 20 20) (width 0.25) (layer "B.Cu") (net 0))'
            panel.write_text(
                _make_synthetic_pcb(
                    width_mm=40.3,
                    height_mm=128.5,
                    thickness_mm=1.6,
                    footprints_sexp=bad_fp,
                    extra_sexp=bad_track,
                ),
                encoding="utf-8",
            )
            rc, data = self._run_lint(str(panel), "--hp", "8", "--material", "aluminum")
            self.assertNotEqual(rc, 0)
            codes = {f["code"] for f in data["errors"]}
            self.assertIn("EU-007", codes)

    def test_warnings_and_digital_emc_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pcb = td_path / "warnings.kicad_pcb"
            cfg = td_path / ".kicad-happy.json"
            cfg.write_text(
                (REFS_DIR / "eurorack-analog-2l.kicad-happy.json").read_text(
                    encoding="utf-8"
                ),
                encoding="utf-8",
            )

            # Valid power header + -12V RED silkscreen, but:
            # - no reverse polarity diodes (EU-W01)
            # - no bulk >=10uF electrolytic caps (EU-W02)
            # - output jack without 1k series resistor (EU-W03)
            # - two jacks 9.0 mm apart (<9.5 mm) (EU-W04)
            # - SPI_CLK net present with analog-2l EMC suppressions (EU-W05)
            nets = (
                '\t(net 0 "")\n'
                '\t(net 1 "+12V")\n'
                '\t(net 2 "-12V")\n'
                '\t(net 3 "GND")\n'
                '\t(net 4 "AUDIO_OUT")\n'
                '\t(net 5 "SPI_CLK")\n'
            )
            fps = (
                _power_header_fp()
                + "\n"
                + _jack_fp("J_OUT", 10.0, 80.0, tip_net="AUDIO_OUT", tip_id=4)
                + "\n"
                + _jack_fp("J_IN", 19.0, 80.0, tip_net="SPI_CLK", tip_id=5)
            )
            extra = '\t(gr_text "-12V RED" (at 20 55) (layer "B.SilkS"))'
            pcb.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=fps, extra_sexp=extra, nets_sexp=nets
                ),
                encoding="utf-8",
            )

            rc, data = self._run_lint(
                str(pcb), "--hp", "8", "--kicad-happy-config", str(cfg)
            )
            self.assertEqual(rc, 0, f"Unexpected hard errors: {data['errors']}")
            wcodes = {f["code"] for f in data["warnings"]}
            self.assertIn("EU-W01", wcodes)
            self.assertIn("EU-W02", wcodes)
            self.assertIn("EU-W03", wcodes)
            self.assertIn("EU-W04", wcodes)
            self.assertIn("EU-W05", wcodes)

            # --strict promotes warnings to non-zero exit
            rc_strict, _ = self._run_lint(
                str(pcb), "--hp", "8", "--kicad-happy-config", str(cfg), "--strict"
            )
            self.assertNotEqual(rc_strict, 0)

    def test_dense_2wide_4hp_and_3wide_6hp_jacks_pass_without_pitch_warning(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 2-wide WQP-PJ398SM on 4 HP (19.4 mm max PCB width) at 9.6 mm pitch
            pcb_4hp = td_path / "dense_4hp.kicad_pcb"
            fps_4hp = (
                _jack_fp("J1", 4.9, 80.0, tip_net="IN1", tip_id=4)
                + "\n"
                + _jack_fp("J2", 14.5, 80.0, tip_net="IN2", tip_id=5)
            )
            pcb_4hp.write_text(
                _make_synthetic_pcb(
                    width_mm=19.4, height_mm=108.0, footprints_sexp=fps_4hp
                ),
                encoding="utf-8",
            )
            rc4, data4 = self._run_lint(str(pcb_4hp), "--hp", "4")
            self.assertEqual(
                rc4, 0, f"Unexpected errors on 4HP 2-wide: {data4['errors']}"
            )
            wcodes4 = {f["code"] for f in data4["warnings"]}
            self.assertNotIn(
                "EU-W04", wcodes4, f"False EU-W04 on 4HP 2-wide: {data4['warnings']}"
            )

            # 3-wide WQP-PJ398SM on 6 HP (29.4 mm max PCB width) at 9.5 mm pitch
            pcb_6hp = td_path / "dense_6hp.kicad_pcb"
            fps_6hp = (
                _jack_fp("J1", 5.2, 80.0, tip_net="IN1", tip_id=4)
                + "\n"
                + _jack_fp("J2", 14.7, 80.0, tip_net="IN2", tip_id=5)
                + "\n"
                + _jack_fp("J3", 24.2, 80.0, tip_net="IN3", tip_id=5)
            )
            pcb_6hp.write_text(
                _make_synthetic_pcb(
                    width_mm=29.4, height_mm=108.0, footprints_sexp=fps_6hp
                ),
                encoding="utf-8",
            )
            rc6, data6 = self._run_lint(str(pcb_6hp), "--hp", "6")
            self.assertEqual(
                rc6, 0, f"Unexpected errors on 6HP 3-wide: {data6['errors']}"
            )
            wcodes6 = {f["code"] for f in data6["warnings"]}
            self.assertNotIn(
                "EU-W04", wcodes6, f"False EU-W04 on 6HP 3-wide: {data6['warnings']}"
            )

    def test_eu_w04_honors_panel_spec_knob_od_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Case A: Two RD901F pots 11.0 mm apart (anchor offset [7.5, 2.5]).
            # Default knob OD is 12.0 mm (would warn), but panel.json overrides to 10.0 mm slimline knobs -> no EU-W04!
            pcb_a = td_path / "slim_knobs.kicad_pcb"
            spec_a = td_path / "slim_knobs.json"
            fps_a = _pot_fp("RV1", 5.0, 30.0) + "\n" + _pot_fp("RV2", 16.0, 30.0)
            pcb_a.write_text(
                _make_synthetic_pcb(
                    width_mm=39.7, height_mm=108.0, footprints_sexp=fps_a
                ),
                encoding="utf-8",
            )
            spec_a.write_text(
                json.dumps(
                    {
                        "name": "slim",
                        "hp": 8,
                        "material": "fr4",
                        "pcb_origin": [0.3, 9.25],
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 12.8,
                                "y": 41.75,
                                "knob_od_mm": 10.0,
                            },
                            {
                                "ref": "RV2",
                                "part_id": "RD901F-40-00D",
                                "x": 23.8,
                                "y": 41.75,
                                "knob_od_mm": 10.0,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            rc_a, data_a = self._run_lint(str(pcb_a), "--panel-spec", str(spec_a))
            self.assertEqual(rc_a, 0, f"Unexpected errors: {data_a['errors']}")
            wcodes_a = {f["code"] for f in data_a["warnings"]}
            self.assertNotIn(
                "EU-W04",
                wcodes_a,
                f"EU-W04 ignored knob_od_mm=10.0 override: {data_a['warnings']}",
            )

            # Case B: Two RD901F pots 15.0 mm apart (clean at 12.0 mm default), but panel.json overrides to 18.0 mm -> EU-W04!
            pcb_b = td_path / "big_knobs.kicad_pcb"
            spec_b = td_path / "big_knobs.json"
            fps_b = _pot_fp("RV1", 5.0, 30.0) + "\n" + _pot_fp("RV2", 20.0, 30.0)
            pcb_b.write_text(
                _make_synthetic_pcb(
                    width_mm=39.7, height_mm=108.0, footprints_sexp=fps_b
                ),
                encoding="utf-8",
            )
            spec_b.write_text(
                json.dumps(
                    {
                        "name": "big",
                        "hp": 8,
                        "material": "fr4",
                        "pcb_origin": [0.3, 9.25],
                        "controls": [
                            {
                                "ref": "RV1",
                                "part_id": "RD901F-40-00D",
                                "x": 12.8,
                                "y": 41.75,
                                "knob_od_mm": 18.0,
                            },
                            {
                                "ref": "RV2",
                                "part_id": "RD901F-40-00D",
                                "x": 27.8,
                                "y": 41.75,
                                "knob_od_mm": 18.0,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            rc_b, data_b = self._run_lint(str(pcb_b), "--panel-spec", str(spec_b))
            self.assertEqual(rc_b, 0, f"Unexpected errors: {data_b['errors']}")
            wcodes_b = {f["code"] for f in data_b["warnings"]}
            self.assertIn(
                "EU-W04",
                wcodes_b,
                f"EU-W04 ignored knob_od_mm=18.0 override: {data_b['warnings']}",
            )

    def test_panel_cutout_overlap_and_edge_encroachment_are_hard_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            panel = Path(td) / "bad_panel.kicad_pcb"
            # Two 6.2 mm NPTH cutouts only 5.0 mm apart (overlap!) and one at x=2.0 (encroaches left edge!)
            fps = (
                '\t(footprint "Eurorack:Cutout"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 2.0 50.0)\n"
                '\t\t(property "Reference" "H_J1" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "" np_thru_hole circle (at 0 0) (size 6.2 6.2) (drill 6.2) (layers "*.Mask"))\n'
                "\t)\n"
                '\t(footprint "Eurorack:Cutout"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 15.0 80.0)\n"
                '\t\t(property "Reference" "H_J2" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "" np_thru_hole circle (at 0 0) (size 6.2 6.2) (drill 6.2) (layers "*.Mask"))\n'
                "\t)\n"
                '\t(footprint "Eurorack:Cutout"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 20.0 80.0)\n"
                '\t\t(property "Reference" "H_J3" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "" np_thru_hole circle (at 0 0) (size 6.2 6.2) (drill 6.2) (layers "*.Mask"))\n'
                "\t)"
            )
            panel.write_text(
                _make_synthetic_pcb(
                    width_mm=40.3, height_mm=128.5, footprints_sexp=fps
                ),
                encoding="utf-8",
            )
            rc, data = self._run_lint(str(panel), "--hp", "8", "--material", "fr4")
            self.assertNotEqual(rc, 0)
            codes = {f["code"] for f in data["errors"]}
            self.assertIn("EU-008", codes)
            self.assertGreaterEqual(
                len([f for f in data["errors"] if f["code"] == "EU-008"]), 2
            )

    def test_silk_rev_warning_and_strict_error_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Panel without any revision silkscreen -> SILK-REV warning, promoted to error under --strict
            no_rev = td_path / "no_rev.kicad_pcb"
            no_rev.write_text(
                _make_synthetic_pcb(width_mm=40.3, height_mm=128.5, thickness_mm=1.6),
                encoding="utf-8",
            )
            rc, data = self._run_lint(str(no_rev), "--hp", "8", "--material", "fr4")
            self.assertEqual(rc, 0, f"Unexpected errors: {data['errors']}")
            self.assertIn("SILK-REV", {f["code"] for f in data["warnings"]})

            rc_strict, data_strict = self._run_lint(
                str(no_rev), "--hp", "8", "--material", "fr4", "--strict"
            )
            self.assertNotEqual(rc_strict, 0)
            self.assertIn("SILK-REV", {f["code"] for f in data_strict["errors"]})

            # FR4 panel with B.SilkS "Rev 1.0" -> passes --strict cleanly
            fr4_rev = td_path / "fr4_rev.kicad_pcb"
            fr4_rev.write_text(
                _make_synthetic_pcb(
                    width_mm=40.3,
                    height_mm=128.5,
                    thickness_mm=1.6,
                    extra_sexp='\t(gr_text "Rev 1.0" (at 20.15 116.5) (layer "B.SilkS"))',
                ),
                encoding="utf-8",
            )
            rc_fr4, data_fr4 = self._run_lint(
                str(fr4_rev), "--hp", "8", "--material", "fr4", "--strict"
            )
            self.assertEqual(rc_fr4, 0, f"FR4 --strict failed: {data_fr4}")

            # Aluminum panel with F.SilkS "Rev 1.0" -> passes --strict cleanly (EU-007 & SILK-REV clean)
            alu_rev = td_path / "alu_rev.kicad_pcb"
            alu_rev.write_text(
                _make_synthetic_pcb(
                    width_mm=40.3,
                    height_mm=128.5,
                    thickness_mm=2.0,
                    extra_sexp='\t(gr_text "Rev 1.0" (at 20.15 117.5) (layer "F.SilkS"))',
                ),
                encoding="utf-8",
            )
            rc_alu, data_alu = self._run_lint(
                str(alu_rev), "--hp", "8", "--material", "aluminum", "--strict"
            )
            self.assertEqual(rc_alu, 0, f"Aluminum --strict failed: {data_alu}")

    def test_kicad10_two_element_net_parsing_for_eu004_euw01_euw02_euw05(self) -> None:
        import eurorack_lint

        # Direct helper checks (KiCad 10 2-element, KiCad 5-9 3-element, empty/None)
        self.assertEqual(eurorack_lint._extract_net_name(["net", "+12V"]), "+12V")
        self.assertEqual(eurorack_lint._extract_net_name(["net", 1, "+12V"]), "+12V")
        self.assertEqual(eurorack_lint._extract_net_name(["net"]), "")
        self.assertEqual(eurorack_lint._extract_net_name(None), "")

        def _k10_power_header(*, swap_rails: bool = False) -> str:
            p_neg = "+12V" if swap_rails else "-12V"
            p_pos = "-12V" if swap_rails else "+12V"
            pads = [
                f'\t\t(pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_neg}"))',
                f'\t\t(pad "2" thru_hole circle (at 2.54 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_neg}"))',
                '\t\t(pad "3" thru_hole circle (at 0 2.54) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "4" thru_hole circle (at 2.54 2.54) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "5" thru_hole circle (at 0 5.08) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "6" thru_hole circle (at 2.54 5.08) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "7" thru_hole circle (at 0 7.62) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "8" thru_hole circle (at 2.54 7.62) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                f'\t\t(pad "9" thru_hole circle (at 0 10.16) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_pos}"))',
                f'\t\t(pad "10" thru_hole circle (at 2.54 10.16) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_pos}"))',
            ]
            return (
                '\t(footprint "Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical"\n'
                '\t\t(layer "B.Cu")\n'
                "\t\t(at 20 60)\n"
                '\t\t(property "Reference" "J_PWR" (at 0 -2 0) (layer "B.SilkS"))\n'
                '\t\t(property "Value" "Conn_02x05_Odd_Even" (at 0 12 0) (layer "B.Fab"))\n'
                + "\n".join(pads)
                + "\n\t)"
            )

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cfg = td_path / ".kicad-happy.json"
            cfg.write_text(
                (REFS_DIR / "eurorack-analog-2l.kicad-happy.json").read_text(
                    encoding="utf-8"
                ),
                encoding="utf-8",
            )

            # Case A: Valid KiCad 10 2-element nets with reverse-polarity diode, bulk caps, and Rev label -> clean!
            nets_clean = '\t(net "")\n\t(net "+12V")\n\t(net "-12V")\n\t(net "GND")\n'
            prot_and_bulk = (
                '\t(footprint "Diode_SMD:D_SOD-123"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 10 50)\n"
                '\t\t(property "Reference" "D1" (at 0 0 0) (layer "F.SilkS"))\n'
                '\t\t(property "Value" "1N5819" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net "+12V"))\n'
                '\t\t(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net "+12V_RAW"))\n'
                "\t)\n"
                '\t(footprint "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 10 60)\n"
                '\t\t(property "Reference" "C1" (at 0 0 0) (layer "F.SilkS"))\n'
                '\t\t(property "Value" "10uF" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "+12V"))\n'
                '\t\t(pad "2" thru_hole circle (at 2 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "GND"))\n'
                "\t)\n"
                '\t(footprint "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm"\n'
                '\t\t(layer "F.Cu")\n'
                "\t\t(at 10 70)\n"
                '\t\t(property "Reference" "C2" (at 0 0 0) (layer "F.SilkS"))\n'
                '\t\t(property "Value" "10uF" (at 0 0 0) (layer "F.Fab"))\n'
                '\t\t(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "-12V"))\n'
                '\t\t(pad "2" thru_hole circle (at 2 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "GND"))\n'
                "\t)"
            )
            extra = (
                '\t(gr_text "-12V RED" (at 20 55) (layer "B.SilkS"))\n'
                '\t(gr_text "Rev 1.0" (at 20 100) (layer "B.SilkS"))'
            )
            pcb_clean = td_path / "k10_clean.kicad_pcb"
            pcb_clean.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=_k10_power_header(swap_rails=False)
                    + "\n"
                    + prot_and_bulk,
                    extra_sexp=extra,
                    nets_sexp=nets_clean,
                ),
                encoding="utf-8",
            )
            rc_c, data_c = self._run_lint(
                str(pcb_clean),
                "--hp",
                "8",
                "--kicad-happy-config",
                str(cfg),
                "--strict",
            )
            self.assertEqual(
                rc_c, 0, f"Clean KiCad 10 board failed strict lint: {data_c}"
            )

            # Case B: KiCad 10 2-element nets with swapped power rails, no protection/bulk, and digital SPI_CLK net
            nets_bad = (
                '\t(net "")\n'
                '\t(net "+12V")\n'
                '\t(net "-12V")\n'
                '\t(net "GND")\n'
                '\t(net "SPI_CLK")\n'
            )
            pcb_bad = td_path / "k10_bad.kicad_pcb"
            pcb_bad.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=_k10_power_header(swap_rails=True),
                    extra_sexp=extra,
                    nets_sexp=nets_bad,
                ),
                encoding="utf-8",
            )
            rc_b, data_b = self._run_lint(
                str(pcb_bad), "--hp", "8", "--kicad-happy-config", str(cfg)
            )
            self.assertNotEqual(rc_b, 0)
            ecodes = {f["code"] for f in data_b["errors"]}
            wcodes = {f["code"] for f in data_b["warnings"]}
            self.assertIn("EU-004", ecodes)
            self.assertIn("EU-W01", wcodes)
            self.assertIn("EU-W02", wcodes)
            self.assertIn("EU-W05", wcodes)

    def test_series_rpp_power_header_traversal_and_strict_rpp_detection(self) -> None:
        def _k10_header(p_neg: str, p_pos: str) -> str:
            pads = [
                f'\t\t(pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_neg}"))',
                f'\t\t(pad "2" thru_hole circle (at 2.54 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_neg}"))',
                '\t\t(pad "3" thru_hole circle (at 0 2.54) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "4" thru_hole circle (at 2.54 2.54) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "5" thru_hole circle (at 0 5.08) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "6" thru_hole circle (at 2.54 5.08) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "7" thru_hole circle (at 0 7.62) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                '\t\t(pad "8" thru_hole circle (at 2.54 7.62) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "GND"))',
                f'\t\t(pad "9" thru_hole circle (at 0 10.16) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_pos}"))',
                f'\t\t(pad "10" thru_hole circle (at 2.54 10.16) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (net "{p_pos}"))',
            ]
            return (
                '\t(footprint "Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical"\n'
                '\t\t(layer "B.Cu")\n'
                "\t\t(at 20 60)\n"
                '\t\t(property "Reference" "XP1" (at 0 -2 0) (layer "B.SilkS"))\n'
                '\t\t(property "Value" "Conn_02x05_Odd_Even" (at 0 12 0) (layer "B.Fab"))\n'
                + "\n".join(pads)
                + "\n\t)"
            )

        def _two_pin(ref: str, val: str, n1: str, n2: str, y: float = 50.0) -> str:
            return (
                '\t(footprint "Diode_SMD:D_SOD-123"\n'
                '\t\t(layer "F.Cu")\n'
                f"\t\t(at 10 {y})\n"
                f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
                f'\t\t(property "Value" "{val}" (at 0 0 0) (layer "F.Fab"))\n'
                f'\t\t(pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net "{n1}"))\n'
                f'\t\t(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net "{n2}"))\n'
                "\t)"
            )

        def _three_pin(
            ref: str, val: str, n1: str, n2: str, n3: str, y: float = 50.0
        ) -> str:
            return (
                '\t(footprint "Package_TO_SOT_SMD:SOT-23"\n'
                '\t\t(layer "F.Cu")\n'
                f"\t\t(at 10 {y})\n"
                f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
                f'\t\t(property "Value" "{val}" (at 0 0 0) (layer "F.Fab"))\n'
                f'\t\t(pad "1" smd rect (at -1 0) (size 0.8 0.8) (layers "F.Cu") (net "{n1}"))\n'
                f'\t\t(pad "2" smd rect (at 0 1) (size 0.8 0.8) (layers "F.Cu") (net "{n2}"))\n'
                f'\t\t(pad "3" smd rect (at 1 0) (size 0.8 0.8) (layers "F.Cu") (net "{n3}"))\n'
                "\t)"
            )

        bulk_caps = (
            '\t(footprint "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm"\n'
            '\t\t(layer "F.Cu")\n\t\t(at 10 80)\n'
            '\t\t(property "Reference" "C1" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(property "Value" "10uF" (at 0 0 0) (layer "F.Fab"))\n'
            '\t\t(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "+12V"))\n'
            '\t\t(pad "2" thru_hole circle (at 2 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "GND"))\n'
            "\t)\n"
            '\t(footprint "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm"\n'
            '\t\t(layer "F.Cu")\n\t\t(at 10 90)\n'
            '\t\t(property "Reference" "C2" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(property "Value" "10uF" (at 0 0 0) (layer "F.Fab"))\n'
            '\t\t(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "-12V"))\n'
            '\t\t(pad "2" thru_hole circle (at 2 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "GND"))\n'
            "\t)"
        )
        extra = (
            '\t(gr_text "-12V RED" (at 20 55) (layer "B.SilkS"))\n'
            '\t(gr_text "Rev 1.0" (at 20 100) (layer "B.SilkS"))'
        )
        nets_base = '\t(net "")\n\t(net "+12V")\n\t(net "-12V")\n\t(net "GND")\n\t(net "RAW_NEG")\n\t(net "RAW_POS")\n\t(net "MID_NEG")\n\t(net "MID_POS")\n'

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 1. Direct +12V/-12V/GND header baseline + D1 RPP passes strict
            pcb_direct = td_path / "direct.kicad_pcb"
            pcb_direct.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=_k10_header("-12V", "+12V")
                    + "\n"
                    + _two_pin("D1", "1N5819", "+12V", "RAW_POS")
                    + "\n"
                    + bulk_caps,
                    extra_sexp=extra,
                    nets_sexp=nets_base,
                ),
                encoding="utf-8",
            )
            rc, data = self._run_lint(str(pcb_direct), "--hp", "8", "--strict")
            self.assertEqual(rc, 0, f"Direct baseline failed: {data}")

            # 2. 1-hop series RPP via VD*, CR*, Q* (3-pin MOSFET with gate on GND), and PTC*
            one_hop_cases = [
                (
                    "vd",
                    _two_pin("VD1", "1N5819", "RAW_NEG", "-12V", 45.0)
                    + "\n"
                    + _two_pin("VD2", "1N5819", "RAW_POS", "+12V", 55.0),
                ),
                (
                    "cr",
                    _two_pin("CR1", "1N5819", "RAW_NEG", "-12V", 45.0)
                    + "\n"
                    + _two_pin("CR2", "1N5819", "RAW_POS", "+12V", 55.0),
                ),
                (
                    "mosfet",
                    _three_pin("Q1", "SI2301", "GND", "RAW_NEG", "-12V", 45.0)
                    + "\n"
                    + _three_pin("Q2", "SI2302", "GND", "RAW_POS", "+12V", 55.0),
                ),
                (
                    "ptc",
                    _two_pin("PTC1", "500mA", "RAW_NEG", "-12V", 45.0)
                    + "\n"
                    + _two_pin("PTC2", "500mA", "RAW_POS", "+12V", 55.0),
                ),
            ]
            for name, rpp_fps in one_hop_cases:
                p = td_path / f"one_hop_{name}.kicad_pcb"
                p.write_text(
                    _make_synthetic_pcb(
                        footprints_sexp=_k10_header("RAW_NEG", "RAW_POS")
                        + "\n"
                        + rpp_fps
                        + "\n"
                        + bulk_caps,
                        extra_sexp=extra,
                        nets_sexp=nets_base,
                    ),
                    encoding="utf-8",
                )
                rc_i, data_i = self._run_lint(str(p), "--hp", "8", "--strict")
                self.assertEqual(rc_i, 0, f"1-hop {name} failed strict lint: {data_i}")

            # 3. 2-hop chain XP1 -> F1/F2 (PTC) -> VD1/VD2 (Schottky) -> -12V/+12V
            two_hop_fps = "\n".join(
                [
                    _k10_header("RAW_NEG", "RAW_POS"),
                    _two_pin("F1", "PTC_500mA", "RAW_NEG", "MID_NEG", 40.0),
                    _two_pin("VD1", "1N5819", "MID_NEG", "-12V", 45.0),
                    _two_pin("F2", "PTC_500mA", "RAW_POS", "MID_POS", 50.0),
                    _two_pin("VD2", "1N5819", "MID_POS", "+12V", 55.0),
                    bulk_caps,
                ]
            )
            pcb_2hop = td_path / "two_hop.kicad_pcb"
            pcb_2hop.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=two_hop_fps, extra_sexp=extra, nets_sexp=nets_base
                ),
                encoding="utf-8",
            )
            rc_2, data_2 = self._run_lint(str(pcb_2hop), "--hp", "8", "--strict")
            self.assertEqual(rc_2, 0, f"2-hop chain failed strict lint: {data_2}")

            # 4. Ferrite-only XP1 -> FB1/FB2 -> -12V/+12V (+ FID1 on +12V): passes EU-004, emits EU-W01
            ferrite_fps = "\n".join(
                [
                    _k10_header("RAW_NEG", "RAW_POS"),
                    _two_pin("FB1", "600R", "RAW_NEG", "-12V", 45.0),
                    _two_pin("FB2", "600R", "RAW_POS", "+12V", 55.0),
                    _two_pin("FID1", "Fiducial", "+12V", "+12V", 60.0),
                    bulk_caps,
                ]
            )
            pcb_fb = td_path / "ferrite_only.kicad_pcb"
            pcb_fb.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=ferrite_fps, extra_sexp=extra, nets_sexp=nets_base
                ),
                encoding="utf-8",
            )
            rc_fb, data_fb = self._run_lint(str(pcb_fb), "--hp", "8")
            self.assertEqual(
                rc_fb, 0, f"Ferrite-only should pass EU-004: {data_fb['errors']}"
            )
            self.assertNotIn("EU-004", {f["code"] for f in data_fb["errors"]})
            self.assertIn("EU-W01", {f["code"] for f in data_fb["warnings"]})

            # 5. Swapped rails across RPP diodes MUST fail EU-004
            swapped_fps = "\n".join(
                [
                    _k10_header("RAW_POS", "RAW_NEG"),
                    _two_pin("VD1", "1N5819", "RAW_NEG", "-12V", 45.0),
                    _two_pin("VD2", "1N5819", "RAW_POS", "+12V", 55.0),
                    bulk_caps,
                ]
            )
            pcb_swap = td_path / "swapped_rpp.kicad_pcb"
            pcb_swap.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=swapped_fps, extra_sexp=extra, nets_sexp=nets_base
                ),
                encoding="utf-8",
            )
            rc_sw, data_sw = self._run_lint(str(pcb_swap), "--hp", "8")
            self.assertNotEqual(rc_sw, 0)
            self.assertIn("EU-004", {f["code"] for f in data_sw["errors"]})

            # 6. 3-pin MOSFET gate on GND must NOT bridge unrelated nets through GND
            gnd_bridge_fps = "\n".join(
                [
                    _k10_header("RAW_NEG", "RAW_POS"),
                    _three_pin("Q1", "SI2301", "GND", "RAW_NEG", "MID_NEG", 45.0),
                    _three_pin("Q2", "SI2301", "GND", "OTHER_NET", "-12V", 50.0),
                    _two_pin("VD2", "1N5819", "RAW_POS", "+12V", 55.0),
                    bulk_caps,
                ]
            )
            pcb_bridge = td_path / "gnd_bridge.kicad_pcb"
            pcb_bridge.write_text(
                _make_synthetic_pcb(
                    footprints_sexp=gnd_bridge_fps,
                    extra_sexp=extra,
                    nets_sexp=nets_base,
                ),
                encoding="utf-8",
            )
            rc_br, data_br = self._run_lint(str(pcb_bridge), "--hp", "8")
            self.assertNotEqual(rc_br, 0)
            self.assertIn("EU-004", {f["code"] for f in data_br["errors"]})


class TestSkillMdHygiene(unittest.TestCase):
    def test_frontmatter_budget_and_glossary(self) -> None:
        skill_md = SKILL_DIR / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLessEqual(len(lines), 150, f"SKILL.md too long: {len(lines)} lines")

        fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(fm_match)
        fm = fm_match.group(1)
        self.assertIn("name: eurorack-module", fm)
        desc_lines = [
            ln.strip()
            for ln in fm.splitlines()
            if not ln.startswith("name:") and not ln.startswith("description:")
        ]
        desc = " ".join(desc_lines).strip()
        self.assertLessEqual(len(desc.split()), 45)
        self.assertNotIn("don't", desc.lower())
        self.assertNotIn("never", desc.lower())
        self.assertNotIn("Related Skills", text)
        # Canonical GLOSSARY.md terms only (no _Avoid_ synonyms)
        for forbidden in (
            "Physical center",
            "shaft coordinate",
            "mount origin",
            "Board sync state",
        ):
            self.assertNotIn(forbidden.lower(), text.lower())

        # Layout-freedom directive & 2-3 candidate panel SVG preview workflow
        lower = text.lower()
        self.assertIn("staggered", lower)
        self.assertIn("2-wide", lower)
        self.assertIn("3-wide", lower)
        self.assertIn("signal-flow", lower)
        self.assertIn("2–3", text)
        self.assertIn("rev", lower)


class TestTicket05SpecMdBlankFrontAndLinterParity(unittest.TestCase):
    """Ticket 05: --spec-md, --blank-front, and EU-006 FR4 PTH vs EU-007 Aluminum NPTH."""

    def test_panel_first_spec_md_and_blank_front_zero_kicad(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            spec_path = td_path / "panel.json"
            svg_out = td_path / "preview.svg"
            spec_md_out = td_path / "panel_svg_spec.md"

            spec_path.write_text(
                json.dumps(
                    {
                        "name": "test-panel",
                        "hp": 6,
                        "material": "fr4",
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
                        "silkscreen": [
                            {"text": "TITLE", "x": 15.0, "y": 14.0, "size_mm": 1.8},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "gen_panel.py"),
                    "--panel-spec",
                    str(spec_path),
                    "--svg-out",
                    str(svg_out),
                    "--spec-md",
                    str(spec_md_out),
                    "--blank-front",
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                proc.returncode, 0, f"gen_panel failed: {proc.stderr}\n{proc.stdout}"
            )
            self.assertTrue(spec_md_out.is_file())
            self.assertTrue(svg_out.is_file())

            # --blank-front suppresses all F.SilkS <text> in SVG preview
            svg_text = svg_out.read_text(encoding="utf-8")
            self.assertNotIn(">GAIN<", svg_text)
            self.assertNotIn(">TITLE<", svg_text)

            # First fenced ```json block matches vc_panel_lib.py / audit_panel_svgs.py contract
            md_text = spec_md_out.read_text(encoding="utf-8")
            m = re.search(r"```json\s*\n(.*?)\n```", md_text, re.DOTALL)
            self.assertIsNotNone(m, "panel_svg_spec.md missing fenced json block")
            spec = json.loads(m.group(1))
            self.assertAlmostEqual(spec["canvas"]["width_mm"], 30.0, places=1)
            self.assertAlmostEqual(spec["canvas"]["height_mm"], 128.5, places=1)
            self.assertEqual(len(spec["mounting_slots"]), 2)
            self.assertAlmostEqual(
                spec["fabrication_rules"]["copper_edge_pullback_mm"], 0.6
            )

            by_ref = {c["ref"]: c for c in spec["components"]}
            self.assertEqual(by_ref["RV1"]["kind"], "pot")
            self.assertTrue(by_ref["RV1"]["grounded"])
            self.assertGreater(by_ref["RV1"]["keepout_mm"], 0)
            self.assertGreater(by_ref["RV1"]["max_knob_mm"], 0)
            self.assertEqual(by_ref["J1"]["kind"], "jack")
            self.assertTrue(by_ref["J1"]["grounded"])
            self.assertEqual(by_ref["D1"]["kind"], "led")
            self.assertFalse(by_ref["D1"]["grounded"])

    def test_eu006_accepts_fr4_pth_cutout_while_eu007_rejects_aluminum_pth(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            spec_path = td_path / "panel.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "name": "pth-check",
                        "hp": 4,
                        "controls": [
                            {
                                "ref": "J1",
                                "part_id": "WQP-PJ398SM",
                                "x": 10.0,
                                "y": 95.0,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            pcb_path = td_path / "pth-panel.kicad_pcb"
            pcb_path.write_text(
                """(kicad_pcb
\t(version 20250114)
\t(generator "pcbnew")
\t(general (thickness 1.6))
\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
\t(gr_line (start 0 0) (end 20 0) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)))
\t(gr_line (start 20 0) (end 20 128.5) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)))
\t(gr_line (start 20 128.5) (end 0 128.5) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)))
\t(gr_line (start 0 128.5) (end 0 0) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)))
\t(footprint "Eurorack:Cutout_6.2mm_PTH_GND"
\t\t(layer "F.Cu")
\t\t(at 10 95)
\t\t(property "Reference" "H_J1" (at 0 0) (layer "F.SilkS"))
\t\t(pad "1" thru_hole circle (at 0 0) (size 8.2 8.2) (drill 6.2) (layers "*.Cu" "B.Mask"))
\t)
)
""",
                encoding="utf-8",
            )

            fr4_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "eurorack_lint.py"),
                    str(pcb_path),
                    "--hp",
                    "4",
                    "--material",
                    "fr4",
                    "--panel-spec",
                    str(spec_path),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                fr4_res.returncode, 0, f"FR4 PTH cutout failed: {fr4_res.stdout}"
            )
            fr4_data = json.loads(fr4_res.stdout)
            eu006 = [f for f in fr4_data.get("errors", []) if f["code"] == "EU-006"]
            self.assertEqual(
                eu006, [], f"Unexpected EU-006 error on FR4 PTH cutout: {eu006}"
            )

            alu_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "eurorack_lint.py"),
                    str(pcb_path),
                    "--hp",
                    "4",
                    "--material",
                    "aluminum",
                    "--panel-spec",
                    str(spec_path),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(
                alu_res.returncode, 0, "Aluminum PTH pad must fail EU-007"
            )
            alu_data = json.loads(alu_res.stdout)
            eu007 = [f for f in alu_data.get("errors", []) if f["code"] == "EU-007"]
            self.assertTrue(
                len(eu007) >= 1,
                f"Expected EU-007 error on aluminum PTH pad: {alu_data}",
            )


if __name__ == "__main__":
    unittest.main()
