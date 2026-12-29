---
name: kicad-schematic-author
description: >-
  Author or modify KiCad 10 schematics programmatically via Python scripts.
  Use when generating .kicad_sch files, extracting .kicad_sym pin coordinates,
  attaching LCSC/MPN/Feeder Class properties, or running schematic lint and
  ERC Inner-Loop Checks.
---

# KiCad 10 Schematic Authoring

Author and maintain single-sheet KiCad 10 `.kicad_sch` files via versioned Python generator scripts (typically `scripts/gen_sch.py`) using `kicad_sch_builder.py`, `sch_lint.py`, and `sch_check.py`. See [references/glossary.md](references/glossary.md) for canonical term definitions and [references/kicad10-traps.md](references/kicad10-traps.md) for KiCad 10 symbol, orientation, and ERC pitfalls.

## Prerequisites (Always Check First)

Run these two checks on first load — **even when the user is only asking to transcribe, plan, or review**:
1. Check whether `docs/agents/hardware.md` exists (via `read_file`). If it is missing, **immediately read `../setup-hardware-skills/SKILL.md`, run `python3 ../setup-hardware-skills/scripts/probe_env.py --pretty`**, and initiate the interactive `/setup-hardware-skills` flow before proceeding with or locking **Design Checkpoint** 1 (allowing the user to explicitly defer setup for the current session).
2. Check your available `<skills>` list for the companion `kicad-happy` skills (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`). If any are missing, include `npx skills add aklofas/kicad-happy` in that same `Setup needed` callout.

## Workflow

### 1. Inspect symbols dynamically (zero hardcoded pin tables)

Resolve pins, unit sub-symbols, body bounds, and `(extends)` inheritance live from `.kicad_sym` libraries (`sym-lib-table` → `KICAD_SYMBOL_DIR` → KiCad 10 OS default):

```bash
python3 ./scripts/kicad_sch_builder.py \
  inspect-symbol Amplifier_Operational:TL074
```

Pass `--project-dir <dir>` to include project-local libraries, or `--json` for structured output.

### 2. Source BOM metadata before generating

Every non-DNP component should carry a `PartSpec(footprint, mpn, manufacturer, lcsc, feeder_class, dnp)` where:
- `footprint` uses the full `Library:Footprint` form (e.g. `Resistor_SMD:R_0603_1608Metric`).
- `feeder_class` uses canonical **Feeder Class** values (`basic`, `preferred`, `extended`, `unknown`), emitted as hidden `JLCPCB_Class`.
- Multi-unit ICs automatically propagate `PartSpec` properties onto **every unit**.

**Handoff:** If `LCSC`, `MPN`, `Manufacturer`, or **Feeder Class** fields are missing, invoke `kicad-happy` `bom` / `lcsc` to source parts before locking `PartSpec` entries.

### 3. Author the generator script

Bootstrap `setup-hardware-skills/scripts` (which hosts `kicad_hw`, searching `KICAD_HW_SKILLS_DIRS`, repo-local, Antigravity plugin, and global skill roots), then load `kicad_sch_builder` via `kicad_hw.toolchain.add_skill_scripts("kicad-schematic-author")`:

```python
import os, sys
from pathlib import Path

_home = Path.home()
_roots = [
    Path(d).expanduser()
    for d in os.environ.get("KICAD_HW_SKILLS_DIRS", "").split(os.pathsep)
    if d.strip()
]
for _b in Path(__file__).resolve().parents:
    _roots.extend(
        (
            _b / ".agents/skills",
            _b / ".claude/skills",
            *sorted((_b / ".agents/plugins").glob("*/skills")),
        )
    )
_roots.extend(
    (
        _home / ".gemini/config/skills",
        *sorted((_home / ".gemini/config/plugins").glob("*/skills")),
        _home / ".agents/skills",
        _home / ".claude/skills",
    )
)
for _r in _roots:
    _p = _r / "setup-hardware-skills" / "scripts"
    if (_p / "kicad_hw").is_dir():
        sys.path.insert(0, str(_p))
        break

from kicad_hw.toolchain import add_skill_scripts

add_skill_scripts("kicad-schematic-author")
import kicad_sch_builder as ksb
```

Key authoring invariants:
- Place all symbol origins, wire endpoints, junctions, and net labels on the **1.27 mm (50 mil)** grid (`ksb.snap_grid`).
- Wire directly to `placed.pin("1")` / `placed.pin("+")` — `pin_world()` applies the canonical KiCad Y-inverted transform for all rotations and `mirror="x"|"y"`.
- Rely on orientation-aware default `Reference`/`Value` placement (vertical passives stacked right; horizontal passives and multi-unit ICs centered above/below; power symbols hidden `Reference` + pin-away `Value`), overriding with `label_side` or `ref_offset`/`val_offset` only when needed.
- Place `power:PWR_FLAG` on every externally driven power rail (`+12V`, `-12V`, `+5V`, `GND`) to satisfy KiCad ERC.
- `SchematicBuilder.write(path, strict_bom=..., scaffold_pro=...)` automatically runs `sch_lint.py` before writing and blocks on hard errors.

### 4. Run the schematic Inner-Loop Check

Run generator execution, static lint, `kicad-cli` ERC (JSON), full-sheet PDF export, and automatic zoomed crop PNG generation in one command (pass `--no-crops` only when skipping crop rasterization):

```bash
python3 ./scripts/sch_check.py \
  <board>.kicad_sch --run scripts/gen_sch.py [--strict] [--strict-bom] [--svg] [--no-crops]
```

Hard lint errors (exit non-zero):
- `WIRE_THROUGH_PIN` — wire segment interior crosses a placed pin.
- `OFF_GRID` — coordinate off the 1.27 mm grid.
- `MISSING_LIB_SYMBOL` — undefined `lib_id` in `lib_symbols`.
- `DUPLICATE_REF` — duplicate reference + unit pair.
- `BAD_FOOTPRINT` — non-empty `Footprint` missing `Library:` prefix.

Warnings (non-fatal; `--strict-bom` promotes `MISSING_BOM` to error):
- `WIRE_OVER_BODY`, `LABEL_OVERLAP`, and `MISSING_BOM`.

Inspect the printed zoomed crop PNGs (`/tmp/kicad-sch-check/<stem>/crops/*.png`) with `read_file` after each edit to confirm label legibility and satisfy the **Visual QA** gate — full-sheet PDFs and `full_sheet.png` never satisfy label-legibility **Visual QA** sign-off.

### 5. Design Checkpoint 2 (Exit) & downstream handoffs

- **After adding/modifying analog stages or rescaling values:** Invoke `analog-stage-verify` on the updated `.kicad_sch` to verify cross-stage settling, high-Z leakage, and headroom.
- **Design Checkpoint 2 — Schematic & Analog Verification (mandatory pause unless explicitly opted out):** Before advancing to front panel or PCB layout, present ERC status (`sch_check.py`), `analog-stage-verify` (cross-stage checks + full-chain `ngspice` results with **Model Fidelity**), and zoomed schematic **Visual QA** crop PNGs, then wait for explicit human approval. Record sign-off and artifact paths in `docs/design-checkpoints.md`, and recommend starting a fresh conversation (pointing at `docs/design-checkpoints.md`) or running `/compact` before entering panel/PCB layout.
- **At Design Review or Fab Gate:** Invoke `kicad-visual-qa` on `<board>.kicad_sch` for zoomed stage/IC crops and complete the 6-item schematic **Visual QA** checklist.
