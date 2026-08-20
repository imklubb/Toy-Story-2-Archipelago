#!/usr/bin/env python3
"""Dev entry point for `taz_texture`, which now lives in the WORLD.

The patcher moved to `worlds/tazwanted/patcher/` in session 24 so that it
ships inside the `.apworld` -- `tools/` is not in the zip, and the client
needs the code. This shim exists so that every command line section 9.4 and
five earlier sessions recorded still works unchanged:

    venv\\Scripts\\python.exe tools\\taz_texture.py check

It also loads the package WITHOUT importing Archipelago. `worlds/tazwanted/
__init__.py` imports BaseClasses, which is not there in the sandbox section
9.6b describes, and the offline suites have to keep running there.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import load_patcher                            # noqa: E402

_pkg = load_patcher()
_mod = __import__(_pkg.__name__ + ".taz_texture", fromlist=["*"])
sys.modules[__name__].__dict__.update(
    {k: v for k, v in _mod.__dict__.items() if not k.startswith("__")})

if __name__ == "__main__":
    # Some of these modules have a `main()` with sub-verbs and some are a
    # bare `cmd_check()`. The shim asks rather than assuming, because a
    # wrong guess here is an AttributeError at the end of a suite run.
    _entry = getattr(_mod, "main", None) or getattr(_mod, "cmd_check")
    sys.exit(_entry())
