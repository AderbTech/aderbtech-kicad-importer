"""Build a KiCad PCM zip for the AderbTech importer plugin.

Creates dist/com_aderbtech_kicad-importer-<version>.zip and updates the shared
AderbTech PCM repository index in the library repo.

Usage:
    python scripts/build_pcm_package.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import time
import zipfile
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIBRARY_REPO = REPO_ROOT.parent / "aderbtech-kicad-library"
PKG_ID = "com.aderbtech.kicad-importer"
PKG_DIR = "com_aderbtech_kicad-importer"
PLUGIN_SRC = REPO_ROOT / "plugin"
KEEP_ON_UPDATE = [
    "config\\.ini",
    "plugin\\.log",
    "plugin_fallback\\.log",
    "downloads/.*",
]


def _version_today() -> str:
    return date.today().strftime("%Y.%m.%d")


def _ignore_bytecode(_dir: str, names: list[str]) -> list[str]:
    return [name for name in names if name == "__pycache__" or name.endswith(".pyc")]


def _rmtree(path: Path) -> None:
    """Remove a tree even when Windows marked copied folders read-only."""
    if not path.exists():
        return

    def _clear_readonly(func, target, _exc) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    shutil.rmtree(path, onexc=_clear_readonly)


def stage_plugin(dest: Path) -> None:
    """Copy importer runtime files into the package ``plugins/`` folder."""
    dest.mkdir(parents=True, exist_ok=True)
    for path in PLUGIN_SRC.iterdir():
        target = dest / path.name
        if path.is_dir():
            if target.exists():
                _rmtree(target)
            shutil.copytree(path, target, ignore=_ignore_bytecode)
            for copied in target.rglob("*"):
                try:
                    os.chmod(copied, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            try:
                os.chmod(target, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            except OSError:
                pass
        elif path.is_file() and path.suffix != ".pyc":
            shutil.copy2(path, target)


def _package_entry(meta: dict, version: str, zip_path: Path, sha: str, size: int) -> dict:
    return {
        **{k: meta[k] for k in (
            "name",
            "description",
            "description_full",
            "identifier",
            "type",
            "author",
            "license",
            "resources",
            "tags",
        )},
        "versions": [
            {
                "version": version,
                "status": "stable",
                "kicad_version": "10.0",
                "runtime": "ipc",
                "download_sha256": sha,
                "download_size": size,
                "download_url": zip_path.resolve().as_uri(),
                "install_size": size,
                "keep_on_update": KEEP_ON_UPDATE,
            }
        ],
    }


def update_shared_repository(entry: dict, icon_src: Path) -> Path:
    """Insert or replace this package in the library repo PCM index."""
    repo_dir = LIBRARY_REPO / "repository"
    repo_dir.mkdir(exist_ok=True)
    packages_path = repo_dir / "packages.json"
    if packages_path.exists():
        packages = json.loads(packages_path.read_text(encoding="utf-8"))
    else:
        packages = {"packages": []}
    others = [
        item for item in packages.get("packages", [])
        if item.get("identifier") != entry["identifier"]
    ]
    others.append(entry)
    others.sort(key=lambda item: item.get("identifier", ""))
    packages = {"packages": others}
    packages_path.write_text(
        json.dumps(packages, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    resources_zip = repo_dir / "resources.zip"
    existing_icons: dict[str, bytes] = {}
    if resources_zip.exists():
        with zipfile.ZipFile(resources_zip, "r") as zf:
            for name in zf.namelist():
                existing_icons[name] = zf.read(name)
    if icon_src.exists():
        existing_icons[f"{PKG_ID}/icon.png"] = icon_src.read_bytes()
    existing_icons.setdefault(
        f"{PKG_ID}/placeholder.txt",
        b"AderbTech PCM resources\n",
    )
    with zipfile.ZipFile(resources_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(existing_icons.items()):
            zf.writestr(name, data)

    repository = {
        "$schema": "https://go.kicad.org/pcm/schemas/v1",
        "name": "AderbTech KiCad repository",
        "description": "AderbTech internal KiCad libraries and plugins",
        "maintainer": {
            "name": "AderbTech",
            "contact": {"web": "https://aderbtech.com"},
        },
        "packages": {
            "url": packages_path.resolve().as_uri(),
            "sha256": hashlib.sha256(packages_path.read_bytes()).hexdigest(),
            "update_timestamp": int(time.time()),
            "update_url": packages_path.resolve().as_uri(),
        },
        "resources": {
            "url": resources_zip.resolve().as_uri(),
            "sha256": hashlib.sha256(resources_zip.read_bytes()).hexdigest(),
            "update_timestamp": int(time.time()),
            "update_url": resources_zip.resolve().as_uri(),
        },
    }
    repo_json = repo_dir / "repository.json"
    repo_json.write_text(
        json.dumps(repository, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return repo_json


def build(version: str | None = None) -> Path:
    version = version or _version_today()
    dist = REPO_ROOT / "dist"
    staging = dist / "pcm_staging" / PKG_DIR
    if staging.exists():
        _rmtree(staging)
    staging.mkdir(parents=True)

    meta = json.loads((REPO_ROOT / "metadata.json").read_text(encoding="utf-8"))
    meta["versions"] = [
        {
            "version": version,
            "status": "stable",
            "kicad_version": "10.0",
            "runtime": "ipc",
            "keep_on_update": KEEP_ON_UPDATE,
        }
    ]
    (staging / "metadata.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    resources = staging / "resources"
    resources.mkdir()
    icon_src = REPO_ROOT / "resources" / "icon.png"
    if icon_src.exists():
        shutil.copy2(icon_src, resources / "icon.png")

    stage_plugin(staging / "plugins")

    dist.mkdir(exist_ok=True)
    zip_path = dist / f"{PKG_DIR}-{version}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in staging.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(staging).as_posix())

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    size = zip_path.stat().st_size
    update_shared_repository(_package_entry(meta, version, zip_path, sha, size), icon_src)

    (REPO_ROOT / "metadata.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    print(f"Built {zip_path}")
    print(f"SHA256 {sha}")
    print(f"Size   {size} bytes")
    print()
    print("Add this repository URL in KiCad PCM → Preferences → Repositories:")
    print(f"  {(LIBRARY_REPO / 'repository' / 'repository.json').resolve().as_uri()}")
    return zip_path


if __name__ == "__main__":
    build()
