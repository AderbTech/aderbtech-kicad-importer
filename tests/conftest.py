"""
Shared pytest fixtures for lcsc-kicad-library-updater tests.
"""
import csv
import pytest
from pathlib import Path


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

VALID_TYPES: frozenset = frozenset({
    "RES", "CAP", "IND", "FILTER", "DIODE", "LED", "TRANS", "PMIC",
    "CONN", "SENSOR", "OPTO", "SWITCH", "RELAY", "XTAL", "MODULE",
    "MCU", "IC", "OTHER",
})

# CSV column headers as defined in LCSC purchase exports
_CSV_HEADERS = [
    "LCSC Part Number",
    "Description",
    "Package",
    "Manufacturer",
    "Manufacture Part Number",
    "Quantity",
]

# Minimal valid kicad_sym content for a stub symbol file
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
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_purchases_dir(tmp_path: Path) -> Path:
    """
    Temp directory pre-populated with:
    - One valid LCSC purchase CSV: LCSC__order1_20240101.csv
    - One non-matching file: not_a_purchase.txt
    """
    purchases_dir = tmp_path / "lcsc_purchases"
    purchases_dir.mkdir()

    # Write a valid LCSC purchase CSV with at least 2 data rows
    csv_file = purchases_dir / "LCSC__order1_20240101.csv"
    rows = [
        {
            "LCSC Part Number": "C14675",
            "Description": "100mW 100kΩ ±1% 0603 Chip Resistor - Surface Mount",
            "Package": "0603",
            "Manufacturer": "YAGEO",
            "Manufacture Part Number": "RC0603FR-07100KL",
            "Quantity": "10",
        },
        {
            "LCSC Part Number": "C29936",
            "Description": "100nF ±10% 50V X7R 0402 Multilayer Ceramic Capacitors",
            "Package": "0402",
            "Manufacturer": "Samsung Electro-Mechanics",
            "Manufacture Part Number": "CL05B104KO5NNNC",
            "Quantity": "20",
        },
    ]
    with csv_file.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_HEADERS)
        writer.writeheader()
        writer.writerows(rows)

    # Write a non-matching file that should be ignored
    (purchases_dir / "not_a_purchase.txt").write_text("this file should be ignored\n", encoding="utf-8")

    return purchases_dir


@pytest.fixture
def tmp_downloads_dir(tmp_path: Path) -> Path:
    """
    Temp directory with a pre-staged C14675/C14675.kicad_sym stub.
    """
    downloads_dir = tmp_path / "downloads"
    part_dir = downloads_dir / "C14675"
    part_dir.mkdir(parents=True)

    sym_file = part_dir / "C14675.kicad_sym"
    sym_file.write_text(_KICAD_SYM_STUB, encoding="utf-8")

    return downloads_dir


@pytest.fixture
def tmp_symbols_dir(tmp_path: Path) -> Path:
    """
    Empty temp directory to be used as the symbols output directory.
    """
    symbols_dir = tmp_path / "symbols"
    symbols_dir.mkdir()
    return symbols_dir


@pytest.fixture
def sample_csv_rows() -> list:
    """
    List of dicts with all required CSV columns (no Quantity — not required
    by the parser, but included for realism).
    """
    return [
        {
            "LCSC Part Number": "C14675",
            "Description": "100mW 100kΩ ±1% 0603 Chip Resistor - Surface Mount",
            "Package": "0603",
            "Manufacturer": "YAGEO",
            "Manufacture Part Number": "RC0603FR-07100KL",
        },
        {
            "LCSC Part Number": "C29936",
            "Description": "100nF ±10% 50V X7R 0402 Multilayer Ceramic Capacitors",
            "Package": "0402",
            "Manufacturer": "Samsung Electro-Mechanics",
            "Manufacture Part Number": "CL05B104KO5NNNC",
        },
        {
            "LCSC Part Number": "C8734",
            "Description": "1N4148W 75V 150mA SOD-123 Switching Diode",
            "Package": "SOD-123",
            "Manufacturer": "Vishay",
            "Manufacture Part Number": "1N4148W-7-F",
        },
    ]
