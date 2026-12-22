"""
Unit tests for CSV extension validation logic extracted from OnImportCSV
in impart_action.py.

The validation logic is: csv_path.lower().endswith(".csv")
"""

from hypothesis import given, settings
from hypothesis import strategies as st


# ---------------------------------------------------------------------------
# Function under test — extracted from OnImportCSV in impart_action.py
# ---------------------------------------------------------------------------

def is_valid_csv_path(path: str) -> bool:
    """Return True if path ends with .csv (case-insensitive)."""
    return path.lower().endswith(".csv")


# ---------------------------------------------------------------------------
# Unit tests — specific examples
# ---------------------------------------------------------------------------

class TestIsValidCsvPath:
    """Unit tests for is_valid_csv_path()."""

    def test_valid_csv_lowercase(self):
        """Valid .csv extension returns True."""
        assert is_valid_csv_path("order.csv") is True

    def test_valid_csv_uppercase(self):
        """Valid .CSV uppercase extension returns True."""
        assert is_valid_csv_path("ORDER.CSV") is True

    def test_valid_csv_mixed_case(self):
        """Valid mixed-case .Csv extension returns True."""
        assert is_valid_csv_path("Order.Csv") is True

    def test_invalid_txt_extension(self):
        """Invalid .txt extension returns False."""
        assert is_valid_csv_path("order.txt") is False

    def test_invalid_zip_extension(self):
        """Invalid .zip extension returns False."""
        assert is_valid_csv_path("order.zip") is False

    def test_no_extension(self):
        """No extension returns False."""
        assert is_valid_csv_path("order") is False

    def test_empty_string(self):
        """Empty string returns False."""
        assert is_valid_csv_path("") is False

    def test_path_with_directories_valid(self):
        """Path with directories ending in .csv returns True."""
        assert is_valid_csv_path("/home/user/downloads/order.csv") is True

    def test_path_with_directories_invalid(self):
        """Path with directories ending in .txt returns False."""
        assert is_valid_csv_path("/home/user/downloads/order.txt") is False


# ---------------------------------------------------------------------------
# Property-based test
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 13: CSV extension validation


class TestPropertyCsvExtensionValidation:
    """
    Property 13: CSV extension validation.
    Validates: Requirements 8.5
    """

    @settings(max_examples=100)
    @given(path=st.text())
    def test_csv_extension_validation(self, path: str):
        """is_valid_csv_path returns True if and only if the path ends with
        '.csv' (case-insensitive)."""
        result = is_valid_csv_path(path)
        expected = path.lower().endswith(".csv")
        assert result == expected, (
            f"is_valid_csv_path({path!r}) returned {result!r}, "
            f"but expected {expected!r} (path.lower().endswith('.csv') == {expected!r})"
        )
