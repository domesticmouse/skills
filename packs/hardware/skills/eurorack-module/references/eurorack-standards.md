# 3U Eurorack Mechanical, Electrical & Panel Standards

## 1. Doepfer A-100 3U Panel & PCB Envelope

- **Panel height:** `128.5 mm` (exact 3U).
- **Rail keepout zones:** `≥9.0 mm` top (`y = 0.0..9.0 mm`) and bottom (`y = 119.5..128.5 mm`).
- **Control PCB max height:** `110.0 mm` (centered between rails with `≥9.25 mm` top/bottom margin).
- **Control PCB max width:** `panel_width_mm - 0.6 mm` (0.3 mm clearance per side to prevent adjacent module interference).
- **M3 mounting slots:** `3.2 mm × 5.5 mm` NPTH oval slots, `3.0 mm` from top and bottom edges (`y = 3.0 mm`, `y = 125.5 mm`).
  - `1–8 HP`: 2 slots (1 top, 1 bottom; `x = 7.5 mm`, or `panel_width_mm / 2` for `≤2 HP`).
  - `≥10 HP`: 4 slots (2 top, 2 bottom; `x_left = 7.5 mm`, `x_right = 7.5 + (hp - 3) * 5.08 mm`).

### HP Width Table (1 HP = 5.08 mm = 0.2")

| HP | Nominal Panel Width (mm) | Max PCB Width (mm) | M3 Slots |
| :--- | :---: | :---: | :---: |
| 2 | 9.80 | 9.20 | 2 |
| 4 | 20.00 | 19.40 | 2 |
| 6 | 30.00 | 29.40 | 2 |
| 8 | 40.30 | 39.70 | 2 |
| 10 | 50.50 | 49.90 | 4 |
| 12 | 60.60 | 60.00 | 4 |
| 14 | 70.80 | 70.20 | 4 |
| 16 | 80.90 | 80.30 | 4 |
| 18 | 91.30 | 90.70 | 4 |
| 20 | 101.30 | 100.70 | 4 |
| 24 | 121.62 | 121.02 | 4 |
| 28 | 141.90 | 141.30 | 4 |
| 32 | 162.26 | 161.66 | 4 |
| 42 | 213.00 | 212.40 | 4 |

For unlisted HP sizes: `panel_width_mm = round(hp * 5.08 - 0.30, 2)`.

---

## 2. Doepfer Power Header Pinout (`2x05` 10-pin & `2x08` 16-pin, 2.54 mm IDC)

Mounted on the rear (`B.Cu`) with a clearly legible `-12V` / `RED` silkscreen stripe indicator beside pins 1–2.

| Pins | Signal | Notes |
| :--- | :--- | :--- |
| 1, 2 | `-12V` | **RED stripe** — mark `-12V` / `RED` on silkscreen |
| 3, 4 | `GND` | Power & signal ground return |
| 5, 6 | `GND` | Power & signal ground return |
| 7, 8 | `GND` | Power & signal ground return |
| 9, 10 | `+12V` | Positive analog rail |
| 11, 12 | `+5V` | 16-pin only (optional) |
| 13, 14 | `CV` | 16-pin bus CV (optional) |
| 15, 16 | `GATE` | 16-pin bus Gate (optional) |

### Recommended Analog Protection & I/O Practices

- **Reverse-polarity protection:** Series Schottky diodes (e.g., `SS14`/`B5819W`) or P/N-channel MOSFETs on `+12V` and `-12V` inputs, or PTC resettable fuses + reverse clamp diodes.
- **Bulk decoupling:** `≥10 µF` (typically `10–47 µF`, `≥25 V`) electrolytic capacitors on both `+12V` and `-12V` rails near the power header, plus local `100 nF` ceramic bypass caps `<3.0 mm` from each IC supply pin.
- **Output short-circuit protection:** `~1 kΩ` (`470 Ω–2.2 kΩ`) series resistor on every audio/CV/gate output jack tip (`T`) so patch-cable shorts to GND or another output cannot damage op-amp outputs.
- **Control spacing (advisory ergonomic defaults):** `≥9.5 mm` advisory center-to-center pitch between adjacent 3.5 mm jacks (enabling 2-wide jack rows on 4 HP and 3-wide on 6 HP); catalog clearance defaults are `9.0 mm` for `WQP-PJ398SM` jacks and `12.0 mm` for `RD901F-40-00D` potentiometers (overridable per control in `panel.json` via `knob_od_mm`, typically `6–19 mm`).

---

## 3. Front Panel Materials: FR4 vs. Aluminum

| Property | FR4 Panel (`--material fr4`) | Aluminum Panel (`--material aluminum`) |
| :--- | :--- | :--- |
| Thickness | `1.6 mm` | `2.0 mm` |
| Copper layers | 2-layer (`F.Cu` / `B.Cu`) | Single-sided (`F.Cu` only; **zero `B.Cu`**) |
| Silkscreen | `F.SilkS` (and optional `B.SilkS`) | `F.SilkS` only (**zero `B.SilkS`**) |
| Mounting / Cutout holes | Default grounded `PTH GND` rings on jacks/pots/switches (tented `F.Mask`, exposed `B.Mask`); LEDs remain NPTH; `--no-gnd-pour` for plain NPTH | Strictly NPTH (**zero PTH**) |
| JLCPCB fabrication | Bare PCB (`--assembly bare-pcb`) | Aluminum PCB (`--assembly bare-pcb`, single-sided) |
