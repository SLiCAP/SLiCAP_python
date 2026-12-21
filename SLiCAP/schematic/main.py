import argparse
import os
import sys


def app_icon():
    """The icon of SLiCAP, the nullor on a light badge (Anton, 2026-11-20),
    in every size of SLiCAP/files/icons: Qt takes the one it needs for the
    title bar, the taskbar and the task switcher. The files come from
    slicap.svg through tools/make_icons.py."""
    from pathlib import Path
    from PySide6.QtGui import QIcon
    icon = QIcon()
    folder = Path(__file__).resolve().parent.parent / "files" / "icons"
    for png in sorted(folder.glob("slicap_*.png")):
        icon.addFile(str(png))
    return icon


def setup_application(app) -> None:
    """The names and the icon by which the system knows the GUI: the same
    names as its shortcut (shortcut.py, Help > Create shortcut), so the
    taskbar or the dock shows a running SLiCAP under its own icon. Called
    before any window is shown."""
    from .shortcut import APP_ID, DESKTOP_ID, WM_CLASS
    if sys.platform == "win32":
        # Windows shows a Python program in the taskbar as python.exe, with
        # the Python icon. An application id of its own gives SLiCAP a
        # taskbar button of its own, with the window icon.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app.setApplicationName(WM_CLASS)        # the window class on X11
    app.setDesktopFileName(DESKTOP_ID)      # the application id on Wayland
    app.setWindowIcon(app_icon())


def resolve_schematic_only_mode(argv: list[str] | None = None) -> bool:
    """Resolve whether the launcher should open the schematic-only UI.

    The dedicated `slicap-schematics` entry point starts in schematic-only
    mode. The regular `slicap` entry point opens the full GUI.
    """
    if argv is None:
        argv = sys.argv
    if not argv:
        return False
    return os.path.basename(argv[0]) == "slicap-schematics"


def resolve_startup_config(config: str | None, file: str | None) -> str | None:
    """Resolve the initial schematic mode from explicit config and optional file.

    Precedence is:
    1. explicit config, if provided
    2. file extension, if a schematic file is provided
    3. None, which leaves the app in its interactive default mode

    If the explicit config and the file extension disagree, a ValueError is raised.
    """
    if config is not None:
        if file is None:
            return config
        if config == "basic":
            return config
        inferred = _infer_schematic_kind(file)
        if inferred is not None and inferred != config:
            raise ValueError(
                f"Conflicting startup mode: --config={config} does not match file extension for {file}"
            )
        return config

    if file is None:
        return None

    return _infer_schematic_kind(file)


def _infer_schematic_kind(file: str | None) -> str | None:
    if file is None:
        return None
    # absolute import: the launcher is also loaded as a stand-alone module
    from SLiCAP.schematic.dialects import is_schematic, of_path
    if is_schematic(file):
        return of_path(file).name
    return None


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    if prog is None:
        prog = os.path.basename(sys.argv[0]) if sys.argv else "slicap"
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Opens the SLiCAP GUI.",
        epilog=(
            "Related commands:\n"
            "  slicap                      Full GUI: both schematic types + analysis panels\n"
            "  slicap-schematics           Schematic-only editor (no analysis panels)\n"
            "  python -m SLiCAP.schematic.cli netlist|svg|pdf FILE\n"
            "                              Export the netlist (.slicap_cir / .spice_cir), .svg or .pdf without the GUI\n"
            "\n"
            "From Python:\n"
            "  import SLiCAP as sl;  sl.startSchematic(config=..., file=...)\n"
            "\n"
            "Examples:\n"
            "  slicap\n"
            "  slicap-schematics --config basic\n"
            "  slicap-schematics --config ngspice mycircuit.spice_sch\n"
            "  python -m SLiCAP.schematic.cli netlist mycircuit.slicap_sch"
        ),
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--config",
        choices=["basic", "slicap", "ngspice"],
        default=None,
        help=(
            "Capture mode — symbol library and permitted schematic type:\n"
            "\n"
            "  config   symbol set            schematic type\n"
            "  -------  --------------------  ----------------\n"
            "  (none)   chosen per schematic  SLiCAP + NGspice\n"
            "  basic    Symbols.slicap_sym    SLiCAP only\n"
            "  slicap   full SLiCAP library   SLiCAP only\n"
            "  ngspice  NGspice library       NGspice only\n"
            "\n"
            "A canvas is shown only when a FILE is also given; otherwise\n"
            "the editor starts empty and the File menu creates or opens\n"
            "a schematic in this mode.\n"
        ),
    )
    # Internal plumbing for sl.startSchematic() and other '-m' launch paths
    # that cannot be recognised by launcher name; users get schematic-only
    # mode via the 'slicap-schematics' entry point, so keep the flag out of
    # the user-facing help.
    parser.add_argument(
        "--schematic-only",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "file",
        nargs="?",
        default=None,
        help="Schematic file to open at startup\n"
             "(.slicap_sch = SLiCAP, .spice_sch = NGspice).",
    )
    return parser


GUI_LOG = "gui.log"           # in ~/.SLiCAP: the output of a GUI without a console


def streams_without_console() -> None:
    """Give a GUI without a console somewhere to write. pythonw.exe, which
    the shortcut of Help > Create shortcut starts on Windows, sets
    sys.stdout and sys.stderr to None. faulthandler.enable() then raised
    at once, and SLiCAP did not start, without a message (Anton,
    2026-11-20, Windows 10 with Anaconda). The output goes to
    ~/.SLiCAP/gui.log instead, the crash report of faulthandler too. The
    file is new at every start. With a console nothing changes."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    import SLiCAP.SLiCAPconfigure as ini
    folder = ini.app_folder()
    os.makedirs(folder, exist_ok=True)
    log = open(os.path.join(folder, GUI_LOG), "w", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log


def main():
    streams_without_console()
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtCore import QCoreApplication, Qt as _Qt

    from . import logfile
    # A crash inside Qt (a segmentation fault) kills the process without a
    # Python traceback. faulthandler writes the Python frames of every
    # thread, at that moment, to ~/.SLiCAP/crash.log, so a GUI started from
    # a launcher leaves WHERE the editor was (Anton, 2026-10-10: a segfault
    # while editing, also reported by a user on 6.1.0, left nothing to go
    # on; 2026-12-10: the report on stderr was lost for a GUI without a
    # terminal).
    logfile.enable_crash_report()
    from .symbol_library import SymbolError
    from .window import MainWindow

    # Tee stdout/stderr so terminal output is also captured to the current
    # schematic's txt/<name>.log (see project.set_current / logfile).
    logfile.install()
    parser = build_parser()
    args = parser.parse_args()

    try:
        resolved_config = resolve_startup_config(args.config, args.file)
    except ValueError as exc:
        parser.error(str(exc))

    schematic_only = args.schematic_only or resolve_schematic_only_mode(sys.argv)

    # NOTHING is initialised here (Anton, 2026-08-16). Starting the GUI used
    # to call initProject("GUI"), which created a whole project tree in
    # whatever directory the user happened to type `slicap` in - and renamed
    # any project later opened to "GUI". A project is created by
    # File -> New project (initProject) and opened by File -> Select project
    # folder (loadProject); the schematic-only editor needs neither, because
    # it cannot build a circuit object.

    # Avoid using the desktop-native menu integration so menus render
    # inside the application window (helpful on GNOME/Ubuntu).
    try:
        QCoreApplication.setAttribute(_Qt.AA_DontUseNativeMenuBar, True)
    except Exception:
        pass
    # Qt's own file (and colour/font) dialogs everywhere, one switch for
    # all 23 call sites: the native GTK chooser thumbnails every SVG in a
    # folder, and a symbol file has no width/height on its root (it is a
    # definition), so GdkPixbuf printed an assertion per symbol file. One
    # look for every dialog was preferred over per-dialog options (Anton,
    # 2026-09-25).
    try:
        QCoreApplication.setAttribute(_Qt.AA_DontUseNativeDialogs, True)
    except Exception:
        pass
    # Some Linux desktops inject GTK modules into every process via
    # GTK_MODULES; Qt's GTK platform theme initialises GTK during
    # QApplication construction, which then fails to load modules that
    # don't apply to a Qt app and prints "Gtk-Message: Failed to load
    # module …" noise. Strip them until the first window is up (GTK
    # initialises lazily, see below) and restore then, so child processes
    # (runner, NGspice, files opened with desktop GTK apps) inherit the
    # unmodified environment.
    # No-op on Windows/macOS (GTK_MODULES unset); Qt's own accessibility
    # bridge is unaffected by NO_AT_BRIDGE (GTK-internal only).
    _saved = {k: os.environ.get(k) for k in ("GTK_MODULES", "NO_AT_BRIDGE")}
    if _saved["GTK_MODULES"] is not None:
        os.environ["GTK_MODULES"] = ":".join(
            m for m in _saved["GTK_MODULES"].split(":")
            if m and m not in ("xapp-gtk3-module", "gail", "atk-bridge"))
    os.environ.setdefault("NO_AT_BRIDGE", "1")
    # Qt's SVG renderer warns on every matplotlib plot placed on a
    # schematic: the space glyph is an empty path, which it drops, and then
    # reports every reference to it as an undefined link. Nothing visible is
    # lost and nothing a user can act on, so the category is silenced in the
    # GUI process only (Anton, 2026-10-06: "users might file a lot of useless
    # bug reports"). Scripts and the export keep Qt's output.
    from PySide6.QtCore import QLoggingCategory
    QLoggingCategory.setFilterRules("qt.svg.warning=false")
    app = QApplication(sys.argv)
    setup_application(app)
    from . import app_prefs
    app_prefs.apply_color_scheme(app)

    def _restore_environment():
        for _k, _v in _saved.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v
    try:
        window = MainWindow(
            config=resolved_config,
            file=args.file,
            schematic_only=schematic_only,
        )
    except SymbolError as exc:
        # A malformed symbol definition is the user's to fix, in the SVG file —
        # we report it clearly and stop rather than guessing a correction.
        print(f"Symbol library error: {exc}", file=sys.stderr)
        QMessageBox.critical(
            None, "Symbol library error",
            f"{exc}\n\nPlease fix the symbol SVG file, then restart.",
        )
        sys.exit(1)
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)
    window.show()
    # Qt's GTK platform theme initialises GTK lazily, at the first window,
    # not when the application object is made: restoring the environment
    # right after QApplication() let the modules load from the restored
    # list and the messages came back (Anton, 2026-10-07). Restored on the
    # first pass of the event loop instead; every child process is started
    # by a user action after that and inherits the original environment.
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, _restore_environment)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
