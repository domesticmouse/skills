# Terminology

Canonical definitions for domain terms used by `eurorack-module`:

- **Mechanical Anchor**: The physical alignment reference point of a footprint (such as a potentiometer shaft or audio jack bushing center) used for panel-aligned placement, distinct from the footprint's electrical origin.
- **Inner-Loop Check**: A fast, KiCad-native verification pass (structural/DFM lint, ERC, DRC with **Schematic Parity**, zone refill, board renders, and targeted **Visual QA**) run repeatedly during active schematic and PCB editing.
- **Visual QA**: Structured inspection of rendered schematic and PCB views against a Pass/Fail/N/A evidence checklist to catch geometric, silkscreen, and readability defects that electrical ERC and DRC miss.
- **Fab Gate**: A deterministic pre-fabrication sign-off aggregation (ERC, DRC, **Schematic Parity**, filled zones, **Fab Preset** DFM rules, Gerber/drill verification, CPL rotation verification, non-DNP BOM completeness, and **Visual QA** attestation) that yields a pass/fail `fab_ready` verdict and blocking list.
