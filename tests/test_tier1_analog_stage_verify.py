"""Tier 1 pure-Python unit tests for the analog-stage-verify skill.

Zero external binaries required (<2 s). Covers:
- stage_audit.py: ASV-001 (AC-coupling settling), ASV-002 (high-Z diode leakage/capacitance),
  ASV-003 (inter-stage passive loading), exit codes (0 by default, non-zero on --strict or
  structural errors), and engineering value parsing.
- spice_bench.py: load_sch_values() live parsing + loud KeyError on missing/renamed refdes,
  curated diode/LED table, kicad-happy model cascade reuse, canonical Model Fidelity
  validation + warning on ideal model for non-ideal checks, 4 built-in stimuli, pot corner
  sweeps, ngspice-absent graceful skip, and 5-section Markdown report generation.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TESTS_DIR.parent
_SKILLS_ROOT = _REPO_ROOT / "packs" / "hardware" / "skills"
_AGENTS_LIB = str(_SKILLS_ROOT / "setup-hardware-skills" / "scripts")
_ASV_SCRIPTS = str(_SKILLS_ROOT / "analog-stage-verify" / "scripts")

for _p in (_AGENTS_LIB, _ASV_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _make_netlist(
    components: list[dict], nets: dict[str, list[tuple[str, str, str, str]]]
):
    """Build a synthetic kicad_hw.netlist.Netlist for fast Tier 1 testing."""
    from kicad_hw.netlist import ComponentRecord, Netlist, NetPin, NetRecord

    comp_map: dict[str, ComponentRecord] = {}
    for c in components:
        comp_map[c["ref"]] = ComponentRecord(
            ref=c["ref"],
            value=c.get("value", ""),
            footprint=c.get("footprint", ""),
            lib=c.get("lib", ""),
            part=c.get("part", ""),
            dnp=c.get("dnp", False),
            properties=dict(c.get("properties", {})),
            pins={},
        )

    net_map: dict[str, NetRecord] = {}
    for idx, (nname, nodes) in enumerate(nets.items(), start=1):
        pin_objs = []
        for ref, pin, pinfunc, pintype in nodes:
            pin_objs.append(
                NetPin(ref=ref, pin=pin, pinfunction=pinfunc, pintype=pintype)
            )
            if ref in comp_map:
                comp_map[ref].pins[pin] = nname
        net_map[nname] = NetRecord(code=str(idx), name=nname, nodes=pin_objs)

    return Netlist(components=comp_map, nets=net_map)


SYNTHETIC_SCH = """\
(kicad_sch
  (version 20250114)
  (generator "test")
  (uuid "00000000-0000-0000-0000-000000000001")
  (symbol
    (lib_id "Device:R")
    (at 100 100 0)
    (unit 1)
    (uuid "00000000-0000-0000-0000-000000000010")
    (property "Reference" "R1" (at 100 100 0))
    (property "Value" "1M" (at 100 102 0))
    (property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 100 104 0))
    (property "MPN" "0603WAF1004T5E" (at 100 106 0))
  )
  (symbol
    (lib_id "Device:C")
    (at 110 100 0)
    (unit 1)
    (uuid "00000000-0000-0000-0000-000000000011")
    (property "Reference" "C1" (at 110 100 0))
    (property "Value" "4.7uF" (at 110 102 0))
    (property "Footprint" "Capacitor_SMD:C_1206_3216Metric" (at 110 104 0))
    (property "MPN" "1206B475K500NT" (at 110 106 0))
  )
  (symbol
    (lib_id "Device:R_Potentiometer")
    (at 120 100 0)
    (unit 1)
    (uuid "00000000-0000-0000-0000-000000000012")
    (property "Reference" "RV1" (at 120 100 0))
    (property "Value" "100k GAIN" (at 120 102 0))
    (property "Footprint" "Potentiometer_THT:Potentiometer_Alpha_RD901F-40-00D_Single_Vertical" (at 120 104 0))
    (property "MPN" "RD901F-40-00D" (at 120 106 0))
  )
  (symbol
    (lib_id "Amplifier_Operational:TL074")
    (at 130 100 0)
    (unit 1)
    (uuid "00000000-0000-0000-0000-000000000013")
    (property "Reference" "U1" (at 130 100 0))
    (property "Value" "TL074H" (at 130 102 0))
    (property "Footprint" "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm" (at 130 104 0))
    (property "MPN" "TL074HIDR" (at 130 106 0))
  )
  (symbol
    (lib_id "Amplifier_Operational:TL074")
    (at 140 100 0)
    (unit 5)
    (uuid "00000000-0000-0000-0000-000000000014")
    (property "Reference" "U1" (at 140 100 0))
    (property "Value" "TL074H" (at 140 102 0))
    (property "Footprint" "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm" (at 140 104 0))
  )
  (symbol
    (lib_id "power:GND")
    (at 150 100 0)
    (unit 1)
    (uuid "00000000-0000-0000-0000-000000000015")
    (property "Reference" "#PWR01" (at 150 100 0))
    (property "Value" "GND" (at 150 102 0))
  )
)
"""


class TestTier1StageAudit(unittest.TestCase):
    def test_parse_eng_value_variants(self) -> None:
        import stage_audit

        self.assertAlmostEqual(stage_audit.parse_eng_value("1M"), 1e6)
        self.assertAlmostEqual(stage_audit.parse_eng_value("4.7uF"), 4.7e-6)
        self.assertAlmostEqual(stage_audit.parse_eng_value("100nF"), 100e-9)
        self.assertAlmostEqual(stage_audit.parse_eng_value("4k7"), 4700.0)
        self.assertAlmostEqual(stage_audit.parse_eng_value("100k GAIN"), 100e3)
        self.assertAlmostEqual(stage_audit.parse_eng_value("220"), 220.0)
        self.assertAlmostEqual(stage_audit.parse_eng_value("10mH"), 10e-3)
        self.assertIsNone(stage_audit.parse_eng_value("TL074H"))

    def test_asv001_ac_coupling_settling_warn_and_info(self) -> None:
        import stage_audit

        # Slow settling: C1=4.7uF, R1=1M -> tau=4.7s, 5*tau=23.5s (> 1.0s -> warn)
        nl_slow = _make_netlist(
            [
                {"ref": "C1", "value": "4.7uF", "part": "C"},
                {"ref": "R1", "value": "1M", "part": "R"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "/IN": [("C1", "1", "", "passive")],
                "/BIAS": [
                    ("C1", "2", "", "passive"),
                    ("R1", "1", "", "passive"),
                    ("U1", "3", "+", "input"),
                ],
                "GND": [("R1", "2", "", "passive")],
            },
        )
        rep = stage_audit.audit_netlist(nl_slow, max_settling_s=1.0)
        asv1 = [f for f in rep.findings if f.rule_id == "ASV-001"]
        self.assertEqual(len(asv1), 1)
        self.assertEqual(asv1[0].severity, "warn")
        self.assertAlmostEqual(asv1[0].metrics["tau_s"], 4.7, places=2)
        self.assertAlmostEqual(asv1[0].metrics["settling_5tau_s"], 23.5, places=1)
        self.assertAlmostEqual(asv1[0].metrics["fc_hz"], 0.03386, places=4)

        # Fast settling: C1=100nF, R1=100k -> tau=0.01s, 5*tau=0.05s (<= 1.0s -> info)
        nl_fast = _make_netlist(
            [
                {"ref": "C1", "value": "100nF", "part": "C"},
                {"ref": "R1", "value": "100k", "part": "R"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "/IN": [("C1", "1", "", "passive")],
                "/BIAS": [
                    ("C1", "2", "", "passive"),
                    ("R1", "1", "", "passive"),
                    ("U1", "3", "+", "input"),
                ],
                "GND": [("R1", "2", "", "passive")],
            },
        )
        rep_fast = stage_audit.audit_netlist(nl_fast, max_settling_s=1.0)
        asv1_fast = [f for f in rep_fast.findings if f.rule_id == "ASV-001"]
        self.assertEqual(len(asv1_fast), 1)
        self.assertEqual(asv1_fast[0].severity, "info")

    def test_asv002_high_z_diode_leakage_vs_low_leakage_and_power_rail(self) -> None:
        import stage_audit

        # B5819W on a 1M signal node -> MUST warn
        nl_bad = _make_netlist(
            [
                {
                    "ref": "D1",
                    "value": "B5819W",
                    "part": "1N5819",
                    "properties": {"MPN": "B5819W SL"},
                },
                {"ref": "R1", "value": "1M", "part": "R"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "+12V": [("D1", "1", "K", "passive")],
                "/SIG": [
                    ("D1", "2", "A", "passive"),
                    ("R1", "1", "", "passive"),
                    ("U1", "3", "+", "input"),
                ],
                "GND": [("R1", "2", "", "passive")],
            },
        )
        rep_bad = stage_audit.audit_netlist(nl_bad, high_z_ohms=100_000.0)
        asv2 = [f for f in rep_bad.findings if f.rule_id == "ASV-002"]
        self.assertEqual(len(asv2), 1)
        self.assertEqual(asv2[0].severity, "warn")
        self.assertIn("D1", asv2[0].components)
        self.assertTrue(
            any(s in asv2[0].suggestion for s in ("1N4148W", "BAV199", "BAT54")),
            f"Expected small-signal suggestion, got: {asv2[0].suggestion}",
        )

        # 1N4148W on the same 1M node -> MUST NOT warn
        nl_good = _make_netlist(
            [
                {
                    "ref": "D1",
                    "value": "1N4148W",
                    "part": "1N4148",
                    "properties": {"MPN": "1N4148W"},
                },
                {"ref": "R1", "value": "1M", "part": "R"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "+12V": [("D1", "1", "K", "passive")],
                "/SIG": [
                    ("D1", "2", "A", "passive"),
                    ("R1", "1", "", "passive"),
                    ("U1", "3", "+", "input"),
                ],
                "GND": [("R1", "2", "", "passive")],
            },
        )
        rep_good = stage_audit.audit_netlist(nl_good, high_z_ohms=100_000.0)
        self.assertEqual([f for f in rep_good.findings if f.rule_id == "ASV-002"], [])

        # B5819W as power-rail reverse-polarity diode on EURORACK_PWR_10P -> MUST NOT warn
        nl_pwr = _make_netlist(
            [
                {"ref": "D5", "value": "B5819W", "part": "1N5819"},
                {
                    "ref": "J4",
                    "value": "EURORACK_PWR_10P",
                    "part": "Conn_02x05_Odd_Even",
                },
            ],
            {
                "+12V": [("D5", "1", "K", "passive")],
                "Net-(D5-A)": [
                    ("D5", "2", "A", "passive"),
                    ("J4", "9", "", "passive"),
                    ("J4", "10", "", "passive"),
                ],
                "GND": [("J4", "3", "", "passive")],
            },
        )
        rep_pwr = stage_audit.audit_netlist(nl_pwr, high_z_ohms=100_000.0)
        self.assertEqual([f for f in rep_pwr.findings if f.rule_id == "ASV-002"], [])

    def test_asv002_exempts_doepfer_header_ref_and_passive_companions(self) -> None:
        import stage_audit

        # 1. Standard KiCad Doepfer header (Conn_02x05 / IDC-Header_2x05 / Eurorack_10pin)
        #    with series RPP Schottky diodes D4/D5 and passive companions (bulk cap, PTC fuse, ferrite bead)
        nl_doepfer = _make_netlist(
            [
                {
                    "ref": "J1",
                    "value": "Eurorack_10pin",
                    "part": "Conn_02x05_Odd_Even",
                    "footprint": "Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical",
                },
                {"ref": "D4", "value": "B5819W", "part": "1N5819"},
                {"ref": "D5", "value": "B5819W", "part": "1N5819"},
                {"ref": "C10", "value": "10uF", "part": "C"},
                {"ref": "F1", "value": "500mA", "part": "Polyfuse"},
                {"ref": "FB1", "value": "600R", "part": "FerriteBead"},
            ],
            {
                "+12V": [("D4", "1", "K", "passive")],
                "-12V": [("D5", "2", "A", "passive")],
                "Net-(D4-A)": [
                    ("D4", "2", "A", "passive"),
                    ("J1", "9", "", "passive"),
                    ("J1", "10", "", "passive"),
                    ("C10", "1", "", "passive"),
                    ("F1", "1", "", "passive"),
                ],
                "Net-(D5-K)": [
                    ("D5", "1", "K", "passive"),
                    ("J1", "1", "", "passive"),
                    ("J1", "2", "", "passive"),
                    ("FB1", "1", "", "passive"),
                ],
                "GND": [("J1", "3", "", "passive"), ("C10", "2", "", "passive")],
            },
        )
        rep_doepfer = stage_audit.audit_netlist(nl_doepfer, high_z_ohms=100_000.0)
        self.assertEqual(
            [f for f in rep_doepfer.findings if f.rule_id == "ASV-002"], []
        )

        # 2. Power header recognized via component reference name J_PWR
        nl_jpwr = _make_netlist(
            [
                {"ref": "J_PWR", "value": "Header_3p", "part": "Conn_01x03_Pin"},
                {"ref": "D1", "value": "B5819W", "part": "1N5819"},
            ],
            {
                "+12V": [("D1", "1", "K", "passive")],
                "Net-(D1-A)": [
                    ("D1", "2", "A", "passive"),
                    ("J_PWR", "1", "", "passive"),
                ],
                "GND": [("J_PWR", "2", "", "passive")],
            },
        )
        rep_jpwr = stage_audit.audit_netlist(nl_jpwr, high_z_ohms=100_000.0)
        self.assertEqual([f for f in rep_jpwr.findings if f.rule_id == "ASV-002"], [])

        # 3. Non-power-companion (e.g., op-amp input + 1M resistor) on same net is NOT exempted
        nl_not_pwr = _make_netlist(
            [
                {"ref": "J_PWR", "value": "Header_3p", "part": "Conn_01x03_Pin"},
                {"ref": "D1", "value": "B5819W", "part": "1N5819"},
                {"ref": "R1", "value": "1M", "part": "R"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "+12V": [("D1", "1", "K", "passive")],
                "/WEIRD_SIG": [
                    ("D1", "2", "A", "passive"),
                    ("J_PWR", "1", "", "passive"),
                    ("R1", "1", "", "passive"),
                    ("U1", "3", "+", "input"),
                ],
                "GND": [("R1", "2", "", "passive")],
            },
        )
        rep_not_pwr = stage_audit.audit_netlist(nl_not_pwr, high_z_ohms=100_000.0)
        self.assertEqual(
            len([f for f in rep_not_pwr.findings if f.rule_id == "ASV-002"]), 1
        )

    def test_asv003_interstage_passive_loading(self) -> None:
        import stage_audit

        # 100k pot wiper (Z_out = 25k at center) feeding 10k resistor to inverting op-amp input
        # Z_in = 10k, Z_out = 25k -> ratio 0.4 < 10 -> MUST warn
        nl_loaded = _make_netlist(
            [
                {"ref": "RV1", "value": "100k OFFSET", "part": "R_Potentiometer"},
                {"ref": "R1", "value": "10k", "part": "R"},
                {"ref": "R2", "value": "10k", "part": "R"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "+12V": [("RV1", "1", "1", "passive")],
                "-12V": [("RV1", "3", "3", "passive")],
                "/WIPER": [("RV1", "2", "2", "passive"), ("R1", "1", "", "passive")],
                "/SUM": [
                    ("R1", "2", "", "passive"),
                    ("R2", "1", "", "passive"),
                    ("U1", "2", "-", "input"),
                ],
                "/OUT": [("R2", "2", "", "passive"), ("U1", "1", "", "output")],
                "GND": [("U1", "3", "+", "input")],
            },
        )
        rep = stage_audit.audit_netlist(nl_loaded, min_load_ratio=10.0)
        asv3 = [f for f in rep.findings if f.rule_id == "ASV-003"]
        self.assertEqual(len(asv3), 1)
        self.assertEqual(asv3[0].severity, "warn")
        self.assertLess(asv3[0].metrics["load_ratio"], 10.0)

        # Same pot feeding a non-inverting buffer (+) directly -> high Z_in -> NO warning
        nl_buffered = _make_netlist(
            [
                {"ref": "RV1", "value": "100k OFFSET", "part": "R_Potentiometer"},
                {"ref": "U1", "value": "TL074H", "part": "TL074"},
            ],
            {
                "+12V": [("RV1", "1", "1", "passive")],
                "-12V": [("RV1", "3", "3", "passive")],
                "/WIPER": [("RV1", "2", "2", "passive"), ("U1", "3", "+", "input")],
                "/OUT": [("U1", "1", "", "output"), ("U1", "2", "-", "input")],
            },
        )
        rep_buf = stage_audit.audit_netlist(nl_buffered, min_load_ratio=10.0)
        self.assertEqual([f for f in rep_buf.findings if f.rule_id == "ASV-003"], [])

    def test_cli_exit_codes_default_vs_strict_vs_missing_file(self) -> None:
        import stage_audit

        # Structural error (missing file) -> non-zero
        rc_missing = stage_audit.main(["/nonexistent/path/design.kicad_sch"])
        self.assertNotEqual(rc_missing, 0)

        # Mocked warn report: exits 0 by default, non-zero under --strict
        fake_report = stage_audit.AuditReport(
            schematic="fake.kicad_sch",
            status="warn",
            findings=[
                stage_audit.AuditFinding(
                    rule_id="ASV-001",
                    severity="warn",
                    net="/BIAS",
                    components=["C1", "R1"],
                    message="Slow AC-coupling settling",
                    metrics={"tau_s": 4.7, "settling_5tau_s": 23.5, "fc_hz": 0.034},
                )
            ],
            summary={"error": 0, "warn": 1, "info": 0},
            thresholds={
                "max_settling_s": 1.0,
                "high_z_ohms": 100000.0,
                "min_load_ratio": 10.0,
            },
        )
        with mock.patch.object(
            stage_audit, "audit_schematic", return_value=fake_report
        ):
            self.assertEqual(stage_audit.main(["fake.kicad_sch", "--json"]), 0)
            self.assertNotEqual(
                stage_audit.main(["fake.kicad_sch", "--strict", "--json"]), 0
            )

    def test_asv004_opamp_capacitive_load_direct_pot_extreme_threshold_and_isolation(
        self,
    ) -> None:
        import stage_audit

        # 1. Direct shunt cap (>= 1 nF) on op-amp output -> MUST warn ASV-004
        nl_direct = _make_netlist(
            [
                {
                    "ref": "U1",
                    "value": "TL074H",
                    "part": "TL074",
                    "lib": "Amplifier_Operational",
                },
                {"ref": "C1", "value": "10nF", "part": "C"},
            ],
            {
                "/OUT": [("U1", "1", "OUT", "output"), ("C1", "1", "", "passive")],
                "GND": [("C1", "2", "", "passive")],
            },
        )
        rep_dir = stage_audit.audit_netlist(nl_direct)
        asv4 = [f for f in rep_dir.findings if f.rule_id == "ASV-004"]
        self.assertEqual(len(asv4), 1)
        self.assertEqual(asv4[0].severity, "warn")
        self.assertIn("U1", asv4[0].components)
        self.assertIn("C1", asv4[0].components)
        self.assertIn("47", asv4[0].suggestion)

        # Custom threshold --max-opamp-cload-nf=22.0 clears 10 nF cap
        rep_thresh = stage_audit.audit_netlist(nl_direct, max_opamp_cload_nf=22.0)
        self.assertEqual([f for f in rep_thresh.findings if f.rule_id == "ASV-004"], [])

        # 2. Shunt cap reached across 3-pin potentiometer wiper extreme (0%/100%) -> MUST warn
        nl_pot = _make_netlist(
            [
                {
                    "ref": "U1",
                    "value": "TL074H",
                    "part": "TL074",
                    "lib": "Amplifier_Operational",
                },
                {"ref": "RV1", "value": "10k", "part": "R_Potentiometer"},
                {"ref": "C2", "value": "4.7nF", "part": "C"},
            ],
            {
                "/OP_OUT": [("U1", "1", "OUT", "output"), ("RV1", "1", "1", "passive")],
                "/WIPER": [("RV1", "2", "2", "passive"), ("C2", "1", "", "passive")],
                "GND": [("RV1", "3", "3", "passive"), ("C2", "2", "", "passive")],
            },
        )
        rep_pot = stage_audit.audit_netlist(nl_pot)
        asv4_pot = [f for f in rep_pot.findings if f.rule_id == "ASV-004"]
        self.assertEqual(len(asv4_pot), 1)
        self.assertEqual(asv4_pot[0].metrics["pot_ref"], "RV1")
        self.assertIn("RV1", asv4_pot[0].components)

        # 3. Series isolation resistor >= 47 Ohm suppresses ASV-004
        nl_iso = _make_netlist(
            [
                {
                    "ref": "U1",
                    "value": "TL074H",
                    "part": "TL074",
                    "lib": "Amplifier_Operational",
                },
                {"ref": "R_ISO", "value": "47R", "part": "R"},
                {"ref": "RV1", "value": "10k", "part": "R_Potentiometer"},
                {"ref": "C2", "value": "4.7nF", "part": "C"},
            ],
            {
                "/OP_OUT": [
                    ("U1", "1", "OUT", "output"),
                    ("R_ISO", "1", "", "passive"),
                ],
                "/ISO_OUT": [
                    ("R_ISO", "2", "", "passive"),
                    ("RV1", "1", "1", "passive"),
                ],
                "/WIPER": [("RV1", "2", "2", "passive"), ("C2", "1", "", "passive")],
                "GND": [("RV1", "3", "3", "passive"), ("C2", "2", "", "passive")],
            },
        )
        # Note: R_ISO doesn't start with R\d, so also test standard R10 = 100R
        nl_iso2 = _make_netlist(
            [
                {
                    "ref": "U1",
                    "value": "TL074H",
                    "part": "TL074",
                    "lib": "Amplifier_Operational",
                },
                {"ref": "R10", "value": "100R", "part": "R"},
                {"ref": "RV1", "value": "10k", "part": "R_Potentiometer"},
                {"ref": "C2", "value": "4.7nF", "part": "C"},
            ],
            {
                "/OP_OUT": [("U1", "1", "OUT", "output"), ("R10", "1", "", "passive")],
                "/ISO_OUT": [("R10", "2", "", "passive"), ("RV1", "1", "1", "passive")],
                "/WIPER": [("RV1", "2", "2", "passive"), ("C2", "1", "", "passive")],
                "GND": [("RV1", "3", "3", "passive"), ("C2", "2", "", "passive")],
            },
        )
        self.assertEqual(
            [
                f
                for f in stage_audit.audit_netlist(nl_iso).findings
                if f.rule_id == "ASV-004"
            ],
            [],
        )
        self.assertEqual(
            [
                f
                for f in stage_audit.audit_netlist(nl_iso2).findings
                if f.rule_id == "ASV-004"
            ],
            [],
        )

    def test_asv005_bjt_vebo_clamp_advisory_datasheet_lookup_and_strict_non_failure(
        self,
    ) -> None:
        import stage_audit

        # 1. Op-amp-driven BJT base without clamp diode -> emits ASV-005 (info)
        nl_bjt = _make_netlist(
            [
                {
                    "ref": "U1",
                    "value": "TL074H",
                    "part": "TL074",
                    "lib": "Amplifier_Operational",
                },
                {"ref": "R1", "value": "10k", "part": "R"},
                {
                    "ref": "Q1",
                    "value": "2N3904",
                    "part": "Q_NPN_BEC",
                    "lib": "Transistor_BJT",
                    "properties": {"MPN": "MMBT3904"},
                },
            ],
            {
                "/OP_OUT": [("U1", "1", "OUT", "output"), ("R1", "1", "", "passive")],
                "/Q1_B": [("R1", "2", "", "passive"), ("Q1", "1", "B", "input")],
                "/Q1_C": [("Q1", "3", "C", "passive")],
                "GND": [("Q1", "2", "E", "passive")],
            },
        )

        # Without extracted JSON -> cites typical 5–6 V
        rep_no_ds = stage_audit.audit_netlist(nl_bjt)
        asv5_no_ds = [f for f in rep_no_ds.findings if f.rule_id == "ASV-005"]
        self.assertEqual(len(asv5_no_ds), 1)
        self.assertEqual(asv5_no_ds[0].severity, "info")
        self.assertIn("5–6 V", asv5_no_ds[0].message)
        self.assertIsNone(asv5_no_ds[0].metrics["vebo_max_v"])

        # With v1.4 extracted JSON (and a *.plan.json file that must be skipped) -> cites vebo_max
        with tempfile.TemporaryDirectory() as tmp:
            ext_dir = Path(tmp) / "datasheets" / "extracted"
            ext_dir.mkdir(parents=True)
            (ext_dir / "MMBT3904.plan.json").write_text(
                json.dumps(
                    {"source": {"mpn": "MMBT3904"}, "transistor": {"vebo_max": 99.0}}
                ),
                encoding="utf-8",
            )
            (ext_dir / "MMBT3904.json").write_text(
                json.dumps(
                    {"source": {"mpn": "MMBT3904"}, "transistor": {"vebo_max": 6.0}}
                ),
                encoding="utf-8",
            )
            rep_ds = stage_audit.audit_netlist(nl_bjt, project_dir=tmp)
            asv5_ds = [f for f in rep_ds.findings if f.rule_id == "ASV-005"]
            self.assertEqual(len(asv5_ds), 1)
            self.assertEqual(asv5_ds[0].severity, "info")
            self.assertIn("transistor.vebo_max=6 V", asv5_ds[0].message)
            self.assertAlmostEqual(asv5_ds[0].metrics["vebo_max_v"], 6.0)

            # Verify --strict does NOT fail when only ASV-005 info is present
            with mock.patch.object(stage_audit, "audit_schematic", return_value=rep_ds):
                self.assertEqual(
                    stage_audit.main(["fake.kicad_sch", "--strict", "--json"]), 0
                )

        # 2. Local base-emitter clamp diode (D*, VD*, CR*) clears ASV-005
        for d_ref in ("D1", "VD1", "CR1"):
            nl_clamped = _make_netlist(
                [
                    {
                        "ref": "U1",
                        "value": "TL074H",
                        "part": "TL074",
                        "lib": "Amplifier_Operational",
                    },
                    {"ref": "R1", "value": "10k", "part": "R"},
                    {
                        "ref": "VT1",
                        "value": "BC547",
                        "part": "Q_NPN_CBE",
                        "lib": "Device",
                    },
                    {"ref": d_ref, "value": "1N4148W", "part": "D", "lib": "Device"},
                ],
                {
                    "/OP_OUT": [
                        ("U1", "1", "OUT", "output"),
                        ("R1", "1", "", "passive"),
                    ],
                    "/Q1_B": [
                        ("R1", "2", "", "passive"),
                        ("VT1", "2", "B", "input"),
                        (d_ref, "1", "K", "passive"),
                    ],
                    "/Q1_C": [("VT1", "1", "C", "passive")],
                    "GND": [("VT1", "3", "E", "passive"), (d_ref, "2", "A", "passive")],
                },
            )
            rep_c = stage_audit.audit_netlist(nl_clamped)
            self.assertEqual(
                [f for f in rep_c.findings if f.rule_id == "ASV-005"],
                [],
                f"Expected {d_ref} clamp diode to clear ASV-005",
            )


class TestTier1SpiceBench(unittest.TestCase):
    def test_load_sch_values_and_loud_keyerror(self) -> None:
        import spice_bench

        with tempfile.TemporaryDirectory() as tmp:
            sch = Path(tmp) / "test.kicad_sch"
            sch.write_text(SYNTHETIC_SCH, encoding="utf-8")

            vals = spice_bench.load_sch_values(sch)
            self.assertIn("R1", vals)
            self.assertIn("C1", vals)
            self.assertIn("RV1", vals)
            self.assertIn("U1", vals)
            self.assertNotIn("#PWR01", vals)

            self.assertAlmostEqual(vals.numeric("R1"), 1e6)
            self.assertEqual(vals.spice("R1"), "1Meg")
            self.assertAlmostEqual(vals.numeric("C1"), 4.7e-6)
            self.assertEqual(vals.spice("C1"), "4.7u")
            self.assertAlmostEqual(vals.numeric("RV1"), 100e3)
            self.assertEqual(vals.mpn("U1"), "TL074HIDR")

            # Missing/renamed refdes MUST raise loud KeyError
            with self.assertRaises(KeyError):
                _ = vals["R999"]
            with self.assertRaises(KeyError):
                vals.spice("R_RENAMED")
            with self.assertRaises(KeyError):
                vals.mpn("U99")

    def test_model_cascade_and_canonical_fidelity_warning(self) -> None:
        import spice_bench
        from kicad_hw import toolchain

        # Known op-amp from external kicad-happy spice_part_library -> behavioral_lookup when installed
        m_opamp = spice_bench.resolve_part_model("U1", "TL074HIDR", part_type="opamp")
        has_kh_spice = (
            toolchain.find_kicad_happy_script("spice", "spice_part_library.py")
            is not None
        )
        if has_kh_spice:
            self.assertEqual(m_opamp.fidelity, spice_bench.BEHAVIORAL_LOOKUP)
            self.assertIn(".subckt", m_opamp.spice_card.lower())
        else:
            self.assertIn(
                m_opamp.fidelity, (spice_bench.BEHAVIORAL_LOOKUP, spice_bench.IDEAL)
            )

        # Known diode from curated diode/LED table -> behavioral_lookup (always available)
        m_diode = spice_bench.resolve_part_model("D7", "B5819W", part_type="diode")
        self.assertEqual(m_diode.fidelity, spice_bench.BEHAVIORAL_LOOKUP)
        self.assertIn(".model", m_diode.spice_card.lower())

        # Unknown part -> ideal fallback
        m_unknown = spice_bench.resolve_part_model(
            "U9", "MYSTERY_OPAMP_999", part_type="opamp"
        )
        self.assertEqual(m_unknown.fidelity, spice_bench.IDEAL)

        # Non-ideal check evaluated with an ideal model -> MUST emit warn
        warnings = spice_bench.validate_model_fidelity(
            [m_diode, m_unknown],
            non_ideal_checks=["high_z_leakage", "rail_clipping"],
        )
        self.assertTrue(
            any(w["severity"] == "warn" and "U9" in w["message"] for w in warnings)
        )

        # No ideal models -> zero warnings
        clean_models = [m_opamp, m_diode] if has_kh_spice else [m_diode]
        warnings_clean = spice_bench.validate_model_fidelity(
            clean_models,
            non_ideal_checks=["high_z_leakage", "rail_clipping"],
        )
        self.assertEqual(warnings_clean, [])

        # Non-canonical fidelity tier MUST raise ValueError
        bad_model = spice_bench.ResolvedModel(
            ref="U2",
            mpn="X",
            part_type="opamp",
            model_name="OPAMP_X",
            fidelity="approximate_magic",
            source="test",
            spice_card="",
            params={},
        )
        with self.assertRaises(ValueError):
            spice_bench.validate_model_fidelity([bad_model])

    def test_stimuli_pot_corners_and_graceful_skip(self) -> None:
        import spice_bench

        for key in ("quiet", "nominal", "hot", "dc_hotplug"):
            self.assertIn(key, spice_bench.STIMULUS_PRESETS)

        corners = spice_bench.pot_corners(100_000.0)
        self.assertEqual(set(corners.keys()), {"min", "mid", "max"})
        r_top_mid, r_bot_mid = corners["mid"]
        self.assertAlmostEqual(r_top_mid, 50_000.0)
        self.assertAlmostEqual(r_bot_mid, 50_000.0)
        self.assertGreater(corners["min"][0], 0.0)
        self.assertGreater(corners["max"][1], 0.0)

        # When ngspice is absent, run_ngspice_case degrades gracefully to status="skipped"
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch("kicad_hw.toolchain.find_ngspice", return_value=None),
        ):
            res = spice_bench.run_ngspice_case(
                "quiet",
                "* dummy\nV1 in 0 DC 0\nR1 in 0 1k\n.tran 1m 5m\n.end\n",
                output_dir=Path(tmp),
            )
            self.assertEqual(res.status, "skipped")
            self.assertIn("ngspice", res.error.lower())

    def test_five_section_markdown_report_structure(self) -> None:
        import spice_bench

        m_opamp = spice_bench.resolve_part_model("U1", "TL074HIDR", part_type="opamp")
        case_res = spice_bench.CaseResult(
            name="nominal",
            stimulus="nominal",
            status="pass",
            measurements={"vout_pp": 4.95},
            checks=[],
            cir_path="nominal.cir",
            log_path="nominal.log",
        )
        m_diode = spice_bench.resolve_part_model("D7", "B5819W", part_type="diode")
        md = spice_bench.render_markdown_report(
            title="Synthetic Chain Verification",
            audit_findings=[],
            headroom_notes=["Rails ±12 V; output swing ±10 V within TL074H limits."],
            case_results=[case_res],
            models=[m_opamp, m_diode],
            fidelity_warnings=[],
            topology_notes=["Synthetic testbench for Tier 1 unit validation."],
        )
        for heading in (
            "## 1. Stage-Boundary Audit Summary",
            "## 2. Headroom, V_CM / V_ID, and Offset / Gain Budget",
            "## 3. Full-Chain Transient Results",
            "## 4. Component Model Fidelity Table",
            "## 5. Topology & Deviation Notes",
        ):
            self.assertIn(heading, md)
        self.assertIn("behavioral_lookup", md)
        self.assertIn("TL074HIDR", md)

    def test_report_writers_accept_audit_report_or_finding_sequence(self) -> None:
        import spice_bench
        import stage_audit

        finding = stage_audit.AuditFinding(
            rule_id="ASV-001",
            severity="warn",
            net="/BIAS",
            components=["C1", "R1"],
            message="Slow AC-coupling settling",
            metrics={"tau_s": 4.7},
        )
        report = stage_audit.AuditReport(
            schematic="test.kicad_sch",
            status="warn",
            findings=[finding],
            summary={"error": 0, "warn": 1, "info": 0},
            thresholds={
                "max_settling_s": 1.0,
                "high_z_ohms": 100000.0,
                "min_load_ratio": 10.0,
            },
        )

        md_from_report = spice_bench.render_markdown_report(
            title="Report Interop Test",
            audit_findings=report,
            headroom_notes=[],
            case_results=[],
            models=[],
            fidelity_warnings=[],
            topology_notes=[],
        )
        md_from_seq = spice_bench.render_markdown_report(
            title="Report Interop Test",
            audit_findings=[finding],
            headroom_notes=[],
            case_results=[],
            models=[],
            fidelity_warnings=[],
            topology_notes=[],
        )
        self.assertEqual(md_from_report, md_from_seq)
        self.assertIn("ASV-001", md_from_report)
        self.assertIn("Slow AC-coupling settling", md_from_report)

        with tempfile.TemporaryDirectory() as tmp:
            json_path, md_path = spice_bench.write_bench_reports(
                title="Report Interop Test",
                output_dir=Path(tmp),
                audit_findings=report,
                headroom_notes=[],
                case_results=[],
                models=[],
                fidelity_warnings=[],
                topology_notes=[],
            )
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["audit_findings"]), 1)
            self.assertEqual(payload["audit_findings"][0]["rule_id"], "ASV-001")
            self.assertIn("ASV-001", md_path.read_text(encoding="utf-8"))

    def test_behavioral_opamp_subckt_buffers_rails_and_softens_dlim(self) -> None:
        import spice_bench

        non_rro = spice_bench._behavioral_opamp_subckt(
            "OPAMP_TL074",
            "TL074H",
            {"gbw_hz": 5.25e6, "aol_db": 100.0, "rro": False, "swing_v": 1.5},
        )
        self.assertIn("Evcc_buf vcc_buf 0 vcc 0 1", non_rro)
        self.assertIn("Evee_buf vee_buf 0 vee 0 1", non_rro)
        self.assertIn("Vswh vcc_buf vcc_int DC", non_rro)
        self.assertIn("Vswl vee_int vee_buf DC", non_rro)
        self.assertIn("N=0.5", non_rro)
        self.assertIn("RS=1", non_rro)

        rro = spice_bench._behavioral_opamp_subckt(
            "OPAMP_MCP6002", "MCP6002", {"gbw_hz": 1e6, "aol_db": 112.0, "rro": True}
        )
        self.assertIn("Evcc_buf vcc_buf 0 vcc 0 1", rro)
        self.assertIn("Evee_buf vee_buf 0 vee 0 1", rro)
        self.assertIn("N=0.2", rro)
        self.assertIn("RS=1", rro)

    def test_make_tran_card_defaults_without_uic_and_supports_options(self) -> None:
        import spice_bench

        self.assertEqual(spice_bench.make_tran_card("50u", "15m"), ".tran 50u 15m")
        self.assertEqual(spice_bench.make_tran_card(50e-6, 15e-3), ".tran 50u 15m")
        self.assertEqual(
            spice_bench.make_tran_card("50u", "15m", tstart="2m"), ".tran 50u 15m 2m"
        )
        self.assertEqual(
            spice_bench.make_tran_card("50u", "15m", tstart="2m", tmax="100u"),
            ".tran 50u 15m 2m 100u",
        )
        self.assertEqual(
            spice_bench.make_tran_card("50u", "15m", tmax="100u"),
            ".tran 50u 15m 0 100u",
        )
        self.assertEqual(
            spice_bench.make_tran_card("50u", "15m", uic=True),
            ".tran 50u 15m uic",
        )

    def test_run_ngspice_case_warns_when_failing_or_nonconvergent_deck_uses_uic(
        self,
    ) -> None:
        import subprocess

        import spice_bench

        uic_deck = "* test\nV1 in 0 DC 1\nR1 in 0 1k\n.tran 50u 10m uic\n.end\n"
        no_uic_deck = "* test\nV1 in 0 DC 1\nR1 in 0 1k\n.tran 50u 10m\n.end\n"

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Failing returncode with .tran ... uic -> attaches uic diagnostic warning
            fake_fail = subprocess.CompletedProcess(
                args=["ngspice"],
                returncode=1,
                stdout="doAnalyses: TRAN:  Timestep too small; initial timepoint\n",
                stderr="run simulation(s) aborted\n",
            )
            with (
                mock.patch(
                    "kicad_hw.toolchain.find_ngspice",
                    return_value=Path("/usr/bin/ngspice"),
                ),
                mock.patch("subprocess.run", return_value=fake_fail),
            ):
                res_uic = spice_bench.run_ngspice_case(
                    "fail_uic", uic_deck, output_dir=Path(tmp)
                )
                res_plain = spice_bench.run_ngspice_case(
                    "fail_plain", no_uic_deck, output_dir=Path(tmp)
                )

            self.assertEqual(res_uic.status, "fail")
            self.assertTrue(
                any("uic" in w.lower() for w in res_uic.warnings),
                f"Expected uic warning in {res_uic.warnings}",
            )
            self.assertIn("uic", res_uic.error.lower())
            self.assertEqual(res_plain.status, "fail")
            self.assertEqual(res_plain.warnings, [])

            # 2. Non-convergent log (Timestep too small) even with rc=0 + uic -> fail + warning
            fake_nonconv = subprocess.CompletedProcess(
                args=["ngspice"],
                returncode=0,
                stdout="doAnalyses: TRAN:  Timestep too small; time = 1e-12\nrun simulation(s) aborted\n",
                stderr="",
            )
            with (
                mock.patch(
                    "kicad_hw.toolchain.find_ngspice",
                    return_value=Path("/usr/bin/ngspice"),
                ),
                mock.patch("subprocess.run", return_value=fake_nonconv),
            ):
                res_nc = spice_bench.run_ngspice_case(
                    "nonconv_uic", uic_deck, output_dir=Path(tmp)
                )

            self.assertEqual(res_nc.status, "fail")
            self.assertTrue(any("uic" in w.lower() for w in res_nc.warnings))

            # 3. Clean passing deck with uic -> no warning
            fake_ok = subprocess.CompletedProcess(
                args=["ngspice"],
                returncode=0,
                stdout="vout_pp = 5.0\n",
                stderr="",
            )
            with (
                mock.patch(
                    "kicad_hw.toolchain.find_ngspice",
                    return_value=Path("/usr/bin/ngspice"),
                ),
                mock.patch("subprocess.run", return_value=fake_ok),
            ):
                res_ok = spice_bench.run_ngspice_case(
                    "ok_uic", uic_deck, output_dir=Path(tmp)
                )

            self.assertEqual(res_ok.status, "pass")
            self.assertEqual(res_ok.warnings, [])

    def test_v14_spec_extraction_lm358_asymmetric_swing_and_no_aol(self) -> None:
        import shutil

        import spice_bench
        from kicad_hw import toolchain

        ds_dir = toolchain.find_skill_dir("datasheets")
        if ds_dir is None:
            self.skipTest(
                "optional external kicad-happy datasheets skill not installed"
            )
        lm358_example = ds_dir / "examples" / "lm358.json"
        if not lm358_example.is_file():
            self.skipTest(f"Missing v1.4 example: {lm358_example}")

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            ext_dir = proj / "datasheets" / "extracted"
            ext_dir.mkdir(parents=True)
            # Store under an unrelated filename to also verify source.mpn matching
            shutil.copy(lm358_example, ext_dir / "fairchild_dual_opamp.json")

            model = spice_bench.resolve_part_model(
                "U1", "LM358", part_type="opamp", project_dir=proj
            )
            self.assertEqual(model.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertEqual(model.source, "project:datasheets/extracted")
            self.assertAlmostEqual(model.params["gbw_hz"], 1.0e6)
            self.assertAlmostEqual(model.params["slew_vus"], 0.6)
            self.assertAlmostEqual(model.params["vos_mv"], 2.9)
            self.assertAlmostEqual(model.params["swing_high_v"], 1.5)
            self.assertAlmostEqual(model.params["swing_low_v"], 0.005)
            self.assertAlmostEqual(model.params["iq_ma"], 0.25)
            self.assertAlmostEqual(model.params["ib_a"], 4.5e-8)
            self.assertAlmostEqual(model.params["vsupply_min_v"], 3.0)
            self.assertAlmostEqual(model.params["vsupply_max_v"], 32.0)
            self.assertEqual(model.params["opamp_topology"], "general_purpose")
            self.assertAlmostEqual(model.params["aol_db"], 100.0)
            self.assertIn("Vswh vcc_buf vcc_int DC 1.5", model.spice_card)
            self.assertIn("Vswl vee_int vee_buf DC 0.005", model.spice_card)
            self.assertIn("Vos inp inp_os DC 0.0029", model.spice_card)

        # Single-bound swing fallback in _behavioral_opamp_subckt (symmetric fallback)
        only_high = spice_bench._behavioral_opamp_subckt(
            "OPAMP_H", "TEST_H", {"gbw_hz": 2e6, "swing_high_v": 1.2}
        )
        self.assertIn("Vswh vcc_buf vcc_int DC 1.2", only_high)
        self.assertIn("Vswl vee_int vee_buf DC 1.2", only_high)

        only_low = spice_bench._behavioral_opamp_subckt(
            "OPAMP_L", "TEST_L", {"gbw_hz": 2e6, "swing_low_v": 0.25}
        )
        self.assertIn("Vswh vcc_buf vcc_int DC 0.25", only_low)
        self.assertIn("Vswl vee_int vee_buf DC 0.25", only_low)

        # Fallback selection: max for swing/vos, min for gbw/slew_rate when typ is None
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            ext_dir = proj / "datasheets" / "extracted"
            ext_dir.mkdir(parents=True)
            partial = {
                "schema_version": {"base": "1.0", "categories": {"opamp": "1.0"}},
                "source": {"mpn": "FALLBACKOP1"},
                "categories": ["opamp"],
                "opamp": {
                    "opamp_topology": "rail_to_rail_io",
                    "channels": 1,
                    "gbw": [{"min": 4e6, "typ": None, "max": 8e6, "unit": "Hz"}],
                    "slew_rate": [
                        {"min": 1.5e6, "typ": None, "max": 3.0e6, "unit": "V/s"}
                    ],
                    "vos": [{"min": None, "typ": None, "max": 0.004, "unit": "V"}],
                    "vout_swing_high": [
                        {"min": None, "typ": None, "max": 0.04, "unit": "V"}
                    ],
                    "vout_swing_low": [
                        {"min": None, "typ": None, "max": 0.03, "unit": "V"}
                    ],
                },
            }
            (ext_dir / "FALLBACKOP1.json").write_text(
                json.dumps(partial), encoding="utf-8"
            )
            m_fb = spice_bench.resolve_part_model(
                "U2", "FALLBACKOP1", part_type="opamp", project_dir=proj
            )
            self.assertEqual(m_fb.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertAlmostEqual(m_fb.params["gbw_hz"], 4e6)
            self.assertAlmostEqual(m_fb.params["slew_vus"], 1.5)
            self.assertAlmostEqual(m_fb.params["vos_mv"], 4.0)
            self.assertAlmostEqual(m_fb.params["swing_high_v"], 0.04)
            self.assertAlmostEqual(m_fb.params["swing_low_v"], 0.03)
            self.assertTrue(m_fb.params["rro"])
            self.assertAlmostEqual(m_fb.params["rin_ohms"], 1e12)

    def test_v14_spec_extraction_mbrs540t3g_diode_tier2(self) -> None:
        import shutil

        import spice_bench
        from kicad_hw import toolchain

        ds_dir = toolchain.find_skill_dir("datasheets")
        if ds_dir is None:
            self.skipTest(
                "optional external kicad-happy datasheets skill not installed"
            )
        mbrs_example = ds_dir / "examples" / "mbrs540t3g.json"
        if not mbrs_example.is_file():
            self.skipTest(f"Missing v1.4 example: {mbrs_example}")

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            ext_dir = proj / "datasheets" / "extracted"
            ext_dir.mkdir(parents=True)
            shutil.copy(mbrs_example, ext_dir / "MBRS540T3G.json")

            m_schottky = spice_bench.resolve_part_model(
                "D1", "MBRS540T3G", part_type="diode", project_dir=proj
            )
            self.assertEqual(m_schottky.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertEqual(m_schottky.source, "project:datasheets/extracted")
            self.assertIn(".model D_MBRS540T3G D(", m_schottky.spice_card)
            self.assertIn("BV=40", m_schottky.spice_card)
            self.assertEqual(m_schottky.params["diode_type"], "schottky")
            self.assertAlmostEqual(m_schottky.params["vf_v"], 0.5)
            self.assertAlmostEqual(m_schottky.params["if_test_a"], 5.0)
            self.assertAlmostEqual(m_schottky.params["ir_ua"], 300.0)

            # Zener diode with vz, cd, trr
            zener_doc = {
                "schema_version": {"base": "1.0", "categories": {"diode": "1.0"}},
                "source": {"mpn": "BZX84C5V1"},
                "categories": ["diode"],
                "diode": {
                    "diode_type": "zener",
                    "vf": [
                        {
                            "typ": 0.9,
                            "max": None,
                            "min": None,
                            "unit": "V",
                            "condition": "IF=10mA",
                        }
                    ],
                    "vz": [
                        {
                            "typ": 5.1,
                            "max": 5.4,
                            "min": 4.8,
                            "unit": "V",
                            "condition": "IZ=5mA",
                        }
                    ],
                    "cd": [{"typ": 120e-12, "max": None, "min": None, "unit": "F"}],
                    "trr": [{"typ": 15e-9, "max": None, "min": None, "unit": "s"}],
                    "ir": [{"typ": None, "max": 2e-6, "min": None, "unit": "A"}],
                },
            }
            (ext_dir / "BZX84C5V1.json").write_text(
                json.dumps(zener_doc), encoding="utf-8"
            )
            m_zener = spice_bench.resolve_part_model(
                "D2", "BZX84C5V1", part_type="diode", project_dir=proj
            )
            self.assertEqual(m_zener.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertIn("BV=5.1", m_zener.spice_card)
            self.assertIn("CJO=1.200e-10", m_zener.spice_card)
            self.assertIn("TT=1.500e-08", m_zener.spice_card)

            # LED resolved via v1.4 diode record
            m_led = spice_bench.resolve_part_model(
                "D3", "MBRS540T3G", part_type="led", project_dir=proj
            )
            self.assertEqual(m_led.fidelity, spice_bench.BEHAVIORAL_DATASHEET)

            # Diode without extracted JSON still falls back to built-in lookup table
            m_fallback = spice_bench.resolve_part_model(
                "D4", "1N4148W", part_type="diode", project_dir=proj
            )
            self.assertEqual(m_fallback.fidelity, spice_bench.BEHAVIORAL_LOOKUP)
            self.assertEqual(m_fallback.source, "analog-stage-verify:diode_table")

    def test_v14_spec_extraction_prefix_matching_plan_skip_and_legacy_compat(
        self,
    ) -> None:
        import spice_bench

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            ext_dir = proj / "datasheets" / "extracted"
            ext_dir.mkdir(parents=True)

            # 1. *.plan.json must be skipped even if its filename and payload look op-amp-like
            plan_doc = {
                "source": {"mpn": "PLANONLY123"},
                "opamp": {
                    "opamp_topology": "general_purpose",
                    "channels": 2,
                    "gbw": [{"typ": 9e6, "unit": "Hz"}],
                },
            }
            (ext_dir / "PLANONLY123.plan.json").write_text(
                json.dumps(plan_doc), encoding="utf-8"
            )
            self.assertIsNone(
                spice_bench._lookup_datasheet_extraction(proj, "PLANONLY123")
            )

            # 2. Bidirectional prefix/stem matching: TL074HIDR <-> TL074H.json
            tl074h_doc = {
                "schema_version": {"base": "1.0", "categories": {"opamp": "1.0"}},
                "source": {"mpn": "TL074H"},
                "categories": ["opamp"],
                "opamp": {
                    "opamp_topology": "jfet_input",
                    "channels": 4,
                    "gbw": [{"typ": 5.25e6, "unit": "Hz"}],
                    "slew_rate": [{"typ": 20e6, "unit": "V/s"}],
                    "vout_swing_high": [{"typ": 0.2, "unit": "V"}],
                    "vout_swing_low": [{"typ": 0.1, "unit": "V"}],
                },
            }
            (ext_dir / "TL074H.json").write_text(
                json.dumps(tl074h_doc), encoding="utf-8"
            )
            m_prefix = spice_bench.resolve_part_model(
                "U1", "TL074HIDR", part_type="opamp", project_dir=proj
            )
            self.assertEqual(m_prefix.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertAlmostEqual(m_prefix.params["gbw_hz"], 5.25e6)
            self.assertAlmostEqual(m_prefix.params["rin_ohms"], 1e12)

            # Reverse direction: query NE5532 against NE5532DR.json
            ne5532_doc = {
                "schema_version": {"base": "1.0", "categories": {"opamp": "1.0"}},
                "source": {"mpn": "NE5532DR"},
                "categories": ["opamp"],
                "opamp": {
                    "opamp_topology": "general_purpose",
                    "channels": 2,
                    "gbw": [{"typ": 10e6, "unit": "Hz"}],
                },
            }
            (ext_dir / "NE5532DR.json").write_text(
                json.dumps(ne5532_doc), encoding="utf-8"
            )
            m_rev = spice_bench.resolve_part_model(
                "U2", "NE5532", part_type="opamp", project_dir=proj
            )
            self.assertEqual(m_rev.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertAlmostEqual(m_rev.params["gbw_hz"], 10e6)

            # 3. Short-string guard: "TL" or "NE5" (< 4 chars) must NOT false-positive match
            self.assertIsNone(spice_bench._lookup_datasheet_extraction(proj, "TL"))
            self.assertIsNone(spice_bench._lookup_datasheet_extraction(proj, "NE5"))

            # 4. Legacy flat-dict (electrical_characteristics) compatibility preserved
            legacy_doc = {
                "mpn": "OPA2134",
                "electrical_characteristics": {
                    "gbw_hz": 8.0e6,
                    "aol_db": 120.0,
                    "slew_vus": 20.0,
                    "swing_v": 1.2,
                },
            }
            (ext_dir / "OPA2134.json").write_text(
                json.dumps(legacy_doc), encoding="utf-8"
            )
            m_legacy = spice_bench.resolve_part_model(
                "U3", "OPA2134PA", part_type="opamp", project_dir=proj
            )
            self.assertEqual(m_legacy.fidelity, spice_bench.BEHAVIORAL_DATASHEET)
            self.assertAlmostEqual(m_legacy.params["gbw_hz"], 8.0e6)
            self.assertAlmostEqual(m_legacy.params["aol_db"], 120.0)
            self.assertIn("Vswh vcc_buf vcc_int DC 1.2", m_legacy.spice_card)
            self.assertIn("Vswl vee_int vee_buf DC 1.2", m_legacy.spice_card)


if __name__ == "__main__":
    unittest.main()
