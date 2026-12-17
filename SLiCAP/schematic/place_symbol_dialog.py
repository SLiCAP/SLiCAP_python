import html
from dataclasses import dataclass

from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QVBoxLayout, QLayout, QSizePolicy,
    QListWidget, QListWidgetItem, QPushButton, QLabel, QWidget,
)
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtCore import Qt, QByteArray, QSize
from PySide6.QtGui import QPalette

from .config import DEFAULT_ZOOM, GRID_SIZE
from .sizing import fix_chars

# Breathing space around the largest symbol inside the fixed preview area,
# measured in grid units at canvas scale (so it matches what 5 grid squares look
# like on the canvas).  Vertical is the value the layout guarantees above and
# below every symbol; horizontal is just a little side margin.
_PAD_GRID_V = 5
_PAD_GRID_H = 2


@dataclass
class Choice:
    """One entry of the picker.

    *key* names the entry and is what the list shows. *group* is the
    heading it is listed under, "" for none. *symbol* is the Symbol that
    the preview draws, None for an entry without a drawing. *text* is the
    description shown under the preview, in plain text. It replaces the
    description of the symbol when it is not empty."""
    key: str
    group: str = ""
    symbol: object = None
    text: str = ""


def library_choices(library) -> list:
    """The entries of a plain symbol picker: every symbol of *library*,
    sorted by name, without groups."""
    return [Choice(name, "", library.symbol(name)) for name in sorted(library.names)]


class PlaceSymbolDialog(QDialog):
    """
    Symbol picker for Circuit → Symbol… and for Place block.

    Scroll through the list to preview each entry.
    Double-click an entry to close the dialog and start placement.
    Escape or Cancel to dismiss without placing.

    Without *choices* the list holds the symbols of *library*. A caller
    that offers more than library symbols passes its own *choices*, and
    reads the entry that was picked from ``selected_choice()``.
    """

    def __init__(self, library, parent=None, pre_select: str | None = None,
                 choices: list | None = None, title: str = "Place Symbol",
                 prompt: str = "Select a symbol:"):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(title)
        self._library = library
        self._choices = library_choices(library) if choices is None else list(choices)
        self._by_key = {c.key: c for c in self._choices}
        self._selected: "Choice | None" = None

        outer = QVBoxLayout(self)
        body  = QHBoxLayout()
        outer.addLayout(body)

        # ── symbol list ───────────────────────────────────────────────────────
        list_col = QVBoxLayout()
        list_col.addWidget(QLabel(prompt))
        self._list = QListWidget()
        fix_chars(self._list, 22)
        group = None
        for choice in self._choices:
            if choice.group != group:
                group = choice.group
                if group:
                    head = QListWidgetItem("-- %s --" % group)
                    head.setFlags(Qt.ItemFlag.NoItemFlags)
                    self._list.addItem(head)
            self._list.addItem(QListWidgetItem(choice.key))
        list_col.addWidget(self._list)
        body.addLayout(list_col)

        # ── right side: graphic preview (top) and text info (bottom) ──────────
        preview_col = QVBoxLayout()
        # "Preview:" mirrors "Select a symbol:" on the left, so the preview area
        # lines up with the top of the list.
        preview_col.addWidget(QLabel("Preview:"))

        # ── part 1: SVG graphic, centered in a fixed preview area (canvas colour) ─
        # The widget is sized per symbol to the symbol's own extent × DEFAULT_ZOOM
        # (see _on_selection_changed), so it appears at the exact same pixels-per-
        # grid-unit as on the canvas at default zoom — never stretched or clipped.
        self._svg = QLabel()
        self._svg.setAlignment(Qt.AlignCenter)

        # The preview area has a FIXED width (the widest symbol plus side margin)
        # so the column does not jiggle horizontally as the selection scrolls.
        # Its HEIGHT is its content's: the SVG widget (resized per symbol in
        # _on_selection_changed) plus the vertical margins below — 5 grid units of
        # clearance above and below every symbol.  No border line: the symbol
        # simply sits on a field in the canvas background colour.
        max_w = 0.0
        for choice in self._choices:
            sym = choice.symbol
            if sym is None:
                continue
            _x, _y, w, _h = sym.select_box
            max_w = max(max_w, w)
        pad_h = int(_PAD_GRID_H * GRID_SIZE * DEFAULT_ZOOM)
        pad_v = int(_PAD_GRID_V * GRID_SIZE * DEFAULT_ZOOM)
        area_w = round(max_w * DEFAULT_ZOOM + 2 * pad_h)

        preview_area = QWidget()
        preview_area.setFixedWidth(area_w)
        preview_area.setAutoFillBackground(True)
        from .config import canvas_background
        pal = preview_area.palette()
        pal.setColor(QPalette.Window, canvas_background())   # as the canvas
        preview_area.setPalette(pal)
        # The vertical margins ARE the clearance.  Because the area's height comes
        # from its content this way, its minimumSizeHint correctly reports
        # symbol+clearance and propagates up — so the dialog's own minimum size
        # (SetMinimumSize, below) grows to fit it and the window can never be
        # shrunk until the symbol overlaps the description text.
        area_layout = QVBoxLayout(preview_area)
        area_layout.setContentsMargins(0, pad_v, 0, pad_v)
        area_layout.addWidget(self._svg, 0, Qt.AlignCenter)
        preview_col.addWidget(preview_area, 0, Qt.AlignLeft)

        # ── part 2: description + clickable info link ─────────────────────────
        # Left-aligned and word-wrapped: the label fills the column width, so
        # widening the window puts more characters per line.
        self._meta = QLabel()
        self._meta.setTextFormat(Qt.RichText)
        self._meta.setOpenExternalLinks(True)      # open the link in the browser
        self._meta.setWordWrap(True)
        self._meta.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        # A word-wrapped label's height depends on its width.  Enabling
        # height-for-width makes it report the height it actually needs at the
        # current width, so the layout (and the dialog minimum) reserve enough
        # room — without this the label under-reports and the symbol can overlap.
        sp = self._meta.sizePolicy()
        sp.setHeightForWidth(True)
        sp.setVerticalPolicy(QSizePolicy.MinimumExpanding)
        self._meta.setSizePolicy(sp)
        preview_col.addWidget(self._meta)

        preview_col.addStretch(1)
        # Stretch factor 1: the right side absorbs any extra window width, so the
        # description text re-wraps wider as the user enlarges the dialog.
        body.addLayout(preview_col, 1)

        # The dialog cannot be resized smaller than its content needs, so the
        # preview area and the description text can never be squeezed into overlap.
        # Growing it wider is still allowed — that just re-wraps the text.
        outer.setSizeConstraint(QLayout.SetMinimumSize)

        # ── OK / Cancel buttons ───────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._ok_btn = QPushButton("OK")
        self._ok_btn.setDefault(True)
        self._ok_btn.clicked.connect(self._on_ok)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self._ok_btn)
        btn_row.addWidget(cancel_btn)
        outer.addLayout(btn_row)

        # ── connections ───────────────────────────────────────────────────────
        self._list.currentItemChanged.connect(self._on_selection_changed)
        self._list.itemDoubleClicked.connect(self._on_double_click)

        if pre_select:
            items = self._list.findItems(pre_select, Qt.MatchExactly)
            if items:
                self._list.setCurrentItem(items[0])
            else:
                self._select_first()
        else:
            self._select_first()

    def _select_first(self):
        """Select the first entry that is not a group heading."""
        for row in range(self._list.count()):
            if self._list.item(row).flags() & Qt.ItemFlag.ItemIsSelectable:
                self._list.setCurrentRow(row)
                return

    # ── slots ─────────────────────────────────────────────────────────────────

    def _on_selection_changed(self, current, _previous):
        choice = self._by_key.get(current.text()) if current is not None else None
        if choice is None:
            self._svg.clear()
            self._meta.setText("")
            return
        sym = choice.symbol
        # Render the symbol through the canvas' own path (paint_symbol) so the
        # embedded text is centred exactly as on a placed component.  Size the
        # preview to the symbol's own extent × DEFAULT_ZOOM, so it shows at the
        # same pixels-per-grid-unit as the canvas at default zoom.
        if sym is not None:
            from PySide6.QtGui import QPixmap, QPainter
            from PySide6.QtCore import QRectF
            from .component_item import paint_symbol
            from .config import display_style, default_style
            _x, _y, w, h = sym.select_box
            pw, ph = max(1, round(w * DEFAULT_ZOOM)), max(1, round(h * DEFAULT_ZOOM))
            pm = QPixmap(pw, ph)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            # the display colours: the preview shows the symbol as placed
            paint_symbol(p, sym.svg, QRectF(0, 0, pw, ph),
                         style=display_style(default_style()))
            p.end()
            self._svg.setPixmap(pm)
            self._svg.setFixedSize(QSize(pw, ph))
        else:
            self._svg.clear()

        lines = []
        if choice.text:
            lines.append(html.escape(choice.text).replace("\n", "<br>"))
        elif sym is not None:
            if sym.description:
                from .symbol_library import description_to_html
                lines.append(description_to_html(sym.description))
            if sym.info:
                url = html.escape(sym.info, quote=True)
                lines.append(f'<a href="{url}">{html.escape(sym.info)}</a>')
        self._meta.setText("<br>".join(lines))

    def _on_ok(self):
        current = self._list.currentItem()
        if current is not None and current.text() in self._by_key:
            self._selected = self._by_key[current.text()]
            self.accept()

    def _on_double_click(self, item):
        if item.text() in self._by_key:
            self._selected = self._by_key[item.text()]
            self.accept()

    # ── public API ────────────────────────────────────────────────────────────

    def selected_choice(self) -> "Choice | None":
        return self._selected

    def selected_name(self) -> str | None:
        return self._selected.key if self._selected else None
