"""Pure-Python 2-layer octilinear PathFinder PCB router core.

Python 3.9+ stdlib-only (zero ``pcbnew`` or third-party imports in the core).
Enforces exact Euclidean (L2) clearance halos for circular, rectangular,
roundrect, oval, and rotated pads; VP-001 SMD via-placement masking; granular
RULE_AREA keepouts (``no_tracks`` vs. ``no_vias``); off-grid pad entry stubs;
8-neighbor octilinear A* with diagonal-crossing prevention; collinear segment
merging; Prim's MST multi-pin decomposition; and PathFinder negotiated
congestion rip-up/reroute with best-effort DRC-clean partial commit.
"""

from __future__ import annotations

import argparse
import array
import heapq
import json
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, NamedTuple

LAYER_NAMES: tuple[str, str] = ("F.Cu", "B.Cu")
LAYER_TO_IDX: dict[str, int] = {"F.Cu": 0, "B.Cu": 1}
QR_SIZE_MM = 5.0
QR_KEEPOUT_MARGIN_MM = 0.50


def normalize_board_sides(side: str) -> tuple[str, ...]:
    """Normalize a side token (``'F'``, ``'B'``, ``'both'``, layer names) to ``('F',)``, ``('B',)``, or ``('F', 'B')``."""
    s = side.strip().lower()
    if s in ("b", "back", "b.cu", "b.silks", "b.silkscreen"):
        return ("B",)
    if s in ("f", "front", "f.cu", "f.silks", "f.silkscreen"):
        return ("F",)
    if s in ("both", "fb", "bf", "all"):
        return ("F", "B")
    raise ValueError(f"Unsupported board side: {side!r} (expected 'B', 'F', or 'both')")


def qr_keepout_rect(
    x_mm: float,
    y_mm: float,
    *,
    size_mm: float = QR_SIZE_MM,
    margin_mm: float = QR_KEEPOUT_MARGIN_MM,
    centered: bool = False,
) -> tuple[float, float, float, float]:
    """Return ``(x0, y0, x1, y1)`` for a ``5 x 5 mm`` QR box expanded by ``±margin_mm``."""
    if centered:
        half = float(size_mm) * 0.5
        x0, y0, x1, y1 = x_mm - half, y_mm - half, x_mm + half, y_mm + half
    else:
        x0, y0, x1, y1 = (
            float(x_mm),
            float(y_mm),
            x_mm + float(size_mm),
            y_mm + float(size_mm),
        )
    m = float(margin_mm)
    return (round(x0 - m, 4), round(y0 - m, 4), round(x1 + m, 4), round(y1 + m, 4))


# ---------------------------------------------------------------------------
# Core pure-Python data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PadObstacle:
    """A PCB pad (SMD or through-hole) in board millimeter coordinates."""

    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    net: str = ""
    layers: tuple[str, ...] = ("F.Cu",)
    shape: str = "rect"  # "circle", "rect", "roundrect", "oval"
    rot_deg: float = 0.0
    drill_mm: float = 0.0
    is_smd: bool = True
    ref: str = ""
    pad_num: str = ""
    local_clearance_mm: float = 0.0
    solder_mask_margin_mm: float = 0.0
    is_fiducial: bool = False
    courtyard_radius_mm: float = 0.0


@dataclass(frozen=True)
class KeepoutZone:
    """A 2D polygonal RULE_AREA keepout with granular restriction flags."""

    polygon: tuple[tuple[float, float], ...]
    layers: tuple[str, ...] = ("F.Cu", "B.Cu")
    no_tracks: bool = True
    no_vias: bool = True
    no_copperpour: bool = False
    source: str = ""


def make_qr_keepout_zone(
    x_mm: float,
    y_mm: float,
    *,
    side: str = "B",
    size_mm: float = QR_SIZE_MM,
    margin_mm: float = QR_KEEPOUT_MARGIN_MM,
    centered: bool = False,
    no_copperpour: bool = False,
    source: str = "qr_keepout",
) -> KeepoutZone:
    """Create a ``5 x 5 mm`` (``±margin_mm``) QR keepout zone blocking tracks and vias."""
    x0, y0, x1, y1 = qr_keepout_rect(
        x_mm, y_mm, size_mm=size_mm, margin_mm=margin_mm, centered=centered
    )
    layers = tuple(f"{s}.Cu" for s in normalize_board_sides(side))
    return KeepoutZone(
        polygon=((x0, y0), (x1, y0), (x1, y1), (x0, y1)),
        layers=layers,
        no_tracks=True,
        no_vias=True,
        no_copperpour=no_copperpour,
        source=source,
    )


@dataclass(frozen=True)
class TrackObstacle:
    """An existing pre-routed or locked copper track segment."""

    start_mm: tuple[float, float]
    end_mm: tuple[float, float]
    width_mm: float
    layer: str
    net: str = ""
    locked: bool = True


@dataclass(frozen=True)
class ViaObstacle:
    """An existing pre-routed or locked through-hole via."""

    x_mm: float
    y_mm: float
    diameter_mm: float
    drill_mm: float
    net: str = ""
    locked: bool = True


@dataclass(frozen=True)
class NetSpec:
    """A net to route, specified by its name and member pads."""

    name: str
    pads: tuple[PadObstacle, ...]
    width_mm: float | None = None
    clearance_mm: float | None = None


@dataclass(frozen=True)
class RouteConfig:
    """Design rules and PathFinder tuning parameters for 2-layer grid routing."""

    grid_mm: float = 0.25
    track_width_mm: float = 0.25
    clearance_mm: float = 0.20
    via_diameter_mm: float = 0.60
    via_drill_mm: float = 0.30
    min_copper_edge_clearance_mm: float = 0.30
    min_hole_clearance_mm: float = 0.25
    min_hole_to_hole_mm: float = 0.50
    layer_bias: tuple[float, float] = (1.0, 1.35)
    via_cost: float = 6.0
    bend_cost: float = 0.2
    max_iterations: int = 30
    net_classes: dict[str, dict[str, float]] = field(default_factory=dict)
    net_widths_mm: dict[str, float] = field(default_factory=dict)
    pour_nets: tuple[str, ...] = ("GND",)
    history_increment: float = 0.5
    present_factor_initial: float = 1.0
    present_factor_scale: float = 1.35
    clearance_epsilon_mm: float = 0.01
    zone_min_thickness_mm: float = 0.20
    zone_thermal_gap_mm: float = 0.20
    zone_thermal_spoke_width_mm: float = 0.25

    def width_for_net(self, net: str, override: float | None = None) -> float:
        if override is not None:
            return float(override)
        return float(self.net_widths_mm.get(net, self.track_width_mm))

    @classmethod
    def from_board_rules(
        cls,
        rules: Any,
        *,
        grid_mm: float = 0.25,
        layer_bias: tuple[float, float] = (1.0, 1.35),
        via_cost: float = 6.0,
        bend_cost: float = 0.2,
        max_iterations: int = 30,
        net_widths_mm: dict[str, float] | None = None,
        pour_nets: tuple[str, ...] = ("GND",),
    ) -> RouteConfig:
        """Build a :class:`RouteConfig` from a ``BoardRules`` instance."""
        merged_widths: dict[str, float] = {}
        min_tw = float(getattr(rules, "min_track_width_mm", 0.15))
        min_cl = float(getattr(rules, "min_clearance_mm", 0.15))
        for k, v in getattr(rules, "net_widths_mm", {}).items():
            merged_widths[str(k)] = max(float(v), min_tw)
        for k, v in (net_widths_mm or {}).items():
            merged_widths[str(k)] = max(float(v), min_tw)
        copied_classes: dict[str, dict[str, float]] = {
            str(cname): {str(k): float(v) for k, v in vals.items()}
            for cname, vals in (getattr(rules, "net_classes", None) or {}).items()
            if isinstance(vals, dict)
        }
        return cls(
            grid_mm=float(grid_mm),
            track_width_mm=float(rules.default_track_width_mm),
            clearance_mm=float(rules.default_clearance_mm),
            via_diameter_mm=float(rules.default_via_diameter_mm),
            via_drill_mm=float(rules.default_via_drill_mm),
            min_copper_edge_clearance_mm=float(rules.min_copper_edge_clearance_mm),
            min_hole_clearance_mm=float(getattr(rules, "min_hole_clearance_mm", 0.25)),
            min_hole_to_hole_mm=float(getattr(rules, "min_hole_to_hole_mm", 0.50)),
            layer_bias=layer_bias,
            via_cost=float(via_cost),
            bend_cost=float(bend_cost),
            max_iterations=int(max_iterations),
            net_classes=copied_classes,
            net_widths_mm=merged_widths,
            pour_nets=tuple(pour_nets),
            zone_min_thickness_mm=max(0.20, min_tw),
            zone_thermal_gap_mm=max(0.20, min_cl),
            zone_thermal_spoke_width_mm=max(0.25, min_tw),
        )


@dataclass(frozen=True)
class RoutedSegment:
    """A single merged copper track segment produced by the router."""

    net: str
    start_mm: tuple[float, float]
    end_mm: tuple[float, float]
    width_mm: float
    layer: str

    def length_mm(self) -> float:
        return math.hypot(
            self.end_mm[0] - self.start_mm[0],
            self.end_mm[1] - self.start_mm[1],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "net": self.net,
            "start_mm": [round(self.start_mm[0], 6), round(self.start_mm[1], 6)],
            "end_mm": [round(self.end_mm[0], 6), round(self.end_mm[1], 6)],
            "width_mm": round(self.width_mm, 6),
            "layer": self.layer,
        }


@dataclass(frozen=True)
class RoutedVia:
    """A layer-change through-hole via produced by the router."""

    net: str
    x_mm: float
    y_mm: float
    diameter_mm: float
    drill_mm: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "net": self.net,
            "x_mm": round(self.x_mm, 6),
            "y_mm": round(self.y_mm, 6),
            "diameter_mm": round(self.diameter_mm, 6),
            "drill_mm": round(self.drill_mm, 6),
        }


@dataclass
class RouteResult:
    """JSON-serializable routing outcome and diagnostics."""

    success: bool
    routed_nets: list[str]
    unrouted_nets: list[str]
    segments: list[RoutedSegment]
    vias: list[RoutedVia]
    congested_hotspots_mm: list[tuple[float, float]]
    via_count: int
    total_length_mm: float
    iterations: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "routed_nets": list(self.routed_nets),
            "unrouted_nets": list(self.unrouted_nets),
            "segments": [s.to_dict() for s in self.segments],
            "vias": [v.to_dict() for v in self.vias],
            "congested_hotspots_mm": [
                [round(x, 4), round(y, 4)] for x, y in self.congested_hotspots_mm
            ],
            "via_count": self.via_count,
            "total_length_mm": round(self.total_length_mm, 4),
            "iterations": self.iterations,
        }


# ---------------------------------------------------------------------------
# Pure-Python Euclidean (L2) geometry helpers
# ---------------------------------------------------------------------------


def point_to_pad_copper_distance(px: float, py: float, pad: PadObstacle) -> float:
    """Exact Euclidean (L2) distance from *(px, py)* to *pad*'s copper boundary.

    Returns ``0.0`` when *(px, py)* is inside or on the pad copper.
    Handles ``circle``, ``rect``, ``roundrect``, and ``oval`` shapes with
    arbitrary ``rot_deg`` rotation in the pad's local frame (no Chebyshev bloat).
    """
    dx = px - pad.x_mm
    dy = py - pad.y_mm
    shape = pad.shape.lower()

    if shape == "circle":
        radius = 0.5 * max(pad.width_mm, pad.height_mm)
        return max(math.hypot(dx, dy) - radius, 0.0)

    if pad.rot_deg:
        rad = math.radians(pad.rot_deg)
        c = math.cos(rad)
        s = math.sin(rad)
        u = dx * c - dy * s
        v = dx * s + dy * c
    else:
        u = dx
        v = dy

    if shape == "oval":
        if pad.width_mm >= pad.height_mm:
            r = 0.5 * pad.height_mm
            half_seg = max(0.5 * (pad.width_mm - pad.height_mm), 0.0)
            qx = max(abs(u) - half_seg, 0.0)
            return max(math.hypot(qx, v) - r, 0.0)
        r = 0.5 * pad.width_mm
        half_seg = max(0.5 * (pad.height_mm - pad.width_mm), 0.0)
        qy = max(abs(v) - half_seg, 0.0)
        return max(math.hypot(u, qy) - r, 0.0)

    # "rect" / "roundrect" (exact rounded-box signed distance)
    hx = 0.5 * pad.width_mm
    hy = 0.5 * pad.height_mm
    qx = max(abs(u) - hx, 0.0)
    qy = max(abs(v) - hy, 0.0)
    return math.hypot(qx, qy)


def compute_euclidean_stencil(
    radius_mm: float, grid_mm: float
) -> tuple[tuple[int, int], ...]:
    """Precompute integer ``(dx, dy)`` offsets within exact Euclidean *radius_mm*."""
    if radius_mm <= 0.0 or grid_mm <= 0.0:
        return ((0, 0),)
    r_cells = math.ceil(radius_mm / grid_mm)
    r2 = radius_mm * radius_mm
    offsets: list[tuple[int, int]] = []
    for dy in range(-r_cells, r_cells + 1):
        y_mm = dy * grid_mm
        for dx in range(-r_cells, r_cells + 1):
            x_mm = dx * grid_mm
            if x_mm * x_mm + y_mm * y_mm < r2 - 1e-12:
                offsets.append((dx, dy))
    if not offsets:
        offsets.append((0, 0))
    return tuple(offsets)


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


def _point_to_segment_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx = bx - ax
    dy = by - ay
    seg_len2 = dx * dx + dy * dy
    if seg_len2 <= 1e-15:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _point_to_polygon_distance(
    x: float, y: float, polygon: Sequence[tuple[float, float]]
) -> float:
    """Return 0.0 if *(x, y)* is inside *polygon*, else Euclidean distance to boundary."""
    if len(polygon) < 3:
        return float("inf")
    if _point_in_polygon(x, y, polygon):
        return 0.0
    best = float("inf")
    n = len(polygon)
    for i in range(n):
        ax, ay = polygon[i]
        bx, by = polygon[(i + 1) % n]
        d = _point_to_segment_dist(x, y, ax, ay, bx, by)
        best = min(best, d)
    return best


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    """Return True if closed segments *a1*--*a2* and *b1*--*b2* intersect or touch."""

    def _ccw(
        p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]
    ) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def _on_seg(
        p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]
    ) -> bool:
        return (
            min(p[0], r[0]) - 1e-9 <= q[0] <= max(p[0], r[0]) + 1e-9
            and min(p[1], r[1]) - 1e-9 <= q[1] <= max(p[1], r[1]) + 1e-9
        )

    d1 = _ccw(a1, a2, b1)
    d2 = _ccw(a1, a2, b2)
    d3 = _ccw(b1, b2, a1)
    d4 = _ccw(b1, b2, a2)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    ):
        return True
    if abs(d1) <= 1e-9 and _on_seg(a1, b1, a2):
        return True
    if abs(d2) <= 1e-9 and _on_seg(a1, b2, a2):
        return True
    if abs(d3) <= 1e-9 and _on_seg(b1, a1, b2):
        return True
    return bool(abs(d4) <= 1e-09 and _on_seg(b1, a2, b2))


def _segment_to_segment_dist(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> float:
    """Exact Euclidean distance between two 2D line segments."""
    if _segments_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        _point_to_segment_dist(a1[0], a1[1], b1[0], b1[1], b2[0], b2[1]),
        _point_to_segment_dist(a2[0], a2[1], b1[0], b1[1], b2[0], b2[1]),
        _point_to_segment_dist(b1[0], b1[1], a1[0], a1[1], a2[0], a2[1]),
        _point_to_segment_dist(b2[0], b2[1], a1[0], a1[1], a2[0], a2[1]),
    )


def _segment_to_polygon_distance(
    p1: tuple[float, float],
    p2: tuple[float, float],
    polygon: Sequence[tuple[float, float]],
) -> float:
    """Exact Euclidean distance from segment *p1*--*p2* to *polygon*."""
    if len(polygon) < 3:
        return float("inf")
    if _point_in_polygon(p1[0], p1[1], polygon) or _point_in_polygon(
        p2[0], p2[1], polygon
    ):
        return 0.0
    best = float("inf")
    n = len(polygon)
    for i in range(n):
        d = _segment_to_segment_dist(p1, p2, polygon[i], polygon[(i + 1) % n])
        if d < best:
            best = d
            if best <= 0.0:
                return 0.0
    return best


def merge_collinear_points(
    points: Sequence[tuple[float, float]], tol: float = 1e-6
) -> list[tuple[float, float]]:
    """Collapse consecutive duplicate and collinear waypoints into minimal vertices."""
    cleaned: list[tuple[float, float]] = []
    for pt in points:
        if (
            not cleaned
            or math.hypot(pt[0] - cleaned[-1][0], pt[1] - cleaned[-1][1]) > tol
        ):
            cleaned.append((float(pt[0]), float(pt[1])))
    if len(cleaned) <= 2:
        return cleaned

    merged: list[tuple[float, float]] = [cleaned[0]]
    for i in range(1, len(cleaned) - 1):
        ax, ay = merged[-1]
        bx, by = cleaned[i]
        cx, cy = cleaned[i + 1]
        vx1, vy1 = bx - ax, by - ay
        vx2, vy2 = cx - bx, cy - by
        len1 = math.hypot(vx1, vy1)
        len2 = math.hypot(vx2, vy2)
        if len1 <= tol or len2 <= tol:
            continue
        cross = abs(vx1 * vy2 - vy1 * vx2) / (len1 * len2)
        dot = (vx1 * vx2 + vy1 * vy2) / (len1 * len2)
        if cross <= tol and dot > 0.0:
            # bx, by lies on the straight continuation ax->cx; skip it
            continue
        merged.append((bx, by))
    merged.append(cleaned[-1])
    return merged


def _prim_mst_edges(pads: Sequence[PadObstacle]) -> list[tuple[int, int]]:
    """Decompose a multi-pin net into ``len(pads) - 1`` 2-pin subnets via Prim's MST."""
    n = len(pads)
    if n < 2:
        return []
    in_tree = [False] * n
    in_tree[0] = True
    edges: list[tuple[int, int]] = []
    for _ in range(n - 1):
        best_dist = float("inf")
        best_u = -1
        best_v = -1
        for u in range(n):
            if not in_tree[u]:
                continue
            pu = pads[u]
            for v in range(n):
                if in_tree[v]:
                    continue
                pv = pads[v]
                d = math.hypot(pu.x_mm - pv.x_mm, pu.y_mm - pv.y_mm)
                if d < best_dist:
                    best_dist = d
                    best_u = u
                    best_v = v
        if best_v < 0:
            break
        in_tree[best_v] = True
        edges.append((best_u, best_v))
    return edges


def _layer_matches(layers: Sequence[str], layer: str) -> bool:
    return "*" in layers or layer in layers


# 8-neighbor octilinear directions: (dx, dy, step_len)
_SQRT2 = math.sqrt(2.0)
_DIRS_8: tuple[tuple[int, int, float], ...] = (
    (1, 0, 1.0),
    (-1, 0, 1.0),
    (0, 1, 1.0),
    (0, -1, 1.0),
    (1, 1, _SQRT2),
    (1, -1, _SQRT2),
    (-1, 1, _SQRT2),
    (-1, -1, _SQRT2),
)


def _diag_key(
    layer_idx: int, gx: int, gy: int, dx: int, dy: int
) -> tuple[int, int, int, int]:
    """Canonical key for a unit-square diagonal edge.

    ``diag_type == 0`` for ``\\`` (``(x, y) <-> (x+1, y+1)``),
    ``diag_type == 1`` for ``/`` (``(x, y+1) <-> (x+1, y)``).
    """
    bx = gx if dx > 0 else gx - 1
    by = gy if dy > 0 else gy - 1
    diag_type = 0 if dx == dy else 1
    return (layer_idx, bx, by, diag_type)


def _opposite_diag_key(
    layer_idx: int, gx: int, gy: int, dx: int, dy: int
) -> tuple[int, int, int, int]:
    bx = gx if dx > 0 else gx - 1
    by = gy if dy > 0 else gy - 1
    opp_type = 1 if dx == dy else 0
    return (layer_idx, bx, by, opp_type)


# ---------------------------------------------------------------------------
# GridRouter
# ---------------------------------------------------------------------------


class GridRouter:
    """Pure-Python 2-layer octilinear PathFinder PCB router."""

    def __init__(
        self,
        board_bbox_mm: tuple[float, float, float, float],
        pads: Sequence[PadObstacle] = (),
        keepouts: Sequence[KeepoutZone] = (),
        tracks: Sequence[TrackObstacle] = (),
        vias: Sequence[ViaObstacle] = (),
        config: RouteConfig | None = None,
        board_outline_mm: Sequence[tuple[float, float]] | None = None,
    ) -> None:
        self.bbox = (
            float(board_bbox_mm[0]),
            float(board_bbox_mm[1]),
            float(board_bbox_mm[2]),
            float(board_bbox_mm[3]),
        )
        self.pads = tuple(pads)
        self.keepouts = tuple(keepouts)
        self.fixed_tracks = tuple(tracks)
        self.fixed_vias = tuple(vias)
        self.config = config or RouteConfig()
        self.board_outline = tuple(board_outline_mm) if board_outline_mm else None

        x0, y0, x1, y1 = self.bbox
        g = self.config.grid_mm
        self.origin_x = x0
        self.origin_y = y0
        self.nx = max(1, math.floor((x1 - x0) / g) + 1)
        self.ny = max(1, math.floor((y1 - y0) / g) + 1)

    def cell_to_mm(self, gx: int, gy: int) -> tuple[float, float]:
        g = self.config.grid_mm
        return (self.origin_x + gx * g, self.origin_y + gy * g)

    def mm_to_cell(self, x_mm: float, y_mm: float) -> tuple[int, int]:
        g = self.config.grid_mm
        gx = round((x_mm - self.origin_x) / g)
        gy = round((y_mm - self.origin_y) / g)
        gx = max(0, min(self.nx - 1, gx))
        gy = max(0, min(self.ny - 1, gy))
        return (gx, gy)

    def _outside_board_edge(self, x_mm: float, y_mm: float, margin_mm: float) -> bool:
        x0, y0, x1, y1 = self.bbox
        if (
            x_mm < x0 + margin_mm
            or x_mm > x1 - margin_mm
            or y_mm < y0 + margin_mm
            or y_mm > y1 - margin_mm
        ):
            return True
        if self.board_outline is not None:
            if not _point_in_polygon(x_mm, y_mm, self.board_outline):
                return True
            n = len(self.board_outline)
            for i in range(n):
                ax, ay = self.board_outline[i]
                bx, by = self.board_outline[(i + 1) % n]
                if _point_to_segment_dist(x_mm, y_mm, ax, ay, bx, by) < margin_mm:
                    return True
        return False

    def is_track_point_blocked(
        self,
        x_mm: float,
        y_mm: float,
        layer: str,
        *,
        net: str = "",
        track_width_mm: float | None = None,
        clearance_mm: float | None = None,
    ) -> bool:
        """Return True if a trace center at *(x_mm, y_mm)* on *layer* violates clearance."""
        cfg = self.config
        w = cfg.width_for_net(net, track_width_mm)
        half_w = 0.5 * w
        cl = cfg.clearance_mm if clearance_mm is None else float(clearance_mm)
        eps = cfg.clearance_epsilon_mm

        if self._outside_board_edge(
            x_mm, y_mm, cfg.min_copper_edge_clearance_mm + half_w + eps
        ):
            return True

        for ko in self.keepouts:
            if (
                ko.no_tracks
                and _layer_matches(ko.layers, layer)
                and _point_to_polygon_distance(x_mm, y_mm, ko.polygon) < half_w + eps
            ):
                return True

        for pad in self.pads:
            is_foreign = (not net) or (pad.net != net)
            eff_cl = max(cl, pad.local_clearance_mm)
            if (
                is_foreign
                and _layer_matches(pad.layers, layer)
                and (
                    point_to_pad_copper_distance(x_mm, y_mm, pad)
                    < half_w + eff_cl + eps
                )
            ):
                return True
            if is_foreign and pad.drill_mm > 0.0:
                drill_r = 0.5 * pad.drill_mm
                if (
                    math.hypot(x_mm - pad.x_mm, y_mm - pad.y_mm)
                    < drill_r + half_w + cfg.min_hole_clearance_mm + eps
                ):
                    return True

        for trk in self.fixed_tracks:
            if trk.layer != layer:
                continue
            if net and trk.net == net:
                continue
            d = _point_to_segment_dist(
                x_mm,
                y_mm,
                trk.start_mm[0],
                trk.start_mm[1],
                trk.end_mm[0],
                trk.end_mm[1],
            )
            if d < 0.5 * trk.width_mm + half_w + cl + eps:
                return True

        for via in self.fixed_vias:
            if net and via.net == net:
                continue
            req = max(
                0.5 * via.diameter_mm + half_w + cl,
                0.5 * via.drill_mm + half_w + cfg.min_hole_clearance_mm,
            )
            if math.hypot(x_mm - via.x_mm, y_mm - via.y_mm) < req + eps:
                return True

        return False

    def is_via_point_blocked(
        self,
        x_mm: float,
        y_mm: float,
        *,
        net: str = "",
        clearance_mm: float | None = None,
    ) -> bool:
        """Return True if a through-hole via at *(x_mm, y_mm)* violates rules.

        Enforces board-edge clearance, granular ``no_vias`` keepouts, ``VP-001``
        (blocking via placement within ``d_v/2`` of any SMD pad copper, including
        the same net), ``min_hole_to_hole_mm`` against all drilled pads/vias,
        and copper/hole clearance to foreign pads, tracks, and vias.
        """
        cfg = self.config
        r_v = 0.5 * cfg.via_diameter_mm
        r_vd = 0.5 * cfg.via_drill_mm
        cl = cfg.clearance_mm if clearance_mm is None else float(clearance_mm)
        eps = cfg.clearance_epsilon_mm

        if self._outside_board_edge(
            x_mm, y_mm, cfg.min_copper_edge_clearance_mm + r_v + eps
        ):
            return True

        for ko in self.keepouts:
            if (
                ko.no_vias
                and (
                    _layer_matches(ko.layers, "F.Cu")
                    or _layer_matches(ko.layers, "B.Cu")
                )
                and _point_to_polygon_distance(x_mm, y_mm, ko.polygon) < r_v + eps
            ):
                return True

        for pad in self.pads:
            is_foreign = (not net) or (pad.net != net)
            eff_cl = max(cl, pad.local_clearance_mm)
            # Fiducial optical exclusion envelope applies to all vias (signal and stitching)
            if pad.is_fiducial:
                r_pad = 0.5 * max(pad.width_mm, pad.height_mm)
                fid_eps = max(eps, 0.02)
                excl_radius_mm = (
                    max(
                        r_pad + eff_cl,
                        r_pad + pad.solder_mask_margin_mm,
                        pad.courtyard_radius_mm,
                    )
                    + r_v
                    + fid_eps
                )
                if math.hypot(x_mm - pad.x_mm, y_mm - pad.y_mm) < excl_radius_mm:
                    return True
            # VP-001: never place a via touching or overlapping ANY SMD pad copper
            # (even on the same net).
            if pad.is_smd:
                req_smd = r_v + (eff_cl if is_foreign else 0.0) + eps
                if point_to_pad_copper_distance(x_mm, y_mm, pad) < req_smd:
                    return True
            elif (
                is_foreign
                and point_to_pad_copper_distance(x_mm, y_mm, pad) < r_v + eff_cl + eps
            ):
                # Foreign THT pad copper clearance
                return True

            # Mechanical drill-to-drill rule applies to ALL drilled pads (same net included)
            if pad.drill_mm > 0.0:
                drill_r = 0.5 * pad.drill_mm
                req_hh = drill_r + r_vd + cfg.min_hole_to_hole_mm + eps
                if math.hypot(x_mm - pad.x_mm, y_mm - pad.y_mm) < req_hh:
                    return True
                if is_foreign:
                    req_hc = drill_r + r_v + cfg.min_hole_clearance_mm + eps
                    if math.hypot(x_mm - pad.x_mm, y_mm - pad.y_mm) < req_hc:
                        return True

        for trk in self.fixed_tracks:
            if net and trk.net == net:
                continue
            d = _point_to_segment_dist(
                x_mm,
                y_mm,
                trk.start_mm[0],
                trk.start_mm[1],
                trk.end_mm[0],
                trk.end_mm[1],
            )
            req = max(
                0.5 * trk.width_mm + r_v + cl,
                0.5 * trk.width_mm + r_vd + cfg.min_hole_clearance_mm,
            )
            if d < req + eps:
                return True

        for via in self.fixed_vias:
            is_foreign = (not net) or (via.net != net)
            dist = math.hypot(x_mm - via.x_mm, y_mm - via.y_mm)
            # Drill-to-drill applies even on same net
            if dist < 0.5 * via.drill_mm + r_vd + cfg.min_hole_to_hole_mm + eps:
                return True
            if is_foreign:
                req = max(
                    0.5 * via.diameter_mm + r_v + cl,
                    0.5 * via.drill_mm + r_v + cfg.min_hole_clearance_mm,
                )
                if dist < req + eps:
                    return True

        return False

    # ------------------------------------------------------------------
    # Internal obstacle rasterization, pad entry stubs, A* & PathFinder
    # ------------------------------------------------------------------

    def _stub_is_clear(
        self,
        p1: tuple[float, float],
        p2: tuple[float, float],
        layer: str,
        net: str,
        width_mm: float,
        clearance_mm: float,
    ) -> bool:
        """Verify that an off-grid pad-entry stub clears all foreign obstacles."""
        cfg = self.config
        half_w = 0.5 * width_mm
        eps = cfg.clearance_epsilon_mm

        for ko in self.keepouts:
            if (
                ko.no_tracks
                and _layer_matches(ko.layers, layer)
                and _segment_to_polygon_distance(p1, p2, ko.polygon) < half_w + eps
            ):
                return False

        for trk in self.fixed_tracks:
            if trk.layer != layer:
                continue
            if net and trk.net == net:
                continue
            d = _segment_to_segment_dist(p1, p2, trk.start_mm, trk.end_mm)
            if d < 0.5 * trk.width_mm + half_w + clearance_mm + eps:
                return False

        for via in self.fixed_vias:
            if net and via.net == net:
                continue
            d = _point_to_segment_dist(via.x_mm, via.y_mm, p1[0], p1[1], p2[0], p2[1])
            req = max(
                0.5 * via.diameter_mm + half_w + clearance_mm,
                0.5 * via.drill_mm + half_w + cfg.min_hole_clearance_mm,
            )
            if d < req + eps:
                return False

        # Sample along stub for foreign pads (stubs are short, <= a few grid cells)
        seg_len = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        steps = max(2, math.ceil(seg_len / max(cfg.grid_mm * 0.25, 0.05)))
        for pad in self.pads:
            if net and pad.net == net:
                continue
            layer_hit = _layer_matches(pad.layers, layer)
            drill_hit = pad.drill_mm > 0.0
            if not layer_hit and not drill_hit:
                continue
            if drill_hit:
                d_drill = _point_to_segment_dist(
                    pad.x_mm, pad.y_mm, p1[0], p1[1], p2[0], p2[1]
                )
                if (
                    d_drill
                    < 0.5 * pad.drill_mm + half_w + cfg.min_hole_clearance_mm + eps
                ):
                    return False
            if layer_hit:
                eff_cl = max(clearance_mm, pad.local_clearance_mm)
                if pad.shape.lower() == "circle":
                    d_c = _point_to_segment_dist(
                        pad.x_mm, pad.y_mm, p1[0], p1[1], p2[0], p2[1]
                    )
                    if (
                        d_c
                        < 0.5 * max(pad.width_mm, pad.height_mm) + half_w + eff_cl + eps
                    ):
                        return False
                else:
                    for k in range(1, steps + 1):
                        t = k / steps
                        sx = p1[0] + (p2[0] - p1[0]) * t
                        sy = p1[1] + (p2[1] - p1[1]) * t
                        if (
                            point_to_pad_copper_distance(sx, sy, pad)
                            < half_w + eff_cl + eps
                        ):
                            return False
        return True

    def _find_pad_entry_nodes(
        self,
        pad: PadObstacle,
        net: str,
        width_mm: float,
        clearance_mm: float,
        track_blocked: bytearray,
    ) -> list[tuple[int, int, int, float]]:
        """Return legal ``(layer_idx, gx, gy, stub_cost_steps)`` entry nodes for *pad*."""
        g = self.config.grid_mm
        cx_g, cy_g = self.mm_to_cell(pad.x_mm, pad.y_mm)
        n_cells = self.nx * self.ny
        layer_indices = [
            LAYER_TO_IDX[lyr] for lyr in LAYER_NAMES if _layer_matches(pad.layers, lyr)
        ]
        if not layer_indices:
            return []

        base_r = max(1, math.ceil(0.5 * max(pad.width_mm, pad.height_mm) / g) + 1)
        candidates: list[tuple[float, int, int, int]] = []
        for search_r in (base_r, base_r + 2, base_r + 4):
            x_lo = max(0, cx_g - search_r)
            x_hi = min(self.nx - 1, cx_g + search_r)
            y_lo = max(0, cy_g - search_r)
            y_hi = min(self.ny - 1, cy_g + search_r)
            for lyr_idx in layer_indices:
                lyr_name = LAYER_NAMES[lyr_idx]
                base_off = lyr_idx * n_cells
                for gy in range(y_lo, y_hi + 1):
                    row_off = base_off + gy * self.nx
                    for gx in range(x_lo, x_hi + 1):
                        if track_blocked[row_off + gx]:
                            continue
                        px, py = self.cell_to_mm(gx, gy)
                        dist_mm = math.hypot(px - pad.x_mm, py - pad.y_mm)
                        if dist_mm <= 1e-9 or self._stub_is_clear(
                            (pad.x_mm, pad.y_mm),
                            (px, py),
                            lyr_name,
                            net,
                            width_mm,
                            clearance_mm,
                        ):
                            candidates.append((dist_mm / g, lyr_idx, gx, gy))
            if candidates:
                break

        candidates.sort(key=lambda item: item[0])
        # Keep up to 8 closest legal entry nodes (deduplicated)
        out: list[tuple[int, int, int, float]] = []
        seen: set[tuple[int, int, int]] = set()
        for stub_steps, lyr_idx, gx, gy in candidates:
            key = (lyr_idx, gx, gy)
            if key in seen:
                continue
            seen.add(key)
            out.append((lyr_idx, gx, gy, stub_steps))
            if len(out) >= 8:
                break
        return out

    def _build_net_masks(
        self,
        net: str,
        width_mm: float,
        clearance_mm: float,
    ) -> tuple[bytearray, bytearray, set[tuple[int, int, int]]]:
        """Build flat track-blocked (2*nx*ny), via-blocked (nx*ny), and fixed-edge-blocked sets."""
        cfg = self.config
        g = cfg.grid_mm
        nx, ny = self.nx, self.ny
        n_cells = nx * ny
        half_w = 0.5 * width_mm
        r_v = 0.5 * cfg.via_diameter_mm
        r_vd = 0.5 * cfg.via_drill_mm
        eps = cfg.clearance_epsilon_mm

        track_blocked = bytearray(2 * n_cells)
        via_blocked = bytearray(n_cells)

        # 1. Board edge & outline clearance
        t_edge = cfg.min_copper_edge_clearance_mm + half_w + eps
        v_edge = cfg.min_copper_edge_clearance_mm + r_v + eps
        for gy in range(ny):
            y_mm = self.origin_y + gy * g
            row = gy * nx
            for gx in range(nx):
                x_mm = self.origin_x + gx * g
                if self._outside_board_edge(x_mm, y_mm, t_edge):
                    track_blocked[row + gx] = 1
                    track_blocked[n_cells + row + gx] = 1
                if self._outside_board_edge(x_mm, y_mm, v_edge):
                    via_blocked[row + gx] = 1

        # 2. Granular RULE_AREA keepouts
        for ko in self.keepouts:
            if not ko.polygon:
                continue
            xs = [p[0] for p in ko.polygon]
            ys = [p[1] for p in ko.polygon]
            pad_r = max(half_w, r_v) + eps + g
            x_lo = max(0, math.floor((min(xs) - pad_r - self.origin_x) / g))
            x_hi = min(nx - 1, math.ceil((max(xs) + pad_r - self.origin_x) / g))
            y_lo = max(0, math.floor((min(ys) - pad_r - self.origin_y) / g))
            y_hi = min(ny - 1, math.ceil((max(ys) + pad_r - self.origin_y) / g))
            for gy in range(y_lo, y_hi + 1):
                y_mm = self.origin_y + gy * g
                row = gy * nx
                for gx in range(x_lo, x_hi + 1):
                    x_mm = self.origin_x + gx * g
                    d = _point_to_polygon_distance(x_mm, y_mm, ko.polygon)
                    if ko.no_tracks and d < half_w + eps:
                        if _layer_matches(ko.layers, "F.Cu"):
                            track_blocked[row + gx] = 1
                        if _layer_matches(ko.layers, "B.Cu"):
                            track_blocked[n_cells + row + gx] = 1
                    if (
                        ko.no_vias
                        and d < r_v + eps
                        and (
                            _layer_matches(ko.layers, "F.Cu")
                            or _layer_matches(ko.layers, "B.Cu")
                        )
                    ):
                        via_blocked[row + gx] = 1

        # 3. Pads (exact Euclidean L2 halos + VP-001 + min_hole_to_hole_mm + fiducial envelope)
        for pad in self.pads:
            is_foreign = (not net) or (pad.net != net)
            eff_cl = max(clearance_mm, pad.local_clearance_mm)
            r_pad = 0.5 * max(pad.width_mm, pad.height_mm)
            fid_excl = (
                max(
                    r_pad + eff_cl,
                    r_pad + pad.solder_mask_margin_mm,
                    pad.courtyard_radius_mm,
                )
                + r_v
                + max(eps, 0.02)
                if pad.is_fiducial
                else 0.0
            )
            max_extent = (
                max(
                    0.5 * math.hypot(pad.width_mm, pad.height_mm)
                    + max(
                        half_w + eff_cl,
                        r_v + eff_cl,
                        0.5 * pad.drill_mm + r_vd + cfg.min_hole_to_hole_mm,
                        0.5 * pad.drill_mm + r_v + cfg.min_hole_clearance_mm,
                    )
                    + eps,
                    fid_excl,
                )
                + g
            )
            x_lo = max(0, math.floor((pad.x_mm - max_extent - self.origin_x) / g))
            x_hi = min(nx - 1, math.ceil((pad.x_mm + max_extent - self.origin_x) / g))
            y_lo = max(0, math.floor((pad.y_mm - max_extent - self.origin_y) / g))
            y_hi = min(ny - 1, math.ceil((pad.y_mm + max_extent - self.origin_y) / g))
            f_pad = _layer_matches(pad.layers, "F.Cu")
            b_pad = _layer_matches(pad.layers, "B.Cu")
            drill_r = 0.5 * pad.drill_mm
            req_track_cu = half_w + eff_cl + eps
            req_track_hole = drill_r + half_w + cfg.min_hole_clearance_mm + eps
            req_via_smd = r_v + (eff_cl if is_foreign else 0.0) + eps
            req_via_tht = r_v + eff_cl + eps
            req_via_hh = drill_r + r_vd + cfg.min_hole_to_hole_mm + eps
            req_via_hc = drill_r + r_v + cfg.min_hole_clearance_mm + eps

            for gy in range(y_lo, y_hi + 1):
                y_mm = self.origin_y + gy * g
                row = gy * nx
                for gx in range(x_lo, x_hi + 1):
                    x_mm = self.origin_x + gx * g
                    d_cu = point_to_pad_copper_distance(x_mm, y_mm, pad)
                    if is_foreign and d_cu < req_track_cu:
                        if f_pad:
                            track_blocked[row + gx] = 1
                        if b_pad:
                            track_blocked[n_cells + row + gx] = 1
                    if (
                        pad.is_fiducial
                        and math.hypot(x_mm - pad.x_mm, y_mm - pad.y_mm) < fid_excl
                    ):
                        via_blocked[row + gx] = 1
                    if pad.is_smd:
                        if d_cu < req_via_smd:
                            via_blocked[row + gx] = 1
                    elif is_foreign and d_cu < req_via_tht:
                        via_blocked[row + gx] = 1

                    if pad.drill_mm > 0.0:
                        d_center = math.hypot(x_mm - pad.x_mm, y_mm - pad.y_mm)
                        if is_foreign and d_center < req_track_hole:
                            track_blocked[row + gx] = 1
                            track_blocked[n_cells + row + gx] = 1
                        if d_center < req_via_hh or (
                            is_foreign and d_center < req_via_hc
                        ):
                            via_blocked[row + gx] = 1

        # 4. Fixed tracks (foreign only) + fixed-step crossing set
        fixed_step_blocked: set[tuple[int, int, int]] = set()
        for trk in self.fixed_tracks:
            if net and trk.net == net:
                continue
            lyr_idx = LAYER_TO_IDX.get(trk.layer)
            if lyr_idx is None:
                continue
            req_t = 0.5 * trk.width_mm + half_w + clearance_mm + eps
            req_v = (
                max(
                    0.5 * trk.width_mm + r_v + clearance_mm,
                    0.5 * trk.width_mm + r_vd + cfg.min_hole_clearance_mm,
                )
                + eps
            )
            pad_r = max(req_t, req_v) + g
            min_x = min(trk.start_mm[0], trk.end_mm[0]) - pad_r
            max_x = max(trk.start_mm[0], trk.end_mm[0]) + pad_r
            min_y = min(trk.start_mm[1], trk.end_mm[1]) - pad_r
            max_y = max(trk.start_mm[1], trk.end_mm[1]) + pad_r
            x_lo = max(0, math.floor((min_x - self.origin_x) / g))
            x_hi = min(nx - 1, math.ceil((max_x - self.origin_x) / g))
            y_lo = max(0, math.floor((min_y - self.origin_y) / g))
            y_hi = min(ny - 1, math.ceil((max_y - self.origin_y) / g))
            base_off = lyr_idx * n_cells
            for gy in range(y_lo, y_hi + 1):
                y_mm = self.origin_y + gy * g
                row = gy * nx
                for gx in range(x_lo, x_hi + 1):
                    x_mm = self.origin_x + gx * g
                    d = _point_to_segment_dist(
                        x_mm,
                        y_mm,
                        trk.start_mm[0],
                        trk.start_mm[1],
                        trk.end_mm[0],
                        trk.end_mm[1],
                    )
                    if d < req_t:
                        track_blocked[base_off + row + gx] = 1
                    if d < req_v:
                        via_blocked[row + gx] = 1
                    # Also block any grid edge from (gx, gy) crossing or violating clearance to trk
                    u_idx = base_off + row + gx
                    for dx_d, dy_d, _ in _DIRS_8:
                        ngx = gx + dx_d
                        ngy = gy + dy_d
                        if not (0 <= ngx < nx and 0 <= ngy < ny):
                            continue
                        v_idx = base_off + ngy * nx + ngx
                        if u_idx >= v_idx:
                            continue
                        nx_mm = self.origin_x + ngx * g
                        ny_mm = self.origin_y + ngy * g
                        if (
                            _segment_to_segment_dist(
                                (x_mm, y_mm), (nx_mm, ny_mm), trk.start_mm, trk.end_mm
                            )
                            < req_t
                        ):
                            fixed_step_blocked.add((lyr_idx, u_idx, v_idx))

        # 5. Fixed vias
        for via in self.fixed_vias:
            is_foreign = (not net) or (via.net != net)
            req_t = (
                max(
                    0.5 * via.diameter_mm + half_w + clearance_mm,
                    0.5 * via.drill_mm + half_w + cfg.min_hole_clearance_mm,
                )
                + eps
            )
            req_v_hh = 0.5 * via.drill_mm + r_vd + cfg.min_hole_to_hole_mm + eps
            req_v_f = (
                max(
                    0.5 * via.diameter_mm + r_v + clearance_mm,
                    0.5 * via.drill_mm + r_v + cfg.min_hole_clearance_mm,
                )
                + eps
            )
            pad_r = max(req_t, req_v_hh, req_v_f) + g
            x_lo = max(0, math.floor((via.x_mm - pad_r - self.origin_x) / g))
            x_hi = min(nx - 1, math.ceil((via.x_mm + pad_r - self.origin_x) / g))
            y_lo = max(0, math.floor((via.y_mm - pad_r - self.origin_y) / g))
            y_hi = min(ny - 1, math.ceil((via.y_mm + pad_r - self.origin_y) / g))
            for gy in range(y_lo, y_hi + 1):
                y_mm = self.origin_y + gy * g
                row = gy * nx
                for gx in range(x_lo, x_hi + 1):
                    x_mm = self.origin_x + gx * g
                    d = math.hypot(x_mm - via.x_mm, y_mm - via.y_mm)
                    if is_foreign and d < req_t:
                        track_blocked[row + gx] = 1
                        track_blocked[n_cells + row + gx] = 1
                    if d < req_v_hh or (is_foreign and d < req_v_f):
                        via_blocked[row + gx] = 1

        return track_blocked, via_blocked, fixed_step_blocked

    def _astar_subnet(
        self,
        start_nodes: Sequence[tuple[int, int, int, float]],
        goal_nodes: Sequence[tuple[int, int, int, float]],
        target_xy_cell: tuple[int, int],
        track_blocked: bytearray,
        via_blocked: bytearray,
        fixed_step_blocked: set[tuple[int, int, int]],
        track_occ: array.array,
        via_block_occ: array.array,
        history: array.array,
        present_factor: float,
        diag_owners: dict[tuple[int, int, int, int], set[str]],
        net_name: str,
        own_track_cells: set[int],
        own_via_block_cells: set[int],
        g_score: array.array,
        gen_stamp: array.array,
        parent: array.array,
        parent_dir: array.array,
        search_gen: int,
    ) -> list[tuple[int, int, int]] | None:
        """8-neighbor 2-layer octilinear A* with diagonal-crossing prevention."""
        if not start_nodes or not goal_nodes:
            return None

        cfg = self.config
        nx, ny = self.nx, self.ny
        n_cells = nx * ny
        layer_bias = cfg.layer_bias
        min_bias = min(layer_bias[0], layer_bias[1])
        via_cost = cfg.via_cost
        bend_cost = cfg.bend_cost
        tx, ty = target_xy_cell

        goal_map: dict[int, float] = {}
        for lyr, gx, gy, stub_cost in goal_nodes:
            idx = lyr * n_cells + gy * nx + gx
            if idx not in goal_map or stub_cost < goal_map[idx]:
                goal_map[idx] = stub_cost

        def _h(gx: int, gy: int) -> float:
            dx = abs(gx - tx)
            dy = abs(gy - ty)
            if dx > dy:
                return (dx + (_SQRT2 - 1.0) * dy) * min_bias
            return (dy + (_SQRT2 - 1.0) * dx) * min_bias

        heap: list[tuple[float, float, int]] = []
        for lyr, gx, gy, stub_cost in start_nodes:
            idx = lyr * n_cells + gy * nx + gx
            if track_blocked[idx]:
                continue
            if gen_stamp[idx] != search_gen or stub_cost < g_score[idx]:
                gen_stamp[idx] = search_gen
                g_score[idx] = stub_cost
                parent[idx] = -1
                parent_dir[idx] = -1
                heapq.heappush(heap, (stub_cost + _h(gx, gy), stub_cost, idx))

        best_goal_idx = -1
        best_goal_cost = float("inf")

        while heap:
            f_val, cur_g, idx = heapq.heappop(heap)
            if f_val >= best_goal_cost:
                break
            if cur_g > g_score[idx] + 1e-6:
                continue

            if idx in goal_map:
                total_g = cur_g + goal_map[idx]
                if total_g < best_goal_cost:
                    best_goal_cost = total_g
                    best_goal_idx = idx
                continue

            lyr = 0 if idx < n_cells else 1
            rem = idx - lyr * n_cells
            gy = rem // nx
            gx = rem - gy * nx
            pdir = parent_dir[idx]
            bias = layer_bias[lyr]
            base_off = lyr * n_cells

            # 8 planar neighbors
            for d_idx, (dx, dy, step_len) in enumerate(_DIRS_8):
                ngx = gx + dx
                ngy = gy + dy
                if not (0 <= ngx < nx and 0 <= ngy < ny):
                    continue
                n_idx = base_off + ngy * nx + ngx
                if track_blocked[n_idx]:
                    continue

                if fixed_step_blocked:
                    e_a, e_b = (idx, n_idx) if idx < n_idx else (n_idx, idx)
                    if (lyr, e_a, e_b) in fixed_step_blocked:
                        continue

                # Diagonal-crossing prevention against foreign routed nets
                if dx != 0 and dy != 0:
                    opp = _opposite_diag_key(lyr, gx, gy, dx, dy)
                    owners = diag_owners.get(opp)
                    if owners and (len(owners) > 1 or net_name not in owners):
                        continue

                b_cost = step_len * bias
                if 0 <= pdir < 8 and pdir != d_idx:
                    b_cost += bend_cost

                occ = track_occ[n_idx] - (1 if n_idx in own_track_cells else 0)
                p_pen = 1.0 if occ <= 0 else (1.0 + present_factor * occ)
                step_c = (b_cost + history[n_idx]) * p_pen
                ng = cur_g + step_c

                if gen_stamp[n_idx] != search_gen or ng < g_score[n_idx]:
                    gen_stamp[n_idx] = search_gen
                    g_score[n_idx] = ng
                    parent[n_idx] = idx
                    parent_dir[n_idx] = d_idx
                    heapq.heappush(heap, (ng + _h(ngx, ngy), ng, n_idx))

            # Layer transition (via)
            cell_2d = rem
            if not via_blocked[cell_2d]:
                other_lyr = 1 - lyr
                v_idx = other_lyr * n_cells + cell_2d
                if not track_blocked[v_idx]:
                    occ_t = track_occ[v_idx] - (1 if v_idx in own_track_cells else 0)
                    occ_v = via_block_occ[cell_2d] - (
                        1 if cell_2d in own_via_block_cells else 0
                    )
                    occ_tot = max(occ_t, occ_v)
                    p_pen = 1.0 if occ_tot <= 0 else (1.0 + present_factor * occ_tot)
                    step_c = (via_cost + history[v_idx]) * p_pen
                    ng = cur_g + step_c
                    if gen_stamp[v_idx] != search_gen or ng < g_score[v_idx]:
                        gen_stamp[v_idx] = search_gen
                        g_score[v_idx] = ng
                        parent[v_idx] = idx
                        parent_dir[v_idx] = 8
                        heapq.heappush(heap, (ng + _h(gx, gy), ng, v_idx))

        if best_goal_idx < 0:
            return None

        # Reconstruct path
        rev: list[tuple[int, int, int]] = []
        cur = best_goal_idx
        while cur >= 0:
            lyr = 0 if cur < n_cells else 1
            rem = cur - lyr * n_cells
            gy = rem // nx
            gx = rem - gy * nx
            rev.append((lyr, gx, gy))
            cur = parent[cur]
        rev.reverse()
        return rev

    def _path_to_segments_and_vias(
        self,
        net_name: str,
        width_mm: float,
        pad_a: PadObstacle,
        pad_b: PadObstacle,
        path: Sequence[tuple[int, int, int]],
    ) -> tuple[list[RoutedSegment], list[RoutedVia]]:
        """Convert a grid path + off-grid pad endpoints into merged segments and vias."""
        if not path:
            return [], []

        cfg = self.config
        segments: list[RoutedSegment] = []
        vias: list[RoutedVia] = []

        # Split path into per-layer runs; layer transitions emit vias
        runs: list[tuple[int, list[tuple[float, float]]]] = []
        cur_lyr = path[0][0]
        cur_pts: list[tuple[float, float]] = [(pad_a.x_mm, pad_a.y_mm)]
        cur_pts.append(self.cell_to_mm(path[0][1], path[0][2]))

        for i in range(1, len(path)):
            lyr, gx, gy = path[i]
            pt = self.cell_to_mm(gx, gy)
            if lyr != cur_lyr:
                runs.append((cur_lyr, cur_pts))
                vias.append(
                    RoutedVia(
                        net=net_name,
                        x_mm=pt[0],
                        y_mm=pt[1],
                        diameter_mm=cfg.via_diameter_mm,
                        drill_mm=cfg.via_drill_mm,
                    )
                )
                cur_lyr = lyr
                cur_pts = [pt]
            else:
                cur_pts.append(pt)

        cur_pts.append((pad_b.x_mm, pad_b.y_mm))
        runs.append((cur_lyr, cur_pts))

        for lyr, pts in runs:
            merged = merge_collinear_points(pts)
            lyr_name = LAYER_NAMES[lyr]
            for j in range(len(merged) - 1):
                if (
                    math.hypot(
                        merged[j + 1][0] - merged[j][0],
                        merged[j + 1][1] - merged[j][1],
                    )
                    > 1e-6
                ):
                    segments.append(
                        RoutedSegment(
                            net=net_name,
                            start_mm=merged[j],
                            end_mm=merged[j + 1],
                            width_mm=width_mm,
                            layer=lyr_name,
                        )
                    )
        return segments, vias

    def _find_exact_geometry_conflicts(
        self,
        net_segments: dict[str, list[RoutedSegment]],
        net_vias: dict[str, list[RoutedVia]],
    ) -> tuple[set[str], list[tuple[float, float]]]:
        """Verify exact pairwise Euclidean clearances across all routed nets."""
        cfg = self.config
        cl = cfg.clearance_mm
        eps = cfg.clearance_epsilon_mm * 0.5
        conflicting_nets: set[str] = set()
        hotspots: list[tuple[float, float]] = []

        net_names = sorted(net_segments.keys())
        for i in range(len(net_names)):
            na = net_names[i]
            segs_a = net_segments[na]
            vias_a = net_vias[na]
            for j in range(i + 1, len(net_names)):
                nb = net_names[j]
                segs_b = net_segments[nb]
                vias_b = net_vias[nb]

                # Segment-to-segment on same layer
                for sa in segs_a:
                    for sb in segs_b:
                        if sa.layer != sb.layer:
                            continue
                        req = 0.5 * (sa.width_mm + sb.width_mm) + cl - eps
                        if (
                            _segment_to_segment_dist(
                                sa.start_mm, sa.end_mm, sb.start_mm, sb.end_mm
                            )
                            < req
                        ):
                            conflicting_nets.add(na)
                            conflicting_nets.add(nb)
                            hotspots.append(
                                (
                                    0.25
                                    * (
                                        sa.start_mm[0]
                                        + sa.end_mm[0]
                                        + sb.start_mm[0]
                                        + sb.end_mm[0]
                                    ),
                                    0.25
                                    * (
                                        sa.start_mm[1]
                                        + sa.end_mm[1]
                                        + sb.start_mm[1]
                                        + sb.end_mm[1]
                                    ),
                                )
                            )

                # Via-to-via
                for va in vias_a:
                    for vb in vias_b:
                        req = (
                            max(
                                0.5 * (va.diameter_mm + vb.diameter_mm) + cl,
                                0.5 * (va.drill_mm + vb.drill_mm)
                                + cfg.min_hole_to_hole_mm,
                            )
                            - eps
                        )
                        if math.hypot(va.x_mm - vb.x_mm, va.y_mm - vb.y_mm) < req:
                            conflicting_nets.add(na)
                            conflicting_nets.add(nb)
                            hotspots.append(
                                (0.5 * (va.x_mm + vb.x_mm), 0.5 * (va.y_mm + vb.y_mm))
                            )

                # Via-to-segment (both directions)
                for vias_x, segs_y in ((vias_a, segs_b), (vias_b, segs_a)):
                    for v in vias_x:
                        for seg in segs_y:
                            req = (
                                max(
                                    0.5 * v.diameter_mm + 0.5 * seg.width_mm + cl,
                                    0.5 * v.drill_mm
                                    + 0.5 * seg.width_mm
                                    + cfg.min_hole_clearance_mm,
                                )
                                - eps
                            )
                            if (
                                _point_to_segment_dist(
                                    v.x_mm,
                                    v.y_mm,
                                    seg.start_mm[0],
                                    seg.start_mm[1],
                                    seg.end_mm[0],
                                    seg.end_mm[1],
                                )
                                < req
                            ):
                                conflicting_nets.add(na)
                                conflicting_nets.add(nb)
                                hotspots.append((v.x_mm, v.y_mm))

        return conflicting_nets, hotspots

    def route(self, nets: Sequence[NetSpec]) -> RouteResult:
        """Route *nets* using PathFinder negotiated congestion rip-up/reroute.

        Excludes ``config.pour_nets`` and nets with fewer than 2 pads.
        Guarantees never to emit overlapping or DRC-violating geometry: if
        ``max_iterations`` is reached with unresolved congestion or an
        unreachable pad, rips up only unresolved congested nets and returns
        all conflict-free routes plus ``congested_hotspots_mm``.
        """
        cfg = self.config
        pour_set = set(cfg.pour_nets)
        active_nets: list[NetSpec] = [
            n for n in nets if n.name not in pour_set and len(n.pads) >= 2
        ]
        if not active_nets:
            return RouteResult(
                success=True,
                routed_nets=[],
                unrouted_nets=[],
                segments=[],
                vias=[],
                congested_hotspots_mm=[],
                via_count=0,
                total_length_mm=0.0,
                iterations=0,
            )

        # Sort wider nets first, then deterministic by name
        active_nets.sort(
            key=lambda ns: (-cfg.width_for_net(ns.name, ns.width_mm), ns.name)
        )
        priority_rank = {ns.name: idx for idx, ns in enumerate(active_nets)}

        nx, ny = self.nx, self.ny
        n_cells = nx * ny
        total_3d = 2 * n_cells
        g = cfg.grid_mm
        eps = cfg.clearance_epsilon_mm

        # Precompute per-net static masks, MST edges, pad entry nodes, and stencils
        net_masks: dict[
            str, tuple[bytearray, bytearray, set[tuple[int, int, int]]]
        ] = {}
        net_mst: dict[str, list[tuple[int, int]]] = {}
        net_entries: dict[str, list[list[tuple[int, int, int, float]]]] = {}
        net_widths: dict[str, float] = {}
        net_clearances: dict[str, float] = {}
        stencil_cache: dict[float, tuple[tuple[int, int], ...]] = {}

        def _get_stencil(radius_mm: float) -> tuple[tuple[int, int], ...]:
            key = round(radius_mm, 5)
            st = stencil_cache.get(key)
            if st is None:
                st = compute_euclidean_stencil(radius_mm, g)
                stencil_cache[key] = st
            return st

        for ns in active_nets:
            w = cfg.width_for_net(ns.name, ns.width_mm)
            cl = cfg.clearance_mm if ns.clearance_mm is None else float(ns.clearance_mm)
            net_widths[ns.name] = w
            net_clearances[ns.name] = cl
            t_mask, v_mask, f_steps = self._build_net_masks(ns.name, w, cl)
            net_masks[ns.name] = (t_mask, v_mask, f_steps)
            net_mst[ns.name] = _prim_mst_edges(ns.pads)
            net_entries[ns.name] = [
                self._find_pad_entry_nodes(pad, ns.name, w, cl, t_mask)
                for pad in ns.pads
            ]

        # PathFinder shared state (64-bit float arrays to avoid float32 rounding drift)
        track_occ = array.array("H", [0]) * total_3d
        via_occ = array.array("H", [0]) * n_cells
        via_block_occ = array.array("H", [0]) * n_cells
        history = array.array("d", [0.0]) * total_3d
        g_score = array.array("d", [0.0]) * total_3d
        gen_stamp = array.array("I", [0]) * total_3d
        parent = array.array("i", [-1]) * total_3d
        parent_dir = array.array("b", [-1]) * total_3d
        search_gen = 0

        diag_owners: dict[tuple[int, int, int, int], set[str]] = {}
        net_track_cells: dict[str, set[int]] = {}
        net_center_cells: dict[str, set[int]] = {}
        net_via_cells: dict[str, set[int]] = {}
        net_via_centers: dict[str, set[int]] = {}
        net_via_block_cells: dict[str, set[int]] = {}
        net_diags: dict[str, set[tuple[int, int, int, int]]] = {}
        net_paths: dict[
            str, list[tuple[PadObstacle, PadObstacle, list[tuple[int, int, int]]]]
        ] = {}
        net_failed: set[str] = set()

        def _rip_up_net(name: str) -> None:
            for idx in net_track_cells.pop(name, ()):
                if track_occ[idx] > 0:
                    track_occ[idx] -= 1
            net_center_cells.pop(name, None)
            for idx2 in net_via_cells.pop(name, ()):
                if via_occ[idx2] > 0:
                    via_occ[idx2] -= 1
            net_via_centers.pop(name, None)
            for idx2 in net_via_block_cells.pop(name, ()):
                if via_block_occ[idx2] > 0:
                    via_block_occ[idx2] -= 1
            for dk in net_diags.pop(name, ()):
                owners = diag_owners.get(dk)
                if owners is not None:
                    owners.discard(name)
                    if not owners:
                        del diag_owners[dk]
            net_paths.pop(name, None)

        def _commit_net_occupancy(
            name: str,
            paths: list[tuple[PadObstacle, PadObstacle, list[tuple[int, int, int]]]],
        ) -> None:
            w = net_widths[name]
            cl = net_clearances[name]
            t_stencil = _get_stencil(w + cl + eps)
            v_track_stencil = _get_stencil(
                max(
                    0.5 * cfg.via_diameter_mm + 0.5 * w + cl,
                    0.5 * cfg.via_drill_mm + 0.5 * w + cfg.min_hole_clearance_mm,
                )
                + eps
            )
            v_via_stencil = _get_stencil(
                max(
                    cfg.via_diameter_mm + cl,
                    cfg.via_drill_mm + cfg.min_hole_to_hole_mm,
                )
                + eps
            )

            t_cells: set[int] = set()
            c_cells: set[int] = set()
            v_cells: set[int] = set()
            vc_cells: set[int] = set()
            vb_cells: set[int] = set()
            diags: set[tuple[int, int, int, int]] = set()

            for _, _, path in paths:
                for i, (lyr, gx, gy) in enumerate(path):
                    base_off = lyr * n_cells
                    c_cells.add(base_off + gy * nx + gx)
                    for dx, dy in t_stencil:
                        sx, sy = gx + dx, gy + dy
                        if 0 <= sx < nx and 0 <= sy < ny:
                            t_cells.add(base_off + sy * nx + sx)
                    # Tracks reserve via-to-track clearance in via_block_occ so
                    # foreign nets do not drop vias too close to this trace,
                    # without triggering false overuse when tracks cross on different layers.
                    for dx, dy in v_track_stencil:
                        sx, sy = gx + dx, gy + dy
                        if 0 <= sx < nx and 0 <= sy < ny:
                            vb_cells.add(sy * nx + sx)
                    if i > 0:
                        pl, pgx, pgy = path[i - 1]
                        if pl != lyr:
                            # Via at (gx, gy)
                            vc_cells.add(gy * nx + gx)
                            for dx, dy in v_track_stencil:
                                sx, sy = gx + dx, gy + dy
                                if 0 <= sx < nx and 0 <= sy < ny:
                                    c2 = sy * nx + sx
                                    t_cells.add(c2)
                                    t_cells.add(n_cells + c2)
                            for dx, dy in v_via_stencil:
                                sx, sy = gx + dx, gy + dy
                                if 0 <= sx < nx and 0 <= sy < ny:
                                    c2 = sy * nx + sx
                                    v_cells.add(c2)
                                    vb_cells.add(c2)
                        elif pgx != gx and pgy != gy:
                            diags.add(_diag_key(lyr, pgx, pgy, gx - pgx, gy - pgy))

            for idx in t_cells:
                track_occ[idx] += 1
            for idx2 in v_cells:
                via_occ[idx2] += 1
            for idx2 in vb_cells:
                via_block_occ[idx2] += 1
            for dk in diags:
                diag_owners.setdefault(dk, set()).add(name)

            net_track_cells[name] = t_cells
            net_center_cells[name] = c_cells
            net_via_cells[name] = v_cells
            net_via_centers[name] = vc_cells
            net_via_block_cells[name] = vb_cells
            net_diags[name] = diags
            net_paths[name] = paths

        def _route_single_net(ns: NetSpec, present_factor: float) -> bool:
            nonlocal search_gen
            t_mask, v_mask, f_steps = net_masks[ns.name]
            entries = net_entries[ns.name]
            mst_edges = net_mst[ns.name]

            own_t: set[int] = set()
            own_vb: set[int] = set()
            routed_subnets: list[
                tuple[PadObstacle, PadObstacle, list[tuple[int, int, int]]]
            ] = []

            for u, v in mst_edges:
                if not entries[u] or not entries[v]:
                    return False
                search_gen += 1
                target_cell = self.mm_to_cell(ns.pads[v].x_mm, ns.pads[v].y_mm)
                path = self._astar_subnet(
                    start_nodes=entries[u],
                    goal_nodes=entries[v],
                    target_xy_cell=target_cell,
                    track_blocked=t_mask,
                    via_blocked=v_mask,
                    fixed_step_blocked=f_steps,
                    track_occ=track_occ,
                    via_block_occ=via_block_occ,
                    history=history,
                    present_factor=present_factor,
                    diag_owners=diag_owners,
                    net_name=ns.name,
                    own_track_cells=own_t,
                    own_via_block_cells=own_vb,
                    g_score=g_score,
                    gen_stamp=gen_stamp,
                    parent=parent,
                    parent_dir=parent_dir,
                    search_gen=search_gen,
                )
                if path is None:
                    return False
                routed_subnets.append((ns.pads[u], ns.pads[v], path))
                for lyr, gx, gy in path:
                    own_t.add(lyr * n_cells + gy * nx + gx)
                    own_vb.add(gy * nx + gx)

            _commit_net_occupancy(ns.name, routed_subnets)
            return True

        def _find_overused() -> tuple[set[int], set[int]]:
            # Check overuse on centerline track cells and via center cells so
            # two clearance-clean traces do not trigger false halo-to-halo conflicts.
            ot: set[int] = set()
            ov: set[int] = set()
            for c_set in net_center_cells.values():
                for idx in c_set:
                    if track_occ[idx] > 1:
                        ot.add(idx)
            for vc_set in net_via_centers.values():
                for idx2 in vc_set:
                    if via_block_occ[idx2] > 1 or via_occ[idx2] > 1:
                        ov.add(idx2)
            return ot, ov

        present_factor = cfg.present_factor_initial
        iterations_used = 0
        net_by_name = {ns.name: ns for ns in active_nets}

        for iteration in range(1, max(1, cfg.max_iterations) + 1):
            iterations_used = iteration
            if iteration == 1:
                to_route = [ns.name for ns in active_nets]
            else:
                overused_t, overused_v = _find_overused()
                if not overused_t and not overused_v and not net_failed:
                    break

                # Update PathFinder history penalty monotonically on overused cells
                for idx in overused_t:
                    history[idx] += cfg.history_increment
                for idx2 in overused_v:
                    history[idx2] += cfg.history_increment
                    history[n_cells + idx2] += cfg.history_increment
                present_factor *= cfg.present_factor_scale

                # Rip up ONLY nets touching overused cells (plus any failed nets)
                congested_names: list[str] = []
                for ns in active_nets:
                    name = ns.name
                    if (
                        name in net_failed
                        or (net_center_cells.get(name, set()) & overused_t)
                        or (net_track_cells.get(name, set()) & overused_t)
                        or (net_via_centers.get(name, set()) & overused_v)
                        or (net_via_block_cells.get(name, set()) & overused_v)
                    ):
                        congested_names.append(name)

                if not congested_names:
                    break
                # Rotate rip-up order each iteration to break symmetry
                shift = (iteration - 1) % len(congested_names)
                to_route = congested_names[shift:] + congested_names[:shift]

            for name in to_route:
                _rip_up_net(name)
                net_failed.discard(name)
                ok = _route_single_net(net_by_name[name], present_factor)
                if not ok:
                    net_failed.add(name)

            # Check convergence immediately after routing pass
            ot_now, ov_now = _find_overused()
            if not ot_now and not ov_now and not net_failed:
                break

        # Post-loop: detect any remaining overused cells & rip up ONLY unresolved congested nets
        hotspots_set: set[tuple[float, float]] = set()
        overused_t_final, overused_v_final = _find_overused()
        for idx in overused_t_final:
            rem = idx if idx < n_cells else idx - n_cells
            gy = rem // nx
            gx = rem - gy * nx
            cx, cy = self.cell_to_mm(gx, gy)
            hotspots_set.add((round(cx, 4), round(cy, 4)))
        for idx2 in overused_v_final:
            gy = idx2 // nx
            gx = idx2 - gy * nx
            cx, cy = self.cell_to_mm(gx, gy)
            hotspots_set.add((round(cx, 4), round(cy, 4)))

        # Iteratively rip up the net touching the most overused cells until 0 grid overuse remains
        # (breaking ties by ripping up lower-priority nets first)
        while overused_t_final or overused_v_final:
            worst_name = ""
            worst_count = 0
            for name in sorted(net_paths.keys()):
                c = len(net_center_cells.get(name, set()) & overused_t_final) + len(
                    net_via_centers.get(name, set()) & overused_v_final
                )
                if c > worst_count or (
                    c == worst_count
                    and c > 0
                    and priority_rank.get(name, -1) > priority_rank.get(worst_name, -1)
                ):
                    worst_count = c
                    worst_name = name
            if not worst_name:
                break
            _rip_up_net(worst_name)
            net_failed.add(worst_name)
            overused_t_final, overused_v_final = _find_overused()

        # Convert surviving nets to merged segments & vias
        net_segments: dict[str, list[RoutedSegment]] = {}
        net_vias: dict[str, list[RoutedVia]] = {}
        for name, subnets in net_paths.items():
            segs: list[RoutedSegment] = []
            vs: list[RoutedVia] = []
            seen_vias: set[tuple[float, float]] = set()
            w = net_widths[name]
            for pad_a, pad_b, path in subnets:
                s_list, v_list = self._path_to_segments_and_vias(
                    name, w, pad_a, pad_b, path
                )
                segs.extend(s_list)
                for v_obj in v_list:
                    vkey = (round(v_obj.x_mm, 5), round(v_obj.y_mm, 5))
                    if vkey not in seen_vias:
                        seen_vias.add(vkey)
                        vs.append(v_obj)
            net_segments[name] = segs
            net_vias[name] = vs

        # Exact pairwise geometric safety gate: never emit overlapping or DRC-violating copper
        while True:
            bad_nets, geo_hotspots = self._find_exact_geometry_conflicts(
                net_segments, net_vias
            )
            if not bad_nets:
                break
            for hx, hy in geo_hotspots:
                hotspots_set.add((round(hx, 4), round(hy, 4)))
            # Rip up the lowest-priority conflicting net first (last in active_nets order)
            victim = max(bad_nets, key=lambda n: priority_rank.get(n, -1))
            net_segments.pop(victim, None)
            net_vias.pop(victim, None)
            net_failed.add(victim)

        # Record unreachable pad centers as hotspots when a net failed with no grid overuse
        for name in sorted(net_failed):
            if not hotspots_set:
                for pad in net_by_name[name].pads:
                    hotspots_set.add((round(pad.x_mm, 4), round(pad.y_mm, 4)))

        routed_nets = sorted(net_segments.keys())
        unrouted_nets = sorted(net_failed)
        all_segments: list[RoutedSegment] = []
        all_vias: list[RoutedVia] = []
        for name in routed_nets:
            all_segments.extend(net_segments[name])
            all_vias.extend(net_vias[name])

        total_len = sum(seg.length_mm() for seg in all_segments)
        return RouteResult(
            success=(len(unrouted_nets) == 0),
            routed_nets=routed_nets,
            unrouted_nets=unrouted_nets,
            segments=all_segments,
            vias=all_vias,
            congested_hotspots_mm=sorted(hotspots_set),
            via_count=len(all_vias),
            total_length_mm=total_len,
            iterations=iterations_used,
        )


def _pad_edge_distance_along_ray(pad: PadObstacle, ux: float, uy: float) -> float:
    """Distance from *pad* center to its copper boundary along unit vector *(ux, uy)*."""
    if pad.shape.lower() == "circle":
        return 0.5 * max(pad.width_mm, pad.height_mm)
    if pad.rot_deg:
        rad = math.radians(pad.rot_deg)
        c = math.cos(rad)
        s = math.sin(rad)
        lu = ux * c - uy * s
        lv = ux * s + uy * c
    else:
        lu, lv = ux, uy
    hx = 0.5 * pad.width_mm
    hy = 0.5 * pad.height_mm
    tx = (hx / abs(lu)) if abs(lu) > 1e-6 else 1e9
    ty = (hy / abs(lv)) if abs(lv) > 1e-6 else 1e9
    return min(tx, ty)


def _matches_pour_net(net: str, pour_set: set[str]) -> bool:
    if not net:
        return False
    return net in pour_set or net.lstrip("/") in pour_set


def plan_pour_fanouts(
    router: GridRouter,
    routed_segments: Sequence[RoutedSegment],
    routed_vias: Sequence[RoutedVia],
    pour_nets: Sequence[str] = ("GND",),
    *,
    pour_layers: Sequence[str] = ("B.Cu",),
    add_stitching_vias: bool | None = None,
    stitch_pitch_mm: float = 5.0,
) -> tuple[
    list[RoutedSegment],
    list[RoutedVia],
    list[tuple[float, float]],
    dict[str, list[tuple[float, float]]],
]:
    """Plan VP-001-compliant off-pad fanout stubs/vias for F.Cu SMD pour-net pads.

    Evaluates every candidate stub and via against the full obstacle set
    (all pads, keepouts, fixed copper, routed signal segments/vias, and
    previously accepted fanout stubs/vias). Optionally generates clearance-checked
    stitching vias when both ``F.Cu`` and ``B.Cu`` pour (or when
    ``add_stitching_vias=True``).

    Returns ``(fanout_segments, fanout_vias, failed_pad_xy_list, failed_pads_by_net)``.
    """
    pour_set = {p for p in pour_nets if p} | {p.lstrip("/") for p in pour_nets if p}
    if not pour_set:
        return ([], [], [], {})

    cfg = router.config
    r_v = 0.5 * cfg.via_diameter_mm
    eps = cfg.clearance_epsilon_mm

    dyn_tracks: list[TrackObstacle] = list(router.fixed_tracks) + [
        TrackObstacle(
            start_mm=s.start_mm,
            end_mm=s.end_mm,
            width_mm=s.width_mm,
            layer=s.layer,
            net=s.net,
            locked=False,
        )
        for s in routed_segments
    ]
    dyn_vias: list[ViaObstacle] = list(router.fixed_vias) + [
        ViaObstacle(
            x_mm=v.x_mm,
            y_mm=v.y_mm,
            diameter_mm=v.diameter_mm,
            drill_mm=v.drill_mm,
            net=v.net,
            locked=False,
        )
        for v in routed_vias
    ]

    obs_router = GridRouter(
        board_bbox_mm=router.bbox,
        pads=router.pads,
        keepouts=router.keepouts,
        tracks=dyn_tracks,
        vias=dyn_vias,
        config=cfg,
        board_outline_mm=router.board_outline,
    )
    # Use mutable lists so newly accepted fanout stubs/vias immediately block subsequent ones
    obs_router.fixed_tracks = dyn_tracks  # type: ignore[assignment]
    obs_router.fixed_vias = dyn_vias  # type: ignore[assignment]

    angles_deg = (
        0.0,
        90.0,
        180.0,
        270.0,
        45.0,
        135.0,
        225.0,
        315.0,
        22.5,
        67.5,
        112.5,
        157.5,
        202.5,
        247.5,
        292.5,
        337.5,
    )
    extra_steps = (0.10, 0.25, 0.45, 0.70, 1.00, 1.40, 1.90, 2.50, 3.20)

    fan_segments: list[RoutedSegment] = []
    fan_vias: list[RoutedVia] = []
    failed_pads: list[tuple[float, float]] = []
    failed_pads_by_net: dict[str, list[tuple[float, float]]] = {}

    needs_fcu_to_bcu = "B.Cu" in pour_layers
    matched_nets_ordered: list[str] = []

    for pad in router.pads:
        if not _matches_pour_net(pad.net, pour_set):
            continue
        if pad.net not in matched_nets_ordered:
            matched_nets_ordered.append(pad.net)
        if not needs_fcu_to_bcu:
            continue
        # Only F.Cu-only SMD pads need a fanout via to reach B.Cu pour
        if not pad.is_smd or "B.Cu" in pad.layers or "F.Cu" not in pad.layers:
            continue

        # Skip if an existing same-net track on F.Cu already connects this pad to a same-net via
        already_fanned = False
        for trk in dyn_tracks:
            if trk.layer != "F.Cu" or trk.net != pad.net:
                continue
            d_start = math.hypot(trk.start_mm[0] - pad.x_mm, trk.start_mm[1] - pad.y_mm)
            d_end = math.hypot(trk.end_mm[0] - pad.x_mm, trk.end_mm[1] - pad.y_mm)
            other_pt = (
                trk.end_mm
                if d_start < 0.05
                else (trk.start_mm if d_end < 0.05 else None)
            )
            if other_pt is not None and any(
                v.net == pad.net
                and math.hypot(v.x_mm - other_pt[0], v.y_mm - other_pt[1]) < 0.05
                for v in dyn_vias
            ):
                already_fanned = True
                break
        if already_fanned:
            continue

        width_mm = cfg.width_for_net(pad.net)
        placed = False
        for extra in extra_steps:
            for deg in angles_deg:
                rad = math.radians(deg)
                ux, uy = math.cos(rad), math.sin(rad)
                edge_d = _pad_edge_distance_along_ray(pad, ux, uy)
                dist = edge_d + r_v + eps + extra
                vx = round(pad.x_mm + ux * dist, 4)
                vy = round(pad.y_mm + uy * dist, 4)
                if obs_router.is_via_point_blocked(vx, vy, net=pad.net):
                    continue
                if not obs_router._stub_is_clear(
                    (pad.x_mm, pad.y_mm),
                    (vx, vy),
                    "F.Cu",
                    pad.net,
                    width_mm,
                    cfg.clearance_mm,
                ):
                    continue
                seg = RoutedSegment(
                    net=pad.net,
                    start_mm=(pad.x_mm, pad.y_mm),
                    end_mm=(vx, vy),
                    width_mm=width_mm,
                    layer="F.Cu",
                )
                via = RoutedVia(
                    net=pad.net,
                    x_mm=vx,
                    y_mm=vy,
                    diameter_mm=cfg.via_diameter_mm,
                    drill_mm=cfg.via_drill_mm,
                )
                fan_segments.append(seg)
                fan_vias.append(via)
                dyn_tracks.append(
                    TrackObstacle(
                        start_mm=seg.start_mm,
                        end_mm=seg.end_mm,
                        width_mm=seg.width_mm,
                        layer="F.Cu",
                        net=seg.net,
                        locked=False,
                    )
                )
                dyn_vias.append(
                    ViaObstacle(
                        x_mm=via.x_mm,
                        y_mm=via.y_mm,
                        diameter_mm=via.diameter_mm,
                        drill_mm=via.drill_mm,
                        net=via.net,
                        locked=False,
                    )
                )
                placed = True
                break
            if placed:
                break

        if not placed:
            pt = (round(pad.x_mm, 4), round(pad.y_mm, 4))
            failed_pads.append(pt)
            failed_pads_by_net.setdefault(pad.net, []).append(pt)

    # Optional stitching vias when both layers pour (or explicitly enabled)
    both_layers_pour = "F.Cu" in pour_layers and "B.Cu" in pour_layers
    do_stitch = (
        both_layers_pour if add_stitching_vias is None else bool(add_stitching_vias)
    )
    if do_stitch and matched_nets_ordered and stitch_pitch_mm > 0.0:
        primary_net = matched_nets_ordered[0]
        x0, y0, x1, y1 = router.bbox
        margin = max(cfg.min_copper_edge_clearance_mm + r_v + 0.5, 1.5)
        y = y0 + margin
        while y <= y1 - margin + 1e-6:
            x = x0 + margin
            while x <= x1 - margin + 1e-6:
                sx, sy = round(x, 4), round(y, 4)
                if not obs_router.is_via_point_blocked(sx, sy, net=primary_net):
                    in_no_pour = any(
                        ko.no_copperpour
                        and _point_to_polygon_distance(sx, sy, ko.polygon) < r_v + eps
                        for ko in router.keepouts
                    )
                    if not in_no_pour:
                        sv = RoutedVia(
                            net=primary_net,
                            x_mm=sx,
                            y_mm=sy,
                            diameter_mm=cfg.via_diameter_mm,
                            drill_mm=cfg.via_drill_mm,
                        )
                        fan_vias.append(sv)
                        dyn_vias.append(
                            ViaObstacle(
                                x_mm=sv.x_mm,
                                y_mm=sv.y_mm,
                                diameter_mm=sv.diameter_mm,
                                drill_mm=sv.drill_mm,
                                net=sv.net,
                                locked=False,
                            )
                        )
                x += stitch_pitch_mm
            y += stitch_pitch_mm

    return (fan_segments, fan_vias, failed_pads, failed_pads_by_net)


# ---------------------------------------------------------------------------
# Thin lazy-pcbnew adapter & standalone KICAD_PYTHON CLI
# ---------------------------------------------------------------------------


def _require_pcbnew() -> Any:
    """Lazily import ``pcbnew`` (only available under ``KICAD_PYTHON``)."""
    try:
        import pcbnew  # type: ignore
    except ImportError as exc:  # pragma: no cover - exercised under system python3
        raise RuntimeError(
            "pcbnew is unavailable in this Python interpreter. "
            "Run pcb_router.py with KICAD_PYTHON."
        ) from exc
    return pcbnew


def _mm_pt(pn: Any, x_mm: float, y_mm: float) -> Any:
    return pn.VECTOR2I(pn.FromMM(float(x_mm)), pn.FromMM(float(y_mm)))


def _layer_id(pn: Any, board: Any, layer_name: str) -> int:
    if layer_name == "F.Cu":
        return int(pn.F_Cu)
    if layer_name == "B.Cu":
        return int(pn.B_Cu)
    lid = int(board.GetLayerID(layer_name))
    if lid < 0:
        raise ValueError(f"Unknown KiCad layer name: {layer_name!r}")
    return lid


def _ensure_net(pn: Any, board: Any, net_name: str) -> Any:
    net = board.FindNet(net_name)
    if net is None:
        net = pn.NETINFO_ITEM(board, net_name)
        board.Add(net)
    return net


def clear_unlocked_routing(board: Any, *, clear_zones: bool = True) -> dict[str, int]:
    """Remove unlocked tracks, vias, and (optionally) non-rule-area copper zones.

    Preserves all locked tracks, locked vias, footprints, and ``RULE_AREA`` keepouts.
    """
    pn = _require_pcbnew()
    removed = {"tracks": 0, "vias": 0, "zones": 0}
    for item in list(board.GetTracks()):
        if item.IsLocked():
            continue
        is_via = item.Type() == pn.PCB_VIA_T
        board.Delete(item)
        if is_via:
            removed["vias"] += 1
        else:
            removed["tracks"] += 1
    if clear_zones:
        for zone in list(board.Zones()):
            if zone.GetIsRuleArea() or zone.IsLocked():
                continue
            board.Delete(zone)
            removed["zones"] += 1
    return removed


def _extract_rule_area_zones(pn: Any, zone: Any, source: str) -> list[KeepoutZone]:
    if not zone.GetIsRuleArea():
        return []
    outline = zone.Outline()
    if outline.OutlineCount() == 0:
        return []
    lset = zone.GetLayerSet()
    layers: list[str] = []
    if lset.Contains(pn.F_Cu):
        layers.append("F.Cu")
    if lset.Contains(pn.B_Cu):
        layers.append("B.Cu")
    if not layers:
        layers = ["*"]

    no_tracks = bool(zone.GetDoNotAllowTracks())
    no_vias = bool(zone.GetDoNotAllowVias())
    if hasattr(zone, "GetDoNotAllowZoneFills"):
        no_pour = bool(zone.GetDoNotAllowZoneFills())
    elif hasattr(zone, "GetDoNotAllowCopperPour"):
        no_pour = bool(zone.GetDoNotAllowCopperPour())
    else:
        no_pour = False

    out: list[KeepoutZone] = []
    for i in range(outline.OutlineCount()):
        chain = outline.COutline(i)
        pts = tuple(
            (pn.ToMM(chain.CPoint(idx).x), pn.ToMM(chain.CPoint(idx).y))
            for idx in range(chain.PointCount())
        )
        if len(pts) >= 3:
            out.append(
                KeepoutZone(
                    polygon=pts,
                    layers=tuple(layers),
                    no_tracks=no_tracks,
                    no_vias=no_vias,
                    no_copperpour=no_pour,
                    source=source,
                )
            )
    return out


def _extract_board_geometry(
    board: Any,
) -> tuple[
    tuple[float, float, float, float],
    tuple[tuple[float, float], ...] | None,
    list[PadObstacle],
    list[KeepoutZone],
    list[TrackObstacle],
    list[ViaObstacle],
]:
    """Extract outline, pads, pre-routed/locked copper, and granular RULE_AREA keepouts."""
    pn = _require_pcbnew()
    bbox_obj = board.GetBoardEdgesBoundingBox()
    bbox = (
        pn.ToMM(bbox_obj.GetLeft()),
        pn.ToMM(bbox_obj.GetTop()),
        pn.ToMM(bbox_obj.GetRight()),
        pn.ToMM(bbox_obj.GetBottom()),
    )

    outline_pts: tuple[tuple[float, float], ...] | None = None
    if hasattr(board, "GetBoardPolygonOutlines"):
        poly_set = pn.SHAPE_POLY_SET()
        try:
            board.GetBoardPolygonOutlines(poly_set, False)
        except TypeError:
            board.GetBoardPolygonOutlines(poly_set)
        if poly_set.OutlineCount() > 0:
            chain = poly_set.COutline(0)
            pts = tuple(
                (pn.ToMM(chain.CPoint(idx).x), pn.ToMM(chain.CPoint(idx).y))
                for idx in range(chain.PointCount())
            )
            if len(pts) >= 3:
                outline_pts = pts

    pads: list[PadObstacle] = []
    keepouts: list[KeepoutZone] = []

    for idx, zone in enumerate(board.Zones()):
        keepouts.extend(_extract_rule_area_zones(pn, zone, f"board_zone_{idx}"))

    shape_map = {
        pn.PAD_SHAPE_CIRCLE: "circle",
        pn.PAD_SHAPE_OVAL: "oval",
        pn.PAD_SHAPE_ROUNDRECT: "roundrect",
        pn.PAD_SHAPE_RECT: "rect",
    }

    for fp in board.GetFootprints():
        ref = fp.GetReference()
        fpid_str = fp.GetFPIDAsString() if hasattr(fp, "GetFPIDAsString") else ""
        is_fiducial = ("fiducial" in fpid_str.lower()) or ref.upper().startswith("FID")
        if hasattr(fp, "Zones"):
            for idx, zone in enumerate(fp.Zones()):
                keepouts.extend(_extract_rule_area_zones(pn, zone, f"{ref}_zone_{idx}"))
        crtyd_items = []
        if is_fiducial and hasattr(fp, "GraphicalItems"):
            for gi in fp.GraphicalItems():
                if gi.GetLayer() in (pn.F_CrtYd, pn.B_CrtYd):
                    crtyd_items.append(gi)
        for pad in fp.Pads():
            pos = pad.GetPosition()
            px_mm, py_mm = pn.ToMM(pos.x), pn.ToMM(pos.y)
            sz = pad.GetSize()
            dsz = pad.GetDrillSize()
            drill_mm = max(pn.ToMM(dsz.x), pn.ToMM(dsz.y))
            layers_list: list[str] = []
            if pad.IsOnLayer(pn.F_Cu):
                layers_list.append("F.Cu")
            if pad.IsOnLayer(pn.B_Cu):
                layers_list.append("B.Cu")
            is_smd = pad.GetAttribute() == pn.PAD_ATTRIB_SMD
            shape = shape_map.get(pad.GetShape(), "rect")
            raw_cl = (
                pad.GetLocalClearance() if hasattr(pad, "GetLocalClearance") else None
            )
            local_clearance_mm = (
                max(0.0, pn.ToMM(raw_cl)) if raw_cl is not None else 0.0
            )
            mask_lid = pn.F_Mask if "F.Cu" in layers_list else pn.B_Mask
            raw_sm = None
            if hasattr(pad, "GetSolderMaskExpansion"):
                try:
                    raw_sm = pad.GetSolderMaskExpansion(mask_lid)
                except TypeError:
                    raw_sm = None
            if raw_sm is None and hasattr(pad, "GetLocalSolderMaskMargin"):
                raw_sm = pad.GetLocalSolderMaskMargin()
            if raw_sm is None and hasattr(board, "GetDesignSettings"):
                ds = board.GetDesignSettings()
                if hasattr(ds, "m_SolderMaskExpansion"):
                    raw_sm = ds.m_SolderMaskExpansion
            solder_mask_margin_mm = (
                max(0.0, pn.ToMM(raw_sm)) if raw_sm is not None else 0.0
            )
            courtyard_radius_mm = 0.0
            if is_fiducial and crtyd_items:
                for gi in crtyd_items:
                    if (
                        hasattr(gi, "GetShape")
                        and hasattr(pn, "SHAPE_T_CIRCLE")
                        and gi.GetShape() == pn.SHAPE_T_CIRCLE
                        and hasattr(gi, "GetRadius")
                        and hasattr(gi, "GetCenter")
                    ):
                        c = gi.GetCenter()
                        r_mm = math.hypot(
                            pn.ToMM(c.x) - px_mm, pn.ToMM(c.y) - py_mm
                        ) + pn.ToMM(gi.GetRadius())
                        courtyard_radius_mm = max(courtyard_radius_mm, r_mm)
                    else:
                        gb = gi.GetBoundingBox()
                        r_mm = max(
                            abs(pn.ToMM(gb.GetLeft()) - px_mm),
                            abs(pn.ToMM(gb.GetRight()) - px_mm),
                            abs(pn.ToMM(gb.GetTop()) - py_mm),
                            abs(pn.ToMM(gb.GetBottom()) - py_mm),
                        )
                        courtyard_radius_mm = max(courtyard_radius_mm, r_mm)
            pads.append(
                PadObstacle(
                    x_mm=px_mm,
                    y_mm=py_mm,
                    width_mm=pn.ToMM(sz.x),
                    height_mm=pn.ToMM(sz.y),
                    net=pad.GetNetname(),
                    layers=tuple(layers_list),
                    shape=shape,
                    rot_deg=float(pad.GetOrientationDegrees()),
                    drill_mm=drill_mm,
                    is_smd=is_smd,
                    ref=ref,
                    pad_num=pad.GetNumber(),
                    local_clearance_mm=local_clearance_mm,
                    solder_mask_margin_mm=solder_mask_margin_mm,
                    is_fiducial=is_fiducial,
                    courtyard_radius_mm=courtyard_radius_mm,
                )
            )

    tracks: list[TrackObstacle] = []
    vias: list[ViaObstacle] = []
    for item in board.GetTracks():
        if item.Type() == pn.PCB_VIA_T:
            pos = item.GetPosition()
            drill_val = (
                pn.ToMM(item.GetDrillValue())
                if hasattr(item, "GetDrillValue")
                else pn.ToMM(item.GetDrill())
            )
            vias.append(
                ViaObstacle(
                    x_mm=pn.ToMM(pos.x),
                    y_mm=pn.ToMM(pos.y),
                    diameter_mm=pn.ToMM(item.GetWidth()),
                    drill_mm=drill_val,
                    net=item.GetNetname(),
                    locked=bool(item.IsLocked()),
                )
            )
        else:
            layer_name = item.GetLayerName()
            if layer_name in ("F.Cu", "B.Cu"):
                s = item.GetStart()
                e = item.GetEnd()
                tracks.append(
                    TrackObstacle(
                        start_mm=(pn.ToMM(s.x), pn.ToMM(s.y)),
                        end_mm=(pn.ToMM(e.x), pn.ToMM(e.y)),
                        width_mm=pn.ToMM(item.GetWidth()),
                        layer=layer_name,
                        net=item.GetNetname(),
                        locked=bool(item.IsLocked()),
                    )
                )

    pads.sort(key=lambda p: (p.ref, p.pad_num, round(p.x_mm, 4), round(p.y_mm, 4)))
    return bbox, outline_pts, pads, keepouts, tracks, vias


def _add_copper_pour_zone(
    pn: Any,
    board: Any,
    net_name: str,
    layer_name: str,
    bbox: tuple[float, float, float, float],
    cfg: RouteConfig,
    *,
    board_outline: Sequence[tuple[float, float]] | None = None,
) -> Any:
    """Add a copper pour zone on *layer_name* for *net_name*.

    Uses the extracted *board_outline* polygon when available (>= 3 vertices) so
    non-rectangular boards stay inside ``Edge.Cuts``; falls back to an inset
    bounding box otherwise.
    """
    target_lid = _layer_id(pn, board, layer_name)
    for z in board.Zones():
        if (
            not z.GetIsRuleArea()
            and z.GetLayer() == target_lid
            and z.GetNetname() == net_name
        ):
            if hasattr(z, "SetIslandRemovalMode") and hasattr(
                pn, "ISLAND_REMOVAL_MODE_ALWAYS"
            ):
                z.SetIslandRemovalMode(pn.ISLAND_REMOVAL_MODE_ALWAYS)
            return z

    if board_outline is not None and len(board_outline) >= 3:
        poly: Sequence[tuple[float, float]] = board_outline
    else:
        min_x, min_y, max_x, max_y = bbox
        inset = cfg.min_copper_edge_clearance_mm + 0.05
        poly = (
            (min_x + inset, min_y + inset),
            (max_x - inset, min_y + inset),
            (max_x - inset, max_y - inset),
            (min_x + inset, max_y - inset),
        )
    zone = pn.ZONE(board)
    zone.SetLayer(target_lid)
    zone.SetNet(_ensure_net(pn, board, net_name))
    zone.SetLocalClearance(pn.FromMM(cfg.clearance_mm))
    zone.SetMinThickness(pn.FromMM(cfg.zone_min_thickness_mm))
    if hasattr(zone, "SetThermalReliefGap"):
        zone.SetThermalReliefGap(pn.FromMM(cfg.zone_thermal_gap_mm))
    if hasattr(zone, "SetThermalReliefSpokeWidth"):
        zone.SetThermalReliefSpokeWidth(pn.FromMM(cfg.zone_thermal_spoke_width_mm))
    if hasattr(zone, "SetIslandRemovalMode") and hasattr(
        pn, "ISLAND_REMOVAL_MODE_ALWAYS"
    ):
        zone.SetIslandRemovalMode(pn.ISLAND_REMOVAL_MODE_ALWAYS)
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in poly:
        outline.Append(pn.FromMM(x), pn.FromMM(y))
    board.Add(zone)
    return zone


class _TrackSeg(NamedTuple):
    ax: float
    ay: float
    bx: float
    by: float
    half_width: float
    net_code: int


class _ViaCircle(NamedTuple):
    x: float
    y: float
    radius: float
    drill_radius: float
    net_code: int


class _PadBox(NamedTuple):
    x0: float
    y0: float
    x1: float
    y1: float
    drill_radius: float
    net_code: int
    has_hole: bool


def stitch_gnd_voids(
    board: Any,
    gnd_net: Any = "GND",
    gnd_zones: Sequence[Any] | None = None,
    *,
    via_diam: float = 0.60,
    via_drill: float = 0.30,
    clearance: float = 0.20,
    edge_margin: float = 0.80,
    min_area_mm2: float = 2.0,
    max_area_mm2: float | None = None,
    max_passes: int = 3,
    exclude_rects: Sequence[tuple[float, float, float, float]] = (),
    board_contains: Callable[[float, float, float], bool] | None = None,
) -> int:
    """Iteratively stitch fillable GND voids against BFS-verified live opposite-layer GND polygons.

    Temporarily switches GND zones to ``ISLAND_REMOVAL_MODE_NEVER`` to reveal
    fillable dead pockets, places DRC-clear stitching vias to BFS-verified live
    opposite-layer ``GND`` polygons, and restores ``ISLAND_REMOVAL_MODE_ALWAYS``
    with ``board.BuildConnectivity()`` both before and after ``ZONE_FILLER.Fill()``.
    """
    pn = _require_pcbnew()
    if isinstance(gnd_net, str):
        net_item = board.FindNet(gnd_net)
    else:
        net_item = gnd_net
    if net_item is None:
        return 0
    gnd_code = net_item.GetNetCode()

    zones = (
        list(gnd_zones)
        if gnd_zones is not None
        else [
            z
            for z in board.Zones()
            if (not z.GetIsRuleArea())
            and z.GetNetCode() == gnd_code
            and z.GetLayer() in (pn.F_Cu, pn.B_Cu)
        ]
    )
    if not zones:
        return 0

    if board_contains is None:
        ebb = board.GetBoardEdgesBoundingBox()
        bx0 = pn.ToMM(ebb.GetLeft())
        by0 = pn.ToMM(ebb.GetTop())
        bx1 = pn.ToMM(ebb.GetRight())
        by1 = pn.ToMM(ebb.GetBottom())

        def _rect_contains(px: float, py: float, m: float) -> bool:
            return (bx0 + m) <= px <= (bx1 - m) and (by0 + m) <= py <= (by1 - m)

        board_contains = _rect_contains

    # Collect RULE_AREA no-via keepouts from board and footprints
    no_via_keepouts: list[KeepoutZone] = []
    for idx, z in enumerate(board.Zones()):
        for ko in _extract_rule_area_zones(pn, z, f"board_zone_{idx}"):
            if ko.no_vias:
                no_via_keepouts.append(ko)
    for fp in board.GetFootprints():
        if hasattr(fp, "Zones"):
            for idx, z in enumerate(fp.Zones()):
                for ko in _extract_rule_area_zones(
                    pn, z, f"{fp.GetReference()}_zone_{idx}"
                ):
                    if ko.no_vias:
                        no_via_keepouts.append(ko)

    all_segs: list[_TrackSeg] = []
    all_vias: list[_ViaCircle] = []
    for trk in board.GetTracks():
        nc = trk.GetNetCode()
        if trk.Type() == pn.PCB_VIA_T:
            pos = trk.GetPosition()
            try:
                vw = pn.ToMM(trk.GetWidth(pn.F_Cu))
            except TypeError:
                vw = pn.ToMM(trk.GetWidth())
            vd = (
                pn.ToMM(trk.GetDrillValue())
                if hasattr(trk, "GetDrillValue")
                else pn.ToMM(trk.GetDrill())
            )
            all_vias.append(
                _ViaCircle(pn.ToMM(pos.x), pn.ToMM(pos.y), vw * 0.5, vd * 0.5, nc)
            )
        else:
            st, en = trk.GetStart(), trk.GetEnd()
            all_segs.append(
                _TrackSeg(
                    pn.ToMM(st.x),
                    pn.ToMM(st.y),
                    pn.ToMM(en.x),
                    pn.ToMM(en.y),
                    pn.ToMM(trk.GetWidth()) * 0.5,
                    nc,
                )
            )

    pad_boxes: list[_PadBox] = []
    pth_gnd_pts: list[Any] = []
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            pbb = pad.GetBoundingBox()
            px0, py0 = pn.ToMM(pbb.GetLeft()), pn.ToMM(pbb.GetTop())
            px1, py1 = pn.ToMM(pbb.GetRight()), pn.ToMM(pbb.GetBottom())
            attr = pad.GetAttribute()
            is_npth = attr == pn.PAD_ATTRIB_NPTH
            is_pth = attr == pn.PAD_ATTRIB_PTH
            pnc = pad.GetNetCode()
            if is_pth and pnc == gnd_code:
                pth_gnd_pts.append(pad.GetPosition())
            dsz = pad.GetDrillSize()
            dr = (
                pn.ToMM(max(dsz.x, dsz.y)) * 0.5
                if (
                    is_npth
                    or is_pth
                    or (pad.IsOnLayer(pn.F_Cu) and pad.IsOnLayer(pn.B_Cu))
                )
                else 0.0
            )
            pad_boxes.append(_PadBox(px0, py0, px1, py1, dr, pnc, is_npth or dr > 0.0))

    vr = via_diam * 0.5
    vdr = via_drill * 0.5

    def _exact_via_clear(vx: float, vy: float) -> bool:
        if not board_contains(vx, vy, edge_margin):
            return False
        for ex0, ey0, ex1, ey1 in exclude_rects:
            if (ex0 - 0.5) <= vx <= (ex1 + 0.5) and (ey0 - 0.5) <= vy <= (ey1 + 0.5):
                return False
        for ko in no_via_keepouts:
            if _point_to_polygon_distance(vx, vy, ko.polygon) < vr + 0.03:
                return False
        for seg in all_segs:
            if (
                seg.net_code != gnd_code
                and _point_to_segment_dist(vx, vy, seg.ax, seg.ay, seg.bx, seg.by)
                < vr + seg.half_width + clearance + 0.03
            ):
                return False
        for via in all_vias:
            d = math.hypot(vx - via.x, vy - via.y)
            if d < vdr + via.drill_radius + 0.27:
                return False
            if via.net_code != gnd_code and d < vr + via.radius + clearance + 0.03:
                return False
        for pad in pad_boxes:
            dx = max(0.0, pad.x0 - vx, vx - pad.x1)
            dy = max(0.0, pad.y0 - vy, vy - pad.y1)
            d_box = math.hypot(dx, dy)
            if not pad.has_hole and d_box < vr + 0.16:
                return False
            if pad.net_code != gnd_code and d_box < vr + clearance + 0.03:
                return False
            if pad.has_hole:
                pcx, pcy = (pad.x0 + pad.x1) * 0.5, (pad.y0 + pad.y1) * 0.5
                if math.hypot(vx - pcx, vy - pcy) < vdr + pad.drill_radius + 0.27:
                    return False
        return True

    def _main_connected_polys() -> dict[int, Any]:
        polys_meta: list[tuple[int, float, Any]] = []
        for z in zones:
            lyr = z.GetLayer()
            ps = z.GetFilledPolysList(lyr)
            for idx in range(ps.OutlineCount()):
                ol = ps.Outline(idx)
                sub = pn.SHAPE_POLY_SET()
                sub.AddOutline(ol)
                polys_meta.append((lyr, ol.Area() / 1e12, sub))

        if not polys_meta:
            return {
                pn.F_Cu: pn.SHAPE_POLY_SET(),
                pn.B_Cu: pn.SHAPE_POLY_SET(),
            }

        bridges = [
            _mm_pt(pn, v.x, v.y) for v in all_vias if v.net_code == gnd_code
        ] + pth_gnd_pts

        adj: list[set[int]] = [set() for _ in range(len(polys_meta))]
        for pt in bridges:
            hits = [k for k, (_, _, sub) in enumerate(polys_meta) if sub.Contains(pt)]
            for a in hits:
                for b in hits:
                    if a != b:
                        adj[a].add(b)

        for trk in board.GetTracks():
            if trk.Type() == pn.PCB_VIA_T or trk.GetNetCode() != gnd_code:
                continue
            lyr = trk.GetLayer()
            st, en = trk.GetStart(), trk.GetEnd()
            hits = [
                k
                for k, (pl, _, sub) in enumerate(polys_meta)
                if pl == lyr and (sub.Contains(st) or sub.Contains(en))
            ]
            for a in hits:
                for b in hits:
                    if a != b:
                        adj[a].add(b)

        root = max(range(len(polys_meta)), key=lambda k: polys_meta[k][1])
        visited = {root}
        queue = [root]
        while queue:
            u = queue.pop()
            for v in adj[u]:
                if v not in visited:
                    visited.add(v)
                    queue.append(v)

        res = {
            pn.F_Cu: pn.SHAPE_POLY_SET(),
            pn.B_Cu: pn.SHAPE_POLY_SET(),
        }
        for k in visited:
            lyr, _, sub = polys_meta[k]
            for j in range(sub.OutlineCount()):
                res[lyr].AddOutline(sub.Outline(j))
        return res

    def _set_island_mode(mode_attr: str) -> None:
        if hasattr(pn, mode_attr):
            mode_val = getattr(pn, mode_attr)
            for z in zones:
                if hasattr(z, "SetIslandRemovalMode"):
                    z.SetIslandRemovalMode(mode_val)

    def _build_conn() -> None:
        if hasattr(board, "BuildConnectivity"):
            board.BuildConnectivity()

    filler = pn.ZONE_FILLER(board)
    _set_island_mode("ISLAND_REMOVAL_MODE_ALWAYS")
    _build_conn()
    filler.Fill(board.Zones())
    _build_conn()
    live_polys = _main_connected_polys()

    void_vias = 0
    for _ in range(max_passes):
        _set_island_mode("ISLAND_REMOVAL_MODE_NEVER")
        filler.Fill(board.Zones())

        pass_vias = 0
        for z in zones:
            lyr = z.GetLayer()
            opp_lyr = pn.B_Cu if lyr == pn.F_Cu else pn.F_Cu
            ps = z.GetFilledPolysList(lyr)
            own_live = live_polys[lyr]
            opp_live = live_polys[opp_lyr]
            for i in range(ps.OutlineCount()):
                ol = ps.Outline(i)
                area_mm2 = ol.Area() / 1e12
                if area_mm2 < min_area_mm2 or (
                    max_area_mm2 is not None and area_mm2 >= max_area_mm2
                ):
                    continue
                sub = pn.SHAPE_POLY_SET()
                sub.AddOutline(ol)
                bb = ol.BBox()
                x0, y0 = pn.ToMM(bb.GetLeft()), pn.ToMM(bb.GetTop())
                x1, y1 = pn.ToMM(bb.GetRight()), pn.ToMM(bb.GetBottom())
                cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5

                already_live = False
                for iy in range(max(1, int((y1 - y0) / 0.50)) + 1):
                    sy = round(y0 + iy * 0.50, 2)
                    for ix in range(max(1, int((x1 - x0) / 0.50)) + 1):
                        sx = round(x0 + ix * 0.50, 2)
                        pt_v = _mm_pt(pn, sx, sy)
                        if sub.Contains(pt_v) and own_live.Contains(pt_v):
                            already_live = True
                            break
                    if already_live:
                        break
                if already_live:
                    continue

                max_vias = max(1, min(6, int(area_mm2 / 12.0) + 1))
                min_sep = 4.5
                placed_pts: list[tuple[float, float]] = []

                for step_mm in (0.50, 0.15):
                    if placed_pts:
                        break
                    gx0 = math.ceil(x0 / step_mm) * step_mm
                    gy0 = math.ceil(y0 / step_mm) * step_mm
                    candidates: list[tuple[int, float, float, float]] = []
                    vy = gy0
                    while vy <= y1 + 1e-6:
                        vx = gx0
                        while vx <= x1 + 1e-6:
                            rvx, rvy = round(vx, 2), round(vy, 2)
                            pt_vec = _mm_pt(pn, rvx, rvy)
                            if (
                                sub.Contains(pt_vec)
                                and opp_live.Contains(pt_vec)
                                and _exact_via_clear(rvx, rvy)
                            ):
                                margin = 0.45
                                interior = 0
                                for dx, dy in (
                                    (margin, 0.0),
                                    (-margin, 0.0),
                                    (0.0, margin),
                                    (0.0, -margin),
                                ):
                                    nb = _mm_pt(pn, rvx + dx, rvy + dy)
                                    if sub.Contains(nb) and opp_live.Contains(nb):
                                        interior += 1
                                dist_c = math.hypot(rvx - cx, rvy - cy)
                                candidates.append((-interior, dist_c, rvx, rvy))
                            vx += step_mm
                        vy += step_mm

                    candidates.sort()
                    for _, _, rvx, rvy in candidates:
                        if len(placed_pts) >= max_vias:
                            break
                        if any(
                            math.hypot(rvx - px, rvy - py) < min_sep
                            for px, py in placed_pts
                        ):
                            continue
                        if not _exact_via_clear(rvx, rvy):
                            continue
                        via = pn.PCB_VIA(board)
                        via.SetPosition(_mm_pt(pn, rvx, rvy))
                        via.SetWidth(pn.FromMM(via_diam))
                        via.SetDrill(pn.FromMM(via_drill))
                        via.SetLayerPair(pn.F_Cu, pn.B_Cu)
                        via.SetNet(net_item)
                        board.Add(via)
                        all_vias.append(_ViaCircle(rvx, rvy, vr, vdr, gnd_code))
                        placed_pts.append((rvx, rvy))
                        void_vias += 1
                        pass_vias += 1

        _set_island_mode("ISLAND_REMOVAL_MODE_ALWAYS")
        _build_conn()
        filler.Fill(board.Zones())
        _build_conn()
        live_polys = _main_connected_polys()
        if pass_vias == 0:
            break

    _build_conn()
    return void_vias


def route_board(
    board: Any,
    rules: Any = None,
    *,
    config: RouteConfig | None = None,
    clear_unlocked: bool = False,
    pour_layers: Sequence[str] = ("B.Cu",),
    add_stitching_vias: bool | None = None,
    stitch_pitch_mm: float = 5.0,
    stitch_voids: bool = False,
    commit: bool = True,
    add_pour_zones: bool = True,
    refill: bool = True,
) -> RouteResult:
    """Route a KiCad ``pcbnew.BOARD`` using :class:`GridRouter` and commit results.

    Extracts board outline, pads, pre-routed/locked tracks and vias, and granular
    ``RULE_AREA`` keepouts; excludes ``config.pour_nets`` from signal routing;
    emits ``VP-001``-compliant off-pad fanout stubs/vias for ``F.Cu`` SMD pour-net
    pads; adds copper pour zones on *pour_layers* (default ``("B.Cu",)``); and
    refills zones.
    """
    pn = _require_pcbnew()
    if clear_unlocked:
        clear_unlocked_routing(board, clear_zones=True)

    if config is not None:
        base_cfg = config
    elif rules is not None:
        base_cfg = RouteConfig.from_board_rules(rules)
    else:
        base_cfg = RouteConfig()

    bbox, outline, pads, keepouts, fixed_tracks, fixed_vias = _extract_board_geometry(
        board
    )

    # Group pads by net name (skip empty and unconnected-* nets)
    pads_by_net: dict[str, list[PadObstacle]] = {}
    for pad in pads:
        if not pad.net or pad.net.startswith("unconnected-"):
            continue
        pads_by_net.setdefault(pad.net, []).append(pad)

    # Resolve actual board net names matching config.pour_nets (handles "GND" and "/GND")
    pour_tokens = {p for p in base_cfg.pour_nets if p} | {
        p.lstrip("/") for p in base_cfg.pour_nets if p
    }
    matched_pour_nets = tuple(
        sorted(n for n in pads_by_net if _matches_pour_net(n, pour_tokens))
    )

    # Propagate per-net width overrides for both bare and slash-prefixed net names
    expanded_widths = dict(base_cfg.net_widths_mm)
    for net_name in pads_by_net:
        if net_name not in expanded_widths:
            bare = net_name.lstrip("/")
            if bare in base_cfg.net_widths_mm:
                expanded_widths[net_name] = base_cfg.net_widths_mm[bare]

    eff_cfg = replace(
        base_cfg,
        pour_nets=matched_pour_nets,
        net_widths_mm=expanded_widths,
    )

    net_specs = [
        NetSpec(name=net_name, pads=tuple(net_pads))
        for net_name, net_pads in sorted(pads_by_net.items())
        if len(net_pads) >= 2
    ]

    # 1. Plan VP-001-compliant SMD pour-net fanout stubs/vias BEFORE signal routing
    # so signal traces cannot box in decoupling/GND SMD pads on F.Cu.
    pre_router = GridRouter(
        board_bbox_mm=bbox,
        pads=pads,
        keepouts=keepouts,
        tracks=fixed_tracks,
        vias=fixed_vias,
        config=eff_cfg,
        board_outline_mm=outline,
    )
    fan_segs, fan_vias, failed_pour_pads, failed_pour_pads_by_net = plan_pour_fanouts(
        pre_router,
        [],
        [],
        matched_pour_nets,
        pour_layers=pour_layers,
        add_stitching_vias=False,
    )

    # Feed accepted pour fanout stubs/vias as obstacles for signal routing
    routing_tracks = list(fixed_tracks) + [
        TrackObstacle(
            start_mm=s.start_mm,
            end_mm=s.end_mm,
            width_mm=s.width_mm,
            layer=s.layer,
            net=s.net,
            locked=False,
        )
        for s in fan_segs
    ]
    routing_vias = list(fixed_vias) + [
        ViaObstacle(
            x_mm=v.x_mm,
            y_mm=v.y_mm,
            diameter_mm=v.diameter_mm,
            drill_mm=v.drill_mm,
            net=v.net,
            locked=False,
        )
        for v in fan_vias
    ]

    router = GridRouter(
        board_bbox_mm=bbox,
        pads=pads,
        keepouts=keepouts,
        tracks=routing_tracks,
        vias=routing_vias,
        config=eff_cfg,
        board_outline_mm=outline,
    )
    result = router.route(net_specs)

    # 2. Optional stitching vias after signal routing (avoids all routed copper)
    both_layers_pour = "F.Cu" in pour_layers and "B.Cu" in pour_layers
    do_stitch = (
        both_layers_pour if add_stitching_vias is None else bool(add_stitching_vias)
    )
    stitch_segs: list[RoutedSegment] = []
    stitch_vias: list[RoutedVia] = []
    if do_stitch and matched_pour_nets and stitch_pitch_mm > 0.0:
        stitch_segs, stitch_vias, _, _ = plan_pour_fanouts(
            router,
            result.segments,
            result.vias,
            matched_pour_nets,
            pour_layers=pour_layers,
            add_stitching_vias=True,
            stitch_pitch_mm=stitch_pitch_mm,
        )

    all_segments = list(result.segments) + fan_segs + stitch_segs
    all_vias = list(result.vias) + fan_vias + stitch_vias
    hotspots = list(result.congested_hotspots_mm)
    unrouted = list(result.unrouted_nets)
    if failed_pour_pads:
        for pt in failed_pour_pads:
            if pt not in hotspots:
                hotspots.append(pt)
        for pnet in sorted(failed_pour_pads_by_net):
            if pnet not in unrouted:
                unrouted.append(pnet)
        unrouted.sort()

    final_result = RouteResult(
        success=(len(unrouted) == 0),
        routed_nets=list(result.routed_nets),
        unrouted_nets=unrouted,
        segments=all_segments,
        vias=all_vias,
        congested_hotspots_mm=sorted(set(hotspots)),
        via_count=len(all_vias),
        total_length_mm=sum(s.length_mm() for s in all_segments),
        iterations=result.iterations,
    )

    if commit:
        for seg in all_segments:
            trk = pn.PCB_TRACK(board)
            trk.SetStart(_mm_pt(pn, *seg.start_mm))
            trk.SetEnd(_mm_pt(pn, *seg.end_mm))
            trk.SetWidth(pn.FromMM(seg.width_mm))
            trk.SetLayer(_layer_id(pn, board, seg.layer))
            if seg.net:
                trk.SetNet(_ensure_net(pn, board, seg.net))
            board.Add(trk)

        for v in all_vias:
            via = pn.PCB_VIA(board)
            via.SetPosition(_mm_pt(pn, v.x_mm, v.y_mm))
            via.SetWidth(pn.FromMM(v.diameter_mm))
            via.SetDrill(pn.FromMM(v.drill_mm))
            via.SetLayerPair(pn.F_Cu, pn.B_Cu)
            if v.net:
                via.SetNet(_ensure_net(pn, board, v.net))
            board.Add(via)

        if add_pour_zones and matched_pour_nets:
            for layer_name in pour_layers:
                for pnet in matched_pour_nets:
                    _add_copper_pour_zone(
                        pn,
                        board,
                        pnet,
                        layer_name,
                        bbox,
                        eff_cfg,
                        board_outline=outline,
                    )

        if refill and len(board.Zones()) > 0:
            if hasattr(board, "BuildConnectivity"):
                board.BuildConnectivity()
            filler = pn.ZONE_FILLER(board)
            filler.Fill(board.Zones())
            if hasattr(board, "BuildConnectivity"):
                board.BuildConnectivity()
            if stitch_voids and matched_pour_nets and both_layers_pour:
                for pnet in matched_pour_nets:
                    stitch_gnd_voids(
                        board,
                        pnet,
                        via_diam=eff_cfg.via_diameter_mm,
                        via_drill=eff_cfg.via_drill_mm,
                        clearance=eff_cfg.clearance_mm,
                    )

    return final_result


def _parse_net_widths(items: Sequence[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for raw in items:
        if "=" not in raw:
            raise ValueError(f"Expected NET=WIDTH_MM, got {raw!r}")
        net_name, width_str = raw.split("=", 1)
        out[net_name.strip()] = float(width_str.strip())
    return out


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Route a 2-layer KiCad 10 .kicad_pcb using PathFinder negotiated congestion "
            "(run under KICAD_PYTHON)."
        )
    )
    parser.add_argument("board", help="Path to .kicad_pcb file to route")
    parser.add_argument(
        "--fab-preset",
        default="jlcpcb-2layer-std",
        help="Fab Preset ID (default: jlcpcb-2layer-std)",
    )
    parser.add_argument(
        "--grid-mm",
        type=float,
        default=0.25,
        help="Routing grid pitch in mm (default: 0.25)",
    )
    parser.add_argument(
        "--pour-nets",
        default="GND",
        help="Comma-separated pour net names excluded from signal routing (default: GND)",
    )
    parser.add_argument(
        "--pour-layers",
        default="B.Cu",
        help="Comma-separated copper layers for pour zones (default: B.Cu)",
    )
    parser.add_argument(
        "--net-width",
        action="append",
        default=[],
        metavar="NET=MM",
        help="Per-net track width override in mm (repeatable, e.g. --net-width +12V=0.5)",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=30,
        help="Maximum PathFinder rip-up/reroute iterations (default: 30)",
    )
    parser.add_argument(
        "--clear-unlocked",
        action="store_true",
        help="Clear unlocked tracks, vias, and copper pour zones before routing",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Optional output .kicad_pcb path (default: overwrite input board)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON RouteResult summary to stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    pn = _require_pcbnew()
    skill_scripts = str(Path(__file__).resolve().parent)
    if skill_scripts not in sys.path:
        sys.path.insert(0, skill_scripts)

    import _hw_path  # noqa: F401
    import kicad_pcb_builder as pb
    from kicad_hw import fab_presets

    board_path = Path(args.board).resolve()
    out_path = Path(args.output).resolve() if args.output else board_path
    pro_path = board_path.with_suffix(".kicad_pro")
    pro_rules = (
        fab_presets.read_kicad_pro_rules(pro_path) if pro_path.is_file() else None
    )
    net_widths = _parse_net_widths(args.net_width)
    rules = pb.BoardRules.from_preset(
        args.fab_preset, pro_rules, net_widths_mm=net_widths
    )

    pour_nets = tuple(p.strip() for p in args.pour_nets.split(",") if p.strip())
    pour_layers = tuple(l.strip() for l in args.pour_layers.split(",") if l.strip())

    cfg = RouteConfig.from_board_rules(
        rules,
        grid_mm=args.grid_mm,
        max_iterations=args.max_iterations,
        net_widths_mm=net_widths,
        pour_nets=pour_nets,
    )

    board = pn.LoadBoard(str(board_path))
    result = route_board(
        board,
        rules,
        config=cfg,
        clear_unlocked=args.clear_unlocked,
        pour_layers=pour_layers,
        commit=True,
        add_pour_zones=bool(pour_nets),
        refill=True,
    )
    pn.SaveBoard(str(out_path), board)

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        status = "OK" if result.success else "PARTIAL"
        print(
            f"[{status}] routed={len(result.routed_nets)} "
            f"unrouted={len(result.unrouted_nets)} "
            f"vias={result.via_count} "
            f"length={result.total_length_mm:.2f} mm "
            f"iterations={result.iterations}"
        )
        if result.unrouted_nets:
            print("Unrouted nets:", ", ".join(result.unrouted_nets))

    return 0 if result.success else 1


if __name__ == "__main__":
    sys.exit(main())
