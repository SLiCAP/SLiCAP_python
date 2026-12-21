"""Application-level GUI preferences (SLNG.md "Design data panel" spec).

Stored in the USER ini ``~/.SLiCAP/SLiCAP_gui.ini`` — these are application-level
panel settings (which object kinds the Design data panel shows, which
directories / file types the Project panel shows), not per-project or
per-document state. Edited through the File → Preferences… dialog; the
panels' "Configure view…" context entries and their "N hidden" footers
open the same dialog.
"""
from __future__ import annotations

import configparser
import json
from pathlib import Path

import SLiCAP.SLiCAPconfigure as _ini

PREFS_PATH = Path(_ini.app_folder()) / "SLiCAP_gui.ini"

# Design data panel: stored as EXCLUSIONS (Anton live finding 2026-07-12:
# an inclusion list saved earlier hides every kind curated later — the
# snippet kind stayed invisible although default-visible). Same model as
# the project view: hiding is an explicit act; a newly curated kind is
# visible unless the user hid it. Genuinely unknown object types classify
# as "other", which is hidden by default — the original spec rule holds.
from .design_data import KNOWN_KINDS

DEFAULT_HIDDEN_KINDS = ["array", "list", "text", "other"]
DEFAULT_KINDS = [k for k in KNOWN_KINDS if k not in DEFAULT_HIDDEN_KINDS]

# Project panel (Anton, 2026-07-11 live check): one EXCLUSION model for
# everything — the formerly hard-coded hidden machinery (caches, GUI
# sidecars, build helpers) is just the DEFAULT exclusion set, editable in
# the same preferences tree as everything else. Type exclusions are PER
# top-level DIRECTORY ("" = files in the project root); a directory not
# in the "types" map uses the defaults, so new directories behave sanely.
# Exclusion (not inclusion) storage means a NEW file type is visible by
# default — hiding is always an explicit user act.
DEFAULT_EXCLUDED_DIRS = ["__pycache__", "*.cache"]
DEFAULT_EXCLUDED_TYPES = [".pyc", ".symbols", ".cache", ".slicap_sch.ini",
                          ".spice_sch.ini", ".system_sch.ini",
                          "Makefile", "make.bat"]


def _read() -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    cfg.read(PREFS_PATH)
    return cfg


def _write(cfg: configparser.ConfigParser) -> None:
    Path(PREFS_PATH).parent.mkdir(parents=True, exist_ok=True)
    with open(PREFS_PATH, "w", encoding="utf-8") as fh:
        cfg.write(fh)


def _get_list(section: str, key: str, default: list[str]) -> list[str]:
    cfg = _read()
    try:
        raw = cfg[section][key]
    except KeyError:
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def _set_list(section: str, key: str, values: list[str]) -> None:
    cfg = _read()
    if section not in cfg:
        cfg[section] = {}
    cfg[section][key] = ", ".join(values)
    _write(cfg)


# ---- recent projects (File > Open recent project) ---------------------------

RECENT_MAX = 10          # Anton, 2026-12-20


def get_recent_projects() -> list[str]:
    """The project folders last opened, the newest first. JSON, because a
    path may hold a comma."""
    cfg = _read()
    try:
        data = json.loads(cfg["recent"]["projects"])
    except (KeyError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(p) for p in data][:RECENT_MAX]


def _set_recent_projects(folders: list[str]) -> None:
    cfg = _read()
    if "recent" not in cfg:
        cfg["recent"] = {}
    cfg["recent"]["projects"] = json.dumps(folders[:RECENT_MAX])
    _write(cfg)


def add_recent_project(folder) -> None:
    """Put *folder* first in the list. A folder that is in the list moves
    to the front, so it is there once. The list keeps RECENT_MAX folders."""
    folder = str(Path(folder).resolve())
    others = [p for p in get_recent_projects() if p != folder]
    _set_recent_projects([folder] + others)


def remove_recent_project(folder) -> None:
    """Take *folder* out of the list."""
    _set_recent_projects([p for p in get_recent_projects() if p != str(folder)])


def clear_recent_projects() -> None:
    _set_recent_projects([])


def get_visible_kinds() -> list[str]:
    hidden = set(_get_list("panels", "design_data_hidden_kinds",
                           DEFAULT_HIDDEN_KINDS))
    return [k for k in KNOWN_KINDS if k not in hidden]


def set_visible_kinds(kinds: list[str]) -> None:
    _set_list("panels", "design_data_hidden_kinds",
              [k for k in KNOWN_KINDS if k not in kinds])


def get_project_view() -> dict:
    """Project-panel view: ``{"excluded_dirs": [names, "*.suffix"…],
    "types": {top_level_dir_or_"": [excluded type keys]}}``."""
    cfg = _read()
    try:
        data = json.loads(cfg["panels"]["project_view"])
        if isinstance(data, dict):
            data.setdefault("excluded_dirs", list(DEFAULT_EXCLUDED_DIRS))
            data.setdefault("types", {})
            return data
    except (KeyError, ValueError):
        pass
    return {"excluded_dirs": list(DEFAULT_EXCLUDED_DIRS), "types": {}}


def set_project_view(view: dict) -> None:
    cfg = _read()
    if "panels" not in cfg:
        cfg["panels"] = {}
    cfg["panels"]["project_view"] = json.dumps(view)
    _write(cfg)


def excluded_types_for(view: dict, bucket: str) -> set[str]:
    """Excluded type keys for a directory, keyed by its project-relative
    path ("" = project root, "sch", "tex/SLiCAPdata", …); directories the
    user never configured use the defaults."""
    types = view.get("types", {})
    if bucket in types:
        return set(types[bucket])
    return set(DEFAULT_EXCLUDED_TYPES)


def dir_excluded(name: str, excluded_dirs, rel_path: str | None = None) -> bool:
    """Directory exclusion. Entries match by NAME at any depth
    (``__pycache__``), by suffix pattern (``*.cache`` — the LaTeX label
    caches), or — entries containing "/" — by exact project-relative PATH
    (``tex/SLiCAPdata``: hides that one, not sphinx/SLiCAPdata)."""
    for e in excluded_dirs:
        if "/" in e:
            if rel_path is not None and rel_path == e:
                return True
        elif e.startswith("*"):
            if name.endswith(e[1:]):
                return True
        elif name == e:
            return True
    return False


# ── colour scheme (display theme) ─────────────────────────────────────────────

COLOR_SCHEMES = ("system", "light", "dark")


def get_color_scheme() -> str:
    """'system' (follow the desktop), 'light' or 'dark'."""
    cfg = _read()
    try:
        value = cfg["display"]["color_scheme"].strip().lower()
    except KeyError:
        return "system"
    return value if value in COLOR_SCHEMES else "system"


def set_color_scheme(value: str) -> None:
    cfg = _read()
    if "display" not in cfg:
        cfg["display"] = {}
    cfg["display"]["color_scheme"] = value if value in COLOR_SCHEMES else "system"
    _write(cfg)


def apply_color_scheme(app=None) -> None:
    """Apply the preference to the running application's style hints (the
    window chrome follows; the canvases follow through config.dark_theme_active)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    app = app or QGuiApplication.instance()
    if app is None:
        return
    scheme = get_color_scheme()
    target = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(scheme, Qt.ColorScheme.Unknown)
    try:
        app.styleHints().setColorScheme(target)
    except Exception:
        pass



# ── instruction dialog: parameter substitution preset ─────────────────────────

PARDEFS_PRESETS = ("specs", "circuit", "undefined")


def get_pardefs_preset() -> str:
    """The "Set all to" preset the SLiCAP instruction dialog opens in:
    'specs' (specs first - the default: values a design script wrote to the
    CSV reach the analysis without manual work), 'circuit' (circuit first)
    or 'undefined' (all undefined).  Anton, 2026-11-01."""
    cfg = _read()
    try:
        value = cfg["instruction"]["pardefs_preset"].strip().lower()
    except KeyError:
        return "specs"
    return value if value in PARDEFS_PRESETS else "specs"


def set_pardefs_preset(value: str) -> None:
    cfg = _read()
    if "instruction" not in cfg:
        cfg["instruction"] = {}
    cfg["instruction"]["pardefs_preset"] = value if value in PARDEFS_PRESETS else "specs"
    _write(cfg)


# ── code boxes: the font size (code_editor.CodeEditor) ─────────────────────────

def get_font_size(pane: str, default: int) -> int:
    """The point size of a kind of text pane, zoomed by the user
    (Ctrl+wheel, Ctrl+plus and Ctrl+minus; workshop of 2026-11-17):
    *pane* is "code" for the code boxes, "log" for the log pane
    (code_editor.ZoomText)."""
    cfg = _read()
    try:
        return int(cfg["display"]["%s_font_size" % pane])
    except (KeyError, ValueError):
        return default


def set_font_size(pane: str, size: int) -> None:
    cfg = _read()
    if "display" not in cfg:
        cfg["display"] = {}
    cfg["display"]["%s_font_size" % pane] = str(int(size))
    _write(cfg)

