"""Unit tests for packs/hardware/skills/skidl/scripts/{jlcpcb_search,verify_schematic}.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "packs" / "hardware" / "skills" / "skidl" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import jlcpcb_search
import verify_schematic


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class JlcpcbSearchTests(unittest.TestCase):
    def test_query_jlcpcb_parses_basic_and_extended_items(self) -> None:
        fake_payload = {
            "data": {
                "componentPageInfo": {
                    "list": [
                        {
                            "componentCode": "C25803",
                            "componentModelEn": "0603WAF1003T5E",
                            "componentBrandEn": "UNI-ROYAL",
                            "componentSpecificationEn": "0603",
                            "componentLibraryType": "base",
                            "preferredComponentFlag": False,
                            "stockCount": 50000,
                            "componentPrices": [{"productPrice": 0.0012}],
                            "dataManualUrl": "https://example.com/r.pdf",
                            "describe": "100kOhm 1% 0603",
                        }
                    ]
                }
            }
        }
        with mock.patch(
            "urllib.request.urlopen", return_value=_FakeResponse(fake_payload)
        ):
            items = jlcpcb_search.query_jlcpcb("100k 0603", page_size=5)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["lcsc"], "C25803")
        self.assertEqual(items[0]["class"], "Basic")
        self.assertEqual(items[0]["stock"], 50000)
        self.assertEqual(items[0]["unit_price_usd"], 0.0012)

    def test_query_jlcsearch_parses_fallback_items(self) -> None:
        fake_payload = {
            "components": [
                {
                    "lcsc": 14663,
                    "mfr": "CC0603KRX7R9BB104",
                    "package": "0603",
                    "is_basic": True,
                    "stock": 12000,
                    "price": 0.002,
                    "description": "100nF 50V",
                    "extra": json.dumps(
                        {
                            "manufacturer": {"name": "YAGEO"},
                            "datasheet": {"pdf": "https://example.com/c.pdf"},
                        }
                    ),
                }
            ]
        }
        with mock.patch(
            "urllib.request.urlopen", return_value=_FakeResponse(fake_payload)
        ):
            items = jlcpcb_search.query_jlcsearch("100nF 0603", limit=5)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["lcsc"], "C14663")
        self.assertEqual(items[0]["brand"], "YAGEO")
        self.assertEqual(items[0]["class"], "Basic")
        self.assertEqual(items[0]["datasheet"], "https://example.com/c.pdf")


class VerifySchematicTests(unittest.TestCase):
    def test_sexpr_and_netlist_parity_comparison(self) -> None:
        net_a = """(export (version "E")
  (components
    (comp (ref "R1") (value "10k") (libsource (lib "Device") (part "R")))
    (comp (ref "C1") (value "100nF") (libsource (lib "Device") (part "C")))
    (comp (ref "#PWR01") (value "GND") (libsource (lib "power") (part "GND")))
  )
  (nets
    (net (code "1") (name "SIG")
      (node (ref "R1") (pin "1"))
      (node (ref "C1") (pin "1"))
    )
    (net (code "2") (name "GND")
      (node (ref "R1") (pin "2"))
      (node (ref "C1") (pin "2"))
      (node (ref "#PWR01") (pin "1"))
    )
  )
)
"""
        net_b_mismatch = net_a.replace('(node (ref "C1") (pin "2"))', "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_skidl = root / "skidl.net"
            p_sch_ok = root / "sch_ok.net"
            p_sch_bad = root / "sch_bad.net"
            p_skidl.write_text(net_a, encoding="utf-8")
            p_sch_ok.write_text(net_a, encoding="utf-8")
            p_sch_bad.write_text(net_b_mismatch, encoding="utf-8")

            ok = verify_schematic.compare_netlist_parity(p_skidl, p_sch_ok)
            self.assertTrue(ok["passed"], ok)
            self.assertEqual(ok["skidl_component_count"], 2)
            self.assertEqual(ok["skidl_group_count"], 2)

            bad = verify_schematic.compare_netlist_parity(p_skidl, p_sch_bad)
            self.assertFalse(bad["passed"])
            self.assertEqual(len(bad["missing_pin_groups"]), 1)

    def test_parse_sexpr_rejects_unbalanced(self) -> None:
        with self.assertRaises(ValueError):
            verify_schematic.parse_sexpr("(export (version")


if __name__ == "__main__":
    unittest.main()
