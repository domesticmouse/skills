# Hardware Design Agent Guide

## Project profile

- **Domain profile:** `{{PROFILE}}`
- **Default Fab Preset:** `{{FAB_PRESET}}`
- **Design script directory:** `{{SCRIPTS_DIR}}`{{KICAD_PYTHON_LINE}}

## Phase-to-skill routing

Consult the matching domain skill *before* authoring or modifying any hardware artifact:

| Phase / Task | Skill / Reference |
| :--- | :--- |
| **Pre-Checkpoint 1 (optional — Reference Ingestion):** extract upright schematic PDFs & rebuild-ready Markdown specs from PDF schematics or datasheets | `extract-pdf-schematic`, `describe-schematic-pdf` |
| Schematic authoring, edits, BOM fields, ERC **Inner-Loop Check** | `kicad-schematic-author` |
| PCB layout, routing, `pcbnew` edits, DFM/DRC **Inner-Loop Check** | `kicad-pcb-layout` |{{EURORACK_ROW}}
| **Pre-Checkpoint 4 (optional):** deep silkscreen polish, KiCad GUI `silk_layout.json` round-trip, `B.Fab` fab notes (`kicad-pcb-layout`'s `place_silkscreen_labels()` is the fast layout-time default) | `kicad-silkscreen-markup` |
| **Pre-Checkpoint 4 (optional):** Matte Black + ENIG front-panel artwork (`gen_panel.py --blank-front --spec-md` -> VectorCraft / `audit_panel_svgs.py` / `import_panel_svgs.py` -> `jlcpcb-release-pack --assembly bare-pcb`) | `eurorack-brutalist-panel` |
| Analog stage additions, buffer/filter changes, pot/divider rescaling, diode/op-amp swaps | `analog-stage-verify` |
| Rendered schematic and PCB inspection (**Visual QA**) | `kicad-visual-qa` |
| Pre-order Gerbers, Excellon drills, BOM/CPL, rotation checks, **Fab Gate** | `jlcpcb-release-pack` |
| Deep analysis, isolated SPICE, EMC/thermal/parasitics, sourcing/datasheets | `kicad-happy` (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`) |
| Canonical domain vocabulary | `GLOSSARY.md` (if present) |

## Staged workflow & Design Checkpoints

- **`/wayfinder` boundary:** Use `/wayfinder` strictly for upfront architectural or requirements fog ("plan, don't do") when a module concept, circuit topology, or UX is open-ended and needs multi-session decision-making to produce a locked spec. Once requirements are locked — or when starting from a concrete reference circuit — follow the deterministic staged hardware workflow below instead of routing build steps through `/wayfinder` tickets.
- **Pre-Checkpoint 1 — Reference Ingestion (optional):** When starting from a PDF schematic or datasheet, run `extract-pdf-schematic` (to crop/orient a clean vector sheet) and `describe-schematic-pdf` (to extract and verify a Markdown BOM/netlist spec) upstream of **Design Checkpoint** 1.
- **Four mandatory Design Checkpoints (behavioral enforcement only; no checkpoint hooks):** By default, pause at each **Design Checkpoint**, present verification evidence and rendered views, and wait for explicit human approval before advancing (unless the user provides an explicit opt-out such as *"run end-to-end without pausing"*):
  1. **Checkpoint 1 — Requirements & Architecture Lock** *(before schematic authoring / `gen_sch.py`)*: Lock circuit topology, power/rails, I/O specs, HP width (if Eurorack), control ergonomics/layout intent, and **Assembly Mode**.
  2. **Checkpoint 2 — Schematic & Analog Verification** *(before front panel / PCB layout)*: Present schematic ERC status (`sch_check.py --strict`), `kicad` (`analyze_schematic.py`) circuit review, `analog-stage-verify` (`stage_audit.py` `ASV-001..005` + full-chain `ngspice` quantitative headroom, BJT $V_{EBO}$/`AbsMax`, and op-amp $C_L$ overshoot sign-off with **Model Fidelity**), and zoomed schematic **Visual QA** crop PNGs.
  3. **Checkpoint 3 — Front Panel & Component Placement** *(before PCB routing / `route_pcb.py`)*:
     - **3a (Panel, when applicable):** Present 2–3 distinct candidate `panel.json` / SVG previews (`gen_panel.py --panel-spec <candidate.json> --svg-out <preview.svg>`) for human selection before locking `panel.json` and **Mechanical Anchors** (when exact coordinates were not supplied).
     - **3b (Major-component floorplan):** Run `{{SCRIPTS_DIR}}layout_pcb.py --preview` and present 2D top/bottom renders showing **Mechanical Anchors**, ICs, bulky THT parts, `Edge.Cuts`, and `RULE_AREA` keepouts for floorplan approval.
     - **3c (Full placement commit):** After approval, run `{{SCRIPTS_DIR}}layout_pcb.py` to commit remaining SMD passives, decoupling caps, and fiducials, run `pcb_check.py --placement-only --strict` (requiring `0` DRC errors, `0` DFM errors, `0` **Schematic Parity** errors, and `0` non-library `board_warnings` such as `silk_overlap`/`silk_over_copper`/`courtyards_overlap` while ignoring unrouted nets and sandbox `library_warnings`), run `eurorack_lint.py` (when Eurorack profile), and present the unrouted top/bottom full-placement renders via **Visual QA** before routing.
  4. **Checkpoint 4 — Routed PCB & Design Review** *(before **Fab Gate** / `release_pack.py`)*: Present routed 2D/3D PCB renders, DRC/DFM/**Schematic Parity** summary (`pcb_check.py`), and the full **Design Review** checklist. Only after explicit human approval run **Fab Gate** (`jlcpcb-release-pack` / `release_pack.py`).
     - **Pre-Checkpoint 4 optional passes:** Before locking **Checkpoint 4**, optionally run `kicad-silkscreen-markup` for deep silkscreen polish, KiCad GUI `silk_layout.json` round-trip, or `B.Fab` fab notes (keeping `kicad-pcb-layout`'s `place_silkscreen_labels()` as the fast layout-time default), and/or `eurorack-brutalist-panel` for Matte Black + ENIG panel artwork (`gen_panel.py --blank-front --spec-md` -> VectorCraft / `audit_panel_svgs.py` / `import_panel_svgs.py` -> `jlcpcb-release-pack --assembly bare-pcb`).
- **Checkpoint state file:** Track approved decisions, artifact/render paths, and sign-off status for Checkpoints 1–4 in `docs/design-checkpoints.md` (or `<board-dir>/design-checkpoints.md` for multi-board repos) so fresh sessions resume cleanly without prior chat history.
- **Context-window hygiene:** After **Checkpoint 2** approval (entering front panel / PCB placement) and after **Checkpoint 3** approval (entering PCB routing & **Design Review**), explicitly recommend starting a fresh conversation pointed at `docs/design-checkpoints.md` or running `/compact`.

## Script hygiene rules

- Store versioned project design scripts (`gen_sch.py`, `layout_pcb.py`, `route_pcb.py`, `sim_*.py`) in `{{SCRIPTS_DIR}}` rather than ephemeral scratch directories.
- Edit design scripts in place and regenerate KiCad artifacts rather than writing one-off patchers.
- Always modify `.kicad_pcb` files through `pcbnew` (`kicad-pcb-layout`) or by re-running the project layout/routing generator — never text-patch `.kicad_pcb` files directly.

## Engineering guardrails

- Re-check adjacent stage invariants with `analog-stage-verify` (`stage_audit.py` + full-chain `ngspice` bench) whenever a topology upgrade, buffer addition, or component rescaling changes stage boundaries.
- Follow the two-tier **Visual QA** cadence: fast render plus targeted `--ref` / `--zoom-ref` crops during **Inner-Loop Check**, and the full `kicad-visual-qa` suite plus signed-off Pass/Fail/N/A checklist at **Design Review** and **Fab Gate**.
{{PROJECT_NOTES_BLOCK}}
