"""Pure-Python Mechanical Anchor catalog, Fab-body geometry, and DRC overlap helpers.

Python 3.9+ stdlib-only (zero ``pcbnew`` dependency). Consumed by
``pcb_dfm_lint.py``, ``pcb_check.py``, and ``release_pack.py`` to evaluate
tightly packed panel-mounted Mechanical Anchors (``panel_cutout_mm > 0``).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import sexp, toolchain

DEFAULT_COURTYARD_AIR_GAP_MIN_MM = 0.20
DEFAULT_FAB_EDGE_MARGIN_MIN_MM = 0.0
_EPS = 1e-6

_DRC_FOOTPRINT_REF_RE = re.compile(r"\bFootprint\s+([^\s,;()]+)", re.IGNORECASE)


@dataclass(frozen=True)
class FootprintFabInfo:
    """Extracted footprint identity and world-space Fab body bounding box."""

    ref: str
    lib_id: str
    uuid: str
    layer: str
    x_mm: float
    y_mm: float
    rot_deg: float
    fab_bbox: tuple[float, float, float, float] | None
    is_verified_anchor: bool
    anchor_id: str | None = None


# ---------------------------------------------------------------------------
# Catalog loading
# ---------------------------------------------------------------------------


def default_catalog_path(start: Path | str | None = None) -> Path | None:
    """Locate the default ``eurorack_parts.json`` catalog, or None if absent."""
    repo_root: Path | None = None
    if start is not None:
        try:
            repo_root = toolchain.find_repo_root(start)
        except FileNotFoundError:
            repo_root = None
    skill_dir = toolchain.find_skill_dir("eurorack-module", repo_root=repo_root)
    if skill_dir is None:
        return None
    candidate = skill_dir / "references" / "eurorack_parts.json"
    return candidate if candidate.is_file() else None


def iter_catalog_entries(raw: Any, *, key_field: str) -> list[dict[str, Any]]:
    """Normalize a catalog JSON payload into a list of entry dicts.

    Supports all three catalog JSON shapes:
    1. Top-level list of entry objects: ``[{...}, ...]``
    2. Wrapped list under ``"parts"`` or ``"entries"``: ``{"parts": [{...}, ...]}``
    3. Mapping keyed by *key_field*: ``{"<key>": {...}, ...}`` (injects *key_field*
       from the dict key when absent or empty).
    """
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for list_key in ("parts", "entries"):
            if list_key in raw:
                seq = raw[list_key]
                if not isinstance(seq, list):
                    raise ValueError(f"Catalog JSON {list_key!r} field must be a list")
                return [dict(item) for item in seq if isinstance(item, dict)]
        items: list[dict[str, Any]] = []
        for key, val in raw.items():
            if isinstance(val, dict):
                entry = dict(val)
                if not str(entry.get(key_field, "")).strip():
                    entry[key_field] = key
                items.append(entry)
        return items
    raise ValueError("Catalog JSON must contain a 'parts' list or mapping")


def _parse_catalog_entries(raw: Any) -> dict[str, dict[str, Any]]:
    """Normalize a catalog JSON payload into ``{footprint_lib_id: entry}``."""
    entries: dict[str, dict[str, Any]] = {}
    for item in iter_catalog_entries(raw, key_field="footprint"):
        fp = str(item.get("footprint", "")).strip()
        if fp:
            entries[fp] = item
    return entries


def load_anchor_catalog(
    *,
    extra_catalog: Path | str | None = None,
    default_catalog: Path | str | None = None,
    include_default: bool = True,
) -> dict[str, dict[str, Any]]:
    """Load default Eurorack catalog (empty if absent) and merge optional extra catalog."""
    catalog: dict[str, dict[str, Any]] = {}

    if include_default:
        def_path = (
            Path(default_catalog).resolve()
            if default_catalog is not None
            else default_catalog_path()
        )
        if def_path is not None and def_path.is_file():
            raw = json.loads(def_path.read_text(encoding="utf-8"))
            catalog.update(_parse_catalog_entries(raw))

    if extra_catalog is not None:
        extra_path = Path(extra_catalog).resolve()
        if not extra_path.is_file():
            raise FileNotFoundError(f"Extra anchor catalog not found: {extra_path}")
        raw_extra = json.loads(extra_path.read_text(encoding="utf-8"))
        catalog.update(_parse_catalog_entries(raw_extra))

    return catalog


def get_verified_anchor_entry(
    lib_id: str,
    catalog: Mapping[str, Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Return catalog entry iff *lib_id* is a verified panel-mounted Mechanical Anchor."""
    entry = catalog.get(lib_id.strip())
    if entry is None:
        return None
    try:
        cutout = float(entry.get("panel_cutout_mm", 0.0) or 0.0)
    except (TypeError, ValueError):
        return None
    return entry if cutout > 0.0 else None


def is_verified_panel_anchor(
    lib_id: str,
    catalog: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Return True iff *lib_id* matches a catalog entry with ``panel_cutout_mm > 0``."""
    return get_verified_anchor_entry(lib_id, catalog) is not None


# ---------------------------------------------------------------------------
# Physical Fab body geometry & clearance math
# ---------------------------------------------------------------------------


def local_to_world(
    fx: float, fy: float, frot_deg: float, lx: float, ly: float
) -> tuple[float, float]:
    """Transform footprint-local ``(lx, ly)`` to KiCad board world coordinates."""
    rad = math.radians(-frot_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (fx + lx * c - ly * s, fy + lx * s + ly * c)


def _arc_bbox_points(
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
) -> list[tuple[float, float]]:
    """Return points sufficient to bound a 3-point circular arc (start, mid, end)."""
    pts = [p1, p2, p3]
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = p3
    denom = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(denom) <= 1e-12:
        return pts

    sq1 = x1 * x1 + y1 * y1
    sq2 = x2 * x2 + y2 * y2
    sq3 = x3 * x3 + y3 * y3
    cx = (sq1 * (y2 - y3) + sq2 * (y3 - y1) + sq3 * (y1 - y2)) / denom
    cy = (sq1 * (x3 - x2) + sq2 * (x1 - x3) + sq3 * (x2 - x1)) / denom
    r = math.hypot(x1 - cx, y1 - cy)
    if r <= 1e-12:
        return pts

    a1 = math.atan2(y1 - cy, x1 - cx)
    a2 = math.atan2(y2 - cy, x2 - cx)
    a3 = math.atan2(y3 - cy, x3 - cx)

    def _norm(angle: float) -> float:
        return angle % (2.0 * math.pi)

    span_ccw = _norm(a3 - a1)
    mid_ccw = _norm(a2 - a1)
    go_ccw = mid_ccw <= span_ccw + 1e-9

    for cardinal in (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi):
        if go_ccw:
            on_arc = _norm(cardinal - a1) <= span_ccw + 1e-9
        else:
            on_arc = _norm(a1 - cardinal) <= _norm(a1 - a3) + 1e-9
        if on_arc:
            pts.append((cx + r * math.cos(cardinal), cy + r * math.sin(cardinal)))

    return pts


def extract_fp_fab_bbox(
    fp: list[Any],
    fx: float,
    fy: float,
    frot: float,
) -> tuple[float, float, float, float] | None:
    """Extract world-space ``(min_x, min_y, max_x, max_y)`` from ``F.Fab`` / ``B.Fab`` primitives.

    Covers ``fp_line``, ``fp_rect``, ``fp_circle``, ``fp_arc``, and ``fp_poly``,
    explicitly ignoring ``fp_text`` and ``property`` nodes.
    """
    xs: list[float] = []
    ys: list[float] = []

    def _is_fab_layer(node: list[Any]) -> bool:
        return (sexp.atom(node, "layer") or "") in ("F.Fab", "B.Fab")

    for tag in ("fp_line", "fp_rect"):
        for g in sexp.find_all(fp, tag):
            if not _is_fab_layer(g):
                continue
            st = sexp.find_first(g, "start")
            en = sexp.find_first(g, "end")
            if st and en and len(st) >= 3 and len(en) >= 3:
                x1 = sexp.as_float(st[1], 0.0) or 0.0
                y1 = sexp.as_float(st[2], 0.0) or 0.0
                x2 = sexp.as_float(en[1], 0.0) or 0.0
                y2 = sexp.as_float(en[2], 0.0) or 0.0
                corners = (
                    [(x1, y1), (x2, y2)]
                    if tag == "fp_line"
                    else [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
                )
                for cx, cy in corners:
                    wx, wy = local_to_world(fx, fy, frot, cx, cy)
                    xs.append(wx)
                    ys.append(wy)

    for g in sexp.find_all(fp, "fp_circle"):
        if not _is_fab_layer(g):
            continue
        ce = sexp.find_first(g, "center")
        en = sexp.find_first(g, "end")
        if ce and en and len(ce) >= 3 and len(en) >= 3:
            cx = sexp.as_float(ce[1], 0.0) or 0.0
            cy = sexp.as_float(ce[2], 0.0) or 0.0
            ex = sexp.as_float(en[1], 0.0) or 0.0
            ey = sexp.as_float(en[2], 0.0) or 0.0
            r = math.hypot(ex - cx, ey - cy)
            wx, wy = local_to_world(fx, fy, frot, cx, cy)
            xs.extend([wx - r, wx + r])
            ys.extend([wy - r, wy + r])

    for g in sexp.find_all(fp, "fp_arc"):
        if not _is_fab_layer(g):
            continue
        st = sexp.find_first(g, "start")
        mi = sexp.find_first(g, "mid")
        en = sexp.find_first(g, "end")
        if st and mi and en and len(st) >= 3 and len(mi) >= 3 and len(en) >= 3:
            p1 = local_to_world(
                fx,
                fy,
                frot,
                sexp.as_float(st[1], 0.0) or 0.0,
                sexp.as_float(st[2], 0.0) or 0.0,
            )
            p2 = local_to_world(
                fx,
                fy,
                frot,
                sexp.as_float(mi[1], 0.0) or 0.0,
                sexp.as_float(mi[2], 0.0) or 0.0,
            )
            p3 = local_to_world(
                fx,
                fy,
                frot,
                sexp.as_float(en[1], 0.0) or 0.0,
                sexp.as_float(en[2], 0.0) or 0.0,
            )
            for ax, ay in _arc_bbox_points(p1, p2, p3):
                xs.append(ax)
                ys.append(ay)

    for g in sexp.find_all(fp, "fp_poly"):
        if not _is_fab_layer(g):
            continue
        pts_node = sexp.find_first(g, "pts")
        if pts_node:
            for xy in sexp.find_all(pts_node, "xy"):
                if len(xy) >= 3:
                    wx, wy = local_to_world(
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


def fab_edge_margin_mm(
    fab_bbox: tuple[float, float, float, float],
    board_outline: tuple[float, float, float, float],
) -> float:
    """Signed minimum clearance from *fab_bbox* to rectangular *board_outline*.

    ``>= 0.0 mm`` means flush or inside ``Edge.Cuts``; ``< 0.0 mm`` means overhanging.
    """
    fx0, fy0, fx1, fy1 = fab_bbox
    bx0, by0, bx1, by1 = board_outline
    return min(fx0 - bx0, bx1 - fx1, fy0 - by0, by1 - fy1)


def fab_air_gap_mm(
    bbox_a: tuple[float, float, float, float],
    bbox_b: tuple[float, float, float, float],
) -> float:
    """Separating-axis air gap between two world-space Fab bounding boxes.

    Returns ``max(dx_gap, dy_gap)``: positive when separated on at least one axis,
    ``0.0`` when touching flush, or negative overlap depth when intersecting.
    """
    ax0, ay0, ax1, ay1 = bbox_a
    bx0, by0, bx1, by1 = bbox_b
    dx_gap = max(bx0 - ax1, ax0 - bx1)
    dy_gap = max(by0 - ay1, ay0 - by1)
    return max(dx_gap, dy_gap)


# ---------------------------------------------------------------------------
# PCB footprint indexing & KiCad DRC courtyards_overlap classification
# ---------------------------------------------------------------------------


def index_pcb_footprints(
    root: list[Any],
    catalog: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, FootprintFabInfo], dict[str, FootprintFabInfo]]:
    """Build ``(by_uuid, by_ref)`` lookup tables of :class:`FootprintFabInfo`."""
    by_uuid: dict[str, FootprintFabInfo] = {}
    by_ref: dict[str, FootprintFabInfo] = {}

    for fp in sexp.find_all(root, "footprint"):
        lib_id = str(fp[1]) if len(fp) >= 2 and not isinstance(fp[1], list) else ""
        ref = (sexp.get_prop(fp, "Reference") or "").strip()
        uid = (sexp.atom(fp, "uuid") or sexp.atom(fp, "tstamp") or "").strip()
        layer = sexp.atom(fp, "layer") or "F.Cu"
        at = sexp.find_first(fp, "at")
        fx = sexp.as_float(at[1], 0.0) if at and len(at) >= 3 else 0.0
        fy = sexp.as_float(at[2], 0.0) if at and len(at) >= 3 else 0.0
        frot = sexp.as_float(at[3], 0.0) if at and len(at) >= 4 else 0.0
        fx, fy, frot = fx or 0.0, fy or 0.0, frot or 0.0

        fab_bbox = extract_fp_fab_bbox(fp, fx, fy, frot)
        entry = get_verified_anchor_entry(lib_id, catalog)
        info = FootprintFabInfo(
            ref=ref,
            lib_id=lib_id,
            uuid=uid,
            layer=layer,
            x_mm=fx,
            y_mm=fy,
            rot_deg=frot,
            fab_bbox=fab_bbox,
            is_verified_anchor=entry is not None,
            anchor_id=str(entry["id"]) if entry and entry.get("id") else None,
        )
        if uid:
            by_uuid[uid] = info
        if ref:
            by_ref[ref] = info

    return by_uuid, by_ref


def match_drc_item_to_footprint(
    item: Mapping[str, Any],
    by_uuid: Mapping[str, FootprintFabInfo],
    by_ref: Mapping[str, FootprintFabInfo],
) -> FootprintFabInfo | None:
    """Match a KiCad DRC violation item to a PCB footprint by UUID, then ``Footprint <ref>``."""
    uid = str(item.get("uuid") or "").strip()
    if uid and uid in by_uuid:
        return by_uuid[uid]
    desc = str(item.get("description") or "")
    m = _DRC_FOOTPRINT_REF_RE.search(desc)
    if m:
        ref = m.group(1).strip()
        if ref in by_ref:
            return by_ref[ref]
    return None


def evaluate_courtyard_overlap_violation(
    violation: Mapping[str, Any],
    by_uuid: Mapping[str, FootprintFabInfo],
    by_ref: Mapping[str, FootprintFabInfo],
    *,
    min_air_gap_mm: float = DEFAULT_COURTYARD_AIR_GAP_MIN_MM,
) -> dict[str, Any] | None:
    """Return an audited ``info`` advisory dict iff a ``courtyards_overlap`` is safe to downgrade.

    Downgrades iff:
      1. Both items resolve to verified panel-mounted Mechanical Anchors (``panel_cutout_mm > 0``), and
      2. Both have valid ``F.Fab`` / ``B.Fab`` bounding boxes with ``fab_air_gap_mm >= min_air_gap_mm``.

    Returns ``None`` (fail-closed) in all other cases.
    """
    if violation.get("type") != "courtyards_overlap":
        return None
    items = violation.get("items")
    if not isinstance(items, list) or len(items) != 2:
        return None

    fp_a = match_drc_item_to_footprint(items[0], by_uuid, by_ref)
    fp_b = match_drc_item_to_footprint(items[1], by_uuid, by_ref)
    if fp_a is None or fp_b is None:
        return None
    if not (fp_a.is_verified_anchor and fp_b.is_verified_anchor):
        return None
    if fp_a.fab_bbox is None or fp_b.fab_bbox is None:
        return None

    gap = fab_air_gap_mm(fp_a.fab_bbox, fp_b.fab_bbox)
    if gap + _EPS < min_air_gap_mm:
        return None

    return {
        "type": "courtyards_overlap",
        "severity": "info",
        "refs": [fp_a.ref, fp_b.ref],
        "footprints": [fp_a.lib_id, fp_b.lib_id],
        "anchor_ids": [fp_a.anchor_id, fp_b.anchor_id],
        "fab_air_gap_mm": round(gap, 4),
        "min_air_gap_mm": min_air_gap_mm,
        "description": (
            f"Verified Mechanical Anchor courtyard overlap ({fp_a.ref}/{fp_b.ref}): "
            f"physical Fab air gap {gap:.3f} mm (>= {min_air_gap_mm:.2f} mm)"
        ),
    }


def classify_drc_violations(
    violations: Sequence[Mapping[str, Any]],
    pcb_source: Path | str | list[Any],
    *,
    extra_catalog: Path | str | None = None,
    min_air_gap_mm: float = DEFAULT_COURTYARD_AIR_GAP_MIN_MM,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Split KiCad DRC violations into ``(errors, warnings, advisories)``.

    Verified Mechanical Anchor ``courtyards_overlap`` violations with
    ``fab_air_gap_mm >= min_air_gap_mm`` are moved into ``advisories`` (``severity="info"``);
    all other violations retain their native severity.
    """
    catalog = load_anchor_catalog(extra_catalog=extra_catalog)
    has_courtyard_overlap = any(
        v.get("type") == "courtyards_overlap" for v in violations
    )

    by_uuid: dict[str, FootprintFabInfo] = {}
    by_ref: dict[str, FootprintFabInfo] = {}
    if has_courtyard_overlap:
        root = (
            pcb_source if isinstance(pcb_source, list) else sexp.load_file(pcb_source)
        )
        by_uuid, by_ref = index_pcb_footprints(root, catalog)

    drc_errors: list[dict[str, Any]] = []
    drc_warnings: list[dict[str, Any]] = []
    drc_advisories: list[dict[str, Any]] = []

    for v in violations:
        if v.get("type") == "courtyards_overlap":
            advisory = evaluate_courtyard_overlap_violation(
                v, by_uuid, by_ref, min_air_gap_mm=min_air_gap_mm
            )
            if advisory is not None:
                drc_advisories.append(advisory)
                continue

        sev = str(v.get("severity", "")).lower()
        if sev == "error":
            drc_errors.append(dict(v))
        elif sev == "warning":
            drc_warnings.append(dict(v))

    return drc_errors, drc_warnings, drc_advisories
