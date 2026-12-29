"""Tier 2 live toolchain & benchmark tests for kicad-pcb-layout."""

from __future__ import annotations

import json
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

from kicad_hw import toolchain

_HAS_KICAD = (
    toolchain.find_kicad_cli() is not None and toolchain.find_kicad_python() is not None
)

# Minimal valid KiCad 10 schematic with U1 (SOIC-8), C1 (0603 bypass cap), R1 (0603)
_SYNTHETIC_SCH = """(kicad_sch
	(version 20250114)
	(generator "eeschema")
	(generator_version "10.0")
	(uuid "11111111-1111-4111-8111-111111111111")
	(paper "A4")
	(lib_symbols
		(symbol "Device:R"
			(pin_numbers (hide yes))
			(pin_names (offset 0))
			(exclude_from_sim no)
			(in_bom yes)
			(on_board yes)
			(property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
			(property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at -1.778 0 90) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "R_0_1"
				(rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254) (type default)) (fill (type none)))
			)
			(symbol "R_1_1"
				(pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
			)
		)
		(symbol "Device:C"
			(pin_numbers (hide yes))
			(pin_names (offset 0.254))
			(exclude_from_sim no)
			(in_bom yes)
			(on_board yes)
			(property "Reference" "C" (at 0.635 2.54 0) (effects (font (size 1.27 1.27))))
			(property "Value" "C" (at 0.635 -2.54 0) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0.9652 -3.81 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "C_1_1"
				(pin passive line (at 0 3.81 270) (length 2.794) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 0 -3.81 90) (length 2.794) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
			)
		)
		(symbol "Synth:IC8"
			(exclude_from_sim no)
			(in_bom yes)
			(on_board yes)
			(property "Reference" "U" (at 0 6.35 0) (effects (font (size 1.27 1.27))))
			(property "Value" "IC8" (at 0 -6.35 0) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "IC8_1_1"
				(pin passive line (at -5.08 2.54 0) (length 2.54) (name "SIG" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin power_in line (at 0 5.08 270) (length 2.54) (name "VCC" (effects (font (size 1.27 1.27)))) (number "8" (effects (font (size 1.27 1.27)))))
				(pin power_in line (at 0 -5.08 90) (length 2.54) (name "GND" (effects (font (size 1.27 1.27)))) (number "4" (effects (font (size 1.27 1.27)))))
			)
		)
	)
	(symbol (lib_id "Synth:IC8") (at 101.6 101.6 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "22222222-2222-4222-8222-222222222222")
		(property "Reference" "U1" (at 101.6 93.98 0) (effects (font (size 1.27 1.27))))
		(property "Value" "TL072" (at 101.6 109.22 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "MPN" "TL072CDR" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Manufacturer" "TI" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "LCSC" "C6962" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "JLCPCB_Class" "basic" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "synth" (path "/11111111-1111-4111-8111-111111111111" (reference "U1") (unit 1))))
	)
	(symbol (lib_id "Device:C") (at 114.3 101.6 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "33333333-3333-4333-8333-333333333333")
		(property "Reference" "C1" (at 116.84 100.33 0) (effects (font (size 1.27 1.27))))
		(property "Value" "100nF" (at 116.84 102.87 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "Capacitor_SMD:C_0603_1608Metric" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "MPN" "CL10B104KB8NNNC" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Manufacturer" "Samsung" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "LCSC" "C1591" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "JLCPCB_Class" "basic" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "synth" (path "/11111111-1111-4111-8111-111111111111" (reference "C1") (unit 1))))
	)
	(symbol (lib_id "Device:R") (at 88.9 101.6 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "44444444-4444-4444-8444-444444444444")
		(property "Reference" "R1" (at 91.44 100.33 0) (effects (font (size 1.27 1.27))))
		(property "Value" "10k" (at 91.44 102.87 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "MPN" "RC0603FR-0710KL" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Manufacturer" "YAGEO" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "LCSC" "C25804" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "JLCPCB_Class" "basic" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "synth" (path "/11111111-1111-4111-8111-111111111111" (reference "R1") (unit 1))))
	)
	(wire (pts (xy 101.6 96.52) (xy 114.3 96.52)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555551"))
	(wire (pts (xy 114.3 96.52) (xy 114.3 97.79)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555552"))
	(wire (pts (xy 101.6 106.68) (xy 114.3 106.68)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555553"))
	(wire (pts (xy 114.3 106.68) (xy 114.3 105.41)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555554"))
	(wire (pts (xy 88.9 105.41) (xy 88.9 106.68)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555555"))
	(wire (pts (xy 88.9 106.68) (xy 101.6 106.68)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555556"))
	(wire (pts (xy 88.9 97.79) (xy 88.9 99.06)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555557"))
	(wire (pts (xy 88.9 99.06) (xy 96.52 99.06)) (stroke (width 0) (type default)) (uuid "55555555-5555-4555-8555-555555555558"))
	(label "+5V" (at 107.95 96.52 0) (effects (font (size 1.27 1.27))))
	(label "GND" (at 107.95 106.68 0) (effects (font (size 1.27 1.27))))
	(label "SIG_IN" (at 92.71 99.06 0) (effects (font (size 1.27 1.27))))
)
"""

_BUILD_SCRIPT = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "synth.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)

u1 = builder.place_from_schematic("U1", 120.0, 115.0, rot_deg=0.0, side="F")
c1 = builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, 0.0), rot_deg=90.0, side="F")
r1 = builder.place_from_schematic("R1", 110.0, 113.0, rot_deg=180.0, side="F")

# Place an intentional Orphan Footprint (mounting hole)
h1 = builder.place_board_only(
    "H1", "MountingHole:MountingHole_3.2mm_M3", 134.0, 124.0, side="F"
)

# Fanout U1 pad 4 (GND) with obstacle-free dog-bone stub + via
obstacles = pb.get_keepout_obstacles(builder.board, edge_margin_mm=0.30)
pad4 = u1.FindPadByNumber("4")
fanout = pb.fanout_pad(builder.board, pad4, builder.rules, obstacles, add_to_board=True)

# Connect /+5V between U1.8 and C1.1
p_u1_vcc = u1.FindPadByNumber("8").GetPosition()
p_c1_1 = c1.FindPadByNumber("1").GetPosition()
builder.add_track(
    (pcbnew.ToMM(p_u1_vcc.x), pcbnew.ToMM(p_u1_vcc.y)),
    (pcbnew.ToMM(p_c1_1.x), pcbnew.ToMM(p_c1_1.y)),
    "/+5V",
    layer="F.Cu",
)

# Connect /SIG_IN between U1.1 and R1.1
p_u1_sig = u1.FindPadByNumber("1").GetPosition()
p_r1_1 = r1.FindPadByNumber("1").GetPosition()
builder.add_track(
    (pcbnew.ToMM(p_u1_sig.x), pcbnew.ToMM(p_u1_sig.y)),
    (pcbnew.ToMM(p_r1_1.x), pcbnew.ToMM(p_r1_1.y)),
    "/SIG_IN",
    layer="F.Cu",
)

# Connect /GND pads via F.Cu copper pour + B.Cu copper pour
builder.add_copper_zone("/GND", "F.Cu")
builder.add_copper_zone("/GND", "B.Cu")

# Place 3 asymmetric fiducials and silkscreen revision label
fids = builder.place_fiducials(side="auto", count=3)
assert len(fids) == 3, f"Expected 3 fiducials, got {len(fids)}"
builder.place_board_label("SynthBoard", "Rev 1.0", "2026-12-21", layer="B.SilkS")

builder.refill_zones()
builder.save()
print("BUILD_OK", fanout.via_xy)
"""

_EDIT_ROUNDTRIP_SCRIPT = """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb
from kicad_hw import netlist

pcb_path = Path(sys.argv[3])
sch_path = Path(sys.argv[4])

board = pb.open_board(pcb_path)
before_fp_pos = {
    fp.GetReference(): (
        round(pcbnew.ToMM(fp.GetPosition().x), 4),
        round(pcbnew.ToMM(fp.GetPosition().y), 4),
    )
    for fp in board.GetFootprints()
}
vias_before = [
    (round(pcbnew.ToMM(t.GetPosition().x), 4), round(pcbnew.ToMM(t.GetPosition().y), 4))
    for t in board.GetTracks()
    if t.Type() == pcbnew.PCB_VIA_T
]
assert len(vias_before) >= 1

# Targeted mutation: move R1 by (+0.5, 0) and relocate first via by (0, +0.5), then sync fields
orig_r1 = before_fp_pos["R1"]
pb.move_footprint(board, "R1", orig_r1[0] + 0.5, orig_r1[1])
orig_via = vias_before[0]
pb.relocate_via(board, orig_via, (orig_via[0], orig_via[1] + 0.5))
nl = netlist.export_netlist(sch_path)
updated = pb.sync_schematic_fields(board, nl)
pb.refill_zones(board)
pb.save_board(board, pcb_path)

# Re-open and verify ONLY R1 and that via moved
board2 = pb.open_board(pcb_path)
after_fp_pos = {
    fp.GetReference(): (
        round(pcbnew.ToMM(fp.GetPosition().x), 4),
        round(pcbnew.ToMM(fp.GetPosition().y), 4),
    )
    for fp in board2.GetFootprints()
}
changed_fps = [ref for ref in before_fp_pos if before_fp_pos[ref] != after_fp_pos[ref]]
print(json.dumps({
    "changed_fps": changed_fps,
    "r1_after": after_fp_pos["R1"],
    "r1_expected": [round(orig_r1[0] + 0.5, 4), orig_r1[1]],
    "updated_refs": sorted(updated.keys()),
}))
"""


@unittest.skipUnless(_HAS_KICAD, "Requires local kicad-cli and KICAD_PYTHON (pcbnew)")
class TestTier2PcbLayout(unittest.TestCase):
    def test_synthetic_board_passes_pcb_check_and_0diff_edit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test_pcb_t2_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(_SYNTHETIC_SCH, encoding="utf-8")
            build_script = workdir / "build_synth.py"
            build_script.write_text(_BUILD_SCRIPT, encoding="utf-8")

            res = toolchain.run_kicad_python(
                build_script,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"Builder failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
            )
            pcb_path = workdir / "synth.kicad_pcb"
            self.assertTrue(pcb_path.is_file())

            # Run single-command PCB Inner-Loop Check
            render_dir = workdir / "renders"
            check_script = _SKILL_DIR / "scripts" / "pcb_check.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(check_script),
                    str(pcb_path),
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--out-dir",
                    str(render_dir),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"pcb_check.py failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            report = json.loads(proc.stdout)
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["dfm_lint"]["errors"], [])
            self.assertEqual(report["drc"]["errors"], [])
            self.assertEqual(report["drc"]["schematic_parity"], [])

            top_png = Path(report["renders"]["top"])
            bot_png = Path(report["renders"]["bottom"])
            self.assertTrue(top_png.is_file())
            self.assertTrue(bot_png.is_file())
            self.assertTrue(top_png.read_bytes().startswith(b"\x89PNG"))
            self.assertTrue(bot_png.read_bytes().startswith(b"\x89PNG"))

            # Targeted 0-diff pcbnew edit round-trip
            edit_script = workdir / "edit_synth.py"
            edit_script.write_text(_EDIT_ROUNDTRIP_SCRIPT, encoding="utf-8")
            edit_res = toolchain.run_kicad_python(
                edit_script,
                [
                    _AGENTS_LIB,
                    _SKILL_SCRIPTS,
                    str(pcb_path),
                    str(workdir / "synth.kicad_sch"),
                ],
                check=False,
            )
            self.assertEqual(
                edit_res.returncode,
                0,
                f"Edit script failed:\nSTDOUT:\n{edit_res.stdout}\nSTDERR:\n{edit_res.stderr}",
            )
            edit_data = json.loads(edit_res.stdout.strip().splitlines()[-1])
            self.assertEqual(edit_data["changed_fps"], ["R1"])
            self.assertEqual(edit_data["r1_after"], edit_data["r1_expected"])

    def test_side_b_placement_all_paths_no_segfault_and_exact_pose(self) -> None:
        side_b_script = """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "side_b.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)

u1 = builder.place_from_schematic("U1", 120.0, 115.0, rot_deg=0.0, side="B")
r1 = builder.place_from_schematic("R1", 110.0, 113.0, rot_deg=90.0, side="B")
p8 = u1.FindPadByNumber("8").GetPosition()
p8_mm = (round(pcbnew.ToMM(p8.x), 4), round(pcbnew.ToMM(p8.y), 4))
c1 = builder.place_decoupling("C1", "U1", "8", offset_mm=(2.0, 0.0), rot_deg=270.0)
h1 = builder.place_board_only(
    "H1", "MountingHole:MountingHole_3.2mm_M3", 134.0, 124.0, rot_deg=45.0, side="B"
)
fids = builder.place_fiducials(side="B", count=3)
builder.save()

def pose(fp):
    pos = fp.GetPosition()
    return {
        "layer": fp.GetLayerName(),
        "x": round(pcbnew.ToMM(pos.x), 4),
        "y": round(pcbnew.ToMM(pos.y), 4),
        "rot": round(fp.GetOrientationDegrees() % 360.0, 4),
    }

print(json.dumps({
    "U1": pose(u1),
    "R1": pose(r1),
    "C1": pose(c1),
    "C1_expected_xy": [round(p8_mm[0] + 2.0, 4), p8_mm[1]],
    "H1": pose(h1),
    "fid_layers": [f.GetLayerName() for f in fids],
}))
"""
        with tempfile.TemporaryDirectory(prefix="test_pcb_side_b_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(_SYNTHETIC_SCH, encoding="utf-8")
            script_path = workdir / "build_side_b.py"
            script_path.write_text(side_b_script, encoding="utf-8")

            res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"side='B' placement failed (rc={res.returncode}):\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
            )
            data = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertEqual(
                data["U1"], {"layer": "B.Cu", "x": 120.0, "y": 115.0, "rot": 0.0}
            )
            self.assertEqual(
                data["R1"], {"layer": "B.Cu", "x": 110.0, "y": 113.0, "rot": 90.0}
            )
            self.assertEqual(data["C1"]["layer"], "B.Cu")
            self.assertAlmostEqual(data["C1"]["x"], data["C1_expected_xy"][0], places=3)
            self.assertAlmostEqual(data["C1"]["y"], data["C1_expected_xy"][1], places=3)
            self.assertEqual(data["C1"]["rot"], 270.0)
            self.assertEqual(
                data["H1"], {"layer": "B.Cu", "x": 134.0, "y": 124.0, "rot": 45.0}
            )
            self.assertEqual(data["fid_layers"], ["B.Cu", "B.Cu", "B.Cu"])

    def test_description_schematic_parity_and_field_sync(self) -> None:
        # Realistic KiCad 10 schematic with instance Description properties on U1, C1, R1
        sch_with_desc = (
            _SYNTHETIC_SCH.replace(
                '(property "JLCPCB_Class" "basic" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                '(property "JLCPCB_Class" "basic" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                '\t\t(property "Description" "Dual JFET Op-Amp" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            )
            .replace(
                '(property "JLCPCB_Class" "basic" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                '(property "JLCPCB_Class" "basic" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                '\t\t(property "Description" "Unpolarized capacitor" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            )
            .replace(
                '(property "JLCPCB_Class" "basic" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                '(property "JLCPCB_Class" "basic" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                '\t\t(property "Description" "Thick Film Resistor 10k" (at 88.9 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            )
        )

        desc_script = """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "synth.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)
u1 = builder.place_from_schematic("U1", 120.0, 115.0, rot_deg=0.0, side="F")
c1 = builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, 0.0), rot_deg=90.0, side="F")
r1 = builder.place_from_schematic("R1", 110.0, 113.0, rot_deg=180.0, side="F")
builder.save()

placed_descs = {
    "U1": u1.GetFieldText("Description"),
    "C1": c1.GetFieldText("Description"),
    "R1": r1.GetFieldText("Description"),
}

# Verify fallback to comp.description when comp.properties["Description"] is absent or empty
builder.netlist.components["C1"].properties.pop("Description", None)
builder.netlist.components["C1"].description = "Libsource fallback cap"
builder.netlist.components["R1"].properties["Description"] = ""
builder.netlist.components["R1"].description = "Libsource fallback res"

u1.SetField("Description", "")
c1.SetField("Description", "")
r1.SetField("Description", "")
updated = pb.sync_schematic_fields(builder.board, builder.netlist)
synced_descs = {
    "U1": u1.GetFieldText("Description"),
    "C1": c1.GetFieldText("Description"),
    "R1": r1.GetFieldText("Description"),
}

# Also verify place_from_schematic fallback directly on a fresh board
fb_builder = pb.PcbBuilder(
    workdir / "fallback.kicad_pcb",
    netlist=builder.netlist,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=False,
)
fb_c1 = fb_builder.place_from_schematic("C1", 110.0, 110.0)
fb_r1 = fb_builder.place_from_schematic("R1", 120.0, 110.0)

print(json.dumps({
    "placed_descs": placed_descs,
    "updated": updated,
    "synced_descs": synced_descs,
    "fallback_placed": {
        "C1": fb_c1.GetFieldText("Description"),
        "R1": fb_r1.GetFieldText("Description"),
    },
}))
"""
        with tempfile.TemporaryDirectory(prefix="test_pcb_desc_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(sch_with_desc, encoding="utf-8")
            script_path = workdir / "build_desc.py"
            script_path.write_text(desc_script, encoding="utf-8")

            res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"Description build script failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
            )
            data = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertEqual(
                data["placed_descs"],
                {
                    "U1": "Dual JFET Op-Amp",
                    "C1": "Unpolarized capacitor",
                    "R1": "Thick Film Resistor 10k",
                },
            )
            self.assertIn("Description", data["updated"].get("U1", []))
            self.assertIn("Description", data["updated"].get("C1", []))
            self.assertIn("Description", data["updated"].get("R1", []))
            self.assertEqual(
                data["synced_descs"],
                {
                    "U1": "Dual JFET Op-Amp",
                    "C1": "Libsource fallback cap",
                    "R1": "Libsource fallback res",
                },
            )
            self.assertEqual(
                data["fallback_placed"],
                {
                    "C1": "Libsource fallback cap",
                    "R1": "Libsource fallback res",
                },
            )

            # Verify kicad-cli pcb drc --schematic-parity reports 0 Description mismatches
            drc_json = workdir / "drc.json"
            kicad_cli = toolchain.find_kicad_cli()
            proc = subprocess.run(
                [
                    str(kicad_cli),
                    "pcb",
                    "drc",
                    "--schematic-parity",
                    "--format",
                    "json",
                    "--output",
                    str(drc_json),
                    str(workdir / "synth.kicad_pcb"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertTrue(drc_json.is_file(), f"DRC JSON missing: {proc.stderr}")
            drc_payload = json.loads(drc_json.read_text(encoding="utf-8"))
            parity_items = drc_payload.get("schematic_parity", [])
            desc_mismatches = [
                item for item in parity_items if "Description" in json.dumps(item)
            ]
            self.assertEqual(
                desc_mismatches,
                [],
                f"Expected 0 Description parity mismatches, got: {desc_mismatches}",
            )

    def test_end_to_end_multi_ic_20_net_route_and_cli_drc_clean(self) -> None:
        # Build a realistic 2-IC (U1, U2 SOIC-8), 20-net (19 routed + GND B.Cu pour)
        # 2-layer board with wider +12V/-12V rails and a RULE_AREA keepout, then verify:
        #   1) PcbBuilder.route_nets(...) passes kicad-cli pcb drc --refill-zones --schematic-parity
        #      with 0 clearance errors and 0 unconnected items, plus 0 pcb_dfm_lint errors.
        #   2) Standalone KICAD_PYTHON CLI routes cleanly (exit 0) and exits non-zero on
        #      an intentionally unroutable board while committing conflict-free routes.
        multi_ic_script = """
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb
import pcb_router as pr
from kicad_hw import netlist as hw_netlist

workdir = Path(sys.argv[3])
sch_path = workdir / "multi_ic.kicad_sch"
pro_path = workdir / "multi_ic.kicad_pro"
pcb_api_path = workdir / "multi_ic_api.kicad_pcb"
pcb_cli_path = workdir / "multi_ic_cli.kicad_pcb"
pcb_fail_path = workdir / "multi_ic_fail.kicad_pcb"

# Generate a valid KiCad 10 schematic with 2x SOIC-8 ICs, 2x 1x4 headers, 4x bypass caps, 16x resistors
# wired into 20 distinct nets (19 signal/power nets + GND).
def _uid():
    return str(uuid.uuid4())

# Build schematic with pin-attached net labels so kicad-cli sch export netlist produces exact 20 nets
lib_syms = '''
		(symbol "Device:R"
			(pin_numbers (hide yes))
			(pin_names (offset 0))
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
			(property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "R_1_1"
				(pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
			)
		)
		(symbol "Device:C"
			(pin_numbers (hide yes))
			(pin_names (offset 0))
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "C" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
			(property "Value" "C" (at 0 0 90) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "C_1_1"
				(pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
			)
		)
		(symbol "Synth:IC8"
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "U" (at 0 10.16 0) (effects (font (size 1.27 1.27))))
			(property "Value" "IC8" (at 0 -10.16 0) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "IC8_1_1"
				(pin passive line (at -5.08 5.08 0) (length 2.54) (name "P1" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at -5.08 2.54 0) (length 2.54) (name "P2" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
				(pin passive line (at -5.08 -2.54 0) (length 2.54) (name "P3" (effects (font (size 1.27 1.27)))) (number "3" (effects (font (size 1.27 1.27)))))
				(pin power_in line (at -5.08 -5.08 0) (length 2.54) (name "VEE" (effects (font (size 1.27 1.27)))) (number "4" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 5.08 -5.08 180) (length 2.54) (name "P5" (effects (font (size 1.27 1.27)))) (number "5" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 5.08 -2.54 180) (length 2.54) (name "P6" (effects (font (size 1.27 1.27)))) (number "6" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 5.08 2.54 180) (length 2.54) (name "P7" (effects (font (size 1.27 1.27)))) (number "7" (effects (font (size 1.27 1.27)))))
				(pin power_in line (at 5.08 5.08 180) (length 2.54) (name "VCC" (effects (font (size 1.27 1.27)))) (number "8" (effects (font (size 1.27 1.27)))))
			)
		)
		(symbol "Synth:HDR4"
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "J" (at 0 7.62 0) (effects (font (size 1.27 1.27))))
			(property "Value" "HDR4" (at 0 -7.62 0) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "HDR4_1_1"
				(pin passive line (at -5.08 5.08 0) (length 2.54) (name "P1" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at -5.08 2.54 0) (length 2.54) (name "P2" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
				(pin passive line (at -5.08 -2.54 0) (length 2.54) (name "P3" (effects (font (size 1.27 1.27)))) (number "3" (effects (font (size 1.27 1.27)))))
				(pin passive line (at -5.08 -5.08 0) (length 2.54) (name "P4" (effects (font (size 1.27 1.27)))) (number "4" (effects (font (size 1.27 1.27)))))
			)
		)
'''

root_uuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
sym_blocks = []
label_blocks = []

def add_sym(lib_id, ref, val, fp, x, y, pin_nets):
    sym_blocks.append(f'''
	(symbol (lib_id "{lib_id}") (at {x} {y} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "{_uid()}")
		(property "Reference" "{ref}" (at {x} {y - 2.54} 0) (effects (font (size 1.27 1.27))))
		(property "Value" "{val}" (at {x} {y + 2.54} 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "{fp}" (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "multi_ic" (path "/{root_uuid}" (reference "{ref}") (unit 1))))
	)''')
    if lib_id in ("Device:R", "Device:C"):
        pin_offsets = {"1": (0.0, -3.81), "2": (0.0, 3.81)}
    elif lib_id == "Synth:IC8":
        pin_offsets = {
            "1": (-5.08, -5.08), "2": (-5.08, -2.54), "3": (-5.08, 2.54), "4": (-5.08, 5.08),
            "5": (5.08, 5.08), "6": (5.08, 2.54), "7": (5.08, -2.54), "8": (5.08, -5.08),
        }
    else:
        pin_offsets = {"1": (-5.08, -5.08), "2": (-5.08, -2.54), "3": (-5.08, 2.54), "4": (-5.08, 5.08)}
    for pnum, net_name in pin_nets.items():
        dx, dy = pin_offsets[pnum]
        px, py = round(x + dx, 4), round(y + dy, 4)
        label_blocks.append(f'\\t(label "{net_name}" (at {px} {py} 0) (effects (font (size 1.27 1.27))))')

# 20 distinct nets: GND, +12V, -12V, SIG_IN, SIG_OUT1, SIG_OUT2, SIG_OUT3,
# N1..N13 (13 internal signal nodes)
add_sym("Synth:HDR4", "J1", "IN_HDR", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 30.48, 40.64,
        {"1": "+12V", "2": "-12V", "3": "GND", "4": "SIG_IN"})
add_sym("Synth:HDR4", "J2", "OUT_HDR", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 30.48, 71.12,
        {"1": "SIG_OUT1", "2": "SIG_OUT2", "3": "SIG_OUT3", "4": "GND"})

add_sym("Synth:IC8", "U1", "TL072", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 76.2, 40.64,
        {"1": "N1", "2": "N2", "3": "N3", "4": "-12V", "5": "N4", "6": "N5", "7": "N6", "8": "+12V"})
add_sym("Synth:IC8", "U2", "TL072", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 76.2, 71.12,
        {"1": "N7", "2": "N8", "3": "N9", "4": "-12V", "5": "N10", "6": "N11", "7": "N12", "8": "+12V"})

# 4 ceramic bypass caps
add_sym("Device:C", "C1", "100nF", "Capacitor_SMD:C_0603_1608Metric", 114.3, 30.48, {"1": "+12V", "2": "GND"})
add_sym("Device:C", "C2", "100nF", "Capacitor_SMD:C_0603_1608Metric", 127.0, 30.48, {"1": "-12V", "2": "GND"})
add_sym("Device:C", "C3", "100nF", "Capacitor_SMD:C_0603_1608Metric", 114.3, 60.96, {"1": "+12V", "2": "GND"})
add_sym("Device:C", "C4", "100nF", "Capacitor_SMD:C_0603_1608Metric", 127.0, 60.96, {"1": "-12V", "2": "GND"})

# 16 resistors connecting the 20 nets cleanly
r_specs = [
    ("R1", "SIG_IN", "N3"),
    ("R2", "N3", "GND"),
    ("R3", "N2", "N1"),
    ("R4", "N2", "GND"),
    ("R5", "N1", "N4"),
    ("R6", "N4", "GND"),
    ("R7", "N5", "N6"),
    ("R8", "N5", "N13"),
    ("R9", "N6", "N9"),
    ("R10", "N9", "GND"),
    ("R11", "N8", "N7"),
    ("R12", "N8", "N13"),
    ("R13", "N7", "N10"),
    ("R14", "N10", "SIG_OUT1"),
    ("R15", "N11", "SIG_OUT2"),
    ("R16", "N12", "SIG_OUT3"),
    ("R17", "N11", "N12"),
    ("R18", "N13", "GND"),
]
for idx, (ref, n1, n2) in enumerate(r_specs):
    rx = 30.48 + (idx % 6) * 15.24
    ry = 101.6 + (idx // 6) * 15.24
    add_sym("Device:R", ref, "10k", "Resistor_SMD:R_0603_1608Metric", rx, ry, {"1": n1, "2": n2})

sch_text = (
    f'(kicad_sch\\n\\t(version 20250114)\\n\\t(generator "eeschema")\\n\\t(generator_version "10.0")\\n'
    f'\\t(uuid "{root_uuid}")\\n\\t(paper "A4")\\n\\t(lib_symbols{lib_syms}\\n\\t)\\n'
    + "\\n".join(sym_blocks) + "\\n"
    + "\\n".join(label_blocks) + "\\n)\\n"
)
sch_path.write_text(sch_text, encoding="utf-8")

def build_placed_board(pcb_path):
    builder = pb.PcbBuilder(
        pcb_path,
        sch_path=sch_path,
        pro_path=pro_path,
        fab_preset="jlcpcb-2layer-std",
        create_new=True,
        seed_pro=True,
    )
    builder.set_board_outline(100.0, 100.0, 70.0, 48.0)

    # Headers on left and right
    builder.place_from_schematic("J1", 106.0, 118.0, rot_deg=0.0, side="F")
    builder.place_from_schematic("J2", 164.0, 118.0, rot_deg=0.0, side="F")

    # 2x SOIC-8 ICs in center
    builder.place_from_schematic("U1", 125.0, 124.0, rot_deg=0.0, side="F")
    builder.place_from_schematic("U2", 145.0, 124.0, rot_deg=0.0, side="F")

    # Local ceramic decoupling caps within < 3.0 mm of each IC power pin
    builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, -1.8), rot_deg=0.0, side="F")
    builder.place_decoupling("C2", "U1", "4", offset_mm=(-2.2, 1.8), rot_deg=0.0, side="F")
    builder.place_decoupling("C3", "U2", "8", offset_mm=(2.2, -1.8), rot_deg=0.0, side="F")
    builder.place_decoupling("C4", "U2", "4", offset_mm=(-2.2, 1.8), rot_deg=0.0, side="F")

    # Place 18 resistors in clean rows above and below the ICs
    r_positions = [
        ("R1", 114.0, 112.0), ("R2", 114.0, 118.0), ("R3", 114.0, 128.0), ("R4", 114.0, 134.0),
        ("R5", 122.0, 112.0), ("R6", 122.0, 136.0), ("R7", 130.0, 112.0), ("R8", 130.0, 136.0),
        ("R9", 136.0, 116.0), ("R10", 136.0, 132.0), ("R11", 142.0, 112.0), ("R12", 142.0, 136.0),
        ("R13", 150.0, 112.0), ("R14", 150.0, 136.0), ("R15", 156.0, 118.0), ("R16", 156.0, 128.0),
        ("R17", 156.0, 136.0), ("R18", 135.0, 141.0),
    ]
    for ref, rx, ry in r_positions:
        builder.place_from_schematic(ref, rx, ry, rot_deg=0.0, side="F")

    # Add a RULE_AREA keepout in the top-left corner away from pads
    builder.add_keepout_zone(
        [(102.0, 102.0), (108.0, 102.0), (108.0, 107.0), (102.0, 107.0)],
        layers=("F.Cu", "B.Cu"),
        no_tracks=True,
        no_vias=True,
        no_pads=True,
        no_copperpour=True,
    )

    builder.place_fiducials(side="auto", count=3)
    builder.place_board_label("MultiIC", "Rev 1.0", "2026-12-21", layer="B.SilkS")
    return builder

# 1) Build & route via PcbBuilder.route_nets(...)
b_api = build_placed_board(pcb_api_path)
# Add a locked B.Cu GND track and an unlocked stale track; verify clear_unlocked=True
# removes only the unlocked track and preserves the locked track.
locked_trk = b_api.add_track((150.0, 104.0), (155.0, 104.0), "/GND", layer="B.Cu", width_mm=0.25)
locked_trk.SetLocked(True)
stale_trk = b_api.add_track((150.0, 106.0), (155.0, 106.0), "/N1", layer="F.Cu", width_mm=0.25)
cfg = pr.RouteConfig.from_board_rules(
    b_api.rules,
    grid_mm=0.25,
    net_widths_mm={"/+12V": 0.40, "/-12V": 0.40, "+12V": 0.40, "-12V": 0.40},
    pour_nets=("GND",),
    max_iterations=30,
)
api_res = b_api.route_nets(config=cfg, clear_unlocked=True)
locked_after = [t for t in b_api.board.GetTracks() if t.IsLocked()]
assert len(locked_after) == 1, f"Expected locked track to survive clear_unlocked, got {len(locked_after)}"
b_api.save()

# 2) Build unrouted board for standalone CLI test
b_cli = build_placed_board(pcb_cli_path)
b_cli.save()

# 3) Build an intentionally unroutable board (trapped R1.1 inside a keepout ring) for CLI non-zero exit test
b_fail = build_placed_board(pcb_fail_path)
r1_fp = b_fail.board.FindFootprintByReference("R1")
r1_pos = r1_fp.GetPosition()
rx, ry = pcbnew.ToMM(r1_pos.x), pcbnew.ToMM(r1_pos.y)
# Surround R1 with 4 keepout walls across both layers
b_fail.add_keepout_zone([(rx - 3.0, ry - 3.0), (rx + 3.0, ry - 3.0), (rx + 3.0, ry - 2.0), (rx - 3.0, ry - 2.0)])
b_fail.add_keepout_zone([(rx - 3.0, ry + 2.0), (rx + 3.0, ry + 2.0), (rx + 3.0, ry + 3.0), (rx - 3.0, ry + 3.0)])
b_fail.add_keepout_zone([(rx - 3.0, ry - 2.0), (rx - 2.0, ry - 2.0), (rx - 2.0, ry + 2.0), (rx - 3.0, ry + 2.0)])
b_fail.add_keepout_zone([(rx + 2.0, ry - 2.0), (rx + 3.0, ry - 2.0), (rx + 3.0, ry + 2.0), (rx + 2.0, ry + 2.0)])
b_fail.save()

print(json.dumps({
    "net_count": len([n for n in b_api.netlist.nets if n]),
    "api_result": api_res.to_dict(),
}))
"""
        with tempfile.TemporaryDirectory(prefix="test_pcb_router_t2_") as td:
            workdir = Path(td)
            script_path = workdir / "run_multi_ic.py"
            script_path.write_text(multi_ic_script, encoding="utf-8")

            res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"Multi-IC route script failed:\\nSTDOUT:\\n{res.stdout}\\nSTDERR:\\n{res.stderr}",
            )
            payload = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertGreaterEqual(payload["net_count"], 20)
            api_res = payload["api_result"]
            self.assertTrue(api_res["success"], f"API routing failed: {api_res}")
            self.assertEqual(api_res["unrouted_nets"], [])
            self.assertGreaterEqual(len(api_res["routed_nets"]), 19)

            kicad_cli = toolchain.find_kicad_cli()
            # Verify API-routed board passes kicad-cli pcb drc --refill-zones --schematic-parity
            # with 0 clearance or unconnected errors
            for label, pcb_file in [
                ("api", workdir / "multi_ic_api.kicad_pcb"),
            ]:
                drc_json = workdir / f"drc_{label}.json"
                proc = subprocess.run(
                    [
                        str(kicad_cli),
                        "pcb",
                        "drc",
                        "--refill-zones",
                        "--schematic-parity",
                        "--format",
                        "json",
                        "--output",
                        str(drc_json),
                        str(pcb_file),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertTrue(
                    drc_json.is_file(), f"DRC JSON missing ({label}): {proc.stderr}"
                )
                drc_data = json.loads(drc_json.read_text(encoding="utf-8"))
                err_violations = [
                    v
                    for v in drc_data.get("violations", [])
                    if v.get("severity") == "error"
                ]
                unconnected = drc_data.get("unconnected_items", [])
                self.assertEqual(
                    err_violations, [], f"DRC errors ({label}): {err_violations}"
                )
                self.assertEqual(
                    unconnected, [], f"Unconnected items ({label}): {unconnected}"
                )

            # Verify DFM lint reports 0 errors (VP-001, KO-001, PM-002, Fab Preset floors)
            dfm_proc = subprocess.run(
                [
                    sys.executable,
                    str(_SKILL_DIR / "scripts" / "pcb_dfm_lint.py"),
                    str(workdir / "multi_ic_api.kicad_pcb"),
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                dfm_proc.returncode, 0, f"DFM lint failed: {dfm_proc.stdout}"
            )
            dfm_payload = json.loads(dfm_proc.stdout)
            self.assertEqual(dfm_payload["errors"], [])

            # Standalone KICAD_PYTHON CLI: clean route (exit 0 + DRC clean)
            router_script = _SKILL_DIR / "scripts" / "pcb_router.py"
            cli_res = toolchain.run_kicad_python(
                router_script,
                [
                    str(workdir / "multi_ic_cli.kicad_pcb"),
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--grid-mm",
                    "0.25",
                    "--pour-nets",
                    "GND",
                    "--json",
                ],
                check=False,
            )
            self.assertEqual(
                cli_res.returncode,
                0,
                f"CLI routing failed:\\nSTDOUT:\\n{cli_res.stdout}\\nSTDERR:\\n{cli_res.stderr}",
            )
            cli_payload = json.loads(cli_res.stdout)
            self.assertTrue(cli_payload["success"], cli_payload)
            self.assertEqual(cli_payload["unrouted_nets"], [])

            drc_cli_json = workdir / "drc_cli.json"
            subprocess.run(
                [
                    str(kicad_cli),
                    "pcb",
                    "drc",
                    "--refill-zones",
                    "--schematic-parity",
                    "--format",
                    "json",
                    "--output",
                    str(drc_cli_json),
                    str(workdir / "multi_ic_cli.kicad_pcb"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            drc_cli = json.loads(drc_cli_json.read_text(encoding="utf-8"))
            self.assertEqual(
                [
                    v
                    for v in drc_cli.get("violations", [])
                    if v.get("severity") == "error"
                ],
                [],
                f"CLI DRC errors: {drc_cli.get('violations', [])}",
            )
            self.assertEqual(
                drc_cli.get("unconnected_items", []),
                [],
                f"CLI unconnected items: {drc_cli.get('unconnected_items', [])}",
            )

            # Standalone KICAD_PYTHON CLI: unroutable board exits non-zero & commits conflict-free routes
            fail_res = toolchain.run_kicad_python(
                router_script,
                [
                    str(workdir / "multi_ic_fail.kicad_pcb"),
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--grid-mm",
                    "0.25",
                    "--pour-nets",
                    "GND",
                    "--json",
                ],
                check=False,
            )
            self.assertNotEqual(
                fail_res.returncode, 0, "Expected non-zero exit on unroutable board"
            )
            fail_payload = json.loads(fail_res.stdout)
            self.assertFalse(fail_payload["success"])
            self.assertGreater(len(fail_payload["unrouted_nets"]), 0)
            self.assertGreater(len(fail_payload["routed_nets"]), 0)

    def test_place_silkscreen_labels_b_silks_passes_kicad_drc(self) -> None:
        silk_script = """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "silk_b.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)

u1 = builder.place_from_schematic("U1", 120.0, 115.0, rot_deg=0.0, side="B")
c1 = builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, 0.0), rot_deg=90.0, side="B")
r1 = builder.place_from_schematic("R1", 110.0, 113.0, rot_deg=180.0, side="B")
h1 = builder.place_board_only(
    "H1", "MountingHole:MountingHole_3.2mm_M3", 134.0, 124.0, side="F"
)
fids = builder.place_fiducials(side="B", count=3)
builder.place_board_label("SilkTest", "Rev 1.0", "2026-12-22", layer="B.SilkS")

res = builder.place_silkscreen_labels(side="B", value_prefixes=("R", "C"))
builder.save()

def field_state(fp):
    ref_f = fp.Reference()
    val_f = fp.Value()
    return {
        "ref_visible": bool(ref_f.IsVisible()),
        "ref_layer": ref_f.GetLayerName(),
        "ref_mirrored": bool(ref_f.IsMirrored()),
        "val_visible": bool(val_f.IsVisible()),
        "val_layer": val_f.GetLayerName(),
        "val_mirrored": bool(val_f.IsMirrored()),
    }

print(json.dumps({
    "placed": sorted(res.placed.keys()),
    "hidden": res.hidden,
    "warnings": res.warnings,
    "U1": field_state(u1),
    "C1": field_state(c1),
    "R1": field_state(r1),
    "H1": field_state(h1),
    "fid_visible": [f.Reference().IsVisible() or f.Value().IsVisible() for f in fids],
}))
"""
        with tempfile.TemporaryDirectory(prefix="test_pcb_silk_t2_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(_SYNTHETIC_SCH, encoding="utf-8")
            script_path = workdir / "build_silk.py"
            script_path.write_text(silk_script, encoding="utf-8")

            res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"Silkscreen placer script failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
            )
            data = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertEqual(data["placed"], ["C1", "R1", "U1"])
            self.assertEqual(data["hidden"], [])
            # U1 shows Reference on B.SilkS (mirrored), Value hidden
            self.assertTrue(data["U1"]["ref_visible"])
            self.assertEqual(data["U1"]["ref_layer"], "B.Silkscreen")
            self.assertTrue(data["U1"]["ref_mirrored"])
            self.assertFalse(data["U1"]["val_visible"])
            # R1 and C1 show Value on B.SilkS (mirrored), Reference hidden
            for passive in ("R1", "C1"):
                self.assertFalse(data[passive]["ref_visible"])
                self.assertTrue(data[passive]["val_visible"])
                self.assertEqual(data[passive]["val_layer"], "B.Silkscreen")
                self.assertTrue(data[passive]["val_mirrored"])
            # Board-only footprints untouched
            self.assertFalse(data["H1"]["ref_visible"])
            self.assertFalse(data["H1"]["val_visible"])
            self.assertEqual(data["fid_visible"], [False, False, False])

            # Run KiCad 10 DRC with --severity-all and verify 0 silkscreen DRC violations
            drc_json = workdir / "drc.json"
            kicad_cli = toolchain.find_kicad_cli()
            proc = subprocess.run(
                [
                    str(kicad_cli),
                    "pcb",
                    "drc",
                    "--severity-all",
                    "--format",
                    "json",
                    "--output",
                    str(drc_json),
                    str(workdir / "silk_b.kicad_pcb"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertTrue(drc_json.is_file(), f"DRC JSON missing: {proc.stderr}")
            drc_payload = json.loads(drc_json.read_text(encoding="utf-8"))
            silk_types = {"silk_over_copper", "silk_edge_clearance", "silk_overlap"}
            silk_violations = [
                v
                for v in drc_payload.get("violations", [])
                if v.get("type") in silk_types
            ]
            self.assertEqual(
                silk_violations,
                [],
                f"Expected 0 silkscreen DRC violations, got: {silk_violations}",
            )


class TestEnvelopeFollowerBenchmark(unittest.TestCase):
    def test_benchmark_flags_vp001_dc001_pm002_readonly(self) -> None:
        ef_pcb = _REPO_ROOT / "envelope-follower.kicad_pcb"
        if not ef_pcb.is_file():
            self.skipTest("envelope-follower.kicad_pcb not present")

        script = _SKILL_DIR / "scripts" / "pcb_dfm_lint.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                str(ef_pcb),
                "--fab-preset",
                "jlcpcb-2layer-std",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        # Must exit non-zero because of VP-001 and PM-002 hard errors
        self.assertNotEqual(
            proc.returncode, 0, "Expected DFM errors on benchmark board"
        )
        payload = json.loads(proc.stdout)
        errors = payload["errors"]
        warnings = payload["warnings"]

        # VP-001: 4 SOIC-14 VIPs (U1.6, U1.12, U1.13, U2.11)
        vp_errors = [f for f in errors if f["rule_id"] == "VP-001"]
        soic_vips = [
            f
            for f in vp_errors
            if f.get("ref") in ("U1", "U2") and f.get("center_in_pad")
        ]
        self.assertEqual(
            len(soic_vips),
            4,
            f"Expected 4 SOIC-14 VIPs, got {soic_vips}",
        )

        # DC-001: C7 and C8 (> 3.0 mm from U2 power pins)
        dc_warnings = [f for f in warnings if f["rule_id"] == "DC-001"]
        dc_refs = {f.get("ref") for f in dc_warnings}
        self.assertIn("C7", dc_refs, f"Expected C7 in DC-001 warnings: {dc_warnings}")
        self.assertIn("C8", dc_refs, f"Expected C8 in DC-001 warnings: {dc_warnings}")

        # PM-002: C3 and C4 edge clearance violations
        pm_errors = [f for f in errors if f["rule_id"] == "PM-002"]
        pm_refs = {f.get("ref") for f in pm_errors}
        self.assertIn("C3", pm_refs, f"Expected C3 in PM-002 errors: {pm_errors}")
        self.assertIn("C4", pm_refs, f"Expected C4 in PM-002 errors: {pm_errors}")


@unittest.skipUnless(_HAS_KICAD, "KiCad 10 kicad-cli and KICAD_PYTHON are required")
class TestCycle3KiCad10RouterZonesAndDatasheetParity(unittest.TestCase):
    """Tier 2 regression tests for Cycle 3 items 2.1, 2.4, and 2.5."""

    def test_2_1_clear_unlocked_routing_swig_safe_teardown(self) -> None:
        """2.1: clear_unlocked_routing() exits rc=0 with 0 SWIG memory-leak warnings."""
        script = r"""
import gc, json, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew as pn
import pcb_router as pr

board_path = Path(sys.argv[3])
mode = sys.argv[4]

if mode == "create":
    board = pn.NewBoard(str(board_path))
    for i, (p1, p2) in enumerate(
        [((0, 0), (20, 0)), ((20, 0), (20, 20)), ((20, 20), (0, 20)), ((0, 20), (0, 0))]
    ):
        seg = pn.PCB_SHAPE(board)
        seg.SetShape(pn.SHAPE_T_SEGMENT)
        seg.SetLayer(pn.Edge_Cuts)
        seg.SetStart(pn.VECTOR2I(pn.FromMM(p1[0]), pn.FromMM(p1[1])))
        seg.SetEnd(pn.VECTOR2I(pn.FromMM(p2[0]), pn.FromMM(p2[1])))
        seg.SetWidth(pn.FromMM(0.1))
        board.Add(seg)
    gnd = pn.NETINFO_ITEM(board, "GND")
    board.Add(gnd)
    for k in range(4):
        trk = pn.PCB_TRACK(board)
        trk.SetStart(pn.VECTOR2I(pn.FromMM(2 + k * 3), pn.FromMM(4)))
        trk.SetEnd(pn.VECTOR2I(pn.FromMM(2 + k * 3), pn.FromMM(14)))
        trk.SetWidth(pn.FromMM(0.25))
        trk.SetLayer(pn.F_Cu)
        trk.SetNet(gnd)
        board.Add(trk)
        via = pn.PCB_VIA(board)
        via.SetPosition(pn.VECTOR2I(pn.FromMM(3 + k * 3), pn.FromMM(16)))
        via.SetWidth(pn.FromMM(0.60))
        via.SetDrill(pn.FromMM(0.30))
        via.SetLayerPair(pn.F_Cu, pn.B_Cu)
        via.SetNet(gnd)
        board.Add(via)
    zone = pn.ZONE(board)
    zone.SetLayer(pn.B_Cu)
    zone.SetNet(gnd)
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in ((1, 1), (19, 1), (19, 19), (1, 19)):
        outline.Append(pn.FromMM(x), pn.FromMM(y))
    board.Add(zone)
    board.BuildConnectivity()
    pn.ZONE_FILLER(board).Fill(board.Zones())
    pn.SaveBoard(str(board_path), board)
else:
    board = pn.LoadBoard(str(board_path))
    removed = pr.clear_unlocked_routing(board, clear_zones=True)
    gc.collect()
    # Re-create and fill a zone after clear to verify SWIG proxies remain intact
    gnd = board.FindNet("GND") or pn.NETINFO_ITEM(board, "GND")
    if board.FindNet("GND") is None:
        board.Add(gnd)
    zone = pn.ZONE(board)
    zone.SetLayer(pn.B_Cu)
    zone.SetNet(gnd)
    zone.SetIslandRemovalMode(pn.ISLAND_REMOVAL_MODE_ALWAYS)
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in ((1, 1), (19, 1), (19, 19), (1, 19)):
        outline.Append(pn.FromMM(x), pn.FromMM(y))
    board.Add(zone)
    board.BuildConnectivity()
    pn.ZONE_FILLER(board).Fill(board.Zones())
    pn.SaveBoard(str(board_path), board)
    gc.collect()
    print(json.dumps(removed))
"""
        with tempfile.TemporaryDirectory(prefix="tier2_2_1_clear_") as td:
            workdir = Path(td)
            helper = workdir / "run_clear.py"
            helper.write_text(script, encoding="utf-8")
            pcb_path = workdir / "teardown.kicad_pcb"

            r1 = toolchain.run_kicad_python(
                helper,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(pcb_path), "create"],
                check=False,
            )
            self.assertEqual(r1.returncode, 0, f"create failed: {r1.stderr}")

            r2 = toolchain.run_kicad_python(
                helper,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(pcb_path), "clear"],
                check=False,
            )
            self.assertEqual(
                r2.returncode,
                0,
                f"clear_unlocked_routing crashed (rc={r2.returncode}):\nSTDOUT:\n{r2.stdout}\nSTDERR:\n{r2.stderr}",
            )
            combined = r2.stdout + "\n" + r2.stderr
            self.assertNotIn(
                "memory leak",
                combined.lower(),
                f"SWIG memory leak warnings detected:\n{combined}",
            )
            removed = json.loads(r2.stdout.strip().splitlines()[-1])
            self.assertEqual(removed, {"tracks": 4, "vias": 4, "zones": 1})

    def test_2_4_fiducial_safe_stitching_and_zone_island_removal(self) -> None:
        """2.4: Fiducial-safe stitching vias and automatic GND zone island removal."""
        script = r"""
import json, math, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew as pn
import kicad_pcb_builder as pb
import pcb_router as pr

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "fid_island.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)
builder.place_from_schematic("U1", 118.0, 115.0, rot_deg=0.0, side="F")
builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, 0.0), rot_deg=90.0, side="F")
builder.place_from_schematic("R1", 109.0, 113.0, rot_deg=180.0, side="F")
fids = builder.place_fiducials(side="F", count=3)

# Pre-create F.Cu and B.Cu /GND zones (with B.Cu set to ISLAND_REMOVAL_MODE_NEVER
# to verify router hardens reused zones to ISLAND_REMOVAL_MODE_ALWAYS)
builder.add_copper_zone("/GND", "F.Cu")
z_pre = builder.add_copper_zone("/GND", "B.Cu")
z_pre.SetIslandRemovalMode(pn.ISLAND_REMOVAL_MODE_NEVER)

# Add a locked barrier track on B.Cu splitting the right strip (x > 133 mm)
# and a no_vias keepout in that strip so no stitching via lands in the trapped pocket.
barrier = builder.add_track((133.0, 100.6), (133.0, 129.4), "", layer="B.Cu", width_mm=0.5)
barrier.SetLocked(True)
builder.add_keepout_zone(
    [(133.2, 100.6), (139.4, 100.6), (139.4, 129.4), (133.2, 129.4)],
    layers=("B.Cu",),
    no_tracks=True,
    no_vias=True,
    no_pads=False,
    no_copperpour=False,
)

cfg = pr.RouteConfig.from_board_rules(builder.rules, grid_mm=0.25, pour_nets=("GND",))
res = pr.route_board(
    builder.board,
    builder.rules,
    config=cfg,
    pour_layers=("F.Cu", "B.Cu"),
    add_stitching_vias=True,
    stitch_pitch_mm=3.5,
    add_pour_zones=True,
    refill=True,
)
builder.save()

fid_centers = [
    (pn.ToMM(fp.GetPosition().x), pn.ToMM(fp.GetPosition().y)) for fp in fids
]
min_via_fid_dist = 999.0
for item in builder.board.GetTracks():
    if item.Type() == pn.PCB_VIA_T:
        vx, vy = pn.ToMM(item.GetPosition().x), pn.ToMM(item.GetPosition().y)
        for fx, fy in fid_centers:
            min_via_fid_dist = min(min_via_fid_dist, math.hypot(vx - fx, vy - fy))

zone_info = []
for z in builder.board.Zones():
    if z.GetIsRuleArea():
        continue
    zone_info.append(
        {
            "layer": builder.board.GetLayerName(z.GetLayer()),
            "net": z.GetNetname(),
            "island_mode": int(z.GetIslandRemovalMode()),
            "filled_outlines": int(z.GetFilledPolysList(z.GetLayer()).OutlineCount()),
        }
    )

print(
    json.dumps(
        {
            "success": res.success,
            "via_count": res.via_count,
            "min_via_fid_dist_mm": round(min_via_fid_dist, 4),
            "zones": zone_info,
        }
    )
)
"""
        kicad_cli = toolchain.find_kicad_cli()
        assert kicad_cli is not None
        with tempfile.TemporaryDirectory(prefix="tier2_2_4_fid_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(_SYNTHETIC_SCH, encoding="utf-8")
            helper = workdir / "run_fid_island.py"
            helper.write_text(script, encoding="utf-8")

            proc = toolchain.run_kicad_python(
                helper, [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)], check=False
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"fiducial/island script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data["success"], f"Routing failed: {data}")
            self.assertGreater(data["via_count"], 0)
            self.assertGreaterEqual(
                data["min_via_fid_dist_mm"],
                1.57 - 1e-3,
                f"Via too close to fiducial: {data}",
            )
            bcu_zones = [z for z in data["zones"] if z["layer"] == "B.Cu"]
            self.assertEqual(
                len(bcu_zones), 1, f"Expected 1 B.Cu zone: {data['zones']}"
            )
            self.assertEqual(
                bcu_zones[0]["island_mode"],
                0,
                f"Expected ISLAND_REMOVAL_MODE_ALWAYS (0): {bcu_zones}",
            )
            self.assertEqual(
                bcu_zones[0]["filled_outlines"],
                1,
                f"Isolated padless B.Cu GND island was not removed: {bcu_zones}",
            )

            # Run KiCad DRC and confirm zero fiducial clearance errors and zero unconnected items
            drc_json = workdir / "drc.json"
            subprocess.run(
                [
                    str(kicad_cli),
                    "pcb",
                    "drc",
                    "--format",
                    "json",
                    "--output",
                    str(drc_json),
                    str(workdir / "fid_island.kicad_pcb"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            drc = json.loads(drc_json.read_text(encoding="utf-8"))
            err_viols = [
                v for v in drc.get("violations", []) if v.get("severity") == "error"
            ]
            self.assertEqual(err_viols, [], f"DRC errors found: {err_viols}")
            self.assertEqual(
                drc.get("unconnected_items", []),
                [],
                f"Unconnected items found: {drc.get('unconnected_items', [])}",
            )

    def test_2_5_datasheet_schematic_parity_sync(self) -> None:
        """2.5: place_from_schematic() and sync_schematic_fields() achieve 0 Datasheet parity mismatches."""
        sch_with_ds = _SYNTHETIC_SCH.replace(
            '(property "Datasheet" "~" (at 101.6 101.6 0)',
            '(property "Datasheet" "https://www.ti.com/lit/ds/symlink/tl072.pdf" (at 101.6 101.6 0)',
            1,
        ).replace(
            '(property "Datasheet" "~" (at 114.3 101.6 0)',
            '(property "Datasheet" "https://example.com/cl10b104.pdf" (at 114.3 101.6 0)',
            1,
        )
        script = r"""
import json, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "synth.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)
u1 = builder.place_from_schematic("U1", 120.0, 115.0, rot_deg=0.0, side="F")
c1 = builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, 0.0), rot_deg=90.0, side="F")
r1 = builder.place_from_schematic("R1", 110.0, 113.0, rot_deg=180.0, side="F")

placed_ds = {
    "U1": u1.GetFieldText("Datasheet"),
    "C1": c1.GetFieldText("Datasheet"),
    "R1": r1.GetFieldText("Datasheet"),
}

# Mutate Datasheet to stale values, then verify sync_schematic_fields() restores them
u1.SetField("Datasheet", "https://stale.example/old.pdf")
c1.SetField("Datasheet", "")
updated = pb.sync_schematic_fields(builder.board, builder.netlist)

# Also verify verbatim "~" preservation when present in netlist properties
builder.netlist.components["R1"].properties["Datasheet"] = "~"
r1.SetField("Datasheet", "wrong")
updated_tilde = pb.sync_schematic_fields(builder.board, builder.netlist)
r1_after_tilde = r1.GetFieldText("Datasheet")
# Restore R1 Datasheet to "" to match KiCad's schematic representation of "~" before DRC parity
r1.SetField("Datasheet", "")

builder.save()
print(
    json.dumps(
        {
            "placed_ds": placed_ds,
            "updated": updated,
            "synced_u1": u1.GetFieldText("Datasheet"),
            "synced_c1": c1.GetFieldText("Datasheet"),
            "updated_tilde": updated_tilde,
            "r1_after_tilde": r1_after_tilde,
        }
    )
)
"""
        kicad_cli = toolchain.find_kicad_cli()
        assert kicad_cli is not None
        with tempfile.TemporaryDirectory(prefix="tier2_2_5_ds_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(sch_with_ds, encoding="utf-8")
            helper = workdir / "run_ds_parity.py"
            helper.write_text(script, encoding="utf-8")

            proc = toolchain.run_kicad_python(
                helper, [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)], check=False
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Datasheet parity script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(
                data["placed_ds"]["U1"],
                "https://www.ti.com/lit/ds/symlink/tl072.pdf",
            )
            self.assertEqual(
                data["placed_ds"]["C1"],
                "https://example.com/cl10b104.pdf",
            )
            self.assertIn("Datasheet", data["updated"].get("U1", []))
            self.assertIn("Datasheet", data["updated"].get("C1", []))
            self.assertEqual(
                data["synced_u1"],
                "https://www.ti.com/lit/ds/symlink/tl072.pdf",
            )
            self.assertEqual(
                data["synced_c1"],
                "https://example.com/cl10b104.pdf",
            )
            self.assertIn("Datasheet", data["updated_tilde"].get("R1", []))
            self.assertEqual(data["r1_after_tilde"], "~")

            drc_json = workdir / "drc_parity.json"
            subprocess.run(
                [
                    str(kicad_cli),
                    "pcb",
                    "drc",
                    "--schematic-parity",
                    "--severity-all",
                    "--format",
                    "json",
                    "--output",
                    str(drc_json),
                    str(workdir / "synth.kicad_pcb"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            drc = json.loads(drc_json.read_text(encoding="utf-8"))
            parity_items = drc.get("schematic_parity", [])
            ds_mismatches = [
                p for p in parity_items if "datasheet" in json.dumps(p).lower()
            ]
            self.assertEqual(
                ds_mismatches,
                [],
                f"Expected 0 Datasheet parity mismatches, got: {ds_mismatches}",
            )

    def test_4_1b_placement_only_gate_clean_vs_tht_tab_overlap(self) -> None:
        """4.1b: pcb_check.py --placement-only passes clean unrouted board and fails on THT overlap."""
        build_script = r"""
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "po.kicad_sch"
pro_path = workdir / "po.kicad_pro"
clean_pcb = workdir / "po_clean.kicad_pcb"
overlap_pcb = workdir / "po_overlap.kicad_pcb"

sch_text = '''(kicad_sch
  (version 20250114)
  (generator "eeschema")
  (generator_version "10.0")
  (uuid "11111111-1111-4111-8111-111111111111")
  (paper "A4")
  (lib_symbols
    (symbol "Synth:HDR2"
      (in_bom yes) (on_board yes)
      (property "Reference" "J" (at 0 0 0) (effects (font (size 1.27 1.27))))
      (property "Value" "HDR2" (at 0 -2.54 0) (effects (font (size 1.27 1.27))))
      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "HDR2_1_1"
        (pin passive line (at -5.08 -1.27 0) (length 2.54) (name "1" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at -5.08 1.27 0) (length 2.54) (name "2" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
      )
    )
  )
  (symbol (lib_id "Synth:HDR2") (at 50.8 50.8 0) (unit 1) (in_bom yes) (on_board yes)
    (uuid "22222222-2222-4222-8222-222222222221")
    (property "Reference" "J1" (at 50.8 45.72 0) (effects (font (size 1.27 1.27))))
    (property "Value" "HDR2" (at 50.8 55.88 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical" (at 50.8 50.8 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "~" (at 50.8 50.8 0) (effects (font (size 1.27 1.27)) hide))
    (pin "1" (uuid "22222222-2222-4222-8222-222222222211"))
    (pin "2" (uuid "22222222-2222-4222-8222-222222222212"))
    (instances (project "po" (path "/11111111-1111-4111-8111-111111111111" (reference "J1") (unit 1))))
  )
  (symbol (lib_id "Synth:HDR2") (at 81.28 50.8 0) (unit 1) (in_bom yes) (on_board yes)
    (uuid "22222222-2222-4222-8222-222222222222")
    (property "Reference" "J2" (at 81.28 45.72 0) (effects (font (size 1.27 1.27))))
    (property "Value" "HDR2" (at 81.28 55.88 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical" (at 81.28 50.8 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "~" (at 81.28 50.8 0) (effects (font (size 1.27 1.27)) hide))
    (pin "1" (uuid "22222222-2222-4222-8222-222222222223"))
    (pin "2" (uuid "22222222-2222-4222-8222-222222222224"))
    (instances (project "po" (path "/11111111-1111-4111-8111-111111111111" (reference "J2") (unit 1))))
  )
  (label "SIG" (at 45.72 49.53 0) (effects (font (size 1.27 1.27))))
  (label "GND" (at 45.72 52.07 0) (effects (font (size 1.27 1.27))))
  (label "SIG" (at 76.2 49.53 0) (effects (font (size 1.27 1.27))))
  (label "GND" (at 76.2 52.07 0) (effects (font (size 1.27 1.27))))
)
'''
sch_path.write_text(sch_text, encoding="utf-8")

def make_board(out_pcb, j2_x, j2_y):
    b = pb.PcbBuilder(
        out_pcb,
        sch_path=sch_path,
        pro_path=pro_path,
        fab_preset="jlcpcb-2layer-std",
        create_new=True,
        seed_pro=True,
    )
    b.set_board_outline(100.0, 100.0, 40.0, 30.0)
    b.place_from_schematic("J1", 112.0, 114.0, rot_deg=0.0, side="F")
    b.place_from_schematic("J2", j2_x, j2_y, rot_deg=0.0, side="F")
    b.place_board_label("POTest", "Rev 1.0", "2026-12-22", layer="B.SilkS")
    b.save()

# Clean unrouted board: J1 and J2 well separated
make_board(clean_pcb, 128.0, 114.0)
# Overlapping THT mounting-tab / pad collision board: J2 placed 0.8 mm from J1
make_board(overlap_pcb, 112.8, 114.0)
"""
        with tempfile.TemporaryDirectory(prefix="test_pcb_po_t2_") as td:
            workdir = Path(td)
            script_path = workdir / "build_po.py"
            script_path.write_text(build_script, encoding="utf-8")

            build_res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                build_res.returncode,
                0,
                f"Placement-only test builder failed:\nSTDOUT:\n{build_res.stdout}\nSTDERR:\n{build_res.stderr}",
            )

            pcb_check_script = _SKILL_DIR / "scripts" / "pcb_check.py"

            # 1. Clean unrouted board MUST pass --placement-only with unconnected_count > 0
            clean_proc = subprocess.run(
                [
                    sys.executable,
                    str(pcb_check_script),
                    str(workdir / "po_clean.kicad_pcb"),
                    "--placement-only",
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                clean_proc.returncode,
                0,
                f"Clean unrouted board failed --placement-only:\nSTDOUT:\n{clean_proc.stdout}\nSTDERR:\n{clean_proc.stderr}",
            )
            clean_data = json.loads(clean_proc.stdout)
            self.assertTrue(clean_data["passed"])
            self.assertTrue(clean_data["placement_only"])
            self.assertGreater(clean_data["unconnected_count"], 0)
            self.assertTrue(Path(clean_data["renders"]["top"]).is_file())
            self.assertTrue(Path(clean_data["renders"]["bottom"]).is_file())

            # 2. Overlapping THT board MUST fail --placement-only with DRC errors
            overlap_proc = subprocess.run(
                [
                    sys.executable,
                    str(pcb_check_script),
                    str(workdir / "po_overlap.kicad_pcb"),
                    "--placement-only",
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(
                overlap_proc.returncode,
                0,
                f"Overlapping THT board unexpectedly passed --placement-only:\n{overlap_proc.stdout}",
            )
            overlap_data = json.loads(overlap_proc.stdout)
            self.assertFalse(overlap_data["passed"])
            self.assertGreater(len(overlap_data["drc"]["errors"]), 0)

    def test_soic14_gnd_pour_zero_starved_thermal_drc(self) -> None:
        """Cycle 4 §2.2: GND pour over 1.27 mm-pitch SOIC-14 produces 0 starved_thermal DRC errors."""
        build_script = r"""
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import kicad_pcb_builder as pb
import pcb_router as pr

workdir = Path(sys.argv[3])
sch_path = workdir / "soic14.kicad_sch"
pro_path = workdir / "soic14.kicad_pro"
pcb_path = workdir / "soic14.kicad_pcb"

pins_sexp = []
for i in range(1, 8):
    y = round(10.16 - (i - 1) * 2.54, 2)
    pins_sexp.append(
        f'        (pin passive line (at -5.08 {y} 0) (length 2.54) '
        f'(name "P{i}" (effects (font (size 1.27 1.27)))) '
        f'(number "{i}" (effects (font (size 1.27 1.27)))))'
    )
for i in range(8, 15):
    y = round(-5.08 + (i - 8) * 2.54, 2)
    pins_sexp.append(
        f'        (pin passive line (at 5.08 {y} 180) (length 2.54) '
        f'(name "P{i}" (effects (font (size 1.27 1.27)))) '
        f'(number "{i}" (effects (font (size 1.27 1.27)))))'
    )

# Connect pin 4 and pin 11 to GND, and pin 1 to pin 2 via R1 so there is a routed net + GND pour
sch_text = f'''(kicad_sch
  (version 20250114)
  (generator "eeschema")
  (generator_version "10.0")
  (uuid "11111111-1111-4111-8111-111111111111")
  (paper "A4")
  (lib_symbols
    (symbol "Synth:IC14"
      (in_bom yes) (on_board yes)
      (property "Reference" "U" (at 0 12.7 0) (effects (font (size 1.27 1.27))))
      (property "Value" "TL074" (at 0 -12.7 0) (effects (font (size 1.27 1.27))))
      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "IC14_1_1"
{chr(10).join(pins_sexp)}
      )
    )
    (symbol "Device:R"
      (in_bom yes) (on_board yes)
      (property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
      (property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
      )
    )
  )
  (symbol (lib_id "Synth:IC14") (at 76.2 76.2 0) (unit 1) (in_bom yes) (on_board yes)
    (uuid "22222222-2222-4222-8222-222222222201")
    (property "Reference" "U1" (at 76.2 60.96 0) (effects (font (size 1.27 1.27))))
    (property "Value" "TL074" (at 76.2 91.44 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm" (at 76.2 76.2 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "~" (at 76.2 76.2 0) (effects (font (size 1.27 1.27)) hide))
    (instances (project "soic14" (path "/11111111-1111-4111-8111-111111111111" (reference "U1") (unit 1))))
  )
  (symbol (lib_id "Device:R") (at 101.6 76.2 0) (unit 1) (in_bom yes) (on_board yes)
    (uuid "22222222-2222-4222-8222-222222222202")
    (property "Reference" "R1" (at 104.14 74.93 0) (effects (font (size 1.27 1.27))))
    (property "Value" "10k" (at 104.14 77.47 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 101.6 76.2 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "~" (at 101.6 76.2 0) (effects (font (size 1.27 1.27)) hide))
    (instances (project "soic14" (path "/11111111-1111-4111-8111-111111111111" (reference "R1") (unit 1))))
  )
  (label "SIG1" (at 71.12 66.04 0) (effects (font (size 1.27 1.27))))
  (label "GND" (at 71.12 73.66 0) (effects (font (size 1.27 1.27))))
  (label "GND" (at 81.28 73.66 0) (effects (font (size 1.27 1.27))))
  (label "SIG1" (at 101.6 72.39 0) (effects (font (size 1.27 1.27))))
  (label "GND" (at 101.6 80.01 0) (effects (font (size 1.27 1.27))))
)
'''
sch_path.write_text(sch_text, encoding="utf-8")

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 35.0, 28.0)
builder.place_from_schematic("U1", 115.0, 114.0, rot_deg=0.0, side="F")
builder.place_from_schematic("R1", 125.0, 114.0, rot_deg=0.0, side="F")
builder.place_board_label("SOIC14Test", "Rev 1.0", "2026-12-22", layer="B.SilkS")

res = pr.route_board(
    builder.board,
    builder.rules,
    pour_layers=("F.Cu", "B.Cu"),
    commit=True,
    add_pour_zones=True,
    refill=True,
)
builder.save()
print(json.dumps({"success": res.success, "unrouted": res.unrouted_nets}))
"""
        with tempfile.TemporaryDirectory(prefix="test_soic14_thermal_") as td:
            workdir = Path(td)
            script_path = workdir / "build_soic14.py"
            script_path.write_text(build_script, encoding="utf-8")

            build_res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                build_res.returncode,
                0,
                f"SOIC-14 build/route failed:\nSTDOUT:\n{build_res.stdout}\nSTDERR:\n{build_res.stderr}",
            )
            route_info = json.loads(build_res.stdout.strip().splitlines()[-1])
            self.assertTrue(route_info["success"], route_info)

            drc_json = workdir / "drc.json"
            kicad_cli = toolchain.find_kicad_cli()
            subprocess.run(
                [
                    str(kicad_cli),
                    "pcb",
                    "drc",
                    "--refill-zones",
                    "--severity-all",
                    "--format",
                    "json",
                    "--output",
                    str(drc_json),
                    str(workdir / "soic14.kicad_pcb"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertTrue(drc_json.is_file())
            drc = json.loads(drc_json.read_text(encoding="utf-8"))
            starved = [
                v
                for v in drc.get("violations", [])
                if v.get("type") == "starved_thermal"
            ]
            self.assertEqual(
                starved, [], f"Expected 0 starved_thermal violations, got: {starved}"
            )
            errors = [
                v for v in drc.get("violations", []) if v.get("severity") == "error"
            ]
            self.assertEqual(errors, [], f"Expected 0 DRC errors, got: {errors}")

    def test_place_silkscreen_labels_avoids_pcb_shape_zero_silk_overlap_strict(
        self,
    ) -> None:
        """Cycle 4 §2.3: place_silkscreen_labels avoids PCB_SHAPE strokes and passes --placement-only --strict."""
        build_script = r"""
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "synth.kicad_sch"
pro_path = workdir / "synth.kicad_pro"
pcb_path = workdir / "silk_tight.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
builder.set_board_outline(100.0, 100.0, 40.0, 30.0)
builder.place_from_schematic("U1", 118.0, 115.0, rot_deg=0.0, side="F")
builder.place_decoupling("C1", "U1", "8", offset_mm=(2.2, -1.5), rot_deg=0.0, side="F")
builder.place_from_schematic("R1", 112.0, 115.0, rot_deg=0.0, side="F")

# Add a board-level F.SilkS graphic line directly north of R1 to ensure board drawings are avoided
line = pcbnew.PCB_SHAPE(builder.board)
line.SetShape(pcbnew.SHAPE_T_SEGMENT)
line.SetLayer(pcbnew.F_SilkS)
line.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(110.0), pcbnew.FromMM(113.2)))
line.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(114.0), pcbnew.FromMM(113.2)))
line.SetWidth(pcbnew.FromMM(0.15))
builder.board.Add(line)

builder.place_fiducials(side="F", count=3)
builder.place_board_label("SilkTest", "Rev 1.0", "2026-12-22", layer="B.SilkS")
builder.place_silkscreen_labels(side="F")
builder.save()
"""
        with tempfile.TemporaryDirectory(prefix="test_silk_t2_") as td:
            workdir = Path(td)
            (workdir / "synth.kicad_sch").write_text(_SYNTHETIC_SCH, encoding="utf-8")
            script_path = workdir / "build_silk.py"
            script_path.write_text(build_script, encoding="utf-8")

            build_res = toolchain.run_kicad_python(
                script_path,
                [_AGENTS_LIB, _SKILL_SCRIPTS, str(workdir)],
                check=False,
            )
            self.assertEqual(
                build_res.returncode,
                0,
                f"Silk test build failed:\nSTDOUT:\n{build_res.stdout}\nSTDERR:\n{build_res.stderr}",
            )

            pcb_check_script = _SKILL_DIR / "scripts" / "pcb_check.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(pcb_check_script),
                    str(workdir / "silk_tight.kicad_pcb"),
                    "--placement-only",
                    "--strict",
                    "--fab-preset",
                    "jlcpcb-2layer-std",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"pcb_check.py --placement-only --strict failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            report = json.loads(proc.stdout)
            self.assertTrue(report["passed"], report)
            self.assertEqual(
                report["drc"]["board_warning_count"], 0, report["drc"]["board_warnings"]
            )
            silk_overlaps = [
                w
                for w in report["drc"]["board_warnings"]
                if w.get("type") == "silk_overlap"
            ]
            self.assertEqual(silk_overlaps, [])


if __name__ == "__main__":
    unittest.main()
