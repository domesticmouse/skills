"""3U Eurorack front-panel 1:1 SVG ergonomic preview and ``.kicad_pcb`` generator.

Python 3.9+ stdlib-only.
- Panel-first mode: ``gen_panel.py --panel-spec panel.json --svg-out preview.svg [--out panel.kicad_pcb]``
  (``--svg-out`` runs with ZERO KiCad dependency!)
- PCB-first mode: ``gen_panel.py <control.kicad_pcb> --hp <N> --material fr4|aluminum
  [--offset-x X --offset-y Y] [--out panel.kicad_pcb] [--svg-out preview.svg]``
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _hw_path  # noqa: E402, F401

from kicad_hw import sexp, toolchain  # noqa: E402
import eurorack_mech as mech  # noqa: E402

_REV_LABEL_RE = re.compile(r"\b(rev\.?\s*[a-z0-9]+|v\d+\.\d+)\b", re.IGNORECASE)


_CONTROL_LABEL_SIZE_MM = 1.5
_CONTROL_LABEL_THICKNESS_MM = 0.20
_CONTROL_LABEL_DEDUP_RADIUS_MM = 4.0


def resolve_silkscreen(
    es: mech.EurorackSpec,
    material: str,
    silkscreen: Sequence[mech.SilkscreenText],
    *,
    rev: Optional[str] = None,
    cutouts: Sequence["ResolvedCutout"] = (),
    emit_control_labels: bool = True,
) -> list[mech.SilkscreenText]:
    """Return the unified silkscreen list for both SVG preview and ``.kicad_pcb`` output.

    - Synthesizes ``F.SilkS`` control labels (1.5 mm height, 0.20 mm thickness) for every
      non-empty ``c.label`` in *cutouts* when *emit_control_labels* is True, clamping
      vertically to the rail-safe band (flipping below the control if top-clamping would
      intrude into the cutout/knob clearance radius) and horizontally inside ``Edge.Cuts``.
    - Deduplicates auto-emitted control labels against explicit ``F.SilkS`` entries in
      *silkscreen* by case-insensitive trimmed text equality or <= 4.0 mm proximity.
    - Auto-places a compact revision label when *rev* is set and no existing entry matches
      ``_REV_LABEL_RE`` (``B.SilkS`` on FR4, ``F.SilkS`` on aluminum).
    """
    resolved = list(silkscreen)

    if emit_control_labels and cutouts:
        explicit_front = [
            s
            for s in silkscreen
            if getattr(s, "layer", "F.SilkS") not in ("B.SilkS", "B.Silkscreen")
        ]
        y_min = es.rail_clearance_mm + 1.0
        y_max = es.panel_height_mm - es.rail_clearance_mm - 1.0
        size_mm = _CONTROL_LABEL_SIZE_MM
        thickness_mm = _CONTROL_LABEL_THICKNESS_MM

        for c in cutouts:
            text = c.label.strip()
            if not text:
                continue
            clearance_r = max(c.knob_od_mm, c.cutout_mm) / 2.0
            raw_top_y = c.y - clearance_r - 1.2
            label_y = min(max(raw_top_y, y_min), y_max)
            if label_y > c.y - clearance_r:
                raw_bot_y = c.y + clearance_r + 1.2
                label_y = min(max(raw_bot_y, y_min), y_max)

            half_w = 0.5 * (0.85 * size_mm * len(text) + thickness_mm)
            x_min = half_w + 0.5
            x_max = es.panel_width_mm - half_w - 0.5
            if x_min <= x_max:
                label_x = min(max(c.x, x_min), x_max)
            else:
                label_x = es.panel_width_mm / 2.0

            label_x = round(label_x, 3)
            label_y = round(label_y, 3)
            text_norm = text.lower()
            if any(
                s.text.strip().lower() == text_norm
                or math.hypot(s.x - label_x, s.y - label_y) <= _CONTROL_LABEL_DEDUP_RADIUS_MM + 1e-9
                for s in explicit_front
            ):
                continue

            resolved.append(
                mech.SilkscreenText(
                    text=text,
                    x=label_x,
                    y=label_y,
                    size_mm=size_mm,
                    thickness_mm=thickness_mm,
                    layer="F.SilkS",
                )
            )

    if not rev or not rev.strip():
        return resolved
    if any(_REV_LABEL_RE.search(s.text) for s in resolved):
        return resolved

    rev_clean = rev.strip()
    rev_text = rev_clean if _REV_LABEL_RE.search(rev_clean) else f"Rev {rev_clean}"
    is_alu = material.lower() == "aluminum"
    layer = "F.SilkS" if is_alu else "B.SilkS"
    cx = round(es.panel_width_mm / 2.0, 2)

    # Pick a clean Y coordinate inside the safe [rail_clearance, panel_height - rail_clearance] band
    if is_alu:
        y_candidates = [
            round(es.panel_height_mm - es.rail_clearance_mm - 2.0, 2),
            round(es.panel_height_mm - es.rail_clearance_mm - 4.5, 2),
            round(es.rail_clearance_mm + 3.0, 2),
            round(es.panel_height_mm / 2.0, 2),
        ]
    else:
        y_candidates = [
            round(es.panel_height_mm - es.rail_clearance_mm - 3.0, 2),
            round(es.rail_clearance_mm + 3.0, 2),
            round(es.panel_height_mm - es.rail_clearance_mm - 6.5, 2),
            round(es.panel_height_mm / 2.0, 2),
        ]

    chosen_y = y_candidates[0]
    for cy in y_candidates:
        if all(
            math.hypot(cx - c.x, cy - c.y) >= (c.cutout_mm / 2.0) + 1.5
            for c in cutouts
        ):
            chosen_y = cy
            break

    resolved.append(
        mech.SilkscreenText(
            text=rev_text,
            x=cx,
            y=chosen_y,
            size_mm=1.0,
            thickness_mm=0.15,
            layer=layer,
        )
    )
    return resolved


@dataclass(frozen=True)
class ResolvedCutout:
    """A resolved panel cutout and ergonomic clearance geometry."""

    ref: str
    part_id: str
    x: float
    y: float
    cutout_mm: float
    nut_od_mm: float
    knob_od_mm: float
    label: str = ""


def resolve_controls_from_panel_spec(
    panel_spec: mech.PanelSpec,
    catalog: dict[str, mech.PartCatalogEntry],
) -> list[ResolvedCutout]:
    """Resolve panel cutouts and clearance rings from a ``PanelSpec``."""
    resolved: list[ResolvedCutout] = []
    for ctrl in panel_spec.controls:
        entry = catalog.get(ctrl.part_id)
        if entry is None:
            raise KeyError(
                f"Control {ctrl.ref!r} references unknown part_id {ctrl.part_id!r}"
            )
        cutout_mm = ctrl.cutout_mm if ctrl.cutout_mm is not None else entry.panel_cutout_mm
        if cutout_mm <= 0.0:
            continue
        knob_od = ctrl.knob_od_mm if ctrl.knob_od_mm is not None else entry.default_knob_od_mm
        resolved.append(
            ResolvedCutout(
                ref=ctrl.ref,
                part_id=ctrl.part_id,
                x=ctrl.x,
                y=ctrl.y,
                cutout_mm=cutout_mm,
                nut_od_mm=entry.nut_od_mm,
                knob_od_mm=knob_od,
                label=ctrl.label or ctrl.ref,
            )
        )
    return resolved


def extract_controls_from_control_pcb(
    pcb_path: Path | str,
    catalog: dict[str, mech.PartCatalogEntry],
    *,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
) -> tuple[list[ResolvedCutout], Optional[tuple[float, float, float, float]]]:
    """Derive panel-space cutouts from a control ``.kicad_pcb`` using S-expressions."""
    root = sexp.load_file(pcb_path)
    fp_lookup: dict[str, mech.PartCatalogEntry] = {}
    for entry in catalog.values():
        fp_lookup[entry.footprint] = entry
        if ":" in entry.footprint:
            fp_lookup[entry.footprint.split(":", 1)[1]] = entry

    cutouts: list[ResolvedCutout] = []
    for fp_node in sexp.find_all(root, "footprint"):
        if len(fp_node) < 2:
            continue
        fp_id = str(fp_node[1])
        entry = fp_lookup.get(fp_id)
        if entry is None and ":" in fp_id:
            entry = fp_lookup.get(fp_id.split(":", 1)[1])
        if entry is None or entry.panel_cutout_mm <= 0.0:
            continue

        at_node = sexp.find_first(fp_node, "at")
        if at_node is None or len(at_node) < 3:
            continue
        ox = float(at_node[1])
        oy = float(at_node[2])
        rot = float(at_node[3]) if len(at_node) >= 4 else 0.0
        layer = sexp.atom(fp_node, "layer", "F.Cu") or "F.Cu"
        side = "B" if layer.startswith("B.") else "F"
        ref = sexp.get_prop(fp_node, "Reference") or ""
        if not ref:
            for ftxt in sexp.find_all(fp_node, "fp_text"):
                if len(ftxt) >= 3 and str(ftxt[1]) == "reference":
                    ref = str(ftxt[2])
                    break
        ax, ay = mech.anchor_from_footprint_origin(
            ox, oy, entry.anchor_offset_mm, rot_deg=rot, side=side
        )
        px = round(ax + offset_x, 4)
        py = round(ay + offset_y, 4)
        cutouts.append(
            ResolvedCutout(
                ref=ref or entry.id,
                part_id=entry.id,
                x=px,
                y=py,
                cutout_mm=entry.panel_cutout_mm,
                nut_od_mm=entry.nut_od_mm,
                knob_od_mm=entry.default_knob_od_mm,
                label=ref or entry.id,
            )
        )

    # Extract Edge.Cuts bounding box of control PCB if present
    xs: list[float] = []
    ys: list[float] = []
    for tag in ("gr_line", "gr_rect"):
        for node in sexp.find_all(root, tag):
            if sexp.atom(node, "layer") != "Edge.Cuts":
                continue
            for pt_tag in ("start", "end"):
                pt = sexp.find_first(node, pt_tag)
                if pt is not None and len(pt) >= 3:
                    xs.append(float(pt[1]) + offset_x)
                    ys.append(float(pt[2]) + offset_y)
    pcb_bbox = (min(xs), min(ys), max(xs), max(ys)) if xs and ys else None
    return cutouts, pcb_bbox


def detect_panel_collisions(
    es: mech.EurorackSpec,
    cutouts: Sequence[ResolvedCutout],
) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    """Classify panel geometry checks into hard physical errors and advisory ergonomic notes.

    Hard errors (``severity == "error"``):
      - Physical cutout/nut encroachment on top/bottom rail zones, M3 mounting slots,
        or left/right panel edges
      - Overlapping physical cutouts or nuts

    Advisory ergonomic notes (``severity == "advisory"``):
      - Knob/patch-plug clearance ring overhang over rail zones or left/right panel edges
      - Overlapping knob/patch-plug clearance rings (when cutouts/nuts do not collide)
    """
    findings: list[dict[str, Any]] = []
    error_refs: set[str] = set()
    advisory_refs: set[str] = set()

    slot_w, slot_h = es.mounting_slot_size_mm
    slot_half_seg = max(0.0, (slot_w - slot_h) / 2.0)
    slot_r = slot_h / 2.0

    for i, a in enumerate(cutouts):
        r_phys_a = max(a.cutout_mm, a.nut_od_mm) / 2.0
        r_ergo_a = max(a.knob_od_mm, a.nut_od_mm, a.cutout_mm) / 2.0

        # 1. Top/bottom rail zone checks
        top_hard = a.y - r_phys_a < es.rail_clearance_mm - 1e-6
        if top_hard:
            findings.append(
                {
                    "severity": "error",
                    "kind": "rail_intrusion_top",
                    "refs": [a.ref],
                    "detail": (
                        f"{a.ref} cutout/nut reaches y={a.y - r_phys_a:.2f} mm "
                        f"(< {es.rail_clearance_mm} mm top rail)"
                    ),
                }
            )
            error_refs.add(a.ref)
        elif a.y - r_ergo_a < es.rail_clearance_mm - 1e-6:
            findings.append(
                {
                    "severity": "advisory",
                    "kind": "knob_rail_overhang_top",
                    "refs": [a.ref],
                    "detail": (
                        f"{a.ref} knob/plug clearance ring reaches y={a.y - r_ergo_a:.2f} mm "
                        f"(< {es.rail_clearance_mm} mm top rail)"
                    ),
                }
            )
            advisory_refs.add(a.ref)

        bot_hard = a.y + r_phys_a > es.panel_height_mm - es.rail_clearance_mm + 1e-6
        if bot_hard:
            findings.append(
                {
                    "severity": "error",
                    "kind": "rail_intrusion_bottom",
                    "refs": [a.ref],
                    "detail": (
                        f"{a.ref} cutout/nut reaches y={a.y + r_phys_a:.2f} mm "
                        f"(> {es.panel_height_mm - es.rail_clearance_mm} mm bottom rail)"
                    ),
                }
            )
            error_refs.add(a.ref)
        elif a.y + r_ergo_a > es.panel_height_mm - es.rail_clearance_mm + 1e-6:
            findings.append(
                {
                    "severity": "advisory",
                    "kind": "knob_rail_overhang_bottom",
                    "refs": [a.ref],
                    "detail": (
                        f"{a.ref} knob/plug clearance ring reaches y={a.y + r_ergo_a:.2f} mm "
                        f"(> {es.panel_height_mm - es.rail_clearance_mm} mm bottom rail)"
                    ),
                }
            )
            advisory_refs.add(a.ref)

        # 2. M3 mounting slot encroachment (hard physical error)
        for sx, sy in es.mounting_slots_mm:
            dx_slot = max(abs(a.x - sx) - slot_half_seg, 0.0)
            dist_slot = math.hypot(dx_slot, a.y - sy)
            if dist_slot < r_phys_a + slot_r - 1e-6:
                findings.append(
                    {
                        "severity": "error",
                        "kind": "mounting_slot_encroachment",
                        "refs": [a.ref],
                        "detail": (
                            f"{a.ref} cutout/nut encroaches on M3 mounting slot at "
                            f"({sx:.2f}, {sy:.2f}) mm"
                        ),
                    }
                )
                error_refs.add(a.ref)
                break

        # 3. Left/right panel edge checks (cutout/nut = hard error; knob/plug = advisory)
        edge_hard = a.x - r_phys_a < -1e-6 or a.x + r_phys_a > es.panel_width_mm + 1e-6
        if edge_hard:
            findings.append(
                {
                    "severity": "error",
                    "kind": "panel_edge_encroachment",
                    "refs": [a.ref],
                    "detail": (
                        f"{a.ref} cutout/nut encroaches on panel horizontal bounds "
                        f"[0, {es.panel_width_mm}] mm"
                    ),
                }
            )
            error_refs.add(a.ref)
        elif a.x - r_ergo_a < -1e-6 or a.x + r_ergo_a > es.panel_width_mm + 1e-6:
            findings.append(
                {
                    "severity": "advisory",
                    "kind": "panel_edge_overhang",
                    "refs": [a.ref],
                    "detail": (
                        f"{a.ref} knob/plug clearance ring overhangs panel horizontal bounds "
                        f"[0, {es.panel_width_mm}] mm (advisory)"
                    ),
                }
            )
            advisory_refs.add(a.ref)

        # 4. Pairwise overlap checks (cutout/nut = hard error; knob/plug = advisory)
        for b in cutouts[i + 1 :]:
            r_phys_b = max(b.cutout_mm, b.nut_od_mm) / 2.0
            r_ergo_b = max(b.knob_od_mm, b.nut_od_mm, b.cutout_mm) / 2.0
            dist = math.hypot(a.x - b.x, a.y - b.y)
            if dist < (r_phys_a + r_phys_b) - 1e-6:
                findings.append(
                    {
                        "severity": "error",
                        "kind": "cutout_nut_overlap",
                        "refs": [a.ref, b.ref],
                        "distance_mm": round(dist, 3),
                        "min_required_mm": round(r_phys_a + r_phys_b, 3),
                        "detail": (
                            f"{a.ref} and {b.ref} cutouts/nuts collide "
                            f"(center dist {dist:.2f} mm < {r_phys_a + r_phys_b:.2f} mm)"
                        ),
                    }
                )
                error_refs.add(a.ref)
                error_refs.add(b.ref)
            elif dist < (r_ergo_a + r_ergo_b) - 1e-6:
                findings.append(
                    {
                        "severity": "advisory",
                        "kind": "knob_ring_overlap",
                        "refs": [a.ref, b.ref],
                        "distance_mm": round(dist, 3),
                        "min_required_mm": round(r_ergo_a + r_ergo_b, 3),
                        "detail": (
                            f"{a.ref} and {b.ref} knob/plug clearance rings overlap "
                            f"(center dist {dist:.2f} mm < {r_ergo_a + r_ergo_b:.2f} mm, advisory)"
                        ),
                    }
                )
                advisory_refs.add(a.ref)
                advisory_refs.add(b.ref)

    return findings, error_refs, advisory_refs


def render_panel_svg(
    es: mech.EurorackSpec,
    cutouts: Sequence[ResolvedCutout],
    *,
    name: str = "eurorack-panel",
    material: str = "fr4",
    pcb_bbox: Optional[tuple[float, float, float, float]] = None,
    silkscreen: Sequence[mech.SilkscreenText] = (),
    rev: Optional[str] = None,
    emit_control_labels: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    """Render a 1:1 mm ergonomic SVG preview (zero KiCad dependency)."""
    findings, error_refs, advisory_refs = detect_panel_collisions(es, cutouts)
    eff_silkscreen = resolve_silkscreen(
        es,
        material,
        silkscreen,
        rev=rev,
        cutouts=cutouts,
        emit_control_labels=emit_control_labels,
    )
    w = es.panel_width_mm
    h = es.panel_height_mm
    slot_w, slot_h = es.mounting_slot_size_mm

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">',
        f"  <title>{html.escape(name)} ({es.hp}HP {material.upper()} 3U Eurorack Panel)</title>",
        # Panel background
        f'  <rect x="0" y="0" width="{w}" height="{h}" fill="#f5f5f5" stroke="#222222" stroke-width="0.25"/>',
        # Top and bottom 9 mm rail keepout zones
        f'  <rect x="0" y="0" width="{w}" height="{es.rail_clearance_mm}" fill="#ffb300" fill-opacity="0.18" stroke="#f57c00" stroke-width="0.15" stroke-dasharray="1.0,0.8"/>',
        f'  <rect x="0" y="{h - es.rail_clearance_mm}" width="{w}" height="{es.rail_clearance_mm}" fill="#ffb300" fill-opacity="0.18" stroke="#f57c00" stroke-width="0.15" stroke-dasharray="1.0,0.8"/>',
    ]

    # Projected control PCB outline
    if pcb_bbox is not None:
        px0, py0, px1, py1 = pcb_bbox
        lines.append(
            f'  <rect x="{px0:.3f}" y="{py0:.3f}" width="{px1 - px0:.3f}" height="{py1 - py0:.3f}" '
            'fill="none" stroke="#1e88e5" stroke-width="0.2" stroke-dasharray="1.5,1.0"/>'
        )

    # M3 oval mounting slots
    for sx, sy in es.mounting_slots_mm:
        lines.append(
            f'  <rect x="{sx - slot_w / 2.0:.3f}" y="{sy - slot_h / 2.0:.3f}" '
            f'width="{slot_w:.3f}" height="{slot_h:.3f}" rx="{slot_h / 2.0:.3f}" ry="{slot_h / 2.0:.3f}" '
            'fill="#ffffff" stroke="#333333" stroke-width="0.2"/>'
        )

    # Controls: knob/patch clearance ring, nut OD ring, panel cutout, label
    for c in cutouts:
        is_err = c.ref in error_refs
        is_adv = (not is_err) and (c.ref in advisory_refs)
        if is_err:
            ring_stroke = "#e53935"
            ring_fill = "#e53935"
            ring_opacity = ' fill-opacity="0.14"'
        elif is_adv:
            ring_stroke = "#f57c00"
            ring_fill = "#ffb300"
            ring_opacity = ' fill-opacity="0.10"'
        else:
            ring_stroke = "#43a047"
            ring_fill = "none"
            ring_opacity = ""
        if c.knob_od_mm > 0:
            lines.append(
                f'  <circle cx="{c.x:.3f}" cy="{c.y:.3f}" r="{c.knob_od_mm / 2.0:.3f}" '
                f'fill="{ring_fill}"{ring_opacity} stroke="{ring_stroke}" stroke-width="0.25"/>'
            )
        if c.nut_od_mm > 0:
            lines.append(
                f'  <circle cx="{c.x:.3f}" cy="{c.y:.3f}" r="{c.nut_od_mm / 2.0:.3f}" '
                'fill="none" stroke="#757575" stroke-width="0.15" stroke-dasharray="0.8,0.6"/>'
            )
        lines.append(
            f'  <circle cx="{c.x:.3f}" cy="{c.y:.3f}" r="{c.cutout_mm / 2.0:.3f}" '
            'fill="#ffffff" stroke="#111111" stroke-width="0.2"/>'
        )

    # Unified panel silkscreen text (front face only in 1:1 front SVG preview)
    for s in eff_silkscreen:
        if getattr(s, "layer", "F.SilkS") in ("B.SilkS", "B.Silkscreen"):
            continue
        lines.append(
            f'  <text x="{s.x:.3f}" y="{s.y:.3f}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="{s.size_mm:.2f}" font-weight="bold" '
            f'fill="#111111">{html.escape(s.text)}</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines) + "\n", findings


def generate_panel_kicad_pcb(
    out_path: Path | str,
    es: mech.EurorackSpec,
    cutouts: Sequence[ResolvedCutout],
    *,
    material: str = "fr4",
    silkscreen: Sequence[mech.SilkscreenText] = (),
    rev: Optional[str] = None,
    emit_control_labels: bool = True,
) -> Path:
    """Emit a KiCad 10 ``.kicad_pcb`` front panel via ``pcbnew``."""
    import pcbnew as pn  # type: ignore

    target = Path(out_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    board = pn.NewBoard(str(target))
    ds = board.GetDesignSettings()
    thickness_mm = 2.0 if material == "aluminum" else 1.6
    if hasattr(ds, "SetBoardThickness"):
        ds.SetBoardThickness(pn.FromMM(thickness_mm))
    if material == "aluminum" and hasattr(ds, "SetCopperLayerCount"):
        # Single-sided aluminum PCB: 1 copper layer (F.Cu) or 2 with zero B.Cu items
        try:
            ds.SetCopperLayerCount(2)
        except Exception:
            pass

    def _pt(x: float, y: float) -> Any:
        return pn.VECTOR2I(pn.FromMM(float(x)), pn.FromMM(float(y)))

    # 1. Edge.Cuts 3U outline
    w, h = es.panel_width_mm, es.panel_height_mm
    corners = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]
    for i in range(4):
        seg = pn.PCB_SHAPE(board)
        seg.SetShape(pn.SHAPE_T_SEGMENT)
        seg.SetLayer(pn.Edge_Cuts)
        seg.SetStart(_pt(*corners[i]))
        seg.SetEnd(_pt(*corners[(i + 1) % 4]))
        seg.SetWidth(pn.FromMM(0.1))
        board.Add(seg)

    def _add_npth_fp(
        ref: str,
        value: str,
        fp_name: str,
        x: float,
        y: float,
        drill_w: float,
        drill_h: float,
        *,
        is_oval: bool = False,
    ) -> None:
        fp = pn.FOOTPRINT(board)
        fp.SetFPID(pn.LIB_ID("Eurorack", fp_name))
        fp.SetReference(ref)
        fp.SetValue(value)
        fp.SetPosition(_pt(x, y))
        fp.SetBoardOnly(True)
        fp.SetExcludedFromBOM(True)
        fp.SetExcludedFromPosFiles(True)
        for fld in fp.GetFields():
            if fld.GetName() in ("Reference", "Value"):
                fld.SetVisible(False)

        pad = pn.PAD(fp)
        pad.SetNumber("")
        pad.SetAttribute(pn.PAD_ATTRIB_NPTH)
        if is_oval:
            pad.SetShape(pn.PAD_SHAPE_OVAL)
            pad.SetDrillShape(pn.PAD_DRILL_SHAPE_OBLONG)
        else:
            pad.SetShape(pn.PAD_SHAPE_CIRCLE)
            pad.SetDrillShape(pn.PAD_DRILL_SHAPE_CIRCLE)
        pad.SetSize(pn.VECTOR2I(pn.FromMM(drill_w), pn.FromMM(drill_h)))
        pad.SetDrillSize(pn.VECTOR2I(pn.FromMM(drill_w), pn.FromMM(drill_h)))
        lset = pn.LSET()
        lset.AddLayer(pn.F_Mask)
        if material != "aluminum":
            lset.AddLayer(pn.B_Mask)
        pad.SetLayerSet(lset)
        fp.Add(pad)
        board.Add(fp)

    # 2. M3 oval mounting slots (3.2 mm x 5.5 mm NPTH, FP_BOARD_ONLY)
    slot_w, slot_h = es.mounting_slot_size_mm
    for idx, (sx, sy) in enumerate(es.mounting_slots_mm, start=1):
        _add_npth_fp(
            f"MH{idx}",
            "M3_Slot_3.2x5.5mm",
            "MountingSlot_M3_3.2x5.5mm_NPTH",
            sx,
            sy,
            slot_w,
            slot_h,
            is_oval=True,
        )

    # 3. Control cutouts (NPTH circular, FP_BOARD_ONLY) + F.Fab knob clearance rings
    for c in cutouts:
        _add_npth_fp(
            f"H_{c.ref}",
            f"Cutout_{c.part_id}_{c.cutout_mm:.1f}mm",
            f"Cutout_{c.cutout_mm:.1f}mm_NPTH",
            c.x,
            c.y,
            c.cutout_mm,
            c.cutout_mm,
            is_oval=False,
        )
        if c.knob_od_mm > 0:
            ring = pn.PCB_SHAPE(board)
            ring.SetShape(pn.SHAPE_T_CIRCLE)
            ring.SetLayer(pn.F_Fab)
            ring.SetCenter(_pt(c.x, c.y))
            ring.SetEnd(_pt(c.x + c.knob_od_mm / 2.0, c.y))
            ring.SetWidth(pn.FromMM(0.12))
            board.Add(ring)

    # 4. Optional F.SilkS / B.SilkS text (DRC-safe >=0.8 mm height, >=0.15 mm thickness)
    eff_silkscreen = resolve_silkscreen(
        es,
        material,
        silkscreen,
        rev=rev,
        cutouts=cutouts,
        emit_control_labels=emit_control_labels,
    )
    for s in eff_silkscreen:
        txt = pn.PCB_TEXT(board)
        txt.SetText(s.text)
        s_layer = getattr(s, "layer", "F.SilkS")
        if s_layer in ("B.SilkS", "B.Silkscreen"):
            txt.SetLayer(pn.B_SilkS)
            if hasattr(txt, "SetMirrored"):
                txt.SetMirrored(True)
        else:
            txt.SetLayer(pn.F_SilkS)
        txt.SetPosition(_pt(s.x, s.y))
        sz = max(s.size_mm, 0.8)
        th = max(s.thickness_mm, 0.15)
        txt.SetTextSize(pn.VECTOR2I(pn.FromMM(sz), pn.FromMM(sz)))
        txt.SetTextThickness(pn.FromMM(th))
        board.Add(txt)

    pn.SaveBoard(str(target), board)
    return target


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate 3U Eurorack 1:1 SVG ergonomic preview and/or front-panel .kicad_pcb."
    )
    parser.add_argument(
        "control_pcb",
        nargs="?",
        type=Path,
        default=None,
        help="Control board .kicad_pcb for PCB-first mode (omit when using --panel-spec).",
    )
    parser.add_argument(
        "--panel-spec",
        type=Path,
        default=None,
        help="Panel-first JSON specification (panel.json).",
    )
    parser.add_argument(
        "--hp",
        type=int,
        default=None,
        help="Module HP width (required in PCB-first mode; overrides panel.json if set).",
    )
    parser.add_argument(
        "--material",
        choices=("fr4", "aluminum"),
        default=None,
        help="Panel material: fr4 (1.6 mm) or aluminum (2.0 mm, single-sided NPTH-only).",
    )
    parser.add_argument("--offset-x", type=float, default=0.0, help="Control PCB X offset in panel space (mm).")
    parser.add_argument("--offset-y", type=float, default=0.0, help="Control PCB Y offset in panel space (mm).")
    parser.add_argument("--catalog", type=Path, default=None, help="Optional project-local parts JSON catalog.")
    parser.add_argument("--svg-out", type=Path, default=None, help="Output path for 1:1 ergonomic SVG preview.")
    parser.add_argument("--out", type=Path, default=None, help="Output path for generated <name>-panel.kicad_pcb.")
    parser.add_argument(
        "--no-control-labels",
        action="store_true",
        help="Disable automatic F.SilkS control label synthesis from cutout labels.",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary to stdout.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    if args.panel_spec is None and args.control_pcb is None:
        print("Error: supply either --panel-spec <panel.json> or <control_board.kicad_pcb>", file=sys.stderr)
        return 2
    if args.svg_out is None and args.out is None:
        print("Error: supply at least one of --svg-out or --out", file=sys.stderr)
        return 2

    # If --out (.kicad_pcb) is requested and pcbnew is missing in this interpreter,
    # transparently delegate to KICAD_PYTHON while keeping --svg-out-only 100% KiCad-free!
    if args.out is not None:
        try:
            import pcbnew  # type: ignore  # noqa: F401
        except ImportError:
            res = toolchain.run_kicad_python(
                Path(__file__).resolve(),
                list(argv) if argv is not None else sys.argv[1:],
            )
            if res.stdout:
                sys.stdout.write(res.stdout)
            if res.stderr:
                sys.stderr.write(res.stderr)
            return res.returncode

    catalog = mech.load_catalog(extra_catalog=args.catalog)

    emit_control_labels = not args.no_control_labels

    if args.panel_spec is not None:
        pspec = mech.load_panel_spec(args.panel_spec)
        hp = args.hp if args.hp is not None else pspec.hp
        material = args.material if args.material is not None else pspec.material
        es = mech.hp_spec(hp)
        cutouts = resolve_controls_from_panel_spec(pspec, catalog)
        px0, py0 = pspec.pcb_origin
        pw, ph = pspec.pcb_size
        pcb_bbox: Optional[tuple[float, float, float, float]] = (px0, py0, px0 + pw, py0 + ph)
        silkscreen = resolve_silkscreen(
            es,
            material,
            pspec.silkscreen,
            rev=pspec.rev,
            cutouts=cutouts,
            emit_control_labels=emit_control_labels,
        )
        name = pspec.name
        rev = pspec.rev
    else:
        if args.hp is None:
            print("Error: --hp is required in PCB-first mode", file=sys.stderr)
            return 2
        hp = args.hp
        material = args.material or "fr4"
        es = mech.hp_spec(hp)
        cutouts, pcb_bbox = extract_controls_from_control_pcb(
            args.control_pcb, catalog, offset_x=args.offset_x, offset_y=args.offset_y
        )
        silkscreen = resolve_silkscreen(
            es,
            material,
            (),
            rev=None,
            cutouts=cutouts,
            emit_control_labels=emit_control_labels,
        )
        name = args.control_pcb.stem
        rev = None

    findings, _, _ = detect_panel_collisions(es, cutouts)

    svg_written: Optional[str] = None
    if args.svg_out is not None:
        svg_text, findings = render_panel_svg(
            es,
            cutouts,
            name=name,
            material=material,
            pcb_bbox=pcb_bbox,
            silkscreen=silkscreen,
            rev=rev,
            emit_control_labels=emit_control_labels,
        )
        args.svg_out.parent.mkdir(parents=True, exist_ok=True)
        args.svg_out.write_text(svg_text, encoding="utf-8")
        svg_written = str(args.svg_out)

    pcb_written: Optional[str] = None
    if args.out is not None:
        written = generate_panel_kicad_pcb(
            args.out,
            es,
            cutouts,
            material=material,
            silkscreen=silkscreen,
            rev=rev,
            emit_control_labels=emit_control_labels,
        )
        pcb_written = str(written)

    hard_collisions = [c for c in findings if c.get("severity") == "error"]
    advisories = [c for c in findings if c.get("severity") != "error"]

    payload = {
        "name": name,
        "hp": es.hp,
        "material": material,
        "panel_width_mm": es.panel_width_mm,
        "panel_height_mm": es.panel_height_mm,
        "cutout_count": len(cutouts),
        "collisions": hard_collisions,
        "advisories": advisories,
        "svg_out": svg_written,
        "pcb_out": pcb_written,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"Generated {es.hp}HP ({es.panel_width_mm}x{es.panel_height_mm} mm, {material}) "
            f"panel with {len(cutouts)} cutouts, {len(hard_collisions)} collision(s), "
            f"{len(advisories)} advisory note(s)."
        )
        if svg_written:
            print(f"  SVG: {svg_written}")
        if pcb_written:
            print(f"  PCB: {pcb_written}")
        for col in hard_collisions:
            print(f"  [COLLISION] {col['detail']}")
        for adv in advisories:
            print(f"  [ADVISORY]  {adv['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
