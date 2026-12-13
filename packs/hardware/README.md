# Domesticmouse Hardware Plugin

An Antigravity plugin (and `skills.sh`-compatible skill pack) for electronic circuit design, schematic PDF extraction, SKiDL and KiCad 10 schematic/PCB layout, collision-free silkscreen markup, JLCPCB PCBA workflows, and 3U Eurorack front panels.

## Included Skills

- **[`describe-schematic-pdf`](skills/describe-schematic-pdf/SKILL.md):** Extract a rebuild-ready Markdown circuit specification (metadata, Mermaid signal flow, panel I/O, functional blocks, complete BOM, and verified pin-to-pin netlist) from a vector schematic PDF.
- **[`eurorack-brutalist-panel`](skills/eurorack-brutalist-panel/SKILL.md):** Design, generate, audit, and KiCad-integrate Matte Black + ENIG Gold (`F.Mask`) + White Silkscreen (`F.SilkS`) 3U Eurorack front panels using VectorCraft batch builders.
- **[`eurorack-panel`](skills/eurorack-panel/SKILL.md):** Design, inspect, and generate mated Doepfer A-100 3U Eurorack front panels in KiCad (`.kicad_pcb`) from a main circuit PCB, with `40 px/mm` SVG clearance auditing, headless SVG import, DRC checks, and JLCPCB Gerber exports.
- **[`extract-pdf-schematic`](skills/extract-pdf-schematic/SKILL.md):** Extract a circuit or schematic from a PDF manual page into a cropped, upright lossless vector PDF without footers or rasterization.
- **[`kicad-pcbnew-layout`](skills/kicad-pcbnew-layout/SKILL.md):** Programmatically generate, place, route, and `GND`-copper-pour 2-layer KiCad 10 boards (`.kicad_pcb`) from `.net` netlists using KiCad's `pcbnew` Python API.
- **[`kicad-schematic-layout`](skills/kicad-schematic-layout/SKILL.md):** Generate clean, wired single-sheet A3 KiCad 10 `.kicad_sch` schematics from a SKiDL circuit or Eeschema `.net` netlist with ERC and BOM/netlist equivalence verification.
- **[`kicad-silkscreen-markup`](skills/kicad-silkscreen-markup/SKILL.md):** Apply collision-free, locally tethered Reference/Value silkscreen pairs, `.Fab` body keepouts, `B.SilkS` callouts, declarative `silk_layout.json` syncing, and mm-ruler 3D silkscreen previews.
- **[`skidl`](skills/skidl/SKILL.md):** Circuit design in Python with SKiDL for generating KiCad netlists (`.net`), PCBs, XML BOMs, hierarchical subcircuits, ERC, KiCad 10 schematic verification, and JLCPCB/LCSC PCBA BOM CSVs.

## Recommended Companion Plugin

Pair this plugin with [`aklofas/kicad-happy`](https://github.com/aklofas/kicad-happy) for comprehensive KiCad schematic/PCB/Gerber analysis, footprint/symbol inspection, and fabrication verification.

## Installation

Install as a skill pack via `skills.sh`:

```bash
npx skills add domesticmouse/skills/packs/hardware
```

Or install as an Antigravity plugin from this repository's `packs/hardware` directory (e.g., copying or symlinking `packs/hardware` into `~/.gemini/config/plugins/domesticmouse-hardware`).

## License

Apache 2.0 — see the repository [LICENSE](../../LICENSE).
