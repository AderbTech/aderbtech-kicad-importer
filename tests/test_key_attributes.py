"""
Unit tests for fetch_key_attributes() and parse_key_attributes()
in lcsc_library_updater.py.

Covers:
- fetch_key_attributes returns a string on HTTP success
- fetch_key_attributes returns None on HTTP error
- fetch_key_attributes returns None when Key Attributes section not found
- parse_key_attributes strips multi-word prefix
- parse_key_attributes strips single-word prefix
- parse_key_attributes prefers multi-word over single-word (when applicable)
- parse_key_attributes returns full string when no prefix matches
- fetch_key_attributes calls time.sleep with the request_delay value
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure the scripts package is importable when running from the repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))

import pytest
import lcsc_library_updater as _updater_module
from lcsc_library_updater import ALL_PREFIXES, fetch_key_attributes, parse_key_attributes


# ---------------------------------------------------------------------------
# Helper: build a fake _requests module so tests work even when the real
# 'requests' package is not installed in the test environment.
# ---------------------------------------------------------------------------

def _make_mock_requests(response=None, side_effect=None):
    """Return a MagicMock that mimics the requests module.

    If *side_effect* is given, calling .get() raises that exception.
    Otherwise .get() returns *response*.
    """
    mock_requests = MagicMock()
    if side_effect is not None:
        mock_requests.get.side_effect = side_effect
    else:
        mock_requests.get.return_value = response
    # Expose a RequestException class so callers can reference it
    mock_requests.exceptions = MagicMock()
    mock_requests.exceptions.RequestException = Exception
    return mock_requests


# ---------------------------------------------------------------------------
# Tests for fetch_key_attributes
# ---------------------------------------------------------------------------

class TestFetchKeyAttributes:
    """Tests for the fetch_key_attributes() function."""

    def test_returns_string_on_http_success(self):
        """fetch_key_attributes returns a non-None string when HTTP succeeds and
        the Key Attributes pattern is found in the response HTML."""
        html_with_key_attrs = (
            '<html><body>'
            '"productIntroEn":"CAP CER 100nF 50V X7R 0603"'
            '</body></html>'
        )
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = html_with_key_attrs
        mock_response.raise_for_status = MagicMock()

        mock_requests = _make_mock_requests(response=mock_response)

        with patch.object(_updater_module, "_requests", mock_requests), \
             patch("lcsc_library_updater.time.sleep"):
            result = fetch_key_attributes("C14675")

        assert result is not None
        assert isinstance(result, str)

    def test_returns_none_on_http_error(self):
        """fetch_key_attributes returns None when requests.get raises an exception."""
        mock_requests = _make_mock_requests(side_effect=Exception("connection error"))

        with patch.object(_updater_module, "_requests", mock_requests), \
             patch("lcsc_library_updater._fetch_key_attributes_from_jlcpcb", return_value=None), \
             patch("lcsc_library_updater.time.sleep"):
            result = fetch_key_attributes("C14675")

        assert result is None

    def test_returns_none_when_key_attributes_not_found(self):
        """fetch_key_attributes returns None when the response HTML contains no
        recognisable Key Attributes section."""
        html_without_key_attrs = (
            '<html><body>'
            '<p>Some product page with no key attributes data</p>'
            '</body></html>'
        )
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = html_without_key_attrs
        mock_response.raise_for_status = MagicMock()

        mock_requests = _make_mock_requests(response=mock_response)

        with patch.object(_updater_module, "_requests", mock_requests), \
             patch("lcsc_library_updater._fetch_key_attributes_from_jlcpcb", return_value=None), \
             patch("lcsc_library_updater.time.sleep"):
            result = fetch_key_attributes("C14675")

        assert result is None

    def test_calls_time_sleep_with_request_delay(self):
        """fetch_key_attributes calls time.sleep with the request_delay value."""
        html_with_key_attrs = (
            '<html><body>'
            '"productIntroEn":"CAP CER 100nF 50V X7R 0603"'
            '</body></html>'
        )
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = html_with_key_attrs
        mock_response.raise_for_status = MagicMock()

        mock_requests = _make_mock_requests(response=mock_response)

        with patch.object(_updater_module, "_requests", mock_requests), \
             patch("lcsc_library_updater.time.sleep") as mock_sleep:
            fetch_key_attributes("C14675", request_delay=1.5)

        mock_sleep.assert_called_once_with(1.5)


# ---------------------------------------------------------------------------
# Tests for parse_key_attributes
# ---------------------------------------------------------------------------

class TestParseKeyAttributes:
    """Tests for the parse_key_attributes() pure function."""

    def test_strips_multi_word_prefix(self):
        """parse_key_attributes strips a recognised multi-word prefix.
        'CAP CER 100nF 50V X7R 0603' → '100nF 50V X7R 0603'
        """
        result = parse_key_attributes("CAP CER 100nF 50V X7R 0603")
        assert result == "100nF 50V X7R 0603"

    def test_strips_single_word_prefix(self):
        """parse_key_attributes strips a recognised single-word prefix.
        'RES 10kΩ 0402' → '10kΩ 0402'
        """
        result = parse_key_attributes("RES 10kΩ 0402")
        assert result == "10kΩ 0402"

    def test_prefers_multi_word_over_single_word(self):
        """parse_key_attributes uses single-word TRANS for 'TRANS NPN ...' because
        'TRANS NPN' is not in the multi-word prefix list (intentionally excluded so
        that NPN/PNP tokens are preserved in the output).
        'TRANS NPN 160V 600mA SOT-23' → 'NPN 160V 600mA SOT-23'
        This verifies single-word TRANS is used (since TRANS NPN is not in multi-word list).
        """
        result = parse_key_attributes("TRANS NPN 160V 600mA SOT-23")
        assert result == "NPN 160V 600mA SOT-23"

    def test_returns_full_string_when_no_prefix_matches(self):
        """parse_key_attributes returns the full string unchanged when no prefix matches.
        'UNKNOWN PART XYZ' → 'UNKNOWN PART XYZ'
        """
        result = parse_key_attributes("UNKNOWN PART XYZ")
        assert result == "UNKNOWN PART XYZ"


# ---------------------------------------------------------------------------
# Property-based tests for parse_key_attributes
# ---------------------------------------------------------------------------

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis import assume


# Feature: lcsc-kicad-library-updater, Property 14: parse_key_attributes always returns non-empty for non-empty input
class TestParseKeyAttributesProperties:
    """Property-based tests for parse_key_attributes()."""

    @settings(max_examples=100)
    @given(st.text(min_size=1))
    def test_parse_key_attributes_non_empty_for_non_empty_input(self, key_attributes: str):
        """**Validates: Requirements 9.10**

        Property 14: parse_key_attributes always returns a non-empty string
        when given a non-empty input string.
        """
        result = parse_key_attributes(key_attributes)
        assert len(result) > 0


    # Feature: lcsc-kicad-library-updater, Property 15: parse_key_attributes strips recognised prefixes correctly

    @settings(max_examples=100)
    @given(
        prefix=st.sampled_from(ALL_PREFIXES),
        remainder=st.from_regex(r'[a-z0-9][^\n]*', fullmatch=True),
    )
    def test_parse_key_attributes_strips_known_prefix(self, prefix: str, remainder: str):
        """**Validates: Requirements 9.3, 9.4**

        Property 15 (sub-property 1): For strings that begin with a recognised
        prefix followed by a space and a lowercase/digit-starting remainder,
        parse_key_attributes returns the remainder unchanged.
        """
        input_str = f"{prefix} {remainder}"
        result = parse_key_attributes(input_str)
        assert result == remainder

    @settings(max_examples=100)
    @given(key_attributes=st.text())
    def test_parse_key_attributes_no_prefix_returns_original(self, key_attributes: str):
        """**Validates: Requirements 9.3, 9.4**

        Property 15 (sub-property 2): For strings that do not start with any
        recognised prefix, parse_key_attributes returns the full string unchanged.
        """
        assume(
            not any(
                key_attributes.upper().startswith(p.upper() + " ") or key_attributes.upper() == p.upper()
                for p in ALL_PREFIXES
            )
        )
        result = parse_key_attributes(key_attributes)
        assert result == key_attributes
