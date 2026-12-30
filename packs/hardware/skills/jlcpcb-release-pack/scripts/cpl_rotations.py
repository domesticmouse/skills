#!/usr/bin/env python3
"""3-tier KiCad-to-JLCPCB CPL rotation offset resolver and audit table generator.

Python 3.9+ stdlib-only. Importable by ``release_pack.py`` and usable as a standalone CLI.

3-tier precedence (highest to lowest):
  - Tier 1: Component ``JLCPCB_Rotation_Offset`` property, or project ``cpl-rotations.json``
    keyed by ``Reference`` > ``MPN`` > ``LCSC``.
  - Tier 2: Built-in KiCad 10 package regex table handling ``F.Cu`` (top) vs. ``B.Cu`` (bottom)
    deterministically.
  - Tier 3: Any unmatched polarized or multi-pin (``>=3`` pins) assembled part is flagged
    ``UNVERIFIED_ROTATION`` (warning by default; hard-fail under ``--strict``).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _hw_path  # noqa: F401
from kicad_hw import sexp

# ---------------------------------------------------------------------------
# Built-in Tier 2 KiCad 10 -> JLCPCB rotation offset table (degrees)
# ---------------------------------------------------------------------------

# Ordered from most specific to most general. Each tuple: (regex, offset_deg, label)
BUILTIN_ROTATION_RULES: tuple[tuple[re.Pattern[str], float, str], ...] = (
    # SOIC / SOP / TSSOP / SSOP / MSOP / VSOP
    (
        re.compile(r"(?:^|[:_\-])(?:SOIC|SOP|HSOP|ESOP)-?\d*", re.IGNORECASE),
        270.0,
        "SOIC-*",
    ),
    (
        re.compile(r"(?:^|[:_\-])(?:TSSOP|SSOP|MSOP|VSOP|HTSSOP)-?\d*", re.IGNORECASE),
        270.0,
        "TSSOP-*",
    ),
    # QFN / DFN / QFP / LQFP / TQFP
    (
        re.compile(
            r"(?:^|[:_\-])(?:QFN|DFN|WQFN|VQFN|UQFN|LQFP|TQFP|QFP)-?\d*", re.IGNORECASE
        ),
        270.0,
        "QFN-*",
    ),
    # SOT-223 before SOT-23
    (re.compile(r"(?:^|[:_\-])SOT-?223", re.IGNORECASE), 180.0, "SOT-223*"),
    (re.compile(r"(?:^|[:_\-])SOT-?23", re.IGNORECASE), 180.0, "SOT-23*"),
    (re.compile(r"(?:^|[:_\-])SOT-?323|SC-?70", re.IGNORECASE), 180.0, "SOT-323/SC-70"),
    (re.compile(r"(?:^|[:_\-])SOT-?89", re.IGNORECASE), 180.0, "SOT-89*"),
    # SOD diodes
    (re.compile(r"(?:^|[:_\-])SOD-?(?:123|323|523)", re.IGNORECASE), 180.0, "SOD-123*"),
    # SMA / SMB / SMC / DO-214 diodes
    (
        re.compile(
            r"(?:^|[:_\-])(?:D_)?(?:SMA|SMB|SMC|DO-?214)(?:$|[:_\-])", re.IGNORECASE
        ),
        180.0,
        "SMA/SMB/SMC",
    ),
    # Polarized SMD capacitors (electrolytic / tantalum)
    (
        re.compile(
            r"(?:^|[:_\-])(?:CP_Elec|CP_Radial|CP_EIA|C_Elec|C_Tant|CP_Tant)",
            re.IGNORECASE,
        ),
        180.0,
        "Polarized Cap",
    ),
    # SMD LEDs
    (
        re.compile(r"(?:^|[:_\-])LED_(?:SMD|0402|0603|0805|1206|PLCC)", re.IGNORECASE),
        180.0,
        "SMD LED",
    ),
    (re.compile(r"^LED_SMD:", re.IGNORECASE), 180.0, "SMD LED"),
    # Standard symmetric 2-pin SMD chip passives (0201..2512)
    (
        re.compile(
            r"(?:^|[:_\-])(?:R|C|L|FB)_(?:0201|0402|0603|0805|1206|1210|1812|2010|2512)",
            re.IGNORECASE,
        ),
        0.0,
        "2-pin SMD Passive",
    ),
    (
        re.compile(
            r"^(?:Resistor_SMD|Capacitor_SMD|Inductor_SMD|Ferrite_Bead_SMD):",
            re.IGNORECASE,
        ),
        0.0,
        "2-pin SMD Passive",
    ),
)

_POLARIZED_REF_RE = re.compile(
    r"^(?:D|LED|Q|U|IC|J|P|CN|CON|Y|X|CR|VR|TVS|CP)\d+", re.IGNORECASE
)
_POLARIZED_FP_RE = re.compile(
    r"(?:diode|led|polar|elec|tant|sot|soic|sop|qfn|dfn|qfp|bga|conn|header|usb|jack|switch|mosfet|transistor|ic)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CplPart:
    """Input metadata for a single assembled component in CPL rotation resolution."""

    ref: str
    footprint: str = ""
    layer: str = "top"
    kicad_rot: float = 0.0
    mpn: str = ""
    lcsc: str = ""
    pin_count: int = 0
    rotation_offset_prop: str | None = None


@dataclass(frozen=True)
class RotationRecord:
    """Resolved rotation audit row for one component."""

    ref: str
    footprint: str
    layer: str  # "top" or "bottom"
    kicad_rot: float
    offset_deg: float
    jlc_rot: float
    tier: str  # tier1_property | tier1_reference | tier1_mpn | tier1_lcsc | tier2_builtin | tier2_symmetric_2pin | tier3_unverified
    source: str
    status: str  # "OK" or "UNVERIFIED_ROTATION"


@dataclass
class RotationAuditResult:
    """Aggregate result of resolving CPL rotations for a board."""

    strict: bool
    records: list[RotationRecord] = field(default_factory=list)
    unverified_refs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "strict": self.strict,
            "passed": self.passed,
            "total_parts": len(self.records),
            "unverified_count": len(self.unverified_refs),
            "unverified_refs": list(self.unverified_refs),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
            "records": [asdict(r) for r in self.records],
        }


# ---------------------------------------------------------------------------
# Normalization & math helpers
# ---------------------------------------------------------------------------


def normalize_layer(layer: str) -> str:
    """Normalize KiCad/JLCPCB layer string to ``'top'`` or ``'bottom'``."""
    low = (layer or "").strip().lower()
    if low in ("bottom", "b.cu", "back", "b", "bot"):
        return "bottom"
    return "top"


def normalize_angle(deg: float) -> float:
    """Normalize an angle in degrees into ``[0.0, 360.0)`` avoiding ``-0.0``."""
    val = round(float(deg) % 360.0, 4)
    if val >= 360.0 or val == 0.0:
        return 0.0
    return val


def apply_rotation(kicad_rot: float, offset_deg: float, layer: str) -> float:
    """Compute JLCPCB placement rotation from KiCad rotation, offset, and copper side.

    - ``top`` (``F.Cu``): ``(kicad_rot + offset_deg) % 360``
    - ``bottom`` (``B.Cu``): ``(180 - kicad_rot + offset_deg) % 360``
    """
    side = normalize_layer(layer)
    if side == "bottom":
        return normalize_angle(180.0 - float(kicad_rot) + float(offset_deg))
    return normalize_angle(float(kicad_rot) + float(offset_deg))


def _parse_float_opt(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Overrides loading (cpl-rotations.json)
# ---------------------------------------------------------------------------


def load_overrides_file(path: Path | str) -> dict[str, dict[str, float]]:
    """Load a project ``cpl-rotations.json`` override file.

    Supports structured sections (``by_reference``, ``by_mpn``, ``by_lcsc``) as well as
    optional flat top-level keys (``{"U1": 270, "C6962": 180}``).
    """
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"CPL overrides file not found: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    return normalize_overrides(raw)


def normalize_overrides(raw: Mapping[str, Any] | None) -> dict[str, dict[str, float]]:
    """Normalize an in-memory overrides dict into ``by_reference``/``by_mpn``/``by_lcsc`` maps."""
    out: dict[str, dict[str, float]] = {
        "by_reference": {},
        "by_mpn": {},
        "by_lcsc": {},
    }
    if not raw:
        return out

    section_map = {
        "by_reference": "by_reference",
        "reference": "by_reference",
        "references": "by_reference",
        "by_mpn": "by_mpn",
        "mpn": "by_mpn",
        "by_lcsc": "by_lcsc",
        "lcsc": "by_lcsc",
    }

    for k, v in raw.items():
        if k in ("$schema", "comment", "notes", "description"):
            continue
        lk = str(k).strip().lower()
        if lk in section_map and isinstance(v, Mapping):
            target = out[section_map[lk]]
            for item_k, item_v in v.items():
                ang = _parse_float_opt(item_v)
                if ang is not None:
                    target[str(item_k).strip()] = ang
        else:
            ang = _parse_float_opt(v)
            if ang is not None:
                key_str = str(k).strip()
                if re.match(r"^C\d+$", key_str, re.IGNORECASE):
                    out["by_lcsc"][key_str.upper()] = ang
                else:
                    out["by_reference"][key_str] = ang

    return out


# ---------------------------------------------------------------------------
# Core 3-tier resolver
# ---------------------------------------------------------------------------


def _is_polarized_or_multipin(part: CplPart) -> bool:
    if part.pin_count >= 3:
        return True
    if _POLARIZED_REF_RE.match(part.ref or ""):
        return True
    return bool(_POLARIZED_FP_RE.search(part.footprint or ""))


def _match_tier2(footprint: str) -> tuple[float, str] | None:
    fp = (footprint or "").strip()
    if not fp:
        return None
    for pat, offset, label in BUILTIN_ROTATION_RULES:
        if pat.search(fp):
            return (offset, label)
    return None


def resolve_part_rotation(
    part: CplPart,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> RotationRecord:
    """Resolve a single component's JLCPCB rotation offset using 3-tier precedence."""
    norm_ov = normalize_overrides(overrides)
    side = normalize_layer(part.layer)

    # Tier 1a: Component JLCPCB_Rotation_Offset property
    prop_offset = _parse_float_opt(part.rotation_offset_prop)
    if prop_offset is not None:
        return RotationRecord(
            ref=part.ref,
            footprint=part.footprint,
            layer=side,
            kicad_rot=normalize_angle(part.kicad_rot),
            offset_deg=normalize_angle(prop_offset),
            jlc_rot=apply_rotation(part.kicad_rot, prop_offset, side),
            tier="tier1_property",
            source="JLCPCB_Rotation_Offset",
            status="OK",
        )

    # Tier 1b: cpl-rotations.json by Reference
    if part.ref in norm_ov["by_reference"]:
        off = norm_ov["by_reference"][part.ref]
        return RotationRecord(
            ref=part.ref,
            footprint=part.footprint,
            layer=side,
            kicad_rot=normalize_angle(part.kicad_rot),
            offset_deg=normalize_angle(off),
            jlc_rot=apply_rotation(part.kicad_rot, off, side),
            tier="tier1_reference",
            source=f"cpl-rotations.json (Reference={part.ref})",
            status="OK",
        )

    # Tier 1c: cpl-rotations.json by MPN
    if part.mpn and part.mpn in norm_ov["by_mpn"]:
        off = norm_ov["by_mpn"][part.mpn]
        return RotationRecord(
            ref=part.ref,
            footprint=part.footprint,
            layer=side,
            kicad_rot=normalize_angle(part.kicad_rot),
            offset_deg=normalize_angle(off),
            jlc_rot=apply_rotation(part.kicad_rot, off, side),
            tier="tier1_mpn",
            source=f"cpl-rotations.json (MPN={part.mpn})",
            status="OK",
        )

    # Tier 1d: cpl-rotations.json by LCSC (case-insensitive)
    lcsc_upper = (part.lcsc or "").strip().upper()
    lcsc_map = {k.upper(): v for k, v in norm_ov["by_lcsc"].items()}
    if lcsc_upper and lcsc_upper in lcsc_map:
        off = lcsc_map[lcsc_upper]
        return RotationRecord(
            ref=part.ref,
            footprint=part.footprint,
            layer=side,
            kicad_rot=normalize_angle(part.kicad_rot),
            offset_deg=normalize_angle(off),
            jlc_rot=apply_rotation(part.kicad_rot, off, side),
            tier="tier1_lcsc",
            source=f"cpl-rotations.json (LCSC={lcsc_upper})",
            status="OK",
        )

    # Tier 2: Built-in KiCad 10 package regex table
    t2 = _match_tier2(part.footprint)
    if t2 is not None:
        off, label = t2
        return RotationRecord(
            ref=part.ref,
            footprint=part.footprint,
            layer=side,
            kicad_rot=normalize_angle(part.kicad_rot),
            offset_deg=normalize_angle(off),
            jlc_rot=apply_rotation(part.kicad_rot, off, side),
            tier="tier2_builtin",
            source=f"builtin ({label})",
            status="OK",
        )

    # Tier 3: Unmatched polarized or multi-pin (>=3) -> UNVERIFIED_ROTATION
    if _is_polarized_or_multipin(part):
        return RotationRecord(
            ref=part.ref,
            footprint=part.footprint,
            layer=side,
            kicad_rot=normalize_angle(part.kicad_rot),
            offset_deg=0.0,
            jlc_rot=apply_rotation(part.kicad_rot, 0.0, side),
            tier="tier3_unverified",
            source="unmatched (needs override)",
            status="UNVERIFIED_ROTATION",
        )

    # Unmatched 2-pin non-polarized passive -> symmetric 0 deg
    return RotationRecord(
        ref=part.ref,
        footprint=part.footprint,
        layer=side,
        kicad_rot=normalize_angle(part.kicad_rot),
        offset_deg=0.0,
        jlc_rot=apply_rotation(part.kicad_rot, 0.0, side),
        tier="tier2_symmetric_2pin",
        source="2-pin non-polarized default",
        status="OK",
    )


def resolve_cpl_rotations(
    parts: Sequence[CplPart],
    *,
    overrides: Mapping[str, Any] | None = None,
    strict: bool = False,
) -> RotationAuditResult:
    """Resolve rotations for *parts* and produce a :class:`RotationAuditResult`."""
    norm_ov = normalize_overrides(overrides)
    result = RotationAuditResult(strict=strict)

    for part in parts:
        rec = resolve_part_rotation(part, norm_ov)
        result.records.append(rec)
        if rec.status == "UNVERIFIED_ROTATION":
            result.unverified_refs.append(rec.ref)
            msg = (
                f"UNVERIFIED_ROTATION: {rec.ref} ({rec.footprint or 'unknown footprint'}, "
                f"{rec.layer}) has no Tier 1 override or Tier 2 package match. "
                f"Add JLCPCB_Rotation_Offset property or an entry in cpl-rotations.json."
            )
            if strict:
                result.errors.append(msg)
            else:
                result.warnings.append(msg)

    return result


# ---------------------------------------------------------------------------
# PCB metadata extraction & CSV adjustment helpers
# ---------------------------------------------------------------------------


def extract_pcb_part_metadata(pcb_path: Path | str) -> dict[str, dict[str, Any]]:
    """Extract per-reference footprint metadata from a ``.kicad_pcb`` S-expression file."""
    root = sexp.load_file(pcb_path)
    meta: dict[str, dict[str, Any]] = {}
    for fp in sexp.find_all(root, "footprint"):
        lib_id = str(fp[1]) if len(fp) >= 2 and not isinstance(fp[1], list) else ""
        props = sexp.get_props(fp)
        ref = props.get("Reference", "").strip()
        if not ref:
            continue
        layer = sexp.atom(fp, "layer", "F.Cu") or "F.Cu"
        pad_nums: set[str] = set()
        for pad in sexp.find_all(fp, "pad"):
            pnum = str(pad[1]) if len(pad) >= 2 and not isinstance(pad[1], list) else ""
            ptype = (
                str(pad[2]) if len(pad) >= 3 and not isinstance(pad[2], list) else ""
            )
            if ptype != "np_thru_hole" and pnum:
                pad_nums.add(pnum)
        meta[ref] = {
            "footprint": lib_id,
            "layer": layer,
            "mpn": props.get("MPN", "").strip(),
            "lcsc": props.get("LCSC", "").strip(),
            "pin_count": len(pad_nums),
            "rotation_offset_prop": props.get("JLCPCB_Rotation_Offset"),
        }
    return meta


def apply_rotations_to_cpl_csv(
    cpl_in: Path | str,
    cpl_out: Path | str,
    *,
    part_metadata: Mapping[str, Mapping[str, Any]] | None = None,
    overrides: Mapping[str, Any] | None = None,
    strict: bool = False,
) -> RotationAuditResult:
    """Read a JLCPCB-format CPL CSV, apply 3-tier rotations, and write *cpl_out*."""
    in_path = Path(cpl_in)
    with in_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(
            reader.fieldnames or ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
        )
        rows = list(reader)

    meta_map = part_metadata or {}
    parts: list[CplPart] = []
    for row in rows:
        ref = (row.get("Designator") or row.get("Ref") or "").strip()
        if not ref:
            continue
        m = meta_map.get(ref, {})
        rot_raw = row.get("Rotation") or row.get("Rot") or "0"
        kicad_rot = _parse_float_opt(rot_raw) or 0.0
        layer = row.get("Layer") or row.get("Side") or str(m.get("layer", "top"))
        parts.append(
            CplPart(
                ref=ref,
                footprint=str(m.get("footprint") or row.get("Package") or ""),
                layer=layer,
                kicad_rot=kicad_rot,
                mpn=str(m.get("mpn") or ""),
                lcsc=str(m.get("lcsc") or ""),
                pin_count=int(m.get("pin_count") or 0),
                rotation_offset_prop=m.get("rotation_offset_prop"),
            )
        )

    audit = resolve_cpl_rotations(parts, overrides=overrides, strict=strict)
    rec_by_ref = {r.ref: r for r in audit.records}

    rot_col = (
        "Rotation"
        if "Rotation" in fieldnames
        else ("Rot" if "Rot" in fieldnames else "Rotation")
    )
    layer_col = (
        "Layer"
        if "Layer" in fieldnames
        else ("Side" if "Side" in fieldnames else "Layer")
    )
    if rot_col not in fieldnames:
        fieldnames.append(rot_col)

    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        ref = (row.get("Designator") or row.get("Ref") or "").strip()
        rec = rec_by_ref.get(ref)
        if rec is not None:
            rot_val = rec.jlc_rot
            row[rot_col] = f"{rot_val:g}"
            if layer_col in row:
                row[layer_col] = rec.layer
        writer.writerow(row)

    out_path = Path(cpl_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())
    return audit


# ---------------------------------------------------------------------------
# Markdown audit table formatter
# ---------------------------------------------------------------------------


def format_rotation_audit_markdown(records: Sequence[RotationRecord]) -> str:
    """Render a per-part Markdown rotation audit table for ``fab-gate-report.md``."""
    lines = [
        "| Ref | Footprint | Layer | KiCad Rot | Offset | JLCPCB Rot | Source | Status |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ]
    for r in records:
        fp_display = r.footprint or "-"
        lines.append(
            f"| {r.ref} | `{fp_display}` | {r.layer} | {r.kicad_rot:g}° | "
            f"{r.offset_deg:g}° | {r.jlc_rot:g}° | {r.source} | {r.status} |"
        )
    if not records:
        lines.append("| *(none)* | - | - | - | - | - | - | - |")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Standalone CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="3-tier KiCad-to-JLCPCB CPL rotation offset resolver and auditor."
    )
    parser.add_argument("cpl_csv", help="Input JLCPCB-format CPL CSV file")
    parser.add_argument(
        "--pcb",
        help="Optional .kicad_pcb file for footprint/MPN/LCSC/property enrichment",
    )
    parser.add_argument("--overrides", help="Optional cpl-rotations.json override file")
    parser.add_argument(
        "--out",
        "-o",
        help="Output adjusted CPL CSV path (defaults to in-place preview only if omitted)",
    )
    parser.add_argument(
        "--strict", action="store_true", help="Hard-fail on UNVERIFIED_ROTATION parts"
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit JSON audit report to stdout"
    )
    args = parser.parse_args(argv)

    meta = extract_pcb_part_metadata(args.pcb) if args.pcb else {}
    overrides = load_overrides_file(args.overrides) if args.overrides else {}

    out_path = (
        Path(args.out) if args.out else Path(args.cpl_csv).with_suffix(".adjusted.csv")
    )
    audit = apply_rotations_to_cpl_csv(
        args.cpl_csv,
        out_path,
        part_metadata=meta,
        overrides=overrides,
        strict=args.strict,
    )

    if args.json:
        print(json.dumps(audit.to_dict(), indent=2))
    else:
        print(format_rotation_audit_markdown(audit.records))
        if audit.warnings:
            print("\nWarnings:", file=sys.stderr)
            for w in audit.warnings:
                print(f"  - {w}", file=sys.stderr)
        if audit.errors:
            print("\nErrors:", file=sys.stderr)
            for e in audit.errors:
                print(f"  - {e}", file=sys.stderr)

    return 0 if audit.passed else 1


if __name__ == "__main__":
    sys.exit(main())
