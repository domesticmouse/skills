#!/usr/bin/env python3
"""Standalone static geometry, collision, and BOM linter for KiCad 10 schematics.

Python 3.9+ stdlib-only. Reuses ``kicad_hw.sexp`` for S-expression parsing.

Hard errors (exit non-zero):
  - ``WIRE_THROUGH_PIN``: wire segment interior passes through a placed pin.
  - ``OFF_GRID``: symbol origin, wire endpoint, junction, or label off 1.27 mm grid.
  - ``MISSING_LIB_SYMBOL``: placed symbol ``lib_id`` missing from ``lib_symbols``.
  - ``DUPLICATE_REF``: duplicate component reference + unit pair.
  - ``BAD_FOOTPRINT``: non-empty ``Footprint`` missing ``Library:Footprint`` prefix.

Warnings (non-fatal; ``MISSING_BOM`` promoted to error with ``--strict-bom``):
  - ``WIRE_OVER_BODY``: wire segment crossing a symbol's graphical body bbox.
  - ``LABEL_OVERLAP``: estimated visible label overlap (label/label, label/pin, label/wire).
  - ``MISSING_BOM``: missing ``MPN``, ``Manufacturer``, or ``LCSC`` on non-DNP in-BOM parts.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
from kicad_hw import sexp

GRID_MM = 1.27
GRID_TOL_MM = 0.005
COORD_EPS_MM = 0.01
REQUIRED_BOM_FIELDS = ("MPN", "Manufacturer", "LCSC")

_UNIT_SUBSYM_RE = re.compile(r"_(\d+)_(\d+)$")


@dataclass(frozen=True)
class Finding:
    """Single lint finding."""

    code: str
    severity: str  # "error" | "warning"
    message: str
    location: tuple[float, float] | None = None
    ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.location is not None:
            d["location"] = {
                "x": round(self.location[0], 4),
                "y": round(self.location[1], 4),
            }
        if self.ref is not None:
            d["ref"] = self.ref
        return d


@dataclass
class LintReport:
    """Collection of static lint findings."""

    findings: list[Finding] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "errors": [f.to_dict() for f in self.errors],
            "warnings": [f.to_dict() for f in self.warnings],
        }


def is_on_grid(val: float, grid: float = GRID_MM, tol: float = GRID_TOL_MM) -> bool:
    """Return True if *val* lies on the *grid* spacing within *tol* mm."""
    nearest = round(val / grid) * grid
    return abs(val - nearest) <= tol


def _rot_sincos(rot_deg: float) -> tuple[float, float]:
    norm = rot_deg % 360.0
    if abs(norm) < 1e-6:
        return (0.0, 1.0)
    if abs(norm - 90.0) < 1e-6:
        return (1.0, 0.0)
    if abs(norm - 180.0) < 1e-6:
        return (0.0, -1.0)
    if abs(norm - 270.0) < 1e-6:
        return (-1.0, 0.0)
    rad = math.radians(norm)
    return (math.sin(rad), math.cos(rad))


def transform_sym_point(
    sym_x: float,
    sym_y: float,
    px: float,
    py: float,
    rot: float = 0.0,
    mirror: str | None = None,
) -> tuple[float, float]:
    """Transform a symbol-local Y-up point to schematic Y-down world coordinates."""
    lx, ly = px, py
    if mirror == "x":
        ly = -ly
    elif mirror == "y":
        lx = -lx
    s, c = _rot_sincos(rot)
    rx = lx * c - ly * s
    ry = lx * s + ly * c
    return (round(sym_x + rx, 4), round(sym_y - ry, 4))


def _parse_at(node: list[Any]) -> tuple[float, float, float] | None:
    at = sexp.find_first(node, "at")
    if at is None or len(at) < 3:
        return None
    x = sexp.as_float(at[1])
    y = sexp.as_float(at[2])
    if x is None or y is None:
        return None
    rot = sexp.as_float(at[3], 0.0) if len(at) >= 4 else 0.0
    return (x, y, rot if rot is not None else 0.0)


def _is_hidden_property(prop_node: list[Any]) -> bool:
    hide_direct = sexp.find_first(prop_node, "hide")
    if hide_direct is not None and (
        len(hide_direct) == 1 or str(hide_direct[1]) == "yes"
    ):
        return True
    effects = sexp.find_first(prop_node, "effects")
    if effects is not None:
        for child in effects[1:]:
            if isinstance(child, list) and sexp.is_tagged(child, "hide"):
                if len(child) == 1 or str(child[1]) == "yes":
                    return True
            elif isinstance(child, sexp.Symbol) and str(child) == "hide":
                return True
    return False


def _extract_lib_symbol_geometry(
    lib_sym: list[Any],
) -> tuple[
    dict[int, list[tuple[str, float, float]]], dict[int, list[tuple[float, float]]]
]:
    """Extract per-unit pin positions and graphical body sample points from a lib_symbol."""
    pins_by_unit: dict[int, list[tuple[str, float, float]]] = {}
    body_pts_by_unit: dict[int, list[tuple[float, float]]] = {}

    for sub in sexp.find_all(lib_sym, "symbol"):
        if len(sub) < 2 or isinstance(sub[1], list):
            continue
        sub_name = str(sub[1])
        m = _UNIT_SUBSYM_RE.search(sub_name)
        unit = int(m.group(1)) if m else 0
        style = int(m.group(2)) if m else 1
        if style not in (0, 1):
            continue

        # Pins
        for pin in sexp.find_all(sub, "pin"):
            at = _parse_at(pin)
            if at is None:
                continue
            num_node = sexp.find_first(pin, "number")
            num = str(num_node[1]) if num_node and len(num_node) >= 2 else ""
            pins_by_unit.setdefault(unit, []).append((num, at[0], at[1]))

        # Graphical primitives for body bbox
        pts = body_pts_by_unit.setdefault(unit, [])
        for rect in sexp.find_all(sub, "rectangle"):
            for tag in ("start", "end"):
                pt = sexp.find_first(rect, tag)
                if pt and len(pt) >= 3:
                    fx, fy = sexp.as_float(pt[1]), sexp.as_float(pt[2])
                    if fx is not None and fy is not None:
                        pts.append((fx, fy))
        for poly in sexp.find_all(sub, "polyline"):
            pts_node = sexp.find_first(poly, "pts")
            if pts_node:
                for xy in sexp.find_all(pts_node, "xy"):
                    if len(xy) >= 3:
                        fx, fy = sexp.as_float(xy[1]), sexp.as_float(xy[2])
                        if fx is not None and fy is not None:
                            pts.append((fx, fy))
        for circ in sexp.find_all(sub, "circle"):
            center = sexp.find_first(circ, "center")
            rad = sexp.as_float(sexp.atom(circ, "radius"))
            if center and len(center) >= 3 and rad is not None:
                cx, cy = sexp.as_float(center[1]), sexp.as_float(center[2])
                if cx is not None and cy is not None:
                    pts.extend([(cx - rad, cy - rad), (cx + rad, cy + rad)])
        for arc in sexp.find_all(sub, "arc"):
            for tag in ("start", "mid", "end"):
                pt = sexp.find_first(arc, tag)
                if pt and len(pt) >= 3:
                    fx, fy = sexp.as_float(pt[1]), sexp.as_float(pt[2])
                    if fx is not None and fy is not None:
                        pts.append((fx, fy))

    return pins_by_unit, body_pts_by_unit


def _point_on_segment_interior(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    eps: float = COORD_EPS_MM,
) -> bool:
    """Return True if (px, py) lies strictly in the interior of segment (x1,y1)-(x2,y2)."""
    # Exclude endpoints
    if math.hypot(px - x1, py - y1) <= eps or math.hypot(px - x2, py - y2) <= eps:
        return False
    dx = x2 - x1
    dy = y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < eps * eps:
        return False
    t = ((px - x1) * dx + (py - y1) * dy) / seg_len_sq
    if t <= 0.0 or t >= 1.0:
        return False
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y) <= eps


def _segment_intersects_aabb(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    min_x: float,
    min_y: float,
    max_x: float,
    max_y: float,
) -> bool:
    """Liang-Barsky segment vs axis-aligned bounding box intersection test."""
    if min_x >= max_x or min_y >= max_y:
        return False
    dx = x2 - x1
    dy = y2 - y1
    p = (-dx, dx, -dy, dy)
    q = (x1 - min_x, max_x - x1, y1 - min_y, max_y - y1)
    u1, u2 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) < 1e-12:
            if qi < 0.0:
                return False
        else:
            t = qi / pi
            if pi < 0.0:
                if t > u2:
                    return False
                u1 = max(u1, t)
            else:
                if t < u1:
                    return False
                u2 = min(u2, t)
    return u1 <= u2


def _aabb_overlaps(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    shrink: float = 0.05,
) -> bool:
    return (
        a[0] + shrink < b[2] - shrink
        and a[2] - shrink > b[0] + shrink
        and a[1] + shrink < b[3] - shrink
        and a[3] - shrink > b[1] + shrink
    )


def _estimate_text_bbox(
    text: str,
    x: float,
    y: float,
    rot: float,
    effects_node: list[Any] | None,
) -> tuple[float, float, float, float]:
    """Estimate visible text AABB in schematic coordinates."""
    font_w, font_h = 1.27, 1.27
    h_align = "center"
    v_align = "middle"

    if effects_node is not None:
        font = sexp.find_first(effects_node, "font")
        if font is not None:
            size = sexp.find_first(font, "size")
            if size is not None and len(size) >= 3:
                fw = sexp.as_float(size[1], 1.27)
                fh = sexp.as_float(size[2], 1.27)
                if fw is not None:
                    font_w = fw
                if fh is not None:
                    font_h = fh
        justify = sexp.find_first(effects_node, "justify")
        if justify is not None:
            for item in justify[1:]:
                s = str(item)
                if s in ("left", "right"):
                    h_align = s
                elif s in ("top", "bottom"):
                    v_align = s

    width = max(len(text), 1) * font_w * 0.78
    height = font_h * 1.05

    # Compute unrotated box relative to anchor (x, y)
    if h_align == "left":
        lx0, lx1 = 0.0, width
    elif h_align == "right":
        lx0, lx1 = -width, 0.0
    else:
        lx0, lx1 = -width / 2.0, width / 2.0

    if v_align == "top":
        ly0, ly1 = 0.0, height
    elif v_align == "bottom":
        ly0, ly1 = -height, 0.0
    else:
        ly0, ly1 = -height / 2.0, height / 2.0

    # Handle 90/270 degree text rotation
    norm = rot % 180.0
    if abs(norm - 90.0) < 45.0:
        return (x + ly0, y - lx1, x + ly1, y - lx0)
    return (x + lx0, y + ly0, x + lx1, y + ly1)


def lint_schematic_ast(ast: list[Any], *, strict_bom: bool = False) -> LintReport:
    """Run all static lint checks against a parsed ``.kicad_sch`` S-expression AST."""
    report = LintReport()
    if not sexp.is_tagged(ast, "kicad_sch"):
        report.findings.append(
            Finding(
                "INVALID_SCHEMA", "error", "Root S-expression is not (kicad_sch ...)"
            )
        )
        return report

    # 1. Index lib_symbols
    lib_symbols_node = sexp.find_first(ast, "lib_symbols")
    lib_defs: dict[str, list[Any]] = {}
    lib_geom: dict[
        str,
        tuple[
            dict[int, list[tuple[str, float, float]]],
            dict[int, list[tuple[float, float]]],
        ],
    ] = {}
    if lib_symbols_node is not None:
        for sym in sexp.find_all(lib_symbols_node, "symbol"):
            if len(sym) >= 2 and not isinstance(sym[1], list):
                lib_id = str(sym[1])
                lib_defs[lib_id] = sym
                lib_geom[lib_id] = _extract_lib_symbol_geometry(sym)

    # 2. Collect wires, junctions, labels
    wires: list[tuple[float, float, float, float]] = []
    for wire in sexp.find_all(ast, "wire"):
        pts = sexp.find_first(wire, "pts")
        if pts is None:
            continue
        xys = sexp.find_all(pts, "xy")
        coords: list[tuple[float, float]] = []
        for xy in xys:
            if len(xy) >= 3:
                fx, fy = sexp.as_float(xy[1]), sexp.as_float(xy[2])
                if fx is not None and fy is not None:
                    coords.append((fx, fy))
                    if not (is_on_grid(fx) and is_on_grid(fy)):
                        report.findings.append(
                            Finding(
                                "OFF_GRID",
                                "error",
                                f"Wire endpoint ({fx}, {fy}) is off the {GRID_MM} mm grid",
                                location=(fx, fy),
                            )
                        )
        for i in range(len(coords) - 1):
            wires.append(
                (coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
            )

    for junc in sexp.find_all(ast, "junction"):
        at = _parse_at(junc)
        if at is not None and not (is_on_grid(at[0]) and is_on_grid(at[1])):
            report.findings.append(
                Finding(
                    "OFF_GRID",
                    "error",
                    f"Junction ({at[0]}, {at[1]}) is off the {GRID_MM} mm grid",
                    location=(at[0], at[1]),
                )
            )

    # Visible labels: (kind, owner_ref, text, origin_xy, bbox)
    visible_labels: list[
        tuple[
            str, str | None, str, tuple[float, float], tuple[float, float, float, float]
        ]
    ] = []
    for tag in ("label", "global_label", "hierarchical_label"):
        for lbl in sexp.find_all(ast, tag):
            if len(lbl) < 2 or isinstance(lbl[1], list):
                continue
            text = str(lbl[1])
            at = _parse_at(lbl)
            if at is None:
                continue
            if not (is_on_grid(at[0]) and is_on_grid(at[1])):
                report.findings.append(
                    Finding(
                        "OFF_GRID",
                        "error",
                        f"{tag} '{text}' at ({at[0]}, {at[1]}) is off the {GRID_MM} mm grid",
                        location=(at[0], at[1]),
                    )
                )
            bbox = _estimate_text_bbox(
                text, at[0], at[1], at[2], sexp.find_first(lbl, "effects")
            )
            visible_labels.append((tag, None, text, (at[0], at[1]), bbox))

    # 3. Inspect placed symbols
    seen_ref_units: dict[tuple[str, int], tuple[float, float]] = {}
    placed_pins: list[tuple[str, str, float, float]] = []  # (ref, pin_num, wx, wy)
    placed_bodies: list[
        tuple[str, tuple[float, float, float, float]]
    ] = []  # (ref, world_bbox)

    for sym in sexp.find_all(ast, "symbol"):
        lib_id = sexp.atom(sym, "lib_id")
        if lib_id is None:
            continue
        at = _parse_at(sym)
        if at is None:
            continue
        sx, sy, srot = at
        mirror = sexp.atom(sym, "mirror")
        unit = sexp.as_int(sexp.atom(sym, "unit"), 1) or 1
        ref = sexp.get_prop(sym, "Reference", "") or ""
        props = sexp.get_props(sym)

        # Off-grid symbol origin
        if not (is_on_grid(sx) and is_on_grid(sy)):
            report.findings.append(
                Finding(
                    "OFF_GRID",
                    "error",
                    f"Symbol {ref or lib_id} origin ({sx}, {sy}) is off the {GRID_MM} mm grid",
                    location=(sx, sy),
                    ref=ref or None,
                )
            )

        # Missing lib_symbols definition
        if lib_id not in lib_defs:
            report.findings.append(
                Finding(
                    "MISSING_LIB_SYMBOL",
                    "error",
                    f"Symbol {ref or '?'} references undefined lib_id '{lib_id}'",
                    location=(sx, sy),
                    ref=ref or None,
                )
            )

        # Duplicate refdes (same Reference + same unit)
        if ref and not ref.endswith("?"):
            key = (ref, unit)
            if key in seen_ref_units:
                report.findings.append(
                    Finding(
                        "DUPLICATE_REF",
                        "error",
                        f"Duplicate reference '{ref}' (unit {unit}) at ({sx}, {sy})",
                        location=(sx, sy),
                        ref=ref,
                    )
                )
            else:
                seen_ref_units[key] = (sx, sy)

        # Non-empty Footprint missing Library:Footprint prefix
        fp = props.get("Footprint", "").strip()
        if fp:
            parts = fp.split(":", 1)
            if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
                report.findings.append(
                    Finding(
                        "BAD_FOOTPRINT",
                        "error",
                        f"Symbol {ref or lib_id} has Footprint '{fp}' missing 'Library:Footprint' prefix",
                        location=(sx, sy),
                        ref=ref or None,
                    )
                )

        # BOM completeness check on non-DNP, non-power, in-BOM components
        is_dnp = sexp.atom(sym, "dnp") == "yes"
        in_bom = sexp.atom(sym, "in_bom", "yes") != "no"
        is_power = ref.startswith("#") or (
            lib_id in lib_defs
            and sexp.find_first(lib_defs[lib_id], "power") is not None
        )
        if in_bom and not is_dnp and not is_power:
            missing_fields = [
                f for f in REQUIRED_BOM_FIELDS if not props.get(f, "").strip()
            ]
            if missing_fields:
                report.findings.append(
                    Finding(
                        "MISSING_BOM",
                        "error" if strict_bom else "warning",
                        f"Symbol {ref or lib_id} missing BOM field(s): {', '.join(missing_fields)}",
                        location=(sx, sy),
                        ref=ref or None,
                    )
                )

        # Visible symbol Reference/Value labels
        for prop_node in sexp.find_all(sym, "property"):
            if (
                len(prop_node) < 3
                or isinstance(prop_node[1], list)
                or isinstance(prop_node[2], list)
            ):
                continue
            pname = str(prop_node[1])
            pval = str(prop_node[2])
            if not pval.strip() or _is_hidden_property(prop_node):
                continue
            pat = _parse_at(prop_node)
            if pat is None:
                continue
            bbox = _estimate_text_bbox(
                pval, pat[0], pat[1], pat[2], sexp.find_first(prop_node, "effects")
            )
            visible_labels.append(
                (f"prop:{pname}", ref or None, pval, (pat[0], pat[1]), bbox)
            )

        # Transform pins and body bbox from lib_defs
        if lib_id in lib_geom:
            pins_by_unit, body_pts_by_unit = lib_geom[lib_id]
            unit_pins = list(pins_by_unit.get(0, [])) + list(pins_by_unit.get(unit, []))
            for pnum, px, py in unit_pins:
                wx, wy = transform_sym_point(sx, sy, px, py, srot, mirror)
                placed_pins.append((ref or lib_id, pnum, wx, wy))

            raw_pts = list(body_pts_by_unit.get(0, [])) + list(
                body_pts_by_unit.get(unit, [])
            )
            if raw_pts:
                world_pts = [
                    transform_sym_point(sx, sy, bx, by, srot, mirror)
                    for bx, by in raw_pts
                ]
                xs = [p[0] for p in world_pts]
                ys = [p[1] for p in world_pts]
                min_x, max_x = min(xs), max(xs)
                min_y, max_y = min(ys), max(ys)
                if (max_x - min_x) > 0.2 and (max_y - min_y) > 0.2:
                    placed_bodies.append((ref or lib_id, (min_x, min_y, max_x, max_y)))

    # 4. Wire-through-pin collisions (hard error)
    for x1, y1, x2, y2 in wires:
        for ref, pnum, px, py in placed_pins:
            if _point_on_segment_interior(px, py, x1, y1, x2, y2):
                report.findings.append(
                    Finding(
                        "WIRE_THROUGH_PIN",
                        "error",
                        f"Wire ({x1}, {y1})-({x2}, {y2}) passes through {ref} pin {pnum} at ({px}, {py})",
                        location=(px, py),
                        ref=ref,
                    )
                )

    # 5. Wire crossing symbol body bbox (warning)
    for x1, y1, x2, y2 in wires:
        for ref, (bmin_x, bmin_y, bmax_x, bmax_y) in placed_bodies:
            # Shrink slightly so pins sitting on the body perimeter do not false-positive
            margin = 0.1
            if _segment_intersects_aabb(
                x1,
                y1,
                x2,
                y2,
                bmin_x + margin,
                bmin_y + margin,
                bmax_x - margin,
                bmax_y - margin,
            ):
                report.findings.append(
                    Finding(
                        "WIRE_OVER_BODY",
                        "warning",
                        f"Wire ({x1}, {y1})-({x2}, {y2}) crosses symbol {ref} body",
                        location=((x1 + x2) / 2.0, (y1 + y2) / 2.0),
                        ref=ref,
                    )
                )

    # 6. Visible label overlaps (warning): label-on-label, label-on-pin, label-on-wire
    n_lbl = len(visible_labels)
    for i in range(n_lbl):
        kind_a, ref_a, text_a, orig_a, box_a = visible_labels[i]
        # Label-on-label
        for j in range(i + 1, n_lbl):
            kind_b, ref_b, text_b, _orig_b, box_b = visible_labels[j]
            if _aabb_overlaps(box_a, box_b):
                report.findings.append(
                    Finding(
                        "LABEL_OVERLAP",
                        "warning",
                        f"Visible label '{text_a}' ({ref_a or kind_a}) overlaps '{text_b}' ({ref_b or kind_b})",
                        location=orig_a,
                        ref=ref_a or ref_b,
                    )
                )

        # Label-on-pin
        for pref, pnum, px, py in placed_pins:
            if (box_a[0] + 0.05 < px < box_a[2] - 0.05) and (
                box_a[1] + 0.05 < py < box_a[3] - 0.05
            ):
                report.findings.append(
                    Finding(
                        "LABEL_OVERLAP",
                        "warning",
                        f"Visible label '{text_a}' ({ref_a or kind_a}) overlaps {pref} pin {pnum}",
                        location=(px, py),
                        ref=ref_a or pref,
                    )
                )

        # Label-on-wire (shrink interior so net labels anchored on a wire endpoint don't false-positive)
        margin = 0.15
        if (box_a[2] - box_a[0]) > 2 * margin and (box_a[3] - box_a[1]) > 2 * margin:
            for x1, y1, x2, y2 in wires:
                if _segment_intersects_aabb(
                    x1,
                    y1,
                    x2,
                    y2,
                    box_a[0] + margin,
                    box_a[1] + margin,
                    box_a[2] - margin,
                    box_a[3] - margin,
                ):
                    report.findings.append(
                        Finding(
                            "LABEL_OVERLAP",
                            "warning",
                            f"Visible label '{text_a}' ({ref_a or kind_a}) overlaps wire ({x1}, {y1})-({x2}, {y2})",
                            location=orig_a,
                            ref=ref_a,
                        )
                    )
                    break

    return report


def lint_schematic_text(text: str, *, strict_bom: bool = False) -> LintReport:
    """Parse and lint KiCad schematic S-expression text."""
    ast = sexp.parse(text)
    return lint_schematic_ast(ast, strict_bom=strict_bom)


def lint_schematic_file(path: Path | str, *, strict_bom: bool = False) -> LintReport:
    """Read, parse, and lint a ``.kicad_sch`` file."""
    p = Path(path)
    return lint_schematic_text(p.read_text(encoding="utf-8"), strict_bom=strict_bom)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Static geometry, collision, and BOM linter for KiCad 10 .kicad_sch files."
    )
    parser.add_argument("schematic", help="Path to .kicad_sch file")
    parser.add_argument(
        "--strict-bom",
        action="store_true",
        help="Promote missing MPN/Manufacturer/LCSC on non-DNP parts from warning to hard error",
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="Emit JSON output"
    )
    args = parser.parse_args(argv)

    report = lint_schematic_file(args.schematic, strict_bom=args.strict_bom)
    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        for f in report.errors:
            print(f"ERROR [{f.code}] {f.message}")
        for f in report.warnings:
            print(f"WARN  [{f.code}] {f.message}")
        status = "PASS" if report.ok else "FAIL"
        print(
            f"sch_lint: {status} ({len(report.errors)} errors, {len(report.warnings)} warnings)"
        )

    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
