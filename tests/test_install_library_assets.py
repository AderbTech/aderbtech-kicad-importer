"""Tests for install_library_assets() and description resolution."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))
from lcsc_library_updater import (  # noqa: E402
    enrich_descriptions,
    fetch_digikey_description,
    install_library_assets,
    resolve_ki_description,
)


def _sym_file(
    name: str,
    footprint: str,
    lcsc: str,
    mpn: str = "",
    ki_description: str | None = None,
) -> str:
    mpn = mpn or name
    ki_line = ""
    if ki_description is not None:
        ki_line = (
            f'    (property\n'
            f'      "ki_description"\n'
            f'      "{ki_description}"\n'
            f'      (id 9)\n'
            f'      (at 0 0 0)\n'
            f'      (effects (font (size 1.27 1.27) ) hide)\n'
            f'    )\n'
        )
    return (
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        '\t(generator "test")\n'
        f'\t(symbol "{name}"\n'
        "    (in_bom yes)\n"
        "    (on_board yes)\n"
        '    (property\n'
        '      "Reference"\n'
        '      "R"\n'
        "      (id 0)\n"
        "      (at 0 5.08 0)\n"
        "      (effects (font (size 1.27 1.27) ) )\n"
        "    )\n"
        '    (property\n'
        '      "Value"\n'
        f'      "{name}"\n'
        "      (id 1)\n"
        "      (at 0 -5.08 0)\n"
        "      (effects (font (size 1.27 1.27) ) )\n"
        "    )\n"
        '    (property\n'
        '      "Footprint"\n'
        f'      "{footprint}"\n'
        "      (id 2)\n"
        "      (at 0 -7.62 0)\n"
        "      (effects (font (size 1.27 1.27) ) hide)\n"
        "    )\n"
        '    (property\n'
        '      "MPN"\n'
        f'      "{mpn}"\n'
        "      (id 5)\n"
        "      (at 0 0 0)\n"
        "      (effects (font (size 1.27 1.27) ) hide)\n"
        "    )\n"
        '    (property\n'
        '      "LCSC Part"\n'
        f'      "{lcsc}"\n'
        "      (id 6)\n"
        "      (at 0 0 0)\n"
        "      (effects (font (size 1.27 1.27) ) hide)\n"
        "    )\n"
        f"{ki_line}"
        f'    (symbol "{name}_0_1"\n'
        "      (rectangle (start -1 1) (end 1 -1))\n"
        "    )\n"
        "  )\n"
        ")\n"
    )


def _footprint(name: str, lcsc: str, pad_at: float = 0.75, model: str | None = None) -> str:
    if model is None:
        model = f"${{EASYEDA2KICAD}}/{lcsc}.3dshapes/{name}.wrl"
    return (
        f"(module easyeda2kicad:{name} (layer F.Cu) (tedit 5DC5F6A4)\n"
        "\t(attr smd)\n"
        f'\t(property "LCSC Part" "{lcsc}")\n'
        f"\t(pad 1 smd rect (at -{pad_at:.2f} 0.00 0.00) (size 0.80 0.86) "
        "(layers F.Cu F.Paste F.Mask))\n"
        f"\t(pad 2 smd rect (at {pad_at:.2f} 0.00 0.00) (size 0.80 0.86) "
        "(layers F.Cu F.Paste F.Mask))\n"
        f'\t(model "{model}"\n'
        "\t\t(offset (xyz 0 0 0))\n"
        "\t\t(scale (xyz 1 1 1))\n"
        "\t\t(rotate (xyz 0 0 0))\n"
        "\t)\n"
        ")\n"
    )


def _stage(
    downloads: Path,
    lcsc: str,
    fp_name: str,
    pad_at: float = 0.75,
) -> None:
    pretty = downloads / lcsc / f"{lcsc}.pretty"
    shapes = downloads / lcsc / f"{lcsc}.3dshapes"
    pretty.mkdir(parents=True, exist_ok=True)
    shapes.mkdir(parents=True, exist_ok=True)
    (pretty / f"{fp_name}.kicad_mod").write_text(
        _footprint(fp_name, lcsc, pad_at=pad_at),
        encoding="utf-8",
    )
    (shapes / f"{fp_name}.step").write_bytes(b"solid step")
    (shapes / f"{fp_name}.wrl").write_text("#VRML", encoding="utf-8")
    (downloads / lcsc / f"{lcsc}.kicad_sym").write_text(
        "(kicad_symbol_lib)\n", encoding="utf-8"
    )


def test_two_resistors_share_one_footprint(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    symbols = tmp_path / "symbols"
    footprints = tmp_path / "footprints"
    models = tmp_path / "3dmodels"
    symbols.mkdir()

    _stage(downloads, "C14675", "R0603")
    _stage(downloads, "C100001", "R0603")

    def _body(name: str, footprint: str, lcsc: str) -> str:
        return (
            _sym_file(name, footprint, lcsc)
            .split('\t(generator "test")\n', 1)[1]
            .rsplit(")\n", 1)[0]
        )

    (symbols / "AT-RES.kicad_sym").write_text(
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        '\t(generator "test")\n'
        f"\t{_body('R100K', 'C14675:R0603', 'C14675')}\n"
        f"\t{_body('R10K', 'C100001:R0603', 'C100001')}\n"
        ")\n",
        encoding="utf-8",
    )

    before = {
        p.relative_to(downloads): p.read_bytes()
        for p in downloads.rglob("*")
        if p.is_file()
    }

    result = install_library_assets(symbols, downloads, footprints, models)

    assert result["warnings"] == 0
    mods = list((footprints / "AT-RES.pretty").glob("*.kicad_mod"))
    assert len(mods) == 1
    assert mods[0].name == "R0603.kicad_mod"
    steps = list((models / "AT-RES.3dshapes").glob("*.step"))
    assert len(steps) == 1

    text = (symbols / "AT-RES.kicad_sym").read_text(encoding="utf-8")
    assert text.count("AT-RES:R0603") == 2
    assert "C14675:R0603" not in text
    assert "C100001:R0603" not in text

    fp_text = mods[0].read_text(encoding="utf-8")
    assert "${ADERBTECH_LIB}/3dmodels/AT-RES.3dshapes/R0603.step" in fp_text
    assert "EASYEDA2KICAD" not in fp_text

    after = {
        p.relative_to(downloads): p.read_bytes()
        for p in downloads.rglob("*")
        if p.is_file()
    }
    assert before == after


def test_connector_and_diode_go_to_own_libraries(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    symbols = tmp_path / "symbols"
    footprints = tmp_path / "footprints"
    models = tmp_path / "3dmodels"
    symbols.mkdir()

    _stage(downloads, "C1", "CONN")
    _stage(downloads, "C2", "DIODE")

    def one_lib(lib: str, name: str, lcsc: str, fp: str) -> None:
        body = (
            _sym_file(name, f"{lcsc}:{fp}", lcsc)
            .split('\t(generator "test")\n', 1)[1]
            .rsplit(")\n", 1)[0]
        )
        (symbols / f"{lib}.kicad_sym").write_text(
            "(kicad_symbol_lib\n"
            "\t(version 20231120)\n"
            '\t(generator "test")\n'
            f"\t{body}\n)\n",
            encoding="utf-8",
        )

    one_lib("AT-CONN", "J1", "C1", "CONN")
    one_lib("AT-DIODE", "D1", "C2", "DIODE")

    install_library_assets(symbols, downloads, footprints, models)

    assert (footprints / "AT-CONN.pretty" / "CONN.kicad_mod").exists()
    assert (footprints / "AT-DIODE.pretty" / "DIODE.kicad_mod").exists()
    assert not (footprints / "AT-RES.pretty").exists()
    assert "AT-CONN:CONN" in (symbols / "AT-CONN.kicad_sym").read_text(encoding="utf-8")
    assert "AT-DIODE:DIODE" in (symbols / "AT-DIODE.kicad_sym").read_text(encoding="utf-8")


def test_pad_mismatch_renames_footprint(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    symbols = tmp_path / "symbols"
    footprints = tmp_path / "footprints"
    models = tmp_path / "3dmodels"
    symbols.mkdir()

    _stage(downloads, "C100", "C0603", pad_at=0.70)
    _stage(downloads, "C200", "C0603", pad_at=0.90)

    body_a = (
        _sym_file("CA", "C100:C0603", "C100")
        .split('\t(generator "test")\n', 1)[1]
        .rsplit(")\n", 1)[0]
    )
    body_b = (
        _sym_file("CB", "C200:C0603", "C200")
        .split('\t(generator "test")\n', 1)[1]
        .rsplit(")\n", 1)[0]
    )
    (symbols / "AT-CAP.kicad_sym").write_text(
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        '\t(generator "test")\n'
        f"\t{body_a}\n\t{body_b}\n)\n",
        encoding="utf-8",
    )

    install_library_assets(symbols, downloads, footprints, models)

    pretty = footprints / "AT-CAP.pretty"
    names = sorted(p.name for p in pretty.glob("*.kicad_mod"))
    assert "C0603.kicad_mod" in names
    assert "C0603_C200.kicad_mod" in names
    text = (symbols / "AT-CAP.kicad_sym").read_text(encoding="utf-8")
    assert "AT-CAP:C0603\n" in text or 'AT-CAP:C0603"' in text
    assert "AT-CAP:C0603_C200" in text


def test_resolve_description_order(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_lcsc(lcsc: str, request_delay: float = 5.0) -> str | None:
        calls.append(f"lcsc:{lcsc}")
        return None

    def fake_parse(value: str) -> str:
        return value

    def fake_dk(mpn: str, request_delay: float = 5.0) -> str | None:
        calls.append(f"dk:{mpn}")
        return "THYRISTOR 58V DO-214AA"

    monkeypatch.setattr(
        "lcsc_library_updater.fetch_key_attributes", fake_lcsc
    )
    monkeypatch.setattr(
        "lcsc_library_updater.parse_key_attributes", fake_parse
    )
    monkeypatch.setattr(
        "lcsc_library_updater.fetch_digikey_description", fake_dk
    )

    assert resolve_ki_description("C1", mpn="P0640SC") == "THYRISTOR 58V DO-214AA"
    assert calls == ["lcsc:C1", "dk:P0640SC"]


def test_fetch_key_attributes_uses_jlcpcb_when_html_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "lcsc_library_updater._fetch_key_attributes_from_lcsc_html",
        lambda lcsc: None,
    )
    monkeypatch.setattr(
        "lcsc_library_updater._fetch_key_attributes_from_jlcpcb",
        lambda lcsc: "CAP CER 100nF 50V X7R 0603",
    )
    from lcsc_library_updater import fetch_key_attributes

    assert (
        fetch_key_attributes("C108343", request_delay=0)
        == "CAP CER 100nF 50V X7R 0603"
    )


def test_resolve_description_prefers_lcsc(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_lcsc(lcsc: str, request_delay: float = 5.0) -> str | None:
        return "CAP CER 100nF 50V X7R 0603"

    def fake_parse(value: str) -> str:
        return "100nF 50V X7R 0603"

    def fake_dk(mpn: str, request_delay: float = 5.0) -> str | None:
        raise AssertionError("DigiKey must not be called when LCSC succeeds")

    monkeypatch.setattr(
        "lcsc_library_updater.fetch_key_attributes", fake_lcsc
    )
    monkeypatch.setattr(
        "lcsc_library_updater.parse_key_attributes", fake_parse
    )
    monkeypatch.setattr(
        "lcsc_library_updater.fetch_digikey_description", fake_dk
    )

    assert resolve_ki_description("C1", mpn="X") == "100nF 50V X7R 0603"


def test_resolve_description_empty_when_both_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "lcsc_library_updater.fetch_key_attributes",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "lcsc_library_updater.fetch_digikey_description",
        lambda *a, **k: None,
    )
    assert resolve_ki_description("C1", mpn="X") == ""


def test_enrich_clears_mpn_placeholder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    symbols = tmp_path / "symbols"
    symbols.mkdir()
    body = (
        _sym_file("ZM4742A", "AT-DIODE:X", "C16438", mpn="ZM4742A", ki_description="ZM4742")
        .split('\t(generator "test")\n', 1)[1]
        .rsplit(")\n", 1)[0]
    )
    (symbols / "AT-DIODE.kicad_sym").write_text(
        "(kicad_symbol_lib\n"
        "\t(version 20231120)\n"
        '\t(generator "test")\n'
        f"\t{body}\n)\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "lcsc_library_updater.fetch_key_attributes",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "lcsc_library_updater.fetch_digikey_description",
        lambda *a, **k: None,
    )
    result = enrich_descriptions(symbols, force=True, request_delay=0)
    text = (symbols / "AT-DIODE.kicad_sym").read_text(encoding="utf-8")
    assert result["cleared"] == 1
    assert '"ki_description"\n      ""' in text or '"ki_description" ""' in text
