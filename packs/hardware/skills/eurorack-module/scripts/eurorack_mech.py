"""3U Eurorack mechanical specifications, Mechanical Anchor catalog, and placement helper.

Python 3.9+ stdlib-only. Pure-Python helpers (``hp_spec``, ``load_catalog``,
``load_panel_spec``, anchor coordinate transforms) run under both system ``python3``
and ``KICAD_PYTHON``. ``--verify-catalog`` validates all catalog footprints against
local KiCad 10 ``pcbnew`` (transparently delegating to ``KICAD_PYTHON`` if invoked
under system ``python3``).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _hw_path  # noqa: F401
from kicad_hw import toolchain

SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG_PATH = SKILL_DIR / "references" / "eurorack_parts.json"

PANEL_HEIGHT_MM = 128.5
PCB_MAX_HEIGHT_MM = 110.0
RAIL_CLEARANCE_MM = 9.0
PCB_WIDTH_MARGIN_MM = 0.6
MOUNTING_SLOT_WIDTH_MM = 5.5
MOUNTING_SLOT_HEIGHT_MM = 3.2
MOUNTING_SLOT_EDGE_Y_MM = 3.0
MOUNTING_SLOT_LEFT_X_MM = 7.5
HP_PITCH_MM = 5.08

# Standard Doepfer A-100 nominal panel widths (mm)
DOEPFER_HP_WIDTHS_MM: dict[int, float] = {
    2: 9.80,
    4: 20.00,
    6: 30.00,
    8: 40.30,
    10: 50.50,
    12: 60.60,
    14: 70.80,
    16: 80.90,
    18: 91.30,
    20: 101.30,
    24: 121.62,
    28: 141.90,
    32: 162.26,
    42: 213.00,
}


@dataclass(frozen=True)
class EurorackSpec:
    """Doepfer A-100 3U mechanical envelope and M3 mounting slot coordinates."""

    hp: int
    panel_width_mm: float
    panel_height_mm: float
    pcb_max_width_mm: float
    pcb_max_height_mm: float
    rail_clearance_mm: float
    mounting_slot_size_mm: tuple[float, float]
    mounting_slots_mm: list[tuple[float, float]]


@dataclass(frozen=True)
class PartCatalogEntry:
    """A verified Eurorack Mechanical Anchor part definition."""

    id: str
    footprint: str
    anchor_offset_mm: tuple[float, float]
    panel_cutout_mm: float
    nut_od_mm: float
    default_knob_od_mm: float
    min_pitch_mm: float
    mount_side: str
    verified_kicad_version: str
    back_pad_mm: float = 0.0


@dataclass(frozen=True)
class PanelControl:
    """A single panel-space control entry from ``panel.json``."""

    ref: str
    part_id: str
    x: float
    y: float
    rot: float = 0.0
    side: str | None = None
    label: str = ""
    knob_od_mm: float | None = None
    cutout_mm: float | None = None


@dataclass(frozen=True)
class SilkscreenText:
    """A panel silkscreen label entry from ``panel.json``."""

    text: str
    x: float
    y: float
    size_mm: float = 1.5
    thickness_mm: float = 0.15
    layer: str = "F.SilkS"


@dataclass(frozen=True)
class PanelSpec:
    """Parsed ``panel.json`` specification driving SVG preview, PCB layout, and panel generation."""

    name: str
    hp: int
    material: str
    pcb_origin: tuple[float, float]
    pcb_size: tuple[float, float]
    controls: list[PanelControl] = field(default_factory=list)
    silkscreen: list[SilkscreenText] = field(default_factory=list)
    rev: str | None = None

    @property
    def spec(self) -> EurorackSpec:
        return hp_spec(self.hp)

    def panel_to_pcb(self, panel_x: float, panel_y: float) -> tuple[float, float]:
        """Convert panel-space coordinates to control-PCB coordinates."""
        return (
            round(panel_x - self.pcb_origin[0], 4),
            round(panel_y - self.pcb_origin[1], 4),
        )

    def pcb_to_panel(self, pcb_x: float, pcb_y: float) -> tuple[float, float]:
        """Convert control-PCB coordinates to panel-space coordinates."""
        return (
            round(pcb_x + self.pcb_origin[0], 4),
            round(pcb_y + self.pcb_origin[1], 4),
        )


def hp_spec(hp: int) -> EurorackSpec:
    """Return the Doepfer 3U panel/PCB envelope and M3 slot coordinates for *hp*."""
    if not isinstance(hp, int) or hp < 1:
        raise ValueError(f"HP must be a positive integer, got {hp!r}")

    panel_w = DOEPFER_HP_WIDTHS_MM.get(hp, round(hp * HP_PITCH_MM - 0.30, 2))
    pcb_max_w = round(panel_w - PCB_WIDTH_MARGIN_MM, 2)
    y_top = MOUNTING_SLOT_EDGE_Y_MM
    y_bot = round(PANEL_HEIGHT_MM - MOUNTING_SLOT_EDGE_Y_MM, 2)

    if hp < 10:
        x_slot = round(panel_w / 2.0, 2) if hp <= 2 else MOUNTING_SLOT_LEFT_X_MM
        slots = [(x_slot, y_top), (x_slot, y_bot)]
    else:
        x_left = MOUNTING_SLOT_LEFT_X_MM
        # Exact Doepfer 5.08 mm rail hole pitch: x_right = 7.5 + (hp - 3) * 5.08
        x_right = round(x_left + (hp - 3) * HP_PITCH_MM, 2)
        if x_right > panel_w - 4.0:
            x_right = round(panel_w - MOUNTING_SLOT_LEFT_X_MM, 2)
        slots = [
            (x_left, y_top),
            (x_right, y_top),
            (x_left, y_bot),
            (x_right, y_bot),
        ]

    return EurorackSpec(
        hp=hp,
        panel_width_mm=panel_w,
        panel_height_mm=PANEL_HEIGHT_MM,
        pcb_max_width_mm=pcb_max_w,
        pcb_max_height_mm=PCB_MAX_HEIGHT_MM,
        rail_clearance_mm=RAIL_CLEARANCE_MM,
        mounting_slot_size_mm=(MOUNTING_SLOT_WIDTH_MM, MOUNTING_SLOT_HEIGHT_MM),
        mounting_slots_mm=slots,
    )


def _parse_catalog_entries(raw: Any) -> dict[str, PartCatalogEntry]:
    if isinstance(raw, dict) and "parts" in raw:
        items = raw["parts"]
    elif isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = [dict(v, id=k) if "id" not in v else v for k, v in raw.items()]
    else:
        raise ValueError("Catalog JSON must contain a 'parts' list or mapping")

    entries: dict[str, PartCatalogEntry] = {}
    for item in items:
        pid = str(item["id"])
        off = item["anchor_offset_mm"]
        if not isinstance(off, (list, tuple)) or len(off) != 2:
            raise ValueError(f"Part {pid!r} anchor_offset_mm must be a 2-element list")
        entries[pid] = PartCatalogEntry(
            id=pid,
            footprint=str(item["footprint"]),
            anchor_offset_mm=(float(off[0]), float(off[1])),
            panel_cutout_mm=float(item.get("panel_cutout_mm", 0.0)),
            nut_od_mm=float(item.get("nut_od_mm", 0.0)),
            default_knob_od_mm=float(item.get("default_knob_od_mm", 0.0)),
            min_pitch_mm=float(item.get("min_pitch_mm", 0.0)),
            mount_side=str(item.get("mount_side", "F")),
            verified_kicad_version=str(item.get("verified_kicad_version", "")),
            back_pad_mm=float(item.get("back_pad_mm", 0.0)),
        )
    return entries


def load_catalog(
    extra_catalog: Path | str | None = None,
    *,
    base_catalog: Path | str = DEFAULT_CATALOG_PATH,
) -> dict[str, PartCatalogEntry]:
    """Load the verified Mechanical Anchor catalog, layering *extra_catalog* if provided."""
    base_raw = json.loads(Path(base_catalog).read_text(encoding="utf-8"))
    catalog = _parse_catalog_entries(base_raw)
    if extra_catalog is not None:
        extra_path = Path(extra_catalog)
        extra_raw = json.loads(extra_path.read_text(encoding="utf-8"))
        catalog.update(_parse_catalog_entries(extra_raw))
    return catalog


def load_panel_spec(path: Path | str) -> PanelSpec:
    """Load and validate a ``panel.json`` specification."""
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    hp = int(raw["hp"])
    es = hp_spec(hp)
    material = str(raw.get("material", "fr4")).lower()
    if material not in ("fr4", "aluminum"):
        raise ValueError(
            f"Unsupported panel material {material!r}; expected 'fr4' or 'aluminum'"
        )

    pcb_origin_raw = raw.get("pcb_origin", [round(PCB_WIDTH_MARGIN_MM / 2.0, 2), 9.25])
    pcb_size_raw = raw.get("pcb_size", [es.pcb_max_width_mm, es.pcb_max_height_mm])

    controls: list[PanelControl] = []
    for c in raw.get("controls", []):
        controls.append(
            PanelControl(
                ref=str(c["ref"]),
                part_id=str(c["part_id"]),
                x=float(c["x"]),
                y=float(c["y"]),
                rot=float(c.get("rot", 0.0)),
                side=str(c["side"]) if c.get("side") is not None else None,
                label=str(c.get("label", "")),
                knob_od_mm=float(c["knob_od_mm"])
                if c.get("knob_od_mm") is not None
                else None,
                cutout_mm=float(c["cutout_mm"])
                if c.get("cutout_mm") is not None
                else None,
            )
        )

    silk: list[SilkscreenText] = []
    for s in raw.get("silkscreen", []):
        silk.append(
            SilkscreenText(
                text=str(s["text"]),
                x=float(s["x"]),
                y=float(s["y"]),
                size_mm=float(s.get("size_mm", 1.5)),
                thickness_mm=float(s.get("thickness_mm", 0.15)),
                layer=str(s.get("layer", "F.SilkS")),
            )
        )

    raw_rev = raw.get("rev")
    rev = str(raw_rev).strip() if raw_rev is not None and str(raw_rev).strip() else None

    return PanelSpec(
        name=str(raw.get("name", p.stem)),
        hp=hp,
        material=material,
        pcb_origin=(float(pcb_origin_raw[0]), float(pcb_origin_raw[1])),
        pcb_size=(float(pcb_size_raw[0]), float(pcb_size_raw[1])),
        controls=controls,
        silkscreen=silk,
        rev=rev,
    )


def _rotate_local_offset(
    anchor_offset_mm: tuple[float, float],
    rot_deg: float = 0.0,
    side: str = "F",
) -> tuple[float, float]:
    """Rotate a footprint-local offset into KiCad PCB world space (Y-down, CCW positive rot).

    Matches KiCad 10 ``pcbnew``:
    - Front side (``F``): ``dx = ox*cos(r) + oy*sin(r)``, ``dy = -ox*sin(r) + oy*cos(r)``.
    - Back side (``B``): mirrored across local X (``oy -> -oy``) then rotated by ``rot_deg``
      (note: ``SetLayerAndFlip(B_Cu)`` with ``rot_deg=0`` sets orientation to 180 deg).
    """
    ox, oy = anchor_offset_mm
    is_back = side.upper().startswith("B")
    eff_rot = rot_deg
    if is_back:
        oy = -oy
        if rot_deg == 0.0:
            eff_rot = 180.0
    rad = math.radians(eff_rot)
    c = math.cos(rad)
    s = math.sin(rad)
    dx = ox * c + oy * s
    dy = -ox * s + oy * c
    return (dx, dy)


def footprint_origin_from_anchor(
    anchor_x: float,
    anchor_y: float,
    anchor_offset_mm: tuple[float, float],
    rot_deg: float = 0.0,
    side: str = "F",
) -> tuple[float, float]:
    """Compute KiCad footprint origin ``(x, y)`` so its Mechanical Anchor lands at ``(anchor_x, anchor_y)``."""
    dx, dy = _rotate_local_offset(anchor_offset_mm, rot_deg=rot_deg, side=side)
    return (round(anchor_x - dx, 4), round(anchor_y - dy, 4))


def anchor_from_footprint_origin(
    origin_x: float,
    origin_y: float,
    anchor_offset_mm: tuple[float, float],
    rot_deg: float = 0.0,
    side: str = "F",
) -> tuple[float, float]:
    """Compute world Mechanical Anchor ``(x, y)`` from a placed footprint's ``(origin_x, origin_y)``."""
    dx, dy = _rotate_local_offset(anchor_offset_mm, rot_deg=rot_deg, side=side)
    return (round(origin_x + dx, 4), round(origin_y + dy, 4))


def place_anchored(
    builder: Any,
    ref: str,
    part_id: str,
    anchor_x: float,
    anchor_y: float,
    rot: float = 0.0,
    side: str | None = None,
    *,
    catalog: dict[str, PartCatalogEntry] | None = None,
    extra_catalog: Path | str | None = None,
    board_only: bool = False,
    footprint_override: str | None = None,
    value: str = "",
) -> Any:
    """Place a Eurorack part on *builder* (``PcbBuilder``) by its Mechanical Anchor."""
    cat = catalog if catalog is not None else load_catalog(extra_catalog=extra_catalog)
    if part_id not in cat:
        raise KeyError(
            f"Unknown Eurorack part_id {part_id!r}. Available: {sorted(cat.keys())}"
        )
    entry = cat[part_id]
    eff_side = side if side is not None else entry.mount_side
    origin_x, origin_y = footprint_origin_from_anchor(
        anchor_x, anchor_y, entry.anchor_offset_mm, rot_deg=rot, side=eff_side
    )
    fp_id = footprint_override or entry.footprint
    if board_only:
        return builder.place_board_only(
            ref,
            fp_id,
            origin_x,
            origin_y,
            rot_deg=rot,
            side=eff_side,
            value=value or part_id,
        )
    return builder.place_from_schematic(
        ref,
        origin_x,
        origin_y,
        rot_deg=rot,
        side=eff_side,
        footprint_override=fp_id,
    )


def verify_catalog_pcbnew(
    extra_catalog: Path | str | None = None,
    project_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Validate all catalog footprints against local KiCad 10 ``pcbnew``."""
    import pcbnew  # type: ignore

    toolchain.add_skill_scripts("kicad-pcb-layout")
    import kicad_pcb_builder as kpb

    cat = load_catalog(extra_catalog=extra_catalog)
    results: list[dict[str, Any]] = []
    all_ok = True
    kicad_ver = pcbnew.Version() if hasattr(pcbnew, "Version") else "unknown"

    for pid, entry in cat.items():
        try:
            fp = kpb.load_footprint(entry.footprint, project_dir=project_dir)
            pad_count = len(list(fp.Pads()))
            results.append(
                {
                    "id": pid,
                    "footprint": entry.footprint,
                    "ok": True,
                    "pad_count": pad_count,
                }
            )
        except Exception as exc:  # noqa: BLE001
            all_ok = False
            results.append(
                {
                    "id": pid,
                    "footprint": entry.footprint,
                    "ok": False,
                    "error": str(exc),
                }
            )

    return {
        "ok": all_ok,
        "kicad_version": kicad_ver,
        "count": len(results),
        "results": results,
    }


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="3U Eurorack Mechanical Anchor catalog and HP specification tool."
    )
    parser.add_argument(
        "--verify-catalog",
        action="store_true",
        help="Validate all catalog footprints against local KiCad 10 pcbnew.",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="Optional project-local JSON catalog layered over eurorack_parts.json.",
    )
    parser.add_argument(
        "--hp",
        type=int,
        default=None,
        help="Print the Doepfer 3U mechanical envelope for the given HP width.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)

    if args.verify_catalog:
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

        report = verify_catalog_pcbnew(extra_catalog=args.catalog)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"KiCad {report['kicad_version']} catalog verification ({report['count']} parts):"
            )
            for item in report["results"]:
                status = "PASS" if item["ok"] else f"FAIL ({item.get('error', '')})"
                print(f"  - {item['id']}: {item['footprint']} -> {status}")
        return 0 if report["ok"] else 1

    if args.hp is not None:
        es = hp_spec(args.hp)
        payload = {
            "hp": es.hp,
            "panel_width_mm": es.panel_width_mm,
            "panel_height_mm": es.panel_height_mm,
            "pcb_max_width_mm": es.pcb_max_width_mm,
            "pcb_max_height_mm": es.pcb_max_height_mm,
            "rail_clearance_mm": es.rail_clearance_mm,
            "mounting_slot_size_mm": list(es.mounting_slot_size_mm),
            "mounting_slots_mm": [list(s) for s in es.mounting_slots_mm],
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(
                f"{es.hp} HP: panel={es.panel_width_mm}x{es.panel_height_mm} mm, "
                f"pcb_max={es.pcb_max_width_mm}x{es.pcb_max_height_mm} mm, "
                f"rail_clearance>={es.rail_clearance_mm} mm, slots={es.mounting_slots_mm}"
            )
        return 0

    cat = load_catalog(extra_catalog=args.catalog)
    if args.json:
        print(
            json.dumps(
                {
                    "parts": [
                        {
                            "id": e.id,
                            "footprint": e.footprint,
                            "anchor_offset_mm": list(e.anchor_offset_mm),
                            "panel_cutout_mm": e.panel_cutout_mm,
                            "nut_od_mm": e.nut_od_mm,
                            "default_knob_od_mm": e.default_knob_od_mm,
                            "min_pitch_mm": e.min_pitch_mm,
                            "mount_side": e.mount_side,
                            "verified_kicad_version": e.verified_kicad_version,
                        }
                        for e in cat.values()
                    ]
                },
                indent=2,
            )
        )
    else:
        for e in cat.values():
            print(
                f"{e.id:22s} cutout={e.panel_cutout_mm:4.1f}mm "
                f"offset={e.anchor_offset_mm} fp={e.footprint}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
