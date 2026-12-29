# Terminology

Canonical definitions for domain terms used by `jlcpcb-release-pack`:

- **Fab Gate**: A deterministic pre-fabrication sign-off aggregation (ERC, DRC, **Schematic Parity**, filled zones, **Fab Preset** DFM rules, Gerber/drill verification, CPL rotation verification, non-DNP BOM completeness, and **Visual QA** attestation) that yields a pass/fail `fab_ready` verdict and blocking list.
- **Fab Preset**: A named set of fabrication design rules and output formatting conventions tailored to a specific PCB manufacturer (such as JLCPCB 2-layer or PCBWay).
- **Assembly Mode**: The fabrication assembly strategy determining which footprints are fab-populated versus hand-soldered or unpopulated (`economic`, `standard`, or `bare-pcb`).
- **Feeder Class**: A PCB assembler's component inventory tier indicating setup-fee treatment: `basic` (standard loaded reels, no extra fee), `preferred` (preferred extended), `extended` (per-reel setup fee), or `unknown`.
- **Assembly Stock**: Component quantity available specifically for automated PCB assembly at a fab house (such as JLCPCB SMT inventory), distinct from general distributor **Warehouse Stock**.
- **Schematic Parity**: Exact agreement between the schematic's components, footprints, values, custom fields, and net connectivity and the corresponding PCB layout.
- **Visual QA**: Structured inspection of rendered schematic and PCB views against a Pass/Fail/N/A evidence checklist to catch geometric, silkscreen, and readability defects that electrical ERC and DRC miss.
