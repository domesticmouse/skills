"""Canonical Fab Preset registry and ``.kicad_pro`` design rule reader/seeder.

Python 3.9+ stdlib-only. Shared by ``kicad-pcb-layout``, ``jlcpcb-release-pack``,
and ``setup-hardware-skills``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_EPS = 1e-9


@dataclass(frozen=True)
class FabPreset:
    """Fabrication DFM floor limits and recommended defaults (all dimensions in mm)."""

    id: str
    fab: str
    layers: int
    description: str
    min_track_width_mm: float
    min_clearance_mm: float
    min_via_diameter_mm: float
    min_via_drill_mm: float
    min_via_annular_width_mm: float
    min_copper_edge_clearance_mm: float
    min_hole_clearance_mm: float
    min_hole_to_hole_mm: float
    min_silk_text_height_mm: float
    min_silk_text_thickness_mm: float
    default_track_width_mm: float
    default_clearance_mm: float
    default_via_diameter_mm: float
    default_via_drill_mm: float


FAB_PRESETS: dict[str, FabPreset] = {
    "jlcpcb-2layer-std": FabPreset(
        id="jlcpcb-2layer-std",
        fab="jlcpcb",
        layers=2,
        description="JLCPCB 2-layer Standard FR4 (no extra-cost small-via/annular tiers)",
        min_track_width_mm=0.15,
        min_clearance_mm=0.15,
        min_via_diameter_mm=0.60,
        min_via_drill_mm=0.30,
        min_via_annular_width_mm=0.15,
        min_copper_edge_clearance_mm=0.30,
        min_hole_clearance_mm=0.25,
        min_hole_to_hole_mm=0.50,
        min_silk_text_height_mm=0.80,
        min_silk_text_thickness_mm=0.15,
        default_track_width_mm=0.25,
        default_clearance_mm=0.20,
        default_via_diameter_mm=0.60,
        default_via_drill_mm=0.30,
    ),
    "jlcpcb-4layer-std": FabPreset(
        id="jlcpcb-4layer-std",
        fab="jlcpcb",
        layers=4,
        description="JLCPCB 4-layer Standard FR4 (JLC04161H-7628 / 3313)",
        min_track_width_mm=0.10,
        min_clearance_mm=0.10,
        min_via_diameter_mm=0.50,
        min_via_drill_mm=0.30,
        min_via_annular_width_mm=0.10,
        min_copper_edge_clearance_mm=0.30,
        min_hole_clearance_mm=0.25,
        min_hole_to_hole_mm=0.50,
        min_silk_text_height_mm=0.80,
        min_silk_text_thickness_mm=0.15,
        default_track_width_mm=0.20,
        default_clearance_mm=0.15,
        default_via_diameter_mm=0.55,
        default_via_drill_mm=0.30,
    ),
    "pcbway-2layer-std": FabPreset(
        id="pcbway-2layer-std",
        fab="pcbway",
        layers=2,
        description="PCBWay 2-layer Standard FR4 (6 mil / 0.152 mm trace & space)",
        min_track_width_mm=0.152,
        min_clearance_mm=0.152,
        min_via_diameter_mm=0.60,
        min_via_drill_mm=0.30,
        min_via_annular_width_mm=0.15,
        min_copper_edge_clearance_mm=0.30,
        min_hole_clearance_mm=0.25,
        min_hole_to_hole_mm=0.50,
        min_silk_text_height_mm=0.80,
        min_silk_text_thickness_mm=0.15,
        default_track_width_mm=0.25,
        default_clearance_mm=0.20,
        default_via_diameter_mm=0.60,
        default_via_drill_mm=0.30,
    ),
}

PRESET_ALIASES: dict[str, str] = {
    "jlcpcb-2layer": "jlcpcb-2layer-std",
    "jlcpcb-4layer": "jlcpcb-4layer-std",
    "pcbway-2layer": "pcbway-2layer-std",
}


def list_presets() -> list[str]:
    """Return sorted canonical Fab Preset IDs."""
    return sorted(FAB_PRESETS.keys())


def resolve_preset_id(name: str) -> str:
    """Resolve a canonical Fab Preset ID or accepted short alias."""
    key = name.strip().lower()
    canonical = PRESET_ALIASES.get(key, key)
    if canonical not in FAB_PRESETS:
        valid = ", ".join(list_presets())
        raise KeyError(f"Unknown Fab Preset {name!r}. Valid presets: {valid}")
    return canonical


def get_preset(name: str) -> FabPreset:
    """Return the :class:`FabPreset` for a canonical ID or short alias."""
    return FAB_PRESETS[resolve_preset_id(name)]


@dataclass
class ProjectDesignRules:
    """Design rules and netclass settings parsed from a ``.kicad_pro`` file."""

    min_track_width_mm: float | None = None
    min_clearance_mm: float | None = None
    min_via_diameter_mm: float | None = None
    min_via_drill_mm: float | None = None
    min_via_annular_width_mm: float | None = None
    min_copper_edge_clearance_mm: float | None = None
    min_hole_clearance_mm: float | None = None
    min_hole_to_hole_mm: float | None = None
    min_text_height_mm: float | None = None
    min_text_thickness_mm: float | None = None
    default_track_width_mm: float | None = None
    default_clearance_mm: float | None = None
    default_via_diameter_mm: float | None = None
    default_via_drill_mm: float | None = None
    net_classes: dict[str, dict[str, float]] = field(default_factory=dict)


def _opt_float(mapping: dict[str, Any], key: str) -> float | None:
    val = mapping.get(key)
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def read_kicad_pro_rules(pro_path: Path | str) -> ProjectDesignRules:
    """Read board design rules and net classes from a KiCad 10 ``.kicad_pro`` JSON file."""
    data = json.loads(Path(pro_path).read_text(encoding="utf-8"))
    rules_dict = data.get("board", {}).get("design_settings", {}).get("rules", {})
    if not isinstance(rules_dict, dict):
        rules_dict = {}

    classes_raw = data.get("net_settings", {}).get("classes", [])
    net_classes: dict[str, dict[str, float]] = {}
    default_cls: dict[str, float] = {}

    if isinstance(classes_raw, list):
        for cls in classes_raw:
            if not isinstance(cls, dict) or not cls.get("name"):
                continue
            cname = str(cls["name"])
            parsed: dict[str, float] = {}
            for k in ("track_width", "clearance", "via_diameter", "via_drill"):
                v = _opt_float(cls, k)
                if v is not None:
                    parsed[k] = v
            net_classes[cname] = parsed
            if cname == "Default":
                default_cls = parsed

    return ProjectDesignRules(
        min_track_width_mm=_opt_float(rules_dict, "min_track_width"),
        min_clearance_mm=_opt_float(rules_dict, "min_clearance"),
        min_via_diameter_mm=_opt_float(rules_dict, "min_via_diameter"),
        min_via_drill_mm=_opt_float(rules_dict, "min_through_hole_diameter"),
        min_via_annular_width_mm=_opt_float(rules_dict, "min_via_annular_width"),
        min_copper_edge_clearance_mm=_opt_float(
            rules_dict, "min_copper_edge_clearance"
        ),
        min_hole_clearance_mm=_opt_float(rules_dict, "min_hole_clearance"),
        min_hole_to_hole_mm=_opt_float(rules_dict, "min_hole_to_hole"),
        min_text_height_mm=_opt_float(rules_dict, "min_text_height"),
        min_text_thickness_mm=_opt_float(rules_dict, "min_text_thickness"),
        default_track_width_mm=default_cls.get("track_width"),
        default_clearance_mm=default_cls.get("clearance"),
        default_via_diameter_mm=default_cls.get("via_diameter"),
        default_via_drill_mm=default_cls.get("via_drill"),
        net_classes=net_classes,
    )


def validate_rules_against_preset(
    rules: ProjectDesignRules, preset: FabPreset | str
) -> list[str]:
    """Return a list of violation descriptions where *rules* are below *preset* floors."""
    p = preset if isinstance(preset, FabPreset) else get_preset(preset)
    checks = [
        ("min_track_width", rules.min_track_width_mm, p.min_track_width_mm),
        ("min_clearance", rules.min_clearance_mm, p.min_clearance_mm),
        ("min_via_diameter", rules.min_via_diameter_mm, p.min_via_diameter_mm),
        ("min_through_hole_diameter", rules.min_via_drill_mm, p.min_via_drill_mm),
        (
            "min_via_annular_width",
            rules.min_via_annular_width_mm,
            p.min_via_annular_width_mm,
        ),
        (
            "min_copper_edge_clearance",
            rules.min_copper_edge_clearance_mm,
            p.min_copper_edge_clearance_mm,
        ),
        ("min_hole_clearance", rules.min_hole_clearance_mm, p.min_hole_clearance_mm),
        ("min_hole_to_hole", rules.min_hole_to_hole_mm, p.min_hole_to_hole_mm),
        ("min_text_height", rules.min_text_height_mm, p.min_silk_text_height_mm),
        (
            "min_text_thickness",
            rules.min_text_thickness_mm,
            p.min_silk_text_thickness_mm,
        ),
        ("Default.track_width", rules.default_track_width_mm, p.min_track_width_mm),
        ("Default.clearance", rules.default_clearance_mm, p.min_clearance_mm),
        ("Default.via_diameter", rules.default_via_diameter_mm, p.min_via_diameter_mm),
        ("Default.via_drill", rules.default_via_drill_mm, p.min_via_drill_mm),
    ]
    violations: list[str] = []
    for field_name, actual, floor in checks:
        if actual is not None and actual + _EPS < floor:
            violations.append(
                f"{field_name}={actual:.3f} mm is below {p.id} floor ({floor:.3f} mm)"
            )
    return violations


def _raise_to_floor(mapping: dict[str, Any], key: str, floor: float) -> None:
    current = _opt_float(mapping, key)
    if current is None or current + _EPS < floor:
        mapping[key] = floor


def seed_kicad_pro_rules(
    pro_path: Path | str,
    preset: FabPreset | str,
    *,
    update_default_netclass: bool = True,
) -> dict[str, Any]:
    """Seed or raise ``.kicad_pro`` design rules to meet *preset* floors.

    Creates a minimal KiCad 10 ``.kicad_pro`` skeleton if *pro_path* does not exist.
    Never lowers existing stricter rules and preserves all unrelated keys and net classes.
    """
    p = preset if isinstance(preset, FabPreset) else get_preset(preset)
    path = Path(pro_path)

    if path.is_file():
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {
            "board": {"design_settings": {"rules": {}}},
            "meta": {"filename": path.name, "version": 3},
            "net_settings": {"classes": [], "meta": {"version": 5}},
        }

    board = data.setdefault("board", {})
    design_settings = board.setdefault("design_settings", {})
    rules = design_settings.setdefault("rules", {})

    _raise_to_floor(rules, "min_track_width", p.min_track_width_mm)
    _raise_to_floor(rules, "min_clearance", p.min_clearance_mm)
    _raise_to_floor(rules, "min_via_diameter", p.min_via_diameter_mm)
    _raise_to_floor(rules, "min_through_hole_diameter", p.min_via_drill_mm)
    _raise_to_floor(rules, "min_via_annular_width", p.min_via_annular_width_mm)
    _raise_to_floor(rules, "min_copper_edge_clearance", p.min_copper_edge_clearance_mm)
    _raise_to_floor(rules, "min_hole_clearance", p.min_hole_clearance_mm)
    _raise_to_floor(rules, "min_hole_to_hole", p.min_hole_to_hole_mm)
    _raise_to_floor(rules, "min_text_height", p.min_silk_text_height_mm)
    _raise_to_floor(rules, "min_text_thickness", p.min_silk_text_thickness_mm)

    if update_default_netclass:
        net_settings = data.setdefault("net_settings", {})
        classes = net_settings.setdefault("classes", [])
        default_cls: dict[str, Any] | None = None
        for cls in classes:
            if isinstance(cls, dict) and cls.get("name") == "Default":
                default_cls = cls
                break
        if default_cls is None:
            default_cls = {"name": "Default"}
            classes.insert(0, default_cls)
        _raise_to_floor(default_cls, "track_width", p.default_track_width_mm)
        _raise_to_floor(default_cls, "clearance", p.default_clearance_mm)
        _raise_to_floor(default_cls, "via_diameter", p.default_via_diameter_mm)
        _raise_to_floor(default_cls, "via_drill", p.default_via_drill_mm)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data
