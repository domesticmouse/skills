#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

KICAD_PYTHON="/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"

echo "==> Running ruff (py39 target on py39-compatible scripts)"
ruff check --target-version py39 \
  packs/hardware/skills/analog-stage-verify/scripts \
  packs/hardware/skills/describe-schematic-pdf/scripts/render_schematic_tiles.py \
  packs/hardware/skills/describe-schematic-pdf/scripts/verify_circuit_md.py \
  packs/hardware/skills/eurorack-brutalist-panel/scripts/import_panel_svgs.py \
  packs/hardware/skills/eurorack-brutalist-panel/scripts/vc_panel_lib.py \
  packs/hardware/skills/eurorack-module/scripts \
  packs/hardware/skills/extract-pdf-schematic/scripts/extract_schematic.py \
  packs/hardware/skills/jlcpcb-release-pack/scripts \
  packs/hardware/skills/kicad-pcb-layout/scripts \
  packs/hardware/skills/kicad-schematic-author/scripts \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_annotator.py \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_layout.py \
  packs/hardware/skills/kicad-visual-qa/scripts \
  packs/hardware/skills/setup-hardware-skills/scripts/kicad_hw \
  packs/hardware/skills/setup-hardware-skills/scripts/probe_env.py \
  packs/hardware/skills/setup-hardware-skills/templates/hooks \
  tests

echo "==> Running ruff check & format --check on skill scripts and tests"
ruff check \
  skills/agy-brain-explorer/scripts \
  skills/crop-image/scripts \
  skills/rename-tab/scripts \
  skills/teach-code/scripts \
  packs/asciinema/asciinema/scripts \
  packs/hardware/skills/analog-stage-verify/scripts \
  packs/hardware/skills/describe-schematic-pdf/scripts \
  packs/hardware/skills/eurorack-brutalist-panel/scripts \
  packs/hardware/skills/eurorack-module/scripts \
  packs/hardware/skills/extract-pdf-schematic/scripts \
  packs/hardware/skills/jlcpcb-release-pack/scripts \
  packs/hardware/skills/kicad-pcb-layout/scripts \
  packs/hardware/skills/kicad-schematic-author/scripts \
  packs/hardware/skills/kicad-silkscreen-markup/scripts \
  packs/hardware/skills/kicad-visual-qa/scripts \
  packs/hardware/skills/setup-hardware-skills/scripts \
  packs/hardware/skills/setup-hardware-skills/templates/hooks \
  tests
ruff format --check \
  skills/agy-brain-explorer/scripts/agy-brain-explorer.py \
  skills/crop-image/scripts/crop.py \
  skills/rename-tab/scripts/rename_tab.py \
  skills/teach-code/scripts/sync_listing.py \
  packs/asciinema/asciinema/scripts/mark-cast.py \
  packs/asciinema/asciinema/scripts/sanitize-cast.py \
  packs/asciinema/asciinema/scripts/trim-cast.py \
  packs/hardware/skills/analog-stage-verify/scripts \
  packs/hardware/skills/describe-schematic-pdf/scripts/render_schematic_tiles.py \
  packs/hardware/skills/describe-schematic-pdf/scripts/verify_circuit_md.py \
  packs/hardware/skills/eurorack-brutalist-panel/scripts \
  packs/hardware/skills/eurorack-module/scripts \
  packs/hardware/skills/extract-pdf-schematic/scripts/extract_schematic.py \
  packs/hardware/skills/jlcpcb-release-pack/scripts \
  packs/hardware/skills/kicad-pcb-layout/scripts \
  packs/hardware/skills/kicad-schematic-author/scripts \
  packs/hardware/skills/kicad-silkscreen-markup/scripts \
  packs/hardware/skills/kicad-visual-qa/scripts \
  packs/hardware/skills/setup-hardware-skills/scripts \
  packs/hardware/skills/setup-hardware-skills/templates/hooks \
  tests

if [ -x "$KICAD_PYTHON" ]; then
  echo "==> Running KiCad Python unittest suite"
  "$KICAD_PYTHON" -m unittest discover -s tests -p "test_*.py" -v
else
  echo "SKIP: KiCad Python not found at $KICAD_PYTHON"
fi

if command -v uv >/dev/null 2>&1; then
  echo "==> Running Pillow/NumPy unittest suite via uv"
  uv run --with pillow --with numpy python3 -m unittest discover -s tests -p "test_*.py" -v
else
  echo "==> Running system Python unittest suite"
  python3 -m unittest discover -s tests -p "test_*.py" -v
fi
