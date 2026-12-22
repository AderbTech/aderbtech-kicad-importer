"""
Unit tests for download_component() in lcsc_library_updater.py.

Covers:
- Pre-staged directory + force=False → returns (True, None), EasyEDA API not called
- Pre-staged directory + force=True → EasyEDA API IS called
- Empty staging directory → EasyEDA API called
- API raises exception → returns (False, None), warning logged
- Property 12: Download skip is idempotent
- Successful download with fetch_key_attributes returning a string → (True, parsed_string)
- Successful download with fetch_key_attributes returning None → (True, None), warning logged
"""
import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest

# Ensure the scripts package is importable when running from the repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))

import lcsc_library_updater
from lcsc_library_updater import download_component


# ---------------------------------------------------------------------------
# Minimal kicad_sym stub content
# ---------------------------------------------------------------------------

_KICAD_SYM_STUB = """\
(kicad_symbol_lib
\t(version 20231120)
\t(generator "lcsc_library_updater")
\t(symbol "C14675"
\t\t(pin passive line (at 0 0 0) (length 2.54))
\t)
)
"""

# ---------------------------------------------------------------------------
# The mock targets: EasyEDAImporter and ImportConfig as imported in
# lcsc_library_updater.  Both must be patched because download_component
# guards on `if EasyEDAImporter is None or ImportConfig is None`.
# ---------------------------------------------------------------------------

_MOCK_IMPORTER = "lcsc_library_updater.EasyEDAImporter"
_MOCK_CONFIG   = "lcsc_library_updater.ImportConfig"
_MOCK_FETCH    = "lcsc_library_updater.fetch_key_attributes"

# Convenience context manager that patches both at once and returns the
# EasyEDAImporter mock (the one tests care about).
from contextlib import contextmanager

@contextmanager
def _patch_easyeda(fetch_return=None):
    """Patch EasyEDAImporter, ImportConfig, and fetch_key_attributes."""
    with patch(_MOCK_IMPORTER) as mock_importer_cls, \
         patch(_MOCK_CONFIG), \
         patch(_MOCK_FETCH, return_value=fetch_return):
        yield mock_importer_cls


# ---------------------------------------------------------------------------
# Helper: create a pre-staged directory with a .kicad_sym file
# ---------------------------------------------------------------------------

def _make_staged_dir(tmp_path: Path, part: str = "C14675") -> Path:
    """Create tmp_path/downloads/<part>/<part>.kicad_sym and return downloads_dir."""
    downloads_dir = tmp_path / "downloads"
    part_dir = downloads_dir / part
    part_dir.mkdir(parents=True)
    (part_dir / f"{part}.kicad_sym").write_text(_KICAD_SYM_STUB, encoding="utf-8")
    return downloads_dir


def _make_empty_staging_dir(tmp_path: Path, part: str = "C14675") -> Path:
    """Create tmp_path/downloads/<part>/ (empty) and return downloads_dir."""
    downloads_dir = tmp_path / "downloads"
    part_dir = downloads_dir / part
    part_dir.mkdir(parents=True)
    return downloads_dir


# ---------------------------------------------------------------------------
# Test 1: Pre-staged + force=False → returns (True, None), API not called
# ---------------------------------------------------------------------------

class TestPreStagedForceOff:
    """When a .kicad_sym already exists and force=False, skip the download."""

    def test_returns_true(self, tmp_path):
        downloads_dir = _make_staged_dir(tmp_path)
        with _patch_easyeda():
            result = download_component("C14675", downloads_dir, force=False)
        success, ki_description = result
        assert success is True

    def test_api_not_called(self, tmp_path):
        downloads_dir = _make_staged_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            download_component("C14675", downloads_dir, force=False)
        mock_importer_cls.assert_not_called()

    def test_import_component_not_called(self, tmp_path):
        """Verify the import_component method is also not invoked."""
        downloads_dir = _make_staged_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            download_component("C14675", downloads_dir, force=False)
        # Neither the constructor nor any method should have been called
        mock_importer_cls.assert_not_called()
        mock_importer_cls.return_value.import_component.assert_not_called()


# ---------------------------------------------------------------------------
# Test 2: Pre-staged + force=True → API IS called
# ---------------------------------------------------------------------------

class TestPreStagedForceOn:
    """When force=True, re-download even if files already exist."""

    def test_returns_true(self, tmp_path):
        downloads_dir = _make_staged_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=True)
        success, ki_description = result
        assert success is True

    def test_api_is_called(self, tmp_path):
        downloads_dir = _make_staged_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            download_component("C14675", downloads_dir, force=True)
        # EasyEDAImporter constructor should have been called once
        mock_importer_cls.assert_called_once()

    def test_import_component_called_with_part_number(self, tmp_path):
        downloads_dir = _make_staged_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            download_component("C14675", downloads_dir, force=True)
        mock_instance.import_component.assert_called_once_with("C14675")


# ---------------------------------------------------------------------------
# Test 3: Empty staging directory → API called
# ---------------------------------------------------------------------------

class TestEmptyStagingDir:
    """When the staging dir exists but has no .kicad_sym, the API must be called."""

    def test_api_is_called(self, tmp_path):
        downloads_dir = _make_empty_staging_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            download_component("C14675", downloads_dir, force=False)
        mock_importer_cls.assert_called_once()

    def test_import_component_called(self, tmp_path):
        downloads_dir = _make_empty_staging_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            download_component("C14675", downloads_dir, force=False)
        mock_instance.import_component.assert_called_once_with("C14675")

    def test_returns_true_on_success(self, tmp_path):
        downloads_dir = _make_empty_staging_dir(tmp_path)
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=False)
        success, ki_description = result
        assert success is True

    def test_staging_subdir_created_when_missing(self, tmp_path):
        """If the staging dir doesn't exist at all, it should be created."""
        downloads_dir = tmp_path / "downloads"
        # Do NOT create the part subdir — let download_component create it
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            download_component("C14675", downloads_dir, force=False)
        assert (downloads_dir / "C14675").is_dir()


# ---------------------------------------------------------------------------
# Test 4: API raises exception → returns (False, None), warning logged
# ---------------------------------------------------------------------------

class TestAPIException:
    """When EasyEDAImporter.import_component raises, return (False, None) and log WARNING."""

    def test_returns_false_on_exception(self, tmp_path):
        downloads_dir = tmp_path / "downloads"
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_instance.import_component.side_effect = RuntimeError("network error")
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=False)
        success, ki_description = result
        assert success is False

    def test_warning_logged_on_exception(self, tmp_path, caplog):
        downloads_dir = tmp_path / "downloads"
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_instance.import_component.side_effect = RuntimeError("network error")
            mock_importer_cls.return_value = mock_instance
            with caplog.at_level(logging.WARNING, logger="lcsc_library_updater"):
                download_component("C14675", downloads_dir, force=False)
        # At least one WARNING record should mention the part number
        warning_records = [
            r for r in caplog.records if r.levelno >= logging.WARNING
        ]
        assert len(warning_records) >= 1
        assert any("C14675" in r.message for r in warning_records)

    def test_warning_contains_error_info(self, tmp_path, caplog):
        downloads_dir = tmp_path / "downloads"
        with _patch_easyeda() as mock_importer_cls:
            mock_instance = MagicMock()
            mock_instance.import_component.side_effect = ValueError("bad response")
            mock_importer_cls.return_value = mock_instance
            with caplog.at_level(logging.WARNING, logger="lcsc_library_updater"):
                download_component("C14675", downloads_dir, force=False)
        warning_messages = [
            r.message for r in caplog.records if r.levelno >= logging.WARNING
        ]
        # The warning should contain some indication of the error
        assert any("bad response" in msg or "C14675" in msg for msg in warning_messages)

    def test_constructor_exception_returns_false(self, tmp_path):
        """If EasyEDAImporter constructor itself raises, return (False, None)."""
        downloads_dir = tmp_path / "downloads"
        with _patch_easyeda() as mock_importer_cls:
            mock_importer_cls.side_effect = RuntimeError("init failed")
            result = download_component("C14675", downloads_dir, force=False)
        success, ki_description = result
        assert success is False


# ---------------------------------------------------------------------------
# Test 5: Successful download with fetch_key_attributes returning a string
# ---------------------------------------------------------------------------

class TestSuccessfulDownloadWithKeyAttributes:
    """When download succeeds and fetch_key_attributes returns a string,
    download_component should return (True, parsed_string)."""

    def test_returns_tuple_with_parsed_ki_description(self, tmp_path):
        """fetch_key_attributes returns 'CAP CER 100nF 50V X7R 0603'
        → parse_key_attributes strips prefix → ki_description = '100nF 50V X7R 0603'."""
        downloads_dir = tmp_path / "downloads"
        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value="CAP CER 100nF 50V X7R 0603"):
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=False)

        success, ki_description = result
        assert success is True
        assert ki_description == "100nF 50V X7R 0603"

    def test_returns_tuple_with_single_word_prefix_stripped(self, tmp_path):
        """fetch_key_attributes returns 'RES 10kΩ 0402'
        → ki_description = '10kΩ 0402'."""
        downloads_dir = tmp_path / "downloads"
        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value="RES 10kΩ 0402"):
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=False)

        success, ki_description = result
        assert success is True
        assert ki_description == "10kΩ 0402"

    def test_returns_tuple_with_no_prefix_unchanged(self, tmp_path):
        """fetch_key_attributes returns 'UNKNOWN PART XYZ' (no known prefix)
        → ki_description = 'UNKNOWN PART XYZ' (unchanged)."""
        downloads_dir = tmp_path / "downloads"
        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value="UNKNOWN PART XYZ"):
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=False)

        success, ki_description = result
        assert success is True
        assert ki_description == "UNKNOWN PART XYZ"


# ---------------------------------------------------------------------------
# Test 6: Successful download with fetch_key_attributes returning None
# ---------------------------------------------------------------------------

class TestSuccessfulDownloadWithNoKeyAttributes:
    """When download succeeds but fetch_key_attributes returns None,
    download_component should return (True, None) and log a warning."""

    def test_returns_true_none_when_fetch_returns_none(self, tmp_path):
        """fetch_key_attributes returns None → result is (True, None)."""
        downloads_dir = tmp_path / "downloads"
        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value=None):
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            result = download_component("C14675", downloads_dir, force=False)

        success, ki_description = result
        assert success is True
        assert ki_description is None

    def test_warning_logged_when_fetch_returns_none(self, tmp_path, caplog):
        """When fetch_key_attributes returns None, a WARNING should be logged."""
        downloads_dir = tmp_path / "downloads"
        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value=None):
            mock_instance = MagicMock()
            mock_importer_cls.return_value = mock_instance
            with caplog.at_level(logging.WARNING, logger="lcsc_library_updater"):
                download_component("C14675", downloads_dir, force=False)

        warning_records = [
            r for r in caplog.records if r.levelno >= logging.WARNING
        ]
        assert len(warning_records) >= 1
        # The warning should mention the part number
        assert any("C14675" in r.message for r in warning_records)


# ---------------------------------------------------------------------------
# Property 12: Download skip is idempotent
# Validates: Requirements 2.3, 5.4
# ---------------------------------------------------------------------------

class TestProperty12DownloadSkipIsIdempotent:
    """
    Property 12: Download skip is idempotent.

    Calling download_component twice with force=False on a pre-staged directory
    should only call the API once (on the first call if not staged, then skip
    on the second call).

    Validates: Requirements 2.3, 5.4
    """

    def test_second_call_skips_api_when_already_staged(self, tmp_path):
        """
        Scenario: first call downloads (empty dir → API called), second call
        skips (file now exists → API not called again).
        """
        downloads_dir = tmp_path / "downloads"

        call_count = 0

        def fake_import_component(part_number):
            nonlocal call_count
            call_count += 1
            # Simulate the API creating the .kicad_sym file
            sym_file = downloads_dir / part_number / f"{part_number}.kicad_sym"
            sym_file.write_text(_KICAD_SYM_STUB, encoding="utf-8")

        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value=None):
            mock_instance = MagicMock()
            mock_instance.import_component.side_effect = fake_import_component
            mock_importer_cls.return_value = mock_instance

            # First call: no staging dir → API should be called
            result1 = download_component("C14675", downloads_dir, force=False)
            success1, _ = result1
            assert success1 is True
            assert call_count == 1

            # Second call: .kicad_sym now exists → API should NOT be called again
            result2 = download_component("C14675", downloads_dir, force=False)
            success2, _ = result2
            assert success2 is True
            assert call_count == 1  # still 1 — API was not called a second time

    def test_pre_staged_never_calls_api(self, tmp_path):
        """
        Scenario: directory is already staged before any call.
        Both calls should skip the API entirely.
        """
        downloads_dir = _make_staged_dir(tmp_path)

        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value=None):
            result1 = download_component("C14675", downloads_dir, force=False)
            result2 = download_component("C14675", downloads_dir, force=False)

        success1, _ = result1
        success2, _ = result2
        assert success1 is True
        assert success2 is True
        mock_importer_cls.assert_not_called()

    def test_idempotent_across_multiple_calls(self, tmp_path):
        """
        Calling download_component N times with force=False on a pre-staged
        directory should never invoke the API, regardless of N.
        """
        downloads_dir = _make_staged_dir(tmp_path)

        with patch(_MOCK_IMPORTER) as mock_importer_cls, \
             patch(_MOCK_CONFIG), \
             patch(_MOCK_FETCH, return_value=None):
            results = [
                download_component("C14675", downloads_dir, force=False)
                for _ in range(5)
            ]

        assert all(r[0] is True for r in results)
        mock_importer_cls.assert_not_called()
