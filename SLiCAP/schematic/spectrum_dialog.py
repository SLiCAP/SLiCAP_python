"""The spectrum instruction of a system run (SystemExtensionSpecs.md
17.11.5): ``SP1 = sl.makeSpectrum(R1.dataset("ref"), [...])``.

The statement makes ONE frequency-domain dataset from the stored signals
of one clock domain. It is a statement of its own, and not an option of
the run (Anton, 2026-12-01): the spectrum is then a source like any
other, so several trace sets and ``sl.measure()`` calls read the same
one, and the time record stays available beside it. An option on the
run dialog was considered and REJECTED for that reason, although it is
what the NGspice transient does with ``fft=``, which REPLACES its time
result. The exception is the AVERAGED spectrum (Anton, 2026-12-10):
``sl.runSpectrum()`` transforms every run at once, so that the records of
the runs are not kept (averaged_spectrum_dialog.py).

The signals of a run lie in clock domains, and the domain of a signal is
known only after a run (the manifest, as for the Traces dialog). Without
a run the dialog has nothing to offer and says so.

Only a statement the dialog can show COMPLETELY is offered under "Edit
existing": its data argument is ``<run>.dataset("<domain>")`` of a run of
the file, its signals are a list of names, and its other arguments are
literals. Anything else is left as the user wrote it. A "kept as
written" mechanism was considered and REJECTED here (2026-12-01): the
statement has no argument a field cannot show, so a statement that does
not fit was written by hand.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                               QGridLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QSpinBox, QVBoxLayout)

from .edit_note import EditNote
from .instr_file import bound_names, parse_calls, quoted
from .sizing import chars
from .trace_sources import file_sources, SYSTEM

#: The FFT windows the dialog offers: the names of the NGspice instruction,
#: which are the names of ``sl.fftWindow()`` as well, and the list of the
#: NGspice transient dialog. "hanning" is the default in both.
#: ``sl.fftWindow()`` accepts the aliases "bartlet", "triangle" and "none"
#: too. A second spelling of the same window in a combo box is noise.
WINDOWS = ["hanning", "rectangular", "bartlett", "blackman", "hamming",
           "flattop", "gaussian"]
DEFAULT_WINDOW = "hanning"


def spectrum_arguments(window=DEFAULT_WINDOW, order=None, density=False,
                       start="", stop="", default_density=False) -> list:
    """The keyword arguments of a spectrum that differ from their defaults,
    as source text: the window when it is not the default one, the order
    only with the gaussian, the density when it is not *default_density*,
    and a limit that is not empty. Shared by ``sl.makeSpectrum()`` and
    ``sl.runSpectrum()``, whose density defaults differ."""
    parts = []
    if window and window != DEFAULT_WINDOW:
        parts.append("window=" + quoted(window))
    if window == "gaussian" and order is not None:
        parts.append("order=%g" % float(order))
    if density != default_density:
        parts.append("density=" + (quoted(density) if isinstance(density, str)
                                   else repr(bool(density))))
    if str(start).strip():
        parts.append("start=" + quoted(str(start).strip()))
    if str(stop).strip():
        parts.append("stop=" + quoted(str(stop).strip()))
    return parts


def spectrum_line(name, run, domain, signals, window=DEFAULT_WINDOW,
                  order=None, density=False, start="", stop="") -> str:
    """The ``sl.makeSpectrum()`` statement, with every argument at its
    default left out: the window when it is the default one, the order
    unless the window is the gaussian, the density unless it is asked
    for, and a limit that is empty."""
    parts = ["%s.dataset(%s)" % (run, quoted(domain)),
             "[" + ", ".join(quoted(s) for s in signals) + "]"]
    parts += spectrum_arguments(window, order, density, start, stop)
    return "%s = sl.makeSpectrum(%s)" % (name, ", ".join(parts))


def _number(text):
    """*text* as a float in SLiCAP notation, or None when it is not one."""
    from SLiCAP.SLiCAPlex import _scale_float
    try:
        return _scale_float(str(text).strip())
    except ValueError:
        return None


def _is_run_of(source, stem) -> bool:
    """Whether the system run *source* runs the diagram *stem*."""
    from pathlib import Path
    from .instr_file import literal
    args = (source.entry or {}).get("args") or []
    return bool(args) and Path(str(literal(args[0], ""))).stem == stem


def system_runs(existing_text, section, stem="") -> dict:
    """``{name: Source}`` of the system runs of *existing_text* whose
    stored signals are known: the clock domain of a signal follows from
    the run, so a run that has not run yet offers nothing (the rule of
    2026-08-01). *stem* keeps the runs of one diagram, "" every run."""
    sources = file_sources(parse_calls(existing_text or ""),
                           dict(section or {}))
    return {name: source for name, source in sources.items()
            if source.kind == SYSTEM and source.domains
            and (not stem or _is_run_of(source, stem))}


def _data_source(src):
    """``(run, domain)`` of the data argument ``R1.dataset("ref")``, or
    None when the argument has another form."""
    import ast
    try:
        node = ast.parse(str(src).strip(), mode="eval").body
    except SyntaxError:
        return None
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "dataset"
            and isinstance(node.func.value, ast.Name)):
        return None
    if len(node.args) != 1 or node.keywords:
        return None
    arg = node.args[0]
    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
        return None
    return node.func.value.id, arg.value


def shown_spectra(calls, runs) -> list:
    """The ``makeSpectrum`` statements of the file the dialog can show
    completely, as ``(entry, run, domain, fields)``. *runs* are the system
    runs it knows."""
    from .instr_file import literal
    absent = object()
    out = []
    for entry in calls:
        if entry["func"] != "makeSpectrum" or not entry["assigned"]:
            continue
        args = list(entry["args"])
        if not args:
            continue
        where = _data_source(args[0])
        if where is None or where[0] not in runs:
            continue
        kw = dict(entry["kwargs"])
        for key, src in zip(("signals", "window", "order", "start", "stop"),
                            args[1:]):
            kw.setdefault(key, src)
        fields, fits = {}, True
        for key in ("signals", "window", "order", "density", "start", "stop"):
            if key not in kw:
                continue
            value = literal(kw[key], absent)
            if value is absent:
                fits = False
                break
            fields[key] = value
        extra = set(kw) - {"signals", "window", "order", "density",
                           "start", "stop"}
        signals = fields.get("signals")
        if not fits or extra or not isinstance(signals, (list, tuple)):
            continue
        if not all(isinstance(s, str) for s in signals):
            continue
        if fields.get("density", False) not in (False, True, "amplitude"):
            continue
        out.append((entry, where[0], where[1], fields))
    return out


#: the choices of "Result": the text and the value of density=
DENSITIES = (("amplitude spectrum (complex)", False),
             ("squared density per Hz", True),
             ("amplitude density per sqrt(Hz)", "amplitude"))


class SpectrumFields:
    """The fields of the spectrum arguments, for a dialog: window, order,
    result, start and stop time."""

    def _make_spectrum_widgets(self, densities=DENSITIES) -> list:
        """Create the widgets and return ``[(label, widget), ...]`` for the
        layout of the dialog. Their changes call ``self._update()``."""
        self._window = QComboBox()
        self._window.addItems(WINDOWS)
        self._window.currentTextChanged.connect(self._on_window)

        self._order = QSpinBox()
        self._order.setRange(1, 32)
        self._order.setValue(3)              # sl.fftWindow: 2.5, rounded up
        self._order.setToolTip("Standard deviations between the centre of the "
                               "window and its edge: a higher order is a "
                               "narrower window")
        self._order.setEnabled(False)
        self._order.valueChanged.connect(self._update)

        self._density = QComboBox()
        for text, value in densities:
            self._density.addItem(text, value)
        self._density.setToolTip("An amplitude spectrum takes mag(), phase() "
                                 "and dB_20(). A squared density takes "
                                 "dB_10() and the goal function RMS_NOISE(). "
                                 "An amplitude density takes dB_20()")
        self._density.currentIndexChanged.connect(self._update)

        self._start = QLineEdit()
        self._start.setPlaceholderText("the start of the record, e.g. 10m")
        self._start.textChanged.connect(self._update)
        self._stop = QLineEdit()
        self._stop.setPlaceholderText("the end of the record, e.g. 20m")
        self._stop.textChanged.connect(self._update)
        return [("Window:", self._window), ("Gaussian order:", self._order),
                ("Result:", self._density), ("Start time:", self._start),
                ("Stop time:", self._stop)]

    def _on_window(self, text) -> None:
        self._order.setEnabled(text == "gaussian" and self._window.isEnabled())
        self._update()

    def _load_spectrum_fields(self, fields) -> None:
        """Set the widgets from literal arguments; one that is absent gets
        the default of the widgets."""
        window = str(fields.get("window", DEFAULT_WINDOW))
        self._window.setCurrentText(window if window in WINDOWS
                                    else DEFAULT_WINDOW)
        order = fields.get("order")
        self._order.setValue(3 if order is None else int(round(float(order))))
        self._density.setCurrentIndex(
            max(0, self._density.findData(fields.get("density",
                                                     self._density.itemData(0)))))
        self._start.setText(str(fields.get("start", "") or ""))
        self._stop.setText(str(fields.get("stop", "") or ""))
        self._order.setEnabled(self._window.currentText() == "gaussian")

    def _limits_reason(self) -> str:
        """Why the start and stop time cannot be used, "" when they can."""
        limits = []
        for label, field in (("Start time", self._start), ("Stop time", self._stop)):
            text = field.text().strip()
            if not text:
                limits.append(None)
                continue
            value = _number(text)
            if value is None:
                return "%s: %r is not a number." % (label, text)
            limits.append(value)
        if None not in limits and limits[0] >= limits[1]:
            return "The start time must lie before the stop time."
        return ""


class SpectrumDialog(SpectrumFields, QDialog):
    """Create or edit one ``sl.makeSpectrum()`` statement.

    *existing_text* is the instruction file, *section* its manifest
    section (``design_data.manifest_section``), which holds the clock
    domains and the stored signals of every run, and *stem* limits the
    runs to those of one diagram ("" for every run of the file).
    """

    def __init__(self, existing_text="", section=None, parent=None, stem=""):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Spectrum")
        self.setMinimumWidth(chars(self, 72))
        self._existing_text = existing_text or ""
        self._taken = bound_names(self._existing_text)
        self._runs = system_runs(self._existing_text, section, stem)
        self._spectra = shown_spectra(parse_calls(self._existing_text),
                                      self._runs)

        outer = QVBoxLayout(self)
        from .doc_link import help_label
        outer.addWidget(help_label(
            "Composes <code>sl.makeSpectrum()</code>: the spectrum of the "
            "stored signals of one clock domain",
            "GUI/plots/plots.html", "spectrum-of-a-system-run",
            "help: spectrum"))
        grid = QGridLayout()
        outer.addLayout(grid)
        row = 0

        grid.addWidget(QLabel("Edit existing:"), row, 0)
        self._edit = QComboBox()
        self._edit.addItem("(new spectrum)")
        self._edit.addItems([e[0]["name"] for e in self._spectra])
        grid.addWidget(self._edit, row, 1)
        row += 1

        grid.addWidget(QLabel("Dataset name:"), row, 0)
        self._name = QLineEdit(self._free_name())
        self._note = EditNote(self._existing_text)
        self._note.follow(self._name, self._free_name)
        self._name.textChanged.connect(self._update)
        grid.addWidget(self._name, row, 1)
        row += 1

        grid.addWidget(QLabel("System run:"), row, 0)
        self._run = QComboBox()
        self._run.addItems(list(self._runs))
        grid.addWidget(self._run, row, 1)
        row += 1

        grid.addWidget(QLabel("Clock domain:"), row, 0)
        self._domain = QComboBox()
        grid.addWidget(self._domain, row, 1)
        row += 1

        grid.addWidget(QLabel("Signals:"), row, 0)
        self._signals = QListWidget()
        self._signals.setToolTip("The stored signals of this clock domain. A "
                                 "spectrum has no meaning for every signal: a "
                                 "counter or a wrap count is not a waveform")
        self._signals.itemChanged.connect(self._update)
        grid.addWidget(self._signals, row, 1)
        row += 1

        for label, widget in self._make_spectrum_widgets():
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(widget, row, 1)
            row += 1

        self._preview = QLabel("")
        self._preview.setWordWrap(True)
        self._preview.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._preview.setStyleSheet("font-family: monospace;")
        outer.addWidget(self._preview)
        self._why = QLabel("")
        self._why.setWordWrap(True)
        self._why.setStyleSheet("color: #b34700; font-size: 9pt;")
        outer.addWidget(self._why)
        outer.addWidget(self._note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._ok = buttons.button(QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._run.currentIndexChanged.connect(self._on_run)
        self._domain.currentIndexChanged.connect(self._on_domain)
        self._edit.currentIndexChanged.connect(self._on_load_existing)
        self._on_run()
        if self._spectra:
            self._edit.setCurrentIndex(len(self._spectra))   # the last one

    # ── the choices ───────────────────────────────────────────────────────

    def _free_name(self) -> str:
        from .traces_dialog import next_name
        return next_name("SP", self._taken)

    def _on_run(self, *_args) -> None:
        """The domains of the chosen run."""
        source = self._runs.get(self._run.currentText())
        self._domain.blockSignals(True)
        self._domain.clear()
        if source is not None:
            self._domain.addItems(list(source.domains))
        self._domain.blockSignals(False)
        self._on_domain()

    def _on_domain(self, *_args) -> None:
        """The stored signals of the chosen domain, none of them ticked."""
        source = self._runs.get(self._run.currentText())
        signals = source.domains.get(self._domain.currentText(), []) if source else []
        self._set_signals(signals, ())

    def _set_signals(self, signals, checked) -> None:
        self._signals.blockSignals(True)
        self._signals.clear()
        for name in signals:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in checked
                               else Qt.CheckState.Unchecked)
            self._signals.addItem(item)
        self._signals.blockSignals(False)
        self._update()

    def _on_load_existing(self, idx: int) -> None:
        """Prefill from a spectrum of the file, or back to a new one."""
        if idx <= 0:
            self._note.stop()
            self._update()
            return
        entry, run, domain, fields = self._spectra[idx - 1]
        self._run.setCurrentText(run)
        self._domain.setCurrentText(domain)
        source = self._runs.get(run)
        known = source.domains.get(domain, []) if source else []
        signals = [str(s) for s in fields.get("signals", [])]
        # a signal the run no longer stores stays in the list, ticked: the
        # statement says what it reads, and dropping it silently would
        # change the statement the dialog was asked to show
        self._set_signals(known + [s for s in signals if s not in known],
                          set(signals))
        self._load_spectrum_fields(fields)
        self._note.start(entry["name"])
        self._update()

    # ── what the fields give ──────────────────────────────────────────────

    def signals(self) -> list:
        return [self._signals.item(i).text()
                for i in range(self._signals.count())
                if self._signals.item(i).checkState() == Qt.CheckState.Checked]

    def editing(self) -> tuple:
        """The spectrum loaded with "Edit existing", for
        InstrEditor.put_dialog_result."""
        return self._note.names()

    def loaded(self) -> dict:
        return self._note.loaded()

    def reason(self) -> str:
        """Why the statement cannot be written, "" when it can."""
        import keyword
        name = self._name.text().strip()
        if not name.isidentifier() or keyword.iskeyword(name):
            return "The dataset name %r is not a Python name." % name
        if not self.editing() and name in self._taken:
            return ("%s is already used in the instruction file. To change "
                    "that spectrum, choose it under Edit existing." % name)
        if not self._run.currentText():
            return "The file has no system run whose signals are known."
        if not self._domain.currentText():
            return "Choose the clock domain of the signals."
        if not self.signals():
            return "Tick at least one signal to transform."
        return self._limits_reason()

    def generated_snippet(self) -> str:
        """The statement, or "" when a field is wrong: nothing is written
        while an argument is not usable."""
        if self.reason():
            return ""
        return spectrum_line(self._name.text().strip(),
                             self._run.currentText(),
                             self._domain.currentText(),
                             self.signals(),
                             window=self._window.currentText(),
                             order=self._order.value(),
                             density=self._density.currentData(),
                             start=self._start.text(),
                             stop=self._stop.text())

    def _update(self, *_args) -> None:
        snippet = self.generated_snippet()
        reason = self.reason()
        self._preview.setText(snippet)
        self._why.setText(reason)
        self._why.setVisible(bool(reason))
        allowed = self._note.check(snippet)
        self._ok.setEnabled(bool(snippet) and allowed)
