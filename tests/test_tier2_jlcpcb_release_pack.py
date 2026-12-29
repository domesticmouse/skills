"""Tier 2 live end-to-end offline packaging tests for jlcpcb-release-pack."""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_AGENTS_LIB = str(
    _REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
_SKILL_DIR = _REPO_ROOT / "packs" / "hardware" / "skills" / "jlcpcb-release-pack"
_PCB_SKILL_SCRIPTS = str(
    _REPO_ROOT / "packs" / "hardware" / "skills" / "kicad-pcb-layout" / "scripts"
)

if _AGENTS_LIB not in sys.path:
    sys.path.insert(0, _AGENTS_LIB)

from kicad_hw import toolchain


def _has_python310() -> bool:
    if tuple(sys.version_info[:2]) >= (3, 10):
        return True
    for name in ("python3", "python3.13", "python3.12", "python3.11", "python3.10"):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            proc = subprocess.run(
                [
                    exe,
                    "-c",
                    "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)",
                ],
                check=False,
                capture_output=True,
                timeout=5,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


_HAS_KICAD_HAPPY = (
    toolchain.find_kicad_happy_script("kicad", "analyze_pcb.py") is not None
    and toolchain.find_kicad_happy_script("jlcpcb", "translate_bom_pnp.py") is not None
)

_HAS_LIVE_TOOLCHAIN = (
    toolchain.find_kicad_cli() is not None
    and toolchain.find_kicad_python() is not None
    and _has_python310()
    and _HAS_KICAD_HAPPY
)

# Clean synthetic schematic: U1 (SOIC-8), C1 (0603 bypass cap), R1 (0603), J1 (THT 1x2 header)
# All components have MPN, Manufacturer, LCSC, JLCPCB_Class, and valid power/signal connections.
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
				(pin passive line (at 0 5.08 270) (length 2.54) (name "VCC" (effects (font (size 1.27 1.27)))) (number "8" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 0 -5.08 90) (length 2.54) (name "GND" (effects (font (size 1.27 1.27)))) (number "4" (effects (font (size 1.27 1.27)))))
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
		(instances (project "synthrel" (path "/11111111-1111-4111-8111-111111111111" (reference "U1") (unit 1))))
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
		(instances (project "synthrel" (path "/11111111-1111-4111-8111-111111111111" (reference "C1") (unit 1))))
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
		(instances (project "synthrel" (path "/11111111-1111-4111-8111-111111111111" (reference "R1") (unit 1))))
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
sch_path = workdir / "synthrel.kicad_sch"
pro_path = workdir / "synthrel.kicad_pro"
pcb_path = workdir / "synthrel.kicad_pcb"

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

# Board-only mounting hole
builder.place_board_only("H1", "MountingHole:MountingHole_3.2mm_M3", 134.0, 124.0, side="F")

# Fanout U1 pad 4 (GND)
obstacles = pb.get_keepout_obstacles(builder.board, edge_margin_mm=0.30)
pad4 = u1.FindPadByNumber("4")
pb.fanout_pad(builder.board, pad4, builder.rules, obstacles, add_to_board=True)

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

# Connect /GND via F.Cu + B.Cu copper pours
builder.add_copper_zone("/GND", "F.Cu")
builder.add_copper_zone("/GND", "B.Cu")

# 3 asymmetric fiducials + silkscreen board name & revision
builder.place_fiducials(side="auto", count=3)
builder.place_board_label("SynthRel", "Rev 1.0", "2026-12-21", layer="B.SilkS")

builder.refill_zones()
builder.save()
print("BUILD_OK")
"""


@unittest.skipUnless(
    _HAS_LIVE_TOOLCHAIN, "Requires kicad-cli, KICAD_PYTHON, and Python 3.10+"
)
class TestReleasePackEndToEnd(unittest.TestCase):
    """Live offline end-to-end packaging tests on a clean synthetic board."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="test_jlc_rel_")
        cls.workdir = Path(cls._tmpdir.name)
        cls.sch_path = cls.workdir / "synthrel.kicad_sch"
        cls.pcb_path = cls.workdir / "synthrel.kicad_pcb"
        cls.sch_path.write_text(_SYNTHETIC_SCH, encoding="utf-8")

        build_script = cls.workdir / "build_board.py"
        build_script.write_text(_BUILD_SCRIPT, encoding="utf-8")
        res = toolchain.run_kicad_python(
            build_script,
            [_AGENTS_LIB, _PCB_SKILL_SCRIPTS, str(cls.workdir)],
            check=True,
        )
        assert "BUILD_OK" in res.stdout, res.stdout + res.stderr

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _run_release_pack(self, *extra_args: str) -> subprocess.CompletedProcess[str]:
        script = _SKILL_DIR / "scripts" / "release_pack.py"
        return subprocess.run(
            [sys.executable, str(script), str(self.pcb_path), *extra_args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_fail_closed_withholds_uploads_when_pending_visual_qa(self) -> None:
        out_dir = self.workdir / "out_pending"
        proc = self._run_release_pack("--out-dir", str(out_dir))
        self.assertNotEqual(
            proc.returncode, 0, f"Expected non-zero exit:\n{proc.stdout}\n{proc.stderr}"
        )

        report_json = out_dir / "fab-gate-report.json"
        report_md = out_dir / "fab-gate-report.md"
        self.assertTrue(report_json.is_file())
        self.assertTrue(report_md.is_file())
        self.assertTrue((out_dir / "_raw").is_dir())

        data = json.loads(report_json.read_text(encoding="utf-8"))
        self.assertFalse(data["fab_ready"])
        self.assertEqual(
            data["groups"]["group5_visual_qa"]["code"], "PENDING_VISUAL_QA"
        )
        # Groups 1-4 should have run to completion
        for g in (
            "group1_kicad_erc_drc",
            "group2_dfm_lint",
            "group3_kicad_happy",
            "group4_assembly",
        ):
            self.assertEqual(
                data["groups"][g]["status"], "pass", f"{g} failed: {data['groups'][g]}"
            )

        # Top-level upload files MUST be withheld
        self.assertFalse((out_dir / "synthrel-gerbers.zip").exists())
        self.assertFalse((out_dir / "synthrel-jlc-bom.csv").exists())
        self.assertFalse((out_dir / "synthrel-jlc-cpl.csv").exists())

    def test_allow_draft_emits_draft_prefixed_files(self) -> None:
        out_dir = self.workdir / "out_draft"
        proc = self._run_release_pack("--out-dir", str(out_dir), "--allow-draft")
        self.assertNotEqual(proc.returncode, 0)

        data = json.loads(
            (out_dir / "fab-gate-report.json").read_text(encoding="utf-8")
        )
        self.assertFalse(data["fab_ready"])

        # DRAFT- prefixed files exist, clean upload files do not
        self.assertTrue((out_dir / "DRAFT-synthrel-gerbers.zip").is_file())
        self.assertTrue((out_dir / "DRAFT-synthrel-jlc-bom.csv").is_file())
        self.assertTrue((out_dir / "DRAFT-synthrel-jlc-cpl.csv").is_file())
        self.assertFalse((out_dir / "synthrel-gerbers.zip").exists())

    def test_passing_all_5_groups_emits_clean_drag_and_drop_bundle(self) -> None:
        out_dir = self.workdir / "out_pass"
        proc = self._run_release_pack(
            "--out-dir",
            str(out_dir),
            "--visual-qa-passed",
            "--strict",
            "--rev",
            "1",
        )
        self.assertEqual(
            proc.returncode, 0, f"Expected exit 0:\n{proc.stdout}\n{proc.stderr}"
        )

        data = json.loads(
            (out_dir / "fab-gate-report.json").read_text(encoding="utf-8")
        )
        self.assertTrue(data["fab_ready"])
        for gname, gval in data["groups"].items():
            self.assertEqual(gval["status"], "pass", f"{gname}: {gval}")

        # Clean top-level upload files
        gerber_zip = out_dir / "synthrel-gerbers.zip"
        bom_csv = out_dir / "synthrel-jlc-bom.csv"
        cpl_csv = out_dir / "synthrel-jlc-cpl.csv"
        report_md = out_dir / "fab-gate-report.md"

        self.assertTrue(gerber_zip.is_file())
        self.assertTrue(bom_csv.is_file())
        self.assertTrue(cpl_csv.is_file())
        self.assertTrue(report_md.is_file())

        # Verify gerber zip contains gerbers + drill files
        with zipfile.ZipFile(gerber_zip, "r") as zf:
            names = zf.namelist()
            self.assertTrue(any(n.endswith((".gbr", ".gtl")) for n in names), names)
            self.assertTrue(any(n.endswith(".drl") for n in names), names)

        # Verify BOM & CPL have 1:1 parity on U1, C1, R1 (and NOT H1 or FID*)
        with bom_csv.open("r", encoding="utf-8") as f:
            bom_rows = list(csv.DictReader(f))
        bom_refs: set[str] = set()
        for row in bom_rows:
            for tok in row["Designator"].replace(",", " ").split():
                if tok:
                    bom_refs.add(tok)
        self.assertEqual(bom_refs, {"U1", "C1", "R1"})

        with cpl_csv.open("r", encoding="utf-8") as f:
            cpl_rows = list(csv.DictReader(f))
        cpl_by_ref = {r["Designator"]: r for r in cpl_rows}
        self.assertEqual(set(cpl_by_ref.keys()), {"U1", "C1", "R1"})
        # U1 is SOIC-8 at 0 deg on F.Cu -> Tier 2 offset 270 -> JLCPCB rotation 270
        self.assertEqual(float(cpl_by_ref["U1"]["Rotation"]), 270.0)

        # Report Markdown includes rotation audit table
        md_text = report_md.read_text(encoding="utf-8")
        self.assertIn("Rotation Audit", md_text)
        self.assertIn("U1", md_text)

    def test_bare_pcb_mode_skips_bom_cpl(self) -> None:
        out_dir = self.workdir / "out_bare"
        proc = self._run_release_pack(
            "--out-dir",
            str(out_dir),
            "--assembly",
            "bare-pcb",
            "--visual-qa-passed",
        )
        self.assertEqual(
            proc.returncode, 0, f"Expected exit 0:\n{proc.stdout}\n{proc.stderr}"
        )
        data = json.loads(
            (out_dir / "fab-gate-report.json").read_text(encoding="utf-8")
        )
        self.assertTrue(data["fab_ready"])
        self.assertEqual(data["groups"]["group4_assembly"]["status"], "skipped")
        self.assertTrue((out_dir / "synthrel-gerbers.zip").is_file())
        self.assertFalse((out_dir / "synthrel-jlc-bom.csv").exists())
        self.assertFalse((out_dir / "synthrel-jlc-cpl.csv").exists())


_EURORACK_4HP_SCH = """(kicad_sch
	(version 20250114)
	(generator "eeschema")
	(generator_version "10.0")
	(uuid "aaaa1111-1111-4111-8111-111111111111")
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
		(symbol "Synth:AudioJack2"
			(exclude_from_sim no)
			(in_bom yes)
			(on_board yes)
			(property "Reference" "J" (at 0 5.08 0) (effects (font (size 1.27 1.27))))
			(property "Value" "AudioJack2" (at 0 -5.08 0) (effects (font (size 1.27 1.27))))
			(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(symbol "AudioJack2_1_1"
				(pin passive line (at -5.08 2.54 0) (length 2.54) (name "T" (effects (font (size 1.27 1.27)))) (number "T" (effects (font (size 1.27 1.27)))))
				(pin passive line (at -5.08 -2.54 0) (length 2.54) (name "S" (effects (font (size 1.27 1.27)))) (number "S" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 5.08 2.54 180) (length 2.54) (name "TN" (effects (font (size 1.27 1.27)))) (number "TN" (effects (font (size 1.27 1.27)))))
			)
		)
	)
	(symbol (lib_id "Synth:AudioJack2") (at 101.6 101.6 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "aaaa2222-2222-4222-8222-222222222221")
		(property "Reference" "J1" (at 101.6 93.98 0) (effects (font (size 1.27 1.27))))
		(property "Value" "WQP-PJ398SM" (at 101.6 109.22 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "MPN" "WQP-PJ398SM" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Manufacturer" "QingPu" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "LCSC" "C381082" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "JLCPCB_Class" "extended" (at 101.6 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "euro4hp" (path "/aaaa1111-1111-4111-8111-111111111111" (reference "J1") (unit 1))))
	)
	(symbol (lib_id "Synth:AudioJack2") (at 127.0 101.6 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "aaaa2222-2222-4222-8222-222222222222")
		(property "Reference" "J2" (at 127.0 93.98 0) (effects (font (size 1.27 1.27))))
		(property "Value" "WQP-PJ398SM" (at 127.0 109.22 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles" (at 127.0 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at 127.0 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "MPN" "WQP-PJ398SM" (at 127.0 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Manufacturer" "QingPu" (at 127.0 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "LCSC" "C381082" (at 127.0 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "JLCPCB_Class" "extended" (at 127.0 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "euro4hp" (path "/aaaa1111-1111-4111-8111-111111111111" (reference "J2") (unit 1))))
	)
	(symbol (lib_id "Device:R") (at 114.3 101.6 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "aaaa3333-3333-4333-8333-333333333333")
		(property "Reference" "R1" (at 116.84 100.33 0) (effects (font (size 1.27 1.27))))
		(property "Value" "10k" (at 116.84 102.87 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Datasheet" "~" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "MPN" "RC0603FR-0710KL" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "Manufacturer" "YAGEO" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "LCSC" "C25804" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(property "JLCPCB_Class" "basic" (at 114.3 101.6 0) (effects (font (size 1.27 1.27)) (hide yes)))
		(instances (project "euro4hp" (path "/aaaa1111-1111-4111-8111-111111111111" (reference "R1") (unit 1))))
	)
	(wire (pts (xy 96.52 99.06) (xy 114.3 99.06)) (stroke (width 0) (type default)) (uuid "aaaa4444-4444-4444-8444-444444444441"))
	(wire (pts (xy 114.3 97.79) (xy 114.3 99.06)) (stroke (width 0) (type default)) (uuid "aaaa4444-4444-4444-8444-444444444442"))
	(wire (pts (xy 114.3 105.41) (xy 114.3 106.68)) (stroke (width 0) (type default)) (uuid "aaaa4444-4444-4444-8444-444444444443"))
	(wire (pts (xy 114.3 106.68) (xy 121.92 106.68)) (stroke (width 0) (type default)) (uuid "aaaa4444-4444-4444-8444-444444444444"))
	(wire (pts (xy 121.92 106.68) (xy 121.92 99.06)) (stroke (width 0) (type default)) (uuid "aaaa4444-4444-4444-8444-444444444445"))
	(wire (pts (xy 96.52 104.14) (xy 121.92 104.14)) (stroke (width 0) (type default)) (uuid "aaaa4444-4444-4444-8444-444444444446"))
	(no_connect (at 106.68 99.06) (uuid "aaaa5555-5555-4555-8555-555555555551"))
	(no_connect (at 132.08 99.06) (uuid "aaaa5555-5555-4555-8555-555555555552"))
	(label "SIG_IN" (at 105.41 99.06 0) (effects (font (size 1.27 1.27))))
	(label "SIG_OUT" (at 118.11 106.68 0) (effects (font (size 1.27 1.27))))
	(label "GND" (at 109.22 104.14 0) (effects (font (size 1.27 1.27))))
)
"""

_EURORACK_4HP_BUILD_SCRIPT = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])  # .agents/lib
sys.path.insert(0, sys.argv[2])  # .agents/skills/kicad-pcb-layout/scripts

import pcbnew
import kicad_pcb_builder as pb

workdir = Path(sys.argv[3])
sch_path = workdir / "euro4hp.kicad_sch"
pro_path = workdir / "euro4hp.kicad_pro"
pcb_path = workdir / "euro4hp.kicad_pcb"

builder = pb.PcbBuilder(
    pcb_path,
    sch_path=sch_path,
    pro_path=pro_path,
    fab_preset="jlcpcb-2layer-std",
    create_new=True,
    seed_pro=True,
)
# 4 HP Eurorack PCB: 19.8 mm wide x 60.0 mm tall
builder.set_board_outline(100.0, 100.0, 19.8, 60.0)

# 2-wide WQP-PJ398SM jacks at 9.8 mm horizontal pitch:
# J1 at x=104.9 (left Fab=100.4 >= 100.0, left CrtYd=99.9 < 100.5 -> PM-002 advisory)
# J2 at x=114.7 (right Fab=119.2 <= 119.8, right CrtYd=119.7 > 119.3 -> PM-002 advisory)
# Inter-jack CrtYd overlaps by 0.2 mm -> DRC courtyards_overlap; Fab air gap = 0.80 mm >= 0.20 mm!
j1 = builder.place_from_schematic("J1", 104.9, 120.0, rot_deg=0.0, side="F")
j2 = builder.place_from_schematic("J2", 114.7, 120.0, rot_deg=0.0, side="F")
r1 = builder.place_from_schematic("R1", 109.9, 138.0, rot_deg=0.0, side="B")

# Route /SIG_IN (J1.T -> R1.1) on B.Cu
p_j1_t = j1.FindPadByNumber("T").GetPosition()
p_r1_1 = r1.FindPadByNumber("1").GetPosition()
builder.add_track(
    (pcbnew.ToMM(p_j1_t.x), pcbnew.ToMM(p_j1_t.y)),
    (pcbnew.ToMM(p_r1_1.x), pcbnew.ToMM(p_r1_1.y)),
    "/SIG_IN",
    layer="B.Cu",
)

# Route /SIG_OUT (J2.T -> R1.2) on B.Cu
p_j2_t = j2.FindPadByNumber("T").GetPosition()
p_r1_2 = r1.FindPadByNumber("2").GetPosition()
builder.add_track(
    (pcbnew.ToMM(p_j2_t.x), pcbnew.ToMM(p_j2_t.y)),
    (pcbnew.ToMM(p_r1_2.x), pcbnew.ToMM(p_r1_2.y)),
    "/SIG_OUT",
    layer="B.Cu",
)

# Connect /GND via F.Cu + B.Cu copper pours
builder.add_copper_zone("/GND", "F.Cu")
builder.add_copper_zone("/GND", "B.Cu")

# 3 asymmetric fiducials on B.Cu (SMD side) + silkscreen rev label
builder.place_fiducials(side="auto", count=3)
builder.place_board_label("Euro4HP", "Rev 1.0", "2026-12-22", layer="B.SilkS")

builder.refill_zones()
builder.save()
print("BUILD_4HP_OK")
"""


@unittest.skipUnless(
    _HAS_LIVE_TOOLCHAIN, "Requires kicad-cli, KICAD_PYTHON, and Python 3.10+"
)
class TestEurorack4HpMechanicalAnchorFabGate(unittest.TestCase):
    """Tier 2 end-to-end Fab Gate test for 4 HP 2-wide WQP-PJ398SM Mechanical Anchors."""

    def test_4hp_2wide_jacks_pass_fab_gate_without_allow_draft(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test_euro4hp_gate_") as td:
            workdir = Path(td)
            sch_path = workdir / "euro4hp.kicad_sch"
            pcb_path = workdir / "euro4hp.kicad_pcb"
            sch_path.write_text(_EURORACK_4HP_SCH, encoding="utf-8")

            build_script = workdir / "build_4hp.py"
            build_script.write_text(_EURORACK_4HP_BUILD_SCRIPT, encoding="utf-8")
            res = toolchain.run_kicad_python(
                build_script,
                [_AGENTS_LIB, _PCB_SKILL_SCRIPTS, str(workdir)],
                check=True,
            )
            self.assertIn("BUILD_4HP_OK", res.stdout)

            out_dir = workdir / "fab_out"
            script = _SKILL_DIR / "scripts" / "release_pack.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    str(pcb_path),
                    "--out-dir",
                    str(out_dir),
                    "--visual-qa-passed",
                    "--strict",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Expected Fab Gate PASS without --allow-draft:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )

            report_json = json.loads(
                (out_dir / "fab-gate-report.json").read_text(encoding="utf-8")
            )
            self.assertTrue(report_json["fab_ready"], report_json["blocking_reasons"])

            # Group 1 must log courtyards_overlap as audited advisory (J1/J2, >= 0.20 mm Fab gap)
            g1 = report_json["groups"]["group1_kicad_erc_drc"]
            self.assertEqual(g1["status"], "pass")
            self.assertGreaterEqual(len(g1.get("advisories", [])), 1)
            self.assertTrue(
                any(
                    sorted(a.get("refs", [])) == ["J1", "J2"]
                    and a.get("fab_air_gap_mm", 0.0) >= 0.20
                    for a in g1["advisories"]
                ),
                g1["advisories"],
            )

            # Group 2 must log PM-002 verified Mechanical Anchor advisories (surviving --strict)
            g2 = report_json["groups"]["group2_dfm_lint"]
            self.assertEqual(g2["status"], "pass")
            self.assertGreaterEqual(len(g2.get("advisories", [])), 2)
            self.assertTrue(
                any("PM-002" in a for a in g2["advisories"]), g2["advisories"]
            )

            # Markdown report must log both DRC and DFM Mechanical Anchor advisories
            md_text = (out_dir / "fab-gate-report.md").read_text(encoding="utf-8")
            self.assertIn("## Mechanical Anchor Advisories", md_text)
            self.assertIn("courtyards_overlap", md_text)
            self.assertIn("PM-002", md_text)

            # Clean top-level upload files emitted (no DRAFT- prefix)
            self.assertTrue((out_dir / "euro4hp-gerbers.zip").is_file())
            self.assertTrue((out_dir / "euro4hp-jlc-bom.csv").is_file())
            self.assertTrue((out_dir / "euro4hp-jlc-cpl.csv").is_file())
            self.assertFalse((out_dir / "DRAFT-euro4hp-gerbers.zip").exists())


if __name__ == "__main__":
    unittest.main()
