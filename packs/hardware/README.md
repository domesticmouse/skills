# Domesticmouse Hardware Plugin

An Antigravity plugin (and `skills.sh`-compatible skill pack) for KiCad 10 native hardware development: repo bootstrapping, PDF schematic ingestion, programmatic schematic authoring, `ngspice` analog verification, 2-layer PCB layout, silkscreen polish, visual QA, 3U Eurorack modules and brutalist front panel artwork, and fail-closed JLCPCB release packs.

*Prerequisites vary by skill — see the [Prerequisite Matrix](#prerequisite-matrix) below.*

## Installation

### Antigravity Plugin (Recommended)

Install as a single toggleable plugin bundle using the Antigravity CLI (`agy`):

```bash
git clone https://github.com/domesticmouse/skills.git
agy plugin install ./skills/packs/hardware
```

Enable, disable, or inspect it from the Antigravity UI (**Customizations**) or CLI (`agy plugin list`, `agy plugin enable|disable domesticmouse-hardware`). If you want `git pull` updates automatically, you can instead point `~/.gemini/config/plugins.json` at your local `packs` directory with `"include_only": ["hardware"]` (in that case Antigravity keys the plugin's enabled/disabled state on its directory name, `hardware`).

### Skills-Only (`skills.sh`)

Install all 11 skills without plugin-level toggling (requires Node.js / `npx`):

```bash
npx skills add domesticmouse/skills/packs/hardware
```

Or install a single skill:

```bash
npx skills add domesticmouse/skills/packs/hardware --skill <skill-name>
```

### Recommended Companion

Pair with [`aklofas/kicad-happy`](https://github.com/aklofas/kicad-happy) (external companion, never vendored) for schematic, PCB, EMC, thermal, and Gerber analysis and fabrication verification:

```bash
npx skills add aklofas/kicad-happy
```

## Getting Started

Run `/setup-hardware-skills` as your first step in any target hardware repository. It probes your local toolchain (KiCad 10, `ngspice`, `aklofas/kicad-happy`), scaffolds `docs/agents/hardware.md`, wires the `AGENTS.md` pointer, installs repo-scoped safety hooks (`.agents/hooks.json`), and sets up `.kicad-happy.json` and `.gitignore`.

For end-to-end build workflows, see:

- **[Circuit Build Tutorial](skills/setup-hardware-skills/references/circuit-build-tutorial.md)** — walkthrough of the 11-skill KiCad-native workflow from concept or PDF reference to fabrication release.
- **[Circuit Build Checklist](skills/setup-hardware-skills/references/circuit-build-checklist.md)** — checkpoint-by-checkpoint sign-off list covering schematic, analog simulation, PCB layout, visual QA, and Fab Gate.

## Included Skills (11)

- **[`setup-hardware-skills`](skills/setup-hardware-skills/SKILL.md):** Bootstrap a target hardware repository, probe the local KiCad 10 / `ngspice` / companion toolchain, host the shared `kicad_hw` library, and seed repo hooks and routing docs.
- **[`extract-pdf-schematic`](skills/extract-pdf-schematic/SKILL.md):** Extract a circuit schematic from a PDF manual page into a cropped, upright, lossless vector PDF with PNG preview. *(macOS)*
- **[`describe-schematic-pdf`](skills/describe-schematic-pdf/SKILL.md):** Tile a vector schematic PDF and produce a rebuild-ready Markdown circuit specification—signal flow, panel I/O, functional blocks, BOM, and verified pin-to-pin netlist. *(macOS)*
- **[`kicad-schematic-author`](skills/kicad-schematic-author/SKILL.md):** Author or modify KiCad 10 `.kicad_sch` files programmatically in Python, flatten symbol pin coordinates, attach LCSC/MPN/Feeder Class properties, and run schematic lint and ERC.
- **[`analog-stage-verify`](skills/analog-stage-verify/SKILL.md):** Audit cross-stage analog boundaries and run full-chain `ngspice` transient benches with explicit Model Fidelity before committing to PCB layout.
- **[`eurorack-module`](skills/eurorack-module/SKILL.md):** Design 3U Doepfer A-100 Eurorack modules and FR4/aluminum front panels with Mechanical Anchor placement, panel-first or PCB-first `gen_panel.py`, `panel_svg_spec.md` export, and 3U rail clearance linting.
- **[`kicad-pcb-layout`](skills/kicad-pcb-layout/SKILL.md):** Programmatically place, octilinear-route, GND-void-stitch, and DFM-lint 2-layer KiCad 10 PCBs via `pcbnew` with Schematic Parity and DRC checks.
- **[`kicad-silkscreen-markup`](skills/kicad-silkscreen-markup/SKILL.md):** Apply collision-free Reference/Value silkscreen labels, polarity markers, `B.Fab` fabrication notes, bidirectional `silk_layout.json` KiCad GUI syncing, and 3D mm-ruler silkscreen previews.
- **[`eurorack-brutalist-panel`](skills/eurorack-brutalist-panel/SKILL.md):** Design, clearance-audit (40 px/mm), and headless-import Matte Black, ENIG Gold, and White Silkscreen 3U Eurorack front panel artwork using VectorCraft.
- **[`kicad-visual-qa`](skills/kicad-visual-qa/SKILL.md):** Render and visually inspect KiCad schematics and PCBs via zoomed crops and 2D/3D views for inner-loop checks, Design Review, and Fab Gate sign-off.
- **[`jlcpcb-release-pack`](skills/jlcpcb-release-pack/SKILL.md):** Export, rotation-check, and package JLCPCB fabrication and assembly releases (`economic`, `standard`, or `bare-pcb`) through a fail-closed Fab Gate.

## Prerequisite Matrix

| Skill | KiCad 10 | `ngspice` | macOS | VectorCraft | `aklofas/kicad-happy` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `setup-hardware-skills` | Recommended | Optional | — | — | Recommended |
| `extract-pdf-schematic` | — | — | Required | — | — |
| `describe-schematic-pdf` | — | — | Required | — | — |
| `kicad-schematic-author` | Required | — | — | — | Recommended |
| `analog-stage-verify` | Optional | Required | — | — | Optional |
| `eurorack-module` | Required (PCB mode) | — | — | — | Optional |
| `kicad-pcb-layout` | Required | — | — | — | Recommended |
| `kicad-silkscreen-markup` | Required | — | — | — | — |
| `eurorack-brutalist-panel` | Required (import) | — | — | Required | — |
| `kicad-visual-qa` | Required | — | — | — | — |
| `jlcpcb-release-pack` | Required | — | — | — | Recommended |

## Retired Skills

Retired legacy hardware skills from v0.1.0 have been archived in [`../../retired/`](../../retired/) and are excluded from installs.

## License

Apache 2.0 — see the repository [LICENSE](../../LICENSE).
