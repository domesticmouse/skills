#!/usr/bin/env python3
"""Single-command PCB Inner-Loop Check for KiCad 10 boards.

Runs in order:
  1. Optional ``--run <layout_script.py>`` (via ``KICAD_PYTHON``)
  2. ``pcb_dfm_lint.py`` (Fab Preset floors, VP-001, KO-001, PM-002, DC-001, FD-001, SILK-REV)
  3. ``kicad-cli pcb drc --format json --schematic-parity --severity-all --refill-zones --save-board``
  4. Fast ``top`` and ``bottom`` 3D PNG renders (``kicad-cli pcb render``) to a predictable path
     readable via ``read_file``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import _hw_path  # noqa: F401
import pcb_dfm_lint
from kicad_hw import mechanical_anchors, toolchain

LIBRARY_DRC_WARNING_TYPES: frozenset[str] = frozenset(
    {
        "lib_footprint_issues",
        "lib_footprint_mismatch",
    }
)


def _evaluate_drc_report(
    raw: Mapping[str, Any],
    board_path: Path,
    *,
    strict: bool,
    extra_catalog: Path | str | None = None,
    placement_only: bool = False,
) -> dict[str, Any]:
    violations = raw.get("violations", [])
    unconnected = raw.get("unconnected_items", [])
    parity = raw.get("schematic_parity", [])

    drc_errors, drc_warnings, drc_advisories = (
        mechanical_anchors.classify_drc_violations(
            violations,
            board_path,
            extra_catalog=extra_catalog,
        )
    )
    library_warnings = [
        w for w in drc_warnings if w.get("type") in LIBRARY_DRC_WARNING_TYPES
    ]
    board_warnings = [
        w for w in drc_warnings if w.get("type") not in LIBRARY_DRC_WARNING_TYPES
    ]
    parity_errors = [p for p in parity if p.get("severity") == "error"]
    parity_warnings = [p for p in parity if p.get("severity") != "error"]

    passed = (
        len(drc_errors) == 0
        and (placement_only or len(unconnected) == 0)
        and len(parity_errors) == 0
        and (not strict or (len(board_warnings) == 0 and len(parity_warnings) == 0))
    )
    return {
        "passed": passed,
        "placement_only": placement_only,
        "errors": drc_errors,
        "warnings": drc_warnings,
        "board_warnings": board_warnings,
        "library_warnings": library_warnings,
        "board_warning_count": len(board_warnings),
        "library_warning_count": len(library_warnings),
        "advisories": drc_advisories,
        "unconnected_items": unconnected,
        "unconnected_count": len(unconnected),
        "schematic_parity": parity,
    }


def _run_drc(
    board_path: Path,
    *,
    strict: bool,
    extra_catalog: Path | str | None = None,
    placement_only: bool = False,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="kicad_pcb_drc_") as td:
        drc_json_path = Path(td) / "drc.json"
        cmd = [
            "pcb",
            "drc",
            "--format",
            "json",
            "--schematic-parity",
            "--severity-all",
        ]
        if not placement_only:
            cmd.extend(["--refill-zones", "--save-board"])
        cmd.extend(["-o", str(drc_json_path), str(board_path)])
        res = toolchain.run_kicad_cli(cmd, check=False)
        if not drc_json_path.is_file():
            raise toolchain.ToolchainError(
                f"kicad-cli pcb drc did not produce report (rc={res.returncode}): "
                f"{res.stderr or res.stdout}"
            )
        raw = json.loads(drc_json_path.read_text(encoding="utf-8"))

    return _evaluate_drc_report(
        raw,
        board_path,
        strict=strict,
        extra_catalog=extra_catalog,
        placement_only=placement_only,
    )


def default_out_dir(board_path: Path | str) -> Path:
    """Return the path-hash-namespaced default output directory under /tmp."""
    resolved = Path(board_path).resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return Path("/tmp/kicad-pcb-check") / f"{resolved.stem}-{digest}"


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


def _render_views(board_path: Path, out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    _prune_stale_renders(out_dir)
    outputs: dict[str, str] = {}
    for side in ("top", "bottom"):
        out_png = out_dir / f"{side}.png"
        toolchain.run_kicad_cli(
            [
                "pcb",
                "render",
                "--side",
                side,
                "--quality",
                "basic",
                "--background",
                "opaque",
                "--width",
                "1200",
                "--height",
                "900",
                "-o",
                str(out_png),
                str(board_path),
            ],
            check=True,
        )
        outputs[side] = str(out_png.resolve())
    return outputs


def run_pcb_check(
    board_path: Path | str,
    *,
    run_script: Path | str | None = None,
    fab_preset: str = "jlcpcb-2layer-std",
    strict: bool = False,
    out_dir: Path | str | None = None,
    extra_catalog: Path | str | None = None,
    placement_only: bool = False,
) -> dict[str, Any]:
    """Execute the full PCB Inner-Loop Check and return a structured summary dict."""
    board = Path(board_path).resolve()
    render_dir = (
        Path(out_dir).resolve() if out_dir is not None else default_out_dir(board)
    )

    run_result: dict[str, Any] | None = None
    if run_script is not None:
        script_path = Path(run_script).resolve()
        res = toolchain.run_kicad_python(script_path, check=False)
        run_result = {
            "script": str(script_path),
            "returncode": res.returncode,
            "stdout": res.stdout.strip(),
            "stderr": res.stderr.strip(),
        }
        if res.returncode != 0:
            return {
                "board": str(board),
                "placement_only": placement_only,
                "passed": False,
                "run": run_result,
                "dfm_lint": None,
                "drc": None,
                "renders": {},
            }

    if not board.is_file():
        raise FileNotFoundError(f"Board file not found: {board}")

    dfm_report = pcb_dfm_lint.lint_pcb(
        board, fab_preset=fab_preset, strict=strict, extra_catalog=extra_catalog
    )
    drc_result = _run_drc(
        board,
        strict=strict,
        extra_catalog=extra_catalog,
        placement_only=placement_only,
    )
    renders = _render_views(board, render_dir)

    passed = dfm_report.passed and drc_result["passed"]
    return {
        "board": str(board),
        "fab_preset": dfm_report.fab_preset,
        "strict": strict,
        "placement_only": placement_only,
        "unconnected_count": drc_result["unconnected_count"],
        "passed": passed,
        "run": run_result,
        "dfm_lint": dfm_report.to_dict(),
        "drc": drc_result,
        "renders": renders,
    }


def _format_text(summary: dict[str, Any]) -> str:
    status = "PASS" if summary["passed"] else "FAIL"
    mode_tag = " [placement-only]" if summary.get("placement_only") else ""
    lines = [
        f"PCB Inner-Loop Check [{status}]{mode_tag} — {Path(summary['board']).name}"
    ]
    if summary.get("run"):
        r = summary["run"]
        lines.append(f"  1. Generator: {r['script']} (rc={r['returncode']})")
        if r["returncode"] != 0 and r["stderr"]:
            lines.append(f"     {r['stderr']}")
    dfm = summary.get("dfm_lint")
    if dfm:
        adv_count = dfm.get("advisory_count", len(dfm.get("advisories", [])))
        lines.append(
            f"  2. DFM Lint ({dfm['fab_preset']}): "
            f"{dfm['error_count']} error(s), {dfm['warning_count']} warning(s), "
            f"{adv_count} advisory(ies)"
        )
        for f in dfm["errors"]:
            lines.append(f"     [ERROR] {f['rule_id']}: {f['message']}")
        for f in dfm["warnings"]:
            lines.append(f"     [WARN]  {f['rule_id']}: {f['message']}")
        for f in dfm.get("advisories", []):
            lines.append(f"     [INFO]  {f['rule_id']}: {f['message']}")
    drc = summary.get("drc")
    if drc:
        drc_advisories = drc.get("advisories", [])
        board_warnings = drc.get("board_warnings", drc.get("warnings", []))
        library_warnings = drc.get("library_warnings", [])
        unconn_count = drc.get("unconnected_count", len(drc["unconnected_items"]))
        unconn_label = (
            f"{unconn_count} unconnected (ignored in placement-only)"
            if summary.get("placement_only")
            else f"{unconn_count} unconnected"
        )
        lines.append(
            f"  3. KiCad DRC: "
            f"{len(drc['errors'])} error(s), {len(board_warnings)} board warning(s) "
            f"({len(library_warnings)} library/sandbox), "
            f"{len(drc_advisories)} advisory(ies), "
            f"{unconn_label}, "
            f"{len(drc['schematic_parity'])} parity item(s)"
        )
        for v in drc["errors"][:10]:
            lines.append(f"     [DRC ERROR] {v.get('type')}: {v.get('description')}")
        for w in board_warnings[:10]:
            lines.append(f"     [DRC WARN]  [{w.get('type')}] {w.get('description')}")
        if len(board_warnings) > 10:
            lines.append(
                f"     ... and {len(board_warnings) - 10} more board warning(s)"
            )
        for a in drc_advisories[:10]:
            lines.append(f"     [DRC INFO]  {a.get('type')}: {a.get('description')}")
        for p in drc["schematic_parity"][:10]:
            lines.append(f"     [PARITY] {p.get('type')}: {p.get('description')}")
    renders = summary.get("renders") or {}
    if renders:
        lines.append("  4. 3D Renders (inspect with read_file):")
        for side, path in renders.items():
            lines.append(f"     - {side}: {path}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Single-command KiCad 10 PCB Inner-Loop Check (run, DFM lint, DRC + parity, 3D renders)."
    )
    parser.add_argument("board", help="Path to .kicad_pcb file")
    parser.add_argument(
        "--run",
        dest="run_script",
        default=None,
        help="Optional layout/routing Python script to execute under KICAD_PYTHON first",
    )
    parser.add_argument(
        "--fab-preset",
        default="jlcpcb-2layer-std",
        help="Canonical Fab Preset ID or alias (default: jlcpcb-2layer-std)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat DFM and DRC/parity warnings as failures",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Output directory for top.png and bottom.png (default: /tmp/kicad-pcb-check/<stem>-<sha8>/)",
    )
    parser.add_argument(
        "--extra-catalog",
        default=None,
        help="Optional JSON catalog of additional Mechanical Anchor definitions",
    )
    parser.add_argument(
        "--placement-only",
        action="store_true",
        help=(
            "Pre-routing placement gate (Design Checkpoint 3c): omit --refill-zones/--save-board "
            "and ignore unconnected_items for pass/fail"
        ),
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args(argv)

    summary = run_pcb_check(
        args.board,
        run_script=args.run_script,
        fab_preset=args.fab_preset,
        strict=args.strict,
        out_dir=args.out_dir,
        extra_catalog=args.extra_catalog,
        placement_only=args.placement_only,
    )
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(_format_text(summary))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
