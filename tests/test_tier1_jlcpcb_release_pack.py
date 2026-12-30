"""Tier 1 pure-Python unit tests for jlcpcb-release-pack (zero external binaries)."""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_AGENTS_LIB = str(
    _REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
_SKILL_DIR = _REPO_ROOT / "packs" / "hardware" / "skills" / "jlcpcb-release-pack"
_SKILL_SCRIPTS = str(_SKILL_DIR / "scripts")

for _p in (_AGENTS_LIB, _SKILL_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _make_synthetic_pcb(footprints_sexp: str, *, four_layer: bool = False) -> str:
    layers = (
        "\t(layers\n"
        '\t\t(0 "F.Cu" signal)\n'
        '\t\t(1 "In1.Cu" signal)\n'
        '\t\t(2 "In2.Cu" signal)\n'
        '\t\t(31 "B.Cu" signal)\n'
        '\t\t(36 "B.SilkS" user "B.Silkscreen")\n'
        '\t\t(37 "F.SilkS" user "F.Silkscreen")\n'
        '\t\t(38 "B.Mask" user)\n'
        '\t\t(39 "F.Mask" user)\n'
        '\t\t(44 "Edge.Cuts" user)\n'
        "\t)\n"
        if four_layer
        else "\t(layers\n"
        '\t\t(0 "F.Cu" signal)\n'
        '\t\t(31 "B.Cu" signal)\n'
        '\t\t(36 "B.SilkS" user "B.Silkscreen")\n'
        '\t\t(37 "F.SilkS" user "F.Silkscreen")\n'
        '\t\t(38 "B.Mask" user)\n'
        '\t\t(39 "F.Mask" user)\n'
        '\t\t(44 "Edge.Cuts" user)\n'
        "\t)\n"
    )
    return (
        "(kicad_pcb\n"
        "\t(version 20241229)\n"
        '\t(generator "pcbnew")\n'
        '\t(generator_version "10.0")\n'
        "\t(general (thickness 1.6))\n"
        + layers
        + '\t(gr_rect (start 100 100) (end 140 130) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)))\n'
        + footprints_sexp
        + ")\n"
    )


def _fp_block(
    lib_id: str,
    ref: str,
    value: str,
    layer: str = "F.Cu",
    x: float = 110.0,
    y: float = 110.0,
    rot: float = 0.0,
    pads: str = "",
    attrs: str = "(attr smd)",
    extra_props: dict[str, str] | None = None,
) -> str:
    props = [
        f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))',
        f'\t\t(property "Value" "{value}" (at 0 0 0) (layer "F.Fab"))',
    ]
    for k, v in (extra_props or {}).items():
        props.append(f'\t\t(property "{k}" "{v}" (at 0 0 0) (layer "F.Fab"))')
    return (
        f'\t(footprint "{lib_id}"\n'
        f'\t\t(layer "{layer}")\n'
        f"\t\t(at {x} {y} {rot})\n"
        + "\n".join(props)
        + "\n"
        + f"\t\t{attrs}\n"
        + pads
        + "\t)\n"
    )


class TestCplRotations(unittest.TestCase):
    """Tier 1 tests for 3-tier CPL rotation offset resolution."""

    def test_tier1_precedence_property_over_json_over_tier2(self) -> None:
        import cpl_rotations as cr

        overrides = {
            "by_reference": {"U1": 90, "U2": 180},
            "by_mpn": {"TL072CDR": 45},
            "by_lcsc": {"C6962": 135},
        }
        parts = [
            # Property JLCPCB_Rotation_Offset beats by_reference and Tier 2
            cr.CplPart(
                ref="U1",
                footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                layer="top",
                kicad_rot=0.0,
                mpn="TL072CDR",
                lcsc="C6962",
                pin_count=8,
                rotation_offset_prop="90",
            ),
            # by_reference beats by_mpn, by_lcsc, and Tier 2
            cr.CplPart(
                ref="U2",
                footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                layer="top",
                kicad_rot=90.0,
                mpn="TL072CDR",
                lcsc="C6962",
                pin_count=8,
            ),
            # by_mpn beats by_lcsc and Tier 2
            cr.CplPart(
                ref="U3",
                footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                layer="top",
                kicad_rot=0.0,
                mpn="TL072CDR",
                lcsc="C6962",
                pin_count=8,
            ),
            # by_lcsc beats Tier 2
            cr.CplPart(
                ref="U4",
                footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                layer="top",
                kicad_rot=0.0,
                mpn="OTHER_MPN",
                lcsc="C6962",
                pin_count=8,
            ),
            # Falls through to Tier 2 (SOIC-* -> 270)
            cr.CplPart(
                ref="U5",
                footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                layer="top",
                kicad_rot=0.0,
                mpn="OTHER_MPN",
                lcsc="C99999",
                pin_count=8,
            ),
        ]

        res = cr.resolve_cpl_rotations(parts, overrides=overrides, strict=True)
        self.assertTrue(res.passed)
        by_ref = {r.ref: r for r in res.records}

        self.assertEqual(by_ref["U1"].offset_deg, 90.0)
        self.assertEqual(by_ref["U1"].tier, "tier1_property")
        self.assertEqual(by_ref["U1"].jlc_rot, 90.0)

        self.assertEqual(by_ref["U2"].offset_deg, 180.0)
        self.assertEqual(by_ref["U2"].tier, "tier1_reference")
        self.assertEqual(by_ref["U2"].jlc_rot, 270.0)

        self.assertEqual(by_ref["U3"].offset_deg, 45.0)
        self.assertEqual(by_ref["U3"].tier, "tier1_mpn")
        self.assertEqual(by_ref["U3"].jlc_rot, 45.0)

        self.assertEqual(by_ref["U4"].offset_deg, 135.0)
        self.assertEqual(by_ref["U4"].tier, "tier1_lcsc")
        self.assertEqual(by_ref["U4"].jlc_rot, 135.0)

        self.assertEqual(by_ref["U5"].offset_deg, 270.0)
        self.assertEqual(by_ref["U5"].tier, "tier2_builtin")
        self.assertEqual(by_ref["U5"].jlc_rot, 270.0)

    def test_tier2_builtin_packages_and_top_vs_bottom(self) -> None:
        import cpl_rotations as cr

        cases = [
            ("U1", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", 14, 270.0),
            ("U2", "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm", 20, 270.0),
            ("Q1", "Package_TO_SOT_SMD:SOT-23", 3, 180.0),
            ("U3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2", 4, 180.0),
            ("D1", "Diode_SMD:D_SOD-123", 2, 180.0),
            ("D2", "Diode_SMD:D_SMA", 2, 180.0),
            ("D3", "Diode_SMD:D_SMB", 2, 180.0),
            ("D4", "Diode_SMD:D_SMC", 2, 180.0),
            ("U4", "Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm", 17, 270.0),
            ("C1", "Capacitor_SMD:CP_Elec_6.3x5.4", 2, 180.0),
            ("D5", "LED_SMD:LED_0603_1608Metric", 2, 180.0),
            ("R1", "Resistor_SMD:R_0603_1608Metric", 2, 0.0),
        ]
        for ref, fp, pins, expected_offset in cases:
            top_part = cr.CplPart(
                ref=ref, footprint=fp, layer="F.Cu", kicad_rot=90.0, pin_count=pins
            )
            bot_part = cr.CplPart(
                ref=ref, footprint=fp, layer="B.Cu", kicad_rot=90.0, pin_count=pins
            )
            res = cr.resolve_cpl_rotations([top_part, bot_part], strict=True)
            self.assertTrue(res.passed, f"Failed for {fp}: {res.errors}")
            r_top, r_bot = res.records[0], res.records[1]
            self.assertEqual(r_top.offset_deg, expected_offset, fp)
            self.assertEqual(r_top.jlc_rot, (90.0 + expected_offset) % 360.0, fp)
            self.assertEqual(
                r_bot.jlc_rot, (180.0 - 90.0 + expected_offset) % 360.0, fp
            )
            self.assertEqual(r_top.layer, "top")
            self.assertEqual(r_bot.layer, "bottom")

    def test_tier3_unverified_rotation_warning_vs_strict(self) -> None:
        import cpl_rotations as cr

        parts = [
            # Unmatched multi-pin (>=3 pins) -> UNVERIFIED_ROTATION
            cr.CplPart(
                ref="U9",
                footprint="CustomLib:Weird_Module_8Pin",
                layer="top",
                kicad_rot=0.0,
                pin_count=8,
            ),
            # Unmatched polarized 2-pin diode -> UNVERIFIED_ROTATION
            cr.CplPart(
                ref="D9",
                footprint="CustomLib:Mystery_Diode_2Pin",
                layer="top",
                kicad_rot=0.0,
                pin_count=2,
            ),
            # Unmatched non-polarized 2-pin resistor -> OK (0 deg symmetric)
            cr.CplPart(
                ref="R9",
                footprint="CustomLib:Special_Res_2Pin",
                layer="top",
                kicad_rot=0.0,
                pin_count=2,
            ),
        ]

        res_warn = cr.resolve_cpl_rotations(parts, strict=False)
        self.assertTrue(res_warn.passed)
        self.assertEqual(sorted(res_warn.unverified_refs), ["D9", "U9"])
        self.assertEqual(len(res_warn.warnings), 2)
        self.assertEqual(len(res_warn.errors), 0)

        res_strict = cr.resolve_cpl_rotations(parts, strict=True)
        self.assertFalse(res_strict.passed)
        self.assertEqual(sorted(res_strict.unverified_refs), ["D9", "U9"])
        self.assertEqual(len(res_strict.errors), 2)

        md = cr.format_rotation_audit_markdown(res_strict.records)
        self.assertIn("U9", md)
        self.assertIn("UNVERIFIED_ROTATION", md)
        self.assertIn("R9", md)

    def test_standalone_cli_adjusts_cpl_csv(self) -> None:
        script = _SKILL_DIR / "scripts" / "cpl_rotations.py"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cpl_in = tmp / "in-cpl.csv"
            cpl_out = tmp / "out-cpl.csv"
            overrides = tmp / "cpl-rotations.json"
            overrides.write_text(
                json.dumps({"by_reference": {"U1": 90}}), encoding="utf-8"
            )
            with cpl_in.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
                w.writerow(["U1", "10.0000mm", "20.0000mm", "top", "0"])
                w.writerow(["R1", "15.0000mm", "20.0000mm", "top", "90"])

            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    str(cpl_in),
                    "--overrides",
                    str(overrides),
                    "--out",
                    str(cpl_out),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["passed"])
            with cpl_out.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            by_ref = {r["Designator"]: r for r in rows}
            self.assertEqual(float(by_ref["U1"]["Rotation"]), 90.0)


class TestReleasePackClassifierAndGate(unittest.TestCase):
    """Tier 1 pure-Python tests for Assembly Mode classifier, fees, and Visual QA."""

    def test_economic_classifier_splits_smd_and_tht_and_excludes_board_only(
        self,
    ) -> None:
        import release_pack as rp

        fps = (
            _fp_block(
                "Resistor_SMD:R_0603_1608Metric",
                "R1",
                "10k",
                layer="F.Cu",
                pads='\t\t(pad "1" smd roundrect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
                '\t\t(pad "2" smd roundrect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))\n',
                attrs="(attr smd)",
                extra_props={"LCSC": "C25804", "JLCPCB_Class": "basic"},
            )
            + _fp_block(
                "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
                "J1",
                "Conn_01x02",
                layer="F.Cu",
                pads='\t\t(pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask"))\n'
                '\t\t(pad "2" thru_hole oval (at 0 2.54) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask"))\n',
                attrs="(attr through_hole)",
                extra_props={"LCSC": "C12345", "JLCPCB_Class": "extended"},
            )
            + _fp_block(
                "Fiducial:Fiducial_1mm_Mask2mm",
                "FID1",
                "Fiducial",
                layer="F.Cu",
                pads='\t\t(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))\n',
                attrs="(attr board_only exclude_from_pos_files exclude_from_bom)",
            )
            + _fp_block(
                "Resistor_SMD:R_0603_1608Metric",
                "R2",
                "DNP",
                layer="F.Cu",
                pads='\t\t(pad "1" smd roundrect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))\n',
                attrs="(attr smd dnp)",
            )
        )
        pcb_text = _make_synthetic_pcb(fps)
        info = rp.inspect_pcb_footprints(pcb_text)
        plan = rp.classify_assembly(info.footprints, assembly_mode="economic")
        self.assertIsNone(plan.error)
        self.assertEqual([f.ref for f in plan.assembled], ["R1"])
        self.assertEqual([f.ref for f in plan.hand_solder], ["J1"])
        self.assertEqual(sorted(f.ref for f in plan.excluded), ["FID1", "R2"])

    def test_economic_classifier_fails_dual_side_smd_without_override(self) -> None:
        import release_pack as rp

        fps = _fp_block(
            "Resistor_SMD:R_0603_1608Metric",
            "R1",
            "10k",
            layer="F.Cu",
            pads='\t\t(pad "1" smd roundrect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu"))\n',
        ) + _fp_block(
            "Resistor_SMD:R_0603_1608Metric",
            "R2",
            "10k",
            layer="B.Cu",
            pads='\t\t(pad "1" smd roundrect (at -0.8 0) (size 0.8 0.9) (layers "B.Cu"))\n',
        )
        info = rp.inspect_pcb_footprints(_make_synthetic_pcb(fps))

        plan_fail = rp.classify_assembly(info.footprints, assembly_mode="economic")
        self.assertIsNotNone(plan_fail.error)
        self.assertIn("--assembly standard", plan_fail.error or "")
        self.assertIn("--smd-side", plan_fail.error or "")

        plan_front = rp.classify_assembly(
            info.footprints, assembly_mode="economic", smd_side="front"
        )
        self.assertIsNone(plan_front.error)
        self.assertEqual([f.ref for f in plan_front.assembled], ["R1"])
        self.assertEqual([f.ref for f in plan_front.hand_solder], ["R2"])

        plan_std = rp.classify_assembly(info.footprints, assembly_mode="standard")
        self.assertIsNone(plan_std.error)
        self.assertEqual(sorted(f.ref for f in plan_std.assembled), ["R1", "R2"])
        self.assertEqual(plan_std.hand_solder, [])

        plan_bare = rp.classify_assembly(info.footprints, assembly_mode="bare-pcb")
        self.assertIsNone(plan_bare.error)
        self.assertEqual(plan_bare.assembled, [])
        self.assertEqual(plan_bare.hand_solder, [])

    def test_copper_layer_detection_2l_vs_4l(self) -> None:
        import release_pack as rp

        info_2l = rp.inspect_pcb_footprints(_make_synthetic_pcb("", four_layer=False))
        info_4l = rp.inspect_pcb_footprints(_make_synthetic_pcb("", four_layer=True))
        self.assertEqual(info_2l.copper_layer_count, 2)
        self.assertEqual(info_4l.copper_layer_count, 4)

    def test_feeder_class_breakdown_and_setup_fee(self) -> None:
        import release_pack as rp

        fps = [
            rp.PcbFootprint(
                ref="R1",
                value="10k",
                footprint="R_0603",
                layer="F.Cu",
                lcsc="C25804",
                feeder_class="basic",
            ),
            rp.PcbFootprint(
                ref="R2",
                value="10k",
                footprint="R_0603",
                layer="F.Cu",
                lcsc="C25804",
                feeder_class="basic",
            ),
            rp.PcbFootprint(
                ref="U1",
                value="TL072",
                footprint="SOIC-8",
                layer="F.Cu",
                lcsc="C6962",
                feeder_class="extended",
            ),
            rp.PcbFootprint(
                ref="U2",
                value="LM13700",
                footprint="SOIC-16",
                layer="F.Cu",
                lcsc="C9999",
                feeder_class="extended",
            ),
            rp.PcbFootprint(
                ref="C1",
                value="10uF",
                footprint="C_0805",
                layer="F.Cu",
                lcsc="C15850",
                feeder_class="preferred",
            ),
        ]
        summary = rp.summarize_feeder_classes(fps)
        self.assertEqual(summary["counts"]["basic"], 1)
        self.assertEqual(summary["counts"]["preferred"], 1)
        self.assertEqual(summary["counts"]["extended"], 2)
        self.assertEqual(summary["estimated_setup_fee_usd"], 6.0)

    def test_visual_qa_attestation_modes(self) -> None:
        import release_pack as rp

        g_pending = rp.evaluate_visual_qa_group(
            visual_qa_passed=False, visual_qa_file=None
        )
        self.assertEqual(g_pending["status"], "fail")
        self.assertEqual(g_pending["code"], "PENDING_VISUAL_QA")

        g_flag = rp.evaluate_visual_qa_group(visual_qa_passed=True, visual_qa_file=None)
        self.assertEqual(g_flag["status"], "pass")

        with tempfile.TemporaryDirectory() as td:
            p_json = Path(td) / "vqa.json"
            p_json.write_text(
                json.dumps({"passed": True, "reviewer": "agent"}), encoding="utf-8"
            )
            g_json = rp.evaluate_visual_qa_group(
                visual_qa_passed=False, visual_qa_file=p_json
            )
            self.assertEqual(g_json["status"], "pass")

            p_md_fail = Path(td) / "vqa_fail.md"
            p_md_fail.write_text(
                "| Item | Status |\n|---|---|\n| Silkscreen | Fail |\n",
                encoding="utf-8",
            )
            g_md_fail = rp.evaluate_visual_qa_group(
                visual_qa_passed=False, visual_qa_file=p_md_fail
            )
            self.assertEqual(g_md_fail["status"], "fail")

    def test_group1_courtyard_overlap_anchor_policy_and_report_markdown(self) -> None:
        import release_pack as rp

        jack_fp = "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles"
        fps = (
            f'\t(footprint "{jack_fp}"\n'
            '\t\t(layer "F.Cu") (uuid "uuid-j2") (at 104.9 115.0 0)\n'
            '\t\t(property "Reference" "J2" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))\n'
            "\t)\n"
            f'\t(footprint "{jack_fp}"\n'
            '\t\t(layer "F.Cu") (uuid "uuid-j3") (at 114.7 115.0 0)\n'
            '\t\t(property "Reference" "J3" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))\n'
            "\t)\n"
            f'\t(footprint "{jack_fp}"\n'
            '\t\t(layer "F.Cu") (uuid "uuid-j4") (at 123.8 115.0 0)\n'
            '\t\t(property "Reference" "J4" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))\n'
            "\t)\n"
            '\t(footprint "Resistor_SMD:R_0603_1608Metric"\n'
            '\t\t(layer "F.Cu") (uuid "uuid-r1") (at 105.0 125.0 0)\n'
            '\t\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(fp_rect (start -0.8 -0.4) (end 0.8 0.4) (layer "F.Fab"))\n'
            "\t)\n"
        )
        with tempfile.TemporaryDirectory() as td:
            pcb_path = Path(td) / "board.kicad_pcb"
            pcb_path.write_text(_make_synthetic_pcb(fps), encoding="utf-8")

            # Verified anchor pair J2/J3 with 0.80 mm Fab air gap -> downgraded advisory, 0 errors
            drc_ok = {
                "violations": [
                    {
                        "type": "courtyards_overlap",
                        "severity": "error",
                        "description": "Courtyards overlap",
                        "items": [
                            {"uuid": "uuid-j2", "description": "Footprint J2"},
                            {"uuid": "uuid-j3", "description": "Footprint J3"},
                        ],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            errs, warns, advs, details = rp._evaluate_group1_drc(drc_ok, pcb_path)
            self.assertEqual(errs, [])
            self.assertEqual(warns, [])
            self.assertEqual(len(advs), 1)
            self.assertEqual(details["advisory_count"], 1)
            self.assertEqual(advs[0]["refs"], ["J2", "J3"])
            self.assertAlmostEqual(advs[0]["fab_air_gap_mm"], 0.8, places=3)

            # Verify Markdown report renders audited advisories
            report_stub = {
                "board": "eurorack4hp",
                "timestamp_utc": "2026-12-22T00:00:00Z",
                "assembly_mode": "economic",
                "smd_side": "front",
                "fab_preset": "jlcpcb-2layer-std",
                "copper_layers": 2,
                "strict": True,
                "allow_draft": False,
                "fab_ready": True,
                "blocking_reasons": [],
                "emitted_files": ["eurorack4hp-gerbers.zip"],
                "groups": {
                    "group1_kicad_erc_drc": {
                        "status": "pass",
                        "errors": [],
                        "warnings": [],
                        "advisories": advs,
                        "details": {"drc": details},
                    },
                    "group2_dfm_lint": {
                        "status": "pass",
                        "errors": [],
                        "warnings": [],
                        "advisories": [
                            "PM-002: Verified Mechanical Anchor J2 courtyard margin -0.100 mm"
                        ],
                        "details": {},
                    },
                    "group3_kicad_happy": {
                        "status": "pass",
                        "errors": [],
                        "warnings": [],
                        "details": {},
                    },
                    "group4_assembly": {
                        "status": "pass",
                        "errors": [],
                        "warnings": [],
                        "details": {},
                    },
                    "group5_visual_qa": {
                        "status": "pass",
                        "errors": [],
                        "warnings": [],
                        "details": {},
                    },
                },
            }
            md = rp._render_markdown_report(report_stub, None)
            self.assertIn("## Mechanical Anchor Advisories", md)
            self.assertIn("J2/J3", md)
            self.assertIn("0.800 mm", md)
            self.assertIn("PM-002", md)

            # Sub-threshold air gap (J3/J4 = 0.10 mm < 0.20 mm) stays a blocking error
            drc_tight = {
                "violations": [
                    {
                        "type": "courtyards_overlap",
                        "severity": "error",
                        "description": "Courtyards overlap",
                        "items": [
                            {"uuid": "uuid-j3", "description": "Footprint J3"},
                            {"uuid": "uuid-j4", "description": "Footprint J4"},
                        ],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            errs_t, _, advs_t, _ = rp._evaluate_group1_drc(drc_tight, pcb_path)
            self.assertEqual(len(errs_t), 1)
            self.assertEqual(advs_t, [])

            # Non-anchor overlap (J2 + R1) stays a blocking error
            drc_non = {
                "violations": [
                    {
                        "type": "courtyards_overlap",
                        "severity": "error",
                        "description": "Courtyards overlap",
                        "items": [
                            {"uuid": "uuid-j2", "description": "Footprint J2"},
                            {"uuid": "uuid-r1", "description": "Footprint R1"},
                        ],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            errs_n, _, advs_n, _ = rp._evaluate_group1_drc(drc_non, pcb_path)
            self.assertEqual(len(errs_n), 1)
            self.assertEqual(advs_n, [])


class TestSkillHygiene(unittest.TestCase):
    """Verify SKILL.md frontmatter, line budget, glossary compliance, and reference files."""

    def test_skill_md_and_references(self) -> None:
        skill_md = _SKILL_DIR / "SKILL.md"
        ref_md = _SKILL_DIR / "references" / "cpl-rotation-guide.md"
        self.assertTrue(skill_md.is_file(), "SKILL.md missing")
        self.assertTrue(ref_md.is_file(), "references/cpl-rotation-guide.md missing")

        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLessEqual(len(lines), 155, f"SKILL.md too long: {len(lines)} lines")
        self.assertGreaterEqual(
            len(lines), 40, f"SKILL.md unexpectedly short: {len(lines)} lines"
        )

        # Extract frontmatter
        m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(m, "Missing YAML frontmatter")
        fm = m.group(1)
        self.assertIn("name: jlcpcb-release-pack", fm)
        self.assertIn(
            "Export, rotation-check, and package JLCPCB fabrication and assembly", fm
        )

        # No redundant Related Skills heading
        self.assertNotIn("## Related Skills", text)

        # No _Avoid_ glossary synonyms
        avoid_terms = [
            "PCBA tier",
            "SMT mode",
            "assembly profile",
            "Library type",
            "SMT tier",
            "Reel stock",
            "PCBA inventory",
            "Release check",
            "manufacturing signoff",
            "Manufacturer profile",
            "house rules",
        ]
        low = text.lower()
        for bad in avoid_terms:
            self.assertNotIn(
                bad.lower(), low, f"Found avoided glossary term {bad!r} in SKILL.md"
            )


class TestBarePcbExcellonAndPasteLayers(unittest.TestCase):
    """Ticket 05: bare-pcb omits F.Paste/B.Paste and passes --excellon-oval-format route."""

    def test_gerber_layers_omit_paste_in_bare_pcb_mode(self) -> None:
        import release_pack as rp

        bare_2l = rp._gerber_layers_for(2, "bare-pcb")
        self.assertNotIn("F.Paste", bare_2l)
        self.assertNotIn("B.Paste", bare_2l)
        self.assertIn("Edge.Cuts", bare_2l)
        self.assertIn("F.Mask", bare_2l)

        econ_2l = rp._gerber_layers_for(2, "economic")
        self.assertIn("F.Paste", econ_2l)
        self.assertIn("B.Paste", econ_2l)

    def test_release_pack_drill_export_uses_excellon_oval_format_route(self) -> None:
        src = (_SKILL_DIR / "scripts" / "release_pack.py").read_text(encoding="utf-8")
        self.assertIn('"--excellon-oval-format"', src)
        self.assertIn('"route"', src)


if __name__ == "__main__":
    unittest.main()
