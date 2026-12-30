---
name: setup-hardware-skills
description: Configure hardware skill routing, Fab Preset, script directory, and workflow hooks for this repo.
disable-model-invocation: true
---

# Setup Hardware Skills

Interactively configure this repository's hardware skill routing (`AGENTS.md` and `docs/agents/hardware.md`), default **Fab Preset**, design script directory, workflow hooks (`.agents/hooks.json`), and optional pure-analog Eurorack EMC suppression template (`.kicad-happy.json`). See [references/glossary.md](references/glossary.md) for canonical term definitions.

## 5-Step Interactive Flow

### Step 1: Explore (read-only)

Run the read-only environment probe to inspect KiCad design files, installed skills, local toolchain paths/versions, and existing config:

```bash
python3 ./scripts/probe_env.py --pretty
```

Report a concise summary of:
- Detected KiCad project/design files (`*.kicad_pro`, `*.kicad_sch`, `*.kicad_pcb`, single-board vs. multi-board layout).
- Installed hardware pack skills (10 domain skills + `setup-hardware-skills`, 11 total) and `kicad-happy` skills (8 skills). If `missing_kicad_happy` is non-empty, **prompt the user to install `aklofas/kicad-happy`** (`npx skills add aklofas/kicad-happy`) before continuing to Step 2 — offer to run the install command for them (or let them skip if they only want bare authoring skills for now).
- Toolchain status (`kicad-cli`, `KICAD_PYTHON`/`pcbnew`, `ngspice`, rasterizer) plus optional non-blocking advisories (`pdftotext`, `pypdf`, `jsonschema` under `advisories` for `datasheets` PDF extraction and v1.4 schema validation). If any tool is missing, **warn and continue** with its remediation hint — never abort setup over a missing optional binary.
- Existing `AGENTS.md`, `docs/agents/hardware.md`, `.agents/hooks.json`, `.gitignore` (and any missing recommended KiCad/hardware ignore patterns), `.kicad-happy.json`, `GLOSSARY.md`, and script directories.

### Step 2: Confirm Per-Repo Choices (one section at a time)

Confirm the 5 core choices (plus 1 conditional Eurorack choice), pre-filling from existing `docs/agents/hardware.md` / `.agents/hooks.json` / `.gitignore` on re-runs:

1. **Board domain profile:** `eurorack` (includes `eurorack-module` routing) or `general-kicad` (omits Eurorack row).
2. **Default Fab Preset:** `jlcpcb-2layer-std` (default), `jlcpcb-4layer-std`, `pcbway-2layer-std`, or a custom preset ID.
3. **Design script directory:** `scripts/` (default for single-board repos) or per-board `boards/<name>/scripts/` for multi-board repos.
4. **Workflow hooks (`.agents/hooks.json` & `.agents/hooks/`):** Enable (recommended) or disable the two deterministic hooks (`block_pcb_text_patch.py` and `visual_qa_gate.py`) seeded from `templates/hooks.json` and `templates/hooks/`.
5. **`.gitignore` seeding (default-on with opt-out):** Append any missing KiCad/hardware ignore patterns (`*.lck`, `*.kicad_prl`, `*-backups/`, `fp-info-cache`, `.history/`, `fab/`, `analysis/**/*.cir`, `analysis/**/*.log`) under `# KiCad / hardware build artifacts` while preserving all existing lines and comments.
6. **Conditional (only when `eurorack` + `kicad-happy` `emc` installed + no `.kicad-happy.json`):** Offer to seed `.kicad-happy.json` directly from `../eurorack-module/references/eurorack-analog-2l.kicad-happy.json` (pure-analog `<20 kHz` 2-layer modules only).

*(Release-time flags such as **Assembly Mode** stay CLI arguments on `jlcpcb-release-pack` rather than repo-wide defaults.)*

### Step 3: Preview Exact Diffs

Before writing any file, run the read-only preview CLI (writes zero files) to inspect exact unified diffs for `AGENTS.md`, `docs/agents/hardware.md`, `.agents/hooks.json` (plus `.agents/hooks/*.py` when hooks are enabled), `.gitignore` (via `merge_gitignore()`, unless `--no-gitignore`), and optional `.kicad-happy.json` (`--seed-emc`):

```bash
python3 ./scripts/probe_env.py --preview-setup \
  --profile <eurorack|general-kicad> --fab-preset <preset> --scripts-dir <dir> \
  [--disable-hooks] [--no-gitignore] [--seed-emc] [--pretty]
```

Wait for explicit user approval before proceeding to Step 4.

### Step 4: Write / Merge (idempotent & non-destructive)

Run the idempotent atomic apply CLI with the exact approved flags (internally using `merge_agents_md()`, `render_hardware_md()`, `merge_hooks_json()`, and `merge_gitignore()` — never touching `CLAUDE.md`, preserving `## Project notes`, unrelated hooks, and existing `.gitignore` lines):

```bash
python3 ./scripts/probe_env.py --apply-setup \
  --profile <eurorack|general-kicad> --fab-preset <preset> --scripts-dir <dir> \
  [--disable-hooks] [--no-gitignore] [--seed-emc] [--pretty]
```

### Step 5: Done

Report every written or updated path, summarize any remaining toolchain warnings, and note that `docs/agents/hardware.md` (including `## Project notes`) can be edited directly at any time or refreshed by re-running `/setup-hardware-skills`.
