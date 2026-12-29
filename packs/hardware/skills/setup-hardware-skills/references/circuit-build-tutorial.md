# Tutorial: Building a Circuit from a Reference Photo or PDF (Prompt-by-Prompt)

This tutorial walks you through building a fab-ready KiCad PCB from a circuit photo or schematic PDF placed in `reference/`. Each step gives you a copy-paste prompt to enter, followed by what to verify before moving to the next prompt.

It follows the four mandatory **Design Checkpoints** in `docs/agents/hardware.md` (tracked in `docs/design-checkpoints.md` so fresh sessions resume cleanly) and pairs with [circuit-build-checklist.md](circuit-build-checklist.md) and [glossary.md](glossary.md).

> **When to use `/wayfinder` first:** If your concept, topology, or control UX is still open-ended, use `/wayfinder` upfront to resolve architectural fog into a locked spec. Once requirements are locked — or when starting from a concrete reference photo or schematic PDF — follow the staged steps below directly.

## Before You Start

1. **Install the 11-skill hardware pack** using either Antigravity plugins or `skills.sh`:

   - **Antigravity plugin:**
     ```bash
     git clone https://github.com/domesticmouse/skills.git
     agy plugin install ./skills/packs/hardware
     ```
   - **`skills.sh`:**
     ```bash
     npx skills add domesticmouse/skills/packs/hardware
     ```

   The pack provides 11 skills: 7 core KiCad-native authoring/verification skills (`setup-hardware-skills`, `kicad-schematic-author`, `analog-stage-verify`, `eurorack-module`, `kicad-pcb-layout`, `kicad-visual-qa`, `jlcpcb-release-pack`) plus 4 optional specialist skills (Pre-Checkpoint 1 PDF ingestion: `extract-pdf-schematic`, `describe-schematic-pdf`; Pre-Checkpoint 4 polish & artwork: `kicad-silkscreen-markup`, `eurorack-brutalist-panel`).

2. **Install the external companion `aklofas/kicad-happy` skills** (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`):

```bash
npx skills add aklofas/kicad-happy
```

3. **Run `/setup-hardware-skills` in your target repo:**

Open your target repo in the agent and enter:
```text
/setup-hardware-skills
```

This probes your local KiCad/`ngspice` toolchain, confirms the hardware pack and 8 `kicad-happy` skills are discovered (reporting `install_mode`, `kicad_hw`, and `kicad_happy_roots`), seeds recommended KiCad/hardware `.gitignore` build-artifact patterns (default-on with opt-out), installs `.agents/hooks/block_pcb_text_patch.py` and `.agents/hooks/visual_qa_gate.py` alongside `.agents/hooks.json`, and writes `AGENTS.md`, `docs/agents/hardware.md`, and (optionally for pure-analog 2-layer Eurorack modules) `.kicad-happy.json`.

4. **Drop your circuit photo or schematic PDF into `reference/`** (for example, `reference/my-circuit.png` or `reference/manual.pdf`).
5. **Decide on a short project slug** (for example, `my-circuit`) to replace `<project>` and `<photo>` in the prompts below.

---

## Optional Pre-Checkpoint 1: Extract & Transcribe a Schematic PDF (macOS)

If you are starting from a PDF schematic or service manual instead of a photo, invoke `extract-pdf-schematic` (to extract an upright lossless vector page) and `describe-schematic-pdf` (to tile-inspect and produce a verified `circuit.md` BOM + netlist) before Step 1.

---

## Step 1: Transcribe the Photo & Lock Requirements (**Design Checkpoint 1**)

**Prompt:**
```text
Inspect reference/<photo> and transcribe the circuit. List:
1. Each functional block (power, input, core stages, output).
2. Every component with its value, rating, polarity, and net connections.
3. Any ambiguities or missing essentials (unshown power pins, missing decoupling, reverse-polarity protection, unclear labels).

Don't generate any KiCad files yet — ask me any clarifying questions needed to lock Design Checkpoint 1 (3U Eurorack HP width, ±12 V Doepfer power, control ergonomics/layout intent, Fab Preset jlcpcb-2layer-std, and Assembly Mode), then record the approved requirements in docs/design-checkpoints.md.
```

**Before moving on (Checkpoint 1):** Confirm the transcribed netlist matches your photo, answer the agent's questions on form factor, control layout intent, and **Assembly Mode** (`economic`, `standard`, or `bare-pcb`), and approve `docs/design-checkpoints.md`.

---

## Step 2: Source Parts & Extract Datasheet Specs

**Prompt:**
```text
Using the confirmed component list for <project>, source concrete MPNs and LCSC part numbers (Cxxxxx) for all populated parts.
- Prioritize basic and preferred Feeder Class parts with healthy Assembly Stock for SMT parts, and check Warehouse Stock for hand-soldered THT parts.
- Download datasheets into datasheets/ and run Spec Extraction for all ICs and critical semiconductors (op-amps, diodes, LEDs) so pinouts, absolute maximum ratings, and headroom limits are verified and automatically promoted to behavioral_datasheet Model Fidelity in SPICE.
- Present a summary BOM table for my approval before we simulate.
```

**Before moving on:** Review the proposed parts, confirm any `extended` **Feeder Class** parts are justified, and double-check IC pinouts/packages.

---

## Step 3: Verify the Analog Circuit in SPICE

**Prompt:**
```text
Before drawing the schematic, build a full-chain ngspice simulation in scripts/sim_<project>.py (and/or spice/) using the exact component values we just selected.
- Use make_tran_card(..., uic=False) by default (avoid .tran ... uic unless justified) and report Model Fidelity for every simulated component.
- Verify DC operating points, rail headroom/clipping, semiconductor AbsMax (peak reverse BJT V_EBO vs. transistor.vebo_max), op-amp C_L step overshoot at pot extremes (0%/100%), filter cutoffs, gain staging, transient settling, and cross-stage boundary invariants (stage_audit.py ASV-001..005).
- Flag any component values or stage boundaries that need adjustment.
```

**Before moving on:** Confirm the simulated DC bias, headroom, and transient response match your design intent. If you change any values, re-run the simulation until clean.

---

## Step 4: Author the Schematic & Run Inner-Loop Check (**Design Checkpoint 2**)

**Prompt:**
```text
Create a versioned schematic generator script scripts/gen_sch.py and generate <project>.kicad_sch.
- Include Doepfer power-entry protection, bulk + per-IC decoupling, power flags (PWR_FLAG value hidden by default), and key test points.
- Populate all BOM symbol properties (Value, Footprint, Description, Datasheet, MPN, LCSC, Feeder Class, and DNP flags).
- Run the schematic Inner-Loop Check (sch_check.py --strict), kicad (analyze_schematic.py) circuit review, analog-stage-verify (ASV-001..005 + quantitative headroom, BJT V_EBO/AbsMax, and op-amp C_L sign-off), and zoomed schematic Visual QA on the auto-generated stage crop PNGs (do not rely on full-sheet PDFs or full_sheet.png). Fix any errors and present the Checkpoint 2 evidence for my approval.
```

**Before moving on (Checkpoint 2):** Inspect the zoomed schematic crop PNGs for upright, non-overlapping labels, clean junction dots, zero ERC errors, and matching `analog-stage-verify` results. Record Checkpoint 2 sign-off in `docs/design-checkpoints.md`.

> **Context-window tip:** After **Checkpoint 2** approval, consider starting a fresh conversation pointed at `docs/design-checkpoints.md` (or running `/compact`) before entering front panel & PCB layout.

---

## Step 5: Preview Candidate Front Panels & Lock Mechanical Alignment (**Design Checkpoint 3a**)

**Prompt:**
```text
Design the 3U Eurorack mechanical layout and front panel for <project>.
- Generate 2–3 distinct candidate panel.json layouts and SVG previews (gen_panel.py --panel-spec <candidate.json> --svg-out <preview.svg>) exploring creative layouts (e.g., staggered columns, 2-wide/3-wide jack rows, signal-flow grouping, or slimline/custom knob_od_mm overrides) rather than defaulting to a rigid single centerline column.
- Include a rev field in panel.json for SILK-REV parity (auto-placed on B.SilkS for FR4 or F.SilkS bottom margin for Aluminum); gen_panel.py auto-emits rail- and edge-safe 1.5 mm F.SilkS control labels matching the SVG preview 1:1 (pass --no-control-labels to opt out).
- Enforce all hard physical invariants (Doepfer 3U envelope, M3 mounting slots, >= 9.0 mm rail keepouts, cutout/nut collisions, EU-007) while reporting knob/plug clearance rings and L/R edge overhang as advisory ergonomic notes.
- Pause and present the candidate SVGs for my selection before locking panel.json and Mechanical Anchors.
```

**Before moving on (Checkpoint 3a):** Compare the 2–3 candidate SVG previews, pick your preferred layout (or request tweaks to knob sizes/spacing/legends), and confirm the locked `panel.json` and **Mechanical Anchors** in `docs/design-checkpoints.md`.

---

## Step 6a: Approve Major-Component Floorplan & Full Placement (**Design Checkpoint 3b/3c**)

**Prompt:**
```text
Create a versioned pcbnew layout script scripts/layout_pcb.py for <project>.kicad_pcb from <project>.kicad_sch and the locked panel.json:
1. Checkpoint 3b (Floorplan preview): First run scripts/layout_pcb.py --preview placing only major components (Mechanical Anchors, ICs, bulky THT parts), Edge.Cuts, and RULE_AREA keepouts (skipping unplaced-passive Schematic Parity). Present 2D top/bottom renders for my floorplan approval.
2. Checkpoint 3c (Full placement): Only after I approve the floorplan, run scripts/layout_pcb.py to commit remaining SMD passives, tight per-IC ceramic decoupling caps (<= 1 uF within 3.0 mm of each IC power pin for DC-001), fiducials, board revision label, and non-overlapping footprint silkscreen (place_silkscreen_labels()). Run pcb_check.py --placement-only --strict (requiring 0 DRC errors, 0 DFM errors, 0 Schematic Parity errors, and 0 non-library board_warnings such as silk_overlap/silk_over_copper/courtyards_overlap while ignoring unrouted nets and sandbox library_warnings), run eurorack_lint.py (if Eurorack), and show the unrouted top/bottom placement renders via Visual QA before routing.
```

**Before moving on (Checkpoint 3b/3c):** Approve the major-component floorplan first, then review the full unrouted placement and record Checkpoint 3 sign-off in `docs/design-checkpoints.md`.

> **Context-window tip:** After **Checkpoint 3** approval, consider starting a fresh conversation pointed at `docs/design-checkpoints.md` (or running `/compact`) before PCB routing and **Design Review**.

---

## Step 6b: Route & Verify the PCB

**Prompt:**
```text
Create a versioned routing script scripts/route_pcb.py to route <project>.kicad_pcb:
- Clear prior unlocked tracks/vias/zones on re-run while preserving any locked hand-tuned tracks.
- Apply the jlcpcb-2layer-std Fab Preset rules (with wider power rail widths for +12V/-12V), route via pcb_router (PcbBuilder.route_nets() / pcb_router.py), emit VP-001- and fiducial-safe GND fanouts + B.Cu copper pour (with automatic isolated-island removal), and refill zones.
- Run the PCB Inner-Loop Check (pcb_check.py): DRC with Schematic Parity and zone refill, DFM lint (including DC-001, VP-001, and verified Mechanical Anchor courtyard advisories), 2D/3D renders, and targeted --ref / --zoom-ref Visual QA crops. Fix all DRC errors before reporting back.
```

**Before moving on:** Confirm zero DRC errors, clean **Schematic Parity**, and review the routed 2D/3D renders and zoomed crops.

---

## Optional Pre-Checkpoint 4: Silkscreen Polish & Custom Panel Artwork

Before **Design Checkpoint 4**, you can optionally run:
- **`kicad-silkscreen-markup`** for deep silkscreen polish, KiCad GUI `silk_layout.json` round-trip, `B.Fab` fabrication notes, and 3D mm-ruler previews.
- **`eurorack-brutalist-panel`** (paired with `gen_panel.py --blank-front --spec-md`) for Matte Black + ENIG Gold + White Silkscreen VectorCraft panel artwork, 40 px/mm SVG clearance auditing, and headless KiCad SVG import.

---

## Step 7: Run Full Design Review (**Design Checkpoint 4**)

**Prompt:**
```text
Run a full Design Review on <project>:
1. Re-verify full-chain SPICE against the final schematic values.
2. Run EMC, thermal, parasitic, and DFM analyses (applying <20 kHz 2-layer analog EMC rules where applicable).
3. Run the full Visual QA suite and produce the signed-off Pass/Fail/N/A checklist covering silkscreen polarity/pin-1 markers, pad clearances, and 3D mechanical fit.

List every finding by severity, propose fixes for any blockers or warnings, and pause for my Design Checkpoint 4 approval before running Fab Gate.
```

**Before moving on (Checkpoint 4):** Resolve all critical/blocking findings by editing the scripts in `scripts/`, regenerating, and re-running the affected checks. Record explicit Checkpoint 4 sign-off in `docs/design-checkpoints.md` before packaging for fabrication.

---

## Step 8: Generate Release Pack & Pass Fab Gate

**Prompt:**
```text
Now that Design Checkpoint 4 is approved, generate the JLCPCB release pack for <project> in <economic|standard|bare-pcb> Assembly Mode:
- Export Gerbers, Excellon drills, BOM, and CPL.
- Verify CPL rotation offsets, pin-1 orientations, and SILK-REV parity.
- Run the Fab Gate check (release_pack.py, passing --extra-catalog if using custom project Mechanical Anchors) and report the fab_ready verdict, any audited Mechanical Anchor advisories in fab-gate-report.md, and any remaining blockers.
```

**Before moving on:** Confirm `fab_ready` passes with zero blockers, then upload the zip/BOM/CPL to the fab house and inspect their online Gerber and 3D PCBA placement preview before ordering.

---

## Step 9: Create a Hardware Bring-Up Sheet

**Prompt:**
```text
Generate a concise bring-up and test checklist for <project> covering:
- Visual inspection checkpoints (polarity/orientation of diodes, electrolytics, ICs, power header).
- Unpowered rail-to-rail continuity checks (+12V, -12V, GND).
- Current-limited power-up and expected DC voltages and waveforms at each test point from our SPICE results.
- Calibration/trimming steps and final panel assembly.
```

---

## Tip: Making Design Changes Mid-Build

Whenever you modify a stage (swap an op-amp or diode, add a buffer, or rescale a pot/divider), use a follow-up prompt like:

```text
Update <change> in the versioned scripts under scripts/, regenerate <project>.kicad_sch / <project>.kicad_pcb, re-run analog-stage-verify for adjacent stage boundaries, and run the Inner-Loop Check (ERC/DRC + targeted Visual QA).
```
