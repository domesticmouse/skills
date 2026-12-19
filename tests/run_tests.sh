#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

KICAD_PYTHON="/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"

echo "==> Running ruff (py39 target on py39-compatible scripts)"
ruff check --target-version py39 \
  packs/hardware/skills/describe-schematic-pdf/scripts/render_schematic_tiles.py \
  packs/hardware/skills/eurorack-brutalist-panel/scripts/vc_panel_lib.py \
  packs/hardware/skills/eurorack-panel/scripts/generate_eurorack_panel.py \
  packs/hardware/skills/eurorack-panel/scripts/import_panel_svgs.py \
  packs/hardware/skills/extract-pdf-schematic/scripts/extract_schematic.py \
  packs/hardware/skills/kicad-pcbnew-layout/scripts/pcbnew_layout_template.py \
  packs/hardware/skills/kicad-schematic-layout/scripts/inspect_schematic_inputs.py \
  packs/hardware/skills/kicad-schematic-layout/scripts/sch_builder.py \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_annotator.py \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_layout.py

echo "==> Running ruff check & format --check on skill scripts and tests"
ruff check \
  skills/agy-brain-explorer/scripts \
  skills/crop-image/scripts \
  packs/asciinema/asciinema/scripts \
  packs/hardware/skills/describe-schematic-pdf/scripts \
  packs/hardware/skills/eurorack-brutalist-panel/scripts \
  packs/hardware/skills/eurorack-panel/scripts \
  packs/hardware/skills/extract-pdf-schematic/scripts \
  packs/hardware/skills/kicad-pcbnew-layout/scripts \
  packs/hardware/skills/kicad-schematic-layout/scripts \
  packs/hardware/skills/kicad-silkscreen-markup/scripts \
  tests
ruff format --check \
  skills/agy-brain-explorer/scripts/agy-brain-explorer.py \
  skills/crop-image/scripts/crop.py \
  packs/asciinema/asciinema/scripts/mark-cast.py \
  packs/hardware/skills/describe-schematic-pdf/scripts/render_schematic_tiles.py \
  packs/hardware/skills/eurorack-brutalist-panel/scripts/vc_panel_lib.py \
  packs/hardware/skills/eurorack-panel/scripts/audit_panel_svgs.py \
  packs/hardware/skills/eurorack-panel/scripts/generate_eurorack_panel.py \
  packs/hardware/skills/eurorack-panel/scripts/import_panel_svgs.py \
  packs/hardware/skills/extract-pdf-schematic/scripts/extract_schematic.py \
  packs/hardware/skills/kicad-pcbnew-layout/scripts/pcbnew_layout_template.py \
  packs/hardware/skills/kicad-schematic-layout/scripts/inspect_schematic_inputs.py \
  packs/hardware/skills/kicad-schematic-layout/scripts/sch_builder.py \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/render_silk_preview.py \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_annotator.py \
  packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_layout.py \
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

if command -v baml >/dev/null 2>&1; then
  echo "==> Running BAML fmt --check, check, and test on skill BAML projects"
  for baml_proj in \
    skills/rename-tab/scripts/rename_tab \
    skills/teach-code/scripts/sync_listing \
    packs/asciinema/asciinema/scripts/sanitize_cast \
    packs/asciinema/asciinema/scripts/trim_cast \
    packs/hardware/skills/describe-schematic-pdf/scripts/verify_circuit_md \
    packs/hardware/skills/skidl/scripts/jlcpcb_search \
    packs/hardware/skills/skidl/scripts/verify_schematic
  do
    echo "--> Checking $baml_proj"
    baml fmt --project-dir "$baml_proj" --check
    baml check --project-dir "$baml_proj"
    baml test --project-dir "$baml_proj" --all
  done
else
  echo "SKIP: baml CLI not found"
fi
