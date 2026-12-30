# KiCad Hardware Design

A local-first hardware design domain covering KiCad schematic/PCB and front-panel authoring, electronic component sourcing, and electrical, visual, and manufacturing verification.

## Language

### KiCad / EDA

**Mechanical Anchor**:
The physical alignment reference point of a footprint (such as a potentiometer shaft or audio jack bushing center) used for panel-aligned placement, distinct from the footprint's electrical origin.
_Avoid_: Physical center, shaft coordinate, mount origin

**Schematic Parity**:
Exact agreement between the schematic's components, footprints, values, custom fields, and net connectivity and the corresponding PCB layout.
_Avoid_: Board sync state, netlist match

**Orphan Footprint**:
A footprint present on the PCB with no matching component in the schematic (for example, a mechanical mounting hole, fiducial, or leftover part after a schematic deletion).
_Avoid_: Unmatched footprint, dangling footprint

**Fab Preset**:
A named set of fabrication design rules and output formatting conventions tailored to a specific PCB manufacturer (such as JLCPCB 2-layer or PCBWay).
_Avoid_: Manufacturer profile, house rules

**Assembly Mode**:
The fabrication assembly strategy determining which footprints are fab-populated versus hand-soldered or unpopulated (`economic`, `standard`, or `bare-pcb`).
_Avoid_: PCBA tier, SMT mode, assembly profile

### Sourcing & Datasheets

**Feeder Class**:
A PCB assembler's component inventory tier indicating setup-fee treatment: `basic` (standard loaded reels, no extra fee), `preferred` (preferred extended), `extended` (per-reel setup fee), or `unknown`.
_Avoid_: Library type, SMT tier, base/expand

**Assembly Stock**:
Component quantity available specifically for automated PCB assembly at a fab house (such as JLCPCB SMT inventory), distinct from general distributor **Warehouse Stock**.
_Avoid_: Reel stock, PCBA inventory

**Warehouse Stock**:
Component quantity available for loose or reel purchase from a distributor (such as LCSC, DigiKey, or Mouser), distinct from fab-specific **Assembly Stock**.
_Avoid_: Catalog stock, distributor inventory

**Spec Extraction**:
A schema-validated, provenance-tagged structured JSON record of a component's datasheet parameters (pinout, absolute maximum ratings, electrical/thermal characteristics, layout notes) bound to a specific variant and the source PDF's SHA-256 hash.
_Avoid_: Parsed datasheet, PDF dump

### Verification

**Visual QA**:
Structured inspection of rendered schematic and PCB views against a Pass/Fail/N/A evidence checklist to catch geometric, silkscreen, and readability defects that electrical ERC and DRC miss.
_Avoid_: Render check, screenshot review, visual eyeball

**Inner-Loop Check**:
A fast, KiCad-native verification pass (structural/DFM lint, ERC, DRC with **Schematic Parity**, zone refill, board renders, and targeted **Visual QA**) run repeatedly during active schematic and PCB editing.
_Avoid_: Quick review, lint pass

**Design Checkpoint**:
A mandatory human-in-the-loop review boundary between hardware design phases where the agent presents verification evidence and rendered views and waits for explicit approval before advancing.
_Avoid_: Phase gate, review stop, signoff pause

**Design Review**:
A comprehensive multi-domain sign-off pass that combines an **Inner-Loop Check** with full **Visual QA**, full-chain SPICE verification, and EMC, thermal, parasitic, and manufacturing analyses.
_Avoid_: Full check, audit

**Fab Gate**:
A deterministic pre-fabrication sign-off aggregation (ERC, DRC, **Schematic Parity**, filled zones, **Fab Preset** DFM rules, Gerber/drill verification, CPL rotation verification, non-DNP BOM completeness, and **Visual QA** attestation) that yields a pass/fail `fab_ready` verdict and blocking list.
_Avoid_: Release check, manufacturing signoff

**Model Fidelity**:
The accuracy tier of a SPICE component model used in simulation (`vendor_macromodel`, `behavioral_datasheet`, `behavioral_lookup`, or `ideal`), reported on every simulated component so results are never misread as higher-fidelity than their underlying model.
_Avoid_: Model quality, SPICE tier
