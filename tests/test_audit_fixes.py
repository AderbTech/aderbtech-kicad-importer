"""Unit tests for audit fixes: mandatory fields, Manufacturer CJK cleanup,
J/P connector prefix routing, classifier fixes, DigiKey API v4 & RS lookups,
and legacy pcbnew.ActionPlugin removal.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import lcsc_library_updater as updater
from lcsc_library_updater import (
    MANDATORY_FIELDS,
    _extract_property,
    classify_component,
    clean_manufacturer,
    ensure_mandatory_fields,
    is_high_power_connector,
    normalize_reference_prefix,
)
import supplier_lookup
from supplier_lookup import (
    DigiKeyClient,
    RSComponentsClient,
    SupplierPartResult,
    lookup_secondary_supplier,
)


class TestManufacturerCleanup:
    def test_strips_trailing_cjk_parens(self):
        assert clean_manufacturer("YAGEO(国巨)") == "YAGEO"
        assert clean_manufacturer("Sensirion(瑞士盛思锐)") == "Sensirion"
        assert clean_manufacturer("SKYWORKS/SILICON LABS(芯科)") == "SKYWORKS/SILICON LABS"

    def test_strips_fullwidth_cjk_parens(self):
        assert clean_manufacturer("TI（德州仪器）") == "TI"

    def test_leaves_clean_and_non_cjk_parens_intact(self):
        assert clean_manufacturer("Texas Instruments") == "Texas Instruments"
        assert clean_manufacturer("BOURNS") == "BOURNS"
        assert clean_manufacturer("NXP (USA)") == "NXP (USA)"
        assert clean_manufacturer("") == ""


class TestClassifierFixes:
    def test_other_is_reachable_for_unknown_and_empty(self):
        assert classify_component("") == "OTHER"
        assert classify_component("Unrecognised Widget XYZ") == "OTHER"
        assert classify_component("12345") == "OTHER"

    def test_fuses_varistors_buzzers_classify_as_other(self):
        assert classify_component("Polymeric PTC Resettable Fuse 16V 2A Surface Mount 1206") == "OTHER"
        assert classify_component("680V 2500A Varistor Surface Mount 4032") == "OTHER"
        assert classify_component("Buzzers Passive Magnetic 3.6V 2.7kHz 80dB") == "OTHER"

    def test_caps_sensors_modules_ics_classify_properly(self):
        assert classify_component("10uF 25V X5R 0805 Multilayer Ceramic Capacitors MLCC") == "CAP"
        assert classify_component("SHT30-DIS-B -40C~+125C 0%RH~100%RH 16bit") == "SENSOR"
        assert classify_component("ESP-WROOM-S2 2.4GHz ESP8266EX Wi-Fi") == "MODULE"
        assert classify_component("64Kbit 1MHz I2C SOIC-8 Memory RoHS") == "IC"
        assert classify_component("Transceiver 1Mbps WQFN-28 Controllers RoHS") == "IC"
        assert classify_component("7 Position Wire to Board Terminal Block Through Hole 5mm") == "CONN"


class TestReferencePrefixRouting:
    def test_standard_type_prefixes(self):
        assert normalize_reference_prefix("IC") == "U"
        assert normalize_reference_prefix("MCU") == "U"
        assert normalize_reference_prefix("PMIC") == "U"
        assert normalize_reference_prefix("MODULE") == "U"
        assert normalize_reference_prefix("SENSOR") == "U"
        assert normalize_reference_prefix("OPTO") == "U"
        assert normalize_reference_prefix("CAP") == "C"
        assert normalize_reference_prefix("RES") == "R"
        assert normalize_reference_prefix("RES", current_ref="RN") == "RN"
        assert normalize_reference_prefix("RES", description="4x 10k Resistor Array") == "RN"
        assert normalize_reference_prefix("IND") == "L"
        assert normalize_reference_prefix("FILTER") == "L"
        assert normalize_reference_prefix("DIODE") == "D"
        assert normalize_reference_prefix("LED") == "LED"
        assert normalize_reference_prefix("TRANS") == "Q"
        assert normalize_reference_prefix("RELAY") == "K"
        assert normalize_reference_prefix("SWITCH") == "SW"
        assert normalize_reference_prefix("XTAL") == "X"

    def test_other_fuse_gets_f_prefix(self):
        assert normalize_reference_prefix("OTHER", description="Polymeric PTC Resettable Fuse 2A") == "F"
        assert normalize_reference_prefix("OTHER", description="680V Varistor") == "U"

    def test_connector_j_vs_p_routing(self):
        assert is_high_power_connector("5 Position Wire to Board Terminal Block 5.08mm")
        assert is_high_power_connector("", name="WJ15EDGRC-3.81-3P")
        assert is_high_power_connector("XT60 Male Power Connector")
        assert is_high_power_connector("Connector 10A 250V 2 Position")
        assert not is_high_power_connector("USB-C Receptacle Connector 16 Position")
        assert not is_high_power_connector("Pin Header 20 Position 2.54mm Pitch 3A")

        assert normalize_reference_prefix("CONN", current_ref="CN", name="WJ15EDGRC-3.81-4P") == "P"
        assert normalize_reference_prefix("CONN", current_ref="USB", description="USB-C Receptacle") == "J"
        assert normalize_reference_prefix("CONN", current_ref="FPC", description="FFC/FPC Connector 30P") == "J"


class TestMandatoryFields:
    def test_ensure_mandatory_fields_populates_all_required_properties(self):
        raw_block = (
            '(symbol "WJ15EDGRC-3.81-2P"\n'
            '\t\t(property "Reference" "CN" (at 0 0 0))\n'
            '\t\t(property "Value" "WJ15EDGRC-3.81-2P" (at 0 0 0))\n'
            '\t\t(property "Manufacturer" "KANGNEX(康奈克斯电气)" (at 0 0 0))\n'
            '\t\t(property "MPN" "WJ15EDGRC-3.81-02P-14-00A" (at 0 0 0))\n'
            '\t\t(property "LCSC Part" "C8387" (at 0 0 0))\n'
            '\t\t(property "ki_description" "2 Position Pluggable Terminal Block" (at 0 0 0))\n'
            '\t)'
        )
        out = ensure_mandatory_fields(
            raw_block,
            comp_type="CONN",
            lcsc_part="C8387",
            supplier2="DigiKey",
            supplier2_pn="DK-1234-ND",
            price="$0.25",
            price_date="2026-12-22",
        )
        for field in MANDATORY_FIELDS:
            assert _extract_property(out, field) is not None, f"Missing {field}"
        assert _extract_property(out, "Reference") == "P"
        assert _extract_property(out, "Manufacturer") == "KANGNEX"
        assert _extract_property(out, "Description") == "2 Position Pluggable Terminal Block"
        assert _extract_property(out, "Supplier 1") == "LCSC"
        assert _extract_property(out, "Supplier 1 PN") == "C8387"
        assert _extract_property(out, "Supplier 2") == "DigiKey"
        assert _extract_property(out, "Supplier 2 PN") == "DK-1234-ND"
        assert _extract_property(out, "Price") == "$0.25"
        assert _extract_property(out, "Price Date") == "2026-12-22"


class TestSupplierLookups:
    def test_digikey_skips_gracefully_when_unconfigured(self, monkeypatch):
        monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
        monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
        client = DigiKeyClient()
        assert not client.is_configured()
        assert client.lookup_by_mpn("RC0603FR-07100KL") is None

    def test_digikey_v4_mocked_lookup(self):
        client = DigiKeyClient(
            client_id="cid",
            client_secret="csec",
            locale_site="ZA",
            locale_currency="ZAR",
        )
        token_resp = {"access_token": "tok123", "expires_in": 600}
        search_resp = {
            "SearchLocaleUsed": {"Currency": "ZAR"},
            "Products": [
                {
                    "ManufacturerProductNumber": "RC0603FR-07100KL",
                    "Manufacturer": {"Name": "YAGEO"},
                    "Description": {"ProductDescription": "RES 100K OHM 1% 1/10W 0603"},
                    "ProductVariations": [
                        {
                            "DigiKeyProductNumber": "311-100KHRCT-ND",
                            "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 1.85}],
                        }
                    ],
                }
            ],
        }
        with patch.object(supplier_lookup, "_http_post_form", return_value=token_resp), \
             patch.object(supplier_lookup, "_http_json", return_value=search_resp):
            res = client.lookup_by_mpn("RC0603FR-07100KL")

        assert res is not None
        assert res.supplier == "DigiKey"
        assert res.part_number == "311-100KHRCT-ND"
        assert res.formatted_price() == "R1.85"
        assert res.description == "RES 100K OHM 1% 1/10W 0603"
        assert len(res.price_date) == 10

    def test_rs_skips_gracefully_when_unconfigured(self, monkeypatch):
        monkeypatch.delenv("RS_API_KEY", raising=False)
        monkeypatch.delenv("RS_API_URL", raising=False)
        client = RSComponentsClient()
        assert not client.is_configured()
        assert client.lookup_by_mpn("RC0603FR-07100KL") is None

    def test_rs_mocked_lookup(self):
        client = RSComponentsClient(
            api_key="rs-key",
            api_url="https://api.rs-online.example/v1/search",
            currency="ZAR",
        )
        resp = {
            "products": [
                {
                    "rsStockNumber": "123-4567",
                    "unitPrice": 2.5,
                    "currency": "ZAR",
                    "description": "100k 0603 Resistor",
                    "manufacturer": "YAGEO",
                    "mpn": "RC0603FR-07100KL",
                }
            ]
        }
        with patch.object(supplier_lookup, "_http_json", return_value=resp):
            res = client.lookup_by_mpn("RC0603FR-07100KL")
        assert res is not None
        assert res.supplier == "RS"
        assert res.part_number == "123-4567"
        assert res.formatted_price() == "R2.50"

    def test_lookup_secondary_supplier_falls_back_to_rs(self, monkeypatch):
        monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
        monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
        monkeypatch.setenv("RS_API_KEY", "rs-key")
        monkeypatch.setenv("RS_API_URL", "https://api.rs-online.example/v1/search")
        expected = SupplierPartResult(supplier="RS", part_number="999-8888", unit_price=0.5, currency="USD", price_date="2026-12-22")
        with patch.object(RSComponentsClient, "lookup_by_mpn", return_value=expected):
            res = lookup_secondary_supplier("SOME-MPN")
        assert res == expected


def test_plugin_init_has_no_legacy_pcbnew_action_plugin():
    import ast
    init_text = (Path(__file__).resolve().parent.parent / "plugin" / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(init_text)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    class_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    assert "pcbnew" not in imported
    assert "AderbTechImportPlugin" not in class_names
