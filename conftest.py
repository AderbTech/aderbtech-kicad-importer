"""
Root conftest.py — runs before any test collection.

Inserts a lightweight stub for 'pcbnew' and 'wx' so that
scripts/__init__.py (which imports both) does not crash when
pytest collects tests outside of KiCad.
"""
import sys
import types


def _make_stub(name: str) -> types.ModuleType:
    """Return a minimal stub module that silently absorbs attribute access."""
    mod = types.ModuleType(name)

    class _Stub:
        """Absorbs any attribute access / call / subclass usage."""
        def __init__(self, *a, **kw):
            pass
        def __call__(self, *a, **kw):
            return self
        def __getattr__(self, item):
            # Return plain strings for attributes that tools (e.g. Hypothesis)
            # expect to be strings, so that ``"x" in obj.__file__`` doesn't
            # raise TypeError on Python 3.14+.
            if item in ("__file__", "__path__", "__spec__"):
                return ""
            return _Stub()
        def __contains__(self, item):
            return False
        def register(self):
            pass

    mod.__dict__["__getattr__"] = lambda name: _Stub()
    # Provide the specific names used in scripts/__init__.py
    mod.ActionPlugin = _Stub
    # Give the stub module a real __file__ string so Hypothesis doesn't
    # try to iterate over a _Stub when checking is_local_module_file().
    mod.__file__ = f"<stub:{name}>"
    return mod


for _mod_name in ("pcbnew", "wx"):
    if _mod_name not in sys.modules:
        sys.modules[_mod_name] = _make_stub(_mod_name)
