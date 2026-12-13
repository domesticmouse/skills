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

### Antigravity Plugin (Recommended)

Install as a single toggleable plugin bundle using the Antigravity CLI (`agy`):

```bash
git clone https://github.com/domesticmouse/skills.git
agy plugin install ./skills/packs/hardware
```

Manage it from the Antigravity UI (**Customizations**) or CLI:

```bash
agy plugin list
agy plugin disable domesticmouse-hardware
agy plugin enable domesticmouse-hardware
```

To live-link a local checkout so `git pull` updates the plugin automatically, add an entry to `~/.gemini/config/plugins.json` (or `.agents/plugins.json` in a workspace):

```json
{
  "entries": [
    {
      "path": "~/path/to/skills/packs",
      "include_only": ["hardware"]
    }
  ]
}
```

### Skills-Only (`skills.sh`)

To install just the 8 skills without plugin-level toggling:

```bash
npx skills add domesticmouse/skills/packs/hardware
```

## License

Apache 2.0 — see the repository [LICENSE](../../LICENSE).
