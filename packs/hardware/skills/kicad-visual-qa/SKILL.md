---
name: kicad-visual-qa
description: >-
  Render and visually inspect KiCad schematics and PCBs via zoomed crops
  and 2D/3D views. Use after schematic or PCB edits for targeted visual
  checks, and at Design Review or Fab Gate for full checklist sign-off.
---

# KiCad Visual QA

Render zoomed schematic crops and a standardized 6-view PCB image pack into an ephemeral output directory (`/tmp/kicad-visual-qa/<stem>/`), inspect the PNGs via `read_file`, and record structured Pass/Fail/N/A sign-off evidence. See [references/glossary.md](references/glossary.md) for canonical term definitions.

## Prerequisites (Always Check First)

Run these two checks on first load — **even when the user is only asking to transcribe, plan, or review**:
1. Check whether `docs/agents/hardware.md` exists (via `read_file`). If it is missing, **immediately read `../setup-hardware-skills/SKILL.md`, run `python3 ../setup-hardware-skills/scripts/probe_env.py --pretty`**, and initiate the interactive `/setup-hardware-skills` flow before proceeding with or locking **Design Checkpoint** 1 (allowing the user to explicitly defer setup for the current session).
2. Check your available `<skills>` list for the companion `kicad-happy` skills (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`). If any are missing, include `npx skills add aklofas/kicad-happy` in that same `Setup needed` callout.

## Two-Tier Cadence

1. **Inner-Loop Check (after active edits):**
   - Run targeted zoomed crops (`--ref` or `--region` for schematics, `--zoom-ref` for PCBs) or use the zoomed crops auto-emitted by `sch_check.py`; `--quality basic` is available for fast PCB turnaround.
   - Open the printed zoomed crop PNG paths with `read_file` to verify the changed area and satisfy the **Visual QA** hook `rendered -> inspected` transition without dirtying `git status`.
   - **Zoomed-crop rule for schematics:** Full-sheet schematic PDFs and `full_sheet.png` never satisfy label-legibility **Visual QA** and do not clear the **Visual QA** hook for `.kicad_sch` files — always inspect at least one fresh zoomed crop PNG (`stage_*.png`, `dense_*.png`, `tile_*.png`, `ref_*.png`, or `region_*.png`) for sign-off.
2. **Design Review & Fab Gate (full sign-off):**
   - Run the full schematic crop suite and full 6-view PCB pack (`--quality high`, optional `--iso`).
   - Inspect every rendered PNG with `read_file` and complete the full Pass/Fail/N/A checklist below. Any `Fail` blocks sign-off.

## Commands

Mode is auto-detected from `.kicad_sch` / `.kicad_pcb` or passed explicitly (`sch` / `pcb`). Outputs write to `/tmp/kicad-visual-qa/<stem>/` (with `manifest.json`) and print absolute PNG paths to stdout.

### Schematic Mode

```bash
# Full hybrid suite (full sheet + stage rectangles + >=6-pin dense crops, or A4 2x2 / A3 3x2 overlapping tiles)
python3 ./scripts/visual_qa.py sch <board.kicad_sch>

# Targeted Inner-Loop Check overrides
python3 ./scripts/visual_qa.py sch <board.kicad_sch> --ref J4,U1
python3 ./scripts/visual_qa.py sch <board.kicad_sch> --region 20,20,180,100
python3 ./scripts/visual_qa.py sch <board.kicad_sch> --full-only
```

### PCB Mode

```bash
# Full 6-view pack (front/back copper+keepout 2D, front/back silk+assembly 2D, top/bottom 3D high quality)
python3 ./scripts/visual_qa.py pcb <board.kicad_pcb>

# Add 2D detail crops (computed from S-expressions, no pcbnew required) and optional isometric 3D
python3 ./scripts/visual_qa.py pcb <board.kicad_pcb> --zoom-ref J1,U1 --iso
```

## Mandatory Sign-Off Checklists

Cite the inspected PNG filename(s) and checked references/regions on every row. For schematics, cite zoomed crop PNGs (never rely solely on a full-sheet PDF or `full_sheet.png`). Mark `Pass`, `Fail`, or `N/A` (with reason). **Any `Fail` blocks sign-off** until fixed and re-rendered.

### Schematic Checklist (6 Items)

| # | Check | Status | Evidence (PNG & Components/Regions) |
| :--- | :--- | :--- | :--- |
| 1 | **Wire-to-pin crossings** — no wires passing through pins, no ambiguous 4-way crosses, junctions present at every T-split | Pass / Fail / N/A | |
| 2 | **Label legibility & overlaps** — Reference, Value, and net labels clear of wires, pins, and adjacent text | Pass / Fail / N/A | |
| 3 | **Polarity & `-12V RED`** — diodes, electrolytics, LEDs, and power header polarity / `-12V RED` markings unambiguous | Pass / Fail / N/A | |
| 4 | **Power, GND & `PWR_FLAG`** — supply rails, `GND` symbols, and `PWR_FLAG` markers cleanly placed and oriented | Pass / Fail / N/A | |
| 5 | **Signal flow & net labels** — left-to-right stage progression and consistent global/local net naming | Pass / Fail / N/A | |
| 6 | **Title block** — title, revision, date, and key design notes populated and readable | Pass / Fail / N/A | |

### PCB Checklist (7 Items)

| # | Check | Status | Evidence (PNG & Components/Regions) |
| :--- | :--- | :--- | :--- |
| 1 | **Keepout & mechanical clearance** — `User.Eco1` keepouts, courtyards, and **Mechanical Anchor** spacing clear of copper/vias | Pass / Fail / N/A | |
| 2 | **Via-in-pad & mask bridging** — no untented vias overlapping SMD pads; clean soldermask web between fine-pitch pads | Pass / Fail / N/A | |
| 3 | **Board-edge overhang** — copper, pads, and courtyards stay inside `Edge.Cuts` clearance envelope | Pass / Fail / N/A | |
| 4 | **Polarity, pin-1 & `-12V RED`** — pin-1 dots/chamfers, diode cathodes, electrolytic `+`, and `-12V RED` visible after assembly | Pass / Fail / N/A | |
| 5 | **Silkscreen legibility & pad clipping** — reference designators and board rev text readable and not clipped by pads or drills | Pass / Fail / N/A | |
| 6 | **Fiducials & assembly sanity** — 3 asymmetric fiducials on SMD side(s); 3D component orientation and THT/SMD clearance sane | Pass / Fail / N/A | |
| 7 | **Ground pour continuity & slivers** — filled zones continuous without isolated copper islands, acid traps, or thin slivers | Pass / Fail / N/A | |

## Sign-Off Handoff

- Return the completed Pass/Fail/N/A evidence table to the caller at **Design Review**.
- At **Fab Gate**, once all applicable items are `Pass`, supply the signed-off checklist and pass `--visual-qa-passed` to `jlcpcb-release-pack` to clear `PENDING_VISUAL_QA`.
