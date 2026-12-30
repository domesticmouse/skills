---
name: analog-stage-verify
description: >-
  Verify cross-stage analog boundaries and run full-chain ngspice transient
  benches with explicit Model Fidelity. Use when adding or modifying analog
  stages, rescaling pots or dividers, swapping diodes or op-amps, or signing
  off analog headroom and settling behavior.
---

# Analog Stage Verification

Verify cross-stage analog boundary invariants statically in `<1 s`, then run versioned full-chain `ngspice` transient benches driven directly by live `.kicad_sch` component values with explicit **Model Fidelity** reporting. See [references/glossary.md](references/glossary.md) for canonical term definitions.

## Prerequisites (Always Check First)

Run these two checks on first load — **even when the user is only asking to transcribe, plan, or review**:
1. Check whether `docs/agents/hardware.md` exists (via `read_file`). If it is missing, **immediately read `../setup-hardware-skills/SKILL.md`, run `python3 ../setup-hardware-skills/scripts/probe_env.py --pretty`**, and initiate the interactive `/setup-hardware-skills` flow before proceeding with or locking **Design Checkpoint** 1 (allowing the user to explicitly defer setup for the current session).
2. Check your available `<skills>` list for the companion `kicad-happy` skills (`kicad`, `emc`, `spice`, `bom`, `jlcpcb`, `lcsc`, `pcbway`, `datasheets`). If any are missing, include `npx skills add aklofas/kicad-happy` in that same `Setup needed` callout.

## Workflow

### 1. Run Cross-Stage Static Checks (`stage_audit.py`)

Run `stage_audit.py` whenever you add or modify an analog stage, insert a buffer/filter, rescale pots or dividers, or swap diode/op-amp families:

```bash
python3 ./scripts/stage_audit.py <design.kicad_sch>
```

Optional flags: `--analysis-json <path>` (enrich with `kicad-happy`), `--max-settling-s 1.0`, `--high-z-ohms 100000`, `--min-load-ratio 10`, `--max-opamp-cload-nf 1.0`, `--strict`, `--json`.

Rules checked:
- **`ASV-001` (AC-coupling settling):** Reports $f_c$, $\tau$, and $5\tau$ (`info`) for every series-C / shunt-R stage boundary; warns when $5\tau > 1.0\text{ s}$.
- **`ASV-002` (High-Z node vs. diode leakage/capacitance):** Warns when a power Schottky or high-leakage diode ($I_R > 1\,\mu\text{A}$ or $C_{jo} > 20\text{ pF}$, e.g. `B5819W`, `SS14`, `1N5819`) sits on a signal node with $Z_{DC} \ge 100\text{ k}\Omega$, suggesting `1N4148W`, `BAV199`, or `BAT54`.
- **`ASV-003` (Inter-stage passive loading):** Warns when a passive divider, potentiometer wiper, or RC stage feeds a downstream stage with $Z_{\text{in}} < 10 \times Z_{\text{out}}$.
- **`ASV-004` (Op-amp capacitive load across pot extremes):** Warns when a low-Z op-amp output drives a shunt capacitor $\ge 1.0\text{ nF}$ (`--max-opamp-cload-nf`) directly or across a 3-pin pot wiper extreme (`0%`/`100%`) without a $\ge 47\,\Omega$ series isolation resistor.
- **`ASV-005` (BJT reverse $V_{EBO}$ clamp advisory):** Emits `info` when a BJT base is driven from an op-amp output or bipolar-rail stage without a local anti-parallel base-emitter clamp diode, citing v1.4 `transistor.vebo_max` when available (never fails `--strict`).

**Exit policy:** Exits `0` on `warn`/`info` by default (allowing justified sub-Hz or high-Z designs); exits non-zero on structural errors or `--strict`.

### 2. Author & Run a Versioned Full-Chain Bench (`spice_bench.py`)

Store project-specific full-chain benches in `scripts/sim_<chain>.py` (never ephemeral scratch) and import `./scripts/spice_bench.py` (via `kicad_hw.toolchain.add_skill_scripts("analog-stage-verify")`):

1. **Sync live schematic values:** Call `vals = spice_bench.load_sch_values("<design.kicad_sch>")` and read values via `vals.spice("R1")`, `vals.numeric("C1")`, `vals.mpn("U1")`. Missing or renamed refdes raise `KeyError` so benches cannot silently drift from the schematic.
2. **Resolve models with canonical Model Fidelity:** Call `spice_bench.resolve_part_model(ref, mpn, part_type, project_dir=...)`. The cascade checks:
   1. `<project>/spice/models/` (`vendor_macromodel` / `behavioral_datasheet`)
   2. `<project>/datasheets/extracted/` (**Spec Extraction** -> `behavioral_datasheet`)
   3. `kicad-happy` `spice_part_library.py` or `DIODE_MODEL_TABLE` (`behavioral_lookup`)
   4. Generic fallback (`ideal`)
3. **Validate Model Fidelity:** Call `spice_bench.validate_model_fidelity(models, non_ideal_checks=[...])`. Every active/nonlinear part must carry a canonical **Model Fidelity** tier (`vendor_macromodel`, `behavioral_datasheet`, `behavioral_lookup`, or `ideal`). If non-ideal checks (`high_z_leakage`, `rail_clipping`, `overload_recovery`) rely on `ideal`, `spice_bench.py` emits a `warn` — run `kicad-happy` `datasheets` (**Spec Extraction**) or add a vendor macromodel under `spice/models/` before **Design Review** sign-off.
4. **Run all 4 built-in stimuli & pot corners:** Use `stimulus_source_card(...)` and `pot_corners(total_ohms)` across:
   - `quiet`: `0 V` idle bias (DC offset, leakage drift, idle LED glow)
   - `nominal`: typical operating waveform/burst (gain, rectification, attack/release envelope)
   - `hot`: max expected input / overdrive (headroom, clipping onset, $V_{CM}$/$V_{ID}$ limits, clamp current)
   - `dc_hotplug`: DC step + signal (AC-coupling $5\tau$ settling and thump rejection)
5. **Emit `.tran` without `uic` by default:** Use `spice_bench.make_tran_card(tstep, tstop, tstart=None, tmax=None, uic=False)` so `ngspice` solves the DC operating point before stepping the transient. Avoid `.tran ... uic` unless explicitly simulating a cold start-up transient — `uic` frequently causes `Timestep too small` convergence failures on nonlinear op-amp clamps and series protection diodes (and `run_ngspice_case()` attaches a diagnostic warning if a failing/non-convergent deck uses `uic`).
6. **Execute & write outputs:** Call `run_ngspice_case(...)` and `write_bench_reports(...)` (which accepts either an `AuditReport` from `stage_audit.py` or a sequence of `AuditFinding` records). Outputs default to `analysis/analog_verify/` (`.cir`, `.log`, `report.json`, `report.md`). If `ngspice` is absent, cases degrade gracefully to `status: "skipped"` while `stage_audit.py` still runs.

### 3. Complete the 5-Section Sign-Off Report (Design Checkpoint 2)

At **Design Checkpoint** 2 (across `quiet`/`nominal`/`hot` corners), explicitly check and record quantitative results for:
1. **Semiconductor `AbsMax` compliance** — peak reverse BJT $V_{EBO}$ under rail-to-rail op-amp swing vs. extracted `transistor.vebo_max`.
2. **Op-amp capacitive-load ($C_L$) step overshoot / stability** at potentiometer wiper extremes (`0%` / `100%`).

Verify headroom, $V_{CM}$, $V_{ID}$, `AbsMax`/$V_{EBO}$, $C_L$ overshoot, offset/gain corners, and topology deviations against [`references/report-template.md`](references/report-template.md) before **Design Checkpoint** 2 and **Design Review** sign-off.

## Handoffs

- For isolated subcircuit AC/DC checks, Monte Carlo tolerance sweeps, PCB parasitic RC, or external PSpice/LTspice decks (`run_external_deck.py`), invoke `spice` (`kicad-happy`) with the project's `analyze_schematic.py` JSON or external `.cir` deck.
- When `validate_model_fidelity()` warns that a non-ideal check relies on an `ideal` model, invoke `datasheets` (`kicad-happy`) to run **Spec Extraction** for that MPN into `datasheets/extracted/`.
