#!/usr/bin/env python3
"""taz_menu.py -- what the game looks like before a save file is loaded.

The save file prompt used to be said the moment the client connected, which
players are told to do on the Choose Language screen -- several screens before
there is a save file to pick. 1.0.1 holds it until the front end is up. This
tool shows the readings that decision is made from, so "the front end is up"
can be confirmed with eyes rather than argued about.

    py -3.13 taz_menu.py check      offline. The rule, against fake readings.
    py -3.13 taz_menu.py watch      live. Print every change until Ctrl-C.

WHAT TO DO WITH `watch`

Close the AP client first -- PINE takes one connection at a time. Then start
the game with the tool already running and walk it forward:

    boot logos  ->  Choose Language  ->  main menu  ->  file select  ->  play

Every line is a CHANGE, not a tick, so a quiet screen prints one line and
then nothing. What matters is the `menu` column: it should read `no` for
everything up to the main menu and `YES` from the main menu onward, and go
back to `no` once a file is loaded.

If it never reads YES, the two front-end state ids are wrong for this build
and the prompt would never appear -- say so, and send the `taz` column from
the main menu line.
"""

import argparse
import importlib.util
import os
import sys
import time
import types

from taz_paths import ROOT as HERE, TOOLS      # noqa: E402

WORLD = os.path.join(HERE, "worlds", "tazwanted")


def load_game():
    pkg = types.ModuleType("tazworld")
    pkg.__path__ = [WORLD]
    sys.modules["tazworld"] = pkg
    for name in ("_imports", "logic", "game"):
        path = os.path.join(WORLD, name + ".py")
        spec = importlib.util.spec_from_file_location("tazworld." + name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["tazworld." + name] = mod
        setattr(pkg, name, mod)
        spec.loader.exec_module(mod)
    return sys.modules["tazworld.game"]


def state_names():
    """id -> name, from the game's own table, if a dump is to hand."""
    import struct
    dump = os.path.join(HERE, "ee_dump.bin")
    if not os.path.exists(dump):
        return {}
    with open(dump, "rb") as f:
        b = f.read()
    out = {}
    for i in range(96):
        p = struct.unpack_from("<I", b, 0x00473BB0 + i * 4)[0]
        if 0x00100000 <= p < 0x00600000:
            out[i] = b[p:b.index(b"\0", p)].decode("ascii", "replace")
    return out


# ------------------------------------------------------------------ offline

class FakeMem:
    EE_MIN, EE_MAX = 0x00100000, 0x02000000
    TAZ, STATE = 0x00500000, 0x00510000

    def __init__(self):
        self.w = {}

    def valid_ptr(self, p):
        return p is not None and self.EE_MIN <= p < self.EE_MAX

    def read_u32(self, a):
        return self.w.get(a, 0)

    def write_u32(self, a, v):
        self.w[a] = v & 0xFFFFFFFF

    def read_u8(self, a):
        return self.w.get(a, 0) & 0xFF

    def write_u8(self, a, v):
        self.w[a] = v & 0xFF

    def deref(self, addr, *offs):
        p = self.read_u32(addr)
        for o in offs[:-1]:
            p = self.read_u32(p + o)
        return (p + offs[-1]) if offs else p

    def is_hooked(self):
        return True

    def hook(self):
        return True


class Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, _):
        pass


def cmd_check():
    """The shipped at_main_menu, driven through a whole boot sequence."""
    G = load_game()
    mem, clock = FakeMem(), Clock()
    G.mem, G.time = mem, clock
    g, T = G.Game(), G.T
    nm = state_names()
    good = [0, 0]

    def check(label, cond, detail=""):
        good[1] += 1
        good[0] += 1 if cond else 0
        print("  %s  %s%s" % ("ok  " if cond else "FAIL", label,
                              "" if cond or not detail else "   " + detail))

    def settle(n=6):
        got = False
        for _ in range(n):
            clock.now += 0.1
            got = g.at_main_menu()
        return got

    def screen(level, taz_ptr, taz_state):
        mem.w.clear()
        mem.write_u32(T.LEVEL_ID, level)
        mem.write_u32(T.TAZ_PTR, taz_ptr)
        if taz_ptr:
            mem.write_u32(taz_ptr + T.O_STATE_PTR, mem.STATE)
            mem.write_u32(mem.STATE + T.S_STATE, taz_state)
        g._menu_since = None

    print("\n  a whole boot, one screen at a time\n")

    screen(0, 0, 0)
    check("boot logos          -- no Taz object at all", not settle())
    screen(0, 0, 0)
    check("Choose Language     -- still none", not settle())
    screen(0, mem.TAZ, 0x3C)
    check("main menu           -- STATE_FRONTEND, and it counts", settle())
    screen(0, mem.TAZ, 0x26)
    check("file select         -- STATE_FRONTENDUSE, also counts", settle())
    screen(4, mem.TAZ, 0x00)
    check("playing a level     -- not the menu any more", not settle())

    print("\n  and it is not fooled by one bad reading\n")
    screen(0, mem.TAZ, 0x3C)
    clock.now += 0.1
    check("a single frame of the front end is not enough",
          not g.at_main_menu())
    check("...but %.1fs of it is" % g.MENU_HOLD, settle())
    mem.write_u32(mem.STATE + T.S_STATE, 0x00)
    clock.now += 0.1
    check("and one frame away clears it again", not g.at_main_menu())

    print("\n  the ids it reads for, from the game's own table\n")
    for s in sorted(T.FRONTEND_STATES):
        print("      0x%02X  %s" % (s, nm.get(s, "(no dump to name it)")))

    print("\n  %d/%d passed\n" % (good[0], good[1]))
    return 0 if good[0] == good[1] else 1


# --------------------------------------------------------------------- live

def cmd_watch(minutes):
    import taz_steal as S
    G = load_game()
    T = G.T
    nm = state_names()
    p = S.Pine().connect()

    print("\n  Walk the game forward: boot -> language -> main menu -> file "
          "select -> play.")
    print("  One line per CHANGE. Ctrl-C when you have reached a level.\n")
    print("  %-8s %-6s %-6s %-30s %s"
          % ("time", "level", "gstate", "taz state", "menu"))
    print("  " + "-" * 66)

    def taz_state():
        try:
            taz = p.r32(T.TAZ_PTR)
            if not (0x00100000 <= taz < 0x02000000):
                return None
            obj = p.r32(taz + T.O_STATE_PTR)
            if not (0x00100000 <= obj < 0x02000000):
                return None
            return p.r32(obj + T.S_STATE) & 0xFF
        except Exception:
            return None

    last = None
    since = None
    t0 = time.time()
    end = t0 + minutes * 60
    try:
        while time.time() < end:
            lid = p.r32(T.LEVEL_ID)
            gst = p.r32(T.GAME_STATE)
            st = taz_state()
            in_world = lid >= 3
            front = st is not None and st in T.FRONTEND_STATES
            if front and not in_world:
                since = since or time.time()
                menu = "YES" if time.time() - since >= 0.3 else "..."
            else:
                since = None
                menu = "no"
            row = (lid, gst, st, menu)
            if row != last:
                last = row
                print("  %7.1fs %-6d %-6d %-30s %s"
                      % (time.time() - t0, lid, gst,
                         "none" if st is None
                         else "0x%02X %s" % (st, nm.get(st, "?")),
                         menu))
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    print("\n  Done. If `menu` never read YES on the main menu, the two "
          "front-end\n  state ids are wrong for this build -- send the "
          "`taz state` column.\n")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("verb", nargs="?", choices=("check", "watch"))
    ap.add_argument("--minutes", type=float, default=10.0)
    args = ap.parse_args()
    if args.verb == "check":
        return cmd_check()
    if args.verb == "watch":
        return cmd_watch(args.minutes)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
