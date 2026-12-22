"""KiCad PCM packaging for the importer: version rules, index output and isolation."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
LIBRARY_REPO = REPO_ROOT.parent / "aderbtech-kicad-library"
sys.path.insert(0, str(SCRIPTS))
import build_pcm_package as pcm  # noqa: E402

VERSION_RE = re.compile(r"^\d{1,4}(\.\d{1,4}(\.\d{1,6})?)?$")
REPO_BASE = "https://raw.githubusercontent.com/AderbTech/aderbtech-kicad-library/main/repository"
DOWNLOAD = (
    "https://github.com/AderbTech/aderbtech-kicad-importer/releases/download/"
    "v2026.12.221305/com_aderbtech_kicad-importer-2026.12.221305.zip"
)


def _tracked() -> list[Path]:
    paths = [REPO_ROOT / "metadata.json"]
    lib_repo = LIBRARY_REPO / "repository"
    if lib_repo.is_dir():
        paths += [lib_repo / n for n in ("repository.json", "packages.json", "resources.zip")]
    return paths


@pytest.fixture(autouse=True)
def working_tree_untouched():
    before = {p: p.read_bytes() for p in _tracked()}
    yield
    assert {p: p.read_bytes() for p in _tracked()} == before, "test mutated tracked PCM metadata"


@pytest.mark.parametrize("bad", ["test", "2026.12.22.1", "", "v2026.12.22", "1.2.3.4", "2026.12345.1"])
def test_rejects_invalid_versions(bad: str) -> None:
    assert not pcm.is_valid_version(bad)
    with pytest.raises(pcm.VersionError):
        pcm.validate_version(bad)


@pytest.mark.parametrize("good", ["2026.12.22", "2026.12.221305", "1", "1.2", "1.2.3"])
def test_accepts_valid_versions(good: str) -> None:
    assert pcm.validate_version(good) == good


@pytest.mark.parametrize("bad", ["test", "2026.12.22.1"])
def test_cli_rejects_invalid_version(bad: str, tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "build_pcm_package.py"), "--version", bad,
         "--out-dir", str(tmp_path / "dist")],
        capture_output=True, text=True,
    )
    assert proc.returncode != 0
    assert "Invalid KiCad PCM version" in proc.stderr
    assert not (tmp_path / "dist").exists()


def test_build_rejects_invalid_version_before_writing(tmp_path: Path) -> None:
    with pytest.raises(pcm.VersionError):
        pcm.build("test", out_dir=tmp_path / "dist")
    assert not (tmp_path / "dist").exists()


def test_importer_build_with_https_urls(tmp_path: Path) -> None:
    index = tmp_path / "repository"
    lib_index = LIBRARY_REPO / "repository"
    if lib_index.is_dir():
        shutil.copytree(lib_index, index)
    else:
        index.mkdir()
    info = tmp_path / "release.json"
    zip_path = pcm.build(
        "2026.12.221305",
        download_url=DOWNLOAD,
        repo_base_url=REPO_BASE,
        out_dir=tmp_path / "dist",
        repo_dir=index,
        release_info=info,
    )
    assert zip_path.name == "com_aderbtech_kicad-importer-2026.12.221305.zip"
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        meta = json.loads(zf.read("metadata.json"))
    assert "plugins/__init__.py" in names or any(n.startswith("plugins/") for n in names)
    assert meta["versions"][0]["version"] == "2026.12.221305"

    rel = json.loads(info.read_text(encoding="utf-8"))
    assert rel["sha256"] == hashlib.sha256(zip_path.read_bytes()).hexdigest()
    assert rel["size"] == zip_path.stat().st_size
    assert rel["download_url"] == DOWNLOAD

    repository = json.loads((index / "repository.json").read_text(encoding="utf-8"))
    packages = json.loads((index / "packages.json").read_text(encoding="utf-8"))
    assert repository["packages"]["sha256"] == hashlib.sha256((index / "packages.json").read_bytes()).hexdigest()
    assert repository["resources"]["sha256"] == hashlib.sha256((index / "resources.zip").read_bytes()).hexdigest()
    for key in ("packages", "resources"):
        assert repository[key]["url"].startswith(REPO_BASE)
        assert isinstance(repository[key]["update_timestamp"], int)
        assert re.fullmatch(r"2\d\d\d-\d\d-\d\d \d\d:\d\d:\d\d", repository[key]["update_time_utc"])
    imp = next(p for p in packages["packages"] if p["identifier"] == "com.aderbtech.kicad-importer")
    v = imp["versions"][0]
    assert v["version"] == "2026.12.221305"
    assert v["download_url"] == DOWNLOAD
    assert v["download_sha256"] == rel["sha256"]
    for pkg in packages["packages"]:
        for ver in pkg["versions"]:
            assert VERSION_RE.fullmatch(ver["version"])
    if lib_index.is_dir():
        assert any(p["identifier"] == "com.aderbtech.kicad-library" for p in packages["packages"])


def test_no_update_index_writes_only_out_dir(tmp_path: Path) -> None:
    pcm.build("2026.12.22", out_dir=tmp_path / "dist", update_index=False)
    assert (tmp_path / "dist" / "com_aderbtech_kicad-importer-2026.12.22.zip").exists()
    assert not (tmp_path / "dist" / "repository").exists()


def test_committed_metadata_version_is_valid() -> None:
    meta = json.loads((REPO_ROOT / "metadata.json").read_text(encoding="utf-8"))
    for ver in meta["versions"]:
        assert VERSION_RE.fullmatch(ver["version"])
        assert ver["version"] != "test"
