# -*- coding: utf-8 -*-
"""
Project export (ProjectExportSpecs.md).

Writes one zip file with the parts of a project that the user selects, the
files that these parts need, and a manifest.  The module uses no Qt.

Public functions:

    listExportItems(project=None)            the items a project holds
    exportClosure(items=None, project=None)  the files an export would hold
    exportProject(zipfile, items=None, project=None)

Paths in this module are strings in POSIX form, relative to the project root,
unless a name says otherwise.
"""
import ast
import configparser
import hashlib
import io
import json
import os
import re
import zipfile as _zipfile
from datetime import datetime
from pathlib import Path

from SLiCAP.schematic import project as _project
from SLiCAP.schematic import dialects as _dialects
from SLiCAP.schematic.schematic_data import SchematicData

MANIFEST_NAME = "slicap_export.json"
MANIFEST_VERSION = 1
PROJECT_INI = "SLiCAP.ini"
PREAMBLE_NAME = "preambuleSLiCAP.tex"

# ProjectExportSpecs.md 5.2: ONE exclusion list, used by the item list, the
# closure and the archive writer.
EXCLUDED_DIR_SUFFIXES = (".cache",)
EXCLUDED_DIR_NAMES = ("__pycache__", ".git")
EXCLUDED_FILE_SUFFIXES = (".raw", ".log", ".pyc")
EXCLUDED_FILE_NAMES = ("SLiCAP_libcache.pkl",)
EXCLUDED_PROJECT_FOLDERS = ("html", "results")

MISSING = "MISSING"
EXTERNAL = "EXTERNAL"

# Suffixes of the files whose lines name other files (.lib, .inc).
_NETLIST_SUFFIXES = (".cir", ".sp", ".inc", ".lib", ".slicap_cir",
                     ".spice_cir", ".slicap_lib", ".spice_lib")
_LIBRARY_SUFFIXES = (".lib", ".inc", ".slicap_lib", ".spice_lib")
_IMAGE_SUFFIXES = (".svg", ".pdf", ".png", ".jpg", ".jpeg")
# A string of a script is taken as a file name when it ends with one of
# these.  The value is the project folder searched for a bare file name.
_SCRIPT_SUFFIX_FOLDER = {".csv": "csv", ".lib": "lib", ".inc": "lib",
                         ".slicap_lib": "lib", ".spice_lib": "lib",
                         ".cir": "cir", ".slicap_cir": "cir",
                         ".spice_cir": "cir", ".svg": "img", ".pdf": "img",
                         ".png": "img", ".tex": "tex"}

_LIB_LINE = re.compile(r'^\s*\.(?:lib|inc|include)\s+("[^"]+"|\S+)',
                       re.IGNORECASE)


# ── the project root and paths ───────────────────────────────────────────────

def _root_of(project):
    """The project root as an absolute path: *project*, else the working
    directory, which is where a project script runs."""
    return Path(project if project else os.getcwd()).resolve()


def _rel(path, root):
    """*path* relative to *root* in POSIX form, None when it is outside."""
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return None


def _excluded_folders(root):
    return [_project.folder(name, root).resolve()
            for name in EXCLUDED_PROJECT_FOLDERS]


def _is_excluded(path, root):
    """True when the file *path* is never exported (spec 5.1)."""
    path = Path(path).resolve()
    if path.name in EXCLUDED_FILE_NAMES:
        return True
    if path.suffix.lower() in EXCLUDED_FILE_SUFFIXES:
        return True
    rel = _rel(path, root)
    if rel is not None:
        for part in Path(rel).parts[:-1]:
            if part in EXCLUDED_DIR_NAMES:
                return True
            if part.endswith(EXCLUDED_DIR_SUFFIXES):
                return True
    for folder in _excluded_folders(root):
        if folder == path or folder in path.parents:
            return True
    return False


def _sidecars(path):
    """The sidecar files of a schematic or a poster that exist (spec 1.3)."""
    return [p for p in (_project.ini_path_for(path),
                        _project.symbols_path_for(path)) if p.is_file()]


def _is_drawing(path):
    suffix = Path(path).suffix.lower()
    return (suffix in _project.SCHEMATIC_SUFFIXES
            or suffix == _project.POSTER_SUFFIX)


def _symbol_suffixes():
    suffixes = []
    for dialect in _dialects.DIALECTS:
        suffixes.append(dialect.sym_ext)
        suffixes.append(dialect.legacy_sym)
    return tuple(s for s in suffixes if s)


def _is_symbol_file(path, root):
    path = Path(path).resolve()
    lib = _project.folder("lib", root).resolve()
    return path.parent == lib and path.name.endswith(_symbol_suffixes())


# ── reference extractors (spec 2) ────────────────────────────────────────────

def _drawing_references(path, root):
    """Spec 2.1 and 2.6: the references of a schematic or a poster."""
    data = SchematicData.load(Path(path))
    refs = []
    for block in data.libs:
        for entry in block.entries:
            refs.append(entry.get("file", ""))
    for image in data.images:
        refs.append(image.file_path)
        link = getattr(image, "link", "") or ""
        if link.startswith("schematic:"):
            refs.append(_linked_schematic(link[len("schematic:"):], root))
        elif link.startswith("poster:"):
            refs.append(_project.folder_rel("posters", root) + "/"
                        + link[len("poster:"):])
    for group in (data.latex_fragments, data.parameters, data.model_defs):
        for item in group:
            refs.append(item.preamble_path)
    return [r for r in refs if r]


def _linked_schematic(name, root):
    """The path of a placed schematic.  Old files hold a bare name."""
    if "/" in name or "\\" in name:
        return name
    for candidate in _project.project_schematics(root):
        if candidate.name == name or candidate.stem == name:
            return _rel(candidate, root) or name
    return name


def _netlist_references(path, root):
    """Spec 2.3 and 2.4: the files named by .lib and .inc lines."""
    refs = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            match = _LIB_LINE.match(line)
            if match:
                refs.append(match.group(1).strip('"'))
    return refs


def _imported_modules(node):
    """The top-level module names that the statement *node* imports."""
    if isinstance(node, ast.Import):
        return [alias.name.split(".")[0] for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        return [node.module.split(".")[0]]
    return []


def _script_references(path, root):
    """Spec 2.5: the strings of a Python file that name project files."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            tree = ast.parse(fh.read())
    except (SyntaxError, ValueError, OSError):
        return []
    known = tuple(_project.SCHEMATIC_SUFFIXES) + (_project.POSTER_SUFFIX,) \
        + tuple(_SCRIPT_SUFFIX_FOLDER)
    refs = []
    for node in ast.walk(tree):
        for module in _imported_modules(node):
            if (Path(root) / (module + ".py")).is_file():
                refs.append(module + ".py")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip()
            if (text and "\n" not in text and len(text) < 260
                    and text.lower().endswith(known)):
                refs.append(text)
    return refs


def _references(path, root):
    """The references of the file *path*, as written in it."""
    path = Path(path)
    suffix = path.suffix.lower()
    if _is_drawing(path):
        return _drawing_references(path, root)
    if suffix in _NETLIST_SUFFIXES:
        return _netlist_references(path, root)
    if suffix == ".py" and path.parent.resolve() == root:
        return _script_references(path, root)
    return []


# ── closure (spec 3) ─────────────────────────────────────────────────────────

def _resolve(raw, source, root):
    """Where the reference *raw* in the file *source* points.

    Returns (kind, rel).  kind is None for a project file that exists
    (rel is its path), MISSING for a project file that does not exist,
    EXTERNAL for a file outside the project root (rel is then the path as
    written)."""
    text = raw.strip().strip('"').replace("\\", "/")
    if not text:
        return None, None
    given = Path(text)
    if given.is_absolute():
        candidates = [given]
    else:
        candidates = [root / given, Path(source).parent / given]
        folder = _SCRIPT_SUFFIX_FOLDER.get(given.suffix.lower())
        if folder and len(given.parts) == 1:
            candidates.append(_project.folder(folder, root) / given)
    for candidate in candidates:
        if candidate.is_file():
            rel = _rel(candidate, root)
            if rel is None:
                return EXTERNAL, text
            return None, rel
    rel = _rel(candidates[0], root)
    if rel is None:
        return EXTERNAL, text
    return MISSING, rel


def _library_source(path):
    """The schematic that a subcircuit library file was made from."""
    for dialect in _dialects.DIALECTS:
        if dialect.lib_ext and path.suffix.lower() == dialect.lib_ext:
            source = path.with_suffix(dialect.sch_ext)
            if source.is_file():
                return source
    return None


def _closure(items, root):
    """Spec 3: (files, unresolved).  *files* is a sorted list of relative
    paths, *unresolved* a list of dicts with the keys file, reference, kind."""
    files = set()
    unresolved = []
    pending = [Path(root) / item for item in items]
    seen = set()
    while pending:
        path = pending.pop().resolve()
        rel = _rel(path, root)
        if rel is None or rel in seen:
            continue
        seen.add(rel)
        if _is_excluded(path, root):
            continue
        files.add(rel)
        for extra in _sidecars(path) if _is_drawing(path) else []:
            extra_rel = _rel(extra, root)
            if extra_rel:
                files.add(extra_rel)
        source = _library_source(path)
        if source is not None:
            pending.append(source)
        try:
            refs = _references(path, root)
        except (OSError, ValueError, KeyError, TypeError) as err:
            unresolved.append({"file": rel, "reference": str(err),
                               "kind": "UNREADABLE"})
            continue
        for raw in refs:
            kind, target = _resolve(raw, path, root)
            if target is None:
                continue
            if kind is None:
                pending.append(Path(root) / target)
            else:
                unresolved.append({"file": rel, "reference": raw,
                                   "kind": kind})
    return sorted(files), unresolved


# ── always-included files (spec 4) ───────────────────────────────────────────

def _always_files(files, root):
    """The files of spec 4.2 and 4.3 that exist."""
    extra = []
    preamble = _project.folder("tex", root) / PREAMBLE_NAME
    if preamble.is_file():
        extra.append(_rel(preamble, root))
    if any(_is_drawing(f) and Path(f).suffix.lower() != _project.POSTER_SUFFIX
           for f in files):
        lib = _project.folder("lib", root)
        if lib.is_dir():
            for path in sorted(lib.iterdir()):
                if path.is_file() and _is_symbol_file(path, root):
                    extra.append(_rel(path, root))
    return [e for e in extra if e]


def _ini_bytes(root):
    """The project's SLiCAP.ini for the export, spec 4.1.  The entry
    ``project`` holds the absolute path of the sender's folder.  It is
    emptied.  Returns (bytes, list of absolute folder paths found)."""
    ini = Path(root) / PROJECT_INI
    if not ini.is_file():
        return None, []
    cfg = configparser.RawConfigParser()
    cfg.read(str(ini), encoding="utf-8")
    absolute = []
    if cfg.has_section("projectpaths"):
        for key, value in cfg.items("projectpaths"):
            if key == "project":
                cfg.set("projectpaths", key, "")
            elif value and (os.path.isabs(value) or re.match(r"^[A-Za-z]:",
                                                             value)):
                absolute.append(value)
    buffer = io.StringIO()
    cfg.write(buffer)
    return buffer.getvalue().encode("utf-8"), absolute


# ── the items (spec 9.5) ─────────────────────────────────────────────────────

ITEM_KINDS = ("schematics", "libraries", "posters", "instruction files",
              "images", "other files")


def _kind_of(path, root):
    suffix = path.suffix.lower()
    if suffix in _project.SCHEMATIC_SUFFIXES:
        return "schematics"
    if suffix == _project.POSTER_SUFFIX:
        return "posters"
    if suffix in _LIBRARY_SUFFIXES:
        return "libraries"
    if suffix == ".py" and path.parent.resolve() == root:
        return "instruction files"
    if suffix in _IMAGE_SUFFIXES:
        return "images"
    return "other files"


def _is_sidecar(path):
    for ext in (".ini", ".symbols"):
        if path.name.endswith(ext):
            base = Path(path.name[:-len(ext)])
            if _is_drawing(base):
                return True
    return False


def listExportItems(project=None):
    """The items of the project that can be exported, as a dictionary: the
    kind (schematics, libraries, posters, instruction files, images, other
    files) is the key and the sorted relative paths are the value.

    Sidecar files, symbol files of lib/, the project SLiCAP.ini, the SLiCAP
    preamble and the files that are never exported are not listed: the
    export adds them itself."""
    root = _root_of(project)
    items = {kind: [] for kind in ITEM_KINDS}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDED_DIR_NAMES
            and not d.endswith(EXCLUDED_DIR_SUFFIXES))
        here = Path(dirpath)
        if _is_excluded(here / "x", root):
            dirnames[:] = []
            continue
        for name in sorted(filenames):
            path = here / name
            rel = _rel(path, root)
            if rel == PROJECT_INI or rel is None:
                continue
            if (_is_excluded(path, root) or _is_sidecar(path)
                    or _is_symbol_file(path, root)):
                continue
            if name == PREAMBLE_NAME:
                continue
            items[_kind_of(path, root)].append(rel)
    return items


def _default_items(root):
    items = listExportItems(root)
    return items["schematics"] + items["libraries"] + items["posters"]


def _check_items(items, root):
    """The relative paths of *items*; an item that is not a project file is
    an error."""
    checked = []
    for item in items:
        path = Path(item)
        if not path.is_absolute():
            path = Path(root) / path
        rel = _rel(path, root)
        if rel is None:
            raise ValueError("Not a file of the project: %s" % item)
        if not path.is_file():
            raise FileNotFoundError("Export item not found: %s" % item)
        checked.append(rel)
    return checked


# ── the closure for a selection (spec 9) ─────────────────────────────────────

def exportClosure(items=None, project=None):
    """The files that an export of *items* holds and the references that it
    cannot hold.

    Returns a dictionary: ``files`` (relative paths, sorted) and
    ``unresolved`` (a list of dictionaries with the keys file, reference
    and kind).  The kind is MISSING (a project file that does not exist)
    or EXTERNAL (a file outside the project)."""
    root = _root_of(project)
    selected = _default_items(root) if items is None else \
        _check_items(items, root)
    files, unresolved = _closure(selected, root)
    files = sorted(set(files) | set(_always_files(files, root)))
    ini_data, absolute = _ini_bytes(root)
    if ini_data is not None:
        files = sorted(set(files) | {PROJECT_INI})
        for value in absolute:
            unresolved.append({"file": PROJECT_INI, "reference": value,
                               "kind": EXTERNAL})
    return {"files": files, "unresolved": unresolved}


# ── manifest, archive and report (spec 6, 7, 8) ──────────────────────────────

def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _version():
    try:
        import SLiCAP
        return SLiCAP.__version__
    except (ImportError, AttributeError):
        return ""


def _report(manifest, zip_path, total_bytes):
    lines = ["Exported %d files (%.1f kB) to %s."
             % (len(manifest["files"]), total_bytes / 1024.0, zip_path)]
    for ref in manifest["unresolved"]:
        if ref["kind"] == EXTERNAL:
            text = "not exported: outside the project"
        elif ref["kind"] == MISSING:
            text = "not found"
        else:
            text = "could not be read"
        lines.append("WARNING: %s: %s - %s" % (ref["file"], ref["reference"],
                                               text))
    return lines


def exportProject(zipfile, items=None, project=None):
    """Write a zip file with the selected parts of the project.

    *zipfile* is the path of the zip file.  An existing file is never
    overwritten.  *items* is a list of project files (schematics, posters,
    libraries, scripts, ...).  None means every schematic, library and
    poster.  *project* is the project root, None means the working
    directory.

    The zip file holds the items, the files that they refer to, the project
    symbols of lib/, the SLiCAP preamble, the project SLiCAP.ini and the
    manifest ``slicap_export.json``.  Files outside the project are never
    exported.

    Returns the report: a list of text lines.  A file that is missing or
    outside the project is reported as a warning."""
    root = _root_of(project)
    target = Path(zipfile).resolve()
    if target.exists():
        raise FileExistsError("File exists: %s" % zipfile)
    result = exportClosure(items, root)
    ini_data, _absolute = _ini_bytes(root)
    entries = []
    total = 0
    try:
        with _zipfile.ZipFile(target, "w", _zipfile.ZIP_DEFLATED) as archive:
            for rel in result["files"]:
                path = Path(root) / rel
                if path == target or _is_excluded(path, root):
                    continue
                if rel == PROJECT_INI:
                    archive.writestr(rel, ini_data)
                    digest = hashlib.sha256(ini_data).hexdigest()
                    size = len(ini_data)
                else:
                    archive.write(path, rel)
                    digest = _sha256(path)
                    size = path.stat().st_size
                entries.append({"path": rel, "sha256": digest})
                total += size
            manifest = {"format_version": MANIFEST_VERSION,
                        "slicap_version": _version(),
                        "date": datetime.now().isoformat(timespec="seconds"),
                        "project": Path(root).name,
                        "files": entries,
                        "unresolved": result["unresolved"]}
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2))
    except BaseException:
        if target.exists():
            target.unlink()
        raise
    return _report(manifest, str(zipfile), total)
