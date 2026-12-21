import importlib
import re
import os
from pathlib import Path
from datetime import date as _date

from PySide6.QtWidgets import (
    QMainWindow, QDockWidget, QWidget, QFileDialog, QMessageBox,
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QMenuBar,
)
from PySide6.QtCore import Qt, QEvent, QTimer, QSortFilterProxyModel
from PySide6.QtGui import QAction, QKeySequence

import SLiCAP.SLiCAPconfigure as ini
from .canvas import SchematicScene, SchematicView
from .symbol_library import SymbolLibrary
from .schematic_data import DocumentProperties
from . import project
from .border_item import BorderItem
from . import dialects

_SLICAP_DIR        = dialects.SLICAP.symbols_file.parent

class _SidecarHidingModel(QSortFilterProxyModel):
    """Hides a document's sidecar directories, <name>.<ext>.cache, in the
    file dialogs. They are not documents, but their names end in a
    document's extension and read like one in a Save as list (Anton,
    2026-10-14). Works because the editor uses Qt's own dialogs
    (AA_DontUseNativeDialogs in main.py): a native chooser ignores the
    proxy model."""

    def filterAcceptsRow(self, row, parent) -> bool:
        model = self.sourceModel()
        idx = model.index(row, 0, parent)
        return not (model.isDir(idx) and model.fileName(idx).endswith(".cache"))


def document_file_dialog(parent, title: str, directory, filters: str,
                         save: bool, file_name: "str | None" = None) -> "str | None":
    """The one file dialog for documents, Open and Save as alike. It starts
    in *directory*, with *file_name* preselected when given (Save as
    offers the current name), and hides the sidecar directories. Returns
    the chosen path, or None when cancelled."""
    dlg = QFileDialog(parent, title, str(directory), filters)
    dlg.setProxyModel(_SidecarHidingModel(dlg))
    if save:
        dlg.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dlg.setFileMode(QFileDialog.FileMode.AnyFile)
    else:
        dlg.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        dlg.setFileMode(QFileDialog.FileMode.ExistingFile)
    if file_name:
        dlg.selectFile(file_name)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    files = dlg.selectedFiles()
    return files[0] if files else None


_FILTER_POSTER      = "SLiCAP Poster (*.slicap_poster)"
_NET_FILTER_NGSPICE = "NGspice Netlist (*.sp);;All Files (*)"


def _file_filter(*dialect_list) -> str:
    """The open/save filter of the given dialects, the poster and all files."""
    parts = [d.sch_filter() for d in dialect_list] + [_FILTER_POSTER, "All Files (*)"]
    return ";;".join(parts)


# ---------------------------------------------------------------------------
# NGspice availability — external SPICE tools are deprecated except NGspice;
# check it is present before drawing NGspice circuits / defining simulations.
# ---------------------------------------------------------------------------

def _ngspice_available() -> bool:
    """True when the configured ``ngspice`` command exists and is runnable."""
    import os
    import shutil
    import SLiCAP.SLiCAPconfigure as ini
    cmd = (getattr(ini, "ngspice", "") or "").strip()
    if not cmd:
        return False
    return bool(shutil.which(cmd)) or os.path.isfile(cmd)


def _locate_ngspice(parent) -> bool:
    """File-pick the NGspice executable and save it to the main config; return
    True once a runnable command is configured."""
    import os
    import SLiCAP.SLiCAPconfigure as ini
    start = ""
    for cand in ini._ngspice_std_locations():
        if os.path.isdir(os.path.dirname(cand)):
            start = os.path.dirname(cand)
            break
    fn, _ = QFileDialog.getOpenFileName(
        parent, "Locate the NGspice executable", start,
        "NGspice (ngspice*);;All files (*)")
    if not fn:
        return False
    cfg = ini._read_main_config()
    if not cfg.has_section("commands"):
        cfg.add_section("commands")
    cfg.set("commands", "ngspice", fn)
    ini._write_main_config(cfg)
    ini.ngspice = fn                     # live update for this GUI process
    return _ngspice_available()


def _check_ngspice(parent) -> bool:
    """Return True to proceed. When NGspice is not available, warn and offer to
    locate it, continue without it, or cancel the action."""
    if _ngspice_available():
        return True
    box = QMessageBox(
        QMessageBox.Icon.Warning, "NGspice not found",
        "NGspice was not found. You can still draw the schematic and define "
        "instructions, but running an NGspice simulation needs the 'ngspice' "
        "command.\n\nNGspice is often not on the PATH — on Windows it is an "
        "unpacked zip (typically C:\\Spice64\\bin\\ngspice_con.exe). Locate it "
        "now, or set it later via File → Edit main configuration file.",
        parent=parent)
    b_locate = box.addButton("Locate NGspice…",
                             QMessageBox.ButtonRole.ActionRole)
    b_cont = box.addButton("Continue anyway", QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is b_locate:
        return _locate_ngspice(parent) or _check_ngspice(parent)
    return clicked is b_cont


# ---------------------------------------------------------------------------
# CanvasPanel — one schematic canvas with its own embedded menu bar
# ---------------------------------------------------------------------------

def instruction_run_context(instr_path, schematic_path=None,
                            schematic_project=""):
    """Where an instruction file runs, and under which project name.

    The project is the one the INSTRUCTION FILE lives in - never whichever
    schematic happens to be open. It used to come from the open schematic
    (``project.project_root()``, derived from the app-wide current
    schematic), so running a file belonging to another project wrote
    ``main.py`` into the OLD project and ran it there; ``main.py`` then
    imported a module that was not next to it and the run died with
    ``ModuleNotFoundError`` (Anton, 2026-08-03). ``main.py`` imports the
    instruction file, so it belongs beside it, and that settles the working
    directory too.

    The schematic's project NAME is used only when that schematic belongs to
    the same project; otherwise the file's own stem names the project.
    """
    root = project.root_for(instr_path)
    if schematic_path is not None and schematic_project:
        try:
            same = project.root_for(schematic_path).resolve() == root.resolve()
        except OSError:
            same = False
        if same:
            return root, schematic_project
    return root, Path(instr_path).stem


def circuit_data(root, rel) -> dict:
    """Signal and parameter lists of the circuit built from the schematic
    *rel* of the project at *root* (``makeCircuit``), for the SLiCAP
    instruction dialog and the filter design dialog of a system diagram:
    the candidate sources, detectors and loop-gain references, the
    circuit's own source and detector definitions (``[name, None]`` or
    ``[None, None]``), the parameter definitions and the undefined
    parameters. Built FRESH on every call: a per-window cache was tried
    and REVERTED (2026-11-04) - nothing invalidated it, so the dialog
    kept showing the circuit of the first opening for the whole
    session."""
    from SLiCAP.SLiCAPshell import makeCircuit
    cir = makeCircuit(str(Path(root) / rel))
    # par_defs are display text in the dialog (par_source_table rounds
    # them with roundN; the call emits parameter NAMES, never values)
    return {
        "sources":   sorted(cir.indepVars),
        "detectors": sorted(cir.depVars()),
        "lgrefs":    sorted(cir.controlled),
        "source":    cir.source,
        "detector":  cir.detector,
        "par_defs":  {str(k): str(v) for k, v in cir.parDefs.items()},
        "undefined_params": sorted(
            str(p) for p in (cir.params if isinstance(cir.params, list)
                             else cir.params.keys())),
    }


class CanvasPanel(QWidget):
    """A schematic canvas (SLiCAP or NGspice) with its own embedded menu bar.

    The menu bar lives INSIDE this widget so it is visible whether the panel
    is docked or floating.  The instruction editor and log panel are shared
    resources owned by MainWindow; CanvasPanel delegates run/stop and
    instruction-loading to its ``main_win`` reference."""

    def __init__(self, sch_type: str, config: str | None = None,
                 main_win: "MainWindow | None" = None,
                 schematic_only: bool = False,
                 symbol_mode: bool = False):
        super().__init__()
        self._sch_type   = sch_type
        # Symbol editor (symbol_editor.py): the same panel with reduced
        # menus, editing ONE symbol of a .slicap_sym / .spice_sym file.
        self._symbol_mode = symbol_mode
        self._symbol_file: Path | None = None
        self._symbol_meta = None
        self._config     = config
        self._main_win   = main_win
        self._schematic_only = schematic_only

        self._scene: SchematicScene | None = None
        self._view:  SchematicView  | None = None
        self._current_path: Path | None = None
        self._doc_props = DocumentProperties.new()
        self._dirty = False
        self._library = None
        # This panel's own drawing style — a new schematic starts from the
        # style.ini defaults; _load_file replaces it with the file's sidecar
        # style.  Items resolve it through the scene (config.style_of), so
        # open schematics never share style state.
        from .config import Style
        self._style: Style = Style()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Always create an embedded menu bar for the canvas. In schematic-only
        # mode the MainWindow's menuBar() is hidden, but the CanvasPanel's
        # internal menu provides the editing commands and should remain visible.
        self._menu_bar = QMenuBar(self)
        try:
            self._menu_bar.setNativeMenuBar(False)
        except Exception:
            pass
        layout.addWidget(self._menu_bar)
        self._menu_bar.setVisible(True)
        # Using a panel's menu makes it the active context even when keyboard
        # focus stays elsewhere (see _activate_context).
        self._menu_bar.installEventFilter(self)

        self._init_canvas(sch_type)
        self._build_library()
        self._build_menu()

    # -- canvas init ----------------------------------------------------------

    def _init_canvas(self, sch_type: str) -> None:
        if self._view is not None:
            self.layout().removeWidget(self._view)
            self._view.deleteLater()
        self._sch_type = sch_type
        self._scene = SchematicScene()
        self._scene.latex_in_background = True    # the editor: see latex_background
        self._scene.style = self._style
        self._scene.sch_type = sch_type   # a dialect name (dialects.py); the library editor reads it
        self._view  = SchematicView(self._scene)
        self._scene.data_changed.connect(lambda: setattr(self, '_dirty', True))
        self._scene.placing_cancelled.connect(self._on_placement_cancelled)
        self._scene.net_conflict_resolver = self._ask_net_name
        self._scene.connection_refused.connect(self._on_connection_refused)
        self._scene.net_problems_found.connect(self._on_net_problems)
        if dialects.by_name(sch_type) is dialects.SYSTEM:
            from . import system_dialect
            system_dialect.attach(self)        # typed wires, clock labels
        # The scene's double-click edit of an analysis block uses the same
        # candidate lists as Circuit → Define src / det / lg ref….
        self._scene.analysis_candidates = self._analysis_candidates
        self._scene.show_origin = bool(getattr(self, "_symbol_mode", False))
        if self._scene.show_origin:
            self._scene.default_line_width = 1.0     # the symbol library's stroke width
        self.layout().addWidget(self._view)
        # Focus given to the panel lands on the canvas, so the panel-scoped
        # editor shortcuts (W, F, …) work without an extra click.
        self.setFocusProxy(self._view)

    def _on_connection_refused(self, message: str) -> None:
        """The dialect's net rules rejected the connection just made by
        drawing, moving, pasting or placing (SchematicScene._settle); the
        scene took the gesture back already."""
        self._status(message)
        QMessageBox.warning(self, "Connection refused", message)

    def _on_net_problems(self, problems: list) -> None:
        """A loaded file breaks the dialect's net rules (SchematicScene
        .net_problems_found): nothing to take back, so the user is told
        once, on loading (Anton, 2026-11-19: "warn about wrong wiring")."""
        self._status(problems[0])
        QMessageBox.warning(
            self, "Wiring", "This drawing has wiring the run refuses:\n\n"
            + "\n".join("- " + m for m in problems)
            + "\n\nCorrect it before running.")

    def _ask_net_name(self, names: list) -> str:
        """Two named nets were joined (SchematicScene._sync_user_net_names):
        the user picks the name the net keeps."""
        from .net_label_dialog import NetConflictDialog
        dlg = NetConflictDialog(names, self)
        dlg.exec()
        return dlg.chosen()

    # -- per-file context -------------------------------------------------------

    def _activate_context(self) -> None:
        """Make this panel's file the app-wide current schematic.

        Repoints the per-file project sidecars (LaTeX render cache, log
        tee).  The drawing STYLE is deliberately not involved: each panel
        owns its Style object (``self._style``, shared with its scene), so
        style state never follows focus and cannot leak between open
        schematics.
        """
        if project.current() != self._current_path:
            project.set_current(self._current_path)

    def eventFilter(self, obj, event):
        if (obj is self._menu_bar
                and event.type() == QEvent.Type.MouseButtonPress):
            self._activate_context()
        return super().eventFilter(obj, event)

    # -- menu building --------------------------------------------------------

    def _shortcut(self, act, keys) -> None:
        """Bind *keys* to *act*, scoped to this panel (canvas and children).

        A window-scoped shortcut would become ambiguous — and therefore dead —
        as soon as a second schematic panel is open in the same main window.
        """
        act.setShortcut(keys)
        act.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.addAction(act)
        self._shortcut_actions.append(act)

    def _build_menu(self):
        if self._menu_bar is None:
            return
        # De-register shortcut actions from a previous build; the menu bar is
        # cleared below, but actions added to the panel itself would otherwise
        # accumulate and make their own shortcuts ambiguous.
        for act in getattr(self, "_shortcut_actions", []):
            self.removeAction(act)
        self._shortcut_actions = []
        self._menu_bar.clear()
        if self._symbol_mode:
            self._build_symbol_file_menu()
            self._build_edit_menu()
            self._build_view_menu()
            self._build_symbol_menu()
            self._build_draw_menu()
            return
        self._build_file_menu()
        self._build_edit_menu()
        self._build_view_menu()
        # The menus are named by FUNCTION (Anton, 2026-10-21): Circuit holds
        # what reaches the netlist, Insert the objects that exist elsewhere
        # and follow the runs (figures, snippets, images, linked drawings),
        # Draw the hand-made annotation that nothing updates, Document the
        # page (properties and border). "Place" and "Draw" mixed the first
        # three and left the border, which is not drawn, on Place.
        if self._sch_type != 'poster':
            self._build_circuit_menu()
        self._build_insert_menu()
        self._build_draw_menu()
        self._build_document_menu()
        if self._sch_type == 'poster':
            return                       # no symbols, netlist or instructions
        self._build_tools_menu()
        dialect = dialects.by_name(self._sch_type)
        if dialect is dialects.NGSPICE:
            self._build_ngspice_instr_menu()
        elif dialect is dialects.SYSTEM:
            from . import system_dialect
            system_dialect.add_instr_menu(self, self._menu_bar)
        else:
            self._build_slicap_instr_menu()

    # -- symbol editor (symbol_editor.py) --------------------------------------

    def _build_symbol_file_menu(self):
        menu = self._menu_bar.addMenu("&File")
        for label, handler, keys in (
                ("&New symbol", self._on_symbol_new, None),
                ("&Open symbol…", self._on_symbol_open, QKeySequence.Open),
                ("&Save symbol", self._on_symbol_save, QKeySequence.Save),
                ("Save symbol &as…", self._on_symbol_save_as, QKeySequence.SaveAs)):
            act = QAction(label, self)
            act.triggered.connect(handler)
            if keys is not None:
                self._shortcut(act, keys)
            menu.addAction(act)
        menu.addSeparator()
        act = QAction("Symbol &properties…", self)
        act.triggered.connect(self._on_symbol_properties)
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("Export &SVG…", self)
        act.triggered.connect(self._on_export_svg)
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("Schematic &drawing preferences…", self)
        act.triggered.connect(self._on_preferences)
        menu.addAction(act)

    def _build_symbol_menu(self):
        """What the symbol is made of."""
        menu = self._menu_bar.addMenu("&Symbol")
        act = QAction("&Pin…", self)
        act.triggered.connect(self._on_symbol_place_pin)
        self._shortcut(act, "P")
        menu.addAction(act)
        act = QAction("Symbol &text…", self)
        act.triggered.connect(self._on_symbol_place_text)
        self._shortcut(act, "T")
        menu.addAction(act)
        act = QAction("La&TeX text…", self)
        act.triggered.connect(self._on_place_latex)
        menu.addAction(act)
        act = QAction("&Image…", self)
        act.triggered.connect(self._on_place_image)
        menu.addAction(act)

    def _symbol_dialect(self) -> str:
        if self._symbol_file is not None:
            return dialects.of_path(self._symbol_file).name
        return "slicap"

    def _symbol_title(self) -> None:
        name = self._symbol_meta.name if self._symbol_meta else "symbol"
        where = f" ({self._symbol_file.name})" if self._symbol_file else ""
        self._set_dock_title(f"Symbol {name}{where}")

    def _symbol_confirm_discard(self) -> bool:
        """Symbol mode: unsaved changes are saved, discarded or kept (cancel)."""
        # An empty drawing has nothing to lose, whatever the dirty flag says
        # (the properties dialog of a new symbol set it; Open then asked to
        # save a symbol without pins, which cannot be saved: Anton, 2026-09-27).
        if not self._dirty or not self._symbol_items():
            return True
        ans = QMessageBox.question(
            self, "Symbol", "Save the changes to the current symbol?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if ans == QMessageBox.StandardButton.Save:
            self._on_symbol_save()
            return not self._dirty
        return ans == QMessageBox.StandardButton.Discard

    def _on_symbol_new(self):
        from .symbol_editor import SymbolMeta
        if not self._symbol_confirm_discard():
            return
        self._scene.reset()
        self._scene.clear_history()
        self._symbol_meta = SymbolMeta()
        self._symbol_file = None
        self._symbol_loaded_name = None
        self._scene.ensure_origin()
        self._dirty = False
        self._symbol_title()

    def _symbol_lib_dir(self) -> str:
        """The project's lib folder (created if missing), or the home folder
        without a project."""
        try:
            if self._main_win is not None and self._main_win._project_is_open():
                d = project.subdir("lib")
                d.mkdir(parents=True, exist_ok=True)
                return str(d)
        except Exception:
            pass
        return str(Path.home())

    def _on_symbol_open(self):
        if not self._symbol_confirm_discard():
            return
        fname, _ = QFileDialog.getOpenFileName(
            self, "Open symbol", self._symbol_lib_dir(),
            "Symbol files (*.slicap_sym *.spice_sym *.svg);;All Files (*)")
        if fname:
            self.open_symbol_file(Path(fname))

    def open_symbol_file(self, path: Path) -> bool:
        """Load a symbol of *path*: the only one directly, one of several
        after a choice. Also the project panel's double-click target."""
        from PySide6.QtWidgets import QInputDialog
        from .symbol_editor import read_symbol_file, g_to_items
        try:
            _tree, groups = read_symbol_file(path)
        except Exception as exc:
            QMessageBox.critical(self, "Open symbol", str(exc))
            return False
        if not groups:
            QMessageBox.warning(self, "Open symbol", "No symbol (a <g> with data-prefix) in this file.")
            return False
        if len(groups) == 1:
            name = next(iter(groups))
        else:
            name, ok = QInputDialog.getItem(self, "Open symbol", "Symbol:", sorted(groups), 0, False)
            if not ok:
                return False
        meta, items = g_to_items(groups[name])
        fname = str(path)
        from .config import Style
        self._style = Style(project.ini_path_for(path))     # the file's own style (sidecar .ini)
        self._scene.style = self._style
        self._scene.reset()
        for it in items:
            self._scene.addItem(it)
        self._scene.ensure_origin()
        self._scene.clear_history()
        self._symbol_meta = meta
        self._symbol_file = Path(fname)
        self._symbol_loaded_name = name        # the group a save replaces
        self._dirty = False
        self._symbol_title()
        QTimer.singleShot(50, self._view.zoom_fit)
        return True

    def _symbol_items(self):
        from .shape_item import ShapeItem
        from .symbol_editor import SymbolPinItem, SymbolTextItem, OpaqueSvgItem
        from .latex_fragment_item import LatexFragmentItem
        from .image_item import ImageItem
        return [i for i in self._scene.items()
                if isinstance(i, (ShapeItem, SymbolPinItem, SymbolTextItem, OpaqueSvgItem,
                                  LatexFragmentItem, ImageItem))]

    def _on_symbol_save(self):
        if self._symbol_file is None:
            self._on_symbol_save_as()
        else:
            self._symbol_save_to(self._symbol_file)

    def _on_symbol_save_as(self):
        start = self._symbol_lib_dir()
        available = dialects.available()
        filters = ";;".join(d.sym_filter() for d in available)
        fname, chosen = QFileDialog.getSaveFileName(
            self, "Save symbol into", start, filters,
            # the current dialect is the default filter
            dialects.by_name(self._symbol_dialect()).sym_filter(),
            options=QFileDialog.Option.DontConfirmOverwrite)
        if not fname:
            return
        p = Path(fname)
        if p.suffix.lower() not in dialects.sym_suffixes():
            # a name without extension takes the dialect of the SELECTED
            # filter (Anton, 2026-09-27: it always became .slicap_sym)
            chosen_dialect = next((d for d in available if d.sym_filter() == chosen),
                                  dialects.SLICAP)
            p = p.with_suffix(chosen_dialect.sym_ext)
        self._symbol_save_to(p)

    def _symbol_save_to(self, path: Path):
        from .symbol_editor import SymbolMeta, items_to_g, validate, write_symbol
        if self._symbol_meta is None:
            self._symbol_meta = SymbolMeta()
        items = self._symbol_items()
        if (self._symbol_meta.name or "NEW") == "NEW":
            # the placeholder name of a new symbol is not a symbol name: a
            # symbol saved as <name>.<ext> IS <name> (Anton, 2026-09-27:
            # every file collected a symbol called NEW)
            self._symbol_meta.name = path.stem
        errors = validate(self._symbol_meta, items)
        if errors:
            QMessageBox.warning(self, "Symbol not saved", "\n".join("- " + e for e in errors))
            return
        g, warnings = items_to_g(self._symbol_meta, items, self._scene.origin_pos())
        same_file = False
        if self._symbol_file is not None:
            try:
                same_file = path.resolve() == self._symbol_file.resolve()
            except OSError:
                same_file = False
        try:
            write_symbol(path, g, replace_id=(getattr(self, "_symbol_loaded_name", None)
                                              if same_file else None))
        except Exception as exc:
            QMessageBox.critical(self, "Save symbol", str(exc))
            return
        self._symbol_file = path
        self._symbol_loaded_name = self._symbol_meta.name
        if not items:
            warnings = list(warnings) + [
                "saved without a drawing: the symbol is offered on schematics "
                "once it has one"]
        self._style.write(project.ini_path_for(path))
        self._dirty = False
        self._symbol_title()
        # lib/ changed: the open schematics reload their libraries, so the
        # new symbol is in Circuit > Symbol... and Change symbol... at once
        # (Anton, 2026-09-27); frozen copies of existing names stay.
        if self._main_win is not None and hasattr(self._main_win, "refresh_libraries"):
            self._main_win.refresh_libraries()
        msg = f"Symbol '{self._symbol_meta.name}' written into {path.name}."
        if warnings:
            msg += "\n\nNotes:\n" + "\n".join("- " + w for w in warnings)
        msg += ("\n\nA schematic that already uses this symbol keeps its frozen copy "
                "until Tools > Load selected symbols from library.")
        self._status(msg.splitlines()[0])
        if warnings:
            QMessageBox.information(self, "Symbol saved", msg)

    def _on_symbol_properties(self):
        from .symbol_editor import SymbolMeta, SymbolPropertiesDialog
        if self._symbol_meta is None:
            self._symbol_meta = SymbolMeta()
        dlg = SymbolPropertiesDialog(self._symbol_meta, self._symbol_dialect(), self)
        if dlg.exec():
            self._symbol_meta = dlg.meta()
            self._dirty = True
            self._symbol_title()

    def _on_symbol_place_pin(self):
        from .symbol_editor import PinDialog, SymbolPinItem
        pins = [i for i in self._scene.items() if isinstance(i, SymbolPinItem)]
        dlg = PinDialog(f"p{len(pins) + 1}", len(pins) + 1, self)
        if dlg.exec():
            self._scene.start_item_placement(SymbolPinItem(dlg.name(), dlg.number()))

    def _on_symbol_place_text(self):
        from .symbol_editor import SymbolTextDialog, SymbolTextItem
        dlg = SymbolTextDialog("+", 8.0, self)
        if dlg.exec():
            self._scene.start_item_placement(SymbolTextItem(dlg.content(), dlg.size()))

    def _build_file_menu(self):
        # Only actions on THIS schematic; creating/opening schematics and
        # project handling live on the main window's File menu (SLNG.md,
        # "separate the two File menus").
        menu = self._menu_bar.addMenu("&File")
        what = "poster" if self._sch_type == 'poster' else "schematic"

        act = QAction(f"&Save {what}", self)
        act.triggered.connect(self._on_save)
        self._shortcut(act, QKeySequence.Save)
        menu.addAction(act)

        act = QAction(f"Save {what} &as…", self)
        act.triggered.connect(self._on_save_as)
        self._shortcut(act, QKeySequence.SaveAs)
        menu.addAction(act)
        menu.addSeparator()

        act = QAction(f"{what.capitalize()} &properties…", self)
        act.triggered.connect(self._on_doc_properties)
        menu.addAction(act)
        menu.addSeparator()

        if self._sch_type != 'poster':
            what_out = dialects.by_name(self._sch_type).net_label.lower()
            act = QAction("&Export %s…" % what_out, self)
            act.triggered.connect(self._on_export_netlist)
            self._shortcut(act, "Ctrl+E")
            menu.addAction(act)

        act = QAction("Export &SVG…", self)
        act.triggered.connect(self._on_export_svg)
        menu.addAction(act)

        act = QAction("Export &PDF…", self)
        act.triggered.connect(self._on_export_pdf)
        menu.addAction(act)

        act = QAction(f"Print {what}…", self)
        act.triggered.connect(self._on_print)
        self._shortcut(act, QKeySequence.Print)
        menu.addAction(act)
        menu.addSeparator()

        act = QAction("&Drawing preferences…", self)
        act.triggered.connect(self._on_preferences)
        menu.addAction(act)

    def _build_edit_menu(self):
        menu = self._menu_bar.addMenu("&Edit")
        act = QAction("&Undo", self)
        act.triggered.connect(lambda: self._scene.undo())
        self._shortcut(act, QKeySequence.Undo)
        menu.addAction(act)
        act = QAction("&Redo", self)
        act.triggered.connect(lambda: self._scene.redo())
        self._shortcut(act, QKeySequence.Redo)
        menu.addAction(act)
        menu.addSeparator()
        # stacking order of the selected annotations (shapes, images, LaTeX,
        # text, hyperlinks); the circuit layers stay where they are
        for label, how, key in (("Bring to &front", "front", "Ctrl+Shift+]"),
                                ("Bring f&orward", "forward", "Ctrl+]"),
                                ("Send &backward", "backward", "Ctrl+["),
                                ("Send to bac&k", "back", "Ctrl+Shift+[")):
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, h=how: self._scene.restack(h))
            self._shortcut(act, key)
            menu.addAction(act)

    def _build_view_menu(self):
        menu = self._menu_bar.addMenu("&View")
        act = QAction("&Fit", self)
        act.triggered.connect(self._view.zoom_fit)
        self._shortcut(act, "F")
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("Zoom &In", self)
        act.triggered.connect(self._view.zoom_in)
        self._shortcut(act, "+")
        menu.addAction(act)
        act = QAction("Zoom &Out", self)
        act.triggered.connect(self._view.zoom_out)
        self._shortcut(act, "-")
        menu.addAction(act)
        act = QAction("&Reset Zoom", self)
        act.triggered.connect(self._view.zoom_reset)
        self._shortcut(act, "Ctrl+0")
        menu.addAction(act)

    _DRAW_HINTS = {
        "line":    "Line: click each vertex; double-click, Enter or Escape ends it.",
        "polygon": "Polygon: click each vertex (three or more); double-click, Enter or Escape ends it.",
        "curve":   "Curve: click the points the curve passes through; double-click, Enter or Escape ends it.",
        "rect":    "Rectangle: click two opposite corners.",
        "ellipse": "Ellipse: click two opposite corners of its box.",
        "arc":     "Arc: click two opposite corners of its ellipse; the angles are in its properties and on its end handles.",
        "func":    "Function curve: click two opposite corners of the rectangle the curve is drawn in.",
    }

    def _start_drawing(self, kind: str) -> None:
        """A Draw command: the scene draws, the status bar says what to click
        (Anton, 2026-10-06: Function curve showed no dialog until its box
        was drawn, and nothing said so). A function curve is defined in
        its dialog first; after OK the two corners of its box are clicked."""
        template = None
        if kind == "func":
            from .shape_dialog import ShapeDialog
            from .shape_item import ShapeItem
            from PySide6.QtCore import QPointF as _P
            template = ShapeItem("func", [_P(0, 0), _P(100, 50)],
                                 line_width=self._scene.default_line_width)
            dlg = ShapeDialog(template, self, trace_choices=self._scene._trace_choices(),
                              hint="After OK, click two opposite corners of the "
                                   "rectangle the curve is drawn in.")
            if not dlg.exec():
                return
            self._scene._apply_shape_dialog(template, dlg)
        self._scene.start_drawing(kind, template=template)
        hint = self._DRAW_HINTS.get(kind)
        if hint:
            self._status(hint)

    def _build_draw_menu(self):
        menu = self._menu_bar.addMenu("&Draw")
        for label, kind in [("&Line", "line"), ("&Rectangle", "rect"),
                            ("&Ellipse", "ellipse"), ("&Polygon", "polygon"),
                            ("&Arc", "arc"), ("&Curve", "curve"),
                            ("&Function curve…", "func")]:
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, k=kind: self._start_drawing(k))
            menu.addAction(act)
        menu.addSeparator()
        act = QAction("&Text…", self)
        act.triggered.connect(self._on_place_text)
        self._shortcut(act, "T")
        menu.addAction(act)
        act = QAction("&Hyperlink…", self)
        act.triggered.connect(self._on_place_hyperlink)
        menu.addAction(act)
        from .latex_label import LATEX_INSTALLED
        act = QAction("La&TeX text…", self)
        act.setToolTip("Typeset text you write here; nothing updates it")
        act.triggered.connect(self._on_place_latex)
        act.setEnabled(LATEX_INSTALLED)
        if not LATEX_INSTALLED:
            act.setToolTip("Requires pdflatex and dvisvgm")
        menu.addAction(act)

    def _build_insert_menu(self):
        """Objects that exist elsewhere and follow the runs: the Design
        data's figures and LaTeX snippets, image files, and on a poster
        the drawings of the project."""
        menu = self._menu_bar.addMenu("&Insert")
        if self._sch_type == 'poster':
            for label, kind in (("&Schematic…", "schematic"), ("&Poster…", "poster")):
                act = QAction(label, self)
                act.triggered.connect(lambda checked=False, k=kind: self._place_link(k))
                menu.addAction(act)
            act = QAction("&Figure from design data…", self)
            act.triggered.connect(lambda checked=False: self._place_link("figure"))
            menu.addAction(act)
        else:
            act = QAction("&Figure from design data…", self)
            act.setToolTip("A figure object of the Design data, by name; "
                           "its image follows every run")
            act.triggered.connect(self._on_place_figure)
            menu.addAction(act)
        act = QAction("LaTeX from &design data…", self)
        act.setToolTip("A LaTeX snippet object of the Design data, by name, "
                       "with its own scale and colour; it follows every run")
        act.triggered.connect(self._on_place_snippet)
        menu.addAction(act)
        act = QAction("LaTeX snippet &file…", self)
        act.setToolTip("A LaTeX snippet file of the project (tex/SLiCAPdata), "
                       "with its own scale and colour; it follows the file")
        act.triggered.connect(lambda checked=False: self._on_place_snippet(files=True))
        menu.addAction(act)
        act = QAction("&Image…", self)
        act.triggered.connect(self._on_place_image)
        menu.addAction(act)

    def _build_document_menu(self):
        """The page of the drawing: its properties block and its border."""
        menu = self._menu_bar.addMenu("D&ocument")
        act = QAction("&Document properties…", self)
        act.triggered.connect(self._on_place_properties)
        menu.addAction(act)
        act = QAction("Borde&r", self)
        act.triggered.connect(self._on_place_border)
        self._shortcut(act, "B")
        menu.addAction(act)

    def _build_circuit_menu(self):
        """What reaches the netlist."""
        menu = self._menu_bar.addMenu("&" + dialects.by_name(self._sch_type).menu_title)
        # a system diagram has one picker for every block: sources, ports,
        # functions and filters (Anton, 2026-12-17: "there's no clear
        # difference between symbols and functions"). Place function was
        # REMOVED as a second menu entry on that date.
        is_system = self._sch_type == dialects.SYSTEM.name
        act = QAction("&Block…" if is_system else "&Symbol…", self)
        act.triggered.connect(lambda: self._on_place_component())
        self._shortcut(act, "S")
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("&Wire", self)
        act.triggered.connect(lambda: self._scene.start_wire_mode())
        self._shortcut(act, "W")
        menu.addAction(act)
        act = QAction("Net &Label", self)
        act.triggered.connect(self._on_place_label)
        self._shortcut(act, "L")
        menu.addAction(act)
        act = QAction("&Junction", self)
        act.triggered.connect(lambda: self._scene.start_junction_placement())
        self._shortcut(act, "J")
        menu.addAction(act)
        menu.addSeparator()
        dialect = dialects.by_name(self._sch_type)
        if dialect.models or dialect is dialects.SYSTEM:
            # a system diagram's libraries are the Python files of its
            # filter designs (Specs 10.3.1)
            act = QAction("&Library…", self)
            act.triggered.connect(self._on_place_library)
            menu.addAction(act)
        if dialect is dialects.SYSTEM:
            # the blocks of a system diagram are its functions
            # (system_dialect.py): placed from a class, or scaffolded
            from . import system_dialect
            system_dialect.add_circuit_actions(self, menu)
        # "NEW subcircuit symbol": the dialog CREATES (or re-assigns) the
        # block symbol and places the first instance; after that the symbol
        # is a palette citizen of the project like any component (Anton,
        # 2026-08-04).
        if dialect is dialects.SYSTEM:
            act = QAction("Place &hierarchical block…", self)
        else:
            act = QAction("New s&ubcircuit symbol…", self)
        act.triggered.connect(self._on_place_subcircuit)
        menu.addAction(act)
        act = QAction("&Parameters…", self)
        act.triggered.connect(self._on_place_parameters)
        menu.addAction(act)
        if dialect.models:
            act = QAction("Define src / det / lg ref…", self)
            act.triggered.connect(self._on_place_analysis)
            menu.addAction(act)
            menu.addSeparator()
            act = QAction("&Model definition…", self)
            act.triggered.connect(self._on_place_model_definition)
            menu.addAction(act)

    def _build_tools_menu(self):
        menu = self._menu_bar.addMenu("&Tools")
        act = QAction("&Rename Components…", self)
        act.triggered.connect(self._on_rename_components)
        menu.addAction(act)
        act = QAction("&Load selected symbols from library", self)
        act.triggered.connect(self._on_reload_symbols)
        menu.addAction(act)
        act = QAction("&Update symbols from library", self)
        act.triggered.connect(self._on_update_symbols_from_library)
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("&Import symbols from file…", self)
        act.triggered.connect(self._on_import_symbols)
        menu.addAction(act)

    def _build_slicap_instr_menu(self):
        menu = self._menu_bar.addMenu("&Instruction")
        if self._schematic_only:
            menu.setEnabled(False)
            return
        act = QAction("Create circuit &object…", self)
        act.setToolTip("Add  <name> = sl.makeCircuit(\"<this schematic>\")  "
                       "to the instruction file")
        act.triggered.connect(self._on_slicap_create_circuit)
        menu.addAction(act)
        act = QAction("Create / edit &SLiCAP instruction…", self)
        act.triggered.connect(self._on_slicap_add_instruction)
        menu.addAction(act)
        self._add_transfer_function_action(menu)
        # Run/Stop live on the MAIN-window Instruction menu only (Anton,
        # 2026-07-16: they don't belong on the schematic editor). "Update
        # schematic images..." MOVED there too (Anton, 2026-11-08): it
        # addresses every drawing of the project, not this tab's.

    def _add_transfer_function_action(self, menu):
        """Instruction -> Transfer function…: a Laplace transfer without a
        circuit, into the Design data (SLiCAP and system schematics; not
        NGspice, Anton, 2026-11-18)."""
        act = QAction("Transfer &function…", self)
        act.setToolTip("Add  H = sl.filterFunc(...), sl.sectionFunc(...) or "
                       "sl.transferFunc(...)  to the instruction file: a "
                       "transfer function without a circuit")
        act.triggered.connect(self._on_transfer_function)
        menu.addAction(act)

    def _on_transfer_function(self):
        from .transfer_function_dialog import TransferFunctionDialog
        if self._main_win is None:
            return
        editor = self._main_win._instr_editor
        dlg = TransferFunctionDialog(editor.text(), parent=self)
        if dlg.exec():
            editor.insert_snippet(dlg.generated_snippet())
            editor.show()
            editor.raise_()
            self._status("Transfer function added to the instruction file.")

    def _build_ngspice_instr_menu(self):
        menu = self._menu_bar.addMenu("&Instruction")
        if self._schematic_only:
            menu.setEnabled(False)
            return
        act = QAction("Create &netlist…", self)
        act.setToolTip("Add  sl.makeCircuit(\"<this schematic>\")  to the "
                       "instruction file: it writes cir/<name>.spice_cir, "
                       "the netlist the NGspice instructions run")
        act.triggered.connect(self._on_ngspice_create_netlist)
        menu.addAction(act)
        act = QAction("Create / edit &NGspice instruction…", self)
        act.triggered.connect(self._on_ngspice_add_instruction)
        menu.addAction(act)
        act = QAction("Create / edit NGspice &control section…", self)
        act.triggered.connect(self._on_ngspice_add_control)
        menu.addAction(act)
        # Run/Stop and "Update schematic images..." live on the MAIN-window
        # Instruction menu only.

    # -- library --------------------------------------------------------------

    def _make_library(self, overlay_path=None) -> SymbolLibrary:
        """The library for this panel - built by the ONE shared builder, so
        the editor and the netlister cannot offer different symbols
        (symbol_library.build_library; Anton, 2026-08-03)."""
        from .symbol_library import build_library
        path = self._current_path
        if path is None:                      # a fresh, unsaved schematic
            path = project.folder("sch") / "untitled"
        return build_library(path, sch_type=self._sch_type,
                             config=self._config, overlay=overlay_path)

    def _build_library(self, overlay_path=None):
        lib = self._make_library(overlay_path)
        self._library = lib
        if self._scene is not None:
            self._scene._library = lib

    # -- file I/O -------------------------------------------------------------

    def _load_file(self, path: Path) -> bool:
        from .schematic_data import SchematicData
        try:
            data = SchematicData.load(path)
        except Exception as exc:
            QMessageBox.critical(self, "Open failed", str(exc))
            return False
        sch_type = project.doc_type(path)
        self._init_canvas(sch_type)
        self._current_path = path
        project.set_current(path)                 # log tee + old-sidecar migration
        from .config import Style
        self._style = Style(project.ini_path_for(path))   # the file's own style
        self._scene.style = self._style
        self._scene.cache_dir = project.cache_path_for(path)
        self._scene.file_path = path
        self._build_library(project.symbols_path_for(path))
        missing = self._scene.load_file_data(data, self._library)
        if missing:
            QMessageBox.warning(
                self, "Missing symbols",
                "No symbol definition was found for:\n\n    {0}\n\n"
                "Those components are NOT on the canvas and will be missing "
                "from the netlist. Check the symbol libraries and this "
                "schematic's .symbols cache.".format(
                    ", ".join(sorted(set(missing)))))
        self.follow_drawings()                    # a poster: before the history starts
        self._scene.clear_history()
        self._doc_props = data.properties
        self._current_path = path
        self._dirty = False
        self._set_dock_title(path.name)
        self._build_menu()
        if dialects.by_name(sch_type) is dialects.SYSTEM:
            from . import system_dialect
            system_dialect.after_load(self)    # symbols follow their classes
        # The instruction editor and log panel are shared between all open
        # schematics, so loading a schematic does NOT load a per-schematic
        # instruction file (Anton, 2026-07-09): the editor starts blank; an
        # existing instruction file is loaded with its Open… button, and new
        # instructions are appended to whatever is loaded.
        from PySide6.QtCore import QTimer
        QTimer.singleShot(100, self._view.zoom_fit)
        return True

    # -- the drawings a poster shows ------------------------------------------

    def _shown_drawings(self) -> list:
        """The source files of the drawings this poster shows directly, read
        from the scene, so a link placed but not saved yet counts too."""
        from .image_item import ImageItem
        root = project.root_for(self._current_path)
        out = []
        for item in self._scene.items():
            if isinstance(item, ImageItem) and item.link_kind in ("schematic", "poster"):
                src = project.link_source(item.link, root)
                if src is not None and src not in out:
                    out.append(src)
        return out

    def shows_drawing(self, path) -> bool:
        """True when this poster shows the drawing *path*, directly or
        through a poster it shows."""
        if self._sch_type != 'poster' or self._current_path is None:
            return False
        from .provenance import poster_contains
        return any(poster_contains(d, path) for d in self._shown_drawings())

    def follow_drawings(self) -> None:
        """A poster shows its drawings by their file name, so it follows
        those files (Anton, 2026-10-21): the drawings whose source changed
        are exported again, the drawings a poster shows first, and the
        images reload. Called when the poster opens, when a drawing it
        shows is saved in another panel, and before File -> Export SVG... or
        Export PDF..., as the manual describes it (posters.rst). A drawing
        whose export failed keeps its previous image, and a message names
        it. The poster's own export is written by Export and by
        updateImages only.

        Marking the out-of-date drawings and leaving the update to a script
        (updateImages) was considered and REJECTED (Anton, 2026-10-21):
        many projects have no script, and a placement follows its source
        file, as everywhere in SLiCAP."""
        if self._sch_type != 'poster' or self._current_path is None:
            return
        drawings = self._shown_drawings()
        if not drawings:
            return
        from PySide6.QtWidgets import QApplication
        from . import update_drawings, _failures
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            failed = update_drawings(drawings)
        finally:
            QApplication.restoreOverrideCursor()
        self._scene.reload_links()
        if failed:
            QMessageBox.warning(
                self, "Drawings not updated",
                "These drawings could not be exported. The poster shows "
                "their previous images.\n\n" + _failures(failed))

    # -- save -----------------------------------------------------------------

    def _on_save(self):
        if self._symbol_mode:
            self._on_symbol_save(); return
        if self._doc_props.is_subcircuit:
            self._save_subcircuit(ask=False)
        elif self._current_path is None:
            self._on_save_as()
        else:
            # a subcircuit no longer: back from lib/ to sch/ (project.moves_to)
            target = project.moves_to(self._current_path, False)
            if target is None:
                self._save_to(self._current_path)
                return
            old = self._current_path
            conflict = project.drawing_name_conflict(target, exclude=[old])
            if conflict:
                QMessageBox.warning(self, "Schematic not saved", conflict)
                return
            from .subcircuit import lib_path_for
            lib = lib_path_for(old, old.stem, self._sch_type)
            extra = [lib] if lib is not None else []
            if not self._confirm_move(old, extra, "sch",
                                      "No longer a subcircuit: the schematic moves to sch/."):
                return
            self._save_to(target)
            if self._dirty:                    # the save failed; nothing moved
                return
            project.remove_drawing(old, extra=extra)
            self._status("Moved to sch/; the old files in lib/ are removed.")

    def _confirm_move(self, old: Path, extra, folder: str, why: str) -> bool:
        """Ask before a save MOVES the drawing (project.moves_to): the files
        that the move removes are named, Cancel leaves everything as it is
        (Anton, 2026-11-10: "a warning that everything is moved instead of
        copied"). Asking after the fact was the first form, REPLACED."""
        files = project.drawing_files(old, extra)
        names = "\n  ".join(project.relative_to_root(p, old) for p in files)
        ret = QMessageBox.question(
            self, "Move schematic",
            f"{why}\n\nThe drawing is moved, not copied. These files are "
            f"removed after the save:\n  {names}\n\nContinue?",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes)
        return ret == QMessageBox.Yes

    def _status(self, text: str) -> None:
        if self._main_win is not None:
            self._main_win.statusBar().showMessage(text, 8000)

    def _on_save_as(self):
        if self._symbol_mode:
            self._on_symbol_save_as(); return
        if self._doc_props.is_subcircuit:
            self._save_subcircuit(ask=True)
            return
        if self._sch_type == 'poster':
            ext, filt = ".slicap_poster", _FILTER_POSTER + ";;All Files (*)"
        else:
            dialect = dialects.by_name(self._sch_type)
            ext, filt = dialect.sch_ext, dialect.sch_filter() + ";;All Files (*)"
        folder = "posters" if self._sch_type == 'poster' else "sch"
        start_dir = (project.subdir_for(self._current_path, folder)
                     if self._current_path else project.subdir(folder))
        path = document_file_dialog(
            self, "Save Poster" if self._sch_type == 'poster' else "Save Schematic",
            start_dir, filt, save=True,
            file_name=Path(self._current_path).name if self._current_path else None)
        if not path:
            return
        p = Path(path)
        if p.suffix.lower() != ext:
            p = p.with_suffix(ext)
        # one img folder for all drawings: the stem must be free across
        # sch/, lib/ and posters/ (project.drawing_with_stem)
        conflict = project.drawing_name_conflict(p)
        if conflict:
            QMessageBox.warning(self, "Save as", conflict)
            return
        self._save_to(p)

    def _save_subcircuit(self, ask: bool):
        """Writes the subcircuit package (schematic + library) to lib/.

        Save (ask=False) writes under the current name without a question
        once the node order is settled: every port on the schematic has a
        place in the recorded order. The first save, a new port, or a
        title that is not a valid name opens the Create Subcircuit
        dialog. The dialog keeps a valid name read-only and makes an
        empty or invalid one editable (subcircuit.is_subckt_name).
        Save as (ask=True) always opens the dialog with the
        name editable; another name saves a copy of the package. Running
        the dialog on EVERY save was the previous form and was REJECTED:
        it made Save and Save as the same action (Anton, 2026-10-09).
        """
        title = self._doc_props.title.strip()
        from .component_item import ComponentItem
        from .wire_item import WireItem
        from .parameter_item import ParameterItem
        from .library_item import LibraryItem
        from .model_item import ModelItem
        from .netlist import schematic_ports
        from .create_subcircuit_dialog import CreateSubcircuitDialog
        from .subcircuit import is_subckt_name
        items = self._scene.items()
        comps = [i for i in items if isinstance(i, ComponentItem)]
        wires = [i for i in items if isinstance(i, WireItem)]
        prms  = [i for i in items if isinstance(i, ParameterItem)]
        slibs = [i for i in items if isinstance(i, LibraryItem)]
        mdefs = [i for i in items if isinstance(i, ModelItem)]
        present       = schematic_ports(comps, wires)
        saved         = [p for p in self._doc_props.subcircuit_ports if p in present]
        new_ports     = [p for p in present if p not in saved]
        # A title that is not a valid name is not settled. Saving it wrote
        # lib/<title>.* with a .subckt line that read the second word of
        # "Input stage" as a port. The dialog opens instead, with the
        # name editable (2026-11-22). Turning the title into a name, such
        # as spaces into underscores, was considered and REJECTED: the
        # name IS the title (2026-10-09), so the user picks it.
        settled       = is_subckt_name(title) and bool(present) and not new_ports
        if ask or not settled:
            # a dialect whose block is its diagram declares the parameters
            # in the sheet's parameter table: no list of their own
            own_params = (self._doc_props.subcircuit_params
                          if dialects.by_name(self._sch_type).lib_ext else None)
            dlg = CreateSubcircuitDialog(title, saved + new_ports, own_params, self,
                                         name_editable=ask)
            if not dlg.exec():
                return
            # The name typed in the dialog IS the subcircuit: the title, the
            # .subckt name and the file stem. Another name saves a copy of
            # the package in lib/ and the panel continues on the copy, as
            # Save as does for a flat schematic (Anton, 2026-10-09).
            title = dlg.name()
            self._doc_props.title             = title
            self._doc_props.subcircuit_ports  = dlg.ports()
            self._doc_props.subcircuit_params = dlg.params()
        else:
            self._doc_props.subcircuit_ports  = saved   # removed ports drop out
        base    = self._current_path
        sch_ext = dialects.by_name(self._sch_type).sch_ext
        # The subcircuit package lives in lib/: the .lib, the block symbol
        # AND the schematic, which is also LOADED from there (descend, pin
        # placement) — one self-contained folder per subcircuit that survives
        # being copied into another project (Anton, 2026-08-05).
        libdir = (project.subdir_for(base, "lib") if base
                  else project.subdir("lib"))
        sch_path = libdir / f"{title}{sch_ext}"
        # A schematic that became a subcircuit MOVES into lib/: its file in
        # sch/ is the same drawing, not a conflict, and is removed after
        # the save (project.moves_to; Anton, 2026-11-10). Save as under
        # another name is a copy: the original stays.
        moving = (base is not None and base.stem == sch_path.stem
                  and project.moves_to(base, True) is not None)
        conflict = project.drawing_name_conflict(sch_path,
                                                 exclude=[base] if moving else ())
        if conflict:
            QMessageBox.warning(self, "Subcircuit not saved", conflict)
            return
        if moving and not self._confirm_move(
                base, (), "lib", "A subcircuit lives in lib/: the schematic moves there."):
            return
        # The same builder and file as the export of a subcircuit
        # schematic (schematic.cli, makeCircuit), 2026-09-16.
        from .subcircuit import build_lib, lib_path_for
        lib_path = lib_path_for(sch_path, title, self._sch_type)
        self._save_to(sch_path)
        if self._dirty:                        # the save failed; nothing moved
            return
        moved = project.remove_drawing(base) if moving else []
        wrote = f"Wrote:\n  lib/{sch_path.name}"
        if lib_path is not None:               # a dialect whose block has a library file
            try:
                lib_text = build_lib(self._sch_type, comps, wires, title,
                                     self._doc_props.subcircuit_ports,
                                     self._doc_props.subcircuit_params,
                                     params_items=prms, libs=slibs,
                                     model_defs=mdefs)
                lib_path.write_text(lib_text, encoding="utf-8")
            except Exception as exc:
                QMessageBox.critical(self, "Subcircuit save failed", str(exc))
                return
            wrote += f"\n  lib/{lib_path.name}"
        note = "\n\nMoved into lib/; the old files are removed." if moved else ""
        QMessageBox.information(self, "Subcircuit saved", wrote + note)

    def _save_to(self, path: Path):
        self._doc_props.last_modified = _date.today().isoformat()
        self._sync_page_properties()
        self._scene.refresh_properties_text(self._doc_props)   # the date of THIS save
        data = self._scene.to_data()
        data.properties = self._doc_props
        try:
            data.save(path)
            self._current_path = path
            self._scene.file_path = path       # a Save As: the scene follows (2026-11-19)
            project.set_current(path)          # log tee + old-sidecar migration
            # Persist THIS panel's sidecars next to THIS file — never the
            # globally "current" one, so save-all loops cannot mix schematics.
            self._style.write(project.ini_path_for(path))
            self._scene.cache_dir = project.cache_path_for(path)
            # GC the render cache: entries no current label/table uses are
            # dropped, so edited-away definitions do not accumulate.
            from .latex_label import sweep_cache
            sweep_cache(self._scene.cache_dir)
            used = {c.symbol_name for c in data.components}
            if used:
                self._library.write_bundle(used, project.symbols_path_for(path))
            self._dirty = False
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))
            return
        self._set_dock_title(path.name)
        if self._main_win is not None:
            self._main_win.drawing_saved(path, saver=self)   # posters and other tabs on it follow

    def _sync_page_properties(self) -> None:
        """The stored page size is the border's, or "Drawing size" without
        one: a record of the fact, never a second source."""
        from .border_dialog import _units_per
        from .document_properties_dialog import page_name_of, DRAWING_SIZE
        border = self._border()
        if border is None:
            self._doc_props.page_size = DRAWING_SIZE
            self._doc_props.page_width_mm = self._doc_props.page_height_mm = 0.0
            return
        upm = _units_per()["mm"]
        w, h = border.rect().width() / upm, border.rect().height() / upm
        self._doc_props.page_size = page_name_of(w, h, (border.fixed_w, border.fixed_h),
                                                 self._style.BORDER_PRESETS)
        self._doc_props.page_width_mm, self._doc_props.page_height_mm = round(w, 1), round(h, 1)

    def _set_dock_title(self, title: str) -> None:
        """Set the enclosing canvas dock's title. The dock shows the schematic
        file name once there is one (consistent with the Instructions and Log
        panels); a new, unsaved schematic keeps its 'SLiCAP'/'NGspice' label."""
        p = self.parent()
        while p is not None:
            if isinstance(p, QDockWidget):
                p.setWindowTitle(title)
                break
            p = p.parent()

    def _ensure_saved(self) -> bool:
        if self._symbol_mode:
            if self._symbol_file is not None:
                return True
            self._on_save()
            return self._symbol_file is not None
        if self._current_path is not None:
            return True
        self._on_save()
        return self._current_path is not None

    # -- closable-panel protocol (dirty-check on close) -----------------------

    def panel_dirty(self) -> bool:
        return self._dirty

    def panel_name(self) -> str:
        if self._symbol_mode:
            return str(self._symbol_file) if self._symbol_file else "(unsaved symbol)"
        return str(self._current_path) if self._current_path else "(unsaved schematic)"

    def panel_save(self) -> bool:
        """Save the schematic. Return True if saved, False if the user
        cancelled the Save dialog."""
        self._on_save()
        return not self._dirty

    # -- misc dialogs ---------------------------------------------------------

    def _border(self):
        for item in self._scene.items():
            if isinstance(item, BorderItem):
                return item
        return None

    def _on_doc_properties(self):
        """Properties: title, author, project and the border, the export
        frame (see DocumentPropertiesDialog)."""
        from .document_properties_dialog import DocumentPropertiesDialog
        from .border_dialog import _units_per
        upm = _units_per()["mm"]
        border = self._border()
        border_mm = ((border.rect().width() / upm, border.rect().height() / upm)
                     if border is not None else None)
        fixed = (border.fixed_w, border.fixed_h) if border is not None else (True, True)
        dlg = DocumentPropertiesDialog(self._doc_props, self, border_mm=border_mm,
                                       is_poster=self._sch_type == 'poster',
                                       fixed=fixed, presets=self._style.BORDER_PRESETS,
                                       sch_type=self._sch_type)
        if dlg.exec():
            dlg.apply(self._doc_props)
            self._apply_border(dlg.border_mm())
            self._scene.refresh_properties_text(self._doc_props)

    def _apply_border(self, spec) -> None:
        """The border as chosen in the properties dialog: None removes it,
        (width_mm, height_mm, fixed_w, fixed_h) creates or resizes it
        (position kept)."""
        from .border_dialog import _units_per
        upm = _units_per()["mm"]
        border = self._border()
        if spec is None:
            if border is not None:
                self._scene._push_undo()
                self._scene.removeItem(border)
                self._scene.data_changed.emit()
            return
        w_mm, h_mm, fixed_w, fixed_h = spec
        w, h = round(w_mm * upm, 2), round(h_mm * upm, 2)
        self._scene._push_undo()
        if border is None:
            st = self._style
            border = BorderItem(0.0, 0.0, w, h, show_in_export=st.BORDER_SHOW_LINE,
                                fixed_w=fixed_w, fixed_h=fixed_h,
                                line_color=st.BORDER_LINE_COLOR.name(),
                                line_width=st.BORDER_LINE_WIDTH,
                                bg_color=st.BORDER_BG_COLOR.name(),
                                bg_alpha=st.BORDER_BG_ALPHA,
                                line_style=st.BORDER_LINE_STYLE)
            self._scene.addItem(border)
        else:
            border.setRect(0.0, 0.0, w, h)
            border.fixed_w, border.fixed_h = fixed_w, fixed_h
        self._scene.data_changed.emit()

    def refresh_op_annotations(self) -> None:
        """Load this circuit's most recent UNSTEPPED operating-point results
        (<stem>_op.raw, written by sl.op()) into the scene's op store and
        refresh the bias annotations.  NGspice schematics only; stepped op
        runs write *_op_sN.raw and are deliberately excluded."""
        if self._current_path is not None:
            # plots rewritten by the run, figures and snippets re-read from
            # the Design data
            self._scene.reload_links()
        if self._sch_type == "system":
            # the clock labels of a parameterised tree come from the most
            # recent run (SystemExtensionSpecs.md 10.4.9)
            self._scene.refresh_annotations()
        if self._sch_type != 'ngspice' or self._current_path is None:
            return
        if self._scene.load_op_raw(self._current_path):
            # Fresh results: live-update any open subcircuit views
            # borrowing this panel's run (order-independent descend).
            self._refresh_borrowing_children()

    def _on_preferences(self):
        from .preferences_dialog import PreferencesDialog
        # The dialog edits and persists THIS panel's style object.
        dlg = PreferencesDialog(self._style, self)
        if dlg.exec():
            self._style.apply_parser(dlg.result_parser())
            sidecar_owner = self._symbol_file if self._symbol_mode else self._current_path
            if sidecar_owner is not None:
                self._style.write(project.ini_path_for(sidecar_owner))
            # Rebuilding re-derives everything from the new style, including
            # the parameter-table/model sizes (natural size × scale pref).
            self._scene.from_data(self._scene.to_data(), self._library)
            self._dirty = True

    def _default_export_path(self, subdir: str, ext: str) -> str:
        if self._current_path is not None:
            return str(project.subdir_for(self._current_path, subdir)
                       / f"{self._current_path.stem}{ext}")
        return str(project.subdir(subdir) / f"schematic{ext}")

    # -- export ---------------------------------------------------------------

    def _on_export_svg(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export SVG", self._default_export_path("img", ".svg"), "SVG (*.svg);;All Files (*)")
        if not path:
            return
        p = Path(path)
        if p.suffix.lower() != ".svg":
            p = p.with_suffix(".svg")
        self.follow_drawings()       # a poster exports its drawings up to date
        from .export import export_svg
        title = self._doc_props.title or (self._current_path.stem if self._current_path else "schematic")
        try:
            # Export the LIVE scene: it carries the panel's style, its
            # render cache AND the op results — a rebuilt scene exported
            # with the default style and placeholder annotations
            # (Anton, 2026-07-12). The SVG builder emits item geometry
            # only, so selection state cannot leak into the output.
            export_svg(self._scene, p, title,
                       source=self._current_path.name if self._current_path else "")
        except Exception as exc:
            QMessageBox.critical(self, "Export SVG failed", str(exc))

    def _on_export_pdf(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export PDF", self._default_export_path("img", ".pdf"), "PDF (*.pdf);;All Files (*)")
        if not path:
            return
        p = Path(path)
        if p.suffix.lower() != ".pdf":
            p = p.with_suffix(".pdf")
        self.follow_drawings()       # a poster exports its drawings up to date
        from .export import export_pdf
        try:
            export_pdf(self._scene, p,
                       source=self._current_path.name if self._current_path else "",
                       title=self._doc_props.title or "")
        except Exception as exc:
            QMessageBox.critical(self, "Export PDF failed", str(exc))

    def _on_print(self):
        from .export import print_scene
        print_scene(self._scene, self)

    def _on_export_netlist(self):
        """File -> Export netlist: the netlist the headless export writes
        (cli.netlist_for, one builder), to a file of the user's choice.
        A circuit goes to cir/ (.slicap_cir for SLiCAP, .sp with the control
        section for NGspice); a subcircuit schematic gives its library,
        lib/<title>.slicap_lib or .spice_lib (Anton, 2026-10-10: the
        editor wrote a flat .sp of a subcircuit into cir/)."""
        if not self._ensure_saved():
            return
        from .cli import netlist_for
        from .netlist import NetlistError
        title = self._doc_props.title or self._current_path.stem
        try:
            result = netlist_for(self._current_path, self._scene, self._doc_props,
                                 title, program=False)
        except NetlistError as exc:
            QMessageBox.critical(self, "Netlist not generated",
                                 "The netlist was not generated:\n\n" + "\n".join(exc.errors))
            return
        if result is None:
            return
        text, default, label = result
        ext = default.suffix
        dialect = dialects.by_name(self._sch_type)
        if ext == ".sp":
            filt = _NET_FILTER_NGSPICE
        elif ext == dialect.lib_ext:
            filt = dialect.lib_filter() + ";;All Files (*)"
        else:
            filt = "%s %s (*%s);;All Files (*)" % (dialect.label, dialect.net_label, ext)
        path, _ = QFileDialog.getSaveFileName(
            self, "Export " + label.strip(), str(default), filt)
        if not path:
            return
        p = Path(path)
        if p.suffix.lower() != ext:
            p = p.with_suffix(ext)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        except Exception as exc:
            QMessageBox.critical(self, "Export failed", str(exc))

    # -- place actions --------------------------------------------------------

    def _on_place_border(self):
        from .border_dialog import BorderDialog
        from .border_item import BorderItem
        kwargs = {}
        for item in self._scene.items():
            if isinstance(item, BorderItem):
                kwargs = dict(width=item.rect().width(),
                              height=item.rect().height(),
                              show_in_export=item.show_in_export,
                              fixed_w=item.fixed_w, fixed_h=item.fixed_h,
                              line_color=item.line_color,
                              line_width=item.line_width,
                              bg_color=item.bg_color,
                              bg_alpha=item.bg_alpha,
                              line_style=item.line_style)
                break
        if not kwargs:                    # a new border: the style's look
            st = self._style
            kwargs = dict(show_in_export=st.BORDER_SHOW_LINE,
                          line_color=st.BORDER_LINE_COLOR.name(),
                          line_width=st.BORDER_LINE_WIDTH,
                          bg_color=st.BORDER_BG_COLOR.name(),
                          bg_alpha=st.BORDER_BG_ALPHA,
                          line_style=st.BORDER_LINE_STYLE)
        from .document_properties_dialog import border_formats
        dlg = BorderDialog(parent=self, formats=border_formats(self._style.BORDER_PRESETS),
                           **kwargs)
        if dlg.exec():
            self._scene.start_border_placement(dlg.border_properties())

    def _on_place_library(self):
        """Open the Add / Edit libraries editor for the schematic's one library
        block (create it if none)."""
        from .library_dialog import LibraryDialog
        block   = self._scene.library_block()
        entries = list(block.entries) if block else []
        show    = block.show_on_schematic if block else True
        dlg = LibraryDialog(entries=entries, sch_type=self._sch_type,
                            show=show, parent=self,
                            latex_scale=block.latex_scale if block else None,
                            default_scale=self._style.LATEX_SCALE)
        if dlg.exec():
            self._scene._push_undo()
            pos = self._view.mapToScene(20, 20)
            self._scene.apply_library_block(dlg.entries(),
                                            dlg.show_on_schematic(), pos,
                                            latex_scale=dlg.latex_scale())

    def _on_place_model_definition(self):
        from .model_dialog import ModelDialog
        from .model_item import ModelItem
        dlg = ModelDialog(style=self._style, parent=self, sch_type=self._sch_type)
        if not (dlg.exec() and dlg.model_name() and dlg.model_type()):
            return
        # Entering the name of an EXISTING model edits that definition in
        # place (the route back to a hidden one), like the library link.
        existing = next((i for i in self._scene.items()
                         if isinstance(i, ModelItem)
                         and i.model_name == dlg.model_name()), None)
        if existing is not None:
            self._scene._push_undo()
            existing.prepareGeometryChange()
            existing.model_type    = dlg.model_type()
            existing.simulator     = dlg.simulator()
            existing.params        = dlg.get_params()
            existing.preamble_path = dlg.preamble_path()
            existing.latex_scale   = dlg.latex_scale()
            existing.set_show(dlg.show_on_schematic())
            existing._load_renderer()
            existing.update()
        elif dlg.show_on_schematic():
            self._scene.start_model_placement(dlg.model_name(), dlg.model_type(),
                                              dlg.simulator(), dlg.get_params(),
                                              dlg.preamble_path(),
                                              latex_scale=dlg.latex_scale())
        else:
            self._scene._push_undo()
            self._scene.addItem(ModelItem(dlg.model_name(), dlg.model_type(),
                                          dlg.simulator(), dlg.get_params(),
                                          dlg.preamble_path(), show=False,
                                          latex_scale=dlg.latex_scale()))

    def adopt_symbol(self, name: str, svg_text: str):
        """Write a re-skinned subcircuit symbol (Change symbol…) into the
        project's lib folder, as Circuit → New subcircuit symbol… does,
        and load it into this schematic's library; returns the loaded
        Symbol."""
        from .symbol_library import symbol_path_in
        libdir = (project.subdir_for(self._current_path, "lib")
                  if self._current_path else project.subdir("lib"))
        libdir.mkdir(parents=True, exist_ok=True)
        path = symbol_path_in(libdir, name, self._sch_type)
        path.write_text(svg_text, encoding="utf-8")
        self._library.add_bundle(path)
        return self._library.symbol(name)

    def _on_place_subcircuit(self):
        from .place_subcircuit_dialog import PlaceSubcircuitDialog
        from .subcircuit import box_symbol_svg, reskin_symbol_svg
        dlg = PlaceSubcircuitDialog(self, sch_type=self._sch_type,
                                    library=self._library)
        if not dlg.exec():
            return
        defn     = dlg.subckt_def()
        from .subcircuit import ensure_in_project_lib
        libdir = (project.subdir_for(self._current_path, "lib")
                  if self._current_path else project.subdir("lib"))
        # a .lib browsed outside the project is COPIED in: the include and
        # the symbol are referenced relatively, so the project must hold them
        lib_path = ensure_in_project_lib(dlg.lib_path(), libdir)
        from .symbol_library import symbol_file_name
        svg_path = lib_path.with_name(symbol_file_name(defn.name, self._sch_type))
        source = dlg._reskin_source()
        if source is not None:
            # an existing symbol's artwork, re-skinned as this subcircuit
            svg_text = reskin_symbol_svg(self._library.symbol(source).g_xml,
                                         defn, dlg.mapping())
        else:
            svg_text = box_symbol_svg(defn, dlg.placement(),
                                      *dlg.extra_size())
        svg_path.write_text(svg_text, encoding="utf-8")
        self._library.add_bundle(svg_path)
        svg = self._library.svg_bytes(defn.name)
        if svg is None:
            QMessageBox.critical(self, "Place subcircuit", f"Could not load symbol for {defn.name}.")
            return
        if dialects.by_name(self._sch_type).lib_ext:
            self._ensure_library_include(lib_path)   # a library file to include
        self._scene.start_placement(defn.name, svg)

    def _ensure_library_include(self, lib_path, directive="lib"):
        """Ensure the schematic's library block references lib_path (a symbol was
        loaded from it), adding a *directive* entry ('.lib'; 'import' for the
        design file of a system diagram) if it is not already listed."""
        target_name = Path(lib_path).name
        block   = self._scene.library_block()
        entries = list(block.entries) if block else []
        for e in entries:
            f = e.get("file")
            if f and Path(f).name == target_name:
                return
        # Store a project-relative path ("lib/<file>") so the .include/.lib
        # travels with the project — ngspice/SLiCAP resolve it from the run dir.
        entries.append({"directive": directive, "file": f"lib/{target_name}", "corner": ""})
        self._scene._push_undo()
        self._scene.apply_library_block(
            entries, block.show_on_schematic if block else True,
            self._view.mapToScene(20, 20))

    def _on_place_image(self):
        from .image_dialog import ImageDialog
        dlg = ImageDialog(style=self._style, parent=self)
        if dlg.exec() and dlg.image_path():
            self._scene.start_image_placement(dlg.image_path(), dlg.image_width(), dlg.image_height(),
                                              size_scale=dlg.image_scale())

    def _on_place_figure(self):
        self._place_link("figure")

    def _place_link(self, kind: str):
        """Insert -> Figure from design data / Schematic / Poster: a
        drawing or figure of the project linked by name; its image follows
        every run and export."""
        from .image_dialog import ImageDialog
        dlg = ImageDialog(style=self._style, parent=self, link_kind=kind,
                          choices=self._scene.link_choices(kind))
        if dlg.exec() and dlg.link():
            self._scene.start_image_placement(dlg.image_path(), dlg.image_width(),
                                              dlg.image_height(), link=dlg.link(),
                                              size_scale=dlg.image_scale())

    def _on_place_snippet(self, files: bool = False):
        """Insert -> LaTeX from design data: a snippet OBJECT of the Design
        data by name, its text from the run manifest. Insert -> LaTeX
        snippet file (*files*): a snippet FILE of the project, its text from
        the file. Scale and colour are the item's own either way."""
        from .latex_fragment_dialog import LatexFragmentDialog
        from .latex_fragment_item import snippet_choices
        root = (project.root_for(self._current_path) if self._current_path
                else project.project_root())
        dlg = LatexFragmentDialog(style=self._style, parent=self,
                                  snippets=snippet_choices(root=root, files=files))
        if dlg.exec() and dlg.snippet():
            self._scene.start_latex_placement(dlg.latex_code(), dlg.preamble_path(),
                                              dlg.display_width(), dlg.display_height(),
                                              dlg.color(), snippet=dlg.snippet(),
                                              latex_scale=dlg.latex_scale())

    def _on_place_latex(self):
        from .latex_fragment_dialog import LatexFragmentDialog
        dlg = LatexFragmentDialog(style=self._style, parent=self)
        if dlg.exec() and dlg.svg_bytes():
            self._scene.start_latex_placement(dlg.latex_code(), dlg.preamble_path(),
                                              dlg.display_width(), dlg.display_height(),
                                              dlg.color(), latex_scale=dlg.latex_scale())

    def _on_place_parameters(self):
        # ONE parameter table per schematic (Anton, 2026-07-12): the menu
        # always opens THE table, prefilled — visible or hidden — so a hidden
        # table stays reachable.
        from .parameter_dialog import ParameterDialog
        from .parameter_item import ParameterItem
        existing = next((i for i in self._scene.items()
                         if isinstance(i, ParameterItem)), None)
        dlg = ParameterDialog(
            params=existing.params if existing else None,
            preamble_path=existing.preamble_path if existing else "",
            show=existing.show_on_schematic if existing else True,
            edit_mode=existing is not None,
            style=self._style, parent=self,
            latex_scale=existing.latex_scale if existing else None,
            dialect=self._sch_type)
        if not dlg.exec():
            return
        if existing is not None:
            self._scene._push_undo()
            existing.prepareGeometryChange()
            existing.params        = dlg.get_params()
            existing.preamble_path = dlg.preamble_path()
            existing.latex_scale   = dlg.latex_scale()
            existing.set_show(dlg.show_on_schematic())
            existing._load_renderer()
            existing.update()
        elif dlg.show_on_schematic():
            self._scene.start_parameter_placement(dlg.get_params(),
                                                  dlg.preamble_path(),
                                                  latex_scale=dlg.latex_scale())
        else:
            # hidden: nothing to position — add directly (netlisted, not
            # drawn); re-showing later runs through this same dialog
            self._scene._push_undo()
            self._scene.addItem(ParameterItem(dlg.get_params(),
                                              dlg.preamble_path(), show=False,
                                              latex_scale=dlg.latex_scale()))

    def _analysis_candidates(self) -> dict:
        """Candidate reference lists for the .source/.detector/.lgref dialog,
        taken from the **expanded** circuit — loop-gain references such as
        ``E_O1`` only exist after model expansion (``cir.controlled``).
        Returns empty lists when the schematic cannot be built (yet); the
        dialog then falls back to free typing."""
        if self._current_path is None or self._sch_type != 'slicap':
            return {}
        self._status("Parsing circuit…")
        try:
            from SLiCAP.SLiCAPshell import makeCircuit
            cir = makeCircuit(str(self._current_path))
            dep = [str(d) for d in cir.depVars()]
            return dict(
                sources=sorted(cir.indepVars),
                det_v_refs=sorted(d[2:] for d in dep if d.startswith("V_")),
                det_i_refs=sorted(d[2:] for d in dep if d.startswith("I_")),
                lgrefs=sorted(cir.controlled),
            )
        except (Exception, SystemExit):
            return {}
        finally:
            self._status("")

    def _on_place_analysis(self):
        from .analysis_dialog import AnalysisDialog
        from .analysis_item import AnalysisItem
        # Add / Edit (Anton, 2026-07-11): when the block is already defined
        # the dialog shows its values and edits in place — also the only
        # route to a HIDDEN block, which cannot be double-clicked.
        existing = next((i for i in self._scene.items()
                         if isinstance(i, AnalysisItem)), None)
        if existing is not None:
            dlg = AnalysisDialog(parent=self,
                                 source=existing.source,
                                 detector=existing.detector,
                                 lgref=existing.lgref,
                                 show=existing.show_on_schematic,
                                 latex_scale=existing.latex_scale,
                                 default_scale=self._style.LATEX_SCALE,
                                 **self._analysis_candidates())
            if dlg.exec():
                self._scene._push_undo()
                existing.source   = dlg.get_source()
                existing.detector = dlg.get_detector()
                existing.lgref    = dlg.get_lgref()
                existing.latex_scale = dlg.latex_scale()
                existing.set_show(dlg.show_on_schematic())
                existing.update_text()
            return
        dlg = AnalysisDialog(parent=self, default_scale=self._style.LATEX_SCALE,
                             **self._analysis_candidates())
        if dlg.exec():
            if dlg.show_on_schematic():
                self._scene.start_analysis_placement(
                    dlg.get_source(), dlg.get_detector(), dlg.get_lgref(),
                    latex_scale=dlg.latex_scale())
            else:
                # hidden: nothing to position — add directly (netlisted,
                # not drawn); re-showing later keeps the stored position
                self._scene._push_undo()
                self._scene.addItem(AnalysisItem(
                    dlg.get_source(), dlg.get_detector(), dlg.get_lgref(),
                    show=False, latex_scale=dlg.latex_scale()))

    def _on_place_text(self):
        from .text_dialog import TextDialog
        dlg = TextDialog(style=self._style, parent=self)
        if dlg.exec():
            self._scene.start_text_placement(dlg.text(), dlg.properties())

    def _on_place_properties(self):
        """Document -> Document properties: ONE block per drawing, as the
        parameter table (2026-07-12): the menu opens THE block, prefilled,
        and creates it when there is none. Its text is derived from the
        document properties through a template (Anton, 2026-10-09)."""
        from .text_dialog import TextDialog
        from .schematic_data import PROPERTIES_TEMPLATE, render_properties
        existing = self._scene.properties_block()
        dlg = TextDialog(existing.template if existing else PROPERTIES_TEMPLATE,
                         style=self._style, parent=self, template=True,
                         **(existing.own_properties() if existing else {}))
        if not dlg.exec():
            return
        template = dlg.text().strip() or PROPERTIES_TEMPLATE
        if existing is not None:
            self._scene._push_undo()
            existing.template = template
            existing.set_properties(**dlg.properties())
            self._scene.refresh_properties_text(self._doc_props)
        else:
            self._scene.document_properties = self._doc_props
            self._scene.start_text_placement(
                render_properties(template, self._doc_props), dlg.properties(),
                template=template)

    def _on_place_hyperlink(self):
        from .hyperlink_dialog import HyperlinkDialog
        dlg = HyperlinkDialog(style=self._style, parent=self)
        if dlg.exec():
            self._scene.start_hyperlink_placement(dlg.url(), dlg.label())

    def _on_place_label(self):
        from .wire_item import WireItem
        wires = [i for i in self._scene.selectedItems() if isinstance(i, WireItem)]
        if wires:
            self._scene._open_net_label(wires[0])

    def _on_place_component(self, pre_select: str | None = None):
        """Circuit -> Symbol...: pick a symbol and start placing it; every
        click places one instance. When the user ends the placement with
        Escape, the scene reports the symbol name through placing_cancelled
        and _on_placement_cancelled offers it again. The loop keeps no state
        here: the scene owns the name of the symbol being placed."""
        if self._sch_type == dialects.SYSTEM.name:
            from . import system_dialect
            system_dialect.on_place_block(self, pre_select=pre_select or None)
            return
        from .place_symbol_dialog import PlaceSymbolDialog
        dlg = PlaceSymbolDialog(self._library, self, pre_select=pre_select or None)
        if dlg.exec() and dlg.selected_name():
            name = dlg.selected_name()
            svg = self._library.svg_bytes(name)
            if svg is not None:
                self._scene.start_placement(name, svg)

    def _on_placement_cancelled(self, name: str):
        """The user ended a placement (Escape). A component placement comes
        with its symbol name: offer it again. Other placements pass '', and
        a placement superseded by another tool is reported as placing_ended,
        not here, so no dialog appears for those.
        (2026-09-26: replaces a connect/disconnect per placement, in which
        the cancel inside start_placement reopened the dialog and nested a
        second placement in the first; a deferred mode check in this
        handler was tried the same day and REVERTED as a patch at the
        wrong level.)"""
        if name:
            self._on_place_component(pre_select=name)

    # -- tools ----------------------------------------------------------------

    def _on_rename_components(self):
        from .tools import rename_left_right_top_bottom
        self._scene._push_undo()
        n = rename_left_right_top_bottom(self._scene)
        if n == 0:
            self._scene._undo_stack.pop()
        msg = f"{n} component{'s' if n != 1 else ''} renamed." if n else "All components already numbered correctly."
        QMessageBox.information(self, "Rename Components", msg)

    def _on_reload_symbols(self):
        from .component_item import ComponentItem
        selected = [i for i in self._scene.selectedItems() if isinstance(i, ComponentItem)]
        if not selected:
            QMessageBox.information(self, "Load symbols from library", "Select one or more symbols first.")
            return
        names = sorted({i.symbol_name for i in selected})
        if QMessageBox.warning(self, "Load symbols from library",
                               f"Replace {', '.join(names)} with the library version?  Wire connections may break.",
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        # NO_BUNDLE, not None: None would re-overlay this schematic's own
        # frozen bundle, so the "fresh" library carried the same stale symbol
        # the user is replacing and the reload silently changed nothing
        # (Anton, 2026-08-05).
        from .symbol_library import NO_BUNDLE
        fresh   = self._make_library(NO_BUNDLE)
        updated = self._library.update_symbols(fresh, names)
        if updated:
            for item in self._scene.items():
                if isinstance(item, ComponentItem) and item.symbol_name in updated:
                    sym = self._library.symbol(item.symbol_name)
                    if sym is not None:
                        item.reload_symbol(sym)
            self._scene._sync_junctions()
            self._dirty = True
        missing = [n for n in names if n not in updated]
        if missing:
            QMessageBox.warning(self, "Load symbols from library", f"Not found in library:\n\n    {', '.join(missing)}")

    def _on_import_symbols(self):
        """Tools -> Import symbols from file...: user-drawn symbols into the
        project lib/ under this schematic type's extension (2026-09-25)."""
        from .import_symbols_dialog import ImportSymbolsDialog
        libdir = (project.subdir_for(self._current_path, "lib")
                  if self._current_path else project.subdir("lib"))
        dlg = ImportSymbolsDialog(self, self._sch_type, self._library, libdir)
        if dlg.exec() and dlg.imported:
            self._build_library()
            # The menu bar names this menu after the dialect
            # (_build_circuit_menu), so the message does too. A hard-coded
            # Place menu outlived the menu rename of 2026-10-21 (REPLACED
            # 2026-11-22).
            d = dialects.by_name(self._sch_type)
            QMessageBox.information(
                self, "Import symbols",
                "Imported into lib/:\n  " + "\n  ".join(p.name for p in dlg.imported)
                + "\n\nThe symbols are in %s > Symbol… of every %s schematic "
                  "of this project." % (d.menu_title, d.label))

    def _on_update_symbols_from_library(self):
        from .component_item import ComponentItem
        if QMessageBox.warning(self, "Update symbols from library",
                               "Reload all symbols from the system library?  Wire connections may break.",
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        from .symbol_library import NO_BUNDLE
        self._build_library(NO_BUNDLE)
        for item in self._scene.items():
            if isinstance(item, ComponentItem):
                sym = self._library.symbol(item.symbol_name)
                if sym is not None:
                    item.reload_symbol(sym)
        self._scene._sync_junctions()
        cache = (project.symbols_path_for(self._current_path)
                 if self._current_path else None)
        if cache is not None and cache.is_file():
            cache.unlink()
        self._dirty = True
        QMessageBox.information(self, "Update symbols from library", "All symbols reloaded. Save to persist.")

    # -- instruction actions --------------------------------------------------

    def _schematic_relpath(self) -> str:
        """This schematic, relative to its project root - how an instruction
        file refers to it."""
        # POSIX form: the path is written into a Python string literal of
        # the instruction file, where a Windows backslash is an escape
        # ("sch\Test.slicap_sch" -> SyntaxWarning, "\n…" worse; 2026-09-25)
        return Path(os.path.relpath(str(self._current_path),
                                    project.root_for(self._current_path))).as_posix()

    def _on_slicap_create_circuit(self):
        """Instruction -> Create circuit object: append
        ``<name> = sl.makeCircuit("<this schematic>")`` to the instruction
        file.

        Creating the circuit object is DECOUPLED from creating an instruction
        (Anton, 2026-08-16): the file - not whichever tab is active - decides
        which circuit objects exist. A name already in use is never rebound
        silently, and the line is APPENDED, so instructions already in the
        file keep their meaning.
        """
        from PySide6.QtWidgets import QInputDialog
        from .instr_file import circuit_objects, bound_names, ensure_header, quoted
        if self._current_path is None or self._main_win is None:
            return
        editor = self._main_win._instr_editor
        text = editor.text()
        relpath = self._schematic_relpath()
        existing = circuit_objects(text)

        same = [c["name"] for c in existing if c["path"] == relpath]
        if same:
            if QMessageBox.question(
                    self, "Circuit object",
                    "This schematic already has a circuit object: "
                    "{0}.\n\nCreate a SECOND one under a different name?"
                    .format(", ".join(same)),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return

        default = re.sub(r"\W", "_", Path(self._current_path).stem)
        if not default or default[0].isdigit():
            default = "cir_" + default
        # every name the file binds, imports and nested blocks included, in
        # the text as it will be with the header: "sl" is taken on an empty
        # file too. REPLACED 2026-11-22: assigned_names() counted the plain
        # top-level assignments only.
        taken = bound_names(ensure_header(text))
        name = default
        n = 2
        while name in taken:
            name, n = f"{default}{n}", n + 1

        name, ok = QInputDialog.getText(
            self, "Create circuit object",
            "Variable name for the circuit object of\n{0}:".format(relpath),
            text=name)
        if not ok:
            return
        name = name.strip()
        if not name.isidentifier():
            QMessageBox.warning(self, "Create circuit object",
                                f"'{name}' is not a valid Python name.")
            return
        if name in taken:
            owner = next((c for c in existing if c["name"] == name), None)
            if owner is None:
                QMessageBox.warning(
                    self, "Name in use",
                    f"'{name}' is already used in the instruction file for "
                    "something else. Choose another name.")
                return
            if QMessageBox.warning(
                    self, "Name in use",
                    "'{0}' is now the circuit of\n    {1}\n\nRe-using it "
                    "for\n    {2}\nrebinds the name: instructions added "
                    "AFTER this point will use the new circuit, those above "
                    "keep the old one.\n\nContinue?".format(
                        name, owner["path"], relpath),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return

        editor.insert_snippet(f"{name} = sl.makeCircuit({quoted(relpath)})")
        editor.show()
        editor.raise_()
        self._status(f"Circuit object '{name}' added to the instruction file.")

    def _save_before_instruction(self) -> bool:
        """The instruction dialogs netlist the schematic FILE, not the
        drawing: an unsaved edit is not in what they offer (Anton,
        2026-11-04: parameters deleted on the canvas were still listed).
        Same rule as Run's "Unsaved schematic changes" warning. Returns
        False when the user cancels."""
        if not self._dirty or self._symbol_mode:
            return True
        box = QMessageBox(QMessageBox.Icon.Warning,
                          "Unsaved schematic changes",
                          "This schematic has unsaved changes. The "
                          "instruction dialog reads the file on disk, so "
                          "it would show the outdated circuit.\n\n"
                          "Save it and continue?",
                          parent=self)
        b_save = box.addButton("Save && continue",
                               QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(b_save)
        box.exec()
        if box.clickedButton() is not b_save:
            return False
        return self.panel_save()

    def _circuit_data(self, path: str) -> dict:
        """``circuit_data`` of the schematic *path* (project-relative)."""
        return circuit_data(project.root_for(self._current_path), path)

    def _on_slicap_add_instruction(self):
        """Compose an instruction for a circuit object of THIS schematic.

        The GUI only ever authors for the ACTIVE schematic (Anton,
        2026-08-16): the circuit it addresses is built from the drawing in
        front of you, so what the dialog offers and what the call references
        can never belong to different circuits.  The rest of the instruction
        file is read for NAME CONFLICTS only - never to address or modify
        instructions of another schematic.  The file itself stays
        project-level and multi-schematic; hand-editing is unrestricted.
        """
        from .instr_file import circuit_objects
        if self._current_path is None or self._main_win is None:
            return
        if not self._save_before_instruction():
            return
        existing = self._main_win._instr_editor.text()
        relpath = self._schematic_relpath()
        mine = [c for c in circuit_objects(existing) if c["path"] == relpath]
        if not mine:
            QMessageBox.information(
                self, "SLiCAP instruction",
                "This schematic has no circuit object yet.\n\n"
                "Use  Instruction -> Create circuit object…  first: an "
                "instruction is always composed for a circuit object of the "
                "schematic you are editing.")
            return

        self._status("Parsing circuit…")
        try:
            data = self._circuit_data(relpath)
        except (Exception, SystemExit) as exc:
            self._status("")
            QMessageBox.critical(
                self, "SLiCAP instruction",
                "The circuit could not be built from the schematic:\n\n"
                f"{exc}\n\nFix the schematic (or its netlist) and try again.")
            return
        self._status("")

        import SLiCAP.SLiCAPconfigure as ini
        from .slicap_analysis_dialog import SLiCAPAnalysisDialog
        dlg = SLiCAPAnalysisDialog(cir_var=mine[0]["name"],
                                   sources=data["sources"],
                                   detectors=data["detectors"],
                                   lgrefs=data["lgrefs"],
                                   par_defs=data["par_defs"],
                                   undefined_params=data["undefined_params"],
                                   existing_text=existing, parent=self,
                                   circuits=mine,
                                   csv_dir=os.path.join(os.getcwd(), ini.csv_path))
        if dlg.exec() and self._main_win:
            self._main_win._instr_editor.put_dialog_result(dlg, self)

    def _on_ngspice_create_netlist(self):
        """Instruction -> Create netlist: append
        ``sl.makeCircuit("<this schematic>")`` to the instruction file.

        The NGspice counterpart of "Create circuit object" (Anton,
        2026-11-07): an NGspice schematic has no circuit object, its
        netlist step is this line, which writes cir/<name>.spice_cir. The
        instructions name the circuit by its stem and run that file. As
        with the circuit object, the line is APPENDED, and the file - not
        the active tab - decides which netlists the run makes.
        """
        from .instr_file import netlist_calls, quoted
        if self._current_path is None or self._main_win is None:
            return
        editor = self._main_win._instr_editor
        relpath = self._schematic_relpath()
        if relpath in netlist_calls(editor.text()):
            QMessageBox.information(
                self, "Create netlist",
                "The instruction file already creates the netlist of\n"
                f"    {relpath}")
            return
        editor.insert_snippet(f"sl.makeCircuit({quoted(relpath)})")
        editor.show()
        editor.raise_()
        self._status("Netlist step added to the instruction file.")

    def _require_ngspice_netlist(self, what: str) -> bool:
        """True when the instruction file creates this schematic's netlist
        (its ``sl.makeCircuit("sch/<name>.spice_sch")`` line); else explain
        and return False. An NGspice instruction runs cir/<name>.spice_cir
        as it is, so the file must make it first - the counterpart of the
        SLiCAP dialog's circuit-object requirement (Anton, 2026-11-07).
        The instruction FILE is checked, not the disk: a .spice_cir left by
        an earlier session is not a netlist step of this file."""
        from .instr_file import netlist_calls
        if self._main_win is None:
            return False
        relpath = self._schematic_relpath()
        if relpath in netlist_calls(self._main_win._instr_editor.text()):
            return True
        QMessageBox.information(
            self, what,
            "Create the netlist first.\n\nThe instruction file has no\n"
            f'    sl.makeCircuit("{relpath}")\n'
            "line yet. Add it with Instruction -> Create netlist…, then "
            "add the instruction.")
        return False

    def _on_ngspice_add_instruction(self):
        if not self._current_path:
            return
        if not _check_ngspice(self):
            return
        if not self._save_before_instruction():
            return
        if not self._require_ngspice_netlist("NGspice instruction"):
            return
        cir_stem = self._current_path.stem
        self._status("Building netlist…")
        err = None
        netlist_text = None
        try:
            from SLiCAP.SLiCAPngspice import (make_netlist, _get_output_vars,
                                              _get_param_names,
                                              _indep_source_refs)
            cir_path = make_netlist(self._current_path.name)
            if cir_path is None:
                err = "netlist generation failed (see the log panel)"
            else:
                netlist_text = cir_path.read_text(encoding="utf-8")
        except (Exception, SystemExit) as exc:
            err = str(exc) or exc.__class__.__name__
        finally:
            self._status("")
        if netlist_text is None:
            QMessageBox.critical(
                self, "NGspice instruction",
                "The netlist could not be generated from the schematic:\n\n"
                f"{err}\n\nFix the schematic and try again.")
            return
        output_vars = _get_output_vars(netlist_text)
        from SLiCAP.SLiCAPngspice import _get_noise_vars
        noise_vars  = _get_noise_vars(netlist_text, contributions=True)
        from SLiCAP.SLiCAPngspice import _get_param_defs
        import SLiCAP.SLiCAPconfigure as ini
        param_defs  = _get_param_defs(netlist_text)
        # every parameter the netlist needs, defined or not (2026-11-07)
        param_names = _get_param_names(netlist_text)
        sources     = _indep_source_refs(cir_stem)
        existing = self._main_win._instr_editor.text() if self._main_win else ""
        # Non-modal so the window can be moved freely: an application-modal
        # dialog with a transient parent is rendered as an *attached* (centered,
        # unmovable) sheet under GNOME/Mutter. Kept referenced while open; the
        # snippet is inserted when the user accepts (Anton, 2026-07-16).
        prev = getattr(self, "_ngspice_instr_dlg", None)
        if prev is not None and prev.isVisible():
            prev.raise_()
            prev.activateWindow()
            return
        from .ngspice_analysis_dialog import NGspiceAnalysisDialog
        dlg = NGspiceAnalysisDialog(cir_stem, output_vars=output_vars,
                                    noise_vars=noise_vars,
                                    param_names=param_names,
                                    existing_text=existing, sources=sources,
                                    parent=self, param_defs=param_defs,
                                    csv_dir=os.path.join(os.getcwd(), ini.csv_path))
        dlg.setModal(False)

        def _accept():
            # checked against the file as it is NOW: the dialog is non-modal
            if self._main_win:
                self._main_win._instr_editor.put_dialog_result(dlg, self)

        dlg.accepted.connect(_accept)
        dlg.finished.connect(lambda *_: setattr(self, "_ngspice_instr_dlg", None))
        self._ngspice_instr_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_ngspice_add_control(self):
        """Create / edit an NGspice control-section instruction (raw mode,
        item 5). The dialog only picks a control-section text file; the
        run uses the netlist the instruction file's makeCircuit line
        writes, so that line must exist (Anton, 2026-11-07)."""
        if not self._current_path or not self._main_win:
            return
        if not self._require_ngspice_netlist("NGspice control section"):
            return
        import SLiCAP.SLiCAPconfigure as ini
        from .ngspice_control_dialog import NGspiceControlDialog
        # parent=None keeps the modal picker freely movable (a parented modal is
        # a frozen, centered sheet under GNOME/Mutter — Anton, 2026-07-16).
        dlg = NGspiceControlDialog(self._current_path.stem,
                                   control_dir=os.path.join(os.getcwd(),
                                                            ini.txt_path),
                                   parent=None)
        if dlg.exec():
            snippet = dlg.generated_snippet()
            if snippet:
                self._main_win._instr_editor.insert_snippet(snippet)

    def _status(self, msg: str):
        if self._main_win:
            if msg:
                self._main_win.statusBar().showMessage(msg)
            else:
                self._main_win.statusBar().clearMessage()

    # -- subschematic descent -------------------------------------------------

    def open_subschematic(self, path: Path, from_item=None):
        path = Path(path)
        if not path.is_file():
            QMessageBox.warning(self, "Descend into subcircuit", f"Schematic not found:\n{path}")
            return
        if self._main_win is not None:
            child = self._main_win.load_file(path)
        else:
            win = MainWindow()
            child = win.load_file(path)
            win.show()
        if child is not None and from_item is not None:
            # Remember WHO this view borrows from — also when the parent has
            # no op results yet, so a run done AFTER descending live-updates
            # the open view (order must not matter, Anton 2026-08-05).
            child._op_source = (self, from_item.instance_id)
            self._hand_down_op_context(child, from_item.instance_id, path)

    def _hand_down_op_context(self, child, instance_id: str,
                              sch_path: Path) -> None:
        """Give the descended-into panel the parent run's op values for THIS
        instance (definition/instance rule, Anton 2026-08-05: one editable
        view per subcircuit; the annotation context follows the instance the
        user descended from — the last descent wins).

        On any failure — parent has no results, the library cannot be
        parsed, the instance is absent from the netlist the run used — a
        previously BORROWED context on the child is cleared (its values
        belonged to another situation; blank is honest, wrong is not).  A
        child's OWN run results (op_prefix is None) are left alone."""
        from .subcircuit import parse_subckt, instance_port_map
        parent = self._scene
        cs = child._scene

        def _fail(reason=None):
            if reason:
                print(f"Note: no operating-point context for "
                      f"{instance_id}: {reason}")
            if cs is not None and cs.op_prefix:
                cs.adopt_op_context(None, None, None, None)

        if not parent.op_results:
            return _fail()
        lib_ext = dialects.of_path(sch_path).lib_ext
        if lib_ext is None:             # no library, no netlist, no operating point
            return _fail()
        lib_path = sch_path.with_suffix(lib_ext)
        if not lib_path.is_file():      # legacy layout: schematic in sch/
            lib_path = project.subdir_for(sch_path, "lib") / (sch_path.stem
                                                              + lib_ext)
        try:
            defn = parse_subckt(lib_path)
            lib_text = Path(lib_path).read_text(encoding="utf-8",
                                                errors="replace")
        except Exception as exc:
            return _fail(exc)
        port_nets = instance_port_map(parent.op_netlist, parent.op_prefix,
                                      parent.op_port_nets, instance_id,
                                      defn.ports)
        if port_nets is None:
            return _fail("instance not found in the netlist the op run "
                         "used (re-run the analysis).")
        inst = instance_id.lower()
        prefix = f"{parent.op_prefix}.{inst}" if parent.op_prefix else inst
        cs.adopt_op_context(parent.op_results, lib_text, prefix, port_nets)
        child._set_dock_title(f"{sch_path.name} ({instance_id})")

    def _refresh_borrowing_children(self, _seen=None) -> None:
        """Live-update every open subcircuit view that borrows THIS panel's
        op run (called after fresh results are installed).  Cascades one
        level per borrowed hop so nested descents refresh too; the *seen*
        set is a cycle guard (hierarchy loop detection is still planned)."""
        if self._main_win is None:
            return
        seen = _seen if _seen is not None else set()
        if id(self) in seen:
            return
        seen.add(id(self))
        for dock in list(self._main_win._canvas_docks):
            try:
                child = dock.widget()
                src = getattr(child, "_op_source", None)
                if not src or src[0] is not self:
                    continue
                if child._current_path is None:
                    continue
                self._hand_down_op_context(child, src[1],
                                           child._current_path)
                child._refresh_borrowing_children(seen)
            except RuntimeError:
                continue    # dock/panel already deleted on the C++ side


# ---------------------------------------------------------------------------
# MainWindow — outer shell with shared instruction / log panels
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    """Outer application window.

    Hosts any number of CanvasPanel dock widgets (one per schematic) in the
    top dock area, plus a single shared InstrEditor and LogPanel at the bottom.
    Each CanvasPanel carries its own embedded menu bar."""

    def __init__(self, config: str | None = None, file: str | None = None,
                 schematic_only: bool = False):
        super().__init__()
        self.setWindowTitle("Structured Electronic Design Environment")
        self.resize(1400, 900)
        self._canvas_docks: list[QDockWidget] = []
        # Follow keyboard focus into a schematic panel: its file becomes the
        # current context (per-file style config, sidecars, log tee).
        self._context_panel = None
        from PySide6.QtWidgets import QApplication
        _app = QApplication.instance()
        if _app is not None:
            _app.focusChanged.connect(self._on_focus_changed)
        self._schematic_only = schematic_only
        # Session capture mode. Governs the symbol library used for new
        # schematics AND which schematic type may be created/opened:
        #   'basic'  → SLiCAP, basic symbols only  (NGspice disabled)
        #   'slicap' → SLiCAP, full libraries      (NGspice disabled)
        #   'ngspice'→ NGspice symbols             (SLiCAP disabled)
        #   None     → both types allowed (full NumSymCAD environment)
        self._config = config

        # "Rendering n LaTeX labels" while the background renders run, for
        # every open schematic (latex_background; Anton, 2026-11-20).
        from .latex_background import relay
        self._latex_status = QLabel()
        self._latex_status.setVisible(False)
        self.statusBar().addPermanentWidget(self._latex_status)
        relay().pending.connect(self._on_latex_pending)

        # Shared simulation actions
        self._act_run = QAction("▶ Run", self)
        self._act_run.setShortcut(QKeySequence("F5"))
        self._act_run.triggered.connect(self._on_instr_run)

        self._act_stop = QAction("■ Stop", self)
        self._act_stop.setShortcut(QKeySequence("F6"))
        self._act_stop.setEnabled(False)
        self._act_stop.triggered.connect(self._on_instr_stop)

        self._run_start: float = 0.0
        self._instr_editor = None
        self._log_panel = None
        self._project_panel = None
        self._design_panel = None
        # Allow nested dock splits (rows inside a column etc.) — without
        # this, Qt cannot re-create arrangements like "panels below the
        # schematics" by dragging (Anton live finding, 2026-07-11).
        self.setDockNestingEnabled(True)
        # Corner policy is static and must hold in the WELCOME state too
        # (Anton live findings): the side areas own their corners so BOTH
        # side panels are full height — left for the Project panel, right
        # for the Design data panel (otherwise the canvas claims the
        # top-right corner when the first schematic opens and the Design
        # data pane gets squeezed below it).
        self.setCorner(Qt.Corner.TopLeftCorner,
                       Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.BottomLeftCorner,
                       Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.TopRightCorner,
                       Qt.DockWidgetArea.RightDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner,
                       Qt.DockWidgetArea.RightDockWidgetArea)
        # Startup dock arrangement, captured once the default layout has
        # settled; View → "Reset panel layout" restores it.
        self._default_layout = None

        if not self._schematic_only:
            # Shared bottom panels
            from .log_panel import LogPanel
            from .instr_editor import InstrEditor

            self._instr_editor = InstrEditor(self)
            self._instr_editor.setObjectName("instr_editor_panel")
            self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self._instr_editor)

            self._log_panel = LogPanel(self)
            self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self._log_panel)
            self.splitDockWidget(self._instr_editor, self._log_panel, Qt.Orientation.Horizontal)

            # Project panel: left, full height (see _apply_default_dock_sizes
            # corner assignment); hidden until a project is opened.
            from .project_panel import ProjectPanel
            self._project_panel = ProjectPanel(self)
            self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._project_panel)
            self._project_panel.hide()
            self._project_panel.configure_requested.connect(
                self._on_preferences)
            self._project_panel.reload_settings_requested.connect(
                self._reload_ini_forced)

            # Design data panel: right dock mirroring the project panel.
            # VISIBILITY is the user's (View menu); the CONTENT stays empty
            # until a run makes variables available (Anton, 2026-07-11) —
            # the panel is never shown or hidden programmatically.
            from .design_data_panel import DesignDataPanel
            self._design_panel = DesignDataPanel(self)
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                               self._design_panel)
            # Target width for the Design-data (variable) panel: 1.5x its
            # narrow natural width, established once at first show and then
            # RESTORED when a schematic opens (else the canvas squeezes it —
            # Anton, 2026-07-16). Mirrors the project-panel keep/restore.
            self._design_panel_w = None
            self._design_panel.configure_requested.connect(
                self._on_preferences)
            # A run's variables become available when the MANIFEST is
            # written — the runner process itself may stay alive for as
            # long as its show=True figures are open.
            self._design_panel.manifest_updated.connect(
                self._on_manifest_updated)

            self._instr_editor.run_requested.connect(self._on_instr_run)
            self._instr_editor.stop_requested.connect(self._on_instr_stop)

            # Closing the Instructions or Log dock prompts to save its content,
            # then hides it (both are singletons — created once, reopenable).
            self._install_panel_close(self._instr_editor)
            self._install_panel_close(self._log_panel)

        from .run_instr import InstrRunner
        self._instr_runner = InstrRunner(self)
        if not self._schematic_only:
            self._instr_runner.line_ready.connect(self._log_panel.append_line)
        self._instr_runner.finished.connect(self._on_instr_finished)

        # Build the main window menu bar first; some platforms require the
        # menu subsystem to be initialised for embedded QMenuBar widgets to
        # render correctly.
        self._build_menu()
        # Schematic-only mode differs from the full GUI only in the absence of
        # the Instruction/Log docks and a disabled Instruction menu; the startup
        # path (welcome screen, canvas hosted in a dock) is otherwise identical.
        self._show_welcome()
        # A canvas is shown only when a file is given. `config` selects the
        # capture mode (symbol set + permitted type); the user creates or opens
        # a schematic via the File menu, which honours that mode.
        if file is not None:
            self.load_file(Path(file))
        # The application owns the display theme: with the preference on
        # "system" the desktop's scheme arrives from Qt AFTER the first canvas
        # exists (Ubuntu, 2026-09-27: white background under a dark grid), and
        # it may change while SLiCAP runs. Every change refreshes the canvases.
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None:
            app.styleHints().colorSchemeChanged.connect(lambda _scheme: self.apply_theme())

    def showEvent(self, event):
        super().showEvent(event)
        # Widen the Design-data panel to 1.5x once, after the first layout
        # pass has given it its natural width (Anton, 2026-07-16).
        if not getattr(self, "_design_w_done", False):
            self._design_w_done = True
            QTimer.singleShot(
                0, lambda: self._ensure_design_panel_width(widen=True))

    def _ensure_design_panel_width(self, widen: bool = False) -> None:
        dp = getattr(self, "_design_panel", None)
        if dp is None or not dp.isVisible():
            return
        if widen and self._design_panel_w is None:
            self._design_panel_w = max(int(dp.width() * 1.5), 260)
        if self._design_panel_w:
            self.resizeDocks([dp], [self._design_panel_w],
                             Qt.Orientation.Horizontal)

    def _allows_type(self, sch_type: str) -> bool:
        """Whether the session capture mode permits *sch_type* (a dialect
        name) and the dialect is available in this installation."""
        if not dialects.by_name(sch_type).available():
            return False
        if self._config in ('basic', 'slicap'):
            return sch_type == 'slicap'
        if self._config == 'ngspice':
            return sch_type == 'ngspice'
        return True                        # None → every dialect allowed

    def _open_filter(self) -> str:
        """File-open dialog filter, constrained to the session capture mode."""
        return _file_filter(*[d for d in dialects.DIALECTS
                              if self._allows_type(d.name)])

    def _build_menu(self):
        bar = self.menuBar()
        # Prefer an embedded menu bar rather than the desktop-native menu
        # integration so the menu appears inside the window on GNOME/Ubuntu.
        try:
            bar.setNativeMenuBar(False)
        except Exception:
            pass
        bar.setVisible(True)
        bar.show()
        m = bar.addMenu("&File")
        self._file_menu = m
        # Project handling (SLNG.md Q4/Q6–Q10); not available in the
        # single-schematic editor.
        for label, handler in (("New &project…",            self._on_new_project),
                               ("Select pro&ject folder…",  self._on_open_project),
                               ("Sa&ve project",            self._on_save_project),
                               ("&Export project…",         self._on_export_project),
                               ("&Close project",           self._on_close_project)):
            act = QAction(label, self)
            act.triggered.connect(handler)
            act.setEnabled(not self._schematic_only)
            m.addAction(act)
            if handler == self._on_open_project:
                self._recent_menu = m.addMenu("Open &recent project")
                self._recent_menu.setEnabled(not self._schematic_only)
                self._recent_menu.aboutToShow.connect(self._fill_recent_menu)
        # Schematic actions: a schematic belongs to a project, so these are
        # hidden until a project is open (Anton, 2026-07-16) — in the
        # standalone schematic editor (schematic_only) they are the whole
        # app and stay visible. Kept as a group (separator + 3 actions) that
        # shows/hides together via _refresh_file_menu().
        self._sch_menu_sep = m.addSeparator()
        # one entry per dialect (dialects.py); a dialect whose module is
        # not installed is listed greyed out (Anton, 2026-11-16)
        self._new_sch_actions = []
        for dialect in dialects.DIALECTS:
            act = QAction("New &%s Schematic" % dialect.label, self)
            act.triggered.connect(
                lambda checked=False, d=dialect: self._on_new_schematic(d))
            act.setEnabled(self._allows_type(dialect.name))
            m.addAction(act)
            self._new_sch_actions.append(act)
        act_open = QAction("&Open schematic…", self)
        act_open.setShortcut(QKeySequence.Open)
        act_open.triggered.connect(self._on_open)
        m.addAction(act_open)
        act_poster = QAction("New &poster…", self)
        act_poster.setToolTip("A drawing that shows schematics, posters, figures "
                              "and snippets of the project, updated by the runs")
        act_poster.triggered.connect(self._on_new_poster)
        m.addAction(act_poster)
        act_sym_new = QAction("New s&ymbol", self)
        act_sym_new.triggered.connect(lambda: self._on_symbol_editor(open_existing=False))
        m.addAction(act_sym_new)
        act_sym_edit = QAction("Edit s&ymbol…", self)
        act_sym_edit.triggered.connect(lambda: self._on_symbol_editor(open_existing=True))
        m.addAction(act_sym_edit)
        # Instruction-file actions live here too (Anton, 2026-08-05): the
        # File menu is the canonical home for file-level actions; the
        # panel's Open…/Save buttons stay as proximity shortcuts.  Same
        # project gating as the schematic actions — an instruction file
        # without a project root has nowhere sensible to run.
        act_new_instr = QAction("New &Instruction file", self)
        act_new_instr.triggered.connect(self._on_new_instruction_file)
        act_new_instr.setEnabled(not self._schematic_only)
        m.addAction(act_new_instr)
        act_open_instr = QAction("Open instruction &file…", self)
        act_open_instr.triggered.connect(self._on_open_instruction_file)
        act_open_instr.setEnabled(not self._schematic_only)
        m.addAction(act_open_instr)
        self._sch_menu_actions = self._new_sch_actions + [
                                  act_open, act_poster,
                                  act_sym_new, act_sym_edit,
                                  act_new_instr, act_open_instr]
        m.addSeparator()
        act = QAction("P&references…", self)
        act.triggered.connect(self._on_preferences)
        act.setEnabled(not self._schematic_only)
        m.addAction(act)
        act = QAction("Edit &main configuration file", self)
        act.triggered.connect(self._on_edit_main_config)
        act.setEnabled(not self._schematic_only)
        m.addAction(act)
        m.addSeparator()
        act = QAction("E&xit", self)
        act.setShortcut(QKeySequence.Quit)
        act.triggered.connect(self.close)
        m.addAction(act)

        instr_menu = bar.addMenu("&Instruction")
        act = QAction("Create / Edit &Traces and Measurements…", self)
        act.triggered.connect(self._on_create_traces)
        instr_menu.addAction(act)
        act = QAction("Create / Edit &Axes…", self)
        act.triggered.connect(self._on_create_axes)
        instr_menu.addAction(act)
        act = QAction("Create / Edit &Figures…", self)
        act.triggered.connect(self._on_create_figure)
        instr_menu.addAction(act)
        # One generic snippet dialog per output format (add a SnippetTarget +
        # a line here for MyST / HTML / plain text later).
        from .snippet_dialog import LATEX_TARGET, RST_TARGET
        for accel_label, target in (("Create &LaTeX snippet…", LATEX_TARGET),
                                    ("Create &RST (Sphinx) snippet…", RST_TARGET)):
            act = QAction(accel_label, self)
            act.triggered.connect(
                lambda _=False, t=target: self._on_create_snippet(t))
            instr_menu.addAction(act)
        act = QAction("Create / Edit &specifications…", self)
        act.triggered.connect(self._on_edit_specifications)
        instr_menu.addAction(act)
        act = QAction("Import &data file…", self)
        act.setToolTip("Add  NAME = sl.csv2dataset(\"<file>\")  to the "
                       "instruction file: the data a project script wrote "
                       "to csv/ with sl.dataset2csv()")
        act.triggered.connect(self._on_import_data_file)
        instr_menu.addAction(act)
        act = QAction("&Update schematic images…", self)
        act.setToolTip("Add  sl.updateImages(\"<drawing>\")  lines to the "
                       "instruction file: re-exports the chosen drawings "
                       "with the plots they link, after the run wrote them")
        act.triggered.connect(self._on_update_images)
        instr_menu.addAction(act)
        instr_menu.addSeparator()
        instr_menu.addAction(self._act_run)
        instr_menu.addAction(self._act_stop)
        # The Instruction menu needs a project (it composes instructions for a
        # circuit) and is greyed until one is open - like the schematic
        # entries in File (Anton, 2026-08-16). It is also placed AFTER View,
        # so the bar reads File - View - Instruction - Help.
        self._instr_menu = instr_menu
        if self._schematic_only:
            instr_menu.setEnabled(False)

        # View menu: checkable show/hide toggles for the singleton bottom panels
        # (schematic canvases are always visible, so they are not listed here).
        # Disabled in schematic-only mode, like the Instruction menu.
        view_menu = bar.addMenu("&View")
        if self._schematic_only:
            for label in ("Instructions", "Log"):
                act = QAction(label, self)
                act.setCheckable(True)
                view_menu.addAction(act)
            view_menu.setEnabled(False)
        else:
            for dock, label in ((self._project_panel, "Project"),
                                (self._design_panel, "Design data"),
                                (self._instr_editor, "Instructions"),
                                (self._log_panel, "Log")):
                act = dock.toggleViewAction()
                act.setText(label)
                view_menu.addAction(act)
            view_menu.addSeparator()
            act = QAction("Reset panel layout", self)
            act.triggered.connect(self._on_reset_layout)
            view_menu.addAction(act)

        # Order the bar File - View - Instruction - Help: Instruction is
        # re-inserted after View (it was created earlier so its actions could
        # be built alongside the File menu).
        bar.removeAction(instr_menu.menuAction())
        bar.addMenu(instr_menu)

        h = bar.addMenu("&Help")
        act = QAction("Show &HTML Documentation", self)
        act.setShortcut(QKeySequence.HelpContents)
        act.triggered.connect(self._on_show_documentation)
        h.addAction(act)
        act = QAction("&Keyboard shortcuts…", self)
        act.triggered.connect(self._on_keyboard_shortcuts)
        h.addAction(act)
        from . import shortcut
        if shortcut.available():
            act = QAction("Create &shortcut", self)
            act.triggered.connect(self._on_create_shortcut)
            h.addAction(act)
        act = QAction("Check for &updates…", self)
        act.triggered.connect(self._on_check_updates)
        h.addAction(act)
        act = QAction("&About", self)
        act.triggered.connect(self._on_about)
        h.addAction(act)

        self._refresh_file_menu()          # hide schematic actions until a project

    def _project_is_open(self) -> bool:
        return (self._project_panel is not None
                and bool(getattr(self._project_panel, "_root", "")))

    def _refresh_file_menu(self) -> None:
        """Enable the schematic/instruction group only when a project is open
        (or in the standalone schematic editor).

        The entries stay VISIBLE and are greyed out (Anton, 2026-08-16): a
        user then sees what becomes available once a project is created or
        selected, instead of a menu that changes shape."""
        enabled = self._schematic_only or self._project_is_open()
        if getattr(self, "_sch_menu_sep", None) is not None:
            self._sch_menu_sep.setVisible(True)
        for act in getattr(self, "_sch_menu_actions", []):
            act.setVisible(True)
            act.setEnabled(enabled)
        # The whole Instruction menu needs a project too; in the standalone
        # schematic editor it stays disabled regardless.
        if getattr(self, "_instr_menu", None) is not None:
            self._instr_menu.setEnabled(enabled and not self._schematic_only)

    def _on_show_documentation(self):
        """Help -> Show HTML Documentation: the INSTALLED documentation.

        It must work WITHOUT an internet connection (Anton, 2026-08-16), so
        the local copy shipped with the package is opened, never a web page
        when one is present. ``ini.install_path`` points at whatever SLiCAP
        was imported from - site-packages for an installed user, the source
        tree for a checkout - so one path covers both. Only when that copy is
        missing does it fall back to the web, and then to slicap.org (not the
        github.io mirror).
        """
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        docs = (Path(ini.install_path) / "SLiCAP" / "docs" / "html"
                / "index.html")
        if docs.is_file():
            from .project_panel import open_with_default_app
            open_with_default_app(docs)      # the browser's chatter stays out of the terminal
            return
        QDesktopServices.openUrl(QUrl("https://slicap.org"))

    def _on_check_updates(self):
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            latest = ini.check_for_updates()
        finally:
            QApplication.restoreOverrideCursor()
        installed = ini.install_version
        if latest == "Unknown":
            QMessageBox.warning(
                self, "Check for updates",
                "Could not reach GitHub to check for updates.\n"
                "Please check your internet connection and try again.")
        elif latest == installed:
            QMessageBox.information(
                self, "Check for updates",
                f"SLiCAP {installed} is up to date.")
        else:
            QMessageBox.information(
                self, "Check for updates",
                f"<p>SLiCAP {latest} is available "
                f"(installed: {installed}).</p>"
                '<p>Get it from <a href="https://github.com/SLiCAP/'
                'SLiCAP_python">github.com/SLiCAP/SLiCAP_python</a>.</p>')

    def _on_keyboard_shortcuts(self):
        """Help > Keyboard shortcuts: the keys of the canvas, the menu
        shortcuts of the active schematic and those of this window, read
        from the program (shortcuts_dialog)."""
        from .shortcuts_dialog import (ShortcutsDialog, canvas_rows,
                                       menu_actions, shortcut_rows)
        panel = self._active_canvas_panel()
        actions = menu_actions(getattr(panel, "_menu_bar", None)) + menu_actions(self.menuBar())
        ShortcutsDialog(canvas_rows() + shortcut_rows(actions), self).exec()

    def _on_create_shortcut(self):
        """Help > Create shortcut: SLiCAP in the launcher of the system,
        with its icon, started from the Python environment that runs this
        GUI (shortcut.py)."""
        from .shortcut import ShortcutError, create_shortcut, pin_hint
        try:
            created = create_shortcut()
        except ShortcutError as exc:
            QMessageBox.warning(self, "Create shortcut", str(exc))
            return
        text = pin_hint() + "\n\n" + "\n".join(str(p) for p in created.paths)
        if created.warnings:
            QMessageBox.warning(self, "Create shortcut",
                                text + "\n\n" + "\n".join(created.warnings))
        else:
            QMessageBox.information(self, "Create shortcut", text)

    def _on_about(self):
        try:
            from PySide6 import __version__ as _pyside_version
        except Exception:
            _pyside_version = "?"
        latest = ini.latest_version or "Unknown"
        if latest == "Unknown":
            latest += " (use Help → Check for updates…)"
        QMessageBox.about(self, "About SLiCAP Schematic Capture",
                          "<h3>SLiCAP Schematic Capture</h3>"
                          "<p>Author: Anton Montagne</p>"
                          f"<p>SLiCAP {ini.install_version}<br>"
                          f"Latest known release: {latest}<br>"
                          f"PySide6 {_pyside_version}</p>")

    def _show_welcome(self):
        # Hints match what the File menu currently offers: project actions
        # before a project is open, schematic actions after (Anton,
        # 2026-07-16).
        if self._project_is_open() or self._schematic_only:
            hints = ("File → New SLiCAP Schematic<br>"
                     "File → New NGspice Schematic<br>"
                     "File → Open schematic…")
        else:
            hints = ("File → New project…<br>"
                     "File → Select project folder…")
        lbl = QLabel(
            "<div style='text-align:center;'>"
            "<span style='font-size:20pt; font-weight:bold; color:#666;'>"
            "Structured Electronic Design</span><br>"
            "<span style='font-size:12pt; color:#888;'>"
            "A systems engineering approach to circuit design<br>"
            "Specification and project management for SLiCAP and NGspice"
            "</span><br><br>"
            "<span style='font-size:14pt; color:#888;'>" + hints + "</span>"
            "</div>")
        lbl.setAlignment(Qt.AlignCenter)
        self.setCentralWidget(lbl)

    # -- canvas panel management ----------------------------------------------

    def _on_new_poster(self):
        """File > New poster: name and page format, then the new poster
        opens in its own tab (posters/<name>.slicap_poster)."""
        from .poster import NewPosterDialog
        if not self._project_is_open():
            QMessageBox.information(self, "New poster",
                                    "Open or create a project first: posters live in "
                                    "its posters folder.")
            return
        dlg = NewPosterDialog(project.project_root(), parent=self)
        if dlg.exec() and dlg.path is not None:
            self.load_file(dlg.path)

    def _on_new_schematic(self, dialect):
        """File -> New <dialect> Schematic. For NGspice, check that the
        simulator is installed first (running a simulation needs it),
        letting the user locate it or continue anyway."""
        if dialect is dialects.NGSPICE and not _check_ngspice(self):
            return
        self.add_canvas_panel(dialect.name, config=self._config)

    def _on_symbol_editor(self, open_existing: bool = False):
        """File > New symbol / Edit symbol: a canvas panel in symbol mode
        (symbol_editor.py), independent of the schematic panels. Like the
        schematic entries it needs a project: the project's lib folder is
        where symbols are opened from and saved into by default."""
        panel = self.add_canvas_panel('slicap', config=self._config, symbol_mode=True)
        panel._on_symbol_new()
        if open_existing:
            panel._on_symbol_open()
        else:
            panel._status("New symbol: draw it, then File > Symbol properties... names it; "
                          "File > Save symbol writes it into the project's lib folder.")
        return panel

    def open_symbol_file(self, path: Path) -> CanvasPanel:
        """Double-click on a .slicap_sym / .spice_sym in the project panel:
        a symbol panel on that file (an open panel on the same file is
        activated instead, as for schematics)."""
        path = Path(path)
        for dock in self._canvas_docks:
            panel = dock.widget()
            if isinstance(panel, CanvasPanel) and panel._symbol_mode and panel._symbol_file is not None:
                try:
                    same = panel._symbol_file.resolve() == path.resolve()
                except OSError:
                    same = False
                if same:
                    dock.show(); dock.raise_(); panel.setFocus()
                    return panel
        panel = self.add_canvas_panel('slicap', config=self._config, symbol_mode=True)
        panel._on_symbol_new()
        panel.open_symbol_file(path)
        return panel

    def refresh_libraries(self) -> None:
        """Every open schematic rebuilds its symbol library from the system
        symbols, the project's lib folder and its own frozen bundle (after a
        symbol file was saved)."""
        for dock in self._canvas_docks:
            panel = dock.widget()
            if (isinstance(panel, CanvasPanel) and not panel._symbol_mode
                    and panel._scene is not None):
                overlay = (project.symbols_path_for(panel._current_path)
                           if panel._current_path else None)
                panel._build_library(overlay)

    def apply_theme(self) -> None:
        """After the colour-scheme preference changed: every open canvas
        takes the new background and rebuilds its items so that cached
        display colours are re-resolved (config.display_style)."""
        for dock in self._canvas_docks:
            panel = dock.widget()
            if isinstance(panel, CanvasPanel) and panel._scene is not None:
                panel._scene.apply_theme()
                panel._scene.from_data(panel._scene.to_data(), panel._library)

    def add_canvas_panel(self, sch_type: str, config: str | None = None,
                         symbol_mode: bool = False) -> CanvasPanel:
        panel = CanvasPanel(
            sch_type,
            config=config,
            main_win=self,
            schematic_only=self._schematic_only,
            symbol_mode=symbol_mode,
        )
        label = ("Symbol" if symbol_mode else "Poster" if sch_type == "poster"
                 else dialects.by_name(sch_type).label)
        dock  = QDockWidget(label, self)
        dock.setWidget(panel)
        dock.setObjectName(f"canvas_dock_{len(self._canvas_docks)}")
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable |
            QDockWidget.DockWidgetFeature.DockWidgetFloatable |
            QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        # Closing a canvas dock closes just that schematic (with a dirty check).
        # Defer via QTimer so the dock's own closeEvent returns before it is
        # removed.
        def _dock_close(event, win=self, d=dock):
            event.ignore()
            QTimer.singleShot(0, lambda: win._close_canvas_dock(d))
        dock.closeEvent = _dock_close
        # Schematics open as tabs so each keeps full width. The anchor is the
        # most recently opened schematic that is still docked; floating ones
        # are ignored (tabifying onto a floating dock leaves the new panel
        # floating over the main window).
        # The tab that comes to the front takes the keyboard: a click on
        # a tab shows another schematic but left the focus, and so Ctrl+V,
        # R and Escape, on the hidden one (Anton, 2026-10-21: a paste
        # started on the hidden schematic and waited there for a click).
        dock.visibilityChanged.connect(
            lambda visible, p=panel: visible and p.setFocus())
        anchor = next((d for d in reversed(self._canvas_docks)
                       if not d.isFloating()), None)
        if anchor is not None:
            self.tabifyDockWidget(anchor, dock)
            # Raise after the tab bar is realised so the new schematic is the
            # active tab.
            QTimer.singleShot(0, dock.raise_)
        else:
            self.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, dock)
            if not self._canvas_docks:
                # Remember the project panel width: replacing the central
                # widget redistributes the freed width into the left dock
                # area, ballooning the panel (live-GUI finding).
                keep = (self._project_panel.width()
                        if self._project_panel is not None
                        and self._project_panel.isVisible() else None)
                spacer = QWidget()
                # Height 0 hides the spacer; its WIDTH must stay flexible —
                # QMainWindow exchanges separator-drag space through the
                # central widget, so a 0×0-max spacer froze the project
                # panel's width the moment a schematic opened.
                spacer.setFixedHeight(0)
                self.setCentralWidget(spacer)
                QTimer.singleShot(0, self._apply_default_dock_sizes)
                if keep is not None:
                    # The first layout pass after setCentralWidget() gives the
                    # canvas column its preferred width, squeezing the panel;
                    # restore AFTER that pass (chained zero-timers run once
                    # the posted LayoutRequest has been processed).
                    restore = lambda: self.resizeDocks(
                        [self._project_panel], [keep],
                        Qt.Orientation.Horizontal)
                    QTimer.singleShot(0, lambda: QTimer.singleShot(0, restore))
                # The Design-data panel (right) is squeezed the same way;
                # restore its target width after the same layout pass.
                QTimer.singleShot(
                    0, lambda: QTimer.singleShot(
                        0, self._ensure_design_panel_width))
        self._canvas_docks.append(dock)
        return panel

    def load_file(self, path: Path) -> CanvasPanel:
        path = Path(path)
        # An already-open schematic is ACTIVATED, never opened twice - the
        # old decision, restored for the docked-panel layout (Anton,
        # 2026-08-04: "we just activate the tab that shows it"). Two editors
        # on one file would silently fight over saves. Done HERE so every
        # open path gets it: descend, the project panel, File -> Open schematic.
        for dock in self._canvas_docks:
            panel = dock.widget()
            if not isinstance(panel, CanvasPanel):
                continue
            current = getattr(panel, "_current_path", None)
            try:
                same = (current is not None
                        and Path(current).resolve() == path.resolve())
            except OSError:
                same = False
            if same:
                dock.show()
                dock.raise_()                 # the tab that shows it
                panel.setFocus()
                return panel
        sch_type = project.doc_type(path)
        if sch_type != "poster" and not dialects.by_name(sch_type).available():
            dialect = dialects.by_name(sch_type)
            QMessageBox.warning(
                self, "Cannot open",
                "%s is a %s schematic. This installation lacks the module "
                "%s, so it cannot be opened here." % (path.name, dialect.label,
                                                      dialect.module))
            return None
        # Honour the session capture mode so the symbol palette stays consistent
        # (basic mode → basic palette); the schematic's own symbols still load
        # via its frozen symbol bundle.
        panel = self.add_canvas_panel(sch_type, config=self._config)
        panel._load_file(path)
        return panel

    def _apply_default_dock_sizes(self) -> None:
        # Corner policy (project panel full height) is set in __init__ so it
        # also holds in the welcome state, before any canvas dock exists.
        h = self.height()
        if self._schematic_only:
            return
        if self._canvas_docks:
            self.resizeDocks([self._canvas_docks[0]], [int(h * 0.65)], Qt.Orientation.Vertical)
        self.resizeDocks([self._instr_editor], [int(h * 0.35)], Qt.Orientation.Vertical)
        w = self.width()
        if self._project_panel is not None and self._project_panel.isVisible():
            w -= self._project_panel.width()
        self.resizeDocks([self._instr_editor, self._log_panel], [w // 2, w // 2], Qt.Orientation.Horizontal)
        # Capture the settled default arrangement once, for View → Reset
        # panel layout (after the pending resize/restore timers ran).
        if self._default_layout is None:
            QTimer.singleShot(0, lambda: QTimer.singleShot(
                0, self._capture_default_layout))

    def _capture_default_layout(self) -> None:
        if self._default_layout is None:
            self._default_layout = self.saveState()

    def _on_reset_layout(self) -> None:
        """View → Reset panel layout: dragging can create dock arrangements
        that are hard to undo by hand — restore the startup layout."""
        if self._default_layout is not None:
            self.restoreState(self._default_layout)
        else:
            self._apply_default_dock_sizes()

    # -- file handlers --------------------------------------------------------

    def _on_open(self):
        path = document_file_dialog(
            self, "Open Schematic", project.subdir("sch"), self._open_filter(), save=False)
        if path:
            self.load_file(Path(path))

    # -- project management (SLNG.md Q4/Q6–Q10) --------------------------------

    def _on_new_project(self):
        from .project_panel import NewProjectDialog
        dlg = NewProjectDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.project_dir:
            self._open_project(dlg.project_dir)

    def _fill_recent_menu(self) -> None:
        """File > Open recent project: one entry per project folder of the
        list in the GUI preferences, the newest first. An entry whose
        folder is gone is greyed out."""
        from . import app_prefs
        menu = self._recent_menu
        menu.clear()
        folders = app_prefs.get_recent_projects()
        for number, folder in enumerate(folders, start=1):
            act = QAction("&%d  %s" % (number, folder) if number < 10
                          else folder, self)
            act.setEnabled((Path(folder) / "SLiCAP.ini").is_file())
            act.triggered.connect(
                lambda checked=False, f=folder: self._open_recent_project(f))
            menu.addAction(act)
        if not folders:
            none = QAction("No recent projects", self)
            none.setEnabled(False)
            menu.addAction(none)
        menu.addSeparator()
        clear = QAction("&Clear list", self)
        clear.setEnabled(bool(folders))
        clear.triggered.connect(app_prefs.clear_recent_projects)
        menu.addAction(clear)

    def _open_recent_project(self, folder) -> None:
        self._open_project(folder)

    def _on_open_project(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select SLiCAP Project Folder", os.getcwd())
        if not folder:
            return
        # Q7: SLiCAP.ini marks a project; without it, offer the New-project
        # flow for this directory.
        if not (Path(folder) / "SLiCAP.ini").exists():
            ret = QMessageBox.question(
                self, "Select project folder",
                f"No SLiCAP project found in:\n{folder}\n\nCreate one here?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if ret != QMessageBox.Yes:
                return
            from .project_panel import NewProjectDialog
            dlg = NewProjectDialog(self, directory=folder)
            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.project_dir:
                return
            folder = dlg.project_dir
        self._open_project(folder)

    def open_instruction_file(self, path) -> None:
        """Open *path* in the shared instruction editor (project-tree
        double-click on a .py file, Anton 2026-08-05).  Unsaved editor
        content prompts first; the panel is raised so the load is visible."""
        if self._instr_editor is None:
            return
        if not self._instr_editor.maybe_save():
            return
        self._instr_editor.load(Path(path))
        self._instr_editor.show()
        self._instr_editor.raise_()

    def _on_new_instruction_file(self) -> None:
        """File → New Instruction file: an explicit fresh buffer (named at
        first Save; Run also asks for a name first)."""
        if self._instr_editor is None:
            return
        if not self._instr_editor.maybe_save():
            return
        self._instr_editor.unload()
        self._instr_editor.show()
        self._instr_editor.raise_()

    def _on_open_instruction_file(self) -> None:
        """File → Open instruction file…: same dialog as the panel button."""
        if self._instr_editor is None:
            return
        self._instr_editor.show()
        self._instr_editor.raise_()
        self._instr_editor.open_dialog()

    def _open_project(self, folder) -> None:
        """Switch the application to the project in *folder*.

        One project at a time (Q8): applies Save-project semantics to the
        current one (prompt per dirty panel), closes all its schematics, then
        re-initialises SLiCAP for the new project directory."""
        if (getattr(self, "_instr_editor", None) is not None
                and not self._instr_editor.maybe_save()):
            return                         # user cancelled the instr prompt
        if not self._close_project_panels():
            return                         # user cancelled a save prompt
        os.chdir(str(folder))
        project.set_app_root(folder)       # project_root() before any schematic opens
        importlib.reload(ini)
        import SLiCAP as sl
        # An EXISTING project keeps its own name, author and report state;
        # loadProject only reads it, compiles the libraries and creates
        # missing directories (Anton, 2026-08-16). initProject here used to
        # rewrite the project's title to "GUI".
        sl.loadProject()
        self._watch_ini_files()
        if self._project_panel is not None:
            self._project_panel.set_root(folder)
            self._project_panel.show()
            # Without an explicit width the dock opens at the tree's size
            # hint, which long filenames blow up to half the window.
            QTimer.singleShot(0, lambda: self.resizeDocks(
                [self._project_panel], [280], Qt.Orientation.Horizontal))
        if getattr(self, "_design_panel", None) is not None:
            # Resets the panel's session — it stays hidden and empty until
            # a script has been RUN in this session (Anton, 2026-07-11:
            # variables are shown only when they are actually available).
            self._design_panel.set_project_root(folder)
        if getattr(self, "_log_panel", None) is not None:
            # The log follows the same reset-on-project-switch rule as every
            # other panel: a new project starts with an empty session log
            # (Anton, 2026-08-05 — it was the one panel that kept the old
            # project's content).
            self._log_panel.clear()
        if getattr(self, "_instr_editor", None) is not None:
            # Same rule for the instruction editor: it kept the OLD
            # project's file, so Open… started in the old project's folder
            # ("takes the wrong path", Anton 2026-08-05).  Unloading also
            # re-anchors the Open… dialog at the new project root.
            self._instr_editor.unload()
        # Title stays the plain product name regardless of the open project
        # (Anton, 2026-07-16: no project-name suffix).
        self.setWindowTitle("Structured Electronic Design Environment")
        self._refresh_file_menu()          # reveal the New/Open-schematic group
        if not self._canvas_docks:         # still on the welcome screen
            self._show_welcome()           # → schematic hints now apply
        from . import app_prefs
        app_prefs.add_recent_project(folder)

    # ── configuration-file watching ────────────────────────────────────────
    # The ini files are the source of truth; the loaded ini module is a
    # CACHE of them. Editing a SLiCAP.ini (File → Edit main configuration
    # file, project tree, or any external editor) must invalidate that
    # cache, otherwise settings like [gui] sch_scale only apply after a
    # project re-open (Anton, live 2026-07-15: print at 100 % ignored an
    # edited sch_scale). Instruction RUNS are unaffected either way — they
    # are fresh-import subprocesses.

    def _watch_ini_files(self):
        """(Re)arm the file watcher on the project and main SLiCAP.ini."""
        import hashlib
        from PySide6.QtCore import QFileSystemWatcher
        if getattr(self, "_ini_watcher", None) is None:
            self._ini_watcher = QFileSystemWatcher(self)
            self._ini_watcher.fileChanged.connect(self._on_ini_changed)
        paths = [str(Path.cwd() / "SLiCAP.ini"), ini.main_config_path()]
        old = self._ini_watcher.files()
        if old:
            self._ini_watcher.removePaths(old)
        self._ini_hashes = {}
        for p in paths:
            if os.path.isfile(p):
                self._ini_watcher.addPath(p)
                with open(p, "rb") as f:
                    self._ini_hashes[p] = hashlib.sha256(f.read()).hexdigest()

    def _on_ini_changed(self, path):
        # editors replace files (write + rename): debounce, then re-arm
        QTimer.singleShot(300, lambda: self._reload_ini_if_changed(path))

    def _reload_ini_forced(self):
        """Project panel → Reload project settings: unconditional reload."""
        importlib.reload(ini)
        self._watch_ini_files()
        self.statusBar().showMessage("Project settings reloaded.", 5000)

    def _reload_ini_if_changed(self, path):
        """Reload the settings cache when an ini file's CONTENT changed.
        The hash check breaks the write→event→reload→write loop: reloading
        rewrites the ini files (canonical form), which fires the watcher
        again with unchanged content."""
        import hashlib
        if not os.path.isfile(path):
            return
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        if self._ini_hashes.get(path) == digest:
            self._watch_ini_files()      # re-arm (rename drops the path)
            return
        importlib.reload(ini)
        self._watch_ini_files()          # re-arm + store post-write hashes
        self.statusBar().showMessage(
            f"Settings reloaded from {os.path.basename(path)} "
            f"({os.path.dirname(path) or '.'})", 5000)

    # A duplicate of CanvasPanel.refresh_op_annotations lived here on
    # MainWindow: dead code (it referenced panel attributes MainWindow
    # does not have and had no callers). REMOVED 2026-08-05.

    def _on_preferences(self):
        """File → Preferences… (also reachable from both panels' footers and
        context menus). Applying refreshes the filtered panels."""
        from .app_preferences_dialog import AppPreferencesDialog
        root = (self._project_panel._root
                if self._project_panel is not None
                and self._project_panel._root else None)
        dlg = AppPreferencesDialog(project_root=root, parent=self)
        if dlg.exec():
            dlg.apply()
            self.apply_theme()
            if self._project_panel is not None:
                self._project_panel.refresh_filters()
            if getattr(self, "_design_panel", None) is not None:
                self._design_panel.refresh()

    def _open_config_file(self, path):
        """Open a SLiCAP.ini in the system's default text editor, after the
        syntax-critical warning (SLNG.md, SLiCAP configuration 2026-07-15).
        A GUI ini editor is a later, low-priority option."""
        import os
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        ret = QMessageBox.warning(
            self, "Edit configuration file",
            "You are about to edit a SLiCAP configuration file directly:\n\n"
            f"{path}\n\n"
            "The syntax is critical — errors can cause malfunctioning of "
            "SLiCAP. Please consult the SLiCAP manual (slicap.org) before "
            "changing settings.\n\nOpen the file in your text editor?",
            QMessageBox.Open | QMessageBox.Cancel, QMessageBox.Cancel)
        if ret != QMessageBox.Open:
            return
        if not os.path.isfile(path):
            QMessageBox.critical(self, "File not found",
                                 f"Configuration file not found:\n{path}")
            return
        # detached launch: the editor's stderr must not leak into our
        # terminal (Anton, 2026-07-16)
        from .project_panel import open_with_default_app
        open_with_default_app(path)

    def _on_edit_main_config(self):
        """File → Edit main configuration file (ini.main_config_path())."""
        import SLiCAP.SLiCAPconfigure as ini
        self._open_config_file(ini.main_config_path())

    # The old plot wizard (plot_dialog.py) was RETIRED and DELETED on
    # 2026-08-03 with its bridges (ngspice_instr2traces, ngspice_dict2traces,
    # goal=/trace_type= on make_traces), after Anton walked through the
    # replacements: Traces and Measurements -> Axes (with the automatic
    # sweepAxis kind) -> Figures. Only the SCRIPT API keeps compatibility
    # (ngspice2traces, plotSweep, plot, plotPZ).

    def _on_create_traces(self):
        """Instruction -> Create / Edit Traces and Measurements… (TRACES.md
        phase 6).

        A named trace set: the DATA layer of Figure -> Axes -> Traces. An
        edited set is replaced where it stands (InstrEditor.put_dialog_result,
        Anton 2026-11-25)."""
        if self._instr_editor is None:
            return
        import SLiCAP.SLiCAPconfigure as ini
        from .traces_dialog import TracesDialog
        dlg = TracesDialog(existing_text=self._instr_editor.text(),
                           results_dir=ini.results_path, parent=self,
                           csv_dir=ini.csv_path,
                           source_name=self._instr_source_name())
        if dlg.exec():
            self._instr_editor.put_dialog_result(dlg, self)

    def _instr_source_name(self) -> str:
        """The manifest section the instruction dialogs read: the file name
        of the instruction file being edited (its key in the manifest), or
        "" for a file never saved, which has no section."""
        path = self._instr_editor.path if self._instr_editor is not None else None
        return Path(path).name if path else ""

    def _on_create_axes(self):
        """Instruction -> Create / Edit Axes… (TRACES.md phase 7).

        The PRESENTATION layer of Figure -> Axes -> Traces: trace sets get an
        axis type, labels, scale factors and units, or a SLiCAP result gets a
        pole-zero axis. An edited axis is replaced where it stands
        (InstrEditor.put_dialog_result, Anton 2026-11-25)."""
        if self._instr_editor is None:
            return
        import SLiCAP.SLiCAPconfigure as ini
        from .axes_dialog import AxesDialog
        dlg = AxesDialog(existing_text=self._instr_editor.text(),
                         results_dir=ini.results_path, parent=self,
                         source_name=self._instr_source_name())
        if dlg.exec():
            self._instr_editor.put_dialog_result(dlg, self)

    def _on_create_figure(self):
        """Instruction -> Create / Edit Figures… (TRACES.md phase 7).

        Places axes on a canvas: a grid of cells, a span written as the same
        axis repeated in adjacent cells. Emits one assignment per object -
        an axis made from a cell comes before the figure that uses it. An
        edited figure is replaced where it stands, its new axes directly
        above it (InstrEditor.put_dialog_result, Anton 2026-11-25)."""
        if self._instr_editor is None:
            return
        import SLiCAP.SLiCAPconfigure as ini
        from .figure_dialog import FigureDialog
        dlg = FigureDialog(existing_text=self._instr_editor.text(),
                           results_dir=ini.results_path, parent=self,
                           source_name=self._instr_source_name())
        if dlg.exec():
            self._instr_editor.put_dialog_result(dlg, self)

    def _on_create_snippet(self, target):
        """Instruction → Create <format> snippet… — one generic dialog per
        output format (SnippetTarget). Emits append-only formatter calls; the
        snippet self-carries the idempotent formatter/txt init lines."""
        if self._instr_editor is None:
            return
        import SLiCAP.SLiCAPconfigure as ini
        from .snippet_dialog import SnippetDialog
        from .design_data import manifest_expressions
        # The expressions of the file's last run, from the Design data; an
        # unsaved buffer has no run and gets an empty list.
        expressions = []
        if self._instr_editor.path is not None:
            p = Path(self._instr_editor.path)
            expressions = manifest_expressions(project.root_for(p), p.name)
        dlg = SnippetDialog(target, instr_text=self._instr_editor.text(),
                            csv_dir=os.path.join(os.getcwd(), ini.csv_path),
                            parent=self, expressions=expressions)
        if dlg.exec():
            snippet = dlg.generated_snippet()
            if snippet:
                self._instr_editor.insert_snippet(snippet)

    def _on_update_images(self):
        """Instruction -> Update schematic images... Appends one
        ``sl.updateImages("<path>")`` line per chosen drawing of the
        project (sch/, lib/, posters/). Placed AFTER the figures the lines
        re-export the drawings with the plots the run has just written
        (Anton, 2026-10-06); makeCircuit() at the top of the file exports
        before the run. On the main menu since 2026-11-08: it addresses
        every drawing, and by FILE."""
        if self._instr_editor is None:
            return
        from .update_images_dialog import UpdateImagesDialog
        dlg = UpdateImagesDialog(project.project_root(),
                                 instr_text=self._instr_editor.text(),
                                 parent=self)
        if dlg.exec():
            snippet = dlg.generated_snippet()
            if snippet:
                self._instr_editor.insert_snippet(snippet)
                self.statusBar().showMessage(
                    "Image update added to the instruction file.")
            else:
                self.statusBar().showMessage(
                    "The instruction file already updates these images.")

    def _on_import_data_file(self):
        """Instruction -> Import data file... (CSVDATA.md D.3): one
        ``NAME = sl.csv2dataset("<file>")`` line for a data file of csv/."""
        if self._instr_editor is None:
            return
        import SLiCAP.SLiCAPconfigure as ini
        from .data_file_dialog import DataFileDialog
        dlg = DataFileDialog(ini.csv_path, instr_text=self._instr_editor.text(),
                             parent=self)
        if dlg.exec():
            snippet = dlg.generated_snippet()
            if snippet:
                self._instr_editor.insert_snippet(snippet)
                self.statusBar().showMessage(
                    "Data file added to the instruction file.")

    def _on_edit_specifications(self):
        """Instruction → Create / Edit specifications… A pure CSV editor
        (SLNG.md 2026-07-15): writes csv/<name>.csv, emits nothing into the
        instruction file. Specs are viewed in the Design-data panel."""
        import SLiCAP.SLiCAPconfigure as ini
        csv_dir = os.path.join(os.getcwd(), ini.csv_path)
        os.makedirs(csv_dir, exist_ok=True)
        from .specifications_dialog import SpecificationsDialog
        dlg = SpecificationsDialog(csv_dir=csv_dir, parent=self)
        dlg.exec()

    def _on_save_project(self):
        """Q9: save every open panel with unsaved content."""
        for panel in self._dirty_panels():
            if not panel.panel_save():     # Save-As cancelled → stop
                QMessageBox.warning(self, "Save project",
                                    f"“{panel.panel_name()}” was not saved.")
                return

    def _on_export_project(self):
        """File -> Export project...: the zip file of ProjectExportSpecs.md.
        The dialog selects, SLiCAP.exportProject writes. Unsaved panels are
        saved first, so the zip file holds what is on the screen."""
        if self._project_panel is None or not self._project_panel._root:
            QMessageBox.information(self, "Export project",
                                    "Open a project first.")
            return
        if self._dirty_panels():
            ret = QMessageBox.question(
                self, "Export project",
                "Some schematics have unsaved changes.\n"
                "Save them before the export?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes)
            if ret == QMessageBox.Cancel:
                return
            if ret == QMessageBox.Yes:
                self._on_save_project()
                if self._dirty_panels():
                    return
        from .export_project_dialog import ExportProjectDialog
        from SLiCAP.SLiCAPexport import exportProject
        root = self._project_panel._root
        dlg = ExportProjectDialog(root, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            report = exportProject(dlg.zip_path(), dlg.selected_items(), root)
        except Exception as exc:
            QMessageBox.critical(self, "Export project failed", str(exc))
            return
        box = QMessageBox(QMessageBox.Information, "Export project",
                          report[0], QMessageBox.Ok, self)
        if len(report) > 1:
            box.setDetailedText("\n".join(report[1:]))
        box.exec()

    def _on_close_project(self):
        """Q10: back to the welcome state; the application stays open."""
        if not self._close_project_panels():
            return
        if self._project_panel is not None:
            self._project_panel.hide()
            self._project_panel._root = ""     # no project open
        if getattr(self, "_design_panel", None) is not None:
            # clear the content; visibility stays whatever the user chose
            self._design_panel.set_project_root(None)
        self.setWindowTitle("Structured Electronic Design Environment")
        self._refresh_file_menu()          # hide the New/Open-schematic group

    def _close_project_panels(self) -> bool:
        """Save-or-discard every dirty panel, then close all schematics and
        unload the instruction editor. Returns False if the user cancelled."""
        for panel in self._dirty_panels():
            if not self._confirm_close_panel(panel):
                return False
        for dock in list(self._canvas_docks):
            self._canvas_docks.remove(dock)
            self.removeDockWidget(dock)
            dock.deleteLater()
        self._context_panel = None
        if self._instr_editor is not None:
            self._instr_editor.unload()
        self._show_welcome()
        return True

    # -- simulation -----------------------------------------------------------

    def _active_canvas_panel(self) -> "CanvasPanel | None":
        focused = self.focusWidget()
        while focused is not None:
            if isinstance(focused, CanvasPanel):
                return focused
            focused = focused.parent()
        if self._canvas_docks:
            w = self._canvas_docks[-1].widget()
            if isinstance(w, CanvasPanel):
                return w
        return None

    def _active_schematic_panel(self) -> "CanvasPanel | None":
        """The schematic a run belongs to: the focused canvas when it is a
        schematic, else the most recently opened schematic. A symbol editor
        is never a run's context (Anton, 2026-09-27: Run with the symbol
        editor focused saved the symbol and stopped without a word)."""
        active = self._active_canvas_panel()
        if active is not None and not active._symbol_mode:
            return active
        for dock in reversed(self._canvas_docks):
            w = dock.widget()
            if isinstance(w, CanvasPanel) and not w._symbol_mode:
                return w
        return None

    def _on_instr_run(self):
        if self._schematic_only or self._instr_runner.is_running():
            return
        active = self._active_schematic_panel()
        if active is not None and not active._ensure_saved():
            return
        # Unsaved schematic edits are not in the netlists the instructions
        # regenerate from the files on disk — warn before running.
        dirty = [d.widget() for d in self._canvas_docks
                 if isinstance(d.widget(), CanvasPanel)
                 and not d.widget()._symbol_mode
                 and d.widget().panel_dirty()]
        if dirty:
            names = "\n".join("  • " + Path(p.panel_name()).name
                              for p in dirty)
            box = QMessageBox(QMessageBox.Icon.Warning,
                              "Unsaved schematic changes",
                              "These schematics have unsaved changes — the "
                              "run would use the outdated netlists on "
                              f"disk:\n\n{names}\n\nSave them and run?",
                              parent=self)
            b_save = box.addButton("Save all && run",
                                   QMessageBox.ButtonRole.AcceptRole)
            b_anyway = box.addButton("Run anyway",
                                     QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(b_save)
            box.exec()
            clicked = box.clickedButton()
            if clicked is b_save:
                for p in dirty:
                    if not p.panel_save():
                        return
            elif clicked is not b_anyway:
                return
        if self._instr_editor.path is None:
            # Fresh buffer — ask where to store it (Save-As); cancel aborts.
            if not self._instr_editor.panel_save():
                return
        if not self._instr_editor.save():
            return
        p = self._instr_editor.path
        # Generate the project main.py (initProject + import the instruction file)
        # and run THAT — keeps initProject out of the instruction file so the file
        # stays import-safe (see SLNG.md, "Instruction-file architecture").
        from . import instr_file
        p = Path(p)
        proj_root, project_name = instruction_run_context(
            p,
            schematic_path=(active._current_path if active is not None
                            else None),
            schematic_project=(active._doc_props.project
                               if active is not None else ""))
        main_path = instr_file.write_main_py(proj_root, project_name, p.stem)
        import time
        self._run_since = time.time()      # sections written from here on
        self._run_start = time.monotonic()
        self._log_panel.show()
        self.statusBar().showMessage("Running instructions…")
        self._instr_editor.set_running(True)
        self._act_run.setEnabled(False)
        self._act_stop.setEnabled(True)
        self._instr_runner.run(main_path, cwd=proj_root)

    def _on_instr_stop(self):
        self._instr_runner.stop()

    def _on_manifest_updated(self):
        """The manifest changed while a run is active: the sections of the
        run are now available (session semantics — only GUI runs count)."""
        if (self._instr_runner.is_running()
                and getattr(self, "_run_since", None)):
            self._design_panel.mark_run(self._run_since)
        # The manifest is written when the SCRIPT finishes; the process may
        # stay alive while show=True figures are open. The op raw exists by
        # now too — refresh the bias annotations here as well, so they do
        # not wait for the figures to be closed (Anton, live 2026-07-12).
        self._refresh_all_op_annotations()

    def _refresh_all_op_annotations(self) -> None:
        for dock in self._canvas_docks:
            panel = dock.widget()
            if isinstance(panel, CanvasPanel):
                panel.refresh_op_annotations()

    def drawing_saved(self, path, saver=None) -> None:
        """A drawing was saved by *saver*: every open poster that shows it,
        directly or through another poster, follows it
        (CanvasPanel.follow_drawings), and every OTHER panel that has that
        file open reloads it (Anton, 2026-10-22: a Save As over a file open
        in another tab left that tab showing the old drawing). The
        overwrite was confirmed in the file dialog; the reloaded tab's
        unsaved edits, if any, are superseded by that decision."""
        path = Path(path)
        for dock in list(self._canvas_docks):
            panel = dock.widget()
            if not isinstance(panel, CanvasPanel) or panel is saver:
                continue
            if panel.shows_drawing(path):
                panel.follow_drawings()
            current = getattr(panel, "_current_path", None)
            try:
                same = current is not None and Path(current).resolve() == path.resolve()
            except OSError:
                same = False
            if same:
                panel._load_file(path)

    def _on_instr_finished(self, rc: int):
        if self._schematic_only:
            return
        self._instr_editor.set_running(False)
        self._act_run.setEnabled(True)
        self._act_stop.setEnabled(False)
        self.statusBar().showMessage("Instructions complete" if rc == 0 else f"Instructions failed (exit {rc})")
        # The run (also a failed one) may have rewritten the manifest; the
        # run's variables are now actually available. Content
        # only — the panel's visibility belongs to the user (View menu).
        if (getattr(self, "_design_panel", None) is not None
                and getattr(self, "_run_since", None)):
            self._design_panel.mark_run(self._run_since)
        # Bias back-annotation: an op instruction may have refreshed
        # <cir>_op.raw — reload each NGspice panel's operating-point values
        # (fallback; the manifest watcher normally did this already while
        # the figures were still open).
        self._refresh_all_op_annotations()

    # -- close ----------------------------------------------------------------

    def _close_canvas_dock(self, dock: QDockWidget) -> None:
        """Close a single canvas dock after a dirty-check.

        Only that schematic is removed; the other open canvases stay put.
        Closing the last remaining canvas returns to the welcome screen; the
        application only quits via its own close button or File → Exit. In
        schematic-only mode the process exists to edit one schematic, so
        closing the last canvas still quits."""
        if dock not in self._canvas_docks:
            return
        panel = dock.widget()
        if isinstance(panel, CanvasPanel) and panel.panel_dirty():
            if not self._confirm_close_panel(panel):
                return
        # Drop it from the list before any close so the app-level closeEvent
        # dirty-check does not prompt again for this same schematic.
        self._canvas_docks.remove(dock)
        self.removeDockWidget(dock)
        dock.deleteLater()
        if panel is self._context_panel:
            self._context_panel = None
        if not self._canvas_docks:
            if self._schematic_only:
                self.close()
            else:
                self._show_welcome()

    def _install_panel_close(self, panel) -> None:
        """Route a singleton dock's close button through the dirty-check, then
        hide it (default QDockWidget close hides rather than destroys, so the
        panel persists and can be shown again)."""
        def handler(event, win=self, p=panel):
            if p.panel_dirty() and not win._confirm_close_panel(p):
                event.ignore()
                return
            event.accept()
        panel.closeEvent = handler

    def _confirm_close_panel(self, panel) -> bool:
        """Prompt to save or discard one dirty panel (schematic, instruction, or
        log) before closing it.

        Returns True if the close should proceed (saved or discarded), False if
        the user cancelled or a requested save did not complete."""
        ret = QMessageBox.question(
            self, "Unsaved changes",
            f"“{panel.panel_name()}” has unsaved changes.\n\nSave before closing?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save)
        if ret == QMessageBox.Cancel:
            return False
        if ret == QMessageBox.Save:
            return panel.panel_save()   # Save-As cancelled → False → abort
        return True                     # Discard

    def _on_latex_pending(self, count: int) -> None:
        self._latex_status.setText("Rendering %d LaTeX label%s ..."
                                   % (count, "" if count == 1 else "s"))
        self._latex_status.setVisible(count > 0)

    def _on_focus_changed(self, _old, now):
        """Switch the per-file context to the panel that received focus."""
        w = now
        while w is not None:
            if isinstance(w, CanvasPanel):
                if w is not self._context_panel:
                    self._context_panel = w
                    w._activate_context()
                return
            w = w.parentWidget()

    def _dirty_panels(self) -> list:
        """Every currently-open panel with unsaved content, canvases first."""
        panels = [d.widget() for d in self._canvas_docks
                  if isinstance(d.widget(), CanvasPanel)]
        panels += [p for p in (self._instr_editor, self._log_panel) if p is not None]
        return [p for p in panels if p.panel_dirty()]

    def closeEvent(self, event):
        # Quitting the app prompts to save every dirty panel; any Cancel aborts.
        for panel in self._dirty_panels():
            if not self._confirm_close_panel(panel):
                event.ignore()
                return
        # the instruction runs end with the GUI: a reader thread left
        # running behind a figure window aborted the interpreter on quit
        runner = getattr(self, "_instr_runner", None)
        if runner is not None:
            runner.shutdown()
        event.accept()
