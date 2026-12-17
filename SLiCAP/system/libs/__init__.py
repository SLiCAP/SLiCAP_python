"""The libraries of the system-level simulator (SystemExtensionSpecs.md
2.9). A library is the set of functions that compute in one number system.
The registry below is the only place that knows the module of a library.
"""

from . import floating

#: library name -> module (Specs 2.9.1)
LIBRARIES = {"float": floating}

#: the number types of the specification (Specs 2.9.1). "int" is planned
#: and has no library yet.
NUMTYPES = ("float", "int")


def library_of(numtype):
    """The module of the library for *numtype*. Raises NotImplementedError
    for a number type that is planned and has no library yet, and
    ValueError for a name that is not a number type."""
    if numtype in LIBRARIES:
        return LIBRARIES[numtype]
    if numtype in NUMTYPES:
        raise NotImplementedError(
            "the %s library does not exist yet; the libraries are %s"
            % (numtype, ", ".join(LIBRARIES)))
    raise ValueError("no number type %r; the number types are %s"
                     % (numtype, ", ".join(NUMTYPES)))


class _Libraries:
    """The libraries as attributes, ``libs.float.Add2``, for the run
    scripts that the editor writes. An attribute and not a name in the
    script, because ``float`` and ``int`` are Python built-ins."""

    def __getattr__(self, name):
        try:
            return LIBRARIES[name]
        except KeyError:
            raise AttributeError("no library %r; the libraries are %s"
                                 % (name, ", ".join(sorted(LIBRARIES)))) from None


libs = _Libraries()


def split_name(name):
    """``"float.Add2"`` -> ``("float", "Add2")``. A name without a library
    part gives ``(None, name)``."""
    library, dot, cls = str(name).partition(".")
    return (library, cls) if dot else (None, str(name))


def class_of(name):
    """The function class of the qualified *name* in its library, or None
    when the name has no library part, the library does not exist, or it
    has no such class."""
    library, cls = split_name(name)
    module = LIBRARIES.get(library)
    return getattr(module, cls, None) if module is not None else None


def name_of(cls):
    """The name of function class *cls* in a diagram. A class of a library
    is ``<library>.<Class>`` (Specs 2.10). A class that is in no library,
    one of the project's ``lib/`` folder, has its class name (open: Specs
    14)."""
    for library, module in LIBRARIES.items():
        if cls.__module__ == module.__name__:
            return "%s.%s" % (library, cls.__name__)
    return cls.__name__


def script_name(cls):
    """How a run script names *cls*: ``libs.float.Add2`` for a class of a
    library, the class name for a class of the project's ``lib/`` folder,
    which the script imports. ``libs`` is an attribute path and not a
    plain ``float.Add2`` because ``float`` is a Python built-in."""
    qualified = name_of(cls)
    return "libs." + qualified if "." in qualified else qualified
