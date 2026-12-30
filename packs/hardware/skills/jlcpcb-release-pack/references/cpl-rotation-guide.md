# CPL Rotation Guide (`cpl-rotations.json` & `JLCPCB_Rotation_Offset`)

JLCPCB's component tape-and-reel zero-degree reference often differs from KiCad 10's standard footprint library orientation (for example, KiCad `SOIC-*` puts Pin 1 at top-left while JLCPCB expects Pin 1 at bottom-left, requiring a `+270°` offset).

`scripts/cpl_rotations.py` resolves every assembled component's rotation offset using a deterministic **3-tier precedence** and emits a per-part rotation audit table in `fab-gate-report.md`.

## 3-Tier Precedence (Highest to Lowest)

1. **Tier 1a — Footprint/Symbol Property (`JLCPCB_Rotation_Offset`):**
   Attach a hidden property `JLCPCB_Rotation_Offset` (degrees, e.g., `"270"`, `"180"`, `"90"`, `"0"`) directly on the schematic symbol (synced to the PCB via **Schematic Parity**) or PCB footprint. Use this when a single instance has a non-standard part orientation.
2. **Tier 1b–1d — Project `cpl-rotations.json` (beside `<board>.kicad_pcb` or `--overrides`):**
   Resolved in order: `by_reference` > `by_mpn` > `by_lcsc`.
3. **Tier 2 — Built-in KiCad 10 Package Regex Table:**
   Covers standard KiCad 10 footprints automatically:
   - `SOIC-*`, `TSSOP-*`, `SSOP-*`, `MSOP-*`, `QFN-*`, `DFN-*`, `LQFP-*`: `+270°`
   - `SOT-23*`, `SOT-223*`, `SOT-323*`, `SOD-123*`, `SOD-323*`, `SMA`/`SMB`/`SMC`, polarized SMD caps (`CP_Elec_*`, `CP_EIA-*`), SMD LEDs (`LED_0603*`, `LED_0805*`): `+180°`
   - Standard symmetric 2-pin SMD chip passives (`R_0603*`, `C_0603*`, `L_0805*`, etc.): `0°`
4. **Tier 3 — `UNVERIFIED_ROTATION` Flag:**
   Any unmatched polarized or multi-pin (`≥3` pins) assembled part is flagged `UNVERIFIED_ROTATION` (warning by default; hard-fail under `--strict`). Verify its Pin 1 / cathode orientation in JLCPCB's 3D placement preview (`--allow-draft`) and record the verified offset in `cpl-rotations.json` or `JLCPCB_Rotation_Offset`.

## Copper-Side Formula (`F.Cu` vs. `B.Cu`)

- **Top (`F.Cu` / `top`):** `jlc_rot = (kicad_rot + offset_deg) % 360`
- **Bottom (`B.Cu` / `bottom`):** `jlc_rot = (180 - kicad_rot + offset_deg) % 360`

## `cpl-rotations.json` Schema Example

Place `cpl-rotations.json` next to `<board>.kicad_pcb` (auto-discovered by `release_pack.py`) or pass `--overrides <path>`:

```json
{
  "by_reference": {
    "U3": 90
  },
  "by_mpn": {
    "LM13700M/NOPB": 270
  },
  "by_lcsc": {
    "C6962": 270,
    "C8598": 180
  }
}
```

## Verifying New Parts with Draft Preview

1. Run `release_pack.py <board.kicad_pcb> --allow-draft` to generate `DRAFT-<board>-gerbers.zip`, `DRAFT-<board>-jlc-bom.csv`, and `DRAFT-<board>-jlc-cpl.csv`.
2. Upload the `DRAFT-` files to JLCPCB's online 3D assembly previewer and inspect Pin 1 / cathode alignment on any `UNVERIFIED_ROTATION` parts.
3. Add the verified offsets to `cpl-rotations.json` (by `MPN` or `LCSC` so reuse is automatic) or `JLCPCB_Rotation_Offset`.
4. Re-run `release_pack.py <board.kicad_pcb> --strict --visual-qa-passed` to produce the clean drag-and-drop release bundle.
