#!/usr/bin/env python3
"""End-to-end JLCPCB fabrication & assembly exporter and 5-group fail-closed Fab Gate.

Python 3.9+ stdlib-only. Runs under both system ``python3`` and ``KICAD_PYTHON``
(resolving a Python 3.10+ interpreter automatically when delegating to ``kicad-happy``).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _hw_path  # noqa: F401
import cpl_rotations as cr
from kicad_hw import fab_presets, mechanical_anchors, sexp, toolchain

_EXTENDED_FEEDER_FEE_USD = 3.0

_GERBER_LAYERS_2L = (
    "F.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts"
)
_GERBER_LAYERS_4L = "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts"
_GERBER_LAYERS_2L_BARE = "F.Cu,B.Cu,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts"
_GERBER_LAYERS_4L_BARE = (
    "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts"
)


ASSEMBLY_ECONOMIC = "economic"
ASSEMBLY_STANDARD = "standard"
ASSEMBLY_BARE_PCB = "bare-pcb"
ASSEMBLY_MODES: tuple[str, ...] = (
    ASSEMBLY_ECONOMIC,
    ASSEMBLY_STANDARD,
    ASSEMBLY_BARE_PCB,
)


def is_bare_pcb(assembly_mode: str | None) -> bool:
    """Return True when *assembly_mode* is ``bare-pcb`` (fabrication-only, no BOM/CPL)."""
    return assembly_mode == ASSEMBLY_BARE_PCB


def _gerber_layers_for(copper_layer_count: int, assembly_mode: str) -> str:
    """Return the ``kicad-cli`` Gerber ``--layers`` list for the layer count and Assembly Mode."""
    is_4l = copper_layer_count >= 4
    if is_bare_pcb(assembly_mode):
        return _GERBER_LAYERS_4L_BARE if is_4l else _GERBER_LAYERS_2L_BARE
    return _GERBER_LAYERS_4L if is_4l else _GERBER_LAYERS_2L


_CANONICAL_FEEDER_CLASSES = {"basic", "preferred", "extended", "unknown"}


# ---------------------------------------------------------------------------
# Data models for PCB footprint inspection & Assembly Mode classification
# ---------------------------------------------------------------------------


@dataclass
class PcbFootprint:
    """Parsed footprint record from ``.kicad_pcb``."""

    ref: str
    value: str
    footprint: str
    layer: str  # "F.Cu" or "B.Cu"
    x_mm: float = 0.0
    y_mm: float = 0.0
    rot_deg: float = 0.0
    mpn: str = ""
    manufacturer: str = ""
    lcsc: str = ""
    feeder_class: str = "unknown"
    rotation_offset_prop: str | None = None
    mount_type: str = "mechanical"  # smd | tht | mixed | mechanical
    pin_count: int = 0
    board_only: bool = False
    exclude_from_bom: bool = False
    exclude_from_pos: bool = False
    dnp: bool = False


@dataclass
class PcbInspection:
    """Summary of copper layers and footprints parsed from ``.kicad_pcb``."""

    copper_layer_count: int = 2
    footprints: list[PcbFootprint] = field(default_factory=list)


@dataclass
class AssemblyPlan:
    """Result of classifying PCB footprints under an Assembly Mode."""

    assembly_mode: str  # economic | standard | bare-pcb
    smd_side: str | None = None
    assembled: list[PcbFootprint] = field(default_factory=list)
    hand_solder: list[PcbFootprint] = field(default_factory=list)
    excluded: list[PcbFootprint] = field(default_factory=list)
    front_smd_refs: list[str] = field(default_factory=list)
    back_smd_refs: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def is_bare_pcb(self) -> bool:
        """True when this plan is fabrication-only (``bare-pcb``)."""
        return is_bare_pcb(self.assembly_mode)


# ---------------------------------------------------------------------------
# Pure-Python .kicad_pcb inspection & Assembly Mode classifier
# ---------------------------------------------------------------------------


def _normalize_feeder_class(raw: str | None) -> str:
    val = (raw or "").strip().lower()
    if val in _CANONICAL_FEEDER_CLASSES:
        return val
    if val in ("base", "basic part"):
        return "basic"
    if val in ("preferred extended", "promotional"):
        return "preferred"
    if val in ("expand", "extended part"):
        return "extended"
    return "unknown"


def inspect_pcb_footprints(pcb_text: str) -> PcbInspection:
    """Parse copper layer count and footprint pad types directly from ``.kicad_pcb`` S-exp."""
    root = sexp.parse(pcb_text)

    # Detect copper layers from (layers ...)
    copper_layers: set[str] = set()
    layers_node = sexp.find_first(root, "layers")
    if layers_node is not None:
        for entry in layers_node[1:]:
            if isinstance(entry, list) and len(entry) >= 2:
                lname = str(entry[1])
                if lname.endswith(".Cu"):
                    copper_layers.add(lname)
    copper_count = max(2, len(copper_layers)) if copper_layers else 2

    footprints: list[PcbFootprint] = []
    for fp in sexp.find_all(root, "footprint"):
        lib_id = str(fp[1]) if len(fp) >= 2 and not isinstance(fp[1], list) else ""
        layer = sexp.atom(fp, "layer", "F.Cu") or "F.Cu"
        props = sexp.get_props(fp)
        ref = props.get("Reference", "").strip()
        value = props.get("Value", "").strip()

        x_mm = y_mm = rot_deg = 0.0
        at_node = sexp.find_first(fp, "at")
        if at_node is not None and len(at_node) >= 3:
            x_mm = sexp.as_float(at_node[1], 0.0) or 0.0
            y_mm = sexp.as_float(at_node[2], 0.0) or 0.0
            if len(at_node) >= 4:
                rot_deg = sexp.as_float(at_node[3], 0.0) or 0.0

        # Parse (attr ...) tokens
        attr_tokens: set[str] = set()
        for attr_node in sexp.find_all(fp, "attr"):
            for tok in attr_node[1:]:
                if not isinstance(tok, list):
                    attr_tokens.add(str(tok).strip().lower())

        board_only = "board_only" in attr_tokens
        exclude_from_bom = "exclude_from_bom" in attr_tokens
        exclude_from_pos = "exclude_from_pos_files" in attr_tokens
        dnp = "dnp" in attr_tokens or props.get("DNP", "").strip().lower() in (
            "1",
            "yes",
            "true",
            "dnp",
        )
        # KiCad 10 also supports (dnp yes) / (exclude_from_bom yes) direct child nodes
        for flag_tag in (
            "dnp",
            "exclude_from_bom",
            "exclude_from_pos_files",
            "board_only",
        ):
            flag_node = sexp.find_first(fp, flag_tag)
            if flag_node is not None:
                fval = str(flag_node[1]).lower() if len(flag_node) >= 2 else "yes"
                if fval in ("yes", "true", "1", ""):
                    if flag_tag == "dnp":
                        dnp = True
                    elif flag_tag == "exclude_from_bom":
                        exclude_from_bom = True
                    elif flag_tag == "exclude_from_pos_files":
                        exclude_from_pos = True
                    elif flag_tag == "board_only":
                        board_only = True

        # Inspect actual pad types
        has_smd = False
        has_tht = False
        pin_nums: set[str] = set()
        for pad in sexp.find_all(fp, "pad"):
            pnum = str(pad[1]) if len(pad) >= 2 and not isinstance(pad[1], list) else ""
            ptype = (
                str(pad[2]).lower()
                if len(pad) >= 3 and not isinstance(pad[2], list)
                else ""
            )
            if ptype == "smd":
                has_smd = True
            elif ptype == "thru_hole":
                has_tht = True
            if ptype != "np_thru_hole" and pnum:
                pin_nums.add(pnum)

        if has_smd and has_tht:
            mount_type = "mixed"
        elif has_smd:
            mount_type = "smd"
        elif has_tht:
            mount_type = "tht"
        else:
            mount_type = "mechanical"

        footprints.append(
            PcbFootprint(
                ref=ref,
                value=value,
                footprint=lib_id,
                layer=layer,
                x_mm=x_mm,
                y_mm=y_mm,
                rot_deg=rot_deg,
                mpn=props.get("MPN", "").strip(),
                manufacturer=props.get("Manufacturer", "").strip(),
                lcsc=props.get("LCSC", "").strip(),
                feeder_class=_normalize_feeder_class(props.get("JLCPCB_Class")),
                rotation_offset_prop=props.get("JLCPCB_Rotation_Offset"),
                mount_type=mount_type,
                pin_count=len(pin_nums),
                board_only=board_only,
                exclude_from_bom=exclude_from_bom,
                exclude_from_pos=exclude_from_pos,
                dnp=dnp,
            )
        )

    return PcbInspection(copper_layer_count=copper_count, footprints=footprints)


def classify_assembly(
    footprints: Sequence[PcbFootprint],
    *,
    assembly_mode: str | None = None,
    smd_side: str | None = None,
) -> AssemblyPlan:
    """Classify footprints into JLCPCB-assembled, hand-solder, and excluded sets."""
    excluded: list[PcbFootprint] = []
    active: list[PcbFootprint] = []

    for fp in footprints:
        if (
            not fp.ref
            or fp.board_only
            or fp.exclude_from_bom
            or fp.exclude_from_pos
            or fp.dnp
            or fp.mount_type == "mechanical"
        ):
            excluded.append(fp)
        else:
            active.append(fp)

    front_smd = [f for f in active if f.mount_type == "smd" and f.layer == "F.Cu"]
    back_smd = [f for f in active if f.mount_type == "smd" and f.layer == "B.Cu"]
    tht_or_mixed = [f for f in active if f.mount_type in ("tht", "mixed")]

    mode = assembly_mode
    if not mode:
        mode = ASSEMBLY_ECONOMIC if (front_smd or back_smd) else ASSEMBLY_BARE_PCB

    plan = AssemblyPlan(
        assembly_mode=mode,
        smd_side=smd_side,
        excluded=excluded,
        front_smd_refs=[f.ref for f in front_smd],
        back_smd_refs=[f.ref for f in back_smd],
    )

    if plan.is_bare_pcb:
        return plan

    if mode == ASSEMBLY_STANDARD:
        plan.assembled = list(active)
        plan.hand_solder = []
        return plan

    if mode == ASSEMBLY_ECONOMIC:
        if front_smd and back_smd and not smd_side:
            plan.error = (
                "Dual-side SMD detected under Assembly Mode 'economic': "
                f"F.Cu has {len(front_smd)} SMD part(s) ({', '.join(plan.front_smd_refs[:8])}), "
                f"B.Cu has {len(back_smd)} SMD part(s) ({', '.join(plan.back_smd_refs[:8])}). "
                "Re-run with --assembly standard for dual-side JLCPCB assembly, or pass "
                "--smd-side front|back to assemble one side via Economic and route the "
                "opposite side to hand-solder-bom.csv."
            )
            return plan

        if smd_side == "front":
            plan.assembled = list(front_smd)
            plan.hand_solder = list(back_smd) + list(tht_or_mixed)
        elif smd_side == "back":
            plan.assembled = list(back_smd)
            plan.hand_solder = list(front_smd) + list(tht_or_mixed)
        elif front_smd:
            plan.smd_side = "front"
            plan.assembled = list(front_smd)
            plan.hand_solder = list(tht_or_mixed)
        elif back_smd:
            plan.smd_side = "back"
            plan.assembled = list(back_smd)
            plan.hand_solder = list(tht_or_mixed)
        else:
            plan.assembled = []
            plan.hand_solder = list(tht_or_mixed)
        return plan

    plan.error = f"Unsupported Assembly Mode: {mode!r}"
    return plan


# ---------------------------------------------------------------------------
# Feeder Class breakdown & Visual QA attestation
# ---------------------------------------------------------------------------


def summarize_feeder_classes(assembled: Sequence[PcbFootprint]) -> dict[str, Any]:
    """Summarize unique assembled parts by canonical Feeder Class and estimate setup fee."""
    unique_by_key: dict[str, str] = {}
    for fp in assembled:
        key = (fp.lcsc or fp.mpn or fp.ref).strip().upper()
        cls = _normalize_feeder_class(fp.feeder_class)
        # Keep the most specific class if seen multiple times
        prev = unique_by_key.get(key)
        if prev is None or prev == "unknown":
            unique_by_key[key] = cls

    counts = {"basic": 0, "preferred": 0, "extended": 0, "unknown": 0}
    for cls in unique_by_key.values():
        counts[cls] = counts.get(cls, 0) + 1

    est_fee = round(counts["extended"] * _EXTENDED_FEEDER_FEE_USD, 2)
    return {
        "unique_parts": len(unique_by_key),
        "counts": counts,
        "estimated_setup_fee_usd": est_fee,
        "extended_fee_per_reel_usd": _EXTENDED_FEEDER_FEE_USD,
    }


def evaluate_visual_qa_group(
    *,
    visual_qa_passed: bool,
    visual_qa_file: Path | str | None,
) -> dict[str, Any]:
    """Evaluate Group 5 (Visual QA attestation)."""
    if visual_qa_passed:
        return {
            "status": "pass",
            "code": "VISUAL_QA_PASSED",
            "message": "Visual QA attestation supplied via --visual-qa-passed.",
        }

    if visual_qa_file is not None:
        p = Path(visual_qa_file)
        if not p.is_file():
            return {
                "status": "fail",
                "code": "VISUAL_QA_FILE_MISSING",
                "message": f"Visual QA attestation file not found: {p}",
            }
        text = p.read_text(encoding="utf-8")
        if p.suffix.lower() == ".json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                return {
                    "status": "fail",
                    "code": "VISUAL_QA_INVALID",
                    "message": f"Invalid Visual QA JSON ({exc}): {p}",
                }
            passed = bool(
                data.get("passed") is True
                or data.get("visual_qa_passed") is True
                or str(data.get("status", "")).lower() == "pass"
            )
            if passed:
                return {
                    "status": "pass",
                    "code": "VISUAL_QA_PASSED",
                    "message": f"Visual QA passed per attestation file {p.name}.",
                    "file": str(p),
                }
            return {
                "status": "fail",
                "code": "VISUAL_QA_FAILED",
                "message": f"Visual QA attestation file {p.name} did not report pass.",
                "file": str(p),
            }

        # Markdown/text checklist attestation: fail if any table row/item marks Fail
        has_fail = bool(
            re.search(r"(?:\|\s*fail\s*\||\bstatus\s*:\s*fail\b)", text, re.IGNORECASE)
        )
        has_pass = bool(
            re.search(
                r"(?:\|\s*pass\s*\||\bstatus\s*:\s*pass\b|\bvisual_qa_passed\b)",
                text,
                re.IGNORECASE,
            )
        )
        if has_fail or not has_pass:
            return {
                "status": "fail",
                "code": "VISUAL_QA_FAILED",
                "message": f"Visual QA checklist {p.name} contains Fail items or lacks Pass sign-off.",
                "file": str(p),
            }
        return {
            "status": "pass",
            "code": "VISUAL_QA_PASSED",
            "message": f"Visual QA checklist passed per {p.name}.",
            "file": str(p),
        }

    return {
        "status": "fail",
        "code": "PENDING_VISUAL_QA",
        "message": (
            "Visual QA attestation not provided (PENDING_VISUAL_QA). Run kicad-visual-qa, "
            "complete the schematic and PCB Pass/Fail/N/A checklists, and re-run with "
            "--visual-qa-passed or --visual-qa-file <path>."
        ),
    }


# ---------------------------------------------------------------------------
# Subprocess helpers (Python 3.10+ for kicad-happy)
# ---------------------------------------------------------------------------


def _find_python310() -> str | None:
    """Return a Python 3.10+ executable path for invoking kicad-happy scripts."""
    if tuple(sys.version_info[:2]) >= (3, 10):
        return sys.executable
    for cand in (
        "python3",
        "python3.15",
        "python3.14",
        "python3.13",
        "python3.12",
        "python3.11",
        "python3.10",
    ):
        exe = shutil.which(cand)
        if not exe:
            continue
        try:
            proc = subprocess.run(
                [
                    exe,
                    "-c",
                    "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)",
                ],
                capture_output=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                return exe
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _run_py_script(
    python_exe: str,
    script: Path,
    args: Sequence[str],
    *,
    timeout: float = 180.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [python_exe, str(script), *[str(a) for a in args]],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


# ---------------------------------------------------------------------------
# Export & CSV helpers
# ---------------------------------------------------------------------------


def _write_hand_solder_bom(hand_solder: Sequence[PcbFootprint], out_path: Path) -> None:
    grouped: dict[tuple[str, str, str, str, str, str], list[str]] = {}
    for fp in hand_solder:
        key = (fp.value, fp.footprint, fp.mpn, fp.manufacturer, fp.lcsc, fp.mount_type)
        grouped.setdefault(key, []).append(fp.ref)

    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(
        [
            "Designator",
            "Comment",
            "Footprint",
            "MPN",
            "Manufacturer",
            "LCSC Part #",
            "Quantity",
            "Mount Type",
        ]
    )
    for (val, fp_name, mpn, mfg, lcsc, mtype), refs in sorted(
        grouped.items(), key=lambda kv: kv[1][0]
    ):
        refs_sorted = sorted(refs)
        w.writerow(
            [
                ",".join(refs_sorted),
                val,
                fp_name,
                mpn,
                mfg,
                lcsc,
                len(refs_sorted),
                mtype,
            ]
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())


def _filter_raw_bom_for_assembled(
    raw_bom_path: Path,
    assembled: Sequence[PcbFootprint],
    filtered_out: Path,
) -> None:
    """Filter KiCad raw BOM CSV to include ONLY the *assembled* designators."""
    assembled_refs = {fp.ref for fp in assembled}
    by_ref = {fp.ref: fp for fp in assembled}

    with raw_bom_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    ref_col = next(
        (
            c
            for c in fieldnames
            if c.strip().lower() in ("reference", "references", "refs", "designator")
        ),
        fieldnames[0] if fieldnames else "Reference",
    )
    qty_col = next(
        (c for c in fieldnames if c.strip().lower() in ("quantity", "qty")), None
    )

    out_rows: list[dict[str, str]] = []
    seen_refs: set[str] = set()
    for row in rows:
        raw_refs = [
            tok.strip()
            for tok in re.split(r"[\s,;]+", row.get(ref_col, ""))
            if tok.strip()
        ]
        kept = [r for r in raw_refs if r in assembled_refs]
        if not kept:
            continue
        seen_refs.update(kept)
        new_row = dict(row)
        new_row[ref_col] = ",".join(kept)
        if qty_col:
            new_row[qty_col] = str(len(kept))
        out_rows.append(new_row)

    # Fallback: if any assembled PCB ref was missing from raw BOM (e.g. no sch), synthesize row
    missing_from_raw = sorted(assembled_refs - seen_refs)
    if missing_from_raw:
        if not fieldnames:
            fieldnames = [
                "Reference",
                "Value",
                "Footprint",
                "MPN",
                "Manufacturer",
                "LCSC",
                "Quantity",
            ]
            ref_col = "Reference"
            qty_col = "Quantity"
        for r in missing_from_raw:
            fp = by_ref[r]
            synth = {c: "" for c in fieldnames}
            synth[ref_col] = fp.ref
            for k, v in (
                ("Value", fp.value),
                ("Footprint", fp.footprint),
                ("MPN", fp.mpn),
                ("Manufacturer", fp.manufacturer),
                ("LCSC", fp.lcsc),
            ):
                if k in synth:
                    synth[k] = v
            if qty_col:
                synth[qty_col] = "1"
            out_rows.append(synth)

    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(out_rows)
    filtered_out.parent.mkdir(parents=True, exist_ok=True)
    with filtered_out.open("w", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())


def _read_csv_designators(csv_path: Path) -> set[str]:
    if not csv_path.is_file():
        return set()
    refs: set[str] = set()
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cell = row.get("Designator") or row.get("Reference") or ""
            for tok in re.split(r"[\s,;]+", cell):
                if tok.strip():
                    refs.add(tok.strip())
    return refs


def _zip_directory(src_dir: Path, zip_path: Path) -> list[str]:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    archived: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src_dir.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)
                archived.append(p.name)
    return archived


# ---------------------------------------------------------------------------
# 5-Group Fail-Closed Fab Gate Runner
# ---------------------------------------------------------------------------


def _evaluate_group1_drc(
    data: Mapping[str, Any],
    pcb_path: Path,
    *,
    drc_json_path: Path | None = None,
    extra_catalog: Path | str | None = None,
) -> tuple[list[str], list[str], list[dict[str, Any]], dict[str, Any]]:
    """Classify KiCad DRC JSON output for Group 1, downgrading verified Mechanical Anchor overlaps."""
    errors: list[str] = []
    warnings: list[str] = []

    drc_errors, drc_warnings, drc_advisories = (
        mechanical_anchors.classify_drc_violations(
            data.get("violations", []),
            pcb_path,
            extra_catalog=extra_catalog,
        )
    )
    drc_err = len(drc_errors)
    drc_warn = len(drc_warnings)
    unconn = len(data.get("unconnected_items", []))
    parity_err = 0
    parity_warn = 0
    for v in data.get("schematic_parity", []):
        sev = str(v.get("severity", "")).lower()
        if sev == "error":
            parity_err += 1
        elif sev == "warning":
            parity_warn += 1

    drc_details: dict[str, Any] = {
        "errors": drc_err,
        "warnings": drc_warn,
        "advisory_count": len(drc_advisories),
        "advisories": drc_advisories,
        "unconnected_items": unconn,
        "schematic_parity_errors": parity_err,
        "schematic_parity_warnings": parity_warn,
    }
    if drc_json_path is not None:
        drc_details["file"] = str(drc_json_path)

    if drc_err > 0:
        errors.append(f"DRC reported {drc_err} error(s) (see _raw/drc.json)")
    if unconn > 0:
        errors.append(f"DRC reported {unconn} unconnected item(s) (see _raw/drc.json)")
    if parity_err > 0:
        errors.append(
            f"DRC Schematic Parity reported {parity_err} error(s) (see _raw/drc.json)"
        )
    if drc_warn > 0:
        warnings.append(f"DRC reported {drc_warn} warning(s) (see _raw/drc.json)")
    if parity_warn > 0:
        warnings.append(
            f"DRC Schematic Parity reported {parity_warn} warning(s) (see _raw/drc.json)"
        )

    return errors, warnings, drc_advisories, drc_details


def _run_group1_erc_drc(
    pcb_path: Path,
    sch_path: Path | None,
    raw_dir: Path,
    *,
    strict: bool,
    extra_catalog: Path | str | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    advisories: list[dict[str, Any]] = []
    details: dict[str, Any] = {}

    # ERC
    if sch_path is not None and sch_path.is_file():
        erc_json = raw_dir / "erc.json"
        erc_res = toolchain.run_kicad_cli(
            [
                "sch",
                "erc",
                "--format",
                "json",
                "--severity-all",
                "--exit-code-violations",
                "--output",
                str(erc_json),
                str(sch_path),
            ],
            check=False,
        )
        if erc_json.is_file():
            data = json.loads(erc_json.read_text(encoding="utf-8"))
            erc_err = 0
            erc_warn = 0
            for sheet in data.get("sheets", []):
                for v in sheet.get("violations", []):
                    sev = str(v.get("severity", "")).lower()
                    if sev == "error":
                        erc_err += 1
                    elif sev == "warning":
                        erc_warn += 1
            details["erc"] = {
                "errors": erc_err,
                "warnings": erc_warn,
                "file": str(erc_json),
            }
            if erc_err > 0:
                errors.append(f"ERC reported {erc_err} error(s) (see _raw/erc.json)")
            if erc_warn > 0:
                warnings.append(
                    f"ERC reported {erc_warn} warning(s) (see _raw/erc.json)"
                )
        else:
            errors.append(
                f"kicad-cli sch erc failed (exit {erc_res.returncode}): {erc_res.stderr}"
            )
    else:
        details["erc"] = {"status": "skipped", "reason": "No schematic provided"}

    # DRC
    drc_json = raw_dir / "drc.json"
    drc_args = [
        "pcb",
        "drc",
        "--format",
        "json",
        "--severity-all",
        "--refill-zones",
        "--exit-code-violations",
        "--output",
        str(drc_json),
    ]
    if sch_path is not None and sch_path.is_file():
        drc_args.append("--schematic-parity")
    drc_args.append(str(pcb_path))

    drc_res = toolchain.run_kicad_cli(drc_args, check=False)
    if drc_json.is_file():
        data = json.loads(drc_json.read_text(encoding="utf-8"))
        drc_errs, drc_warns, drc_advs, drc_details = _evaluate_group1_drc(
            data,
            pcb_path,
            drc_json_path=drc_json,
            extra_catalog=extra_catalog,
        )
        errors.extend(drc_errs)
        warnings.extend(drc_warns)
        advisories.extend(drc_advs)
        details["drc"] = drc_details
    else:
        errors.append(
            f"kicad-cli pcb drc failed (exit {drc_res.returncode}): {drc_res.stderr}"
        )

    return {
        "status": "pass" if not errors else "fail",
        "errors": errors,
        "warnings": warnings,
        "advisories": advisories,
        "details": details,
    }


def _run_group2_dfm_lint(
    pcb_path: Path,
    fab_preset: str,
    raw_dir: Path,
    *,
    extra_catalog: Path | str | None = None,
) -> dict[str, Any]:
    dfm_script = toolchain.find_skill_script("kicad-pcb-layout", "pcb_dfm_lint.py")
    if dfm_script is None:
        return {
            "status": "fail",
            "errors": ["pcb_dfm_lint.py not found in installed kicad-pcb-layout skill"],
            "warnings": [],
            "advisories": [],
            "details": {},
        }

    dfm_args = [str(pcb_path), "--fab-preset", fab_preset, "--strict", "--json"]
    if extra_catalog is not None:
        dfm_args.extend(["--extra-catalog", str(Path(extra_catalog).resolve())])
    proc = _run_py_script(
        sys.executable,
        dfm_script,
        dfm_args,
    )
    out_json = raw_dir / "dfm-lint.json"
    if proc.stdout.strip():
        out_json.write_text(proc.stdout, encoding="utf-8")

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "status": "fail",
            "errors": [
                f"pcb_dfm_lint.py returned non-JSON (exit {proc.returncode}): {proc.stderr.strip()}"
            ],
            "warnings": [],
            "advisories": [],
            "details": {},
        }

    errs = [f"{e.get('rule_id')}: {e.get('message')}" for e in data.get("errors", [])]
    warns = [
        f"{w.get('rule_id')}: {w.get('message')}" for w in data.get("warnings", [])
    ]
    advs = [
        f"{a.get('rule_id')}: {a.get('message')}" for a in data.get("advisories", [])
    ]
    passed = proc.returncode == 0 and bool(data.get("passed"))
    return {
        "status": "pass" if passed else "fail",
        "errors": errs,
        "warnings": warns,
        "advisories": advs,
        "details": {
            "fab_preset": fab_preset,
            "error_count": len(errs),
            "warning_count": len(warns),
            "advisory_count": len(advs),
            "file": str(out_json),
        },
    }


def _run_group3_kicad_happy(
    pcb_path: Path,
    sch_path: Path | None,
    gerbers_dir: Path,
    raw_dir: Path,
) -> dict[str, Any]:
    py310 = _find_python310()
    if py310 is None:
        return {
            "status": "fail",
            "errors": [
                "Python 3.10+ interpreter required to run kicad-happy scripts was not found."
            ],
            "warnings": [],
            "details": {},
        }

    repo_root = toolchain.find_repo_root(Path(__file__).resolve())
    sch_script = toolchain.find_kicad_happy_script(
        "kicad", "analyze_schematic.py", repo_root=repo_root
    )
    pcb_script = toolchain.find_kicad_happy_script(
        "kicad", "analyze_pcb.py", repo_root=repo_root
    )
    gerb_script = toolchain.find_kicad_happy_script(
        "kicad", "analyze_gerbers.py", repo_root=repo_root
    )
    gate_script = toolchain.find_kicad_happy_script(
        "kicad", "fab_release_gate.py", repo_root=repo_root
    )

    missing = [
        name
        for name, p in (
            ("analyze_schematic.py", sch_script),
            ("analyze_pcb.py", pcb_script),
            ("analyze_gerbers.py", gerb_script),
            ("fab_release_gate.py", gate_script),
        )
        if p is None
    ]
    if missing:
        return {
            "status": "fail",
            "errors": [
                f"Missing installed kicad-happy script(s): {', '.join(missing)}"
            ],
            "warnings": [],
            "details": {},
        }

    errors: list[str] = []
    warnings: list[str] = []
    details: dict[str, Any] = {}

    sch_json = raw_dir / "schematic.json"
    pcb_json = raw_dir / "pcb.json"
    gerb_json = raw_dir / "gerbers.json"
    gate_json = raw_dir / "kicad-happy-gate.json"

    has_sch = sch_path is not None and sch_path.is_file()
    if has_sch:
        assert sch_script is not None and sch_path is not None
        p_sch = _run_py_script(
            py310, sch_script, [str(sch_path), "--output", str(sch_json)]
        )
        if p_sch.returncode != 0 or not sch_json.is_file():
            errors.append(
                f"analyze_schematic.py failed (exit {p_sch.returncode}): {p_sch.stderr.strip()}"
            )
        else:
            details["schematic_json"] = str(sch_json)

    assert pcb_script is not None
    pcb_args = [str(pcb_path), "--full", "--output", str(pcb_json)]
    if has_sch and sch_json.is_file():
        pcb_args.extend(["--schematic", str(sch_json)])
    p_pcb = _run_py_script(py310, pcb_script, pcb_args)
    if p_pcb.returncode != 0 or not pcb_json.is_file():
        errors.append(
            f"analyze_pcb.py failed (exit {p_pcb.returncode}): {p_pcb.stderr.strip()}"
        )
    else:
        details["pcb_json"] = str(pcb_json)

    assert gerb_script is not None
    p_gerb = _run_py_script(
        py310, gerb_script, [str(gerbers_dir), "--output", str(gerb_json)]
    )
    if p_gerb.returncode != 0 or not gerb_json.is_file():
        errors.append(
            f"analyze_gerbers.py failed (exit {p_gerb.returncode}): {p_gerb.stderr.strip()}"
        )
    else:
        details["gerbers_json"] = str(gerb_json)

    if has_sch and sch_json.is_file() and pcb_json.is_file() and gerb_json.is_file():
        assert gate_script is not None
        p_gate = _run_py_script(
            py310,
            gate_script,
            [
                "--schematic",
                str(sch_json),
                "--pcb",
                str(pcb_json),
                "--gerbers",
                str(gerb_json),
                "--strict",
                "--output",
                str(gate_json),
            ],
        )
        if gate_json.is_file():
            gate_data = json.loads(gate_json.read_text(encoding="utf-8"))
            overall = gate_data.get("overall_status", "FAIL")
            details["kicad_happy_gate"] = {
                "overall_status": overall,
                "summary": gate_data.get("summary", {}),
                "file": str(gate_json),
            }
            if overall != "PASS" or p_gate.returncode != 0:
                for chk in gate_data.get("checks", []):
                    if chk.get("status") == "fail":
                        errors.append(
                            f"kicad-happy [{chk.get('check_id')}]: {chk.get('message')}"
                        )
                    elif chk.get("status") == "warn":
                        warnings.append(
                            f"kicad-happy [{chk.get('check_id')}]: {chk.get('message')}"
                        )
                if not errors:
                    errors.append(
                        f"fab_release_gate.py returned {overall} (exit {p_gate.returncode})"
                    )
        else:
            errors.append(
                f"fab_release_gate.py failed (exit {p_gate.returncode}): {p_gate.stderr.strip()}"
            )

    return {
        "status": "pass" if not errors else "fail",
        "errors": errors,
        "warnings": warnings,
        "details": details,
    }


def _check_lcsc_stock(
    assembled: Sequence[PcbFootprint],
    *,
    qty: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Opt-in live Assembly Stock & Feeder Class refresh via kicad-happy search_lcsc.py."""
    py310 = _find_python310()
    repo_root = toolchain.find_repo_root(Path(__file__).resolve())
    search_script = toolchain.find_kicad_happy_script(
        "lcsc", "search_lcsc.py", repo_root=repo_root
    )
    if py310 is None or search_script is None:
        return [], [
            "Cannot run --check-stock: Python 3.10+ or lcsc/scripts/search_lcsc.py unavailable."
        ]

    per_lcsc: dict[str, list[PcbFootprint]] = {}
    for fp in assembled:
        code = fp.lcsc.strip().upper()
        if code:
            per_lcsc.setdefault(code, []).append(fp)

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for code, fps in sorted(per_lcsc.items()):
        required = len(fps) * max(1, qty)
        proc = _run_py_script(
            py310, search_script, [code, "--json", "-n", "1"], timeout=30.0
        )
        if proc.returncode != 0:
            errors.append(
                f"Stock lookup failed for {code} (exit {proc.returncode}): {proc.stderr.strip()}"
            )
            rows.append(
                {"lcsc": code, "required": required, "stock": None, "status": "error"}
            )
            continue
        try:
            payload = json.loads(proc.stdout)
            results = (
                payload if isinstance(payload, list) else payload.get("results", [])
            )
            hit = results[0] if results else None
        except (json.JSONDecodeError, IndexError, TypeError):
            hit = None

        if not hit:
            errors.append(f"No LCSC/JLCPCB catalog result found for {code}.")
            rows.append(
                {"lcsc": code, "required": required, "stock": 0, "status": "not_found"}
            )
            continue

        stock = hit.get("stock")
        is_basic = hit.get("is_basic")
        refreshed_cls = "basic" if is_basic else "extended"
        for fp in fps:
            fp.feeder_class = refreshed_cls

        ok = isinstance(stock, int) and stock >= required
        if not ok:
            errors.append(
                f"Insufficient Assembly Stock for {code}: available={stock}, required={required} (qty={qty} boards)."
            )
        rows.append(
            {
                "lcsc": code,
                "required": required,
                "stock": stock,
                "feeder_class": refreshed_cls,
                "status": "ok" if ok else "insufficient",
            }
        )

    return rows, errors


# ---------------------------------------------------------------------------
# Report writer
# ---------------------------------------------------------------------------


def _render_markdown_report(
    report: dict[str, Any], rotation_audit: cr.RotationAuditResult | None
) -> str:
    verdict = (
        "PASS (`fab_ready: true`)"
        if report["fab_ready"]
        else "FAIL (`fab_ready: false`)"
    )
    lines = [
        f"# JLCPCB Fab Gate Report — `{report['board']}`",
        "",
        f"- **Verdict:** {verdict}",
        f"- **Timestamp (UTC):** {report['timestamp_utc']}",
        f"- **Assembly Mode:** `{report['assembly_mode']}`"
        + (f" (SMD side: `{report['smd_side']}`)" if report.get("smd_side") else ""),
        f"- **Fab Preset:** `{report['fab_preset']}` ({report['copper_layers']}L)",
        f"- **Strict Mode:** `{report['strict']}`",
        f"- **Draft Mode:** `{report['allow_draft']}`",
        "",
        "## 5-Group Fab Gate Summary",
        "",
        "| Group | Status | Errors | Warnings |",
        "| :--- | :--- | ---: | ---: |",
    ]

    group_labels = [
        ("group1_kicad_erc_drc", "1. KiCad ERC + DRC (Schematic Parity & Zones)"),
        ("group2_dfm_lint", "2. Strict DFM Lint (`pcb_dfm_lint.py`)"),
        ("group3_kicad_happy", "3. `kicad-happy` Analysis & Release Gate"),
        ("group4_assembly", "4. Assembly Readiness, Parity & CPL Rotations"),
        ("group5_visual_qa", "5. Visual QA Attestation"),
    ]
    for key, label in group_labels:
        g = report["groups"][key]
        status = g.get("status", "fail").upper()
        n_err = (
            len(g.get("errors", []))
            if "errors" in g
            else (0 if status in ("PASS", "SKIPPED") else 1)
        )
        n_warn = len(g.get("warnings", []))
        lines.append(f"| {label} | **{status}** | {n_err} | {n_warn} |")

    lines.append("")
    if report["blocking_reasons"]:
        lines.append("## Blocking Reasons")
        lines.append("")
        for reason in report["blocking_reasons"]:
            lines.append(f"- {reason}")
        lines.append("")

    # Audited Mechanical Anchor advisories (Group 1 DRC + Group 2 DFM Lint)
    g1_advs = report["groups"].get("group1_kicad_erc_drc", {}).get("advisories", [])
    g2_advs = report["groups"].get("group2_dfm_lint", {}).get("advisories", [])
    if g1_advs or g2_advs:
        lines.append("## Mechanical Anchor Advisories")
        lines.append("")
        for adv in g1_advs:
            if isinstance(adv, dict):
                lines.append(
                    f"- **[DRC `courtyards_overlap`]** {adv.get('description', '')}"
                )
            else:
                lines.append(f"- **[DRC]** {adv}")
        for adv in g2_advs:
            lines.append(f"- **[DFM]** {adv}")
        lines.append("")

    # Feeder Class breakdown
    g4 = report["groups"]["group4_assembly"]
    fc = g4.get("details", {}).get("feeder_class")
    if fc:
        counts = fc["counts"]
        lines.extend(
            [
                "## Feeder Class & Estimated Setup Fee",
                "",
                f"- **Unique Assembled Parts:** {fc['unique_parts']}",
                (
                    f"- **basic:** {counts['basic']} | **preferred:** {counts['preferred']} | "
                    f"**extended:** {counts['extended']} | **unknown:** {counts['unknown']}"
                ),
                (
                    f"- **Estimated Extended Setup Fee:** `${fc['estimated_setup_fee_usd']:.2f}` "
                    f"(`$3 x {counts['extended']}` extended reels)"
                ),
                "",
            ]
        )

    # Rotation audit table
    if rotation_audit is not None:
        lines.extend(
            [
                "## CPL Rotation Audit",
                "",
                cr.format_rotation_audit_markdown(rotation_audit.records),
                "",
            ]
        )

    lines.extend(
        [
            "## Emitted Files",
            "",
        ]
    )
    if report["emitted_files"]:
        for fname in report["emitted_files"]:
            lines.append(f"- `{fname}`")
    else:
        lines.append(
            "- *(Top-level upload files withheld because Fab Gate failed; see `_raw/` for diagnostic outputs.)*"
        )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------


def run_release_pack(
    pcb_path: Path | str,
    *,
    sch_path: Path | str | None = None,
    assembly_mode: str | None = None,
    smd_side: str | None = None,
    fab_preset: str | None = None,
    rev: str | None = None,
    out_dir: Path | str | None = None,
    overrides_path: Path | str | None = None,
    check_stock: bool = False,
    qty: int = 5,
    visual_qa_passed: bool = False,
    visual_qa_file: Path | str | None = None,
    strict: bool = False,
    allow_draft: bool = False,
    extra_catalog: Path | str | None = None,
) -> tuple[dict[str, Any], int]:
    """Run full export + 5-group fail-closed Fab Gate and package outputs."""
    pcb = Path(pcb_path).resolve()
    if not pcb.is_file():
        raise FileNotFoundError(f"PCB file not found: {pcb}")

    board_stem = pcb.stem
    sch: Path | None = (
        Path(sch_path).resolve() if sch_path else pcb.with_suffix(".kicad_sch")
    )
    if sch is not None and not sch.is_file():
        sch = None

    # Inspect PCB layers & footprints
    inspection = inspect_pcb_footprints(pcb.read_text(encoding="utf-8"))
    resolved_preset = fab_presets.resolve_preset_id(
        fab_preset
        if fab_preset
        else (
            "jlcpcb-4layer-std"
            if inspection.copper_layer_count >= 4
            else "jlcpcb-2layer-std"
        )
    )

    plan = classify_assembly(
        inspection.footprints,
        assembly_mode=assembly_mode,
        smd_side=smd_side,
    )

    # Resolve output directories
    if out_dir is not None:
        target_dir = Path(out_dir).resolve()
    elif rev:
        target_dir = pcb.parent / "fab" / f"{board_stem}-rev{rev}"
    else:
        target_dir = pcb.parent / "fab" / "latest"

    raw_dir = target_dir / "_raw"
    gerbers_dir = raw_dir / "gerbers"
    staged_dir = raw_dir / "_staged"
    for d in (target_dir, raw_dir, gerbers_dir, staged_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Clean previous gerbers_dir files to avoid stale layers
    for old in gerbers_dir.iterdir():
        if old.is_file():
            old.unlink()

    # Load CPL overrides if present
    ov_file = (
        Path(overrides_path).resolve()
        if overrides_path
        else (pcb.parent / "cpl-rotations.json")
    )
    overrides = cr.load_overrides_file(ov_file) if ov_file.is_file() else {}

    # ------------------------------------------------------------------
    # Step A: Export Gerbers & Excellon drills via kicad-cli
    # ------------------------------------------------------------------
    export_errors: list[str] = []
    layers_arg = _gerber_layers_for(inspection.copper_layer_count, plan.assembly_mode)
    g_res = toolchain.run_kicad_cli(
        [
            "pcb",
            "export",
            "gerbers",
            "--output",
            str(gerbers_dir),
            "--layers",
            layers_arg,
            "--subtract-soldermask",
            "--check-zones",
            "--use-drill-file-origin",
            str(pcb),
        ],
        check=False,
    )
    if g_res.returncode != 0:
        export_errors.append(
            f"Gerber export failed (exit {g_res.returncode}): {g_res.stderr}"
        )

    d_res = toolchain.run_kicad_cli(
        [
            "pcb",
            "export",
            "drill",
            "--output",
            str(gerbers_dir),
            "--format",
            "excellon",
            "--excellon-units",
            "mm",
            "--excellon-separate-th",
            "--excellon-oval-format",
            "route",
            "--generate-map",
            "--map-format",
            "gerberx2",
            "--drill-origin",
            "plot",
            str(pcb),
        ],
        check=False,
    )
    if d_res.returncode != 0:
        export_errors.append(
            f"Drill export failed (exit {d_res.returncode}): {d_res.stderr}"
        )

    staged_gerber_zip = staged_dir / f"{board_stem}-gerbers.zip"
    gerber_files = _zip_directory(gerbers_dir, staged_gerber_zip)

    # ------------------------------------------------------------------
    # Step B: Export BOM & POS and delegate translation + CPL rotations
    # ------------------------------------------------------------------
    staged_bom = staged_dir / f"{board_stem}-jlc-bom.csv"
    staged_cpl = staged_dir / f"{board_stem}-jlc-cpl.csv"
    staged_hand_solder = staged_dir / "hand-solder-bom.csv"
    rotation_audit: cr.RotationAuditResult | None = None

    g4_errors: list[str] = list(export_errors)
    g4_warnings: list[str] = []
    g4_details: dict[str, Any] = {
        "assembly_mode": plan.assembly_mode,
        "smd_side": plan.smd_side,
        "assembled_count": len(plan.assembled),
        "hand_solder_count": len(plan.hand_solder),
        "excluded_count": len(plan.excluded),
        "gerber_files": gerber_files,
    }

    if not plan.is_bare_pcb:
        if plan.error:
            g4_errors.append(plan.error)
        else:
            raw_bom = raw_dir / f"{board_stem}-raw-bom.csv"
            filtered_bom = raw_dir / f"{board_stem}-assembled-raw-bom.csv"
            raw_pos = raw_dir / f"{board_stem}-raw-pos.csv"
            translated_cpl = raw_dir / f"{board_stem}-translated-cpl.csv"

            # Raw BOM export
            if sch is not None:
                b_res = toolchain.run_kicad_cli(
                    [
                        "sch",
                        "export",
                        "bom",
                        "--output",
                        str(raw_bom),
                        "--fields",
                        "Reference,Value,Footprint,MPN,Manufacturer,LCSC,JLCPCB_Class,QUANTITY,DNP",
                        "--labels",
                        "Reference,Value,Footprint,MPN,Manufacturer,LCSC,JLCPCB_Class,Quantity,DNP",
                        "--group-by",
                        "Value,Footprint,MPN,LCSC",
                        "--ref-range-delimiter",
                        "",
                        "--exclude-dnp",
                        str(sch),
                    ],
                    check=False,
                )
                if b_res.returncode != 0 or not raw_bom.is_file():
                    g4_errors.append(
                        f"Raw BOM export failed (exit {b_res.returncode}): {b_res.stderr}"
                    )
            else:
                # Synthesize empty header so _filter_raw_bom_for_assembled builds from PCB metadata
                raw_bom.write_text(
                    "Reference,Value,Footprint,MPN,Manufacturer,LCSC,Quantity\n",
                    encoding="utf-8",
                )

            # Raw POS export
            p_res = toolchain.run_kicad_cli(
                [
                    "pcb",
                    "export",
                    "pos",
                    "--output",
                    str(raw_pos),
                    "--format",
                    "csv",
                    "--units",
                    "mm",
                    "--side",
                    "both",
                    "--use-drill-file-origin",
                    "--exclude-dnp",
                    str(pcb),
                ],
                check=False,
            )
            if p_res.returncode != 0 or not raw_pos.is_file():
                g4_errors.append(
                    f"Raw POS export failed (exit {p_res.returncode}): {p_res.stderr}"
                )

            if plan.hand_solder:
                _write_hand_solder_bom(plan.hand_solder, staged_hand_solder)

            # Delegate BOM/CPL CSV translation to kicad-happy bom/scripts/translate_bom_pnp.py
            py310 = _find_python310()
            repo_root = toolchain.find_repo_root(Path(__file__).resolve())
            translate_script = toolchain.find_kicad_happy_script(
                "bom", "translate_bom_pnp.py", repo_root=repo_root
            )
            if py310 is None or translate_script is None:
                g4_errors.append(
                    "Cannot translate BOM/CPL: Python 3.10+ or translate_bom_pnp.py unavailable."
                )
            elif raw_bom.is_file() and raw_pos.is_file():
                _filter_raw_bom_for_assembled(raw_bom, plan.assembled, filtered_bom)
                t_bom = _run_py_script(
                    py310,
                    translate_script,
                    ["bom", str(filtered_bom), "-o", str(staged_bom)],
                )
                if t_bom.returncode != 0 or not staged_bom.is_file():
                    g4_errors.append(
                        f"translate_bom_pnp.py bom failed (exit {t_bom.returncode}): {t_bom.stderr.strip()}"
                    )

                if staged_bom.is_file():
                    t_pnp = _run_py_script(
                        py310,
                        translate_script,
                        [
                            "pnp",
                            str(raw_pos),
                            "--units",
                            "mm",
                            "--bom",
                            str(staged_bom),
                            "-o",
                            str(translated_cpl),
                        ],
                    )
                    if t_pnp.returncode != 0 or not translated_cpl.is_file():
                        g4_errors.append(
                            f"translate_bom_pnp.py pnp failed (exit {t_pnp.returncode}): {t_pnp.stderr.strip()}"
                        )

                # Apply 3-tier CPL rotation offsets
                if translated_cpl.is_file():
                    part_meta = {
                        fp.ref: {
                            "footprint": fp.footprint,
                            "layer": fp.layer,
                            "mpn": fp.mpn,
                            "lcsc": fp.lcsc,
                            "pin_count": fp.pin_count,
                            "rotation_offset_prop": fp.rotation_offset_prop,
                        }
                        for fp in plan.assembled
                    }
                    rotation_audit = cr.apply_rotations_to_cpl_csv(
                        translated_cpl,
                        staged_cpl,
                        part_metadata=part_meta,
                        overrides=overrides,
                        strict=strict,
                    )
                    g4_warnings.extend(rotation_audit.warnings)
                    g4_errors.extend(rotation_audit.errors)
                    g4_details["rotation_audit"] = rotation_audit.to_dict()

            # Check 100% LCSC coverage on assembled parts
            missing_lcsc = [fp.ref for fp in plan.assembled if not fp.lcsc.strip()]
            g4_details["missing_lcsc"] = missing_lcsc
            if missing_lcsc:
                g4_errors.append(
                    f"Missing LCSC part number on {len(missing_lcsc)} assembled part(s): {', '.join(missing_lcsc)}"
                )

            # Check 1:1 BOM <-> CPL parity
            if staged_bom.is_file() and staged_cpl.is_file():
                bom_refs = _read_csv_designators(staged_bom)
                cpl_refs = _read_csv_designators(staged_cpl)
                only_bom = sorted(bom_refs - cpl_refs)
                only_cpl = sorted(cpl_refs - bom_refs)
                g4_details["bom_cpl_parity"] = {
                    "bom_count": len(bom_refs),
                    "cpl_count": len(cpl_refs),
                    "only_in_bom": only_bom,
                    "only_in_cpl": only_cpl,
                }
                if only_bom or only_cpl:
                    g4_errors.append(
                        f"BOM<->CPL parity mismatch: only_in_bom={only_bom}, only_in_cpl={only_cpl}"
                    )

            # Optional live --check-stock
            if check_stock:
                stock_rows, stock_errs = _check_lcsc_stock(plan.assembled, qty=qty)
                g4_details["stock_check"] = {"qty": qty, "parts": stock_rows}
                g4_errors.extend(stock_errs)

            # Feeder Class summary (after optional stock refresh)
            g4_details["feeder_class"] = summarize_feeder_classes(plan.assembled)

    # ------------------------------------------------------------------
    # Step C: Run ALL 5 Fab Gate groups to completion
    # ------------------------------------------------------------------
    group1 = _run_group1_erc_drc(
        pcb, sch, raw_dir, strict=strict, extra_catalog=extra_catalog
    )
    group2 = _run_group2_dfm_lint(
        pcb, resolved_preset, raw_dir, extra_catalog=extra_catalog
    )
    group3 = _run_group3_kicad_happy(pcb, sch, gerbers_dir, raw_dir)
    if plan.is_bare_pcb:
        group4: dict[str, Any] = {
            "status": "fail" if export_errors else "skipped",
            "errors": export_errors,
            "warnings": [],
            "details": g4_details,
        }
    else:
        group4 = {
            "status": "pass" if not g4_errors else "fail",
            "errors": g4_errors,
            "warnings": g4_warnings,
            "details": g4_details,
        }
    group5 = evaluate_visual_qa_group(
        visual_qa_passed=visual_qa_passed,
        visual_qa_file=visual_qa_file,
    )

    groups = {
        "group1_kicad_erc_drc": group1,
        "group2_dfm_lint": group2,
        "group3_kicad_happy": group3,
        "group4_assembly": group4,
        "group5_visual_qa": group5,
    }

    blocking: list[str] = []
    for gname, gdata in groups.items():
        if gdata["status"] == "fail":
            errs = gdata.get("errors")
            if errs:
                blocking.extend(errs)
            elif gdata.get("message"):
                blocking.append(f"{gname}: {gdata['message']}")
            else:
                blocking.append(f"{gname} failed")

    fab_ready = len(blocking) == 0

    # ------------------------------------------------------------------
    # Step D: Fail-closed top-level file emission (or DRAFT- preview)
    # ------------------------------------------------------------------
    candidate_uploads: list[tuple[Path, str]] = [
        (staged_gerber_zip, f"{board_stem}-gerbers.zip")
    ]
    if not plan.is_bare_pcb:
        if staged_bom.is_file():
            candidate_uploads.append((staged_bom, f"{board_stem}-jlc-bom.csv"))
        if staged_cpl.is_file():
            candidate_uploads.append((staged_cpl, f"{board_stem}-jlc-cpl.csv"))
        if staged_hand_solder.is_file():
            candidate_uploads.append((staged_hand_solder, "hand-solder-bom.csv"))

    # Clean stale top-level upload / draft files so directory never mixes old and new runs
    for _, clean_name in candidate_uploads:
        for name in (clean_name, f"DRAFT-{clean_name}"):
            stale = target_dir / name
            if stale.is_file():
                stale.unlink()

    emitted_files: list[str] = []
    if fab_ready:
        for src, clean_name in candidate_uploads:
            if src.is_file():
                shutil.copy2(src, target_dir / clean_name)
                emitted_files.append(clean_name)
    elif allow_draft:
        for src, clean_name in candidate_uploads:
            if src.is_file():
                draft_name = f"DRAFT-{clean_name}"
                shutil.copy2(src, target_dir / draft_name)
                emitted_files.append(draft_name)

    report: dict[str, Any] = {
        "board": board_stem,
        "pcb_path": str(pcb),
        "sch_path": str(sch) if sch else None,
        "out_dir": str(target_dir),
        "timestamp_utc": datetime.now(timezone(timedelta(0))).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "copper_layers": inspection.copper_layer_count,
        "fab_preset": resolved_preset,
        "assembly_mode": plan.assembly_mode,
        "smd_side": plan.smd_side,
        "strict": strict,
        "allow_draft": allow_draft,
        "fab_ready": fab_ready,
        "blocking_reasons": blocking,
        "emitted_files": emitted_files,
        "groups": groups,
    }

    report_json_path = target_dir / "fab-gate-report.json"
    report_md_path = target_dir / "fab-gate-report.md"
    report_json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report_md_path.write_text(
        _render_markdown_report(report, rotation_audit), encoding="utf-8"
    )

    return report, (0 if fab_ready else 1)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export JLCPCB Gerbers/drills/BOM/CPL and run the 5-group fail-closed Fab Gate."
    )
    parser.add_argument("board", help="Path to .kicad_pcb file")
    parser.add_argument(
        "--sch", help="Path to .kicad_sch file (auto-detected beside board if omitted)"
    )
    parser.add_argument(
        "--assembly",
        choices=ASSEMBLY_MODES,
        default=None,
        help="Assembly Mode (default: economic when SMD exists, else bare-pcb)",
    )
    parser.add_argument(
        "--smd-side",
        choices=("front", "back"),
        default=None,
        help="SMD side for economic mode when both sides have SMD parts",
    )
    parser.add_argument(
        "--fab-preset", default=None, help="Canonical Fab Preset ID or short alias"
    )
    parser.add_argument(
        "--rev", default=None, help="Board revision tag (writes to fab/<board>-rev<X>/)"
    )
    parser.add_argument(
        "--out-dir", default=None, help="Explicit output directory override"
    )
    parser.add_argument(
        "--overrides", default=None, help="Path to cpl-rotations.json override file"
    )
    parser.add_argument(
        "--check-stock",
        action="store_true",
        help="Opt-in live LCSC/JLCPCB Assembly Stock and Feeder Class check via kicad-happy",
    )
    parser.add_argument(
        "--qty",
        type=int,
        default=5,
        help="Board quantity for --check-stock (default: 5)",
    )
    parser.add_argument(
        "--visual-qa-passed",
        action="store_true",
        help="Attest that kicad-visual-qa schematic + PCB checklists passed",
    )
    parser.add_argument(
        "--visual-qa-file",
        default=None,
        help="Path to a Visual QA JSON or Markdown checklist attestation file",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Hard-fail on UNVERIFIED_ROTATION parts in CPL rotation audit",
    )
    parser.add_argument(
        "--allow-draft",
        action="store_true",
        help="Emit DRAFT-prefixed upload files on gate failure for early 3D placement preview",
    )
    parser.add_argument(
        "--extra-catalog",
        default=None,
        help="Optional JSON catalog of additional Mechanical Anchor definitions",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print JSON summary report to stdout"
    )
    args = parser.parse_args(argv)

    report, rc = run_release_pack(
        args.board,
        sch_path=args.sch,
        assembly_mode=args.assembly,
        smd_side=args.smd_side,
        fab_preset=args.fab_preset,
        rev=args.rev,
        out_dir=args.out_dir,
        overrides_path=args.overrides,
        check_stock=args.check_stock,
        qty=args.qty,
        visual_qa_passed=args.visual_qa_passed,
        visual_qa_file=args.visual_qa_file,
        strict=args.strict,
        allow_draft=args.allow_draft,
        extra_catalog=args.extra_catalog,
    )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = (
            "PASS (fab_ready=true)" if report["fab_ready"] else "FAIL (fab_ready=false)"
        )
        print(f"Fab Gate: {status}")
        print(f"Report:   {Path(report['out_dir']) / 'fab-gate-report.md'}")
        if report["blocking_reasons"]:
            print("Blocking reasons:")
            for b in report["blocking_reasons"]:
                print(f"  - {b}")
        if report["emitted_files"]:
            print("Emitted files:")
            for f in report["emitted_files"]:
                print(f"  - {Path(report['out_dir']) / f}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
