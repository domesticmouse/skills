"""Tier 1 pure-Python unit tests for kicad-pcb-layout (zero external binaries, <2 s)."""

from __future__ import annotations

import json
import math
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
_SKILL_DIR = _REPO_ROOT / "packs" / "hardware" / "skills" / "kicad-pcb-layout"
_SKILL_SCRIPTS = str(_SKILL_DIR / "scripts")

for _p in (_AGENTS_LIB, _SKILL_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _make_clean_board_sexp(
    *,
    extra_top: str = "",
    capping: str = "no",
    filling: str = "no",
    via_size: float = 0.6,
    via_drill: float = 0.3,
    track_width: float = 0.25,
    cap_x: float = 112.0,
    cap_y: float = 110.0,
    include_fiducials: bool = True,
    include_rev_label: bool = True,
    courtyard_x: float = 105.0,
) -> str:
    """Build a minimal valid KiCad 10 .kicad_pcb S-expression for Tier 1 testing.

    Board outline: x in [100, 140], y in [100, 130] (40 x 30 mm).
    """
    fids = ""
    if include_fiducials:
        fids = """
	(footprint "Fiducial:Fiducial_1mm_Mask2mm"
		(layer "F.Cu")
		(at 104.5 104.5)
		(attr board_only exclude_from_pos_files exclude_from_bom)
		(property "Reference" "FID1" (at 0 0) (layer "F.SilkS"))
		(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))
	)
	(footprint "Fiducial:Fiducial_1mm_Mask2mm"
		(layer "F.Cu")
		(at 135.5 104.5)
		(attr board_only exclude_from_pos_files exclude_from_bom)
		(property "Reference" "FID2" (at 0 0) (layer "F.SilkS"))
		(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))
	)
	(footprint "Fiducial:Fiducial_1mm_Mask2mm"
		(layer "F.Cu")
		(at 104.5 125.5)
		(attr board_only exclude_from_pos_files exclude_from_bom)
		(property "Reference" "FID3" (at 0 0) (layer "F.SilkS"))
		(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))
	)
"""
    rev_label = ""
    if include_rev_label:
        rev_label = """
	(gr_text "TestBoard Rev 1.0 2026-12-21"
		(at 120 125 0)
		(layer "B.SilkS")
		(effects (font (size 1.0 1.0) (thickness 0.15)))
	)
"""

    return f"""(kicad_pcb
	(version 20260206)
	(generator "pcbnew")
	(generator_version "10.0")
	(general (thickness 1.6))
	(layers
		(0 "F.Cu" signal)
		(2 "B.Cu" signal)
		(5 "F.SilkS" user "F.Silkscreen")
		(7 "B.SilkS" user "B.Silkscreen")
		(25 "Edge.Cuts" user)
		(31 "F.CrtYd" user "F.Courtyard")
		(29 "B.CrtYd" user "B.Courtyard")
	)
	(setup
		(tenting (front yes) (back yes))
		(capping {capping})
		(filling {filling})
	)
	(gr_line (start 100 100) (end 140 100) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))
	(gr_line (start 140 100) (end 140 130) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))
	(gr_line (start 140 130) (end 100 130) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))
	(gr_line (start 100 130) (end 100 100) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))
	(footprint "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
		(layer "F.Cu")
		(at 115 110)
		(property "Reference" "U1" (at 0 -3.5) (layer "F.SilkS"))
		(fp_rect (start -3.7 -2.7) (end 3.7 2.7) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
		(pad "1" smd roundrect (at -2.475 -1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at -2.475 -0.635) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG1"))
		(pad "3" smd roundrect (at -2.475 0.635) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG2"))
		(pad "4" smd roundrect (at -2.475 1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
		(pad "5" smd roundrect (at 2.475 1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG3"))
		(pad "6" smd roundrect (at 2.475 0.635) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG4"))
		(pad "7" smd roundrect (at 2.475 -0.635) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG5"))
		(pad "8" smd roundrect (at 2.475 -1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG6"))
	)
	(footprint "Capacitor_SMD:C_0603_1608Metric"
		(layer "F.Cu")
		(at {cap_x} {cap_y})
		(property "Reference" "C1" (at 0 -1.4) (layer "F.SilkS"))
		(property "Value" "100nF" (at 0 1.4) (layer "F.SilkS"))
		(fp_rect (start -1.48 -0.73) (end 1.48 0.73) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
		(pad "1" smd roundrect (at -0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at 0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
	(footprint "Resistor_SMD:R_0603_1608Metric"
		(layer "F.Cu")
		(at {courtyard_x} 115)
		(property "Reference" "R1" (at 0 -1.4) (layer "F.SilkS"))
		(fp_rect (start -1.48 -0.73) (end 1.48 0.73) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
		(pad "1" smd roundrect (at -0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG1"))
		(pad "2" smd roundrect (at 0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
	(segment (start 112.525 108.095) (end 112.0 108.095) (width {track_width}) (layer "F.Cu") (net "+5V"))
	(via (at 125 115) (size {via_size}) (drill {via_drill}) (layers "F.Cu" "B.Cu") (net "GND"))
	{fids}
	{rev_label}
	{extra_top}
)
"""


class TestPcbDfmLint(unittest.TestCase):
    def _write_and_lint(
        self,
        pcb_text: str,
        *,
        fab_preset: str = "jlcpcb-2layer-std",
        strict: bool = False,
    ):
        import pcb_dfm_lint

        with tempfile.TemporaryDirectory(prefix="test_pcb_lint_") as td:
            pcb_path = Path(td) / "board.kicad_pcb"
            pcb_path.write_text(pcb_text, encoding="utf-8")
            return pcb_dfm_lint.lint_pcb(pcb_path, fab_preset=fab_preset, strict=strict)

    def test_clean_board_passes_with_zero_findings(self) -> None:
        report = self._write_and_lint(_make_clean_board_sexp())
        self.assertEqual(report.errors, [])
        self.assertEqual(report.warnings, [])
        self.assertTrue(report.passed)

    def test_vp001_flags_untented_via_in_smd_pad(self) -> None:
        # U1 pad 1 is at (115 - 2.475, 110 - 1.905) = (112.525, 108.095)
        vip = '(via (at 112.5 108.1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "+5V"))'
        report = self._write_and_lint(_make_clean_board_sexp(extra_top=vip))
        vp_errors = [f for f in report.errors if f.rule_id == "VP-001"]
        self.assertEqual(len(vp_errors), 1)
        self.assertIn("U1", vp_errors[0].message)
        self.assertFalse(report.passed)

        # Capped + filled (VIPPO) should not trigger VP-001
        report_vippo = self._write_and_lint(
            _make_clean_board_sexp(extra_top=vip, capping="yes", filling="yes")
        )
        self.assertEqual([f for f in report_vippo.errors if f.rule_id == "VP-001"], [])

    def test_ko001_flags_keepout_intrusion(self) -> None:
        keepout = """
	(zone
		(net 0)
		(net_name "")
		(layers "F.Cu" "B.Cu")
		(keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed) (copperpour not_allowed) (footprints allowed))
		(polygon (pts (xy 122 112) (xy 128 112) (xy 128 118) (xy 122 118)))
	)
"""
        # Default via is at (125, 115) inside [122..128, 112..118]
        report = self._write_and_lint(_make_clean_board_sexp(extra_top=keepout))
        ko_errors = [f for f in report.errors if f.rule_id == "KO-001"]
        self.assertGreaterEqual(len(ko_errors), 1)
        self.assertFalse(report.passed)

    def test_fab_preset_floor_violations(self) -> None:
        # Violate via diameter (0.45 < 0.60), drill (0.20 < 0.30), annular (0.125 < 0.15), track (0.10 < 0.15)
        report = self._write_and_lint(
            _make_clean_board_sexp(via_size=0.45, via_drill=0.20, track_width=0.10),
            fab_preset="jlcpcb-2layer-std",
        )
        rule_ids = {f.rule_id for f in report.errors}
        self.assertIn("FP-VIA-SIZE", rule_ids)
        self.assertIn("FP-VIA-DRILL", rule_ids)
        self.assertIn("FP-VIA-ANNULAR", rule_ids)
        self.assertIn("FP-TRACK-WIDTH", rule_ids)
        self.assertFalse(report.passed)

        # Under jlcpcb-4layer-std, 0.10 mm track and 0.50/0.30 via pass
        report_4l = self._write_and_lint(
            _make_clean_board_sexp(via_size=0.50, via_drill=0.30, track_width=0.10),
            fab_preset="jlcpcb-4layer-std",
        )
        self.assertEqual(report_4l.errors, [])

    def test_pm002_flags_courtyard_edge_overhang_and_clearance(self) -> None:
        # R1 courtyard half-width is 1.48 mm; at x=101.0 left edge is 99.52 < 100.0 (overhang!)
        report = self._write_and_lint(_make_clean_board_sexp(courtyard_x=101.0))
        pm_errors = [f for f in report.errors if f.rule_id == "PM-002"]
        self.assertGreaterEqual(len(pm_errors), 1)
        self.assertTrue(any("R1" in f.message for f in pm_errors))
        self.assertFalse(report.passed)

    def test_warnings_and_strict_promotion(self) -> None:
        # C1 far away (>3mm from U1 power pins), no fiducials, no silkscreen rev label
        pcb = _make_clean_board_sexp(
            cap_x=130.0,
            cap_y=120.0,
            include_fiducials=False,
            include_rev_label=False,
        )
        report = self._write_and_lint(pcb, strict=False)
        warn_ids = {f.rule_id for f in report.warnings}
        self.assertIn("DC-001", warn_ids)
        self.assertIn("FD-001", warn_ids)
        self.assertIn("SILK-REV", warn_ids)
        self.assertEqual(report.errors, [])
        self.assertTrue(report.passed)

        # --strict promotes warnings to errors
        strict_report = self._write_and_lint(pcb, strict=True)
        self.assertFalse(strict_report.passed)
        err_ids = {f.rule_id for f in strict_report.errors}
        self.assertIn("DC-001", err_ids)
        self.assertIn("FD-001", err_ids)
        self.assertIn("SILK-REV", err_ids)

    def test_dc001_ignores_bulk_caps_and_checks_per_ic_power_pin(self) -> None:
        # Distant bulk SMD caps (> 1 uF or tant/elec/cp_ footprint) should not trigger DC-001
        # when every IC power pin has a local <= 1 uF ceramic cap within 3.0 mm.
        bulk_caps = """
	(footprint "Capacitor_SMD:C_0805_2012Metric"
		(layer "F.Cu")
		(at 132 120)
		(property "Reference" "C2" (at 0 -1.4) (layer "F.SilkS"))
		(property "Value" "10uF" (at 0 1.4) (layer "F.SilkS"))
		(pad "1" smd roundrect (at -0.95 0) (size 0.9 1.3) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at 0.95 0) (size 0.9 1.3) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
	(footprint "Capacitor_Tantalum_SMD:C_Tant_3216"
		(layer "F.Cu")
		(at 132 115)
		(property "Reference" "C3" (at 0 -1.4) (layer "F.SilkS"))
		(property "Value" "100nF" (at 0 1.4) (layer "F.SilkS"))
		(pad "1" smd roundrect (at -1.0 0) (size 0.9 1.3) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at 1.0 0) (size 0.9 1.3) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
	(footprint "Capacitor_SMD:C_0603_1608Metric"
		(layer "F.Cu")
		(at 132 110)
		(property "Reference" "C4" (at 0 -1.4) (layer "F.SilkS"))
		(property "Value" "2u2" (at 0 1.4) (layer "F.SilkS"))
		(pad "1" smd roundrect (at -0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at 0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
"""
        report_ok = self._write_and_lint(_make_clean_board_sexp(extra_top=bulk_caps))
        dc_ok = [f for f in report_ok.warnings if f.rule_id == "DC-001"]
        self.assertEqual(dc_ok, [], f"Bulk caps should not trigger DC-001: {dc_ok}")

        # A local 10uF bulk cap does NOT satisfy HF bypass for an IC power pin
        # when C1 (100nF) is moved far away (>3.0 mm).
        local_bulk = """
	(footprint "Capacitor_SMD:C_0805_2012Metric"
		(layer "F.Cu")
		(at 112.0 110.0)
		(property "Reference" "C2" (at 0 -1.4) (layer "F.SilkS"))
		(property "Value" "10uF" (at 0 1.4) (layer "F.SilkS"))
		(pad "1" smd roundrect (at -0.95 0) (size 0.9 1.3) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at 0.95 0) (size 0.9 1.3) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
"""
        report_miss = self._write_and_lint(
            _make_clean_board_sexp(cap_x=132.0, cap_y=120.0, extra_top=local_bulk)
        )
        dc_miss = [f for f in report_miss.warnings if f.rule_id == "DC-001"]
        self.assertEqual(
            len(dc_miss), 1, f"Expected 1 DC-001 warning on U1.1: {dc_miss}"
        )
        self.assertEqual(dc_miss[0].ref, "U1")
        self.assertEqual(dc_miss[0].pad, "1")

        # An IC with two power pins where only one has a local <= 1 uF ceramic cap
        # warns only on the uncovered pin.
        extra_ic_and_cap = """
	(footprint "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
		(layer "F.Cu")
		(at 125 120)
		(property "Reference" "U2" (at 0 -3.5) (layer "F.SilkS"))
		(fp_rect (start -3.7 -2.7) (end 3.7 2.7) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
		(pad "1" smd roundrect (at -2.475 -1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "4" smd roundrect (at -2.475 1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
		(pad "5" smd roundrect (at 2.475 1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG1"))
		(pad "8" smd roundrect (at 2.475 -1.905) (size 1.95 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net "-5V"))
	)
	(footprint "Capacitor_SMD:C_0603_1608Metric"
		(layer "F.Cu")
		(at 122.0 119.0)
		(property "Reference" "C5" (at 0 -1.4) (layer "F.SilkS"))
		(property "Value" "1uF" (at 0 1.4) (layer "F.SilkS"))
		(pad "1" smd roundrect (at -0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
		(pad "2" smd roundrect (at 0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
	)
"""
        report_u2 = self._write_and_lint(
            _make_clean_board_sexp(extra_top=extra_ic_and_cap)
        )
        dc_u2 = [f for f in report_u2.warnings if f.rule_id == "DC-001"]
        self.assertEqual(len(dc_u2), 1, f"Expected 1 DC-001 warning on U2.8: {dc_u2}")
        self.assertEqual(dc_u2[0].ref, "U2")
        self.assertEqual(dc_u2[0].pad, "8")

    def test_cli_json_and_exit_codes(self) -> None:
        script = _SKILL_DIR / "scripts" / "pcb_dfm_lint.py"
        with tempfile.TemporaryDirectory(prefix="test_pcb_cli_") as td:
            clean_pcb = Path(td) / "clean.kicad_pcb"
            clean_pcb.write_text(_make_clean_board_sexp(), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(clean_pcb), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["errors"], [])

            warn_pcb = Path(td) / "warn.kicad_pcb"
            warn_pcb.write_text(
                _make_clean_board_sexp(include_fiducials=False), encoding="utf-8"
            )
            proc_w = subprocess.run(
                [sys.executable, str(script), str(warn_pcb), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_w.returncode, 0)
            proc_s = subprocess.run(
                [sys.executable, str(script), str(warn_pcb), "--strict", "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_s.returncode, 0)


class TestPcbBuilderPurePythonHelpers(unittest.TestCase):
    def test_asymmetric_fiducial_positions_clear_edges_and_obstacles(self) -> None:
        import kicad_pcb_builder as pb

        bbox = (100.0, 100.0, 140.0, 130.0)
        # Put an obstacle right over the default top-left corner (104, 104)
        obstacles = [
            pb.KeepoutObstacle(
                layer="F.Cu",
                polygon=[
                    (103.0, 103.0),
                    (106.0, 103.0),
                    (106.0, 106.0),
                    (103.0, 106.0),
                ],
                kind="footprint",
                source="U1",
            )
        ]
        pts = pb.compute_asymmetric_fiducial_positions(
            bbox, obstacles, edge_clearance_mm=3.85, count=3
        )
        self.assertEqual(len(pts), 3)
        for x, y in pts:
            self.assertGreaterEqual(x - 100.0, 3.85 - 1e-6)
            self.assertGreaterEqual(140.0 - x, 3.85 - 1e-6)
            self.assertGreaterEqual(y - 100.0, 3.85 - 1e-6)
            self.assertGreaterEqual(130.0 - y, 3.85 - 1e-6)
            self.assertFalse(
                pb.circle_intersects_polygon(x, y, 1.0, obstacles[0].polygon)
            )
        # Non-collinear check (cross product != 0)
        (x1, y1), (x2, y2), (x3, y3) = pts
        area2 = abs((x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1))
        self.assertGreater(area2, 10.0)

        # Override support
        overrides = [(105.0, 105.0), (135.0, 105.0), (105.0, 125.0)]
        self.assertEqual(
            pb.compute_asymmetric_fiducial_positions(bbox, [], overrides=overrides),
            overrides,
        )

    def test_fanout_candidate_avoids_pad_and_keepout(self) -> None:
        import kicad_pcb_builder as pb
        from kicad_hw import fab_presets

        rules = pb.BoardRules.from_preset(fab_presets.get_preset("jlcpcb-2layer-std"))
        # Block the +X direction with a keepout
        obstacles = [
            pb.KeepoutObstacle(
                layer="F.Cu",
                polygon=[
                    (111.0, 109.0),
                    (114.0, 109.0),
                    (114.0, 111.0),
                    (111.0, 111.0),
                ],
                kind="rule_area",
                source="KO1",
            )
        ]
        res = pb.compute_fanout_candidate(
            pad_xy=(110.0, 110.0),
            pad_size=(1.95, 0.6),
            pad_rot_deg=0.0,
            layer="F.Cu",
            rules=rules,
            obstacles=obstacles,
        )
        # Via must not overlap the SMD pad and must not intrude into KO1
        vx, vy = res.via_xy
        vr = res.via_diameter_mm / 2.0
        self.assertFalse(pb.circle_intersects_polygon(vx, vy, vr, obstacles[0].polygon))
        dx = max(abs(vx - 110.0) - 1.95 / 2.0, 0.0)
        dy = max(abs(vy - 110.0) - 0.6 / 2.0, 0.0)
        self.assertGreaterEqual((dx * dx + dy * dy) ** 0.5, vr - 1e-6)

    def test_board_rules_hole_clearances_net_classes_and_width_overrides(self) -> None:
        import kicad_pcb_builder as pb
        import pcb_router as pr
        from kicad_hw import fab_presets

        # Default from jlcpcb-2layer-std preset carries 0.25 mm hole clearance & 0.50 mm hole-to-hole
        rules_default = pb.BoardRules.from_preset("jlcpcb-2layer-std")
        self.assertAlmostEqual(rules_default.min_hole_clearance_mm, 0.25, places=6)
        self.assertAlmostEqual(rules_default.min_hole_to_hole_mm, 0.50, places=6)
        self.assertEqual(rules_default.net_classes, {})
        self.assertEqual(rules_default.net_widths_mm, {})

        # Merged with .kicad_pro rules: stricter values preserved, below-floor values raised,
        # net_classes carried, and per-net width overrides supported.
        pro_rules = fab_presets.ProjectDesignRules(
            min_hole_clearance_mm=0.35,  # stricter than 0.25 -> preserved
            min_hole_to_hole_mm=0.40,  # below 0.50 floor -> raised to 0.50
            net_classes={
                "Default": {
                    "track_width": 0.25,
                    "clearance": 0.20,
                    "via_diameter": 0.60,
                    "via_drill": 0.30,
                },
                "Power": {
                    "track_width": 0.50,
                    "clearance": 0.25,
                    "via_diameter": 0.80,
                    "via_drill": 0.40,
                },
            },
        )
        rules = pb.BoardRules.from_preset(
            "jlcpcb-2layer-std",
            pro_rules,
            net_widths_mm={"+12V": 0.50, "-12V": 0.50, "TINY": 0.10},
        )
        self.assertAlmostEqual(rules.min_hole_clearance_mm, 0.35, places=6)
        self.assertAlmostEqual(rules.min_hole_to_hole_mm, 0.50, places=6)
        self.assertIn("Power", rules.net_classes)
        self.assertAlmostEqual(
            rules.net_classes["Power"]["track_width"], 0.50, places=6
        )
        self.assertAlmostEqual(rules.track_width_for_net("+12V"), 0.50, places=6)
        self.assertAlmostEqual(rules.track_width_for_net("-12V"), 0.50, places=6)
        # Per-net width below preset floor (0.15 mm) is clamped up to min_track_width_mm
        self.assertAlmostEqual(rules.track_width_for_net("TINY"), 0.15, places=6)
        # Unknown net falls back to default_track_width_mm (or explicit net_class)
        self.assertAlmostEqual(rules.track_width_for_net("SIG1"), 0.25, places=6)
        self.assertAlmostEqual(
            rules.track_width_for_net("PWR_BUS", net_class="Power"), 0.50, places=6
        )

        # RouteConfig.from_board_rules propagates all fields cleanly
        rcfg = pr.RouteConfig.from_board_rules(rules, grid_mm=0.25, pour_nets=("GND",))
        self.assertAlmostEqual(rcfg.min_hole_clearance_mm, 0.35, places=6)
        self.assertAlmostEqual(rcfg.min_hole_to_hole_mm, 0.50, places=6)
        self.assertAlmostEqual(rcfg.width_for_net("+12V"), 0.50, places=6)
        self.assertAlmostEqual(rcfg.width_for_net("TINY"), 0.15, places=6)
        self.assertEqual(rcfg.pour_nets, ("GND",))

    def test_zone_thermal_relief_defaults_and_fab_preset_clamping(self) -> None:
        import inspect

        import kicad_pcb_builder as pb
        import pcb_router as pr

        # 1. RouteConfig fine-pitch defaults (0.20 / 0.20 / 0.25 mm)
        default_cfg = pr.RouteConfig()
        self.assertAlmostEqual(default_cfg.zone_min_thickness_mm, 0.20, places=6)
        self.assertAlmostEqual(default_cfg.zone_thermal_gap_mm, 0.20, places=6)
        self.assertAlmostEqual(default_cfg.zone_thermal_spoke_width_mm, 0.25, places=6)

        # 2. Built-in Fab Presets have floors <= 0.152 mm -> use 0.20 / 0.20 / 0.25 mm
        for preset_id in (
            "jlcpcb-2layer-std",
            "jlcpcb-4layer-std",
            "pcbway-2layer-std",
        ):
            rules = pb.BoardRules.from_preset(preset_id)
            cfg = pr.RouteConfig.from_board_rules(rules)
            self.assertAlmostEqual(cfg.zone_min_thickness_mm, 0.20, places=6)
            self.assertAlmostEqual(cfg.zone_thermal_gap_mm, 0.20, places=6)
            self.assertAlmostEqual(cfg.zone_thermal_spoke_width_mm, 0.25, places=6)

        # 3. Coarser custom Fab Preset / BoardRules floors clamp upward
        from dataclasses import replace

        coarse_rules = replace(
            pb.BoardRules.from_preset("jlcpcb-2layer-std"),
            min_track_width_mm=0.30,
            min_clearance_mm=0.25,
        )
        coarse_cfg = pr.RouteConfig.from_board_rules(coarse_rules)
        self.assertAlmostEqual(coarse_cfg.zone_min_thickness_mm, 0.30, places=6)
        self.assertAlmostEqual(coarse_cfg.zone_thermal_gap_mm, 0.25, places=6)
        self.assertAlmostEqual(coarse_cfg.zone_thermal_spoke_width_mm, 0.30, places=6)

        # 4. PcbBuilder.add_copper_zone() defaults stay synchronized
        sig = inspect.signature(pb.PcbBuilder.add_copper_zone)
        self.assertAlmostEqual(
            sig.parameters["min_thickness_mm"].default, 0.20, places=6
        )
        self.assertAlmostEqual(sig.parameters["thermal_gap_mm"].default, 0.20, places=6)
        self.assertAlmostEqual(
            sig.parameters["thermal_bridge_mm"].default, 0.25, places=6
        )


class TestSkillMdHygiene(unittest.TestCase):
    def test_skill_md_frontmatter_and_hygiene(self) -> None:
        skill_md = _SKILL_DIR / "SKILL.md"
        self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertGreaterEqual(len(lines), 50)
        self.assertLessEqual(len(lines), 160, f"SKILL.md too long: {len(lines)} lines")

        # Extract YAML frontmatter
        self.assertEqual(lines[0].strip(), "---")
        end_idx = lines.index("---", 1)
        fm = "\n".join(lines[1:end_idx])
        self.assertIn("name: kicad-pcb-layout", fm)
        # Word count of description <= 45 words and no negation words
        desc_match = re.search(r"description:\s*>-\s*\n((?:  .+\n?)+)", fm)
        self.assertIsNotNone(desc_match, "Expected folded description in frontmatter")
        desc_text = " ".join(line.strip() for line in desc_match.group(1).splitlines())
        words = desc_text.split()
        self.assertLessEqual(
            len(words), 45, f"Description too long: {len(words)} words"
        )

        # No redundant "Related Skills" section
        self.assertNotIn("## Related Skills", text)

        # Zero GLOSSARY _Avoid_ synonyms
        avoid_terms = [
            "Physical center",
            "shaft coordinate",
            "mount origin",
            "Board sync state",
            "netlist match",
            "Unmatched footprint",
            "dangling footprint",
            "Manufacturer profile",
            "house rules",
            "Render check",
            "screenshot review",
            "visual eyeball",
            "Quick review",
            "lint pass",
        ]
        low = text.lower()
        for bad in avoid_terms:
            self.assertNotIn(bad.lower(), low, f"Found avoided glossary term: {bad}")

        # Staged floorplan preview, full placement, and repeatable routing workflow
        for required_snippet in (
            "layout_pcb.py --preview",
            "layout_pcb.py",
            "route_pcb.py",
            "pcb_router",
            "route_nets",
            "clear_unlocked",
        ):
            self.assertIn(
                required_snippet,
                text,
                f"Expected staged workflow documentation to include {required_snippet!r}",
            )


class TestPcbRouterCore(unittest.TestCase):
    """Tier 1 tests for pure-Python PathFinder 2-layer PCB router core (pcb_router.py)."""

    def test_zero_pcbnew_imports_and_l2_circular_pad_halo(self) -> None:
        import ast

        import pcb_router as pr

        # Core module must have zero top-level pcbnew imports (runs under system python3)
        tree = ast.parse(Path(pr.__file__).read_text(encoding="utf-8"))
        top_imports: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_imports.add(node.module.split(".")[0])
        self.assertNotIn("pcbnew", top_imports)
        # Circular pad at (5.0, 5.0), diameter 1.0 mm (radius 0.5 mm), on F.Cu
        pad = pr.PadObstacle(
            x_mm=5.0,
            y_mm=5.0,
            width_mm=1.0,
            height_mm=1.0,
            net="NET_A",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
        )
        cfg = pr.RouteConfig(
            grid_mm=0.25,
            track_width_mm=0.25,
            clearance_mm=0.20,
            clearance_epsilon_mm=0.01,
        )
        # Required Euclidean distance from center for a foreign trace:
        # r_p (0.50) + w/2 (0.125) + c (0.20) + eps (0.01) = 0.835 mm
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            pads=[pad],
            config=cfg,
        )
        # (5.75, 5.0): dist = 0.75 < 0.835 -> blocked for foreign net
        self.assertTrue(router.is_track_point_blocked(5.75, 5.0, "F.Cu", net="NET_B"))
        # (5.75, 5.75): L_inf = 0.75 < 0.835 (would be blocked by Chebyshev!),
        # but L_2 = sqrt(0.75^2 + 0.75^2) = 1.0607 >= 0.835 -> MUST NOT be blocked!
        self.assertFalse(router.is_track_point_blocked(5.75, 5.75, "F.Cu", net="NET_B"))
        # Same net is not blocked by its own pad copper
        self.assertFalse(router.is_track_point_blocked(5.0, 5.0, "F.Cu", net="NET_A"))
        # Other layer (B.Cu) is not blocked by F.Cu SMD pad
        self.assertFalse(router.is_track_point_blocked(5.0, 5.0, "B.Cu", net="NET_B"))

    def test_l2_rotated_rectangular_and_oval_pad_halos(self) -> None:
        import pcb_router as pr

        # Rectangular pad 2.0 x 0.6 mm centered at (5.0, 5.0), rotated 45 deg
        rect_pad = pr.PadObstacle(
            x_mm=5.0,
            y_mm=5.0,
            width_mm=2.0,
            height_mm=0.6,
            net="NET_A",
            layers=("F.Cu",),
            shape="rect",
            rot_deg=45.0,
            is_smd=True,
        )
        cfg = pr.RouteConfig(
            grid_mm=0.25,
            track_width_mm=0.25,
            clearance_mm=0.20,
            clearance_epsilon_mm=0.01,
        )
        # Margin from pad copper = w/2 + c + eps = 0.335 mm
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            pads=[rect_pad],
            config=cfg,
        )
        # Along the rotated long axis (45 deg CCW in KiCad +Y-down coords: (+cos45, -sin45)):
        # (5.75, 4.25) -> dx=0.75, dy=-0.75 -> u = 1.0607, v = 0
        # hx = 1.0 -> dist = 0.0607 < 0.335 -> blocked
        self.assertTrue(router.is_track_point_blocked(5.75, 4.25, "F.Cu", net="NET_B"))
        # Perpendicular to the rotated long axis (+sin45, +cos45):
        # (5.5, 5.5) -> dx=0.5, dy=0.5 -> u = 0, v = 0.7071
        # hy = 0.3 -> dist = 0.4071 >= 0.335 -> NOT blocked!
        # (An unrotated or axis-aligned AABB halo would wrongly block (5.5, 5.5).)
        self.assertFalse(router.is_track_point_blocked(5.5, 5.5, "F.Cu", net="NET_B"))
        # _pad_edge_distance_along_ray uses the same KiCad CCW screen convention
        s45 = math.sqrt(0.5)
        self.assertAlmostEqual(
            pr._pad_edge_distance_along_ray(rect_pad, s45, -s45), 1.0, places=5
        )
        self.assertAlmostEqual(
            pr._pad_edge_distance_along_ray(rect_pad, s45, s45), 0.3, places=5
        )

        # Oval pad 2.0 x 1.0 mm at (5.0, 5.0), unrotated:
        # At (6.0, 5.5): corner of 2.0x1.0 bounding box -> for a rect, dist = 0.0,
        # but for an oval (endcap center at u=0.5, r=0.5), dist = hypot(0.5, 0.5) - 0.5 = 0.2071 < 0.335 (blocked).
        # At (6.0, 5.75): dist = hypot(0.5, 0.75) - 0.5 = 0.4014 >= 0.335 (allowed, whereas rect dist = 0.25 < 0.335!)
        oval_pad = pr.PadObstacle(
            x_mm=5.0,
            y_mm=5.0,
            width_mm=2.0,
            height_mm=1.0,
            net="NET_A",
            layers=("F.Cu",),
            shape="oval",
            rot_deg=0.0,
            is_smd=True,
        )
        router_oval = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            pads=[oval_pad],
            config=cfg,
        )
        self.assertTrue(
            router_oval.is_track_point_blocked(6.0, 5.5, "F.Cu", net="NET_B")
        )
        self.assertFalse(
            router_oval.is_track_point_blocked(6.0, 5.75, "F.Cu", net="NET_B")
        )

    def test_via_mask_enforces_vp001_hole_to_hole_and_granular_keepouts(self) -> None:
        import pcb_router as pr

        # SMD pad on NET_A at (5.0, 5.0), size 1.0 x 1.0 mm (copper extends x in [4.5, 5.5])
        smd_pad = pr.PadObstacle(
            x_mm=5.0,
            y_mm=5.0,
            width_mm=1.0,
            height_mm=1.0,
            net="NET_A",
            layers=("F.Cu",),
            shape="rect",
            is_smd=True,
        )
        # THT pad on NET_A at (10.0, 5.0), drill 1.0 mm (drill radius 0.5 mm)
        tht_pad = pr.PadObstacle(
            x_mm=10.0,
            y_mm=5.0,
            width_mm=1.7,
            height_mm=1.7,
            net="NET_A",
            layers=("F.Cu", "B.Cu"),
            shape="circle",
            drill_mm=1.0,
            is_smd=False,
        )
        # Granular keepout 1: no_vias=True, no_tracks=False around (15, 5)
        ko_no_vias = pr.KeepoutZone(
            polygon=((14.0, 4.0), (16.0, 4.0), (16.0, 6.0), (14.0, 6.0)),
            layers=("F.Cu", "B.Cu"),
            no_tracks=False,
            no_vias=True,
            source="KO_NO_VIAS",
        )
        # Granular keepout 2: no_tracks=True, no_vias=False around (15, 10)
        ko_no_tracks = pr.KeepoutZone(
            polygon=((14.0, 9.0), (16.0, 9.0), (16.0, 11.0), (14.0, 11.0)),
            layers=("F.Cu",),
            no_tracks=True,
            no_vias=False,
            source="KO_NO_TRACKS",
        )
        cfg = pr.RouteConfig(
            grid_mm=0.25,
            via_diameter_mm=0.60,  # r_v = 0.30
            via_drill_mm=0.30,  # r_vd = 0.15
            clearance_mm=0.20,
            min_hole_to_hole_mm=0.50,
            clearance_epsilon_mm=0.01,
        )
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 20.0, 15.0),
            pads=[smd_pad, tht_pad],
            keepouts=[ko_no_vias, ko_no_tracks],
            config=cfg,
        )

        # VP-001: Even on the SAME net (NET_A), via at (5.75, 5.0) is 0.25 mm from pad edge < d_v/2 (0.30) -> BLOCKED!
        self.assertTrue(router.is_via_point_blocked(5.0, 5.0, net="NET_A"))
        self.assertTrue(router.is_via_point_blocked(5.75, 5.0, net="NET_A"))
        # At (6.0, 5.0), dist to pad edge = 0.50 mm >= 0.30 + 0.01 -> ALLOWED for SAME net!
        self.assertFalse(router.is_via_point_blocked(6.0, 5.0, net="NET_A"))
        # At (6.0, 5.0), for FOREIGN net (NET_B), dist 0.50 < r_v (0.30) + c (0.20) + eps (0.01) = 0.51 -> BLOCKED!
        self.assertTrue(router.is_via_point_blocked(6.0, 5.0, net="NET_B"))

        # min_hole_to_hole_mm: THT drill radius 0.50 + via drill radius 0.15 + 0.50 + 0.01 = 1.16 mm
        # Even on SAME net (NET_A), via at (11.0, 5.0) is dist 1.0 < 1.16 -> BLOCKED!
        self.assertTrue(router.is_via_point_blocked(11.0, 5.0, net="NET_A"))
        # At (11.25, 5.0), dist = 1.25 >= 1.16 -> ALLOWED for SAME net!
        self.assertFalse(router.is_via_point_blocked(11.25, 5.0, net="NET_A"))

        # Granular RULE_AREA: KO_NO_VIAS blocks vias at (15, 5) but allows tracks
        self.assertTrue(router.is_via_point_blocked(15.0, 5.0, net="NET_A"))
        self.assertFalse(router.is_track_point_blocked(15.0, 5.0, "F.Cu", net="NET_A"))

        # Granular RULE_AREA: KO_NO_TRACKS blocks F.Cu tracks at (15, 10) but allows B.Cu tracks and vias
        self.assertTrue(router.is_track_point_blocked(15.0, 10.0, "F.Cu", net="NET_A"))
        self.assertFalse(router.is_track_point_blocked(15.0, 10.0, "B.Cu", net="NET_A"))
        self.assertFalse(router.is_via_point_blocked(15.0, 10.0, net="NET_A"))

    def test_collinear_segment_merging_and_off_grid_pad_routing(self) -> None:
        import pcb_router as pr

        # Direct unit test of collinear merging: 5 collinear points + a 45-deg bend + 3 collinear points
        pts = [
            (0.0, 0.0),
            (0.25, 0.0),
            (0.50, 0.0),
            (0.75, 0.0),
            (1.00, 0.0),
            (1.25, 0.25),
            (1.50, 0.50),
            (1.75, 0.75),
        ]
        merged = pr.merge_collinear_points(pts)
        self.assertEqual(merged, [(0.0, 0.0), (1.0, 0.0), (1.75, 0.75)])

        # Off-grid pads (1.27 mm SOIC-style off-grid centers) route cleanly with stubs & minimal segments
        p1 = pr.PadObstacle(
            x_mm=2.13,
            y_mm=3.07,
            width_mm=0.6,
            height_mm=0.6,
            net="SIG1",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
        )
        p2 = pr.PadObstacle(
            x_mm=7.13,
            y_mm=3.07,
            width_mm=0.6,
            height_mm=0.6,
            net="SIG1",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
        )
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 6.0),
            pads=[p1, p2],
            config=pr.RouteConfig(grid_mm=0.25),
        )
        res = router.route([pr.NetSpec(name="SIG1", pads=(p1, p2))])
        self.assertTrue(res.success)
        self.assertEqual(res.routed_nets, ["SIG1"])
        self.assertEqual(res.unrouted_nets, [])
        self.assertEqual(res.via_count, 0)
        # All segments on F.Cu (layer bias), connected to exact off-grid pad centers, and merged (<= 3 segs)
        self.assertTrue(all(s.layer == "F.Cu" for s in res.segments))
        self.assertLessEqual(len(res.segments), 3)
        endpoints = {
            (round(s.start_mm[0], 4), round(s.start_mm[1], 4)) for s in res.segments
        } | {(round(s.end_mm[0], 4), round(s.end_mm[1], 4)) for s in res.segments}
        self.assertIn((2.13, 3.07), endpoints)
        self.assertIn((7.13, 3.07), endpoints)

    def test_diagonal_crossing_prevention_avoids_foreign_diagonal(self) -> None:
        import pcb_router as pr

        # Tiny track/clearance on a coarse grid so only explicit diagonal-crossing prevention
        # stops a diagonal move across a fixed foreign 45-deg track on F.Cu.
        fixed_diag = pr.TrackObstacle(
            start_mm=(3.0, 3.0),
            end_mm=(4.0, 4.0),
            width_mm=0.05,
            layer="F.Cu",
            net="FIXED",
            locked=True,
        )
        p1 = pr.PadObstacle(
            x_mm=4.0,
            y_mm=3.0,
            width_mm=0.2,
            height_mm=0.2,
            net="SIG",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
        )
        p2 = pr.PadObstacle(
            x_mm=3.0,
            y_mm=4.0,
            width_mm=0.2,
            height_mm=0.2,
            net="SIG",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
        )
        cfg = pr.RouteConfig(
            grid_mm=1.0,
            track_width_mm=0.05,
            clearance_mm=0.05,
            via_diameter_mm=0.2,
            via_drill_mm=0.1,
            min_copper_edge_clearance_mm=0.2,
            min_hole_clearance_mm=0.05,
            min_hole_to_hole_mm=0.1,
            clearance_epsilon_mm=0.005,
        )
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 7.0, 7.0),
            pads=[p1, p2],
            tracks=[fixed_diag],
            config=cfg,
        )
        res = router.route([pr.NetSpec(name="SIG", pads=(p1, p2))])
        self.assertTrue(res.success)
        # No F.Cu segment of SIG may intersect FIXED (3,3)->(4,4)
        for seg in res.segments:
            if seg.layer == "F.Cu":
                self.assertFalse(
                    pr._segments_intersect(
                        seg.start_mm, seg.end_mm, fixed_diag.start_mm, fixed_diag.end_mm
                    ),
                    f"SIG segment {seg} crossed foreign diagonal {fixed_diag}",
                )

    def test_pathfinder_resolves_congested_crossing_mst_pour_and_net_widths(
        self,
    ) -> None:
        import pcb_router as pr

        # Two crossing nets (NET_H horizontal, NET_V vertical) + a 3-pin power rail (+12V)
        # + a GND pour net (must be excluded) + a locked fixed track obstacle.
        pads = [
            # NET_H: (2, 6) -> (12, 6) on F.Cu
            pr.PadObstacle(2.0, 6.0, 0.8, 0.8, "NET_H", ("F.Cu",), "rect", is_smd=True),
            pr.PadObstacle(
                12.0, 6.0, 0.8, 0.8, "NET_H", ("F.Cu",), "rect", is_smd=True
            ),
            # NET_V: (7, 2) -> (7, 10) on F.Cu (must cross NET_H)
            pr.PadObstacle(7.0, 2.0, 0.8, 0.8, "NET_V", ("F.Cu",), "rect", is_smd=True),
            pr.PadObstacle(
                7.0, 10.0, 0.8, 0.8, "NET_V", ("F.Cu",), "rect", is_smd=True
            ),
            # +12V 3-pin multi-pin net (decomposed via Prim's MST)
            pr.PadObstacle(
                2.0, 12.0, 0.9, 0.9, "+12V", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                7.0, 12.0, 0.9, 0.9, "+12V", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                12.0, 12.0, 0.9, 0.9, "+12V", ("F.Cu",), "circle", is_smd=True
            ),
            # GND pour net (excluded by default pour_nets=("GND",))
            pr.PadObstacle(2.0, 2.0, 0.9, 0.9, "GND", ("F.Cu",), "circle", is_smd=True),
            pr.PadObstacle(
                12.0, 2.0, 0.9, 0.9, "GND", ("F.Cu",), "circle", is_smd=True
            ),
        ]
        # Force the crossing by blocking F.Cu bypasses at the top/bottom edges of NET_H
        keepouts = [
            pr.KeepoutZone(
                polygon=((6.0, 0.0), (8.0, 0.0), (8.0, 1.2), (6.0, 1.2)),
                layers=("F.Cu", "B.Cu"),
                no_tracks=True,
                no_vias=True,
                source="TOP_WALL",
            ),
            pr.KeepoutZone(
                polygon=((6.0, 10.8), (8.0, 10.8), (8.0, 11.4), (6.0, 11.4)),
                layers=("F.Cu", "B.Cu"),
                no_tracks=True,
                no_vias=True,
                source="BOT_WALL",
            ),
        ]
        # Locked pre-routed track on F.Cu that routed nets must respect
        locked_track = pr.TrackObstacle(
            start_mm=(4.5, 4.0),
            end_mm=(4.5, 8.0),
            width_mm=0.25,
            layer="F.Cu",
            net="LOCKED_SIG",
            locked=True,
        )
        cfg = pr.RouteConfig(
            grid_mm=0.25,
            track_width_mm=0.25,
            clearance_mm=0.20,
            via_diameter_mm=0.60,
            via_drill_mm=0.30,
            net_widths_mm={"+12V": 0.50},
            pour_nets=("GND",),
            max_iterations=25,
        )
        nets = [
            pr.NetSpec("NET_H", (pads[0], pads[1])),
            pr.NetSpec("NET_V", (pads[2], pads[3])),
            pr.NetSpec("+12V", (pads[4], pads[5], pads[6])),
            pr.NetSpec("GND", (pads[7], pads[8])),
        ]
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 14.0, 14.0),
            pads=pads,
            keepouts=keepouts,
            tracks=[locked_track],
            config=cfg,
        )
        res = router.route(nets)
        self.assertTrue(
            res.success, f"Expected success, got unrouted={res.unrouted_nets}"
        )
        self.assertEqual(res.routed_nets, ["+12V", "NET_H", "NET_V"])
        self.assertEqual(res.unrouted_nets, [])
        self.assertNotIn("GND", res.routed_nets)
        self.assertGreater(res.total_length_mm, 0.0)
        self.assertGreaterEqual(res.iterations, 1)

        # Verify +12V got its 0.50 mm width override and signals got 0.25 mm
        p12_segs = [s for s in res.segments if s.net == "+12V"]
        self.assertGreaterEqual(len(p12_segs), 1)
        self.assertTrue(all(abs(s.width_mm - 0.50) < 1e-6 for s in p12_segs))
        sig_segs = [s for s in res.segments if s.net in ("NET_H", "NET_V")]
        self.assertTrue(all(abs(s.width_mm - 0.25) < 1e-6 for s in sig_segs))

        # Verify zero pairwise clearance violations between foreign routed segments
        for i in range(len(res.segments)):
            sa = res.segments[i]
            for j in range(i + 1, len(res.segments)):
                sb = res.segments[j]
                if sa.net == sb.net or sa.layer != sb.layer:
                    continue
                d = pr._segment_to_segment_dist(
                    sa.start_mm, sa.end_mm, sb.start_mm, sb.end_mm
                )
                req = 0.5 * (sa.width_mm + sb.width_mm) + cfg.clearance_mm - 0.01
                self.assertGreaterEqual(d, req, f"Clearance violation: {sa} vs {sb}")

        # Verify locked track is respected by all F.Cu routed segments
        for seg in res.segments:
            if seg.layer == "F.Cu":
                d = pr._segment_to_segment_dist(
                    seg.start_mm, seg.end_mm, locked_track.start_mm, locked_track.end_mm
                )
                req = (
                    0.5 * (seg.width_mm + locked_track.width_mm)
                    + cfg.clearance_mm
                    - 0.01
                )
                self.assertGreaterEqual(d, req, f"Violated locked track: {seg}")

        # Verify every emitted via obeys VP-001 against all SMD pads (including same net)
        for via in res.vias:
            for pad in pads:
                if pad.is_smd:
                    d_pad = pr.point_to_pad_copper_distance(via.x_mm, via.y_mm, pad)
                    self.assertGreaterEqual(
                        d_pad,
                        0.5 * via.diameter_mm - 1e-6,
                        f"VP-001 violation: {via} overlaps SMD pad {pad}",
                    )

    def test_best_effort_partial_commit_and_hotspot_reporting(self) -> None:
        import pcb_router as pr

        # Scenario A: Unreachable pad enclosed by keepout box, alongside a routable net
        pads = [
            pr.PadObstacle(
                2.0, 2.0, 0.8, 0.8, "NET_OK", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                8.0, 2.0, 0.8, 0.8, "NET_OK", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                2.0, 7.0, 0.8, 0.8, "NET_TRAPPED", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                8.0, 7.0, 0.8, 0.8, "NET_TRAPPED", ("F.Cu",), "circle", is_smd=True
            ),
        ]
        # Full vertical wall splitting x=5 across both layers for y in [4.5, 10.0]
        wall = pr.KeepoutZone(
            polygon=((4.5, 4.5), (5.5, 4.5), (5.5, 10.0), (4.5, 10.0)),
            layers=("F.Cu", "B.Cu"),
            no_tracks=True,
            no_vias=True,
            source="DIVIDER_WALL",
        )
        # Also seal off y=4.5 from x=0..4.5 so (2, 7) is completely trapped
        seal = pr.KeepoutZone(
            polygon=((0.0, 4.5), (4.6, 4.5), (4.6, 5.2), (0.0, 5.2)),
            layers=("F.Cu", "B.Cu"),
            no_tracks=True,
            no_vias=True,
            source="TOP_SEAL",
        )
        cfg = pr.RouteConfig(grid_mm=0.25, max_iterations=5)
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            pads=pads,
            keepouts=[wall, seal],
            config=cfg,
        )
        res = router.route(
            [
                pr.NetSpec("NET_OK", (pads[0], pads[1])),
                pr.NetSpec("NET_TRAPPED", (pads[2], pads[3])),
            ]
        )
        self.assertFalse(res.success)
        self.assertEqual(res.routed_nets, ["NET_OK"])
        self.assertEqual(res.unrouted_nets, ["NET_TRAPPED"])
        self.assertTrue(all(s.net == "NET_OK" for s in res.segments))
        self.assertGreater(len(res.segments), 0)
        self.assertGreater(len(res.congested_hotspots_mm), 0)

        # JSON-serializable RouteResult with all required fields
        payload = json.loads(json.dumps(res.to_dict()))
        for key in (
            "success",
            "routed_nets",
            "unrouted_nets",
            "congested_hotspots_mm",
            "via_count",
            "total_length_mm",
            "iterations",
        ):
            self.assertIn(key, payload)

        # Scenario B: Narrow 1-track corridor on F.Cu only (B.Cu blocked) with 2 competing nets
        # Only 1 net can fit; the other must be ripped up cleanly with hotspot inside corridor.
        pads_b = [
            pr.PadObstacle(2.0, 4.0, 0.6, 0.6, "N1", ("F.Cu",), "circle", is_smd=True),
            pr.PadObstacle(8.0, 4.0, 0.6, 0.6, "N1", ("F.Cu",), "circle", is_smd=True),
            pr.PadObstacle(2.0, 6.0, 0.6, 0.6, "N2", ("F.Cu",), "circle", is_smd=True),
            pr.PadObstacle(8.0, 6.0, 0.6, 0.6, "N2", ("F.Cu",), "circle", is_smd=True),
        ]
        # Block all of B.Cu, and leave only a 0.50 mm tall gap on F.Cu at y in [4.75, 5.25] around x=5
        ko_b = [
            pr.KeepoutZone(
                polygon=((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)),
                layers=("B.Cu",),
                no_tracks=True,
                no_vias=True,
                source="NO_BCU",
            ),
            pr.KeepoutZone(
                polygon=((4.5, 0.0), (5.5, 0.0), (5.5, 4.70), (4.5, 4.70)),
                layers=("F.Cu",),
                no_tracks=True,
                no_vias=True,
                source="UPPER_GATE",
            ),
            pr.KeepoutZone(
                polygon=((4.5, 5.30), (5.5, 5.30), (5.5, 10.0), (4.5, 10.0)),
                layers=("F.Cu",),
                no_tracks=True,
                no_vias=True,
                source="LOWER_GATE",
            ),
        ]
        router_b = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            pads=pads_b,
            keepouts=ko_b,
            config=pr.RouteConfig(grid_mm=0.25, max_iterations=4),
        )
        res_b = router_b.route(
            [
                pr.NetSpec("N1", (pads_b[0], pads_b[1])),
                pr.NetSpec("N2", (pads_b[2], pads_b[3])),
            ]
        )
        self.assertFalse(res_b.success)
        self.assertEqual(len(res_b.routed_nets), 1)
        self.assertEqual(len(res_b.unrouted_nets), 1)
        self.assertGreater(len(res_b.congested_hotspots_mm), 0)
        # Hotspot must lie near the pinch corridor x in [4.0, 6.0], y in [4.5, 5.5]
        self.assertTrue(
            any(
                4.0 <= hx <= 6.0 and 4.5 <= hy <= 5.5
                for hx, hy in res_b.congested_hotspots_mm
            ),
            f"Expected hotspot in pinch corridor, got {res_b.congested_hotspots_mm}",
        )

    def test_pour_fanout_planner_enforces_vp001_and_avoids_routed_tracks(self) -> None:
        import pcb_router as pr

        # F.Cu SMD GND pad at (5.0, 5.0), size 1.0 x 0.6 mm, with a routed foreign signal track
        # right on its +X side at x=6.0 so fanout must dodge +X and stay VP-001 clean.
        gnd_smd = pr.PadObstacle(
            x_mm=5.0,
            y_mm=5.0,
            width_mm=1.0,
            height_mm=0.6,
            net="GND",
            layers=("F.Cu",),
            shape="rect",
            is_smd=True,
        )
        gnd_tht = pr.PadObstacle(
            x_mm=12.0,
            y_mm=5.0,
            width_mm=1.6,
            height_mm=1.6,
            net="GND",
            layers=("F.Cu", "B.Cu"),
            shape="circle",
            drill_mm=0.9,
            is_smd=False,
        )
        routed_sig = pr.RoutedSegment(
            net="SIG1",
            start_mm=(6.0, 2.0),
            end_mm=(6.0, 8.0),
            width_mm=0.25,
            layer="F.Cu",
        )
        cfg = pr.RouteConfig(grid_mm=0.25, pour_nets=("GND",))
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 16.0, 10.0),
            pads=[gnd_smd, gnd_tht],
            config=cfg,
        )
        fan_segs, fan_vias, failed_pts, failed_by_net = pr.plan_pour_fanouts(
            router, [routed_sig], [], pour_nets=("GND",)
        )
        self.assertEqual(failed_pts, [])
        self.assertEqual(failed_by_net, {})
        # Only the F.Cu SMD GND pad needs a fanout via (THT pad already reaches B.Cu)
        self.assertEqual(len(fan_vias), 1)
        self.assertEqual(len(fan_segs), 1)
        via = fan_vias[0]
        self.assertEqual(via.net, "GND")
        # VP-001: via copper must not touch/overlap SMD pad copper
        d_pad = pr.point_to_pad_copper_distance(via.x_mm, via.y_mm, gnd_smd)
        self.assertGreaterEqual(d_pad, 0.5 * via.diameter_mm - 1e-6)
        # Must clear the routed foreign track SIG1
        d_sig = pr._point_to_segment_dist(
            via.x_mm,
            via.y_mm,
            routed_sig.start_mm[0],
            routed_sig.start_mm[1],
            routed_sig.end_mm[0],
            routed_sig.end_mm[1],
        )
        self.assertGreaterEqual(
            d_sig,
            0.5 * via.diameter_mm + 0.5 * routed_sig.width_mm + cfg.clearance_mm - 1e-6,
        )

        # Dual-layer pour emits clearance-checked stitching vias when both layers pour
        _, dual_vias, dual_failed, dual_failed_by_net = pr.plan_pour_fanouts(
            router,
            [routed_sig],
            [],
            pour_nets=("GND",),
            pour_layers=("F.Cu", "B.Cu"),
            stitch_pitch_mm=5.0,
        )
        self.assertEqual(dual_failed, [])
        self.assertEqual(dual_failed_by_net, {})
        self.assertGreater(
            len(dual_vias), 1, "Expected stitching vias in dual-layer pour mode"
        )

    def test_route_config_propagates_net_classes_and_victim_priority(self) -> None:
        import kicad_pcb_builder as pb
        import pcb_router as pr

        # 1. BoardRules.net_classes propagates into RouteConfig (copied safely)
        rules = pb.BoardRules.from_preset("jlcpcb-2layer-std")
        rules.net_classes["Power"] = {"track_width": 0.5, "clearance": 0.25}
        cfg = pr.RouteConfig.from_board_rules(rules)
        self.assertIn("Power", cfg.net_classes)
        self.assertAlmostEqual(cfg.net_classes["Power"]["track_width"], 0.5)
        rules.net_classes["Power"]["track_width"] = 0.99
        self.assertAlmostEqual(cfg.net_classes["Power"]["track_width"], 0.5)

        # 2. Unknown fixed track layer is skipped rather than mapped to F.Cu
        unknown_trk = pr.TrackObstacle(
            start_mm=(2.0, 5.0),
            end_mm=(8.0, 5.0),
            width_mm=0.25,
            layer="In1.Cu",
            net="FOREIGN",
            locked=True,
        )
        router_u = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            tracks=[unknown_trk],
            config=pr.RouteConfig(grid_mm=0.25),
        )
        self.assertFalse(router_u.is_track_point_blocked(5.0, 5.0, "F.Cu", net="SIG"))

        # 3. Victim selection preserves wider power net (Z_PWR) over narrower signal net (A_SIG)
        pads_p = [
            pr.PadObstacle(
                2.0, 4.0, 0.6, 0.6, "A_SIG", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                8.0, 4.0, 0.6, 0.6, "A_SIG", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                2.0, 6.0, 0.6, 0.6, "Z_PWR", ("F.Cu",), "circle", is_smd=True
            ),
            pr.PadObstacle(
                8.0, 6.0, 0.6, 0.6, "Z_PWR", ("F.Cu",), "circle", is_smd=True
            ),
        ]
        ko_p = [
            pr.KeepoutZone(
                polygon=((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)),
                layers=("B.Cu",),
                no_tracks=True,
                no_vias=True,
                source="NO_BCU",
            ),
            pr.KeepoutZone(
                polygon=((4.5, 0.0), (5.5, 0.0), (5.5, 4.55), (4.5, 4.55)),
                layers=("F.Cu",),
                no_tracks=True,
                no_vias=True,
                source="UPPER_GATE",
            ),
            pr.KeepoutZone(
                polygon=((4.5, 5.45), (5.5, 5.45), (5.5, 10.0), (4.5, 10.0)),
                layers=("F.Cu",),
                no_tracks=True,
                no_vias=True,
                source="LOWER_GATE",
            ),
        ]
        router_p = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 10.0, 10.0),
            pads=pads_p,
            keepouts=ko_p,
            config=pr.RouteConfig(
                grid_mm=0.25,
                max_iterations=4,
                net_widths_mm={"Z_PWR": 0.50, "A_SIG": 0.25},
            ),
        )
        res_p = router_p.route(
            [
                pr.NetSpec("A_SIG", (pads_p[0], pads_p[1])),
                pr.NetSpec("Z_PWR", (pads_p[2], pads_p[3])),
            ]
        )
        self.assertFalse(res_p.success)
        self.assertEqual(res_p.routed_nets, ["Z_PWR"])
        self.assertEqual(res_p.unrouted_nets, ["A_SIG"])

        # 4. Multi-pour-net fanout attributes failure only to the failed pour net
        gnd_ok = pr.PadObstacle(
            3.0, 5.0, 0.8, 0.8, "GND", ("F.Cu",), "rect", is_smd=True
        )
        agnd_trapped = pr.PadObstacle(
            12.0, 5.0, 0.8, 0.8, "AGND", ("F.Cu",), "rect", is_smd=True
        )
        no_via_box = pr.KeepoutZone(
            polygon=((7.0, 0.0), (16.0, 0.0), (16.0, 10.0), (7.0, 10.0)),
            layers=("F.Cu", "B.Cu"),
            no_tracks=False,
            no_vias=True,
            source="NO_VIA_RIGHT",
        )
        router_m = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 16.0, 10.0),
            pads=[gnd_ok, agnd_trapped],
            keepouts=[no_via_box],
            config=pr.RouteConfig(grid_mm=0.25, pour_nets=("GND", "AGND")),
        )
        _, _, m_failed, m_failed_by_net = pr.plan_pour_fanouts(
            router_m, [], [], pour_nets=("GND", "AGND")
        )
        self.assertEqual(len(m_failed), 1)
        self.assertEqual(list(m_failed_by_net.keys()), ["AGND"])

    def test_foreign_pad_local_clearance_and_fiducial_exclusion(self) -> None:
        """2.4: Router honors per-pad local_clearance_mm and >= 1.57 mm fiducial envelope."""
        import pcb_router as pr

        # Foreign pad with 0.60 mm local clearance (global clearance is 0.20 mm)
        hi_cl_pad = pr.PadObstacle(
            x_mm=10.0,
            y_mm=10.0,
            width_mm=1.0,
            height_mm=1.0,
            net="HV",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
            ref="J1",
            pad_num="1",
            local_clearance_mm=0.60,
        )
        # Fiducial_1mm_Mask2mm geometry: 1.0 mm pad (r=0.50), 0.60 mm local clearance,
        # 0.50 mm mask margin (r=1.00), 1.25 mm courtyard radius
        fid_pad = pr.PadObstacle(
            x_mm=20.0,
            y_mm=10.0,
            width_mm=1.0,
            height_mm=1.0,
            net="",
            layers=("F.Cu",),
            shape="circle",
            is_smd=True,
            ref="FID1",
            pad_num="",
            local_clearance_mm=0.60,
            solder_mask_margin_mm=0.50,
            is_fiducial=True,
            courtyard_radius_mm=1.25,
        )
        cfg = pr.RouteConfig(
            grid_mm=0.25,
            track_width_mm=0.25,
            clearance_mm=0.20,
            via_diameter_mm=0.60,
            via_drill_mm=0.30,
        )
        router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 30.0, 20.0),
            pads=[hi_cl_pad, fid_pad],
            config=cfg,
        )

        # Foreign pad: r_pad (0.50) + local_cl (0.60) + r_via (0.30) + eps (0.01) = 1.41 mm
        # Would have passed under global clearance (0.50 + 0.20 + 0.30 + 0.01 = 1.01 mm),
        # but must be blocked at 1.25 mm and allowed at 1.45 mm.
        self.assertTrue(router.is_via_point_blocked(11.25, 10.0, net="GND"))
        self.assertFalse(router.is_via_point_blocked(11.45, 10.0, net="GND"))

        # Track clearance also honors local_clearance_mm:
        # r_pad (0.50) + half_w (0.125) + local_cl (0.60) + eps (0.01) = 1.235 mm
        self.assertTrue(router.is_track_point_blocked(11.10, 10.0, "F.Cu", net="GND"))
        self.assertFalse(router.is_track_point_blocked(11.30, 10.0, "F.Cu", net="GND"))

        # Stub clearance also honors local_clearance_mm
        self.assertFalse(
            router._stub_is_clear(
                (11.10, 8.0), (11.10, 12.0), "F.Cu", "GND", 0.25, cfg.clearance_mm
            )
        )
        self.assertTrue(
            router._stub_is_clear(
                (11.30, 8.0), (11.30, 12.0), "F.Cu", "GND", 0.25, cfg.clearance_mm
            )
        )

        # Fiducial optical exclusion envelope:
        # max(0.50 + 0.60, 0.50 + 0.50, 1.25) + 0.30 + 0.02 = 1.57 mm
        self.assertTrue(router.is_via_point_blocked(21.40, 10.0, net="GND"))
        self.assertTrue(router.is_via_point_blocked(21.56, 10.0, net="GND"))
        self.assertTrue(router.is_via_point_blocked(21.56, 10.0, net=""))
        self.assertFalse(router.is_via_point_blocked(21.58, 10.0, net="GND"))

        # Rasterized via mask in _build_net_masks also blocks inside 1.57 mm
        _, via_blocked, _ = router._build_net_masks("GND", 0.25, cfg.clearance_mm)
        gx_in, gy_in = router.mm_to_cell(21.50, 10.0)
        gx_out, gy_out = router.mm_to_cell(21.75, 10.0)
        self.assertEqual(via_blocked[gy_in * router.nx + gx_in], 1)
        self.assertEqual(via_blocked[gy_out * router.nx + gx_out], 0)

        # Stitching vias stay >= 1.57 mm away from fiducial center
        gnd_pad = pr.PadObstacle(
            x_mm=5.0,
            y_mm=5.0,
            width_mm=1.0,
            height_mm=1.0,
            net="GND",
            layers=("F.Cu",),
            shape="rect",
            is_smd=True,
            ref="C1",
            pad_num="2",
        )
        stitch_router = pr.GridRouter(
            board_bbox_mm=(0.0, 0.0, 30.0, 20.0),
            pads=[gnd_pad, fid_pad],
            config=cfg,
        )
        _, vias, _, _ = pr.plan_pour_fanouts(
            stitch_router,
            [],
            [],
            pour_nets=("GND",),
            pour_layers=("F.Cu", "B.Cu"),
            add_stitching_vias=True,
            stitch_pitch_mm=2.0,
        )
        self.assertGreater(len(vias), 0)
        for v in vias:
            d_fid = ((v.x_mm - fid_pad.x_mm) ** 2 + (v.y_mm - fid_pad.y_mm) ** 2) ** 0.5
            self.assertGreaterEqual(
                d_fid,
                1.57 - 1e-6,
                f"Stitching via at ({v.x_mm}, {v.y_mm}) violates 1.57 mm fiducial envelope (d={d_fid:.3f} mm)",
            )


class TestMechanicalAnchorCourtyardPolicy(unittest.TestCase):
    """Tier 1 tests for 2.6 Mechanical Anchor PM-002 & DRC courtyards_overlap policy."""

    _JACK_FP = "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles"

    def _lint(
        self, pcb_text: str, *, strict: bool = False, extra_catalog: Path | None = None
    ):
        import pcb_dfm_lint

        with tempfile.TemporaryDirectory(prefix="test_ma_lint_") as td:
            p = Path(td) / "board.kicad_pcb"
            p.write_text(pcb_text, encoding="utf-8")
            return pcb_dfm_lint.lint_pcb(
                p,
                fab_preset="jlcpcb-2layer-std",
                strict=strict,
                extra_catalog=extra_catalog,
            )

    def test_pm002_unconditional_copper_edge_check_even_when_courtyard_present(
        self,
    ) -> None:
        # R1 has a courtyard inside the board (>= 0.5 mm), but a copper pad at x=100.15
        # with width 0.40 -> copper edge margin = -0.05 mm (< 0.30 mm) MUST fail PM-002!
        bad_pad_fp = """
	(footprint "Resistor_SMD:R_0603_1608Metric"
		(layer "F.Cu")
		(at 101.0 115.0)
		(property "Reference" "R9" (at 0 -1.4) (layer "F.SilkS"))
		(fp_rect (start -0.4 -0.4) (end 0.4 0.4) (layer "F.CrtYd"))
		(pad "1" smd roundrect (at -0.85 0) (size 0.4 0.4) (layers "F.Cu" "F.Paste" "F.Mask") (net "SIG1"))
	)
"""
        report = self._lint(_make_clean_board_sexp(extra_top=bad_pad_fp))
        pm_errs = [f for f in report.errors if f.rule_id == "PM-002" and f.ref == "R9"]
        self.assertEqual(len(pm_errs), 1)
        self.assertIn("copper margin", pm_errs[0].message)
        self.assertFalse(report.passed)

    def test_pm002_verified_anchor_emits_non_promotable_advisory_surviving_strict(
        self,
    ) -> None:
        # Verified WQP-PJ398SM at x=104.9 on board x in [100, 140]:
        # F.CrtYd [-5.0, +5.0] -> left edge 99.9 (margin -0.10 < 0.50)
        # F.Fab   [-4.5, +4.5] -> left edge 100.4 (margin +0.40 >= 0.00)
        # Pads at x=104.9 (radius 0.8 -> copper margin 4.10 >= 0.30)
        jack_ok = f"""
	(footprint "{self._JACK_FP}"
		(layer "F.Cu")
		(at 104.9 115.0)
		(property "Reference" "J1" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -5.0 -6.0) (end 5.0 6.0) (layer "F.CrtYd"))
		(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
		(pad "T" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 1.0) (layers "*.Cu" "*.Mask") (net "SIG1"))
	)
"""
        report_normal = self._lint(
            _make_clean_board_sexp(extra_top=jack_ok), strict=False
        )
        self.assertTrue(report_normal.passed, report_normal.errors)
        self.assertEqual(report_normal.errors, [])
        self.assertEqual(len(report_normal.advisories), 1)
        self.assertEqual(report_normal.advisories[0].rule_id, "PM-002")
        self.assertEqual(report_normal.advisories[0].severity, "info")
        self.assertEqual(report_normal.advisories[0].ref, "J1")
        payload = report_normal.to_dict()
        self.assertEqual(payload["advisory_count"], 1)
        self.assertEqual(len(payload["advisories"]), 1)

        # --strict MUST NOT promote advisories to errors, while still promoting warnings
        report_strict = self._lint(
            _make_clean_board_sexp(extra_top=jack_ok), strict=True
        )
        self.assertTrue(report_strict.passed, report_strict.errors)
        self.assertEqual(report_strict.errors, [])
        self.assertEqual(len(report_strict.advisories), 1)

        # If a regular warning (SILK-REV) is also present, --strict promotes SILK-REV but NOT advisory
        report_strict_warn = self._lint(
            _make_clean_board_sexp(extra_top=jack_ok, include_rev_label=False),
            strict=True,
        )
        self.assertFalse(report_strict_warn.passed)
        self.assertEqual([e.rule_id for e in report_strict_warn.errors], ["SILK-REV"])
        self.assertEqual(len(report_strict_warn.advisories), 1)

    def test_pm002_rejects_overhanging_fab_missing_fab_and_non_anchor(self) -> None:
        # 1. Verified anchor whose Fab overhangs Edge.Cuts (x=104.3 -> Fab left 99.8 < 100.0)
        jack_overhang = f"""
	(footprint "{self._JACK_FP}"
		(layer "F.Cu")
		(at 104.3 115.0)
		(property "Reference" "J1" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -5.0 -6.0) (end 5.0 6.0) (layer "F.CrtYd"))
		(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
		(pad "T" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 1.0) (layers "*.Cu" "*.Mask") (net "SIG1"))
	)
"""
        r_over = self._lint(_make_clean_board_sexp(extra_top=jack_overhang))
        self.assertFalse(r_over.passed)
        self.assertTrue(
            any(e.rule_id == "PM-002" and e.ref == "J1" for e in r_over.errors)
        )
        self.assertEqual(r_over.advisories, [])

        # 2. Verified anchor with missing Fab geometry -> hard error
        jack_nofab = f"""
	(footprint "{self._JACK_FP}"
		(layer "F.Cu")
		(at 104.9 115.0)
		(property "Reference" "J1" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -5.0 -6.0) (end 5.0 6.0) (layer "F.CrtYd"))
		(pad "T" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 1.0) (layers "*.Cu" "*.Mask") (net "SIG1"))
	)
"""
        r_nofab = self._lint(_make_clean_board_sexp(extra_top=jack_nofab))
        self.assertFalse(r_nofab.passed)
        self.assertTrue(
            any(e.rule_id == "PM-002" and e.ref == "J1" for e in r_nofab.errors)
        )
        self.assertEqual(r_nofab.advisories, [])

        # 3. Non-anchor footprint with courtyard < 0.50 mm -> hard error even with valid Fab
        non_anchor = """
	(footprint "Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical"
		(layer "F.Cu")
		(at 104.9 115.0)
		(property "Reference" "J9" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -5.0 -6.0) (end 5.0 6.0) (layer "F.CrtYd"))
		(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
		(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 1.0) (layers "*.Cu" "*.Mask") (net "SIG1"))
	)
"""
        r_non = self._lint(_make_clean_board_sexp(extra_top=non_anchor))
        self.assertFalse(r_non.passed)
        self.assertTrue(
            any(e.rule_id == "PM-002" and e.ref == "J9" for e in r_non.errors)
        )

    def test_pcb_check_drc_courtyard_overlap_policy(self) -> None:
        import pcb_check

        jacks_ok = f"""
	(footprint "{self._JACK_FP}"
		(layer "F.Cu") (uuid "u-j2") (at 104.9 115.0)
		(property "Reference" "J2" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
	)
	(footprint "{self._JACK_FP}"
		(layer "F.Cu") (uuid "u-j3") (at 114.7 115.0)
		(property "Reference" "J3" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
	)
	(footprint "{self._JACK_FP}"
		(layer "F.Cu") (uuid "u-j4") (at 123.8 115.0)
		(property "Reference" "J4" (at 0 -6) (layer "F.SilkS"))
		(fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
	)
"""
        with tempfile.TemporaryDirectory(prefix="test_pcb_check_ma_") as td:
            pcb_path = Path(td) / "board.kicad_pcb"
            pcb_path.write_text(
                _make_clean_board_sexp(extra_top=jacks_ok), encoding="utf-8"
            )

            # J2/J3 pitch = 9.8 mm -> Fab gap = 0.80 mm >= 0.20 mm -> downgraded to advisory even under --strict
            raw_ok = {
                "violations": [
                    {
                        "type": "courtyards_overlap",
                        "severity": "error",
                        "description": "Courtyards overlap",
                        "items": [
                            {"uuid": "u-j2", "description": "Footprint J2"},
                            {"uuid": "u-j3", "description": "Footprint J3"},
                        ],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            res_ok = pcb_check._evaluate_drc_report(raw_ok, pcb_path, strict=True)
            self.assertTrue(res_ok["passed"])
            self.assertEqual(res_ok["errors"], [])
            self.assertEqual(len(res_ok["advisories"]), 1)
            self.assertEqual(res_ok["advisories"][0]["refs"], ["J2", "J3"])
            self.assertAlmostEqual(
                res_ok["advisories"][0]["fab_air_gap_mm"], 0.8, places=3
            )

            # J3/J4 pitch = 9.1 mm -> Fab gap = 0.10 mm < 0.20 mm -> stays hard error
            raw_tight = {
                "violations": [
                    {
                        "type": "courtyards_overlap",
                        "severity": "error",
                        "description": "Courtyards overlap",
                        "items": [
                            {"uuid": "u-j3", "description": "Footprint J3"},
                            {"uuid": "u-j4", "description": "Footprint J4"},
                        ],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            res_tight = pcb_check._evaluate_drc_report(
                raw_tight, pcb_path, strict=False
            )
            self.assertFalse(res_tight["passed"])
            self.assertEqual(len(res_tight["errors"]), 1)
            self.assertEqual(res_tight["advisories"], [])

            # Non-anchor overlap (J2 + R1) -> stays hard error
            raw_non_anchor = {
                "violations": [
                    {
                        "type": "courtyards_overlap",
                        "severity": "error",
                        "description": "Courtyards overlap",
                        "items": [
                            {"uuid": "u-j2", "description": "Footprint J2"},
                            {"description": "Footprint R1"},
                        ],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            res_non = pcb_check._evaluate_drc_report(
                raw_non_anchor, pcb_path, strict=False
            )
            self.assertFalse(res_non["passed"])
            self.assertEqual(len(res_non["errors"]), 1)
            self.assertEqual(res_non["advisories"], [])


class TestSilkscreenLabelPlacer(unittest.TestCase):
    """Tier 1 pure-Python tests for compute_silkscreen_label_positions (Ticket 03 / 4.1a)."""

    def test_deterministic_ordering_modes_and_value_prefixes(self) -> None:
        import kicad_pcb_builder as pb

        board_bbox = (100.0, 100.0, 140.0, 130.0)
        fps = [
            pb.SilkscreenFootprint(
                "R2", "47k", "B", 125.0, 120.0, (124.0, 119.3, 126.0, 120.7)
            ),
            pb.SilkscreenFootprint(
                "U1", "TL072", "B", 120.0, 110.0, (117.0, 107.5, 123.0, 112.5)
            ),
            pb.SilkscreenFootprint(
                "C1", "100nF", "B", 110.0, 110.0, (109.0, 109.3, 111.0, 110.7)
            ),
            pb.SilkscreenFootprint(
                "R1", "10k", "B", 110.0, 120.0, (109.0, 119.3, 111.0, 120.7)
            ),
            pb.SilkscreenFootprint(
                "RV1", "100k", "B", 132.0, 110.0, (131.0, 109.0, 133.0, 111.0)
            ),
            # Front-side component should be ignored when side="B"
            pb.SilkscreenFootprint(
                "J1", "IN", "F", 105.0, 105.0, (103.5, 103.5, 106.5, 106.5)
            ),
        ]

        # Deterministic ordering (y_mm, x_mm, ref) regardless of input list order
        res_a = pb.compute_silkscreen_label_positions(
            fps, board_bbox, side="B", mode="ref", value_prefixes=("R", "C")
        )
        res_b = pb.compute_silkscreen_label_positions(
            list(reversed(fps)),
            board_bbox,
            side="B",
            mode="ref",
            value_prefixes=("R", "C"),
        )
        self.assertEqual(list(res_a.placed.keys()), ["C1", "U1", "RV1", "R1", "R2"])
        self.assertEqual(res_a.placed, res_b.placed)
        self.assertNotIn("J1", res_a.placed)
        self.assertEqual(res_a.hidden, [])

        # value_prefixes=("R", "C") shows Value on R1/R2/C1 and Reference on U1/RV1
        self.assertEqual(res_a.placed["R1"].field_name, "Value")
        self.assertEqual(res_a.placed["R1"].text, "10k")
        self.assertEqual(res_a.placed["R2"].field_name, "Value")
        self.assertEqual(res_a.placed["R2"].text, "47k")
        self.assertEqual(res_a.placed["C1"].field_name, "Value")
        self.assertEqual(res_a.placed["C1"].text, "100nF")
        self.assertEqual(res_a.placed["U1"].field_name, "Reference")
        self.assertEqual(res_a.placed["U1"].text, "U1")
        self.assertEqual(res_a.placed["RV1"].field_name, "Reference")
        self.assertEqual(res_a.placed["RV1"].text, "RV1")

        # mode="value" shows Value on every target footprint
        res_val = pb.compute_silkscreen_label_positions(
            fps, board_bbox, side="B", mode="value"
        )
        self.assertTrue(
            all(lbl.field_name == "Value" for lbl in res_val.placed.values())
        )
        self.assertEqual(res_val.placed["U1"].text, "TL072")

        # mode="ref_and_value" places both Reference and Value without overlapping each other
        res_both_fields = pb.compute_silkscreen_label_positions(
            [fps[1]], board_bbox, side="B", mode="ref_and_value"
        )
        self.assertIn("U1:Reference", res_both_fields.placed)
        self.assertIn("U1:Value", res_both_fields.placed)
        ref_bb = res_both_fields.placed["U1:Reference"].bbox
        val_bb = res_both_fields.placed["U1:Value"].bbox
        self.assertFalse(pb._rects_overlap(ref_bb, val_bb, 0.20))

        # side="both" places both F and B footprints
        res_both_sides = pb.compute_silkscreen_label_positions(
            fps, board_bbox, side="both"
        )
        self.assertIn("J1", res_both_sides.placed)
        self.assertEqual(res_both_sides.placed["J1"].side, "F")
        self.assertIn("U1", res_both_sides.placed)
        self.assertEqual(res_both_sides.placed["U1"].side, "B")

        # Stroke-font estimator & floor validation
        w0, h0 = pb.estimate_silkscreen_text_size_mm("100nF", 0.8, 0.15, 0.0)
        self.assertAlmostEqual(w0, 0.85 * 0.8 * 5 + 0.15, places=6)
        self.assertAlmostEqual(h0, 0.8 + 0.15, places=6)
        w90, h90 = pb.estimate_silkscreen_text_size_mm("100nF", 0.8, 0.15, 90.0)
        self.assertAlmostEqual(w90, h0, places=6)
        self.assertAlmostEqual(h90, w0, places=6)

        with self.assertRaises(ValueError):
            pb.compute_silkscreen_label_positions(fps, board_bbox, height_mm=0.6)
        with self.assertRaises(ValueError):
            pb.compute_silkscreen_label_positions(fps, board_bbox, thickness_mm=0.10)
        with self.assertRaises(ValueError):
            pb.compute_silkscreen_label_positions(fps, board_bbox, mode="invalid")
        with self.assertRaises(ValueError):
            pb.compute_silkscreen_label_positions(fps, board_bbox, side="X")
        with self.assertRaises(ValueError):
            pb.compute_silkscreen_label_positions(
                fps, board_bbox, on_overflow="explode"
            )

    def test_hard_obstacles_pad_edge_and_text_margins(self) -> None:
        import kicad_pcb_builder as pb

        board_bbox = (100.0, 100.0, 120.0, 120.0)
        # Place R1 near top edge so N slot violates edge_margin_mm=0.40
        r1 = pb.SilkscreenFootprint(
            "R1", "10k", "B", 110.0, 101.6, (109.0, 100.9, 111.0, 102.3)
        )
        # Block S with a pad/fiducial mask obstacle, and E with existing PCB_TEXT
        pad_obs = [(108.0, 102.4, 112.0, 104.5)]
        text_obs = [(111.1, 100.8, 115.0, 102.4)]

        res = pb.compute_silkscreen_label_positions(
            [r1],
            board_bbox,
            pad_obstacles=pad_obs,
            existing_text_obstacles=text_obs,
            side="B",
            pad_margin_mm=0.25,
            edge_margin_mm=0.40,
            text_margin_mm=0.20,
        )
        self.assertIn("R1", res.placed)
        lbl = res.placed["R1"]
        lx0, ly0, lx1, ly1 = lbl.bbox
        # Must stay inside Edge.Cuts inset by 0.40 mm
        self.assertGreaterEqual(lx0, 100.40 - 1e-4)
        self.assertLessEqual(lx1, 119.60 + 1e-4)
        self.assertGreaterEqual(ly0, 100.40 - 1e-4)
        self.assertLessEqual(ly1, 119.60 + 1e-4)
        # Must clear pad obstacle by >= 0.25 mm and text obstacle by >= 0.20 mm
        self.assertFalse(pb._rects_overlap(lbl.bbox, pad_obs[0], 0.25 - 1e-4))
        self.assertFalse(pb._rects_overlap(lbl.bbox, text_obs[0], 0.20 - 1e-4))

        # Two closely spaced footprints must not overlap each other's placed silkscreen labels
        r_a = pb.SilkscreenFootprint(
            "R1", "10k", "B", 110.0, 110.0, (109.0, 109.3, 111.0, 110.7)
        )
        r_b = pb.SilkscreenFootprint(
            "R2", "10k", "B", 110.0, 112.0, (109.0, 111.3, 111.0, 112.7)
        )
        res_pair = pb.compute_silkscreen_label_positions(
            [r_a, r_b], board_bbox, side="B", text_margin_mm=0.20
        )
        self.assertIn("R1", res_pair.placed)
        self.assertIn("R2", res_pair.placed)
        self.assertFalse(
            pb._rects_overlap(
                res_pair.placed["R1"].bbox, res_pair.placed["R2"].bbox, 0.20 - 1e-4
            )
        )

    def test_soft_fab_body_preference_and_dense_layout_fallback(self) -> None:
        import kicad_pcb_builder as pb

        board_bbox = (100.0, 100.0, 130.0, 130.0)
        r1 = pb.SilkscreenFootprint(
            "R1",
            "10k",
            "B",
            115.0,
            115.0,
            (114.0, 114.3, 116.0, 115.7),
            fab_bbox=(114.2, 114.6, 115.8, 115.4),
        )
        # Neighbor Fab body sitting directly north of R1 (no pad there, only Fab body)
        neighbor_north_fab = [("U1", (112.0, 111.0, 118.0, 114.2))]

        # With prefer_clear_of_bodies=True, avoids N and picks S (clear of body)
        res_pref = pb.compute_silkscreen_label_positions(
            [r1],
            board_bbox,
            side="B",
            prefer_clear_of_bodies=True,
            fab_obstacles=neighbor_north_fab,
        )
        self.assertIn("R1", res_pref.placed)
        self.assertFalse(res_pref.placed["R1"].overlapped_body)
        self.assertGreater(res_pref.placed["R1"].y_mm, 115.7)

        # With prefer_clear_of_bodies=False, takes N (first cardinal slot) despite Fab overlap
        res_nopref = pb.compute_silkscreen_label_positions(
            [r1],
            board_bbox,
            side="B",
            prefer_clear_of_bodies=False,
            fab_obstacles=neighbor_north_fab,
        )
        self.assertIn("R1", res_nopref.placed)
        self.assertTrue(res_nopref.placed["R1"].overlapped_body)
        self.assertLess(res_nopref.placed["R1"].y_mm, 114.3)

        # Dense layout: Fab body covers the entire board, yet pad/edge/text are clean -> MUST still place!
        giant_fab = [("U1", (100.0, 100.0, 130.0, 130.0))]
        res_dense = pb.compute_silkscreen_label_positions(
            [r1],
            board_bbox,
            side="B",
            prefer_clear_of_bodies=True,
            fab_obstacles=giant_fab,
        )
        self.assertIn("R1", res_dense.placed)
        self.assertEqual(res_dense.hidden, [])
        self.assertTrue(res_dense.placed["R1"].overlapped_body)

    def test_overflow_hide_default_and_keep_best_opt_in(self) -> None:
        import kicad_pcb_builder as pb

        # Tiny board completely blanketed by pad obstacle -> no hard-clean slot exists
        board_bbox = (100.0, 100.0, 110.0, 110.0)
        r1 = pb.SilkscreenFootprint(
            "R1", "10k", "B", 105.0, 105.0, (104.0, 104.3, 106.0, 105.7)
        )
        blanket_pad = [(100.0, 100.0, 110.0, 110.0)]

        res_hide = pb.compute_silkscreen_label_positions(
            [r1],
            board_bbox,
            pad_obstacles=blanket_pad,
            side="B",
            max_radius_mm=2.0,
            on_overflow="hide",
        )
        self.assertEqual(res_hide.placed, {})
        self.assertEqual(res_hide.hidden, ["R1"])
        self.assertEqual(len(res_hide.warnings), 1)
        self.assertIn("R1", res_hide.warnings[0])

        res_keep = pb.compute_silkscreen_label_positions(
            [r1],
            board_bbox,
            pad_obstacles=blanket_pad,
            side="B",
            max_radius_mm=2.0,
            on_overflow="keep_best",
        )
        self.assertIn("R1", res_keep.placed)
        self.assertTrue(res_keep.placed["R1"].overflow_fallback)
        self.assertEqual(res_keep.hidden, [])
        self.assertEqual(len(res_keep.warnings), 1)


class TestPcbCheckNamespacing(unittest.TestCase):
    def test_default_out_dir_namespaced_and_prunes_stale_files(self) -> None:
        import pcb_check

        with tempfile.TemporaryDirectory(prefix="test_pcb_check_ns_") as td:
            root = Path(td)
            p1 = root / "proj_a" / "board.kicad_pcb"
            p2 = root / "proj_b" / "board.kicad_pcb"
            p1.parent.mkdir()
            p2.parent.mkdir()
            p1.write_text("(kicad_pcb)\n", encoding="utf-8")
            p2.write_text("(kicad_pcb)\n", encoding="utf-8")

            out1 = pcb_check.default_out_dir(p1)
            out2 = pcb_check.default_out_dir(p2)
            self.assertEqual(out1.parent, Path("/tmp/kicad-pcb-check"))
            self.assertRegex(out1.name, r"^board-[0-9a-f]{8}$")
            self.assertNotEqual(out1, out2)

            prune_dir = root / "renders"
            prune_dir.mkdir()
            stale_png = prune_dir / "top.png"
            stale_manifest = prune_dir / "manifest.json"
            keep_file = prune_dir / "notes.txt"
            stale_png.write_bytes(b"png")
            stale_manifest.write_text("{}", encoding="utf-8")
            keep_file.write_text("keep", encoding="utf-8")

            pcb_check._prune_stale_renders(prune_dir)
            self.assertFalse(stale_png.exists())
            self.assertFalse(stale_manifest.exists())
            self.assertTrue(keep_file.exists())


class TestPcbCheckPlacementOnly(unittest.TestCase):
    """Tier 1 tests for pcb_check.py --placement-only (Design Checkpoint 3c)."""

    def test_evaluate_drc_report_ignores_unconnected_but_fails_drc_and_parity(
        self,
    ) -> None:
        import pcb_check

        with tempfile.TemporaryDirectory(prefix="test_pcb_check_po_") as td:
            board = Path(td) / "unrouted.kicad_pcb"
            board.write_text("(kicad_pcb (version 20250114))\n", encoding="utf-8")

            raw_unrouted = {
                "violations": [],
                "unconnected_items": [
                    {
                        "type": "unconnected_items",
                        "description": "Missing connection between U1.1 and R1.1",
                    },
                    {
                        "type": "unconnected_items",
                        "description": "Missing connection between U1.2 and C1.1",
                    },
                ],
                "schematic_parity": [],
            }
            full_res = pcb_check._evaluate_drc_report(
                raw_unrouted, board, strict=False, placement_only=False
            )
            self.assertFalse(full_res["passed"])
            self.assertEqual(full_res["unconnected_count"], 2)

            po_res = pcb_check._evaluate_drc_report(
                raw_unrouted, board, strict=False, placement_only=True
            )
            self.assertTrue(po_res["passed"])
            self.assertTrue(po_res["placement_only"])
            self.assertEqual(po_res["unconnected_count"], 2)
            self.assertEqual(len(po_res["unconnected_items"]), 2)

            # Non-advisory DRC error still fails in placement-only mode
            raw_drc_err = {
                "violations": [
                    {
                        "type": "clearance",
                        "severity": "error",
                        "description": "THT pad clearance violation",
                        "items": [],
                    }
                ],
                "unconnected_items": raw_unrouted["unconnected_items"],
                "schematic_parity": [],
            }
            po_drc_err = pcb_check._evaluate_drc_report(
                raw_drc_err, board, strict=False, placement_only=True
            )
            self.assertFalse(po_drc_err["passed"])
            self.assertEqual(len(po_drc_err["errors"]), 1)

            # Schematic parity error still fails in placement-only mode
            raw_parity_err = {
                "violations": [],
                "unconnected_items": raw_unrouted["unconnected_items"],
                "schematic_parity": [
                    {
                        "type": "missing_footprint",
                        "severity": "error",
                        "description": "Missing footprint R2",
                    }
                ],
            }
            po_parity_err = pcb_check._evaluate_drc_report(
                raw_parity_err, board, strict=False, placement_only=True
            )
            self.assertFalse(po_parity_err["passed"])
            self.assertEqual(len(po_parity_err["schematic_parity"]), 1)

    def test_run_pcb_check_placement_only_omits_refill_save_and_formats_output(
        self,
    ) -> None:
        from unittest import mock

        import pcb_check
        import pcb_dfm_lint

        with tempfile.TemporaryDirectory(prefix="test_pcb_check_po_run_") as td:
            root = Path(td)
            board = root / "unrouted.kicad_pcb"
            board.write_text("(kicad_pcb (version 20250114))\n", encoding="utf-8")
            out_dir = root / "renders"

            captured_cmds: list[list[str]] = []

            def fake_kicad_cli(args, check=False):
                cmd = list(args)
                captured_cmds.append(cmd)
                if cmd[:2] == ["pcb", "drc"]:
                    out_idx = cmd.index("-o") + 1
                    Path(cmd[out_idx]).write_text(
                        json.dumps(
                            {
                                "violations": [],
                                "unconnected_items": [
                                    {"type": "unconnected_items", "description": "u1"}
                                ],
                                "schematic_parity": [],
                            }
                        ),
                        encoding="utf-8",
                    )
                elif cmd[:2] == ["pcb", "render"]:
                    out_idx = cmd.index("-o") + 1
                    Path(cmd[out_idx]).write_bytes(b"\x89PNG\r\n\x1a\n")
                return mock.Mock(returncode=0, stdout="", stderr="")

            clean_dfm = pcb_dfm_lint.DfmReport(
                board=str(board), fab_preset="jlcpcb-2layer-std", strict=False
            )
            with (
                mock.patch.object(
                    pcb_check.toolchain, "run_kicad_cli", side_effect=fake_kicad_cli
                ),
                mock.patch.object(
                    pcb_check.pcb_dfm_lint, "lint_pcb", return_value=clean_dfm
                ),
            ):
                summary = pcb_check.run_pcb_check(
                    board,
                    out_dir=out_dir,
                    placement_only=True,
                )

            self.assertTrue(summary["passed"])
            self.assertTrue(summary["placement_only"])
            self.assertEqual(summary["unconnected_count"], 1)
            self.assertEqual(summary["drc"]["unconnected_count"], 1)
            self.assertTrue(Path(summary["renders"]["top"]).is_file())
            self.assertTrue(Path(summary["renders"]["bottom"]).is_file())

            drc_cmds = [c for c in captured_cmds if c[:2] == ["pcb", "drc"]]
            self.assertEqual(len(drc_cmds), 1)
            self.assertIn("--schematic-parity", drc_cmds[0])
            self.assertIn("--severity-all", drc_cmds[0])
            self.assertNotIn("--refill-zones", drc_cmds[0])
            self.assertNotIn("--save-board", drc_cmds[0])

            formatted = pcb_check._format_text(summary)
            self.assertIn("[PASS] [placement-only]", formatted)
            self.assertIn("1 unconnected (ignored in placement-only)", formatted)

            # DFM error still fails placement-only gate
            bad_dfm = pcb_dfm_lint.DfmReport(
                board=str(board),
                fab_preset="jlcpcb-2layer-std",
                strict=False,
                errors=[
                    pcb_dfm_lint.DfmFinding(
                        rule_id="PM-002",
                        severity="error",
                        message="Copper pad too close to edge",
                    )
                ],
            )
            with (
                mock.patch.object(
                    pcb_check.toolchain, "run_kicad_cli", side_effect=fake_kicad_cli
                ),
                mock.patch.object(
                    pcb_check.pcb_dfm_lint, "lint_pcb", return_value=bad_dfm
                ),
            ):
                failed_summary = pcb_check.run_pcb_check(
                    board,
                    out_dir=out_dir,
                    placement_only=True,
                )
            self.assertFalse(failed_summary["passed"])

    def test_silkscreen_graphic_obstacles_hard_avoidance_and_overflow(self) -> None:
        import kicad_pcb_builder as pb

        board_bbox = (0.0, 0.0, 40.0, 30.0)
        fp = pb.SilkscreenFootprint(
            ref="R1",
            value="10k",
            side="F",
            x_mm=20.0,
            y_mm=15.0,
            bbox=(19.0, 14.5, 21.0, 15.5),
            fab_bbox=(19.2, 14.6, 20.8, 15.4),
        )

        # 1. Block N (sibling R2), S (own R1 silkscreen stroke), and E (board-level None drawing)
        obstacles = [
            ("R2", (19.0, 12.0, 21.0, 14.4)),  # blocks N
            ("R1", (19.0, 15.6, 21.0, 18.0)),  # blocks S (own silkscreen!)
            (None, (21.1, 13.5, 25.0, 16.5)),  # blocks E (board-level drawing!)
        ]
        res = pb.compute_silkscreen_label_positions(
            [fp],
            board_bbox,
            side="F",
            silk_graphic_obstacles=obstacles,
            silk_margin_mm=0.15,
            max_radius_mm=1.0,
        )
        self.assertIn("R1", res.placed)
        placed_bb = res.placed["R1"].bbox
        for _owner, ob in obstacles:
            self.assertFalse(
                pb._rects_overlap(placed_bb, ob, 0.15 - 1e-4),
                f"Placed label {placed_bb} overlapped silk obstacle {ob} within 0.15 mm margin",
            )

        # 2. Completely boxed in by silkscreen graphic obstacle -> hide by default, keep_best when opted in
        huge_box = [(None, (14.0, 10.0, 26.0, 20.0))]
        res_hide = pb.compute_silkscreen_label_positions(
            [fp],
            board_bbox,
            side="F",
            silk_graphic_obstacles=huge_box,
            silk_margin_mm=0.15,
            max_radius_mm=1.5,
            on_overflow="hide",
        )
        self.assertEqual(res_hide.placed, {})
        self.assertEqual(res_hide.hidden, ["R1"])

        res_keep = pb.compute_silkscreen_label_positions(
            [fp],
            board_bbox,
            side="F",
            silk_graphic_obstacles=huge_box,
            silk_margin_mm=0.15,
            max_radius_mm=1.5,
            on_overflow="keep_best",
        )
        self.assertIn("R1", res_keep.placed)
        self.assertTrue(res_keep.placed["R1"].overflow_fallback)

    def test_pcb_check_drc_warning_split_formatting_and_strict_gate(self) -> None:
        import pcb_check

        with tempfile.TemporaryDirectory(prefix="test_pcb_check_warn_split_") as td:
            board = Path(td) / "board.kicad_pcb"
            board.write_text("(kicad_pcb (version 20250114))\n", encoding="utf-8")

            # 1. Library-only warnings pass --strict
            raw_lib_only = {
                "violations": [
                    {
                        "type": "lib_footprint_issues",
                        "severity": "warning",
                        "description": "Footprint library not found in sandbox",
                        "items": [],
                    },
                    {
                        "type": "lib_footprint_mismatch",
                        "severity": "warning",
                        "description": "Footprint differs from library copy",
                        "items": [],
                    },
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            res_lib = pcb_check._evaluate_drc_report(
                raw_lib_only, board, strict=True, placement_only=True
            )
            self.assertTrue(res_lib["passed"])
            self.assertEqual(res_lib["board_warning_count"], 0)
            self.assertEqual(res_lib["library_warning_count"], 2)
            self.assertEqual(len(res_lib["warnings"]), 2)

            # 2. Real board warnings (silk_overlap, silk_over_copper) fail --strict but pass non-strict
            raw_mixed = {
                "violations": [
                    {
                        "type": "lib_footprint_issues",
                        "severity": "warning",
                        "description": "Sandbox lib warning",
                        "items": [],
                    },
                    {
                        "type": "silk_overlap",
                        "severity": "warning",
                        "description": "Silkscreen overlap on R1",
                        "items": [],
                    },
                    {
                        "type": "silk_over_copper",
                        "severity": "warning",
                        "description": "Silkscreen clipped by solder mask on C1",
                        "items": [],
                    },
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            res_nonstrict = pcb_check._evaluate_drc_report(
                raw_mixed, board, strict=False, placement_only=True
            )
            self.assertTrue(res_nonstrict["passed"])
            self.assertEqual(res_nonstrict["board_warning_count"], 2)
            self.assertEqual(res_nonstrict["library_warning_count"], 1)
            self.assertEqual(len(res_nonstrict["warnings"]), 3)

            res_strict = pcb_check._evaluate_drc_report(
                raw_mixed, board, strict=True, placement_only=True
            )
            self.assertFalse(res_strict["passed"])

            # 3. _format_text prints counts, lists up to 10 board warnings, and truncates > 10
            many_board_warnings = [
                {
                    "type": "silk_overlap",
                    "severity": "warning",
                    "description": f"Overlap #{i}",
                    "items": [],
                }
                for i in range(12)
            ]
            raw_many = {
                "violations": many_board_warnings
                + [
                    {
                        "type": "lib_footprint_issues",
                        "severity": "warning",
                        "description": "Lib noise",
                        "items": [],
                    }
                ],
                "unconnected_items": [],
                "schematic_parity": [],
            }
            drc_many = pcb_check._evaluate_drc_report(
                raw_many, board, strict=True, placement_only=True
            )
            formatted = pcb_check._format_text(
                {
                    "board": str(board),
                    "passed": False,
                    "placement_only": True,
                    "drc": drc_many,
                }
            )
            self.assertIn(
                "DRC: 0 error(s), 12 board warning(s) (1 library/sandbox)", formatted
            )
            self.assertIn("[silk_overlap] Overlap #0", formatted)
            self.assertIn("[silk_overlap] Overlap #9", formatted)
            self.assertNotIn("[silk_overlap] Overlap #10", formatted)
            self.assertIn("2 more board warning(s)", formatted)


class TestTicket04PcbPorts(unittest.TestCase):
    """Ticket 04: GetLocalSolderMaskMargin() None fallback and stitch_gnd_voids() contract."""

    def test_pad_solder_mask_expansion_handles_none_local_margin(self) -> None:
        from types import SimpleNamespace

        import kicad_pcb_builder as kpb

        fake_pn = SimpleNamespace(ToMM=lambda v: float(v) / 1e6)

        # Case 1: GetLocalSolderMaskMargin() returns None, GetSolderMaskExpansion(layer) returns 50_000 nm
        pad_with_exp = SimpleNamespace(
            GetLocalSolderMaskMargin=lambda: None,
            GetSolderMaskExpansion=lambda _layer: 50_000,
        )
        board_ds = SimpleNamespace(
            GetDesignSettings=lambda: SimpleNamespace(m_SolderMaskExpansion=100_000)
        )
        self.assertAlmostEqual(
            kpb._pad_solder_mask_expansion_mm(fake_pn, board_ds, pad_with_exp, 1),
            0.05,
        )

        # Case 2: Both GetSolderMaskExpansion and GetLocalSolderMaskMargin return None -> board default
        pad_inherit = SimpleNamespace(
            GetLocalSolderMaskMargin=lambda: None,
            GetSolderMaskExpansion=lambda _layer: None,
        )
        self.assertAlmostEqual(
            kpb._pad_solder_mask_expansion_mm(fake_pn, board_ds, pad_inherit, 1),
            0.10,
        )

        # Case 3: No board design setting -> 0.0 (never raises TypeError)
        pad_only_none = SimpleNamespace(GetLocalSolderMaskMargin=lambda: None)
        empty_board = SimpleNamespace()
        self.assertAlmostEqual(
            kpb._pad_solder_mask_expansion_mm(fake_pn, empty_board, pad_only_none, 1),
            0.0,
        )

    def test_stitch_gnd_voids_returns_zero_when_no_gnd_net_or_zones(self) -> None:
        from types import SimpleNamespace
        from unittest import mock

        import pcb_router

        fake_pn = SimpleNamespace(F_Cu=0, B_Cu=31)
        board_no_net = SimpleNamespace(FindNet=lambda _name: None, Zones=list)
        with mock.patch.object(pcb_router, "_require_pcbnew", return_value=fake_pn):
            self.assertEqual(pcb_router.stitch_gnd_voids(board_no_net, "GND"), 0)

        gnd_net = SimpleNamespace(GetNetCode=lambda: 1)
        board_no_zones = SimpleNamespace(FindNet=lambda _name: gnd_net, Zones=list)
        with mock.patch.object(pcb_router, "_require_pcbnew", return_value=fake_pn):
            self.assertEqual(pcb_router.stitch_gnd_voids(board_no_zones, "GND"), 0)

    def test_geom_shared_leaf_helpers_and_reexports(self) -> None:
        from types import SimpleNamespace

        import _geom
        import kicad_pcb_builder as pb
        import pcb_dfm_lint as dfm
        import pcb_router

        # Re-exports stay identical across modules
        self.assertIs(pb.point_in_polygon, _geom.point_in_polygon)
        self.assertIs(pb.normalize_board_sides, _geom.normalize_board_sides)
        self.assertIs(pb.qr_keepout_rect, _geom.qr_keepout_rect)
        self.assertIs(pcb_router.normalize_board_sides, _geom.normalize_board_sides)
        self.assertIs(pcb_router.qr_keepout_rect, _geom.qr_keepout_rect)
        self.assertEqual(pb.QR_SIZE_MM, _geom.QR_SIZE_MM)
        self.assertEqual(pcb_router.QR_KEEPOUT_MARGIN_MM, _geom.QR_KEEPOUT_MARGIN_MM)

        # Segments touching at endpoint: True with include_touching=True, False with include_touching=False
        self.assertTrue(
            _geom.segments_intersect((0.0, 0.0), (2.0, 0.0), (2.0, 0.0), (2.0, 2.0))
        )
        self.assertFalse(
            _geom.segments_intersect(
                (0.0, 0.0),
                (2.0, 0.0),
                (2.0, 0.0),
                (2.0, 2.0),
                include_touching=False,
            )
        )
        # pcb_dfm_lint preserves strict-crossing semantics for keepout boundary touch
        self.assertFalse(
            dfm._segments_intersect((0.0, 0.0), (2.0, 0.0), (2.0, 0.0), (2.0, 2.0))
        )
        self.assertTrue(
            dfm._segments_intersect((0.0, 0.0), (2.0, 2.0), (0.0, 2.0), (2.0, 0.0))
        )

        # mm_pt works with an explicit pcbnew-like namespace
        fake_pn = SimpleNamespace(
            FromMM=lambda v: round(v * 1_000_000),
            VECTOR2I=lambda x, y: (x, y),
        )
        self.assertEqual(_geom.mm_pt(1.5, 2.25, fake_pn), (1_500_000, 2_250_000))

    def test_silkscreen_config_dataclass_and_overrides(self) -> None:
        import kicad_pcb_builder as pb

        board_bbox = (0.0, 0.0, 40.0, 40.0)
        fps = [
            pb.SilkscreenFootprint(
                "R1", "10k", "F", 20.0, 20.0, (19.0, 19.3, 21.0, 20.7)
            )
        ]

        cfg = pb.SilkscreenConfig(side="F", value_prefixes=["R", "C"])
        self.assertEqual(cfg.value_prefixes, ("R", "C"))

        res_cfg = pb.compute_silkscreen_label_positions(fps, board_bbox, config=cfg)
        res_kw = pb.compute_silkscreen_label_positions(
            fps, board_bbox, side="F", value_prefixes=("R", "C")
        )
        self.assertEqual(res_cfg.placed["R1"], res_kw.placed["R1"])
        self.assertEqual(res_cfg.placed["R1"].text, "10k")

        # Keyword override on top of config
        res_override = pb.compute_silkscreen_label_positions(
            fps, board_bbox, config=cfg, mode="ref_and_value"
        )
        self.assertIn("R1:Reference", res_override.placed)
        self.assertIn("R1:Value", res_override.placed)

        # Unknown keyword rejected with TypeError
        with self.assertRaises(TypeError):
            pb.compute_silkscreen_label_positions(
                fps, board_bbox, config=cfg, not_a_real_option=True
            )

        # Invalid config values rejected at construction time
        with self.assertRaises(ValueError):
            pb.SilkscreenConfig(height_mm=0.5)
        with self.assertRaises(ValueError):
            pb.SilkscreenConfig(side="Z")


if __name__ == "__main__":
    unittest.main()
