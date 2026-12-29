"""3U Eurorack mechanical, electrical, alignment, and front-panel linter.

Python 3.9+ stdlib-only. Runs directly on KiCad 10 S-expression ``.kicad_pcb`` files
(zero ``pcbnew`` dependency) under both system ``python3`` and ``KICAD_PYTHON``.

Hard errors (exit non-zero):
  EU-001  Control PCB height exceeds 110.0 mm
  EU-002  Control PCB width exceeds HP envelope (panel_width - 0.6 mm)
  EU-003  Rail clearance < 9.0 mm (top/bottom 3U rail keepout intrusion)
  EU-004  Doepfer power header pinout mismatch (-12V pins 1-2, GND 3-8, +12V 9-10)
  EU-005  Missing -12V / RED silkscreen indicator near power header
  EU-006  Panel cutout misalignment > 0.05 mm vs. control PCB Mechanical Anchors
  EU-007  Aluminum panel violation (PTH pad, B.Cu copper, B.SilkS, or thickness != 2.0 mm)
  EU-008  Physical cutout/nut overlap or panel-edge/mounting-slot encroachment

Warnings (non-fatal unless ``--strict``):
  EU-W01  Missing reverse-polarity protection on +12V / -12V rails
  EU-W02  Missing bulk electrolytic decoupling (>= 10 uF) on +12V / -12V rails
  EU-W03  Output jack missing ~1 kOhm (470..2200 Ohm) series protection resistor
  EU-W04  Tight control spacing (< 9.5 mm jack pitch or overlapping knob rings)
  EU-W05  Pure-analog 2L EMC suppressions used on a board with MCU/switching/clock nets
  SILK-REV Missing silkscreen revision label (e.g. 'Rev 1.0' on F.SilkS or B.SilkS)
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _hw_path  # noqa: F401
import eurorack_mech as mech
from kicad_hw import sexp

CUTOUT_ALIGNMENT_TOL_MM = 0.05
JACK_MIN_PITCH_MM = 9.5
POWER_SILK_SEARCH_RADIUS_MM = 25.0

_ANALOG_2L_SUPPRESSIONS = {"IO-001", "GP-001", "RP-001"}
RPP_REF_RE = re.compile(r"^(?:D|VD|CR|Q|F|PTC)\d")
SERIES_PWR_REF_RE = re.compile(r"^(?:D|VD|CR|Q|F|PTC|FB|L)\d")
_REV_LABEL_RE = re.compile(r"\b(rev\.?\s*[a-z0-9]+|v\d+\.\d+)\b", re.IGNORECASE)
_DIGITAL_NET_RE = re.compile(
    r"(?:^|[_\-/])(CLK|CLOCK|SCK|SCLK|MCLK|BCLK|LRCLK|MOSI|MISO|SPI|I2C|SDA|SCL|UART|TXD|RXD|USB|D\+|D\-|PWM|XTAL|OSC|SWDIO|SWCLK|NRST|SW_NODE)(?:$|[_\-/0-9])",
    re.IGNORECASE,
)
_DIGITAL_PART_RE = re.compile(
    r"(STM32|RP2040|ESP32|ATMEGA|ATTINY|SAMD|TEENSY|DAISY|MCU|CRYSTAL|XTAL|LM2596|MP1584|TPS54|TPS62|BUCK|BOOST)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LintFinding:
    code: str
    severity: str  # "error" or "warning"
    message: str
    refs: list[str]


def _extract_edge_bbox(root: list[Any]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for tag in ("gr_line", "gr_rect", "gr_arc"):
        for node in sexp.find_all(root, tag):
            if sexp.atom(node, "layer") != "Edge.Cuts":
                continue
            for pt_tag in ("start", "end", "mid"):
                pt = sexp.find_first(node, pt_tag)
                if pt is not None and len(pt) >= 3:
                    xs.append(float(pt[1]))
                    ys.append(float(pt[2]))
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _fp_ref_and_val(fp_node: list[Any]) -> tuple[str, str]:
    ref = sexp.get_prop(fp_node, "Reference") or ""
    val = sexp.get_prop(fp_node, "Value") or ""
    if not ref or not val:
        for ftxt in sexp.find_all(fp_node, "fp_text"):
            if len(ftxt) >= 3:
                kind = str(ftxt[1])
                if kind == "reference" and not ref:
                    ref = str(ftxt[2])
                elif kind == "value" and not val:
                    val = str(ftxt[2])
    return ref, val


def _fp_pos(fp_node: list[Any]) -> tuple[float, float, float, str]:
    at = sexp.find_first(fp_node, "at")
    x = float(at[1]) if at is not None and len(at) >= 3 else 0.0
    y = float(at[2]) if at is not None and len(at) >= 3 else 0.0
    rot = float(at[3]) if at is not None and len(at) >= 4 else 0.0
    layer = sexp.atom(fp_node, "layer", "F.Cu") or "F.Cu"
    return x, y, rot, layer


def _extract_net_name(net_node: list[Any] | None) -> str:
    """Extract net name from KiCad 5-9 ``(net <id> "<name>")`` or KiCad 10 ``(net "<name>")``."""
    if net_node is None:
        return ""
    if len(net_node) >= 3:
        return str(net_node[2])
    if len(net_node) == 2:
        return str(net_node[1])
    return ""


def _pad_net_name(pad_node: list[Any]) -> str:
    return _extract_net_name(sexp.find_first(pad_node, "net"))


def _parse_ohms(value: str) -> float | None:
    s = value.strip().upper().replace("OHM", "").replace("Ω", "").strip()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([RKM])?(\d+)?$", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or ""
    frac = m.group(3)
    if frac and unit:
        num = float(f"{int(num)}.{frac}")
    mult = {"": 1.0, "R": 1.0, "K": 1e3, "M": 1e6}.get(unit, 1.0)
    return num * mult


def _parse_farads(value: str) -> float | None:
    s = value.strip().replace("µ", "u").replace("μ", "u")
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([pnuµm]?)[fF]?", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2).lower()
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}.get(unit, 1.0)
    return num * mult


def _is_power_header(fp_id: str, ref: str, val: str, pad_nums: set[str]) -> bool:
    fp_l = fp_id.lower()
    ref_l = ref.lower()
    val_l = val.lower()
    if any(k in fp_l for k in ("2x05", "2x08", "eurorack_power", "doepfer")):
        return True
    return bool(
        ("pwr" in ref_l or "power" in val_l)
        and {"1", "2", "9", "10"}.issubset(pad_nums)
    )


def _is_neg12_net(name: str) -> bool:
    u = name.upper().lstrip("/")
    return "-12" in u or "VEE" in u or "NEG12" in u or "N12V" in u


def _is_pos12_net(name: str) -> bool:
    u = name.upper().lstrip("/")
    return ("+12" in u or "VCC" in u or "POS12" in u or "P12V" in u) and "-12" not in u


def _is_gnd_net(name: str) -> bool:
    u = name.upper().lstrip("/")
    return u in ("GND", "AGND", "DGND", "0V", "PGND") or "GND" in u


def _reaches_rail_via_series_rpp(
    start_net: str,
    matcher: Any,
    series_rpp_by_net: dict[str, list[tuple[str, set[str]]]],
    max_hops: int = 2,
) -> bool:
    """Return True if *start_net* matches *matcher* directly or within *max_hops* series RPP/filter components.

    Never traverses through a ``GND`` net as an intermediate node so 3-pin MOSFETs
    with their gate on ``GND`` cannot bridge across unrelated rails.
    """
    if not start_net:
        return False
    if matcher(start_net):
        return True
    if _is_gnd_net(start_net):
        return False
    visited: set[str] = {start_net}
    queue: deque[tuple[str, int]] = deque([(start_net, 0)])
    while queue:
        cur_net, depth = queue.popleft()
        if depth >= max_hops:
            continue
        for _ref, comp_nets in series_rpp_by_net.get(cur_net, ()):
            for nxt in comp_nets:
                if not nxt or nxt in visited:
                    continue
                if matcher(nxt):
                    return True
                if _is_gnd_net(nxt):
                    continue
                visited.add(nxt)
                queue.append((nxt, depth + 1))
    return False


def _extract_panel_cutouts(
    panel_root: list[Any],
) -> list[tuple[str, float, float, float]]:
    """Return list of (ref, x, y, drill_mm) for circular panel cutouts (NPTH and FR4 PTH GND)."""
    holes: list[tuple[str, float, float, float]] = []
    for fp_node in sexp.find_all(panel_root, "footprint"):
        fx, fy, frot, flayer = _fp_pos(fp_node)
        ref, _ = _fp_ref_and_val(fp_node)
        side = "B" if flayer.startswith("B.") else "F"
        for pad in sexp.find_all(fp_node, "pad"):
            if len(pad) < 4:
                continue
            pad_type = str(pad[2])
            if pad_type not in ("np_thru_hole", "thru_hole"):
                continue
            drill = sexp.find_first(pad, "drill")
            if drill is None or len(drill) < 2:
                continue
            # Skip oval M3 mounting slots
            if str(drill[1]) == "oval":
                continue
            diam = sexp.as_float(drill[1], 0.0) or 0.0
            pat = sexp.find_first(pad, "at")
            px = float(pat[1]) if pat is not None and len(pat) >= 3 else 0.0
            py = float(pat[2]) if pat is not None and len(pat) >= 3 else 0.0
            wx, wy = mech.anchor_from_footprint_origin(
                fx, fy, (px, py), rot_deg=frot, side=side
            )
            holes.append((ref, wx, wy, diam))
    return holes


def lint_eurorack(
    pcb_path: Path | str,
    *,
    hp: int | None = None,
    material: str | None = None,
    panel_path: Path | str | None = None,
    panel_spec_path: Path | str | None = None,
    offset_x: float | None = None,
    offset_y: float | None = None,
    extra_catalog: Path | str | None = None,
    kicad_happy_config: Path | str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Run all Eurorack mechanical, electrical, alignment, and material checks."""
    pcb = Path(pcb_path).resolve()
    root = sexp.load_file(pcb)
    catalog = mech.load_catalog(extra_catalog=extra_catalog)

    pspec: mech.PanelSpec | None = None
    if panel_spec_path is not None:
        pspec = mech.load_panel_spec(panel_spec_path)
        if hp is None:
            hp = pspec.hp
        if offset_x is None:
            offset_x = pspec.pcb_origin[0]
        if offset_y is None:
            offset_y = pspec.pcb_origin[1]

    eff_ox = 0.0 if offset_x is None else offset_x
    eff_oy = 0.0 if offset_y is None else offset_y

    es = mech.hp_spec(hp) if hp is not None else None
    bbox = _extract_edge_bbox(root)
    is_panel_board = material is not None or (
        bbox is not None and abs((bbox[3] - bbox[1]) - mech.PANEL_HEIGHT_MM) <= 0.5
    )

    findings: list[LintFinding] = []

    def add_error(code: str, message: str, refs: list[str] | None = None) -> None:
        findings.append(
            LintFinding(code=code, severity="error", message=message, refs=refs or [])
        )

    def add_warn(code: str, message: str, refs: list[str] | None = None) -> None:
        sev = "error" if strict else "warning"
        findings.append(
            LintFinding(code=code, severity=sev, message=message, refs=refs or [])
        )

    # ------------------------------------------------------------------
    # 1. Board dimensions & rail clearance (EU-001, EU-002, EU-003)
    # ------------------------------------------------------------------
    if bbox is not None:
        bx0, by0, bx1, by1 = bbox
        bw = round(bx1 - bx0, 3)
        bh = round(by1 - by0, 3)

        if not is_panel_board:
            if bh > mech.PCB_MAX_HEIGHT_MM + 1e-3:
                add_error(
                    "EU-001",
                    f"Control PCB height {bh:.2f} mm exceeds 3U maximum ({mech.PCB_MAX_HEIGHT_MM:.1f} mm)",
                )
            if es is not None and bw > es.pcb_max_width_mm + 1e-3:
                add_error(
                    "EU-002",
                    f"Control PCB width {bw:.2f} mm exceeds {es.hp}HP envelope ({es.pcb_max_width_mm:.2f} mm)",
                )
            if offset_y is not None:
                top_y = by0 + eff_oy
                bot_y = by1 + eff_oy
                if top_y < mech.RAIL_CLEARANCE_MM - 1e-3:
                    add_error(
                        "EU-003",
                        f"Control PCB top edge at y={top_y:.2f} mm intrudes into <{mech.RAIL_CLEARANCE_MM:.1f} mm top rail zone",
                    )
                if bot_y > mech.PANEL_HEIGHT_MM - mech.RAIL_CLEARANCE_MM + 1e-3:
                    add_error(
                        "EU-003",
                        f"Control PCB bottom edge at y={bot_y:.2f} mm intrudes into <{mech.RAIL_CLEARANCE_MM:.1f} mm bottom rail zone",
                    )
        else:
            # Panel PCB: verify panel cutouts/nuts don't intrude into rails, edges, slots, or each other
            nut_by_ref: dict[str, float] = {}
            if pspec is not None:
                for ctrl in pspec.controls:
                    ent = catalog.get(ctrl.part_id)
                    if ent is not None:
                        nut_by_ref[ctrl.ref] = ent.nut_od_mm
                        nut_by_ref[f"H_{ctrl.ref}"] = ent.nut_od_mm

            panel_cutouts = _extract_panel_cutouts(root)
            slot_half_seg = 0.0
            slot_r = 0.0
            if es is not None:
                sw, sh = es.mounting_slot_size_mm
                slot_half_seg = max(0.0, (sw - sh) / 2.0)
                slot_r = sh / 2.0

            for idx_a, (ref, hx, hy, diam) in enumerate(panel_cutouts):
                r_phys = max(diam, nut_by_ref.get(ref, 0.0)) / 2.0
                if hy - r_phys < mech.RAIL_CLEARANCE_MM - 1e-3:
                    add_error(
                        "EU-003",
                        f"Panel cutout {ref} reaches y={hy - r_phys:.2f} mm (<{mech.RAIL_CLEARANCE_MM:.1f} mm top rail zone)",
                        [ref],
                    )
                if hy + r_phys > mech.PANEL_HEIGHT_MM - mech.RAIL_CLEARANCE_MM + 1e-3:
                    add_error(
                        "EU-003",
                        f"Panel cutout {ref} reaches y={hy + r_phys:.2f} mm (>{mech.PANEL_HEIGHT_MM - mech.RAIL_CLEARANCE_MM:.1f} mm bottom rail zone)",
                        [ref],
                    )
                if hx - r_phys < bx0 - 1e-3 or hx + r_phys > bx1 + 1e-3:
                    add_error(
                        "EU-008",
                        f"Panel cutout/nut {ref} encroaches on panel horizontal bounds [{bx0:.2f}, {bx1:.2f}] mm",
                        [ref],
                    )
                if es is not None:
                    for sx, sy in es.mounting_slots_mm:
                        dx_slot = max(abs(hx - sx) - slot_half_seg, 0.0)
                        if math.hypot(dx_slot, hy - sy) < r_phys + slot_r - 1e-3:
                            add_error(
                                "EU-008",
                                f"Panel cutout/nut {ref} encroaches on M3 mounting slot at ({sx:.2f}, {sy:.2f}) mm",
                                [ref],
                            )
                            break
                for ref_b, hxb, hyb, diamb in panel_cutouts[idx_a + 1 :]:
                    r_phys_b = max(diamb, nut_by_ref.get(ref_b, 0.0)) / 2.0
                    dist = math.hypot(hx - hxb, hy - hyb)
                    if dist < (r_phys + r_phys_b) - 1e-3:
                        add_error(
                            "EU-008",
                            f"Panel cutouts/nuts {ref} and {ref_b} overlap ({dist:.2f} mm < {r_phys + r_phys_b:.2f} mm)",
                            [ref, ref_b],
                        )

    # ------------------------------------------------------------------
    # 2. Aluminum panel rules (EU-007)
    # ------------------------------------------------------------------
    if material == "aluminum":
        gen = sexp.find_first(root, "general")
        if gen is not None:
            th = sexp.as_float(sexp.atom(gen, "thickness"))
            if th is not None and abs(th - 2.0) > 0.05:
                add_error(
                    "EU-007",
                    f"Aluminum panel thickness is {th:.2f} mm; must be 2.0 mm",
                )

        # Zero PTH pads and zero B.Cu pads
        for fp_node in sexp.find_all(root, "footprint"):
            ref, _ = _fp_ref_and_val(fp_node)
            for pad in sexp.find_all(fp_node, "pad"):
                if len(pad) < 4:
                    continue
                ptype = str(pad[2])
                if ptype == "thru_hole":
                    add_error(
                        "EU-007",
                        f"Aluminum panel footprint {ref} contains plated through-hole (PTH) pad; aluminum panels must be strictly NPTH",
                        [ref],
                    )
                layers_node = sexp.find_first(pad, "layers")
                if layers_node is not None:
                    pl = [str(x) for x in layers_node[1:]]
                    if any(x in ("B.Cu", "*.Cu") for x in pl):
                        add_error(
                            "EU-007",
                            f"Aluminum panel footprint {ref} pad references B.Cu; aluminum panels are single-sided (F.Cu only)",
                            [ref],
                        )

        # Zero B.Cu segments/vias/zones and zero B.SilkS text
        for seg in sexp.find_all(root, "segment") + sexp.find_all(root, "arc"):
            if sexp.atom(seg, "layer") == "B.Cu":
                add_error(
                    "EU-007",
                    "Aluminum panel contains B.Cu copper track; must be single-sided",
                )
                break
        if sexp.find_all(root, "via"):
            add_error(
                "EU-007",
                "Aluminum panel contains plated via(s); aluminum panels must be strictly NPTH",
            )
        for zone in sexp.find_all(root, "zone"):
            lyr = sexp.atom(zone, "layer", "") or ""
            lyrs_node = sexp.find_first(zone, "layers")
            lyrs = [str(x) for x in lyrs_node[1:]] if lyrs_node else [lyr]
            if any(x in ("B.Cu", "*.Cu") for x in lyrs):
                add_error(
                    "EU-007",
                    "Aluminum panel contains B.Cu copper zone; must be single-sided",
                )
                break
        for txt in sexp.find_all(root, "gr_text"):
            if sexp.atom(txt, "layer") in ("B.SilkS", "B.Silkscreen"):
                add_error(
                    "EU-007",
                    "Aluminum panel contains B.SilkS text; aluminum panels are single-sided (F.SilkS only)",
                )
                break

    # ------------------------------------------------------------------
    # 3. Inspect footprints on board (power header, controls, passives)
    # ------------------------------------------------------------------
    fp_lookup: dict[str, mech.PartCatalogEntry] = {}
    for entry in catalog.values():
        fp_lookup[entry.footprint] = entry
        if ":" in entry.footprint:
            fp_lookup[entry.footprint.split(":", 1)[1]] = entry

    # Collect all silkscreen text (gr_text + fp_text) with positions
    silk_texts: list[tuple[str, float, float]] = []
    for gr_txt in sexp.find_all(root, "gr_text"):
        lyr = sexp.atom(gr_txt, "layer", "") or ""
        if (
            lyr in ("F.SilkS", "B.SilkS", "F.Silkscreen", "B.Silkscreen")
            and len(gr_txt) >= 2
        ):
            at = sexp.find_first(gr_txt, "at")
            tx = float(at[1]) if at is not None and len(at) >= 3 else 0.0
            ty = float(at[2]) if at is not None and len(at) >= 3 else 0.0
            silk_texts.append((str(gr_txt[1]), tx, ty))

    power_headers: list[tuple[str, float, float, dict[str, str]]] = []
    control_anchors: list[tuple[str, mech.PartCatalogEntry, float, float]] = []
    jacks: list[tuple[str, float, float, str]] = []
    resistors_by_net: dict[str, list[tuple[str, float | None]]] = {}
    series_rpp_by_net: dict[str, list[tuple[str, set[str]]]] = {}
    has_reverse_polarity_protection = False
    has_bulk_pos12 = False
    has_bulk_neg12 = False
    digital_hits: list[str] = []

    for fp_node in sexp.find_all(root, "footprint"):
        if len(fp_node) < 2:
            continue
        fp_id = str(fp_node[1])
        ref, val = _fp_ref_and_val(fp_node)
        fx, fy, frot, flayer = _fp_pos(fp_node)
        side = "B" if flayer.startswith("B.") else "F"

        # Collect footprint silkscreen text
        for ftxt in sexp.find_all(fp_node, "fp_text"):
            lyr = sexp.atom(ftxt, "layer", "") or ""
            if (
                lyr in ("F.SilkS", "B.SilkS", "F.Silkscreen", "B.Silkscreen")
                and len(ftxt) >= 3
            ):
                silk_texts.append((str(ftxt[2]), fx, fy))

        pad_nets: dict[str, str] = {}
        net_set: set[str] = set()
        for pad in sexp.find_all(fp_node, "pad"):
            if len(pad) < 2:
                continue
            pnum = str(pad[1])
            nname = _pad_net_name(pad)
            if pnum:
                pad_nets[pnum] = nname
            if nname:
                net_set.add(nname)

        # Digital/MCU/switching component heuristic
        if _DIGITAL_PART_RE.search(val) or _DIGITAL_PART_RE.search(fp_id):
            digital_hits.append(f"{ref} ({val or fp_id})")

        # Power header detection
        if _is_power_header(fp_id, ref, val, set(pad_nets.keys())):
            power_headers.append((ref, fx, fy, pad_nets))

        # Catalog Mechanical Anchor matching
        entry = fp_lookup.get(fp_id)
        if entry is None and ":" in fp_id:
            entry = fp_lookup.get(fp_id.split(":", 1)[1])
        if entry is not None and entry.panel_cutout_mm > 0.0:
            ax, ay = mech.anchor_from_footprint_origin(
                fx, fy, entry.anchor_offset_mm, rot_deg=frot, side=side
            )
            control_anchors.append((ref, entry, ax, ay))
            if "jack" in entry.footprint.lower() or entry.id == "WQP-PJ398SM":
                tip_net = pad_nets.get("T") or pad_nets.get("1") or ""
                jacks.append((ref, ax, ay, tip_net))

        # Resistors (for EU-W03 output jack series protection check)
        if ref.upper().startswith("R") and not ref.upper().startswith("RV"):
            ohms = _parse_ohms(val)
            for n in net_set:
                resistors_by_net.setdefault(n, []).append((ref, ohms))

        # Reverse-polarity protection (strict RPP regex on +12V or -12V; excludes FB*/FID*/L*)
        ref_u = ref.upper()
        if RPP_REF_RE.match(ref_u) and any(
            _is_pos12_net(n) or _is_neg12_net(n) for n in net_set
        ):
            has_reverse_polarity_protection = True

        # Single-pass series RPP / EMI-filter adjacency for EU-004 power-header traversal
        if SERIES_PWR_REF_RE.match(ref_u) and len(net_set) >= 2:
            net_copy = set(net_set)
            for n in net_copy:
                series_rpp_by_net.setdefault(n, []).append((ref, net_copy))

        # Bulk decoupling caps >= 10 uF on +12V / -12V
        if ref.upper().startswith("C"):
            farads = _parse_farads(val)
            if farads is not None and farads >= 9.5e-6:
                if any(_is_pos12_net(n) for n in net_set):
                    has_bulk_pos12 = True
                if any(_is_neg12_net(n) for n in net_set):
                    has_bulk_neg12 = True

    # ------------------------------------------------------------------
    # 4. Doepfer power header pinout (EU-004) & -12V/RED silkscreen (EU-005)
    # ------------------------------------------------------------------
    for ref, px, py, pad_nets in power_headers:
        bad_pins: list[str] = []
        for p in ("1", "2"):
            n = pad_nets.get(p, "")
            if not _reaches_rail_via_series_rpp(n, _is_neg12_net, series_rpp_by_net):
                bad_pins.append(f"pin {p}={n or 'UNCONNECTED'} (expected -12V)")
        for p in ("3", "4", "5", "6", "7", "8"):
            n = pad_nets.get(p, "")
            if n and not _is_gnd_net(n):
                bad_pins.append(f"pin {p}={n} (expected GND)")
        for p in ("9", "10"):
            n = pad_nets.get(p, "")
            if not _reaches_rail_via_series_rpp(n, _is_pos12_net, series_rpp_by_net):
                bad_pins.append(f"pin {p}={n or 'UNCONNECTED'} (expected +12V)")
        if bad_pins:
            add_error(
                "EU-004",
                f"Doepfer power header {ref} pinout mismatch: " + "; ".join(bad_pins),
                [ref],
            )

        # Check for -12V / RED silkscreen near power header
        has_red_mark = False
        for txt, tx, ty in silk_texts:
            if math.hypot(tx - px, ty - py) <= POWER_SILK_SEARCH_RADIUS_MM:
                u = txt.upper()
                if "-12V" in u or "RED" in u or "STRIPE" in u:
                    has_red_mark = True
                    break
        if not has_red_mark:
            add_error(
                "EU-005",
                f"Power header {ref} is missing '-12V' or 'RED' stripe silkscreen indicator within {POWER_SILK_SEARCH_RADIUS_MM:.0f} mm",
                [ref],
            )

    # ------------------------------------------------------------------
    # 5. Panel cutout alignment check (EU-006)
    # ------------------------------------------------------------------
    if panel_path is not None:
        panel_root = sexp.load_file(panel_path)
        panel_holes = _extract_panel_cutouts(panel_root)
        for ref, entry, ax, ay in control_anchors:
            exp_x = ax + eff_ox
            exp_y = ay + eff_oy
            best_d = float("inf")
            best_hole: tuple[str, float, float, float] | None = None
            for h in panel_holes:
                d = math.hypot(h[1] - exp_x, h[2] - exp_y)
                if d < best_d:
                    best_d = d
                    best_hole = h
            if best_hole is None or best_d > CUTOUT_ALIGNMENT_TOL_MM + 1e-6:
                detail = (
                    f"nearest cutout {best_hole[0]} is {best_d:.3f} mm off"
                    if best_hole is not None
                    else "no circular cutouts found on panel"
                )
                add_error(
                    "EU-006",
                    f"Control {ref} ({entry.id}) Mechanical Anchor at panel ({exp_x:.2f}, {exp_y:.2f}) mm "
                    f"exceeds {CUTOUT_ALIGNMENT_TOL_MM:.2f} mm alignment tolerance ({detail})",
                    [ref],
                )

    # ------------------------------------------------------------------
    # 6. Warnings (EU-W01 .. EU-W05)
    # ------------------------------------------------------------------
    if power_headers:
        if not has_reverse_polarity_protection:
            add_warn(
                "EU-W01",
                "No reverse-polarity protection diode/MOSFET/fuse detected on +12V/-12V rails",
                [h[0] for h in power_headers],
            )
        if not (has_bulk_pos12 and has_bulk_neg12):
            missing = []
            if not has_bulk_pos12:
                missing.append("+12V")
            if not has_bulk_neg12:
                missing.append("-12V")
            add_warn(
                "EU-W02",
                f"Missing bulk electrolytic decoupling (>=10 uF) on {', '.join(missing)}",
                [h[0] for h in power_headers],
            )

    # EU-W03: Output jacks lacking ~1 kOhm series protection resistor
    for ref, _jx, _jy, tip_net in jacks:
        is_output = "OUT" in ref.upper() or "OUT" in tip_net.upper()
        if not is_output or not tip_net:
            continue
        connected_rs = resistors_by_net.get(tip_net, [])
        has_1k = any(
            ohms is not None and 470.0 <= ohms <= 2200.0 for _, ohms in connected_rs
        )
        if not has_1k:
            add_warn(
                "EU-W03",
                f"Output jack {ref} (net {tip_net!r}) lacks a ~1 kOhm (470..2.2 kOhm) series output protection resistor",
                [ref],
            )

    # EU-008 (hard physical cutout/nut overlap) & EU-W04 (advisory <9.5 mm jack pitch / knob rings)
    knob_od_overrides: dict[str, float] = {}
    if pspec is not None:
        for ctrl in pspec.controls:
            if ctrl.knob_od_mm is not None:
                knob_od_overrides[ctrl.ref] = ctrl.knob_od_mm

    for i, (ref_a, ent_a, ax, ay) in enumerate(control_anchors):
        r_phys_a = max(ent_a.nut_od_mm, ent_a.panel_cutout_mm) / 2.0
        knob_a = knob_od_overrides.get(ref_a, ent_a.default_knob_od_mm)
        ra = max(knob_a, ent_a.nut_od_mm, ent_a.panel_cutout_mm) / 2.0
        for ref_b, ent_b, bx, by in control_anchors[i + 1 :]:
            r_phys_b = max(ent_b.nut_od_mm, ent_b.panel_cutout_mm) / 2.0
            knob_b = knob_od_overrides.get(ref_b, ent_b.default_knob_od_mm)
            rb = max(knob_b, ent_b.nut_od_mm, ent_b.panel_cutout_mm) / 2.0
            dist = math.hypot(ax - bx, ay - by)
            if dist < (r_phys_a + r_phys_b) - 1e-6:
                add_error(
                    "EU-008",
                    f"Controls {ref_a} and {ref_b} physical cutouts/nuts overlap ({dist:.2f} mm < {r_phys_a + r_phys_b:.2f} mm)",
                    [ref_a, ref_b],
                )
                continue
            both_jacks = (
                "jack" in ent_a.footprint.lower() or ent_a.id == "WQP-PJ398SM"
            ) and ("jack" in ent_b.footprint.lower() or ent_b.id == "WQP-PJ398SM")
            if both_jacks and dist < JACK_MIN_PITCH_MM - 1e-6:
                add_warn(
                    "EU-W04",
                    f"Jacks {ref_a} and {ref_b} are {dist:.2f} mm apart (< {JACK_MIN_PITCH_MM:.1f} mm minimum jack pitch)",
                    [ref_a, ref_b],
                )
            elif dist < (ra + rb) - 1e-6:
                add_warn(
                    "EU-W04",
                    f"Controls {ref_a} and {ref_b} knob/patch clearance rings overlap ({dist:.2f} mm < {ra + rb:.2f} mm)",
                    [ref_a, ref_b],
                )

    # EU-W05: Analog-2L EMC suppressions used on a board with MCU/switching/clock nets
    cfg_path: Path | None = None
    if kicad_happy_config is not None:
        cfg_path = Path(kicad_happy_config)
    else:
        cand = pcb.parent / ".kicad-happy.json"
        if cand.is_file():
            cfg_path = cand

    if cfg_path is not None and cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        sup_ids = {
            str(s.get("rule_id", ""))
            for s in cfg.get("suppressions", [])
            if isinstance(s, dict)
        }
        if sup_ids.intersection(_ANALOG_2L_SUPPRESSIONS):
            for net_node in sexp.find_all(root, "net"):
                nname = _extract_net_name(net_node)
                if nname and _DIGITAL_NET_RE.search(nname):
                    digital_hits.append(f"net:{nname}")
            if digital_hits:
                add_warn(
                    "EU-W05",
                    "Pure-analog <20 kHz EMC suppressions (IO-001/GP-001/RP-001) are configured in "
                    f"{cfg_path.name}, but digital/clock/switching signals were detected: "
                    + ", ".join(sorted(set(digital_hits))[:6]),
                )

    # SILK-REV: Silkscreen revision label parity with Fab Gate (pcb_dfm_lint.py)
    has_rev_label = False
    for gr_txt in sexp.find_all(root, "gr_text"):
        lyr = sexp.atom(gr_txt, "layer", "") or ""
        if (
            lyr in ("F.SilkS", "B.SilkS", "F.Silkscreen", "B.Silkscreen")
            and len(gr_txt) >= 2
            and _REV_LABEL_RE.search(str(gr_txt[1]))
        ):
            has_rev_label = True
            break
    if not has_rev_label:
        add_warn(
            "SILK-REV",
            "Missing silkscreen revision label (e.g. 'Rev 1.0' on F.SilkS or B.SilkS)",
        )

    errors = [
        {"code": f.code, "severity": f.severity, "message": f.message, "refs": f.refs}
        for f in findings
        if f.severity == "error"
    ]
    warnings = [
        {"code": f.code, "severity": f.severity, "message": f.message, "refs": f.refs}
        for f in findings
        if f.severity == "warning"
    ]
    return {
        "board": str(pcb),
        "hp": hp,
        "material": material,
        "ok": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Lint 3U Eurorack control PCBs and front panels against Doepfer standards."
    )
    parser.add_argument(
        "pcb", type=Path, help="Target control or panel .kicad_pcb file."
    )
    parser.add_argument("--hp", type=int, default=None, help="Module HP width.")
    parser.add_argument(
        "--material",
        choices=("fr4", "aluminum"),
        default=None,
        help="Panel material when linting a front panel.",
    )
    parser.add_argument(
        "--panel",
        type=Path,
        default=None,
        help="Companion front-panel .kicad_pcb for cutout alignment verification (<=0.05 mm).",
    )
    parser.add_argument(
        "--panel-spec",
        type=Path,
        default=None,
        help="Optional panel.json supplying hp and pcb_origin.",
    )
    parser.add_argument(
        "--offset-x",
        type=float,
        default=None,
        help="Control PCB X offset in panel space (mm).",
    )
    parser.add_argument(
        "--offset-y",
        type=float,
        default=None,
        help="Control PCB Y offset in panel space (mm).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="Optional project-local parts JSON catalog.",
    )
    parser.add_argument(
        "--kicad-happy-config",
        type=Path,
        default=None,
        help="Path to .kicad-happy.json for analog-2L EMC suppression advisory check.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as non-zero exit failures.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit JSON report to stdout."
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    report = lint_eurorack(
        args.pcb,
        hp=args.hp,
        material=args.material,
        panel_path=args.panel,
        panel_spec_path=args.panel_spec,
        offset_x=args.offset_x,
        offset_y=args.offset_y,
        extra_catalog=args.catalog,
        kicad_happy_config=args.kicad_happy_config,
        strict=args.strict,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Eurorack lint: {report['error_count']} error(s), {report['warning_count']} warning(s)"
        )
        for item in report["errors"]:
            print(f"  [ERROR] {item['code']}: {item['message']}")
        for item in report["warnings"]:
            print(f"  [WARN]  {item['code']}: {item['message']}")

    if report["error_count"] > 0:
        return 1
    if args.strict and report["warning_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
