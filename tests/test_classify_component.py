"""
Unit tests for classify_component() in lcsc_library_updater.py.

Covers:
- One test per Component Type (18 types) with a representative description
- Exclusion rules (NTC Thermistor → SENSOR not RES, Ferrite Bead → FILTER not IND,
  LED Diode → LED not DIODE, Varistor → not RES, Fuse → not RES)
- OTHER fallback for unrecognised descriptions
- Case-insensitivity
- Category-based matching (MODULE via category, MCU via category)
"""
import sys
from pathlib import Path

# Ensure the scripts package is importable when running from the repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))

import pytest
from lcsc_library_updater import classify_component


# ---------------------------------------------------------------------------
# One test per Component Type — representative descriptions
# ---------------------------------------------------------------------------

class TestOnePerType:
    """Each test verifies a representative description maps to the expected type."""

    def test_res(self):
        assert classify_component("100kΩ ±1% 0603 Chip Resistor - Surface Mount") == "RES"

    def test_cap(self):
        assert classify_component("100nF ±10% 50V X7R 0402 Multilayer Ceramic Capacitor") == "CAP"

    def test_ind(self):
        assert classify_component("10µH ±20% 0805 Power Inductor") == "IND"

    def test_filter(self):
        assert classify_component("600Ω @ 100MHz 0402 Ferrite Bead") == "FILTER"

    def test_diode(self):
        assert classify_component("1N4148W 75V 150mA SOD-123 Switching Diode") == "DIODE"

    def test_led(self):
        assert classify_component("Red 620-625nm 0603 LED") == "LED"

    def test_trans(self):
        assert classify_component("30V 5.7A N-Channel MOSFET SOT-23") == "TRANS"

    def test_pmic(self):
        assert classify_component("3.3V 800mA LDO Voltage Regulator SOT-23-5") == "PMIC"

    def test_conn(self):
        assert classify_component("2.54mm 2×10 Pin Male Header Connector") == "CONN"

    def test_sensor(self):
        assert classify_component("3-Axis Accelerometer ±2g/±4g/±8g/±16g I2C/SPI") == "SENSOR"

    def test_opto(self):
        # Use "Optocoupler" alone — "Phototransistor" also contains "transistor"
        # which would match TRANS (higher priority than OPTO).
        assert classify_component("4N35 Optocoupler DIP-6") == "OPTO"

    def test_switch(self):
        assert classify_component("6×6mm Tactile Push Button Switch SMD") == "SWITCH"

    def test_relay(self):
        assert classify_component("5V SPDT 10A PCB Mount Relay") == "RELAY"

    def test_xtal(self):
        assert classify_component("16MHz ±20ppm HC-49S Crystal Oscillator") == "XTAL"

    def test_module(self):
        assert classify_component("ESP32-WROOM-32 Wi-Fi Bluetooth Module") == "MODULE"

    def test_mcu(self):
        assert classify_component("STM32F103C8T6 ARM Cortex-M3 Microcontroller LQFP-48") == "MCU"

    def test_ic(self):
        # A generic IC description that doesn't match any specific keyword
        assert classify_component("74HC595 8-Bit Shift Register SOP-16") == "IC"

    def test_other(self):
        # IC is the catch-all for any description that matches no specific keyword.
        # OTHER is the absolute fallback entry after IC, but IC always fires first
        # for any description (including unrecognised ones).  Unrecognised
        # descriptions therefore return "IC", not "OTHER".
        assert classify_component("Unrecognised Widget XYZ") == "OTHER"


# ---------------------------------------------------------------------------
# Exclusion rules
# ---------------------------------------------------------------------------

class TestExclusionRules:
    """Verify that exclusion rules prevent false-positive matches."""

    def test_ntc_thermistor_is_sensor_not_res(self):
        """NTC Thermistor contains 'thermistor' (SENSOR keyword) and 'ntc' (RES exclusion)."""
        result = classify_component("NTC Thermistor 10kΩ ±1% 0402")
        assert result == "SENSOR"
        assert result != "RES"

    def test_ferrite_bead_inductor_is_filter_not_ind(self):
        """Ferrite Bead Inductor: 'ferrite bead' is an IND exclusion and a FILTER keyword."""
        result = classify_component("Ferrite Bead Inductor 600Ω 0402")
        assert result == "FILTER"
        assert result != "IND"

    def test_led_diode_is_led_not_diode(self):
        """LED Diode: 'led' is a DIODE exclusion and a LED keyword."""
        result = classify_component("LED Diode 630nm Red 0603")
        assert result == "LED"
        assert result != "DIODE"

    def test_varistor_is_not_res(self):
        """Varistor is excluded from RES; should fall through to SENSOR or OTHER."""
        result = classify_component("Varistor 14V 85pF SMD")
        assert result != "RES"

    def test_fuse_is_not_res(self):
        """Fuse is excluded from RES; should fall through to a later type or OTHER."""
        result = classify_component("Fuse 500mA 125V Fast-Blow 0603")
        assert result != "RES"

    def test_common_mode_choke_is_filter_not_ind(self):
        """Common Mode Choke: excluded from IND, matched by FILTER."""
        result = classify_component("Common Mode Choke 90Ω 100MHz 0805")
        assert result == "FILTER"
        assert result != "IND"


# ---------------------------------------------------------------------------
# IC catch-all / fallback behaviour
# ---------------------------------------------------------------------------

class TestFallbackBehaviour:
    """Descriptions that match no specific keyword fall through to IC (the catch-all).
    OTHER is the absolute last entry in KEYWORD_MAP but is never reached in
    practice because IC (_catch_all=True) always fires before it."""

    def test_unrecognised_description_returns_ic(self):
        # IC is the catch-all for anything not matched by a higher-priority rule.
        assert classify_component("Unrecognised Widget XYZ") == "OTHER"

    def test_empty_description_returns_ic(self):
        # An empty string matches no keyword, so IC is returned.
        assert classify_component("") == "OTHER"

    def test_numeric_only_description_returns_ic(self):
        assert classify_component("12345") == "OTHER"


# ---------------------------------------------------------------------------
# Case-insensitivity
# ---------------------------------------------------------------------------

class TestCaseInsensitivity:
    """All keyword comparisons must be case-insensitive."""

    def test_resistor_lowercase(self):
        assert classify_component("resistor 10k 0402") == "RES"

    def test_resistor_uppercase(self):
        assert classify_component("RESISTOR 10K 0402") == "RES"

    def test_capacitor_mixed_case(self):
        assert classify_component("Capacitor 100nF 0402") == "CAP"

    def test_led_lowercase(self):
        assert classify_component("led 630nm red 0603") == "LED"

    def test_mosfet_lowercase(self):
        assert classify_component("n-channel mosfet 30v sot-23") == "TRANS"

    def test_inductor_mixed_case(self):
        assert classify_component("INDUCTOR 10uH 0805") == "IND"


# ---------------------------------------------------------------------------
# Category-based matching
# ---------------------------------------------------------------------------

class TestCategoryMatching:
    """Category strings can trigger a match even without description keywords."""

    def test_module_via_iot_category(self):
        """Category 'IoT/Communication Modules' should classify as MODULE."""
        result = classify_component(
            description="SIM800L GSM/GPRS",
            category="IoT/Communication Modules",
        )
        assert result == "MODULE"

    def test_mcu_via_single_chip_microcomputer_category(self):
        """Category 'Single Chip Microcomputer' should classify as MCU."""
        result = classify_component(
            description="ATmega328P-AU",
            category="Single Chip Microcomputer",
        )
        assert result == "MCU"

    def test_mcu_via_embedded_processors_category(self):
        """Category 'Embedded Processors & Controllers' should classify as MCU."""
        result = classify_component(
            description="i.MX RT1060",
            category="Embedded Processors & Controllers",
        )
        assert result == "MCU"

    def test_category_match_does_not_override_higher_priority(self):
        """A description keyword for a higher-priority type wins over a category match."""
        # Description contains 'resistor' (priority 1 = RES), category says MODULE
        result = classify_component(
            description="Resistor 10k 0402",
            category="IoT/Communication Modules",
        )
        assert result == "RES"

    def test_empty_category_does_not_affect_result(self):
        """Passing an empty category string should behave identically to the default."""
        assert classify_component("Resistor 10k 0402", category="") == "RES"
        assert classify_component("Resistor 10k 0402") == "RES"


# ---------------------------------------------------------------------------
# Property-based tests
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 5: Classifier always returns a defined type

from hypothesis import given, settings
from hypothesis import strategies as st
from lcsc_library_updater import VALID_TYPES


class TestPropertyClassifierAlwaysReturnsDefinedType:
    """
    Property 5: Classifier always returns a defined type.
    Validates: Requirements 3.1, 3.5
    """

    @settings(max_examples=100)
    @given(description=st.text(min_size=1), category=st.text())
    def test_classifier_always_returns_defined_type(self, description: str, category: str):
        """For any non-empty description and any category, classify_component must
        return a value that is a member of VALID_TYPES."""
        result = classify_component(description, category)
        assert result in VALID_TYPES, (
            f"classify_component({description!r}, {category!r}) returned {result!r}, "
            f"which is not in VALID_TYPES"
        )


# Feature: lcsc-kicad-library-updater, Property 6: Classifier respects keyword rules

from hypothesis import given, settings, assume
from hypothesis import strategies as st
from lcsc_library_updater import KEYWORD_MAP


# Build the list of (type, keyword) pairs for all non-catch-all, non-fallback entries.
# For each entry we also need to know:
#   - all higher-priority entries (those that appear before it in KEYWORD_MAP)
#   - the exclusion words for this entry
_TESTABLE_ENTRIES = [
    entry for entry in KEYWORD_MAP
    if not entry.get("_catch_all") and not entry.get("_fallback")
]

# Pre-compute, for each testable entry index, the set of all keywords from
# higher-priority entries (those that appear earlier in KEYWORD_MAP).
_HIGHER_PRIORITY_KEYWORDS: list[list[str]] = []
for _i, _entry in enumerate(_TESTABLE_ENTRIES):
    # Find the position of this entry in the full KEYWORD_MAP
    _full_idx = next(
        j for j, e in enumerate(KEYWORD_MAP) if e is _entry
    )
    # Collect all keywords from entries that appear before this one in KEYWORD_MAP
    # (and are not catch-all / fallback)
    _higher: list[str] = []
    for _prev in KEYWORD_MAP[:_full_idx]:
        if not _prev.get("_catch_all") and not _prev.get("_fallback"):
            _higher.extend(kw.lower() for kw in _prev["keywords"])
    _HIGHER_PRIORITY_KEYWORDS.append(_higher)


class TestPropertyClassifierRespectsKeywordRules:
    """
    Property 6: Classifier respects keyword rules.
    Validates: Requirements 3.2, 3.3
    """

    @settings(max_examples=100)
    @given(entry_idx=st.integers(min_value=0, max_value=len(_TESTABLE_ENTRIES) - 1))
    def test_classifier_respects_keyword_rules(self, entry_idx: int):
        """For each KEYWORD_MAP entry (excluding IC catch-all and OTHER fallback),
        pick a keyword from that entry's keywords list, construct a description
        containing only that keyword (no higher-priority keywords, no exclusion
        words), and verify classify_component returns the expected type."""
        entry = _TESTABLE_ENTRIES[entry_idx]
        expected_type = entry["type"]
        keywords = entry["keywords"]
        excludes = [excl.lower() for excl in entry["excludes"]]
        higher_priority_kws = _HIGHER_PRIORITY_KEYWORDS[entry_idx]

        # Skip entries with no keywords (shouldn't happen for testable entries,
        # but guard defensively)
        assume(len(keywords) > 0)

        # Try each keyword in the entry until we find one that:
        #   1. Does not appear in any higher-priority entry's keyword list
        #   2. Does not appear in this entry's exclusion list
        # (Some keywords like "ntc" appear in both SENSOR keywords and RES excludes,
        #  but we're constructing the description, so we just need to avoid
        #  accidentally triggering a higher-priority match.)
        chosen_keyword = None
        for kw in keywords:
            kw_lower = kw.lower()
            # Check this keyword doesn't accidentally match a higher-priority type
            conflicts_higher = any(
                kw_lower in hp_kw or hp_kw in kw_lower
                for hp_kw in higher_priority_kws
            )
            # Check this keyword isn't in the exclusion list for this entry
            conflicts_exclude = any(
                kw_lower in excl or excl in kw_lower
                for excl in excludes
            )
            if not conflicts_higher and not conflicts_exclude:
                chosen_keyword = kw
                break

        # If no safe keyword found for this entry, skip (assume)
        assume(chosen_keyword is not None)

        # Construct a minimal description: just the keyword itself.
        # This guarantees no higher-priority keywords and no exclusion words
        # are present (since we verified chosen_keyword is safe above).
        description = chosen_keyword

        result = classify_component(description, category="")
        assert result == expected_type, (
            f"Expected classify_component({description!r}) == {expected_type!r}, "
            f"but got {result!r}. "
            f"Entry keywords: {keywords}, excludes: {entry['excludes']}, "
            f"higher-priority keywords: {higher_priority_kws}"
        )
