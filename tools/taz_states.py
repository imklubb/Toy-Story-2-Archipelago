#!/usr/bin/env python3
"""taz_states.py -- Taz's state table, read out of the game rather than guessed.

The game keeps its own list of state names: a pointer array at 0x00473BB0,
96 entries, index == the state id. Every STATE_ constant in game.py can be
checked against it, and the two transition tables the traps now consult can
be re-derived from the same dump.

    py -3.13 taz_states.py table      the 96 states, with the client's names
    py -3.13 taz_states.py md         rewrite tools/data/taz_states.md
    py -3.13 taz_states.py check      offline. Everything, against the dump.
    py -3.13 taz_states.py gate 0x03 0x3A
                                      would the game allow that transition?
    py -3.13 taz_states.py watch      LIVE. What state is Taz in right now?

All of it except `watch` is offline and needs only ee_dump.bin -- take one
with `python tools/taz_ramdump.py --out ee_dump.bin`. `watch` needs the game
running and the AP client closed, because only one thing at a time can hold
PINE. It writes nothing.

WHY THE POINTER ARRAY AND NOT THE STRINGS

The first attempt read the STATE_ strings where they sit in the binary and
assumed a uniform 0x10 stride. That is right for four entries and wrong from
the fifth, because the literals are packed with variable padding -- so the
numbering it produced was confidently, silently wrong. Position in the string
blob means nothing. Only the pointer array gives the ids.
"""

import importlib.util
import os
import struct
import time
import sys
import types

from taz_paths import ROOT as HERE, TOOLS      # noqa: E402

WORLD = os.path.join(HERE, "worlds", "tazwanted")
DUMP = os.path.join(HERE, "ee_dump.bin")
MD = os.path.join(TOOLS, "data", "taz_states.md")

STATE_TABLE = 0x00473BB0
STATE_COUNT = 96

# The gate at 0x002C4110 and the two jump tables it dispatches through.
GATE_FN = 0x002C4110
INSTALL_FN = 0x002C44D8
REFUSE_ARM = 0x002C41DC          # the arm that returns zero
GUM_BY_CURRENT = 0x004B45E0      # requesting gum, indexed by current - 3
GUM_BY_REQUEST = 0x004B44A0      # already in gum, indexed by requested - 3
TABLE_LEN = 0x50
TABLE_FIRST = 3                  # both are indexed from state 3


def blob():
    if not os.path.exists(DUMP):
        print("  no ee_dump.bin at %s" % DUMP)
        print("  take one with: python tools/taz_ramdump.py --out ee_dump.bin")
        raise SystemExit(2)
    with open(DUMP, "rb") as f:
        return f.read()


def word(b, a):
    return struct.unpack_from("<I", b, a)[0]


def names(b):
    """id -> STATE_NAME, straight out of the pointer array."""
    out = {}
    for i in range(STATE_COUNT):
        p = word(b, STATE_TABLE + i * 4)
        if 0x00100000 <= p < 0x00600000:
            end = b.index(b"\0", p)
            out[i] = b[p:end].decode("ascii", "replace")
    return out


def refused(b, base):
    """The states whose table entry lands on the refusing arm."""
    return frozenset(i + TABLE_FIRST for i in range(TABLE_LEN)
                     if word(b, base + i * 4) == REFUSE_ARM)


def install_sites(b):
    """Every 0x002C44D8 call, as {state id: handler}.

    Reads a1 and a2 backwards from the jal. Deliberately small and specific
    rather than a general disassembler: the one time a real one was trusted
    here it stopped silently at the first word it could not decode.
    """
    out = {}
    for a in range(0x00100000, 0x00600000 - 4, 4):
        x = word(b, a)
        if (x >> 26) != 0x03:
            continue
        if (((a + 4) & 0xF0000000) | ((x & 0x03FFFFFF) << 2)) != INSTALL_FN:
            continue
        st = hi = lo = None
        for k in range(1, 12):
            y = word(b, a - k * 4)
            op, rt, rs = y >> 26, (y >> 16) & 31, (y >> 21) & 31
            if op == 0x09 and rt == 5 and rs == 0 and st is None:
                st = y & 0xFFFF
            if op == 0x0F and rt == 6 and hi is None:
                hi = y & 0xFFFF
            if op == 0x09 and rt == 6 and lo is None:
                v = y & 0xFFFF
                lo = v - 0x10000 if v & 0x8000 else v
        if st is not None and hi is not None and lo is not None:
            out.setdefault(st, ((hi << 16) + lo) & 0xFFFFFFFF)
    return out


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


def client_names(G):
    """Which game.py constants claim which state id.

    Walked over the MODULE's globals, not over dir(G.T). game.T is a shim
    whose __getattr__ resolves names on demand, so dir() on it is empty and
    a walk over it silently finds nothing -- which is exactly what the first
    version of this did, producing a table with an empty third column and no
    complaint. Both the module and Game's own class attributes are covered.
    """
    out = {}

    def note(val, label):
        if isinstance(val, bool):
            return
        if isinstance(val, int) and 0 <= val < STATE_COUNT:
            out.setdefault(val, []).append(label)
        elif isinstance(val, (frozenset, set, tuple)):
            for v in val:
                if isinstance(v, int) and not isinstance(v, bool) \
                        and 0 <= v < STATE_COUNT:
                    out.setdefault(v, []).append(label)

    def looks_like_a_state(name):
        return (name.isupper()
                and (name.endswith("_STATE") or name.endswith("_STATES")
                     or name.endswith("STATES")))

    for name, val in vars(G).items():
        if looks_like_a_state(name):
            note(val, name)
    for name, val in vars(G.Game).items():
        if looks_like_a_state(name):
            note(val, name)
    return {k: sorted(set(v)) for k, v in out.items()}


# ------------------------------------------------------------------- verbs

def cmd_watch():
    """Print Taz's state, by name, every time it changes.

    Written for one question the table cannot answer: the state ids and their
    names are read out of the binary, so `STATE_VEHICLE` is a fact -- but
    WHICH state the shopping cart puts Taz in is not written down anywhere.
    Three of them could be it (see RIDING_STATES in game.py), and the client
    currently holds all three because nobody has looked.

    So: get on the cart and read what it says. Then RIDING_STATES can be the
    one that is true instead of the three that might be.

    Useful for anything else of the same shape. A state nobody has a name for
    is a state nobody can write a rule about.
    """
    b = blob()
    nm, G = names(b), load_game()
    mine = client_names(G)
    if G.mem is None:
        raise SystemExit("    pcsx2_mem could not be imported -- pine.py has "
                         "to be in worlds/tazwanted/pcsx2_interface/.")
    g = G.Game()
    if not g.connect():
        raise SystemExit("    could not reach PCSX2. Is it running with the "
                         "game booted, PINE on, and the AP client closed?")
    print("\n    Taz's state, live. Ctrl-C to stop.\n")
    last = object()
    try:
        while True:
            st = g.taz_state()
            if st != last:
                last = st
                if st is None:
                    print("    --    (nothing to read)")
                else:
                    ours = ", ".join(mine.get(st, [])) or ""
                    print("    0x%02X  %-28s %s"
                          % (st, nm.get(st, "?"), ours))
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()
    return 0


def cmd_table():
    b = blob()
    nm, G = names(b), load_game()
    mine = client_names(G)
    for i in range(STATE_COUNT):
        print("  0x%02X  %-28s %s"
              % (i, nm.get(i, "?"), ", ".join(mine.get(i, []))))
    return 0


def cmd_md():
    b = blob()
    nm, G = names(b), load_game()
    mine = client_names(G)
    T = G.T
    lines = [
        "# Taz's state table, from the game's own binary",
        "",
        "Regenerate with `python tools/taz_states.py md`. Do not hand-edit:",
        "every row below is read out of the pointer array at "
        "**0x%08X**," % STATE_TABLE,
        "%d entries, index == the state id. The strings it points at are"
        % STATE_COUNT,
        "packed with variable padding, so position in the string blob means",
        "nothing -- only this array gives the numbering.",
        "",
        "The third column is what `worlds/tazwanted/game.py` calls the same",
        "id, so a constant that has drifted shows up as a row where the two",
        "names disagree. `python tools/taz_states.py check` fails on that.",
        "",
        "| id | the game's name | game.py calls it |",
        "|---|---|---|",
    ]
    for i in range(STATE_COUNT):
        lines.append("| `0x%02X` | `%s` | %s |"
                     % (i, nm.get(i, "?"), ", ".join(
                         "`%s`" % m for m in mine.get(i, []))))
    lines += [
        "",
        "## The transition gate",
        "",
        "0x%08X(taz, wanted) answers whether Taz may leave the state he is"
        % GATE_FN,
        "in for the one being asked for, and returns zero for no. Its caller",
        "0x%08X installs a state handler only when that answer was yes;"
        % INSTALL_FN,
        "the client's `transition_ok` is a port of it.",
        "",
        "Requesting `STATE_BUBBLEGUM` dispatches through a jump table at",
        "0x%08X indexed by the CURRENT state minus %d. These refuse:"
        % (GUM_BY_CURRENT, TABLE_FIRST),
        "",
    ]
    for s in sorted(refused(b, GUM_BY_CURRENT)):
        lines.append("- `0x%02X` %s" % (s, nm.get(s, "?")))
    lines += [
        "",
        "And while Taz is ALREADY chewing gum, 0x%08X indexed by the"
        % GUM_BY_REQUEST,
        "REQUESTED state minus %d refuses these:" % TABLE_FIRST,
        "",
    ]
    for s in sorted(refused(b, GUM_BY_REQUEST)):
        lines.append("- `0x%02X` %s" % (s, nm.get(s, "?")))
    lines += [
        "",
        "`0x03 STATE_SLIDE` at the top of the first list is the whole of the",
        "1.0.1 Bubble Gum bug: the engine refuses gum out of a slip, and the",
        "client wrote the request field anyway.",
        "",
        "## State handlers installed through 0x%08X" % INSTALL_FN,
        "",
        "| state | name | handler |",
        "|---|---|---|",
    ]
    for st, fn in sorted(install_sites(b).items()):
        if st >= STATE_COUNT:
            continue
        lines.append("| `0x%02X` | `%s` | `0x%08X` |"
                     % (st, nm.get(st, "?"), fn))
    lines.append("")
    os.makedirs(os.path.dirname(MD), exist_ok=True)
    with open(MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("  wrote %s  (%d lines)" % (MD, len(lines)))
    return 0


def cmd_gate(args):
    if len(args) < 2:
        print("  usage: taz_states.py gate <current> <wanted>")
        return 2
    b = blob()
    nm, G = names(b), load_game()
    cur, want = int(args[0], 0), int(args[1], 0)
    ok = G.T.transition_ok(cur, want)
    print("\n  0x%02X %-26s  ->  0x%02X %-26s   %s\n"
          % (cur, nm.get(cur, "?"), want, nm.get(want, "?"),
             "ALLOWED" if ok else "REFUSED"))
    return 0


def cmd_check():
    """Everything game.py believes about states, against the binary."""
    b = blob()
    nm, G = names(b), load_game()
    T = G.T
    good = [0, 0]

    def check(label, cond, detail=""):
        good[1] += 1
        good[0] += 1 if cond else 0
        print("  %s  %s%s" % ("ok  " if cond else "FAIL", label,
                              "" if cond or not detail else "   " + detail))

    print("\n  the state table\n")
    check("the pointer array reads as %d names" % STATE_COUNT,
          len(nm) == STATE_COUNT, "%d found" % len(nm))
    check("every name looks like a state name",
          all(v.startswith("STATE_") for v in nm.values()),
          sorted(v for v in nm.values() if not v.startswith("STATE_"))[:3])

    print("\n  game.py's constants against it\n")
    pairs = [
        ("BUBBLEGUM_STATE", "STATE_BUBBLEGUM"),
        ("EAT_BAD_FOOD_STATE", "STATE_BADFOOD"),
        ("ELECTROCUTE_STATE", "STATE_ELECTROCUTED"),
        ("SQUASH_STATE", "STATE_MOVESQUASHED"),
        ("ONICE_STATE", "STATE_ONICE"),
        ("SPINONICE_STATE", "STATE_SPINONICE"),
        ("MOVE_STATE", "STATE_MOVE"),
        ("IDLE_STATE", "STATE_IDLE"),
        ("CAUGHT_STATE", "STATE_NET"),
        ("CAGED_STATE", "STATE_CAGED"),
        ("CAGED_MOVE_STATE", "STATE_CAGEDMOVE"),
        ("COASTER_STATE", "STATE_ONMINECART"),
        ("TNT_STATE", "STATE_BADFOOD"),
        ("BOSS_LOSS_STATE", "STATE_PLAYANIMANDFREEZE"),
        ("SLIDE_STATE", "STATE_SLIDE"),
        ("GETUPFROMSLIDE_STATE", "STATE_GETUPFROMSLIDE"),
        ("SPINUP_STATE", "STATE_SPINUP"),
        ("SPIN_STATE", "STATE_SPIN"),
        ("SPINDOWN_STATE", "STATE_SPINDOWN"),
        ("PHONEBOX_STATE", "STATE_ENTERINGPHONEBOX"),
        ("VEHICLE_STATE", "STATE_VEHICLE"),
        # The states in which the game is moving Taz and an incoming filler
        # or trap has to wait -- MID_MOVE_STATES in game.py. Named here so
        # every one of them is a fact this checks rather than a number.
        ("PROJECTILE_STATE", "STATE_PROJECTILE"),
        ("PROJECTILESLIDE_STATE", "STATE_PROJECTILESLIDE"),
        ("SPRUNG_STATE", "STATE_SPRUNG"),
        ("DONOTHING_STATE", "STATE_DONOTHING"),
        ("WATERSLIDE_STATE", "STATE_WATERSLIDE"),
        ("INTRANSPORT_STATE", "STATE_INTRANSPORT"),
    ]
    for attr, want in pairs:
        val = getattr(T, attr, None)
        check("%-22s is %s" % (attr, want), nm.get(val) == want,
              "0x%02X is %s" % (val, nm.get(val)) if val is not None
              else "missing")

    print("\n  the front end\n")
    check("FRONTEND_STATES are the two front-end states",
          {nm.get(s) for s in T.FRONTEND_STATES}
          == {"STATE_FRONTEND", "STATE_FRONTENDUSE"},
          sorted(nm.get(s) for s in T.FRONTEND_STATES))

    print("\n  the transition tables\n")
    check("GUM_REFUSES_CURRENT matches 0x%08X" % GUM_BY_CURRENT,
          T.GUM_REFUSES_CURRENT == refused(b, GUM_BY_CURRENT))
    check("IN_GUM_REFUSES_REQUEST matches 0x%08X" % GUM_BY_REQUEST,
          T.IN_GUM_REFUSES_REQUEST == refused(b, GUM_BY_REQUEST))
    check("STATE_SLIDE is in the first of those -- the 1.0.1 bug",
          T.SLIDE_STATE in T.GUM_REFUSES_CURRENT)
    check("SPIN_STATES is the three spin states the table names",
          {nm.get(s) for s in T.Game.SPIN_STATES}
          == {"STATE_SPINUP", "STATE_SPIN", "STATE_SPINDOWN"},
          sorted(nm.get(s) for s in T.Game.SPIN_STATES))

    print("\n  the state handlers\n")
    sites = install_sites(b)
    for attr_fn, attr_st in (("EAT_BAD_FOOD_FN", "EAT_BAD_FOOD_STATE"),
                             ("ONICE_FN", "ONICE_STATE")):
        st, fn = getattr(T, attr_st), getattr(T, attr_fn)
        check("%-16s is what 0x%08X is passed for %s"
              % (attr_fn, INSTALL_FN, nm.get(st)), sites.get(st) == fn,
              "site says 0x%08X" % sites[st] if st in sites else "no site")

    # SPINONICE comes from the other arm of the same function, so check the
    # pair rather than a single instruction.
    found, hi = [], None
    for k in range(48):
        y = word(b, T.PUT_ON_ICE_FN + k * 4)
        op, rt = y >> 26, (y >> 16) & 31
        if op == 0x0F and rt == 6:
            hi = y & 0xFFFF
        elif op == 0x09 and rt == 6 and hi is not None:
            v = y & 0xFFFF
            found.append(((hi << 16) + (v - 0x10000 if v & 0x8000 else v))
                         & 0xFFFFFFFF)
            hi = None
    check("0x%08X loads exactly ONICE_FN and SPINONICE_FN" % T.PUT_ON_ICE_FN,
          set(found) == {T.ONICE_FN, T.SPINONICE_FN},
          ", ".join("0x%08X" % f for f in found))

    print("\n  %d/%d checks passed\n" % (good[0], good[1]))
    return 0 if good[0] == good[1] else 1


def main():
    verb = sys.argv[1] if len(sys.argv) > 1 else ""
    if verb == "table":
        return cmd_table()
    if verb == "md":
        return cmd_md()
    if verb == "check":
        return cmd_check()
    if verb == "gate":
        return cmd_gate(sys.argv[2:])
    if verb == "watch":
        return cmd_watch()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
