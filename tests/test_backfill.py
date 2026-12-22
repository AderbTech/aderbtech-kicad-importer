"""
Unit tests for backfill_ki_descriptions() in lcsc_library_updater.py.

Requirements: 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.9, 10.10
"""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Allow importing from the scripts/ directory directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))
from lcsc_library_updater import backfill_ki_descriptions  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_kicad_sym(symbols: list[dict]) -> str:
    """Build a .kicad_sym file content.

    Each symbol dict has:
    - name: str (symbol name)
    - lcsc_part: str | None (LCSC Part property value, or None to omit)
    - ki_description: str | None (existing ki_description value, or None to omit)
    - extra_props: list[str] (additional property lines to include)
    """
    lines = [
        "(kicad_symbol_lib",
        "\t(version 20231120)",
        '\t(generator "test")',
    ]
    for sym in symbols:
        lines.append(f'\t(symbol "{sym["name"]}"')
        lines.append("\t\t(pin passive line (at 0 0 0) (length 2.54))")
        if sym.get("lcsc_part"):
            lines.append(
                f'\t\t(property "LCSC Part" "{sym["lcsc_part"]}"'
                ' (at 0 0 0) (effects (font (size 1.27 1.27)) hide yes))'
            )
        if sym.get("ki_description"):
            lines.append(
                f'\t\t(property "ki_description" "{sym["ki_description"]}"'
                ' (at 0 0 0) (effects (font (size 1.27 1.27)) hide yes))'
            )
        for extra in sym.get("extra_props", []):
            lines.append(extra)
        lines.append("\t)")
    lines.append(")")
    return "\n".join(lines) + "\n"


def _make_sym_file(symbols_dir: Path, filename: str, symbols: list[dict]) -> Path:
    """Create an AT-*.kicad_sym file with the given symbols."""
    path = symbols_dir / filename
    path.write_text(_make_kicad_sym(symbols), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestBackfillKiDescriptions:
    """Unit tests for backfill_ki_descriptions()."""

    def test_missing_ki_description_is_backfilled(self, tmp_path):
        """Symbol missing ki_description → backfilled, count incremented.

        Requirements: 10.3, 10.4
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        _make_sym_file(
            symbols_dir,
            "AT-CAP.kicad_sym",
            [{"name": "C14675", "lcsc_part": "C14675", "ki_description": None}],
        )

        with patch(
            "lcsc_library_updater.fetch_key_attributes",
            return_value="CAP CER 100nF 50V X7R 0603",
        ):
            result = backfill_ki_descriptions(symbols_dir)

        assert result["backfilled"] == 1
        content = (symbols_dir / "AT-CAP.kicad_sym").read_text(encoding="utf-8")
        assert '(property "ki_description" "100nF 50V X7R 0603"' in content

    def test_existing_ki_description_skipped_when_force_false(self, tmp_path):
        """Symbol with existing ki_description and force=False → skipped, count incremented.

        Requirements: 10.5, 10.6
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        _make_sym_file(
            symbols_dir,
            "AT-CAP.kicad_sym",
            [
                {
                    "name": "C14675",
                    "lcsc_part": "C14675",
                    "ki_description": "100nF 50V X7R 0603",
                }
            ],
        )

        with patch(
            "lcsc_library_updater.fetch_key_attributes"
        ) as mock_fetch:
            result = backfill_ki_descriptions(symbols_dir, force=False)

        assert result["skipped"] == 1
        mock_fetch.assert_not_called()

    def test_existing_ki_description_overwritten_when_force_true(self, tmp_path):
        """Symbol with existing ki_description and force=True → overwritten, backfilled count incremented.

        Requirements: 10.7, 10.8
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        _make_sym_file(
            symbols_dir,
            "AT-CAP.kicad_sym",
            [
                {
                    "name": "C14675",
                    "lcsc_part": "C14675",
                    "ki_description": "OLD VALUE",
                }
            ],
        )

        with patch(
            "lcsc_library_updater.fetch_key_attributes",
            return_value="CAP CER 100nF 50V X7R 0603",
        ):
            result = backfill_ki_descriptions(symbols_dir, force=True)

        assert result["backfilled"] == 1
        content = (symbols_dir / "AT-CAP.kicad_sym").read_text(encoding="utf-8")
        assert '(property "ki_description" "100nF 50V X7R 0603"' in content
        assert "OLD VALUE" not in content

    def test_missing_lcsc_part_logs_warning(self, tmp_path):
        """Symbol missing 'LCSC Part' property → warning logged, warnings count incremented, symbol unchanged.

        Requirements: 10.9
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        _make_sym_file(
            symbols_dir,
            "AT-CAP.kicad_sym",
            [{"name": "C14675", "lcsc_part": None, "ki_description": None}],
        )

        with patch(
            "lcsc_library_updater.fetch_key_attributes"
        ) as mock_fetch:
            result = backfill_ki_descriptions(symbols_dir)

        assert result["warnings"] == 1
        mock_fetch.assert_not_called()

    def test_fetch_returns_none_logs_warning(self, tmp_path):
        """fetch_key_attributes returns None → warning logged, warnings count incremented, symbol unchanged.

        Requirements: 10.10
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        _make_sym_file(
            symbols_dir,
            "AT-CAP.kicad_sym",
            [{"name": "C14675", "lcsc_part": "C14675", "ki_description": None}],
        )

        with patch(
            "lcsc_library_updater.fetch_key_attributes",
            return_value=None,
        ), patch(
            "lcsc_library_updater.fetch_digikey_description",
            return_value=None,
        ):
            result = backfill_ki_descriptions(symbols_dir)

        assert result["warnings"] == 1
        content = (symbols_dir / "AT-CAP.kicad_sym").read_text(encoding="utf-8")
        assert "ki_description" not in content

    def test_empty_directory_returns_zero_counts(self, tmp_path):
        """Directory with no AT-*.kicad_sym files → returns all-zero counts.

        Requirements: 10.2
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        result = backfill_ki_descriptions(symbols_dir)

        assert result == {"backfilled": 0, "skipped": 0, "warnings": 0}

    def test_wrapper_and_header_preserved_after_backfill(self, tmp_path):
        """Wrapper and header are preserved after backfill.

        Requirements: 10.3, 10.4
        """
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir()

        _make_sym_file(
            symbols_dir,
            "AT-CAP.kicad_sym",
            [{"name": "C14675", "lcsc_part": "C14675", "ki_description": None}],
        )

        with patch(
            "lcsc_library_updater.fetch_key_attributes",
            return_value="CAP CER 100nF 50V X7R 0603",
        ):
            backfill_ki_descriptions(symbols_dir)

        content = (symbols_dir / "AT-CAP.kicad_sym").read_text(encoding="utf-8")
        assert content.startswith("(kicad_symbol_lib")
        assert "(version 20231120)" in content


# ---------------------------------------------------------------------------
# Property-based tests
# ---------------------------------------------------------------------------

import re
import tempfile

from hypothesis import given, settings
from hypothesis import strategies as st


def _strip_ki_desc_lines(content: str) -> str:
    """Remove all (property "ki_description" ...) lines from content.
    
    Removes the entire line including the leading newline+indent, preserving
    the surrounding structure.
    """
    # Match the newline+indent before the property AND the property line itself,
    # but NOT the newline after (which belongs to the next line).
    # Strip both single-line and multiline KiCad 8+ (property "ki_description" ...) blocks
    pattern = re.compile(r'\n[ \t]*\(property\s+"ki_description"(?:[^\n]*\n(?:\t\t\t[^\n]*\n)*\t\t\)|[^\n]*)')
    return pattern.sub('', content)


# Feature: lcsc-kicad-library-updater, Property 16: Backfill preserves all non-ki_description content
@given(
    st.lists(
        st.fixed_dictionaries({
            "name": st.from_regex(r'[A-Z][A-Z0-9_]{1,15}', fullmatch=True),
            "lcsc_part": st.from_regex(r'C\d{4,6}', fullmatch=True),
        }),
        min_size=1,
        max_size=3,
    )
)
@settings(max_examples=100)
def test_backfill_preserves_non_ki_description_content(symbols):
    """Property 16: Backfill preserves all non-ki_description content.

    **Validates: Requirements 10.6, 10.9**
    """
    # Deduplicate symbol names to avoid duplicate symbol names in the generated file
    unique_symbols = list({s["name"]: s for s in symbols}.values())

    with tempfile.TemporaryDirectory() as tmp_dir:
        symbols_dir = Path(tmp_dir) / "symbols"
        symbols_dir.mkdir()

        # Build symbol list dicts for _make_kicad_sym (no ki_description)
        sym_dicts = [
            {"name": s["name"], "lcsc_part": s["lcsc_part"], "ki_description": None}
            for s in unique_symbols
        ]

        sym_file = symbols_dir / "AT-RES.kicad_sym"
        sym_file.write_text(_make_kicad_sym(sym_dicts), encoding="utf-8")

        # Record content BEFORE backfill
        content_before = sym_file.read_text(encoding="utf-8")

        with patch(
            "lcsc_library_updater.fetch_key_attributes",
            return_value="RES 10kΩ 0402",
        ):
            backfill_ki_descriptions(symbols_dir)

        # Read content AFTER backfill
        content_after = sym_file.read_text(encoding="utf-8")

        # Strip ki_description lines from both and compare
        before_stripped = _strip_ki_desc_lines(content_before)
        after_stripped = _strip_ki_desc_lines(content_after)

        assert before_stripped == after_stripped, (
            "Non-ki_description content changed after backfill.\n"
            f"Before (stripped):\n{before_stripped}\n"
            f"After (stripped):\n{after_stripped}"
        )


# Feature: lcsc-kicad-library-updater, Property 17: Backfill is idempotent
@given(
    st.lists(
        st.fixed_dictionaries({
            "name": st.from_regex(r'[A-Z][A-Z0-9_]{1,15}', fullmatch=True),
            "lcsc_part": st.from_regex(r'C\d{4,6}', fullmatch=True),
        }),
        min_size=1,
        max_size=3,
    )
)
@settings(max_examples=100)
def test_backfill_is_idempotent(symbols):
    """Property 17: Backfill is idempotent.

    Running backfill_ki_descriptions twice (without --force) produces the same
    output as running it once — the second run makes no changes.

    **Validates: Requirements 10.7**
    """
    # Deduplicate symbol names to avoid duplicate symbol names in the generated file
    unique_symbols = list({s["name"]: s for s in symbols}.values())

    with tempfile.TemporaryDirectory() as tmp_dir:
        symbols_dir = Path(tmp_dir) / "symbols"
        symbols_dir.mkdir()

        # Build symbol list dicts for _make_kicad_sym (no ki_description)
        sym_dicts = [
            {"name": s["name"], "lcsc_part": s["lcsc_part"], "ki_description": None}
            for s in unique_symbols
        ]

        sym_file = symbols_dir / "AT-RES.kicad_sym"
        sym_file.write_text(_make_kicad_sym(sym_dicts), encoding="utf-8")

        with patch(
            "lcsc_library_updater.fetch_key_attributes",
            return_value="RES 10kΩ 0402",
        ):
            # First run
            backfill_ki_descriptions(symbols_dir)
            content_after_first = sym_file.read_text(encoding="utf-8")

            # Second run (same dir, same file, no force)
            backfill_ki_descriptions(symbols_dir)
            content_after_second = sym_file.read_text(encoding="utf-8")

        assert content_after_first == content_after_second, (
            "Backfill is not idempotent: second run changed the file.\n"
            f"After first run:\n{content_after_first}\n"
            f"After second run:\n{content_after_second}"
        )
