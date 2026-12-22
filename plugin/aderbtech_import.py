"""Import a vendor ZIP into the AderbTech AT libraries."""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path

COMPONENT_TYPES: tuple[str, ...] = (
    "RES",
    "CAP",
    "IND",
    "FILTER",
    "DIODE",
    "LED",
    "TRANS",
    "PMIC",
    "CONN",
    "SENSOR",
    "OPTO",
    "SWITCH",
    "RELAY",
    "XTAL",
    "MODULE",
    "MCU",
    "IC",
    "OTHER",
)


def merge_library_output(
    source: Path,
    lib_name: str,
    symbols_dir: Path,
    footprints_dir: Path,
    models_dir: Path,
) -> str:
    """Copy one imported ``AT-<TYPE>`` library from ``source`` into the real library."""
    from lcsc_library_updater import (  # noqa: WPS433
        _extract_symbol_blocks,
        _extract_symbol_name,
        _rewrite_symbol_file,
        ensure_mandatory_fields,
    )

    symbol_name = ""
    staged_sym = source / f"{lib_name}.kicad_sym"
    if staged_sym.is_file():
        incoming = _extract_symbol_blocks(staged_sym.read_text(encoding="utf-8"))
        if not incoming:
            raise RuntimeError(f"{staged_sym.name} has no symbols.")
        symbol_name = _extract_symbol_name(incoming[0]) or ""
        dest_sym = symbols_dir / f"{lib_name}.kicad_sym"
        symbols_dir.mkdir(parents=True, exist_ok=True)
        if dest_sym.is_file():
            existing_text = dest_sym.read_text(encoding="utf-8")
            first = re.search(r'\(symbol\s+"', existing_text)
            header = existing_text[: first.start()] if first else existing_text
            blocks = _extract_symbol_blocks(existing_text)
        else:
            header = (
                "(kicad_symbol_lib\n"
                "\t(version 20231120)\n"
                '\t(generator "aderbtech_import")\n'
            )
            blocks = []
        by_name = {
            name: block
            for block in blocks
            if (name := _extract_symbol_name(block))
        }
        comp_type = lib_name.removeprefix("AT-")
        for block in incoming:
            name = _extract_symbol_name(block)
            if name:
                by_name[name] = ensure_mandatory_fields(
                    block,
                    comp_type=comp_type,
                    normalize_ref=True,
                )
                symbol_name = name
        _rewrite_symbol_file(dest_sym, header, list(by_name.values()))

    pretty = source / f"{lib_name}.pretty"
    if pretty.is_dir():
        dest_pretty = footprints_dir / f"{lib_name}.pretty"
        dest_pretty.mkdir(parents=True, exist_ok=True)
        for footprint in pretty.glob("*.kicad_mod"):
            shutil.copy2(footprint, dest_pretty / footprint.name)

    shapes = source / f"{lib_name}.3dshapes"
    if shapes.is_dir():
        dest_shapes = models_dir / f"{lib_name}.3dshapes"
        dest_shapes.mkdir(parents=True, exist_ok=True)
        for model in shapes.iterdir():
            if model.is_file():
                shutil.copy2(model, dest_shapes / model.name)

    if not symbol_name and not pretty.is_dir() and not shapes.is_dir():
        raise RuntimeError("The ZIP did not contain a symbol, footprint, or 3D model.")
    return symbol_name or lib_name


def import_zip_into_library(
    zip_path: Path,
    comp_type: str,
    symbols_dir: Path,
    footprints_dir: Path,
    models_dir: Path,
    model_prefix: str | None = None,
) -> str:
    """Import one vendor ZIP into ``AT-<comp_type>``."""
    comp_type = comp_type.strip().upper()
    if comp_type not in COMPONENT_TYPES:
        raise ValueError(f"Choose a component type. {comp_type!r} is not one of them.")
    zip_path = Path(zip_path)
    if not zipfile.is_zipfile(zip_path):
        raise ValueError(f"{zip_path.name} is not a zip file.")

    lib_name = f"AT-{comp_type}"
    prefix = model_prefix or "${ADERBTECH_LIB}/3dmodels"

    from KiCadImport import LibImporter  # noqa: WPS433

    with tempfile.TemporaryDirectory(prefix="aderbtech-zip-") as temp_name:
        dest = Path(temp_name)
        importer = LibImporter(lib_name=lib_name)
        importer.set_DEST_PATH(dest)
        importer.KICAD_3RD_PARTY_LINK = prefix
        importer.import_all(zip_path, overwrite_if_exists=True)
        return merge_library_output(
            dest, lib_name, symbols_dir, footprints_dir, models_dir
        )
