from ._bootstrap import ensure_core_kuro

if ensure_core_kuro():
    from . import _startup as _startup
