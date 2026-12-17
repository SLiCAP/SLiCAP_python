"""Viewer of the Python code behind a block of a system diagram.

The dialog only shows what it is given: a list of ``(title, text)``
from ``SLiCAP.system.program.block_code`` and the parameters of the
placed block. Where the code comes from is not its business."""

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTabWidget, QPlainTextEdit,
    QPushButton, QApplication, QWidget, QFormLayout, QLineEdit,
)
from PySide6.QtGui import QFontDatabase
from PySide6.QtCore import Qt

from .sizing import chars


class BlockCodeDialog(QDialog):
    """Read-only tabs of source text. One tab per title. Copy puts the
    text of the shown tab on the clipboard."""

    def __init__(self, title, parts, summary="", parent=None, front_tabs=()):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(title)
        self.resize(chars(self, 100), chars(self, 40) * 2)
        outer = QVBoxLayout(self)
        if summary:
            label = QLabel(summary)
            label.setWordWrap(True)
            outer.addWidget(label)
        self._tabs = QTabWidget()
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        for name, widget in front_tabs:
            self._tabs.addTab(widget, name)
        for name, text in parts:
            editor = QPlainTextEdit(text)
            editor.setReadOnly(True)
            editor.setFont(mono)
            editor.setLineWrapMode(QPlainTextEdit.NoWrap)
            self._tabs.addTab(editor, name)
        outer.addWidget(self._tabs, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        copy = QPushButton("Copy")
        copy.clicked.connect(self._copy)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        close.setDefault(True)
        row.addWidget(copy)
        row.addWidget(close)
        outer.addLayout(row)

    def _copy(self):
        widget = self._tabs.currentWidget()
        editor = widget if isinstance(widget, QPlainTextEdit) else widget.editor
        QApplication.clipboard().setText(editor.toPlainText())

    def titles(self):
        return [self._tabs.tabText(i) for i in range(self._tabs.count())]


class EquationTab(QWidget):
    """The difference equations of a filter with a field for every value the
    table of coefficients needs. Calculate hands the values to *calculate*,
    ``calculate(values, Ts) -> dict`` with ``text`` and ``error``, and shows
    the text. The tab knows nothing about filters: *fields* are the names of
    the values, *clock_field* is True when the clock period is asked as well,
    *parse* turns the text of a field into a number or None."""

    def __init__(self, fields, clock_field, calculate, parse, first=None, parent=None):
        super().__init__(parent)
        self._fields = {}
        self._clock = None
        self._calculate = calculate
        self._parse = parse
        outer = QVBoxLayout(self)
        if fields or clock_field:
            outer.addWidget(QLabel("Values, numbers in SLiCAP notation:"))
            form = QFormLayout()
            for name in fields:
                self._fields[name] = self._add_field(form, name)
            if clock_field:
                self._clock = self._add_field(form, "Clock period")
            outer.addLayout(form)
            button = QPushButton("Calculate")
            button.clicked.connect(self.refresh)
            row = QHBoxLayout()
            row.addWidget(button)
            row.addStretch(1)
            outer.addLayout(row)
        self.editor = QPlainTextEdit()
        self.editor.setReadOnly(True)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        outer.addWidget(self.editor, 1)
        self.editor.setPlainText(first or "Enter the values and press Calculate.")

    def _add_field(self, form, label):
        edit = QLineEdit()
        edit.returnPressed.connect(self.refresh)
        form.addRow(label, edit)
        return edit

    def refresh(self):
        """Read the fields, calculate and show the text or the error."""
        values = {}
        for name, edit in self._fields.items():
            values[name] = self._parse(edit.text())
            if values[name] is None:
                self.editor.setPlainText("%s: give a number." % name)
                return
        clock = None
        if self._clock is not None:
            clock = self._parse(self._clock.text())
            if clock is None:
                self.editor.setPlainText("Clock period: give a number.")
                return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = self._calculate(values, clock)
        finally:
            QApplication.restoreOverrideCursor()
        self.editor.setPlainText(found.get("text") or found.get("error") or "")
