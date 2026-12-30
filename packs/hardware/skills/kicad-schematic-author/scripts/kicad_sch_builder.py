#!/usr/bin/env python3
"""Programmatic KiCad 10 schematic builder and dynamic ``.kicad_sym`` inspector.

Python 3.9+ stdlib-only. Reuses ``kicad_hw.sexp`` and ``kicad_hw.fab_presets``.

Importable API:
  - ``resolve_symbol_library(lib_name, ...)``
  - ``inspect_symbol(lib_id, ...) -> SymbolDef``
  - ``pin_world(sx, sy, px, py, rot=0, mirror=None) -> (wx, wy)``
  - ``PartSpec(footprint, mpn, manufacturer, lcsc, feeder_class, dnp)``
  - ``SchematicBuilder`` (single-sheet KiCad 10 schematic + parameterized ``instance_path``)
  - ``write_kicad_pro_scaffold(path, fab_preset=...)``

CLI:
  ``python3 kicad_sch_builder.py inspect-symbol <Lib:Sym> [--project-dir <dir>] [--symbol-dir <dir>] [--json]``
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import json
import os
import re
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
import sch_lint
from kicad_hw import fab_presets, sexp

GRID_MM = 1.27
VALID_FEEDER_CLASSES = ("basic", "preferred", "extended", "unknown")

MACOS_SYMBOL_DIR = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols")
LINUX_SYMBOL_DIR = Path("/usr/share/kicad/symbols")

_UNIT_SUBSYM_RE = re.compile(r"_(\d+)_(\d+)$")
_ENV_VAR_RE = re.compile(r"\$\{([^}]+)\}")

# In-process cache: (resolved_path_str, mtime_ns) -> dict[sym_name, sym_ast]
_LIB_CACHE: dict[tuple[str, int], dict[str, list[Any]]] = {}


class SchematicLintError(RuntimeError):
    """Raised when ``SchematicBuilder.write()`` detects static lint hard errors."""

    def __init__(self, report: sch_lint.LintReport) -> None:
        self.report = report
        summary = "; ".join(f"[{e.code}] {e.message}" for e in report.errors[:5])
        super().__init__(
            f"Schematic lint failed with {len(report.errors)} error(s): {summary}"
        )


@dataclass(frozen=True)
class PinInfo:
    """Symbol-local pin definition (Y-up coordinate space)."""

    number: str
    name: str
    x: float
    y: float
    length: float
    angle: float
    electrical_type: str
    unit: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "length": self.length,
            "angle": self.angle,
            "electrical_type": self.electrical_type,
            "unit": self.unit,
        }


@dataclass(frozen=True)
class BBox:
    """Axis-aligned bounding box in symbol-local coordinates (Y-up)."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def to_dict(self) -> dict[str, float]:
        return {
            "min_x": self.min_x,
            "min_y": self.min_y,
            "max_x": self.max_x,
            "max_y": self.max_y,
        }


@dataclass
class SymbolDef:
    """Parsed and flattened KiCad symbol definition."""

    lib_id: str
    lib_name: str
    sym_name: str
    extends: str | None
    is_power: bool
    units: list[int]
    pins_by_unit: dict[int, list[PinInfo]]
    body_bbox_by_unit: dict[int, BBox]
    ast: list[Any]

    def pins_for_unit(self, unit: int = 1) -> list[PinInfo]:
        """Return all pins belonging to *unit* (including shared unit 0 pins)."""
        result = list(self.pins_by_unit.get(0, []))
        if unit != 0:
            result.extend(self.pins_by_unit.get(unit, []))
        return result

    def body_bbox(self, unit: int = 1) -> BBox | None:
        """Return merged graphical body bounding box for *unit* (unit 0 + *unit*)."""
        boxes = [
            b for u in (0, unit) if (b := self.body_bbox_by_unit.get(u)) is not None
        ]
        if not boxes:
            return None
        return BBox(
            min_x=min(b.min_x for b in boxes),
            min_y=min(b.min_y for b in boxes),
            max_x=max(b.max_x for b in boxes),
            max_y=max(b.max_y for b in boxes),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "lib_id": self.lib_id,
            "lib_name": self.lib_name,
            "sym_name": self.sym_name,
            "extends": self.extends,
            "is_power": self.is_power,
            "units": self.units,
            "pins_by_unit": {
                str(u): [p.to_dict() for p in self.pins_for_unit(u)] for u in self.units
            },
            "body_bbox_by_unit": {
                str(u): b.to_dict()
                for u in self.units
                if (b := self.body_bbox(u)) is not None
            },
        }


@dataclass
class PartSpec:
    """BOM, footprint, and Feeder Class metadata attached to every unit of a component."""

    footprint: str = ""
    mpn: str = ""
    manufacturer: str = ""
    lcsc: str = ""
    feeder_class: str = "unknown"
    dnp: bool = False
    datasheet: str = "~"
    description: str = ""
    extra_properties: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        norm = self.feeder_class.strip().lower()
        if norm not in VALID_FEEDER_CLASSES:
            raise ValueError(
                f"Invalid feeder_class {self.feeder_class!r}; expected one of {VALID_FEEDER_CLASSES}"
            )
        self.feeder_class = norm


@dataclass
class PlacedSymbol:
    """Handle returned by ``SchematicBuilder.add_symbol`` / ``add_power``."""

    ref: str
    lib_id: str
    value: str
    unit: int
    x: float
    y: float
    rot: float
    mirror: str | None
    uuid: str
    pins: dict[str, tuple[float, float]]
    pins_by_name: dict[str, list[tuple[float, float]]]

    def pin(self, key: str | int) -> tuple[float, float]:
        """Return world ``(x, y)`` coordinates for pin number or unique pin name."""
        k = str(key)
        if k in self.pins:
            return self.pins[k]
        matches = self.pins_by_name.get(k)
        if matches:
            if len(matches) == 1:
                return matches[0]
            raise KeyError(
                f"Pin name {k!r} on {self.ref} ({self.lib_id}) is ambiguous ({len(matches)} pins); use pin number"
            )
        raise KeyError(
            f"Unknown pin {k!r} on {self.ref} ({self.lib_id} unit {self.unit}); available: {sorted(self.pins)}"
        )


def snap_grid(val: float, grid: float = GRID_MM) -> float:
    """Snap *val* to the nearest *grid* increment (rounded to 4 decimals)."""
    return round(round(val / grid) * grid, 4)


def pin_world(
    sym_x: float,
    sym_y: float,
    pin_x: float,
    pin_y: float,
    rot: float = 0.0,
    mirror: str | None = None,
) -> tuple[float, float]:
    """Canonical KiCad Y-inverted transform from symbol-local (Y-up) to schematic (Y-down)."""
    return sch_lint.transform_sym_point(
        sym_x, sym_y, pin_x, pin_y, rot=rot, mirror=mirror
    )


def _default_os_symbol_dirs() -> list[Path]:
    dirs: list[Path] = []
    if MACOS_SYMBOL_DIR.is_dir():
        dirs.append(MACOS_SYMBOL_DIR)
    if LINUX_SYMBOL_DIR.is_dir():
        dirs.append(LINUX_SYMBOL_DIR)
    return dirs


def _expand_kicad_uri(uri: str, project_dir: Path | None) -> Path:
    os_default = str(
        MACOS_SYMBOL_DIR if MACOS_SYMBOL_DIR.is_dir() else LINUX_SYMBOL_DIR
    )

    def _repl(match: re.Match[str]) -> str:
        var = match.group(1)
        if var == "KIPRJMOD" and project_dir is not None:
            return str(project_dir)
        if var in os.environ:
            return os.environ[var]
        if var in (
            "KICAD10_SYMBOL_DIR",
            "KICAD9_SYMBOL_DIR",
            "KICAD8_SYMBOL_DIR",
            "KICAD_SYMBOL_DIR",
        ):
            return os.environ.get("KICAD_SYMBOL_DIR", os_default)
        return match.group(0)

    expanded = _ENV_VAR_RE.sub(_repl, uri)
    p = Path(expanded)
    if not p.is_absolute() and project_dir is not None:
        p = project_dir / p
    return p


def _parse_sym_lib_table(project_dir: Path) -> dict[str, Path]:
    table = project_dir / "sym-lib-table"
    if not table.is_file():
        return {}
    try:
        ast = sexp.load_file(table)
    except sexp.SexpError:
        return {}
    mapping: dict[str, Path] = {}
    for lib_node in sexp.find_all(ast, "lib"):
        name = sexp.atom(lib_node, "name")
        uri = sexp.atom(lib_node, "uri")
        if name and uri:
            mapping[name] = _expand_kicad_uri(uri, project_dir)
    return mapping


def resolve_symbol_library(
    lib_name: str,
    *,
    project_dir: Path | str | None = None,
    symbol_dirs: Sequence[Path | str] | None = None,
) -> Path:
    """Resolve ``<lib_name>.kicad_sym`` via project ``sym-lib-table`` -> ``KICAD_SYMBOL_DIR`` -> OS default."""
    # 1. Project sym-lib-table
    if project_dir is not None:
        pdir = Path(project_dir).resolve()
        table = _parse_sym_lib_table(pdir)
        if lib_name in table and table[lib_name].is_file():
            return table[lib_name]

    # 2. Explicit symbol_dirs (if provided) + KICAD_SYMBOL_DIR + OS default
    search_dirs: list[Path] = []
    if symbol_dirs is not None:
        search_dirs.extend(Path(d) for d in symbol_dirs)
    else:
        env_dirs = os.environ.get("KICAD_SYMBOL_DIR", "")
        if env_dirs:
            for part in env_dirs.split(os.pathsep):
                if part.strip():
                    search_dirs.append(Path(part.strip()))
        search_dirs.extend(_default_os_symbol_dirs())

    filename = lib_name if lib_name.endswith(".kicad_sym") else f"{lib_name}.kicad_sym"
    for d in search_dirs:
        cand = d / filename
        if cand.is_file():
            return cand

    raise FileNotFoundError(
        f"Symbol library '{lib_name}' ({filename}) not found in sym-lib-table, KICAD_SYMBOL_DIR, or OS default dirs"
    )


def _load_library_symbols(lib_path: Path) -> dict[str, list[Any]]:
    resolved = lib_path.resolve()
    key = (str(resolved), resolved.stat().st_mtime_ns)
    if key in _LIB_CACHE:
        return _LIB_CACHE[key]
    ast = sexp.load_file(resolved)
    syms: dict[str, list[Any]] = {}
    for sym in sexp.find_all(ast, "symbol"):
        if len(sym) >= 2 and not isinstance(sym[1], list):
            syms[str(sym[1])] = sym
    _LIB_CACHE[key] = syms
    return syms


def _flatten_symbol_ast(
    sym_name: str,
    lib_name: str,
    lib_syms: dict[str, list[Any]],
    _visited: set[str] | None = None,
) -> tuple[list[Any], str | None]:
    """Flatten ``(extends "Parent")`` inheritance into a standalone ``lib_symbols`` AST."""
    if sym_name not in lib_syms:
        raise KeyError(f"Symbol '{sym_name}' not found in library '{lib_name}'")
    visited = set() if _visited is None else set(_visited)
    if sym_name in visited:
        raise ValueError(f"Cyclic (extends ...) chain detected involving '{sym_name}'")
    visited.add(sym_name)

    raw = copy.deepcopy(lib_syms[sym_name])
    extends_name = sexp.atom(raw, "extends")

    if extends_name is None:
        raw[1] = f"{lib_name}:{sym_name}"
        return raw, None

    parent_ast, _ = _flatten_symbol_ast(extends_name, lib_name, lib_syms, visited)

    # Merge parent + child:
    # - Keep parent's non-property, non-symbol flags unless overridden by child
    # - Override parent properties by name with child properties
    # - Copy parent sub-symbols renamed from Parent_N_M -> sym_name_N_M, plus any child sub-symbols
    child_flags: dict[str, list[Any]] = {}
    child_props: dict[str, list[Any]] = {}
    child_subsyms: list[list[Any]] = []
    for item in raw[2:]:
        if not isinstance(item, list) or not item:
            continue
        tag = str(item[0])
        if tag == "extends":
            continue
        if tag == "property" and len(item) >= 2:
            child_props[str(item[1])] = item
        elif tag == "symbol":
            child_subsyms.append(item)
        else:
            child_flags[tag] = item

    merged: list[Any] = [sexp.Symbol("symbol"), f"{lib_name}:{sym_name}"]
    seen_props: set[str] = set()
    seen_flags: set[str] = set()

    for item in parent_ast[2:]:
        if not isinstance(item, list) or not item:
            continue
        tag = str(item[0])
        if tag == "property" and len(item) >= 2:
            pname = str(item[1])
            seen_props.add(pname)
            merged.append(child_props.get(pname, item))
        elif tag == "symbol" and len(item) >= 2:
            sub = copy.deepcopy(item)
            sub_id = str(sub[1])
            m = _UNIT_SUBSYM_RE.search(sub_id)
            if m:
                sub[1] = f"{sym_name}_{m.group(1)}_{m.group(2)}"
            merged.append(sub)
        else:
            seen_flags.add(tag)
            merged.append(child_flags.get(tag, item))

    for tag, flag_node in child_flags.items():
        if tag not in seen_flags:
            merged.insert(2, flag_node)
    for pname, prop_node in child_props.items():
        if pname not in seen_props:
            merged.append(prop_node)
    merged.extend(child_subsyms)

    return merged, extends_name


def inspect_symbol(
    lib_id: str,
    *,
    project_dir: Path | str | None = None,
    symbol_dirs: Sequence[Path | str] | None = None,
) -> SymbolDef:
    """Dynamically parse a KiCad ``.kicad_sym`` symbol, resolving ``(extends)`` and unit geometry."""
    if ":" not in lib_id:
        raise ValueError(f"Expected 'Library:Symbol' format, got {lib_id!r}")
    lib_name, sym_name = lib_id.split(":", 1)
    lib_path = resolve_symbol_library(
        lib_name, project_dir=project_dir, symbol_dirs=symbol_dirs
    )
    lib_syms = _load_library_symbols(lib_path)
    flat_ast, extends_name = _flatten_symbol_ast(sym_name, lib_name, lib_syms)

    is_power = sexp.find_first(flat_ast, "power") is not None
    pins_by_unit: dict[int, list[PinInfo]] = {}
    pts_by_unit: dict[int, list[tuple[float, float]]] = {}
    unit_nums: set[int] = set()

    for sub in sexp.find_all(flat_ast, "symbol"):
        if len(sub) < 2 or isinstance(sub[1], list):
            continue
        sub_name = str(sub[1])
        m = _UNIT_SUBSYM_RE.search(sub_name)
        unit = int(m.group(1)) if m else 0
        style = int(m.group(2)) if m else 1
        if style not in (0, 1):
            continue
        if unit > 0:
            unit_nums.add(unit)

        for pin in sexp.find_all(sub, "pin"):
            at_node = sexp.find_first(pin, "at")
            if at_node is None or len(at_node) < 3:
                continue
            px = sexp.as_float(at_node[1], 0.0) or 0.0
            py = sexp.as_float(at_node[2], 0.0) or 0.0
            pangle = sexp.as_float(at_node[3], 0.0) if len(at_node) >= 4 else 0.0
            plen = sexp.as_float(sexp.atom(pin, "length"), 0.0) or 0.0
            etype = (
                str(pin[1])
                if len(pin) >= 2 and not isinstance(pin[1], list)
                else "unspecified"
            )
            name_node = sexp.find_first(pin, "name")
            num_node = sexp.find_first(pin, "number")
            pname = str(name_node[1]) if name_node and len(name_node) >= 2 else "~"
            pnum = str(num_node[1]) if num_node and len(num_node) >= 2 else ""
            pins_by_unit.setdefault(unit, []).append(
                PinInfo(
                    number=pnum,
                    name=pname,
                    x=px,
                    y=py,
                    length=plen,
                    angle=pangle if pangle is not None else 0.0,
                    electrical_type=etype,
                    unit=unit,
                )
            )

        pts = pts_by_unit.setdefault(unit, [])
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

    body_bbox_by_unit: dict[int, BBox] = {}
    for u, pts in pts_by_unit.items():
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            body_bbox_by_unit[u] = BBox(min(xs), min(ys), max(xs), max(ys))

    sorted_units = sorted(unit_nums) if unit_nums else [1]
    return SymbolDef(
        lib_id=lib_id,
        lib_name=lib_name,
        sym_name=sym_name,
        extends=extends_name,
        is_power=is_power,
        units=sorted_units,
        pins_by_unit=pins_by_unit,
        body_bbox_by_unit=body_bbox_by_unit,
        ast=flat_ast,
    )


def _world_body_bounds(
    sym_def: SymbolDef,
    unit: int,
    rot: float,
    mirror: str | None,
) -> tuple[float, float, float, float]:
    """Return schematic-space body bounds relative to symbol origin (dx_min, dy_min, dx_max, dy_max)."""
    bb = sym_def.body_bbox(unit)
    if bb is None:
        return (-1.27, -1.27, 1.27, 1.27)
    corners = [
        pin_world(0.0, 0.0, bb.min_x, bb.min_y, rot=rot, mirror=mirror),
        pin_world(0.0, 0.0, bb.min_x, bb.max_y, rot=rot, mirror=mirror),
        pin_world(0.0, 0.0, bb.max_x, bb.min_y, rot=rot, mirror=mirror),
        pin_world(0.0, 0.0, bb.max_x, bb.max_y, rot=rot, mirror=mirror),
    ]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def compute_label_placements(
    sym_def: SymbolDef,
    unit: int,
    x: float,
    y: float,
    rot: float = 0.0,
    mirror: str | None = None,
    *,
    label_side: str | None = None,
    ref_offset: tuple[float, float] | None = None,
    val_offset: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Compute orientation-aware Reference & Value coordinates, justifications, and visibility."""
    bmin_x, bmin_y, bmax_x, bmax_y = _world_body_bounds(sym_def, unit, rot, mirror)
    body_pad = 1.905
    line_gap = 2.54
    half_gap = line_gap / 2.0
    norm_rot = round(rot) % 360
    prop_rot = 270.0 if norm_rot == 90 else (90.0 if norm_rot == 270 else 0.0)

    if sym_def.is_power:
        # Power symbol: hidden Reference at origin; Value placed away from pin along body direction
        if abs(bmin_y) >= abs(bmax_y):
            val_dx, val_dy = 0.0, round(bmin_y - body_pad, 4)
        else:
            val_dx, val_dy = 0.0, round(bmax_y + body_pad, 4)
        if label_side == "top":
            val_dx, val_dy = 0.0, round(bmin_y - body_pad, 4)
        elif label_side == "bottom":
            val_dx, val_dy = 0.0, round(bmax_y + body_pad, 4)
        elif label_side == "left":
            val_dx, val_dy = round(bmin_x - body_pad, 4), 0.0
        elif label_side == "right":
            val_dx, val_dy = round(bmax_x + body_pad, 4), 0.0

        ref_dx, ref_dy = (0.0, 0.0) if ref_offset is None else ref_offset
        if val_offset is not None:
            val_dx, val_dy = val_offset
        return {
            "ref_xy": (round(x + ref_dx, 4), round(y + ref_dy, 4)),
            "ref_rot": prop_rot,
            "ref_justify": None,
            "ref_hide": True,
            "val_xy": (round(x + val_dx, 4), round(y + val_dy, 4)),
            "val_rot": prop_rot,
            "val_justify": None,
            "val_hide": False,
        }

    is_multi_unit = len(sym_def.units) > 1
    is_horizontal = abs((rot % 180.0) - 90.0) < 45.0

    # Determine default side
    side = label_side
    if side is None:
        if is_multi_unit or is_horizontal:
            side = "top_bottom"
        else:
            side = "right"

    if side == "right":
        ref_dx, ref_dy = round(bmax_x + body_pad, 4), -half_gap
        val_dx, val_dy = round(bmax_x + body_pad, 4), half_gap
        ref_just, val_just = "left", "left"
    elif side == "left":
        ref_dx, ref_dy = round(bmin_x - body_pad, 4), -half_gap
        val_dx, val_dy = round(bmin_x - body_pad, 4), half_gap
        ref_just, val_just = "right", "right"
    elif side == "top":
        ref_dx, ref_dy = 0.0, round(bmin_y - body_pad - line_gap, 4)
        val_dx, val_dy = 0.0, round(bmin_y - body_pad, 4)
        ref_just, val_just = None, None
    elif side == "bottom":
        ref_dx, ref_dy = 0.0, round(bmax_y + body_pad, 4)
        val_dx, val_dy = 0.0, round(bmax_y + body_pad + line_gap, 4)
        ref_just, val_just = None, None
    else:  # "top_bottom" (default for horizontal passives and multi-unit ICs)
        ref_dx, ref_dy = 0.0, round(bmin_y - body_pad, 4)
        val_dx, val_dy = 0.0, round(bmax_y + body_pad, 4)
        ref_just, val_just = None, None

    if ref_offset is not None:
        ref_dx, ref_dy = ref_offset
    if val_offset is not None:
        val_dx, val_dy = val_offset

    # KiCad 10 flips horizontal left/right justification on 180-degree rotated
    # or Y-mirrored symbols; compensate so labels extend away from the body.
    flip_h = (norm_rot == 180) ^ (mirror == "y")
    if flip_h:
        flip_map = {"left": "right", "right": "left"}
        ref_just = flip_map.get(ref_just, ref_just)
        val_just = flip_map.get(val_just, val_just)

    return {
        "ref_xy": (round(x + ref_dx, 4), round(y + ref_dy, 4)),
        "ref_rot": prop_rot,
        "ref_justify": ref_just,
        "ref_hide": False,
        "val_xy": (round(x + val_dx, 4), round(y + val_dy, 4)),
        "val_rot": prop_rot,
        "val_justify": val_just,
        "val_hide": False,
    }


def _normalize_justify_tokens(*tokens: str | None) -> list[str]:
    """Return valid KiCad 10 ``(justify ...)`` tokens, stripping invalid ``center``."""
    out: list[str] = []
    for raw in tokens:
        if not raw:
            continue
        for tok in str(raw).split():
            norm = tok.strip().lower()
            if norm and norm != "center" and norm not in out:
                out.append(norm)
    return out


def _make_effects_node(
    *,
    size: float = 1.27,
    bold: bool = False,
    hide: bool = False,
    justify: Sequence[str | None] = (),
) -> list[Any]:
    """Build a KiCad 10 ``(effects ...)`` S-expression node."""
    font: list[Any] = [sexp.Symbol("font"), [sexp.Symbol("size"), size, size]]
    if bold:
        font.append([sexp.Symbol("bold"), sexp.Symbol("yes")])
    effects: list[Any] = [sexp.Symbol("effects"), font]
    j_tokens = _normalize_justify_tokens(*justify)
    if j_tokens:
        effects.append([sexp.Symbol("justify"), *(sexp.Symbol(t) for t in j_tokens)])
    if hide:
        effects.append([sexp.Symbol("hide"), sexp.Symbol("yes")])
    return effects


def _make_property_node(
    name: str,
    value: str,
    x: float,
    y: float,
    *,
    rot: float = 0.0,
    hide: bool = False,
    justify: str | None = None,
    size: float = 1.27,
) -> list[Any]:
    effects = _make_effects_node(size=size, hide=hide, justify=(justify,))
    return [
        sexp.Symbol("property"),
        name,
        value,
        [sexp.Symbol("at"), round(x, 4), round(y, 4), rot],
        effects,
    ]


def _new_uuid() -> str:
    return str(uuid.uuid4())


def write_kicad_pro_scaffold(
    path: Path | str,
    *,
    fab_preset: str = "jlcpcb-2layer-std",
) -> Path:
    """Create a minimal valid KiCad 10 ``.kicad_pro`` file seeded with *fab_preset* rules."""
    pro_path = Path(path)
    pro_path.parent.mkdir(parents=True, exist_ok=True)
    base_data: dict[str, Any] = {
        "board": {
            "3dviewports": [],
            "design_settings": {
                "defaults": {},
                "rules": {},
            },
        },
        "meta": {
            "filename": pro_path.name,
            "version": 3,
        },
        "net_settings": {
            "classes": [
                {
                    "name": "Default",
                    "clearance": 0.2,
                    "track_width": 0.25,
                    "via_diameter": 0.6,
                    "via_drill": 0.3,
                }
            ]
        },
        "schematic": {
            "legacy_lib_dir": "",
            "legacy_lib_list": [],
        },
        "sheets": [],
    }
    pro_path.write_text(json.dumps(base_data, indent=2) + "\n", encoding="utf-8")
    with contextlib.suppress(Exception):
        # Best-effort seeding; minimal scaffold is already valid JSON
        fab_presets.seed_kicad_pro_rules(pro_path, fab_preset)
    return pro_path


class SchematicBuilder:
    """Programmatic builder for single-sheet KiCad 10 schematics."""

    def __init__(
        self,
        project_name: str,
        *,
        title: str = "",
        rev: str = "1.0",
        date: str = "",
        paper: str = "A4",
        comments: Mapping[int, str] | None = None,
        root_uuid: str | None = None,
        instance_path: str | None = None,
        project_dir: Path | str | None = None,
        symbol_dirs: Sequence[Path | str] | None = None,
    ) -> None:
        self.project_name = project_name
        self.title = title or project_name
        self.rev = rev
        self.date = date or datetime.date.today().isoformat()
        self.paper = paper
        self.comments = dict(comments) if comments else {}
        self.root_uuid = root_uuid or _new_uuid()
        self.instance_path = instance_path or f"/{self.root_uuid}"
        self.project_dir = Path(project_dir) if project_dir is not None else None
        self.symbol_dirs = list(symbol_dirs) if symbol_dirs is not None else None

        self._lib_defs: dict[str, SymbolDef] = {}
        self._part_specs_by_ref: dict[str, PartSpec] = {}
        self._placed_symbols: list[list[Any]] = []
        self._wires: list[list[Any]] = []
        self._junctions: list[list[Any]] = []
        self._no_connects: list[list[Any]] = []
        self._labels: list[list[Any]] = []
        self._global_labels: list[list[Any]] = []
        self._texts: list[list[Any]] = []
        self._rectangles: list[list[Any]] = []
        self._pwr_counter = 0
        self._flg_counter = 0

    def _get_symbol_def(self, lib_id: str) -> SymbolDef:
        if lib_id not in self._lib_defs:
            self._lib_defs[lib_id] = inspect_symbol(
                lib_id, project_dir=self.project_dir, symbol_dirs=self.symbol_dirs
            )
        return self._lib_defs[lib_id]

    def add_symbol(
        self,
        lib_id: str,
        ref: str,
        value: str,
        x: float,
        y: float,
        *,
        rot: float = 0.0,
        mirror: str | None = None,
        unit: int = 1,
        part: PartSpec | None = None,
        label_side: str | None = None,
        ref_offset: tuple[float, float] | None = None,
        val_offset: tuple[float, float] | None = None,
        hide_value: bool | None = None,
        in_bom: bool | None = None,
        on_board: bool | None = None,
        exclude_from_sim: bool = False,
    ) -> PlacedSymbol:
        """Place a symbol instance, attach BOM/Feeder Class properties, and return pin coordinates."""
        sym_def = self._get_symbol_def(lib_id)

        # Propagate PartSpec across all units of a multi-unit IC
        if part is not None:
            self._part_specs_by_ref[ref] = part
            effective_part = part
        else:
            effective_part = self._part_specs_by_ref.get(ref)

        is_dnp = effective_part.dnp if effective_part is not None else False
        eff_in_bom = (not sym_def.is_power) if in_bom is None else in_bom
        eff_on_board = (not sym_def.is_power) if on_board is None else on_board

        lbl = compute_label_placements(
            sym_def,
            unit,
            x,
            y,
            rot=rot,
            mirror=mirror,
            label_side=label_side,
            ref_offset=ref_offset,
            val_offset=val_offset,
        )

        sym_uuid = _new_uuid()
        node: list[Any] = [
            sexp.Symbol("symbol"),
            [sexp.Symbol("lib_id"), lib_id],
            [sexp.Symbol("at"), round(x, 4), round(y, 4), rot],
        ]
        if mirror in ("x", "y"):
            node.append([sexp.Symbol("mirror"), sexp.Symbol(mirror)])
        node.extend(
            [
                [sexp.Symbol("unit"), unit],
                [
                    sexp.Symbol("exclude_from_sim"),
                    sexp.Symbol("yes" if exclude_from_sim else "no"),
                ],
                [sexp.Symbol("in_bom"), sexp.Symbol("yes" if eff_in_bom else "no")],
                [sexp.Symbol("on_board"), sexp.Symbol("yes" if eff_on_board else "no")],
                [sexp.Symbol("dnp"), sexp.Symbol("yes" if is_dnp else "no")],
                [sexp.Symbol("uuid"), sym_uuid],
                _make_property_node(
                    "Reference",
                    ref,
                    lbl["ref_xy"][0],
                    lbl["ref_xy"][1],
                    rot=lbl["ref_rot"],
                    hide=lbl["ref_hide"],
                    justify=lbl["ref_justify"],
                ),
                _make_property_node(
                    "Value",
                    value,
                    lbl["val_xy"][0],
                    lbl["val_xy"][1],
                    rot=lbl["val_rot"],
                    hide=lbl["val_hide"] if hide_value is None else hide_value,
                    justify=lbl["val_justify"],
                ),
                _make_property_node(
                    "Footprint",
                    effective_part.footprint if effective_part else "",
                    x,
                    y,
                    hide=True,
                ),
                _make_property_node(
                    "Datasheet",
                    effective_part.datasheet if effective_part else "~",
                    x,
                    y,
                    hide=True,
                ),
            ]
        )

        if effective_part is not None:
            if effective_part.description:
                node.append(
                    _make_property_node(
                        "Description", effective_part.description, x, y, hide=True
                    )
                )
            if effective_part.mpn:
                node.append(
                    _make_property_node("MPN", effective_part.mpn, x, y, hide=True)
                )
            if effective_part.manufacturer:
                node.append(
                    _make_property_node(
                        "Manufacturer", effective_part.manufacturer, x, y, hide=True
                    )
                )
            if effective_part.lcsc:
                node.append(
                    _make_property_node("LCSC", effective_part.lcsc, x, y, hide=True)
                )
            node.append(
                _make_property_node(
                    "JLCPCB_Class", effective_part.feeder_class, x, y, hide=True
                )
            )
            for k, v in effective_part.extra_properties.items():
                node.append(_make_property_node(k, v, x, y, hide=True))

        # Pins & world coordinates
        pins_map: dict[str, tuple[float, float]] = {}
        pins_by_name: dict[str, list[tuple[float, float]]] = {}
        for p in sym_def.pins_for_unit(unit):
            wx, wy = pin_world(x, y, p.x, p.y, rot=rot, mirror=mirror)
            pins_map[p.number] = (wx, wy)
            if p.name and p.name != "~":
                pins_by_name.setdefault(p.name, []).append((wx, wy))
            node.append(
                [sexp.Symbol("pin"), p.number, [sexp.Symbol("uuid"), _new_uuid()]]
            )

        node.append(
            [
                sexp.Symbol("instances"),
                [
                    sexp.Symbol("project"),
                    self.project_name,
                    [
                        sexp.Symbol("path"),
                        self.instance_path,
                        [sexp.Symbol("reference"), ref],
                        [sexp.Symbol("unit"), unit],
                    ],
                ],
            ]
        )
        self._placed_symbols.append(node)

        return PlacedSymbol(
            ref=ref,
            lib_id=lib_id,
            value=value,
            unit=unit,
            x=round(x, 4),
            y=round(y, 4),
            rot=rot,
            mirror=mirror,
            uuid=sym_uuid,
            pins=pins_map,
            pins_by_name=pins_by_name,
        )

    def add_power(
        self,
        lib_id: str,
        x: float,
        y: float,
        *,
        rot: float = 0.0,
        mirror: str | None = None,
        value: str | None = None,
        ref: str | None = None,
        label_side: str | None = None,
        hide_value: bool | None = None,
    ) -> PlacedSymbol:
        """Place a power or ``PWR_FLAG`` symbol with auto-numbered hidden reference."""
        sym_name = lib_id.split(":", 1)[-1]
        eff_val = value if value is not None else sym_name
        eff_hide_value = (sym_name == "PWR_FLAG") if hide_value is None else hide_value
        if ref is None:
            if sym_name == "PWR_FLAG":
                self._flg_counter += 1
                ref = f"#FLG{self._flg_counter:03d}"
            else:
                self._pwr_counter += 1
                ref = f"#PWR{self._pwr_counter:03d}"
        return self.add_symbol(
            lib_id,
            ref,
            eff_val,
            x,
            y,
            rot=rot,
            mirror=mirror,
            unit=1,
            label_side=label_side,
            hide_value=eff_hide_value,
            in_bom=False,
            on_board=False,
        )

    def add_wire(self, x1: float, y1: float, x2: float, y2: float) -> None:
        """Add a single 2-point wire segment."""
        self._wires.append(
            [
                sexp.Symbol("wire"),
                [
                    sexp.Symbol("pts"),
                    [sexp.Symbol("xy"), round(x1, 4), round(y1, 4)],
                    [sexp.Symbol("xy"), round(x2, 4), round(y2, 4)],
                ],
                [
                    sexp.Symbol("stroke"),
                    [sexp.Symbol("width"), 0],
                    [sexp.Symbol("type"), sexp.Symbol("default")],
                ],
                [sexp.Symbol("uuid"), _new_uuid()],
            ]
        )

    def add_wire_pts(self, pts: Sequence[tuple[float, float]]) -> None:
        """Add a polyline of consecutive 2-point wire segments."""
        for i in range(len(pts) - 1):
            self.add_wire(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])

    def add_junction(self, x: float, y: float) -> None:
        """Add a wire junction dot."""
        self._junctions.append(
            [
                sexp.Symbol("junction"),
                [sexp.Symbol("at"), round(x, 4), round(y, 4)],
                [sexp.Symbol("diameter"), 0],
                [sexp.Symbol("color"), 0, 0, 0, 0],
                [sexp.Symbol("uuid"), _new_uuid()],
            ]
        )

    def add_no_connect(self, x: float, y: float) -> None:
        """Add a no-connect flag."""
        self._no_connects.append(
            [
                sexp.Symbol("no_connect"),
                [sexp.Symbol("at"), round(x, 4), round(y, 4)],
                [sexp.Symbol("uuid"), _new_uuid()],
            ]
        )

    def add_label(
        self,
        name: str,
        x: float,
        y: float,
        *,
        rot: float = 0.0,
        justify: str | None = "left",
    ) -> None:
        """Add a local net label."""
        effects = _make_effects_node(justify=(justify, "bottom"))
        self._labels.append(
            [
                sexp.Symbol("label"),
                name,
                [sexp.Symbol("at"), round(x, 4), round(y, 4), rot],
                effects,
                [sexp.Symbol("uuid"), _new_uuid()],
            ]
        )

    def add_global_label(
        self,
        name: str,
        x: float,
        y: float,
        *,
        shape: str = "input",
        rot: float = 0.0,
        justify: str | None = "left",
    ) -> None:
        """Add a global net label."""
        effects = _make_effects_node(justify=(justify,))
        self._global_labels.append(
            [
                sexp.Symbol("global_label"),
                name,
                [sexp.Symbol("shape"), sexp.Symbol(shape)],
                [sexp.Symbol("at"), round(x, 4), round(y, 4), rot],
                effects,
                [sexp.Symbol("uuid"), _new_uuid()],
                _make_property_node(
                    "Intersheetrefs", "${INTERSHEET_REFS}", x, y, hide=True
                ),
            ]
        )

    def add_text(
        self,
        text: str,
        x: float,
        y: float,
        *,
        rot: float = 0.0,
        size: float = 1.27,
        bold: bool = False,
        justify: str | None = "left",
    ) -> None:
        """Add a free-form schematic note."""
        effects = _make_effects_node(size=size, bold=bold, justify=(justify,))
        self._texts.append(
            [
                sexp.Symbol("text"),
                text,
                [sexp.Symbol("exclude_from_sim"), sexp.Symbol("no")],
                [sexp.Symbol("at"), round(x, 4), round(y, 4), rot],
                effects,
                [sexp.Symbol("uuid"), _new_uuid()],
            ]
        )

    def add_rectangle(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        stroke_width: float = 0.254,
        stroke_type: str = "dash",
    ) -> None:
        """Add a graphical stage-boundary rectangle."""
        self._rectangles.append(
            [
                sexp.Symbol("rectangle"),
                [sexp.Symbol("start"), round(x1, 4), round(y1, 4)],
                [sexp.Symbol("end"), round(x2, 4), round(y2, 4)],
                [
                    sexp.Symbol("stroke"),
                    [sexp.Symbol("width"), stroke_width],
                    [sexp.Symbol("type"), sexp.Symbol(stroke_type)],
                ],
                [sexp.Symbol("fill"), [sexp.Symbol("type"), sexp.Symbol("none")]],
                [sexp.Symbol("uuid"), _new_uuid()],
            ]
        )

    def build_ast(self) -> list[Any]:
        """Build the complete KiCad 10 ``.kicad_sch`` S-expression AST."""
        title_block: list[Any] = [
            sexp.Symbol("title_block"),
            [sexp.Symbol("title"), self.title],
            [sexp.Symbol("date"), self.date],
            [sexp.Symbol("rev"), self.rev],
        ]
        for idx in sorted(self.comments):
            title_block.append([sexp.Symbol("comment"), idx, self.comments[idx]])

        lib_symbols: list[Any] = [sexp.Symbol("lib_symbols")]
        for lib_id in sorted(self._lib_defs):
            lib_symbols.append(copy.deepcopy(self._lib_defs[lib_id].ast))

        root: list[Any] = [
            sexp.Symbol("kicad_sch"),
            [sexp.Symbol("version"), 20250114],
            [sexp.Symbol("generator"), "eeschema"],
            [sexp.Symbol("generator_version"), "10.0"],
            [sexp.Symbol("uuid"), self.root_uuid],
            [sexp.Symbol("paper"), self.paper],
            title_block,
            lib_symbols,
        ]
        root.extend(self._rectangles)
        root.extend(self._texts)
        root.extend(self._junctions)
        root.extend(self._no_connects)
        root.extend(self._wires)
        root.extend(self._labels)
        root.extend(self._global_labels)
        root.extend(self._placed_symbols)
        root.append(
            [
                sexp.Symbol("sheet_instances"),
                [sexp.Symbol("path"), "/", [sexp.Symbol("page"), "1"]],
            ]
        )
        root.append([sexp.Symbol("embedded_fonts"), sexp.Symbol("no")])
        return root

    def to_sexp(self) -> str:
        """Serialize the schematic to KiCad 10 S-expression text."""
        return sexp.dumps(self.build_ast())

    def write(
        self,
        path: Path | str,
        *,
        lint: bool = True,
        strict_bom: bool = False,
        scaffold_pro: bool = False,
        fab_preset: str = "jlcpcb-2layer-std",
    ) -> sch_lint.LintReport:
        """Auto-lint and write ``.kicad_sch`` (and optionally scaffold ``.kicad_pro``)."""
        text = self.to_sexp()
        report = (
            sch_lint.lint_schematic_text(text, strict_bom=strict_bom)
            if lint
            else sch_lint.LintReport()
        )
        if lint and not report.ok:
            raise SchematicLintError(report)

        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")

        if scaffold_pro:
            pro_path = out_path.with_suffix(".kicad_pro")
            if not pro_path.exists():
                write_kicad_pro_scaffold(pro_path, fab_preset=fab_preset)

        return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="KiCad 10 schematic builder helper and symbol inspector."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_insp = sub.add_parser(
        "inspect-symbol", help="Inspect a KiCad .kicad_sym symbol definition"
    )
    p_insp.add_argument(
        "lib_id", help="Symbol identifier in Library:Symbol form (e.g. Device:R)"
    )
    p_insp.add_argument(
        "--project-dir", default=None, help="Project directory containing sym-lib-table"
    )
    p_insp.add_argument(
        "--symbol-dir",
        action="append",
        default=None,
        help="Additional directory containing .kicad_sym files (repeatable)",
    )
    p_insp.add_argument(
        "--json", action="store_true", dest="as_json", help="Emit JSON output"
    )

    args = parser.parse_args(argv)
    if args.command == "inspect-symbol":
        sym = inspect_symbol(
            args.lib_id,
            project_dir=args.project_dir,
            symbol_dirs=args.symbol_dir,
        )
        if args.as_json:
            print(json.dumps(sym.to_dict(), indent=2))
        else:
            ext = f" (extends {sym.extends})" if sym.extends else ""
            pwr = " [power]" if sym.is_power else ""
            print(f"{sym.lib_id}{ext}{pwr} — units: {sym.units}")
            for u in sym.units:
                bb = sym.body_bbox(u)
                bb_str = (
                    f"bbox=({bb.min_x}, {bb.min_y})..({bb.max_x}, {bb.max_y})"
                    if bb
                    else "bbox=none"
                )
                print(f"  Unit {u} ({bb_str}):")
                for p in sym.pins_for_unit(u):
                    print(
                        f"    pin {p.number:>4} ({p.name:<12}) at ({p.x:>6.2f}, {p.y:>6.2f}) "
                        f"len={p.length:.2f} ang={p.angle:.0f} [{p.electrical_type}]"
                    )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
