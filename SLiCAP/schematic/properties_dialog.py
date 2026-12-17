from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QGridLayout,
    QLineEdit, QComboBox, QCheckBox, QDialogButtonBox, QPushButton,
    QLabel, QWidget, QFrame,
)
from PySide6.QtCore import Qt

import html

from . import project
from .component_item import (
    ComponentItem, fixed_params_for_symbol, strip_braces,
)
from .sizing import cap_chars, scroll_body, fit_to_screen

_HDR_ROW    = 0
_SEP_ROW    = 1
_REFDES_ROW = 2
_MODEL_ROW  = 3


class PropertiesDialog(QDialog):
    """
    Edit all properties of a ComponentItem.

    Columns: Property | Edit value | Show value | Show name

    "Show value" controls whether a label appears at all for that property.
    "Show name" prefixes the value with "<name>: " — only active when
    "Show value" is also on (the checkbox is disabled otherwise).
    """

    def __init__(self, item: ComponentItem, parent=None, library=None, extra=None,
                 editor=None, is_current: bool = False,
                 offer_dc_current: bool = False,
                 sch_ext=".slicap_sch"):
        """*editor* is ``(button text, function(item))`` when the dialect
        edits this component's own quantity in a dialog of its own, the
        stimuli of an NGspice source or the waveform of a system signal
        source (2026-11-17): the button opens it."""
        super().__init__(parent, Qt.Window)
        self._item = item
        self._editor = editor
        self._is_current   = is_current
        self._dc_cb = None
        self.setWindowTitle(f"Properties — {item.instance_id}")

        # the body scrolls on a small screen; it was a layout of fixed size,
        # which an NGspice transistor with every instance parameter made
        # taller than a laptop screen (2026-11-20)
        frame, outer, self._scroll = scroll_body(self)

        # ── description + clickable info link (from the symbol's data-* meta) ──
        desc = item.symbol.description
        info = item.symbol.info
        if desc or info:
            head = QLabel()
            head.setTextFormat(Qt.RichText)
            head.setOpenExternalLinks(True)        # open the link in the browser
            head.setWordWrap(True)
            cap_chars(head, 50)
            lines = []
            if desc:
                from .symbol_library import description_to_html
                lines.append(description_to_html(desc))
            if info:
                from .doc_link import resolve_link
                # a manual link opens the installed manual (doc_link)
                url = html.escape(resolve_link(info), quote=True)
                lines.append(f'<a href="{url}">{html.escape(info)}</a>')
            head.setText("<br>".join(lines))
            outer.addWidget(head)
            outer.addWidget(_hline())

        # ── single grid for all property rows ─────────────────────────────────
        # Using one shared QGridLayout ensures columns 2 & 3 (checkboxes) align
        # across headers, refdes, model and params rows.
        self._grid = QGridLayout()
        self._grid.setColumnStretch(1, 1)
        self._grid.setColumnMinimumWidth(2, 72)
        self._grid.setColumnMinimumWidth(3, 72)

        # Headers
        for col, text in enumerate(("<b>Property</b>", "<b>Value</b>",
                                    "<b>Show val.</b>", "<b>Show name</b>")):
            lbl = QLabel(text)
            if col >= 2:
                lbl.setAlignment(Qt.AlignCenter)
            self._grid.addWidget(lbl, _HDR_ROW, col)
        self._grid.addWidget(_hline(), _SEP_ROW, 0, 1, 4)

        # Refdes row
        self._ref_edit = QLineEdit(item.instance_id)
        sv_ref, sn_ref = item.prop_display.get("refdes", (True, False))
        self._ref_sv, self._ref_sn = _make_pair(sv_ref, sn_ref)
        self._grid.addWidget(QLabel("refdes"), _REFDES_ROW, 0)
        self._grid.addWidget(self._ref_edit,   _REFDES_ROW, 1)
        self._grid.addWidget(self._ref_sv,     _REFDES_ROW, 2, Qt.AlignCenter)
        self._grid.addWidget(self._ref_sn,     _REFDES_ROW, 3, Qt.AlignCenter)

        # Model row — a free text field: the model is the SLiCAP model name (or,
        # for an X block, the subcircuit name) and the user must be able to type
        # any value, not just pick from the symbol's single data-model default.
        self._models = item.available_models()
        if self._models:
            self._model_edit = QLineEdit(item.model)
            sv_mod, sn_mod = item.prop_display.get("model", (False, False))
            self._model_sv, self._model_sn = _make_pair(sv_mod, sn_mod)
            self._grid.addWidget(QLabel("model"),  _MODEL_ROW, 0)
            self._grid.addWidget(self._model_edit, _MODEL_ROW, 1)
            self._grid.addWidget(self._model_sv,   _MODEL_ROW, 2, Qt.AlignCenter)
            self._grid.addWidget(self._model_sn,   _MODEL_ROW, 3, Qt.AlignCenter)
            self._params_start = _MODEL_ROW + 1
        else:
            self._model_edit = None
            self._model_sv = self._model_sn = None
            self._params_start = _MODEL_ROW

        # what the dialect adds (the scene's properties_extra hook): keys
        # shown but not editable, and a descend target of its own
        extra = extra or {}
        self._fixed = tuple(extra.get("fixed", ()))
        if self._model_edit is not None and "model" in self._fixed:
            # a filter block of a system diagram: the model is its design,
            # changed by Design... (Anton, 2026-11-19: a typed model named
            # a design that did not exist)
            self._model_edit.setReadOnly(True)
            self._model_edit.setToolTip("The design of the block: Design\u2026 changes it")
        # Dynamic params rows
        self._param_edits:   dict[str, QLineEdit] = {}
        self._param_sv:      dict[str, QCheckBox] = {}
        self._param_sn:      dict[str, QCheckBox] = {}
        self._param_widgets: list[QWidget]        = []
        self._params_count:  int                  = 0
        # Dynamic refs rows (live inside self._grid after params)
        self._ref_edits:     list[QLineEdit]      = []
        self._ref_sv_checks: list[QCheckBox]      = []
        self._ref_sn_checks: list[QCheckBox]      = []
        self._ref_widgets:   list[QWidget]        = []
        current_model = self._model_edit.text() if self._model_edit else item.model
        self._rebuild_params(current_model, item.params, item.prop_display)
        self._rebuild_refs(current_model, item.refs, item.prop_display)

        outer.addLayout(self._grid)

        # ── orientation section ───────────────────────────────────────────────
        outer.addWidget(_hline())
        orient = QGridLayout()

        self._rotation_combo = QComboBox()
        self._rotation_combo.addItems(["0°", "90°", "180°", "270°"])
        _rot = round(item.rotation()) % 360
        self._rotation_combo.setCurrentIndex(_rot // 90)
        orient.addWidget(QLabel("Rotation"),          0, 0)
        orient.addWidget(self._rotation_combo,         0, 1)

        self._hflip_cb = QCheckBox()
        self._hflip_cb.setChecked(item.h_flip)
        orient.addWidget(QLabel("Mirror horizontal"), 1, 0)
        orient.addWidget(self._hflip_cb,              1, 1)

        self._vflip_cb = QCheckBox()
        self._vflip_cb.setChecked(item.v_flip)
        orient.addWidget(QLabel("Mirror vertical"),   2, 0)
        orient.addWidget(self._vflip_cb,              2, 1)

        outer.addLayout(orient)

        # ── descend hierarchy (subcircuit blocks only) ──────────────────────────
        # An X block's source schematic is part of the subcircuit package in
        # the project lib/ (legacy sch/ still searched — Anton, 2026-08-05);
        # descending opens it in a new editable window.
        self._descend_path: Path | None = None
        # ── another symbol for this component (Anton, 2026-09-27) ───────────
        self._symbol_change: "tuple | None" = None
        self._library = library
        if library is not None:
            from .change_symbol_dialog import candidates
            others = [n for n in candidates(item, library) if n != item.symbol_name]
            btn = QPushButton("Change symbol…")
            if others:
                btn.clicked.connect(self._change_symbol)
            else:
                btn.setEnabled(False)
                btn.setToolTip("No other symbol with this number of pins"
                               + ("" if item.prefix == "X" else " and this element type")
                               + " in the library")
            outer.addWidget(btn)
        if item.prefix == "X":
            # the extension follows the schematic TYPE (Anton, 2026-08-04:
            # subcircuits work for both dialects; only extensions differ)
            from .subcircuit import find_subckt_schematic
            src = find_subckt_schematic(item.model, sch_ext)
            btn = QPushButton("Descend into subcircuit")
            if src is not None:
                btn.clicked.connect(lambda: self._descend(src))
            else:
                btn.setEnabled(False)
                btn.setToolTip("Source schematic not found: "
                               f"lib/{item.model}{sch_ext}")
            outer.addWidget(btn)

        descend = extra.get("descend")
        if descend is not None:
            text, src, tip = descend
            btn = QPushButton(text)
            if src is not None:
                btn.clicked.connect(lambda _=False, p=Path(src): self._descend(p))
            else:
                btn.setEnabled(False)
            if tip:
                btn.setToolTip(tip)
            outer.addWidget(btn)
        # ``actions``: ``[(button text, function), ...]`` of the dialect, each
        # a dialog of its own on the component (the design of a filter
        # block, 2026-11-18): the button closes this dialog without applying
        # its rows and runs the function once the dialog has returned
        for text, fn in extra.get("actions", ()):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, f=fn: self._run_action(f))
            outer.addWidget(btn)

        # ``views``: ``[(button text, function), ...]`` of the dialect, each
        # a read-only window on the component. The dialog stays open and its
        # rows are kept, which ``actions`` do not do.
        for text, fn in extra.get("views", ()):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, f=fn: f())
            outer.addWidget(btn)

        if editor is not None:
            outer.addWidget(_hline())
            stim_btn = QPushButton(editor[0])
            stim_btn.clicked.connect(self._open_editor)
            outer.addWidget(stim_btn)

        # DC operating-point back-annotation — offered for independent
        # V-sources and inductors on NGspice schematics (i(<refdes>) is an
        # MNA unknown, so it is always available in an op run).
        if offer_dc_current:
            outer.addWidget(_hline())
            self._dc_cb = QCheckBox("Show DC operating current")
            self._dc_cb.setChecked(
                item.prop_display.get("dc_current", (False, False))[0])
            self._dc_cb.setToolTip(
                "Places an 'I: <value>' text on the canvas; the value is\n"
                "updated after an operating-point (op) run.  NGspice sign\n"
                "convention: current INTO the + terminal — a source driving\n"
                "a load reads negative.")
            outer.addWidget(self._dc_cb)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        frame.addWidget(buttons)
        fit_to_screen(self, self._scroll)

    def _change_symbol(self) -> None:
        from .change_symbol_dialog import ChangeSymbolDialog
        dlg = ChangeSymbolDialog(self._item, self._library, self)
        if dlg.exec():
            sym = dlg.new_symbol()
            if sym is not None:
                self._symbol_change = (sym, dlg.reskinned_svg())

    def symbol_change(self) -> "tuple | None":
        """``(Symbol, svg_text)`` chosen with Change symbol…, or None. The
        svg text is the re-skinned subcircuit symbol to persist (None for a
        library symbol)."""
        return self._symbol_change

    def _descend(self, src: Path) -> None:
        """Close the dialog as OK does and signal the caller to open ``src``
        for editing: the caller applies the values first, then descends
        (Anton, 2026-11-21: "first apply values then descend"). Closing as
        Cancel was the first form and was REPLACED: a value typed before
        Descend was dropped without a word."""
        self._descend_path = src
        self.accept()

    def descend_path(self) -> "Path | None":
        return self._descend_path

    def _run_action(self, fn) -> None:
        from PySide6.QtCore import QTimer
        self.reject()
        QTimer.singleShot(0, fn)

    def _open_editor(self) -> None:
        self._editor[1](self._item)
        # The editor is the ONLY editor of its quantity: the NGspice V/I
        # symbols declare no value/ac/tran rows since 2026-11-07, so there
        # is no row to re-sync (the earlier _refresh_stimuli_rows kept two
        # editors of one quantity consistent - REMOVED).

    # ── helpers ───────────────────────────────────────────────────────────────

    def _rebuild_params(
        self,
        model_name: str,
        existing_values: dict[str, str],
        existing_display: dict[str, tuple[bool, bool]],
    ) -> None:
        for w in self._param_widgets:
            self._grid.removeWidget(w)
            w.deleteLater()
        self._param_widgets.clear()
        self._param_edits.clear()
        self._param_sv.clear()
        self._param_sn.clear()

        param_keys = (list(self._item.default_params().keys())
                      or list(fixed_params_for_symbol(self._item.symbol_name).keys()))
        for i, name in enumerate(param_keys):
            row = self._params_start + i
            sv_val, sn_val = existing_display.get(name, (True, False) if name == "value" else (False, False))
            lbl  = QLabel(name)
            edit = QLineEdit(strip_braces(existing_values.get(name, "")))
            if name in self._fixed:
                edit.setReadOnly(True)       # set by the dialect, not typed
                edit.setToolTip("Set when the block was placed")
            sv, sn = _make_pair(sv_val, sn_val)
            self._grid.addWidget(lbl,  row, 0)
            self._grid.addWidget(edit, row, 1)
            self._grid.addWidget(sv,   row, 2, Qt.AlignCenter)
            self._grid.addWidget(sn,   row, 3, Qt.AlignCenter)
            self._param_widgets.extend([lbl, edit, sv, sn])
            self._param_edits[name] = edit
            self._param_sv[name]    = sv
            self._param_sn[name]    = sn
        self._params_count = len(param_keys)

    def _rebuild_refs(self, model_name: str, existing: list[str],
                      existing_display: dict | None = None) -> None:
        if existing_display is None:
            existing_display = self._item.prop_display
        for w in self._ref_widgets:
            self._grid.removeWidget(w)
            w.deleteLater()
        self._ref_widgets.clear()
        self._ref_edits.clear()
        self._ref_sv_checks.clear()
        self._ref_sn_checks.clear()

        n = self._item.ref_count()
        start = self._params_start + self._params_count
        for i in range(n):
            key  = f"ref {i + 1}"
            row  = start + i
            sv_val, sn_val = existing_display.get(key, (True, False))
            lbl  = QLabel(key)
            edit = QLineEdit(existing[i] if i < len(existing) else "")
            sv, sn = _make_pair(sv_val, sn_val)
            self._grid.addWidget(lbl,  row, 0)
            self._grid.addWidget(edit, row, 1)
            self._grid.addWidget(sv,   row, 2, Qt.AlignCenter)
            self._grid.addWidget(sn,   row, 3, Qt.AlignCenter)
            self._ref_widgets.extend([lbl, edit, sv, sn])
            self._ref_edits.append(edit)
            self._ref_sv_checks.append(sv)
            self._ref_sn_checks.append(sn)

    # ── apply ─────────────────────────────────────────────────────────────────

    def apply(self) -> None:
        self._item.instance_id = self._ref_edit.text().strip()

        disp: dict[str, tuple[bool, bool]] = {}
        disp["refdes"] = (self._ref_sv.isChecked(), self._ref_sn.isChecked())

        if self._model_edit is not None:
            self._item.model = self._model_edit.text().strip()
            disp["model"] = (self._model_sv.isChecked(), self._model_sn.isChecked())

        # The rows are authoritative ONLY for the keys they show. Keys
        # owned by another editor - the stimuli dialog's dc/ac/tran and its
        # internal _<wf>_* bookkeeping - are preserved. A wholesale rebuild
        # from the rows alone silently dropped them (Anton, 2026-07-12:
        # OK-ing the properties dialog after editing stimuli lost them).
        new_params = {k: v for k, v in self._item.params.items()
                      if k not in self._param_edits}
        new_params.update({n: strip_braces(e.text())
                           for n, e in self._param_edits.items()})
        self._item.params = new_params
        for name in self._param_sv:
            disp[name] = (self._param_sv[name].isChecked(),
                          self._param_sn[name].isChecked())

        self._item.refs = [e.text().strip() for e in self._ref_edits]
        for i in range(len(self._ref_edits)):
            key = f"ref {i + 1}"
            disp[key] = (self._ref_sv_checks[i].isChecked(),
                         self._ref_sn_checks[i].isChecked())

        # DC-current annotation: from the checkbox when offered, otherwise
        # preserved (apply() replaces prop_display wholesale).
        if self._dc_cb is not None:
            disp["dc_current"] = (self._dc_cb.isChecked(), False)
        elif "dc_current" in self._item.prop_display:
            disp["dc_current"] = self._item.prop_display["dc_current"]

        self._item.setRotation(self._rotation_combo.currentIndex() * 90)
        self._item.h_flip = self._hflip_cb.isChecked()
        self._item.v_flip = self._vflip_cb.isChecked()
        self._item.apply_transform()

        self._item._save_label_offsets()
        # Same rule for the display flags: keep entries for keys this
        # dialog has no checkbox for (the stimuli dc/ac/tran flags).
        for key, flags in self._item.prop_display.items():
            if key not in disp:
                disp[key] = flags
        self._item.prop_display = disp
        self._item.update_labels()


# ── helpers ───────────────────────────────────────────────────────────────────

def _hline() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setFrameShadow(QFrame.Sunken)
    return line


def _make_pair(sv_checked: bool, sn_checked: bool) -> tuple[QCheckBox, QCheckBox]:
    """
    Create a linked (show-value, show-name) checkbox pair.
    'show name' is disabled whenever 'show value' is off.
    """
    sv = QCheckBox()
    sn = QCheckBox()
    sv.setChecked(sv_checked)
    sn.setChecked(sn_checked)
    sn.setEnabled(sv_checked)

    def _on_sv(state):
        enabled = bool(state)
        sn.setEnabled(enabled)
        if not enabled:
            sn.setChecked(False)

    sv.stateChanged.connect(_on_sv)
    return sv, sn
