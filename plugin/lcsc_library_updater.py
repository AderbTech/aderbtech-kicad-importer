"""
lcsc_library_updater.py — LCSC KiCad Library Updater

Reads LCSC purchase CSV files from lcsc_purchases/, downloads KiCad component
data (symbols, footprints, 3D models) via the EasyEDA API, classifies each
component by type, and writes grouped AT-<TYPE>.kicad_sym files into symbols/.
"""

import argparse
import csv
import json
import logging
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

try:
    import requests as _requests
except ImportError:  # pragma: no cover
    _requests = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Optional EasyEDA importer (try relative then absolute import)
# ---------------------------------------------------------------------------

try:
    from .impart_easyeda import EasyEDAImporter, ImportConfig  # type: ignore[import]

    logging.getLogger(__name__).debug(
        "Imported EasyEDAImporter via relative import"
    )
except ImportError as _e1:
    try:
        # Search for impart_easyeda.py in several candidate locations so the
        # script works regardless of where the two repos are checked out.
        _script_dir = Path(__file__).resolve().parent
        _candidates = [
            # This repo's importer, next to this file.
            _script_dir,
            # Sibling of the repo root (original assumption)
            _script_dir.parent.parent / "com_github_Steffen-W_impartGUI",
            # KiCad 3rd-party plugin path (Windows default)
            Path.home() / "Documents" / "KiCad" / "10.0" / "3rdparty" / "plugins" / "com_github_Steffen-W_impartGUI",
            Path.home() / "OneDrive" / "Documentos" / "KiCad" / "10.0" / "3rdparty" / "plugins" / "com_github_Steffen-W_impartGUI",
            Path.home() / "OneDrive" / "Documents" / "KiCad" / "10.0" / "3rdparty" / "plugins" / "com_github_Steffen-W_impartGUI",
            # macOS / Linux KiCad paths
            Path.home() / "Documents" / "KiCad" / "9.0" / "3rdparty" / "plugins" / "com_github_Steffen-W_impartGUI",
            Path.home() / ".local" / "share" / "kicad" / "10.0" / "3rdparty" / "plugins" / "com_github_Steffen-W_impartGUI",
        ]
        _impart_dir = next((p for p in _candidates if (p / "impart_easyeda.py").exists()), None)
        if _impart_dir is not None and str(_impart_dir) not in sys.path:
            sys.path.insert(0, str(_impart_dir))

        from impart_easyeda import EasyEDAImporter, ImportConfig  # type: ignore[import,no-redef]

        logging.getLogger(__name__).debug(
            "Imported EasyEDAImporter via absolute import from %s", _impart_dir
        )
    except (ImportError, StopIteration) as _e2:
        logging.getLogger(__name__).warning(
            "Could not import EasyEDAImporter (relative: %s; absolute: %s). "
            "download_component() will not be available.",
            _e1,
            _e2,
        )
        EasyEDAImporter = None  # type: ignore[assignment,misc]
        ImportConfig = None  # type: ignore[assignment,misc]

# ---------------------------------------------------------------------------
# Module-level path constants
# ---------------------------------------------------------------------------

def _library_root() -> Path:
    """Return the library checkout or PCM library this updater should write into."""
    here = Path(__file__).resolve().parent
    try:
        from library_install import resolve_library_layout

        return resolve_library_layout(here).root
    except Exception:
        sibling = here.parent.parent / "aderbtech-kicad-library"
        if (sibling / "symbols").is_dir() and (sibling / "footprints").is_dir():
            return sibling
        return here.parent


REPO_ROOT = _library_root()
PURCHASES = REPO_ROOT / "lcsc_purchases"
DOWNLOADS = REPO_ROOT / "downloads"
SYMBOLS = REPO_ROOT / "symbols"
FOOTPRINTS = REPO_ROOT / "footprints"
MODELS = REPO_ROOT / "3dmodels"
PATH_VAR = "ADERBTECH_LIB"

# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# CSV reader
# ---------------------------------------------------------------------------

def read_purchase_csvs(lcsc_purchases_dir: Path) -> dict[str, dict]:
    """Discover and parse all LCSC__*.csv files in *lcsc_purchases_dir*.

    Returns a dict mapping LCSC Part Number → metadata dict::

        {
            "C14675": {
                "description": "...",
                "package": "...",
                "manufacturer": "...",
                "mfr_part": "...",
            },
            ...
        }

    Behaviour:
    - Only files matching the glob ``LCSC__*.csv`` are processed.
    - Rows with an empty ``LCSC Part Number`` are skipped (WARNING logged).
    - If a file cannot be opened or parsed a WARNING is logged and the file
      is skipped; processing continues with the remaining files.
    - First-occurrence wins: later rows with a duplicate part number are
      silently ignored.
    """
    parts: dict[str, dict] = {}

    csv_files = sorted(lcsc_purchases_dir.glob("LCSC__*.csv"))
    logger.info("Discovered %d purchase CSV file(s) in %s", len(csv_files), lcsc_purchases_dir)

    for csv_path in csv_files:
        logger.info("Parsing %s", csv_path.name)
        try:
            with csv_path.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    part_number = (row.get("LCSC Part Number") or "").strip()
                    if not part_number:
                        logger.warning(
                            "Skipping row with empty LCSC Part Number in %s: %r",
                            csv_path.name,
                            dict(row),
                        )
                        continue

                    # First-occurrence wins — silently skip duplicates
                    if part_number in parts:
                        continue

                    parts[part_number] = {
                        "description": (row.get("Description") or "").strip(),
                        "package":     (row.get("Package") or "").strip(),
                        "manufacturer": (row.get("Manufacturer") or "").strip(),
                        "mfr_part":    (row.get("Manufacture Part Number") or "").strip(),
                    }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not open or parse %s: %s", csv_path.name, exc)
            continue

    logger.info("Total unique parts found: %d", len(parts))
    return parts

# ---------------------------------------------------------------------------
# Component classifier
# ---------------------------------------------------------------------------

# The complete set of valid component type strings.
VALID_TYPES: frozenset[str] = frozenset({
    "RES", "CAP", "IND", "FILTER", "DIODE", "LED", "TRANS", "PMIC",
    "CONN", "SENSOR", "OPTO", "SWITCH", "RELAY", "XTAL", "MODULE",
    "MCU", "IC", "OTHER",
})

# KEYWORD_MAP is a list of dicts, one per type, in priority order.
# Each entry has:
#   "type"      — the component type string
#   "keywords"  — list of substrings that trigger a match (case-insensitive)
#   "excludes"  — list of substrings that veto the match (case-insensitive)
#   "cat_match" — optional set of exact category strings that also trigger a match
KEYWORD_MAP: list[dict] = [
    {
        "type": "RES",
        "keywords": ["resistor", "resistance"],
        "excludes": ["ntc", "varistor", "fuse", "ptc", "thermistor"],
        "cat_match": set(),
    },
    {
        "type": "CAP",
        "keywords": ["capacitor", "mlcc"],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "IND",
        "keywords": ["inductor"],
        "excludes": ["ferrite bead", "common mode choke"],
        "cat_match": set(),
    },
    {
        "type": "FILTER",
        "keywords": ["ferrite bead", "common mode choke", "filter"],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "DIODE",
        "keywords": ["diode", "esd", "tvs", "rectifier", "bridge rectifier"],
        "excludes": ["led"],
        "cat_match": set(),
    },
    {
        "type": "LED",
        "keywords": ["led", "light emitting"],
        "excludes": ["oled", "led driver"],
        "cat_match": set(),
    },
    {
        "type": "TRANS",
        "keywords": ["mosfet", "transistor", "n-channel", "p-channel", "npn", "pnp", "triac", "scr", "igbt", "jfet"],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "PMIC",
        "keywords": [
            "buck",
            "boost",
            "regulator",
            "switching regulator",
            "ldo",
            "battery charging",
            "battery management",
            "battery charger",
            "ac dc converter",
            "dc-dc converter",
            "dc/dc converter",
            "ac/dc",
            "power module",
        ],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "CONN",
        "keywords": [
            "connector",
            "receptacle",
            "plug",
            "socket",
            "header",
            "terminal block",
            "quick connect",
            "quick disconnect",
            "barrier strip",
            "xt30",
            "xt60",
            "xt90",
        ],
        "excludes": ["plug-in"],
        "cat_match": set(),
    },
    {
        "type": "SENSOR",
        "keywords": [
            "sensor",
            "accelerometer",
            "thermistor",
            "ntc",
            "humidity",
            "temperature",
            "current sensor",
            "sht30",
            "sht31",
            "sht40",
            "sgp30",
            "voc",
            "barometer",
            "gyroscope",
            "magnetometer",
            "hall effect",
            "proximity",
            "%rh",
        ],
        "excludes": ["fuse", "varistor"],
        "cat_match": set(),
    },
    {
        "type": "OPTO",
        "keywords": ["optoisolator", "optocoupler", "phototransistor"],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "SWITCH",
        "keywords": ["switch", "tactile", "button"],
        "excludes": ["switching", "analog switch", "switch mode"],
        "cat_match": set(),
    },
    {
        "type": "RELAY",
        "keywords": ["relay"],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "XTAL",
        "keywords": ["crystal", "oscillator", "resonator"],
        "excludes": [],
        "cat_match": set(),
    },
    {
        "type": "MODULE",
        "keywords": [
            "module",
            "esp-wroom",
            "esp32-wroom",
            "esp32-s3",
            "esp8266ex",
            "wi-fi",
            "wifi",
            "bluetooth",
            "lora",
            "gnss",
            "gps module",
        ],
        "excludes": [],
        "cat_match": {"IoT/Communication Modules"},
    },
    {
        "type": "MCU",
        "keywords": ["microcontroller", "microprocessor", "mcu"],
        "excludes": [],
        "cat_match": {"Embedded Processors & Controllers", "Single Chip Microcomputer"},
    },
    {
        "type": "IC",
        "keywords": [
            " ic ",
            "amplifier",
            "op-amp",
            "op amp",
            "comparator",
            "adc",
            "dac",
            "eeprom",
            "flash",
            "sram",
            "memory",
            "transceiver",
            "driver",
            "buffer",
            "inverter",
            "logic",
            "flip flop",
            "flip-flop",
            "gates and inverters",
            "level shifter",
            "translator",
            "multiplexer",
            "mux",
            "demux",
            "shift register",
            "counter",
            "timer",
            "rtc",
            "real time clock",
            "controller",
            "interface",
            "usb hub",
            "uart",
            "rs485",
            "rs-485",
            "can transceiver",
            "ethernet",
            "energy metering",
            "current regulation",
            "supervisor",
            "watchdog",
            "codec",
            "dsp",
            "fpga",
            "cpld",
            "expander",
            "io expander",
            "gpio",
            "analog switch",
            "digital isolator",
            "isolator",
        ],
        "excludes": ["fuse", "varistor", "buzzer", "ptc"],
        "cat_match": {
            "Logic ICs",
            "Interface ICs",
            "Memory",
            "Amplifiers",
            "Data Acquisition",
            "Drivers",
            "Clock/Timing",
            "Integrated Circuits (ICs)",
        },
    },
    {
        "type": "OTHER",
        "keywords": [],
        "excludes": [],
        "cat_match": set(),
        "_fallback": True,
    },
]


def classify_component(description: str, category: str = "") -> str:
    """Classify a component by its description (and optional LCSC category)."""
    desc_lower = f" {description.lower()} "
    cat_stripped = category.strip()

    for entry in KEYWORD_MAP:
        if entry.get("_fallback"):
            return entry["type"]

        excluded = any(excl.lower() in desc_lower for excl in entry["excludes"])
        if excluded:
            continue

        keyword_hit = any(kw.lower() in desc_lower for kw in entry["keywords"])
        cat_hit = cat_stripped in entry["cat_match"]

        if keyword_hit or cat_hit:
            return entry["type"]

    return "OTHER"


# ---------------------------------------------------------------------------
# Field normalization, Manufacturer cleanup & Reference prefix routing
# ---------------------------------------------------------------------------

MANDATORY_FIELDS: tuple[str, ...] = (
    "Description",
    "Manufacturer",
    "MPN",
    "LCSC Part",
    "Supplier 1",
    "Supplier 1 PN",
    "Supplier 2",
    "Supplier 2 PN",
    "Price",
    "Price Date",
)

_CJK_PARENS_RE = re.compile(
    r"\s*[(\uFF08][^)\uFF09]*[\u4e00-\u9fff][^)\uFF09]*[)\uFF09]\s*$"
)

_HIGH_POWER_CONN_KEYWORDS: tuple[str, ...] = (
    "terminal block",
    "screw terminal",
    "pluggable terminal",
    "barrier strip",
    "wj15edg",
    "xt30",
    "xt60",
    "xt90",
    "dc power",
    "power jack",
    "power plug",
    "power connector",
    "quick connect",
    "quick disconnect",
    "faston",
    "spade",
    "db125",
    "db126",
    "db128",
    "jl301",
    "kf301",
    "kf128",
    "kf2edg",
    "high current",
    "high-current",
)

_CURRENT_RATING_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*a\b", re.IGNORECASE)


def clean_manufacturer(value: str) -> str:
    """Strip trailing parenthesised CJK/Chinese text from a Manufacturer name."""
    if not value:
        return ""
    return _CJK_PARENS_RE.sub("", value).strip()


def is_high_power_connector(description: str = "", name: str = "", mpn: str = "") -> bool:
    """Return True if a connector is high-power (>= 5A or terminal block / power type)."""
    haystack = f"{description} {name} {mpn}".lower()
    if any(kw in haystack for kw in _HIGH_POWER_CONN_KEYWORDS):
        return True
    for m in _CURRENT_RATING_RE.finditer(description or ""):
        try:
            if float(m.group(1)) >= 5.0:
                return True
        except ValueError:
            continue
    return False


def normalize_reference_prefix(
    comp_type: str,
    current_ref: str = "",
    description: str = "",
    name: str = "",
    mpn: str = "",
) -> str:
    """Return the deterministic KiCad Reference prefix for a component type."""
    ctype = (comp_type or "").strip().upper()
    ref_upper = (current_ref or "").strip().upper()
    haystack = f"{description} {name} {mpn}".lower()

    if ctype in {"IC", "MCU", "PMIC", "MODULE", "SENSOR", "OPTO"}:
        return "U"
    if ctype == "CAP":
        return "C"
    if ctype == "RES":
        if ref_upper == "RN" or any(
            kw in haystack for kw in ("resistor network", "resistor array", "chip array")
        ):
            return "RN"
        return "R"
    if ctype in {"IND", "FILTER"}:
        return "L"
    if ctype == "DIODE":
        return "D"
    if ctype == "LED":
        return "LED"
    if ctype == "TRANS":
        return "Q"
    if ctype == "RELAY":
        return "K"
    if ctype == "SWITCH":
        return "SW"
    if ctype == "XTAL":
        return "X"
    if ctype == "CONN":
        return "P" if is_high_power_connector(description, name, mpn) else "J"
    if ctype == "OTHER":
        if any(kw in haystack for kw in ("fuse", "ptc", "polyfuse")):
            return "F"
        return "U"
    return current_ref or "U"


# ---------------------------------------------------------------------------
# Key Attributes fetcher and parser
# ---------------------------------------------------------------------------

# Multi-word prefixes (checked before single-word prefixes).
# Note: TRANS NPN / TRANS PNP / TRANS NMOS / TRANS PMOS are intentionally
# excluded from the multi-word list so that single-word "TRANS" is matched
# instead, preserving the NPN/PNP/NMOS/PMOS token in the output.
# e.g. "TRANS NPN 160V 600mA SOT-23" → "NPN 160V 600mA SOT-23"
_MULTI_WORD_PREFIXES: list[str] = [
    "CAP CER",
    "CAP ELEC",
    "CAP TANT",
    "CAP FILM",
    "RES SMD",
    "RES THT",
    "DIODE SCHOTTKY",
    "DIODE ZENER",
    "DIODE TVS",
    "IND SMD",
    "IND PWR",
]

# Single-word prefixes (checked after multi-word prefixes).
_SINGLE_WORD_PREFIXES: list[str] = [
    "CAP",
    "RES",
    "IND",
    "LED",
    "DIODE",
    "TRANS",
    "IC",
    "MCU",
    "MODULE",
    "CONN",
    "RELAY",
    "XTAL",
    "SENSOR",
    "SWITCH",
    "FUSE",
    "OPTO",
    "FILTER",
    "PMIC",
]

# Combined list of all prefixes (multi-word first, then single-word).
# Exposed at module level for use in property-based tests.
ALL_PREFIXES: list[str] = _MULTI_WORD_PREFIXES + _SINGLE_WORD_PREFIXES


def parse_key_attributes(key_attributes: str) -> str:
    """Strip the leading component-type word(s) from a Key Attributes string.

    Pure function.  Multi-word prefixes are checked before single-word
    prefixes (case-insensitive).  If a prefix matches the start of the
    string, it is stripped and the trimmed remainder is returned.  If no
    prefix matches, the full string is returned unchanged.

    Always returns a non-empty string for non-empty input.

    Examples
    --------
    >>> parse_key_attributes("CAP CER 100nF 50V X7R 0603")
    '100nF 50V X7R 0603'
    >>> parse_key_attributes("RES 10kΩ 0402")
    '10kΩ 0402'
    >>> parse_key_attributes("TRANS NPN 160V 600mA SOT-23")
    'NPN 160V 600mA SOT-23'
    >>> parse_key_attributes("UNKNOWN PART XYZ")
    'UNKNOWN PART XYZ'
    """
    upper = key_attributes.upper()

    for prefix in ALL_PREFIXES:
        prefix_upper = prefix.upper()
        # The prefix must match at the very start and be followed by a space
        # (or the string ends exactly at the prefix — edge case for bare prefix).
        if upper == prefix_upper:
            # The entire string is just the prefix; return it unchanged so we
            # always return a non-empty string.
            return key_attributes
        if upper.startswith(prefix_upper + " "):
            remainder = key_attributes[len(prefix):].lstrip()
            if remainder:
                return remainder
            # Stripping would leave an empty string; return original.
            return key_attributes

    return key_attributes


_JLCPCB_SEARCH_API = (
    "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/"
    "selectSmtComponentList/v2"
)


def _fetch_key_attributes_from_lcsc_html(
    lcsc_part_number: str,
) -> str | None:
    """Try the public LCSC product page HTML for Key Attributes."""
    if _requests is None:
        return None

    url = f"https://www.lcsc.com/product-detail/{lcsc_part_number}.html"
    try:
        response = _requests.get(
            url,
            timeout=15,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                ),
            },
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        logger.info(
            "fetch_key_attributes: LCSC HTML unavailable for %s: %s",
            lcsc_part_number,
            exc,
        )
        return None

    html = response.text

    m = re.search(r'"productIntroEn"\s*:\s*"([^"]+)"', html)
    if m:
        return m.group(1).strip()

    m = re.search(r'data-key-attributes=["\']([^"\']+)["\']', html, re.IGNORECASE)
    if m:
        return m.group(1).strip()

    m = re.search(
        r"Key\s+Attributes[^<]*</[^>]+>\s*<[^>]+>\s*([^<]+)",
        html,
        re.IGNORECASE,
    )
    if m:
        value = m.group(1).strip()
        if value:
            return value

    return None


def _fetch_key_attributes_from_jlcpcb(
    lcsc_part_number: str,
) -> str | None:
    """Fetch the JLCPCB ``describe`` string for an LCSC part number.

    This is the same short-spec text LCSC shows as Key Attributes, and the
    JLCPCB parts API remains reachable when the LCSC HTML page returns 403.
    """
    payload = {
        "keyword": lcsc_part_number,
        "currentPage": 1,
        "pageSize": 5,
    }
    try:
        req = urllib.request.Request(  # noqa: S310
            url=_JLCPCB_SEARCH_API,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                ),
                "Origin": "https://jlcpcb.com",
                "Referer": "https://jlcpcb.com/parts",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as response:  # noqa: S310
            raw = json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        logger.warning(
            "fetch_key_attributes: JLCPCB search failed for %s: %s",
            lcsc_part_number,
            exc,
        )
        return None

    items = (
        ((raw.get("data") or {}).get("componentPageInfo") or {}).get("list") or []
    )
    target = lcsc_part_number.upper()
    for item in items:
        code = str(item.get("componentCode") or "").upper()
        if code != target:
            continue
        describe = str(item.get("describe") or "").strip()
        if describe:
            return describe
        # Build a compact line from attributes when describe is empty.
        attrs = item.get("attributes") or []
        parts = [
            str(a.get("attribute_value_name") or "").strip()
            for a in attrs
            if a.get("attribute_value_name") and a.get("attribute_value_name") != "-"
        ]
        if parts:
            return " ".join(parts)
    return None


def fetch_key_attributes(
    lcsc_part_number: str,
    request_delay: float = 5.0,
) -> str | None:
    """Fetch the Key Attributes string for an LCSC part.

    Tries the LCSC product page first, then the JLCPCB parts search API
    (``describe`` field) when the HTML page is blocked or missing the field.

    Returns
    -------
    str | None
        The Key Attributes / describe string, or ``None`` if both sources fail.
    """
    try:
        value = _fetch_key_attributes_from_lcsc_html(lcsc_part_number)
        if value:
            return value
        value = _fetch_key_attributes_from_jlcpcb(lcsc_part_number)
        if value:
            return value
        logger.warning(
            "fetch_key_attributes: no Key Attributes found for %s",
            lcsc_part_number,
        )
        return None
    finally:
        time.sleep(request_delay)


# ---------------------------------------------------------------------------
# Component downloader
# ---------------------------------------------------------------------------


def download_component(
    lcsc_part_number: str,
    downloads_dir: Path,
    force: bool = False,
    request_delay: float = 5.0,
) -> tuple[bool, str | None]:
    """Download KiCad symbol, footprint, and 3D model for one LCSC part.

    Files are staged under ``downloads_dir / lcsc_part_number /``.

    Parameters
    ----------
    lcsc_part_number:
        LCSC part number, e.g. ``"C14675"``.
    downloads_dir:
        Root staging directory (typically ``DOWNLOADS``).
    force:
        When ``True``, re-download even if files already exist.

    Returns
    -------
    tuple[bool, str | None]
        ``(True, ki_description)`` if the download succeeded (``ki_description``
        may be ``None`` if Key Attributes fetch failed), ``(True, None)`` if the
        download was skipped (already staged), or ``(False, None)`` on any error.
    """
    if EasyEDAImporter is None or ImportConfig is None:
        logger.warning(
            "download_component: EasyEDAImporter is not available; "
            "cannot download %s",
            lcsc_part_number,
        )
        return (False, None)

    staging_dir = downloads_dir / lcsc_part_number

    # Skip logic: if a .kicad_sym file already exists and force is False
    if not force and staging_dir.is_dir():
        existing_sym = list(staging_dir.glob("*.kicad_sym"))
        if existing_sym:
            logger.info(
                "skipping %s (already staged)", lcsc_part_number
            )
            return (True, None)

    logger.info("Downloading %s...", lcsc_part_number)

    # Ensure the staging subdirectory exists
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        config = ImportConfig(
            base_folder=staging_dir,
            lib_name=lcsc_part_number,
        )
        importer = EasyEDAImporter(config)
        importer.import_component(lcsc_part_number)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to download %s: %s", lcsc_part_number, exc
        )
        return (False, None)

    logger.info("Downloaded %s", lcsc_part_number)

    # LCSC Key Attributes first, DigiKey Description second, else empty.
    # MPN is not known at download time (comes from the CSV later), so DigiKey
    # is attempted with an empty MPN only when Key Attributes are missing —
    # callers can re-run enrich_descriptions once the symbol is written.
    key_attrs = fetch_key_attributes(lcsc_part_number, request_delay=request_delay)
    if key_attrs is not None:
        ki_description: str | None = parse_key_attributes(key_attrs)
    else:
        logger.warning(
            "download_component: failed to fetch Key Attributes for %s",
            lcsc_part_number,
        )
        ki_description = None

    return (True, ki_description)


# ---------------------------------------------------------------------------
# Library writer
# ---------------------------------------------------------------------------

# KiCad symbol library file header/footer template
_KICAD_SYM_LIB_HEADER = (
    "(kicad_symbol_lib\n"
    "\t(version 20231120)\n"
    "\t(generator \"lcsc_library_updater\")\n"
    "\t(generator_version \"1.0\")\n"
)
_KICAD_SYM_LIB_FOOTER = ")\n"

# Drawing and field layout taken from AT-CAP symbol CL21A226MAYNNNE.
# New capacitor symbols are rebuilt from this so they share one body size,
# pin style, and the same shown/hidden fields.
_CAP_PROP_SPEC = (
    ("Reference", "0 5.08 0", False),
    ("Value", "0 -5.08 0", False),
    ("Footprint", "0 -7.62 0", True),
    ("Datasheet", "0 -10.16 0", True),
    ("Description", "0 0 0", True),
    ("Manufacturer", "0 -12.7 0", True),
    ("MPN", "0 -15.24 0", True),
    ("LCSC Part", "0 -17.78 0", True),
    ("Supplier 1", "0 0 0", True),
    ("Supplier 1 PN", "0 0 0", True),
    ("Supplier 2", "0 0 0", True),
    ("Supplier 2 PN", "0 0 0", True),
    ("Price", "0 0 0", True),
    ("Price Date", "0 0 0", True),
    ("ki_keywords", "0 0 0", True),
    ("ki_description", "0 0 0", True),
)


def _cap_q(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _cap_prop(name: str, value: str, at: str, hide: bool) -> str:
    hide_line = "\n\t\t\t(hide yes)" if hide else ""
    return (
        f'\t\t(property {_cap_q(name)} {_cap_q(value)}\n'
        f"\t\t\t(at {at})\n"
        f"\t\t\t(show_name no)\n"
        f"\t\t\t(do_not_autoplace no){hide_line}\n"
        f"\t\t\t(effects\n"
        f"\t\t\t\t(font\n"
        f"\t\t\t\t\t(size 1.27 1.27)\n"
        f"\t\t\t\t)\n"
        f"\t\t\t)\n"
        f"\t\t)"
    )


def _cap_graphic(name: str) -> str:
    return f"""\t\t(symbol {_cap_q(name + "_0_1")}
\t\t\t(polyline
\t\t\t\t(pts
\t\t\t\t\t(xy -0.51 0) (xy -2.54 0)
\t\t\t\t)
\t\t\t\t(stroke
\t\t\t\t\t(width 0)
\t\t\t\t\t(type default)
\t\t\t\t)
\t\t\t\t(fill
\t\t\t\t\t(type none)
\t\t\t\t)
\t\t\t)
\t\t\t(polyline
\t\t\t\t(pts
\t\t\t\t\t(xy -0.51 -2.03) (xy -0.51 2.03)
\t\t\t\t)
\t\t\t\t(stroke
\t\t\t\t\t(width 0)
\t\t\t\t\t(type default)
\t\t\t\t)
\t\t\t\t(fill
\t\t\t\t\t(type none)
\t\t\t\t)
\t\t\t)
\t\t\t(polyline
\t\t\t\t(pts
\t\t\t\t\t(xy 0.51 2.03) (xy 0.51 -2.03)
\t\t\t\t)
\t\t\t\t(stroke
\t\t\t\t\t(width 0)
\t\t\t\t\t(type default)
\t\t\t\t)
\t\t\t\t(fill
\t\t\t\t\t(type none)
\t\t\t\t)
\t\t\t)
\t\t\t(polyline
\t\t\t\t(pts
\t\t\t\t\t(xy 2.54 0) (xy 0.51 0)
\t\t\t\t)
\t\t\t\t(stroke
\t\t\t\t\t(width 0)
\t\t\t\t\t(type default)
\t\t\t\t)
\t\t\t\t(fill
\t\t\t\t\t(type none)
\t\t\t\t)
\t\t\t)
\t\t\t(pin unspecified line
\t\t\t\t(at -5.08 0 0)
\t\t\t\t(length 2.54)
\t\t\t\t(name "1"
\t\t\t\t\t(effects
\t\t\t\t\t\t(font
\t\t\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t\t\t)
\t\t\t\t\t)
\t\t\t\t)
\t\t\t\t(number "1"
\t\t\t\t\t(effects
\t\t\t\t\t\t(font
\t\t\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t\t\t)
\t\t\t\t\t)
\t\t\t\t)
\t\t\t)
\t\t\t(pin unspecified line
\t\t\t\t(at 5.08 0 180)
\t\t\t\t(length 2.54)
\t\t\t\t(name "2"
\t\t\t\t\t(effects
\t\t\t\t\t\t(font
\t\t\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t\t\t)
\t\t\t\t\t)
\t\t\t\t)
\t\t\t\t(number "2"
\t\t\t\t\t(effects
\t\t\t\t\t\t(font
\t\t\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t\t\t)
\t\t\t\t\t)
\t\t\t\t)
\t\t\t)
\t\t)"""


def capacitor_symbol_block(name: str, fields: dict[str, str]) -> str:
    """Build one capacitor symbol using the CL21A226MAYNNNE template.

    The returned block starts at ``(symbol`` with no leading indent so
    ``write_at_libraries`` can prefix the library indent. Reference and
    Value are shown. Every other field is hidden. ``ki_keywords`` includes
    the LCSC part number so the symbol can be found by that code.
    """
    data = dict(fields)
    lcsc = data.get("LCSC Part", "")
    keywords = data.get("ki_keywords", "")
    if lcsc and lcsc not in keywords and lcsc not in name:
        keywords = f"{keywords} {lcsc}".strip()
    data["ki_keywords"] = keywords
    data.setdefault("Reference", "C")
    data.setdefault("Value", name)
    data.setdefault("Description", "")
    parts = [
        f'(symbol {_cap_q(name)}',
        "\t\t(exclude_from_sim no)",
        "\t\t(in_bom yes)",
        "\t\t(on_board yes)",
        "\t\t(in_pos_files yes)",
        "\t\t(duplicate_pin_numbers_are_jumpers no)",
    ]
    for prop_name, at, hide in _CAP_PROP_SPEC:
        parts.append(_cap_prop(prop_name, data.get(prop_name, ""), at, hide))
    parts.append(_cap_graphic(name))
    parts.append("\t\t(embedded_fonts no)")
    parts.append("\t)")
    return "\n".join(parts)


def apply_capacitor_template(block: str, lcsc_part: str = "") -> str:
    """Restyle a staged capacitor symbol onto the CL21A226MAYNNNE template."""
    name = _extract_symbol_name(block) or lcsc_part or "CAP"
    ki_desc = _extract_property(block, "ki_description") or ""
    desc = _extract_property(block, "Description") or ki_desc
    lcsc = _extract_property(block, "LCSC Part") or lcsc_part
    mfr = clean_manufacturer(_extract_property(block, "Manufacturer") or "")
    fields = {
        "Reference": "C",
        "Value": _extract_property(block, "Value") or name,
        "Footprint": _extract_property(block, "Footprint") or "",
        "Datasheet": _extract_property(block, "Datasheet") or "",
        "Description": desc,
        "Manufacturer": mfr,
        "MPN": _extract_property(block, "MPN") or "",
        "LCSC Part": lcsc,
        "Supplier 1": _extract_property(block, "Supplier 1") or ("LCSC" if lcsc else ""),
        "Supplier 1 PN": _extract_property(block, "Supplier 1 PN") or lcsc,
        "Supplier 2": _extract_property(block, "Supplier 2") or "DigiKey",
        "Supplier 2 PN": _extract_property(block, "Supplier 2 PN") or "",
        "Price": _extract_property(block, "Price") or "",
        "Price Date": _extract_property(block, "Price Date") or "",
        "ki_keywords": _extract_property(block, "ki_keywords") or "",
        "ki_description": ki_desc or desc,
    }
    return capacitor_symbol_block(name, fields)


def _extract_symbol_blocks(content: str) -> list[str]:
    """Extract individual ``(symbol "NAME" ...)`` blocks from a .kicad_sym file.

    Handles both tab-indented (KiCad 8 native) and 2-space-indented (easyeda2kicad)
    formats.  The top-level symbol block closes with either ``\\t)`` or ``  )``
    (exactly one tab or exactly two spaces) on its own line.
    """
    # Match from (symbol "..." up to the closing ) that is indented by exactly
    # one level — either a single tab (KiCad 8 native) or two spaces (easyeda2kicad).
    return re.findall(r'\(symbol\s+"[^"]+"\s+.*?\n(?:\t|  )\)', content, re.DOTALL)


def _extract_symbol_name(block: str) -> str | None:
    """Return the symbol name from a ``(symbol "NAME" ...)`` block, or None."""
    m = re.search(r'\(symbol\s+"([^"]+)"', block)
    return m.group(1) if m else None


def write_at_libraries(
    classified_components: dict,
    downloads_dir: Path,
    symbols_dir: Path,
    ki_descriptions: dict[str, str] | None = None,
) -> list[Path]:
    """Merge staged KiCad symbols into grouped ``AT-<TYPE>.kicad_sym`` files.

    Parameters
    ----------
    classified_components:
        Mapping of LCSC part number → metadata dict.  Each dict must contain
        a ``"type"`` key with one of the defined Component Type strings.
        Example::

            {
                "C14675": {
                    "description": "...",
                    "package": "...",
                    "manufacturer": "...",
                    "mfr_part": "...",
                    "type": "RES",
                },
                ...
            }

    downloads_dir:
        Root staging directory (typically ``DOWNLOADS``).  Staged symbol files
        are expected at ``downloads_dir / part_number / part_number.kicad_sym``.

    symbols_dir:
        Output directory for the grouped library files (typically ``SYMBOLS``).
        Created automatically if it does not exist.

    Returns
    -------
    list[Path]
        Paths of all ``.kicad_sym`` files written or updated.
    """
    # Ensure the output directory exists
    symbols_dir.mkdir(parents=True, exist_ok=True)

    # --- Group components by type -------------------------------------------
    by_type: dict[str, list[str]] = {}
    for part_number, meta in classified_components.items():
        comp_type = meta.get("type", "OTHER")
        by_type.setdefault(comp_type, []).append(part_number)

    written_files: list[Path] = []

    for comp_type, part_numbers in by_type.items():
        if not part_numbers:
            # Should not happen given setdefault logic, but guard anyway
            continue

        output_path = symbols_dir / f"AT-{comp_type}.kicad_sym"

        # --- Load existing symbols to avoid duplicates ----------------------
        existing_names: set[str] = set()
        existing_blocks: list[str] = []

        if output_path.exists():
            try:
                existing_content = output_path.read_text(encoding="utf-8")
                existing_blocks = _extract_symbol_blocks(existing_content)
                for block in existing_blocks:
                    name = _extract_symbol_name(block)
                    if name:
                        existing_names.add(name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Could not read existing library %s: %s — will overwrite",
                    output_path.name,
                    exc,
                )
                existing_blocks = []
                existing_names = set()

        # --- Collect new symbol blocks from staged files --------------------
        new_blocks: list[str] = []

        for part_number in part_numbers:
            staged_sym = downloads_dir / part_number / f"{part_number}.kicad_sym"

            if not staged_sym.exists():
                logger.warning(
                    "Staged symbol file missing for %s: %s — skipping",
                    part_number,
                    staged_sym,
                )
                continue

            try:
                staged_content = staged_sym.read_text(encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Could not read staged symbol file %s: %s — skipping",
                    staged_sym,
                    exc,
                )
                continue

            blocks = _extract_symbol_blocks(staged_content)

            for block in blocks:
                name = _extract_symbol_name(block)
                if name is None:
                    continue

                if name in existing_names:
                    logger.info("skipping duplicate %s", name)
                else:
                    logger.info("Adding symbol %s to AT-%s.kicad_sym", name, comp_type)
                    # Inject ki_description property if available and not already present
                    if ki_descriptions is not None:
                        ki_desc_value = ki_descriptions.get(part_number, "")
                        if ki_desc_value and '(property "ki_description"' not in block:
                            # Find the closing paren of the symbol block (\n\t) or \n  ))
                            _m = re.search(r'\n(\t|  )\)(\s*)$', block)
                            if _m:
                                _indent = _m.group(1)
                                _trailing = _m.group(2)
                                block = (
                                    block[:_m.start()]
                                    + f'\n{_indent}\t(property "ki_description" "{ki_desc_value}"'
                                    + "\n\t\t\t(at 0 0 0)\n"
                                    + "\t\t\t(hide yes)\n"
                                    + "\t\t\t(effects\n"
                                    + "\t\t\t\t(font\n"
                                    + "\t\t\t\t\t(size 1.27 1.27)\n"
                                    + "\t\t\t\t)\n"
                                    + "\t\t\t)\n"
                                    + "\t\t)"
                                    + f'\n{_indent})'
                                    + _trailing
                                )
                    part_meta = classified_components.get(part_number, {})
                    if comp_type == "CAP":
                        block = apply_capacitor_template(block, part_number)
                    block = ensure_mandatory_fields(
                        block,
                        comp_type=comp_type,
                        lcsc_part=part_number,
                        description=(ki_descriptions or {}).get(part_number, "") or part_meta.get("description", ""),
                        manufacturer=part_meta.get("manufacturer", ""),
                        mpn=part_meta.get("mfr_part", ""),
                        supplier2=part_meta.get("supplier2", "DigiKey"),
                        supplier2_pn=part_meta.get("supplier2_pn", ""),
                        price=part_meta.get("price", ""),
                        price_date=part_meta.get("price_date", ""),
                        normalize_ref=True,
                    )
                    new_blocks.append(block)
                    existing_names.add(name)

        # --- Write the output file ------------------------------------------
        all_blocks = existing_blocks + new_blocks

        # Skip writing if there are no symbols to write (all parts were skipped
        # due to missing staged files and there were no pre-existing symbols).
        if not all_blocks:
            logger.info(
                "No symbols to write for AT-%s.kicad_sym — skipping file creation",
                comp_type,
            )
            continue

        # Build file content
        lines = [_KICAD_SYM_LIB_HEADER]
        for block in all_blocks:
            lines.append(f"\t{block}\n")
        lines.append(_KICAD_SYM_LIB_FOOTER)

        output_path.write_text("".join(lines), encoding="utf-8")
        logger.info("Wrote %s (%d symbol(s))", output_path.name, len(all_blocks))
        written_files.append(output_path)

    return written_files


# ---------------------------------------------------------------------------
# Property helpers (one-line and multiline KiCad symbol property forms)
# ---------------------------------------------------------------------------


def _property_value_pattern(prop_name: str) -> re.Pattern[str]:
    """Regex that captures the value string of a named symbol property."""
    return re.compile(
        r'(\(property(?:\s|\n)+"'
        + re.escape(prop_name)
        + r'"(?:\s|\n)+")([^"]*)(")',
        re.MULTILINE,
    )


def _extract_property(block: str, prop_name: str) -> str | None:
    """Extract the value of a named property from a symbol block.

    Handles both one-line ``(property "Name" "value"`` and multiline forms.
    Returns the property value string, or ``None`` if the property is absent.
    """
    m = _property_value_pattern(prop_name).search(block)
    return m.group(2) if m else None


def _set_property(block: str, prop_name: str, value: str) -> str:
    """Set or insert a named property value in a symbol block.

    When the property already exists the value string is replaced.  When it is
    missing a compact one-line property is inserted before the block close.
    """
    pattern = _property_value_pattern(prop_name)
    if pattern.search(block):
        return pattern.sub(lambda m: m.group(1) + value + m.group(3), block, count=1)

    # KiCad 8+: (hide yes) is a sibling of (effects ...), not inside it.
    new_prop = (
        f'(property "{prop_name}" "{value}"\n'
        "\t\t\t(at 0 0 0)\n"
        "\t\t\t(hide yes)\n"
        "\t\t\t(effects\n"
        "\t\t\t\t(font\n"
        "\t\t\t\t\t(size 1.27 1.27)\n"
        "\t\t\t\t)\n"
        "\t\t\t)\n"
        "\t\t)"
    )
    m = re.search(r"\n(\t|  )\)(\s*)$", block)
    if m:
        indent = m.group(1)
        trailing = m.group(2)
        return (
            block[: m.start()]
            + f"\n{indent}\t{new_prop}"
            + f"\n{indent})"
            + trailing
        )
    return block


def _inject_ki_description(block: str, ki_desc: str) -> str:
    """Inject or overwrite the ``ki_description`` property in a symbol block."""
    return _set_property(block, "ki_description", ki_desc)


def _escape_prop_value(value: str) -> str:
    """Escape backslashes and double quotes for KiCad S-expression property strings."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def ensure_mandatory_fields(
    block: str,
    *,
    comp_type: str | None = None,
    lcsc_part: str = "",
    description: str = "",
    manufacturer: str = "",
    mpn: str = "",
    supplier2: str = "DigiKey",
    supplier2_pn: str = "",
    price: str = "",
    price_date: str = "",
    normalize_ref: bool = True,
) -> str:
    """Ensure all mandatory AderbTech symbol properties are present and normalized."""
    sym_name = _extract_symbol_name(block) or ""
    ki_desc = (_extract_property(block, "ki_description") or "").strip()
    existing_desc = (_extract_property(block, "Description") or "").strip()
    resolved_desc = (description or "").strip() or existing_desc or ki_desc

    existing_mfr = (_extract_property(block, "Manufacturer") or "").strip()
    resolved_mfr = clean_manufacturer(existing_mfr or manufacturer)

    existing_mpn = (_extract_property(block, "MPN") or "").strip()
    resolved_mpn = existing_mpn or (mpn or "").strip()

    existing_lcsc = (_extract_property(block, "LCSC Part") or "").strip()
    resolved_lcsc = existing_lcsc or (lcsc_part or "").strip()

    existing_s1 = (_extract_property(block, "Supplier 1") or "").strip()
    existing_s1_pn = (_extract_property(block, "Supplier 1 PN") or "").strip()
    resolved_s1 = existing_s1 or ("LCSC" if resolved_lcsc else "")
    resolved_s1_pn = existing_s1_pn or resolved_lcsc

    existing_s2 = (_extract_property(block, "Supplier 2") or "").strip()
    existing_s2_pn = (_extract_property(block, "Supplier 2 PN") or "").strip()
    resolved_s2 = (supplier2 or "").strip() if supplier2_pn else (existing_s2 or (supplier2 or "DigiKey").strip())
    resolved_s2_pn = (supplier2_pn or "").strip() or existing_s2_pn

    existing_price = (_extract_property(block, "Price") or "").strip()
    existing_pdate = (_extract_property(block, "Price Date") or "").strip()
    resolved_price = (price or "").strip() or existing_price
    resolved_pdate = (price_date or "").strip() or existing_pdate
    if not resolved_price:
        resolved_pdate = ""

    if normalize_ref and comp_type:
        current_ref = _extract_property(block, "Reference") or ""
        new_ref = normalize_reference_prefix(
            comp_type,
            current_ref=current_ref,
            description=resolved_desc,
            name=sym_name,
            mpn=resolved_mpn,
        )
        block = _set_property(block, "Reference", new_ref)

    updates = (
        ("Description", resolved_desc),
        ("Manufacturer", resolved_mfr),
        ("MPN", resolved_mpn),
        ("LCSC Part", resolved_lcsc),
        ("Supplier 1", resolved_s1),
        ("Supplier 1 PN", resolved_s1_pn),
        ("Supplier 2", resolved_s2),
        ("Supplier 2 PN", resolved_s2_pn),
        ("Price", resolved_price),
        ("Price Date", resolved_pdate),
    )
    for prop_name, prop_val in updates:
        block = _set_property(block, prop_name, _escape_prop_value(prop_val))

    return block


# ---------------------------------------------------------------------------
# DigiKey description lookup
# ---------------------------------------------------------------------------


def fetch_digikey_description(
    mpn: str,
    request_delay: float = 5.0,
) -> str | None:
    """Fetch DigiKey's short Description for a manufacturer part number.

    Looks up ``mpn`` on digikey.co.za and returns the ``Description`` field
    only when the result's manufacturer product number matches ``mpn``.
    Returns ``None`` when there is no match or the request fails.
    """
    if _requests is None:
        logger.warning(
            "fetch_digikey_description: 'requests' is not installed; "
            "cannot look up %s",
            mpn,
        )
        return None

    mpn = (mpn or "").strip()
    if not mpn:
        return None

    search_url = (
        "https://www.digikey.co.za/en/products/result?keywords="
        + quote(mpn)
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; AderbTech-KiCad-Library/1.0; "
            "+https://github.com/aderbtech)"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        response = _requests.get(search_url, timeout=20, headers=headers)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "fetch_digikey_description: HTTP request failed for %s: %s",
            mpn,
            exc,
        )
        return None
    finally:
        time.sleep(request_delay)

    html = response.text
    mpn_upper = mpn.upper()

    # Prefer structured JSON embedded in the page (__NEXT_DATA__ or similar).
    for match in re.finditer(
        r'"manufacturerProductNumber"\s*:\s*"([^"]+)"',
        html,
        re.IGNORECASE,
    ):
        found_mpn = match.group(1).strip()
        if found_mpn.upper() != mpn_upper:
            continue
        window = html[match.start() : match.start() + 2500]
        desc = re.search(r'"description"\s*:\s*"([^"]+)"', window, re.IGNORECASE)
        if desc:
            value = desc.group(1).strip()
            if value:
                return value

    # Fallback: Description table cell near a matching MPN string.
    for match in re.finditer(
        r'Description</[^>]+>\s*<[^>]+>\s*([^<]+)',
        html,
        re.IGNORECASE,
    ):
        value = match.group(1).strip()
        if not value:
            continue
        context_start = max(0, match.start() - 800)
        context = html[context_start : match.end()]
        if mpn_upper in context.upper():
            return value

    logger.warning(
        "fetch_digikey_description: no Description found for MPN %s",
        mpn,
    )
    return None


def resolve_ki_description(
    lcsc_part: str,
    mpn: str = "",
    request_delay: float = 5.0,
) -> str:
    """Return the best available ``ki_description`` for a part.

    Order: LCSC Key Attributes (parsed) → DigiKey Description → empty string.
    """
    key_attrs = fetch_key_attributes(lcsc_part, request_delay=request_delay)
    if key_attrs:
        parsed = parse_key_attributes(key_attrs).strip()
        if parsed:
            return parsed

    digikey = fetch_digikey_description(mpn, request_delay=request_delay)
    if digikey:
        return digikey.strip()

    return ""


# ---------------------------------------------------------------------------
# Footprint / 3D model install
# ---------------------------------------------------------------------------


def _pad_signature(footprint_text: str) -> str:
    """Stable signature of pad number, position, and size for dedup."""
    pads = re.findall(
        r"\(pad\s+(\S+)\s+\S+\s+\S+\s+\(at\s+([^)]+)\)\s+\(size\s+([^)]+)\)",
        footprint_text,
    )
    if not pads:
        # Older easyeda2kicad one-line pad form:
        # (pad 1 smd rect (at -0.75 0.00 0.00) (size 0.806 0.864) ...)
        pads = re.findall(
            r"\(pad\s+(\S+)\s+\S+\s+\S+\s+\(at\s+([^)]+)\)\s+\(size\s+([^)]+)\)",
            footprint_text,
        )
    normalized = []
    for number, at, size in pads:
        at_nums = " ".join(at.split())
        size_nums = " ".join(size.split())
        normalized.append(f"{number}|{at_nums}|{size_nums}")
    return "\n".join(sorted(normalized))


def _find_staged_footprint(downloads_dir: Path, lcsc_part: str, fp_name: str) -> Path | None:
    """Locate ``fp_name.kicad_mod`` under the staged download for ``lcsc_part``."""
    part_dir = downloads_dir / lcsc_part
    if not part_dir.is_dir():
        return None
    direct = part_dir / f"{lcsc_part}.pretty" / f"{fp_name}.kicad_mod"
    if direct.is_file():
        return direct
    matches = list(part_dir.rglob(f"{fp_name}.kicad_mod"))
    return matches[0] if matches else None


def _find_staged_models(
    downloads_dir: Path,
    lcsc_part: str,
    model_stem: str,
) -> list[Path]:
    """Return STEP then WRL files for ``model_stem`` under the staged download."""
    part_dir = downloads_dir / lcsc_part
    if not part_dir.is_dir():
        return []
    found: list[Path] = []
    for ext in (".step", ".STEP", ".wrl", ".WRL"):
        for path in part_dir.rglob(f"{model_stem}{ext}"):
            if path not in found:
                found.append(path)
    return found


def _rewrite_footprint_model(
    footprint_text: str,
    lib_name: str,
    model_filename: str | None,
    model_prefix: str | None = None,
) -> str:
    """Point the footprint's 3D model at the AderbTech model library."""
    if model_filename:
        prefix = model_prefix or f"${{{PATH_VAR}}}/3dmodels"
        new_path = f"{prefix}/{lib_name}.3dshapes/{model_filename}"
        if re.search(r'\(model\s+"[^"]+"', footprint_text):
            return re.sub(
                r'\(model\s+"[^"]+"',
                f'(model "{new_path}"',
                footprint_text,
                count=1,
            )
        # No model block — leave footprint as-is.
        return footprint_text

    # Drop broken model references when we have nothing to point at.
    return re.sub(
        r'\n?\t*\(model\s+".*?"\s*\n(?:\t*\(.*?\n)*?\t*\)',
        "",
        footprint_text,
        count=1,
        flags=re.DOTALL,
    )


def _choose_footprint_name(
    pretty_dir: Path,
    base_name: str,
    lcsc_part: str,
    footprint_text: str,
) -> str:
    """Return the footprint filename stem to use, deduping by pad geometry."""
    target = pretty_dir / f"{base_name}.kicad_mod"
    new_sig = _pad_signature(footprint_text)
    if not target.exists():
        return base_name

    existing = target.read_text(encoding="utf-8", errors="replace")
    if _pad_signature(existing) == new_sig:
        return base_name

    unique = f"{base_name}_{lcsc_part}"
    logger.info(
        "Pad geometry differs for %s — storing as %s",
        base_name,
        unique,
    )
    return unique


def _rewrite_symbol_file(path: Path, header: str, blocks: list[str]) -> None:
    """Write a ``.kicad_sym`` file from a preserved header and symbol blocks."""
    if not blocks:
        return
    body = "\n\t".join(blocks)
    path.write_text(header + body + "\n)\n", encoding="utf-8")


def install_library_assets(
    symbols_dir: Path,
    downloads_dir: Path,
    footprints_dir: Path | None = None,
    models_dir: Path | None = None,
    model_prefix: str | None = None,
) -> dict:
    """Copy staged footprints/3D models into per-type libraries and fix refs.

    For every symbol in every ``AT-*.kicad_sym`` whose Footprint is still
    ``Cxxxxx:Name``, copies the staged footprint into
    ``footprints/AT-TYPE.pretty``, copies STEP/WRL into
    ``3dmodels/AT-TYPE.3dshapes``, rewrites the model path to
    ``${ADERBTECH_LIB}/...``, and sets the symbol Footprint to
    ``AT-TYPE:Name``.  Does not modify ``downloads_dir``.

    Returns a summary dict with counts.
    """
    footprints_dir = footprints_dir or FOOTPRINTS
    models_dir = models_dir or MODELS

    installed = 0
    reused = 0
    renamed = 0
    skipped = 0
    warnings = 0

    sym_files = sorted(symbols_dir.glob("AT-*.kicad_sym"))
    for sym_file in sym_files:
        lib_name = sym_file.stem  # AT-RES
        try:
            content = sym_file.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not read %s: %s", sym_file, exc)
            warnings += 1
            continue

        first = re.search(r'\(symbol\s+"', content)
        header = content[: first.start()] if first else content
        blocks = _extract_symbol_blocks(content)
        if not blocks:
            continue

        pretty_dir = footprints_dir / f"{lib_name}.pretty"
        shapes_dir = models_dir / f"{lib_name}.3dshapes"
        updated_blocks: list[str] = []
        file_changed = False

        for block in blocks:
            sym_name = _extract_symbol_name(block) or "?"
            footprint_ref = _extract_property(block, "Footprint") or ""
            lcsc_part = _extract_property(block, "LCSC Part") or ""

            if footprint_ref.startswith(f"{lib_name}:"):
                skipped += 1
                updated_blocks.append(block)
                continue

            match = re.match(r"^(C\d+):(.+)$", footprint_ref)
            if not match:
                logger.warning(
                    "install_library_assets: %s has unexpected Footprint %r",
                    sym_name,
                    footprint_ref,
                )
                warnings += 1
                updated_blocks.append(block)
                continue

            src_lcsc, fp_name = match.group(1), match.group(2)
            if not lcsc_part:
                lcsc_part = src_lcsc

            staged = _find_staged_footprint(downloads_dir, src_lcsc, fp_name)
            if staged is None:
                logger.warning(
                    "install_library_assets: missing staged footprint for %s "
                    "(%s:%s) — leaving symbol unchanged",
                    sym_name,
                    src_lcsc,
                    fp_name,
                )
                warnings += 1
                updated_blocks.append(block)
                continue

            pretty_dir.mkdir(parents=True, exist_ok=True)
            shapes_dir.mkdir(parents=True, exist_ok=True)

            fp_text = staged.read_text(encoding="utf-8", errors="replace")
            chosen = _choose_footprint_name(pretty_dir, fp_name, lcsc_part, fp_text)
            dest_fp = pretty_dir / f"{chosen}.kicad_mod"

            model_match = re.search(r'\(model\s+"([^"]+)"', fp_text)
            model_stem = Path(model_match.group(1)).stem if model_match else fp_name
            model_files = _find_staged_models(downloads_dir, src_lcsc, model_stem)

            model_filename: str | None = None
            for model_path in model_files:
                dest_model = shapes_dir / model_path.name
                if not dest_model.exists():
                    shutil.copy2(model_path, dest_model)
                # Prefer STEP over WRL for the footprint reference.
                if model_path.suffix.lower() == ".step":
                    model_filename = model_path.name
                elif model_filename is None:
                    model_filename = model_path.name

            new_fp_text = _rewrite_footprint_model(
                fp_text, lib_name, model_filename, model_prefix
            )
            # Keep LCSC Part property for traceability; update module/value name if renamed.
            if chosen != fp_name:
                new_fp_text = re.sub(
                    rf"(\((?:module|footprint)\s+(?:[^:\s\"]+:)?){re.escape(fp_name)}",
                    rf"\1{chosen}",
                    new_fp_text,
                    count=1,
                )
                renamed += 1
            elif dest_fp.exists():
                reused += 1
            else:
                installed += 1

            if not dest_fp.exists() or chosen != fp_name:
                dest_fp.write_text(new_fp_text, encoding="utf-8")
            elif dest_fp.exists() and "${EASYEDA2KICAD}" in dest_fp.read_text(
                encoding="utf-8", errors="replace"
            ):
                # Repair model path on an earlier copy that still points at EasyEDA.
                dest_fp.write_text(
                    _rewrite_footprint_model(
                        dest_fp.read_text(encoding="utf-8", errors="replace"),
                        lib_name,
                        model_filename,
                        model_prefix,
                    ),
                    encoding="utf-8",
                )

            new_ref = f"{lib_name}:{chosen}"
            new_block = _set_property(block, "Footprint", new_ref)
            updated_blocks.append(new_block)
            file_changed = True
            logger.info(
                "install_library_assets: %s → %s",
                sym_name,
                new_ref,
            )

        if file_changed:
            _rewrite_symbol_file(sym_file, header, updated_blocks)

    return {
        "installed": installed,
        "reused": reused,
        "renamed": renamed,
        "skipped": skipped,
        "warnings": warnings,
    }


def enrich_descriptions(
    symbols_dir: Path,
    force: bool = True,
    request_delay: float = 5.0,
) -> dict:
    """Set ``ki_description`` on every ``AT-*`` symbol.

    Uses LCSC Key Attributes first, then DigiKey Description, then empty.
    When ``force`` is True every symbol is refreshed.  When False, symbols
    that already have a non-empty ``ki_description`` that differs from both
    the MPN and the Value field are left alone.
    """
    updated = 0
    cleared = 0
    skipped = 0
    warnings = 0

    sym_files = sorted(symbols_dir.glob("AT-*.kicad_sym"))
    # Preload blocks for progress counting
    files_data: list[tuple[Path, str, list[str]]] = []
    for sym_file in sym_files:
        try:
            content = sym_file.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not read %s: %s", sym_file, exc)
            warnings += 1
            continue
        first = re.search(r'\(symbol\s+"', content)
        header = content[: first.start()] if first else content
        blocks = _extract_symbol_blocks(content)
        files_data.append((sym_file, header, blocks))

    total = sum(len(blocks) for _, _, blocks in files_data)
    processed = 0
    print(
        f"Descriptions: {total} symbol(s) across {len(files_data)} library file(s).",
        flush=True,
    )

    for sym_file, header, blocks in files_data:
        print(f"\n[{sym_file.name}]", flush=True)
        updated_blocks: list[str] = []
        file_changed = False

        for block in blocks:
            processed += 1
            sym_name = _extract_symbol_name(block) or "?"
            existing = (_extract_property(block, "ki_description") or "").strip()
            mpn = (_extract_property(block, "MPN") or "").strip()
            value = (_extract_property(block, "Value") or "").strip()
            lcsc_part = (_extract_property(block, "LCSC Part") or "").strip()

            looks_like_part_number = bool(
                existing
                and (
                    existing in {mpn, value, sym_name}
                    or (mpn and existing in mpn)
                    or (value and existing in value)
                    or (sym_name and existing in sym_name)
                )
            )
            if existing and not force and not looks_like_part_number:
                print(
                    f"  [{processed}/{total}] {sym_name} — keep {existing!r}",
                    flush=True,
                )
                skipped += 1
                updated_blocks.append(block)
                continue

            if not lcsc_part:
                print(
                    f"  [{processed}/{total}] {sym_name} — no LCSC Part, clearing",
                    flush=True,
                )
                new_block = _inject_ki_description(block, "")
                updated_blocks.append(new_block)
                file_changed = True
                cleared += 1
                warnings += 1
                continue

            print(
                f"  [{processed}/{total}] {sym_name} ({lcsc_part}) — resolving...",
                end=" ",
                flush=True,
            )
            key_attrs = fetch_key_attributes(
                lcsc_part, request_delay=request_delay
            )
            if key_attrs:
                ki_desc = parse_key_attributes(key_attrs).strip()
                source = "lcsc"
            else:
                digikey = fetch_digikey_description(
                    mpn, request_delay=request_delay
                )
                if digikey:
                    ki_desc = digikey.strip()
                    source = "digikey"
                else:
                    # Both sources unavailable. Keep a real existing description;
                    # clear only placeholders that are just the MPN/value/name.
                    if existing and not looks_like_part_number:
                        print(f"keep {existing!r} (fetch failed)", flush=True)
                        skipped += 1
                        updated_blocks.append(block)
                        continue
                    ki_desc = ""
                    source = "empty"

            print(f"→ {ki_desc!r} ({source})", flush=True)

            new_block = _inject_ki_description(block, ki_desc)
            updated_blocks.append(new_block)
            file_changed = True
            if ki_desc:
                updated += 1
            else:
                cleared += 1

        if file_changed:
            _rewrite_symbol_file(sym_file, header, updated_blocks)

    return {
        "updated": updated,
        "cleared": cleared,
        "skipped": skipped,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Backfill function
# ---------------------------------------------------------------------------


def backfill_ki_descriptions(symbols_dir: Path, force: bool = False) -> dict:
    """Scan ``AT-*.kicad_sym`` files and add missing ``ki_description`` values.

    For each symbol in each file:

    * If the symbol already has a non-empty ``ki_description`` and
      ``force=False``, the symbol is skipped (``skipped`` counter incremented).
    * If the ``"LCSC Part"`` property is absent or empty, a WARNING is logged
      and the symbol is skipped (``warnings`` counter incremented).
    * Otherwise, ``fetch_key_attributes`` and ``parse_key_attributes`` are
      called to derive the ``ki_description`` value, which is then injected
      (or overwritten when ``force=True``) into the symbol block.

    The ``.kicad_sym`` file is rewritten in-place, preserving the original
    ``(kicad_symbol_lib ...)`` wrapper, ``(version ...)`` header, and all
    other symbol content unchanged.

    Parameters
    ----------
    symbols_dir:
        Path to the ``symbols/`` directory containing ``AT-*.kicad_sym`` files.
    force:
        When ``True``, overwrite existing non-empty ``ki_description`` values.

    Returns
    -------
    dict
        ``{"backfilled": int, "skipped": int, "warnings": int}``
    """
    backfilled = 0
    skipped = 0
    warnings = 0

    sym_files = sorted(symbols_dir.glob("AT-*.kicad_sym"))
    if not sym_files:
        logger.info(
            "backfill_ki_descriptions: no AT-*.kicad_sym files found in %s",
            symbols_dir,
        )
        return {"backfilled": 0, "skipped": 0, "warnings": 0}

    # Pre-count total symbols that need fetching so we can show N/total progress
    _all_blocks_by_file: list[tuple] = []
    for sym_file in sym_files:
        try:
            _content = sym_file.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            _all_blocks_by_file.append((sym_file, None, []))
            continue
        _first = re.search(r'\(symbol\s+"', _content)
        _header = _content[: _first.start()] if _first else _content
        _blocks = _extract_symbol_blocks(_content)
        _all_blocks_by_file.append((sym_file, _header, _blocks))

    total_symbols = sum(len(b) for _, _, b in _all_blocks_by_file)
    processed = 0
    print(f"Backfill: {total_symbols} symbols to process across {len(sym_files)} library file(s).", flush=True)

    for sym_file, header, blocks in _all_blocks_by_file:
        print(f"\n[{sym_file.name}]", flush=True)

        if header is None:
            warnings += 1
            continue

        if not blocks:
            print(f"  (no symbol blocks — skipping)", flush=True)
            continue

        updated_blocks: list[str] = []
        file_changed = False

        for block in blocks:
            processed += 1
            sym_name = _extract_symbol_name(block)

            # Check for existing non-empty ki_description
            existing_ki_desc = _extract_property(block, "ki_description")
            if existing_ki_desc and not force:
                print(f"  [{processed}/{total_symbols}] {sym_name} — already has ki_description, skipping", flush=True)
                skipped += 1
                updated_blocks.append(block)
                continue

            # Read the LCSC Part property
            lcsc_part = _extract_property(block, "LCSC Part")
            if not lcsc_part:
                print(f"  [{processed}/{total_symbols}] {sym_name} — WARNING: no 'LCSC Part' property, skipping", flush=True)
                logger.warning(
                    "backfill_ki_descriptions: symbol %s has no 'LCSC Part' property — skipping",
                    sym_name,
                )
                warnings += 1
                updated_blocks.append(block)
                continue

            print(f"  [{processed}/{total_symbols}] {sym_name} ({lcsc_part}) — fetching...", end=" ", flush=True)

            mpn = (_extract_property(block, "MPN") or "").strip()
            ki_desc = resolve_ki_description(lcsc_part, mpn=mpn)
            print(f"→ {ki_desc!r}", flush=True)

            if not ki_desc and not existing_ki_desc:
                logger.warning(
                    "backfill_ki_descriptions: could not resolve description for %s (%s)",
                    sym_name,
                    lcsc_part,
                )
                warnings += 1
                updated_blocks.append(block)
                continue

            # Inject or overwrite ki_description (empty string clears a bad value)
            updated_block = _inject_ki_description(block, ki_desc)
            updated_blocks.append(updated_block)
            backfilled += 1
            file_changed = True
            logger.info(
                "backfill_ki_descriptions: backfilled %s → %r", sym_name, ki_desc
            )

        # Rewrite the file only if something changed
        if file_changed:
            body = "\n\t".join(updated_blocks)
            new_content = header + body + "\n)\n"
            sym_file.write_text(new_content, encoding="utf-8")
            logger.info(
                "backfill_ki_descriptions: wrote updated %s", sym_file.name
            )

    return {"backfilled": backfilled, "skipped": skipped, "warnings": warnings}


def import_lcsc_part(
    part_number: str,
    symbols_dir: Path,
    footprints_dir: Path,
    models_dir: Path,
    downloads_dir: Path,
    model_prefix: str | None = None,
    request_delay: float = 5.0,
    comp_type: str | None = None,
) -> str:
    """Download one LCSC part and merge it into the AT-* libraries.

    ``comp_type`` selects the library, such as ``CAP`` for ``AT-CAP``.
    When it is omitted, the part is classified from its description.

    Returns the component type that was written.
    """
    part_number = part_number.strip()
    if not re.fullmatch(r"C\d+", part_number):
        raise ValueError(
            f"Expected an LCSC id like C14675, got {part_number!r}"
        )

    ok, ki_description = download_component(
        part_number, downloads_dir, request_delay=request_delay
    )
    if not ok:
        raise RuntimeError(f"Could not download {part_number}")

    description = ki_description or ""
    if not description:
        key_attrs = fetch_key_attributes(part_number, request_delay=request_delay)
        if key_attrs:
            description = parse_key_attributes(key_attrs) or ""

    if comp_type:
        comp_type = comp_type.strip().upper()
        if comp_type not in VALID_TYPES:
            raise ValueError(
                f"Choose a component type. {comp_type!r} is not one of them."
            )
    else:
        comp_type = classify_component(description)
    # Extract MPN from staged symbol so secondary supplier lookup can run
    staged_mpn = ""
    staged_sym_path = downloads_dir / part_number / f"{part_number}.kicad_sym"
    if staged_sym_path.is_file():
        try:
            staged_blocks = _extract_symbol_blocks(staged_sym_path.read_text(encoding="utf-8"))
            if staged_blocks:
                staged_mpn = (_extract_property(staged_blocks[0], "MPN") or "").strip()
        except Exception:  # noqa: BLE001
            staged_mpn = ""

    supplier2_name = "DigiKey"
    supplier2_pn = ""
    price_str = ""
    price_date = ""
    if staged_mpn:
        try:
            from supplier_lookup import lookup_secondary_supplier
        except ImportError:
            from .supplier_lookup import lookup_secondary_supplier  # type: ignore[no-redef]
        secondary = lookup_secondary_supplier(staged_mpn)
        if secondary is not None:
            supplier2_name = secondary.supplier
            supplier2_pn = secondary.part_number
            price_str = secondary.formatted_price()
            price_date = secondary.price_date
            if not description and secondary.description:
                description = secondary.description

    meta = {
        "description": description,
        "package": "",
        "manufacturer": "",
        "mfr_part": staged_mpn,
        "type": comp_type,
        "supplier2": supplier2_name,
        "supplier2_pn": supplier2_pn,
        "price": price_str,
        "price_date": price_date,
    }
    ki_descriptions = {part_number: description} if description else None
    write_at_libraries(
        {part_number: meta},
        downloads_dir,
        symbols_dir,
        ki_descriptions=ki_descriptions,
    )
    install_library_assets(
        symbols_dir,
        downloads_dir,
        footprints_dir,
        models_dir,
        model_prefix=model_prefix,
    )
    return comp_type


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """CLI entry point for the LCSC KiCad Library Updater."""

    # 1. Configure logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    # 2. Parse args
    parser = argparse.ArgumentParser(
        description="Update KiCad AT-* symbol libraries from LCSC purchase CSVs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Parse CSVs and log what would be downloaded/written "
            "without making API calls or writing files."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download all components even if staged files already exist.",
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help=(
            "Scan existing AT-*.kicad_sym files and add missing ki_description "
            "values in-place. When passed without other flags, only the backfill "
            "runs (no CSV reading, no downloading, no library writing)."
        ),
    )
    parser.add_argument(
        "--install-only",
        action="store_true",
        help=(
            "Install footprints and 3D models for every existing AT-* symbol, "
            "then enrich descriptions. Skips CSV reading and downloads."
        ),
    )
    parser.add_argument(
        "--enrich-descriptions",
        action="store_true",
        help="Refresh ki_description on every AT-* symbol (LCSC then DigiKey).",
    )
    parser.add_argument(
        "--request-delay",
        type=float,
        default=5.0,
        help="Seconds to wait after each LCSC/DigiKey HTTP request (default 5).",
    )
    args = parser.parse_args()

    # 2b. Backfill-only mode: run backfill and exit before CSV/download/write steps
    if args.backfill:
        result = backfill_ki_descriptions(SYMBOLS, force=args.force)
        print("=== Backfill Summary ===")
        print(f"Symbols backfilled: {result['backfilled']}")
        print(f"Symbols skipped (already had ki_description): {result['skipped']}")
        print(f"Warnings (fetch failures): {result['warnings']}")
        sys.exit(0)

    # 2c. Install-only mode: file footprints and 3D models for every AT-* symbol
    if args.install_only:
        install_result = install_library_assets(SYMBOLS, DOWNLOADS, FOOTPRINTS, MODELS)
        print("=== Install Summary ===")
        print(f"Footprints installed: {install_result['installed']}")
        print(f"Footprints reused: {install_result['reused']}")
        print(f"Footprints renamed (pad mismatch): {install_result['renamed']}")
        print(f"Symbols already filed: {install_result['skipped']}")
        print(f"Warnings: {install_result['warnings']}")
        sys.exit(0)

    if args.enrich_descriptions:
        enrich_result = enrich_descriptions(
            SYMBOLS,
            force=args.force or True,
            request_delay=args.request_delay,
        )
        print("=== Description Summary ===")
        print(f"Updated: {enrich_result['updated']}")
        print(f"Cleared (empty): {enrich_result['cleared']}")
        print(f"Skipped: {enrich_result['skipped']}")
        print(f"Warnings: {enrich_result['warnings']}")
        sys.exit(0)

    # 3. Validate PURCHASES dir
    if not PURCHASES.exists():
        logger.error(
            "lcsc_purchases/ directory not found: %s — aborting.", PURCHASES
        )
        sys.exit(1)

    # 4. Read purchase CSVs
    parts = read_purchase_csvs(PURCHASES)

    # 5. Classify each component
    for part_number, meta in parts.items():
        comp_type = classify_component(meta["description"])
        meta["type"] = comp_type
        logger.info("Classified %s → %s", part_number, comp_type)

    # 6. Download (unless --dry-run)
    downloaded = 0
    skipped = 0
    errors = 0
    ki_descriptions: dict[str, str] = {}

    if args.dry_run:
        for part_number in parts:
            logger.info("[dry-run] Would download %s", part_number)
    else:
        for part_number in parts:
            staging_dir = DOWNLOADS / part_number
            already_staged = (
                staging_dir.is_dir()
                and bool(list(staging_dir.glob("*.kicad_sym")))
            )

            if already_staged and not args.force:
                skipped += 1
            else:
                success, ki_description = download_component(part_number, DOWNLOADS, force=args.force)
                if success:
                    if already_staged:
                        # force=True re-downloaded an already-staged part
                        downloaded += 1
                    else:
                        downloaded += 1
                    if ki_description is not None:
                        ki_descriptions[part_number] = ki_description
                else:
                    errors += 1

    # 7. Write AT-* libraries (unless --dry-run)
    written_files: list[Path] = []

    install_result = {
        "installed": 0,
        "reused": 0,
        "renamed": 0,
        "skipped": 0,
        "warnings": 0,
    }

    if args.dry_run:
        # Group by type and log what would be written
        by_type: dict[str, list[str]] = {}
        for part_number, meta in parts.items():
            comp_type = meta.get("type", "OTHER")
            by_type.setdefault(comp_type, []).append(part_number)
        for comp_type, part_numbers in by_type.items():
            logger.info(
                "[dry-run] Would write AT-%s.kicad_sym with %d part(s): %s",
                comp_type,
                len(part_numbers),
                ", ".join(part_numbers),
            )
    else:
        written_files = write_at_libraries(
            parts, DOWNLOADS, SYMBOLS, ki_descriptions=ki_descriptions
        )
        install_result = install_library_assets(
            SYMBOLS, DOWNLOADS, FOOTPRINTS, MODELS
        )

    # 8. Print summary
    print("=== Summary ===")
    print(f"Total parts: {len(parts)}")
    if args.dry_run:
        print("Downloaded: 0 (dry-run)")
        print("Skipped (already staged): 0 (dry-run)")
        print("Errors: 0 (dry-run)")
        print("Files written/updated: 0 (dry-run)")
    else:
        print(f"Downloaded: {downloaded}")
        print(f"Skipped (already staged): {skipped}")
        print(f"Errors: {errors}")
        print(f"Files written/updated: {len(written_files)}")
        for f in written_files:
            print(f"  - {f.name}")
        print(f"Footprints installed: {install_result['installed']}")
        print(f"Footprints reused: {install_result['reused']}")
        print(f"Footprints renamed: {install_result['renamed']}")
        print(f"Install warnings: {install_result['warnings']}")

    # 9. Exit 0 on success
    sys.exit(0)


if __name__ == "__main__":
    main()
