"""KiCad 10 ``pcbnew`` PCB builder, DFM geometry helpers, and targeted edit primitives.

Python 3.9+ stdlib-only. Pure-Python geometry and planning helpers work under both
system ``python3`` and ``KICAD_PYTHON``; ``pcbnew``-backed board construction and
mutation functions require ``KICAD_PYTHON`` (KiCad 10 bundled Python).
"""

from __future__ import annotations

import math
import os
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
from kicad_hw import fab_presets, sexp
from kicad_hw import netlist as hw_netlist

try:
    import pcbnew  # type: ignore
except ImportError:  # pragma: no cover - exercised under system python3
    pcbnew = None

DEFAULT_FIDUCIAL_FP = "Fiducial:Fiducial_1mm_Mask2mm"
MIN_FIDUCIAL_EDGE_CLEARANCE_MM = 3.85
MAX_DECOUPLING_DISTANCE_MM = 3.0
MIN_SILK_HEIGHT_MM = 0.80
MIN_SILK_THICKNESS_MM = 0.15
QR_SIZE_MM = 5.0
QR_KEEPOUT_MARGIN_MM = 0.50

_BOM_PROPERTIES = ("MPN", "Manufacturer", "LCSC", "JLCPCB_Class")
_MACOS_FP_DIR = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")
_LINUX_FP_DIRS = (
    Path("/usr/share/kicad/footprints"),
    Path("/usr/local/share/kicad/footprints"),
)


def _require_pcbnew() -> Any:
    if pcbnew is None:
        raise RuntimeError(
            "pcbnew is unavailable in this Python interpreter. "
            "Run this script with KICAD_PYTHON (e.g., via kicad_hw.toolchain.run_kicad_python)."
        )
    return pcbnew


# ---------------------------------------------------------------------------
# Pure-Python data models & geometry helpers (work under python3 & KICAD_PYTHON)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BoardRules:
    """Effective PCB design rules merged from ``.kicad_pro`` and a Fab Preset."""

    preset_id: str
    min_track_width_mm: float
    min_clearance_mm: float
    min_via_diameter_mm: float
    min_via_drill_mm: float
    min_via_annular_width_mm: float
    min_copper_edge_clearance_mm: float
    default_track_width_mm: float
    default_clearance_mm: float
    default_via_diameter_mm: float
    default_via_drill_mm: float
    min_hole_clearance_mm: float = 0.25
    min_hole_to_hole_mm: float = 0.50
    net_classes: dict[str, dict[str, float]] = field(default_factory=dict)
    net_widths_mm: dict[str, float] = field(default_factory=dict)

    def track_width_for_net(
        self,
        net: str,
        *,
        override_mm: float | None = None,
        net_class: str | None = None,
    ) -> float:
        """Return effective track width for *net*, clamped to ``min_track_width_mm``."""
        if override_mm is not None:
            w = float(override_mm)
        elif net in self.net_widths_mm:
            w = float(self.net_widths_mm[net])
        elif (
            net_class
            and net_class in self.net_classes
            and "track_width" in self.net_classes[net_class]
        ):
            w = float(self.net_classes[net_class]["track_width"])
        else:
            w = self.default_track_width_mm
        return max(w, self.min_track_width_mm)

    @classmethod
    def from_preset(
        cls,
        preset: fab_presets.FabPreset | str,
        pro_rules: fab_presets.ProjectDesignRules | None = None,
        *,
        net_widths_mm: dict[str, float] | None = None,
    ) -> BoardRules:
        p = (
            preset
            if isinstance(preset, fab_presets.FabPreset)
            else fab_presets.get_preset(preset)
        )

        def _pick_floor(pro_val: float | None, floor: float) -> float:
            if pro_val is None:
                return floor
            return max(pro_val, floor)

        def _pick_default(
            pro_val: float | None, default_val: float, floor: float
        ) -> float:
            val = default_val if pro_val is None else pro_val
            return max(val, floor)

        pr = pro_rules or fab_presets.ProjectDesignRules()
        min_tw = _pick_floor(pr.min_track_width_mm, p.min_track_width_mm)
        min_cl = _pick_floor(pr.min_clearance_mm, p.min_clearance_mm)
        min_vd = _pick_floor(pr.min_via_diameter_mm, p.min_via_diameter_mm)
        min_vdr = _pick_floor(pr.min_via_drill_mm, p.min_via_drill_mm)
        min_va = _pick_floor(pr.min_via_annular_width_mm, p.min_via_annular_width_mm)
        min_ce = _pick_floor(
            pr.min_copper_edge_clearance_mm, p.min_copper_edge_clearance_mm
        )
        min_hc = _pick_floor(pr.min_hole_clearance_mm, p.min_hole_clearance_mm)
        min_hh = _pick_floor(pr.min_hole_to_hole_mm, p.min_hole_to_hole_mm)
        copied_classes = {
            cname: {k: float(v) for k, v in vals.items()}
            for cname, vals in (pr.net_classes or {}).items()
        }
        clamped_widths = {
            net_name: max(float(w), min_tw)
            for net_name, w in (net_widths_mm or {}).items()
        }
        return cls(
            preset_id=p.id,
            min_track_width_mm=min_tw,
            min_clearance_mm=min_cl,
            min_via_diameter_mm=min_vd,
            min_via_drill_mm=min_vdr,
            min_via_annular_width_mm=min_va,
            min_copper_edge_clearance_mm=min_ce,
            default_track_width_mm=_pick_default(
                pr.default_track_width_mm, p.default_track_width_mm, min_tw
            ),
            default_clearance_mm=_pick_default(
                pr.default_clearance_mm, p.default_clearance_mm, min_cl
            ),
            default_via_diameter_mm=_pick_default(
                pr.default_via_diameter_mm, p.default_via_diameter_mm, min_vd
            ),
            default_via_drill_mm=_pick_default(
                pr.default_via_drill_mm, p.default_via_drill_mm, min_vdr
            ),
            min_hole_clearance_mm=min_hc,
            min_hole_to_hole_mm=min_hh,
            net_classes=copied_classes,
            net_widths_mm=clamped_widths,
        )


@dataclass(frozen=True)
class KeepoutObstacle:
    """A 2D keepout polygon on a copper layer (or ``"*"`` for all copper layers)."""

    layer: str
    polygon: list[tuple[float, float]]
    kind: str = "rule_area"  # "rule_area", "board_edge", "footprint"
    source: str = ""


@dataclass(frozen=True)
class FanoutResult:
    """Computed off-pad dog-bone stub and via coordinates (``VP-001`` compliant)."""

    pad_xy: tuple[float, float]
    stub_end_xy: tuple[float, float]
    via_xy: tuple[float, float]
    layer: str
    track_width_mm: float
    via_diameter_mm: float
    via_drill_mm: float


def point_in_polygon(
    x: float, y: float, polygon: Sequence[tuple[float, float]]
) -> bool:
    """Ray-casting point-in-polygon test."""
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
    dx, dy = bx - ax, by - ay
    seg_len2 = dx * dx + dy * dy
    if seg_len2 <= 1e-15:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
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


def segment_intersects_polygon(
    p1: tuple[float, float],
    p2: tuple[float, float],
    polygon: Sequence[tuple[float, float]],
) -> bool:
    """Return True if segment *p1*--*p2* touches or enters *polygon*."""
    if len(polygon) < 3:
        return False
    if point_in_polygon(p1[0], p1[1], polygon) or point_in_polygon(
        p2[0], p2[1], polygon
    ):
        return True
    n = len(polygon)
    for i in range(n):
        if _segments_intersect(p1, p2, polygon[i], polygon[(i + 1) % n]):
            return True
    return False


def circle_intersects_polygon(
    cx: float,
    cy: float,
    radius: float,
    polygon: Sequence[tuple[float, float]],
) -> bool:
    """Return True if circle *(cx, cy, radius)* overlaps *polygon*."""
    if len(polygon) < 3:
        return False
    if point_in_polygon(cx, cy, polygon):
        return True
    n = len(polygon)
    for i in range(n):
        ax, ay = polygon[i]
        bx, by = polygon[(i + 1) % n]
        if _point_to_segment_dist(cx, cy, ax, ay, bx, by) < radius - 1e-9:
            return True
    return False


def _obstacle_applies_to_layer(obs: KeepoutObstacle, layer: str) -> bool:
    return obs.layer in ("*", layer, "F.Cu,B.Cu")


def compute_asymmetric_fiducial_positions(
    board_bbox: tuple[float, float, float, float],
    obstacles: Sequence[KeepoutObstacle],
    *,
    edge_clearance_mm: float = MIN_FIDUCIAL_EDGE_CLEARANCE_MM,
    count: int = 3,
    fiducial_radius_mm: float = 1.1,
    layer: str = "F.Cu",
    overrides: Sequence[tuple[float, float]] | None = None,
) -> list[tuple[float, float]]:
    """Compute *count* asymmetric fiducial centers clearing board edges and *obstacles*.

    Places 3 fiducials near 3 corners (L-pattern) with a small asymmetry shift on the
    third corner so rotational orientation is unambiguous.
    """
    if overrides is not None:
        return [(float(x), float(y)) for x, y in overrides]

    min_x, min_y, max_x, max_y = board_bbox
    margin = max(edge_clearance_mm, MIN_FIDUCIAL_EDGE_CLEARANCE_MM)
    lo_x = min_x + margin
    hi_x = max_x - margin
    lo_y = min_y + margin
    hi_y = max_y - margin
    if lo_x > hi_x or lo_y > hi_y:
        raise ValueError(
            f"Board bbox {board_bbox} is too small for {margin:.2f} mm fiducial edge clearance"
        )

    # Asymmetric 3-corner nominal targets (+1.0 mm inset on 3rd corner if room permits)
    asym_x = min(hi_x, lo_x + 1.0)
    nominal_targets = [
        (lo_x, lo_y),
        (hi_x, lo_y),
        (asym_x, hi_y),
        (hi_x, hi_y),
    ][: max(count, 1)]

    relevant = [o for o in obstacles if _obstacle_applies_to_layer(o, layer)]

    def _is_clear(x: float, y: float, placed: Sequence[tuple[float, float]]) -> bool:
        if x < lo_x - 1e-6 or x > hi_x + 1e-6 or y < lo_y - 1e-6 or y > hi_y + 1e-6:
            return False
        for px, py in placed:
            if math.hypot(x - px, y - py) < 4.0:
                return False
        for obs in relevant:
            if circle_intersects_polygon(x, y, fiducial_radius_mm, obs.polygon):
                return False
        return True

    placed: list[tuple[float, float]] = []
    # Spiral search offsets around each nominal corner
    step_ring = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.5, 8.0]
    for tx, ty in nominal_targets:
        found: tuple[float, float] | None = None
        if _is_clear(tx, ty, placed):
            found = (round(tx, 3), round(ty, 3))
        else:
            cx_dir = 1.0 if tx <= (lo_x + hi_x) / 2.0 else -1.0
            cy_dir = 1.0 if ty <= (lo_y + hi_y) / 2.0 else -1.0
            for r in step_ring[1:]:
                candidates = [
                    (tx + cx_dir * r, ty),
                    (tx, ty + cy_dir * r),
                    (tx + cx_dir * r, ty + cy_dir * r),
                    (tx + cx_dir * r, ty - cy_dir * r),
                    (tx - cx_dir * r, ty + cy_dir * r),
                ]
                for cx, cy in candidates:
                    if _is_clear(cx, cy, placed):
                        found = (round(cx, 3), round(cy, 3))
                        break
                if found is not None:
                    break
        if found is None:
            # Fallback to nominal clipped coordinate
            found = (round(tx, 3), round(ty, 3))
        placed.append(found)

    return placed


def compute_fanout_candidate(
    pad_xy: tuple[float, float],
    pad_size: tuple[float, float],
    pad_rot_deg: float,
    layer: str,
    rules: BoardRules,
    obstacles: Sequence[KeepoutObstacle],
    *,
    preferred_angles_deg: Sequence[float] | None = None,
    stub_extra_mm: float = 0.25,
) -> FanoutResult:
    """Compute an obstacle-free off-pad dog-bone stub and via (``VP-001`` compliant)."""
    px, py = pad_xy
    pw, ph = pad_size
    via_d = rules.default_via_diameter_mm
    via_drill = rules.default_via_drill_mm
    via_r = via_d / 2.0
    track_w = rules.default_track_width_mm

    # Effective axis-aligned half-extents of the pad in world frame
    rad_p = math.radians(pad_rot_deg)
    c_p, s_p = abs(math.cos(rad_p)), abs(math.sin(rad_p))
    half_x = 0.5 * (pw * c_p + ph * s_p)
    half_y = 0.5 * (pw * s_p + ph * c_p)

    angles = (
        list(preferred_angles_deg)
        if preferred_angles_deg is not None
        else [
            0.0,
            180.0,
            90.0,
            270.0,
            45.0,
            135.0,
            225.0,
            315.0,
        ]
    )
    # Try progressively longer stubs if closer ones hit keepouts
    extra_steps = [
        stub_extra_mm,
        stub_extra_mm + 0.4,
        stub_extra_mm + 0.9,
        stub_extra_mm + 1.5,
    ]
    relevant = [o for o in obstacles if _obstacle_applies_to_layer(o, layer)]

    for extra in extra_steps:
        for deg in angles:
            rad = math.radians(deg)
            ux, uy = math.cos(rad), math.sin(rad)
            # Distance from pad center to pad boundary along (ux, uy)
            tx = (half_x / abs(ux)) if abs(ux) > 1e-6 else 1e9
            ty = (half_y / abs(uy)) if abs(uy) > 1e-6 else 1e9
            pad_edge_dist = min(tx, ty)
            dist = pad_edge_dist + via_r + rules.min_clearance_mm + extra
            vx = round(px + ux * dist, 4)
            vy = round(py + uy * dist, 4)

            # Check via clearance against all obstacles on any layer (vias are through-hole)
            blocked = False
            for obs in obstacles:
                if circle_intersects_polygon(
                    vx, vy, via_r + rules.min_clearance_mm * 0.5, obs.polygon
                ):
                    blocked = True
                    break
            if blocked:
                continue
            for obs in relevant:
                if segment_intersects_polygon((px, py), (vx, vy), obs.polygon):
                    blocked = True
                    break
            if not blocked:
                return FanoutResult(
                    pad_xy=(px, py),
                    stub_end_xy=(vx, vy),
                    via_xy=(vx, vy),
                    layer=layer,
                    track_width_mm=track_w,
                    via_diameter_mm=via_d,
                    via_drill_mm=via_drill,
                )

    raise RuntimeError(
        f"Could not find obstacle-free VP-001 fanout candidate from pad at ({px:.2f}, {py:.2f})"
    )


def compute_decoupling_position(
    ic_power_pin_xy: tuple[float, float],
    board_bbox: tuple[float, float, float, float] | None,
    obstacles: Sequence[KeepoutObstacle],
    *,
    max_dist_mm: float = MAX_DECOUPLING_DISTANCE_MM,
    preferred_dist_mm: float = 2.0,
    layer: str = "F.Cu",
) -> tuple[float, float]:
    """Compute a placement center within *max_dist_mm* of *ic_power_pin_xy*."""
    px, py = ic_power_pin_xy
    relevant = [o for o in obstacles if _obstacle_applies_to_layer(o, layer)]
    dists = [min(preferred_dist_mm, max_dist_mm - 0.1), 1.6, 2.4, max_dist_mm - 0.15]
    angles = [0.0, 90.0, 180.0, 270.0, 45.0, 135.0, 225.0, 315.0]

    for d in dists:
        if d <= 0 or d > max_dist_mm:
            continue
        for deg in angles:
            rad = math.radians(deg)
            cx = round(px + d * math.cos(rad), 3)
            cy = round(py + d * math.sin(rad), 3)
            if board_bbox is not None:
                bx0, by0, bx1, by1 = board_bbox
                if cx < bx0 + 1.2 or cx > bx1 - 1.2 or cy < by0 + 1.2 or cy > by1 - 1.2:
                    continue
            if any(circle_intersects_polygon(cx, cy, 0.8, o.polygon) for o in relevant):
                continue
            return (cx, cy)

    return (round(px + min(2.0, max_dist_mm - 0.2), 3), round(py, 3))


@dataclass(frozen=True)
class SilkscreenFootprint:
    """Plain-geometry footprint descriptor for pure-Python silkscreen label placement."""

    ref: str
    value: str
    side: str  # "F" or "B"
    x_mm: float
    y_mm: float
    bbox: tuple[float, float, float, float]
    fab_bbox: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class SilkscreenPlacedLabel:
    """A single placed silkscreen label with world coordinates and bounding box."""

    ref: str
    field_name: str  # "Reference" or "Value"
    text: str
    side: str  # "F" or "B"
    x_mm: float
    y_mm: float
    angle_deg: float  # 0.0 or 90.0
    height_mm: float
    thickness_mm: float
    bbox: tuple[float, float, float, float]
    overlapped_body: bool = False
    overflow_fallback: bool = False


@dataclass
class SilkscreenPlacementResult:
    """Structured result from silkscreen label placement."""

    placed: dict[str, SilkscreenPlacedLabel] = field(default_factory=dict)
    hidden: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def estimate_silkscreen_text_size_mm(
    text: str,
    height_mm: float = MIN_SILK_HEIGHT_MM,
    thickness_mm: float = MIN_SILK_THICKNESS_MM,
    angle_deg: float = 0.0,
) -> tuple[float, float]:
    """Conservative KiCad stroke-font bounding box ``(width_mm, height_mm)``."""
    n_chars = max(len(text), 1)
    w = 0.85 * float(height_mm) * n_chars + float(thickness_mm)
    h = float(height_mm) + float(thickness_mm)
    if abs((float(angle_deg) % 180.0) - 90.0) < 1e-6:
        return (h, w)
    return (w, h)


def _normalize_silk_sides(side: str) -> tuple[str, ...]:
    s = side.strip().lower()
    if s in ("b", "back", "b.cu", "b.silks", "b.silkscreen"):
        return ("B",)
    if s in ("f", "front", "f.cu", "f.silks", "f.silkscreen"):
        return ("F",)
    if s in ("both", "fb", "bf", "all"):
        return ("F", "B")
    raise ValueError(
        f"Unsupported silkscreen side: {side!r} (expected 'B', 'F', or 'both')"
    )


def _ref_alpha_prefix(ref: str) -> str:
    m = re.match(r"^([A-Za-z]+)", ref.strip())
    return m.group(1).upper() if m else ""


def _rects_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    margin_mm: float = 0.0,
) -> bool:
    return not (
        a[2] + margin_mm <= b[0] + 1e-9
        or b[2] + margin_mm <= a[0] + 1e-9
        or a[3] + margin_mm <= b[1] + 1e-9
        or b[3] + margin_mm <= a[1] + 1e-9
    )


def _rect_overlap_area(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    margin_mm: float = 0.0,
) -> float:
    ox = min(a[2] + margin_mm, b[2]) - max(a[0] - margin_mm, b[0])
    oy = min(a[3] + margin_mm, b[3]) - max(a[1] - margin_mm, b[1])
    if ox <= 0.0 or oy <= 0.0:
        return 0.0
    return ox * oy


def _side_obstacles_from_arg(
    obstacles: Any,
    target_side: str,
) -> list[tuple[float, float, float, float]]:
    if isinstance(obstacles, dict):
        seq = obstacles.get(target_side) or obstacles.get(f"{target_side}.Cu") or ()
        return [tuple(float(v) for v in r) for r in seq]  # type: ignore[misc]
    return [tuple(float(v) for v in r) for r in obstacles]  # type: ignore[misc]


def _side_silk_graphic_obstacles_from_arg(
    obstacles: Any,
    target_side: str,
) -> list[tuple[str | None, tuple[float, float, float, float]]]:
    if isinstance(obstacles, dict):
        seq = (
            obstacles.get(target_side)
            or obstacles.get(f"{target_side}.SilkS")
            or obstacles.get(f"{target_side}.Cu")
            or ()
        )
    else:
        seq = obstacles or ()
    out: list[tuple[str | None, tuple[float, float, float, float]]] = []
    for owner_ref, bbox in seq:
        out.append((owner_ref, tuple(float(v) for v in bbox)))  # type: ignore[arg-type]
    return out


def compute_silkscreen_label_positions(
    footprints: Sequence[SilkscreenFootprint],
    board_bbox: tuple[float, float, float, float],
    pad_obstacles: Any = (),
    existing_text_obstacles: Any = (),
    *,
    side: str = "B",
    mode: str = "ref",
    value_prefixes: Sequence[str] = (),
    height_mm: float = MIN_SILK_HEIGHT_MM,
    thickness_mm: float = MIN_SILK_THICKNESS_MM,
    pad_margin_mm: float = 0.25,
    edge_margin_mm: float = 0.40,
    text_margin_mm: float = 0.20,
    max_radius_mm: float = 4.0,
    prefer_clear_of_bodies: bool = True,
    on_overflow: str = "hide",
    fab_obstacles: Sequence[tuple[str, tuple[float, float, float, float]]]
    | None = None,
    silk_graphic_obstacles: Any = (),
    silk_margin_mm: float = 0.15,
) -> SilkscreenPlacementResult:
    """Compute non-overlapping silkscreen label positions for target footprints.

    Pure-Python solver (zero ``pcbnew`` dependency) suitable for Tier 1 testing.
    Footprints are processed in deterministic ``(y_mm, x_mm, ref)`` order, searching
    concentric rings (cardinal ``N/S/E/W`` then diagonal ``NE/NW/SE/SW``) at ``0°``
    and ``90°`` orientations up to *max_radius_mm*.
    """
    if height_mm < MIN_SILK_HEIGHT_MM - 1e-9:
        raise ValueError(
            f"Silkscreen label height {height_mm} mm is below DRC-safe floor ({MIN_SILK_HEIGHT_MM} mm)"
        )
    if thickness_mm < MIN_SILK_THICKNESS_MM - 1e-9:
        raise ValueError(
            f"Silkscreen label thickness {thickness_mm} mm is below DRC-safe floor ({MIN_SILK_THICKNESS_MM} mm)"
        )
    if mode not in ("ref", "value", "ref_and_value"):
        raise ValueError(
            f"Unsupported silkscreen mode: {mode!r} (expected 'ref', 'value', or 'ref_and_value')"
        )
    if on_overflow not in ("hide", "keep_best"):
        raise ValueError(
            f"Unsupported on_overflow policy: {on_overflow!r} (expected 'hide' or 'keep_best')"
        )

    target_sides = _normalize_silk_sides(side)
    value_prefix_set = {p.strip().upper() for p in value_prefixes if p and p.strip()}
    bx0, by0, bx1, by1 = (float(v) for v in board_bbox)

    base_rings = [0.25, 0.50, 0.80, 1.15, 1.55, 2.00, 2.50, 3.00, 3.50, 4.00]
    rings = [r for r in base_rings if r <= max_radius_mm + 1e-9]
    if max_radius_mm > 0.0 and (not rings or max_radius_mm - rings[-1] > 0.15):
        rings.append(float(max_radius_mm))
    elif not rings:
        rings = [0.0]

    directions = ("N", "S", "E", "W", "NE", "NW", "SE", "SW")
    orientations = (0.0, 90.0)
    inv_sqrt2 = math.sqrt(0.5)

    result = SilkscreenPlacementResult()

    for target_side in target_sides:
        side_fps = [
            fp for fp in footprints if fp.side.strip().upper().startswith(target_side)
        ]
        side_fps.sort(key=lambda fp: (round(fp.y_mm, 4), round(fp.x_mm, 4), fp.ref))

        side_pads = _side_obstacles_from_arg(pad_obstacles, target_side)
        placed_texts = _side_obstacles_from_arg(existing_text_obstacles, target_side)
        side_silk_graphics = _side_silk_graphic_obstacles_from_arg(
            silk_graphic_obstacles, target_side
        )

        if fab_obstacles is not None:
            side_fabs = list(fab_obstacles)
        else:
            side_fabs = [
                (fp.ref, fp.fab_bbox) for fp in side_fps if fp.fab_bbox is not None
            ]

        for fp in side_fps:
            if mode == "ref_and_value":
                requested: list[tuple[str, str]] = [
                    ("Reference", fp.ref),
                    ("Value", fp.value),
                ]
            elif mode == "value":
                requested = [("Value", fp.value)]
            else:
                if value_prefix_set and _ref_alpha_prefix(fp.ref) in value_prefix_set:
                    requested = [("Value", fp.value)]
                else:
                    requested = [("Reference", fp.ref)]

            fx0, fy0, fx1, fy1 = (float(v) for v in fp.bbox)
            fcx = (fx0 + fx1) / 2.0
            fcy = (fy0 + fy1) / 2.0

            for field_name, raw_text in requested:
                key = f"{fp.ref}:{field_name}" if mode == "ref_and_value" else fp.ref
                text = raw_text.strip()
                if not text:
                    result.hidden.append(key)
                    result.warnings.append(
                        f"{key}: empty {field_name} text on {target_side}.SilkS; hidden"
                    )
                    continue

                best_clean: (
                    tuple[tuple[float, int, int], SilkscreenPlacedLabel] | None
                ) = None
                best_fallback: (
                    tuple[
                        tuple[int, float, float, float, int, int], SilkscreenPlacedLabel
                    ]
                    | None
                ) = None

                for r in rings:
                    diag = r * inv_sqrt2
                    for dir_idx, direction in enumerate(directions):
                        for ang_idx, angle_deg in enumerate(orientations):
                            lw, lh = estimate_silkscreen_text_size_mm(
                                text, height_mm, thickness_mm, angle_deg
                            )
                            lhx, lhy = lw / 2.0, lh / 2.0

                            if direction == "N":
                                cx, cy = fcx, fy0 - r - lhy
                            elif direction == "S":
                                cx, cy = fcx, fy1 + r + lhy
                            elif direction == "E":
                                cx, cy = fx1 + r + lhx, fcy
                            elif direction == "W":
                                cx, cy = fx0 - r - lhx, fcy
                            elif direction == "NE":
                                cx, cy = fx1 + diag + lhx, fy0 - diag - lhy
                            elif direction == "NW":
                                cx, cy = fx0 - diag - lhx, fy0 - diag - lhy
                            elif direction == "SE":
                                cx, cy = fx1 + diag + lhx, fy1 + diag + lhy
                            else:  # SW
                                cx, cy = fx0 - diag - lhx, fy1 + diag + lhy

                            cand_bbox = (cx - lhx, cy - lhy, cx + lhx, cy + lhy)

                            edge_overhang = (
                                max(0.0, (bx0 + edge_margin_mm) - cand_bbox[0])
                                + max(0.0, cand_bbox[2] - (bx1 - edge_margin_mm))
                                + max(0.0, (by0 + edge_margin_mm) - cand_bbox[1])
                                + max(0.0, cand_bbox[3] - (by1 - edge_margin_mm))
                            )
                            out_of_bounds = edge_overhang > 1e-9
                            hits_pad = any(
                                _rects_overlap(cand_bbox, p, pad_margin_mm)
                                for p in side_pads
                            )
                            hits_text = any(
                                _rects_overlap(cand_bbox, t, text_margin_mm)
                                for t in placed_texts
                            )
                            hits_silk = any(
                                _rects_overlap(cand_bbox, sb, silk_margin_mm)
                                for _owner_ref, sb in side_silk_graphics
                            )

                            overlaps_body = any(
                                _rects_overlap(cand_bbox, fb, 0.0)
                                for ref_b, fb in side_fabs
                                if ref_b != fp.ref
                            )

                            if not (
                                out_of_bounds or hits_pad or hits_text or hits_silk
                            ):
                                body_penalty = (
                                    2.0
                                    if (prefer_clear_of_bodies and overlaps_body)
                                    else 0.0
                                )
                                score = (round(r + body_penalty, 6), dir_idx, ang_idx)
                                if best_clean is None or score < best_clean[0]:
                                    lbl = SilkscreenPlacedLabel(
                                        ref=fp.ref,
                                        field_name=field_name,
                                        text=text,
                                        side=target_side,
                                        x_mm=round(cx, 4),
                                        y_mm=round(cy, 4),
                                        angle_deg=angle_deg,
                                        height_mm=height_mm,
                                        thickness_mm=thickness_mm,
                                        bbox=tuple(round(v, 4) for v in cand_bbox),  # type: ignore[arg-type]
                                        overlapped_body=overlaps_body,
                                        overflow_fallback=False,
                                    )
                                    best_clean = (score, lbl)
                            elif on_overflow == "keep_best":
                                pad_pen = sum(
                                    _rect_overlap_area(cand_bbox, p, pad_margin_mm)
                                    for p in side_pads
                                )
                                text_pen = sum(
                                    _rect_overlap_area(cand_bbox, t, text_margin_mm)
                                    for t in placed_texts
                                )
                                silk_pen = sum(
                                    _rect_overlap_area(cand_bbox, sb, silk_margin_mm)
                                    for _owner_ref, sb in side_silk_graphics
                                )
                                fb_score = (
                                    1 if out_of_bounds else 0,
                                    round(edge_overhang, 6),
                                    round(pad_pen + text_pen + silk_pen, 6),
                                    round(r, 6),
                                    dir_idx,
                                    ang_idx,
                                )
                                if best_fallback is None or fb_score < best_fallback[0]:
                                    lbl = SilkscreenPlacedLabel(
                                        ref=fp.ref,
                                        field_name=field_name,
                                        text=text,
                                        side=target_side,
                                        x_mm=round(cx, 4),
                                        y_mm=round(cy, 4),
                                        angle_deg=angle_deg,
                                        height_mm=height_mm,
                                        thickness_mm=thickness_mm,
                                        bbox=tuple(round(v, 4) for v in cand_bbox),  # type: ignore[arg-type]
                                        overlapped_body=overlaps_body,
                                        overflow_fallback=True,
                                    )
                                    best_fallback = (fb_score, lbl)

                if best_clean is not None:
                    chosen = best_clean[1]
                    result.placed[key] = chosen
                    placed_texts.append(chosen.bbox)
                elif on_overflow == "keep_best" and best_fallback is not None:
                    chosen = best_fallback[1]
                    result.placed[key] = chosen
                    placed_texts.append(chosen.bbox)
                    result.warnings.append(
                        f"{key}: no clear {target_side}.SilkS slot within {max_radius_mm:.1f} mm; "
                        f"kept best-effort slot at ({chosen.x_mm:.2f}, {chosen.y_mm:.2f})"
                    )
                else:
                    result.hidden.append(key)
                    result.warnings.append(
                        f"{key}: no clear {target_side}.SilkS slot within {max_radius_mm:.1f} mm; hidden"
                    )

    return result


# ---------------------------------------------------------------------------
# Footprint library resolution
# ---------------------------------------------------------------------------


def _parse_fp_lib_table(table_path: Path) -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    if not table_path.is_file():
        return mapping
    try:
        root = sexp.load_file(table_path)
    except Exception:  # noqa: BLE001
        return mapping
    for lib in sexp.find_all(root, "lib"):
        name = sexp.atom(lib, "name")
        uri = sexp.atom(lib, "uri")
        if name and uri:
            expanded = uri.replace("${KIPRJMOD}", str(table_path.parent))
            for env_var in (
                "KICAD10_FOOTPRINT_DIR",
                "KICAD9_FOOTPRINT_DIR",
                "KICAD_FOOTPRINT_DIR",
            ):
                if f"${{{env_var}}}" in expanded:
                    base = os.environ.get(env_var, str(_MACOS_FP_DIR))
                    expanded = expanded.replace(f"${{{env_var}}}", base)
            mapping[name] = Path(expanded)
    return mapping


def find_footprint_lib_dir(
    lib_name: str, project_dir: Path | str | None = None
) -> Path:
    """Resolve a KiCad ``.pretty`` directory for *lib_name*."""
    if project_dir is not None:
        table = _parse_fp_lib_table(Path(project_dir) / "fp-lib-table")
        if lib_name in table and table[lib_name].is_dir():
            return table[lib_name]

    search_roots: list[Path] = []
    for env_var in (
        "KICAD10_FOOTPRINT_DIR",
        "KICAD9_FOOTPRINT_DIR",
        "KICAD_FOOTPRINT_DIR",
    ):
        val = os.environ.get(env_var)
        if val:
            search_roots.append(Path(val))
    search_roots.append(_MACOS_FP_DIR)
    search_roots.extend(_LINUX_FP_DIRS)

    pretty_name = lib_name if lib_name.endswith(".pretty") else f"{lib_name}.pretty"
    for root in search_roots:
        cand = root / pretty_name
        if cand.is_dir():
            return cand

    raise FileNotFoundError(
        f"Footprint library {lib_name!r} ({pretty_name}) not found in fp-lib-table or KiCad footprint dirs"
    )


def load_footprint(lib_fp: str, project_dir: Path | str | None = None) -> Any:
    """Load a ``Library:Footprint`` via ``pcbnew.FootprintLoad`` and set its ``LIB_ID``."""
    pn = _require_pcbnew()
    if ":" not in lib_fp:
        raise ValueError(
            f"Footprint must use 'Library:Footprint' format, got {lib_fp!r}"
        )
    lib_name, fp_name = lib_fp.split(":", 1)
    lib_dir = find_footprint_lib_dir(lib_name, project_dir=project_dir)
    fp = pn.FootprintLoad(str(lib_dir), fp_name)
    if fp is None:
        raise FileNotFoundError(f"Could not load footprint {fp_name!r} from {lib_dir}")
    fp.SetFPID(pn.LIB_ID(lib_name, fp_name))
    return fp


# ---------------------------------------------------------------------------
# pcbnew helpers (require KICAD_PYTHON)
# ---------------------------------------------------------------------------


def _mm_pt(x_mm: float, y_mm: float) -> Any:
    pn = _require_pcbnew()
    return pn.VECTOR2I(pn.FromMM(float(x_mm)), pn.FromMM(float(y_mm)))


def _resolve_layer_id(board: Any, layer_name: str) -> int:
    """Resolve canonical KiCad layer names (including KiCad 10 aliases like F.SilkS/F.Silkscreen)."""
    pn = _require_pcbnew()
    explicit = {
        "F.Cu": pn.F_Cu,
        "B.Cu": pn.B_Cu,
        "F.SilkS": pn.F_SilkS,
        "B.SilkS": pn.B_SilkS,
        "F.Silkscreen": pn.F_SilkS,
        "B.Silkscreen": pn.B_SilkS,
        "F.Mask": pn.F_Mask,
        "B.Mask": pn.B_Mask,
        "F.Paste": pn.F_Paste,
        "B.Paste": pn.B_Paste,
        "F.CrtYd": pn.F_CrtYd,
        "B.CrtYd": pn.B_CrtYd,
        "F.Courtyard": pn.F_CrtYd,
        "B.Courtyard": pn.B_CrtYd,
        "F.Fab": pn.F_Fab,
        "B.Fab": pn.B_Fab,
        "Edge.Cuts": pn.Edge_Cuts,
    }
    if layer_name in explicit:
        return int(explicit[layer_name])
    lid = int(board.GetLayerID(layer_name))
    if lid < 0:
        raise ValueError(f"Unknown KiCad layer name: {layer_name!r}")
    return lid


def _board_bbox_mm(board: Any) -> tuple[float, float, float, float]:
    pn = _require_pcbnew()
    bbox = board.GetBoardEdgesBoundingBox()
    return (
        pn.ToMM(bbox.GetLeft()),
        pn.ToMM(bbox.GetTop()),
        pn.ToMM(bbox.GetRight()),
        pn.ToMM(bbox.GetBottom()),
    )


def _poly_from_chain(chain: Any) -> list[tuple[float, float]]:
    pn = _require_pcbnew()
    pts: list[tuple[float, float]] = []
    for idx in range(chain.PointCount()):
        pt = chain.CPoint(idx)
        pts.append((pn.ToMM(pt.x), pn.ToMM(pt.y)))
    return pts


def _extract_zone_obstacles(zone: Any, source: str) -> list[KeepoutObstacle]:
    pn = _require_pcbnew()
    if not zone.GetIsRuleArea():
        return []
    outline = zone.Outline()
    if outline.OutlineCount() == 0:
        return []
    lset = zone.GetLayerSet()
    layers: list[str] = []
    for lid, lname in ((pn.F_Cu, "F.Cu"), (pn.B_Cu, "B.Cu")):
        if lset.Contains(lid):
            layers.append(lname)
    if not layers:
        layers = ["*"]

    results: list[KeepoutObstacle] = []
    for i in range(outline.OutlineCount()):
        pts = _poly_from_chain(outline.COutline(i))
        if len(pts) >= 3:
            for lname in layers:
                results.append(
                    KeepoutObstacle(
                        layer=lname,
                        polygon=pts,
                        kind="rule_area",
                        source=source,
                    )
                )
    return results


def get_keepout_obstacles(
    board: Any, edge_margin_mm: float = 0.30
) -> list[KeepoutObstacle]:
    """Extract footprint and board ``RULE_AREA`` keepouts + board-edge copper margins."""
    obstacles: list[KeepoutObstacle] = []

    # Board-level rule areas
    for idx, zone in enumerate(board.Zones()):
        obstacles.extend(_extract_zone_obstacles(zone, source=f"board_zone_{idx}"))

    # Footprint-level rule areas
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if hasattr(fp, "Zones"):
            for idx, zone in enumerate(fp.Zones()):
                obstacles.extend(
                    _extract_zone_obstacles(zone, source=f"{ref}_zone_{idx}")
                )

    # Board-edge copper clearance margin strips (4 strips framing Edge.Cuts)
    min_x, min_y, max_x, max_y = _board_bbox_mm(board)
    if max_x > min_x and max_y > min_y and edge_margin_mm > 0:
        m = edge_margin_mm
        pad_out = (
            5.0  # extend outward beyond Edge.Cuts so outside-board points are blocked
        )
        edge_strips = [
            (
                "edge_top",
                [
                    (min_x - pad_out, min_y - pad_out),
                    (max_x + pad_out, min_y - pad_out),
                    (max_x + pad_out, min_y + m),
                    (min_x - pad_out, min_y + m),
                ],
            ),
            (
                "edge_bottom",
                [
                    (min_x - pad_out, max_y - m),
                    (max_x + pad_out, max_y - m),
                    (max_x + pad_out, max_y + pad_out),
                    (min_x - pad_out, max_y + pad_out),
                ],
            ),
            (
                "edge_left",
                [
                    (min_x - pad_out, min_y - pad_out),
                    (min_x + m, min_y - pad_out),
                    (min_x + m, max_y + pad_out),
                    (min_x - pad_out, max_y + pad_out),
                ],
            ),
            (
                "edge_right",
                [
                    (max_x - m, min_y - pad_out),
                    (max_x + pad_out, min_y - pad_out),
                    (max_x + pad_out, max_y + pad_out),
                    (max_x - m, max_y + pad_out),
                ],
            ),
        ]
        for name, poly in edge_strips:
            obstacles.append(
                KeepoutObstacle(layer="*", polygon=poly, kind="board_edge", source=name)
            )

    return obstacles


def fanout_pad(
    board: Any,
    pad: Any,
    rules: BoardRules,
    obstacles: Sequence[KeepoutObstacle] | None = None,
    *,
    add_to_board: bool = True,
) -> FanoutResult:
    """Compute (and optionally emit) an obstacle-free off-pad dog-bone stub and via."""
    pn = _require_pcbnew()
    obs = (
        list(obstacles)
        if obstacles is not None
        else get_keepout_obstacles(
            board, edge_margin_mm=rules.min_copper_edge_clearance_mm
        )
    )
    pos = pad.GetPosition()
    sz = pad.GetSize()
    layer = "B.Cu" if pad.IsOnLayer(pn.B_Cu) and not pad.IsOnLayer(pn.F_Cu) else "F.Cu"
    res = compute_fanout_candidate(
        pad_xy=(pn.ToMM(pos.x), pn.ToMM(pos.y)),
        pad_size=(pn.ToMM(sz.x), pn.ToMM(sz.y)),
        pad_rot_deg=float(pad.GetOrientationDegrees()),
        layer=layer,
        rules=rules,
        obstacles=obs,
    )
    if add_to_board:
        net = pad.GetNet()
        track = pn.PCB_TRACK(board)
        track.SetStart(_mm_pt(*res.pad_xy))
        track.SetEnd(_mm_pt(*res.stub_end_xy))
        track.SetWidth(pn.FromMM(res.track_width_mm))
        track.SetLayer(_resolve_layer_id(board, res.layer))
        if net is not None:
            track.SetNet(net)
        board.Add(track)

        via = pn.PCB_VIA(board)
        via.SetPosition(_mm_pt(*res.via_xy))
        via.SetWidth(pn.FromMM(res.via_diameter_mm))
        via.SetDrill(pn.FromMM(res.via_drill_mm))
        via.SetLayerPair(pn.F_Cu, pn.B_Cu)
        if net is not None:
            via.SetNet(net)
        board.Add(via)
    return res


def _detect_smd_sides(board: Any) -> list[str]:
    pn = _require_pcbnew()
    sides: set[str] = set()
    for fp in board.GetFootprints():
        if fp.IsBoardOnly():
            continue
        fpid = fp.GetFPIDAsString().lower()
        if "fiducial" in fpid:
            continue
        for pad in fp.Pads():
            if pad.GetAttribute() == pn.PAD_ATTRIB_SMD:
                if pad.IsOnLayer(pn.F_Cu):
                    sides.add("F.Cu")
                if pad.IsOnLayer(pn.B_Cu):
                    sides.add("B.Cu")
    return sorted(sides, key=lambda s: 0 if s == "F.Cu" else 1)


def _footprint_obstacles(board: Any) -> list[KeepoutObstacle]:
    pn = _require_pcbnew()
    obs: list[KeepoutObstacle] = []
    for fp in board.GetFootprints():
        bb = fp.GetBoundingBox(False, False)
        x0, y0 = pn.ToMM(bb.GetLeft()) - 0.5, pn.ToMM(bb.GetTop()) - 0.5
        x1, y1 = pn.ToMM(bb.GetRight()) + 0.5, pn.ToMM(bb.GetBottom()) + 0.5
        layer = fp.GetLayerName()
        obs.append(
            KeepoutObstacle(
                layer=layer,
                polygon=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                kind="footprint",
                source=fp.GetReference(),
            )
        )
    return obs


def place_fiducials(
    board: Any,
    side: str = "auto",
    count: int = 3,
    *,
    overrides: Any = None,
    edge_clearance_mm: float = MIN_FIDUCIAL_EDGE_CLEARANCE_MM,
    footprint: str = DEFAULT_FIDUCIAL_FP,
    project_dir: Path | str | None = None,
) -> list[Any]:
    """Place *count* asymmetric ``FP_BOARD_ONLY`` fiducials on SMD-populated side(s)."""
    pn = _require_pcbnew()
    if side == "auto":
        target_sides = _detect_smd_sides(board) or ["F.Cu"]
    elif side.lower() in ("f", "front", "f.cu"):
        target_sides = ["F.Cu"]
    elif side.lower() in ("b", "back", "b.cu"):
        target_sides = ["B.Cu"]
    elif side.lower() in ("both", "fb", "all"):
        target_sides = ["F.Cu", "B.Cu"]
    else:
        raise ValueError(f"Unsupported fiducial side: {side!r}")

    bbox = _board_bbox_mm(board)
    obstacles = get_keepout_obstacles(
        board, edge_margin_mm=0.30
    ) + _footprint_obstacles(board)

    placed_fps: list[Any] = []
    fid_idx = 1
    existing_refs = {fp.GetReference() for fp in board.GetFootprints()}

    for layer in target_sides:
        side_overrides = None
        if isinstance(overrides, dict):
            side_overrides = overrides.get(layer) or overrides.get(layer[0])
        elif overrides is not None:
            side_overrides = overrides

        coords = compute_asymmetric_fiducial_positions(
            bbox,
            obstacles,
            edge_clearance_mm=edge_clearance_mm,
            count=count,
            layer=layer,
            overrides=side_overrides,
        )
        for x, y in coords:
            while f"FID{fid_idx}" in existing_refs:
                fid_idx += 1
            ref = f"FID{fid_idx}"
            existing_refs.add(ref)
            fid_idx += 1

            fp = load_footprint(footprint, project_dir=project_dir)
            fp.SetReference(ref)
            fp.SetValue("Fiducial")
            fp.SetPosition(_mm_pt(x, y))
            board.Add(fp)
            if layer == "B.Cu":
                fp.SetLayerAndFlip(pn.B_Cu)
            fp.SetOrientationDegrees(0.0)
            fp.SetBoardOnly(True)
            fp.SetExcludedFromBOM(True)
            fp.SetExcludedFromPosFiles(True)
            # Hide silkscreen Reference/Value on fiducials to avoid clutter
            for fld in fp.GetFields():
                if fld.GetName() in ("Reference", "Value"):
                    fld.SetVisible(False)
            placed_fps.append(fp)

    return placed_fps


def place_board_label(
    board: Any,
    title: str,
    rev: str,
    date: str,
    *,
    layer: str = "B.SilkS",
    x_mm: float | None = None,
    y_mm: float | None = None,
    height_mm: float = 1.0,
    thickness_mm: float = 0.15,
) -> Any:
    """Emit a DRC-safe silkscreen board revision label (``>=0.8 mm`` height, ``>=0.15 mm`` thickness)."""
    pn = _require_pcbnew()
    if height_mm < MIN_SILK_HEIGHT_MM - 1e-9:
        raise ValueError(
            f"Silkscreen label height {height_mm} mm is below DRC-safe floor ({MIN_SILK_HEIGHT_MM} mm)"
        )
    if thickness_mm < MIN_SILK_THICKNESS_MM - 1e-9:
        raise ValueError(
            f"Silkscreen label thickness {thickness_mm} mm is below DRC-safe floor ({MIN_SILK_THICKNESS_MM} mm)"
        )

    if x_mm is None or y_mm is None:
        min_x, _min_y, max_x, max_y = _board_bbox_mm(board)
        x_mm = (min_x + max_x) / 2.0 if x_mm is None else x_mm
        y_mm = max_y - 2.5 if y_mm is None else y_mm

    label_text = " ".join(
        part for part in (title.strip(), rev.strip(), date.strip()) if part
    )
    txt = pn.PCB_TEXT(board)
    txt.SetText(label_text)
    txt.SetLayer(_resolve_layer_id(board, layer))
    txt.SetPosition(_mm_pt(x_mm, y_mm))
    txt.SetTextSize(pn.VECTOR2I(pn.FromMM(height_mm), pn.FromMM(height_mm)))
    txt.SetTextThickness(pn.FromMM(thickness_mm))
    if layer == "B.SilkS":
        txt.SetMirrored(True)
    board.Add(txt)
    return txt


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


def set_board_origin(board: Any, x_mm: float, y_mm: float) -> None:
    """Align KiCad grid and auxiliary/drill origins to board-local ``(x_mm, y_mm)``."""
    ds = board.GetDesignSettings()
    origin = _mm_pt(x_mm, y_mm)
    if hasattr(ds, "SetGridOrigin"):
        ds.SetGridOrigin(origin)
    if hasattr(ds, "SetAuxOrigin"):
        ds.SetAuxOrigin(origin)


def add_qr_keepout(
    board: Any,
    x_mm: float,
    y_mm: float,
    *,
    side: str = "B",
    size_mm: float = QR_SIZE_MM,
    margin_mm: float = QR_KEEPOUT_MARGIN_MM,
    centered: bool = False,
    no_copperpour: bool = False,
) -> Any:
    """Reserve a ``5 x 5 mm`` (``±0.5 mm`` margin) QR ``RULE_AREA`` blocking tracks and vias."""
    pn = _require_pcbnew()
    x0, y0, x1, y1 = qr_keepout_rect(
        x_mm, y_mm, size_mm=size_mm, margin_mm=margin_mm, centered=centered
    )
    target_sides = _normalize_silk_sides(side)
    layers = [f"{s}.Cu" for s in target_sides]
    zone = pn.ZONE(board)
    zone.SetIsRuleArea(True)
    lset = pn.LSET()
    for lname in layers:
        lset.AddLayer(_resolve_layer_id(board, lname))
    zone.SetLayerSet(lset)
    zone.SetDoNotAllowTracks(True)
    zone.SetDoNotAllowVias(True)
    zone.SetDoNotAllowPads(False)
    if hasattr(zone, "SetDoNotAllowZoneFills"):
        zone.SetDoNotAllowZoneFills(no_copperpour)
    elif hasattr(zone, "SetDoNotAllowCopperPour"):
        zone.SetDoNotAllowCopperPour(no_copperpour)
    outline = zone.Outline()
    outline.NewOutline()
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        outline.Append(pn.FromMM(px), pn.FromMM(py))
    board.Add(zone)
    return zone


def _pad_solder_mask_expansion_mm(
    pn: Any, board: Any, pad: Any, mask_layer: int
) -> float:
    """Return effective solder-mask expansion in mm for *pad* on *mask_layer*.

    In KiCad 10, ``pad.GetLocalSolderMaskMargin()`` returns ``None`` when a pad
    inherits board defaults. Prefer ``pad.GetSolderMaskExpansion(mask_layer)``
    with fallback to ``board.GetDesignSettings().m_SolderMaskExpansion``.
    """
    val = None
    if hasattr(pad, "GetSolderMaskExpansion"):
        try:
            val = pad.GetSolderMaskExpansion(mask_layer)
        except TypeError:
            val = None
    if val is None and hasattr(pad, "GetLocalSolderMaskMargin"):
        val = pad.GetLocalSolderMaskMargin()
    if val is None and hasattr(board, "GetDesignSettings"):
        ds = board.GetDesignSettings()
        if hasattr(ds, "m_SolderMaskExpansion"):
            val = ds.m_SolderMaskExpansion
    return max(0.0, float(pn.ToMM(val))) if val is not None else 0.0


def _extract_fp_fab_bbox_mm(
    fp: Any, fab_layer_id: int
) -> tuple[float, float, float, float] | None:
    pn = _require_pcbnew()
    xs0: list[float] = []
    ys0: list[float] = []
    xs1: list[float] = []
    ys1: list[float] = []
    for item in fp.GraphicalItems():
        if item.GetLayer() != fab_layer_id:
            continue
        if hasattr(pn, "PCB_TEXT_T") and item.Type() == pn.PCB_TEXT_T:
            continue
        if hasattr(pn, "PCB_FIELD_T") and item.Type() == pn.PCB_FIELD_T:
            continue
        bb = item.GetBoundingBox()
        xs0.append(pn.ToMM(bb.GetLeft()))
        ys0.append(pn.ToMM(bb.GetTop()))
        xs1.append(pn.ToMM(bb.GetRight()))
        ys1.append(pn.ToMM(bb.GetBottom()))
    if not xs0:
        return None
    return (min(xs0), min(ys0), max(xs1), max(ys1))


def place_silkscreen_labels(
    board: Any,
    *,
    side: str = "B",
    mode: str = "ref",
    value_prefixes: Sequence[str] = (),
    height_mm: float = MIN_SILK_HEIGHT_MM,
    thickness_mm: float = MIN_SILK_THICKNESS_MM,
    pad_margin_mm: float = 0.25,
    edge_margin_mm: float = 0.40,
    text_margin_mm: float = 0.20,
    silk_margin_mm: float = 0.15,
    max_radius_mm: float = 4.0,
    prefer_clear_of_bodies: bool = True,
    on_overflow: str = "hide",
) -> SilkscreenPlacementResult:
    """Position non-overlapping silkscreen Reference/Value labels on *board* in place.

    Targets non-``IsBoardOnly()`` footprints mounted on *side* (``"B"``, ``"F"``, or
    ``"both"``), mutating each footprint's own ``Reference`` and ``Value`` fields so
    KiCad field ownership, layer, mirroring, and DRC-safe text sizing are preserved.
    """
    pn = _require_pcbnew()
    target_sides = _normalize_silk_sides(side)
    board_bbox = _board_bbox_mm(board)

    pad_obs_by_side: dict[str, list[tuple[float, float, float, float]]] = {}
    text_obs_by_side: dict[str, list[tuple[float, float, float, float]]] = {}
    silk_graphic_obs_by_side: dict[
        str, list[tuple[str | None, tuple[float, float, float, float]]]
    ] = {}
    fp_infos: list[SilkscreenFootprint] = []
    target_fps_by_ref: dict[str, Any] = {}

    for target_side in target_sides:
        cu_layer = pn.F_Cu if target_side == "F" else pn.B_Cu
        mask_layer = pn.F_Mask if target_side == "F" else pn.B_Mask
        silk_layer = pn.F_SilkS if target_side == "F" else pn.B_SilkS
        fab_layer = pn.F_Fab if target_side == "F" else pn.B_Fab

        side_pads: list[tuple[float, float, float, float]] = []
        side_texts: list[tuple[float, float, float, float]] = []
        side_silk_graphics: list[
            tuple[str | None, tuple[float, float, float, float]]
        ] = []

        # 1. Board-level PCB_TEXT and non-text silkscreen drawings on target silkscreen layer
        for item in board.GetDrawings():
            if item.GetLayer() != silk_layer:
                continue
            if hasattr(item, "IsVisible") and not item.IsVisible():
                continue
            itype = item.Type()
            bb = item.GetBoundingBox()
            bbox_tuple = (
                pn.ToMM(bb.GetLeft()),
                pn.ToMM(bb.GetTop()),
                pn.ToMM(bb.GetRight()),
                pn.ToMM(bb.GetBottom()),
            )
            if itype == pn.PCB_TEXT_T:
                side_texts.append(bbox_tuple)
            elif (not hasattr(pn, "PCB_FIELD_T") or itype != pn.PCB_FIELD_T) and (
                not hasattr(pn, "PCB_TEXTBOX_T") or itype != pn.PCB_TEXTBOX_T
            ):
                side_silk_graphics.append((None, bbox_tuple))

        # 2. Pads, drills, solder-mask openings, and non-target visible silkscreen text
        for fp in board.GetFootprints():
            fpid_low = fp.GetFPIDAsString().lower()
            ref = fp.GetReference()
            is_fid = "fiducial" in fpid_low or ref.upper().startswith("FID")
            fp_side = "B" if fp.GetLayerName() == "B.Cu" else "F"
            is_target = (not fp.IsBoardOnly()) and (fp_side == target_side)

            for pad in fp.Pads():
                attr = pad.GetAttribute()
                is_thru = pad.HasDrilledHole() or attr in (
                    pn.PAD_ATTRIB_PTH,
                    pn.PAD_ATTRIB_NPTH,
                )
                on_side = pad.IsOnLayer(cu_layer) or pad.IsOnLayer(mask_layer)
                if not (is_thru or on_side):
                    continue

                pbb = pad.GetBoundingBox()
                px0 = pn.ToMM(pbb.GetLeft())
                py0 = pn.ToMM(pbb.GetTop())
                px1 = pn.ToMM(pbb.GetRight())
                py1 = pn.ToMM(pbb.GetBottom())

                if pad.HasDrilledHole():
                    ppos = pad.GetPosition()
                    pcx, pcy = pn.ToMM(ppos.x), pn.ToMM(ppos.y)
                    drx = pn.ToMM(pad.GetDrillSizeX()) / 2.0
                    dry = pn.ToMM(pad.GetDrillSizeY()) / 2.0
                    px0 = min(px0, pcx - drx)
                    py0 = min(py0, pcy - dry)
                    px1 = max(px1, pcx + drx)
                    py1 = max(py1, pcy + dry)

                mask_exp = 0.0
                if pad.IsOnLayer(mask_layer):
                    mask_exp = max(
                        mask_exp,
                        _pad_solder_mask_expansion_mm(pn, board, pad, mask_layer),
                    )
                    if is_fid:
                        mask_exp = max(mask_exp, 0.5)

                side_pads.append(
                    (px0 - mask_exp, py0 - mask_exp, px1 + mask_exp, py1 + mask_exp)
                )

            # Per-item non-text silkscreen primitives (PCB_SHAPE) across all footprints
            for gitem in fp.GraphicalItems():
                if gitem.GetLayer() != silk_layer:
                    continue
                gtype = gitem.Type()
                if hasattr(pn, "PCB_TEXT_T") and gtype == pn.PCB_TEXT_T:
                    continue
                if hasattr(pn, "PCB_FIELD_T") and gtype == pn.PCB_FIELD_T:
                    continue
                if hasattr(pn, "PCB_TEXTBOX_T") and gtype == pn.PCB_TEXTBOX_T:
                    continue
                gbb = gitem.GetBoundingBox()
                side_silk_graphics.append(
                    (
                        ref,
                        (
                            pn.ToMM(gbb.GetLeft()),
                            pn.ToMM(gbb.GetTop()),
                            pn.ToMM(gbb.GetRight()),
                            pn.ToMM(gbb.GetBottom()),
                        ),
                    )
                )

            if not is_target:
                for fld in fp.GetFields():
                    if (
                        fld.IsVisible()
                        and fld.GetLayer() == silk_layer
                        and fld.GetText().strip()
                    ):
                        fbb = fld.GetBoundingBox()
                        side_texts.append(
                            (
                                pn.ToMM(fbb.GetLeft()),
                                pn.ToMM(fbb.GetTop()),
                                pn.ToMM(fbb.GetRight()),
                                pn.ToMM(fbb.GetBottom()),
                            )
                        )
            else:
                pos = fp.GetPosition()
                fp_bb = fp.GetBoundingBox(False, False)
                bbox_mm = (
                    pn.ToMM(fp_bb.GetLeft()),
                    pn.ToMM(fp_bb.GetTop()),
                    pn.ToMM(fp_bb.GetRight()),
                    pn.ToMM(fp_bb.GetBottom()),
                )
                fab_bb = _extract_fp_fab_bbox_mm(fp, fab_layer)
                fp_infos.append(
                    SilkscreenFootprint(
                        ref=ref,
                        value=fp.GetValue(),
                        side=fp_side,
                        x_mm=pn.ToMM(pos.x),
                        y_mm=pn.ToMM(pos.y),
                        bbox=bbox_mm,
                        fab_bbox=fab_bb,
                    )
                )
                target_fps_by_ref[ref] = fp

        pad_obs_by_side[target_side] = side_pads
        text_obs_by_side[target_side] = side_texts
        silk_graphic_obs_by_side[target_side] = side_silk_graphics

    result = compute_silkscreen_label_positions(
        fp_infos,
        board_bbox,
        pad_obstacles=pad_obs_by_side,
        existing_text_obstacles=text_obs_by_side,
        silk_graphic_obstacles=silk_graphic_obs_by_side,
        side=side,
        mode=mode,
        value_prefixes=value_prefixes,
        height_mm=height_mm,
        thickness_mm=thickness_mm,
        pad_margin_mm=pad_margin_mm,
        edge_margin_mm=edge_margin_mm,
        text_margin_mm=text_margin_mm,
        silk_margin_mm=silk_margin_mm,
        max_radius_mm=max_radius_mm,
        prefer_clear_of_bodies=prefer_clear_of_bodies,
        on_overflow=on_overflow,
    )

    placed_by_ref_field: dict[tuple[str, str], SilkscreenPlacedLabel] = {
        (lbl.ref, lbl.field_name): lbl for lbl in result.placed.values()
    }

    for ref, fp in target_fps_by_ref.items():
        for field_name, fld in (("Reference", fp.Reference()), ("Value", fp.Value())):
            if fld is None:
                continue
            lbl = placed_by_ref_field.get((ref, field_name))
            if lbl is None:
                fld.SetVisible(False)
                continue
            silk_layer = pn.B_SilkS if lbl.side == "B" else pn.F_SilkS
            fld.SetLayer(silk_layer)
            fld.SetMirrored(lbl.side == "B")
            fld.SetTextSize(
                pn.VECTOR2I(pn.FromMM(lbl.height_mm), pn.FromMM(lbl.height_mm))
            )
            fld.SetTextThickness(pn.FromMM(lbl.thickness_mm))
            fld.SetPosition(_mm_pt(lbl.x_mm, lbl.y_mm))
            fld.SetTextAngle(pn.EDA_ANGLE(lbl.angle_deg, pn.DEGREES_T))
            fld.SetVisible(True)

    return result


# ---------------------------------------------------------------------------
# Targeted 0-diff pcbnew mutation helpers
# ---------------------------------------------------------------------------


def open_board(board_path: Path | str) -> Any:
    """Open an existing ``.kicad_pcb`` via ``pcbnew.LoadBoard``."""
    pn = _require_pcbnew()
    return pn.LoadBoard(str(Path(board_path).resolve()))


def save_board(board: Any, board_path: Path | str | None = None) -> Path:
    """Save *board* via ``pcbnew.SaveBoard``."""
    pn = _require_pcbnew()
    target = (
        Path(board_path).resolve()
        if board_path is not None
        else Path(board.GetFileName())
    )
    pn.SaveBoard(str(target), board)
    return target


def move_footprint(
    board: Any,
    ref: str,
    x_mm: float,
    y_mm: float,
    rot_deg: float | None = None,
) -> Any:
    """Move a single footprint by reference designator in place (0-diff on all other items)."""
    fp = board.FindFootprintByReference(ref)
    if fp is None:
        raise KeyError(f"Footprint {ref!r} not found on board")
    fp.SetPosition(_mm_pt(x_mm, y_mm))
    if rot_deg is not None:
        fp.SetOrientationDegrees(float(rot_deg))
    return fp


def relocate_via(
    board: Any,
    old_xy_mm: tuple[float, float],
    new_xy_mm: tuple[float, float],
    *,
    tolerance_mm: float = 0.05,
) -> Any:
    """Relocate the via nearest *old_xy_mm* (within *tolerance_mm*) to *new_xy_mm*."""
    pn = _require_pcbnew()
    best = None
    best_d = float("inf")
    ox, oy = old_xy_mm
    for item in board.GetTracks():
        if item.Type() != pn.PCB_VIA_T:
            continue
        pos = item.GetPosition()
        d = math.hypot(pn.ToMM(pos.x) - ox, pn.ToMM(pos.y) - oy)
        if d < best_d:
            best_d = d
            best = item
    if best is None or best_d > tolerance_mm:
        raise KeyError(
            f"No via found within {tolerance_mm} mm of ({ox:.3f}, {oy:.3f}) (nearest={best_d:.3f} mm)"
        )
    best.SetPosition(_mm_pt(*new_xy_mm))
    return best


def _set_hidden_field(fp: Any, name: str, value: str) -> None:
    fp.SetField(name, value)
    for fld in fp.GetFields():
        if fld.GetName() == name:
            fld.SetVisible(False)
            break


def sync_schematic_fields(
    board: Any,
    netlist: hw_netlist.Netlist,
    *,
    fields: Sequence[str] = _BOM_PROPERTIES,
) -> dict[str, list[str]]:
    """Sync Value, DNP, and BOM properties from *netlist* onto matching board footprints."""
    updated: dict[str, list[str]] = {}
    for fp in board.GetFootprints():
        if fp.IsBoardOnly():
            continue
        ref = fp.GetReference()
        comp = netlist.components.get(ref)
        if comp is None:
            continue
        changed: list[str] = []
        if comp.value and fp.GetValue() != comp.value:
            fp.SetValue(comp.value)
            changed.append("Value")
        if fp.IsDNP() != comp.dnp:
            fp.SetDNP(comp.dnp)
            changed.append("DNP")
        desc = comp.properties.get("Description") or comp.description
        if (desc or "Description" in comp.properties) and fp.GetFieldText(
            "Description"
        ) != desc:
            _set_hidden_field(fp, "Description", desc)
            changed.append("Description")
        comp_datasheet = getattr(comp, "datasheet", "") or ""
        ds = comp.properties.get("Datasheet") or comp_datasheet
        if (ds or "Datasheet" in comp.properties) and fp.GetFieldText(
            "Datasheet"
        ) != ds:
            _set_hidden_field(fp, "Datasheet", ds)
            changed.append("Datasheet")
        for key in fields:
            if key in ("Description", "Datasheet"):
                continue
            val = comp.properties.get(key)
            if val is not None and fp.GetFieldText(key) != val:
                _set_hidden_field(fp, key, val)
                changed.append(key)
        if changed:
            updated[ref] = changed
    return updated


def refill_zones(board: Any) -> None:
    """Refill all copper zones on *board* via ``pcbnew.ZONE_FILLER``."""
    pn = _require_pcbnew()
    if hasattr(board, "BuildConnectivity"):
        board.BuildConnectivity()
    filler = pn.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    if hasattr(board, "BuildConnectivity"):
        board.BuildConnectivity()


# ---------------------------------------------------------------------------
# High-level PcbBuilder class
# ---------------------------------------------------------------------------


class PcbBuilder:
    """Programmatic KiCad 10 PCB builder enforcing Schematic Parity and Fab Presets."""

    def __init__(
        self,
        board_path: Path | str,
        *,
        sch_path: Path | str | None = None,
        pro_path: Path | str | None = None,
        fab_preset: str = "jlcpcb-2layer-std",
        netlist: hw_netlist.Netlist | None = None,
        create_new: bool = True,
        seed_pro: bool = True,
    ) -> None:
        pn = _require_pcbnew()
        self.board_path = Path(board_path).resolve()
        self.project_dir = self.board_path.parent
        self.sch_path = Path(sch_path).resolve() if sch_path is not None else None
        self.pro_path = (
            Path(pro_path).resolve()
            if pro_path is not None
            else self.board_path.with_suffix(".kicad_pro")
        )
        self.preset = fab_presets.get_preset(fab_preset)

        if seed_pro:
            fab_presets.seed_kicad_pro_rules(self.pro_path, self.preset)

        pro_rules = (
            fab_presets.read_kicad_pro_rules(self.pro_path)
            if self.pro_path.is_file()
            else None
        )
        if pro_rules is not None:
            violations = fab_presets.validate_rules_against_preset(
                pro_rules, self.preset
            )
            if violations and not seed_pro:
                raise ValueError(
                    f".kicad_pro rules violate Fab Preset {self.preset.id}: "
                    + "; ".join(violations)
                )
        self.rules = BoardRules.from_preset(self.preset, pro_rules)

        if create_new:
            self.board = pn.NewBoard(str(self.board_path))
        else:
            self.board = pn.LoadBoard(str(self.board_path))

        self._apply_design_settings()

        if netlist is not None:
            self.netlist = netlist
        elif self.sch_path is not None:
            self.netlist = hw_netlist.export_netlist(self.sch_path)
        else:
            self.netlist = hw_netlist.Netlist()

        self._register_nets()

    def _apply_design_settings(self) -> None:
        pn = _require_pcbnew()
        ds = self.board.GetDesignSettings()
        for attr, val in (
            ("m_TrackMinWidth", self.rules.min_track_width_mm),
            ("m_ViasMinSize", self.rules.min_via_diameter_mm),
            ("m_ViasMinDrill", self.rules.min_via_drill_mm),
            ("m_ViasMinAnnulus", self.rules.min_via_annular_width_mm),
            ("m_CopperEdgeClearance", self.rules.min_copper_edge_clearance_mm),
            ("m_HoleClearance", self.rules.min_hole_clearance_mm),
            ("m_HoleToHoleMin", self.rules.min_hole_to_hole_mm),
        ):
            if hasattr(ds, attr):
                setattr(ds, attr, pn.FromMM(val))
        if hasattr(ds, "m_TentViasFront"):
            ds.m_TentViasFront = True
        if hasattr(ds, "m_TentViasBack"):
            ds.m_TentViasBack = True

    def _register_nets(self) -> None:
        pn = _require_pcbnew()
        for net_name in self.netlist.nets:
            if not net_name:
                continue
            if self.board.FindNet(net_name) is None:
                self.board.Add(pn.NETINFO_ITEM(self.board, net_name))

    def ensure_net(self, net_name: str) -> Any:
        pn = _require_pcbnew()
        net = self.board.FindNet(net_name)
        if net is None:
            net = pn.NETINFO_ITEM(self.board, net_name)
            self.board.Add(net)
        return net

    def set_board_origin(self, x_mm: float, y_mm: float) -> None:
        """Align KiCad grid and auxiliary/drill origins to board-local ``(x_mm, y_mm)``."""
        set_board_origin(self.board, x_mm, y_mm)

    def set_board_outline(
        self,
        x_mm: float,
        y_mm: float,
        width_mm: float,
        height_mm: float,
        *,
        set_origin: bool = True,
    ) -> None:
        """Draw a rectangular ``Edge.Cuts`` outline and optionally align board origins."""
        pts = [
            (x_mm, y_mm),
            (x_mm + width_mm, y_mm),
            (x_mm + width_mm, y_mm + height_mm),
            (x_mm, y_mm + height_mm),
        ]
        self.set_board_polygon(pts, set_origin=set_origin)

    def set_board_polygon(
        self,
        points_mm: Sequence[tuple[float, float]],
        *,
        set_origin: bool = True,
    ) -> None:
        """Draw a closed polygonal ``Edge.Cuts`` outline and optionally align board origins."""
        pn = _require_pcbnew()
        n = len(points_mm)
        if n < 3:
            raise ValueError("Board outline requires at least 3 vertices")
        for i in range(n):
            seg = pn.PCB_SHAPE(self.board)
            seg.SetShape(pn.SHAPE_T_SEGMENT)
            seg.SetLayer(pn.Edge_Cuts)
            seg.SetStart(_mm_pt(*points_mm[i]))
            seg.SetEnd(_mm_pt(*points_mm[(i + 1) % n]))
            seg.SetWidth(pn.FromMM(0.1))
            self.board.Add(seg)
        if set_origin:
            min_x = min(pt[0] for pt in points_mm)
            min_y = min(pt[1] for pt in points_mm)
            set_board_origin(self.board, min_x, min_y)

    def place_from_schematic(
        self,
        ref: str,
        x_mm: float,
        y_mm: float,
        rot_deg: float = 0.0,
        side: str = "F",
        *,
        footprint_override: str | None = None,
    ) -> Any:
        """Place a schematic component with full ``LIB_ID``, BOM fields, DNP, and pad nets."""
        pn = _require_pcbnew()
        comp = self.netlist.components.get(ref)
        if comp is None:
            raise KeyError(f"Component {ref!r} not found in schematic netlist")

        lib_fp = footprint_override or comp.footprint
        if not lib_fp or ":" not in lib_fp:
            raise ValueError(
                f"Component {ref!r} has invalid/missing Library:Footprint: {lib_fp!r}"
            )

        fp = load_footprint(lib_fp, project_dir=self.project_dir)
        fp.SetReference(ref)
        fp.SetValue(comp.value)
        fp.SetPosition(_mm_pt(x_mm, y_mm))
        self.board.Add(fp)
        if side.upper().startswith("B"):
            fp.SetLayerAndFlip(pn.B_Cu)
        fp.SetOrientationDegrees(float(rot_deg))

        fp.SetDNP(comp.dnp)
        fp.SetExcludedFromBOM(comp.exclude_from_bom)

        # Copy BOM and custom schematic properties
        comp_datasheet = getattr(comp, "datasheet", "") or ""
        for key in _BOM_PROPERTIES:
            if key in comp.properties:
                _set_hidden_field(fp, key, comp.properties[key])
        for key, val in comp.properties.items():
            if key not in _BOM_PROPERTIES and key not in (
                "Reference",
                "Value",
                "Footprint",
                "Sheetfile",
                "Sheetname",
            ):
                if key == "Description":
                    val = val or comp.description
                elif key == "Datasheet":
                    val = val or comp_datasheet
                _set_hidden_field(fp, key, val)
        if "Description" not in comp.properties and comp.description:
            _set_hidden_field(fp, "Description", comp.description)
        if "Datasheet" not in comp.properties and comp_datasheet:
            _set_hidden_field(fp, "Datasheet", comp_datasheet)

        # Assign pad nets from schematic netlist
        for pad in fp.Pads():
            pnum = pad.GetNumber()
            net_name = comp.pins.get(pnum)
            if net_name:
                pad.SetNet(self.ensure_net(net_name))

        # Keep silkscreen Reference visible and DRC-safe; hide Value on silkscreen
        for fld in fp.GetFields():
            if fld.GetName() == "Value":
                fld.SetVisible(False)
            elif fld.GetName() == "Reference":
                fld.SetTextSize(pn.VECTOR2I(pn.FromMM(0.8), pn.FromMM(0.8)))
                fld.SetTextThickness(pn.FromMM(0.15))

        return fp

    def place_board_only(
        self,
        ref: str,
        lib_fp: str,
        x_mm: float,
        y_mm: float,
        rot_deg: float = 0.0,
        side: str = "F",
        *,
        value: str = "",
    ) -> Any:
        """Place an intentional Orphan Footprint marked board-only & excluded from BOM/POS."""
        pn = _require_pcbnew()
        fp = load_footprint(lib_fp, project_dir=self.project_dir)
        fp.SetReference(ref)
        fp.SetValue(value or ref)
        fp.SetPosition(_mm_pt(x_mm, y_mm))
        self.board.Add(fp)
        if side.upper().startswith("B"):
            fp.SetLayerAndFlip(pn.B_Cu)
        fp.SetOrientationDegrees(float(rot_deg))
        fp.SetBoardOnly(True)
        fp.SetExcludedFromBOM(True)
        fp.SetExcludedFromPosFiles(True)
        for fld in fp.GetFields():
            if fld.GetName() in ("Reference", "Value"):
                fld.SetVisible(False)
        return fp

    def place_decoupling(
        self,
        cap_ref: str,
        ic_ref: str,
        power_pin: str,
        *,
        offset_mm: tuple[float, float] | None = None,
        rot_deg: float = 0.0,
        side: str | None = None,
        max_dist_mm: float = MAX_DECOUPLING_DISTANCE_MM,
    ) -> Any:
        """Place bypass capacitor *cap_ref* within ``<max_dist_mm`` of *ic_ref*.*power_pin*."""
        pn = _require_pcbnew()
        ic = self.board.FindFootprintByReference(ic_ref)
        if ic is None:
            raise KeyError(
                f"IC {ic_ref!r} must be placed before decoupling cap {cap_ref!r}"
            )
        pad = ic.FindPadByNumber(str(power_pin))
        if pad is None:
            raise KeyError(f"Pin {power_pin!r} not found on {ic_ref!r}")
        ppos = pad.GetPosition()
        px, py = pn.ToMM(ppos.x), pn.ToMM(ppos.y)
        target_side = side or ("B" if ic.GetLayerName() == "B.Cu" else "F")
        layer = "B.Cu" if target_side.upper().startswith("B") else "F.Cu"

        if offset_mm is not None:
            cx, cy = px + offset_mm[0], py + offset_mm[1]
            dist = math.hypot(cx - px, cy - py)
            if dist > max_dist_mm + 1e-6:
                raise ValueError(
                    f"Decoupling cap {cap_ref} offset {offset_mm} is {dist:.2f} mm from "
                    f"{ic_ref}.{power_pin}, exceeding {max_dist_mm:.2f} mm limit"
                )
        else:
            bbox = _board_bbox_mm(self.board)
            obs = get_keepout_obstacles(self.board) + _footprint_obstacles(self.board)
            cx, cy = compute_decoupling_position(
                (px, py), bbox, obs, max_dist_mm=max_dist_mm, layer=layer
            )

        return self.place_from_schematic(
            cap_ref, cx, cy, rot_deg=rot_deg, side=target_side
        )

    def add_track(
        self,
        p1_mm: tuple[float, float],
        p2_mm: tuple[float, float],
        net_name: str,
        *,
        layer: str = "F.Cu",
        width_mm: float | None = None,
    ) -> Any:
        """Add a copper track segment respecting Fab Preset width floor."""
        pn = _require_pcbnew()
        w = self.rules.default_track_width_mm if width_mm is None else width_mm
        if w + 1e-9 < self.rules.min_track_width_mm:
            raise ValueError(
                f"Track width {w:.3f} mm is below {self.rules.preset_id} floor "
                f"({self.rules.min_track_width_mm:.3f} mm)"
            )
        track = pn.PCB_TRACK(self.board)
        track.SetStart(_mm_pt(*p1_mm))
        track.SetEnd(_mm_pt(*p2_mm))
        track.SetWidth(pn.FromMM(w))
        track.SetLayer(_resolve_layer_id(self.board, layer))
        if net_name:
            track.SetNet(self.ensure_net(net_name))
        self.board.Add(track)
        return track

    def add_via(
        self,
        xy_mm: tuple[float, float],
        net_name: str,
        *,
        size_mm: float | None = None,
        drill_mm: float | None = None,
        layers: tuple[str, str] = ("F.Cu", "B.Cu"),
    ) -> Any:
        """Add a through-hole via respecting Fab Preset diameter, drill, and annular floors."""
        pn = _require_pcbnew()
        sz = self.rules.default_via_diameter_mm if size_mm is None else size_mm
        dr = self.rules.default_via_drill_mm if drill_mm is None else drill_mm
        annular = (sz - dr) / 2.0
        if sz + 1e-9 < self.rules.min_via_diameter_mm:
            raise ValueError(
                f"Via size {sz:.3f} mm < floor {self.rules.min_via_diameter_mm:.3f} mm"
            )
        if dr + 1e-9 < self.rules.min_via_drill_mm:
            raise ValueError(
                f"Via drill {dr:.3f} mm < floor {self.rules.min_via_drill_mm:.3f} mm"
            )
        if annular + 1e-9 < self.rules.min_via_annular_width_mm:
            raise ValueError(
                f"Via annular ring {annular:.3f} mm < floor {self.rules.min_via_annular_width_mm:.3f} mm"
            )
        via = pn.PCB_VIA(self.board)
        via.SetPosition(_mm_pt(*xy_mm))
        via.SetWidth(pn.FromMM(sz))
        via.SetDrill(pn.FromMM(dr))
        via.SetLayerPair(
            _resolve_layer_id(self.board, layers[0]),
            _resolve_layer_id(self.board, layers[1]),
        )
        if net_name:
            via.SetNet(self.ensure_net(net_name))
        self.board.Add(via)
        return via

    def add_copper_zone(
        self,
        net_name: str,
        layer: str,
        polygon_mm: Sequence[tuple[float, float]] | None = None,
        *,
        clearance_mm: float | None = None,
        min_thickness_mm: float = 0.20,
        thermal_gap_mm: float = 0.20,
        thermal_bridge_mm: float = 0.25,
    ) -> Any:
        """Add a copper pour zone (defaults to board outline inset by copper-edge clearance)."""
        pn = _require_pcbnew()
        if polygon_mm is None:
            min_x, min_y, max_x, max_y = _board_bbox_mm(self.board)
            m = self.rules.min_copper_edge_clearance_mm + 0.05
            polygon_mm = [
                (min_x + m, min_y + m),
                (max_x - m, min_y + m),
                (max_x - m, max_y - m),
                (min_x + m, max_y - m),
            ]
        zone = pn.ZONE(self.board)
        zone.SetLayer(_resolve_layer_id(self.board, layer))
        zone.SetNet(self.ensure_net(net_name))
        zone.SetLocalClearance(
            pn.FromMM(
                self.rules.default_clearance_mm
                if clearance_mm is None
                else clearance_mm
            )
        )
        zone.SetMinThickness(pn.FromMM(min_thickness_mm))
        if hasattr(zone, "SetThermalReliefGap"):
            zone.SetThermalReliefGap(pn.FromMM(thermal_gap_mm))
        if hasattr(zone, "SetThermalReliefSpokeWidth"):
            zone.SetThermalReliefSpokeWidth(pn.FromMM(thermal_bridge_mm))
        if hasattr(zone, "SetIslandRemovalMode") and hasattr(
            pn, "ISLAND_REMOVAL_MODE_ALWAYS"
        ):
            zone.SetIslandRemovalMode(pn.ISLAND_REMOVAL_MODE_ALWAYS)
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in polygon_mm:
            outline.Append(pn.FromMM(x), pn.FromMM(y))
        self.board.Add(zone)
        return zone

    def add_keepout_zone(
        self,
        polygon_mm: Sequence[tuple[float, float]],
        layers: Sequence[str] = ("F.Cu", "B.Cu"),
        *,
        no_tracks: bool = True,
        no_vias: bool = True,
        no_pads: bool = True,
        no_copperpour: bool = True,
    ) -> Any:
        """Add a board-level ``RULE_AREA`` keepout zone."""
        pn = _require_pcbnew()
        zone = pn.ZONE(self.board)
        zone.SetIsRuleArea(True)
        lset = pn.LSET()
        for lname in layers:
            lset.AddLayer(_resolve_layer_id(self.board, lname))
        zone.SetLayerSet(lset)
        zone.SetDoNotAllowTracks(no_tracks)
        zone.SetDoNotAllowVias(no_vias)
        zone.SetDoNotAllowPads(no_pads)
        if hasattr(zone, "SetDoNotAllowZoneFills"):
            zone.SetDoNotAllowZoneFills(no_copperpour)
        elif hasattr(zone, "SetDoNotAllowCopperPour"):
            zone.SetDoNotAllowCopperPour(no_copperpour)
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in polygon_mm:
            outline.Append(pn.FromMM(x), pn.FromMM(y))
        self.board.Add(zone)
        return zone

    def add_qr_keepout(
        self,
        x_mm: float,
        y_mm: float,
        *,
        side: str = "B",
        size_mm: float = QR_SIZE_MM,
        margin_mm: float = QR_KEEPOUT_MARGIN_MM,
        centered: bool = False,
        no_copperpour: bool = False,
    ) -> Any:
        """Reserve a ``5 x 5 mm`` (``±0.5 mm`` margin) QR ``RULE_AREA`` on ``self.board``."""
        return add_qr_keepout(
            self.board,
            x_mm,
            y_mm,
            side=side,
            size_mm=size_mm,
            margin_mm=margin_mm,
            centered=centered,
            no_copperpour=no_copperpour,
        )

    def place_fiducials(
        self,
        side: str = "auto",
        count: int = 3,
        *,
        overrides: Any = None,
        edge_clearance_mm: float = MIN_FIDUCIAL_EDGE_CLEARANCE_MM,
    ) -> list[Any]:
        return place_fiducials(
            self.board,
            side=side,
            count=count,
            overrides=overrides,
            edge_clearance_mm=edge_clearance_mm,
            project_dir=self.project_dir,
        )

    def place_board_label(
        self,
        title: str,
        rev: str,
        date: str,
        *,
        layer: str = "B.SilkS",
        x_mm: float | None = None,
        y_mm: float | None = None,
        height_mm: float = 1.0,
        thickness_mm: float = 0.15,
    ) -> Any:
        return place_board_label(
            self.board,
            title,
            rev,
            date,
            layer=layer,
            x_mm=x_mm,
            y_mm=y_mm,
            height_mm=height_mm,
            thickness_mm=thickness_mm,
        )

    def place_silkscreen_labels(
        self,
        *,
        side: str = "B",
        mode: str = "ref",
        value_prefixes: Sequence[str] = (),
        height_mm: float = MIN_SILK_HEIGHT_MM,
        thickness_mm: float = MIN_SILK_THICKNESS_MM,
        pad_margin_mm: float = 0.25,
        edge_margin_mm: float = 0.40,
        text_margin_mm: float = 0.20,
        silk_margin_mm: float = 0.15,
        max_radius_mm: float = 4.0,
        prefer_clear_of_bodies: bool = True,
        on_overflow: str = "hide",
    ) -> SilkscreenPlacementResult:
        """Position non-overlapping silkscreen Reference/Value labels on ``self.board``."""
        return place_silkscreen_labels(
            self.board,
            side=side,
            mode=mode,
            value_prefixes=value_prefixes,
            height_mm=height_mm,
            thickness_mm=thickness_mm,
            pad_margin_mm=pad_margin_mm,
            edge_margin_mm=edge_margin_mm,
            text_margin_mm=text_margin_mm,
            silk_margin_mm=silk_margin_mm,
            max_radius_mm=max_radius_mm,
            prefer_clear_of_bodies=prefer_clear_of_bodies,
            on_overflow=on_overflow,
        )

    def refill_zones(self) -> None:
        refill_zones(self.board)

    def clear_unlocked_routing(self, *, clear_zones: bool = True) -> dict[str, int]:
        """Remove unlocked tracks, vias, and (optionally) copper pour zones."""
        import pcb_router

        return pcb_router.clear_unlocked_routing(self.board, clear_zones=clear_zones)

    def route_nets(
        self,
        config: Any = None,
        *,
        clear_unlocked: bool = False,
        pour_layers: Sequence[str] = ("B.Cu",),
        add_stitching_vias: bool | None = None,
        stitch_pitch_mm: float = 5.0,
        stitch_voids: bool = False,
        add_pour_zones: bool = True,
        refill: bool = True,
    ) -> Any:
        """Route unrouted nets via ``pcb_router.route_board`` using ``self.rules``."""
        import pcb_router

        return pcb_router.route_board(
            self.board,
            self.rules,
            config=config,
            clear_unlocked=clear_unlocked,
            pour_layers=pour_layers,
            add_stitching_vias=add_stitching_vias,
            stitch_pitch_mm=stitch_pitch_mm,
            stitch_voids=stitch_voids,
            add_pour_zones=add_pour_zones,
            refill=refill,
        )

    def save(self, path: Path | str | None = None) -> Path:
        return save_board(self.board, path or self.board_path)
