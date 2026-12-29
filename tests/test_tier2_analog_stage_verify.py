"""Tier 2 live toolchain & read-only envelope-follower benchmark tests for analog-stage-verify.

Auto-skips gracefully if kicad-cli or ngspice is unavailable.
- Runs spice_bench.py against live ngspice -b on a synthetic RC + op-amp chain across all
  4 built-in stimuli (quiet, nominal, hot, dc_hotplug), writing JSON + 5-section Markdown
  report to a temporary directory.
- Runs stage_audit.py read-only on committed envelope-follower.kicad_sch and asserts it
  flags ASV-001 (C1 x R1, tau ~4.7 s / 5*tau ~23.5 s) and ASV-002 (B5819W D7/D8 on high-Z
  signal node) while exiting 0 by default.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = _TESTS_DIR.parent
_SKILLS_ROOT = REPO_ROOT / "packs" / "hardware" / "skills"
_AGENTS_LIB = str(_SKILLS_ROOT / "setup-hardware-skills" / "scripts")
_ASV_SCRIPTS = str(_SKILLS_ROOT / "analog-stage-verify" / "scripts")
EF_SCH = REPO_ROOT / "envelope-follower.kicad_sch"

for _p in (_AGENTS_LIB, _ASV_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class TestTier2AnalogStageVerify(unittest.TestCase):
    def test_synthetic_rc_opamp_transient_bench_all_four_stimuli(self) -> None:
        import spice_bench
        from kicad_hw import toolchain

        if toolchain.find_ngspice() is None:
            self.skipTest("ngspice not available")
        if toolchain.find_kicad_happy_script("spice", "spice_part_library.py") is None:
            self.skipTest("optional external kicad-happy spice skill not installed")

        opamp_model = spice_bench.resolve_part_model(
            "U1", "TL074HIDR", part_type="opamp"
        )
        diode_model = spice_bench.resolve_part_model("D1", "1N4148W", part_type="diode")
        models = [opamp_model, diode_model]
        fidelity_warnings = spice_bench.validate_model_fidelity(
            models, non_ideal_checks=["rail_clipping"]
        )

        def build_deck(stim_name: str, stim_card: str) -> str:
            return "\n".join(
                [
                    f"* Synthetic RC + Inverting Op-Amp Chain ({stim_name})",
                    "Vp vcc 0 DC 12",
                    "Vm vee 0 DC -12",
                    stim_card,
                    "C1 in mid 4.7u",
                    "Rbias mid 0 100k",
                    "Rin mid inv 10k",
                    "Rf inv out 20k",
                    f"XU1 0 inv out vcc vee {opamp_model.model_name}",
                    f"D1 out vcc {diode_model.model_name}",
                    "Rload out 0 10k",
                    opamp_model.spice_card,
                    diode_model.spice_card,
                    ".tran 50u 15m uic",
                    ".meas tran vout_max MAX v(out) FROM=2m TO=15m",
                    ".meas tran vout_min MIN v(out) FROM=2m TO=15m",
                    ".meas tran vout_pp PP v(out) FROM=2m TO=15m",
                    ".end",
                    "",
                ]
            )

        with tempfile.TemporaryDirectory(prefix="asv_tier2_") as tmp:
            out_dir = Path(tmp) / "analog_verify"
            results = []
            for stim_name in ("quiet", "nominal", "hot", "dc_hotplug"):
                stim_card = spice_bench.stimulus_source_card(
                    "Vin", "in", "0", stim_name
                )
                deck = build_deck(stim_name, stim_card)
                res = spice_bench.run_ngspice_case(
                    stim_name,
                    deck,
                    output_dir=out_dir,
                    timeout_s=20.0,
                )
                results.append(res)
                self.assertEqual(
                    res.status,
                    "pass",
                    f"Stimulus {stim_name} failed: {res.error}",
                )
                self.assertIn("vout_pp", res.measurements)

            by_name = {r.name: r for r in results}
            # Quiet idle output should have near-zero AC swing
            self.assertLess(by_name["quiet"].measurements["vout_pp"], 0.1)
            # Nominal (2.5 Vpk -> ~5 Vpp in, -2x gain -> ~10 Vpp out)
            self.assertGreater(by_name["nominal"].measurements["vout_pp"], 6.0)
            # Hot (10 Vpk * -2x would be 20 Vpk, clipped by TL074H ±10 V rails)
            self.assertLessEqual(by_name["hot"].measurements["vout_max"], 12.1)
            self.assertGreaterEqual(by_name["hot"].measurements["vout_min"], -12.1)

            json_path, md_path = spice_bench.write_bench_reports(
                title="Synthetic RC/Op-Amp Chain",
                output_dir=out_dir,
                audit_findings=[],
                headroom_notes=[
                    "±12 V rails; inverting gain -2x; TL074H swing limit ±10 V."
                ],
                case_results=results,
                models=models,
                fidelity_warnings=fidelity_warnings,
                topology_notes=[
                    "Tier 2 synthetic RC + TL074H + 1N4148W transient bench."
                ],
            )
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())

            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["cases"]), 4)
            self.assertEqual(payload["models"][0]["fidelity"], "behavioral_lookup")

            md_text = md_path.read_text(encoding="utf-8")
            for heading in (
                "## 1. Stage-Boundary Audit Summary",
                "## 2. Headroom, V_CM / V_ID, and Offset / Gain Budget",
                "## 3. Full-Chain Transient Results",
                "## 4. Component Model Fidelity Table",
                "## 5. Topology & Deviation Notes",
            ):
                self.assertIn(heading, md_text)

    def test_series_rpp_schottky_with_saturated_behavioral_opamp_no_rail_pumping(
        self,
    ) -> None:
        import spice_bench
        from kicad_hw import toolchain

        if toolchain.find_ngspice() is None:
            self.skipTest("ngspice not available")
        if toolchain.find_kicad_happy_script("spice", "spice_part_library.py") is None:
            self.skipTest("optional external kicad-happy spice skill not installed")

        opamp_model = spice_bench.resolve_part_model(
            "U1", "TL074HIDR", part_type="opamp"
        )
        rpp_model = spice_bench.resolve_part_model("D4", "B5819W", part_type="diode")

        deck = "\n".join(
            [
                "* Series RPP Schottky diodes + saturated behavioral op-amp (no rail pumping)",
                "Vp_raw vcc_raw 0 DC 12",
                "Vm_raw vee_raw 0 DC -12",
                f"D4 vcc_raw vcc {rpp_model.model_name}",
                f"D5 vee vee_raw {rpp_model.model_name}",
                "Cbulk_p vcc 0 10u",
                "Cbulk_n vee 0 10u",
                "Rbleed_p vcc 0 10k",
                "Rbleed_n vee 0 10k",
                spice_bench.stimulus_source_card("Vin", "in", "0", "hot"),
                "Rin in inv 10k",
                "Rf inv out 20k",
                f"XU1 0 inv out vcc vee {opamp_model.model_name}",
                "Rload out 0 10k",
                opamp_model.spice_card,
                rpp_model.spice_card,
                spice_bench.make_tran_card("50u", "10m"),
                ".meas tran vcc_max MAX v(vcc) FROM=1m TO=10m",
                ".meas tran vee_min MIN v(vee) FROM=1m TO=10m",
                ".meas tran vout_max MAX v(out) FROM=1m TO=10m",
                ".meas tran vout_min MIN v(out) FROM=1m TO=10m",
                ".end",
                "",
            ]
        )

        with tempfile.TemporaryDirectory(prefix="asv_tier2_rpp_") as tmp:
            res = spice_bench.run_ngspice_case(
                "rpp_saturation",
                deck,
                output_dir=Path(tmp),
                timeout_s=20.0,
            )
            self.assertEqual(res.status, "pass", f"ngspice failed: {res.error}")
            self.assertIn("vcc_max", res.measurements)
            self.assertIn("vee_min", res.measurements)
            # Without Evcc_buf/Evee_buf, saturated clamp current pumps vcc/vee to +/-100+ V
            self.assertLessEqual(res.measurements["vcc_max"], 12.1)
            self.assertGreaterEqual(res.measurements["vee_min"], -12.1)
            # Output should still be rail-clamped below supply rails
            self.assertLessEqual(res.measurements["vout_max"], 11.5)
            self.assertGreaterEqual(res.measurements["vout_min"], -11.5)

    def test_benchmark_envelope_follower_stage_audit_readonly(self) -> None:
        import stage_audit
        from kicad_hw import toolchain

        if toolchain.find_kicad_cli() is None:
            self.skipTest("kicad-cli not available")
        if not EF_SCH.is_file():
            self.skipTest("envelope-follower.kicad_sch not present")

        report = stage_audit.audit_schematic(EF_SCH)

        # Must flag ASV-001 on C1 x R1 (~4.7 s / 5*tau ~23.5 s)
        asv1 = [
            f
            for f in report.findings
            if f.rule_id == "ASV-001" and "C1" in f.components
        ]
        self.assertGreaterEqual(
            len(asv1), 1, f"Expected ASV-001 on C1, got: {report.findings}"
        )
        self.assertEqual(asv1[0].severity, "warn")
        self.assertAlmostEqual(asv1[0].metrics["tau_s"], 4.7, places=1)
        self.assertAlmostEqual(asv1[0].metrics["settling_5tau_s"], 23.5, places=0)

        # Must flag ASV-002 on B5819W D7 and D8 (and NOT power diodes D5/D6)
        asv2 = [f for f in report.findings if f.rule_id == "ASV-002"]
        asv2_refs = {ref for f in asv2 for ref in f.components}
        self.assertIn("D7", asv2_refs, f"Expected ASV-002 on D7, got: {asv2}")
        self.assertIn("D8", asv2_refs, f"Expected ASV-002 on D8, got: {asv2}")
        self.assertNotIn(
            "D5", asv2_refs, "Power-rail diode D5 should not be flagged by ASV-002"
        )
        self.assertNotIn(
            "D6", asv2_refs, "Power-rail diode D6 should not be flagged by ASV-002"
        )

        # Default CLI exits 0 on warnings; --strict exits non-zero
        self.assertEqual(stage_audit.main([str(EF_SCH), "--json"]), 0)
        self.assertNotEqual(stage_audit.main([str(EF_SCH), "--strict", "--json"]), 0)

    def test_load_sch_values_envelope_follower_readonly(self) -> None:
        import spice_bench

        if not EF_SCH.is_file():
            self.skipTest("envelope-follower.kicad_sch not present")

        vals = spice_bench.load_sch_values(EF_SCH)
        self.assertAlmostEqual(vals.numeric("C1"), 4.7e-6)
        self.assertAlmostEqual(vals.numeric("R1"), 1e6)
        self.assertEqual(vals.spice("R1"), "1Meg")
        self.assertAlmostEqual(vals.numeric("RV1"), 100e3)
        self.assertEqual(vals.mpn("U1"), "TL074HIDR")
        with self.assertRaises(KeyError):
            _ = vals["R999_NONEXISTENT"]

    def test_v14_lm358_asymmetric_rail_clipping_ngspice_smoke(self) -> None:
        import shutil

        import spice_bench
        from kicad_hw import toolchain

        if toolchain.find_ngspice() is None:
            self.skipTest("ngspice not available")

        ds_dir = toolchain.find_skill_dir("datasheets")
        if ds_dir is None:
            self.skipTest(
                "optional external kicad-happy datasheets skill not installed"
            )
        lm358_example = ds_dir / "examples" / "lm358.json"
        if not lm358_example.is_file():
            self.skipTest("lm358.json v1.4 example not present")

        with tempfile.TemporaryDirectory(prefix="asv_tier2_lm358_") as tmp:
            proj = Path(tmp)
            ext_dir = proj / "datasheets" / "extracted"
            ext_dir.mkdir(parents=True)
            shutil.copy(lm358_example, ext_dir / "LM358.json")

            opamp = spice_bench.resolve_part_model(
                "U1", "LM358", part_type="opamp", project_dir=proj
            )
            self.assertEqual(opamp.fidelity, spice_bench.BEHAVIORAL_DATASHEET)

            # Single-supply +12 V / 0 V rail test driven hard into both positive and negative rails
            deck = "\n".join(
                [
                    "* LM358 v1.4 asymmetric rail clipping smoke test (+12 V / 0 V)",
                    "Vp vcc 0 DC 12",
                    "Vm vee 0 DC 0",
                    "Vref ref 0 DC 6",
                    "Vin in ref SIN(0 5 1k)",
                    "Rin in inv 10k",
                    "Rf inv out 40k",
                    f"XU1 ref inv out vcc vee {opamp.model_name}",
                    "Rload out 0 10k",
                    opamp.spice_card,
                    spice_bench.make_tran_card("20u", "5m"),
                    ".meas tran vout_max MAX v(out) FROM=1m TO=5m",
                    ".meas tran vout_min MIN v(out) FROM=1m TO=5m",
                    ".end",
                    "",
                ]
            )

            res = spice_bench.run_ngspice_case(
                "lm358_asymmetric_clip",
                deck,
                output_dir=proj / "sim",
                timeout_s=20.0,
            )
            self.assertEqual(res.status, "pass", f"ngspice failed: {res.error}")
            vout_max = res.measurements["vout_max"]
            vout_min = res.measurements["vout_min"]
            self.assertIsNotNone(vout_max)
            self.assertIsNotNone(vout_min)
            # High rail clips near V+ - 1.5 V (= 10.5 V, plus DLIM forward drop)
            self.assertGreater(vout_max, 10.2)
            self.assertLess(vout_max, 11.2)
            # Low rail clips near V- + 0.005 V (= 0.005 V, minus DLIM forward drop)
            self.assertGreater(vout_min, -0.6)
            self.assertLess(vout_min, 0.3)
            # Signed headroom asymmetry: (V+ - vout_max) - (vout_min - V-) ~= swing_high - swing_low = 1.495 V
            high_headroom = 12.0 - vout_max
            low_headroom = vout_min - 0.0
            self.assertAlmostEqual(
                high_headroom - low_headroom, 1.5 - 0.005, delta=0.15
            )


if __name__ == "__main__":
    unittest.main()
