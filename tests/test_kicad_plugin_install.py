"""Tests for importer library discovery and the PCM plugin package."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugin"
sys.path.insert(0, str(PLUGIN_DIR))
from library_install import (  # noqa: E402
    LIBRARY_PKG_DIR,
    MISSING_LIBRARY,
    PLUGIN_PKG_DIR,
    pcm_library_root,
    repo_from_config_dirs,
    resolve_library_layout,
)


def _write_checkout(repo: Path) -> None:
    (repo / "symbols").mkdir(parents=True)
    (repo / "footprints").mkdir()
    (repo / "symbols" / "AT-RES.kicad_sym").write_text(
        "(kicad_symbol_lib (version 20231120))\n", encoding="utf-8"
    )


def test_repo_from_config_dirs_reads_path_var(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write_checkout(repo)
    config = tmp_path / "kicad" / "10.0"
    config.mkdir(parents=True)
    (config / "kicad_common.json").write_text(
        json.dumps(
            {"environment": {"vars": {"KICAD_ADERBTECH_DIR": str(repo)}}}
        ),
        encoding="utf-8",
    )
    assert repo_from_config_dirs([config]) == repo.resolve()


def test_pcm_library_root_ignores_plugin_folder_name(tmp_path: Path) -> None:
    root = tmp_path / "3rdparty"
    plugin = root / "plugins" / PLUGIN_PKG_DIR
    (root / "symbols" / LIBRARY_PKG_DIR).mkdir(parents=True)
    (root / "footprints" / LIBRARY_PKG_DIR).mkdir(parents=True)
    plugin.mkdir(parents=True)
    assert pcm_library_root(plugin) == root.resolve()
    assert pcm_library_root(tmp_path) is None


def test_resolve_uses_pcm_library_when_plugin_folder_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ADERBTECH_LIB", raising=False)
    monkeypatch.delenv("KICAD_ADERBTECH_DIR", raising=False)
    monkeypatch.setattr("library_install.find_kicad_config_dirs", lambda: [])
    monkeypatch.setattr("library_install.sibling_library_checkout", lambda _start: None)

    root = tmp_path / "3rdparty"
    plugin = root / "plugins" / PLUGIN_PKG_DIR
    (root / "symbols" / LIBRARY_PKG_DIR).mkdir(parents=True)
    (root / "footprints" / LIBRARY_PKG_DIR).mkdir(parents=True)
    plugin.mkdir(parents=True)

    layout = resolve_library_layout(plugin)
    assert layout.symbols == (root / "symbols" / LIBRARY_PKG_DIR).resolve()
    assert layout.footprints == (root / "footprints" / LIBRARY_PKG_DIR).resolve()
    assert layout.downloads == plugin.resolve() / "downloads"


def test_missing_library_raises_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ADERBTECH_LIB", raising=False)
    monkeypatch.delenv("KICAD_ADERBTECH_DIR", raising=False)
    monkeypatch.setattr("library_install.find_kicad_config_dirs", lambda: [])
    monkeypatch.setattr("library_install.sibling_library_checkout", lambda _start: None)
    plugin = tmp_path / "plugins" / PLUGIN_PKG_DIR
    plugin.mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="AderbTech KiCad Library"):
        resolve_library_layout(plugin)
    with pytest.raises(FileNotFoundError, match="Plugin and Content Manager"):
        resolve_library_layout(plugin)
    assert "AderbTech KiCad Library" in MISSING_LIBRARY


def test_plugin_json_names_action_and_icons() -> None:
    plugin_json = PLUGIN_DIR / "plugin.json"
    data = json.loads(plugin_json.read_text(encoding="utf-8"))
    assert data["identifier"] == "com.aderbtech.kicad-importer"
    action = data["actions"][0]
    assert action["name"] == "AderbTech Import"
    assert action["entrypoint"] == "impart_action.py"
    assert action["show-button"] is True
    assert "icon.png" in action["icons-light"]
    assert "icon.png" in action["icons-dark"]
    icon = plugin_json.parent / "icon.png"
    assert icon.is_file() and icon.stat().st_size > 0


def test_stage_plugin_copies_toolbar_files(tmp_path: Path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from build_pcm_package import stage_plugin

    dest = tmp_path / "plugins"
    stage_plugin(dest)
    assert (dest / "plugin.json").is_file()
    assert (dest / "impart_action.py").is_file()
    assert (dest / "lcsc_library_updater.py").is_file()
    assert (dest / "aderbtech_import.py").is_file()
    assert (dest / "library_install.py").is_file()
    assert (dest / "easyeda2kicad" / "__init__.py").is_file()
    assert (dest / "ConfigHandler" / "__init__.py").is_file()
    data = json.loads((dest / "plugin.json").read_text(encoding="utf-8"))
    assert data["identifier"] == "com.aderbtech.kicad-importer"


def test_plugin_zip_contains_plugin_json_and_modules(tmp_path: Path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from build_pcm_package import build

    zip_path = build(version="2026.12.22", out_dir=tmp_path / "dist")
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert "metadata.json" in names
    assert "plugins/plugin.json" in names
    assert "plugins/impart_action.py" in names
    assert "plugins/library_install.py" in names
    assert not any(name.startswith("symbols/") for name in names)
