---
name: kicad-pcb-layout
description: >-
  Lay out, route, or edit KiCad 10 PCBs programmatically via pcbnew.
  Use when placing footprints with Schematic Parity and Fab Presets,
  enforcing decoupling/keepout/no-via-in-pad DFM rules, adding fiducials,
  or running PCB DRC Inner-Loop Checks.
---

# KiCad 10 PCB Layout & `pcbnew` Authoring

Use this skill to build, route, or perform targeted `pcbnew` edits on KiCad 10 `.kicad_pcb` files with enforced **Schematic Parity**, **Fab Preset** DFM rules, and zero direct text-patching of `.kicad_pcb`. See [references/glossary.md](references/glossary.md) for canonical term definitions.

## Prerequisites (Always Check First)

Run these two checks on first load — **even when the user is only asking to transcribe, plan, or review**:
1. Check whether `docs/agents/hardware.md` exists (via `read_file`). If it is missing, **immediately read `../setup-hardware-skills/SKILL.md`, run `python3 ../setup-hardware-skills/scripts/probe_env.py --pretty`**, and initiate the interactive `/setup-hardware-skills` flow before proceeding with or locking **Design Checkpoint** 1 (allowing the user to explicitly defer setup for the current session).
2. Check your available `<skills>` list for the companion `kicad-happy` skills (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`). If any are missing, include `npx skills add aklofas/kicad-happy` in that same `Setup needed` callout.

## Core Invariants

1. **Never text-patch `.kicad_pcb`:** Always generate via versioned scripts in `scripts/` (`layout_pcb.py` / `route_pcb.py`) or mutate existing boards through `pcbnew` (`kicad_pcb_builder.py` targeted helpers) for 0-diff round-trips.
2. **Drive Schematic Parity from the netlist:** Place schematic parts via `PcbBuilder.place_from_schematic(...)` backed by `kicad_hw.netlist.export_netlist()` so `LIB_ID` (`Library:Footprint`), `MPN`, `Manufacturer`, `LCSC`, `JLCPCB_Class`, `DNP`, and pad nets stay in sync.
3. **Mark intentional Orphan Footprints board-only:** Place mounting holes, standoffs, and fiducials via `place_board_only(...)` or `place_fiducials(...)`, setting `SetBoardOnly(True)`, `SetExcludedFromBOM(True)`, and `SetExcludedFromPosFiles(True)`.
4. **Seed & enforce a canonical Fab Preset:** Initialize `.kicad_pro` design rules with `jlcpcb-2layer-std`, `jlcpcb-4layer-std`, or `pcbway-2layer-std` (`kicad_hw.fab_presets`).
5. **Prevent DFM defects at construction time:**
   - No untented/unfilled via in SMD pad (`VP-001`) — use `fanout_pad()`.
   - No copper/via in `RULE_AREA` keepouts (`KO-001`) — query `get_keepout_obstacles()`.
   - Keep footprint courtyards `≥0.50 mm` and copper `≥` **Fab Preset** edge clearance from `Edge.Cuts` (`PM-002`).
   - Place ceramic bypass capacitors `<3.0 mm` from IC supply pins via `place_decoupling()` (`DC-001`).
   - Place `≥3` asymmetric `Fiducial:Fiducial_1mm_Mask2mm` (`≥3.85 mm` edge clearance) per SMD-populated side (`FD-001`).
   - Emit a DRC-safe silkscreen revision label (`≥0.80 mm` height, `≥0.15 mm` thickness) via `place_board_label()`.

## Staged Floorplan, Placement & Routing Workflow

Split PCB generation into three repeatable stages so major-component floorplans are approved before committing passives and routing:

1. **Bootstrap & major-component floorplan preview (`scripts/layout_pcb.py --preview`):**
   - Bootstrap `setup-hardware-skills/scripts` (repo-local or global), call `kicad_hw.toolchain.add_skill_scripts("kicad-pcb-layout")`, and initialize `PcbBuilder(pcb_path, sch_path=..., pro_path=..., fab_preset="jlcpcb-2layer-std")`.
   - Under `--preview`, draw `Edge.Cuts` (`set_board_outline()` / `set_board_polygon()`), add `RULE_AREA` keepouts (`add_keepout_zone()`), and place **only major components** — **Mechanical Anchors** (jacks, pots, switches, LEDs via `eurorack-module` `place_anchored()`), ICs, and bulky THT parts (power header, electrolytics, trimmers) — while skipping unplaced-passive **Schematic Parity** checks.
   - Render 2D top/bottom preview PNGs and pause for human floorplan approval (**Design Checkpoint 3b**).
2. **Full placement commit (`scripts/layout_pcb.py`):**
   - After floorplan approval, commit remaining components in priority order:
     1. Ceramic bypass capacitors `<3.0 mm` from IC supply pins (`place_decoupling()`).
     2. Remaining SMD passives and connectors (`place_from_schematic()`), plus intentional **Orphan Footprints** (`place_board_only()`).
     3. Fiducials (`place_fiducials(side="auto", count=3)`), board revision label (`place_board_label(title, rev, date, layer="B.SilkS")`), and non-overlapping footprint silkscreen (`place_silkscreen_labels(side="B", value_prefixes=("R", "C"))`).
   - Run `pcb_check.py <board.kicad_pcb> --placement-only --strict --fab-preset jlcpcb-2layer-std` (requiring `0` DRC errors, `0` DFM errors, `0` **Schematic Parity** errors, and `0` non-library `board_warnings` such as `silk_overlap`/`silk_over_copper`/`courtyards_overlap` while ignoring unrouted nets and sandbox `library_warnings`), run `eurorack_lint.py` (when Eurorack profile), and inspect `top.png`/`bottom.png` via **Visual QA**. Pause for approval before routing (**Design Checkpoint 3c**, unless explicitly opted out), record sign-off in `docs/design-checkpoints.md`, and recommend starting a fresh conversation (pointing at `docs/design-checkpoints.md`) or running `/compact` before entering PCB routing.
3. **Repeatable 2-layer routing & `GND` pour (`scripts/route_pcb.py`):**
   - Open the placed `.kicad_pcb`, clear prior unlocked tracks/vias/zones (`clear_unlocked=True` or `clear_unlocked_routing()`), preserving any hand-tuned locked copper.
   - Invoke `PcbBuilder.route_nets(config=..., clear_unlocked=True)` or `pcb_router.route_board(board, rules, ...)` — or run the standalone `KICAD_PYTHON` CLI:
     ```bash
     $KICAD_PYTHON ./scripts/pcb_router.py <board.kicad_pcb> \
       --fab-preset jlcpcb-2layer-std --grid-mm 0.25 --pour-nets GND [--clear-unlocked] [--json]
     ```
   - `pcb_router` routes non-pour nets with exact Euclidean ($L_2$) clearances and per-net width overrides (`+12V`/`-12V`), emits `VP-001`-compliant off-pad `GND` fanout stubs/vias for `F.Cu` SMD pads, adds the `B.Cu` `GND` copper pour, and calls `refill_zones()`. On partial completion it commits only conflict-free routes, reports `congested_hotspots_mm`, and exits non-zero in CLI mode.
4. **Targeted edits on inherited/hand-routed boards:**
   - Use `open_board()`, `move_footprint()`, `relocate_via()`, `sync_schematic_fields()`, `refill_zones()`, and `save_board()` to mutate only targeted items without touching unrelated routing.
5. **Run the PCB Inner-Loop Check & inspect renders:**
   ```bash
   python3 ./scripts/pcb_check.py <board.kicad_pcb> \
     [--run scripts/route_pcb.py] --fab-preset jlcpcb-2layer-std
   ```
   - Inspect the emitted `top.png` and `bottom.png` renders with `read_file` to complete targeted **Visual QA**.
   - Run standalone DFM linting at any time (works under both `python3` and `KICAD_PYTHON`):
     ```bash
     python3 ./scripts/pcb_dfm_lint.py <board.kicad_pcb> \
       --fab-preset jlcpcb-2layer-std [--strict] [--json]
     ```

## API Quick Reference

```python
# kicad_pcb_builder.py & pcb_router.py (via toolchain.add_skill_scripts("kicad-pcb-layout"))
b = PcbBuilder(
    pcb, sch_path=sch, pro_path=pro, fab_preset="jlcpcb-2layer-std", create_new=True
)
b.place_from_schematic("U1", x, y, rot_deg=0, side="B")
b.place_decoupling("C1", "U1", "8", offset_mm=(2.2, 0.0), side="B")
b.place_fiducials(side="auto", count=3)
b.place_board_label("Module", "Rev 1.0", "2026-12-22", layer="B.SilkS")
b.place_silkscreen_labels(side="B", value_prefixes=("R", "C"))
b.add_copper_zone("GND", layer="B.Cu", priority=0)
b.refill_zones()
b.route_nets(config=RouteConfig.from_board_rules(b.rules), clear_unlocked=True)
pcb_router.route_board(board, rules, pour_nets=("GND",), clear_unlocked=True)
```
- Pre-routing gate (**Design Checkpoint 3c**): `pcb_check.py <board.kicad_pcb> --placement-only --strict --fab-preset jlcpcb-2layer-std`

## Design Checkpoint 4 (Exit) & Downstream Handoffs

- **Design Checkpoint 4 — Routed PCB & Design Review (mandatory pause unless explicitly opted out):** Before handing off to **Fab Gate** (`jlcpcb-release-pack`), run `kicad-visual-qa` (6-view 2D/3D pack, `--zoom-ref` crops, 7-item PCB checklist) and `kicad`/`emc` (`kicad-happy`) **Design Review**, then present routed 2D/3D renders, DRC/DFM/**Schematic Parity** summary (`pcb_check.py`), and the completed **Design Review** checklist for explicit human approval. Record sign-off in `docs/design-checkpoints.md`.
- **Pre-order Fabrication & Assembly:** Only after **Design Checkpoint 4** approval, hand off `<board.kicad_pcb>` and `<board.kicad_sch>` to `jlcpcb-release-pack` to run the 5-group **Fab Gate** and package Gerbers, drills, BOM, and rotation-verified CPL.
