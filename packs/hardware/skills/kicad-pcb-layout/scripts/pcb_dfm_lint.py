#!/usr/bin/env python3
"""Standalone pure-Python DFM and Fab Preset linter for KiCad 10 ``.kicad_pcb`` files.

Works identically under both system ``python3`` and ``KICAD_PYTHON`` (zero ``pcbnew``
dependency — parses KiCad 10 S-expressions directly via ``kicad_hw.sexp``).

Hard errors (exit non-zero):
  - ``VP-001``: Untented/unfilled via overlapping an SMD pad.
  - ``KO-001``: Copper track, via, or pad intruding into a keepout polygon.
  - ``FP-VIA-SIZE`` / ``FP-VIA-DRILL`` / ``FP-VIA-ANNULAR`` / ``FP-TRACK-WIDTH`` /
    ``FP-COPPER-EDGE``: Fab Preset floor violations.
  - ``PM-002``: Footprint courtyard or copper overhanging or violating board edge clearance.

Warnings (non-fatal unless ``--strict``):
  - ``DC-001``: IC power pin lacking a local ``<=1 uF`` ceramic bypass capacitor within ``3.0 mm``.
  - ``FD-001``: SMD-populated copper side missing ``>=3`` fiducials.
  - ``SILK-REV``: Missing silkscreen revision label.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
from kicad_hw import fab_presets, mechanical_anchors, sexp

_EPS = 1e-6
_COURTYARD_EDGE_CLEARANCE_MM = 0.50
_DECOUPLING_MAX_DIST_MM = 3.0
_BULK_CAP_THRESHOLD_UF = 1.0

_CAP_UNIT_TO_UF = {
    "p": 1e-6,
    "n": 1e-3,
    "u": 1.0,
    "µ": 1.0,
    "μ": 1.0,
    "m": 1e3,
}
_CAP_IEC_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+)([pnuµμm])(\d+)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_CAP_STD_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*([pnuµμm])f?(?![A-Za-z])",
    re.IGNORECASE,
)
_CAP_FARAD_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*f(?![A-Za-z])",
    re.IGNORECASE,
)

_GND_NET_RE = re.compile(r"^/?(gnd|agnd|dgnd|pgnd|vss|0v|com|gndref)$", re.IGNORECASE)
_PWR_NET_RE = re.compile(
    r"^/?([+-]\d+(\.\d+)?v|vcc|vdd|vee|vin|vbus|vbat|3v3|5v|12v|24v|avcc|dvcc|avdd|dvdd)$",
    re.IGNORECASE,
)
_REV_LABEL_RE = re.compile(r"\b(rev\.?\s*[a-z0-9]+|v\d+\.\d+)\b", re.IGNORECASE)
_IC_REF_RE = re.compile(r"^(U|IC)\d+$", re.IGNORECASE)
_CAP_REF_RE = re.compile(r"^C\d+$", re.IGNORECASE)


@dataclass(frozen=True)
class DfmFinding:
    """A single DFM lint finding."""

    rule_id: str
    severity: str  # "error", "warning", or "info"
    message: str
    ref: str = ""
    pad: str = ""
    layer: str = ""
    x_mm: float | None = None
    y_mm: float | None = None
    measured_mm: float | None = None
    limit_mm: float | None = None
    center_in_pad: bool | None = None


@dataclass
class DfmReport:
    """Structured output of :func:`lint_pcb`."""

    board: str
    fab_preset: str
    strict: bool
    errors: list[DfmFinding] = field(default_factory=list)
    warnings: list[DfmFinding] = field(default_factory=list)
    advisories: list[DfmFinding] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "board": self.board,
            "fab_preset": self.fab_preset,
            "strict": self.strict,
            "passed": self.passed,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "advisory_count": len(self.advisories),
            "errors": [asdict(f) for f in self.errors],
            "warnings": [asdict(f) for f in self.warnings],
            "advisories": [asdict(f) for f in self.advisories],
        }


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _parse_capacitance_uf(value: str) -> float | None:
    """Parse a capacitor Value string (e.g. ``100nF``, ``10uF``, ``2u2``) into microfarads."""
    if not value:
        return None
    m = _CAP_IEC_RE.search(value)
    if m:
        unit = m.group(2).lower()
        return float(f"{m.group(1)}.{m.group(3)}") * _CAP_UNIT_TO_UF[unit]
    m = _CAP_STD_RE.search(value)
    if m:
        unit = m.group(2).lower()
        return float(m.group(1)) * _CAP_UNIT_TO_UF[unit]
    m = _CAP_FARAD_RE.search(value)
    if m:
        return float(m.group(1)) * 1e6
    return None


def _is_bulk_capacitor(lib_fp: str, value: str) -> bool:
    """Return True if capacitor is bulk (electrolytic/tantalum footprint or > 1 uF)."""
    low_fp = lib_fp.lower()
    if "cp_" in low_fp or "elec" in low_fp or "tant" in low_fp:
        return True
    cap_uf = _parse_capacitance_uf(value)
    return cap_uf is not None and cap_uf > _BULK_CAP_THRESHOLD_UF + _EPS


def _local_to_world(
    fx: float, fy: float, frot_deg: float, lx: float, ly: float
) -> tuple[float, float]:
    rad = math.radians(-frot_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (fx + lx * c - ly * s, fy + lx * s + ly * c)


def _point_in_polygon(
    x: float, y: float, polygon: Sequence[tuple[float, float]]
) -> bool:
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _point_to_seg_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-15:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    def _ccw(
        p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]
    ) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2 = _ccw(a1, a2, b1), _ccw(a1, a2, b2)
    d3, d4 = _ccw(b1, b2, a1), _ccw(b1, b2, a2)
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    )


def _circle_intersects_polygon(
    cx: float, cy: float, r: float, polygon: Sequence[tuple[float, float]]
) -> bool:
    if len(polygon) < 3:
        return False
    if _point_in_polygon(cx, cy, polygon):
        return True
    n = len(polygon)
    for i in range(n):
        if _point_to_seg_dist(cx, cy, *polygon[i], *polygon[(i + 1) % n]) < r - _EPS:
            return True
    return False


def _segment_intersects_polygon(
    p1: tuple[float, float],
    p2: tuple[float, float],
    polygon: Sequence[tuple[float, float]],
) -> bool:
    if len(polygon) < 3:
        return False
    if _point_in_polygon(p1[0], p1[1], polygon) or _point_in_polygon(
        p2[0], p2[1], polygon
    ):
        return True
    n = len(polygon)
    for i in range(n):
        if _segments_intersect(p1, p2, polygon[i], polygon[(i + 1) % n]):
            return True
    return False


def _extract_board_edges(
    root: list[Any],
) -> tuple[
    list[tuple[tuple[float, float], tuple[float, float]]],
    tuple[float, float, float, float] | None,
]:
    """Extract Edge.Cuts segments and overall board bounding box."""
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    xs: list[float] = []
    ys: list[float] = []

    for node in sexp.find_all(root, "gr_line"):
        if sexp.atom(node, "layer") != "Edge.Cuts":
            continue
        st = sexp.find_first(node, "start")
        en = sexp.find_first(node, "end")
        if st and en and len(st) >= 3 and len(en) >= 3:
            p1 = (sexp.as_float(st[1], 0.0) or 0.0, sexp.as_float(st[2], 0.0) or 0.0)
            p2 = (sexp.as_float(en[1], 0.0) or 0.0, sexp.as_float(en[2], 0.0) or 0.0)
            edges.append((p1, p2))
            xs.extend([p1[0], p2[0]])
            ys.extend([p1[1], p2[1]])

    for node in sexp.find_all(root, "gr_rect"):
        if sexp.atom(node, "layer") != "Edge.Cuts":
            continue
        st = sexp.find_first(node, "start")
        en = sexp.find_first(node, "end")
        if st and en and len(st) >= 3 and len(en) >= 3:
            x1, y1 = sexp.as_float(st[1], 0.0) or 0.0, sexp.as_float(st[2], 0.0) or 0.0
            x2, y2 = sexp.as_float(en[1], 0.0) or 0.0, sexp.as_float(en[2], 0.0) or 0.0
            pts = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
            for i in range(4):
                edges.append((pts[i], pts[(i + 1) % 4]))
            xs.extend([x1, x2])
            ys.extend([y1, y2])

    for node in sexp.find_all(root, "gr_poly"):
        if sexp.atom(node, "layer") != "Edge.Cuts":
            continue
        pts_node = sexp.find_first(node, "pts")
        if pts_node:
            pts = [
                (sexp.as_float(xy[1], 0.0) or 0.0, sexp.as_float(xy[2], 0.0) or 0.0)
                for xy in sexp.find_all(pts_node, "xy")
                if len(xy) >= 3
            ]
            for i in range(len(pts)):
                edges.append((pts[i], pts[(i + 1) % len(pts)]))
                xs.append(pts[i][0])
                ys.append(pts[i][1])

    bbox = (min(xs), min(ys), max(xs), max(ys)) if xs and ys else None
    return edges, bbox


def _expand_layers(layer_tokens: Sequence[str]) -> set[str]:
    out: set[str] = set()
    for tok in layer_tokens:
        if tok == "*.Cu":
            out.update({"F.Cu", "B.Cu"})
        elif tok in ("F.Cu", "B.Cu") or tok.startswith("In"):
            out.add(tok)
    return out


def _extract_keepouts(root: list[Any]) -> list[dict[str, Any]]:
    keepouts: list[dict[str, Any]] = []

    def _parse_zone(
        zone: list[Any],
        source: str,
        fp_xform: tuple[float, float, float] | None = None,
    ) -> None:
        ko = sexp.find_first(zone, "keepout")
        if ko is None:
            return
        layers_node = sexp.find_first(zone, "layers")
        if layers_node is not None:
            layers = _expand_layers([str(x) for x in layers_node[1:]])
        else:
            single = sexp.atom(zone, "layer")
            layers = _expand_layers([single]) if single else {"F.Cu", "B.Cu"}
        poly_node = sexp.find_first(zone, "polygon")
        pts_node = sexp.find_first(poly_node, "pts") if poly_node else None
        if pts_node is None:
            return
        pts: list[tuple[float, float]] = []
        for xy in sexp.find_all(pts_node, "xy"):
            if len(xy) >= 3:
                lx = sexp.as_float(xy[1], 0.0) or 0.0
                ly = sexp.as_float(xy[2], 0.0) or 0.0
                if fp_xform is not None:
                    pts.append(_local_to_world(*fp_xform, lx, ly))
                else:
                    pts.append((lx, ly))
        if len(pts) < 3:
            return
        keepouts.append(
            {
                "source": source,
                "layers": layers,
                "polygon": pts,
                "no_tracks": sexp.atom(ko, "tracks") == "not_allowed",
                "no_vias": sexp.atom(ko, "vias") == "not_allowed",
                "no_pads": sexp.atom(ko, "pads") == "not_allowed",
            }
        )

    for idx, z in enumerate(sexp.find_all(root, "zone")):
        _parse_zone(z, f"board_keepout_{idx}")

    for fp in sexp.find_all(root, "footprint"):
        ref = sexp.get_prop(fp, "Reference") or ""
        at = sexp.find_first(fp, "at")
        fx = sexp.as_float(at[1], 0.0) if at and len(at) >= 3 else 0.0
        fy = sexp.as_float(at[2], 0.0) if at and len(at) >= 3 else 0.0
        frot = sexp.as_float(at[3], 0.0) if at and len(at) >= 4 else 0.0
        for idx, z in enumerate(sexp.find_all(fp, "zone")):
            _parse_zone(z, f"{ref}_keepout_{idx}", (fx or 0.0, fy or 0.0, frot or 0.0))

    return keepouts


def _extract_fp_courtyard_bbox(
    fp: list[Any], fx: float, fy: float, frot: float
) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []

    for tag in ("fp_line", "fp_rect"):
        for g in sexp.find_all(fp, tag):
            layer = sexp.atom(g, "layer") or ""
            if "CrtYd" not in layer:
                continue
            st = sexp.find_first(g, "start")
            en = sexp.find_first(g, "end")
            if st and en and len(st) >= 3 and len(en) >= 3:
                x1, y1 = (
                    sexp.as_float(st[1], 0.0) or 0.0,
                    sexp.as_float(st[2], 0.0) or 0.0,
                )
                x2, y2 = (
                    sexp.as_float(en[1], 0.0) or 0.0,
                    sexp.as_float(en[2], 0.0) or 0.0,
                )
                corners = (
                    [(x1, y1), (x2, y2)]
                    if tag == "fp_line"
                    else [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
                )
                for cx, cy in corners:
                    wx, wy = _local_to_world(fx, fy, frot, cx, cy)
                    xs.append(wx)
                    ys.append(wy)

    for g in sexp.find_all(fp, "fp_circle"):
        layer = sexp.atom(g, "layer") or ""
        if "CrtYd" not in layer:
            continue
        ce = sexp.find_first(g, "center")
        en = sexp.find_first(g, "end")
        if ce and en and len(ce) >= 3 and len(en) >= 3:
            cx, cy = sexp.as_float(ce[1], 0.0) or 0.0, sexp.as_float(ce[2], 0.0) or 0.0
            ex, ey = sexp.as_float(en[1], 0.0) or 0.0, sexp.as_float(en[2], 0.0) or 0.0
            r = math.hypot(ex - cx, ey - cy)
            wx, wy = _local_to_world(fx, fy, frot, cx, cy)
            xs.extend([wx - r, wx + r])
            ys.extend([wy - r, wy + r])

    for g in sexp.find_all(fp, "fp_poly"):
        layer = sexp.atom(g, "layer") or ""
        if "CrtYd" not in layer:
            continue
        pts_node = sexp.find_first(g, "pts")
        if pts_node:
            for xy in sexp.find_all(pts_node, "xy"):
                if len(xy) >= 3:
                    wx, wy = _local_to_world(
                        fx,
                        fy,
                        frot,
                        sexp.as_float(xy[1], 0.0) or 0.0,
                        sexp.as_float(xy[2], 0.0) or 0.0,
                    )
                    xs.append(wx)
                    ys.append(wy)

    if xs and ys:
        return (min(xs), min(ys), max(xs), max(ys))
    return None


def _is_board_only_fp(fp: list[Any]) -> bool:
    attr = sexp.find_first(fp, "attr")
    if attr is None:
        return False
    return any(str(tok) == "board_only" for tok in attr[1:])


def _is_fiducial_fp(fp: list[Any], ref: str) -> bool:
    lib_fp = str(fp[1]) if len(fp) >= 2 else ""
    return "fiducial" in lib_fp.lower() or ref.upper().startswith("FID")


# ---------------------------------------------------------------------------
# Main linter entry point
# ---------------------------------------------------------------------------


def lint_pcb(
    pcb_path: Path | str,
    *,
    fab_preset: str = "jlcpcb-2layer-std",
    strict: bool = False,
    extra_catalog: Path | str | None = None,
) -> DfmReport:
    """Run all pure-Python DFM and Fab Preset checks on *pcb_path*."""
    path = Path(pcb_path).resolve()
    preset = fab_presets.get_preset(fab_preset)
    anchor_catalog = mechanical_anchors.load_anchor_catalog(extra_catalog=extra_catalog)
    root = sexp.load_file(path)

    errors: list[DfmFinding] = []
    warnings: list[DfmFinding] = []
    advisories: list[DfmFinding] = []

    def _add_warn(finding: DfmFinding) -> None:
        if strict:
            errors.append(
                DfmFinding(
                    rule_id=finding.rule_id,
                    severity="error",
                    message=finding.message,
                    ref=finding.ref,
                    pad=finding.pad,
                    layer=finding.layer,
                    x_mm=finding.x_mm,
                    y_mm=finding.y_mm,
                    measured_mm=finding.measured_mm,
                    limit_mm=finding.limit_mm,
                    center_in_pad=finding.center_in_pad,
                )
            )
        else:
            warnings.append(finding)

    # Check VIPPO (capped + filled vias) in (setup ...)
    setup = sexp.find_first(root, "setup")
    vias_vippo = False
    if setup is not None:
        vias_vippo = (
            sexp.atom(setup, "capping") == "yes"
            and sexp.atom(setup, "filling") == "yes"
        )

    _edges, board_bbox = _extract_board_edges(root)
    keepouts = _extract_keepouts(root)

    # Parse vias
    vias: list[dict[str, Any]] = []
    for v in sexp.find_all(root, "via"):
        at = sexp.find_first(v, "at")
        if not at or len(at) < 3:
            continue
        vx = sexp.as_float(at[1], 0.0) or 0.0
        vy = sexp.as_float(at[2], 0.0) or 0.0
        vsz = sexp.as_float(sexp.atom(v, "size"), 0.0) or 0.0
        vdr = sexp.as_float(sexp.atom(v, "drill"), 0.0) or 0.0
        lnode = sexp.find_first(v, "layers")
        vlayers = (
            _expand_layers([str(x) for x in lnode[1:]]) if lnode else {"F.Cu", "B.Cu"}
        )
        vias.append({"x": vx, "y": vy, "size": vsz, "drill": vdr, "layers": vlayers})

        # Fab Preset via floor checks
        if vsz + _EPS < preset.min_via_diameter_mm:
            errors.append(
                DfmFinding(
                    rule_id="FP-VIA-SIZE",
                    severity="error",
                    message=(
                        f"Via at ({vx:.2f}, {vy:.2f}) diameter {vsz:.3f} mm is below "
                        f"{preset.id} floor ({preset.min_via_diameter_mm:.3f} mm)"
                    ),
                    x_mm=vx,
                    y_mm=vy,
                    measured_mm=vsz,
                    limit_mm=preset.min_via_diameter_mm,
                )
            )
        if vdr + _EPS < preset.min_via_drill_mm:
            errors.append(
                DfmFinding(
                    rule_id="FP-VIA-DRILL",
                    severity="error",
                    message=(
                        f"Via at ({vx:.2f}, {vy:.2f}) drill {vdr:.3f} mm is below "
                        f"{preset.id} floor ({preset.min_via_drill_mm:.3f} mm)"
                    ),
                    x_mm=vx,
                    y_mm=vy,
                    measured_mm=vdr,
                    limit_mm=preset.min_via_drill_mm,
                )
            )
        annular = (vsz - vdr) / 2.0
        if annular + _EPS < preset.min_via_annular_width_mm:
            errors.append(
                DfmFinding(
                    rule_id="FP-VIA-ANNULAR",
                    severity="error",
                    message=(
                        f"Via at ({vx:.2f}, {vy:.2f}) annular ring {annular:.3f} mm is below "
                        f"{preset.id} floor ({preset.min_via_annular_width_mm:.3f} mm)"
                    ),
                    x_mm=vx,
                    y_mm=vy,
                    measured_mm=annular,
                    limit_mm=preset.min_via_annular_width_mm,
                )
            )

        # KO-001 via keepout check
        for ko in keepouts:
            if (
                ko["no_vias"]
                and (vlayers & ko["layers"])
                and _circle_intersects_polygon(vx, vy, vsz / 2.0, ko["polygon"])
            ):
                errors.append(
                    DfmFinding(
                        rule_id="KO-001",
                        severity="error",
                        message=(
                            f"Via at ({vx:.2f}, {vy:.2f}) intrudes into keepout "
                            f"{ko['source']}"
                        ),
                        x_mm=vx,
                        y_mm=vy,
                    )
                )

        # Fab Preset copper-to-edge check for vias
        if board_bbox is not None:
            bx0, by0, bx1, by1 = board_bbox
            edge_dist = min(vx - bx0, bx1 - vx, vy - by0, by1 - vy) - vsz / 2.0
            if edge_dist + _EPS < preset.min_copper_edge_clearance_mm:
                errors.append(
                    DfmFinding(
                        rule_id="FP-COPPER-EDGE",
                        severity="error",
                        message=(
                            f"Via at ({vx:.2f}, {vy:.2f}) copper edge clearance "
                            f"{edge_dist:.3f} mm is below {preset.id} floor "
                            f"({preset.min_copper_edge_clearance_mm:.3f} mm)"
                        ),
                        x_mm=vx,
                        y_mm=vy,
                        measured_mm=edge_dist,
                        limit_mm=preset.min_copper_edge_clearance_mm,
                    )
                )

    # Parse tracks (segments)
    for seg in sexp.find_all(root, "segment"):
        st = sexp.find_first(seg, "start")
        en = sexp.find_first(seg, "end")
        if not st or not en or len(st) < 3 or len(en) < 3:
            continue
        p1 = (sexp.as_float(st[1], 0.0) or 0.0, sexp.as_float(st[2], 0.0) or 0.0)
        p2 = (sexp.as_float(en[1], 0.0) or 0.0, sexp.as_float(en[2], 0.0) or 0.0)
        width = sexp.as_float(sexp.atom(seg, "width"), 0.0) or 0.0
        layer = sexp.atom(seg, "layer") or "F.Cu"

        if width + _EPS < preset.min_track_width_mm:
            errors.append(
                DfmFinding(
                    rule_id="FP-TRACK-WIDTH",
                    severity="error",
                    message=(
                        f"Track on {layer} width {width:.3f} mm is below {preset.id} floor "
                        f"({preset.min_track_width_mm:.3f} mm)"
                    ),
                    layer=layer,
                    x_mm=p1[0],
                    y_mm=p1[1],
                    measured_mm=width,
                    limit_mm=preset.min_track_width_mm,
                )
            )

        for ko in keepouts:
            if (
                ko["no_tracks"]
                and layer in ko["layers"]
                and _segment_intersects_polygon(p1, p2, ko["polygon"])
            ):
                errors.append(
                    DfmFinding(
                        rule_id="KO-001",
                        severity="error",
                        message=(
                            f"Track on {layer} from ({p1[0]:.2f},{p1[1]:.2f}) to "
                            f"({p2[0]:.2f},{p2[1]:.2f}) intrudes into keepout {ko['source']}"
                        ),
                        layer=layer,
                        x_mm=p1[0],
                        y_mm=p1[1],
                    )
                )

    # Parse footprints for VP-001, KO-001 (pads), PM-002, DC-001, FD-001
    smd_sides: set[str] = set()
    fiducial_counts: dict[str, int] = {"F.Cu": 0, "B.Cu": 0}
    ic_power_pins: list[dict[str, Any]] = []
    bypass_caps: list[dict[str, Any]] = []

    for fp in sexp.find_all(root, "footprint"):
        ref = sexp.get_prop(fp, "Reference") or ""
        fp_val = sexp.get_prop(fp, "Value") or ""
        lib_fp = str(fp[1]) if len(fp) >= 2 else ""
        fp_layer = sexp.atom(fp, "layer") or "F.Cu"
        at = sexp.find_first(fp, "at")
        fx = sexp.as_float(at[1], 0.0) if at and len(at) >= 3 else 0.0
        fy = sexp.as_float(at[2], 0.0) if at and len(at) >= 3 else 0.0
        frot = sexp.as_float(at[3], 0.0) if at and len(at) >= 4 else 0.0
        fx, fy, frot = fx or 0.0, fy or 0.0, frot or 0.0

        is_fid = _is_fiducial_fp(fp, ref)
        is_board_only = _is_board_only_fp(fp)
        if is_fid and fp_layer in fiducial_counts:
            fiducial_counts[fp_layer] += 1

        pads = sexp.find_all(fp, "pad")
        fp_pad_records: list[dict[str, Any]] = []

        for p in pads:
            pnum = str(p[1]) if len(p) >= 2 else ""
            ptype = str(p[2]) if len(p) >= 3 else ""
            pshape = str(p[3]) if len(p) >= 4 else ""
            pat = sexp.find_first(p, "at")
            px = sexp.as_float(pat[1], 0.0) if pat and len(pat) >= 3 else 0.0
            py = sexp.as_float(pat[2], 0.0) if pat and len(pat) >= 3 else 0.0
            prot = sexp.as_float(pat[3], frot) if pat and len(pat) >= 4 else frot
            psz = sexp.find_first(p, "size")
            pw = sexp.as_float(psz[1], 0.0) if psz and len(psz) >= 3 else 0.0
            ph = sexp.as_float(psz[2], 0.0) if psz and len(psz) >= 3 else 0.0
            lnode = sexp.find_first(p, "layers")
            players = (
                _expand_layers([str(x) for x in lnode[1:]]) if lnode else {fp_layer}
            )
            pnet_node = sexp.find_first(p, "net")
            pnet = ""
            if pnet_node is not None:
                if len(pnet_node) >= 3:
                    pnet = str(pnet_node[2])
                elif len(pnet_node) >= 2:
                    pnet = str(pnet_node[1])

            wx, wy = _local_to_world(fx, fy, frot, px or 0.0, py or 0.0)
            fp_pad_records.append(
                {
                    "num": pnum,
                    "type": ptype,
                    "shape": pshape,
                    "x": wx,
                    "y": wy,
                    "w": pw or 0.0,
                    "h": ph or 0.0,
                    "rot": prot or 0.0,
                    "layers": players,
                    "net": pnet,
                }
            )

            if ptype == "smd" and not is_fid and not is_board_only:
                if "F.Cu" in players:
                    smd_sides.add("F.Cu")
                if "B.Cu" in players:
                    smd_sides.add("B.Cu")

            # VP-001: untented/unfilled via overlapping SMD pad
            if ptype == "smd" and not vias_vippo and not is_fid:
                rad = math.radians(prot or 0.0)
                c, s = math.cos(rad), math.sin(rad)
                for v in vias:
                    if not (players & v["layers"]):
                        continue
                    dx = v["x"] - wx
                    dy = v["y"] - wy
                    lx = dx * c - dy * s
                    ly = dx * s + dy * c
                    ox = max(abs(lx) - (pw or 0.0) / 2.0, 0.0)
                    oy = max(abs(ly) - (ph or 0.0) / 2.0, 0.0)
                    dist = math.hypot(ox, oy)
                    if dist < v["size"] / 2.0 - _EPS:
                        errors.append(
                            DfmFinding(
                                rule_id="VP-001",
                                severity="error",
                                message=(
                                    f"Untented/unfilled via at ({v['x']:.2f}, {v['y']:.2f}) "
                                    f"overlaps SMD pad {ref}.{pnum} ({lib_fp})"
                                ),
                                ref=ref,
                                pad=pnum,
                                layer=fp_layer,
                                x_mm=v["x"],
                                y_mm=v["y"],
                                measured_mm=dist,
                                limit_mm=v["size"] / 2.0,
                                center_in_pad=(dist <= _EPS),
                            )
                        )

            # KO-001: pad intruding into keepout
            if ptype in ("smd", "thru_hole"):
                pr = max(pw or 0.0, ph or 0.0) / 2.0
                for ko in keepouts:
                    if (
                        ko["no_pads"]
                        and (players & ko["layers"])
                        and _circle_intersects_polygon(wx, wy, pr, ko["polygon"])
                    ):
                        errors.append(
                            DfmFinding(
                                rule_id="KO-001",
                                severity="error",
                                message=(
                                    f"Pad {ref}.{pnum} at ({wx:.2f}, {wy:.2f}) intrudes "
                                    f"into keepout {ko['source']}"
                                ),
                                ref=ref,
                                pad=pnum,
                                layer=fp_layer,
                                x_mm=wx,
                                y_mm=wy,
                            )
                        )

        # PM-002: unconditional copper pad-to-edge clearance + scoped courtyard policy
        if board_bbox is not None and not is_fid:
            bx0, by0, bx1, by1 = board_bbox

            # 1. Unconditional copper pad-to-edge clearance on EVERY SMD/THT pad
            min_copper_margin: float | None = None
            worst_copper_pad: dict[str, Any] | None = None
            for pr in fp_pad_records:
                if pr["type"] not in ("smd", "thru_hole"):
                    continue
                if pr.get("shape") == "circle":
                    half_x = half_y = max(pr["w"], pr["h"]) / 2.0
                else:
                    rad = math.radians(pr["rot"])
                    ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
                    half_x = (pr["w"] * ca + pr["h"] * sa) / 2.0
                    half_y = (pr["w"] * sa + pr["h"] * ca) / 2.0
                pad_margin = min(
                    pr["x"] - half_x - bx0,
                    bx1 - (pr["x"] + half_x),
                    pr["y"] - half_y - by0,
                    by1 - (pr["y"] + half_y),
                )
                if min_copper_margin is None or pad_margin < min_copper_margin:
                    min_copper_margin = pad_margin
                    worst_copper_pad = pr

            copper_ok = True
            if (
                min_copper_margin is not None
                and worst_copper_pad is not None
                and min_copper_margin + _EPS < preset.min_copper_edge_clearance_mm
            ):
                copper_ok = False
                errors.append(
                    DfmFinding(
                        rule_id="PM-002",
                        severity="error",
                        message=(
                            f"Footprint {ref}.{worst_copper_pad['num']} copper margin to board edge "
                            f"is {min_copper_margin:.3f} mm (< {preset.min_copper_edge_clearance_mm:.2f} mm)"
                        ),
                        ref=ref,
                        pad=worst_copper_pad["num"],
                        layer=fp_layer,
                        x_mm=worst_copper_pad["x"],
                        y_mm=worst_copper_pad["y"],
                        measured_mm=min_copper_margin,
                        limit_mm=preset.min_copper_edge_clearance_mm,
                    )
                )

            # 2. Courtyard edge clearance (relaxable ONLY for verified panel-mounted
            #    Mechanical Anchors with valid Fab body >= 0.0 mm and passing copper)
            crtyd = _extract_fp_courtyard_bbox(fp, fx, fy, frot)
            if crtyd is not None:
                cx0, cy0, cx1, cy1 = crtyd
                margin = min(cx0 - bx0, bx1 - cx1, cy0 - by0, by1 - cy1)
                if margin + _EPS < _COURTYARD_EDGE_CLEARANCE_MM:
                    is_anchor = mechanical_anchors.is_verified_panel_anchor(
                        lib_fp, anchor_catalog
                    )
                    fab_bbox = (
                        mechanical_anchors.extract_fp_fab_bbox(fp, fx, fy, frot)
                        if is_anchor
                        else None
                    )
                    fab_margin = (
                        mechanical_anchors.fab_edge_margin_mm(fab_bbox, board_bbox)
                        if fab_bbox is not None
                        else None
                    )
                    if (
                        is_anchor
                        and fab_margin is not None
                        and fab_margin + _EPS
                        >= mechanical_anchors.DEFAULT_FAB_EDGE_MARGIN_MIN_MM
                        and copper_ok
                    ):
                        copper_desc = (
                            f"{min_copper_margin:.3f} mm"
                            if min_copper_margin is not None
                            else "n/a"
                        )
                        advisories.append(
                            DfmFinding(
                                rule_id="PM-002",
                                severity="info",
                                message=(
                                    f"Verified Mechanical Anchor {ref} ({lib_fp}) courtyard margin "
                                    f"to board edge is {margin:.3f} mm "
                                    f"(< {_COURTYARD_EDGE_CLEARANCE_MM:.2f} mm), "
                                    f"Fab body margin {fab_margin:.3f} mm (>= 0.00 mm), "
                                    f"copper margin {copper_desc} "
                                    f"(>= {preset.min_copper_edge_clearance_mm:.2f} mm)"
                                ),
                                ref=ref,
                                layer=fp_layer,
                                x_mm=fx,
                                y_mm=fy,
                                measured_mm=margin,
                                limit_mm=_COURTYARD_EDGE_CLEARANCE_MM,
                            )
                        )
                    else:
                        errors.append(
                            DfmFinding(
                                rule_id="PM-002",
                                severity="error",
                                message=(
                                    f"Footprint {ref} courtyard margin to board edge is "
                                    f"{margin:.3f} mm (< {_COURTYARD_EDGE_CLEARANCE_MM:.2f} mm)"
                                ),
                                ref=ref,
                                layer=fp_layer,
                                x_mm=fx,
                                y_mm=fy,
                                measured_mm=margin,
                                limit_mm=_COURTYARD_EDGE_CLEARANCE_MM,
                            )
                        )

        # Collect IC power pins and SMD bypass capacitors for DC-001
        if _IC_REF_RE.match(ref) and len(fp_pad_records) >= 4:
            for pr in fp_pad_records:
                if _PWR_NET_RE.match(pr["net"]) and not _GND_NET_RE.match(pr["net"]):
                    ic_power_pins.append(
                        {
                            "ref": ref,
                            "pad": pr["num"],
                            "net": pr["net"],
                            "x": pr["x"],
                            "y": pr["y"],
                        }
                    )

        if (
            _CAP_REF_RE.match(ref)
            and len(fp_pad_records) == 2
            and not _is_bulk_capacitor(lib_fp, fp_val)
            and any(pr["type"] == "smd" for pr in fp_pad_records)
        ):
            n0, n1 = fp_pad_records[0]["net"], fp_pad_records[1]["net"]
            pwr_pad = None
            if _GND_NET_RE.match(n0) and _PWR_NET_RE.match(n1):
                pwr_pad = fp_pad_records[1]
            elif _GND_NET_RE.match(n1) and _PWR_NET_RE.match(n0):
                pwr_pad = fp_pad_records[0]
            if pwr_pad is not None:
                bypass_caps.append(
                    {
                        "ref": ref,
                        "net": pwr_pad["net"],
                        "x": fx,
                        "y": fy,
                        "pad_x": pwr_pad["x"],
                        "pad_y": pwr_pad["y"],
                    }
                )

    # DC-001: check every IC power pin has at least one local <= 1 uF ceramic
    # bypass capacitor on the same power rail within 3.0 mm
    for pin in ic_power_pins:
        same_rail_caps = [c for c in bypass_caps if c["net"] == pin["net"]]
        if not same_rail_caps:
            _add_warn(
                DfmFinding(
                    rule_id="DC-001",
                    severity="warning",
                    message=(
                        f"IC power pin {pin['ref']}.{pin['pad']} ({pin['net']}) has no local "
                        f"<= 1 uF ceramic bypass capacitor on {pin['net']} "
                        f"(limit {_DECOUPLING_MAX_DIST_MM:.1f} mm)"
                    ),
                    ref=pin["ref"],
                    pad=pin["pad"],
                    x_mm=pin["x"],
                    y_mm=pin["y"],
                    limit_mm=_DECOUPLING_MAX_DIST_MM,
                )
            )
            continue
        nearest = min(
            same_rail_caps,
            key=lambda c: math.hypot(c["pad_x"] - pin["x"], c["pad_y"] - pin["y"]),
        )
        dist = math.hypot(nearest["pad_x"] - pin["x"], nearest["pad_y"] - pin["y"])
        if dist > _DECOUPLING_MAX_DIST_MM + _EPS:
            _add_warn(
                DfmFinding(
                    rule_id="DC-001",
                    severity="warning",
                    message=(
                        f"IC power pin {pin['ref']}.{pin['pad']} ({pin['net']}) lacks a local "
                        f"<= 1 uF ceramic bypass capacitor within {_DECOUPLING_MAX_DIST_MM:.1f} mm "
                        f"(nearest {nearest['ref']} is {dist:.2f} mm away)"
                    ),
                    ref=pin["ref"],
                    pad=pin["pad"],
                    x_mm=pin["x"],
                    y_mm=pin["y"],
                    measured_mm=dist,
                    limit_mm=_DECOUPLING_MAX_DIST_MM,
                )
            )

    # FD-001: check >=3 fiducials on each SMD-populated side
    for side in sorted(smd_sides):
        cnt = fiducial_counts.get(side, 0)
        if cnt < 3:
            _add_warn(
                DfmFinding(
                    rule_id="FD-001",
                    severity="warning",
                    message=(
                        f"SMD-populated side {side} has {cnt} fiducial(s); "
                        "at least 3 asymmetric fiducials are recommended"
                    ),
                    layer=side,
                    measured_mm=float(cnt),
                    limit_mm=3.0,
                )
            )

    # SILK-REV: check silkscreen revision label
    has_rev_label = False
    for gt in sexp.find_all(root, "gr_text"):
        layer = sexp.atom(gt, "layer") or ""
        if (
            layer in ("F.SilkS", "B.SilkS")
            and len(gt) >= 2
            and _REV_LABEL_RE.search(str(gt[1]))
        ):
            has_rev_label = True
            break
    if not has_rev_label:
        _add_warn(
            DfmFinding(
                rule_id="SILK-REV",
                severity="warning",
                message="Missing silkscreen revision label (e.g. 'Rev 1.0' on F.SilkS or B.SilkS)",
            )
        )

    return DfmReport(
        board=str(path),
        fab_preset=preset.id,
        strict=strict,
        errors=errors,
        warnings=warnings,
        advisories=advisories,
    )


def _format_text(report: DfmReport) -> str:
    status = "PASS" if report.passed else "FAIL"
    lines = [
        (
            f"PCB DFM Lint [{status}] — {Path(report.board).name} "
            f"(preset={report.fab_preset}, errors={len(report.errors)}, "
            f"warnings={len(report.warnings)}, advisories={len(report.advisories)})"
        )
    ]
    for f in report.errors:
        lines.append(f"  [ERROR] {f.rule_id}: {f.message}")
    for f in report.warnings:
        lines.append(f"  [WARN]  {f.rule_id}: {f.message}")
    for f in report.advisories:
        lines.append(f"  [INFO]  {f.rule_id}: {f.message}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Standalone DFM and Fab Preset linter for KiCad 10 .kicad_pcb files."
    )
    parser.add_argument("board", help="Path to .kicad_pcb file")
    parser.add_argument(
        "--fab-preset",
        default="jlcpcb-2layer-std",
        help="Canonical Fab Preset ID or alias (default: jlcpcb-2layer-std)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Promote warnings (DC-001, FD-001, SILK-REV) to hard errors",
    )
    parser.add_argument(
        "--extra-catalog",
        default=None,
        help="Optional JSON catalog of additional Mechanical Anchor definitions",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    report = lint_pcb(
        args.board,
        fab_preset=args.fab_preset,
        strict=args.strict,
        extra_catalog=args.extra_catalog,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(_format_text(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
