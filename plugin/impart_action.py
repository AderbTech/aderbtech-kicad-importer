"""
KiCad Import Plugin for library files from various sources.
Supports Octopart, Samacsys, Ultralibrarian, Snapeda and EasyEDA.
"""

from __future__ import annotations

import atexit
import hashlib
import logging
import os
import socket
import sys
from pathlib import Path
from threading import Thread
from time import sleep
from typing import Any, Callable

# Setup paths for local imports
script_dir = Path(__file__).resolve().parent
if str(script_dir) not in sys.path:
    sys.path.insert(0, str(script_dir))

_PLUGIN_PORT = 49152 + (int(hashlib.md5(str(script_dir).encode()).hexdigest(), 16) % 16383)


def quick_instance_check() -> bool:
    """Quick pre-logging check: is another instance already listening?

    Only used to decide the logging mode before full IPC verification.
    The real check (bind attempt) happens in instance_manager.is_already_running().
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.5)
        s.connect(("127.0.0.1", _PLUGIN_PORT))
        return True
    except OSError:
        return False
    finally:
        s.close()


if __name__ == "__main__":
    is_new_instance = not quick_instance_check()

    if is_new_instance:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s %(levelname)s [%(name)s:%(filename)s:%(lineno)d]: %(message)s",
            filename=script_dir / "plugin.log",
            filemode="w",  # Overwrite for new instance
        )
        logging.info("New instance started - log file reset")
    else:
        logging.basicConfig(
            level=logging.WARNING,
            format="%(message)s",
            filename=script_dir / "plugin.log",
            filemode="a",  # Append for existing instance
        )
        logging.warning("Another instance detected - exiting or continuing with limited logging")

    logging.debug("Application starting...")

# Import dependencies
try:
    import wx

    logging.info("Successfully imported wx module")
except Exception:
    logging.exception("Failed to import wx module")
    raise

try:
    # Try relative imports first (when run as module)
    from .ConfigHandler import ConfigHandler
    from .FileHandler import FileHandler
    from .impart_gui import impartGUI
    from .KiCad_Settings import KiCad_Settings
    from .KiCadImport import LibImporter
    from .KiCadSettingsPaths import KiCadApp
    from .single_instance_manager import SingleInstanceManager

    logging.info("Successfully imported all local modules using relative imports")

except ImportError as e1:
    try:
        # Fallback to absolute imports (when run as script)
        from ConfigHandler import ConfigHandler  # type: ignore[import-not-found,no-redef]
        from FileHandler import FileHandler  # type: ignore[import-not-found,no-redef]
        from impart_gui import impartGUI  # type: ignore[import-not-found,no-redef]
        from KiCad_Settings import KiCad_Settings  # type: ignore[import-not-found,no-redef]
        from KiCadImport import LibImporter  # type: ignore[import-not-found,no-redef]
        from KiCadSettingsPaths import KiCadApp  # type: ignore[import-not-found,no-redef]
        from single_instance_manager import (  # type: ignore[import-not-found,no-redef]
            SingleInstanceManager,
        )

        logging.info("Successfully imported all local modules using absolute imports")

    except ImportError as e2:
        logging.exception("Failed to import local modules with both relative and absolute imports")
        print(f"Relative import error: {e1}")
        print(f"Absolute import error: {e2}")
        print(f"Python path: {sys.path}")
        print(f"Current working directory: {os.getcwd()}")
        print(f"Script directory: {script_dir}")
        raise e2

# Event handling
EVT_UPDATE_ID = wx.NewIdRef()


def EVT_UPDATE(win: wx.Window, func: Any) -> None:
    """Bind update event to window."""
    win.Connect(-1, -1, EVT_UPDATE_ID, func)


class ResultEvent(wx.PyEvent):
    """Custom event for thread communication."""

    def __init__(self, data: str) -> None:
        wx.PyEvent.__init__(self)
        self.SetEventType(EVT_UPDATE_ID)
        self.data = data


class FileDropTarget(wx.FileDropTarget):
    """Drop target for ZIP files on the text control."""

    def __init__(self, window: wx.Window, callback: Callable[[list[str]], None]) -> None:
        wx.FileDropTarget.__init__(self)
        self.window = window
        self.callback = callback

    def OnDropFiles(self, _x: int, _y: int, filenames: list[str]) -> bool:
        """Called when files are dropped on the text control."""
        zip_files = [f for f in filenames if f.lower().endswith(".zip")]

        if zip_files:
            self.callback(zip_files)
            return True
        else:
            wx.MessageBox(
                "Only .zip files are supported!",
                "Invalid file type",
                wx.OK | wx.ICON_WARNING,
            )
            return False


class PluginThread(Thread):
    """Background thread for monitoring import status."""

    def __init__(self, wx_object: wx.Window, backend: ImpartBackend) -> None:
        Thread.__init__(self)
        self.daemon = True
        self.wx_object = wx_object
        self.backend = backend
        self.stop_thread = False
        self.start()

    def run(self) -> None:
        """Main thread loop."""
        len_str = 0
        while not self.stop_thread:
            current_len = len(self.backend.print_buffer)
            if len_str != current_len:
                self.report(self.backend.print_buffer)
                len_str = current_len
            sleep(0.5)

    def report(self, status: str) -> None:
        """Send status update to main thread."""
        wx.PostEvent(self.wx_object, ResultEvent(status))


class ImpartBackend:
    """Backend handler for the import plugin."""

    # Library names supported by the plugin
    SUPPORTED_LIBRARIES = [
        "Octopart",
        "Samacsys",
        "UltraLibrarian",
        "Snapeda",
        "EasyEDA",
    ]

    def __init__(self) -> None:
        """Initialize backend components."""
        logging.info("Initializing ImpartBackend")

        self.config_path = os.path.join(os.path.dirname(__file__), "config.ini")

        try:
            self.kicad_app = KiCadApp(prefer_ipc=True, min_version="8.0.4")
            self.config = ConfigHandler(self.config_path)
            self.kicad_settings = KiCad_Settings(str(self.kicad_app.settings_path))

            self.folder_handler = FileHandler(
                ".", min_size=1_000, max_size=50_000_000, file_extension=".zip"
            )

            self.importer = LibImporter()
            # Create a wrapper function that matches the expected signature
            self.importer.print = lambda txt: self.print_to_buffer(txt)  # type: ignore[method-assign]

            logging.info("Successfully initialized all backend components")
            logging.info(f"KiCad settings path: {self.kicad_settings.SettingPath}")

        except Exception:
            logging.exception("Failed to initialize backend components")
            raise

        self.run_thread = False
        self.auto_import = False
        self.overwrite_import = False
        self.compress_models = False
        self.local_lib = False
        self.auto_lib = False
        self.print_buffer = ""

        try:
            self.kicad_app.check_min_version(output_func=self.print_to_buffer)
        except Exception as e:
            logging.warning(f"Failed to check KiCad version: {e}")

        if not self.config.config_is_set:
            self._print_initial_warnings()

    def _print_initial_warnings(self) -> None:
        """Print initial configuration warnings."""
        warning_msg = (
            "Warning: The path where the libraries should be saved has not been "
            "adjusted yet. Maybe you use the plugin in this version for the first time."
        )

        info_msg = (
            "If this plugin is being used for the first time, settings in KiCad are "
            "required. The settings are checked at the end of the import process. "
            "For easy setup, auto setting can be activated."
        )

        self.print_to_buffer(warning_msg)
        self.print_to_buffer(info_msg)
        self.print_to_buffer("\n" + "=" * 50 + "\n")

    def print_to_buffer(self, *args: Any) -> None:
        """Add text to print buffer."""
        for text in args:
            self.print_buffer += str(text) + "\n"

    def find_and_import_new_files(self) -> None:
        """Monitor directory for new files and import them."""
        src_path = self.config.get_SRC_PATH()

        if not os.path.isdir(src_path):
            self.print_to_buffer(f"Source path does not exist: {src_path}")
            return

        while True:
            new_files = self.folder_handler.get_new_files(src_path)

            for lib_file in new_files:
                self._import_single_file(lib_file)

            if not self.run_thread:
                break
            sleep(1)

    def _import_single_file(self, lib_file: str) -> None:
        """Import a single library file."""
        try:
            # Convert string to Path for import_all function
            lib_path = Path(lib_file)
            self.importer.compress_models = self.compress_models
            result = self.importer.import_all(
                lib_path,
                overwrite_if_exists=self.overwrite_import,
            )
            if isinstance(result, list) and result:
                self.print_to_buffer(result[0])

        except AssertionError as e:
            self.print_to_buffer(f"Assertion Error: {e}")
        except Exception as e:
            error_msg = f"Import Error: {e}\nPython version: {sys.version}"
            self.print_to_buffer(error_msg)
            logging.exception("Import failed")
        finally:
            self.print_to_buffer("")


def check_library_import(backend: ImpartBackend, add_if_possible: bool = True) -> str:
    """Check and potentially add libraries to KiCad settings."""
    msg = ""

    if backend.local_lib:
        project_dir = backend.kicad_app.get_project_dir()
        if not project_dir:
            return "\nLocal library mode enabled but no KiCad project available."

        try:
            kicad_settings = KiCad_Settings(str(project_dir), path_prefix="${KIPRJMOD}")
            dest_path = project_dir
            logging.info("Project-specific library check completed")
        except Exception as e:
            logging.error(f"Failed to read project settings: {e}")
            return "\nCould not read project library settings."
    else:
        kicad_settings = backend.kicad_settings
        dest_path = backend.config.get_DEST_PATH()
        msg = kicad_settings.check_GlobalVar(dest_path, add_if_possible)

    libs_to_check = (
        [backend.importer.lib_name]
        if backend.importer.lib_name
        else ImpartBackend.SUPPORTED_LIBRARIES
    )
    for lib_name in libs_to_check:
        msg += _check_single_library(kicad_settings, lib_name, dest_path, add_if_possible)

    return msg


def _check_single_library(
    kicad_settings: KiCad_Settings,
    lib_name: str,
    dest_path: str,
    add_if_possible: bool,
) -> str:
    """Check a single library for import."""
    msg = ""

    # Check for symbol libraries
    symbol_variants = [
        f"{lib_name}.kicad_sym",
        f"{lib_name}_kicad_sym.kicad_sym",
        f"{lib_name}_old_lib.kicad_sym",
    ]

    for variant in symbol_variants:
        if os.path.isfile(os.path.join(dest_path, variant)):
            msg += kicad_settings.check_symbollib(variant, add_if_possible)
            break

    # Check for footprint libraries
    if os.path.isdir(os.path.join(dest_path, f"{lib_name}.pretty")):
        msg += kicad_settings.check_footprintlib(lib_name, add_if_possible)

    return msg


instance_manager = SingleInstanceManager()  # Create global instance manager

# Register cleanup handler to ensure IPC server stops on exit
atexit.register(instance_manager.stop_server)


class ImpartFrontend(impartGUI):
    """
    Frontend GUI supporting both IPC singleton and fallback modes.

    - IPC mode: Singleton behavior with window focus on subsequent launches
    - Fallback mode: Direct execution from PCBNew, always creates new instance
    Each instance gets a fresh backend with clean state.
    """

    def __init__(self, fallback_mode: bool = False) -> None:
        super().__init__(None)
        self.fallback_mode = fallback_mode

        # Log the mode
        if self.fallback_mode:
            logging.info("Running in FALLBACK MODE (called from pcbnew)")
        else:
            logging.info("Running in NORMAL MODE (direct execution)")

        # Register with instance manager only if not in fallback mode
        if not self.fallback_mode:
            if not instance_manager.register_frontend(self):
                # Another instance already exists - this shouldn't happen
                logging.warning("Frontend instance already exists - destroying this one")
                self.Destroy()
                return
        else:
            logging.info("Fallback mode: Skipping IPC server registration")

        self._set_window_icon()

        self.backend = create_backend_handler()
        self.thread: PluginThread | None = None

        self._setup_gui()
        self._setup_events()
        self._start_monitoring_thread()
        self._print_initial_paths()

    def _brand_file(self, names: tuple[str, ...]) -> Path | None:
        here = Path(__file__).resolve().parent
        folders = (here, here / "kicad_plugin", here.parent / "resources")
        for folder in folders:
            for name in names:
                path = folder / name
                if path.is_file():
                    return path
        return None

    def _set_window_icon(self) -> None:
        """Use the AderbTech mark as the window icon."""
        try:
            ico = self._brand_file(("aderbtech.ico",))
            png = self._brand_file(("icon_64.png", "icon.png"))
            if ico is not None:
                icon = wx.Icon(str(ico), wx.BITMAP_TYPE_ICO)
            elif png is not None:
                icon = wx.Icon(str(png), wx.BITMAP_TYPE_PNG)
            else:
                return
            if icon.IsOk():
                self.SetIcon(icon)
        except Exception as exc:
            logging.warning("Could not set window icon: %s", exc)

    def _add_brand_mark(self) -> None:
        """Show the AderbTech logo at the top of the import window."""
        logo = self._brand_file(("icon_64.png", "icon.png"))
        if logo is None:
            return
        image = wx.Image(str(logo), wx.BITMAP_TYPE_PNG)
        if not image.IsOk():
            return
        image.Rescale(48, 48, wx.IMAGE_QUALITY_HIGH)
        mark = wx.StaticBitmap(self, bitmap=image.ConvertToBitmap())
        sizer = self.GetSizer()
        if sizer is None:
            return
        sizer.Insert(0, mark, 0, wx.ALL | wx.ALIGN_CENTER_HORIZONTAL, 8)
        self.Layout()

    def _setup_gui(self) -> None:
        """Initialize GUI components."""
        self._add_brand_mark()
        self.kicad_project = self.backend.kicad_app.get_project_dir()

        # Set initial values
        self.m_dirPicker_sourcepath.SetPath(self.backend.config.get_SRC_PATH())
        self.m_dirPicker_librarypath.SetPath(self.backend.config.get_DEST_PATH())

        # Set checkboxes (load from persistent config)
        auto_import = self.backend.config.get_value("auto_import") == "True"
        overwrite_import = self.backend.config.get_value("overwrite_import") == "True"
        auto_lib = self.backend.config.get_value("auto_lib") == "True"
        local_lib = self.backend.config.get_value("local_lib") == "True"
        self.m_autoImport.SetValue(auto_import)
        self.m_overwrite.SetValue(overwrite_import)
        self.m_check_autoLib.SetValue(auto_lib)
        self.m_checkBoxLocalLib.SetValue(local_lib)
        self.backend.auto_import = auto_import
        self.backend.overwrite_import = overwrite_import
        self.backend.auto_lib = auto_lib
        self.backend.local_lib = local_lib
        self.m_dirPicker_librarypath.Enable(not local_lib)

        single_lib = self.backend.config.get_value("single_lib") == "True"
        lib_name = self.backend.config.get_value("lib_name") or ""
        self.m_checkBoxSingleLib.SetValue(single_lib)
        self.m_textCtrl_libname.SetValue(lib_name)
        self.m_textCtrl_libname.Show(single_lib)
        self.Layout()
        self.backend.importer.lib_name = lib_name if single_lib and lib_name else None

        compress_models_val = self.backend.config.get_value("compress_models")
        compress_models = compress_models_val == "True"  # default False if not set
        self.m_checkBoxCompressModels.SetValue(compress_models)
        self.backend.compress_models = compress_models

        self._update_button_label()
        # Add drag & drop support
        self._setup_drag_drop()
        self._add_drag_drop_hint()

    def _setup_events(self) -> None:
        """Setup event handlers."""
        EVT_UPDATE(self, self.update_display)

    def _setup_drag_drop(self) -> None:
        """Configure drag & drop for the text control."""
        drop_target = FileDropTarget(self.m_text, self._on_files_dropped)
        self.m_text.SetDropTarget(drop_target)

        self.m_text.SetToolTip(
            "Drag ZIP files here for direct import\nSupported: Samacsys, UltraLibrarian, Snapeda"
        )

    def _add_drag_drop_hint(self) -> None:
        """Add visual hint for drag & drop functionality."""
        hint_text = (
            "Pick a component type, then import an LCSC number or a vendor ZIP "
            "into that AT library."
        )
        self.backend.print_to_buffer(hint_text)
        self.backend.print_to_buffer("=" * 50)

    def _on_files_dropped(self, zip_files: list[str]) -> None:
        """Import dropped ZIPs into the component type selected in the window."""
        comp_type = self._selected_component_type()
        for zip_file in zip_files:
            self._import_component_zip(zip_file, comp_type)

    def _import_dropped_files(self, zip_files: list[str]) -> None:
        """Import files received via drag & drop."""
        self._update_backend_settings()

        for zip_file in zip_files:
            self.backend._import_single_file(zip_file)

        # Check library settings after import
        self._check_and_show_library_warnings()

    def _start_monitoring_thread(self) -> None:
        """Start the monitoring thread."""
        self.thread = PluginThread(self, self.backend)

    def _print_initial_paths(self) -> None:
        """Print the library these imports write into."""
        try:
            layout = self._library_layout()
            self.backend.print_to_buffer(f"AderbTech library: {layout.label}")
        except Exception as exc:
            self.backend.print_to_buffer(f"AderbTech library was not found: {exc}")
        self.backend.print_to_buffer("=" * 50)

    def _print_path_change(self, change_type: str, new_value: str = "") -> None:
        """Print path change information."""
        if change_type == "library_mode":
            if self.backend.local_lib and self.kicad_project:
                dest_path = self.kicad_project
                lib_mode = "Local Project Library"
            else:
                dest_path = self.backend.config.get_DEST_PATH()
                lib_mode = "Global Library"

            self.backend.print_to_buffer(f"New Library Mode: {lib_mode}")
            self.backend.print_to_buffer(f"New Destination Directory: {dest_path}")
        elif change_type == "source":
            self.backend.print_to_buffer(f"New Source Directory: {new_value}")
        elif change_type == "destination":
            if not self.backend.local_lib:
                self.backend.print_to_buffer(f"New Destination Directory: {new_value}")

    def _update_button_label(self) -> None:
        """Update the main button label based on current state."""
        if self.backend.run_thread:
            self.m_button.Label = "automatic import / press to stop"
        else:
            self.m_button.Label = "Start"

    def update_display(self, status: ResultEvent) -> None:
        """Update the text display with new status."""
        self.m_text.SetValue(status.data)
        self.m_text.SetInsertionPointEnd()

    def m_checkBoxLocalLibOnCheckBox(self, event: wx.CommandEvent) -> None:
        """Handle local library checkbox change."""
        old_local_lib = self.backend.local_lib
        self.backend.local_lib = self.m_checkBoxLocalLib.IsChecked()
        self.m_dirPicker_librarypath.Enable(not self.backend.local_lib)

        # Print change information
        if old_local_lib != self.backend.local_lib:
            self._print_path_change("library_mode")

        event.Skip()

    def m_checkBoxSingleLibOnCheckBox(self, event: wx.CommandEvent) -> None:
        """Handle single library name checkbox change."""
        enabled = self.m_checkBoxSingleLib.IsChecked()
        self.m_textCtrl_libname.Show(enabled)
        self.Layout()
        if enabled:
            name = self.m_textCtrl_libname.GetValue().strip()
            self.backend.importer.lib_name = name if name else None
        else:
            self.backend.importer.lib_name = None
        event.Skip()

    def on_close(self, event: wx.CloseEvent) -> None:
        """Handle window close event with robust cleanup."""
        try:
            if not self.backend.run_thread:
                # No automatic import active: Always close everything completely
                self._safe_cleanup(close_ipc=not self.fallback_mode)
                logging.info("No auto import: Closing everything completely")
                event.Skip()

            elif self.fallback_mode:
                # Fallback mode + auto import: Close GUI but keep background thread
                choice = self._confirm_background_process()
                if choice == "cancel":
                    event.Veto()
                    return
                elif choice == "background":
                    self._safe_cleanup(close_ipc=False, stop_backend=False)
                    logging.info("Fallback mode: GUI closed, background thread continues")
                    event.Skip()  # Close GUI completely
                    return
                else:  # choice == "close"
                    self._safe_cleanup(close_ipc=False, stop_backend=True)
                    logging.info("Fallback mode: Everything stopped")
                    event.Skip()

            else:
                # IPC mode + auto import: Minimize window, keep everything running
                choice = self._confirm_background_process()
                if choice == "cancel":
                    event.Veto()
                    return
                elif choice == "background":
                    self._safe_cleanup(close_ipc=False, stop_backend=False)
                    if not self.IsIconized():
                        self.Iconize(True)
                    logging.info(
                        "IPC mode: Frontend minimized, running in background with IPC active"
                    )
                    event.Veto()  # Prevent actual closing
                    return
                else:  # choice == "close"
                    self._safe_cleanup(close_ipc=True, stop_backend=True)
                    logging.info("IPC mode: Everything stopped")
                    event.Skip()

        except Exception as e:
            logging.exception(f"Error during close event: {e}")
            # Force cleanup on any exception
            try:
                self._safe_cleanup(close_ipc=not self.fallback_mode, stop_backend=True)
            except Exception:
                pass
            event.Skip()

    def _safe_cleanup(self, close_ipc: bool = True, stop_backend: bool = True) -> None:
        """Perform safe cleanup with error handling."""
        try:
            self._save_settings()
        except Exception as e:
            logging.warning(f"Failed to save settings during cleanup: {e}")

        if stop_backend:
            try:
                self.backend.run_thread = False
            except Exception as e:
                logging.warning(f"Failed to stop backend thread: {e}")

        try:
            if self.thread:
                self.thread.stop_thread = True
        except Exception as e:
            logging.warning(f"Failed to stop monitoring thread: {e}")

        if close_ipc:
            try:
                instance_manager.stop_server()
            except Exception as e:
                logging.warning(f"Failed to stop IPC server: {e}")

    def _confirm_background_process(self) -> str:
        """Confirm what to do when background process is running."""
        msg = (
            "Import process runs in automatic mode.\n\n"
            "- HIDE: Keep running, hide window\n"
            "- STOP: Stop import and close\n"
            "- CANCEL: Back to window"
        )

        dlg = wx.MessageDialog(
            None,
            msg,
            "Import Running",
            wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION,
        )

        dlg.SetYesNoLabels("&Hide", "&Stop")

        result = dlg.ShowModal()
        dlg.Destroy()

        if result == wx.ID_YES:
            return "background"
        elif result == wx.ID_NO:
            return "close"
        else:
            return "cancel"

    def _save_settings(self) -> None:
        """Save current settings to backend and persistent config."""
        self.backend.auto_import = self.m_autoImport.IsChecked()
        self.backend.overwrite_import = self.m_overwrite.IsChecked()
        self.backend.compress_models = self.m_checkBoxCompressModels.IsChecked()
        self.backend.auto_lib = self.m_check_autoLib.IsChecked()
        self.backend.local_lib = self.m_checkBoxLocalLib.IsChecked()
        self.backend.config.set_value("auto_import", str(self.backend.auto_import))
        self.backend.config.set_value("overwrite_import", str(self.backend.overwrite_import))
        self.backend.config.set_value("auto_lib", str(self.backend.auto_lib))
        self.backend.config.set_value("local_lib", str(self.backend.local_lib))
        self.backend.config.set_value("single_lib", str(self.m_checkBoxSingleLib.IsChecked()))
        self.backend.config.set_value("lib_name", self.m_textCtrl_libname.GetValue().strip())
        self.backend.config.set_value(
            "compress_models", str(self.m_checkBoxCompressModels.IsChecked())
        )

    def BottonClick(self, event: wx.CommandEvent) -> None:
        """Handle main button click."""
        self._update_backend_settings()

        if self.backend.run_thread:
            self._stop_import()
        else:
            self._start_import()

        event.Skip()

    def _update_backend_settings(self) -> None:
        """Update backend with current GUI settings."""
        if self.backend.local_lib:
            if not self.kicad_project:
                return
            self.backend.importer.set_DEST_PATH(Path(self.kicad_project))
            kicad_link = "${KIPRJMOD}"
        else:
            dest_path = self.backend.config.get_DEST_PATH()
            if dest_path:
                self.backend.importer.set_DEST_PATH(Path(dest_path))
            kicad_link = "${KICAD_3RD_PARTY}"

        self.backend.importer.KICAD_3RD_PARTY_LINK = kicad_link

        # Update single library name
        if self.m_checkBoxSingleLib.IsChecked():
            name = self.m_textCtrl_libname.GetValue().strip()
            self.backend.importer.lib_name = name if name else None
        else:
            self.backend.importer.lib_name = None

        # Handle overwrite setting change
        overwrite_changed = self.m_overwrite.IsChecked() and not self.backend.overwrite_import
        if overwrite_changed:
            self.backend.folder_handler.known_files = set()

        self._save_settings()

    def _stop_import(self) -> None:
        """Stop the import process."""
        self.backend.run_thread = False
        self.m_button.Label = "Start"

    def _start_import(self) -> None:
        """Start the import process."""
        self.backend.run_thread = False
        self.backend.find_and_import_new_files()
        self.m_button.Label = "Start"

        if self.backend.auto_import:
            self.backend.run_thread = True
            self.m_button.Label = "automatic import / press to stop"

            import_thread = Thread(target=self.backend.find_and_import_new_files)
            import_thread.start()

        self._check_and_show_library_warnings()

    def _check_and_show_library_warnings(self) -> None:
        """Check library settings and show warnings if needed."""
        add_if_possible = self.m_check_autoLib.IsChecked()
        msg = check_library_import(self.backend, add_if_possible)

        if msg:
            self._show_library_warning(msg)

    def _show_library_warning(self, msg: str) -> None:
        """Show library configuration warning dialog."""
        full_msg = (
            f"{msg}\n\n"
            "More information can be found in the README for the integration into KiCad.\n"
            "github.com/Steffen-W/Import-LIB-KiCad-Plugin\n"
            "Some configurations require a KiCad restart to be detected correctly."
        )

        dlg = wx.MessageDialog(None, full_msg, "WARNING", wx.OK | wx.ICON_WARNING)

        if dlg.ShowModal() == wx.ID_OK:
            separator = "\n" + "=" * 50 + "\n"
            self.backend.print_to_buffer(separator + full_msg + separator)

    def DirChange(self, event: wx.CommandEvent) -> None:
        """Handle directory path changes."""
        # Get old values for comparison
        old_src = self.backend.config.get_SRC_PATH()
        old_dest = self.backend.config.get_DEST_PATH()

        # Update paths
        new_src = self.m_dirPicker_sourcepath.GetPath()
        new_dest = self.m_dirPicker_librarypath.GetPath()

        self.backend.config.set_SRC_PATH(new_src)
        self.backend.config.set_DEST_PATH(new_dest)
        self.backend.folder_handler.known_files = set()

        if old_src != new_src:
            self._print_path_change("source", new_src)
        if old_dest != new_dest:
            self._print_path_change("destination", new_dest)

        event.Skip()

    def OnComponentSearch(self, event: wx.CommandEvent) -> None:
        """Open the component search dialog and fill the LCSC field on selection."""
        try:
            from .component_search import SearchDialog
        except ImportError:
            from component_search import SearchDialog  # type: ignore[import-not-found,no-redef]

        def _live_update(lcsc: str) -> None:
            self.m_textCtrl2.SetValue(lcsc)

        dlg = SearchDialog(self, on_select=_live_update)
        dlg.ShowModal()
        dlg.Destroy()
        event.Skip()

    def _selected_component_type(self) -> str | None:
        selection = self.m_choiceComponentType.GetSelection()
        if selection == wx.NOT_FOUND:
            return None
        client = self.m_choiceComponentType.GetClientData(selection)
        value = str(client or "").strip()
        return value or None

    def _log(self, message: str) -> None:
        self.backend.print_to_buffer(message)
        self.m_text.SetValue(self.backend.print_buffer)
        self.m_text.SetInsertionPointEnd()
        wx.SafeYield(self, onlyIfNeeded=True)

    def _library_layout(self):
        plugin_dir = Path(__file__).resolve().parent
        if str(plugin_dir) not in sys.path:
            sys.path.insert(0, str(plugin_dir))
        from library_install import resolve_library_layout

        return resolve_library_layout(plugin_dir)

    def OnImportZip(self, event: wx.CommandEvent) -> None:
        """Import one vendor ZIP into the selected AT library."""
        with wx.FileDialog(
            self,
            "Select the component ZIP",
            wildcard="ZIP files (*.zip)|*.zip",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialog:
            if dialog.ShowModal() == wx.ID_CANCEL:
                event.Skip()
                return
            zip_path = dialog.GetPath()
        self._import_component_zip(zip_path, self._selected_component_type())
        event.Skip()

    def _import_component_zip(self, zip_path: str, comp_type: str | None) -> None:
        resolved_type = comp_type or "OTHER"
        self._log(f"Importing {os.path.basename(zip_path)} into AT-{resolved_type}")
        try:
            layout = self._library_layout()
            from aderbtech_import import import_zip_into_library

            symbol = import_zip_into_library(
                Path(zip_path),
                resolved_type,
                symbols_dir=layout.symbols,
                footprints_dir=layout.footprints,
                models_dir=layout.models,
                model_prefix=layout.model_prefix,
            )
        except Exception as exc:
            self._log(f"ZIP import failed: {exc}")
            logging.exception("ZIP import failed")
            wx.MessageBox(str(exc), "Import ZIP", wx.OK | wx.ICON_ERROR)
            return
        self._log(f"Imported {symbol} into AT-{resolved_type} ({layout.label})")

    def ButtomManualImport(self, event: wx.CommandEvent) -> None:
        """Handle manual EasyEDA import."""
        self._update_backend_settings()
        try:
            self._perform_easyeda_import()
        except Exception as e:
            error_msg = f"Error: {e}\nPython version: {sys.version}"
            self.backend.print_to_buffer(error_msg)
            logging.exception("Manual import failed")
        finally:
            event.Skip()
        self._check_and_show_library_warnings()

    def _perform_easyeda_import(self) -> None:
        """Import an LCSC part into the AderbTech AT-* libraries."""
        plugin_dir = Path(__file__).resolve().parent
        if str(plugin_dir) not in sys.path:
            sys.path.insert(0, str(plugin_dir))

        try:
            from library_install import resolve_library_layout
            from lcsc_library_updater import import_lcsc_part
        except ImportError as e:
            error_msg = (
                f"Failed to load the AderbTech importer: {e}\n\n"
                "The Plugin and Content Manager package is missing importer files."
            )
            self.backend.print_to_buffer(error_msg)
            logging.error("AderbTech importer import failed: %s", e)
            wx.MessageBox(error_msg, "Import Error", wx.OK | wx.ICON_ERROR)
            return

        component_id = self.m_textCtrl2.GetValue().strip()
        try:
            layout = resolve_library_layout(plugin_dir)
            comp_type = import_lcsc_part(
                component_id,
                symbols_dir=layout.symbols,
                footprints_dir=layout.footprints,
                models_dir=layout.models,
                downloads_dir=layout.downloads,
                model_prefix=layout.model_prefix,
                comp_type=self._selected_component_type(),
            )
            message = f"Imported {component_id} into AT-{comp_type} ({layout.label})"
            self.backend.print_to_buffer(message)
            logging.info(message)

        except ValueError as e:
            error_msg = f"Invalid component ID {component_id}: {e}"
            logging.error(error_msg)
            wx.MessageBox(error_msg, "Invalid Component ID", wx.OK | wx.ICON_WARNING)

        except RuntimeError as e:
            error_msg = f"Runtime error importing {component_id}: {e}"
            logging.error(error_msg)
            wx.MessageBox(error_msg, "Import Error", wx.OK | wx.ICON_ERROR)

        except Exception as e:
            error_msg = f"Unexpected error during import: {e}"
            self.backend.print_to_buffer(error_msg)
            logging.exception(f"Unexpected error importing {component_id}")
            wx.MessageBox(error_msg, "Unexpected Error", wx.OK | wx.ICON_ERROR)


def create_backend_handler() -> ImpartBackend:
    """Create a new backend handler instance."""
    try:
        backend = ImpartBackend()
        logging.info("Created new backend handler")
        return backend
    except Exception:
        logging.exception("Failed to create backend handler")
        raise


if __name__ == "__main__":
    logging.info("Starting application in standalone mode")

    if instance_manager.is_already_running():
        logging.info("Plugin already running - focus command sent")
        sys.exit(0)

    try:
        app = wx.App()
        frontend = ImpartFrontend(fallback_mode=False)

        if not instance_manager.start_server(frontend):
            logging.warning("Failed to start IPC server - continuing anyway")

        # A parentless ShowModal dialog stays behind KiCad and has no taskbar button.
        frontend.CentreOnScreen()
        frontend.Show()
        frontend.Raise()
        frontend.RequestUserAttention()
        app.MainLoop()
        frontend.Destroy()
        logging.info("Application finished successfully")

    except Exception:
        logging.exception("Failed to run standalone application")
        raise
    finally:
        instance_manager.stop_server()
