"""Tier 1 pure-Python unit tests for kicad_hw (zero external binaries, <2 s)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_AGENTS_LIB = str(
    Path(__file__).resolve().parents[1]
    / "packs"
    / "hardware"
    / "skills"
    / "setup-hardware-skills"
    / "scripts"
)
if _AGENTS_LIB not in sys.path:
    sys.path.insert(0, _AGENTS_LIB)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestSexp(unittest.TestCase):
    def test_tokenize_and_parse_basic(self) -> None:
        from kicad_hw import sexp

        tree = sexp.parse('(kicad_sch (version 20250114) (generator "eeschema"))')
        self.assertEqual(tree[0], "kicad_sch")
        self.assertIsInstance(tree[0], sexp.Symbol)
        self.assertEqual(sexp.atom(tree, "version"), "20250114")
        self.assertEqual(sexp.atom(tree, "generator"), "eeschema")

    def test_escaped_strings_round_trip(self) -> None:
        from kicad_hw import sexp

        raw = r'(title_block (title "Quote \"here\" and \\ slash"))'
        tree = sexp.parse(raw)
        self.assertEqual(sexp.atom(tree, "title"), 'Quote "here" and \\ slash')
        reparsed = sexp.parse(sexp.dumps(tree))
        self.assertEqual(tree, reparsed)
        self.assertEqual(sexp.atom(reparsed, "title"), 'Quote "here" and \\ slash')

    def test_round_trip_synthetic_kicad_sch_losslessly(self) -> None:
        from kicad_hw import sexp

        text = (FIXTURES_DIR / "sample.kicad_sch").read_text(encoding="utf-8")
        tree = sexp.parse(text)
        serialized = sexp.dumps(tree)
        reparsed = sexp.parse(serialized)
        self.assertEqual(tree, reparsed)

        # Verify Symbol vs str distinction is preserved across round-trip
        def assert_types_equal(a: object, b: object) -> None:
            self.assertIs(type(a), type(b))
            if isinstance(a, list):
                self.assertEqual(len(a), len(b))
                for x, y in zip(a, b):
                    assert_types_equal(x, y)

        assert_types_equal(tree, reparsed)

    def test_round_trip_synthetic_kicad_pcb_and_sym_losslessly(self) -> None:
        from kicad_hw import sexp

        for fname in ("sample.kicad_pcb", "sample.kicad_sym"):
            text = (FIXTURES_DIR / fname).read_text(encoding="utf-8")
            tree = sexp.parse(text)
            reparsed = sexp.parse(sexp.dumps(tree))
            self.assertEqual(tree, reparsed)

    def test_query_helpers_and_set_prop(self) -> None:
        from kicad_hw import sexp

        tree = sexp.load_file(FIXTURES_DIR / "sample.kicad_sch")
        placed_syms = sexp.find_all(tree, "symbol")
        self.assertEqual(len(placed_syms), 1)
        r1 = placed_syms[0]
        self.assertEqual(sexp.atom(r1, "lib_id"), "Device:R")
        self.assertEqual(sexp.get_prop(r1, "Reference"), "R1")
        self.assertEqual(sexp.get_prop(r1, "Value"), "10k")
        self.assertEqual(
            sexp.get_prop(r1, "Footprint"), "Resistor_SMD:R_0805_2012Metric"
        )
        self.assertEqual(sexp.get_prop(r1, "LCSC"), "C17414")
        self.assertIsNone(sexp.get_prop(r1, "Missing"))
        self.assertEqual(sexp.get_prop(r1, "Missing", "fallback"), "fallback")

        props = sexp.get_props(r1)
        self.assertEqual(props["Reference"], "R1")
        self.assertEqual(props["LCSC"], "C17414")

        self.assertTrue(sexp.set_prop(r1, "Value", "22k"))
        self.assertEqual(sexp.get_prop(r1, "Value"), "22k")
        self.assertFalse(sexp.set_prop(r1, "NonExistent", "x"))

        # Recursive search
        all_pins = sexp.find_all(tree, "pin", recursive=True)
        self.assertGreaterEqual(len(all_pins), 4)
        first_wire = sexp.find_first(tree, "wire")
        self.assertIsNotNone(first_wire)

    def test_parse_errors_raise_sexp_error(self) -> None:
        from kicad_hw import sexp

        for bad in ("", "   ", "(unclosed", "(a (b)", '(a "unterminated)', "(a) (b)"):
            with self.assertRaises(sexp.SexpError):
                sexp.parse(bad)

        # parse_all allows multiple top-level expressions
        multi = sexp.parse_all("(a 1) (b 2)")
        self.assertEqual(len(multi), 2)


class TestToolchain(unittest.TestCase):
    def test_find_repo_root_from_nested_subdir(self) -> None:
        from kicad_hw import toolchain

        nested = FIXTURES_DIR
        root = toolchain.find_repo_root(nested)
        self.assertTrue(
            (
                root
                / "packs"
                / "hardware"
                / "skills"
                / "setup-hardware-skills"
                / "scripts"
                / "kicad_hw"
            ).is_dir()
        )
        self.assertEqual(root, Path(__file__).resolve().parents[1])

    def test_find_repo_root_in_temp_tree(self) -> None:
        from kicad_hw import toolchain

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / ".agents" / "skills").mkdir(parents=True)
            deep = base / "boards" / "sub" / "scripts"
            deep.mkdir(parents=True)
            self.assertEqual(toolchain.find_repo_root(deep), base)

    def test_add_skill_scripts(self) -> None:
        from kicad_hw import toolchain

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            scripts_dir = base / ".agents" / "skills" / "demo-skill" / "scripts"
            scripts_dir.mkdir(parents=True)

            orig_path = list(sys.path)
            try:
                added = toolchain.add_skill_scripts("demo-skill", repo_root=base)
                self.assertEqual(added, [scripts_dir])
                self.assertIn(str(scripts_dir), sys.path)
            finally:
                sys.path[:] = orig_path

    def test_find_skill_dir_falls_back_to_sibling_skills_root(self) -> None:
        from kicad_hw import toolchain

        with tempfile.TemporaryDirectory() as tmp:
            empty_repo = Path(tmp).resolve()
            (empty_repo / ".git").mkdir()
            found = toolchain.find_skill_dir("kicad-pcb-layout", repo_root=empty_repo)
            self.assertIsNotNone(found)
            self.assertEqual(found, toolchain.SKILLS_ROOT / "kicad-pcb-layout")
            dfm = toolchain.find_skill_script(
                "kicad-pcb-layout", "pcb_dfm_lint.py", repo_root=empty_repo
            )
            self.assertIsNotNone(dfm)
            self.assertTrue(dfm.is_file())

    def test_strip_benign_kicad_stderr(self) -> None:
        from kicad_hw import toolchain

        noisy = "08:57:39\u202fPM: Error: Directory '/Users/x/Library/Preferences/kicad/10.0' couldn't be created (error 17: File exists)\nFontconfig warning: \"/opt/homebrew/etc/fonts/conf.d/48-guessfamily.conf\", line 19: invalid attribute 'xsi:nil'\nReal error: schematic file not found"
        cleaned = toolchain.strip_benign_kicad_stderr(noisy)
        self.assertEqual(cleaned, "Real error: schematic file not found")

    def test_find_kicad_happy_script(self) -> None:
        from kicad_hw import toolchain

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / ".agents" / "lib").mkdir(parents=True)
            target = (
                base
                / ".agents"
                / "skills"
                / "kicad"
                / "scripts"
                / "analyze_schematic.py"
            )
            target.parent.mkdir(parents=True)
            target.write_text("# stub\n", encoding="utf-8")

            self.assertEqual(
                toolchain.find_kicad_happy_script(
                    "kicad", "analyze_schematic.py", repo_root=base
                ),
                target,
            )
            self.assertIsNone(
                toolchain.find_kicad_happy_script(
                    "kicad", "nonexistent.py", repo_root=base
                )
            )

    def test_find_kicad_python_env_override(self) -> None:
        from kicad_hw import toolchain

        with mock.patch.dict(os.environ, {"KICAD_PYTHON": sys.executable}):
            found = toolchain.find_kicad_python()
            self.assertEqual(found, Path(sys.executable))

    def test_find_rasterizer_darwin_and_linux_mocked(self) -> None:
        from kicad_hw import toolchain

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(
                shutil,
                "which",
                side_effect=lambda cmd: "/usr/bin/sips" if cmd == "sips" else None,
            ),
        ):
            self.assertEqual(toolchain.find_rasterizer(), "sips")

        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(
                shutil,
                "which",
                side_effect=lambda cmd: (
                    "/usr/bin/pdftoppm" if cmd == "pdftoppm" else None
                ),
            ),
            mock.patch("importlib.util.find_spec", return_value=object()),
        ):
            self.assertEqual(toolchain.find_rasterizer(), "pdftoppm+pil")

        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(shutil, "which", return_value=None),
        ):
            self.assertIsNone(toolchain.find_rasterizer())


class TestNetlist(unittest.TestCase):
    def test_parse_synthetic_netlist(self) -> None:
        from kicad_hw import netlist

        text = (FIXTURES_DIR / "sample.net").read_text(encoding="utf-8")
        nl = netlist.parse_netlist_sexp(text)

        self.assertEqual(set(nl.components.keys()), {"U1", "R1", "R_DNP"})
        self.assertEqual(set(nl.nets.keys()), {"+12V", "GND", "/Filter/STAGE_OUT"})

        # Multi-unit IC
        u1 = nl.components["U1"]
        self.assertEqual(u1.value, "TL074H")
        self.assertEqual(u1.footprint, "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm")
        self.assertEqual(u1.lib, "Amplifier_Operational")
        self.assertEqual(u1.part, "TL074")
        self.assertEqual(u1.properties["LCSC"], "C2878713")
        self.assertEqual(u1.properties["MPN"], "TL074HIDR")
        self.assertEqual(u1.properties["Manufacturer"], "Texas Instruments")
        self.assertEqual(u1.properties["JLCPCB_Class"], "extended")
        self.assertFalse(u1.dnp)
        self.assertEqual(u1.pins["4"], "+12V")
        self.assertEqual(u1.pins["11"], "GND")
        self.assertEqual(u1.pins["1"], "/Filter/STAGE_OUT")
        self.assertEqual(u1.pins["5"], "/Filter/STAGE_OUT")

        # Hierarchical sheet component
        r1 = nl.components["R1"]
        self.assertEqual(r1.sheet_path, "/Filter/")
        self.assertEqual(r1.properties["LCSC"], "C17414")
        self.assertEqual(r1.pins["1"], "/Filter/STAGE_OUT")
        self.assertEqual(r1.pins["2"], "GND")

        # DNP component
        r_dnp = nl.components["R_DNP"]
        self.assertTrue(r_dnp.dnp)
        self.assertTrue(r_dnp.exclude_from_bom)

        # Convenience helpers
        self.assertEqual(nl.pin_net("U1", "4"), "+12V")
        self.assertIsNone(nl.pin_net("U1", "99"))
        self.assertEqual(
            nl.connected_components("/Filter/STAGE_OUT"), ["R1", "R_DNP", "U1"]
        )
        self.assertEqual(nl.nets["+12V"].net_class, "Power")


class TestFabPresets(unittest.TestCase):
    def test_canonical_ids_and_short_aliases(self) -> None:
        from kicad_hw import fab_presets

        self.assertEqual(
            fab_presets.list_presets(),
            ["jlcpcb-2layer-std", "jlcpcb-4layer-std", "pcbway-2layer-std"],
        )
        self.assertEqual(
            fab_presets.resolve_preset_id("jlcpcb-2layer"), "jlcpcb-2layer-std"
        )
        self.assertEqual(
            fab_presets.resolve_preset_id("jlcpcb-4layer"), "jlcpcb-4layer-std"
        )
        self.assertEqual(
            fab_presets.resolve_preset_id("pcbway-2layer"), "pcbway-2layer-std"
        )
        self.assertEqual(
            fab_presets.resolve_preset_id("JLCPCB-2LAYER-STD"), "jlcpcb-2layer-std"
        )

        jlc2 = fab_presets.get_preset("jlcpcb-2layer")
        self.assertEqual(jlc2.id, "jlcpcb-2layer-std")
        self.assertGreaterEqual(jlc2.min_via_diameter_mm, 0.60)
        self.assertGreaterEqual(jlc2.min_via_drill_mm, 0.30)
        self.assertGreaterEqual(jlc2.min_via_annular_width_mm, 0.15)
        self.assertGreaterEqual(jlc2.min_track_width_mm, 0.15)
        self.assertGreaterEqual(jlc2.min_clearance_mm, 0.15)
        self.assertGreaterEqual(jlc2.min_copper_edge_clearance_mm, 0.30)

        with self.assertRaises(KeyError):
            fab_presets.get_preset("unknown-fab-99layer")

    def test_read_validate_and_seed_kicad_pro(self) -> None:
        from kicad_hw import fab_presets

        rules = fab_presets.read_kicad_pro_rules(FIXTURES_DIR / "sample.kicad_pro")
        self.assertAlmostEqual(rules.min_track_width_mm or 0.0, 0.12)
        self.assertAlmostEqual(rules.min_via_diameter_mm or 0.0, 0.5)
        self.assertAlmostEqual(rules.min_via_annular_width_mm or 0.0, 0.1)
        self.assertIn("Power", rules.net_classes)
        self.assertAlmostEqual(rules.net_classes["Power"]["track_width"], 0.5)

        # Synthetic fixture has sub-floor rules vs jlcpcb-2layer-std
        violations = fab_presets.validate_rules_against_preset(rules, "jlcpcb-2layer")
        self.assertGreater(len(violations), 0)

        # Seed a copy and verify all floors are now met and Power netclass is preserved
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "test.kicad_pro"
            shutil.copy2(FIXTURES_DIR / "sample.kicad_pro", dst)
            fab_presets.seed_kicad_pro_rules(dst, "jlcpcb-2layer")

            seeded_rules = fab_presets.read_kicad_pro_rules(dst)
            self.assertEqual(
                fab_presets.validate_rules_against_preset(
                    seeded_rules, "jlcpcb-2layer-std"
                ),
                [],
            )
            self.assertAlmostEqual(
                seeded_rules.net_classes["Power"]["track_width"], 0.5
            )
            self.assertGreaterEqual(seeded_rules.default_via_diameter_mm or 0.0, 0.60)
            self.assertGreaterEqual(seeded_rules.default_via_drill_mm or 0.0, 0.30)

            # Seeding a brand-new nonexistent .kicad_pro creates a valid JSON file
            fresh = Path(tmp) / "fresh.kicad_pro"
            fab_presets.seed_kicad_pro_rules(fresh, "pcbway-2layer")
            data = json.loads(fresh.read_text(encoding="utf-8"))
            self.assertIn("board", data)
            self.assertIn("net_settings", data)
            fresh_rules = fab_presets.read_kicad_pro_rules(fresh)
            self.assertEqual(
                fab_presets.validate_rules_against_preset(
                    fresh_rules, "pcbway-2layer-std"
                ),
                [],
            )


class TestMechanicalAnchors(unittest.TestCase):
    def test_catalog_loading_default_extra_and_empty_fallback(self) -> None:
        from kicad_hw import mechanical_anchors as ma

        # Default catalog loads eurorack_parts.json
        cat = ma.load_anchor_catalog()
        jack_fp = "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles"
        power_fp = "Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical"
        self.assertTrue(ma.is_verified_panel_anchor(jack_fp, cat))
        # panel_cutout_mm == 0.0 -> NOT a verified panel-mounted anchor
        self.assertFalse(ma.is_verified_panel_anchor(power_fp, cat))
        self.assertFalse(
            ma.is_verified_panel_anchor("Resistor_SMD:R_0603_1608Metric", cat)
        )

        # Graceful empty fallback when default catalog is absent (non-Eurorack repo)
        with tempfile.TemporaryDirectory() as tmp:
            missing_default = Path(tmp) / "missing.json"
            empty_cat = ma.load_anchor_catalog(default_catalog=missing_default)
            self.assertEqual(empty_cat, {})
            self.assertFalse(ma.is_verified_panel_anchor(jack_fp, empty_cat))

            # --extra-catalog merges custom entries
            extra_path = Path(tmp) / "extra.json"
            extra_path.write_text(
                json.dumps(
                    {
                        "parts": [
                            {
                                "id": "Custom_Switch",
                                "footprint": "Custom:Panel_Switch_Vertical",
                                "panel_cutout_mm": 6.0,
                            },
                            {
                                "id": "Non_Panel_Header",
                                "footprint": "Custom:Internal_Header",
                                "panel_cutout_mm": 0.0,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            merged = ma.load_anchor_catalog(extra_catalog=extra_path)
            self.assertTrue(ma.is_verified_panel_anchor(jack_fp, merged))
            self.assertTrue(
                ma.is_verified_panel_anchor("Custom:Panel_Switch_Vertical", merged)
            )
            self.assertFalse(
                ma.is_verified_panel_anchor("Custom:Internal_Header", merged)
            )

            with self.assertRaises(FileNotFoundError):
                ma.load_anchor_catalog(extra_catalog=Path(tmp) / "nope.json")

    def test_fab_bbox_extraction_all_primitives_and_ignores_text(self) -> None:
        from kicad_hw import mechanical_anchors as ma
        from kicad_hw import sexp

        fp_sexp = """
        (footprint "Custom:MultiPrim"
            (layer "F.Cu")
            (at 100 50 0)
            (property "Reference" "J1" (at 0 -50) (layer "F.Fab"))
            (fp_text user "HUGE_TEXT" (at 99 99) (layer "F.Fab"))
            (fp_line (start -4.5 -5.0) (end 4.5 -5.0) (layer "F.Fab"))
            (fp_rect (start -4.0 -2.0) (end 4.0 3.0) (layer "F.Fab"))
            (fp_circle (center 0 0) (end 2.0 0) (layer "B.Fab"))
            (fp_arc (start 0 -4.0) (mid 4.0 0) (end 0 4.0) (layer "F.Fab"))
            (fp_poly (pts (xy -3.0 5.5) (xy 3.0 5.5) (xy 0.0 6.0)) (layer "F.Fab"))
            (fp_rect (start -20 -20) (end 20 20) (layer "F.CrtYd"))
        )
        """
        fp = sexp.parse(fp_sexp)
        bbox = ma.extract_fp_fab_bbox(fp, 100.0, 50.0, 0.0)
        self.assertIsNotNone(bbox)
        assert bbox is not None
        self.assertAlmostEqual(bbox[0], 95.5, places=4)
        self.assertAlmostEqual(bbox[1], 45.0, places=4)
        self.assertAlmostEqual(bbox[2], 104.5, places=4)
        self.assertAlmostEqual(bbox[3], 56.0, places=4)

        # Text-only footprint returns None
        text_only = sexp.parse(
            '(footprint "Custom:NoFab" (layer "F.Cu") (at 10 10 0) '
            '(fp_text user "NO_GEOM" (at 0 0) (layer "F.Fab")))'
        )
        self.assertIsNone(ma.extract_fp_fab_bbox(text_only, 10.0, 10.0, 0.0))

        # Rotation by 90 deg rotates (-4.5, -5.0) -> (-5.0, +4.5) in KiCad Y-down CCW
        rect_fp = sexp.parse(
            '(footprint "Custom:Rect" (layer "F.Cu") (at 100 50 90) '
            '(fp_rect (start -4.5 -2.0) (end 4.5 2.0) (layer "F.Fab")))'
        )
        rot_bbox = ma.extract_fp_fab_bbox(rect_fp, 100.0, 50.0, 90.0)
        self.assertIsNotNone(rot_bbox)
        assert rot_bbox is not None
        self.assertAlmostEqual(rot_bbox[0], 98.0, places=4)
        self.assertAlmostEqual(rot_bbox[1], 45.5, places=4)
        self.assertAlmostEqual(rot_bbox[2], 102.0, places=4)
        self.assertAlmostEqual(rot_bbox[3], 54.5, places=4)

    def test_edge_margin_air_gap_and_drc_matching(self) -> None:
        from kicad_hw import mechanical_anchors as ma
        from kicad_hw import sexp

        board = (100.0, 100.0, 119.8, 200.0)
        self.assertAlmostEqual(
            ma.fab_edge_margin_mm((100.4, 110.0, 109.4, 121.0), board), 0.4, places=4
        )
        self.assertAlmostEqual(
            ma.fab_edge_margin_mm((100.0, 110.0, 109.0, 121.0), board), 0.0, places=4
        )
        self.assertAlmostEqual(
            ma.fab_edge_margin_mm((99.8, 110.0, 108.8, 121.0), board), -0.2, places=4
        )

        # 2-wide WQP-PJ398SM at 9.8 mm pitch -> 9.0 mm bodies -> 0.8 mm air gap
        self.assertAlmostEqual(
            ma.fab_air_gap_mm(
                (100.4, 110.0, 109.4, 121.0), (110.2, 110.0, 119.2, 121.0)
            ),
            0.8,
            places=4,
        )
        # Flush touching -> 0.0 mm
        self.assertAlmostEqual(
            ma.fab_air_gap_mm((0.0, 0.0, 9.0, 10.0), (9.0, 0.0, 18.0, 10.0)),
            0.0,
            places=4,
        )
        # Overlapping -> negative overlap depth
        self.assertAlmostEqual(
            ma.fab_air_gap_mm((0.0, 0.0, 9.0, 10.0), (8.5, 0.0, 17.5, 10.0)),
            -0.5,
            places=4,
        )

        # DRC UUID + Footprint <ref> fallback matching
        pcb_root = sexp.parse(
            """(kicad_pcb
                (footprint "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles"
                    (layer "F.Cu") (uuid "uuid-j2") (at 104.9 115.0)
                    (property "Reference" "J2" (at 0 0) (layer "F.SilkS"))
                    (fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
                )
                (footprint "Connector_Audio:Jack_3.5mm_QingPu_WQP-PJ398SM_Vertical_CircularHoles"
                    (layer "F.Cu") (uuid "uuid-j3") (at 114.7 115.0)
                    (property "Reference" "J3" (at 0 0) (layer "F.SilkS"))
                    (fp_rect (start -4.5 -5.5) (end 4.5 5.5) (layer "F.Fab"))
                )
            )"""
        )
        cat = ma.load_anchor_catalog()
        by_uuid, by_ref = ma.index_pcb_footprints(pcb_root, cat)

        m_uuid = ma.match_drc_item_to_footprint(
            {"uuid": "uuid-j2", "description": "other"}, by_uuid, by_ref
        )
        self.assertIsNotNone(m_uuid)
        assert m_uuid is not None
        self.assertEqual(m_uuid.ref, "J2")

        m_ref = ma.match_drc_item_to_footprint(
            {"uuid": "missing", "description": "Footprint J3"}, by_uuid, by_ref
        )
        self.assertIsNotNone(m_ref)
        assert m_ref is not None
        self.assertEqual(m_ref.ref, "J3")

        self.assertIsNone(
            ma.match_drc_item_to_footprint(
                {"description": "Track on F.Cu"}, by_uuid, by_ref
            )
        )


class TestCandidateSkillRootsDiscovery(unittest.TestCase):
    """Ticket 03: _candidate_skill_roots() discovery across env, repo plugins, and global roots."""

    def test_candidate_skill_roots_priority_and_discovery(self) -> None:
        from kicad_hw import toolchain

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            env_root = base / "env_skills"
            env_root.mkdir()
            repo = base / "repo"
            repo_plugin_skills = repo / ".agents" / "plugins" / "my-hw" / "skills"
            repo_plugin_skills.mkdir(parents=True)
            fake_home = base / "home"
            gemini_skills = fake_home / ".gemini" / "config" / "skills"
            gemini_plugin_skills = (
                fake_home
                / ".gemini"
                / "config"
                / "plugins"
                / "domesticmouse-hardware"
                / "skills"
            )
            gemini_skills.mkdir(parents=True)
            gemini_plugin_skills.mkdir(parents=True)

            with (
                mock.patch.dict(os.environ, {"KICAD_HW_SKILLS_DIRS": str(env_root)}),
                mock.patch.object(Path, "home", return_value=fake_home),
            ):
                roots = toolchain._candidate_skill_roots(repo_root=repo)

            resolved = [r.resolve() for r in roots]
            self.assertEqual(resolved[0], env_root.resolve())
            self.assertIn(repo_plugin_skills.resolve(), resolved)
            self.assertIn(toolchain.SKILLS_ROOT.resolve(), resolved)
            self.assertIn(gemini_skills.resolve(), resolved)
            self.assertIn(gemini_plugin_skills.resolve(), resolved)
            # Priority ordering: env < repo-plugin < sibling < gemini-config < gemini-plugin
            self.assertLess(
                resolved.index(env_root.resolve()),
                resolved.index(repo_plugin_skills.resolve()),
            )
            self.assertLess(
                resolved.index(repo_plugin_skills.resolve()),
                resolved.index(toolchain.SKILLS_ROOT.resolve()),
            )
            self.assertLess(
                resolved.index(toolchain.SKILLS_ROOT.resolve()),
                resolved.index(gemini_skills.resolve()),
            )
            self.assertLess(
                resolved.index(gemini_skills.resolve()),
                resolved.index(gemini_plugin_skills.resolve()),
            )


if __name__ == "__main__":
    unittest.main()
