#!/usr/bin/env python3
r"""taz_frontend_test.py -- can the costumes be built BEFORE a level?

    py -3.13 tools\taz_frontend_test.py

WHY THIS EXISTS
---------------
The preload currently runs in the first level the player walks into, which
means it runs somewhere the player is standing and has to be explained with a
box and a hold. If it could run on the title screen or the file-select screen
instead, none of that would be needed: the seed's costumes would already be in
memory before Taz existed, and every level entry -- including the first --
would cost a dozen registry lookups.

Nothing about a costume package depends on the save file. It is built from the
disc and from the seed's costume map, which the client has from slot data the
moment it connects. So "does it work" comes down to three questions, and all
three are measurements rather than opinions:

  1. Does the TRAMPOLINE run on the front end? `notify` patches two call
     sites, 0x002827D8 and 0x002BC968. If neither is executed outside a level
     then no trampolined call can ever be answered there, every one of them
     times out, and the idea is dead on the spot. This is the cheap one and
     it is asked first.

  2. Is the ARCHIVE open? `[0x003FC940]` is the master TAZ.PS2 handle. The
     build reads through the game's own descriptor, so without it there is
     nothing to read.

  3. Does an ALLOCATION SURVIVE a level load? This is the one nobody can
     reason their way to. If the front end's heap is reset when a level is
     built, a package made here is gone -- harmlessly, because
     `_cache_usable` checks the header and would simply rebuild -- but the
     idea buys nothing. So: allocate a small block here, write a magic word,
     and look at it again after a level has loaded.

WHAT IT WRITES TO THE GAME
--------------------------
The trampoline (which the client installs anyway, and which it removes on
exit), and one allocation of 64 bytes that is never freed. Nothing else. It
does not touch the save region, any table, or the package list.

HOW TO RUN IT
-------------
Start PCSX2 with Taz: Wanted, sit on the TITLE SCREEN or the file-select
screen, and run this. It will tell you what it found and then wait for you to
load a save and get into a level. Ctrl-C whenever.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import WORLD                                     # noqa: E402

sys.path.insert(0, WORLD)
import pcsx2_mem as mem                                         # noqa: E402
import notify as N                                              # noqa: E402


def costume_inject():
    """The real module, imported the way taz_hook_test does.

    NOT a copy of its addresses and NOT a copy of its stubs. Four
    instructions look harmless to write out again and then one of them drifts,
    which is the failure this whole project keeps a house rule about.
    """
    import importlib.util
    import types
    pkg = types.ModuleType("tazworld")
    pkg.__path__ = [WORLD]
    sys.modules["tazworld"] = pkg
    out = None
    for nm in ("_imports", "logic", "costume_inject"):
        spec = importlib.util.spec_from_file_location(
            "tazworld." + nm, os.path.join(WORLD, nm + ".py"))
        m = importlib.util.module_from_spec(spec)
        sys.modules["tazworld." + nm] = m
        setattr(pkg, nm, m)
        spec.loader.exec_module(m)
        out = m
    return out


CI = costume_inject()
MAGIC = 0x7A7A7A7A           # "zzzz"

_fails = 0


def say(ok, label, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note
                                                        else ""))
    return ok


def level():
    try:
        return mem.read_u8(CI.LEVEL_BYTE)
    except Exception:                                    # noqa: BLE001
        return None


def in_level():
    lid = level()
    return lid is not None and lid >= 3


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=300.0,
                    help="how long to wait for you to load a level")
    args = ap.parse_args()

    if not mem.hook():
        print("\n  could not reach PCSX2. Is the game running, with the PINE "
              "server on?\n")
        return 1
    print(f"\n  hooked. game id {mem.game_id()}\n")

    if in_level():
        print("  YOU ARE ALREADY IN A LEVEL. This has to start on the title "
              "screen or\n  the file-select screen -- that is the whole "
              "question. Quit to the title\n  and run it again.\n")
        return 1

    print("  on the front end (level byte "
          f"{level()})\n\n  1. does the trampoline run out here?\n")

    # ---------------------------------------------------------------- 1
    try:
        N.install()
    except Exception as exc:                             # noqa: BLE001
        say(False, "the call stub installs", str(exc)[:60])
        return 1
    say(True, "the call stub installs")

    a = N.ticks()
    time.sleep(1.5)
    b = N.ticks()
    moved = say(b != a, "...and the game is RUNNING it out here, which is the "
                "whole idea", f"tick counter {a} -> {b}")
    if not moved:
        print("""
  THAT IS THE ANSWER, AND IT IS NO.

  Both patched call sites live in code the front end does not execute, so a
  trampolined call made here would never be answered -- it would time out,
  every time. Building a costume before a level is not possible through this
  hook. It would need a call site that runs on the front end too, which is a
  disassembly job and a different session's problem.
""")
        N.uninstall()
        return 1

    # ---------------------------------------------------------------- 2
    print("\n  2. is the disc archive open out here?\n")
    arc = mem.read_u32(CI.ARCHIVE_PTR)
    say(bool(arc) and mem.valid_ptr(arc),
        "the master archive handle is there", f"0x{arc:08X}")

    # ---------------------------------------------------------------- 3
    print("\n  3. does an allocation made here survive a level load?\n")
    # The injector's OWN stub, from the injector's own module: it sets the
    # allocator's other three arguments and tail-jumps, so v0 comes back
    # through notify untouched. a0 is the size.
    mem.write_bytes(CI.STUB_ALLOC, CI.words(CI.stub_alloc()))
    got = N.call(CI.STUB_ALLOC, 64, 0, wait=15.0)
    if not got or not mem.valid_ptr(got):
        say(False, "the front end's allocator gives us 64 bytes",
            repr(got))
        N.uninstall()
        return 1
    say(True, "the front end's allocator gives us 64 bytes", f"0x{got:08X}")
    mem.write_u32(got, MAGIC)
    mem.write_u32(got + 4, 0x0BADC0DE)
    say(mem.read_u32(got) == MAGIC, "...and it stays written")

    print(f"""
  Now LOAD A SAVE and get into a level. I will watch 0x{got:08X} and say
  whether our word is still there once you are in one. Ctrl-C to give up.
""")
    end = time.time() + args.seconds
    while time.time() < end:
        if in_level():
            time.sleep(3.0)                  # let the level finish building
            still = mem.read_u32(got)
            print(f"\n  in level {level()} now.\n")
            if say(still == MAGIC,
                   "the block we allocated on the front end is STILL OURS",
                   f"reads 0x{still:08X}, wanted 0x{MAGIC:08X}"):
                print("""
  SO IT IS WORTH DOING. A package built on the file-select screen would still
  be there when the level opens -- no box, no hold, no preload standing in a
  level. Next step is to let the client run `preload_tick` while
  `in_world()` is False, which is one condition in client.tick.

  ONE THING THIS DOES NOT PROVE: 64 bytes surviving is not 400KB surviving,
  and the allocator may serve small and large blocks from different places.
  Build one real costume out here before trusting it with eleven.
""")
            else:
                print("""
  SO IT IS NOT. The front end's heap is reused when a level is built, so a
  package made out here is gone by the time it is wanted. Nothing is harmed
  by that -- `_cache_usable` checks the header and would rebuild -- but there
  is no gain either, and the preload stays where it is.
""")
            break
        time.sleep(0.5)
    else:
        print("\n  no level was loaded in time; nothing was learned about "
              "question 3.\n")
        _ = say(False, "a level was loaded so the question could be answered")

    N.uninstall()
    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
