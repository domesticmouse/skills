#!/usr/bin/env python3
"""Render zoomed KiCad schematic crops and a 6-view PCB visual QA pack.

Python 3.9+ stdlib-only (no ``pcbnew`` required). Writes ephemeral PNGs and
``manifest.json`` under ``/tmp/kicad-visual-qa/<stem>/`` by default and prints
absolute PNG paths to stdout for direct ``read_file`` inspection without
dirtying ``git status``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
from kicad_hw import sexp, toolchain

PAPER_SIZES_MM: dict[str, tuple[float, float]] = {
    "A0": (1189.0, 841.0),
    "A1": (841.0, 594.0),
    "A2": (594.0, 420.0),
    "A3": (420.0, 297.0),
    "A4": (297.0, 210.0),
    "A5": (210.0, 148.0),
    "A": (279.4, 215.9),
    "USLetter": (279.4, 215.9),
    "B": (431.8, 279.4),
    "USLedger": (431.8, 279.4),
    "C": (558.8, 431.8),
    "D": (863.6, 558.8),
    "E": (1117.6, 863.6),
}

DEFAULT_MAX_DIM = 4000
DEFAULT_OVERLAP_FRAC = 0.10


@dataclass(frozen=True)
class CropBox:
    """A rectangular crop region in KiCad sheet/page millimeter coordinates."""

    name: str
    kind: str
    x1_mm: float
    y1_mm: float
    x2_mm: float
    y2_mm: float
    label: str
    refs: tuple[str, ...] = ()
    mirrored: bool = False


@dataclass(frozen=True)
class CliArgs:
    """Normalized CLI arguments for schematic or PCB visual QA."""

    mode: str
    input_path: Path
    out_dir: Path
    refs: list[str]
    regions: list[tuple[float, float, float, float]]
    full_only: bool
    zoom_refs: list[str]
    iso: bool
    quality: str


def default_out_dir(input_path: Path | str) -> Path:
    """Return the path-hash-namespaced default output directory under /tmp."""
    path = Path(input_path)
    resolved = path.resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return Path("/tmp/kicad-visual-qa") / f"{path.stem}-{digest}"


def _prune_stale_renders(out_dir: Path) -> None:
    """Remove stale PNGs and manifest.json from an output directory before rendering."""
    if not out_dir.is_dir():
        return
    for stale in list(out_dir.glob("*.png")):
        try:
            stale.unlink()
        except OSError:
            pass
    manifest = out_dir / "manifest.json"
    if manifest.is_file():
        try:
            manifest.unlink()
        except OSError:
            pass


def _sanitize_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip().lower()).strip("_")
    return cleaned or "item"


def _clamp_box(
    x1: float, y1: float, x2: float, y2: float, page_w: float, page_h: float
) -> tuple[float, float, float, float]:
    lo_x, hi_x = min(x1, x2), max(x1, x2)
    lo_y, hi_y = min(y1, y2), max(y1, y2)
    lo_x = max(0.0, min(lo_x, page_w))
    hi_x = max(0.0, min(hi_x, page_w))
    lo_y = max(0.0, min(lo_y, page_h))
    hi_y = max(0.0, min(hi_y, page_h))
    return (round(lo_x, 3), round(lo_y, 3), round(hi_x, 3), round(hi_y, 3))


def get_paper_size_mm(root: list[Any]) -> tuple[float, float]:
    """Extract ``(width_mm, height_mm)`` from a schematic or PCB S-expression AST."""
    paper_node = sexp.find_first(root, "paper")
    if paper_node is None or len(paper_node) < 2:
        return PAPER_SIZES_MM["A4"]

    paper_name = str(paper_node[1])
    if paper_name == "User" and len(paper_node) >= 4:
        w = sexp.as_float(paper_node[2], 297.0) or 297.0
        h = sexp.as_float(paper_node[3], 210.0) or 210.0
        return (w, h)

    w, h = PAPER_SIZES_MM.get(paper_name, PAPER_SIZES_MM["A4"])
    is_portrait = any(
        str(tok) == "portrait" for tok in paper_node[2:] if not isinstance(tok, list)
    )
    if is_portrait and w > h:
        return (h, w)
    return (w, h)


def mm_to_pixel_crop(
    box: CropBox,
    page_w_mm: float,
    page_h_mm: float,
    img_w: int,
    img_h: int,
    *,
    mirrored: bool = False,
) -> tuple[int, int, int, int]:
    """Map millimeter crop bounds on a page to ``(offset_x, offset_y, width, height)`` pixels."""
    if mirrored:
        x1_mm = page_w_mm - box.x2_mm
        x2_mm = page_w_mm - box.x1_mm
    else:
        x1_mm = box.x1_mm
        x2_mm = box.x2_mm

    px1 = round((x1_mm / page_w_mm) * img_w)
    px2 = round((x2_mm / page_w_mm) * img_w)
    py1 = round((box.y1_mm / page_h_mm) * img_h)
    py2 = round((box.y2_mm / page_h_mm) * img_h)

    px1 = max(0, min(px1, img_w - 1))
    px2 = max(px1 + 1, min(px2, img_w))
    py1 = max(0, min(py1, img_h - 1))
    py2 = max(py1 + 1, min(py2, img_h))
    return (px1, py1, px2 - px1, py2 - py1)


# ---------------------------------------------------------------------------
# Schematic crop-bound extraction (pure S-exp, zero KiCad binary required)
# ---------------------------------------------------------------------------


def _parse_xy(node: list[Any] | None) -> tuple[float, float] | None:
    if node is None or len(node) < 3:
        return None
    x = sexp.as_float(node[1])
    y = sexp.as_float(node[2])
    if x is None or y is None:
        return None
    return (x, y)


def _collect_sch_symbols(sch_root: list[Any]) -> list[dict[str, Any]]:
    symbols: list[dict[str, Any]] = []
    for sym in sexp.find_all(sch_root, "symbol"):
        at = _parse_xy(sexp.find_first(sym, "at"))
        if at is None:
            continue
        ref = sexp.get_prop(sym, "Reference") or ""
        val = sexp.get_prop(sym, "Value") or ""
        pin_count = len(sexp.find_all(sym, "pin"))
        unit_str = sexp.atom(sym, "unit", "1") or "1"
        symbols.append(
            {
                "ref": ref,
                "value": val,
                "x": at[0],
                "y": at[1],
                "pins": pin_count,
                "unit": unit_str,
            }
        )
    return symbols


def _collect_sch_texts(sch_root: list[Any]) -> list[tuple[float, float, str]]:
    texts: list[tuple[float, float, str]] = []
    for txt in sexp.find_all(sch_root, "text"):
        if len(txt) < 2 or isinstance(txt[1], list):
            continue
        at = _parse_xy(sexp.find_first(txt, "at"))
        if at is not None:
            texts.append((at[0], at[1], str(txt[1]).strip()))
    return texts


def _extract_stage_number(label: str) -> int | None:
    """Extract an explicit stage number from a title like 'Stage 3: ...' or '3. ...'."""
    m = re.search(r"\bstage\s*(\d+)\b", label, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.match(r"^\s*(\d+)\s*[.:)\-]", label)
    if m:
        return int(m.group(1))
    return None


def _extract_stage_rectangles(
    sch_root: list[Any], page_w: float, page_h: float, margin_mm: float = 4.0
) -> list[CropBox]:
    raw_rects: list[tuple[float, float, float, float]] = []
    for rect in sexp.find_all(sch_root, "rectangle"):
        start = _parse_xy(sexp.find_first(rect, "start"))
        end = _parse_xy(sexp.find_first(rect, "end"))
        if start is None or end is None:
            continue
        x1, x2 = min(start[0], end[0]), max(start[0], end[0])
        y1, y2 = min(start[1], end[1]), max(start[1], end[1])
        w, h = x2 - x1, y2 - y1
        # Ignore tiny decorative boxes and full-sheet border frames
        if w < 30.0 or h < 20.0:
            continue
        if w > 0.90 * page_w and h > 0.90 * page_h:
            continue
        raw_rects.append((x1, y1, x2, y2))

    texts = _collect_sch_texts(sch_root)
    candidates: list[tuple[float, float, float, float, str | None, int | None]] = []
    for x1, y1, x2, y2 in raw_rects:
        matched_label: str | None = None
        for tx, ty, content in texts:
            if (
                (x1 - 2.0) <= tx <= (x2 + 2.0)
                and (y1 - 8.0) <= ty <= (y1 + 18.0)
                and content
            ):
                matched_label = content.splitlines()[0][:60]
                break
        stage_num = (
            _extract_stage_number(matched_label) if matched_label is not None else None
        )
        candidates.append((x1, y1, x2, y2, matched_label, stage_num))

    # Sort numbered stages sequentially ahead of unnumbered rectangles; tie-break top-to-bottom, left-to-right
    candidates.sort(
        key=lambda item: (
            0 if item[5] is not None else 1,
            item[5] if item[5] is not None else 0,
            round(item[1] / 30.0),
            item[0],
        )
    )

    numbered = [c[5] for c in candidates if c[5] is not None]
    unique_stage_nums = bool(numbered) and len(numbered) == len(set(numbered))
    used_nums: set[int] = set(numbered) if unique_stage_nums else set()
    next_unnumbered = 1

    crops: list[CropBox] = []
    for idx, (x1, y1, x2, y2, matched_label, stage_num) in enumerate(
        candidates, start=1
    ):
        label = matched_label if matched_label is not None else f"Stage {idx}"
        if unique_stage_nums:
            if stage_num is not None:
                crop_num = stage_num
            else:
                while next_unnumbered in used_nums:
                    next_unnumbered += 1
                crop_num = next_unnumbered
                used_nums.add(crop_num)
        else:
            crop_num = idx
        cx1, cy1, cx2, cy2 = _clamp_box(
            x1 - margin_mm,
            y1 - margin_mm,
            x2 + margin_mm,
            y2 + margin_mm,
            page_w,
            page_h,
        )
        crops.append(
            CropBox(
                name=f"stage_{crop_num:02d}",
                kind="stage",
                x1_mm=cx1,
                y1_mm=cy1,
                x2_mm=cx2,
                y2_mm=cy2,
                label=label,
            )
        )
    return crops


def _extract_dense_pin_crops(
    symbols: list[dict[str, Any]],
    page_w: float,
    page_h: float,
    min_pins: int = 6,
    pad_x: float = 24.0,
    pad_y: float = 20.0,
) -> list[CropBox]:
    # Group non-power symbols by reference; cluster spatially close units (<= 55 mm)
    by_ref: dict[str, list[dict[str, Any]]] = {}
    for sym in symbols:
        ref = sym["ref"]
        if not ref or ref.startswith("#"):
            continue
        by_ref.setdefault(ref, []).append(sym)

    crops: list[CropBox] = []
    for ref in sorted(by_ref):
        instances = by_ref[ref]
        # Build spatial clusters of instances belonging to this reference
        clusters: list[list[dict[str, Any]]] = []
        for inst in instances:
            placed = False
            for cluster in clusters:
                if any(
                    math.hypot(inst["x"] - other["x"], inst["y"] - other["y"]) <= 55.0
                    for other in cluster
                ):
                    cluster.append(inst)
                    placed = True
                    break
            if not placed:
                clusters.append([inst])

        dense_clusters = [c for c in clusters if sum(i["pins"] for i in c) >= min_pins]
        for idx, cluster in enumerate(dense_clusters, start=1):
            total_pins = sum(i["pins"] for i in cluster)
            xs = [i["x"] for i in cluster]
            ys = [i["y"] for i in cluster]
            cx1, cy1, cx2, cy2 = _clamp_box(
                min(xs) - pad_x,
                min(ys) - pad_y,
                max(xs) + pad_x,
                max(ys) + pad_y,
                page_w,
                page_h,
            )
            suffix = f"_{idx}" if len(dense_clusters) > 1 else ""
            crops.append(
                CropBox(
                    name=f"dense_{_sanitize_name(ref)}{suffix}",
                    kind="dense_pin",
                    x1_mm=cx1,
                    y1_mm=cy1,
                    x2_mm=cx2,
                    y2_mm=cy2,
                    label=f"Dense component {ref} ({total_pins} pins)",
                    refs=(ref,),
                )
            )
    return crops


def _extract_fallback_tile_grid(
    page_w: float, page_h: float, overlap: float = DEFAULT_OVERLAP_FRAC
) -> list[CropBox]:
    # A3 or wider (>= 400 mm): 3x2 grid; A4 or narrower: 2x2 grid
    cols = 3 if page_w >= 400.0 else 2
    rows = 2

    tile_w = page_w / (cols - (cols - 1) * overlap)
    stride_x = tile_w * (1.0 - overlap)
    tile_h = page_h / (rows - (rows - 1) * overlap)
    stride_y = tile_h * (1.0 - overlap)

    crops: list[CropBox] = []
    for r in range(rows):
        for c in range(cols):
            x1 = c * stride_x
            x2 = x1 + tile_w
            y1 = r * stride_y
            y2 = y1 + tile_h
            cx1, cy1, cx2, cy2 = _clamp_box(x1, y1, x2, y2, page_w, page_h)
            crops.append(
                CropBox(
                    name=f"tile_r{r + 1}c{c + 1}",
                    kind="tile",
                    x1_mm=cx1,
                    y1_mm=cy1,
                    x2_mm=cx2,
                    y2_mm=cy2,
                    label=f"Sheet tile R{r + 1}C{c + 1} ({cols}x{rows}, 10% overlap)",
                )
            )
    return crops


def extract_sch_crops(
    sch_root: list[Any],
    *,
    refs: Sequence[str] = (),
    regions: Sequence[tuple[float, float, float, float]] = (),
    full_only: bool = False,
) -> list[CropBox]:
    """Compute schematic crop regions from a parsed ``.kicad_sch`` AST."""
    if full_only:
        return []

    page_w, page_h = get_paper_size_mm(sch_root)
    symbols = _collect_sch_symbols(sch_root)

    # Targeted override mode (--ref and/or --region)
    if refs or regions:
        targeted: list[CropBox] = []
        by_ref: dict[str, list[dict[str, Any]]] = {}
        for sym in symbols:
            if sym["ref"]:
                by_ref.setdefault(sym["ref"], []).append(sym)

        for ref in refs:
            matches = by_ref.get(ref)
            if not matches:
                available = ", ".join(
                    sorted(r for r in by_ref if not r.startswith("#"))[:15]
                )
                raise ValueError(
                    f"Reference {ref!r} not found in schematic (sample refs: {available})"
                )
            xs = [m["x"] for m in matches]
            ys = [m["y"] for m in matches]
            pad_x, pad_y = 25.0, 20.0
            if (max(xs) - min(xs)) <= 120.0 and (max(ys) - min(ys)) <= 90.0:
                cx1, cy1, cx2, cy2 = _clamp_box(
                    min(xs) - pad_x,
                    min(ys) - pad_y,
                    max(xs) + pad_x,
                    max(ys) + pad_y,
                    page_w,
                    page_h,
                )
                targeted.append(
                    CropBox(
                        name=f"ref_{_sanitize_name(ref)}",
                        kind="ref",
                        x1_mm=cx1,
                        y1_mm=cy1,
                        x2_mm=cx2,
                        y2_mm=cy2,
                        label=f"Component {ref}",
                        refs=(ref,),
                    )
                )
            else:
                for idx, inst in enumerate(matches, start=1):
                    cx1, cy1, cx2, cy2 = _clamp_box(
                        inst["x"] - pad_x,
                        inst["y"] - pad_y,
                        inst["x"] + pad_x,
                        inst["y"] + pad_y,
                        page_w,
                        page_h,
                    )
                    targeted.append(
                        CropBox(
                            name=f"ref_{_sanitize_name(ref)}_{idx}",
                            kind="ref",
                            x1_mm=cx1,
                            y1_mm=cy1,
                            x2_mm=cx2,
                            y2_mm=cy2,
                            label=f"Component {ref} (unit {inst['unit']})",
                            refs=(ref,),
                        )
                    )

        for idx, (rx1, ry1, rx2, ry2) in enumerate(regions, start=1):
            cx1, cy1, cx2, cy2 = _clamp_box(rx1, ry1, rx2, ry2, page_w, page_h)
            targeted.append(
                CropBox(
                    name=f"region_{idx}",
                    kind="region",
                    x1_mm=cx1,
                    y1_mm=cy1,
                    x2_mm=cx2,
                    y2_mm=cy2,
                    label=f"Region {idx} ({cx1},{cy1})-({cx2},{cy2}) mm",
                )
            )
        return targeted

    # Hybrid auto mode: stage rectangles + dense-pin (>=6) crops, else overlapping tile grid
    stage_crops = _extract_stage_rectangles(sch_root, page_w, page_h)
    dense_crops = _extract_dense_pin_crops(symbols, page_w, page_h)

    if stage_crops:
        return stage_crops + dense_crops

    tiles = _extract_fallback_tile_grid(page_w, page_h)
    return tiles + dense_crops


# ---------------------------------------------------------------------------
# PCB crop-bound extraction (pure S-exp, zero pcbnew required)
# ---------------------------------------------------------------------------


def _collect_graphic_points(
    node: list[Any], layer_filter: str
) -> list[tuple[float, float]]:
    """Collect bounding points from KiCad graphic primitives on *layer_filter*."""
    pts: list[tuple[float, float]] = []
    for tag in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly"):
        for item in sexp.find_all(node, tag):
            if sexp.atom(item, "layer") != layer_filter:
                continue
            if tag in ("gr_line", "gr_rect"):
                for key in ("start", "end"):
                    xy = _parse_xy(sexp.find_first(item, key))
                    if xy is not None:
                        pts.append(xy)
            elif tag == "gr_arc":
                for key in ("start", "mid", "end"):
                    xy = _parse_xy(sexp.find_first(item, key))
                    if xy is not None:
                        pts.append(xy)
            elif tag == "gr_circle":
                center = _parse_xy(sexp.find_first(item, "center"))
                end = _parse_xy(sexp.find_first(item, "end"))
                if center is not None and end is not None:
                    r = math.hypot(end[0] - center[0], end[1] - center[1])
                    pts.append((center[0] - r, center[1] - r))
                    pts.append((center[0] + r, center[1] + r))
            elif tag == "gr_poly":
                pts_node = sexp.find_first(item, "pts")
                if pts_node is not None:
                    for xy_node in sexp.find_all(pts_node, "xy"):
                        xy = _parse_xy(xy_node)
                        if xy is not None:
                            pts.append(xy)
    return pts


def _rotate_pcb_local(lx: float, ly: float, rot_deg: float) -> tuple[float, float]:
    """Rotate footprint-local ``(lx, ly)`` by KiCad PCB rotation *rot_deg* (CCW in screen coords)."""
    if rot_deg == 0.0:
        return (lx, ly)
    rad = math.radians(rot_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    return (lx * cos_a + ly * sin_a, -lx * sin_a + ly * cos_a)


def _footprint_reference(fp: list[Any]) -> str:
    ref = sexp.get_prop(fp, "Reference")
    if ref:
        return ref
    for txt in sexp.find_all(fp, "fp_text"):
        if len(txt) >= 3 and str(txt[1]) == "reference":
            return str(txt[2])
    return ""


def _footprint_world_bounds(fp: list[Any]) -> tuple[float, float, float, float] | None:
    at_node = sexp.find_first(fp, "at")
    xy = _parse_xy(at_node)
    if xy is None:
        return None
    fx, fy = xy
    rot = (
        sexp.as_float(at_node[3], 0.0)
        if (at_node is not None and len(at_node) >= 4)
        else 0.0
    )
    rot = rot or 0.0

    world_pts: list[tuple[float, float]] = [(fx, fy)]
    for pad in sexp.find_all(fp, "pad"):
        pad_at = _parse_xy(sexp.find_first(pad, "at"))
        pad_sz = _parse_xy(sexp.find_first(pad, "size")) or (1.0, 1.0)
        if pad_at is None:
            continue
        hw, hh = pad_sz[0] / 2.0, pad_sz[1] / 2.0
        for dx in (-hw, hw):
            for dy in (-hh, hh):
                rx, ry = _rotate_pcb_local(pad_at[0] + dx, pad_at[1] + dy, rot)
                world_pts.append((fx + rx, fy + ry))

    for tag in ("fp_line", "fp_rect"):
        for item in sexp.find_all(fp, tag):
            for key in ("start", "end"):
                p = _parse_xy(sexp.find_first(item, key))
                if p is not None:
                    rx, ry = _rotate_pcb_local(p[0], p[1], rot)
                    world_pts.append((fx + rx, fy + ry))

    xs = [p[0] for p in world_pts]
    ys = [p[1] for p in world_pts]
    return (min(xs), min(ys), max(xs), max(ys))


def extract_pcb_board_bounds(pcb_root: list[Any], *, margin_mm: float = 3.0) -> CropBox:
    """Compute the board ``Edge.Cuts`` bounding box in page millimeter coordinates."""
    page_w, page_h = get_paper_size_mm(pcb_root)
    pts = _collect_graphic_points(pcb_root, "Edge.Cuts")

    if not pts:
        # Fallback to footprint bounds if Edge.Cuts is absent
        for fp in sexp.find_all(pcb_root, "footprint"):
            bounds = _footprint_world_bounds(fp)
            if bounds is not None:
                pts.append((bounds[0], bounds[1]))
                pts.append((bounds[2], bounds[3]))

    if not pts:
        return CropBox(
            name="board",
            kind="board",
            x1_mm=0.0,
            y1_mm=0.0,
            x2_mm=page_w,
            y2_mm=page_h,
            label="Full board page",
        )

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    cx1, cy1, cx2, cy2 = _clamp_box(
        min(xs) - margin_mm,
        min(ys) - margin_mm,
        max(xs) + margin_mm,
        max(ys) + margin_mm,
        page_w,
        page_h,
    )
    return CropBox(
        name="board",
        kind="board",
        x1_mm=cx1,
        y1_mm=cy1,
        x2_mm=cx2,
        y2_mm=cy2,
        label="Board outline",
    )


def extract_pcb_ref_crops(
    pcb_root: list[Any],
    refs: Sequence[str],
    *,
    margin_mm: float = 6.0,
    min_span_mm: float = 14.0,
) -> list[CropBox]:
    """Compute 2D detail crop boxes for requested footprint references directly from S-expressions."""
    page_w, page_h = get_paper_size_mm(pcb_root)
    by_ref: dict[str, list[Any]] = {}
    for fp in sexp.find_all(pcb_root, "footprint"):
        ref = _footprint_reference(fp)
        if ref:
            by_ref[ref] = fp

    crops: list[CropBox] = []
    for ref in refs:
        fp = by_ref.get(ref)
        if fp is None:
            available = ", ".join(sorted(by_ref)[:15])
            raise ValueError(
                f"Footprint {ref!r} not found in PCB (sample refs: {available})"
            )
        bounds = _footprint_world_bounds(fp)
        if bounds is None:
            raise ValueError(f"Footprint {ref!r} has no valid (at x y) coordinates")

        x1, y1, x2, y2 = bounds
        x1 -= margin_mm
        y1 -= margin_mm
        x2 += margin_mm
        y2 += margin_mm

        if (x2 - x1) < min_span_mm:
            mid_x = (x1 + x2) / 2.0
            x1, x2 = mid_x - min_span_mm / 2.0, mid_x + min_span_mm / 2.0
        if (y2 - y1) < min_span_mm:
            mid_y = (y1 + y2) / 2.0
            y1, y2 = mid_y - min_span_mm / 2.0, mid_y + min_span_mm / 2.0

        cx1, cy1, cx2, cy2 = _clamp_box(x1, y1, x2, y2, page_w, page_h)
        layer = sexp.atom(fp, "layer", "F.Cu") or "F.Cu"
        is_back = layer.startswith("B.")
        crops.append(
            CropBox(
                name=f"zoom_{_sanitize_name(ref)}",
                kind="zoom_ref",
                x1_mm=cx1,
                y1_mm=cy1,
                x2_mm=cx2,
                y2_mm=cy2,
                label=f"PCB detail {ref} ({layer})",
                refs=(ref,),
                mirrored=is_back,
            )
        )
    return crops


# ---------------------------------------------------------------------------
# Rasterizer cascade (macOS sips -> Linux pdftoppm + PIL)
# ---------------------------------------------------------------------------


def get_png_size(png_path: Path) -> tuple[int, int]:
    """Read ``(width, height)`` directly from a PNG file's IHDR chunk (zero deps)."""
    with png_path.open("rb") as fh:
        header = fh.read(24)
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError(f"Not a valid PNG file: {png_path}")
    width, height = struct.unpack(">II", header[16:24])
    return (width, height)


def rasterize_pdf(
    pdf_path: Path, png_path: Path, *, rasterizer: str, max_dim: int = DEFAULT_MAX_DIM
) -> tuple[int, int]:
    """Convert a single-page PDF to PNG using the selected rasterizer."""
    png_path.parent.mkdir(parents=True, exist_ok=True)
    if rasterizer == "sips":
        proc = subprocess.run(
            [
                "sips",
                "-s",
                "format",
                "png",
                "-Z",
                str(max_dim),
                str(pdf_path),
                "--out",
                str(png_path),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0 or not png_path.is_file():
            raise RuntimeError(
                f"sips PDF rasterization failed: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return get_png_size(png_path)

    if rasterizer == "pdftoppm+pil":
        prefix = png_path.with_suffix("")
        proc = subprocess.run(
            [
                "pdftoppm",
                "-png",
                "-r",
                "300",
                "-singlefile",
                str(pdf_path),
                str(prefix),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        generated = prefix.with_suffix(".png")
        if proc.returncode != 0 or not generated.is_file():
            raise RuntimeError(
                f"pdftoppm failed: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        if generated != png_path:
            shutil.move(str(generated), str(png_path))
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(png_path) as im:
            if max(im.size) > max_dim:
                im.thumbnail((max_dim, max_dim))
                im.save(png_path)
            return im.size

    raise RuntimeError(f"Unsupported rasterizer: {rasterizer!r}")


def crop_png(
    src_png: Path,
    dst_png: Path,
    offset_x: int,
    offset_y: int,
    width: int,
    height: int,
    *,
    rasterizer: str,
) -> tuple[int, int]:
    """Crop ``src_png`` to ``(offset_x, offset_y, width, height)`` and save to ``dst_png``."""
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    if rasterizer == "sips":
        proc = subprocess.run(
            [
                "sips",
                "--cropOffset",
                str(offset_y),
                str(offset_x),
                "-c",
                str(height),
                str(width),
                str(src_png),
                "--out",
                str(dst_png),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0 or not dst_png.is_file():
            raise RuntimeError(
                f"sips crop failed: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return get_png_size(dst_png)

    if rasterizer == "pdftoppm+pil":
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(src_png) as im:
            cropped = im.crop((offset_x, offset_y, offset_x + width, offset_y + height))
            cropped.save(dst_png)
            return cropped.size

    raise RuntimeError(f"Unsupported rasterizer: {rasterizer!r}")


# ---------------------------------------------------------------------------
# Render pipelines (sch & pcb)
# ---------------------------------------------------------------------------


def _record_image(
    name: str,
    kind: str,
    path: Path,
    size_px: tuple[int, int],
    label: str,
    refs: Sequence[str] = (),
    bbox_mm: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "path": str(path.resolve()),
        "width_px": size_px[0],
        "height_px": size_px[1],
        "label": label,
        "refs": list(refs),
        "bbox_mm": list(bbox_mm) if bbox_mm is not None else None,
    }


def run_sch_visual_qa(args: CliArgs) -> dict[str, Any]:
    """Export schematic PDF, rasterize full sheet, and generate targeted/hybrid crops."""
    rasterizer = toolchain.find_rasterizer()
    if rasterizer is None:
        raise toolchain.ToolchainError(
            "No PDF rasterizer found (macOS sips or Linux pdftoppm + PIL required)"
        )

    sch_path = args.input_path.resolve()
    sch_ast = sexp.load_file(sch_path)
    page_w, page_h = get_paper_size_mm(sch_ast)
    crops = extract_sch_crops(
        sch_ast, refs=args.refs, regions=args.regions, full_only=args.full_only
    )

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    _prune_stale_renders(out_dir)

    images: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="vqa_sch_tmp_") as tmp_str:
        tmp_pdf = Path(tmp_str) / f"{sch_path.stem}.pdf"
        toolchain.run_kicad_cli(
            ["sch", "export", "pdf", "--output", str(tmp_pdf), str(sch_path)],
            check=True,
        )
        full_png = out_dir / "full_sheet.png"
        img_w, img_h = rasterize_pdf(tmp_pdf, full_png, rasterizer=rasterizer)
        images.append(
            _record_image(
                name="full_sheet",
                kind="full_sheet",
                path=full_png,
                size_px=(img_w, img_h),
                label="Full schematic sheet",
                bbox_mm=(0.0, 0.0, page_w, page_h),
            )
        )

        for box in crops:
            ox, oy, cw, ch = mm_to_pixel_crop(box, page_w, page_h, img_w, img_h)
            crop_path = out_dir / f"{box.name}.png"
            csize = crop_png(full_png, crop_path, ox, oy, cw, ch, rasterizer=rasterizer)
            images.append(
                _record_image(
                    name=box.name,
                    kind=box.kind,
                    path=crop_path,
                    size_px=csize,
                    label=box.label,
                    refs=box.refs,
                    bbox_mm=(box.x1_mm, box.y1_mm, box.x2_mm, box.y2_mm),
                )
            )

    manifest = {
        "mode": "sch",
        "source": str(sch_path),
        "output_dir": str(out_dir),
        "rasterizer": rasterizer,
        "paper_mm": [page_w, page_h],
        "images": images,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def run_pcb_visual_qa(args: CliArgs) -> dict[str, Any]:
    """Generate the standardized 6-view PCB pack plus optional --iso and --zoom-ref crops."""
    rasterizer = toolchain.find_rasterizer()
    if rasterizer is None:
        raise toolchain.ToolchainError(
            "No PDF rasterizer found (macOS sips or Linux pdftoppm + PIL required)"
        )

    pcb_path = args.input_path.resolve()
    pcb_ast = sexp.load_file(pcb_path)
    page_w, page_h = get_paper_size_mm(pcb_ast)
    board_box = extract_pcb_board_bounds(pcb_ast, margin_mm=3.0)
    zoom_boxes = (
        extract_pcb_ref_crops(pcb_ast, args.zoom_refs) if args.zoom_refs else []
    )

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    _prune_stale_renders(out_dir)

    views_2d = [
        (
            "2d_front_copper_keepout",
            "F.Cu,F.Fab,F.CrtYd,User.Eco1,Edge.Cuts",
            False,
            "2D Front Copper + Keepout",
        ),
        (
            "2d_back_copper_keepout",
            "B.Cu,B.Fab,B.CrtYd,User.Eco1,Edge.Cuts",
            True,
            "2D Back Copper + Keepout (mirrored)",
        ),
        (
            "2d_front_silk_assembly",
            "F.SilkS,F.Mask,F.Fab,Edge.Cuts",
            False,
            "2D Front Silkscreen + Assembly",
        ),
        (
            "2d_back_silk_assembly",
            "B.SilkS,B.Mask,B.Fab,Edge.Cuts",
            True,
            "2D Back Silkscreen + Assembly (mirrored)",
        ),
    ]

    images: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="vqa_pcb_tmp_") as tmp_str:
        tmp_dir = Path(tmp_str)
        full_pages: dict[str, tuple[Path, int, int]] = {}

        for view_name, layers, mirror, label in views_2d:
            pdf_path = tmp_dir / f"{view_name}.pdf"
            full_png = tmp_dir / f"{view_name}_full.png"
            cli_args = [
                "pcb",
                "export",
                "pdf",
                "--output",
                str(pdf_path),
                "--layers",
                layers,
                "--mode-single",
                "--drill-shape-opt",
                "2",
                "--check-zones",
                "--scale",
                "1",
            ]
            if mirror:
                cli_args.append("--mirror")
            cli_args.append(str(pcb_path))

            toolchain.run_kicad_cli(cli_args, check=True)
            img_w, img_h = rasterize_pdf(pdf_path, full_png, rasterizer=rasterizer)
            full_pages[view_name] = (full_png, img_w, img_h)

            ox, oy, cw, ch = mm_to_pixel_crop(
                board_box, page_w, page_h, img_w, img_h, mirrored=mirror
            )
            dst_png = out_dir / f"{view_name}.png"
            csize = crop_png(full_png, dst_png, ox, oy, cw, ch, rasterizer=rasterizer)
            images.append(
                _record_image(
                    name=view_name,
                    kind="pcb_2d",
                    path=dst_png,
                    size_px=csize,
                    label=label,
                    bbox_mm=(
                        board_box.x1_mm,
                        board_box.y1_mm,
                        board_box.x2_mm,
                        board_box.y2_mm,
                    ),
                )
            )

        # --zoom-ref 2D detail crops from the matching copper+keepout full-page raster
        for zbox in zoom_boxes:
            src_key = (
                "2d_back_copper_keepout" if zbox.mirrored else "2d_front_copper_keepout"
            )
            src_png, img_w, img_h = full_pages[src_key]
            ox, oy, cw, ch = mm_to_pixel_crop(
                zbox, page_w, page_h, img_w, img_h, mirrored=zbox.mirrored
            )
            dst_png = out_dir / f"{zbox.name}.png"
            csize = crop_png(src_png, dst_png, ox, oy, cw, ch, rasterizer=rasterizer)
            images.append(
                _record_image(
                    name=zbox.name,
                    kind=zbox.kind,
                    path=dst_png,
                    size_px=csize,
                    label=zbox.label,
                    refs=zbox.refs,
                    bbox_mm=(zbox.x1_mm, zbox.y1_mm, zbox.x2_mm, zbox.y2_mm),
                )
            )

    # 3D top, bottom, and optional isometric views
    views_3d: list[tuple[str, list[str], str]] = [
        ("3d_top", ["--side", "top"], "3D Top View"),
        ("3d_bottom", ["--side", "bottom"], "3D Bottom View"),
    ]
    if args.iso:
        views_3d.append(
            (
                "3d_iso",
                ["--side", "top", "--rotate", "-45,0,35", "--perspective"],
                "3D Isometric View",
            )
        )

    for view_name, extra_args, label in views_3d:
        dst_png = out_dir / f"{view_name}.png"
        toolchain.run_kicad_cli(
            [
                "pcb",
                "render",
                "--output",
                str(dst_png),
                "--width",
                "1600",
                "--height",
                "1200",
                "--quality",
                args.quality,
                *extra_args,
                str(pcb_path),
            ],
            check=True,
        )
        size_px = get_png_size(dst_png)
        images.append(
            _record_image(
                name=view_name,
                kind="pcb_3d",
                path=dst_png,
                size_px=size_px,
                label=label,
            )
        )

    manifest = {
        "mode": "pcb",
        "source": str(pcb_path),
        "output_dir": str(out_dir),
        "rasterizer": rasterizer,
        "paper_mm": [page_w, page_h],
        "quality": args.quality,
        "images": images,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


# ---------------------------------------------------------------------------
# CLI parsing
# ---------------------------------------------------------------------------


def _split_csv_list(values: Sequence[str] | None) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    for raw in values:
        for item in raw.split(","):
            cleaned = item.strip()
            if cleaned:
                result.append(cleaned)
    return result


def _parse_regions(
    values: Sequence[str] | None,
) -> list[tuple[float, float, float, float]]:
    if not values:
        return []
    regions: list[tuple[float, float, float, float]] = []
    for raw in values:
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) != 4:
            raise ValueError(f"--region expects x1,y1,x2,y2 (mm), got {raw!r}")
        coords = tuple(float(p) for p in parts)
        regions.append((coords[0], coords[1], coords[2], coords[3]))
    return regions


def _detect_mode(argv: Sequence[str]) -> tuple[str, list[str]]:
    if argv and argv[0] in ("sch", "pcb"):
        return argv[0], list(argv[1:])

    for token in argv:
        if token.startswith("-"):
            continue
        lower = token.lower()
        if lower.endswith(".kicad_sch"):
            return "sch", list(argv)
        if lower.endswith(".kicad_pcb"):
            return "pcb", list(argv)
        break
    raise ValueError(
        "Unable to determine mode: pass 'sch' or 'pcb' subcommand, or a .kicad_sch/.kicad_pcb file"
    )


def parse_cli_args(argv: Sequence[str] | None = None) -> CliArgs:
    """Parse CLI arguments supporting both explicit subcommands and extension auto-detection."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] in ("-h", "--help"):
        parser = argparse.ArgumentParser(
            prog="visual_qa.py",
            description=(
                "Render KiCad schematic crops or 6-view PCB packs to /tmp/kicad-visual-qa/<stem>-<sha8>/."
            ),
        )
        parser.add_argument(
            "mode",
            nargs="?",
            choices=("sch", "pcb"),
            help="Optional mode (auto-detected by extension)",
        )
        parser.add_argument("input_file", help="Path to .kicad_sch or .kicad_pcb")
        parser.add_argument(
            "--out-dir",
            help="Output directory (default: /tmp/kicad-visual-qa/<stem>-<sha8>/)",
        )
        parser.add_argument(
            "--ref",
            action="append",
            help="Schematic: comma-separated component refs to crop",
        )
        parser.add_argument(
            "--region", action="append", help="Schematic: x1,y1,x2,y2 mm region to crop"
        )
        parser.add_argument(
            "--full-only", action="store_true", help="Schematic: render full sheet only"
        )
        parser.add_argument(
            "--zoom-ref",
            action="append",
            help="PCB: comma-separated footprint refs for 2D zoom crops",
        )
        parser.add_argument(
            "--iso", action="store_true", help="PCB: include angled 3D isometric view"
        )
        parser.add_argument(
            "--quality",
            choices=("basic", "high"),
            default="high",
            help="PCB 3D render quality",
        )
        parser.parse_args(raw)

    mode, rest = _detect_mode(raw)
    parser = argparse.ArgumentParser(prog=f"visual_qa.py {mode}")
    parser.add_argument("input_file", help=f"Path to .kicad_{mode} file")
    parser.add_argument(
        "--out-dir",
        help="Output directory (default: /tmp/kicad-visual-qa/<stem>-<sha8>/)",
    )
    if mode == "sch":
        parser.add_argument(
            "--ref", action="append", help="Comma-separated component refs to crop"
        )
        parser.add_argument(
            "--region", action="append", help="Explicit x1,y1,x2,y2 mm crop region"
        )
        parser.add_argument(
            "--full-only", action="store_true", help="Render full sheet only"
        )
    else:
        parser.add_argument(
            "--zoom-ref",
            action="append",
            help="Comma-separated footprint refs for 2D detail crops",
        )
        parser.add_argument(
            "--iso", action="store_true", help="Include 3D isometric render"
        )
        parser.add_argument(
            "--quality",
            choices=("basic", "high"),
            default="high",
            help="3D render quality",
        )

    ns = parser.parse_args(rest)
    input_path = Path(ns.input_file)
    out_dir = Path(ns.out_dir) if ns.out_dir else default_out_dir(input_path)

    return CliArgs(
        mode=mode,
        input_path=input_path,
        out_dir=out_dir,
        refs=_split_csv_list(getattr(ns, "ref", None)),
        regions=_parse_regions(getattr(ns, "region", None)),
        full_only=bool(getattr(ns, "full_only", False)),
        zoom_refs=_split_csv_list(getattr(ns, "zoom_ref", None)),
        iso=bool(getattr(ns, "iso", False)),
        quality=str(getattr(ns, "quality", "high")),
    )


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_cli_args(argv)
        if not args.input_path.is_file():
            raise FileNotFoundError(f"Input file not found: {args.input_path}")
        manifest = (
            run_sch_visual_qa(args) if args.mode == "sch" else run_pcb_visual_qa(args)
        )
    except (
        ValueError,
        FileNotFoundError,
        toolchain.ToolchainError,
        RuntimeError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for img in manifest["images"]:
        print(img["path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
