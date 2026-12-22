"""
Unit tests for read_purchase_csvs() in lcsc_library_updater.py.

Requirements: 1.1, 1.2, 1.3, 1.4, 1.5
"""
import csv
import logging
import sys
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

# Allow importing from the scripts/ directory directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))
from lcsc_library_updater import read_purchase_csvs  # noqa: E402

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CSV_HEADERS = [
    "LCSC Part Number",
    "Description",
    "Package",
    "Manufacturer",
    "Manufacture Part Number",
    "Quantity",
]


def _write_csv(path: Path, rows: list[dict]) -> None:
    """Write a CSV file with the standard LCSC headers."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_HEADERS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_valid_csv_returns_expected_parts(tmp_purchases_dir: Path) -> None:
    """Valid LCSC__*.csv returns expected part numbers with non-empty metadata.

    Requirements: 1.1, 1.2
    """
    result = read_purchase_csvs(tmp_purchases_dir)

    assert "C14675" in result
    assert "C29936" in result

    for part_number in ("C14675", "C29936"):
        meta = result[part_number]
        assert meta["description"], f"description should be non-empty for {part_number}"
        assert meta["package"], f"package should be non-empty for {part_number}"
        assert meta["manufacturer"], f"manufacturer should be non-empty for {part_number}"
        assert meta["mfr_part"], f"mfr_part should be non-empty for {part_number}"


def test_non_matching_filenames_ignored(tmp_path: Path) -> None:
    """Files that don't match LCSC__*.csv are not processed.

    Requirements: 1.1
    """
    purchases_dir = tmp_path / "lcsc_purchases"
    purchases_dir.mkdir()

    # Create files that should all be ignored
    (purchases_dir / "order.csv").write_text("some,data\n", encoding="utf-8")
    (purchases_dir / "LCSC_order.csv").write_text("some,data\n", encoding="utf-8")
    (purchases_dir / "purchase.txt").write_text("some data\n", encoding="utf-8")

    result = read_purchase_csvs(purchases_dir)

    assert result == {}


def test_duplicate_part_numbers_first_wins(tmp_path: Path) -> None:
    """When two CSV files contain the same part number, the first file (alphabetically) wins.

    Requirements: 1.3
    """
    purchases_dir = tmp_path / "lcsc_purchases"
    purchases_dir.mkdir()

    # LCSC__aaa.csv comes first alphabetically
    _write_csv(
        purchases_dir / "LCSC__aaa.csv",
        [
            {
                "LCSC Part Number": "C14675",
                "Description": "First file description",
                "Package": "0603",
                "Manufacturer": "YAGEO",
                "Manufacture Part Number": "RC0603FR-07100KL",
            }
        ],
    )

    # LCSC__zzz.csv comes second alphabetically
    _write_csv(
        purchases_dir / "LCSC__zzz.csv",
        [
            {
                "LCSC Part Number": "C14675",
                "Description": "Second file description",
                "Package": "0402",
                "Manufacturer": "Other Manufacturer",
                "Manufacture Part Number": "OTHER-PART",
            }
        ],
    )

    result = read_purchase_csvs(purchases_dir)

    # Part number should appear exactly once
    assert list(result.keys()).count("C14675") == 1
    assert len([k for k in result if k == "C14675"]) == 1

    # Description should be from the first file (alphabetically)
    assert result["C14675"]["description"] == "First file description"


def test_empty_part_number_row_skipped(tmp_path: Path) -> None:
    """Rows with an empty LCSC Part Number are not included in the output.

    Requirements: 1.5
    """
    purchases_dir = tmp_path / "lcsc_purchases"
    purchases_dir.mkdir()

    _write_csv(
        purchases_dir / "LCSC__test.csv",
        [
            {
                "LCSC Part Number": "",  # empty — should be skipped
                "Description": "Some component",
                "Package": "0603",
                "Manufacturer": "YAGEO",
                "Manufacture Part Number": "SOME-PART",
            },
            {
                "LCSC Part Number": "C99999",
                "Description": "Valid component",
                "Package": "0402",
                "Manufacturer": "Samsung",
                "Manufacture Part Number": "VALID-PART",
            },
        ],
    )

    result = read_purchase_csvs(purchases_dir)

    # The empty-part-number row must not appear
    assert "" not in result
    # The valid row should still be present
    assert "C99999" in result


def test_unreadable_file_logs_warning_and_continues(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An unreadable/corrupt file logs a warning and valid files are still processed.

    Requirements: 1.4
    """
    import pytest  # noqa: PLC0415 — imported here to satisfy type annotation above

    purchases_dir = tmp_path / "lcsc_purchases"
    purchases_dir.mkdir()

    # Valid CSV file
    _write_csv(
        purchases_dir / "LCSC__valid.csv",
        [
            {
                "LCSC Part Number": "C12345",
                "Description": "Valid resistor",
                "Package": "0603",
                "Manufacturer": "YAGEO",
                "Manufacture Part Number": "RC0603FR-0710KL",
            }
        ],
    )

    # Binary garbage — not valid CSV / UTF-8
    bad_file = purchases_dir / "LCSC__bad.csv"
    bad_file.write_bytes(b"\xff\xfe\x00\x01\x02\x03\x04\x05" * 16)

    # Ensure the logger propagates so caplog can capture it
    import logging as _logging  # noqa: PLC0415
    lcsc_logger = _logging.getLogger("lcsc_library_updater")
    lcsc_logger.propagate = True

    with caplog.at_level(logging.WARNING, logger="lcsc_library_updater"):
        result = read_purchase_csvs(purchases_dir)

    # Valid file's parts should still be returned
    assert "C12345" in result

    # A warning about the bad file should have been logged
    warning_messages = [r.message for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("LCSC__bad.csv" in msg for msg in warning_messages), (
        f"Expected a warning mentioning 'LCSC__bad.csv', got: {warning_messages}"
    )


# ---------------------------------------------------------------------------
# Property-Based Tests
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 1: CSV discovery returns only matching files
@given(filenames=st.lists(
    st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="._-"))
    .filter(lambda n: n not in (".", "..") and not n.startswith(" ") and not n.endswith(" "))
))
@settings(max_examples=100)
def test_csv_discovery_returns_only_matching_files(filenames: list) -> None:
    """Property 1: CSV discovery returns only matching files.

    For any directory containing a mix of filenames, read_purchase_csvs SHALL
    only process files whose names match the pattern LCSC__*.csv and ignore
    all others.

    Validates: Requirements 1.1
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        purchases_dir = Path(tmp_dir) / "lcsc_purchases"
        purchases_dir.mkdir()

        # Determine which filenames match the LCSC__*.csv pattern
        def is_matching(name: str) -> bool:
            return name.startswith("LCSC__") and name.endswith(".csv")

        matching_names = [n for n in filenames if is_matching(n)]
        non_matching_names = [n for n in filenames if not is_matching(n)]

        # Write a minimal valid CSV for each matching file so the parser can read it
        csv_headers = [
            "LCSC Part Number",
            "Description",
            "Package",
            "Manufacturer",
            "Manufacture Part Number",
        ]
        for i, name in enumerate(matching_names):
            file_path = purchases_dir / name
            with file_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=csv_headers)
                writer.writeheader()
                writer.writerow({
                    "LCSC Part Number": f"C{10000 + i}",
                    "Description": "Test component",
                    "Package": "0603",
                    "Manufacturer": "TestMfr",
                    "Manufacture Part Number": f"PART-{i}",
                })

        # Write non-matching files with arbitrary content (they should be ignored)
        for name in non_matching_names:
            file_path = purchases_dir / name
            file_path.write_text("this,should,be,ignored\n", encoding="utf-8")

        result = read_purchase_csvs(purchases_dir)

        # All returned part numbers must have come from matching CSV files only.
        # We verify this by checking that the result contains exactly the part
        # numbers we wrote into the matching files (no more, no less from
        # non-matching files).
        expected_part_numbers = {f"C{10000 + i}" for i in range(len(matching_names))}
        assert set(result.keys()) == expected_part_numbers, (
            f"Expected parts from matching files only: {expected_part_numbers}, "
            f"got: {set(result.keys())}"
        )


# Feature: lcsc-kicad-library-updater, Property 2: CSV parsing extracts all required fields
@given(
    row=st.fixed_dictionaries({
        "LCSC Part Number": st.from_regex(r"C\d{4,6}", fullmatch=True),
        "Description": st.text(min_size=1, max_size=100).filter(lambda s: s.strip()),
        "Package": st.text(min_size=1, max_size=50).filter(lambda s: s.strip()),
        "Manufacturer": st.text(min_size=1, max_size=100).filter(lambda s: s.strip()),
        "Manufacture Part Number": st.text(min_size=1, max_size=100).filter(lambda s: s.strip()),
    })
)
@settings(max_examples=100)
def test_csv_parsing_extracts_all_required_fields(row: dict) -> None:
    """Property 2: CSV parsing extracts all required fields.

    For any valid CSV row containing the required columns, the parsed metadata
    dict SHALL contain non-empty values for description, package, manufacturer,
    and mfr_part when those columns are non-empty in the source row.

    Validates: Requirements 1.2, 1.6
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        purchases_dir = Path(tmp_dir) / "lcsc_purchases"
        purchases_dir.mkdir()

        csv_file = purchases_dir / "LCSC__test_property2.csv"
        with csv_file.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_CSV_HEADERS, extrasaction="ignore")
            writer.writeheader()
            writer.writerow(row)

        result = read_purchase_csvs(purchases_dir)

        part_number = row["LCSC Part Number"].strip()
        assert part_number in result, (
            f"Part number {part_number!r} should be present in result"
        )

        meta = result[part_number]

        assert "description" in meta, "metadata dict must contain 'description' key"
        assert "package" in meta, "metadata dict must contain 'package' key"
        assert "manufacturer" in meta, "metadata dict must contain 'manufacturer' key"
        assert "mfr_part" in meta, "metadata dict must contain 'mfr_part' key"

        assert meta["description"], (
            f"description should be non-empty for part {part_number!r}"
        )
        assert meta["package"], (
            f"package should be non-empty for part {part_number!r}"
        )
        assert meta["manufacturer"], (
            f"manufacturer should be non-empty for part {part_number!r}"
        )
        assert meta["mfr_part"], (
            f"mfr_part should be non-empty for part {part_number!r}"
        )


# Feature: lcsc-kicad-library-updater, Property 3: Part number deduplication
@given(
    part_numbers=st.lists(st.from_regex(r"C\d+", fullmatch=True), min_size=1, max_size=20),
)
@settings(max_examples=100)
def test_part_number_deduplication(part_numbers: list) -> None:
    """Property 3: Part number deduplication.

    For any list of LCSC part numbers (including duplicates) spread across two
    CSV files, the output dict SHALL contain each part number at most once.

    Validates: Requirements 1.3
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        purchases_dir = Path(tmp_dir) / "lcsc_purchases"
        purchases_dir.mkdir()

        # Split the list in half — first half goes to file A, second half to file B.
        # Intentionally include all part_numbers in BOTH files so every entry is a
        # duplicate across the two files.
        _write_csv(
            purchases_dir / "LCSC__aaa.csv",
            [
                {
                    "LCSC Part Number": pn,
                    "Description": f"Component {pn} from file A",
                    "Package": "0603",
                    "Manufacturer": "MfrA",
                    "Manufacture Part Number": f"PART-A-{pn}",
                }
                for pn in part_numbers
            ],
        )

        _write_csv(
            purchases_dir / "LCSC__zzz.csv",
            [
                {
                    "LCSC Part Number": pn,
                    "Description": f"Component {pn} from file B",
                    "Package": "0402",
                    "Manufacturer": "MfrB",
                    "Manufacture Part Number": f"PART-B-{pn}",
                }
                for pn in part_numbers
            ],
        )

        result = read_purchase_csvs(purchases_dir)

        # The output dict keys must be unique (dicts guarantee this by definition,
        # but we also verify the count matches the number of distinct part numbers).
        unique_part_numbers = set(part_numbers)
        assert set(result.keys()) == unique_part_numbers, (
            f"Expected exactly the unique part numbers {unique_part_numbers}, "
            f"got: {set(result.keys())}"
        )

        # Each part number must appear at most once — verify via key count.
        assert len(result) == len(unique_part_numbers), (
            f"Expected {len(unique_part_numbers)} unique keys, got {len(result)}"
        )

        # First-occurrence wins: descriptions must come from file A (alphabetically first).
        for pn in unique_part_numbers:
            assert result[pn]["description"] == f"Component {pn} from file A", (
                f"Expected description from file A for {pn!r}, "
                f"got: {result[pn]['description']!r}"
            )


# Feature: lcsc-kicad-library-updater, Property 4: Rows with missing part numbers are excluded
@given(
    rows=st.lists(
        st.one_of(
            # Rows WITH a valid LCSC Part Number
            st.fixed_dictionaries({
                "LCSC Part Number": st.from_regex(r"C\d{4,6}", fullmatch=True),
                "Description": st.text(min_size=1, max_size=100),
                "Package": st.text(min_size=1, max_size=50),
                "Manufacturer": st.text(min_size=1, max_size=100),
                "Manufacture Part Number": st.text(min_size=1, max_size=100),
            }),
            # Rows WITHOUT a valid LCSC Part Number (empty or whitespace-only)
            st.fixed_dictionaries({
                "LCSC Part Number": st.one_of(
                    st.just(""),
                    st.text(max_size=5, alphabet=" \t\n"),
                ),
                "Description": st.text(min_size=1, max_size=100),
                "Package": st.text(min_size=1, max_size=50),
                "Manufacturer": st.text(min_size=1, max_size=100),
                "Manufacture Part Number": st.text(min_size=1, max_size=100),
            }),
        ),
        min_size=0,
        max_size=20,
    )
)
@settings(max_examples=100)
def test_rows_with_missing_part_numbers_are_excluded(rows: list) -> None:
    """Property 4: Rows with missing part numbers are excluded.

    For any mix of rows with and without an LCSC Part Number, the output dict
    SHALL only contain entries whose part number is non-empty after stripping
    whitespace. Rows with a missing or blank part number must never appear in
    the result.

    Validates: Requirements 1.5
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        purchases_dir = Path(tmp_dir) / "lcsc_purchases"
        purchases_dir.mkdir()

        csv_file = purchases_dir / "LCSC__test_property4.csv"
        with csv_file.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_CSV_HEADERS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

        result = read_purchase_csvs(purchases_dir)

        # No key in the result should be empty or whitespace-only
        for key in result:
            assert key.strip(), (
                f"Result contains a blank/whitespace-only part number key: {key!r}"
            )

        # Every key in the result must correspond to a row that had a non-empty
        # part number in the source data
        valid_part_numbers = {
            row["LCSC Part Number"].strip()
            for row in rows
            if row["LCSC Part Number"].strip()
        }
        for key in result:
            assert key in valid_part_numbers, (
                f"Result key {key!r} does not correspond to any valid source row"
            )
