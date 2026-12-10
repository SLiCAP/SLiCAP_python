"""Instruction -> Import data file...: read a data file of csv/ into the
instruction file (CSVDATA.md D.3, Anton, 2026-12-05).

A data file holds one run that a project script computed, written with
``sl.dataset2csv()``. The dialog lists the data files of csv/, recognised
by their signature, with their abscissa, signals, units and parameters, and
writes ``NAME = sl.csv2dataset("<file>")``. The trace dialog offers the same
files as sources and writes that line itself, so this entry is not needed
for a trace; it names the data for the expert who uses it in a script.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLabel,
                               QListWidget, QLineEdit, QDialogButtonBox)

from .instr_file import quoted, bound_names


def data_file_summary(path) -> str:
    """The header of the data file *path* in a few lines of text, or the
    reason it cannot be read."""
    from SLiCAP.SLiCAPtraces import data_file_info
    try:
        x_name, signals, units, params = data_file_info(str(path))
    except (OSError, ValueError) as err:
        return str(err)

    def with_unit(name):
        return "{0} [{1}]".format(name, units[name]) if units.get(name) else name

    lines = ["Abscissa: " + with_unit(x_name),
             "Signals: " + ", ".join(with_unit(s) for s in signals)]
    if params:
        lines.append("Parameters: " + ", ".join(
            "{0} = {1:g}".format(k, v) for k, v in params.items()))
    return "\n".join(lines)


class DataFileDialog(QDialog):
    """Pick one data file of *csv_dir* and the name to read it into."""

    def __init__(self, csv_dir: str, instr_text: str = "", parent=None):
        super().__init__(parent)
        from .design_data_panel import find_data_csvs
        self.setWindowTitle("Import data file")
        self._csv_dir = Path(csv_dir)
        self._taken = bound_names(instr_text or "")
        lay = QVBoxLayout(self)
        lab = QLabel("Data files in csv/, written by sl.dataset2csv() in a "
                     "project script:")
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self._list = QListWidget()
        for path in find_data_csvs(self._csv_dir):
            self._list.addItem(path.name)
        lay.addWidget(self._list, 1)
        self._info = QLabel("")
        self._info.setWordWrap(True)
        lay.addWidget(self._info)
        form = QFormLayout()
        self._name = QLineEdit()
        form.addRow("Read into:", self._name)
        lay.addLayout(form)
        self._error = QLabel("")
        self._error.setStyleSheet("color: #b00020;")
        lay.addWidget(self._error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self._ok = buttons.button(QDialogButtonBox.Ok)
        self._list.currentTextChanged.connect(self._on_file)
        self._name.textChanged.connect(self._validate)
        if self._list.count():
            self._list.setCurrentRow(0)
        else:
            self._info.setText("No data file in " + str(self._csv_dir))
        self._validate()

    def _on_file(self, file: str):
        from SLiCAP.SLiCAPtraces import data_var_name
        self._info.setText(data_file_summary(self._csv_dir / file) if file else "")
        if file:
            self._name.setText(data_var_name(file))

    def name_error(self) -> str:
        """Why the name cannot be used, or ""."""
        name = self._name.text().strip()
        if not name.isidentifier():
            return "The name must be a Python identifier."
        if name in self._taken:
            return "The instruction file already uses the name {0}.".format(name)
        return ""

    def _validate(self, *_args):
        error = self.name_error() if self._list.currentItem() else ""
        self._error.setText(error)
        self._ok.setEnabled(self._list.currentItem() is not None and not error)

    def generated_snippet(self) -> str:
        item = self._list.currentItem()
        if item is None:
            return ""
        return "{0} = sl.csv2dataset({1})".format(self._name.text().strip(),
                                                  quoted(item.text()))
