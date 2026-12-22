"""Merging a ZIP import into an AT library."""

from __future__ import annotations

from pathlib import Path

from aderbtech_import import merge_library_output


def _symbol(name: str) -> str:
    return (
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        f'\t(symbol "{name}"\n'
        f'\t\t(property "Reference" "R")\n'
        "\t)\n"
        ")\n"
    )


def test_merge_library_output_replaces_the_same_symbol(tmp_path: Path) -> None:
    source = tmp_path / "staged"
    symbols = tmp_path / "symbols"
    footprints = tmp_path / "footprints"
    models = tmp_path / "3dmodels"
    source.mkdir()
    (source / "AT-RES.kicad_sym").write_text(_symbol("R_10k"), encoding="utf-8")
    pretty = source / "AT-RES.pretty"
    pretty.mkdir()
    (pretty / "R_0805.kicad_mod").write_text("(footprint R_0805)\n", encoding="utf-8")
    shapes = source / "AT-RES.3dshapes"
    shapes.mkdir()
    (shapes / "R_0805.step").write_bytes(b"step")

    symbols.mkdir()
    (symbols / "AT-RES.kicad_sym").write_text(_symbol("R_OLD"), encoding="utf-8")

    name = merge_library_output(source, "AT-RES", symbols, footprints, models)
    text = (symbols / "AT-RES.kicad_sym").read_text(encoding="utf-8")
    assert name == "R_10k"
    assert 'symbol "R_OLD"' in text
    assert 'symbol "R_10k"' in text
    assert (footprints / "AT-RES.pretty" / "R_0805.kicad_mod").is_file()
    assert (models / "AT-RES.3dshapes" / "R_0805.step").is_file()

    (source / "AT-RES.kicad_sym").write_text(_symbol("R_OLD"), encoding="utf-8")
    merge_library_output(source, "AT-RES", symbols, footprints, models)
    replaced = (symbols / "AT-RES.kicad_sym").read_text(encoding="utf-8")
    assert replaced.count('symbol "R_OLD"') == 1
