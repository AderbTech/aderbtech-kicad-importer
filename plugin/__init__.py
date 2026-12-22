"""AderbTech KiCad 10 IPC importer plugin package.

KiCad 10 launches this plugin via the IPC action entrypoint defined in
plugin.json (impart_action.py). Legacy SWIG pcbnew.ActionPlugin
registration has been removed ahead of KiCad 11.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

plugin_dir = Path(__file__).resolve().parent
logger = logging.getLogger("impart_plugin")


def setup_submodule_paths() -> bool:
    """Add vendored submodule directories to sys.path."""
    try:
        for rel in (("kiutils", "src"), ("easyeda2kicad",), ()):
            target = plugin_dir.joinpath(*rel) if rel else plugin_dir
            if target.exists():
                target_str = str(target)
                if target_str not in sys.path:
                    sys.path.insert(0, target_str)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to setup submodule paths: %s", exc)
        return False
