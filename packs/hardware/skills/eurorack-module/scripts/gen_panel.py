"""3U Eurorack front-panel 1:1 SVG ergonomic preview, spec Markdown, and ``.kicad_pcb`` generator.

Python 3.9+ stdlib-only.
- Panel-first mode: ``gen_panel.py --panel-spec panel.json [--svg-out preview.svg]
  [--spec-md panel_svg_spec.md] [--out panel.kicad_pcb] [--blank-front]``
  (``--svg-out`` and ``--spec-md`` run with ZERO KiCad dependency!)
- PCB-first mode: ``gen_panel.py <control.kicad_pcb> --hp <N> --material fr4|aluminum
  [--offset-x X --offset-y Y] [--out panel.kicad_pcb] [--svg-out preview.svg]
  [--spec-md panel_svg_spec.md] [--blank-front]``
"""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _hw_path  # noqa: F401
import eurorack_mech as mech
from kicad_hw import sexp, toolchain

_REV_LABEL_RE = re.compile(r"\b(rev\.?\s*[a-z0-9]+|v\d+\.\d+)\b", re.IGNORECASE)


_CONTROL_LABEL_SIZE_MM = 1.5
_CONTROL_LABEL_THICKNESS_MM = 0.20
_CONTROL_LABEL_DEDUP_RADIUS_MM = 4.0
_COPPER_EDGE_PULLBACK_MM = 0.6
_QR_SIZE_MM = 5.0


def _is_back_silk(layer: str) -> bool:
    return layer in ("B.SilkS", "B.Silkscreen")


def _part_id_to_kind(part_id: str, footprint: str = "") -> str:
    """Map catalog ``part_id`` / footprint to canonical ``panel_svg_spec`` kind."""
    pid_l = part_id.lower()
    fp_l = footprint.lower()
    if "led" in pid_l or "led" in fp_l:
        return "led"
    if any(
        tok in pid_l for tok in ("submini", "sub_mini", "sub-mini", "2ms1", "10-48")
    ):
        return "switch_submini"
    if (
        "toggle" in pid_l
        or "switch" in pid_l
        or pid_l.startswith("sw_")
        or "sw_" in fp_l
        or "button_switch" in fp_l
    ):
        return "switch"
    if (
        "pot" in pid_l
        or "rd901" in pid_l
        or "rk09" in pid_l
        or "rv09" in pid_l
        or "potentiometer" in fp_l
    ):
        return "pot"
    if (
        "jack" in pid_l
        or "pj398" in pid_l
        or "pj301" in pid_l
        or "thonkiconn" in pid_l
        or "jack" in fp_l
    ):
        return "jack"
    return "jack"


def _is_grounded_control(part_id: str, kind: str) -> bool:
    """Return True when a control uses a grounded metal bushing (PTH GND ring on FR4)."""
    if kind == "led":
        return False
    if "push" in part_id.lower():
        return False
    return kind in ("jack", "pot", "switch_submini", "switch")


def _pth_pad_diameter_mm(cutout: ResolvedCutout, kind: str) -> float:
    """Return the back annular pad diameter (mm) for a grounded PTH bushing hole."""
    if cutout.back_pad_mm > cutout.cutout_mm:
        return round(cutout.back_pad_mm, 3)
    annular_add = 2.0 if kind in ("switch", "switch_submini") else 2.4
    return round(cutout.cutout_mm + annular_add, 3)


def resolve_silkscreen(
    es: mech.EurorackSpec,
    material: str,
    silkscreen: Sequence[mech.SilkscreenText],
    *,
    rev: str | None = None,
    cutouts: Sequence[ResolvedCutout] = (),
    emit_control_labels: bool = True,
    blank_front: bool = False,
) -> list[mech.SilkscreenText]:
    """Return the unified silkscreen list for both SVG preview and ``.kicad_pcb`` output.

    - When *blank_front* is True, suppresses all ``F.SilkS`` items (auto-emitted control
      labels, explicit front text, and any front revision text) while preserving ``B.SilkS``.
    - On aluminum panels, strips any ``B.SilkS`` items (single-sided NPTH-only).
    - Synthesizes ``F.SilkS`` control labels (1.5 mm height, 0.20 mm thickness) for every
      non-empty ``c.label`` in *cutouts* when *emit_control_labels* is True and
      *blank_front* is False, clamping vertically to the rail-safe band and horizontally
      inside ``Edge.Cuts``.
    - Deduplicates auto-emitted control labels against explicit ``F.SilkS`` entries in
      *silkscreen* by case-insensitive trimmed text equality or <= 4.0 mm proximity.
    - Auto-places a compact revision label when *rev* is set and no existing entry matches
      ``_REV_LABEL_RE`` (``B.SilkS`` on FR4, ``F.SilkS`` on aluminum unless *blank_front*).
    """
    is_alu = material.lower() == "aluminum"
    resolved: list[mech.SilkscreenText] = []
    for item in silkscreen:
        lyr = getattr(item, "layer", "F.SilkS")
        if is_alu and _is_back_silk(lyr):
            continue
        if blank_front and not _is_back_silk(lyr):
            continue
        resolved.append(item)

    if emit_control_labels and not blank_front and cutouts:
        explicit_front = [
            s for s in resolved if not _is_back_silk(getattr(s, "layer", "F.SilkS"))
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
                or math.hypot(s.x - label_x, s.y - label_y)
                <= _CONTROL_LABEL_DEDUP_RADIUS_MM + 1e-9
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
    if is_alu and blank_front:
        return resolved

    rev_clean = rev.strip()
    rev_text = rev_clean if _REV_LABEL_RE.search(rev_clean) else f"Rev {rev_clean}"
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
            math.hypot(cx - c.x, cy - c.y) >= (c.cutout_mm / 2.0) + 1.5 for c in cutouts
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
    footprint: str = ""
    back_pad_mm: float = 0.0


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
        cutout_mm = (
            ctrl.cutout_mm if ctrl.cutout_mm is not None else entry.panel_cutout_mm
        )
        if cutout_mm <= 0.0:
            continue
        knob_od = (
            ctrl.knob_od_mm if ctrl.knob_od_mm is not None else entry.default_knob_od_mm
        )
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
                footprint=entry.footprint,
                back_pad_mm=entry.back_pad_mm,
            )
        )
    return resolved


def extract_controls_from_control_pcb(
    pcb_path: Path | str,
    catalog: dict[str, mech.PartCatalogEntry],
    *,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
) -> tuple[list[ResolvedCutout], tuple[float, float, float, float] | None]:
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
                footprint=entry.footprint,
                back_pad_mm=entry.back_pad_mm,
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
    pcb_bbox: tuple[float, float, float, float] | None = None,
    silkscreen: Sequence[mech.SilkscreenText] = (),
    rev: str | None = None,
    emit_control_labels: bool = True,
    blank_front: bool = False,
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
        blank_front=blank_front,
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


def _rect_clearance(
    rect: tuple[float, float, float, float],
    circles: Sequence[tuple[float, float, float]],
    obs_rects: Sequence[tuple[float, float, float, float]],
    panel_w: float,
    panel_h: float,
    edge_margin: float = 1.0,
) -> float:
    """Return signed minimum clearance (mm) from *rect* to panel edges and obstacles."""
    x0, y0, x1, y1 = rect
    best = min(
        x0 - edge_margin,
        (panel_w - edge_margin) - x1,
        y0 - edge_margin,
        (panel_h - edge_margin) - y1,
    )
    for cx, cy, r in circles:
        nx = min(max(cx, x0), x1)
        ny = min(max(cy, y0), y1)
        best = min(best, math.hypot(cx - nx, cy - ny) - r)
    for ox0, oy0, ox1, oy1 in obs_rects:
        dx = max(ox0 - x1, x0 - ox1, 0.0)
        dy = max(oy0 - y1, y0 - oy1, 0.0)
        if dx > 0.0 or dy > 0.0:
            d = math.hypot(dx, dy)
        else:
            d = -min(x1 - ox0, ox1 - x0, y1 - oy0, oy1 - y0)
        best = min(best, d)
    return round(best, 4)


def _place_qr_placeholder(
    es: mech.EurorackSpec,
    cutouts: Sequence[ResolvedCutout],
    back_silk: Sequence[mech.SilkscreenText] = (),
    *,
    use_pth_gnd: bool = True,
) -> tuple[float, float, float]:
    """Select a collision-free panel-local center ``(clearance_mm, cx, cy)`` for a 5x5 mm rear QR."""
    w = es.panel_width_mm
    h = es.panel_height_mm
    slot_w, slot_h = es.mounting_slot_size_mm

    circles: list[tuple[float, float, float]] = []
    for c in cutouts:
        kind = _part_id_to_kind(c.part_id, c.footprint)
        pad_d = (
            _pth_pad_diameter_mm(c, kind)
            if use_pth_gnd and _is_grounded_control(c.part_id, kind)
            else c.cutout_mm
        )
        r_obs = max(pad_d, c.nut_od_mm, c.cutout_mm) / 2.0 + 0.65
        circles.append((c.x, c.y, r_obs))

    obs_rects: list[tuple[float, float, float, float]] = []
    for sx, sy in es.mounting_slots_mm:
        obs_rects.append(
            (
                sx - slot_w / 2.0 - 0.65,
                sy - slot_h / 2.0 - 0.65,
                sx + slot_w / 2.0 + 0.65,
                sy + slot_h / 2.0 + 0.65,
            )
        )
    for item in back_silk:
        if not _is_back_silk(getattr(item, "layer", "F.SilkS")):
            continue
        bw = len(item.text) * item.size_mm * 0.92 + item.thickness_mm + 1.0
        bh = item.size_mm * 1.3 + item.thickness_mm + 1.0
        obs_rects.append(
            (
                item.x - bw / 2.0,
                item.y - bh / 2.0,
                item.x + bw / 2.0,
                item.y + bh / 2.0,
            )
        )

    qr_half = _QR_SIZE_MM / 2.0 + 0.075  # 5.0 mm square + 0.15 mm stroke half-width
    priority = [
        (round(w - 7.5, 2), round(h - 7.5, 2)),
        (round(w / 2.0, 2), round(h - 7.5, 2)),
        (round(w / 2.0, 2), round(h - 9.0, 2)),
        (round(w - 7.5, 2), 9.5),
        (round(w / 2.0, 2), 9.5),
        (round(w / 2.0, 2), round(h / 2.0, 2)),
    ]
    best: tuple[float, float, float] | None = None
    for cx, cy in priority:
        if (
            cx - qr_half < 0.5
            or cx + qr_half > w - 0.5
            or cy - qr_half < 0.5
            or cy + qr_half > h - 0.5
        ):
            continue
        clr = _rect_clearance(
            (cx - qr_half, cy - qr_half, cx + qr_half, cy + qr_half),
            circles,
            obs_rects,
            w,
            h,
        )
        if clr >= 1.5:
            return clr, cx, cy
        if best is None or clr > best[0]:
            best = (clr, cx, cy)

    x_start = round(1.0 + qr_half, 3)
    x_stop = round(w - 1.0 - qr_half, 3)
    y_start = round(1.0 + qr_half, 3)
    y_stop = round(h - 1.0 - qr_half, 3)
    cx = x_start
    while cx <= x_stop + 1e-6:
        cy = y_start
        while cy <= y_stop + 1e-6:
            clr = _rect_clearance(
                (cx - qr_half, cy - qr_half, cx + qr_half, cy + qr_half),
                circles,
                obs_rects,
                w,
                h,
            )
            if best is None or clr > best[0]:
                best = (clr, round(cx, 3), round(cy, 3))
            cy += 1.0
        cx += 1.0

    if best is None:
        return -1.0, round(w / 2.0, 3), round(h / 2.0, 3)
    return best


def build_panel_spec_md(
    es: mech.EurorackSpec,
    cutouts: Sequence[ResolvedCutout],
    *,
    name: str = "eurorack-panel",
    material: str = "fr4",
    rev: str | None = None,
    blank_front: bool = False,
    no_gnd_pour: bool = False,
) -> str:
    """Build Markdown whose first fenced ``json`` block matches ``vc_panel_lib`` / ``audit_panel_svgs``."""
    is_fr4_grounded = material.lower() == "fr4" and not no_gnd_pour
    slot_w, slot_h = es.mounting_slot_size_mm
    mounting_slots = [
        {
            "ref": f"H{idx}",
            "local_x": round(sx, 4),
            "local_y": round(sy, 4),
            "width_mm": slot_w,
            "height_mm": slot_h,
        }
        for idx, (sx, sy) in enumerate(es.mounting_slots_mm, start=1)
    ]

    components: list[dict[str, Any]] = []
    for c in cutouts:
        kind = _part_id_to_kind(c.part_id, c.footprint)
        grounded = is_fr4_grounded and _is_grounded_control(c.part_id, kind)
        keepout_mm = c.nut_od_mm if c.nut_od_mm > 0.0 else c.cutout_mm
        components.append(
            {
                "ref": c.ref,
                "kind": kind,
                "local_x": round(c.x, 4),
                "local_y": round(c.y, 4),
                "drill_mm": round(c.cutout_mm, 4),
                "keepout_mm": round(keepout_mm, 4),
                "grounded": grounded,
                "max_knob_mm": round(c.knob_od_mm, 4) if c.knob_od_mm > 0.0 else None,
            }
        )

    payload: dict[str, Any] = {
        "canvas": {
            "width_mm": round(es.panel_width_mm, 2),
            "height_mm": round(es.panel_height_mm, 2),
            "rail_keepout_y_mm": {
                "top": [0.0, 6.5],
                "bottom": [
                    round(es.panel_height_mm - 6.5, 2),
                    round(es.panel_height_mm, 2),
                ],
            },
        },
        "mounting_slots": mounting_slots,
        "components": components,
        "fabrication_rules": {
            "copper_edge_pullback_mm": _COPPER_EDGE_PULLBACK_MM,
        },
    }

    lines: list[str] = [
        f"# Eurorack Front-Panel SVG Specification — {name}",
        "",
        f"- **Format:** `{es.hp} HP x 3U` (`{es.panel_width_mm:.2f} x {es.panel_height_mm:.2f} mm`, `{material}`)",
        f"- **Revision:** `{rev or 'N/A'}`",
        f"- **Front Mode:** `{'blank-front' if blank_front else 'standard'}`",
        "",
        "## Machine-Readable Geometry (`JSON`)",
        "",
        "```json",
        json.dumps(payload, indent=2),
        "```",
        "",
        "## Mounting Slots (`NPTH` Oval)",
        "",
        "| Ref | Local `(X, Y)` mm | Size `W x H` mm |",
        "| :--- | :---: | :---: |",
    ]
    for s in mounting_slots:
        lines.append(
            f"| **{s['ref']}** | `({s['local_x']:.2f}, {s['local_y']:.2f})` | "
            f"`{s['width_mm']:.2f} x {s['height_mm']:.2f}` |"
        )

    lines.extend(
        [
            "",
            "## Panel Components",
            "",
            "| Ref | Kind | Local `(X, Y)` mm | Drill mm | Keepout mm | Grounded | Max Knob mm |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for comp in components:
        knob_s = (
            f"`{comp['max_knob_mm']:.1f}`" if comp["max_knob_mm"] is not None else "—"
        )
        lines.append(
            f"| **{comp['ref']}** | `{comp['kind']}` | "
            f"`({comp['local_x']:.2f}, {comp['local_y']:.2f})` | "
            f"`{comp['drill_mm']:.2f}` | `{comp['keepout_mm']:.2f}` | "
            f"`{'yes' if comp['grounded'] else 'no'}` | {knob_s} |"
        )
    lines.append("")
    return "\n".join(lines)


def generate_panel_kicad_pcb(
    out_path: Path | str,
    es: mech.EurorackSpec,
    cutouts: Sequence[ResolvedCutout],
    *,
    material: str = "fr4",
    silkscreen: Sequence[mech.SilkscreenText] = (),
    rev: str | None = None,
    emit_control_labels: bool = True,
    blank_front: bool = False,
    no_gnd_pour: bool = False,
    no_qr: bool = False,
) -> Path:
    """Emit a KiCad 10 ``.kicad_pcb`` front panel via ``pcbnew``."""
    import pcbnew as pn  # type: ignore

    target = Path(out_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    is_alu = material.lower() == "aluminum"
    use_gnd_pour = (not is_alu) and (not no_gnd_pour)
    use_qr = (not is_alu) and (not no_qr)

    board = pn.NewBoard(str(target))
    ds = board.GetDesignSettings()
    thickness_mm = 2.0 if is_alu else 1.6
    if hasattr(ds, "SetBoardThickness"):
        ds.SetBoardThickness(pn.FromMM(thickness_mm))
    if is_alu and hasattr(ds, "SetCopperLayerCount"):
        # Single-sided aluminum PCB: 2 copper layers defined with strictly zero B.Cu items
        with contextlib.suppress(AttributeError, RuntimeError, TypeError, ValueError):
            ds.SetCopperLayerCount(2)

    def _pt(x: float, y: float) -> Any:
        return pn.VECTOR2I(pn.FromMM(float(x)), pn.FromMM(float(y)))

    if hasattr(ds, "SetGridOrigin"):
        ds.SetGridOrigin(_pt(0.0, 0.0))
    if hasattr(ds, "SetAuxOrigin"):
        ds.SetAuxOrigin(_pt(0.0, 0.0))

    gnd_net: Any = None
    if use_gnd_pour:
        gnd_net = board.FindNet("GND")
        if gnd_net is None:
            gnd_net = pn.NETINFO_ITEM(board, "GND")
            board.Add(gnd_net)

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
        if not is_alu:
            lset.AddLayer(pn.B_Mask)
        pad.SetLayerSet(lset)
        fp.Add(pad)
        fp.SetPosition(_pt(x, y))
        board.Add(fp)

    def _add_pth_gnd_fp(
        ref: str,
        value: str,
        fp_name: str,
        x: float,
        y: float,
        drill_mm: float,
        pad_mm: float,
    ) -> None:
        fp = pn.FOOTPRINT(board)
        fp.SetFPID(pn.LIB_ID("Eurorack", fp_name))
        fp.SetReference(ref)
        fp.SetValue(value)
        fp.SetBoardOnly(True)
        fp.SetExcludedFromBOM(True)
        fp.SetExcludedFromPosFiles(True)
        for fld in fp.GetFields():
            if fld.GetName() in ("Reference", "Value"):
                fld.SetVisible(False)

        pad = pn.PAD(fp)
        pad.SetNumber("1")
        pad.SetAttribute(pn.PAD_ATTRIB_PTH)
        pad.SetShape(pn.PAD_SHAPE_CIRCLE)
        pad.SetDrillShape(pn.PAD_DRILL_SHAPE_CIRCLE)
        pad.SetSize(pn.VECTOR2I(pn.FromMM(pad_mm), pn.FromMM(pad_mm)))
        pad.SetDrillSize(pn.VECTOR2I(pn.FromMM(drill_mm), pn.FromMM(drill_mm)))
        # Tented F.Mask, exposed B.Mask annular ring for chassis-to-bushing GND contact
        lset = pn.LSET(pn.PAD.PTHMask())
        lset.RemoveLayer(pn.F_Mask)
        pad.SetLayerSet(lset)
        if gnd_net is not None:
            pad.SetNet(gnd_net)
        fp.Add(pad)
        fp.SetPosition(_pt(x, y))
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

    # 3. Control cutouts (FR4 grounded PTH GND rings for jacks/pots/switches; NPTH for LEDs/aluminum)
    for c in cutouts:
        kind = _part_id_to_kind(c.part_id, c.footprint)
        if use_gnd_pour and _is_grounded_control(c.part_id, kind):
            pad_mm = _pth_pad_diameter_mm(c, kind)
            _add_pth_gnd_fp(
                f"H_{c.ref}",
                f"Cutout_{c.part_id}_{c.cutout_mm:.1f}mm_GND",
                f"Cutout_{c.cutout_mm:.1f}mm_PTH_GND",
                c.x,
                c.y,
                c.cutout_mm,
                pad_mm,
            )
        else:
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
        blank_front=blank_front,
    )
    for s in eff_silkscreen:
        txt = pn.PCB_TEXT(board)
        txt.SetText(s.text)
        s_layer = getattr(s, "layer", "F.SilkS")
        if _is_back_silk(s_layer):
            if is_alu:
                continue
            txt.SetLayer(pn.B_SilkS)
            if hasattr(txt, "SetMirrored"):
                txt.SetMirrored(True)
        else:
            if blank_front:
                continue
            txt.SetLayer(pn.F_SilkS)
        txt.SetPosition(_pt(s.x, s.y))
        sz = max(s.size_mm, 0.8)
        th = max(s.thickness_mm, 0.15)
        txt.SetTextSize(pn.VECTOR2I(pn.FromMM(sz), pn.FromMM(sz)))
        txt.SetTextThickness(pn.FromMM(th))
        board.Add(txt)

    # 5. FR4 rear 5x5 mm B.SilkS JLCPCB QR placeholder
    if use_qr:
        _clr, qr_x, qr_y = _place_qr_placeholder(
            es, cutouts, eff_silkscreen, use_pth_gnd=use_gnd_pour
        )
        qr_half = _QR_SIZE_MM / 2.0
        qr_rect = pn.PCB_SHAPE(board)
        qr_rect.SetShape(pn.SHAPE_T_RECT)
        qr_rect.SetLayer(pn.B_SilkS)
        qr_rect.SetStart(_pt(qr_x - qr_half, qr_y - qr_half))
        qr_rect.SetEnd(_pt(qr_x + qr_half, qr_y + qr_half))
        qr_rect.SetWidth(pn.FromMM(0.15))
        if hasattr(qr_rect, "SetFilled"):
            qr_rect.SetFilled(True)
        board.Add(qr_rect)

    # 6. FR4 solid F.Cu / B.Cu GND shield pours (0.6 mm edge pullback)
    if use_gnd_pour and gnd_net is not None:
        pb = _COPPER_EDGE_PULLBACK_MM
        for layer_id in (pn.F_Cu, pn.B_Cu):
            zone = pn.ZONE(board)
            zone.SetNet(gnd_net)
            zone.SetLayer(layer_id)
            if hasattr(zone, "SetAssignedPriority"):
                zone.SetAssignedPriority(1)
            elif hasattr(zone, "SetPriority"):
                zone.SetPriority(1)
            zone.SetLocalClearance(pn.FromMM(0.55))
            zone.SetMinThickness(pn.FromMM(0.25))
            if hasattr(pn, "ZONE_CONNECTION_FULL"):
                zone.SetPadConnection(pn.ZONE_CONNECTION_FULL)
            if hasattr(pn, "ISLAND_REMOVAL_MODE_NEVER"):
                zone.SetIslandRemovalMode(pn.ISLAND_REMOVAL_MODE_NEVER)
            outline = zone.Outline()
            outline.NewOutline()
            for zx, zy in (
                (pb, pb),
                (w - pb, pb),
                (w - pb, h - pb),
                (pb, h - pb),
            ):
                outline.Append(pn.FromMM(zx), pn.FromMM(zy))
            board.Add(zone)

    pn.SaveBoard(str(target), board)
    if use_gnd_pour:
        # KiCad 10 NewBoard() requires a SaveBoard -> LoadBoard round-trip before
        # ZONE_FILLER clears newly added NPTH pads and oblong mounting slots.
        reloaded = pn.LoadBoard(str(target))
        reloaded.BuildConnectivity()
        filler = pn.ZONE_FILLER(reloaded)
        filler.Fill(reloaded.Zones())
        reloaded.BuildConnectivity()
        pn.SaveBoard(str(target), reloaded)
    return target


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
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
    parser.add_argument(
        "--offset-x",
        type=float,
        default=0.0,
        help="Control PCB X offset in panel space (mm).",
    )
    parser.add_argument(
        "--offset-y",
        type=float,
        default=0.0,
        help="Control PCB Y offset in panel space (mm).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="Optional project-local parts JSON catalog.",
    )
    parser.add_argument(
        "--svg-out",
        type=Path,
        default=None,
        help="Output path for 1:1 ergonomic SVG preview.",
    )
    parser.add_argument(
        "--spec-md",
        type=Path,
        default=None,
        help="Output path for panel_svg_spec.md (JSON contract for eurorack-brutalist-panel).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output path for generated <name>-panel.kicad_pcb.",
    )
    parser.add_argument(
        "--blank-front",
        action="store_true",
        help="Suppress all F.SilkS items (control labels, titles, front rev) while preserving B.SilkS.",
    )
    parser.add_argument(
        "--no-gnd-pour",
        action="store_true",
        help="Opt out of FR4 F.Cu/B.Cu GND shield pours and PTH GND bushing rings (plain NPTH FR4 panel).",
    )
    parser.add_argument(
        "--no-qr",
        action="store_true",
        help="Opt out of the FR4 rear 5x5 mm B.SilkS JLCPCB QR placeholder.",
    )
    parser.add_argument(
        "--no-control-labels",
        action="store_true",
        help="Disable automatic F.SilkS control label synthesis from cutout labels.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit structured JSON summary to stdout."
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.panel_spec is None and args.control_pcb is None:
        print(
            "Error: supply either --panel-spec <panel.json> or <control_board.kicad_pcb>",
            file=sys.stderr,
        )
        return 2
    if args.svg_out is None and args.out is None and args.spec_md is None:
        print(
            "Error: supply at least one of --svg-out, --spec-md, or --out",
            file=sys.stderr,
        )
        return 2

    # If --out (.kicad_pcb) is requested and pcbnew is missing in this interpreter,
    # transparently delegate to KICAD_PYTHON while keeping --svg-out / --spec-md 100% KiCad-free!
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

    emit_control_labels = (not args.no_control_labels) and (not args.blank_front)

    if args.panel_spec is not None:
        pspec = mech.load_panel_spec(args.panel_spec)
        hp = args.hp if args.hp is not None else pspec.hp
        material = args.material if args.material is not None else pspec.material
        es = mech.hp_spec(hp)
        cutouts = resolve_controls_from_panel_spec(pspec, catalog)
        px0, py0 = pspec.pcb_origin
        pw, ph = pspec.pcb_size
        pcb_bbox: tuple[float, float, float, float] | None = (
            px0,
            py0,
            px0 + pw,
            py0 + ph,
        )
        silkscreen = resolve_silkscreen(
            es,
            material,
            pspec.silkscreen,
            rev=pspec.rev,
            cutouts=cutouts,
            emit_control_labels=emit_control_labels,
            blank_front=args.blank_front,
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
            blank_front=args.blank_front,
        )
        name = args.control_pcb.stem
        rev = None

    findings, _, _ = detect_panel_collisions(es, cutouts)

    svg_written: str | None = None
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
            blank_front=args.blank_front,
        )
        args.svg_out.parent.mkdir(parents=True, exist_ok=True)
        args.svg_out.write_text(svg_text, encoding="utf-8")
        svg_written = str(args.svg_out)

    spec_md_written: str | None = None
    if args.spec_md is not None:
        spec_md_text = build_panel_spec_md(
            es,
            cutouts,
            name=name,
            material=material,
            rev=rev,
            blank_front=args.blank_front,
            no_gnd_pour=args.no_gnd_pour,
        )
        args.spec_md.parent.mkdir(parents=True, exist_ok=True)
        args.spec_md.write_text(spec_md_text, encoding="utf-8")
        spec_md_written = str(args.spec_md)

    pcb_written: str | None = None
    if args.out is not None:
        written = generate_panel_kicad_pcb(
            args.out,
            es,
            cutouts,
            material=material,
            silkscreen=silkscreen,
            rev=rev,
            emit_control_labels=emit_control_labels,
            blank_front=args.blank_front,
            no_gnd_pour=args.no_gnd_pour,
            no_qr=args.no_qr,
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
        "spec_md": spec_md_written,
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
            print(f"  SVG:  {svg_written}")
        if spec_md_written:
            print(f"  SPEC: {spec_md_written}")
        if pcb_written:
            print(f"  PCB:  {pcb_written}")
        for col in hard_collisions:
            print(f"  [COLLISION] {col['detail']}")
        for adv in advisories:
            print(f"  [ADVISORY]  {adv['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
