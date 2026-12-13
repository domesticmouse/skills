from __future__ import annotations

import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

try:
    import pcbnew

    HAS_PCBNEW = True
except ImportError:
    HAS_PCBNEW = False

ROOT = pathlib.Path(__file__).resolve().parent.parent
SILK_SCRIPT_DIR = ROOT / "packs/hardware/skills/kicad-silkscreen-markup/scripts"
if HAS_PCBNEW and str(SILK_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SILK_SCRIPT_DIR))


BASE_BOARD_PCB = """(kicad_pcb
\t(version 20260206)
\t(generator "pcbnew")
\t(generator_version "10.0")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(5 "F.SilkS" user "F.Silkscreen")
\t\t(7 "B.SilkS" user "B.Silkscreen")
\t\t(1 "F.Mask" user)
\t\t(3 "B.Mask" user)
\t\t(25 "Edge.Cuts" user)
\t\t(33 "B.Fab" user)
\t\t(35 "F.Fab" user)
\t)
\t(setup
\t\t(pad_to_mask_clearance 0)
\t\t(grid_origin 100 40)
\t\t(aux_axis_origin 100 40)
\t)
\t(net 0 "")
\t(gr_rect
\t\t(start 100 40)
\t\t(end 140 80)
\t\t(stroke (width 0.05) (type solid))
\t\t(fill no)
\t\t(layer "Edge.Cuts")
\t)
\t(gr_text "CUSTOM FAB NOTE"
\t\t(at 120 84 0)
\t\t(layer "B.Fab")
\t\t(effects (font (size 0.8 0.8) (thickness 0.15)) (justify mirror))
\t)
)"""


@unittest.skipUnless(HAS_PCBNEW, "requires KiCad pcbnew")
class SilkLayoutKicadTests(unittest.TestCase):
    def setUp(self) -> None:
        import silk_annotator as sa
        import silk_layout as sl

        self.sa = sa
        self.sl = sl

    def _add_test_resistor(
        self, board: pcbnew.BOARD, ref: str, x: float, y: float
    ) -> None:
        fp = pcbnew.FOOTPRINT(board)
        board.Add(fp)
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
        fp.SetReference(ref)
        fp.SetValue("10k")
        for idx, dx in enumerate((-0.8, 0.8), start=1):
            pad = pcbnew.PAD(fp)
            pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            pad.SetShape(pcbnew.PAD_SHAPE_RECT)
            pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.7), pcbnew.FromMM(0.8)))
            pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x + dx), pcbnew.FromMM(y)))
            lset = pcbnew.LSET()
            lset.AddLayer(pcbnew.F_Cu)
            lset.AddLayer(pcbnew.F_Mask)
            pad.SetLayerSet(lset)
            pad.SetName(str(idx))
            fp.Add(pad)

    def test_extract_apply_preserves_unfilled_dot_arc_and_custom_bfab(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "board.kicad_pcb"
            layout_path = pathlib.Path(td) / "silk_layout.json"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")

            board = pcbnew.LoadBoard(str(pcb_path))
            self._add_test_resistor(board, "R1", 120.0, 60.0)
            # Unfilled circle dot on F.SilkS
            self.sa.add_silk_dot(
                board, pcbnew.F_SilkS, 108.0, 50.0, radius=0.4, filled=False
            )
            # Unfilled group rect surrounding R1 (110..130 x 50..70)
            self.sa.add_silk_rect(
                board, pcbnew.F_SilkS, 110.0, 50.0, 130.0, 70.0, filled=False
            )
            # Unsupported board silk arc (should be preserved across --apply)
            arc = pcbnew.PCB_SHAPE(board)
            arc.SetShape(pcbnew.SHAPE_T_ARC)
            arc.SetLayer(pcbnew.F_SilkS)
            arc.SetArcGeometry(
                pcbnew.VECTOR2I(pcbnew.FromMM(105.0), pcbnew.FromMM(45.0)),
                pcbnew.VECTOR2I(pcbnew.FromMM(106.0), pcbnew.FromMM(44.0)),
                pcbnew.VECTOR2I(pcbnew.FromMM(107.0), pcbnew.FromMM(45.0)),
            )
            arc.SetWidth(pcbnew.FromMM(0.15))
            board.Add(arc)
            board.Save(str(pcb_path))

            rc_ext = self.sl.main(
                ["--pcb", str(pcb_path), "--extract", "--layout", str(layout_path)]
            )
            self.assertEqual(rc_ext, 0)
            layout = self.sl.load_silk_layout(layout_path)
            self.assertEqual(len(layout["dots"]), 1)
            self.assertFalse(layout["dots"][0]["filled"])
            layout["footprints"]["R1"] = "auto"
            layout_path.write_text(
                self.sl.format_silk_layout_json(layout), encoding="utf-8"
            )

            rc_app = self.sl.main(
                ["--pcb", str(pcb_path), "--apply", "--layout", str(layout_path)]
            )
            self.assertEqual(rc_app, 0)

            reloaded = pcbnew.LoadBoard(str(pcb_path))
            dots = [
                d
                for d in reloaded.GetDrawings()
                if isinstance(d, pcbnew.PCB_SHAPE)
                and d.GetLayer() == pcbnew.F_SilkS
                and d.GetShape() == pcbnew.SHAPE_T_CIRCLE
            ]
            arcs = [
                d
                for d in reloaded.GetDrawings()
                if isinstance(d, pcbnew.PCB_SHAPE)
                and d.GetLayer() == pcbnew.F_SilkS
                and d.GetShape() == pcbnew.SHAPE_T_ARC
            ]
            bfab_texts = [
                d.GetText()
                for d in reloaded.GetDrawings()
                if isinstance(d, pcbnew.PCB_TEXT) and d.GetLayer() == pcbnew.B_Fab
            ]
            self.assertEqual(len(dots), 1)
            self.assertFalse(dots[0].IsSolidFill())
            self.assertEqual(len(arcs), 1)
            self.assertEqual(bfab_texts, ["CUSTOM FAB NOTE"])

            # --restamp-fab-notes should replace custom B.Fab with standard notes
            rc_fab = self.sl.main(
                [
                    "--pcb",
                    str(pcb_path),
                    "--apply",
                    "--restamp-fab-notes",
                    "--layout",
                    str(layout_path),
                ]
            )
            self.assertEqual(rc_fab, 0)
            reloaded2 = pcbnew.LoadBoard(str(pcb_path))
            bfab_texts2 = [
                d.GetText()
                for d in reloaded2.GetDrawings()
                if isinstance(d, pcbnew.PCB_TEXT) and d.GetLayer() == pcbnew.B_Fab
            ]
            self.assertIn("FAB NOTES: 2L FR4 | THICKNESS: 1.6mm | 1oz CU", bfab_texts2)
            self.assertNotIn("CUSTOM FAB NOTE", bfab_texts2)

    def test_apply_returns_nonzero_when_inspection_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "overlap.kicad_pcb"
            layout_path = pathlib.Path(td) / "silk_layout.json"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")

            board = pcbnew.LoadBoard(str(pcb_path))
            self._add_test_resistor(board, "R1", 120.0, 60.0)
            board.Save(str(pcb_path))

            # Intentionally place R1 text directly on top of R1 pads (keepout hit -> FAIL).
            bad_layout = {
                "version": 1,
                "board_origin_mm": [100.0, 40.0],
                "board_size_mm": [40.0, 40.0],
                "qr_rects": [],
                "dots": [],
                "segments": [],
                "board_texts": [],
                "footprints": {
                    "R1": {
                        "ref": {
                            "layer": "F.SilkS",
                            "x": 20.0,
                            "y": 20.0,
                            "deg": 0.0,
                            "height": 0.8,
                            "thickness": 0.15,
                        },
                        "texts": [],
                    }
                },
            }
            layout_path.write_text(
                self.sl.format_silk_layout_json(bad_layout), encoding="utf-8"
            )
            rc = self.sl.main(
                ["--pcb", str(pcb_path), "--apply", "--layout", str(layout_path)]
            )
            self.assertEqual(rc, 1)

    def test_silk_grid_preserves_board_fiducials_with_subset_footprints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "fids.kicad_pcb"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))
            self._add_test_resistor(board, "R1", 110.0, 55.0)
            fid = pcbnew.FOOTPRINT(board)
            board.Add(fid)
            fid.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(120.0), pcbnew.FromMM(60.0)))
            fid.SetReference("FID1")
            r1 = next(fp for fp in board.GetFootprints() if fp.GetReference() == "R1")

            grid = self.sa.SilkGrid(board, footprints={"R1": r1})
            self.assertFalse(grid.box_ok(0, 119.5, 59.5, 120.5, 60.5))

    def test_is_passive_footprint_and_reserve_keepout_and_val_only_all(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "labels.kicad_pcb"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))
            self._add_test_resistor(board, "R1", 110.0, 55.0)

            pot = pcbnew.FOOTPRINT(board)
            board.Add(pot)
            pot.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(120.0), pcbnew.FromMM(55.0)))
            pot.SetReference("R2")
            pot.SetFPID(
                pcbnew.LIB_ID(
                    "Potentiometer_THT", "Potentiometer_Alps_RK09K_Single_Vertical"
                )
            )

            u1 = pcbnew.FOOTPRINT(board)
            board.Add(u1)
            u1.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(125.0), pcbnew.FromMM(65.0)))
            u1.SetReference("U1")
            u1.SetValue("TL074")

            r1 = next(fp for fp in board.GetFootprints() if fp.GetReference() == "R1")
            self.assertTrue(self.sa.is_passive_footprint(r1))
            self.assertFalse(self.sa.is_passive_footprint(pot))

            grid = self.sa.SilkGrid(board)
            grid.reserve_keepout(0, 110.0, 62.0, 115.0, 65.0)
            self.assertFalse(grid.box_ok(0, 111.0, 63.0, 114.0, 64.0))

            placed = self.sa.place_ref_val_pair(grid, u1, "TL074", val_only="all")
            self.assertIsNotNone(placed)
            self.assertFalse(u1.Reference().IsVisible())
            user_texts = [
                gi.GetText()
                for gi in u1.GraphicalItems()
                if hasattr(gi, "GetText") and gi.GetLayer() == pcbnew.F_SilkS
            ]
            self.assertIn("TL074", user_texts)

    def test_silk_layout_auto_preserves_potentiometer_with_r_prefix(self) -> None:
        import silk_layout as sl

        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "pot_layout.kicad_pcb"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))

            pot = pcbnew.FOOTPRINT(board)
            board.Add(pot)
            pot.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(115.0), pcbnew.FromMM(60.0)))
            pot.SetReference("R2")
            pot.SetValue("TUNE 100k")
            pot.SetFPID(
                pcbnew.LIB_ID(
                    "Potentiometer_THT", "Potentiometer_Alps_RK09K_Single_Vertical"
                )
            )
            board.Save(str(pcb_path))

            layout = {
                "board_origin_mm": [100.0, 40.0],
                "footprints": {"R2": "auto"},
            }
            pinned, auto_count = sl.apply_silk_layout(board, layout)
            self.assertEqual(pinned, 0)
            self.assertEqual(auto_count, 1)

            r2 = next(fp for fp in board.GetFootprints() if fp.GetReference() == "R2")
            self.assertTrue(r2.Reference().IsVisible())
            user_texts = [
                gi.GetText()
                for gi in r2.GraphicalItems()
                if hasattr(gi, "GetText") and gi.GetLayer() == pcbnew.F_SilkS
            ]
            self.assertIn("TUNE 100k", user_texts)

    def test_apply_silk_layout_file_lock_warning_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "board.kicad_pcb"
            layout_path = pathlib.Path(td) / "silk_layout.json"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))
            self._add_test_resistor(board, "R1", 120.0, 60.0)
            board.Save(str(pcb_path))

            layout = {
                "board_origin_mm": [100.0, 40.0],
                "board_texts": [
                    {
                        "layer": "F.SilkS",
                        "text": "REV 1.0",
                        "x": 10.0,
                        "y": 10.0,
                        "deg": 0.0,
                        "height": 1.0,
                        "thickness": 0.15,
                    }
                ],
                "footprints": {
                    "R1": {
                        "ref": None,
                        "texts": [
                            {
                                "layer": "F.SilkS",
                                "text": "10k",
                                "x": 20.0,
                                "y": 17.5,
                                "deg": 0.0,
                                "height": 0.8,
                                "thickness": 0.12,
                            }
                        ],
                    }
                },
            }
            layout_path.write_text(json.dumps(layout), encoding="utf-8")

            pinned, auto_count = self.sl.apply_silk_layout_file(board, layout_path)
            self.assertEqual(pinned, 1)
            self.assertEqual(auto_count, 0)

            board_texts = [
                d.GetText()
                for d in board.GetDrawings()
                if isinstance(d, pcbnew.PCB_TEXT) and d.GetLayer() == pcbnew.F_SilkS
            ]
            self.assertIn("REV 1.0", board_texts)

            self.assertIsNone(self.sl._check_kicad_lock_warning(pcb_path))
            lock_path = pcb_path.parent / f"~{pcb_path.name}.lck"
            lock_path.write_text("", encoding="utf-8")
            warn = self.sl._check_kicad_lock_warning(pcb_path)
            self.assertIsNotNone(warn)
            self.assertIn("NOTICE:", warn)
            self.assertIn("File -> Revert", warn)

            updated = json.loads(json.dumps(layout))
            updated["board_texts"][0]["text"] = "REV 2.0"
            updated["footprints"]["R1"]["texts"][0]["x"] = 21.5
            changes = self.sl.summarize_silk_diff(layout, updated)
            joined = "\n".join(changes)
            self.assertIn("'REV 1.0' -> 'REV 2.0'", joined)
            self.assertIn("R1:", joined)
            self.assertIn("(20.0, 17.5, 0.0°) -> (21.5, 17.5, 0.0°)", joined)

    def test_summarize_silk_diff_added_removed_resized_and_optional_deg(self) -> None:
        old_layout = {
            "board_texts": [
                {
                    "layer": "F.SilkS",
                    "text": "OLD",
                    "x": 5.0,
                    "y": 5.0,
                    "height": 1.0,
                    "thickness": 0.15,
                },
                {
                    "layer": "F.SilkS",
                    "text": "SIZE",
                    "x": 10.0,
                    "y": 5.0,
                    "deg": 0.0,
                    "height": 0.8,
                    "thickness": 0.12,
                },
            ],
            "footprints": {},
        }
        new_layout = {
            "board_texts": [
                {
                    "layer": "F.SilkS",
                    "text": "SIZE",
                    "x": 10.0,
                    "y": 5.0,
                    "deg": 0.0,
                    "height": 1.0,
                    "thickness": 0.15,
                },
                {
                    "layer": "F.SilkS",
                    "text": "NEW",
                    "x": 15.0,
                    "y": 5.0,
                },
            ],
            "footprints": {},
        }
        joined = "\n".join(self.sl.summarize_silk_diff(old_layout, new_layout))
        self.assertIn("removed 'OLD' from (5.0, 5.0, 0.0°)", joined)
        self.assertIn("added 'NEW' at (15.0, 5.0, 0.0°)", joined)
        self.assertIn("h 0.8->1.0, t 0.12->0.15", joined)

    def test_diff_git_baseline_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=repo,
                check=True,
                capture_output=True,
            )

            pcb_path = repo / "board.kicad_pcb"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))
            self._add_test_resistor(board, "R1", 120.0, 60.0)
            self.sl.add_silk_text(
                board,
                pcbnew.F_SilkS,
                "REV 1.0",
                110.0,
                50.0,
                height=1.0,
                thickness=0.15,
            )
            board.Save(str(pcb_path))

            subprocess.run(
                ["git", "add", "board.kicad_pcb"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "commit", "-m", "Initial board"],
                cwd=repo,
                check=True,
                capture_output=True,
            )

            self.assertIsNone(self.sl._load_git_baseline_layout(pcb_path, "-bad"))

            # Edit silkscreen label on disk
            board2 = pcbnew.LoadBoard(str(pcb_path))
            for d in list(board2.GetDrawings()):
                if isinstance(d, pcbnew.PCB_TEXT) and d.GetText() == "REV 1.0":
                    d.SetText("REV 2.0")
            board2.Save(str(pcb_path))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.sl.main(["--pcb", str(pcb_path), "--diff-git"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Silkscreen diff for board.kicad_pcb vs git HEAD:", out)
            self.assertIn("renamed 'REV 1.0' -> 'REV 2.0'", out)

    def _add_test_header(
        self,
        board: pcbnew.BOARD,
        ref: str,
        pad_specs: list[tuple[str, float, float, str]],
    ) -> pcbnew.FOOTPRINT:
        fp = pcbnew.FOOTPRINT(board)
        board.Add(fp)
        cx = sum(x for _, x, _, _ in pad_specs) / len(pad_specs)
        cy = sum(y for _, _, y, _ in pad_specs) / len(pad_specs)
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(cx), pcbnew.FromMM(cy)))
        fp.SetReference(ref)
        fp.SetValue("Header")
        fp.Reference().SetVisible(False)
        fp.Value().SetVisible(False)
        for pnum, px, py, net_name in pad_specs:
            ni = board.FindNet(net_name)
            if ni is None and net_name:
                ni = pcbnew.NETINFO_ITEM(board, net_name)
                board.Add(ni)
            pad = pcbnew.PAD(fp)
            pad.SetAttribute(pcbnew.PAD_ATTRIB_PTH)
            pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
            pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(1.6), pcbnew.FromMM(1.6)))
            pad.SetDrillSize(pcbnew.VECTOR2I(pcbnew.FromMM(1.0), pcbnew.FromMM(1.0)))
            pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(px), pcbnew.FromMM(py)))
            pad.SetLayerSet(pcbnew.LSET.AllCuMask())
            pad.SetName(pnum)
            if ni is not None:
                pad.SetNet(ni)
            fp.Add(pad)
        return fp

    def test_place_header_pin_labels_min_height_and_duplicate_ref_warning(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "hdr.kicad_pcb"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))

            # 2x2 vertical header (H1) and 1x3 horizontal header (J1)
            h1 = self._add_test_header(
                board,
                "H1",
                [
                    ("1", 112.0, 52.0, "/SDA"),
                    ("2", 114.54, 52.0, "unconnected-(H1-Pad2)"),
                    ("3", 112.0, 54.54, "/SCL"),
                    ("4", 114.54, 54.54, "GND"),
                ],
            )
            j1 = self._add_test_header(
                board,
                "J1",
                [
                    ("1", 122.0, 62.0, "GND"),
                    ("2", 124.54, 62.0, "SWCLK"),
                    ("3", 127.08, 62.0, "+5V"),
                ],
            )
            grid = self.sa.SilkGrid(board)

            # Requesting sub-minimum 0.60/0.10 must be clamped to >= 0.80/0.15
            placed_h1 = self.sa.place_header_pin_labels(
                grid, board, h1, height=0.60, thickness=0.10
            )
            self.assertEqual(len(placed_h1), 4)
            placed_j1 = self.sa.place_header_pin_labels(
                grid, board, j1, height=0.70, thickness=0.12
            )
            self.assertEqual(len(placed_j1), 6)  # 3 pins x 2 sides

            board_texts = [
                d for d in board.GetDrawings() if isinstance(d, pcbnew.PCB_TEXT)
            ]
            texts_set = {t.GetText() for t in board_texts}
            self.assertIn("SDA", texts_set)
            self.assertIn("NC", texts_set)
            self.assertIn("SCL", texts_set)
            self.assertIn("SWCLK", texts_set)
            for t in board_texts:
                if t.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                    self.assertGreaterEqual(pcbnew.ToMM(t.GetTextHeight()), 0.80 - 1e-6)
                    self.assertGreaterEqual(
                        pcbnew.ToMM(t.GetTextThickness()), 0.15 - 1e-6
                    )

            # Also verify duplicate board/footprint REF warning in inspect_board_silk
            h1.Reference().SetLayer(pcbnew.F_SilkS)
            h1.Reference().SetPosition(
                pcbnew.VECTOR2I(pcbnew.FromMM(113.27), pcbnew.FromMM(48.0))
            )
            h1.Reference().SetVisible(True)
            self.sa.place_board_label(
                grid,
                board,
                0,
                "H1 LH",
                target=(113.27, 45.5),
                height=0.80,
                thickness=0.15,
            )
            board.Save(str(pcb_path))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.sa.inspect_board_silk(pcb_path)
            self.assertIn("DUPLICATE BOARD/FP LABEL", buf.getvalue())

    def test_place_header_pin_labels_rotated_2xN_and_horizontal_offset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pcb_path = pathlib.Path(td) / "hdr_rot.kicad_pcb"
            pcb_path.write_text(BASE_BOARD_PCB, encoding="utf-8")
            board = pcbnew.LoadBoard(str(pcb_path))

            # 180-degree rotated 2x2 vertical header: odd pins on RIGHT, even pins on LEFT
            h_rot = self._add_test_header(
                board,
                "H2",
                [
                    ("1", 114.54, 54.54, "/TX"),
                    ("2", 112.0, 54.54, "/RX"),
                    ("3", 114.54, 52.0, "GND"),
                    ("4", 112.0, 52.0, "+3V3"),
                ],
            )
            # 1x2 horizontal header placed with negative offset_mm (above header)
            j_top = self._add_test_header(
                board,
                "J2",
                [
                    ("1", 125.0, 62.0, "SDA"),
                    ("2", 127.54, 62.0, "SCL"),
                ],
            )
            grid = self.sa.SilkGrid(board)

            placed_rot = self.sa.place_header_pin_labels(grid, board, h_rot)
            self.assertEqual(len(placed_rot), 4)
            # Odd pins (1, 3) are physically on the right column -> labels right of mid_x
            self.assertGreater(placed_rot[(0, "1")][0], 114.54)
            self.assertGreater(placed_rot[(0, "3")][0], 114.54)
            # Even pins (2, 4) are physically on the left column -> labels left of mid_x
            self.assertLess(placed_rot[(0, "2")][0], 112.0)
            self.assertLess(placed_rot[(0, "4")][0], 112.0)

            placed_top = self.sa.place_header_pin_labels(
                grid, board, j_top, sides=(0,), offset_mm=-0.40
            )
            self.assertEqual(len(placed_top), 2)
            # Negative offset_mm places rotated labels cleanly above the header pads
            self.assertLess(placed_top[(0, "1")][1], 62.0 - 1.0)
            self.assertLess(placed_top[(0, "2")][1], 62.0 - 1.0)
