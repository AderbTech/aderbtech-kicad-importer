r"""Build a KiCad PCM zip for the AderbTech importer plugin.

Creates dist/com_aderbtech_kicad-importer-<version>.zip and updates the shared
AderbTech PCM repository index in the library repo.

Usage:
    python scripts/build_pcm_package.py                     # local build, file:/// URLs
    python scripts/build_pcm_package.py --version 2026.12.22 \
        --download-url https://github.com/AderbTech/aderbtech-kicad-importer/releases/download/v2026.12.22/com_aderbtech_kicad-importer-2026.12.22.zip \
        --repo-base-url https://raw.githubusercontent.com/AderbTech/aderbtech-kicad-library/main/repository
    python scripts/build_pcm_package.py --no-update-index --release-info dist/importer-release.json

Versions must match KiCad PCM's pattern ^\d{1,4}(\.\d{1,4}(\.\d{1,6})?)?$
(e.g. 2026.12.22 or 2026.12.221305; never "test" or four-part 2026.12.22.1).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import zipfile
from datetime import date, datetime, timezone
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

VERSION_PATTERN = r"^\d{1,4}(\.\d{1,4}(\.\d{1,6})?)?$"
VERSION_RE = re.compile(VERSION_PATTERN)


class VersionError(ValueError):
    """Raised when a version string is not a valid KiCad PCM version."""


def is_valid_version(version: object) -> bool:
    return isinstance(version, str) and VERSION_RE.fullmatch(version) is not None


def validate_version(version: str) -> str:
    if not is_valid_version(version):
        raise VersionError(
            f"Invalid KiCad PCM version {version!r}: must match {VERSION_PATTERN} "
            "(e.g. 2026.12.22 or 2026.12.221305; not 'test' or 2026.12.22.1)."
        )
    return version


def _version_today() -> str:
    return date.today().strftime("%Y.%m.%d")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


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


def _dump_json(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def stage_plugin(dest: Path) -> None:
    """Copy importer runtime files into the package plugins/ folder."""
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


def _package_entry(
    meta: dict, version: str, download_url: str, sha: str, size: int
) -> dict:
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
                "download_url": download_url,
                "install_size": size,
                "keep_on_update": KEEP_ON_UPDATE,
            }
        ],
    }


def _check_index_versions(packages: dict) -> None:
    for item in packages.get("packages", []):
        for ver in item.get("versions", []):
            if not is_valid_version(ver.get("version")):
                raise VersionError(
                    f"packages.json entry {item.get('identifier')!r} has invalid "
                    f"version {ver.get('version')!r} (must match {VERSION_PATTERN})."
                )


def update_shared_repository(
    entry: dict,
    icon_src: Path | None,
    repo_dir: Path | None = None,
    repo_base_url: str | None = None,
) -> Path:
    """Insert or replace this package in the library repo PCM index."""
    repo_dir = Path(repo_dir) if repo_dir else LIBRARY_REPO / "repository"
    repo_dir.mkdir(parents=True, exist_ok=True)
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
    _check_index_versions(packages)
    _dump_json(packages, packages_path)

    resources_zip = repo_dir / "resources.zip"
    existing_icons: dict[str, bytes] = {}
    if resources_zip.exists():
        with zipfile.ZipFile(resources_zip, "r") as zf:
            for name in zf.namelist():
                existing_icons[name] = zf.read(name)
    if icon_src is not None and icon_src.exists():
        existing_icons[f"{PKG_ID}/icon.png"] = icon_src.read_bytes()
    existing_icons.setdefault(
        f"{PKG_ID}/placeholder.txt",
        b"AderbTech PCM resources\n",
    )
    with zipfile.ZipFile(resources_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(existing_icons.items()):
            zf.writestr(name, data)

    if repo_base_url:
        base = repo_base_url.rstrip("/")
        packages_url = f"{base}/packages.json"
        resources_url = f"{base}/resources.zip"
    else:
        packages_url = packages_path.resolve().as_uri()
        resources_url = resources_zip.resolve().as_uri()
    now = _utc_now()
    stamp = int(now.timestamp())
    stamp_utc = now.strftime("%Y-%m-%d %H:%M:%S")
    repository = {
        "$schema": "https://go.kicad.org/pcm/schemas/v1",
        "name": "AderbTech KiCad repository",
        "description": "AderbTech internal KiCad libraries and plugins",
        "maintainer": {
            "name": "AderbTech",
            "contact": {"web": "https://aderbtech.com"},
        },
        "packages": {
            "url": packages_url,
            "sha256": hashlib.sha256(packages_path.read_bytes()).hexdigest(),
            "update_timestamp": stamp,
            "update_time_utc": stamp_utc,
        },
        "resources": {
            "url": resources_url,
            "sha256": hashlib.sha256(resources_zip.read_bytes()).hexdigest(),
            "update_timestamp": stamp,
            "update_time_utc": stamp_utc,
        },
    }
    repo_json = repo_dir / "repository.json"
    _dump_json(repository, repo_json)
    return repo_json


def build(
    version: str | None = None,
    *,
    download_url: str | None = None,
    repo_base_url: str | None = None,
    out_dir: Path | str | None = None,
    repo_dir: Path | str | None = None,
    update_index: bool | None = None,
    update_metadata: bool | None = None,
    release_info: Path | str | None = None,
) -> Path:
    """Build the importer PCM zip.

    Defaults reproduce the original behaviour: zip in dist/, the shared index in
    ../aderbtech-kicad-library/repository updated with file:/// URLs, and
    metadata.json updated. Passing out_dir or repo_dir (e.g. from tests)
    redirects output and, unless overridden, leaves the tracked metadata.json
    and the library repo's index alone. update_index=False skips the index.
    """
    version = validate_version(version or _version_today())
    isolated = out_dir is not None or repo_dir is not None
    dist = Path(out_dir) if out_dir is not None else REPO_ROOT / "dist"
    if repo_dir is not None:
        index_dir: Path | None = Path(repo_dir)
    elif out_dir is not None:
        index_dir = dist / "repository"
    else:
        index_dir = LIBRARY_REPO / "repository"
    if update_metadata is None:
        update_metadata = not isolated
    if update_index is None:
        update_index = not (isolated and repo_dir is None)
    if not update_index:
        index_dir = None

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
    _dump_json(meta, staging / "metadata.json")
    resources = staging / "resources"
    resources.mkdir()
    icon_src = REPO_ROOT / "resources" / "icon.png"
    if icon_src.exists():
        shutil.copy2(icon_src, resources / "icon.png")

    stage_plugin(staging / "plugins")

    dist.mkdir(parents=True, exist_ok=True)
    zip_path = dist / f"{PKG_DIR}-{version}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in staging.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(staging).as_posix())

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    size = zip_path.stat().st_size
    url = download_url or zip_path.resolve().as_uri()

    repo_json = None
    if index_dir is not None:
        repo_json = update_shared_repository(
            _package_entry(meta, version, url, sha, size),
            icon_src,
            repo_dir=index_dir,
            repo_base_url=repo_base_url,
        )

    if update_metadata:
        _dump_json(meta, REPO_ROOT / "metadata.json")

    info = {
        "identifier": PKG_ID,
        "version": version,
        "sha256": sha,
        "size": size,
        "download_url": url,
        "zip": zip_path.name,
    }
    if release_info is not None:
        _dump_json(info, Path(release_info))

    print(f"Built {zip_path}")
    print(f"SHA256 {sha}")
    print(f"Size   {size} bytes")
    print(f"Download URL {url}")
    print()
    print("Add this repository URL in KiCad PCM -> Preferences -> Repositories:")
    if repo_base_url:
        print(f"  {repo_base_url.rstrip('/')}/repository.json")
    elif repo_json is not None:
        print(f"  {repo_json.resolve().as_uri()}")
    else:
        print(f"  {(LIBRARY_REPO / 'repository' / 'repository.json').resolve().as_uri()}")
    return zip_path


def _version_arg(value: str) -> str:
    try:
        return validate_version(value)
    except VersionError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _https_arg(value: str) -> str:
    if not value.startswith("https://"):
        raise argparse.ArgumentTypeError(f"{value!r} must be an https:// URL")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--version",
        type=_version_arg,
        default=None,
        help="PCM version (default: today as YYYY.MM.DD). Must match " + VERSION_PATTERN,
    )
    parser.add_argument(
        "--download-url",
        type=_https_arg,
        default=None,
        help="HTTPS download URL of the built zip (default: local file:/// URL)",
    )
    parser.add_argument(
        "--repo-base-url",
        type=_https_arg,
        default=None,
        help="HTTPS base URL serving the library repo's repository/ folder (default: local file:/// URLs)",
    )
    parser.add_argument("--out-dir", type=Path, default=None, help="Zip output folder (default: dist/)")
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=None,
        help="Shared PCM index folder to update (default: ../aderbtech-kicad-library/repository)",
    )
    parser.add_argument(
        "--no-update-index",
        action="store_true",
        help="Do not touch any repository/ index (used by CI, which notifies the library repo instead)",
    )
    parser.add_argument(
        "--no-update-metadata",
        action="store_true",
        help="Do not rewrite the tracked metadata.json",
    )
    parser.add_argument(
        "--release-info",
        type=Path,
        default=None,
        help="Write version, sha256, size and download_url as JSON to this file",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        build(
            args.version,
            download_url=args.download_url,
            repo_base_url=args.repo_base_url,
            out_dir=args.out_dir,
            repo_dir=args.repo_dir,
            update_index=False if args.no_update_index else None,
            update_metadata=False if args.no_update_metadata else None,
            release_info=args.release_info,
        )
    except (VersionError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
