#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

KICAD_PYTHON="/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"

echo "==> Running ruff (py39 target on py39-compatible scripts)"
ruff check --target-version py39 \
  packs/hardware/describe-schematic-pdf/scripts/render_schematic_tiles.py \
  packs/hardware/eurorack-brutalist-panel/scripts/vc_panel_lib.py \
  packs/hardware/eurorack-panel/scripts/import_panel_svgs.py \
  packs/hardware/extract-pdf-schematic/scripts/extract_schematic.py \
  packs/hardware/kicad-pcbnew-layout/scripts/pcbnew_layout_template.py \
  packs/hardware/kicad-schematic-layout/scripts/inspect_schematic_inputs.py \
  packs/hardware/kicad-schematic-layout/scripts/sch_builder.py \
  packs/hardware/kicad-silkscreen-markup/scripts/silk_annotator.py \
  packs/hardware/kicad-silkscreen-markup/scripts/silk_layout.py

echo "==> Running ruff check & format --check on hardware scripts and tests"
ruff check \
  packs/hardware/describe-schematic-pdf/scripts \
  packs/hardware/eurorack-brutalist-panel/scripts \
  packs/hardware/eurorack-panel/scripts \
  packs/hardware/extract-pdf-schematic/scripts \
  packs/hardware/kicad-pcbnew-layout/scripts \
  packs/hardware/kicad-schematic-layout/scripts \
  packs/hardware/kicad-silkscreen-markup/scripts \
  tests
ruff format --check \
  packs/hardware/describe-schematic-pdf/scripts/render_schematic_tiles.py \
  packs/hardware/eurorack-brutalist-panel/scripts/vc_panel_lib.py \
  packs/hardware/eurorack-panel/scripts/audit_panel_svgs.py \
  packs/hardware/eurorack-panel/scripts/import_panel_svgs.py \
  packs/hardware/extract-pdf-schematic/scripts/extract_schematic.py \
  packs/hardware/kicad-pcbnew-layout/scripts/pcbnew_layout_template.py \
  packs/hardware/kicad-schematic-layout/scripts/inspect_schematic_inputs.py \
  packs/hardware/kicad-schematic-layout/scripts/sch_builder.py \
  packs/hardware/kicad-silkscreen-markup/scripts/render_silk_preview.py \
  packs/hardware/kicad-silkscreen-markup/scripts/silk_annotator.py \
  packs/hardware/kicad-silkscreen-markup/scripts/silk_layout.py \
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
    packs/hardware/describe-schematic-pdf/scripts/verify_circuit_md \
    packs/hardware/skidl/scripts/jlcpcb_search \
    packs/hardware/skidl/scripts/verify_schematic
  do
    echo "--> Checking $baml_proj"
    baml fmt --project-dir "$baml_proj" --check
    baml check --project-dir "$baml_proj"
    baml test --project-dir "$baml_proj" --all
  done
else
  echo "SKIP: baml CLI not found"
fi
