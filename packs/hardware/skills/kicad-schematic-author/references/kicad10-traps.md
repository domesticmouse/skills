# KiCad 10 Schematic Reference Traps

Empirical pitfalls verified against `kicad-cli 10.0.x` and stock KiCad 10 symbol libraries.

## 1. Stock Symbol Library Pitfalls

- **`Device:Q_NPN_BEC` does not exist:** Stock BJT symbols live in `Transistor_BJT`, not `Device`. Use `Transistor_BJT:Q_NPN_BEC` (or concrete derived parts such as `Transistor_BJT:BC848` / `Transistor_BJT:BC858`, which extend `Q_NPN_BEC` / `Q_PNP_BEC`). Always inspect symbols live with `kicad_sch_builder.py inspect-symbol <Lib:Sym>` rather than guessing library prefixes.
- **`power:-12V` points UP at `angle=0`:** Both `power:+12V` and `power:-12V` have their arrow/bar pointing **UP** at `angle=0`. Place `power:+12V` at `angle=0` (pointing up) and rotate `power:-12V` to `angle=180` when hanging downward below a circuit. (`power:GND` points down at `angle=0` and up at `angle=180`.)

## 2. Format & Transform Pitfalls

- **`(justify center)` is rejected by KiCad 10:** KiCad 10 fails to load schematics (`rc=3`) if `(justify center)` appears inside `(effects ...)`. Centering is the default when horizontal justification is omitted; only emit `left`, `right`, `top`, or `bottom`.
- **Never combine `angle != 0` with `mirror`:** Use either pure rotation (`angle in {0, 90, 180, 270}, mirror=None`) or pure mirror (`angle=0, mirror in {"x", "y"}`) so pin transforms and text auto-unflip behavior remain unambiguous.

## 3. Sandbox `lib_symbol_issues` ERC Masking

- In restricted/sandboxed environments where `kicad-cli` cannot read KiCad's global `sym-lib-table` or `fp-lib-table`, `kicad-cli sch erc` emits `lib_symbol_issues` and `footprint_link_issues`.
- **`lib_symbol_issues` masks `lib_symbol_mismatch`:** When library tables are unresolved, KiCad skips comparing embedded `lib_symbols` against upstream library definitions, hiding `lib_symbol_mismatch` warnings.
- **Verification rule:** Confirm `0` electrical/wiring violations (`unconnected_wire_endpoint`, `label_dangling`, `pin_not_connected`, `power_pin_not_driven`, `multiple_net_names`) first; whenever `lib_symbol_issues > 0`, re-run `kicad-cli sch erc --severity-all` with resolved global/project library tables to verify `0` `lib_symbol_mismatch`.
