"""folio: the old name of dig-a (package diga, R54), kept as an alias for a while.

Deprecated: import `diga` and run `dig-a …` instead. `import folio`, `from folio import lib`, `from folio.element import Element`
and `python -m folio …` still work: every `folio.X` is the very module `diga.X` (same objects, not a copy).
"""
import importlib
import importlib.abc
import importlib.util
import sys

import diga
from diga import *  # noqa: F401,F403

__path__ = []           # a package, so that `folio.X` is looked up (by the finder below)
__version__ = getattr(diga, "__version__", None)


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """`folio.X` → the module `diga.X`."""

    def find_spec(self, name, path=None, target=None):
        if not name.startswith("folio."):
            return None
        real = "diga" + name[len("folio"):]
        if importlib.util.find_spec(real) is None:
            return None
        return importlib.util.spec_from_loader(name, self)

    def create_module(self, spec):
        mod = importlib.import_module("diga" + spec.name[len("folio"):])
        self._specs = getattr(self, "_specs", {})
        self._specs[spec.name] = mod.__spec__
        return mod

    def exec_module(self, module):
        # the import system set the alias spec on the shared module; give diga's back
        spec = getattr(self, "_specs", {}).pop(module.__spec__.name if module.__spec__ else "", None)
        if spec is not None:
            module.__spec__ = spec


if not any(isinstance(f, _Alias) for f in sys.meta_path):
    sys.meta_path.insert(0, _Alias())


if __name__ == "__main__":
    from diga.cli import main
    sys.exit(main())
