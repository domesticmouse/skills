---
name: jlcpcb-release-pack
description: >-
  Export, rotation-check, and package JLCPCB fabrication and assembly
  releases through a fail-closed Fab Gate. Use when generating Gerbers,
  Excellon drills, economic/standard/bare-pcb BOM/CPL bundles, or verifying
  CPL rotation offsets before uploading to JLCPCB.
---

# JLCPCB Release Pack & Fail-Closed Fab Gate

Use this skill to export JLCPCB-ready Gerbers, Excellon drills, and rotation-verified BOM/CPL bundles through a run-all, fail-closed 5-group **Fab Gate**. It delegates CSV translation, schematic/PCB/Gerber analysis, strict release gating, and opt-in **Assembly Stock** checks to `kicad-happy` while staying offline-first by default. See [references/glossary.md](references/glossary.md) for canonical term definitions.

## Prerequisites (Always Check First)

Run these two checks on first load — **even when the user is only asking to transcribe, plan, or review**:
1. Check whether `docs/agents/hardware.md` exists (via `read_file`). If it is missing, **immediately read `../setup-hardware-skills/SKILL.md`, run `python3 ../setup-hardware-skills/scripts/probe_env.py --pretty`**, and initiate the interactive `/setup-hardware-skills` flow before proceeding with or locking **Design Checkpoint** 1 (allowing the user to explicitly defer setup for the current session).
2. Check your available `<skills>` list for the companion `kicad-happy` skills (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`). If any are missing, include `npx skills add aklofas/kicad-happy` in that same `Setup needed` callout.

## Core Invariants

1. **Require Design Checkpoint 4 approval before Fab Gate packaging:** Unless the user explicitly opted out of pausing, verify that **Design Checkpoint 4** (routed 2D/3D renders, DRC/DFM/**Schematic Parity** summary, and **Design Review** checklist) has explicit human approval recorded in `docs/design-checkpoints.md` before running `release_pack.py`.
2. **Run-all, fail-closed:** `release_pack.py` always executes all 5 **Fab Gate** groups to completion, writes `fab-gate-report.md` and `fab-gate-report.json`, exits non-zero on any failure, and **withholds** top-level upload files unless all 5 groups pass.
3. **Draft previews are explicitly marked:** Pass `--allow-draft` to emit `DRAFT-`-prefixed upload files when previewing 3D component placement on JLCPCB before all gates pass.
4. **Zero reimplementation of `kicad-happy`:** BOM/CPL CSV translation delegates to `bom/scripts/translate_bom_pnp.py`; schematic/PCB/Gerber analysis and strict gating delegate to `kicad/scripts/analyze_*.py` and `fab_release_gate.py --strict`; opt-in `--check-stock` delegates to `lcsc/scripts/search_lcsc.py`.
5. **Offline-first by default:** Network stock checks run only when `--check-stock [--qty N]` is explicitly requested.

## Ordered Release Workflow

1. **Choose the Assembly Mode** (classified from actual `.kicad_pcb` pad types):
   - `economic` (default when single-side SMD exists): excludes `FP_BOARD_ONLY` / `ExcludeFromBOM` / `ExcludeFromPosFiles` / DNP parts; routes THT and mixed parts to `hand-solder-bom.csv`; fails with actionable guidance if SMD parts exist on both sides unless `--assembly standard` or `--smd-side front|back` is specified.
   - `standard`: includes both copper sides and THT parts in JLCPCB BOM/CPL.
   - `bare-pcb`: emits Gerbers + Excellon drills only (ideal for bare PCBs and Eurorack front panels); skips BOM/CPL and assembly checks.
2. **Run the release packager & 5-group Fab Gate:**
   ```bash
   python3 ./scripts/release_pack.py <board.kicad_pcb> \
     [--sch <board.kicad_sch>] \
     [--assembly economic|standard|bare-pcb] [--smd-side front|back] \
     [--fab-preset jlcpcb-2layer-std] [--rev 1] \
     [--check-stock --qty 5] [--strict] \
     [--visual-qa-passed | --visual-qa-file <path>] [--allow-draft]
   ```
3. **Resolve any failing Fab Gate groups** (inspect `fab-gate-report.md` and `_raw/`):
   - **Group 1 — KiCad ERC + DRC:** Fix electrical errors, unconnected nets, unfilled zones, or **Schematic Parity** mismatches.
   - **Group 2 — Strict DFM Lint:** Fix `pcb_dfm_lint.py --fab-preset <preset> --strict` findings (`VP-001`, `KO-001`, **Fab Preset** floors, `PM-002`, `DC-001`, `FD-001`, silkscreen revision).
   - **Group 3 — `kicad-happy` Suite:** Resolve `analyze_schematic.py`, `analyze_pcb.py --full`, `analyze_gerbers.py` (`GR-001..005`), and `fab_release_gate.py --strict` findings.
   - **Group 4 — Assembly Readiness & CPL Rotations:**
     - Achieve 100% `LCSC` coverage on assembled parts and 1:1 BOM↔CPL designator parity.
     - Review the **Feeder Class** breakdown (`basic`, `preferred`, `extended`, `unknown`) and estimated `\$3 × N_extended` setup fee.
     - Resolve any `UNVERIFIED_ROTATION` parts (warning by default, hard-fail under `--strict`) by adding `JLCPCB_Rotation_Offset` or an entry in `cpl-rotations.json` — see [references/cpl-rotation-guide.md](references/cpl-rotation-guide.md).
     - Standalone CPL rotation check:
       ```bash
       python3 ./scripts/cpl_rotations.py <cpl.csv> \
         --pcb <board.kicad_pcb> [--overrides cpl-rotations.json] --out <adjusted-cpl.csv> [--strict]
       ```
   - **Group 5 — Visual QA Attestation:** Defaults to `PENDING_VISUAL_QA` (blocking `fab_ready: true`). Hand off `<board.kicad_sch>` and `<board.kicad_pcb>` to `kicad-visual-qa` to complete the 6-item schematic and 7-item PCB Pass/Fail/N/A checklists, then re-run with `--visual-qa-passed` or `--visual-qa-file <path>`.
4. **Upload the clean drag-and-drop bundle** from `<project>/fab/<board>-rev<X>/` (or `fab/latest/`):
   - Top level: `<board>-gerbers.zip`, `<board>-jlc-bom.csv`, `<board>-jlc-cpl.csv`, `hand-solder-bom.csv` (if applicable), `fab-gate-report.md`, `fab-gate-report.json`.
   - `_raw/` subfolder: unzipped Gerbers/drills, raw KiCad BOM/POS, and fresh analyzer JSONs.

## Downstream Handoffs

- **Clearing `PENDING_VISUAL_QA`:** Hand off `<board.kicad_sch>` and `<board.kicad_pcb>` to `kicad-visual-qa` for full **Visual QA** checklist sign-off before re-running with `--visual-qa-passed`.
- **Missing `LCSC` or `--check-stock` gaps:** Hand off missing part references or out-of-stock **Assembly Stock** items to `bom` and `lcsc` (`kicad-happy`) to source replacements and refresh **Feeder Class**.
- **Fab Q&A or PCBWay turnkey:** Hand off general JLCPCB ordering questions to `jlcpcb`, or non-LCSC turnkey assembly to `pcbway` (`kicad-happy`).
