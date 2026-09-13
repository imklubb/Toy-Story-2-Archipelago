#!/usr/bin/env python3
"""Where everything is, resolved from where THIS file is.

Every taz_*.py tool used to begin:

    HERE = os.path.dirname(os.path.abspath(__file__))
    WORLD = os.path.join(HERE, "worlds", "tazwanted")

which quietly assumed the tool sat in the repo root. Moving them into
`tools/` made `WORLD` point at `tools/worlds/tazwanted`, which does not
exist, and every one of them broke at once.

So `HERE` now means THE REPO ROOT rather than the script's own folder, and
it is found by walking up from this file until `worlds/tazwanted` turns up.
Every `os.path.join(HERE, ...)` in every tool then keeps working, unchanged,
from any depth -- including from the repo root, so this is safe whether the
tools have been moved yet or not.

    ROOT    the repo root: worlds/, ee_dump.bin
    TOOLS   this folder: the tools, and tools/data/ -- the recordings and
            reference files they own

`data/` AT THE REPO ROOT IS ARCHIPELAGO'S -- basepatch.bsdiff4, icon.png,
client.kv. Nothing of this project goes in it, and a tool reaching for a
recording wants TOOL_DATA. This docstring said "ROOT ... data/" for two
sessions and taz_catcher_test believed it, so its capture-replay reported
"the recorded capture is missing" about a file that was sitting in the right
folder the whole time.

Import it as the tools do:

    from taz_paths import ROOT as HERE, TOOLS

`tools/` is on sys.path automatically when a script inside it is run, so no
path juggling is needed at the call site.
"""

import os

TOOLS = os.path.dirname(os.path.abspath(__file__))


def _find_root(start):
    """Walk up until worlds/tazwanted is found.

    Falls back to the starting folder rather than raising: a tool that then
    cannot find the world says so in its own words, which is a better error
    than an ImportError from here naming a directory the user did not
    mention.
    """
    here = start
    while True:
        if os.path.isdir(os.path.join(here, "worlds", "tazwanted")):
            return here
        parent = os.path.dirname(here)
        if parent == here:
            return start
        here = parent


ROOT = _find_root(TOOLS)

WORLD = os.path.join(ROOT, "worlds", "tazwanted")
DUMP = os.path.join(ROOT, "ee_dump.bin")
# Archipelago's own, NOT ours. Left pointing where it always pointed rather
# than quietly repointed, because anything already reading it is reading
# Archipelago's files on purpose.
DATA = os.path.join(ROOT, "data")
# Ours: recordings, captures, taz_states.md, the catcher and costume tables
# the suites read back.
TOOL_DATA = os.path.join(TOOLS, "data")


def tool_file(name):
    """A file the tools own -- a recording, a candidate list, an offset map.

    These live beside the scripts rather than at the repo root, so they moved
    with them. Anything a tool WRITES belongs here.
    """
    return os.path.join(TOOLS, name)


if __name__ == "__main__":
    print(f"  TOOLS  {TOOLS}")
    print(f"  ROOT   {ROOT}")
    print(f"  WORLD  {WORLD}"
          + ("" if os.path.isdir(WORLD) else "   <-- NOT FOUND"))
    print(f"  DUMP   {DUMP}"
          + ("" if os.path.exists(DUMP) else "   (no dump taken yet)"))


# ------------------------------------------------- the patcher, as a package
def load_patcher():
    """Import `worlds/tazwanted/patcher` WITHOUT importing Archipelago.

    The patcher moved into the world in session 24 so it ships inside the
    `.apworld`. Importing it the ordinary way -- `worlds.tazwanted.patcher` --
    runs `worlds/tazwanted/__init__.py`, which imports `BaseClasses` and the
    rest of the generator. Section 9.6b's sandbox has none of that, and the
    offline suites have to keep running there: they are the only thing that
    says the move did not change any behaviour.

    So the package is loaded from its own path under a private top-level name.
    Relative imports inside it keep working because the spec carries its
    submodule search path.
    """
    import importlib.util
    import sys
    name = "_taz_patcher"
    if name in sys.modules:
        return sys.modules[name]
    root = os.path.join(WORLD, "patcher")
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(root, "__init__.py"),
        submodule_search_locations=[root])
    if spec is None:
        raise ImportError(f"no patcher package at {root}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod
