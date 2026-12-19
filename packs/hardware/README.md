# Domesticmouse Hardware Plugin

An Antigravity plugin (and `skills.sh`-compatible skill pack) for electronic circuit design, schematic PDF extraction, SKiDL and KiCad 10 schematic/PCB layout, silkscreen markup, JLCPCB PCBA workflows, and 3U Eurorack front panels.

*Prerequisites: Several skills require KiCad 10; the PDF schematic skills require macOS; `eurorack-brutalist-panel` uses VectorCraft.*

## Installation

### Antigravity Plugin (Recommended)

Install as a single toggleable plugin bundle using the Antigravity CLI (`agy`):

```bash
git clone https://github.com/domesticmouse/skills.git
agy plugin install ./skills/packs/hardware
```

Enable, disable, or inspect it from the Antigravity UI (**Customizations**) or CLI (`agy plugin list`, `agy plugin enable|disable domesticmouse-hardware`). If you want `git pull` updates automatically, you can instead point `~/.gemini/config/plugins.json` at your local `packs` directory with `"include_only": ["hardware"]` (in that case Antigravity keys the plugin's enabled/disabled state on its directory name, `hardware`).

### Skills-Only (`skills.sh`)

Install all 8 skills without plugin-level toggling (requires Node.js / `npx`):

```bash
npx skills add domesticmouse/skills/packs/hardware
```

Or install a single skill:

```bash
npx skills add domesticmouse/skills/packs/hardware --skill <skill-name>
```

## Included Skills

- **[`describe-schematic-pdf`](skills/describe-schematic-pdf/SKILL.md):** Extract a rebuild-ready Markdown circuit specification—signal flow, panel I/O, functional blocks, BOM, and verified pin-to-pin netlist—from a vector schematic PDF. *(macOS)*
- **[`eurorack-brutalist-panel`](skills/eurorack-brutalist-panel/SKILL.md):** Design, audit, and KiCad-integrate Matte Black, ENIG Gold, and White Silkscreen 3U Eurorack front panels using VectorCraft.
- **[`eurorack-panel`](skills/eurorack-panel/SKILL.md):** Generate mated Doepfer A-100 3U Eurorack front panels in KiCad from a main circuit PCB, including mechanical offset compensation, mounting slots, SVG clearance checks, DRC, and JLCPCB Gerbers.
- **[`extract-pdf-schematic`](skills/extract-pdf-schematic/SKILL.md):** Extract a circuit schematic from a PDF manual page into a cropped, upright, lossless vector PDF with PNG preview. *(macOS)*
- **[`kicad-pcbnew-layout`](skills/kicad-pcbnew-layout/SKILL.md):** Programmatically place, route, and `GND`-copper-pour 2-layer KiCad 10 boards from `.net` netlists using KiCad's `pcbnew` Python API.
- **[`kicad-schematic-layout`](skills/kicad-schematic-layout/SKILL.md):** Generate clean, wired single-sheet A3 KiCad 10 schematics from a SKiDL circuit or `.net` netlist with ERC and BOM/netlist verification.
- **[`kicad-silkscreen-markup`](skills/kicad-silkscreen-markup/SKILL.md):** Apply collision-free Reference/Value silkscreen labels, polarity markers, fabrication notes, bidirectional KiCad layout syncing, and 3D silkscreen previews.
- **[`skidl`](skills/skidl/SKILL.md):** Design circuits in Python with SKiDL to produce KiCad netlists, hierarchical subcircuits, ERC checks, schematic verification, and JLCPCB/LCSC PCBA BOMs.

## Recommended Companion

Pair with [`aklofas/kicad-happy`](https://github.com/aklofas/kicad-happy) (`npx skills add aklofas/kicad-happy`) for schematic, PCB, and Gerber analysis and fabrication verification.

## License

Apache 2.0 — see the repository [LICENSE](../../LICENSE).
