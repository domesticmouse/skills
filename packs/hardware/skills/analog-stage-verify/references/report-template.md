# Analog Stage Verification Sign-Off Template

Use this 5-section structure for every full-chain analog verification report (emitted by `spice_bench.py` into `analysis/analog_verify/report.md` or authored for **Design Review**).

---

## Headroom, $V_{CM}$ / $V_{ID}$, and Offset / Gain Checklist

Verify each item across all potentiometer/trimmer corners (`min`, `mid`, `max`) and worst-case supply rails:

- [ ] **Supply & rail drop:** Account for series reverse-polarity diodes or LDO dropout when computing effective $V_{CC+}$ / $V_{CC-}$ rails.
- [ ] **Op-amp output swing headroom:** Confirm peak output voltage stays inside the datasheet swing limit (non-RRO parts such as `TL074` lose `~1.5–2.0 V` per rail; `TL074H` loses `~0.2 V`).
- [ ] **Common-mode input range ($V_{CM}$):** Confirm every non-inverting stage stays within datasheet $V_{CM}$ under `hot` overdrive and `dc_hotplug` transients (check phase-reversal immunity).
- [ ] **Differential input voltage ($V_{ID}$):** On peak detectors, comparators, or open-loop stages, verify differential input voltage stays within datasheet $V_{ID}$ limits and check whether internal back-to-back input clamp diodes cause leakage.
- [ ] **Offset & gain interaction:** Check whether unbuffered potentiometers (e.g., offset or gain dividers) shift stage gain or create S-curved taper across `min` / `mid` / `max` wiper positions.
- [ ] **Input fault / clamp current:** Verify series protection resistors limit op-amp ESD clamp current to datasheet limits (typically `<= 10 mA`) under `hot` overdrive and `dc_hotplug` faults.
- [ ] **Overload recovery:** Confirm saturated stages recover cleanly without latch-up or excessive recovery delay.
- [ ] **Semiconductor `AbsMax` & BJT reverse $V_{EBO}$:** Across `quiet`/`nominal`/`hot` corners, verify peak reverse BJT base-emitter voltage ($V_{EBO}$) under rail-to-rail op-amp swing stays within extracted datasheet `transistor.vebo_max` (or add a local anti-parallel clamp diode).
- [ ] **Op-amp capacitive-load ($C_L$) step overshoot:** Verify op-amp transient step overshoot and phase stability at potentiometer wiper extremes (`0%` / `100%`) whenever shunt capacitance sits downstream of an op-amp output.
- [ ] **Model Fidelity:** Confirm non-ideal checks (high-Z leakage, rail clipping, overload recovery) are not evaluated solely with `ideal` models.

---

## 5-Section Report Template

```markdown
# Analog Verification Report — <Board / Signal Chain Name>

## 1. Stage-Boundary Audit Summary

| Rule | Severity | Net | Components | Summary / Exception Rationale |
|---|---|---|---|---|
| `ASV-001` | `info` / `warn` | `/NET` | `C1, R1` | $f_c$, $\tau$, $5\tau$ value and pass/exception justification |
| `ASV-002` | `warn` | `/NET` | `D7, D8` | Diode $I_R$ / $C_{jo}$ vs. node $Z_{DC}$ |
| `ASV-003` | `warn` | `/NET` | `RV4, R14` | Passive $Z_{out}$ vs. downstream $Z_{in}$ ratio |
| `ASV-004` | `warn` | `/NET` | `U1, RV1, C2` | Op-amp capacitive load ($C_L$) across pot extremes (`0%`/`100%`) |
| `ASV-005` | `info` | `/NET` | `Q1, U1` | BJT reverse $V_{EBO}$ clamp advisory vs. `transistor.vebo_max` |

## 2. Headroom, V_CM / V_ID, AbsMax / V_EBO, and C_L Budget

- **Rails:** `±12 V` nominal (`±11.7 V` after reverse-polarity protection).
- **Peak swing & headroom:** Stage-by-stage max swing vs. op-amp output swing limit.
- **$V_{CM}$ & $V_{ID}$:** Worst-case common-mode and differential voltages across all op-amp units.
- **Semiconductor `AbsMax` / BJT $V_{EBO}$:** Peak reverse $V_{EB}$ across `quiet`/`nominal`/`hot` corners vs. extracted `transistor.vebo_max`.
- **Op-amp $C_L$ step overshoot:** Transient overshoot / ringing at potentiometer wiper extremes (`0%` / `100%`).
- **Offset / gain corners:** Behavior across `min` / `mid` / `max` pot/trimmer corners.

## 3. Full-Chain Transient Results

| Case | Stimulus | Status | Key Measurements |
|---|---|---|---|
| `quiet` | `0 V` idle | `pass` | Idle DC offset, leakage drift, idle LED current |
| `nominal` | Typical signal/burst | `pass` | Gain, rectification symmetry, attack/release envelope |
| `hot` | Max overdrive | `pass` | Clipping onset, rail margin, clamp current |
| `dc_hotplug` | DC step + signal | `pass` | $5\tau$ settling time, thump amplitude |

## 4. Component Model Fidelity Table

| Ref | MPN / Part | Type | Model Fidelity | Source |
|---|---|---|---|---|
| `U1` | `TL074HIDR` | `opamp` | `behavioral_lookup` | `kicad-happy:spice_part_library` |
| `D1` | `1N4148W` | `diode` | `behavioral_lookup` | `analog-stage-verify:diode_table` |

**Model Fidelity Caveats:** List any `ideal`-model warnings and required upgrades via **Spec Extraction** or vendor macromodels.

## 5. Topology & Deviation Notes

- Document intentional omissions, IC-specific assumptions (for example, relying on `TL074H` overload recovery rather than an external clamp diode), or justified `ASV-001`..`ASV-005` exceptions.
```
