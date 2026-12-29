#!/usr/bin/env python3
"""Full-chain ngspice transient testbench helper with live schematic sync & Model Fidelity.

Python 3.9+ stdlib-only. Intended to be imported by versioned project bench scripts
(``scripts/sim_<chain>.py``) to:

- Load live R/C/L/pot values and MPNs directly from ``.kicad_sch`` via
  :func:`load_sch_values` (raising loud ``KeyError`` on missing/renamed refdes).
- Resolve SPICE models via ``kicad-happy``'s model cascade (``<project>/spice/models/``,
  ``datasheets/extracted/``, ``spice_part_library.py``) plus a curated diode/LED
  behavioral parameter table.
- Enforce canonical **Model Fidelity** tiers (``vendor_macromodel``,
  ``behavioral_datasheet``, ``behavioral_lookup``, ``ideal``) on every active/nonlinear
  part, warning whenever non-ideal checks rely on an ``ideal`` model.
- Provide 4 built-in stimuli (``quiet``, ``nominal``, ``hot``, ``dc_hotplug``) and
  potentiometer/trimmer corner sweeps (``min``/``mid``/``max``).
- Execute ``ngspice -b`` with per-case timeouts and ``.meas`` parsing, writing outputs to
  ``analysis/analog_verify/`` by default and degrading gracefully to ``status="skipped"``
  when ``ngspice`` is absent.
- Emit structured JSON and 5-section engineering sign-off Markdown reports.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
from kicad_hw import sexp, toolchain
from stage_audit import AuditFinding, AuditReport, parse_eng_value

# ---------------------------------------------------------------------------
# Canonical Model Fidelity tiers (GLOSSARY.md)
# ---------------------------------------------------------------------------

VENDOR_MACROMODEL = "vendor_macromodel"
BEHAVIORAL_DATASHEET = "behavioral_datasheet"
BEHAVIORAL_LOOKUP = "behavioral_lookup"
IDEAL = "ideal"

CANONICAL_FIDELITY_TIERS: tuple[str, ...] = (
    VENDOR_MACROMODEL,
    BEHAVIORAL_DATASHEET,
    BEHAVIORAL_LOOKUP,
    IDEAL,
)

# ---------------------------------------------------------------------------
# SPICE value formatting & live .kicad_sch loader
# ---------------------------------------------------------------------------


def format_spice_value(value: float) -> str:
    """Format a positive float into ngspice-safe engineering notation (``1Meg``, never ``1M``)."""
    if value == 0.0:
        return "0"
    abs_v = abs(value)
    sign = "-" if value < 0 else ""
    scales = (
        (1e9, "G"),
        (1e6, "Meg"),
        (1e3, "k"),
        (1.0, ""),
        (1e-3, "m"),
        (1e-6, "u"),
        (1e-9, "n"),
        (1e-12, "p"),
        (1e-15, "f"),
    )
    for factor, suffix in scales:
        if abs_v >= factor * 0.999999:
            scaled = abs_v / factor
            return f"{sign}{scaled:.6g}{suffix}"
    return f"{value:.6e}"


@dataclass(frozen=True)
class SchPart:
    """Live component record loaded directly from a ``.kicad_sch`` file."""

    ref: str
    value_raw: str
    numeric: float | None
    spice_value: str
    mpn: str
    footprint: str
    lib_id: str
    dnp: bool
    properties: dict[str, str] = field(default_factory=dict)


class SchValues(dict):
    """Mapping of refdes -> :class:`SchPart` that raises loud ``KeyError`` on missing refdes."""

    def __init__(self, sch_path: Path, items: Mapping[str, SchPart]) -> None:
        super().__init__(items)
        self.sch_path = sch_path

    def __getitem__(self, ref: str) -> SchPart:
        try:
            return super().__getitem__(ref)
        except KeyError:
            raise KeyError(
                f"Component '{ref}' not found in {self.sch_path} — "
                "refdes may have been deleted or renamed; update the testbench."
            ) from None

    def numeric(self, ref: str) -> float:
        """Return the parsed numeric value (Ohms/Farads/Henries) for *ref*, raising KeyError/ValueError."""
        part = self[ref]
        if part.numeric is None:
            raise ValueError(
                f"Component '{ref}' in {self.sch_path} has non-numeric value {part.value_raw!r}"
            )
        return part.numeric

    def spice(self, ref: str) -> str:
        """Return the ngspice-safe engineering string (e.g. ``'1Meg'``, ``'4.7u'``) for *ref*."""
        part = self[ref]
        if not part.spice_value:
            raise ValueError(
                f"Component '{ref}' in {self.sch_path} has no SPICE numeric value ({part.value_raw!r})"
            )
        return part.spice_value

    def mpn(self, ref: str) -> str:
        """Return the MPN (or fallback Value) for *ref*, raising ``KeyError`` if missing."""
        part = self[ref]
        return part.mpn or part.value_raw


def load_sch_values(sch_path: Path | str) -> SchValues:
    """Read live R/C/L/pot values and MPNs directly from *sch_path* (``.kicad_sch``)."""
    path = Path(sch_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Schematic file not found: {path}")

    root = sexp.load_file(path)
    merged: dict[str, dict[str, Any]] = {}

    for sym in sexp.find_all(root, "symbol"):
        props = sexp.get_props(sym)
        ref = props.get("Reference", "").strip()
        if not ref or ref.startswith("#"):
            continue
        lib_id = sexp.atom(sym, "lib_id", "") or ""
        dnp_atom = sexp.atom(sym, "dnp", "no")
        dnp = str(dnp_atom).lower() == "yes"

        entry = merged.get(ref)
        if entry is None:
            merged[ref] = {
                "ref": ref,
                "value_raw": props.get("Value", "").strip(),
                "mpn": props.get("MPN", "").strip(),
                "footprint": props.get("Footprint", "").strip(),
                "lib_id": lib_id,
                "dnp": dnp,
                "properties": dict(props),
            }
        else:
            # Merge multi-unit IC fields, keeping first non-empty values
            if not entry["value_raw"] and props.get("Value"):
                entry["value_raw"] = props["Value"].strip()
            if not entry["mpn"] and props.get("MPN"):
                entry["mpn"] = props["MPN"].strip()
            if not entry["footprint"] and props.get("Footprint"):
                entry["footprint"] = props["Footprint"].strip()
            if not entry["lib_id"] and lib_id:
                entry["lib_id"] = lib_id
            entry["dnp"] = entry["dnp"] or dnp
            for k, v in props.items():
                if v and not entry["properties"].get(k):
                    entry["properties"][k] = v

    parts: dict[str, SchPart] = {}
    for ref, data in merged.items():
        num = parse_eng_value(data["value_raw"])
        sp_val = format_spice_value(num) if num is not None else ""
        parts[ref] = SchPart(
            ref=ref,
            value_raw=data["value_raw"],
            numeric=num,
            spice_value=sp_val,
            mpn=data["mpn"],
            footprint=data["footprint"],
            lib_id=data["lib_id"],
            dnp=data["dnp"],
            properties=data["properties"],
        )
    return SchValues(path, parts)


# ---------------------------------------------------------------------------
# Curated diode / LED behavioral parameter table + kicad-happy cascade
# ---------------------------------------------------------------------------

DIODE_MODEL_TABLE: dict[str, dict[str, Any]] = {
    "1N4148": {
        "Is": 2.52e-9,
        "N": 1.752,
        "Rs": 0.568,
        "Cjo": 4e-12,
        "Bv": 100.0,
        "Ibv": 100e-6,
        "ir_ua": 0.025,
    },
    "BAV199": {
        "Is": 1.0e-12,
        "N": 1.10,
        "Rs": 1.0,
        "Cjo": 2e-12,
        "Bv": 70.0,
        "Ibv": 1e-6,
        "ir_ua": 0.005,
    },
    "BAV99": {
        "Is": 2.52e-9,
        "N": 1.75,
        "Rs": 0.6,
        "Cjo": 1.5e-12,
        "Bv": 75.0,
        "Ibv": 100e-6,
        "ir_ua": 0.025,
    },
    "BAT54": {
        "Is": 1.0e-7,
        "N": 1.05,
        "Rs": 2.0,
        "Cjo": 10e-12,
        "Bv": 30.0,
        "Ibv": 100e-6,
        "ir_ua": 0.5,
    },
    "B5819": {
        "Is": 3.17e-5,
        "N": 1.05,
        "Rs": 0.08,
        "Cjo": 110e-12,
        "Bv": 40.0,
        "Ibv": 1e-3,
        "ir_ua": 500.0,
    },
    "1N5819": {
        "Is": 3.17e-5,
        "N": 1.05,
        "Rs": 0.08,
        "Cjo": 110e-12,
        "Bv": 40.0,
        "Ibv": 1e-3,
        "ir_ua": 500.0,
    },
    "SS14": {
        "Is": 2.5e-5,
        "N": 1.06,
        "Rs": 0.10,
        "Cjo": 110e-12,
        "Bv": 40.0,
        "Ibv": 1e-3,
        "ir_ua": 500.0,
    },
    "SS34": {
        "Is": 8.0e-5,
        "N": 1.06,
        "Rs": 0.04,
        "Cjo": 250e-12,
        "Bv": 40.0,
        "Ibv": 2e-3,
        "ir_ua": 1000.0,
    },
    "1N4007": {
        "Is": 7.02e-9,
        "N": 1.77,
        "Rs": 0.034,
        "Cjo": 30e-12,
        "Bv": 1000.0,
        "Ibv": 5e-6,
        "ir_ua": 5.0,
    },
    "204-10SURD": {
        "Is": 1e-20,
        "N": 1.80,
        "Rs": 8.0,
        "Cjo": 25e-12,
        "Bv": 5.0,
        "Ibv": 10e-6,
        "ir_ua": 0.01,
    },
    "LED_RED": {
        "Is": 1e-20,
        "N": 1.80,
        "Rs": 8.0,
        "Cjo": 25e-12,
        "Bv": 5.0,
        "Ibv": 10e-6,
        "ir_ua": 0.01,
    },
    "LED_GREEN": {
        "Is": 1e-22,
        "N": 2.00,
        "Rs": 10.0,
        "Cjo": 25e-12,
        "Bv": 5.0,
        "Ibv": 10e-6,
        "ir_ua": 0.01,
    },
    "LED_BLUE": {
        "Is": 1e-24,
        "N": 2.60,
        "Rs": 12.0,
        "Cjo": 25e-12,
        "Bv": 5.0,
        "Ibv": 10e-6,
        "ir_ua": 0.01,
    },
    "LED": {
        "Is": 1e-20,
        "N": 1.80,
        "Rs": 8.0,
        "Cjo": 25e-12,
        "Bv": 5.0,
        "Ibv": 10e-6,
        "ir_ua": 0.01,
    },
}


@dataclass(frozen=True)
class ResolvedModel:
    """A resolved SPICE model carrying its canonical Model Fidelity tier."""

    ref: str
    mpn: str
    part_type: str  # "opamp", "diode", "led", "comparator", "ldo"
    model_name: str
    fidelity: str  # canonical Model Fidelity tier
    source: str
    spice_card: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "mpn": self.mpn,
            "part_type": self.part_type,
            "model_name": self.model_name,
            "fidelity": self.fidelity,
            "source": self.source,
            "params": dict(self.params),
        }


def _sanitize_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", text.strip()) or "PART"


def _ideal_opamp_subckt(model_name: str) -> str:
    return (
        f".subckt {model_name} inp inn out vcc vee\n"
        f"* Ideal behavioral op-amp fallback (Model Fidelity: ideal)\n"
        f"Rin inp inn 1e12\n"
        f"Egain out_int 0 inp inn 1e5\n"
        f"Rout out_int out 10\n"
        f".ends {model_name}\n"
    )


def _behavioral_opamp_subckt(
    model_name: str, mpn: str, specs: Mapping[str, Any]
) -> str:
    """Generate a single-pole, rail-clamped behavioral op-amp .subckt from specs."""
    gbw = float(specs.get("gbw_hz", 3e6))
    aol_db = float(specs.get("aol_db", 100.0))
    rin = float(specs.get("rin_ohms", 1e12))
    vos_mv = float(specs.get("vos_mv", 0.0))
    rro = bool(specs.get("rro", False))

    default_swing = 0.05 if rro else float(specs.get("swing_v", 1.5))
    raw_high = specs.get("swing_high_v")
    raw_low = specs.get("swing_low_v")
    if raw_high is not None and raw_low is not None:
        swing_high = float(raw_high)
        swing_low = float(raw_low)
    elif raw_high is not None:
        swing_high = float(raw_high)
        swing_low = (
            float(specs["swing_v"]) if specs.get("swing_v") is not None else swing_high
        )
    elif raw_low is not None:
        swing_low = float(raw_low)
        swing_high = (
            float(specs["swing_v"]) if specs.get("swing_v") is not None else swing_low
        )
    else:
        swing_high = default_swing
        swing_low = default_swing

    aol = 10.0 ** (aol_db / 20.0)
    f_pole = max(gbw / aol, 1.0)
    r_pole = max(1e6, aol * 20.0)
    c_pole = 1.0 / (2.0 * math.pi * f_pole * r_pole)
    clamp_n = 0.2 if rro else 0.5
    vos_line = (
        f"Vos inp inp_os DC {vos_mv * 1e-3:.6g}" if vos_mv != 0.0 else "* Vos = 0"
    )
    inp_node = "inp_os" if vos_mv != 0.0 else "inp"
    if math.isclose(swing_high, swing_low, rel_tol=1e-6, abs_tol=1e-9):
        swing_desc = f"swing={swing_high:.3g}V"
    else:
        swing_desc = f"swing_high={swing_high:.3g}V, swing_low={swing_low:.3g}V"

    return (
        f".subckt {model_name} inp inn out vcc vee\n"
        f"* Behavioral op-amp for {mpn} (GBW={gbw / 1e6:.2g}MHz, Aol={aol_db:.0f}dB, {swing_desc})\n"
        f"Rin inp inn {rin:.4g}\n"
        f"{vos_line}\n"
        f"E1 int 0 {inp_node} inn {aol:.0f}\n"
        f"R1 int out_int {r_pole:.6g}\n"
        f"C1 out_int 0 {c_pole:.6e}\n"
        f"Evcc_buf vcc_buf 0 vcc 0 1\n"
        f"Evee_buf vee_buf 0 vee 0 1\n"
        f"Dhigh out_int vcc_int DLIM_{model_name}\n"
        f"Dlow vee_int out_int DLIM_{model_name}\n"
        f"Vswh vcc_buf vcc_int DC {swing_high:.4g}\n"
        f"Vswl vee_int vee_buf DC {swing_low:.4g}\n"
        f".model DLIM_{model_name} D(IS=1e-14 N={clamp_n} RS=1)\n"
        f"Eout out 0 out_int 0 1\n"
        f".ends {model_name}\n"
    )


def _lookup_kicad_happy_opamp(mpn: str) -> dict[str, Any] | None:
    """Reuse kicad-happy's ``spice_part_library.py`` when installed."""
    lib_path = toolchain.find_kicad_happy_script("spice", "spice_part_library.py")
    if lib_path is None:
        return None
    spice_dir = str(lib_path.parent)
    if spice_dir not in sys.path:
        sys.path.append(spice_dir)
    try:
        import spice_part_library  # type: ignore

        result = spice_part_library.lookup_part_specs(mpn, "opamp")
        if (
            isinstance(result, tuple)
            and len(result) == 2
            and isinstance(result[0], dict)
        ):
            return result[0]
        if isinstance(result, dict):
            return result
    except Exception:  # noqa: BLE001
        return None
    return None


def _lookup_project_spice_model(
    project_dir: Path, mpn: str
) -> tuple[str, str, str] | None:
    """Check ``<project_dir>/spice/models/`` for a vendor macromodel or cached .sub/.lib."""
    models_dir = project_dir / "spice" / "models"
    if not models_dir.is_dir():
        return None
    sanitized = _sanitize_name(mpn)
    for ext in (".sub", ".lib", ".mod", ".cir"):
        cand = models_dir / f"{sanitized}{ext}"
        if cand.is_file():
            text = cand.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^\s*\.subckt\s+(\S+)", text, re.IGNORECASE | re.MULTILINE)
            model_name = m.group(1) if m else sanitized
            fidelity = (
                BEHAVIORAL_DATASHEET
                if "behavioral model" in text.lower()
                else VENDOR_MACROMODEL
            )
            return model_name, fidelity, text
    return None


_MIN_MPN_PREFIX_LEN = 4

_DIODE_TYPE_DEFAULTS: dict[str, dict[str, float]] = {
    "schottky": {
        "N": 1.05,
        "Rs": 0.08,
        "Cjo": 100e-12,
        "Bv": 40.0,
        "Ibv": 1e-3,
        "default_if": 1.0,
        "default_vf": 0.45,
    },
    "rectifier": {
        "N": 1.75,
        "Rs": 0.05,
        "Cjo": 30e-12,
        "Bv": 100.0,
        "Ibv": 5e-6,
        "default_if": 1.0,
        "default_vf": 0.90,
    },
    "bridge": {
        "N": 1.75,
        "Rs": 0.05,
        "Cjo": 30e-12,
        "Bv": 100.0,
        "Ibv": 5e-6,
        "default_if": 1.0,
        "default_vf": 0.90,
    },
    "zener": {
        "N": 1.50,
        "Rs": 0.50,
        "Cjo": 50e-12,
        "Bv": 5.1,
        "Ibv": 5e-3,
        "default_if": 0.01,
        "default_vf": 0.80,
    },
    "tvs": {
        "N": 1.50,
        "Rs": 0.50,
        "Cjo": 50e-12,
        "Bv": 15.0,
        "Ibv": 1e-3,
        "default_if": 0.01,
        "default_vf": 0.80,
    },
    "signal": {
        "N": 1.75,
        "Rs": 0.60,
        "Cjo": 4e-12,
        "Bv": 75.0,
        "Ibv": 100e-6,
        "default_if": 0.01,
        "default_vf": 0.70,
    },
    "switching": {
        "N": 1.75,
        "Rs": 0.60,
        "Cjo": 4e-12,
        "Bv": 75.0,
        "Ibv": 100e-6,
        "default_if": 0.01,
        "default_vf": 0.70,
    },
    "varicap": {
        "N": 1.75,
        "Rs": 0.60,
        "Cjo": 20e-12,
        "Bv": 30.0,
        "Ibv": 10e-6,
        "default_if": 0.01,
        "default_vf": 0.70,
    },
}

_COND_IF_RE = re.compile(
    r"\bI_?F\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*(u|µ|m|k)?A\b",
    re.IGNORECASE,
)


def _norm_mpn(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _mpn_match_score(query_norm: str, cand_norm: str) -> tuple[int, int] | None:
    """Return ``(tier, overlap_len)`` if *query_norm* matches *cand_norm*, else ``None``.

    Tiers (higher is preferred):
    - ``2``: exact normalized match
    - ``1``: guarded bidirectional prefix match (``shorter >= _MIN_MPN_PREFIX_LEN``)
    - ``0``: guarded bidirectional containment match (``shorter >= _MIN_MPN_PREFIX_LEN``)
    """
    if not query_norm or not cand_norm:
        return None
    if query_norm == cand_norm:
        return (2, len(cand_norm))
    shorter = min(len(query_norm), len(cand_norm))
    if shorter < _MIN_MPN_PREFIX_LEN:
        return None
    if query_norm.startswith(cand_norm) or cand_norm.startswith(query_norm):
        return (1, shorter)
    if query_norm in cand_norm or cand_norm in query_norm:
        return (0, shorter)
    return None


def _extract_spec_entry(
    entries: Any,
    *,
    prefer: Sequence[str] = ("typ", "max", "min"),
) -> tuple[float | None, str | None]:
    """Extract ``(numeric_value, condition)`` from a v1.4 canonical SI ``SpecValue[]`` array."""
    if entries is None:
        return None, None
    if isinstance(entries, (int, float)) and not isinstance(entries, bool):
        return float(entries), None
    if isinstance(entries, dict):
        items: Sequence[Any] = (entries,)
    elif isinstance(entries, list):
        items = entries
    else:
        return None, None

    for field_name in prefer:
        for item in items:
            if not isinstance(item, dict):
                continue
            raw = item.get(field_name)
            if raw is None or isinstance(raw, bool):
                continue
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue
            cond = item.get("condition")
            return val, (str(cond) if cond is not None else None)
    return None, None


def _extract_spec_value(
    entries: Any,
    *,
    prefer: Sequence[str] = ("typ", "max", "min"),
) -> float | None:
    val, _ = _extract_spec_entry(entries, prefer=prefer)
    return val


def _parse_condition_current_a(condition: str | None) -> float | None:
    if not condition:
        return None
    m = _COND_IF_RE.search(condition)
    if not m:
        return None
    val = float(m.group(1))
    prefix = (m.group(2) or "").lower()
    scale = {"u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3}.get(prefix, 1.0)
    return val * scale


def _parse_extracted_opamp_specs(extracted: Mapping[str, Any]) -> dict[str, Any] | None:
    """Parse op-amp specs from kicad-happy v1.4 ``data['opamp']`` or legacy flat dicts."""
    opamp = extracted.get("opamp")
    if isinstance(opamp, dict):
        specs: dict[str, Any] = {"aol_db": 100.0}
        topology = str(opamp.get("opamp_topology") or "").strip().lower()
        if topology:
            specs["opamp_topology"] = topology
            specs["rro"] = topology in ("rail_to_rail_io", "rail_to_rail_output")
            specs["rin_ohms"] = (
                1e12
                if topology in ("jfet_input", "cmos_input", "rail_to_rail_io")
                else 2e6
            )
        if isinstance(opamp.get("channels"), int) and not isinstance(
            opamp.get("channels"), bool
        ):
            specs["channels"] = opamp["channels"]

        gbw_hz = _extract_spec_value(opamp.get("gbw"), prefer=("typ", "min", "max"))
        slew_vs = _extract_spec_value(
            opamp.get("slew_rate"), prefer=("typ", "min", "max")
        )
        vos_v = _extract_spec_value(opamp.get("vos"), prefer=("typ", "max", "min"))
        swing_high_v = _extract_spec_value(
            opamp.get("vout_swing_high"), prefer=("typ", "max", "min")
        )
        swing_low_v = _extract_spec_value(
            opamp.get("vout_swing_low"), prefer=("typ", "max", "min")
        )
        iq_a = _extract_spec_value(
            opamp.get("iq_per_amp"), prefer=("typ", "max", "min")
        )
        ib_a = _extract_spec_value(opamp.get("ib"), prefer=("typ", "max", "min"))
        vsup_min = _extract_spec_value(
            opamp.get("vsupply_range"), prefer=("min", "typ")
        )
        vsup_max = _extract_spec_value(
            opamp.get("vsupply_range"), prefer=("max", "typ")
        )
        isc_a = _extract_spec_value(
            opamp.get("output_drive_current"), prefer=("typ", "max", "min")
        )

        if all(v is None for v in (gbw_hz, slew_vs, swing_high_v, swing_low_v, vos_v)):
            return None

        if gbw_hz is not None:
            specs["gbw_hz"] = gbw_hz
        if slew_vs is not None:
            specs["slew_vus"] = slew_vs / 1e6
        if vos_v is not None:
            specs["vos_mv"] = vos_v * 1e3
        if swing_high_v is not None:
            specs["swing_high_v"] = swing_high_v
            specs["swing_v"] = swing_high_v
        if swing_low_v is not None:
            specs["swing_low_v"] = swing_low_v
            if "swing_v" not in specs:
                specs["swing_v"] = swing_low_v
        if iq_a is not None:
            specs["iq_ma"] = iq_a * 1e3
        if ib_a is not None:
            specs["ib_a"] = ib_a
        if vsup_min is not None:
            specs["vsupply_min_v"] = vsup_min
        if vsup_max is not None:
            specs["vsupply_max_v"] = vsup_max
        if isc_a is not None:
            specs["isc_a"] = isc_a
        return specs

    # Legacy flat-dict compatibility (electrical_characteristics or top-level keys)
    ec = extracted.get("electrical_characteristics", extracted)
    if isinstance(ec, dict) and any(
        k in ec
        for k in (
            "gbw_hz",
            "aol_db",
            "slew_vus",
            "swing_v",
            "swing_high_v",
            "swing_low_v",
            "vos_mv",
        )
    ):
        return dict(ec)
    return None


def _parse_extracted_diode_specs(extracted: Mapping[str, Any]) -> dict[str, Any] | None:
    """Parse diode/LED specs from kicad-happy v1.4 ``data['diode']`` into SPICE parameters."""
    diode = extracted.get("diode")
    if not isinstance(diode, dict):
        return None

    diode_type = str(diode.get("diode_type") or "signal").strip().lower()
    vf_v, vf_cond = _extract_spec_entry(diode.get("vf"), prefer=("typ", "max", "min"))
    vz_v = _extract_spec_value(diode.get("vz"), prefer=("typ", "max", "min"))
    vbr_v = _extract_spec_value(
        diode.get("breakdown_voltage"), prefer=("typ", "min", "max")
    )
    vr_max_v = _extract_spec_value(diode.get("vr_max"), prefer=("max", "typ", "min"))
    ir_a = _extract_spec_value(diode.get("ir"), prefer=("typ", "max", "min"))
    cd_f = _extract_spec_value(diode.get("cd"), prefer=("typ", "max", "min"))
    trr_s = _extract_spec_value(diode.get("trr"), prefer=("typ", "max", "min"))

    if all(v is None for v in (vf_v, vz_v, vbr_v, vr_max_v, ir_a, cd_f, trr_s)):
        return None

    base = _DIODE_TYPE_DEFAULTS.get(diode_type, _DIODE_TYPE_DEFAULTS["signal"])
    n_val = base["N"]
    if_test_a = _parse_condition_current_a(vf_cond) or base["default_if"]
    vf_eff = vf_v if (vf_v is not None and vf_v > 0.0) else base["default_vf"]
    rs_val = base["Rs"]
    if if_test_a > 0.0 and vf_eff > 0.0:
        rs_val = min(rs_val, 0.25 * vf_eff / if_test_a)
    vd = max(vf_eff - if_test_a * rs_val, 0.05)
    exponent = min(max(vd / (n_val * 0.02585), 1.0), 50.0)
    is_a = min(max(if_test_a / math.exp(exponent), 1e-24), 1e-2)

    if diode_type == "zener" and vz_v is not None:
        bv_v = vz_v
    elif vbr_v is not None:
        bv_v = vbr_v
    elif vz_v is not None:
        bv_v = vz_v
    elif vr_max_v is not None:
        bv_v = vr_max_v
    else:
        bv_v = base["Bv"]

    cjo_f = cd_f if (cd_f is not None and cd_f > 0.0) else base["Cjo"]
    ibv_a = base["Ibv"]

    params: dict[str, Any] = {
        "diode_type": diode_type,
        "Is": is_a,
        "N": n_val,
        "Rs": rs_val,
        "Cjo": cjo_f,
        "Bv": bv_v,
        "Ibv": ibv_a,
    }
    if vf_v is not None:
        params["vf_v"] = vf_v
    if if_test_a is not None:
        params["if_test_a"] = if_test_a
    if ir_a is not None:
        params["ir_a"] = ir_a
        params["ir_ua"] = ir_a * 1e6
    if trr_s is not None and trr_s > 0.0:
        params["Tt"] = trr_s
    return params


def _behavioral_diode_model(model_name: str, specs: Mapping[str, Any]) -> str:
    """Generate a SPICE ``.model D(...)`` card from extracted diode parameters."""
    parts = [
        f"IS={float(specs['Is']):.3e}",
        f"N={float(specs['N']):.3g}",
        f"RS={float(specs['Rs']):.4g}",
        f"CJO={float(specs['Cjo']):.3e}",
        f"BV={float(specs['Bv']):.4g}",
        f"IBV={float(specs['Ibv']):.3e}",
    ]
    if specs.get("Tt") is not None and float(specs["Tt"]) > 0.0:
        parts.append(f"TT={float(specs['Tt']):.3e}")
    return f".model {model_name} D({' '.join(parts)})\n"


def _lookup_datasheet_extraction(project_dir: Path, mpn: str) -> dict[str, Any] | None:
    """Check ``<project_dir>/datasheets/extracted/`` for a structured Spec Extraction JSON.

    Skips ``*.plan.json`` planner files, matches against ``source.mpn`` as well as
    filename stem via guarded bidirectional prefix/stem matching, and preserves legacy
    flat-dict compatibility.
    """
    ext_dir = project_dir / "datasheets" / "extracted"
    if not ext_dir.is_dir():
        return None
    norm = _norm_mpn(mpn)
    if not norm:
        return None

    best_score: tuple[int, int] | None = None
    best_data: dict[str, Any] | None = None

    for jf in sorted(ext_dir.glob("*.json")):
        if jf.name.endswith(".plan.json"):
            continue
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue

        candidates: list[str] = [_norm_mpn(jf.stem)]
        source_block = data.get("source")
        if isinstance(source_block, dict) and isinstance(source_block.get("mpn"), str):
            candidates.append(_norm_mpn(source_block["mpn"]))

        file_best: tuple[int, int] | None = None
        for cand in candidates:
            score = _mpn_match_score(norm, cand)
            if score is not None and (file_best is None or score > file_best):
                file_best = score

        if file_best is not None and (best_score is None or file_best > best_score):
            best_score = file_best
            best_data = data

    return best_data


def resolve_part_model(
    ref: str,
    mpn_or_value: str,
    part_type: str = "opamp",
    *,
    project_dir: Path | str | None = None,
) -> ResolvedModel:
    """Resolve a SPICE model through the kicad-happy cascade + diode/LED lookup table."""
    mpn = mpn_or_value.strip()
    proj = Path(project_dir).resolve() if project_dir is not None else None
    ptype = part_type.lower()

    # Tier 1: Project-local spice/models/ macromodel or cached subcircuit
    if proj is not None:
        cached = _lookup_project_spice_model(proj, mpn)
        if cached is not None:
            mname, fidelity, card = cached
            return ResolvedModel(
                ref=ref,
                mpn=mpn,
                part_type=ptype,
                model_name=mname,
                fidelity=fidelity,
                source="project:spice/models",
                spice_card=card,
            )

        # Tier 2: Project-local datasheets/extracted/ Spec Extraction
        extracted = _lookup_datasheet_extraction(proj, mpn)
        if extracted is not None and ptype == "opamp":
            opamp_specs = _parse_extracted_opamp_specs(extracted)
            if opamp_specs is not None:
                mname = f"OPAMP_{_sanitize_name(mpn)}"
                return ResolvedModel(
                    ref=ref,
                    mpn=mpn,
                    part_type=ptype,
                    model_name=mname,
                    fidelity=BEHAVIORAL_DATASHEET,
                    source="project:datasheets/extracted",
                    spice_card=_behavioral_opamp_subckt(mname, mpn, opamp_specs),
                    params=dict(opamp_specs),
                )
        if extracted is not None and ptype in ("diode", "led"):
            diode_specs = _parse_extracted_diode_specs(extracted)
            if diode_specs is not None:
                mname = f"D_{_sanitize_name(mpn)}"
                return ResolvedModel(
                    ref=ref,
                    mpn=mpn,
                    part_type=ptype,
                    model_name=mname,
                    fidelity=BEHAVIORAL_DATASHEET,
                    source="project:datasheets/extracted",
                    spice_card=_behavioral_diode_model(mname, diode_specs),
                    params=dict(diode_specs),
                )

    # Tier 3a: Diode / LED curated behavioral parameter table
    if ptype in ("diode", "led"):
        up = mpn.upper()
        for key, params in DIODE_MODEL_TABLE.items():
            if up.startswith(key) or key in up:
                mname = f"D_{_sanitize_name(key)}"
                card = (
                    f".model {mname} D("
                    f"IS={params['Is']:.3e} N={params['N']} RS={params['Rs']} "
                    f"CJO={params['Cjo']:.3e} BV={params['Bv']} IBV={params['Ibv']:.3e})\n"
                )
                return ResolvedModel(
                    ref=ref,
                    mpn=mpn,
                    part_type=ptype,
                    model_name=mname,
                    fidelity=BEHAVIORAL_LOOKUP,
                    source="analog-stage-verify:diode_table",
                    spice_card=card,
                    params=dict(params),
                )
        mname = f"D_IDEAL_{_sanitize_name(ref)}"
        return ResolvedModel(
            ref=ref,
            mpn=mpn,
            part_type=ptype,
            model_name=mname,
            fidelity=IDEAL,
            source="fallback:ideal",
            spice_card=f".model {mname} D(IS=1e-14 N=1.0)\n",
        )

    # Tier 3b: kicad-happy spice_part_library.py lookup for op-amps
    if ptype == "opamp":
        specs = _lookup_kicad_happy_opamp(mpn)
        if specs is not None:
            mname = f"OPAMP_{_sanitize_name(mpn)}"
            return ResolvedModel(
                ref=ref,
                mpn=mpn,
                part_type=ptype,
                model_name=mname,
                fidelity=BEHAVIORAL_LOOKUP,
                source="kicad-happy:spice_part_library",
                spice_card=_behavioral_opamp_subckt(mname, mpn, specs),
                params=dict(specs),
            )
        mname = f"OPAMP_IDEAL_{_sanitize_name(ref)}"
        return ResolvedModel(
            ref=ref,
            mpn=mpn,
            part_type=ptype,
            model_name=mname,
            fidelity=IDEAL,
            source="fallback:ideal",
            spice_card=_ideal_opamp_subckt(mname),
        )

    # Generic fallback
    mname = f"IDEAL_{_sanitize_name(ref)}"
    return ResolvedModel(
        ref=ref,
        mpn=mpn,
        part_type=ptype,
        model_name=mname,
        fidelity=IDEAL,
        source="fallback:ideal",
        spice_card="",
    )


def validate_model_fidelity(
    models: Sequence[ResolvedModel],
    non_ideal_checks: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Validate canonical Model Fidelity tiers and warn when non-ideal checks rely on ``ideal``."""
    warnings: list[dict[str, Any]] = []
    checks = list(non_ideal_checks)

    for m in models:
        if m.fidelity not in CANONICAL_FIDELITY_TIERS:
            raise ValueError(
                f"Non-canonical Model Fidelity {m.fidelity!r} on {m.ref} ({m.mpn}); "
                f"expected one of {CANONICAL_FIDELITY_TIERS}"
            )
        if checks and m.fidelity == IDEAL:
            warnings.append(
                {
                    "severity": "warn",
                    "ref": m.ref,
                    "mpn": m.mpn,
                    "fidelity": m.fidelity,
                    "checks": checks,
                    "message": (
                        f"Component {m.ref} ({m.mpn}) uses Model Fidelity 'ideal' while "
                        f"evaluating non-ideal check(s) {', '.join(checks)}. "
                        "Run kicad-happy datasheets Spec Extraction or add a vendor macromodel "
                        "under spice/models/ before signing off."
                    ),
                }
            )
    return warnings


# ---------------------------------------------------------------------------
# Built-in 4 stimuli & pot/trimmer corner sweeps
# ---------------------------------------------------------------------------

STIMULUS_PRESETS: dict[str, dict[str, Any]] = {
    "quiet": {
        "description": "0 V idle bias (DC offset, leakage drift, idle LED glow)",
        "card_template": "{name} {pos} {neg} DC 0",
    },
    "nominal": {
        "description": "Typical operating sine waveform (gain, rectification, envelope swing)",
        "card_template": "{name} {pos} {neg} SIN(0 {amp} {freq} 0 0)",
        "default_amp": 2.5,
        "default_freq": 1000.0,
    },
    "hot": {
        "description": "Max expected input / overdrive (headroom, clipping onset, V_CM/V_ID, clamps)",
        "card_template": "{name} {pos} {neg} SIN(0 {amp} {freq} 0 0)",
        "default_amp": 10.0,
        "default_freq": 1000.0,
    },
    "dc_hotplug": {
        "description": "DC offset step + transient (AC-coupling 5*tau settling & thump rejection)",
        "card_template": "{name} {pos} {neg} PULSE(0 {step_v} 1m 10u 10u 100m 200m)",
        "default_step_v": 5.0,
    },
}


def stimulus_source_card(
    name: str,
    pos_node: str,
    neg_node: str,
    preset: str,
    **overrides: Any,
) -> str:
    """Build a SPICE voltage source card for one of the 4 built-in stimuli."""
    if preset not in STIMULUS_PRESETS:
        raise ValueError(
            f"Unknown stimulus preset {preset!r}; expected one of {tuple(STIMULUS_PRESETS)}"
        )
    spec = STIMULUS_PRESETS[preset]
    params = {
        "name": name,
        "pos": pos_node,
        "neg": neg_node,
        "amp": overrides.get("amp", spec.get("default_amp", 2.5)),
        "freq": overrides.get("freq", spec.get("default_freq", 1000.0)),
        "step_v": overrides.get("step_v", spec.get("default_step_v", 5.0)),
    }
    return spec["card_template"].format(**params)


def pot_corners(
    total_ohms: float,
    corners: Sequence[str] = ("min", "mid", "max"),
    *,
    end_epsilon: float = 0.001,
) -> dict[str, tuple[float, float]]:
    """Return ``{corner: (r_top, r_bot)}`` pairs for pot/trimmer corner sweeps (never 0 Ohm)."""
    if total_ohms <= 0:
        raise ValueError(f"Potentiometer resistance must be positive, got {total_ohms}")
    fracs = {"min": end_epsilon, "mid": 0.5, "max": 1.0 - end_epsilon}
    out: dict[str, tuple[float, float]] = {}
    for c in corners:
        if c not in fracs:
            raise ValueError(f"Unknown pot corner {c!r}; expected min, mid, or max")
        f = fracs[c]
        out[c] = (total_ohms * f, total_ohms * (1.0 - f))
    return out


def make_tran_card(
    tstep: str | float,
    tstop: str | float,
    tstart: str | float | None = None,
    tmax: str | float | None = None,
    *,
    uic: bool = False,
) -> str:
    """Build an ngspice ``.tran`` analysis card, defaulting to ``uic=False``.

    Omitting ``uic`` allows ngspice to solve the initial DC operating point before
    starting the transient, avoiding ``Timestep too small`` failures on nonlinear
    rail clamps and series protection diodes.
    """

    def _fmt(val: str | float) -> str:
        return val.strip() if isinstance(val, str) else format_spice_value(float(val))

    parts = [".tran", _fmt(tstep), _fmt(tstop)]
    if tstart is not None:
        parts.append(_fmt(tstart))
    elif tmax is not None:
        parts.append("0")
    if tmax is not None:
        parts.append(_fmt(tmax))
    if uic:
        parts.append("uic")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# ngspice -b runner & .meas parser
# ---------------------------------------------------------------------------

_MEAS_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|failed)\b",
    re.IGNORECASE,
)
_TRAN_UIC_RE = re.compile(r"^\s*\.tran\b[^\n]*\buic\b", re.IGNORECASE | re.MULTILINE)
_NONCONVERGENCE_RE = re.compile(
    r"(?:timestep too small|run simulation\(s\) aborted|no convergence|singular matrix)",
    re.IGNORECASE,
)
_UIC_DIAGNOSTIC_WARNING = (
    "Deck uses '.tran ... uic' (skip initial operating point), which can trigger "
    "'Timestep too small' convergence failures on nonlinear clamps and diodes. "
    "Remove 'uic' (or use make_tran_card(..., uic=False)) so ngspice computes the "
    "DC operating point first."
)


def parse_ngspice_meas(log_text: str) -> dict[str, float | None]:
    """Parse ``.meas`` output lines from ngspice stdout/log text."""
    results: dict[str, float | None] = {}
    for line in log_text.splitlines():
        m = _MEAS_RE.match(line)
        if not m:
            continue
        name = m.group(1).lower()
        val_s = m.group(2).lower()
        if val_s == "failed":
            results[name] = None
        else:
            try:
                results[name] = float(val_s)
            except ValueError:
                continue
    return results


@dataclass
class CaseResult:
    """Result of executing a single ngspice transient bench case."""

    name: str
    stimulus: str
    status: str  # "pass", "warn", "fail", "skipped"
    measurements: dict[str, float | None] = field(default_factory=dict)
    checks: list[dict[str, Any]] = field(default_factory=list)
    cir_path: str = ""
    log_path: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_output_dir(project_dir: Path | str | None = None) -> Path:
    """Return default ``<project>/analysis/analog_verify`` output directory."""
    base = (
        Path(project_dir).resolve() if project_dir is not None else Path.cwd().resolve()
    )
    return base / "analysis" / "analog_verify"


def run_ngspice_case(
    name: str,
    netlist_text: str,
    *,
    stimulus: str = "",
    output_dir: Path | str | None = None,
    timeout_s: float = 30.0,
) -> CaseResult:
    """Write ``<name>.cir``, execute ``ngspice -b``, and parse ``.meas`` values.

    Degrades gracefully to ``status="skipped"`` if ``ngspice`` is not installed.
    """
    out_dir = Path(output_dir) if output_dir is not None else default_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_name(name)
    cir_path = out_dir / f"{safe_name}.cir"
    log_path = out_dir / f"{safe_name}.log"
    cir_path.write_text(netlist_text, encoding="utf-8")

    ngspice = toolchain.find_ngspice()
    if ngspice is None:
        return CaseResult(
            name=name,
            stimulus=stimulus or name,
            status="skipped",
            cir_path=str(cir_path),
            log_path=str(log_path),
            error="ngspice not found in NGSPICE_PATH or PATH; simulation skipped.",
        )

    has_uic = bool(_TRAN_UIC_RE.search(netlist_text))

    try:
        proc = subprocess.run(
            [str(ngspice), "-b", "-o", str(log_path), str(cir_path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        warnings = [_UIC_DIAGNOSTIC_WARNING] if has_uic else []
        err_msg = f"ngspice timed out after {timeout_s:.1f} s"
        if warnings:
            err_msg = f"{err_msg}; {warnings[0]}"
        return CaseResult(
            name=name,
            stimulus=stimulus or name,
            status="fail",
            cir_path=str(cir_path),
            log_path=str(log_path),
            error=err_msg,
            warnings=warnings,
        )

    log_text = (
        log_path.read_text(encoding="utf-8", errors="replace")
        if log_path.is_file()
        else ""
    )
    combined = log_text + "\n" + proc.stdout
    combined_with_err = combined + "\n" + proc.stderr
    measurements = parse_ngspice_meas(combined)
    nonconvergent = bool(_NONCONVERGENCE_RE.search(combined_with_err))

    if proc.returncode != 0 or nonconvergent:
        if proc.returncode != 0:
            err_detail = (
                proc.stderr.strip() or f"ngspice exited with code {proc.returncode}"
            )
        else:
            err_detail = "ngspice transient simulation did not converge"
        warnings = [_UIC_DIAGNOSTIC_WARNING] if has_uic else []
        if warnings:
            err_detail = f"{err_detail}; {warnings[0]}"
        return CaseResult(
            name=name,
            stimulus=stimulus or name,
            status="fail",
            measurements=measurements,
            cir_path=str(cir_path),
            log_path=str(log_path),
            error=err_detail,
            warnings=warnings,
        )

    return CaseResult(
        name=name,
        stimulus=stimulus or name,
        status="pass",
        measurements=measurements,
        cir_path=str(cir_path),
        log_path=str(log_path),
    )


# ---------------------------------------------------------------------------
# 5-Section Markdown & JSON Report Generator
# ---------------------------------------------------------------------------


def _normalize_audit_findings(
    audit_findings: AuditReport | Sequence[AuditFinding | dict[str, Any]],
) -> list[AuditFinding | dict[str, Any]]:
    """Accept either an :class:`AuditReport` or a sequence of findings/dicts."""
    if isinstance(audit_findings, AuditReport):
        return list(audit_findings.findings)
    return list(audit_findings)


def render_markdown_report(
    *,
    title: str,
    audit_findings: AuditReport | Sequence[AuditFinding | dict[str, Any]],
    headroom_notes: Sequence[str],
    case_results: Sequence[CaseResult],
    models: Sequence[ResolvedModel],
    fidelity_warnings: Sequence[dict[str, Any]],
    topology_notes: Sequence[str],
) -> str:
    """Render the standardized 5-section engineering sign-off Markdown report."""
    findings_list = _normalize_audit_findings(audit_findings)
    lines: list[str] = [f"# {title}", ""]

    # Section 1
    lines.append("## 1. Stage-Boundary Audit Summary")
    lines.append("")
    if not findings_list:
        lines.append("No `ASV-001`..`ASV-003` warnings or errors reported.")
    else:
        lines.append("| Rule | Severity | Net | Components | Summary |")
        lines.append("|---|---|---|---|---|")
        for f in findings_list:
            fd = f.to_dict() if isinstance(f, AuditFinding) else dict(f)
            comps = ", ".join(fd.get("components", []))
            lines.append(
                f"| `{fd.get('rule_id', '')}` | `{fd.get('severity', '')}` | "
                f"`{fd.get('net', '')}` | {comps} | {fd.get('message', '')} |"
            )
    lines.append("")

    # Section 2
    lines.append("## 2. Headroom, V_CM / V_ID, and Offset / Gain Budget")
    lines.append("")
    if headroom_notes:
        for note in headroom_notes:
            lines.append(f"- {note}")
    else:
        lines.append(
            "- Pending headroom, common-mode ($V_{CM}$), differential ($V_{ID}$), and offset budget notes."
        )
    lines.append("")

    # Section 3
    lines.append("## 3. Full-Chain Transient Results")
    lines.append("")
    if not case_results:
        lines.append("No transient cases executed.")
    else:
        lines.append("| Case | Stimulus | Status | Measurements |")
        lines.append("|---|---|---|---|")
        for c in case_results:
            meas_str = ", ".join(
                f"`{k}={v:.4g}`" if isinstance(v, float) else f"`{k}=failed`"
                for k, v in sorted(c.measurements.items())
            )
            if not meas_str:
                meas_str = c.error or "—"
            lines.append(f"| `{c.name}` | `{c.stimulus}` | `{c.status}` | {meas_str} |")
    lines.append("")

    # Section 4
    lines.append("## 4. Component Model Fidelity Table")
    lines.append("")
    if not models:
        lines.append("No active or nonlinear models registered.")
    else:
        lines.append("| Ref | MPN / Part | Type | Model Fidelity | Source |")
        lines.append("|---|---|---|---|---|")
        for m in models:
            lines.append(
                f"| `{m.ref}` | `{m.mpn}` | `{m.part_type}` | `{m.fidelity}` | `{m.source}` |"
            )
    if fidelity_warnings:
        lines.append("")
        lines.append("**Model Fidelity Caveats:**")
        for w in fidelity_warnings:
            lines.append(f"- **WARN:** {w.get('message', '')}")
    lines.append("")

    # Section 5
    lines.append("## 5. Topology & Deviation Notes")
    lines.append("")
    if topology_notes:
        for note in topology_notes:
            lines.append(f"- {note}")
    else:
        lines.append("- None recorded.")
    lines.append("")

    return "\n".join(lines)


def write_bench_reports(
    *,
    title: str,
    output_dir: Path | str | None,
    audit_findings: AuditReport | Sequence[AuditFinding | dict[str, Any]],
    headroom_notes: Sequence[str],
    case_results: Sequence[CaseResult],
    models: Sequence[ResolvedModel],
    fidelity_warnings: Sequence[dict[str, Any]],
    topology_notes: Sequence[str],
    stem: str = "report",
) -> tuple[Path, Path]:
    """Write ``<stem>.json`` and 5-section ``<stem>.md`` to *output_dir*."""
    out_dir = Path(output_dir) if output_dir is not None else default_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    findings_list = _normalize_audit_findings(audit_findings)

    payload = {
        "title": title,
        "audit_findings": [
            f.to_dict() if isinstance(f, AuditFinding) else dict(f)
            for f in findings_list
        ],
        "headroom_notes": list(headroom_notes),
        "cases": [c.to_dict() for c in case_results],
        "models": [m.to_dict() for m in models],
        "fidelity_warnings": list(fidelity_warnings),
        "topology_notes": list(topology_notes),
    }
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    md_text = render_markdown_report(
        title=title,
        audit_findings=findings_list,
        headroom_notes=headroom_notes,
        case_results=case_results,
        models=models,
        fidelity_warnings=fidelity_warnings,
        topology_notes=topology_notes,
    )
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path
