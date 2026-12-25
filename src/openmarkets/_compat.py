"""Keep import paths from before providers became plugins working, with a warning."""

import sys
import warnings
from collections.abc import Callable, Mapping
from importlib import import_module
from typing import Any


def _warn(old: str, new: str, stacklevel: int) -> None:
    warnings.warn(
        f"{old} is deprecated and will be removed in a future release; import {new} instead.",
        DeprecationWarning,
        stacklevel=stacklevel,
    )


def alias_module(old: str, new: str) -> None:
    """Make the module at a former path the very module at its new path.

    The old name resolves to the same module object, so attributes, patches,
    and class identities are shared with code that uses the new path.
    """
    _warn(old, new, stacklevel=4)  # Past this helper and the old module, to the importing code.
    sys.modules[old] = import_module(new)


def moved_attributes(module: str, moved: Mapping[str, str]) -> Callable[[str], Any]:
    """Build a module ``__getattr__`` resolving names that moved to other modules on first use.

    ``moved`` gives each name's new module, or ``"module:name"`` if it was also renamed.
    """

    def __getattr__(name: str) -> Any:
        if name not in moved:
            raise AttributeError(f"module {module!r} has no attribute {name!r}")
        location, _, renamed = moved[name].partition(":")
        target = renamed or name
        _warn(f"{module}.{name}", f"{location}.{target}", stacklevel=3)
        return getattr(import_module(location), target)

    return __getattr__
