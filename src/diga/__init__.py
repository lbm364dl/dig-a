"""dig-a (DIGitize Anything; the package is `diga`, a hyphen being no Python name). From scanned pages to structured data, traced to the print.

Formerly folio (R54): `folio` still works as a command and as a package alias. Settings are read from `FOLIO_*`
environment variables; a `DIGA_*` variable of the same name is taken when the `FOLIO_*` one is not set.
"""
import os as _os

for _k, _v in list(_os.environ.items()):
    if _k.startswith("DIGA_"):
        _os.environ.setdefault("FOLIO_" + _k[5:], _v)
