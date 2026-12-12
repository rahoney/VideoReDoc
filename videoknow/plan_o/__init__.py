"""Compatibility imports for scripts written before videoknow.pipeline."""

import sys
from importlib import import_module
from pkgutil import iter_modules

from .. import pipeline

# Alias the modules themselves so exception types, caches and patched functions
# have the same identity under both spellings.
for _info in iter_modules(pipeline.__path__):
    _module = import_module(f"{pipeline.__name__}.{_info.name}")
    sys.modules[f"{__name__}.{_info.name}"] = _module
    globals()[_info.name] = _module
