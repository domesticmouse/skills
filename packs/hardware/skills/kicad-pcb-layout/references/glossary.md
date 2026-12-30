# Terminology

Canonical definitions for domain terms used by `kicad-pcb-layout`:

- **Schematic Parity**: Exact agreement between the schematic's components, footprints, values, custom fields, and net connectivity and the corresponding PCB layout.
- **Orphan Footprint**: A footprint present on the PCB with no matching component in the schematic (for example, a mechanical mounting hole, fiducial, or leftover part after a schematic deletion).
- **Fab Preset**: A named set of fabrication design rules and output formatting conventions tailored to a specific PCB manufacturer (such as JLCPCB 2-layer or PCBWay).
- **Mechanical Anchor**: The physical alignment reference point of a footprint (such as a potentiometer shaft or audio jack bushing center) used for panel-aligned placement, distinct from the footprint's electrical origin.
- **Inner-Loop Check**: A fast, KiCad-native verification pass (structural/DFM lint, ERC, DRC with **Schematic Parity**, zone refill, board renders, and targeted **Visual QA**) run repeatedly during active schematic and PCB editing.
- **Visual QA**: Structured inspection of rendered schematic and PCB views against a Pass/Fail/N/A evidence checklist to catch geometric, silkscreen, and readability defects that electrical ERC and DRC miss.
- **Design Review**: A comprehensive multi-domain sign-off pass that combines an **Inner-Loop Check** with full **Visual QA**, full-chain SPICE verification, and EMC, thermal, parasitic, and manufacturing analyses.
- **Fab Gate**: A deterministic pre-fabrication sign-off aggregation (ERC, DRC, **Schematic Parity**, filled zones, **Fab Preset** DFM rules, Gerber/drill verification, CPL rotation verification, non-DNP BOM completeness, and **Visual QA** attestation) that yields a pass/fail `fab_ready` verdict and blocking list.
