#!/usr/bin/env python3
"""taz_ice.py -- watch what the game actually does when Taz slides.

No Archipelago, no server, no seed. Close the AP client first -- PINE takes
one connection at a time -- and run this instead. It talks to PCSX2 directly.

WHY IT EXISTS
-------------
Three attempts at "dynamite should stop a sliding Taz" have been reasoned out
of the disassembly and three have been wrong in play. So this stops reasoning
and starts recording. It measures Taz's SPEED from his position rather than
from any field anyone has guessed the meaning of, so "did he stop" is a
number and not a theory, and it surveys the objects hanging off Taz so the
field that matters can be found by watching it change instead of by argument.

THE EXPERIMENT
--------------
Three recordings. Together they say exactly what the game does that we do
not. Run each one, then send me the three .json files.

  1  BASELINE -- what stopping looks like.
     Stand on ordinary ground and eat dynamite.

         py -3.13 taz_ice.py watch --out ice1_normal.json

  2  VANILLA ICE -- what the GAME does about it.
     Ice Kingdome. Stand on the real ice and eat dynamite there.

         py -3.13 taz_ice.py watch --out ice2_vanilla.json

  3  OUR TRAP -- what WE do about it.
     Anywhere. This fires the Slippery Trap through the shipped code, waits,
     then fires the dynamite through the shipped code, so it reproduces the
     bug on demand without hunting for a stick of TNT.

         py -3.13 taz_ice.py trap --out ice3_trap.json

If 2 stops him and 3 does not, the diff of the two recordings IS the answer.
If 2 does not stop him either, then the game has never handled this and we
are inventing the behaviour -- which is worth knowing before inventing it a
fourth time.

THE FOURTH RECORDING -- the one that decides the redesign
--------------------------------------------------------
The three above showed that STATE_ONICE is the problem, not the cure: a
dynamite requested while Taz is in it enters and falls straight back out,
because the state handler at +0x108 is left unconsumed. So the question is
whether the STATE is needed at all, or whether the grip alone is what makes
him slide.

    py -3.13 taz_ice.py grip --tnt 8 --out ice4_griponly.json

That holds the grip at 1.0 and NEVER touches Taz's state. If he slides while
walking about in STATE_MOVE, the whole trap becomes "hold one float" and
every problem we have had disappears with the state. If he does not slide,
the state is doing the work and we need a different answer.

VERBS
-----
    py -3.13 taz_ice.py check                offline. Prove the tool works.
    py -3.13 taz_ice.py grip  [--out F]      hold the grip, touch nothing else
    py -3.13 taz_ice.py watch [--out F]      record only. Writes NOTHING.
    py -3.13 taz_ice.py trap  [--out F]      fire the trap, then record
    py -3.13 taz_ice.py fields               one snapshot, every field named
    py -3.13 taz_ice.py hunt                 which fields move when he slides

OPTIONS
    --seconds N     how long to record (default 45)
    --countdown N   seconds before anything is fired (default 6)
    --tnt N         seconds after the trap to fire the dynamite (default 8,
                    0 = never; eat a real stick yourself instead)
    --survey        also dump 512 bytes of each object every sample. Bigger
                    files, and the only way to find a field nobody has named.
"""

import argparse
import importlib.util
import json
import os
import struct
import sys
import time
import types

from taz_paths import ROOT as HERE, TOOLS      # noqa: E402

WORLD = os.path.join(HERE, "worlds", "tazwanted")

# ---------------------------------------------------------------- what to read
#
# Everything here is either already in game.py or was read out of the dump in
# this session. Nothing is a guess about MEANING -- where the meaning is
# uncertain the name says so, and `hunt` is the verb for settling it.
TAZ_PTR = 0x003FF060
LEVEL_ID = 0x003FF048
GAME_STATE = 0x003FF040

O_POS = 0x0C0           # x, y, z floats
O_MOVE_PTR = 0x1C0      # the movement object
O_UNK1C4 = 0x1C4        # the object STATE_ONICE zeroes +0x1C of
O_STATE_PTR = 0x1C8
O_COSTUME_PTR = 0x1CC

S_ICE_TIMER = 0x0A0     # float. STATE_ONICE ends when it passes 0.3
S_STATE = 0x0B0
S_FALLBACK = 0x0B4      # the state to return to
S_PREV = 0x0B8
S_HANDLER = 0x108       # one-shot; cleared after it runs
S_REQUEST = 0x10C       # -1 means nothing pending

M_GRIP = 0x104          # float. 0.7 walking, 1.0 on ice. 0x0023BC08 writes it

ONICE, SPINONICE, BADFOOD = 0x1F, 0x20, 0x4F
GRIP_NORMAL_BITS, GRIP_ICE_BITS = 0x3F333333, 0x3F800000

# Read every sample, as one batched PINE request.
SCALARS = [
    ("state",     "state", S_STATE,      "u8"),
    ("request",   "state", S_REQUEST,    "i32"),
    ("handler",   "state", S_HANDLER,    "x32"),
    ("icetimer",  "state", S_ICE_TIMER,  "f32"),
    ("fallback",  "state", S_FALLBACK,   "u8"),
    ("prev",      "state", S_PREV,       "u8"),
    ("grip",      "move",  M_GRIP,       "f32"),
    ("unk1C4_1C", "unk",   0x1C,         "f32"),
    ("px",        "taz",   O_POS + 0,    "f32"),
    ("py",        "taz",   O_POS + 4,    "f32"),
    ("pz",        "taz",   O_POS + 8,    "f32"),
]

SURVEY = {"move": (0x000, 0x200), "state": (0x000, 0x120), "taz": (0x0C0, 0x100)}

RATE = 0.02             # 50 samples a second


def state_names():
    """id -> STATE_NAME, from the game's own table, if a dump is to hand."""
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


NM = {}


def sname(v):
    n = NM.get(v)
    return "0x%02X %s" % (v, n[6:] if n and n.startswith("STATE_") else "?")


def load_game():
    """The real game.py, so `trap` drives the SHIPPED code and not a copy."""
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


def as_f32(u):
    return struct.unpack("<f", struct.pack("<I", u & 0xFFFFFFFF))[0]


# --------------------------------------------------------------------- reading

class Reader:
    """One batched sample of everything, per tick."""

    def __init__(self, pine):
        self.p = pine
        self.bad = 0

    def objects(self):
        taz = self.p.r32(TAZ_PTR)
        if not (0x00100000 <= taz < 0x02000000):
            return None
        move, unk, state, cost = self.p.many(
            [taz + O_MOVE_PTR, taz + O_UNK1C4, taz + O_STATE_PTR,
             taz + O_COSTUME_PTR])
        objs = {"taz": taz, "move": move, "unk": unk, "state": state,
                "costume": cost}
        for k, v in objs.items():
            if not (0x00100000 <= v < 0x02000000):
                return None
        return objs

    def sample(self, survey=False):
        objs = self.objects()
        if objs is None:
            self.bad += 1
            return None
        addrs = [objs[which] + off for _, which, off, _ in SCALARS]
        raw = self.p.many(addrs)
        out = {"t": time.time(), "objs": {k: v for k, v in objs.items()}}
        for (name, _, _, kind), u in zip(SCALARS, raw):
            if kind == "f32":
                out[name] = round(as_f32(u), 5)
            elif kind == "u8":
                out[name] = u & 0xFF
            elif kind == "i32":
                out[name] = u - 0x100000000 if u & 0x80000000 else u
            else:
                out[name] = u
        if survey:
            blocks = {}
            for which, (lo, hi) in SURVEY.items():
                base = objs[which] + lo
                words = self.p.many(list(range(base, objs[which] + hi, 4)))
                blocks[which] = words
            out["survey"] = blocks
        return out


def speed_of(rows, i, window=3):
    """Units per second, measured from position. No field is trusted for it."""
    j = max(0, i - window)
    if j == i:
        return 0.0
    dt = rows[i]["t"] - rows[j]["t"]
    if dt <= 0:
        return 0.0
    d = sum((rows[i][k] - rows[j][k]) ** 2 for k in ("px", "py", "pz")) ** 0.5
    return d / dt


# ------------------------------------------------------------------- reporting

def report(rows, title):
    print("\n  %s\n" % title)
    if not rows:
        print("    nothing recorded.")
        return
    print("     time   state                 grip   icetmr   speed  request")
    print("     " + "-" * 66)
    t0 = rows[0]["t"]
    last = None
    for i, r in enumerate(rows):
        sp = speed_of(rows, i)
        key = (r["state"], round(r["grip"], 2), sp > 1.0)
        if key == last:
            continue
        last = key
        req = r["request"]
        print("    %6.2fs  %-20s %5.2f  %6.3f  %6.1f  %s"
              % (r["t"] - t0, sname(r["state"]), r["grip"], r["icetimer"],
                 sp, "-" if req == -1 else sname(req & 0xFF)))

    # The one number that settles the argument.
    print()
    for st, label in ((BADFOOD, "eating dynamite"), (ONICE, "on the ice")):
        seg = [i for i, r in enumerate(rows) if r["state"] == st]
        if not seg:
            continue
        sp = [speed_of(rows, i) for i in seg]
        secs = rows[seg[-1]]["t"] - rows[seg[0]]["t"]
        print("     %-16s %5.2fs   speed  start %6.1f   end %6.1f   max %6.1f"
              % (label, secs, sp[0], sp[-1], max(sp)))
        if st == BADFOOD:
            print("     %-16s grip during it: %s"
                  % ("", sorted({round(rows[i]["grip"], 3) for i in seg})))
            print("     %-16s -> HE %s"
                  % ("", "STOPPED" if sp[-1] < 5.0 else "KEPT MOVING"))


def save(rows, path, meta):
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": rows}, f)
    print("\n     wrote %s   (%d samples)" % (path, len(rows)))
    print("     Send me this file.")


# ---------------------------------------------------------------------- verbs

def record(p, secs, survey, fire=None, note=""):
    """Sample until the time is up. `fire` is called with elapsed seconds."""
    r = Reader(p)
    rows = []
    t0 = time.time()
    nxt = t0
    fired = set()
    try:
        while time.time() - t0 < secs:
            now = time.time()
            if now < nxt:
                time.sleep(max(0, nxt - now))
            nxt = max(nxt + RATE, time.time())
            s = r.sample(survey=survey)
            if s is None:
                continue
            rows.append(s)
            if fire:
                fire(now - t0, fired, rows)
    except KeyboardInterrupt:
        print("\n     stopped early.")
    if r.bad:
        print("     (%d samples skipped -- Taz did not exist yet)" % r.bad)
    return rows


def cmd_watch(args, p):
    print("\n  RECORDING ONLY. This writes nothing to the game.\n")
    print("  Get set up, then do the thing: walk about, then eat the")
    print("  dynamite. Ctrl-C when you are done.\n")
    for i in range(args.countdown, 0, -1):
        print("     starting in %d..." % i, end="\r")
        time.sleep(1)
    print("     recording.            ")
    rows = record(p, args.seconds, args.survey)
    report(rows, "what happened")
    save(rows, args.out, {"verb": "watch", "note": args.note})
    return 0


def cmd_trap(args, p):
    """Fire the SHIPPED slippery trap, then the SHIPPED dynamite."""
    G = load_game()
    mem = PineMem(p)
    G.mem = mem
    g = G.Game()

    print("\n  Firing the shipped Game.grant_effect, exactly as client.py")
    print("  does: one call every 0.1s, holding the effect the same way.\n")
    for i in range(args.countdown, 0, -1):
        print("     slippery trap in %d...  (start moving)" % i, end="\r")
        time.sleep(1)
    print("     recording.                          ")

    state = {"active": {}, "said": set()}

    def fire(elapsed, fired, rows):
        # The client's own loop, at the client's own rate.
        if int(elapsed * 10) == getattr(fire, "_last", -1):
            return
        fire._last = int(elapsed * 10)
        if "slip" not in fired:
            got = g.grant_effect("slippery")
            if got != "defer":
                fired.add("slip")
                state["active"]["slippery"] = got
                print("    %6.2fs  >>> SLIPPERY TRAP fired" % elapsed)
            return
        for done in g.hold_traps(state["active"]):
            state["active"].pop(done, None)
            if done == "slippery":
                g.end_slippery()
                print("    %6.2fs  >>> slippery trap ended" % elapsed)
        if args.tnt and elapsed >= args.tnt and "tnt" not in fired:
            got = g.grant_effect("dynamite")
            if got != "defer":
                fired.add("tnt")
                print("    %6.2fs  >>> DYNAMITE fired" % elapsed)

    rows = record(p, args.seconds, args.survey, fire=fire)
    report(rows, "what happened")
    save(rows, args.out, {"verb": "trap", "tnt_at": args.tnt,
                          "note": args.note})
    return 0


def cmd_grip(args, p):
    """Hold the grip high and leave the state completely alone.

    The experiment that decides whether the Slippery Trap needs STATE_ONICE
    at all. Every state's entry code sets the grip to 0.7 for itself, so
    holding 1.0 means re-writing it -- but ONLY that one float. Taz stays in
    STATE_MOVE, STATE_JUMP, whatever he was doing.

    If he slides like that, then "all surfaces are slippery" is literally one
    float, the slip animation never comes into it, and dynamite behaves
    exactly as it does on dry land because nothing has touched his state.
    """
    r = Reader(p)
    objs = r.objects()
    if objs is None:
        print("\n  Taz does not exist right now -- load a level first.\n")
        return 1
    addr = objs["move"] + M_GRIP
    bits = struct.unpack("<I", struct.pack("<f", args.value))[0]
    was = p.r32(addr)

    print("\n  Holding [taz+0x1C0]+0x104 at %.2f  (was %.2f), %d times a"
          " second." % (args.value, as_f32(was), args.hz))
    print("  NOTHING else is written -- no state, no request, no handler.")
    print("  Walk, run, turn, stop. Does he slide?\n")
    for i in range(args.countdown, 0, -1):
        print("     starting in %d..." % i, end="\r")
        time.sleep(1)
    print("     holding.                ")

    period = 1.0 / max(1, args.hz)
    state = {"last": 0.0}

    def fire(elapsed, fired, rows):
        now = time.time()
        # Re-assert only at the chosen rate, so --hz means something. Taz's
        # object can be rebuilt on a level change, so the address is
        # re-derived rather than cached.
        if now - state["last"] >= period:
            state["last"] = now
            o = r.objects()
            if o:
                p.w32(o["move"] + M_GRIP, bits)
        if args.tnt and elapsed >= args.tnt and "tnt" not in fired:
            fired.add("tnt")
            G = load_game()
            G.mem = PineMem(p)
            got = G.Game().grant_effect("dynamite")
            print("    %6.2fs  >>> DYNAMITE fired  (%s)"
                  % (elapsed, "landed" if got != "defer" else "DEFERRED"))

    rows = record(p, args.seconds, args.survey, fire=fire)
    o = r.objects()
    if o:
        p.w32(o["move"] + M_GRIP, GRIP_NORMAL_BITS)
        print("     grip put back to 0.7.")
    report(rows, "what happened")

    states = sorted({x["state"] for x in rows})
    print("\n     states he passed through: %s"
          % ", ".join(sname(v) for v in states))
    iced = [v for v in states if v in (ONICE, SPINONICE)]
    print("     ice states entered: %s" % (iced or "NONE -- as intended"))
    save(rows, args.out, {"verb": "grip", "value": args.value,
                          "hz": args.hz, "tnt_at": args.tnt,
                          "note": args.note})
    print("\n  THE TWO QUESTIONS:")
    print("    1. Did he slide about like he was on ice?")
    print("    2. If dynamite was fired, did it last a full three seconds")
    print("       and stop him -- the way it does on dry land?\n")
    return 0


def cmd_fields(args, p):
    """One snapshot, everything named, for a quick sanity look."""
    r = Reader(p)
    s = r.sample()
    if s is None:
        print("\n  Taz does not exist right now -- load a level first.\n")
        return 1
    print("\n  objects")
    for k, v in s["objs"].items():
        print("     %-8s %08X" % (k, v))
    print("\n  fields")
    for name, which, off, _ in SCALARS:
        print("     %-12s %-6s +0x%03X   %s"
              % (name, which, off,
                 sname(s[name]) if name == "state" else s[name]))
    print("\n     grip reads %s"
          % ("1.0 SLIDING" if abs(s["grip"] - 1.0) < 1e-4
             else "0.7 normal" if abs(s["grip"] - 0.7) < 1e-4
             else "%.4f -- neither of the two known values" % s["grip"]))
    print()
    return 0


def cmd_hunt(args, p):
    """Which fields differ between sliding and not sliding.

    Take a snapshot now, then again when told. Everything that changed is
    printed, as raw words and as floats. This is the verb for finding a
    field nobody has named, and it is deliberately dumb: no theory, just a
    diff of two moments.
    """
    r = Reader(p)
    print("\n  Stand still on ORDINARY ground. Press Enter.")
    input()
    a = r.sample(survey=True)
    print("  Now get onto ICE and stay sliding. Press Enter.")
    input()
    b = r.sample(survey=True)
    if a is None or b is None:
        print("\n  Could not read Taz. Load a level first.\n")
        return 1
    if a["objs"] != b["objs"]:
        print("\n  NOTE: the objects moved between the two samples --")
        print("  offsets still line up, addresses do not.\n")
    print("\n  fields that differ  (offset, walking -> sliding)\n")
    for which, (lo, hi) in SURVEY.items():
        wa, wb = a["survey"][which], b["survey"][which]
        for i, (x, y) in enumerate(zip(wa, wb)):
            if x == y:
                continue
            off = lo + i * 4
            fx, fy = as_f32(x), as_f32(y)
            pretty = ""
            if -1e6 < fx < 1e6 and -1e6 < fy < 1e6:
                pretty = "   (%.4f -> %.4f)" % (fx, fy)
            print("     %-6s +0x%03X   %08X -> %08X%s"
                  % (which, off, x, y, pretty))
    print("\n  Anything that changed AND stays changed while he slides is a")
    print("  candidate. Send me this output.\n")
    return 0


# ------------------------------------------------------------------ the shim

class PineMem:
    """Just enough of pcsx2_mem for game.py, over this tool's connection."""

    def __init__(self, p):
        self.p = p

    def is_hooked(self):
        return True

    def hook(self):
        return True

    def valid_ptr(self, a):
        return a is not None and 0x00100000 <= a < 0x02000000

    def read_u32(self, a):
        return self.p.r32(a)

    def write_u32(self, a, v):
        self.p.w32(a, v)

    def read_u8(self, a):
        return self.p.r32(a & ~3) >> ((a & 3) * 8) & 0xFF

    def write_u8(self, a, v):
        base = a & ~3
        w = self.p.r32(base)
        sh = (a & 3) * 8
        self.p.w32(base, (w & ~(0xFF << sh)) | ((v & 0xFF) << sh))

    def read_bytes(self, a, n):
        return self.p.bytes_at(a, n)

    def write_bytes(self, a, d):
        for i in range(0, len(d), 4):
            self.p.w32(a + i, struct.unpack("<I", d[i:i + 4].ljust(4, b"\0"))[0])

    def read_float(self, a):
        return as_f32(self.p.r32(a))

    def write_float(self, a, v):
        self.p.w32(a, struct.unpack("<I", struct.pack("<f", v))[0])

    def deref(self, addr, *offs):
        p = self.read_u32(addr)
        for o in offs[:-1]:
            p = self.read_u32(p + o)
        return (p + offs[-1]) if offs else p


# ------------------------------------------------------------------- offline

def cmd_check(args):
    """Prove the tool reads the right things, before it costs emulator time."""
    ok = [0, 0]

    def check(label, good, detail=""):
        ok[1] += 1
        ok[0] += 1 if good else 0
        print("  %s  %s%s" % ("ok  " if good else "FAIL", label,
                              "" if good or not detail else "   " + detail))

    print("\n  the offsets, against the shipped game.py\n")
    G = load_game()
    T = G.T
    pairs = [("TAZ_PTR", TAZ_PTR, T.TAZ_PTR),
             # Taz has no O_POS of its own in game.py; E_POS is the same
             # offset and says so in its comment, so that is what this
             # checks against rather than nothing.
             ("O_POS (== E_POS)", O_POS, T.E_POS),
             ("O_MOVE_PTR", O_MOVE_PTR, T.O_MOVE_PTR),
             ("O_STATE_PTR", O_STATE_PTR, T.O_STATE_PTR),
             ("O_COSTUME_PTR", O_COSTUME_PTR, T.O_COSTUME_PTR),
             ("S_STATE", S_STATE, T.S_STATE),
             ("S_HANDLER", S_HANDLER, T.S_HANDLER),
             ("S_REQUEST", S_REQUEST, G.S_REQUEST),
             ("S_ICE_TIMER", S_ICE_TIMER, T.S_ICE_TIMER),
             ("M_GRIP", M_GRIP, T.M_GRIP),
             ("ONICE", ONICE, T.ONICE_STATE),
             ("BADFOOD", BADFOOD, T.EAT_BAD_FOOD_STATE),
             ("GRIP_NORMAL_BITS", GRIP_NORMAL_BITS, T.GRIP_NORMAL_BITS),
             ("GRIP_ICE_BITS", GRIP_ICE_BITS, T.GRIP_ICE_BITS)]
    for name, mine, theirs in pairs:
        check("%-18s matches game.py" % name, mine == theirs,
              "0x%X vs 0x%X" % (mine, theirs))

    print("\n  speed is measured, not read from any field\n")
    rows = [{"t": 0.0, "px": 0.0, "py": 0.0, "pz": 0.0},
            {"t": 0.1, "px": 10.0, "py": 0.0, "pz": 0.0},
            {"t": 0.2, "px": 20.0, "py": 0.0, "pz": 0.0},
            {"t": 0.3, "px": 30.0, "py": 0.0, "pz": 0.0}]
    check("100 units in a tenth of a second reads as 100/s",
          abs(speed_of(rows, 3, window=1) - 100.0) < 1e-6,
          "%.3f" % speed_of(rows, 3, window=1))
    still = [{"t": i * 0.1, "px": 5.0, "py": 1.0, "pz": 2.0} for i in range(4)]
    check("standing still reads as zero", speed_of(still, 3) == 0.0)

    print("\n  the report can tell the two outcomes apart\n")
    def fake(speeds):
        return [{"t": i * 0.02, "state": BADFOOD, "grip": 1.0, "icetimer": 0.0,
                 "request": -1,
                 "px": sum(speeds[:i]) * 0.02, "py": 0.0, "pz": 0.0}
                for i in range(len(speeds))]
    moving = fake([200.0] * 40)
    stopped = fake([200.0] * 5 + [0.0] * 35)
    check("a Taz who keeps moving is measured as moving",
          speed_of(moving, 39) > 5.0, "%.1f" % speed_of(moving, 39))
    check("a Taz who stops is measured as stopped",
          speed_of(stopped, 39) < 5.0, "%.1f" % speed_of(stopped, 39))

    print("\n  the grip values the `grip` verb writes\n")
    for v, want in ((0.7, GRIP_NORMAL_BITS), (1.0, GRIP_ICE_BITS)):
        got = struct.unpack("<I", struct.pack("<f", v))[0]
        check("%.1f packs to the game's own 0x%08X" % (v, want), got == want,
              "0x%08X" % got)
    check("and unpacking is the inverse", abs(as_f32(GRIP_ICE_BITS) - 1.0)
          < 1e-6)

    print("\n  %d/%d passed" % (ok[0], ok[1]))
    if ok[0] != ok[1]:
        print("  Do NOT spend emulator time on this until it is fixed.\n")
        return 1
    print("  The tool reads what it claims to. Safe to run live.\n")
    return 0


def main():
    global NM
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("verb", nargs="?",
                    choices=("check", "watch", "trap", "grip", "fields",
                             "hunt"))
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--countdown", type=int, default=6)
    ap.add_argument("--tnt", type=float, default=8.0)
    ap.add_argument("--survey", action="store_true")
    ap.add_argument("--value", type=float, default=1.0,
                    help="the grip to hold (0.7 walking, 1.0 ice)")
    ap.add_argument("--hz", type=int, default=10,
                    help="how often to re-assert it; 10 = the client's rate")
    ap.add_argument("--out", default="")
    ap.add_argument("--note", default="")
    args = ap.parse_args()
    if not args.verb:
        ap.print_help()
        return 2
    NM = state_names()
    if args.verb == "check":
        return cmd_check(args)

    import taz_steal as S
    p = S.Pine().connect()
    print("     connected to PCSX2.")
    if args.verb == "watch":
        return cmd_watch(args, p)
    if args.verb == "trap":
        return cmd_trap(args, p)
    if args.verb == "grip":
        return cmd_grip(args, p)
    if args.verb == "fields":
        return cmd_fields(args, p)
    if args.verb == "hunt":
        return cmd_hunt(args, p)
    return 2


if __name__ == "__main__":
    sys.exit(main())
