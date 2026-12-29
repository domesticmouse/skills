---
name: eurorack-module
description: >-
  Design 3U Eurorack modules and front panels. Use when placing controls by
  Mechanical Anchor, previewing or generating FR4/aluminum front panels,
  linting Doepfer power and 3U rail clearances, or configuring pure-analog
  2-layer EMC suppressions.
---

# 3U Eurorack Module & Front-Panel Authoring

Use this skill to design 3U Eurorack control PCBs and aligned FR4 (`1.6 mm`) or aluminum (`2.0 mm`) front panels by **Mechanical Anchor**, verify Doepfer mechanical and electrical standards, and configure pure-analog `<20 kHz` EMC suppressions. See [references/glossary.md](references/glossary.md) for canonical term definitions.

## Prerequisites (Always Check First)

Run these two checks on first load — **even when the user is only asking to transcribe, plan, or review**:
1. Check whether `docs/agents/hardware.md` exists (via `read_file`). If it is missing, **immediately read `../setup-hardware-skills/SKILL.md`, run `python3 ../setup-hardware-skills/scripts/probe_env.py --pretty`**, and initiate the interactive `/setup-hardware-skills` flow before proceeding with or locking **Design Checkpoint** 1 (allowing the user to explicitly defer setup for the current session).
2. Check your available `<skills>` list for the companion `kicad-happy` skills (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`). If any are missing, include `npx skills add aklofas/kicad-happy` in that same `Setup needed` callout.

## Core Invariants

1. **Place panel controls by Mechanical Anchor:** Never place jacks, potentiometers, LEDs, or toggle switches by footprint pin-1 origin. Use `eurorack_mech.place_anchored()` backed by `references/eurorack_parts.json` (plus optional project-local `--catalog <project_parts.json>` layering).
2. **Respect the 3U Doepfer envelope:** Panel height `128.5 mm`, top/bottom rail keepout `≥9.0 mm`, control PCB height `≤110.0 mm`, control PCB width `≤ panel_width_mm - 0.6 mm`, M3 oval mounting slots `3.2 mm × 5.5 mm`. See `references/eurorack-standards.md`.
3. **Enforce Doepfer power & silkscreen polarity:** Pins 1–2 `-12V` (RED stripe), pins 3–8 `GND`, pins 9–10 `+12V`, with `-12V` / `RED` silkscreen adjacent to the power header.
4. **Enforce material rules on panels:** FR4 panels (`--material fr4`, default) use `1.6 mm` thickness and emit grounded `PTH GND` rings on jacks/pots/switches (tented `F.Mask`, exposed `B.Mask` annular ring; LEDs remain NPTH), solid `F.Cu`/`B.Cu` `GND` shield pours (`0.6 mm` edge pullback, ready for ENIG gold `F.Mask` accents), and a collision-free rear `5 × 5 mm` `B.SilkS` JLCPCB QR placeholder (pass `--no-gnd-pour` and/or `--no-qr` for plain NPTH FR4 panels). Aluminum panels (`--material aluminum`) use `2.0 mm` thickness, single-sided `F.Cu`/`F.SilkS`, strictly NPTH holes/slots (`FP_BOARD_ONLY`), zero `B.Cu`, zero `B.SilkS`, zero `thru_hole` pads, and no QR placeholder.
5. **Pure-analog `<20 kHz` EMC guardrail:** Seed `.kicad-happy.json` from `references/eurorack-analog-2l.kicad-happy.json` (`IO-001`, `GP-001`, `RP-001` only) strictly for pure-analog `<20 kHz` 2-layer modules — never suppress DFM/safety/analog rules or digital/clocked/switching boards.
6. **Hard invariants vs. advisory ergonomics:** Blocking errors (red in SVG preview) apply strictly to physical hardware invariants — 3U envelope, M3 mounting slots, `≥9.0 mm` rail keepouts, power pinout/silkscreen, `≤0.05 mm` **Mechanical Anchor** alignment, FR4/aluminum rules, and physical cutout/nut collisions or edge/rail/slot encroachment (`EU-001`..`EU-008`). Knob/patch-plug clearance rings, left/right panel-edge knob overhang, and `<9.5 mm` jack pitch are non-blocking advisory ergonomic notes (amber in SVG preview / `EU-W04`).

## Layout Freedom & Candidate Panel Previews

- **Do not default to a rigid single centerline column.** Explore ergonomic layouts suited to the module's HP width and patch workflow — including staggered columns, 2-wide jack rows on 4 HP (`~9.6–10.0 mm` pitch), 3-wide jack rows on 6 HP (`~9.5 mm` pitch), signal-flow grouping, clustered jacks, and slimline/trimmer knobs (`6–19 mm` per-control `knob_od_mm` overrides in `panel.json`) — constrained only by the hard physical invariants above.
- **Present 2–3 distinct candidate previews before locking `panel.json` (Design Checkpoint 3a):** Whenever the user has not supplied exact panel coordinates (and has not explicitly opted out of pausing), generate 2–3 distinct candidate `panel.json` / SVG previews (e.g., staggered/compact vs. signal-flow vs. jacks-grouped-bottom) via `gen_panel.py --panel-spec <candidate.json> --svg-out <preview.svg>` and pause at **Design Checkpoint 3a** for human selection. Record the chosen `panel.json` and preview path in `docs/design-checkpoints.md` before locking **Mechanical Anchors** into PCB placement (`kicad-pcb-layout`, Checkpoint 3b).

## Workflow 1: Panel-First Design (Recommended)

1. **Verify the Mechanical Anchor catalog** against local KiCad 10 `pcbnew`:
   ```bash
   python3 ./scripts/eurorack_mech.py --verify-catalog
   ```
2. **Author candidate `panel.json` specs** with `hp`, `material` (`fr4` or `aluminum`), optional `rev` (e.g., `"Rev 1.0"` — auto-placed on `B.SilkS` for FR4 or `F.SilkS` bottom margin for aluminum when no explicit revision silkscreen is present, keeping `SILK-REV` and `EU-007` clean), `pcb_origin`, `pcb_size`, panel-space `controls[]` (`ref`, `part_id`, `x`, `y`, `rot`, `label`, optional `knob_od_mm`), and `silkscreen[]`.
3. **Preview 1:1 ergonomics (zero KiCad dependency):**
   ```bash
   python3 ./scripts/gen_panel.py \
     --panel-spec panel.json --svg-out panel-preview.svg
   ```
   Inspect `panel-preview.svg` — hard physical cutout/nut collisions and rail/slot/edge encroachments render in red; advisory knob-ring overlaps and knob edge overhangs render in amber. Present 2–3 candidate SVG previews at **Design Checkpoint 3a** when exact coordinates were not supplied, then lock the chosen `panel.json` (recording sign-off in `docs/design-checkpoints.md`) once hard-collision-free.
4. **Place controls on the control PCB** in `scripts/layout_pcb.py` using `kicad-pcb-layout` (`PcbBuilder`) wrapped by `eurorack_mech.place_anchored()`:
   - Convert panel coordinates via `panel_spec.panel_to_pcb(ctrl.x, ctrl.y)` and call `eurorack_mech.place_anchored(builder, ctrl.ref, ctrl.part_id, pcb_x, pcb_y, rot=ctrl.rot)`.
5. **Generate `<name>-panel.kicad_pcb` (and optional `panel_svg_spec.md` for custom artwork):**
   ```bash
   python3 ./scripts/gen_panel.py \
     --panel-spec panel.json --out <name>-panel.kicad_pcb --svg-out panel-preview.svg
   ```
   For custom Matte Black + ENIG front-panel artwork (`eurorack-brutalist-panel`), add `--blank-front` (suppresses all `F.SilkS` items while preserving `B.SilkS`) and `--spec-md panel_svg_spec.md` (works in both `--panel-spec` and PCB-first modes, with zero KiCad dependency when `--out` is omitted):
   ```bash
   python3 ./scripts/gen_panel.py \
     --panel-spec panel.json --blank-front --spec-md panel_svg_spec.md --out <name>-panel.kicad_pcb
   ```

## Workflow 2: PCB-First Front Panel

Derive an aligned front panel directly from an existing control PCB:
```bash
python3 ./scripts/gen_panel.py <control_board.kicad_pcb> \
  --hp 8 --material fr4 --offset-x 0.3 --offset-y 9.25 \
  --out <name>-panel.kicad_pcb --svg-out panel-preview.svg
```

## Eurorack Verification & Linting

Run `eurorack_lint.py` on both the control PCB and front panel (checks 3U envelope, rail clearances, Doepfer power pinout, `-12V`/`RED` silkscreen, `≤0.05 mm` cutout alignment, aluminum rules, physical cutout/nut collisions, `SILK-REV` revision silkscreen parity, reverse-polarity protection, bulk decoupling, `~1 kΩ` output series resistors, advisory spacing honoring `knob_od_mm`, and analog-2L EMC applicability):
```bash
python3 ./scripts/eurorack_lint.py <control_board.kicad_pcb> \
  --hp 8 --panel <name>-panel.kicad_pcb --offset-x 0.3 --offset-y 9.25
python3 ./scripts/eurorack_lint.py <name>-panel.kicad_pcb \
  --hp 8 --material aluminum
```

## API Quick Reference

```python
# eurorack_mech.py (import via toolchain.add_skill_scripts("eurorack-module"))
spec = eurorack_mech.hp_spec(hp=4)                       # width_mm, rail_clearance_mm, slot coords
panel = eurorack_mech.load_panel_spec("panel.json")      # PanelSpec(controls=[ControlCutout], silkscreen=[SilkscreenText])
pcb_x, pcb_y = panel.panel_to_pcb(ctrl.x, ctrl.y)        # panel-space -> PCB-space
eurorack_mech.place_anchored(builder, ctrl.ref, ctrl.part_id, pcb_x, pcb_y, rot=ctrl.rot)
```
- `gen_panel.py --panel-spec panel.json [--out panel.kicad_pcb] [--svg-out preview.svg] [--spec-md panel_svg_spec.md] [--blank-front] [--no-gnd-pour] [--no-qr] [--no-control-labels]` — emits `1.5 mm / 0.20 mm` `F.SilkS` control labels by default (matching `--svg-out`), plus FR4 `PTH GND` rings, `F.Cu`/`B.Cu` `GND` shield pours (`0.6 mm` pullback), and a rear `5 × 5 mm` `B.SilkS` QR placeholder. Pass `--blank-front` to suppress all `F.SilkS` items (preserving `B.SilkS`), `--spec-md` to emit the JSON geometry spec for `eurorack-brutalist-panel`, `--no-gnd-pour` / `--no-qr` for plain NPTH FR4 panels, or `--material aluminum` for strictly single-sided NPTH-only aluminum panels.
- `eurorack_lint.py <board.kicad_pcb> --hp <N> [--panel <panel.kicad_pcb>] [--material fr4|aluminum] [--strict]` — `EU-006` verifies both NPTH and FR4 `PTH GND` circular cutouts against control PCB **Mechanical Anchors**, while `EU-007` rejects any `thru_hole` pad on aluminum panels.

## Downstream Handoffs

- **Control PCB Layout:** Use `kicad-pcb-layout` (`PcbBuilder`) with `eurorack_mech.place_anchored()` and run `pcb_check.py` for **Inner-Loop Check**.
- **Visual QA:** Hand off `<name>-panel.kicad_pcb` and `<control_board.kicad_pcb>` to `kicad-visual-qa` for rendered 2D/3D inspection.
- **EMC Analysis:** Copy `references/eurorack-analog-2l.kicad-happy.json` to `.kicad-happy.json` (pure-analog `<20 kHz` modules only) before running `emc` (`kicad-happy`).
- **Custom Panel Artwork:** Pass `--blank-front --spec-md panel_svg_spec.md` to `gen_panel.py` and hand off `<name>-panel.kicad_pcb` + `panel_svg_spec.md` to `eurorack-brutalist-panel` for VectorCraft Matte Black + ENIG Gold + White Silkscreen artwork, 40 px/mm audit, and KiCad SVG import.
- **Bare-PCB Panel Release:** Hand off `<name>-panel.kicad_pcb` to `jlcpcb-release-pack` with `--assembly bare-pcb` to export panel Gerbers and routed oval-slot drills through the **Fab Gate**.
