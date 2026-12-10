"""The averaged spectrum of a system diagram:
``SP1 = sl.runSpectrum("<stem>", [...], ...)`` (Anton, 2026-12-10).

One dialog writes one instruction. Its run fields are those of the system
run dialog and its spectrum fields those of the spectrum dialog. The
record of the first run is stored in the result, so the dialog writes its
trace set, ``TR1 = SP1.record.traces``, as the system run dialog does for
a run.

A choice inside the spectrum dialog, between a stored run and a new
averaging run, was considered and REJECTED (Anton, 2026-12-10).
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QSpinBox

from .instr_file import literal
from .spectrum_dialog import (DENSITIES, SpectrumFields, spectrum_arguments)
from .system_dialect import SystemRunDialog

_SPECTRUM_ARGS = ("window", "order", "start", "stop", "density")


class AveragedSpectrumDialog(SpectrumFields, SystemRunDialog):
    """Create or edit one ``sl.runSpectrum()`` statement."""

    TITLE = "Averaged spectrum"
    FUNC = "runSpectrum"
    PREFIX = "SP"
    RECORD = ".record"
    STORE_LABEL = "Also store:"
    PANEL_ATTRIBUTE = "_averaged_spectrum_dlg"

    # the arguments of runSpectrum after the script and the signals, in the
    # order of its signature
    _RUN_ARGS = ("signals", "ticks", "t_end", "averages", "store", "window",
                 "order", "start", "stop", "density", "jit", "results", "stem",
                 "params", "step")
    _MODELLED = ("signals", "ticks", "t_end", "averages", "store", "window",
                 "order", "start", "stop", "density", "jit", "params", "step")

    # ── the added fields ──────────────────────────────────────────────────

    def _add_signal_rows(self, form, signals) -> None:
        self._spectrum_signals = QListWidget()
        self._spectrum_signals.setToolTip("The signals to transform. They lie "
                                          "in one clock domain")
        for name in signals:
            self._add_spectrum_signal(name)
        form.addRow("Spectrum of:", self._spectrum_signals)

    def _add_spectrum_signal(self, name) -> None:
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        self._spectrum_signals.addItem(item)

    def _add_option_rows(self, form) -> None:
        self._resume.hide()                # an averaged run is not resumed
        self._signals.setToolTip("Further signals to keep in the record of "
                                 "the first run, not transformed")
        self._averages = QSpinBox()
        self._averages.setRange(1, 10000)
        self._averages.setValue(16)
        self._averages.setToolTip("The number of runs of the system, each with "
                                  "other noise")
        form.addRow("Averages:", self._averages)
        # an amplitude spectrum, complex, has no average over runs
        densities = [d for d in DENSITIES if d[1] is not False]
        for label, widget in self._make_spectrum_widgets(densities):
            form.addRow(label, widget)

    def _update(self, *_args) -> None:
        """The spectrum fields call this; this dialog has no preview."""

    def _extra_widgets(self) -> tuple:
        return (self._spectrum_signals, self._averages, self._window,
                self._order, self._density, self._start, self._stop)

    # ── loading ───────────────────────────────────────────────────────────

    def _reset_extra(self) -> None:
        for i in range(self._spectrum_signals.count()):
            self._spectrum_signals.item(i).setCheckState(Qt.CheckState.Unchecked)
        self._averages.setValue(16)
        self._load_spectrum_fields({})

    def _load_extra(self, value, kw) -> None:
        signals = value("signals", lambda v: isinstance(v, str) or (
            isinstance(v, (list, tuple)) and all(isinstance(n, str) for n in v)))
        signals = [signals] if isinstance(signals, str) else list(signals or [])
        self._spectrum_signals.setEnabled("signals" not in self._verbatim)
        names = [self._spectrum_signals.item(i).text()
                 for i in range(self._spectrum_signals.count())]
        for name in signals:
            if name not in names and name in self._refs:
                self._add_spectrum_signal(name)
        for i in range(self._spectrum_signals.count()):
            item = self._spectrum_signals.item(i)
            item.setCheckState(Qt.CheckState.Checked if item.text() in signals
                               else Qt.CheckState.Unchecked)

        averages = value("averages", lambda v: isinstance(v, int)
                         and not isinstance(v, bool) and v >= 1)
        # absent: the default of runSpectrum is one run
        self._averages.setValue(averages or 1)
        self._averages.setEnabled("averages" not in self._verbatim)

        fits = {"window": lambda v: isinstance(v, str),
                "order": lambda v: isinstance(v, (int, float))
                and float(v).is_integer() and 1 <= v <= 32,
                "start": lambda v: isinstance(v, str),
                "stop": lambda v: isinstance(v, str),
                "density": lambda v: v is True or v == "amplitude"}
        fields = {}
        for key in _SPECTRUM_ARGS:
            found = value(key, fits[key])
            if found is not None:
                fields[key] = found
        self._load_spectrum_fields(fields)
        for key, widget in zip(_SPECTRUM_ARGS, (self._window, self._order,
                                                self._start, self._stop,
                                                self._density)):
            if key in self._verbatim:
                widget.setEnabled(False)

    # ── writing ───────────────────────────────────────────────────────────

    def spectrum_signals(self) -> list:
        return [self._spectrum_signals.item(i).text()
                for i in range(self._spectrum_signals.count())
                if self._spectrum_signals.item(i).checkState()
                == Qt.CheckState.Checked]

    def _signal_arguments(self) -> list:
        return [self._verbatim.get("signals") or repr(self.spectrum_signals())]

    def _store_argument(self) -> str:
        if "store" in self._verbatim:
            return self._verbatim["store"]
        return repr(self.stored()) if self.stored() else ""

    def _has_record(self) -> bool:
        return True                    # the transformed signals are kept too

    def _extra_arguments(self) -> list:
        kept = self._verbatim
        parts = []
        if "averages" in kept:
            parts.append("averages=%s" % kept["averages"])
        elif self._averages.value() > 1:
            parts.append("averages=%d" % self._averages.value())
        shown = spectrum_arguments(self._window.currentText(),
                                   self._order.value(),
                                   self._density.currentData(),
                                   self._start.text(), self._stop.text(),
                                   default_density=True)
        parts += [p for p in shown if p.split("=")[0] not in kept]
        parts += ["%s=%s" % (k, kept[k]) for k in _SPECTRUM_ARGS if k in kept]
        return parts

    def _extra_error(self) -> str:
        if "signals" not in self._verbatim and not self.spectrum_signals():
            return "Tick at least one signal to transform."
        if "start" in self._verbatim or "stop" in self._verbatim:
            return ""
        return self._limits_reason()
