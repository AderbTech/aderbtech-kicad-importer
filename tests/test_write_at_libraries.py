"""
Unit tests for write_at_libraries() in lcsc_library_updater.py.

Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7
"""
import logging
import sys
from pathlib import Path

import pytest

# Allow importing from the scripts/ directory directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))
from lcsc_library_updater import write_at_libraries  # noqa: E402

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_sym_stub(symbol_name: str) -> str:
    """Return a minimal valid .kicad_sym file content for a single symbol."""
    return (
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        '\t(generator "test")\n'
        f'\t(symbol "{symbol_name}"\n'
        "\t\t(pin passive line (at 0 0 0) (length 2.54))\n"
        "\t)\n"
        ")\n"
    )


def _stage_part(downloads_dir: Path, part_number: str, symbol_name: str | None = None) -> None:
    """Create a staged .kicad_sym stub for *part_number* under *downloads_dir*."""
    if symbol_name is None:
        symbol_name = part_number
    part_dir = downloads_dir / part_number
    part_dir.mkdir(parents=True, exist_ok=True)
    (part_dir / f"{part_number}.kicad_sym").write_text(
        _make_sym_stub(symbol_name), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_single_component_creates_at_res_with_correct_wrapper(tmp_path: Path) -> None:
    """Single component → creates AT-RES.kicad_sym with correct KiCad wrapper.

    Requirements: 4.1, 4.5
    """
    downloads_dir = tmp_path / "downloads"
    symbols_dir = tmp_path / "symbols"
    _stage_part(downloads_dir, "C14675")

    classified = {"C14675": {"type": "RES", "description": "100kΩ Resistor"}}
    written = write_at_libraries(classified, downloads_dir, symbols_dir)

    output_file = symbols_dir / "AT-RES.kicad_sym"
    assert output_file in written, "AT-RES.kicad_sym should be in the returned list"
    assert output_file.exists(), "AT-RES.kicad_sym should exist on disk"

    content = output_file.read_text(encoding="utf-8")
    assert content.startswith("(kicad_symbol_lib"), (
        "File must start with (kicad_symbol_lib"
    )
    assert "(version 20231120)" in content, (
        "File must contain (version 20231120)"
    )
    assert '"C14675"' in content, "Symbol C14675 should be present in the file"


def test_two_components_different_types_creates_two_files(tmp_path: Path) -> None:
    """Two components of different types → creates two separate .kicad_sym files.

    Requirements: 4.1, 4.2
    """
    downloads_dir = tmp_path / "downloads"
    symbols_dir = tmp_path / "symbols"
    _stage_part(downloads_dir, "C14675")  # RES
    _stage_part(downloads_dir, "C29936")  # CAP

    classified = {
        "C14675": {"type": "RES", "description": "100kΩ Resistor"},
        "C29936": {"type": "CAP", "description": "100nF Capacitor"},
    }
    written = write_at_libraries(classified, downloads_dir, symbols_dir)

    res_file = symbols_dir / "AT-RES.kicad_sym"
    cap_file = symbols_dir / "AT-CAP.kicad_sym"

    assert res_file.exists(), "AT-RES.kicad_sym should be created"
    assert cap_file.exists(), "AT-CAP.kicad_sym should be created"
    assert res_file in written
    assert cap_file in written

    # Each file should only contain its own symbol
    res_content = res_file.read_text(encoding="utf-8")
    cap_content = cap_file.read_text(encoding="utf-8")
    assert '"C14675"' in res_content
    assert '"C29936"' not in res_content
    assert '"C29936"' in cap_content
    assert '"C14675"' not in cap_content


def test_merge_preserves_existing_symbols_and_appends_new(tmp_path: Path) -> None:
    """Merge with pre-existing library → existing symbols preserved, new symbol appended.

    Requirements: 4.3
    """
    downloads_dir = tmp_path / "downloads"
    symbols_dir = tmp_path / "symbols"
    symbols_dir.mkdir(parents=True)

    # Pre-populate AT-RES.kicad_sym with an existing symbol
    existing_lib = symbols_dir / "AT-RES.kicad_sym"
    existing_lib.write_text(_make_sym_stub("EXISTING_SYM"), encoding="utf-8")

    # Stage a new part
    _stage_part(downloads_dir, "C14675")

    classified = {"C14675": {"type": "RES", "description": "100kΩ Resistor"}}
    write_at_libraries(classified, downloads_dir, symbols_dir)

    content = existing_lib.read_text(encoding="utf-8")
    assert '"EXISTING_SYM"' in content, "Pre-existing symbol must be preserved"
    assert '"C14675"' in content, "New symbol must be appended"


def test_duplicate_symbol_name_appears_exactly_once(tmp_path: Path) -> None:
    """Duplicate symbol name → skipped, file contains the symbol exactly once.

    Requirements: 4.4
    """
    downloads_dir = tmp_path / "downloads"
    symbols_dir = tmp_path / "symbols"
    symbols_dir.mkdir(parents=True)

    # Pre-populate AT-RES.kicad_sym with DUPE_SYM already present
    existing_lib = symbols_dir / "AT-RES.kicad_sym"
    existing_lib.write_text(_make_sym_stub("DUPE_SYM"), encoding="utf-8")

    # Stage a part whose symbol name is DUPE_SYM
    _stage_part(downloads_dir, "C14675", symbol_name="DUPE_SYM")

    classified = {"C14675": {"type": "RES", "description": "100kΩ Resistor"}}
    write_at_libraries(classified, downloads_dir, symbols_dir)

    content = existing_lib.read_text(encoding="utf-8")
    # Count occurrences of the symbol name in the file
    occurrences = content.count('"DUPE_SYM"')
    assert occurrences == 1, (
        f"DUPE_SYM should appear exactly once, but found {occurrences} occurrences"
    )


def test_missing_staged_sym_logs_warning_and_skips(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Missing staged .kicad_sym → warning logged, part skipped, no crash.

    Requirements: 4.6
    """
    downloads_dir = tmp_path / "downloads"
    symbols_dir = tmp_path / "symbols"
    # Do NOT stage any file for C99999

    classified = {"C99999": {"type": "RES", "description": "Missing part"}}

    import logging as _logging
    lcsc_logger = _logging.getLogger("lcsc_library_updater")
    lcsc_logger.propagate = True

    with caplog.at_level(logging.WARNING, logger="lcsc_library_updater"):
        # Should not raise
        written = write_at_libraries(classified, downloads_dir, symbols_dir)

    # No output file should be created (the only part was skipped)
    output_file = symbols_dir / "AT-RES.kicad_sym"
    assert not output_file.exists(), (
        "AT-RES.kicad_sym should NOT be created when the only part is missing"
    )

    # A WARNING must have been logged mentioning the missing part
    warning_messages = [r.message for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("C99999" in msg for msg in warning_messages), (
        f"Expected a warning mentioning C99999, got: {warning_messages}"
    )


def test_empty_classified_components_creates_no_files(tmp_path: Path) -> None:
    """Empty classified_components dict → no .kicad_sym files created.

    Requirements: 4.7
    """
    downloads_dir = tmp_path / "downloads"
    symbols_dir = tmp_path / "symbols"
    symbols_dir.mkdir(parents=True)

    written = write_at_libraries({}, downloads_dir, symbols_dir)

    sym_files = list(symbols_dir.glob("*.kicad_sym"))
    assert sym_files == [], (
        f"No .kicad_sym files should be created for empty input, found: {sym_files}"
    )
    assert written == [], "Return value should be an empty list"


# ---------------------------------------------------------------------------
# Property-Based Tests (Hypothesis)
# ---------------------------------------------------------------------------

import tempfile
from hypothesis import given, settings
from hypothesis import strategies as st

from lcsc_library_updater import VALID_TYPES  # noqa: E402


# ---------------------------------------------------------------------------
# Property 7: Library writer produces valid KiCad 8 format
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 7: Library writer produces valid KiCad 8 format
@given(
    part_numbers=st.lists(
        st.from_regex(r'C\d{4,6}', fullmatch=True),
        min_size=1,
        max_size=5,
    ),
    comp_type=st.sampled_from(sorted(VALID_TYPES)),
)
@settings(max_examples=100)
def test_property_7_library_writer_produces_valid_kicad8_format(
    part_numbers: list,
    comp_type: str,
) -> None:
    """Property 7: Library writer produces valid KiCad 8 format.

    For any non-empty set of staged components, every .kicad_sym file written
    by write_at_libraries SHALL begin with (kicad_symbol_lib and contain
    (version 20231120).

    Validates: Requirements 4.5
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"

        # Deduplicate part numbers (Hypothesis may generate duplicates)
        unique_parts = list(dict.fromkeys(part_numbers))

        # Stage a .kicad_sym stub for each part number
        for part in unique_parts:
            _stage_part(downloads_dir, part, symbol_name=part)

        classified = {part: {"type": comp_type} for part in unique_parts}

        written = write_at_libraries(classified, downloads_dir, symbols_dir)

        # Every written file must start with (kicad_symbol_lib and contain version
        for path in written:
            content = path.read_text(encoding="utf-8")
            assert content.startswith("(kicad_symbol_lib"), (
                f"{path.name} must start with (kicad_symbol_lib"
            )
            assert "(version 20231120)" in content, (
                f"{path.name} must contain (version 20231120)"
            )


# ---------------------------------------------------------------------------
# Property 8: Library writer does not create empty files
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 8: Library writer does not create empty files
@given(
    present_types=st.lists(
        st.sampled_from(sorted(VALID_TYPES)),
        min_size=1,
        max_size=5,
    ),
)
@settings(max_examples=100)
def test_property_8_library_writer_does_not_create_empty_files(
    present_types: list,
) -> None:
    """Property 8: Library writer does not create empty files.

    For any set of classified components, write_at_libraries SHALL NOT create
    a .kicad_sym file for a Component Type that has zero components assigned.

    Validates: Requirements 4.7
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"

        # Determine which types are absent
        present_set = set(present_types)
        absent_types = VALID_TYPES - present_set

        # Stage one part per present type
        classified = {}
        for i, comp_type in enumerate(present_set):
            part = f"C{10000 + i}"
            _stage_part(downloads_dir, part, symbol_name=part)
            classified[part] = {"type": comp_type}

        write_at_libraries(classified, downloads_dir, symbols_dir)

        # No file should exist for absent types
        for comp_type in absent_types:
            absent_file = symbols_dir / f"AT-{comp_type}.kicad_sym"
            assert not absent_file.exists(), (
                f"AT-{comp_type}.kicad_sym should NOT be created when no components "
                f"are classified as {comp_type}"
            )


# ---------------------------------------------------------------------------
# Property 9: Library merge preserves existing symbols
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 9: Library merge preserves existing symbols
@given(
    existing_names=st.lists(
        st.from_regex(r'[A-Z][A-Z0-9_]{1,20}', fullmatch=True),
        min_size=1,
        max_size=5,
    ),
)
@settings(max_examples=100)
def test_property_9_library_merge_preserves_existing_symbols(
    existing_names: list,
) -> None:
    """Property 9: Library merge preserves existing symbols.

    For any pre-existing AT-RES.kicad_sym containing symbol names S, after
    write_at_libraries adds new symbols, all names in S SHALL still be present.

    Validates: Requirements 4.3
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"
        symbols_dir.mkdir(parents=True)

        # Deduplicate existing names (Hypothesis may generate duplicates)
        unique_existing = list(dict.fromkeys(existing_names))

        # Build a pre-existing AT-RES.kicad_sym with multiple symbols
        existing_content = (
            "(kicad_symbol_lib\n"
            "\t(version 20231120)\n"
            '\t(generator "test")\n'
        )
        for name in unique_existing:
            existing_content += (
                f'\t(symbol "{name}"\n'
                "\t\t(pin passive line (at 0 0 0) (length 2.54))\n"
                "\t)\n"
            )
        existing_content += ")\n"

        existing_lib = symbols_dir / "AT-RES.kicad_sym"
        existing_lib.write_text(existing_content, encoding="utf-8")

        # Stage a new part that does NOT conflict with existing names
        new_part = "C99001"
        new_sym_name = "NEW_SYMBOL_PROP9"
        _stage_part(downloads_dir, new_part, symbol_name=new_sym_name)

        classified = {new_part: {"type": "RES"}}
        write_at_libraries(classified, downloads_dir, symbols_dir)

        updated_content = existing_lib.read_text(encoding="utf-8")

        # All original symbol names must still be present
        for name in unique_existing:
            assert f'"{name}"' in updated_content, (
                f'Pre-existing symbol "{name}" was lost after merge'
            )


# ---------------------------------------------------------------------------
# Property 10: Library writer deduplicates symbols
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 10: Library writer deduplicates symbols
@given(
    sym_name=st.from_regex(r'[A-Z][A-Z0-9_]{1,20}', fullmatch=True),
    part_number=st.from_regex(r'C\d{4,6}', fullmatch=True),
)
@settings(max_examples=100)
def test_property_10_library_writer_deduplicates_symbols(
    sym_name: str,
    part_number: str,
) -> None:
    """Property 10: Library writer deduplicates symbols.

    When write_at_libraries is called twice with the same component, the symbol
    name SHALL appear exactly once in the output file.

    Validates: Requirements 4.4
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"

        # Stage the part once
        _stage_part(downloads_dir, part_number, symbol_name=sym_name)

        classified = {part_number: {"type": "RES"}}

        # Run write_at_libraries twice with the same component
        write_at_libraries(classified, downloads_dir, symbols_dir)
        write_at_libraries(classified, downloads_dir, symbols_dir)

        output_file = symbols_dir / "AT-RES.kicad_sym"
        assert output_file.exists(), "AT-RES.kicad_sym should exist after two runs"

        content = output_file.read_text(encoding="utf-8")
        occurrences = content.count(f'"{sym_name}"')
        assert occurrences == 1, (
            f'Symbol "{sym_name}" should appear exactly once, found {occurrences}'
        )


# ---------------------------------------------------------------------------
# Property 11: Downloads staging area is preserved
# ---------------------------------------------------------------------------

# Feature: lcsc-kicad-library-updater, Property 11: Downloads staging area is preserved
@given(
    part_numbers=st.lists(
        st.from_regex(r'C\d{4,6}', fullmatch=True),
        min_size=1,
        max_size=5,
    ),
)
@settings(max_examples=100)
def test_property_11_downloads_staging_area_is_preserved(
    part_numbers: list,
) -> None:
    """Property 11: Downloads staging area is preserved.

    The set of files in downloads/ SHALL be identical before and after calling
    write_at_libraries (no files added, removed, or modified).

    Validates: Requirements 5.3
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"

        # Deduplicate part numbers
        unique_parts = list(dict.fromkeys(part_numbers))

        # Stage a .kicad_sym stub for each part
        for part in unique_parts:
            _stage_part(downloads_dir, part, symbol_name=part)

        # Record the state of downloads/ before the call
        files_before = {
            str(p.relative_to(downloads_dir)): p.read_bytes()
            for p in downloads_dir.rglob("*")
            if p.is_file()
        }

        classified = {part: {"type": "RES"} for part in unique_parts}
        write_at_libraries(classified, downloads_dir, symbols_dir)

        # Record the state of downloads/ after the call
        files_after = {
            str(p.relative_to(downloads_dir)): p.read_bytes()
            for p in downloads_dir.rglob("*")
            if p.is_file()
        }

        assert files_before == files_after, (
            "downloads/ directory was modified by write_at_libraries. "
            f"Before: {set(files_before)}, After: {set(files_after)}"
        )


# ---------------------------------------------------------------------------
# Tests for ki_description injection (Requirements 9.5, 9.6)
# ---------------------------------------------------------------------------


def _make_sym_stub_with_mpn(symbol_name: str, mpn: str) -> str:
    """Return a minimal valid .kicad_sym file content with an MPN property."""
    return (
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        '\t(generator "test")\n'
        f'\t(symbol "{symbol_name}"\n'
        "\t\t(pin passive line (at 0 0 0) (length 2.54))\n"
        f'\t\t(property "MPN" "{mpn}" (at 0 0 0) (effects (font (size 1.27 1.27)) hide yes))\n'
        "\t)\n"
        ")\n"
    )


class TestKiDescriptionInjection:
    """Tests for ki_description property injection via write_at_libraries.

    Requirements: 9.5, 9.6
    """

    def test_ki_descriptions_dict_injects_ki_description_property(self, tmp_path: Path) -> None:
        """ki_descriptions dict provided → ki_description property appears in output .kicad_sym.

        Requirements: 9.5
        """
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"
        _stage_part(downloads_dir, "C14675", symbol_name="RC0603FR-07100KL")

        classified = {
            "C14675": {
                "type": "RES",
                "description": "100kΩ Resistor",
                "mfr_part": "RC0603FR-07100KL",
            }
        }
        write_at_libraries(
            classified,
            downloads_dir,
            symbols_dir,
            ki_descriptions={"C14675": "100kΩ 0603 1%"},
        )

        output_file = symbols_dir / "AT-RES.kicad_sym"
        assert output_file.exists(), "AT-RES.kicad_sym should be created"

        content = output_file.read_text(encoding="utf-8")
        assert '(property "ki_description" "100kΩ 0603 1%"' in content, (
            "ki_description property should be present in the output file"
        )

    def test_mpn_preserved_alongside_ki_description(self, tmp_path: Path) -> None:
        """MPN property is preserved alongside ki_description in output.

        Requirements: 9.5, 9.6
        """
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"

        # Stage a symbol that already has an MPN property
        part_dir = downloads_dir / "C14675"
        part_dir.mkdir(parents=True, exist_ok=True)
        (part_dir / "C14675.kicad_sym").write_text(
            _make_sym_stub_with_mpn("RC0603FR-07100KL", "RC0603FR-07100KL"),
            encoding="utf-8",
        )

        classified = {
            "C14675": {
                "type": "RES",
                "description": "100kΩ Resistor",
                "mfr_part": "RC0603FR-07100KL",
            }
        }
        write_at_libraries(
            classified,
            downloads_dir,
            symbols_dir,
            ki_descriptions={"C14675": "100kΩ 0603 1%"},
        )

        output_file = symbols_dir / "AT-RES.kicad_sym"
        assert output_file.exists(), "AT-RES.kicad_sym should be created"

        content = output_file.read_text(encoding="utf-8")
        assert '(property "MPN" "RC0603FR-07100KL"' in content, (
            "MPN property should be preserved in the output file"
        )
        assert '(property "ki_description" "100kΩ 0603 1%"' in content, (
            "ki_description property should also be present in the output file"
        )

    def test_ki_descriptions_none_does_not_inject_ki_description(self, tmp_path: Path) -> None:
        """ki_descriptions=None → output does not contain ki_description property.

        Requirements: 9.5
        """
        downloads_dir = tmp_path / "downloads"
        symbols_dir = tmp_path / "symbols"
        _stage_part(downloads_dir, "C14675", symbol_name="RC0603FR-07100KL")

        classified = {
            "C14675": {
                "type": "RES",
                "description": "100kΩ Resistor",
                "mfr_part": "RC0603FR-07100KL",
            }
        }
        # Call without ki_descriptions (defaults to None)
        write_at_libraries(classified, downloads_dir, symbols_dir)

        output_file = symbols_dir / "AT-RES.kicad_sym"
        assert output_file.exists(), "AT-RES.kicad_sym should be created"

        content = output_file.read_text(encoding="utf-8")
        assert '(property "ki_description"' not in content, (
            "ki_description property should NOT be present when ki_descriptions=None"
        )
