# Terminology

Canonical definitions for domain terms used by `analog-stage-verify`:

- **Model Fidelity**: The accuracy tier of a SPICE component model used in simulation (`vendor_macromodel`, `behavioral_datasheet`, `behavioral_lookup`, or `ideal`), reported on every simulated component so results are never misread as higher-fidelity than their underlying model.
- **Spec Extraction**: A schema-validated, provenance-tagged structured JSON record of a component's datasheet parameters (pinout, absolute maximum ratings, electrical/thermal characteristics, layout notes) bound to a specific variant and the source PDF's SHA-256 hash.
- **Design Review**: A comprehensive multi-domain sign-off pass that combines an **Inner-Loop Check** with full **Visual QA**, full-chain SPICE verification, and EMC, thermal, parasitic, and manufacturing analyses.
