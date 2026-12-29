# Terminology

Canonical definitions for domain terms used by `kicad-schematic-author`:

- **Feeder Class**: A PCB assembler's component inventory tier indicating setup-fee treatment: `basic` (standard loaded reels, no extra fee), `preferred` (preferred extended), `extended` (per-reel setup fee), or `unknown`.
- **Inner-Loop Check**: A fast, KiCad-native verification pass (structural/DFM lint, ERC, DRC with **Schematic Parity**, zone refill, board renders, and targeted **Visual QA**) run repeatedly during active schematic and PCB editing.
- **Visual QA**: Structured inspection of rendered schematic and PCB views against a Pass/Fail/N/A evidence checklist to catch geometric, silkscreen, and readability defects that electrical ERC and DRC miss.
- **Design Review**: A comprehensive multi-domain sign-off pass that combines an **Inner-Loop Check** with full **Visual QA**, full-chain SPICE verification, and EMC, thermal, parasitic, and manufacturing analyses.
- **Fab Gate**: A deterministic pre-fabrication sign-off aggregation (ERC, DRC, **Schematic Parity**, filled zones, **Fab Preset** DFM rules, Gerber/drill verification, CPL rotation verification, non-DNP BOM completeness, and **Visual QA** attestation) that yields a pass/fail `fab_ready` verdict and blocking list.
