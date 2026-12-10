from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QLayout,
    QLineEdit, QCheckBox, QDialogButtonBox, QLabel, QRadioButton,
)
from PySide6.QtCore import Qt
from .sizing import chars


class NetLabelDialog(QDialog):
    """The properties of a net (Specs 18.12).

    Two of them are the user's: the NAME, which is the signal name of
    the diagram and the key of its trace, and the LABEL, free text for
    plotting, offered with *offer_label*. The rest are DERIVED from the
    driving output and are shown without being editable (*properties*,
    from system_dialect.net_properties): the data type, which the symbol
    gives, and the update rate, the slope and the range, which the
    engine resolves from the wires and which therefore come from the
    most recent run.
    """

    def __init__(self, current_name: str | None, display: bool,
                 locked: bool = False, offer_dc: bool = False,
                 show_dc: bool = False, offer_label: bool = False,
                 label: str = "", properties: dict | None = None,
                 parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Net Label")
        self.setMinimumWidth(chars(self, 40))
        outer = QVBoxLayout()
        outer.setSizeConstraint(QLayout.SetFixedSize)
        self.setLayout(outer)

        form = QFormLayout()
        self._name_edit = QLineEdit(current_name or "")

        if locked:
            self._name_edit.setEnabled(False)   # disables input and greys out reliably
            form.addRow("Net name (port):", self._name_edit)
            outer.addLayout(form)
            note = QLabel("Name is set by the connected port and cannot be changed.")
            note.setWordWrap(True)
            note.setAlignment(Qt.AlignLeft)
            note.setStyleSheet("color: grey; font-style: italic;")
            outer.addWidget(note)
        else:
            self._name_edit.setPlaceholderText("leave blank for auto-number")
            form.addRow("Net name:", self._name_edit)
            outer.addLayout(form)

        self._label_edit = QLineEdit(label or "")
        if offer_label:
            self._label_edit.setPlaceholderText("free text, for plotting")
            self._label_edit.setToolTip(
                "The label of the net (Specs 18.12.1): the text a plot puts\n"
                "on its trace. The NAME above is the signal name of the\n"
                "diagram and the key of the trace; this is free text.")
            form.addRow("Label (plots):", self._label_edit)

        self._display_cb = QCheckBox("Display net name on schematic")
        self._display_cb.setChecked(display)
        outer.addWidget(self._display_cb)
        # Typing a name checks "Display" (Anton, 2026-10-23): a name that is
        # not shown is invisible on the canvas and only the netlist knows
        # it. The user can still uncheck it before OK.
        self._name_edit.textEdited.connect(
            lambda text: self._display_cb.setChecked(True) if text.strip() else None)

        # DC operating-point back-annotation — NGspice schematics only.
        self._dc_cb = QCheckBox("Show DC operating voltage")
        self._dc_cb.setChecked(show_dc)
        self._dc_cb.setToolTip(
            "Places a 'V: <value>' text on this wire segment; the value is\n"
            "updated after an operating-point (op) run and greyed when the\n"
            "schematic changed since that run.")
        if offer_dc:
            outer.addWidget(self._dc_cb)

        # the derived properties: shown, never edited (Specs 18.12.2)
        if properties is not None:
            shown = QFormLayout()
            unknown = "not resolved yet: run the diagram"
            rows = [("Driven by:", properties.get("driver")),
                    ("Data type:", properties.get("type")),
                    ("Update rate:", properties.get("rate")),
                    ("Carries a slope:",
                     None if properties.get("slope") is None
                     else ("yes" if properties["slope"] else "no")),
                    ("Range:", properties.get("range") or
                     (None if not properties.get("ran") else "unbounded"))]
            for title, value in rows:
                field = QLabel(str(value) if value else unknown)
                if not value:
                    field.setStyleSheet("color: grey; font-style: italic;")
                shown.addRow(title, field)
            note = QLabel("Derived from the driving output, not editable.")
            note.setStyleSheet("color: grey; font-style: italic;")
            outer.addLayout(shown)
            outer.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        if not locked:
            self._name_edit.setFocus()
        else:
            self._display_cb.setFocus()

    def net_name(self) -> str | None:
        text = self._name_edit.text().strip()
        return text if text else None

    def display(self) -> bool:
        return self._display_cb.isChecked()

    def plot_label(self) -> str:
        return self._label_edit.text().strip()

    def show_dc(self) -> bool:
        return self._dc_cb.isChecked()


class NetConflictDialog(QDialog):
    """Two named nets were just joined into one. The user picks the name
    the net keeps; the other label disappears (Anton, 2026-10-23: direct
    feedback at the moment of the connection, a forced choice with radio
    buttons, as in Pulsonix). There is no Cancel: Undo reverts the
    connection itself."""

    def __init__(self, names: list, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Net names")
        outer = QVBoxLayout()
        outer.setSizeConstraint(QLayout.SetFixedSize)
        self.setLayout(outer)
        note = QLabel("This connection joins nets with different names.\n"
                      "Which name does the net keep? (Undo reverts the connection.)")
        note.setWordWrap(True)
        outer.addWidget(note)
        self._buttons = []
        for i, name in enumerate(names):
            rb = QRadioButton(name)
            rb.setChecked(i == 0)
            outer.addWidget(rb)
            self._buttons.append(rb)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        outer.addWidget(buttons)

    def chosen(self) -> str:
        for rb in self._buttons:
            if rb.isChecked():
                return rb.text()
        return self._buttons[0].text()
