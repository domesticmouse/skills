"""Unit and macOS end-to-end tests for packs/hardware/skills/describe-schematic-pdf."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = (
    ROOT / "packs" / "hardware" / "skills" / "describe-schematic-pdf" / "scripts"
)
sys.path.insert(0, str(SCRIPTS_DIR))

import render_schematic_tiles


class RenderSchematicTilesTests(unittest.TestCase):
    def test_rejects_invalid_cli_arguments(self) -> None:
        bad_invocations = [
            ["crop", __file__, "--rect", "1,2,3", "--output", "/tmp/out.png"],
            ["crop", __file__, "--rect", "0,0,nan,10", "--output", "/tmp/out.png"],
            [
                "crop",
                __file__,
                "--rect",
                "0,0,10,10",
                "--scale",
                "0",
                "--output",
                "/tmp/out.png",
            ],
            ["tile", "/nonexistent/missing.pdf", "--out-dir", "/tmp/out_tiles"],
            ["tile", __file__, "--out-dir", "/tmp/out_tiles", "--cols", "0"],
            ["tile", __file__, "--out-dir", "/tmp/out_tiles", "--scale", "nan"],
            ["tile", __file__, "--out-dir", "/tmp/out_tiles", "--stem", "a/b"],
            ["search-manual", __file__, "R1", "--max-per-term", "0"],
        ]
        for argv in bad_invocations:
            res = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "render_schematic_tiles.py"), *argv],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0, f"Expected failure for {argv}")

    @unittest.skipUnless(
        sys.platform == "darwin" and shutil.which("swift"),
        "macOS Swift required",
    )
    def test_macos_tile_crop_and_search_manual(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_path = tmp_path / "sample_schematic.pdf"

            swift_make_pdf = r"""
import Foundation
import CoreGraphics
import AppKit

let inputData = FileHandle.standardInput.readDataToEndOfFile()
let payload = try JSONSerialization.jsonObject(with: inputData) as! [String: Any]
let outPath = payload["out"] as! String

var box = CGRect(x: 0, y: 0, width: 400, height: 300)
guard let consumer = CGDataConsumer(url: URL(fileURLWithPath: outPath) as CFURL),
      let ctx = CGContext(consumer: consumer, mediaBox: &box, nil) else {
    exit(1)
}
ctx.beginPDFPage(nil)
ctx.setStrokeColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
ctx.stroke(CGRect(x: 20, y: 20, width: 360, height: 260))
let nsCtx = NSGraphicsContext(cgContext: ctx, flipped: false)
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = nsCtx
("R61 2M trimmer -12V" as NSString).draw(
    at: NSPoint(x: 40, y: 140),
    withAttributes: [.font: NSFont.systemFont(ofSize: 14)]
)
NSGraphicsContext.restoreGraphicsState()
ctx.endPDFPage()
ctx.closePDF()
"""
            render_schematic_tiles.run_swift(swift_make_pdf, {"out": str(pdf_path)})
            self.assertTrue(pdf_path.is_file())

            tiles_dir = tmp_path / "tiles"
            res_tile = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "render_schematic_tiles.py"),
                    "tile",
                    str(pdf_path),
                    "--out-dir",
                    str(tiles_dir),
                    "--cols",
                    "2",
                    "--rows",
                    "1",
                    "--scale",
                    "2.0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_tile.returncode, 0, res_tile.stderr)
            info = json.loads(res_tile.stdout)
            self.assertEqual(info["page_count"], 1)
            self.assertEqual(info["rotation"], 0)
            self.assertEqual(info["page_size"], [400.0, 300.0])
            self.assertEqual(len(info["tiles"]), 2)
            for t in info["tiles"]:
                p = Path(t["path"])
                self.assertTrue(p.is_file())
                self.assertEqual(p.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertGreater(t["width_px"], 0)
                self.assertGreater(t["height_px"], 0)

            crop_png = tmp_path / "zoom.png"
            res_crop = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "render_schematic_tiles.py"),
                    "crop",
                    str(pdf_path),
                    "--rect",
                    "20,100,180,80",
                    "--output",
                    str(crop_png),
                    "--scale",
                    "4.0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_crop.returncode, 0, res_crop.stderr)
            crop_info = json.loads(res_crop.stdout)
            self.assertEqual(crop_info["width_px"], 720)
            self.assertEqual(crop_info["height_px"], 320)
            self.assertEqual(crop_png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

            res_search = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "render_schematic_tiles.py"),
                    "search-manual",
                    str(pdf_path),
                    "--",
                    "R61",
                    "-12V",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_search.returncode, 0, res_search.stderr)
            self.assertIn("p.1 [R61]:", res_search.stdout)
            self.assertIn("p.1 [-12V]:", res_search.stdout)
            self.assertIn("R61 2M trimmer -12V", res_search.stdout)

    @unittest.skipUnless(
        sys.platform == "darwin" and shutil.which("swift"),
        "macOS Swift required",
    )
    def test_macos_rotated_and_offset_mediabox_tiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_path = tmp_path / "rot_offset.pdf"

            # Create a 200x400 PDF with non-zero origin (50, 100) and rotation=90,
            # filled completely with red so every rendered tile must contain red pixels.
            swift_make_rot = r"""
import Foundation
import CoreGraphics
import PDFKit

let inputData = FileHandle.standardInput.readDataToEndOfFile()
let payload = try JSONSerialization.jsonObject(with: inputData) as! [String: Any]
let outPath = payload["out"] as! String

var box = CGRect(x: 50, y: 100, width: 200, height: 400)
guard let consumer = CGDataConsumer(url: URL(fileURLWithPath: outPath) as CFURL),
      let ctx = CGContext(consumer: consumer, mediaBox: &box, nil) else {
    exit(1)
}
ctx.beginPDFPage(nil)
ctx.setFillColor(CGColor(red: 1, green: 0, blue: 0, alpha: 1))
ctx.fill(box)
ctx.endPDFPage()
ctx.closePDF()

let doc = PDFDocument(url: URL(fileURLWithPath: outPath))!
doc.page(at: 0)!.rotation = 90
doc.write(toFile: outPath)
"""
            render_schematic_tiles.run_swift(swift_make_rot, {"out": str(pdf_path)})

            tiles_dir = tmp_path / "rot_tiles"
            res_tile = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "render_schematic_tiles.py"),
                    "tile",
                    str(pdf_path),
                    "--out-dir",
                    str(tiles_dir),
                    "--cols",
                    "2",
                    "--rows",
                    "1",
                    "--scale",
                    "1.0",
                    "--overlap",
                    "0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_tile.returncode, 0, res_tile.stderr)
            info = json.loads(res_tile.stdout)
            self.assertEqual(info["rotation"], 90)
            self.assertEqual(info["page_size"], [400.0, 200.0])
            self.assertEqual(len(info["tiles"]), 2)

            # Verify both tiles (left 200x200 and right 200x200 of upright 400x200 sheet)
            # actually have red pixels at their center.
            swift_check_center = r"""
import Foundation
import AppKit

let inputData = FileHandle.standardInput.readDataToEndOfFile()
let payload = try JSONSerialization.jsonObject(with: inputData) as! [String: Any]
let paths = payload["paths"] as! [String]
for p in paths {
    let img = NSImage(contentsOfFile: p)!
    let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
    let c = rep.colorAt(x: rep.pixelsWide / 2, y: rep.pixelsHigh / 2)!
    let isRed = c.redComponent > 0.9 && c.greenComponent < 0.3 && c.blueComponent < 0.3
    print("\(rep.pixelsWide)x\(rep.pixelsHigh):\(isRed ? "red" : "other")")
}
"""
            chk = render_schematic_tiles.run_swift(
                swift_check_center,
                {"paths": [t["path"] for t in info["tiles"]]},
            )
            self.assertEqual(chk.strip().splitlines(), ["200x200:red", "200x200:red"])


if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
