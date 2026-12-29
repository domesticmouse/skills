"""Tier 1 pure-Python unit tests for kicad-visual-qa (no KiCad binaries required)."""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_AGENTS_LIB = str(
    _REPO_ROOT / "packs" / "hardware" / "skills" / "setup-hardware-skills" / "scripts"
)
_SKILL_SCRIPTS = str(
    _REPO_ROOT / "packs" / "hardware" / "skills" / "kicad-visual-qa" / "scripts"
)
for _p in (_AGENTS_LIB, _SKILL_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _make_synthetic_sch_with_stages() -> str:
    """A3 schematic with 2 stage rectangles, 1 tiny box, 1 full border, and dense symbols."""
    return """(kicad_sch
  (version 20250114)
  (paper "A3")
  (rectangle (start 20.0 20.0) (end 180.0 110.0))
  (text "Stage 1: Input Buffer" (at 24.0 24.0 0))
  (rectangle (start 200.0 20.0) (end 390.0 110.0))
  (text "Stage 2: Detector" (at 204.0 24.0 0))
  (rectangle (start 50.0 50.0) (end 60.0 55.0))
  (rectangle (start 2.0 2.0) (end 418.0 295.0))
  (symbol (lib_id "Connector:Conn_02x05") (at 300.0 210.0 0) (unit 1)
    (property "Reference" "J4" (at 300.0 200.0 0))
    (property "Value" "Eurorack_10pin" (at 300.0 220.0 0))
    (pin "1" (uuid "p1")) (pin "2" (uuid "p2")) (pin "3" (uuid "p3"))
    (pin "4" (uuid "p4")) (pin "5" (uuid "p5")) (pin "6" (uuid "p6"))
    (pin "7" (uuid "p7")) (pin "8" (uuid "p8")) (pin "9" (uuid "p9"))
    (pin "10" (uuid "p10"))
  )
  (symbol (lib_id "IC:QuadOpAmp") (at 100.0 60.0 0) (unit 1)
    (property "Reference" "U1" (at 100.0 50.0 0))
    (property "Value" "TL074" (at 100.0 70.0 0))
    (pin "1" (uuid "u1")) (pin "2" (uuid "u2")) (pin "3" (uuid "u3"))
    (pin "4" (uuid "u4")) (pin "5" (uuid "u5")) (pin "6" (uuid "u6"))
  )
  (symbol (lib_id "Device:R") (at 40.0 60.0 0) (unit 1)
    (property "Reference" "R1" (at 40.0 55.0 0))
    (property "Value" "10k" (at 40.0 65.0 0))
    (pin "1" (uuid "r1")) (pin "2" (uuid "r2"))
  )
)
"""


def _make_synthetic_sch_no_stages(paper: str) -> str:
    return f"""(kicad_sch
  (version 20250114)
  (paper "{paper}")
  (symbol (lib_id "Device:R") (at 50.0 50.0 0) (unit 1)
    (property "Reference" "R1" (at 50.0 45.0 0))
    (property "Value" "10k" (at 50.0 55.0 0))
    (pin "1" (uuid "r1")) (pin "2" (uuid "r2"))
  )
)
"""


def _make_synthetic_pcb() -> str:
    return """(kicad_pcb
  (version 20260206)
  (paper "A4")
  (gr_line (start 100.0 50.0) (end 120.0 50.0) (layer "Edge.Cuts"))
  (gr_line (start 120.0 50.0) (end 120.0 160.0) (layer "Edge.Cuts"))
  (gr_line (start 120.0 160.0) (end 100.0 160.0) (layer "Edge.Cuts"))
  (gr_line (start 100.0 160.0) (end 100.0 50.0) (layer "Edge.Cuts"))
  (footprint "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"
    (layer "F.Cu")
    (at 110.0 90.0 90)
    (property "Reference" "U1" (at 0 0 0))
    (pad "1" smd rect (at -2.5 -3.81) (size 1.5 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
    (pad "7" smd rect (at -2.5 3.81) (size 1.5 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
    (pad "8" smd rect (at 2.5 3.81) (size 1.5 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
    (pad "14" smd rect (at 2.5 -3.81) (size 1.5 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
  )
  (footprint "Connector:PinHeader_2x05"
    (layer "B.Cu")
    (at 110.0 140.0)
    (property "Reference" "J1" (at 0 0 0))
    (pad "1" thru_hole rect (at -1.27 -5.08) (size 1.7 1.7) (layers "*.Cu" "*.Mask"))
    (pad "10" thru_hole oval (at 1.27 5.08) (size 1.7 1.7) (layers "*.Cu" "*.Mask"))
  )
)
"""


class TestTier1VisualQA(unittest.TestCase):
    def test_paper_size_detection(self) -> None:
        import visual_qa
        from kicad_hw import sexp

        self.assertEqual(
            visual_qa.get_paper_size_mm(sexp.parse('(kicad_sch (paper "A4"))')),
            (297.0, 210.0),
        )
        self.assertEqual(
            visual_qa.get_paper_size_mm(sexp.parse('(kicad_sch (paper "A3"))')),
            (420.0, 297.0),
        )
        self.assertEqual(
            visual_qa.get_paper_size_mm(
                sexp.parse('(kicad_sch (paper "A4" portrait))')
            ),
            (210.0, 297.0),
        )
        self.assertEqual(
            visual_qa.get_paper_size_mm(
                sexp.parse('(kicad_sch (paper "User" 350 250))')
            ),
            (350.0, 250.0),
        )
        self.assertEqual(
            visual_qa.get_paper_size_mm(sexp.parse("(kicad_sch)")), (297.0, 210.0)
        )

    def test_mm_to_pixel_crop_front_and_mirrored(self) -> None:
        import visual_qa

        box = visual_qa.CropBox(
            name="board",
            kind="board",
            x1_mm=100.0,
            y1_mm=50.0,
            x2_mm=120.0,
            y2_mm=160.0,
            label="Board",
        )
        ox, oy, w, h = visual_qa.mm_to_pixel_crop(
            box, 297.0, 210.0, 2970, 2100, mirrored=False
        )
        self.assertEqual((ox, oy, w, h), (1000, 500, 200, 1100))

        mox, moy, mw, mh = visual_qa.mm_to_pixel_crop(
            box, 297.0, 210.0, 2970, 2100, mirrored=True
        )
        # Mirrored X: [297 - 120, 297 - 100] = [177, 197] -> offset_x=1770, w=200
        self.assertEqual((mox, moy, mw, mh), (1770, 500, 200, 1100))

    def test_sch_stage_rectangles_and_dense_pin_crops(self) -> None:
        import visual_qa
        from kicad_hw import sexp

        ast = sexp.parse(_make_synthetic_sch_with_stages())
        crops = visual_qa.extract_sch_crops(ast)

        stage_crops = [c for c in crops if c.kind == "stage"]
        dense_crops = [c for c in crops if c.kind == "dense_pin"]
        tile_crops = [c for c in crops if c.kind == "tile"]

        # Tiny decorative rect and full-sheet border must be excluded
        self.assertEqual(len(stage_crops), 2)
        self.assertEqual(stage_crops[0].name, "stage_01")
        self.assertLessEqual(stage_crops[0].x1_mm, 20.0)
        self.assertGreaterEqual(stage_crops[0].x2_mm, 180.0)
        self.assertEqual(stage_crops[1].name, "stage_02")

        # J4 (10 pins) and U1 (6 pins) must both get dense-pin crops; R1 (2 pins) must not
        dense_refs = {ref for c in dense_crops for ref in c.refs}
        self.assertEqual(dense_refs, {"J4", "U1"})

        # No fallback tiles when stage rectangles exist
        self.assertEqual(tile_crops, [])

    def test_sch_fallback_tile_grid_a4_and_a3(self) -> None:
        import visual_qa
        from kicad_hw import sexp

        a4_crops = visual_qa.extract_sch_crops(
            sexp.parse(_make_synthetic_sch_no_stages("A4"))
        )
        a4_tiles = [c for c in a4_crops if c.kind == "tile"]
        self.assertEqual(len(a4_tiles), 4)  # 2x2 for A4
        # Full sheet coverage with 10% overlap between adjacent columns
        self.assertAlmostEqual(min(t.x1_mm for t in a4_tiles), 0.0, places=3)
        self.assertAlmostEqual(max(t.x2_mm for t in a4_tiles), 297.0, places=3)
        r1c1 = next(t for t in a4_tiles if t.name == "tile_r1c1")
        r1c2 = next(t for t in a4_tiles if t.name == "tile_r1c2")
        overlap_x = r1c1.x2_mm - r1c2.x1_mm
        tile_w = r1c1.x2_mm - r1c1.x1_mm
        self.assertAlmostEqual(overlap_x / tile_w, 0.10, places=3)

        a3_crops = visual_qa.extract_sch_crops(
            sexp.parse(_make_synthetic_sch_no_stages("A3"))
        )
        a3_tiles = [c for c in a3_crops if c.kind == "tile"]
        self.assertEqual(len(a3_tiles), 6)  # 3x2 for A3
        self.assertAlmostEqual(max(t.x2_mm for t in a3_tiles), 420.0, places=3)
        self.assertAlmostEqual(max(t.y2_mm for t in a3_tiles), 297.0, places=3)

    def test_sch_ref_region_and_full_only_overrides(self) -> None:
        import visual_qa
        from kicad_hw import sexp

        ast = sexp.parse(_make_synthetic_sch_with_stages())

        self.assertEqual(visual_qa.extract_sch_crops(ast, full_only=True), [])

        ref_crops = visual_qa.extract_sch_crops(ast, refs=["J4", "U1"])
        self.assertEqual([c.name for c in ref_crops], ["ref_j4", "ref_u1"])
        self.assertEqual(ref_crops[0].kind, "ref")
        self.assertLess(ref_crops[0].x1_mm, 300.0)
        self.assertGreater(ref_crops[0].x2_mm, 300.0)

        with self.assertRaises(ValueError):
            visual_qa.extract_sch_crops(ast, refs=["NONEXISTENT"])

        reg_crops = visual_qa.extract_sch_crops(
            ast, regions=[(100.0, 80.0, 20.0, 10.0)]
        )
        self.assertEqual(len(reg_crops), 1)
        self.assertEqual(
            (
                reg_crops[0].x1_mm,
                reg_crops[0].y1_mm,
                reg_crops[0].x2_mm,
                reg_crops[0].y2_mm,
            ),
            (20.0, 10.0, 100.0, 80.0),
        )

    def test_pcb_board_bounds_and_zoom_ref_crops(self) -> None:
        import visual_qa
        from kicad_hw import sexp

        ast = sexp.parse(_make_synthetic_pcb())
        board_box = visual_qa.extract_pcb_board_bounds(ast, margin_mm=3.0)
        self.assertAlmostEqual(board_box.x1_mm, 97.0, places=2)
        self.assertAlmostEqual(board_box.y1_mm, 47.0, places=2)
        self.assertAlmostEqual(board_box.x2_mm, 123.0, places=2)
        self.assertAlmostEqual(board_box.y2_mm, 163.0, places=2)

        zooms = visual_qa.extract_pcb_ref_crops(ast, ["U1", "J1"], margin_mm=4.0)
        self.assertEqual(len(zooms), 2)
        u1, j1 = zooms
        self.assertEqual(u1.name, "zoom_u1")
        self.assertFalse(u1.mirrored)  # F.Cu
        # U1 is rotated 90 deg at (110, 90); local pads span x in [-3.25, 3.25], y in [-4.11, 4.11]
        # Rotated 90 deg -> world dx spans [-4.11, 4.11], dy spans [-3.25, 3.25]
        self.assertLess(u1.x1_mm, 106.0)
        self.assertGreater(u1.x2_mm, 114.0)

        self.assertEqual(j1.name, "zoom_j1")
        self.assertTrue(j1.mirrored)  # B.Cu
        self.assertLess(j1.y1_mm, 134.0)
        self.assertGreater(j1.y2_mm, 146.0)

        with self.assertRaises(ValueError):
            visual_qa.extract_pcb_ref_crops(ast, ["NO_SUCH_PART"])

    def test_cli_mode_autodetection_and_subcommands(self) -> None:
        import visual_qa

        a1 = visual_qa.parse_cli_args(["sch", "board.kicad_sch", "--ref", "J4,U1"])
        self.assertEqual(a1.mode, "sch")
        self.assertEqual(a1.refs, ["J4", "U1"])
        self.assertEqual(a1.out_dir, visual_qa.default_out_dir(Path("board.kicad_sch")))
        self.assertEqual(a1.out_dir.parent, Path("/tmp/kicad-visual-qa"))
        self.assertRegex(a1.out_dir.name, r"^board-[0-9a-f]{8}$")

        a2 = visual_qa.parse_cli_args(["board.kicad_sch", "--full-only"])
        self.assertEqual(a2.mode, "sch")
        self.assertTrue(a2.full_only)

        a3 = visual_qa.parse_cli_args(
            ["board.kicad_pcb", "--zoom-ref", "J1,U1", "--iso"]
        )
        self.assertEqual(a3.mode, "pcb")
        self.assertEqual(a3.zoom_refs, ["J1", "U1"])
        self.assertTrue(a3.iso)
        self.assertEqual(a3.quality, "high")

        a4 = visual_qa.parse_cli_args(
            ["pcb", "board.kicad_pcb", "--quality", "basic", "--out-dir", "/tmp/custom"]
        )
        self.assertEqual(a4.mode, "pcb")
        self.assertEqual(a4.quality, "basic")
        self.assertEqual(a4.out_dir, Path("/tmp/custom"))

    def test_default_out_dir_namespacing_and_stale_pruning(self) -> None:
        import visual_qa

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p1 = root / "proj_a" / "board.kicad_sch"
            p2 = root / "proj_b" / "board.kicad_sch"
            p1.parent.mkdir()
            p2.parent.mkdir()
            p1.write_text("(kicad_sch)\n", encoding="utf-8")
            p2.write_text("(kicad_sch)\n", encoding="utf-8")

            out1 = visual_qa.default_out_dir(p1)
            out2 = visual_qa.default_out_dir(p2)
            self.assertEqual(out1.parent, Path("/tmp/kicad-visual-qa"))
            self.assertRegex(out1.name, r"^board-[0-9a-f]{8}$")
            self.assertRegex(out2.name, r"^board-[0-9a-f]{8}$")
            self.assertNotEqual(out1, out2)

            prune_dir = root / "renders"
            prune_dir.mkdir()
            stale_png = prune_dir / "old_stage.png"
            stale_manifest = prune_dir / "manifest.json"
            keep_file = prune_dir / "readme.txt"
            stale_png.write_bytes(b"png")
            stale_manifest.write_text("{}", encoding="utf-8")
            keep_file.write_text("keep", encoding="utf-8")

            visual_qa._prune_stale_renders(prune_dir)
            self.assertFalse(stale_png.exists())
            self.assertFalse(stale_manifest.exists())
            self.assertTrue(keep_file.exists())

    def test_stage_crop_label_first_sorting_and_naming(self) -> None:
        import visual_qa
        from kicad_hw import sexp

        # Intentionally place Stage 1..6 out of spatial order and mix "Stage N:" and "N." styles.
        sch = """(kicad_sch
          (version 20250114)
          (paper "A3")
          (rectangle (start 220.0 15.0) (end 380.0 95.0))
          (text "Stage 5: Output Amp" (at 224.0 19.0 0))
          (rectangle (start 20.0 25.0) (end 180.0 105.0))
          (text "Stage 2: Rectifier" (at 24.0 29.0 0))
          (rectangle (start 220.0 115.0) (end 380.0 195.0))
          (text "6. Power Supply" (at 224.0 119.0 0))
          (rectangle (start 20.0 120.0) (end 180.0 200.0))
          (text "Stage 4: Slew Limiter" (at 24.0 124.0 0))
          (rectangle (start 220.0 210.0) (end 380.0 285.0))
          (text "Stage 3: Low-Pass Filter" (at 224.0 214.0 0))
          (rectangle (start 20.0 215.0) (end 180.0 285.0))
          (text "Stage 1: Input Buffer" (at 24.0 219.0 0))
        )
        """
        crops = [
            c for c in visual_qa.extract_sch_crops(sexp.parse(sch)) if c.kind == "stage"
        ]
        self.assertEqual(
            [c.name for c in crops],
            ["stage_01", "stage_02", "stage_03", "stage_04", "stage_05", "stage_06"],
        )
        self.assertTrue(crops[0].label.startswith("Stage 1"))
        self.assertTrue(crops[1].label.startswith("Stage 2"))
        self.assertTrue(crops[2].label.startswith("Stage 3"))
        self.assertTrue(crops[3].label.startswith("Stage 4"))
        self.assertTrue(crops[4].label.startswith("Stage 5"))
        self.assertTrue(crops[5].label.startswith("6. Power Supply"))

        # Unnumbered rectangles sort after numbered stages with non-colliding names.
        mixed_sch = """(kicad_sch
          (version 20250114)
          (paper "A3")
          (rectangle (start 20.0 20.0) (end 180.0 100.0))
          (text "Notes Block" (at 24.0 24.0 0))
          (rectangle (start 200.0 120.0) (end 380.0 200.0))
          (text "Stage 3: Detector" (at 204.0 124.0 0))
          (rectangle (start 20.0 120.0) (end 180.0 200.0))
          (text "Stage 1: Input" (at 24.0 124.0 0))
        )
        """
        mixed_crops = [
            c
            for c in visual_qa.extract_sch_crops(sexp.parse(mixed_sch))
            if c.kind == "stage"
        ]
        self.assertEqual(
            [c.name for c in mixed_crops], ["stage_01", "stage_03", "stage_02"]
        )
        self.assertEqual(mixed_crops[2].label, "Notes Block")

        # Duplicate explicit stage numbers fall back cleanly to sequential stage_01, stage_02.
        dup_sch = """(kicad_sch
          (version 20250114)
          (paper "A3")
          (rectangle (start 20.0 20.0) (end 180.0 100.0))
          (text "Stage 1: First" (at 24.0 24.0 0))
          (rectangle (start 200.0 20.0) (end 380.0 100.0))
          (text "Stage 1: Second" (at 204.0 24.0 0))
        )
        """
        dup_crops = [
            c
            for c in visual_qa.extract_sch_crops(sexp.parse(dup_sch))
            if c.kind == "stage"
        ]
        self.assertEqual([c.name for c in dup_crops], ["stage_01", "stage_02"])

    def test_skill_md_frontmatter_and_hygiene(self) -> None:
        skill_path = (
            _REPO_ROOT
            / "packs"
            / "hardware"
            / "skills"
            / "kicad-visual-qa"
            / "SKILL.md"
        )
        self.assertTrue(skill_path.is_file(), f"Missing {skill_path}")
        text = skill_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertGreaterEqual(len(lines), 50)
        self.assertLessEqual(len(lines), 150)

        # Locked YAML frontmatter
        m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(m, "Missing YAML frontmatter")
        fm = m.group(1)
        self.assertIn("name: kicad-visual-qa", fm)
        desc_match = re.search(r"description:\s*>-\s*\n((?:  .*\n?)+)", fm)
        self.assertIsNotNone(desc_match, "Expected folded description block")
        desc = " ".join(line.strip() for line in desc_match.group(1).splitlines())
        self.assertLessEqual(len(desc.split()), 45)
        for forbidden in ("do not", "don't", "never", "not for"):
            self.assertNotIn(forbidden, desc.lower())

        # No Related Skills table and no GLOSSARY _Avoid_ synonyms
        self.assertNotIn("## Related Skills", text)
        for avoid in (
            "render check",
            "screenshot review",
            "visual eyeball",
            "quick review",
            "lint pass",
        ):
            self.assertNotIn(avoid, text.lower())

        # Must include both checklists and two-tier cadence
        self.assertIn("Inner-Loop Check", text)
        self.assertIn("Design Review", text)
        self.assertIn("Fab Gate", text)
        self.assertIn("PWR_FLAG", text)
        self.assertIn("jlcpcb-release-pack", text)


if __name__ == "__main__":
    unittest.main()
