#!/usr/bin/env python3
"""Cross-stage static analog boundary auditor (ASV-001..ASV-005).

Python 3.9+ stdlib-only. Inspects a KiCad 10 ``.kicad_sch`` + S-expression netlist
(with optional ``kicad-happy`` analysis JSON enrichment) in <1 s and checks:

- **ASV-001 (AC-coupling settling):** Reports f_c, tau, and 5*tau (``info``) for
  series-C / shunt-R stage boundaries; escalates to ``warn`` when 5*tau exceeds
  ``--max-settling-s`` (default 1.0 s).
- **ASV-002 (High-Z node vs. diode leakage/capacitance):** Warns when a power
  Schottky or high-leakage/high-Cjo diode (I_R > 1 uA or C_jo > 20 pF) sits on a
  signal node with DC impedance >= ``--high-z-ohms`` (default 100 kOhm), suggesting
  low-leakage small-signal alternatives (1N4148W, BAV199, BAT54).
- **ASV-003 (Inter-stage passive loading):** Warns when a passive divider,
  potentiometer wiper, or RC stage feeds a downstream resistive stage with
  Z_in < ``--min-load-ratio`` * Z_out (default 10x).
- **ASV-004 (Op-amp capacitive load across pot extremes):** Warns when a low-Z
  op-amp output drives a shunt capacitor >= ``--max-opamp-cload-nf`` (default
  1.0 nF) directly or across a 3-pin potentiometer wiper extreme (0%/100%)
  without a >= 47 Ohm series isolation resistor.
- **ASV-005 (BJT reverse V_EBO clamp advisory):** Info advisory when a BJT base
  is driven from an op-amp output or bipolar-rail stage without a local
  anti-parallel base-emitter clamp diode, citing v1.4 ``transistor.vebo_max``
  when available.

Exit code: 0 on pass/info/warn by default; non-zero on structural errors or ``--strict``.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import deque
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
from kicad_hw import netlist as hw_netlist
from kicad_hw.netlist import ComponentRecord, Netlist, NetPin

# ---------------------------------------------------------------------------
# Engineering value parsing
# ---------------------------------------------------------------------------

_SI_MULTIPLIERS: dict[str, float] = {
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,
    "μ": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "Meg": 1e6,
    "MEG": 1e6,
    "G": 1e9,
}

# Match standard engineering values like "4.7uF", "1M", "10k", "220R", "100k GAIN"
_ENG_RE = re.compile(
    r"^\s*([+-]?\d+(?:\.\d+)?)\s*(Meg|MEG|[fpnuµμmkKMG])?\s*([ΩohmFHrR]|ohm|Ohm|OHM)?(?:\b|$|\s)"
)
# Match European RKM notation like "4k7", "1M5", "2R2", "4u7", "100n", "47p"
_RKM_RE = re.compile(r"^\s*(\d+)([RrkKMmuµμnp])(\d+)(?:\b|$|\s)")


def parse_eng_value(raw: str) -> float | None:
    """Parse a KiCad component value string (e.g. ``'4.7uF'``, ``'1M'``, ``'4k7'``, ``'100k GAIN'``)."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None

    m_rkm = _RKM_RE.match(text)
    if m_rkm:
        whole, prefix, frac = m_rkm.groups()
        val = float(f"{whole}.{frac}")
        if prefix in ("R", "r"):
            return val
        mult = _SI_MULTIPLIERS.get(prefix, 1.0)
        return val * mult

    m = _ENG_RE.match(text)
    if not m:
        return None
    num_s, prefix, unit = m.groups()
    try:
        val = float(num_s)
    except ValueError:
        return None

    # Disambiguate "100m" vs "100M": lowercase m = milli, uppercase M = mega
    if prefix:
        mult = _SI_MULTIPLIERS.get(prefix)
        if mult is None:
            return None
        return val * mult

    # Bare number (e.g. "220", "1000") or with unit only ("220R", "100Ω")
    if unit or re.match(r"^\s*[+-]?\d+(?:\.\d+)?(?:\s|$)", text):
        return val
    return None


# ---------------------------------------------------------------------------
# Diode leakage / capacitance database for ASV-002
# ---------------------------------------------------------------------------

# High-leakage / high-capacitance diodes (I_R > 1 uA or C_jo > 20 pF)
HIGH_LEAKAGE_DIODES: dict[str, dict[str, Any]] = {
    "B5819": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "1N5819": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "1N5817": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 20V power Schottky"},
    "1N5818": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 30V power Schottky"},
    "1N5820": {"ir_ua": 1000.0, "cjo_pf": 250.0, "family": "3A 20V power Schottky"},
    "1N5821": {"ir_ua": 1000.0, "cjo_pf": 250.0, "family": "3A 30V power Schottky"},
    "1N5822": {"ir_ua": 1000.0, "cjo_pf": 250.0, "family": "3A 40V power Schottky"},
    "SS12": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 20V power Schottky"},
    "SS14": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "SS16": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 60V power Schottky"},
    "SS24": {"ir_ua": 500.0, "cjo_pf": 180.0, "family": "2A 40V power Schottky"},
    "SS34": {"ir_ua": 1000.0, "cjo_pf": 250.0, "family": "3A 40V power Schottky"},
    "SS54": {"ir_ua": 1000.0, "cjo_pf": 350.0, "family": "5A 40V power Schottky"},
    "SK34": {"ir_ua": 1000.0, "cjo_pf": 250.0, "family": "3A 40V power Schottky"},
    "MBR0520": {"ir_ua": 75.0, "cjo_pf": 170.0, "family": "0.5A 20V Schottky"},
    "MBR0530": {"ir_ua": 130.0, "cjo_pf": 170.0, "family": "0.5A 30V Schottky"},
    "MBR0540": {"ir_ua": 20.0, "cjo_pf": 170.0, "family": "0.5A 40V Schottky"},
    "MBR120": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 20V power Schottky"},
    "MBR140": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "MBRS140": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "MBRS340": {"ir_ua": 2000.0, "cjo_pf": 250.0, "family": "3A 40V power Schottky"},
    "SB140": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "SB540": {"ir_ua": 1000.0, "cjo_pf": 300.0, "family": "5A 40V power Schottky"},
    "SR140": {"ir_ua": 500.0, "cjo_pf": 110.0, "family": "1A 40V power Schottky"},
    "SR340": {"ir_ua": 1000.0, "cjo_pf": 250.0, "family": "3A 40V power Schottky"},
    "1N4001": {"ir_ua": 5.0, "cjo_pf": 30.0, "family": "1A silicon rectifier"},
    "1N4002": {"ir_ua": 5.0, "cjo_pf": 30.0, "family": "1A silicon rectifier"},
    "1N4004": {"ir_ua": 5.0, "cjo_pf": 30.0, "family": "1A silicon rectifier"},
    "1N4007": {"ir_ua": 5.0, "cjo_pf": 30.0, "family": "1A silicon rectifier"},
    "S1M": {"ir_ua": 5.0, "cjo_pf": 30.0, "family": "1A silicon rectifier"},
}

LOW_LEAKAGE_SUGGESTION = (
    "Replace with a low-leakage, low-capacitance small-signal diode "
    "(e.g., 1N4148W, BAV199, or BAT54)."
)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class AuditFinding:
    """A single cross-stage static audit finding."""

    rule_id: str
    severity: str  # "info", "warn", "error"
    net: str
    components: list[str]
    message: str
    metrics: dict[str, Any] = field(default_factory=dict)
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AuditReport:
    """Structured result of running stage_audit on a schematic or netlist."""

    schematic: str
    status: str  # "pass", "warn", "error"
    findings: list[AuditFinding]
    summary: dict[str, int]
    thresholds: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schematic": self.schematic,
            "status": self.status,
            "summary": dict(self.summary),
            "thresholds": dict(self.thresholds),
            "findings": [f.to_dict() for f in self.findings],
        }


# ---------------------------------------------------------------------------
# Net & component classification helpers
# ---------------------------------------------------------------------------

_GND_NET_RE = re.compile(
    r"^(?:GND|AGND|DGND|PGND|VSS|GNDA|GNDD|0V|COM|EARTH)(?:_.*)?$", re.IGNORECASE
)
_POWER_NET_RE = re.compile(
    r"^(?:[+-]\d+(?:\.\d+)?V.*|V(?:CC|DD|EE|BUS|BAT|IN|OUT|REG|REF|PWR|SYS|ANA|DIG).*|PWR.*)$",
    re.IGNORECASE,
)
_POWER_CONN_RE = re.compile(
    r"(?:PWR|POWER|BARREL|DC_IN|SUPPLY|EURORACK|DOEPFER|CONN_02X05|IDC[-_]?HEADER[-_]?2X05)",
    re.IGNORECASE,
)
_FUSE_OR_PTC_RE = re.compile(r"(?:FUSE|POLYFUSE|PTC)", re.IGNORECASE)
_FERRITE_OR_IND_RE = re.compile(r"(?:FERRITE|BEAD|INDUCTOR|CHOKE)", re.IGNORECASE)


def _is_gnd_net(name: str) -> bool:
    return bool(_GND_NET_RE.match(name.lstrip("/")))


def _is_power_net(name: str) -> bool:
    stripped = name.lstrip("/")
    return _is_gnd_net(stripped) or bool(_POWER_NET_RE.match(stripped))


def _is_resistor(comp: ComponentRecord) -> bool:
    if comp.dnp:
        return False
    if comp.ref.startswith("RV") or "pot" in comp.part.lower():
        return False
    return bool(re.match(r"^R\d", comp.ref)) or comp.part in ("R", "R_Small", "R_US")


def _is_potentiometer(comp: ComponentRecord) -> bool:
    if comp.dnp:
        return False
    return (
        comp.ref.startswith("RV")
        or "potentiometer" in comp.part.lower()
        or comp.part.lower().startswith("r_pot")
    )


def _is_capacitor(comp: ComponentRecord) -> bool:
    if comp.dnp:
        return False
    return bool(re.match(r"^C\d", comp.ref)) or comp.part.startswith("C")


_BJT_PART_PREFIXES: tuple[str, ...] = (
    "2N",
    "BC",
    "MMBT",
    "S8050",
    "S8550",
    "SS8050",
    "SS8550",
    "PN2222",
    "2SC",
    "2SA",
)
_NEG_RAIL_RE = re.compile(r"^(?:-\d+(?:\.\d+)?V.*|VEE|NEG\d+|N\d+V.*)$", re.IGNORECASE)


def _is_diode(comp: ComponentRecord) -> bool:
    if comp.dnp:
        return False
    if comp.part.upper() == "LED" or comp.value.upper().startswith("LED"):
        return False
    return (
        bool(re.match(r"^(?:D|VD|CR)\d", comp.ref.upper()))
        or "diode" in comp.lib.lower()
    )


def _is_bjt(comp: ComponentRecord) -> bool:
    if comp.dnp:
        return False
    ref_u = comp.ref.upper()
    if not re.match(r"^(?:Q|VT)\d", ref_u):
        return False
    lib_l = comp.lib.lower()
    if "transistor_bjt" in lib_l:
        return True
    if "fet" in lib_l or "mos" in lib_l:
        return False
    for raw in (comp.properties.get("MPN", ""), comp.value, comp.part):
        up = re.sub(r"[^A-Z0-9]", "", raw.upper())
        if up and any(up.startswith(pfx) for pfx in _BJT_PART_PREFIXES):
            return True
    return False


def _is_negative_rail(name: str) -> bool:
    return bool(_NEG_RAIL_RE.match(name.lstrip("/")))


def _is_opamp_or_ic(comp: ComponentRecord) -> bool:
    return bool(re.match(r"^U\d", comp.ref)) or "amplifier" in comp.lib.lower()


def _is_power_connector(comp: ComponentRecord) -> bool:
    haystack = (
        f"{comp.ref} {comp.value} {comp.part} {comp.footprint} {comp.description}"
    )
    return bool(_POWER_CONN_RE.search(haystack))


def _is_power_entry_companion(comp: ComponentRecord) -> bool:
    """Return True if *comp* is a passive power-entry companion (cap, PTC fuse, ferrite bead)."""
    if comp.dnp:
        return False
    if _is_capacitor(comp):
        return True
    haystack = f"{comp.value} {comp.part} {comp.footprint} {comp.description}"
    if re.match(
        r"^(?:F\d|PTC\d|RT\d)", comp.ref, re.IGNORECASE
    ) or _FUSE_OR_PTC_RE.search(haystack):
        return True
    return bool(
        re.match(r"^(?:FB\d|L\d)", comp.ref, re.IGNORECASE)
        or _FERRITE_OR_IND_RE.search(haystack)
    )


def _is_high_leakage_diode(comp: ComponentRecord) -> dict[str, Any] | None:
    """Return leakage/capacitance specs if *comp* is a high-leakage or high-Cjo diode."""
    if not _is_diode(comp):
        return None
    candidates = [
        comp.properties.get("MPN", ""),
        comp.value,
        comp.part,
    ]
    for raw in candidates:
        up = re.sub(r"[^A-Z0-9]", "", raw.upper())
        if not up:
            continue
        for prefix, spec in HIGH_LEAKAGE_DIODES.items():
            if (up.startswith(prefix) or prefix in up) and (
                spec["ir_ua"] > 1.0 or spec["cjo_pf"] > 20.0
            ):
                return dict(spec, matched_key=prefix)
    return None


def _is_low_z_pin(pin: NetPin, comp: ComponentRecord | None) -> bool:
    """Return True if *pin* is an active low-impedance output (e.g. op-amp output)."""
    if pin.pintype in ("output", "power_out"):
        return True
    return bool(
        comp is not None
        and _is_opamp_or_ic(comp)
        and pin.pinfunction.upper() in ("OUT", "VO", "VOUT")
    )


def _is_virtual_ground_net(net_name: str, nl: Netlist) -> bool:
    """Heuristic: a net connected to an op-amp inverting input ('-') with feedback resistor."""
    net = nl.nets.get(net_name)
    if net is None:
        return False
    has_inv_in = False
    for node in net.nodes:
        comp = nl.components.get(node.ref)
        if comp is None or not _is_opamp_or_ic(comp):
            continue
        if node.pinfunction == "-" or (node.pintype == "input" and "--" in net_name):
            has_inv_in = True
            break
    if not has_inv_in:
        return False
    # Check if there is a feedback resistor or direct unity feedback to an output
    for node in net.nodes:
        comp = nl.components.get(node.ref)
        if comp is None:
            continue
        if _is_low_z_pin(node, comp):
            return True
        if _is_resistor(comp) or _is_potentiometer(comp):
            for other_net in comp.pins.values():
                if other_net == net_name:
                    continue
                other = nl.nets.get(other_net)
                if other and any(
                    _is_low_z_pin(n, nl.components.get(n.ref)) for n in other.nodes
                ):
                    return True
    return False


def _is_power_input_net(net_name: str, nl: Netlist) -> bool:
    """Return True if *net_name* only connects power-input connectors, RPP diodes, and passive power-entry companions."""
    net = nl.nets.get(net_name)
    if net is None:
        return False
    has_power_conn = False
    for node in net.nodes:
        comp = nl.components.get(node.ref)
        if comp is None:
            continue
        if _is_power_connector(comp):
            has_power_conn = True
            continue
        if _is_diode(comp) or _is_power_entry_companion(comp):
            continue
        # Any signal resistor, IC, audio jack, or pot means this is NOT purely a power-input net
        return False
    return has_power_conn


def _parallel(resistances: Sequence[float]) -> float:
    """Return parallel combination of positive resistances, or math.inf if empty."""
    inv = 0.0
    for r in resistances:
        if r <= 0.0:
            return 0.0
        if math.isfinite(r):
            inv += 1.0 / r
    return (1.0 / inv) if inv > 0.0 else math.inf


def _estimate_dc_impedance(
    start_net: str,
    nl: Netlist,
    *,
    exclude_refs: set[str] | None = None,
    max_depth: int = 4,
    include_virtual_gnd: bool = True,
) -> tuple[float, list[str]]:
    """Estimate DC impedance from *start_net* to ground/rails/low-Z outputs via resistive paths.

    Ignores capacitors (DC open) and reverse-biased diodes. Returns ``(z_ohms, shunt_refs)``.
    """
    excluded = exclude_refs or set()

    def _walk(
        net_name: str, depth: int, visited_nets: frozenset[str]
    ) -> tuple[float, list[str]]:
        if _is_power_net(net_name):
            return 0.0, []
        if (
            include_virtual_gnd
            and net_name != start_net
            and _is_virtual_ground_net(net_name, nl)
        ):
            return 0.0, []

        net = nl.nets.get(net_name)
        if net is None:
            return math.inf, []

        # Direct low-Z driver on this net
        for node in net.nodes:
            if node.ref in excluded:
                continue
            comp = nl.components.get(node.ref)
            if _is_low_z_pin(node, comp):
                return 100.0, [node.ref]

        if depth <= 0:
            return math.inf, []

        branch_z: list[float] = []
        branch_refs: list[str] = []

        for node in net.nodes:
            if node.ref in excluded:
                continue
            comp = nl.components.get(node.ref)
            if comp is None:
                continue

            if _is_resistor(comp):
                r_val = parse_eng_value(comp.value)
                if r_val is None or r_val <= 0:
                    continue
                other_nets = [
                    n for p, n in comp.pins.items() if p != node.pin and n != net_name
                ]
                for other in other_nets:
                    if other in visited_nets:
                        continue
                    z_rem, r_refs = _walk(other, depth - 1, visited_nets | {other})
                    if math.isfinite(z_rem):
                        branch_z.append(r_val + z_rem)
                        branch_refs.append(comp.ref)
                        branch_refs.extend(r_refs)

            elif _is_potentiometer(comp):
                r_pot = parse_eng_value(comp.value)
                if r_pot is None or r_pot <= 0:
                    continue
                # Rheostat (2 pins tied) or 3-pin pot: use half-pot worst-case for wiper, full for end
                other_nets = sorted(
                    {n for p, n in comp.pins.items() if p != node.pin and n != net_name}
                )
                r_step = (
                    (r_pot * 0.5) if node.pin == "2" and len(other_nets) == 2 else r_pot
                )
                for other in other_nets:
                    if other in visited_nets:
                        continue
                    z_rem, r_refs = _walk(other, depth - 1, visited_nets | {other})
                    if math.isfinite(z_rem):
                        branch_z.append(r_step + z_rem)
                        branch_refs.append(comp.ref)
                        branch_refs.extend(r_refs)

        if not branch_z:
            return math.inf, []
        # Deduplicate refs preserving order
        seen: set[str] = set()
        uniq_refs = [r for r in branch_refs if not (r in seen or seen.add(r))]
        return _parallel(branch_z), uniq_refs

    return _walk(start_net, max_depth, frozenset({start_net}))


# ---------------------------------------------------------------------------
# Rule implementations
# ---------------------------------------------------------------------------


def _check_asv001(nl: Netlist, max_settling_s: float) -> list[AuditFinding]:
    """ASV-001: AC-coupling boundary settling time (series C x shunt R)."""
    findings: list[AuditFinding] = []
    for ref in sorted(nl.components):
        comp = nl.components[ref]
        if not _is_capacitor(comp):
            continue
        c_val = parse_eng_value(comp.value)
        if c_val is None or c_val <= 0:
            continue
        pin_nets = list(comp.pins.values())
        if len(pin_nets) != 2:
            continue
        n1, n2 = pin_nets[0], pin_nets[1]
        # Skip decoupling / shunt capacitors tied to GND or power rails
        if _is_power_net(n1) or _is_power_net(n2) or n1 == n2:
            continue

        # Evaluate each signal side of the series capacitor for shunt bias resistance
        for side_net in (n1, n2):
            z_shunt, shunt_refs = _estimate_dc_impedance(
                side_net, nl, exclude_refs={ref}, max_depth=3
            )
            if not math.isfinite(z_shunt) or z_shunt <= 0:
                continue
            # Skip side driven directly by an op-amp output (no shunt resistor)
            if z_shunt <= 150.0 and all(
                _is_opamp_or_ic(nl.components[r])
                for r in shunt_refs
                if r in nl.components
            ):
                continue

            tau = z_shunt * c_val
            settling_5tau = 5.0 * tau
            fc = 1.0 / (2.0 * math.pi * tau) if tau > 0 else math.inf
            severity = "warn" if settling_5tau > max_settling_s else "info"
            comps = [ref] + [r for r in shunt_refs if r != ref]
            msg = (
                f"AC-coupling boundary {ref} ({comp.value}) on {side_net} with "
                f"R_shunt={z_shunt:.4g} Ω: f_c={fc:.4g} Hz, tau={tau:.4g} s, "
                f"5*tau={settling_5tau:.4g} s"
            )
            suggestion = ""
            if severity == "warn":
                msg += f" (exceeds {max_settling_s:.4g} s threshold)"
                suggestion = (
                    f"Reduce {ref} or shunt resistance so 5*tau <= {max_settling_s:.4g} s, "
                    "or document intentional sub-Hz settling in the verification report."
                )
            findings.append(
                AuditFinding(
                    rule_id="ASV-001",
                    severity=severity,
                    net=side_net,
                    components=comps,
                    message=msg,
                    metrics={
                        "cap_ref": ref,
                        "c_farads": c_val,
                        "r_ohms": z_shunt,
                        "fc_hz": fc,
                        "tau_s": tau,
                        "settling_5tau_s": settling_5tau,
                    },
                    suggestion=suggestion,
                )
            )
    return findings


def _check_asv002(nl: Netlist, high_z_ohms: float) -> list[AuditFinding]:
    """ASV-002: High-Z signal node vs. high-leakage / high-capacitance diode."""
    findings: list[AuditFinding] = []
    for ref in sorted(nl.components):
        comp = nl.components[ref]
        spec = _is_high_leakage_diode(comp)
        if spec is None:
            continue

        # Inspect every non-power net connected to this diode
        candidate_nets = sorted({n for n in comp.pins.values() if not _is_power_net(n)})
        for sig_net in candidate_nets:
            if _is_power_input_net(sig_net, nl):
                continue

            z_dc, shunt_refs = _estimate_dc_impedance(
                sig_net, nl, exclude_refs={ref}, max_depth=4
            )
            if z_dc < high_z_ohms:
                continue

            z_display = (
                "unbounded (open/AC-coupled at DC)"
                if not math.isfinite(z_dc)
                else f"{z_dc:.4g} Ω"
            )
            findings.append(
                AuditFinding(
                    rule_id="ASV-002",
                    severity="warn",
                    net=sig_net,
                    components=[ref] + shunt_refs,
                    message=(
                        f"High-leakage/high-Cjo diode {ref} ({comp.value or comp.part}, "
                        f"I_R≈{spec['ir_ua']:.0f} uA, C_jo≈{spec['cjo_pf']:.0f} pF) on "
                        f"high-Z signal node {sig_net} (Z_dc={z_display}, threshold={high_z_ohms:.4g} Ω)"
                    ),
                    metrics={
                        "diode_ref": ref,
                        "diode_part": comp.properties.get("MPN")
                        or comp.value
                        or comp.part,
                        "ir_ua": spec["ir_ua"],
                        "cjo_pf": spec["cjo_pf"],
                        "z_dc_ohms": z_dc if math.isfinite(z_dc) else "unbounded",
                    },
                    suggestion=LOW_LEAKAGE_SUGGESTION,
                )
            )
    return findings


def _check_asv003(nl: Netlist, min_load_ratio: float) -> list[AuditFinding]:
    """ASV-003: Inter-stage passive loading (Z_in < min_load_ratio * Z_out)."""
    findings: list[AuditFinding] = []
    reported_nets: set[str] = set()

    # 1. Potentiometer wipers feeding a downstream resistive load
    for ref in sorted(nl.components):
        comp = nl.components[ref]
        if not _is_potentiometer(comp):
            continue
        r_pot = parse_eng_value(comp.value)
        if r_pot is None or r_pot <= 0:
            continue
        wiper_net = comp.pins.get("2")
        end1_net = comp.pins.get("1")
        end3_net = comp.pins.get("3")
        if not wiper_net or _is_power_net(wiper_net):
            continue
        # Skip rheostat wiring (wiper tied directly to pin 1 or pin 3)
        if wiper_net == end1_net or wiper_net == end3_net:
            continue
        if not end1_net or not end3_net:
            continue

        z_end1, _ = _estimate_dc_impedance(
            end1_net, nl, exclude_refs={ref}, max_depth=2
        )
        z_end3, _ = _estimate_dc_impedance(
            end3_net, nl, exclude_refs={ref}, max_depth=2
        )
        if not (math.isfinite(z_end1) and math.isfinite(z_end3)):
            continue
        # Worst-case Thevenin Z_out at center wiper (50%)
        z_out = _parallel([z_end1 + 0.5 * r_pot, z_end3 + 0.5 * r_pot])
        if not math.isfinite(z_out) or z_out <= 0:
            continue

        z_in, load_refs = _estimate_dc_impedance(
            wiper_net, nl, exclude_refs={ref}, max_depth=3
        )
        if not math.isfinite(z_in) or z_in <= 0:
            continue
        ratio = z_in / z_out
        if ratio < min_load_ratio:
            reported_nets.add(wiper_net)
            findings.append(
                AuditFinding(
                    rule_id="ASV-003",
                    severity="warn",
                    net=wiper_net,
                    components=[ref] + load_refs,
                    message=(
                        f"Passive potentiometer {ref} ({comp.value}) on {wiper_net} has "
                        f"Z_out={z_out:.4g} Ω loaded by Z_in={z_in:.4g} Ω "
                        f"(ratio={ratio:.2f}x < {min_load_ratio:.4g}x)"
                    ),
                    metrics={
                        "z_out_ohms": z_out,
                        "z_in_ohms": z_in,
                        "load_ratio": ratio,
                        "source_ref": ref,
                        "load_refs": load_refs,
                    },
                    suggestion=(
                        f"Buffer {wiper_net} with a unity-gain op-amp follower or rescale "
                        f"impedances so Z_in >= {min_load_ratio:.0f} * Z_out."
                    ),
                )
            )

    # 2. Passive 2-resistor voltage dividers or RC stages feeding a downstream resistive load
    for net_name in sorted(nl.nets):
        if net_name in reported_nets or _is_power_net(net_name):
            continue
        net = nl.nets[net_name]
        # Skip nets driven directly by an active op-amp output or virtual ground
        if any(_is_low_z_pin(n, nl.components.get(n.ref)) for n in net.nodes):
            continue
        if _is_virtual_ground_net(net_name, nl):
            continue

        res_nodes: list[tuple[ComponentRecord, float, str]] = []
        has_shunt_cap = False
        for node in net.nodes:
            comp = nl.components.get(node.ref)
            if comp is None or comp.dnp:
                continue
            if _is_resistor(comp):
                r_val = parse_eng_value(comp.value)
                if r_val and r_val > 0:
                    others = [n for p, n in comp.pins.items() if p != node.pin]
                    if others:
                        res_nodes.append((comp, r_val, others[0]))
            elif _is_capacitor(comp):
                others = [n for p, n in comp.pins.items() if p != node.pin]
                if any(_is_gnd_net(o) for o in others):
                    has_shunt_cap = True

        # Case 2a: Passive RC (1 series resistor from low-Z driver + shunt cap + 1 load resistor)
        if has_shunt_cap and len(res_nodes) == 2:
            r_a, val_a, net_a = res_nodes[0]
            r_b, val_b, net_b = res_nodes[1]
            a_is_gnd_or_vg = _is_gnd_net(net_a) or _is_virtual_ground_net(net_a, nl)
            b_is_gnd_or_vg = _is_gnd_net(net_b) or _is_virtual_ground_net(net_b, nl)
            if a_is_gnd_or_vg != b_is_gnd_or_vg:
                src_r, z_out, load_r, z_in = (
                    (r_b, val_b, r_a, val_a)
                    if a_is_gnd_or_vg
                    else (r_a, val_a, r_b, val_b)
                )
                ratio = z_in / z_out
                if ratio < min_load_ratio:
                    reported_nets.add(net_name)
                    findings.append(
                        AuditFinding(
                            rule_id="ASV-003",
                            severity="warn",
                            net=net_name,
                            components=[src_r.ref, load_r.ref],
                            message=(
                                f"Passive RC stage {src_r.ref} ({src_r.value}) on {net_name} "
                                f"has Z_out={z_out:.4g} Ω loaded by {load_r.ref} (Z_in={z_in:.4g} Ω, "
                                f"ratio={ratio:.2f}x < {min_load_ratio:.4g}x)"
                            ),
                            metrics={
                                "z_out_ohms": z_out,
                                "z_in_ohms": z_in,
                                "load_ratio": ratio,
                                "source_ref": src_r.ref,
                                "load_refs": [load_r.ref],
                            },
                            suggestion=(
                                f"Buffer {net_name} or increase {load_r.ref} so "
                                f"Z_in >= {min_load_ratio:.0f} * Z_out."
                            ),
                        )
                    )

        # Case 2b: 2-resistor divider (1 to power/source, 1 to GND) + 3rd load resistor to virtual-GND/downstream
        if len(res_nodes) >= 3:
            to_gnd = [(c, v, o) for c, v, o in res_nodes if _is_gnd_net(o)]
            to_rail = [
                (c, v, o)
                for c, v, o in res_nodes
                if _is_power_net(o) and not _is_gnd_net(o)
            ]
            to_vg = [
                (c, v, o) for c, v, o in res_nodes if _is_virtual_ground_net(o, nl)
            ]
            if to_gnd and to_rail and to_vg:
                z_out = _parallel(
                    [v for _, v, _ in to_gnd] + [v for _, v, _ in to_rail]
                )
                z_in = _parallel([v for _, v, _ in to_vg])
                if (
                    z_out > 0
                    and math.isfinite(z_in)
                    and (z_in / z_out) < min_load_ratio
                ):
                    ratio = z_in / z_out
                    reported_nets.add(net_name)
                    div_refs = [c.ref for c, _, _ in to_rail + to_gnd]
                    load_refs = [c.ref for c, _, _ in to_vg]
                    findings.append(
                        AuditFinding(
                            rule_id="ASV-003",
                            severity="warn",
                            net=net_name,
                            components=div_refs + load_refs,
                            message=(
                                f"Passive divider ({', '.join(div_refs)}) on {net_name} "
                                f"has Z_out={z_out:.4g} Ω loaded by {', '.join(load_refs)} "
                                f"(Z_in={z_in:.4g} Ω, ratio={ratio:.2f}x < {min_load_ratio:.4g}x)"
                            ),
                            metrics={
                                "z_out_ohms": z_out,
                                "z_in_ohms": z_in,
                                "load_ratio": ratio,
                                "source_refs": div_refs,
                                "load_refs": load_refs,
                            },
                            suggestion=(
                                f"Buffer {net_name} or rescale divider/load so "
                                f"Z_in >= {min_load_ratio:.0f} * Z_out."
                            ),
                        )
                    )

    return findings


_MIN_MPN_PREFIX_LEN = 4


def _norm_mpn(text: str) -> str:
    """Normalize an MPN or filename stem to uppercase alphanumeric characters."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _mpn_match_score(
    query_norm: str,
    cand_norm: str,
    *,
    allow_containment: bool = False,
) -> tuple[int, int] | None:
    """Return ``(tier, overlap_len)`` if *query_norm* matches *cand_norm*, else ``None``.

    Tiers (higher is preferred):
    - ``3``: exact normalized match
    - ``2``: candidate is a prefix of query (e.g. datasheet ``TL074H`` vs ordering code ``TL074HIDR``)
    - ``1``: query is a prefix of candidate (e.g. schematic ``NE5532`` vs datasheet ``NE5532DR``)
    - ``0``: guarded bidirectional substring containment (only when *allow_containment* is True)

    Partial matches require ``min(len(query_norm), len(cand_norm)) >= _MIN_MPN_PREFIX_LEN``
    to prevent short tokens like ``"TL"`` or ``"NE5"`` from false-matching.
    ``stage_audit`` defaults to ``allow_containment=False`` (strict prefix matching for BJT
    ``vebo_max`` lookup), while ``spice_bench`` passes ``allow_containment=True`` so
    prefixed/descriptive filenames or composite ``source.mpn`` strings still resolve.
    """
    if not query_norm or not cand_norm:
        return None
    if query_norm == cand_norm:
        return (3, len(cand_norm))
    shorter = min(len(query_norm), len(cand_norm))
    if shorter < _MIN_MPN_PREFIX_LEN:
        return None
    if query_norm.startswith(cand_norm):
        return (2, len(cand_norm))
    if cand_norm.startswith(query_norm):
        return (1, len(query_norm))
    if allow_containment and (query_norm in cand_norm or cand_norm in query_norm):
        return (0, shorter)
    return None


def _parse_voltage_number(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return abs(float(raw))
    if isinstance(raw, dict):
        for key in ("max", "value", "typ", "min"):
            if key in raw:
                parsed = _parse_voltage_number(raw[key])
                if parsed is not None:
                    return parsed
        return None
    if isinstance(raw, str):
        m = re.search(r"([+-]?\d+(?:\.\d+)?)", raw)
        if m:
            return abs(float(m.group(1)))
    return None


def _lookup_bjt_vebo_max(
    project_dir: Path | None, comp: ComponentRecord
) -> float | None:
    """Look up v1.4 ``transistor.vebo_max`` from ``<project_dir>/datasheets/extracted/*.json``."""
    if project_dir is None:
        return None
    ext_dir = project_dir / "datasheets" / "extracted"
    if not ext_dir.is_dir():
        return None

    queries = [
        _norm_mpn(raw)
        for raw in (comp.properties.get("MPN", ""), comp.value, comp.part)
        if _norm_mpn(raw)
    ]
    if not queries:
        return None

    best_score: tuple[int, int] | None = None
    best_vebo: float | None = None

    for jf in sorted(ext_dir.glob("*.json")):
        if jf.name.endswith(".plan.json"):
            continue
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue

        transistor = data.get("transistor")
        if not isinstance(transistor, dict) or "vebo_max" not in transistor:
            continue
        vebo = _parse_voltage_number(transistor.get("vebo_max"))
        if vebo is None:
            continue

        candidates = [_norm_mpn(jf.stem)]
        source_block = data.get("source")
        if isinstance(source_block, dict) and isinstance(source_block.get("mpn"), str):
            candidates.append(_norm_mpn(source_block["mpn"]))

        file_best: tuple[int, int] | None = None
        for q in queries:
            for cand in candidates:
                sc = _mpn_match_score(q, cand)
                if sc is not None and (file_best is None or sc > file_best):
                    file_best = sc

        if file_best is not None and (best_score is None or file_best > best_score):
            best_score = file_best
            best_vebo = vebo

    return best_vebo


def _check_asv004(nl: Netlist, max_opamp_cload_nf: float) -> list[AuditFinding]:
    """ASV-004: Op-amp direct capacitive load (>= threshold) directly or across pot wiper extremes."""
    findings: list[AuditFinding] = []
    min_c_farads = max(0.0, float(max_opamp_cload_nf)) * 1e-9
    reported: set[tuple[str, str, str, str | None]] = set()

    for net_name in sorted(nl.nets):
        if _is_power_net(net_name):
            continue
        net = nl.nets[net_name]
        opamp_outputs: list[tuple[str, str]] = []
        for node in net.nodes:
            comp = nl.components.get(node.ref)
            if comp is not None and _is_opamp_or_ic(comp) and _is_low_z_pin(node, comp):
                opamp_outputs.append((comp.ref, node.pin))
        if not opamp_outputs:
            continue

        # BFS from out_net across 0-Ohm pot wiper extremes and < 47 Ohm resistors.
        # Resistors >= 47 Ohm isolate the op-amp output and suppress ASV-004.
        queue: deque[tuple[str, str | None, frozenset[str]]] = deque(
            [(net_name, None, frozenset())]
        )
        visited_states: set[tuple[str, str | None]] = {(net_name, None)}

        while queue:
            cur_net_name, via_pot, used_pots = queue.popleft()
            cur_net = nl.nets.get(cur_net_name)
            if cur_net is None:
                continue

            for node in cur_net.nodes:
                comp = nl.components.get(node.ref)
                if comp is None or comp.dnp:
                    continue

                # Check shunt capacitors to GND or a supply rail
                if _is_capacitor(comp):
                    c_val = parse_eng_value(comp.value)
                    if c_val is None or c_val < min_c_farads:
                        continue
                    other_nets = [n for p, n in comp.pins.items() if p != node.pin]
                    if not other_nets or not any(_is_power_net(o) for o in other_nets):
                        continue
                    c_nf = c_val * 1e9
                    for op_ref, op_pin in opamp_outputs:
                        key = (op_ref, op_pin, comp.ref, via_pot)
                        if key in reported:
                            continue
                        reported.add(key)
                        via_desc = (
                            f" across potentiometer {via_pot} wiper extreme (0%/100%)"
                            if via_pot
                            else " directly"
                        )
                        comps = [op_ref] + ([via_pot] if via_pot else []) + [comp.ref]
                        findings.append(
                            AuditFinding(
                                rule_id="ASV-004",
                                severity="warn",
                                net=cur_net_name,
                                components=comps,
                                message=(
                                    f"Op-amp output {op_ref}.{op_pin} drives shunt capacitor "
                                    f"{comp.ref} ({comp.value}, {c_nf:.3g} nF >= {max_opamp_cload_nf:.3g} nF)"
                                    f"{via_desc} without a >= 47 Ω series isolation resistor"
                                ),
                                metrics={
                                    "opamp_ref": op_ref,
                                    "opamp_pin": op_pin,
                                    "cap_ref": comp.ref,
                                    "c_nf": c_nf,
                                    "pot_ref": via_pot,
                                    "threshold_nf": max_opamp_cload_nf,
                                },
                                suggestion=(
                                    f"Insert a >= 47–100 Ω series isolation resistor between "
                                    f"{op_ref}.{op_pin} and {via_pot or comp.ref} to preserve op-amp phase margin."
                                ),
                            )
                        )

                # Traverse < 47 Ohm resistors (resistors >= 47 Ohm isolate the output)
                elif _is_resistor(comp):
                    r_val = parse_eng_value(comp.value)
                    if r_val is None or r_val >= 47.0:
                        continue
                    for p, other in comp.pins.items():
                        if p == node.pin or not other or _is_power_net(other):
                            continue
                        state = (other, via_pot)
                        if state not in visited_states:
                            visited_states.add(state)
                            queue.append((other, via_pot, used_pots))

                # Traverse 3-pin potentiometer wiper extremes (wiper pin "2" <-> end pins "1"/"3")
                elif _is_potentiometer(comp) and comp.ref not in used_pots:
                    wiper_net = comp.pins.get("2")
                    end1_net = comp.pins.get("1")
                    end3_net = comp.pins.get("3")
                    if not wiper_net or not end1_net or not end3_net:
                        continue
                    next_nets: list[str] = []
                    if node.pin == "2":
                        next_nets = [end1_net, end3_net]
                    elif node.pin in ("1", "3"):
                        next_nets = [wiper_net]
                    next_pot = via_pot or comp.ref
                    for other in next_nets:
                        if not other or other == cur_net_name or _is_power_net(other):
                            continue
                        state = (other, next_pot)
                        if state not in visited_states:
                            visited_states.add(state)
                            queue.append((other, next_pot, used_pots | {comp.ref}))

    return findings


def _bjt_base_emitter_nets(
    comp: ComponentRecord, nl: Netlist
) -> tuple[str | None, str | None]:
    base_net: str | None = None
    emitter_net: str | None = None
    for pnum, net_name in comp.pins.items():
        net = nl.nets.get(net_name)
        if net is None:
            continue
        for node in net.nodes:
            if node.ref == comp.ref and node.pin == pnum:
                pf = node.pinfunction.upper()
                if pf in ("B", "BASE"):
                    base_net = net_name
                elif pf in ("E", "EMITTER"):
                    emitter_net = net_name
    if base_net is None or emitter_net is None:
        m = re.search(r"_([BCE]{3})$", comp.part.upper())
        if m:
            order = m.group(1)
            for idx, ch in enumerate(order, start=1):
                if ch == "B" and base_net is None:
                    base_net = comp.pins.get(str(idx))
                elif ch == "E" and emitter_net is None:
                    emitter_net = comp.pins.get(str(idx))
    return base_net, emitter_net


def _check_asv005(nl: Netlist, project_dir: Path | None = None) -> list[AuditFinding]:
    """ASV-005 (info): BJT reverse V_EBO clamp advisory when driven from op-amp or bipolar stage."""
    findings: list[AuditFinding] = []
    has_bipolar_rails = any(_is_negative_rail(n) for n in nl.nets)

    for ref in sorted(nl.components):
        comp = nl.components[ref]
        if not _is_bjt(comp):
            continue
        base_net, emitter_net = _bjt_base_emitter_nets(comp, nl)
        if not base_net or not emitter_net or _is_power_net(base_net):
            continue

        # Check for a local anti-parallel base-emitter clamp diode spanning base_net and emitter_net
        has_be_clamp = False
        for d_comp in nl.components.values():
            if not _is_diode(d_comp):
                continue
            d_nets = set(d_comp.pins.values())
            if base_net in d_nets and emitter_net in d_nets:
                has_be_clamp = True
                break
        if has_be_clamp:
            continue

        # Walk up to 2 hops through series resistors / coupling caps / pots to see if driven by
        # an op-amp output or bipolar-rail stage.
        driver_refs: list[str] = []
        visited: set[str] = {base_net}
        queue: deque[tuple[str, int]] = deque([(base_net, 0)])
        while queue:
            cur_net_name, depth = queue.popleft()
            cur_net = nl.nets.get(cur_net_name)
            if cur_net is None:
                continue
            for node in cur_net.nodes:
                c = nl.components.get(node.ref)
                if c is None or c.dnp or c.ref == comp.ref:
                    continue
                if (
                    _is_opamp_or_ic(c)
                    and _is_low_z_pin(node, c)
                    or has_bipolar_rails
                    and _is_opamp_or_ic(c)
                ):
                    if c.ref not in driver_refs:
                        driver_refs.append(c.ref)
                elif depth < 2 and (
                    _is_resistor(c) or _is_capacitor(c) or _is_potentiometer(c)
                ):
                    # Skip shunt caps tied to power/GND
                    if _is_capacitor(c) and any(
                        _is_power_net(n) for n in c.pins.values()
                    ):
                        continue
                    for p, other in c.pins.items():
                        if p == node.pin or not other or other in visited:
                            continue
                        if _is_negative_rail(other):
                            if c.ref not in driver_refs:
                                driver_refs.append(c.ref)
                            continue
                        if _is_power_net(other):
                            continue
                        visited.add(other)
                        queue.append((other, depth + 1))

        if not driver_refs:
            continue

        vebo_max = _lookup_bjt_vebo_max(project_dir, comp)
        if vebo_max is not None:
            vebo_note = f"extracted datasheet transistor.vebo_max={vebo_max:g} V"
        else:
            vebo_note = "typical 5–6 V BJT V_EBO reverse breakdown limit"

        findings.append(
            AuditFinding(
                rule_id="ASV-005",
                severity="info",
                net=base_net,
                components=[comp.ref] + driver_refs,
                message=(
                    f"BJT {comp.ref} ({comp.value or comp.part}) base on {base_net} is driven from "
                    f"op-amp/bipolar stage ({', '.join(driver_refs)}) without a local anti-parallel "
                    f"base-emitter clamp diode ({vebo_note})"
                ),
                metrics={
                    "bjt_ref": comp.ref,
                    "bjt_part": comp.properties.get("MPN") or comp.value or comp.part,
                    "driver_refs": driver_refs,
                    "vebo_max_v": vebo_max,
                },
                suggestion=(
                    f"Verify peak reverse V_EB across {comp.ref} in SPICE (CP 2) or add an "
                    f"anti-parallel small-signal clamp diode (e.g. 1N4148W) between {base_net} and {emitter_net}."
                ),
            )
        )

    return findings


# ---------------------------------------------------------------------------
# Top-level entry points
# ---------------------------------------------------------------------------


def audit_netlist(
    nl: Netlist,
    *,
    max_settling_s: float = 1.0,
    high_z_ohms: float = 100_000.0,
    min_load_ratio: float = 10.0,
    max_opamp_cload_nf: float = 1.0,
    project_dir: Path | str | None = None,
    analysis_json: dict[str, Any] | None = None,
    schematic_label: str = "<netlist>",
) -> AuditReport:
    """Run ASV-001..ASV-005 cross-stage static checks on an in-memory :class:`Netlist`."""
    _ = analysis_json  # Reserved for optional kicad-happy enrichment metadata
    proj_path = Path(project_dir).resolve() if project_dir is not None else None
    findings: list[AuditFinding] = []
    findings.extend(_check_asv001(nl, max_settling_s=max_settling_s))
    findings.extend(_check_asv002(nl, high_z_ohms=high_z_ohms))
    findings.extend(_check_asv003(nl, min_load_ratio=min_load_ratio))
    findings.extend(_check_asv004(nl, max_opamp_cload_nf=max_opamp_cload_nf))
    findings.extend(_check_asv005(nl, project_dir=proj_path))

    summary = {"error": 0, "warn": 0, "info": 0}
    for f in findings:
        summary[f.severity] = summary.get(f.severity, 0) + 1

    if summary["error"] > 0:
        status = "error"
    elif summary["warn"] > 0:
        status = "warn"
    else:
        status = "pass"

    return AuditReport(
        schematic=schematic_label,
        status=status,
        findings=findings,
        summary=summary,
        thresholds={
            "max_settling_s": max_settling_s,
            "high_z_ohms": high_z_ohms,
            "min_load_ratio": min_load_ratio,
            "max_opamp_cload_nf": max_opamp_cload_nf,
        },
    )


def audit_schematic(
    sch_path: Path | str,
    *,
    netlist_obj: Netlist | None = None,
    analysis_json_path: Path | str | None = None,
    max_settling_s: float = 1.0,
    high_z_ohms: float = 100_000.0,
    min_load_ratio: float = 10.0,
    max_opamp_cload_nf: float = 1.0,
) -> AuditReport:
    """Export netlist from *sch_path* via ``kicad-cli`` and run ASV-001..ASV-005."""
    sch = Path(sch_path).resolve()
    if netlist_obj is None:
        if not sch.is_file():
            raise FileNotFoundError(f"Schematic file not found: {sch}")
        nl = hw_netlist.export_netlist(sch)
    else:
        nl = netlist_obj

    analysis_data: dict[str, Any] | None = None
    if analysis_json_path is not None:
        aj_path = Path(analysis_json_path)
        if not aj_path.is_file():
            raise FileNotFoundError(f"Analysis JSON file not found: {aj_path}")
        analysis_data = json.loads(aj_path.read_text(encoding="utf-8"))

    return audit_netlist(
        nl,
        max_settling_s=max_settling_s,
        high_z_ohms=high_z_ohms,
        min_load_ratio=min_load_ratio,
        max_opamp_cload_nf=max_opamp_cload_nf,
        project_dir=sch.parent,
        analysis_json=analysis_data,
        schematic_label=str(sch),
    )


def _format_human_report(report: AuditReport) -> str:
    lines = [
        (
            f"stage_audit: {report.schematic} [{report.status.upper()}] "
            f"(errors={report.summary['error']}, warnings={report.summary['warn']}, info={report.summary['info']})"
        ),
    ]
    if not report.findings:
        lines.append("  No cross-stage boundary findings.")
    for f in report.findings:
        lines.append(f"  [{f.severity.upper():4s}] {f.rule_id} ({f.net}): {f.message}")
        if f.suggestion:
            lines.append(f"         -> {f.suggestion}")
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stage_audit.py",
        description="Cross-stage static analog boundary auditor (ASV-001..ASV-005).",
    )
    parser.add_argument("schematic", help="Path to KiCad .kicad_sch file")
    parser.add_argument(
        "--analysis-json",
        default=None,
        help="Optional kicad-happy analyze_schematic.py JSON output for enrichment",
    )
    parser.add_argument(
        "--max-settling-s",
        type=float,
        default=1.0,
        help="ASV-001 warning threshold for 5*tau AC-coupling settling time in seconds (default: 1.0)",
    )
    parser.add_argument(
        "--high-z-ohms",
        type=float,
        default=100_000.0,
        help="ASV-002 DC node impedance threshold in Ohms (default: 100000)",
    )
    parser.add_argument(
        "--min-load-ratio",
        type=float,
        default=10.0,
        help="ASV-003 minimum Z_in / Z_out ratio for passive stages (default: 10)",
    )
    parser.add_argument(
        "--max-opamp-cload-nf",
        type=float,
        default=1.0,
        help="ASV-004 op-amp capacitive load warning threshold in nF (default: 1.0)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any warning is reported",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON report to stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        report = audit_schematic(
            args.schematic,
            analysis_json_path=args.analysis_json,
            max_settling_s=args.max_settling_s,
            high_z_ohms=args.high_z_ohms,
            min_load_ratio=args.min_load_ratio,
            max_opamp_cload_nf=args.max_opamp_cload_nf,
        )
    except Exception as exc:  # noqa: BLE001
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, indent=2))
        else:
            print(f"stage_audit error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(_format_human_report(report))

    if report.summary.get("error", 0) > 0:
        return 1
    if args.strict and report.summary.get("warn", 0) > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
