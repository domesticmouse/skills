"""KiCad 10 S-expression netlist export and structured (components, nets) parser.

Python 3.9+ stdlib-only. Exposes pure-Python :func:`parse_netlist_sexp` for unit tests
and :func:`export_netlist` backed by ``kicad-cli sch export netlist --format kicadsexpr``.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import sexp, toolchain

_FALSY_FLAGS = {"no", "false", "0", "off"}


@dataclass(frozen=True)
class NetPin:
    """A single component pin attached to a net."""

    ref: str
    pin: str
    pinfunction: str = ""
    pintype: str = ""


@dataclass
class NetRecord:
    """A resolved electrical net with all connected pins."""

    code: str
    name: str
    net_class: str = "Default"
    nodes: list[NetPin] = field(default_factory=list)


@dataclass
class ComponentRecord:
    """A resolved schematic component with BOM properties, DNP flag, and pin-to-net map."""

    ref: str
    value: str
    footprint: str
    lib: str = ""
    part: str = ""
    description: str = ""
    sheet_path: str = "/"
    dnp: bool = False
    exclude_from_bom: bool = False
    exclude_from_board: bool = False
    properties: dict[str, str] = field(default_factory=dict)
    pins: dict[str, str] = field(default_factory=dict)


@dataclass
class Netlist:
    """Structured representation of a KiCad S-expression netlist."""

    components: dict[str, ComponentRecord] = field(default_factory=dict)
    nets: dict[str, NetRecord] = field(default_factory=dict)
    source: str = ""
    tool: str = ""

    def pin_net(self, ref: str, pin: str) -> Optional[str]:
        """Return the net name connected to *ref* pin *pin*, or None."""
        comp = self.components.get(ref)
        if comp is None:
            return None
        return comp.pins.get(str(pin))

    def net_pins(self, net_name: str) -> list[NetPin]:
        """Return all :class:`NetPin` entries attached to *net_name*."""
        net = self.nets.get(net_name)
        return list(net.nodes) if net is not None else []

    def connected_components(self, net_name: str) -> list[str]:
        """Return sorted unique component references connected to *net_name*."""
        return sorted({node.ref for node in self.net_pins(net_name)})


def _is_flag_property_enabled(value: Optional[str]) -> bool:
    """KiCad netlist boolean marker properties use empty value '' or truthy string."""
    if value is None:
        return True
    cleaned = value.strip().lower()
    if cleaned == "":
        return True
    return cleaned not in _FALSY_FLAGS


def _parse_component(comp_node: list) -> Optional[ComponentRecord]:
    ref = sexp.atom(comp_node, "ref")
    if not ref:
        return None

    value = sexp.atom(comp_node, "value", "") or ""
    footprint = sexp.atom(comp_node, "footprint", "") or ""

    lib = ""
    part = ""
    description = ""
    libsource = sexp.find_first(comp_node, "libsource")
    if libsource is not None:
        lib = sexp.atom(libsource, "lib", "") or ""
        part = sexp.atom(libsource, "part", "") or ""
        description = sexp.atom(libsource, "description", "") or ""

    sheet_path = "/"
    sheetpath = sexp.find_first(comp_node, "sheetpath")
    if sheetpath is not None:
        sheet_path = sexp.atom(sheetpath, "names", "/") or "/"

    dnp = False
    exclude_from_bom = False
    exclude_from_board = False

    # Direct flag nodes: (dnp), (dnp yes), (exclude_from_bom), (exclude_from_board)
    for flag_tag in ("dnp", "exclude_from_bom", "exclude_from_board"):
        flag_node = sexp.find_first(comp_node, flag_tag)
        if flag_node is not None:
            flag_val = str(flag_node[1]) if len(flag_node) >= 2 else ""
            enabled = _is_flag_property_enabled(flag_val)
            if flag_tag == "dnp":
                dnp = enabled
            elif flag_tag == "exclude_from_bom":
                exclude_from_bom = enabled
            elif flag_tag == "exclude_from_board":
                exclude_from_board = enabled

    properties: dict[str, str] = {}

    # 1. Legacy/companion (fields (field (name "K") "V"))
    fields_node = sexp.find_first(comp_node, "fields")
    if fields_node is not None:
        for fld in sexp.find_all(fields_node, "field"):
            fname = sexp.atom(fld, "name")
            if not fname:
                continue
            # Value is the scalar element after (name "...")
            fval = ""
            for item in fld[1:]:
                if not isinstance(item, list):
                    fval = str(item)
                    break
            if fval != "":
                properties[fname] = fval
                if fname.lower() == "dnp" and fval.strip().lower() not in _FALSY_FLAGS:
                    dnp = True

    # 2. KiCad 8/9/10 (property (name "K") (value "V"))
    for prop in sexp.find_all(comp_node, "property"):
        pname = sexp.atom(prop, "name")
        if not pname:
            continue
        pval = sexp.atom(prop, "value", "")
        pval_str = "" if pval is None else pval
        low = pname.lower()
        if low == "dnp":
            if _is_flag_property_enabled(pval_str):
                dnp = True
            continue
        if low == "exclude_from_bom":
            if _is_flag_property_enabled(pval_str):
                exclude_from_bom = True
            continue
        if low == "exclude_from_board":
            if _is_flag_property_enabled(pval_str):
                exclude_from_board = True
            continue
        if pval_str != "" or pname not in properties:
            properties[pname] = pval_str

    return ComponentRecord(
        ref=ref,
        value=value,
        footprint=footprint,
        lib=lib,
        part=part,
        description=description,
        sheet_path=sheet_path,
        dnp=dnp,
        exclude_from_bom=exclude_from_bom,
        exclude_from_board=exclude_from_board,
        properties=properties,
    )


def parse_netlist_sexp(text: str) -> Netlist:
    """Parse a KiCad S-expression netlist string into a :class:`Netlist`."""
    root = sexp.parse(text)
    if not sexp.is_tagged(root, "export"):
        raise sexp.SexpError(f"Expected '(export ...)' netlist root, got {root[0]!r}")

    source = ""
    tool = ""
    design = sexp.find_first(root, "design")
    if design is not None:
        source = sexp.atom(design, "source", "") or ""
        tool = sexp.atom(design, "tool", "") or ""

    components: dict[str, ComponentRecord] = {}
    comps_section = sexp.find_first(root, "components")
    if comps_section is not None:
        for comp_node in sexp.find_all(comps_section, "comp"):
            rec = _parse_component(comp_node)
            if rec is not None:
                components[rec.ref] = rec

    nets: dict[str, NetRecord] = {}
    nets_section = sexp.find_first(root, "nets")
    if nets_section is not None:
        for net_node in sexp.find_all(nets_section, "net"):
            code = sexp.atom(net_node, "code", "") or ""
            name = sexp.atom(net_node, "name", "") or ""
            net_class = sexp.atom(net_node, "class", "Default") or "Default"
            pins: list[NetPin] = []
            for node in sexp.find_all(net_node, "node"):
                nref = sexp.atom(node, "ref", "") or ""
                npin = sexp.atom(node, "pin", "") or ""
                if not nref or not npin:
                    continue
                pin_entry = NetPin(
                    ref=nref,
                    pin=npin,
                    pinfunction=sexp.atom(node, "pinfunction", "") or "",
                    pintype=sexp.atom(node, "pintype", "") or "",
                )
                pins.append(pin_entry)
                if nref in components:
                    components[nref].pins[npin] = name
            nets[name] = NetRecord(
                code=code,
                name=name,
                net_class=net_class,
                nodes=pins,
            )

    return Netlist(components=components, nets=nets, source=source, tool=tool)


def export_netlist(
    sch_path: Path | str, *, timeout: Optional[float] = 60.0
) -> Netlist:
    """Export *sch_path* via ``kicad-cli sch export netlist --format kicadsexpr`` and parse it."""
    sch = Path(sch_path).resolve()
    if not sch.is_file():
        raise FileNotFoundError(f"Schematic file not found: {sch}")

    with tempfile.TemporaryDirectory(prefix="kicad_hw_netlist_") as tmpdir:
        out_net = Path(tmpdir) / f"{sch.stem}.net"
        toolchain.run_kicad_cli(
            [
                "sch",
                "export",
                "netlist",
                "--format",
                "kicadsexpr",
                "-o",
                str(out_net),
                str(sch),
            ],
            check=True,
            timeout=timeout,
        )
        text = out_net.read_text(encoding="utf-8")
    return parse_netlist_sexp(text)
