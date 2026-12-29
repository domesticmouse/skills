#!/usr/bin/env python3
"""Single-command schematic Inner-Loop Check.

Runs in sequence:
  1. Optional ``--run <script.py>`` generator script
  2. Static geometry, collision, and BOM lint (``sch_lint.py``)
  3. ``kicad-cli sch erc --format json --severity-all``
  4. ``kicad-cli sch export pdf`` (+ optional ``--svg``) to a predictable path
  5. Zoomed schematic crop PNGs via ``visual_qa.py`` (unless ``--no-crops``) readable via ``read_file``

Python 3.9+ stdlib-only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
import sch_lint
from kicad_hw import toolchain

LIBRARY_ERC_WARNING_TYPES = frozenset(
    {"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"}
)


def default_out_dir(schematic: Path | str) -> Path:
    """Return the path-hash-namespaced default output directory under /tmp."""
    resolved = Path(schematic).resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return Path("/tmp/kicad-sch-check") / f"{resolved.stem}-{digest}"


def _prune_stale_renders(out_dir: Path) -> None:
    """Remove stale PNGs and manifest.json from an output directory before rendering."""
    if not out_dir.is_dir():
        return
    for stale in list(out_dir.glob("*.png")):
        try:
            stale.unlink()
        except OSError:
            pass
    manifest = out_dir / "manifest.json"
    if manifest.is_file():
        try:
            manifest.unlink()
        except OSError:
            pass


def _parse_erc_json(erc_path: Path) -> dict[str, Any]:
    data = json.loads(erc_path.read_text(encoding="utf-8"))
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    library_warnings: list[dict[str, Any]] = []
    electrical_warnings: list[dict[str, Any]] = []
    for sheet in data.get("sheets", []):
        sheet_path = sheet.get("path", "/")
        for v in sheet.get("violations", []):
            if v.get("excluded"):
                continue
            sev = str(v.get("severity", "")).lower()
            entry = {
                "sheet": sheet_path,
                "type": v.get("type", ""),
                "severity": sev,
                "description": v.get("description", ""),
            }
            if sev == "error":
                errors.append(entry)
            elif sev == "warning":
                warnings.append(entry)
                if entry["type"] in LIBRARY_ERC_WARNING_TYPES:
                    library_warnings.append(entry)
                else:
                    electrical_warnings.append(entry)
    return {
        "error_count": len(errors),
        "warning_count": len(warnings),
        "electrical_warning_count": len(electrical_warnings),
        "library_warning_count": len(library_warnings),
        "errors": errors,
        "warnings": warnings,
        "electrical_warnings": electrical_warnings,
        "library_warnings": library_warnings,
        "report_path": str(erc_path),
    }


def run_sch_check(
    schematic: Path | str,
    *,
    run_script: Path | str | None = None,
    strict: bool = False,
    strict_bom: bool = False,
    export_svg: bool = False,
    generate_crops: bool = True,
    out_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Execute the full schematic Inner-Loop Check and return a structured result dict."""
    sch_path = Path(schematic).resolve()
    target_dir = (
        Path(out_dir).resolve() if out_dir is not None else default_out_dir(sch_path)
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    _prune_stale_renders(target_dir)

    result: dict[str, Any] = {
        "ok": True,
        "schematic": str(sch_path),
        "generator": None,
        "lint": None,
        "erc": None,
        "pdf": None,
        "svgs": [],
        "crops": [],
        "crops_manifest": None,
    }

    # Step 1: Optional generator script
    if run_script is not None:
        script_path = Path(run_script).resolve()
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            check=False,
            capture_output=True,
            text=True,
        )
        result["generator"] = {
            "script": str(script_path),
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
        if proc.returncode != 0:
            result["ok"] = False
            return result

    if not sch_path.is_file():
        result["ok"] = False
        result["error"] = f"Schematic file not found: {sch_path}"
        return result

    # Step 2: Static lint
    lint_report = sch_lint.lint_schematic_file(sch_path, strict_bom=strict_bom)
    result["lint"] = lint_report.to_dict()
    if not lint_report.ok:
        result["ok"] = False
    if strict and lint_report.warnings:
        result["ok"] = False

    # Step 3: kicad-cli ERC (JSON)
    erc_json_path = target_dir / f"{sch_path.stem}-erc.json"
    erc_res = toolchain.run_kicad_cli(
        [
            "sch",
            "erc",
            "--format",
            "json",
            "--severity-all",
            "--output",
            str(erc_json_path),
            str(sch_path),
        ]
    )
    if erc_res.returncode != 0 or not erc_json_path.is_file():
        result["ok"] = False
        result["erc"] = {
            "error_count": 1,
            "warning_count": 0,
            "electrical_warning_count": 0,
            "library_warning_count": 0,
            "errors": [
                {"type": "cli_error", "description": erc_res.stderr or erc_res.stdout}
            ],
            "warnings": [],
            "electrical_warnings": [],
            "library_warnings": [],
            "report_path": str(erc_json_path),
        }
    else:
        erc_summary = _parse_erc_json(erc_json_path)
        result["erc"] = erc_summary
        if erc_summary["error_count"] > 0:
            result["ok"] = False
        if strict and erc_summary["electrical_warning_count"] > 0:
            result["ok"] = False

    # Step 4: PDF export (+ optional SVG)
    pdf_path = target_dir / f"{sch_path.stem}.pdf"
    pdf_res = toolchain.run_kicad_cli(
        ["sch", "export", "pdf", "--output", str(pdf_path), str(sch_path)]
    )
    if pdf_res.returncode == 0 and pdf_path.is_file():
        result["pdf"] = str(pdf_path)
    else:
        result["ok"] = False
        result["pdf_error"] = pdf_res.stderr or pdf_res.stdout

    if export_svg:
        svg_dir = target_dir / "svg"
        svg_dir.mkdir(parents=True, exist_ok=True)
        svg_res = toolchain.run_kicad_cli(
            ["sch", "export", "svg", "--output", str(svg_dir), str(sch_path)]
        )
        if svg_res.returncode == 0:
            result["svgs"] = sorted(str(p) for p in svg_dir.glob("*.svg"))
        else:
            result["ok"] = False
            result["svg_error"] = svg_res.stderr or svg_res.stdout

    # Step 5: Auto-generate zoomed schematic crop PNGs (unless --no-crops)
    if generate_crops:
        try:
            toolchain.add_skill_scripts("kicad-visual-qa")
            import visual_qa

            crops_dir = target_dir / "crops"
            vqa_args = visual_qa.CliArgs(
                mode="sch",
                input_path=sch_path,
                out_dir=crops_dir,
                refs=[],
                regions=[],
                full_only=False,
                zoom_refs=[],
                iso=False,
                quality="high",
            )
            manifest = visual_qa.run_sch_visual_qa(vqa_args)
            result["crops"] = [
                str(img["path"])
                for img in manifest.get("images", [])
                if isinstance(img, dict)
                and img.get("kind") != "full_sheet"
                and img.get("path")
            ]
            manifest_path = crops_dir / "manifest.json"
            if manifest_path.is_file():
                result["crops_manifest"] = str(manifest_path.resolve())
        except Exception as exc:  # noqa: BLE001
            result["crops_error"] = str(exc)

    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Single-command KiCad 10 schematic Inner-Loop Check (run, lint, ERC, PDF/SVG)."
    )
    parser.add_argument("schematic", help="Path to .kicad_sch file")
    parser.add_argument(
        "--run",
        dest="run_script",
        default=None,
        help="Optional Python generator script to execute before checking",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail on ERC warnings in addition to errors",
    )
    parser.add_argument(
        "--strict-bom",
        action="store_true",
        help="Promote missing MPN/Manufacturer/LCSC on non-DNP parts to hard errors",
    )
    parser.add_argument(
        "--svg",
        action="store_true",
        dest="export_svg",
        help="Also export SVG schematic sheet(s)",
    )
    parser.add_argument(
        "--no-crops",
        action="store_true",
        help="Skip automatic zoomed crop PNG generation (ERC + PDF only)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Output directory for ERC JSON, PDF, crops, and optional SVG (default: /tmp/kicad-sch-check/<stem>-<sha8>)",
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="Emit JSON output"
    )
    args = parser.parse_args(argv)

    res = run_sch_check(
        args.schematic,
        run_script=args.run_script,
        strict=args.strict,
        strict_bom=args.strict_bom,
        export_svg=args.export_svg,
        generate_crops=not args.no_crops,
        out_dir=args.out_dir,
    )

    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        gen = res.get("generator")
        if gen is not None and gen.get("returncode", 0) != 0:
            print(f"Generator FAILED (rc={gen['returncode']})")
            if gen.get("stderr"):
                print(gen["stderr"])
            if gen.get("stdout"):
                print(gen["stdout"])
            print("sch_check: FAIL")
            return 1
        if res.get("error"):
            print(f"ERROR: {res['error']}")
            print("sch_check: FAIL")
            return 1
        lint_d = res.get("lint") or {}
        erc_d = res.get("erc") or {}
        print(
            f"Lint: {lint_d.get('error_count', '?')} errors, {lint_d.get('warning_count', '?')} warnings"
        )
        for e in lint_d.get("errors", []):
            print(f"  LINT ERROR [{e['code']}] {e['message']}")
        ew_count = erc_d.get(
            "electrical_warning_count", erc_d.get("warning_count", "?")
        )
        lw_count = erc_d.get("library_warning_count", 0)
        print(
            f"ERC:  {erc_d.get('error_count', '?')} errors, "
            f"{ew_count} electrical warnings ({lw_count} library/sandbox warnings)"
        )
        for e in erc_d.get("errors", []):
            print(f"  ERC ERROR [{e['type']}] {e['description']}")
        for w in erc_d.get("electrical_warnings", []):
            print(f"  ERC WARNING [{w['type']}] {w['description']}")
        if res.get("pdf"):
            print(f"PDF:  {res['pdf']}")
        for s in res.get("svgs", []):
            print(f"SVG:  {s}")
        for c in res.get("crops", []):
            print(f"Crop: {c}")
        if res.get("crops_error"):
            print(f"Crop WARNING: {res['crops_error']}")
        print(f"sch_check: {'PASS' if res['ok'] else 'FAIL'}")

    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
