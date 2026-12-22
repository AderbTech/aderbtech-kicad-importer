"""Locate the AderbTech library the importer should write into.

Pure helpers so unit tests can drive them against temporary directories without
touching the real KiCad config.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path


PATH_VAR = "ADERBTECH_LIB"
LIBRARY_PKG_DIR = "com_aderbtech_kicad-library"
PLUGIN_PKG_DIR = "com_aderbtech_kicad-importer"
MISSING_LIBRARY = (
    "Install AderbTech KiCad Library from Plugin and Content Manager."
)


def _is_repo_root(path: Path) -> bool:
    return (path / "symbols").is_dir() and (path / "footprints").is_dir()


def _is_library_checkout(path: Path) -> bool:
    symbols = path / "symbols"
    return _is_repo_root(path) and any(symbols.glob("AT-*.kicad_sym"))


def _path_from_raw(raw: str | None) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = Path(raw.strip().rstrip("\\/"))
    if _is_library_checkout(candidate) or _is_repo_root(candidate):
        return candidate.resolve()
    return None


def repo_from_environment() -> Path | None:
    """Return a library checkout named by ``ADERBTECH_LIB`` or ``KICAD_ADERBTECH_DIR``."""
    for key in ("ADERBTECH_LIB", "KICAD_ADERBTECH_DIR"):
        found = _path_from_raw(os.environ.get(key))
        if found is not None:
            return found
    return None


def repo_from_config_dirs(config_dirs: list[Path]) -> Path | None:
    """Return the library repo recorded in a KiCad ``kicad_common.json``."""
    for config_dir in config_dirs:
        common = config_dir / "kicad_common.json"
        if not common.is_file():
            continue
        try:
            data = json.loads(common.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        vars_ = data.get("environment", {}).get("vars", {})
        if not isinstance(vars_, dict):
            continue
        for key in ("ADERBTECH_LIB", "KICAD_ADERBTECH_DIR"):
            found = _path_from_raw(vars_.get(key) if isinstance(vars_.get(key), str) else None)
            if found is not None:
                return found
    return None


def sibling_library_checkout(start: Path) -> Path | None:
    """Return the neighbouring library git checkout, if this is the importer repo."""
    start = start.resolve()
    for candidate in [start, *start.parents]:
        sibling = candidate.parent / "aderbtech-kicad-library"
        if _is_library_checkout(sibling):
            return sibling.resolve()
        if candidate.name == "aderbtech-kicad-library" and _is_library_checkout(candidate):
            return candidate
    return None


class LibraryLayout:
    """Folders a new LCSC part is written into."""

    def __init__(
        self,
        symbols: Path,
        footprints: Path,
        models: Path,
        downloads: Path,
        model_prefix: str | None,
        label: str,
    ) -> None:
        self.symbols = symbols
        self.footprints = footprints
        self.models = models
        self.downloads = downloads
        self.model_prefix = model_prefix
        self.label = label

    @property
    def root(self) -> Path:
        return self.symbols.parent


def _checkout_layout(repo: Path) -> LibraryLayout:
    return LibraryLayout(
        symbols=repo / "symbols",
        footprints=repo / "footprints",
        models=repo / "3dmodels",
        downloads=repo / "downloads",
        model_prefix=None,
        label=str(repo),
    )


def _pcm_layout(root: Path, plugin_dir: Path) -> LibraryLayout:
    pkg = LIBRARY_PKG_DIR
    return LibraryLayout(
        symbols=root / "symbols" / pkg,
        footprints=root / "footprints" / pkg,
        models=root / "3dmodels" / pkg,
        downloads=plugin_dir / "downloads",
        model_prefix="${KICAD10_3RD_PARTY}/3dmodels/" + pkg,
        label=str(root / "symbols" / pkg),
    )


def resolve_library_layout(start: Path) -> LibraryLayout:
    """Find the AderbTech library this plugin should import into.

    A local checkout wins: ``ADERBTECH_LIB`` / ``KICAD_ADERBTECH_DIR``, a repo
    with ``symbols/`` and ``footprints/``, or the neighbouring library git
    checkout. Otherwise use the PCM library package. The plugin folder name is
    not required to match the library package id.
    """
    start = start.resolve()
    repo = repo_from_environment()
    if repo is None:
        for candidate in [start, *start.parents]:
            if _is_library_checkout(candidate):
                repo = candidate
                break
    if repo is None:
        repo = repo_from_config_dirs(find_kicad_config_dirs())
    if repo is None:
        repo = sibling_library_checkout(start)
    if repo is not None:
        return _checkout_layout(repo)

    pcm = pcm_library_root(start)
    if pcm is not None:
        return _pcm_layout(pcm, start)
    raise FileNotFoundError(MISSING_LIBRARY)


def pcm_library_root(plugin_dir: Path) -> Path | None:
    """Return the 3rdparty root that holds the PCM library package.

    The importer plugin lives at ``<root>/plugins/com_aderbtech_kicad-importer``.
    Lookup uses the library package folders, not the plugin directory name.
    """
    plugin_dir = plugin_dir.resolve()
    candidates = [plugin_dir, *plugin_dir.parents]
    if plugin_dir.parent.name == "plugins":
        candidates.insert(0, plugin_dir.parent.parent)
    for root in candidates:
        symbols = root / "symbols" / LIBRARY_PKG_DIR
        footprints = root / "footprints" / LIBRARY_PKG_DIR
        if symbols.is_dir() and footprints.is_dir():
            return root
    return None


def pcm_install_root(plugin_dir: Path) -> Path | None:
    """Compatibility alias for :func:`pcm_library_root`."""
    return pcm_library_root(plugin_dir)


def discover_repo_root(start: Path | None = None) -> Path:
    """Find the library repo root (directory that contains ``symbols/``)."""
    here = (start or Path(__file__)).resolve()
    layout = resolve_library_layout(here)
    return layout.root


def list_symbol_libs(repo_root: Path) -> list[str]:
    return sorted(p.stem for p in (repo_root / "symbols").glob("AT-*.kicad_sym"))


def list_footprint_libs(repo_root: Path) -> list[str]:
    footprints = repo_root / "footprints"
    if not footprints.is_dir():
        return []
    return sorted(
        p.name[: -len(".pretty")]
        for p in footprints.iterdir()
        if p.is_dir() and p.name.startswith("AT-") and p.name.endswith(".pretty")
    )


def find_kicad_config_dirs() -> list[Path]:
    """Return existing KiCad version config directories on this machine."""
    appdata = Path.home() / "AppData" / "Roaming" / "kicad"
    if not appdata.is_dir():
        return []
    dirs = [
        p
        for p in sorted(appdata.iterdir(), reverse=True)
        if p.is_dir() and re.match(r"^\d+\.\d+$", p.name)
    ]
    return dirs
