#!/usr/bin/env python3
"""taz_slip_test.py -- the three 1.0.1 changes, offline.

    py -3.13 taz_slip_test.py

No emulator, no ROM, no save file, no server. Every check below drives the
SHIPPED code out of worlds/tazwanted/ -- game.py's own transition_ok, its own
grant_effect and hold_traps, and client.py's own save_file_prompt -- over a
fake EE. Nothing here is a reimplementation of the thing being tested.

WHAT IT COVERS

  1  BUBBLE GUM DURING A SLIP.
     The game keeps a gate at 0x002C4110 that answers "may Taz go from the
     state he is in to the one being asked for", and 0x002C44D8 -- the
     function the request-path traps imitate -- installs the handler only if
     that answer was yes. The client never asked. STATE_SLIDE is the first
     entry in the gum's own refusal table, so gum arriving mid-slip is
     exactly the combination the engine refuses, and the client forced it.

  2  THE SLIPPERY TRAP.
     STATE_ONICE for twenty seconds, entered the way 0x00218FC0 enters it.

  3  THE SAVE FILE PROMPT.
     Not until Taz is standing on the front end.

Where ee_dump.bin is present the jump tables are re-derived from it and
compared against the frozen sets in game.py, so the constants cannot drift
away from the binary they came from. Without a dump those checks are SKIPPED
and say so -- a skipped check is never counted as a pass.
"""

import importlib.util
import os
import struct
import sys
import types

from taz_paths import ROOT as HERE, TOOLS      # noqa: E402

WORLD = os.path.join(HERE, "worlds", "tazwanted")
DUMP = os.path.join(HERE, "ee_dump.bin")

PASS = [0]
FAIL = [0]
SKIP = [0]


def check(label, got, want=True, detail=""):
    if got == want:
        PASS[0] += 1
        print("  ok    %s" % label)
    else:
        FAIL[0] += 1
        print("  FAIL  %s\n          got %r, wanted %r %s"
              % (label, got, want, detail))


def skip(label, why):
    SKIP[0] += 1
    print("  --    %s   (skipped: %s)" % (label, why))


def head(title):
    print("\n  %s\n" % title)


# --------------------------------------------------------------- the world

def load_game():
    """The real game.py, under a synthetic package, exactly as taz_trap does."""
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


class FakeMem:
    """Enough of pcsx2_mem to run the real methods with nothing plugged in."""

    EE_MIN, EE_MAX = 0x00100000, 0x02000000
    TAZ, STATE, COSTUME, ACTOR = 0x00500000, 0x00510000, 0x00520000, 0x00530000

    def __init__(self):
        self.w = {}
        self.writes = []

    def valid_ptr(self, p):
        return p is not None and self.EE_MIN <= p < self.EE_MAX

    def read_u32(self, a):
        v = self.w.get(a, 0)
        return v if isinstance(v, int) else 0

    def write_u32(self, a, v):
        self.writes.append((a, v))
        self.w[a] = v & 0xFFFFFFFF

    def read_u8(self, a):
        v = self.w.get(a, 0)
        return (v if isinstance(v, int) else 0) & 0xFF

    def write_u8(self, a, v):
        self.writes.append((a, v))
        self.w[a] = v & 0xFF

    def read_bytes(self, a, n):
        v = self.w.get(a, b"\0" * n)
        return v if isinstance(v, bytes) else struct.pack("<I", v)[:n]

    def write_bytes(self, a, d):
        self.writes.append((a, d))
        self.w[a] = d

    def read_float(self, a):
        return struct.unpack("<f", self.read_bytes(a, 4))[0]

    def write_float(self, a, v):
        self.write_bytes(a, struct.pack("<f", v))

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


class Rig:
    """A wired-up fake EE with Taz in a state of your choosing."""

    def __init__(self):
        self.G = load_game()
        self.mem = FakeMem()
        self.clock = Clock()
        self.G.mem = self.mem
        self.G.time = self.clock
        self.g = self.G.Game()
        self.T = self.G.T

    @property
    def req(self):
        return self.mem.STATE + self.G.S_REQUEST

    @property
    def handler(self):
        return self.mem.STATE + self.T.S_HANDLER

    @property
    def state(self):
        return self.mem.STATE + self.T.S_STATE

    def at(self, st, settle=True):
        """Put Taz in state `st` and let the settle timers run out."""
        m, T = self.mem, self.T
        m.w.clear()
        m.writes.clear()
        m.write_u32(T.TAZ_PTR, m.TAZ)
        m.write_u32(T.ACTOR_PTR, m.ACTOR)
        m.write_u32(m.TAZ + T.O_STATE_PTR, m.STATE)
        m.write_u32(m.TAZ + T.O_COSTUME_PTR, m.COSTUME)
        m.write_u32(self.state, st)
        m.write_u32(self.req, st)
        self.g._safe_since = None
        self.g._playable_since = None
        self.g._menu_since = None
        if settle:
            for _ in range(6):
                self.clock.now += 0.1
                self.g.safe_to_interrupt()
                self.g.playable()
        m.writes.clear()

    def move_to(self, st):
        """The GAME moves Taz, without disturbing anything else."""
        self.mem.write_u32(self.state, st)
        self.mem.writes.clear()


# ------------------------------------------------------- 1. the gate itself

def test_gate(r):
    head("the transition gate, ported from 0x002C4110")
    T = r.T
    ok = T.transition_ok

    SLIDE, GUM, ICE, SPIN = 0x03, T.BUBBLEGUM_STATE, T.ONICE_STATE, 0x0D

    check("gum is REFUSED out of a slip -- the 1.0.1 bug, in one line",
          ok(SLIDE, GUM), False)
    check("gum is refused off the ice too", ok(ICE, GUM), False)
    check("gum is refused while already chewing gum", ok(GUM, GUM), False)
    check("gum is fine from a standing start", ok(0x00, GUM))

    print()
    check("but a spin still takes gum -- the 1.0.0 fix is intact",
          ok(SPIN, GUM))
    check("...and dynamite", ok(SPIN, T.EAT_BAD_FOOD_STATE))
    check("...and the shock", ok(SPIN, T.ELECTROCUTE_STATE))
    check("...and the squash", ok(SPIN, T.SQUASH_STATE))
    check("...and the ice", ok(SPIN, ICE))

    print()
    check("dynamite is refused while chewing gum",
          ok(GUM, T.EAT_BAD_FOOD_STATE), False)
    check("ice is refused while chewing gum", ok(GUM, ICE), False)
    check("but the shock is not", ok(GUM, T.ELECTROCUTE_STATE))

    print()
    check("a netted Taz takes only the cage or a walk",
          [ok(T.CAUGHT_STATE, s) for s in (0x54, 0x00, GUM, ICE)],
          [True, True, False, False])
    check("the phone box takes only a walk",
          [ok(0x24, s) for s in (0x00, GUM, ICE)], [True, False, False])
    check("a vehicle takes a jump, not a trap",
          [ok(0x19, s) for s in (0x08, GUM, ICE)], [True, False, False])
    check("slipping refuses PLAYANIMATION specifically",
          ok(SLIDE, 0x22), False)
    check("...but not the ice", ok(SLIDE, ICE))

    print()
    check("an unreadable state is never guessed at",
          [ok(None, GUM), ok(SLIDE, None)], [False, False])
    check("and a state with no rule of its own is allowed through",
          ok(0x0A, T.EAT_BAD_FOOD_STATE))


def test_tables_match_the_binary(r):
    head("the frozen sets against the binary they came from")
    if not os.path.exists(DUMP):
        skip("GUM_REFUSES_CURRENT matches the table at 0x004B45E0",
             "no ee_dump.bin")
        skip("IN_GUM_REFUSES_REQUEST matches the table at 0x004B44A0",
             "no ee_dump.bin")
        skip("the state handlers match their call sites", "no ee_dump.bin")
        return
    blob = open(DUMP, "rb").read()

    def word(a):
        return struct.unpack_from("<I", blob, a)[0]

    REFUSE = 0x002C41DC          # the arm that returns zero

    def refused(base):
        return frozenset(i + 3 for i in range(0x50)
                         if word(base + i * 4) == REFUSE)

    T = r.T
    check("GUM_REFUSES_CURRENT matches the table at 0x004B45E0",
          T.GUM_REFUSES_CURRENT == refused(0x004B45E0))
    check("IN_GUM_REFUSES_REQUEST matches the table at 0x004B44A0",
          T.IN_GUM_REFUSES_REQUEST == refused(0x004B44A0))

    # Every 0x002C44D8 call site, with the state and handler it passes. The
    # dynamite entry is the control: it recovers a constant that predates all
    # of this, so if the extraction is wrong that check fails first.
    sites = {}
    for a in range(0x00100000, 0x00600000 - 4, 4):
        x = word(a)
        if (x >> 26) != 0x03:
            continue
        if (((a + 4) & 0xF0000000) | ((x & 0x03FFFFFF) << 2)) != 0x002C44D8:
            continue
        st = hi = lo = None
        for k in range(1, 12):
            y = word(a - k * 4)
            op, rt, rs = y >> 26, (y >> 16) & 31, (y >> 21) & 31
            if op == 0x09 and rt == 5 and rs == 0 and st is None:
                st = y & 0xFFFF
            if op == 0x0F and rt == 6 and hi is None:
                hi = y & 0xFFFF
            if op == 0x09 and rt == 6 and lo is None:
                v = y & 0xFFFF
                lo = v - 0x10000 if v & 0x8000 else v
        if st is not None and hi is not None and lo is not None:
            sites.setdefault(st, ((hi << 16) + lo) & 0xFFFFFFFF)

    check("dynamite's handler is still where it always was (the control)",
          sites.get(T.EAT_BAD_FOOD_STATE), T.EAT_BAD_FOOD_FN)
    check("ONICE_FN is the handler its call site passes",
          sites.get(T.ONICE_STATE), T.ONICE_FN)

    # SPINONICE is installed from the other arm of the SAME function, so
    # rather than aim at one instruction, collect every handler address that
    # function loads and require the pair to be exactly the two ice handlers.
    def handlers_in(start, words=48):
        found, hi = [], None
        for k in range(words):
            y = word(start + k * 4)
            op, rt = y >> 26, (y >> 16) & 31
            if op == 0x0F and rt == 6:              # lui a2, x
                hi = y & 0xFFFF
            elif op == 0x09 and rt == 6 and hi is not None:
                v = y & 0xFFFF
                found.append(((hi << 16)
                              + (v - 0x10000 if v & 0x8000 else v))
                             & 0xFFFFFFFF)
                hi = None
        return found

    check("0x00218FC0 loads exactly the two ice handlers and nothing else",
          sorted(handlers_in(T.PUT_ON_ICE_FN)),
          sorted({T.SPINONICE_FN, T.ONICE_FN}))


# --------------------------------------------------- 2. gum, end to end

def test_bubblegum(r):
    head("bubble gum, through the shipped grant_effect")
    T, m, g = r.T, r.mem, r.g

    r.at(0x03)                                  # slipping
    got = g.grant_effect("bubblegum")
    check("mid-slip it defers", got, "defer")
    check("...having written nothing at all", m.writes, [])
    check("...so the request field is untouched", m.read_u32(r.req), 0x03)
    check("...and no handler was left behind", m.read_u32(r.handler), 0)

    # The queue holds a deferred effect and asks again. Three ticks of slip,
    # then he gets up: this is the sequence a player actually sees.
    for _ in range(3):
        check("still deferring, tick after tick",
              g.grant_effect("bubblegum"), "defer")
    r.move_to(0x04)                             # getting up
    check("getting up, it lands", g.grant_effect("bubblegum") != "defer", True)
    check("...asking for STATE_BUBBLEGUM", m.read_u32(r.req),
          T.BUBBLEGUM_STATE)
    check("...with the gum handler installed", m.read_u32(r.handler),
          T.BUBBLEGUM_FN)

    print()
    r.at(0x0D)                                  # spinning
    check("a spinning Taz still gets gum -- 1.0.0's fix, unbroken",
          g.grant_effect("bubblegum") != "defer", True)
    check("...and it did not cancel the spin", m.read_u32(r.state), 0x0D)

    r.at(0x1F)                                  # on the ice
    check("gum defers while he is slipping about on ice",
          g.grant_effect("bubblegum"), "defer")

    r.at(0x59)                                  # netted
    check("and while he is in a keeper's net",
          g.grant_effect("bubblegum"), "defer")


def test_other_traps_unchanged(r):
    head("the other request-path traps, unchanged")
    T, m, g = r.T, r.mem, r.g
    for name, want in (("dynamite", T.EAT_BAD_FOOD_STATE),
                       ("electrocute", T.ELECTROCUTE_STATE)):
        r.at(0x0D)
        check("%s still lands mid-spin" % name,
              g.grant_effect(name) != "defer", True)
        check("  ...asking for its state", m.read_u32(r.req), want)
        r.at(0x03)
        check("  ...and mid-slip too, which the game allows",
              g.grant_effect(name) != "defer", True)

    r.at(0x0D)
    check("squash still lands mid-spin", g.grant_effect("squash") != "defer",
          True)
    check("  ...asking for STATE_MOVESQUASHED", m.read_u32(r.req),
          T.SQUASH_STATE)
    r.at(0x0D)
    check("burp still waits -- it writes the state directly",
          g.grant_effect("burp"), "defer")



# ------------------------------------------------- a simulated Taz on ice
#
# Everything in GameSim below was READ OUT OF ee_dump.bin. Each rule carries
# the address it came from, so a wrong rule is an argument about a specific
# instruction rather than about vibes:
#
#   0x004A7910   the state dispatch table, 96 entries, index == state id
#   0x002524F4   STATE_ONICE's per-frame tick
#   0x0025254C   its exit test:  lwc1 f0, 0xA0(v0) / c.lt.s f1, f0 (0.3f)
#                                / bc1f -> stay
#   0x002C47C0   Taz's update:   lwc1 f0, 0xA0(v0) / add.s f0, f0, f2
#                                / swc1 f0, 0xA0(v0)      f2 = frame delta
#   0x0021901C   the ice volume: sw zero, 0xA0(v0)   -- every contact frame,
#                                and BEFORE it decides about the state at all
#   0x00258C88   the +0x108 handler is a ONE-SHOT: jalr v0, then sw zero
#   0x00218F30   STATE_ONICE's handler plays the animation "slipslide"
#   0x00258AF8   a pending request at +0x10C is committed, if the gate allows
#
# TWO THINGS ARE ASSUMED, NOT MEASURED, and they are marked in the output:
#   - 60 frames a second
#   - how long the "spinslip" animation lasts (SPIN_ANIM below)
# Neither changes the answer this is here to give.


class GameSim(FakeMem):
    """A fake EE that also runs the game's own rules about the ice."""

    FPS = 60.0
    SPIN_ANIM = 1.0             # ASSUMED. Only affects the spin case.
    TNT_SECS = 3.0              # ASSUMED. How long eating dynamite takes.
    FALLBACK = 0x00              # STATE_MOVE, what +0xB4 holds while walking

    MOVE = 0x00540000            # taz->0x1C0, the movement object

    def __init__(self, T, G):
        FakeMem.__init__(self)
        self.T, self.G = T, G
        self.now = 1000.0
        self.anim = None
        self.anim_started = 0       # how many times an animation BEGAN
        self.slid_during_tnt = None
        self.orphans = 0            # handlers the ice dropped on the floor
        self.anim_since = 0.0
        self.history = []           # (t, state) at every change
        self.write_u32(T.TAZ_PTR, self.TAZ)
        self.write_u32(T.ACTOR_PTR, self.ACTOR)
        self.write_u32(self.TAZ + T.O_STATE_PTR, self.STATE)
        self.write_u32(self.TAZ + T.O_COSTUME_PTR, self.COSTUME)
        self.write_u32(self.TAZ + T.O_MOVE_PTR, self.MOVE)
        self.write_u32(self.MOVE + T.M_GRIP, T.GRIP_NORMAL_BITS)
        self.set_state(self.FALLBACK)
        self.write_u32(self.STATE + T.S_REQUEST, 0xFFFFFFFF)
        self.writes = []

    # --- the sim's own view, not the client's -----------------------------

    def time(self):
        return self.now

    def sleep(self, _):
        pass

    @property
    def state(self):
        return self.read_u32(self.STATE + self.T.S_STATE) & 0xFF

    @property
    def grip(self):
        """0.7 walking, 1.0 sliding. [taz+0x1C0] + 0x104."""
        return self.read_u32(self.MOVE + self.T.M_GRIP)

    @property
    def sliding(self):
        return self.grip == self.T.GRIP_ICE_BITS

    @property
    def timer(self):
        """+0xA0, as a float. Written as raw zero, read back as a float."""
        v = self.w.get(self.STATE + self.T.S_ICE_TIMER, 0)
        return v if isinstance(v, float) else 0.0

    @timer.setter
    def timer(self, v):
        self.w[self.STATE + self.T.S_ICE_TIMER] = float(v)

    def set_state(self, st):
        self.w[self.STATE + self.T.S_STATE] = st
        self.history.append((round(self.now, 3), st))

    def read_u32(self, a):
        v = self.w.get(a, 0)
        if isinstance(v, float):        # the timer, read by nothing but us
            return 0
        return v if isinstance(v, int) else 0

    # --- one video frame, in the order the game does it -------------------

    def frame(self):
        T = self.T
        dt = 1.0 / self.FPS
        self.now += dt

        # 0x002C47C0. Unconditional, every frame.
        self.timer = self.timer + dt

        # 0x00258AF8: commit a pending request, if the gate allows it.
        req = self.read_u32(self.STATE + self.G.S_REQUEST)
        if req != 0xFFFFFFFF and req is not None:
            if T.transition_ok(self.state, req):
                leaving = self.state
                if leaving in T.ICE_STATES:
                    # RECORDED: the grip already reads 0.70 on the very first
                    # frame of the new state, by whatever route he left. The
                    # game restores it; nothing of ours needs to.
                    self.write_u32(self.MOVE + T.M_GRIP, T.GRIP_NORMAL_BITS)
                self.set_state(req)
                self.w[self.STATE + self.G.S_REQUEST] = 0xFFFFFFFF
                h = self.read_u32(self.STATE + T.S_HANDLER)
                if h and leaving in T.ICE_STATES:
                    # RECORDED, and the whole of the remaining bug: leaving
                    # STATE_ONICE does NOT run the incoming handler. It is
                    # left sitting at +0x108 with no request to carry it,
                    # which is the exact signature rescue_orphan looks for.
                    self.orphans += 1
                elif h:
                    # 0x00258C88: run the ONE-SHOT handler, then clear it.
                    self.run_handler(h)
                    self.w[self.STATE + T.S_HANDLER] = 0

        # 0x004A7910 -> the tick for whatever state he is now in.
        if self.state == T.ONICE_STATE:
            # 0x0025254C
            if self.timer > T.ICE_TIMEOUT:
                # 0x00252568 -- the ice's OWN exit puts the grip back
                self.write_u32(self.MOVE + T.M_GRIP, T.GRIP_NORMAL_BITS)
                self.set_state(self.FALLBACK)
                self.anim = None
        elif self.state == T.SPINONICE_STATE:
            # 0x0025276C -- ends when its animation does
            if self.now - self.anim_since >= self.SPIN_ANIM:
                self.set_state(self.FALLBACK)
                self.anim = None
        elif self.state == T.EAT_BAD_FOOD_STATE and self.anim != "badfood":
            # Its handler never ran, so there is no explosion to play. One
            # frame and he falls through to the fallback state -- which is
            # what "BADFOOD lasted 0.00s" was in the recording.
            self.set_state(self.FALLBACK)
        elif self.state == T.EAT_BAD_FOOD_STATE:
            # Sampled at the END of the explosion, not the start: the client
            # polls every 0.1s, so one tick of leftover grip is expected and
            # is not the bug. Still sliding when it finishes IS.
            if self.now - self.anim_since >= self.TNT_SECS - 1.0 / self.FPS:
                self.slid_during_tnt = self.sliding
            # The game's own dynamite. Runs its animation and hands back --
            # and, deliberately modelled, NEVER touches the grip. Neither its
            # handler (0x0024B8D0) nor its tick (0x0025728C) calls the setter
            # at 0x0023BC08. That is the whole of the reported bug: Taz keeps
            # the ice's grip and slides through his own explosion.
            if self.now - self.anim_since >= self.TNT_SECS:
                self.set_state(self.FALLBACK)
                self.anim = None

    def feed_dynamite(self):
        """Taz walks into a stick of TNT.

        Through the request field with a handler installed, which is what
        0x002C44D8 does -- NOT by setting the state, or the swallow this is
        here to reproduce could never happen.
        """
        T = self.T
        self.write_u32(self.STATE + T.S_HANDLER, T.EAT_BAD_FOOD_FN)
        self.write_u32(self.STATE + self.G.S_REQUEST, T.EAT_BAD_FOOD_STATE)

    def run_handler(self, fn):
        """0x00218F30 / 0x00218E88. Both play an animation and zero +0xA0."""
        T = self.T
        if fn == T.EAT_BAD_FOOD_FN:
            self.anim = "badfood"
            self.anim_since = self.now
            return
        if fn == T.ONICE_FN:
            self.anim = "slipslide"
            # 0x00218FA4 -- the ice raises the grip on the way in
            self.write_u32(self.MOVE + T.M_GRIP, T.GRIP_ICE_BITS)
        elif fn == T.SPINONICE_FN:
            self.anim = "spinslip"
            self.write_u32(self.MOVE + T.M_GRIP, T.GRIP_ICE_BITS)
        else:
            return
        self.anim_started += 1
        self.anim_since = self.now
        self.timer = 0.0            # 0x00218F0C / 0x00218F90


def run_sim(strategy="shipped", secs=22.0, spin_at=None, tnt_at=None,
            trace=None):
    """Play the trap out over `secs` of simulated game.

    `strategy` is "shipped" -- the real grant_effect and hold_traps -- or
    "reasserting", a three-line reproduction of what 1.0.1 did, kept ONLY so
    the simulator can be seen to catch the fault it was written for.
    """
    G = load_game()
    T = G.T
    sim = GameSim(T, G)
    G.mem = sim
    G.time = sim
    g = G.Game()

    # Let the settle timers see a stable state first, as the client does.
    for _ in range(12):
        sim.frame()
        g.playable()

    active, rows, started = {}, [], False
    tick_every = 6                      # 0.1s of client polling, at 60fps
    n = 0
    t0 = sim.now
    while sim.now - t0 < secs:
        sim.frame()
        n += 1
        if n % tick_every:
            continue
        # The client's tick, in the order client.py runs it.
        if active:
            if strategy == "shipped":
                for done in g.hold_traps(active):
                    active.pop(done, None)
                    g.end_slippery()
            else:
                # 1.0.1: ask for the state again, every single tick.
                if sim.now < list(active.values())[0]:
                    st = g.taz_state()
                    if st not in T.NO_ICE_FROM and st not in g.NOT_PLAYABLE:
                        fn, want = ((T.SPINONICE_FN, T.SPINONICE_STATE)
                                    if st == T.SPIN_STATE
                                    else (T.ONICE_FN, T.ONICE_STATE))
                        obj = sim.read_u32(sim.TAZ + T.O_STATE_PTR)
                        if T.transition_ok(sim.state, want):
                            sim.write_u32(obj + T.S_HANDLER, fn)
                            sim.write_u32(obj + G.S_REQUEST, want)
                else:
                    active.clear()
        elif not started:
            got = g.grant_effect("slippery")
            if got != "defer":
                started = True
                active["slippery"] = got
        if spin_at is not None and abs((sim.now - t0) - spin_at) < 0.05:
            sim.set_state(T.SPIN_STATE)     # the player mashes circle
        if tnt_at is not None and abs((sim.now - t0) - tnt_at) < 0.05:
            sim.feed_dynamite()             # ...and walks into a stick of TNT
        if trace is not None:
            rows.append((round(sim.now - t0, 2), sim.state, round(sim.timer, 3),
                         sim.anim, sim.anim_started, bool(active),
                         sim.sliding))
    if trace is not None:
        trace.extend(rows)
    return sim, g


def _icy_fraction(sim, T, t0, secs):
    """How much of the run he actually spent on the ice."""
    on = 0.0
    hist = [(t, st) for t, st in sim.history]
    for i, (t, st) in enumerate(hist):
        end = hist[i + 1][0] if i + 1 < len(hist) else t0 + secs
        if st in T.ICE_STATES:
            on += min(end, t0 + secs) - max(t, t0)
    return max(0.0, on)


def cmd_sim():
    """Print the trap playing out, so a person can judge it."""
    G = load_game()
    T = G.T
    print(__doc__.split("WHAT IT COVERS")[0].strip())
    print("\n" + "=" * 72)
    print("  A SIMULATED 20 SECONDS. The rules come from the game's binary;")
    print("  see the addresses at the top of GameSim. 60fps and the length of")
    print("  the spin animation are ASSUMED -- everything else is measured.")
    print("=" * 72)

    for label, strategy in (("WHAT 1.0.1 DID -- ask for the state every tick",
                             "reasserting"),
                            ("WHAT IT DOES NOW -- hold the ice timer down",
                             "shipped")):
        print("\n\n  %s\n" % label)
        trace = []
        sim, g = run_sim(strategy, secs=22.0, trace=trace)
        print("     time  state              ice timer  animation   starts")
        print("     " + "-" * 60)
        shown = 0
        last = None
        for t, st, tm, anim, starts, live, slide in trace:
            row = (st, anim, starts)
            interesting = row != last or t * 10 % 20 == 0
            last = row
            if not interesting or shown > 40:
                continue
            shown += 1
            print("    %5.1fs  0x%02X %-14s %7.3f    %-10s %3d%s"
                  % (t, st, STATE_NAME.get(st, "?"), tm, anim or "-", starts,
                     "" if live else "   (trap over)"))
        icy = _icy_fraction(sim, T, sim.history[0][0], 22.0)
        print("\n     ANIMATION STARTS over the whole run: %d" % sim.anim_started)
        print("     time actually spent slippery: about %.0f seconds" % icy)
        if strategy == "reasserting":
            print("\n     ^ that is the bug. The slip animation begins again"
                  "\n       every tenth of a second, which is what was seen"
                  "\n       on screen: Taz starting to slip, over and over.")
        else:
            print("\n     ^ one animation start, then twenty seconds of"
                  "\n       sliding, then the game's own exit takes him off."
                  "\n       Nothing is written except the timer.")

    print("\n\n  AND WITH THE PLAYER SPINNING PART-WAY THROUGH\n")
    trace = []
    sim, g = run_sim("shipped", secs=22.0, spin_at=8.0, trace=trace)
    prev = None
    for t, st, tm, anim, starts, live, slide in trace:
        if st == prev:
            continue
        prev = st
        print("    %5.1fs  -> 0x%02X %-16s  %s"
              % (t, st, STATE_NAME.get(st, "?"), anim or "-"))
    print("\n     %d animation starts. Spinning on ice runs its own animation"
          "\n     to the end and hands back, and then he is put on the ice"
          "\n     again -- which SHOULD start the slip animation once."
          % sim.anim_started)
    print("\n\n  AND WITH A STICK OF DYNAMITE AT 6 SECONDS\n")
    print("     Watch the state column. Without the rescue, BADFOOD lasts")
    print("     ONE FRAME -- which is what was happening in play.\n")
    trace = []
    sim, g = run_sim("shipped", secs=32.0, tnt_at=6.0, trace=trace)
    prev = None
    print("     time  state                 animation   grip")
    print("     " + "-" * 52)
    for t, st, tm, anim, starts, live, slide in trace:
        if (st, slide, live) == prev:
            continue
        prev = (st, slide, live)
        print("    %5.1fs  -> 0x%02X %-16s %-10s %s %s"
              % (t, st, STATE_NAME.get(st, "?"), anim or "-",
                 "1.0 SLIDING" if slide else "0.7 normal",
                 "" if live else "(trap over)"))
    print("\n     Leaving the ice DROPS the incoming handler -- modelled here"
          "\n     from the 50Hz recording, and the reason a stick of dynamite"
          "\n     used to last one frame. rescue_orphan asks again from"
          "\n     STATE_MOVE, where it lands properly, so the explosion runs"
          "\n     its full %.0f seconds. Then back on the ice, with the time"
          "\n     it spent waiting added back." % GameSim.TNT_SECS)
    print("\n     handlers the ice dropped: %d      animation starts: %d"
          % (sim.orphans, sim.anim_started))
    print("\n  Does that match what you see in game?\n")
    return 0


STATE_NAME = {
    0x00: "MOVE", 0x03: "SLIDE", 0x04: "GETUPSLIDE", 0x0A: "IDLE",
    0x0C: "SPINUP", 0x0D: "SPIN", 0x0E: "SPINDOWN",
    0x1F: "ONICE", 0x20: "SPINONICE", 0x2C: "CATATONIC",
    0x3A: "BUBBLEGUM", 0x4F: "BADFOOD", 0x59: "NET",
}


def test_slippery_sim(r):
    head("the trap played out over a simulated game (see GameSim)")
    T = r.T

    sim, g = run_sim("shipped", secs=22.0)
    t0 = sim.history[0][0]
    icy = _icy_fraction(sim, T, t0, 20.0)

    check("it starts the slip animation ONCE, not once a tick",
          sim.anim_started, 1)
    check("...and he is slippery for essentially the whole twenty seconds",
          17.0 <= icy <= 20.5, True, "%.2fs" % icy)
    check("...ending by itself, without the client writing a state",
          sim.state not in T.ICE_STATES, True,
          "still 0x%02X" % sim.state)

    print()
    # The comparison that proves the simulator can SEE the fault. If this
    # ever stops showing a stutter, the simulator has stopped modelling the
    # thing the fix is about and none of the checks above mean anything.
    old, _ = run_sim("reasserting", secs=22.0)
    check("the OLD strategy stutters, and this rig catches it",
          old.anim_started > 50, True,
          "only %d animation starts" % old.anim_started)
    check("...which is the whole difference: 1 start against %d"
          % old.anim_started, sim.anim_started < old.anim_started / 25.0)

    print()
    tnt, _ = run_sim("shipped", secs=32.0, tnt_at=6.0)
    hist = [st for _, st in tnt.history]
    check("dynamite mid-trap is allowed to run to the end",
          T.EAT_BAD_FOOD_STATE in hist)
    check("...and he is back on the ice afterwards",
          hist.index(T.ONICE_STATE, hist.index(T.EAT_BAD_FOOD_STATE)) > 0,
          True)
    check("...for two animation starts in total, not a stutter",
          tnt.anim_started, 2)
    # The one that matters, and the one the recording measured: it has to
    # LAST. A swallowed handler shows up as a single frame of BADFOOD.
    hist = tnt.history
    idx = [i for i, (_, st) in enumerate(hist) if st == T.EAT_BAD_FOOD_STATE]
    ran = max((hist[i + 1][0] - hist[i][0]) if i + 1 < len(hist) else 0.0
              for i in idx)
    check("...and the dynamite RUNS -- not one frame of it",
          ran >= GameSim.TNT_SECS - 0.2, True, "only %.3fs" % ran)
    check("...having been rescued exactly once", tnt.orphans, 1)
    icy = _icy_fraction(tnt, T, tnt.history[0][0], 32.0)
    check("...and he still gets his full twenty seconds of sliding",
          17.0 <= icy <= 21.0, True, "%.2fs" % icy)

    print()
    spun, _ = run_sim("shipped", secs=22.0, spin_at=8.0)
    check("a player who spins mid-trap gets SPINONICE",
          any(st == T.SPINONICE_STATE for _, st in spun.history))
    check("...and is put back on the ice after it, not left walking",
          spun.history[-1][1] in T.ICE_STATES or
          any(st == T.ONICE_STATE for t, st in spun.history
              if t > spun.history[0][0] + 8.0), True)
    check("...at a cost of a handful of animation starts, not hundreds",
          spun.anim_started <= 6, True, "%d" % spun.anim_started)


# ----------------------------------------------------- 3. the slippery trap

def test_slippery(r):
    head("the slippery trap")
    T, m, g = r.T, r.mem, r.g

    r.at(0x00)                                  # moving
    until = g.grant_effect("slippery")
    check("it lands", isinstance(until, float))
    check("...for twenty seconds, as asked",
          round(until - r.clock.now, 6), 20.0)
    check("...asking for STATE_ONICE", m.read_u32(r.req), T.ONICE_STATE)
    check("...with the ice handler", m.read_u32(r.handler), T.ONICE_FN)
    check("...and never writing the state field itself",
          m.read_u32(r.state), 0x00)

    r.at(0x0D)                                  # mid-spin
    g.grant_effect("slippery")
    check("mid-spin it asks for STATE_SPINONICE instead",
          m.read_u32(r.req), T.SPINONICE_STATE)
    check("...with the OTHER handler", m.read_u32(r.handler), T.SPINONICE_FN)

    r.at(0x0C)                                  # spinning UP, not spinning
    g.grant_effect("slippery")
    check("spinning up is not spinning -- ordinary ice, as the game has it",
          m.read_u32(r.req), T.ONICE_STATE)

    print()
    r.at(0x1F)                                  # already on ice
    got = g.grant_effect("slippery")
    check("landing on an already-icy Taz still starts the timer",
          isinstance(got, float))
    check("...without writing anything", m.writes, [])

    r.at(0x59)                                  # netted
    check("it will not interrupt a capture", g.grant_effect("slippery"),
          "defer")
    r.at(0x2C)                                  # drowning
    check("or a drowning", g.grant_effect("slippery"), "defer")


def test_slippery_holds(r):
    head("...and holds him there by pinning the ice timer, nothing else")
    T, m, g = r.T, r.mem, r.g

    def ice_timer():
        return m.read_u32(m.STATE + T.S_ICE_TIMER)

    r.at(0x00)
    until = g.grant_effect("slippery")
    active = {"slippery": until}

    r.mem.write_u32(r.state, T.ONICE_STATE)     # the request took
    r.mem.write_u32(m.STATE + T.S_ICE_TIMER, 0x3F000000)   # 0.5s of drift
    m.writes.clear()
    r.clock.now += 0.1
    check("while he is on the ice it reports nothing finished",
          g.hold_traps(active), [])
    check("...and writes the ice timer, once", len(m.writes), 1)
    check("...to zero", ice_timer(), 0)
    check("...and touches NEITHER the state nor the request",
          (m.read_u32(r.state), m.read_u32(r.req)),
          (T.ONICE_STATE, T.ONICE_STATE))
    check("...which is the whole fix: no state write, so no animation",
          [a for a, _ in m.writes], [m.STATE + T.S_ICE_TIMER])

    print()
    # Spinning on ice runs its own animation to the end. Its tick does not
    # read the timer at all, so pinning it there would be meaningless -- and
    # asking for the state would cut the animation off.
    r.move_to(T.SPINONICE_STATE)
    m.writes.clear()
    r.clock.now += 0.1
    g.hold_traps(active)
    check("spinning on ice is left completely alone", m.writes, [])

    print()
    r.move_to(0x00)                             # he came off it
    r.clock.now += 1.0                          # past ICE_ENTER_GAP
    g.hold_traps(active)
    check("off the ice, it asks for the ice again", m.read_u32(r.req),
          T.ONICE_STATE)
    check("...with the handler, since entering is a one-shot",
          m.read_u32(r.handler), T.ONICE_FN)

    # ...but not ten times a second, which is what the animation restart was.
    r.move_to(0x00)
    m.writes.clear()
    for _ in range(4):
        r.clock.now += 0.1
        g.hold_traps(active)
    check("...and not again within ICE_ENTER_GAP, whatever happens",
          m.writes, [])

    print()
    r.mem.write_u32(r.state, T.ONICE_STATE)
    r.clock.now += 25.0
    check("after twenty seconds it reports itself finished",
          g.hold_traps(active), ["slippery"])

    m.writes.clear()
    check("ending says there was something to end", g.end_slippery(), True)
    check("...but writes NOTHING -- the game's own exit does the work",
          m.writes, [])
    r.at(0x00)
    check("and off the ice there is nothing to report at all",
          g.end_slippery(), False)

    print()
    # The two rules the start obeys, obeyed by the hold as well.
    r.at(0x00)
    until = g.grant_effect("slippery")
    active = {"slippery": until}
    r.move_to(0x59)                             # netted mid-trap
    m.writes.clear()
    r.clock.now += 1.0
    g.hold_traps(active)
    check("a capture mid-trap stops it dead", m.writes, [])
    r.move_to(0x2C)                             # drowning mid-trap
    m.writes.clear()
    r.clock.now += 1.0
    g.hold_traps(active)
    check("...and so does a drowning", m.writes, [])


def test_pin_is_narrow(r):
    head("pin_ice writes in exactly one state and no other")
    T, m, g = r.T, r.mem, r.g
    # +0xA0 is a SHARED per-state timer -- around twenty handlers zero it on
    # entry for their own purposes. Writing it in any other state would be
    # reaching into something else's bookkeeping.
    wrote = []
    for st in (0x00, 0x03, 0x0A, 0x0C, 0x0D, 0x0E, 0x1F, 0x20, 0x2C, 0x3A,
               0x4F, 0x59):
        r.at(st)
        m.writes.clear()
        if g.pin_ice():
            wrote.append(st)
    check("only STATE_ONICE", wrote, [T.ONICE_STATE])
    check("...not even STATE_SPINONICE, whose tick never reads the timer",
          T.SPINONICE_STATE in wrote, False)


# ------------------------------------------------------ 4. the menu prompt

def test_ice_waits_for_other_things(r):
    head("the slippery trap stands aside while something else happens")
    T, m, g = r.T, r.mem, r.g

    check("the wait list is the gum's own busy list, reused",
          T.GUM_REFUSES_CURRENT - T.ICE_STATES <= g.ICE_WAITS_FOR)
    check("...plus the dynamite, which that table does not cover",
          T.EAT_BAD_FOOD_STATE in g.ICE_WAITS_FOR)
    check("...plus every death and capture", g.NOT_PLAYABLE <= g.ICE_WAITS_FOR)
    check("...and NOT the ice itself, or it would wait forever",
          T.ICE_STATES & g.ICE_WAITS_FOR, set())
    check("...nor anything the player does under his own steam",
          {0x00, 0x08, 0x09, 0x0A, 0x0C, 0x0D, 0x0E, 0x04} & g.ICE_WAITS_FOR,
          set())

    print()
    r.at(0x00)
    until = g.grant_effect("slippery")
    active = {"slippery": until}
    r.mem.write_u32(r.state, T.ONICE_STATE)
    m.writes.clear()

    # He eats a stick of the game's own dynamite.
    r.move_to(T.EAT_BAD_FOOD_STATE)
    m.writes.clear()
    for _ in range(30):                         # three seconds of it
        r.clock.now += 0.1
        g.hold_traps(active)
    check("nothing whatsoever is written while the dynamite runs", m.writes, [])
    # 2.9 and not 3.0: the first tick of a pause cannot know how long it has
    # been since the last one, so it stands aside without charging for it.
    # One poll, once per trap. Asserted to the tick rather than fudged.
    check("...and the deadline was pushed back by what it cost",
          round(active["slippery"] - until, 1), 2.9)

    r.move_to(0x00)                             # the explosion is over
    r.clock.now += 0.1
    g.hold_traps(active)
    check("once it is over, he goes back on the ice", m.read_u32(r.req),
          T.ONICE_STATE)
    check("...which costs exactly one animation start",
          m.read_u32(r.handler), T.ONICE_FN)

    print()
    # The pause must not be able to make a trap permanent.
    r.at(0x00)
    until = g.grant_effect("slippery")
    active = {"slippery": until}
    r.move_to(T.EAT_BAD_FOOD_STATE)
    for _ in range(400):                        # forty seconds of hazard
        r.clock.now += 0.1
        g.hold_traps(active)
    check("a Taz who never stops being hit still stops being slippery",
          round(active["slippery"] - until, 1) <= g.ICE_PAUSE_CAP, True,
          "%.1fs owed" % (active["slippery"] - until))

    print()
    # And the same for our OWN dynamite, which cannot even be queued while
    # the slippery trap is running -- but if it ever were, the rule holds.
    src = open(os.path.join(WORLD, "client.py"), encoding="utf-8").read()
    check("the client starts no new effect while any trap is active",
          "if (self.effect_queue and not self.active_traps" in src)


def test_rescue(r):
    head("the handler the ice drops on the floor")
    T, m, g = r.T, r.mem, r.g

    check("every handler the client installs has a state in the map",
          all(fn in T.HANDLER_STATE for fn in
              (T.ONICE_FN, T.SPINONICE_FN, T.BUBBLEGUM_FN,
               T.EAT_BAD_FOOD_FN, T.ELECTROCUTE_FN)))
    check("...and dynamite's maps to STATE_BADFOOD",
          T.HANDLER_STATE[T.EAT_BAD_FOOD_FN], T.EAT_BAD_FOOD_STATE)

    def orphan(state, fn, req=0xFFFFFFFF):
        """Exactly what the recording showed at t+8.06."""
        r.at(state)
        m.write_u32(r.handler, fn)
        m.write_u32(r.req, req)
        m.writes.clear()

    print()
    orphan(0x00, T.EAT_BAD_FOOD_FN)
    check("a dynamite handler stranded in STATE_MOVE is re-asked for",
          g.rescue_orphan(), T.EAT_BAD_FOOD_STATE)
    check("...through the request field, and nothing else",
          [a for a, _ in m.writes], [r.req])

    print()
    orphan(0x00, T.EAT_BAD_FOOD_FN, req=T.EAT_BAD_FOOD_STATE)
    check("a handler WITH a request pending is left alone -- the game has it",
          g.rescue_orphan(), None)
    check("...writing nothing", m.writes, [])

    orphan(T.EAT_BAD_FOOD_STATE, T.EAT_BAD_FOOD_FN)
    check("a handler for the state he is already in is not re-asked",
          g.rescue_orphan(), None)

    orphan(T.ONICE_STATE, T.EAT_BAD_FOOD_FN)
    check("and not while he is still on the ice -- it would be eaten again",
          g.rescue_orphan(), None)

    orphan(0x00, T.ONICE_FN)
    check("our OWN ice handler is never rescued -- _ice_write owns that",
          g.rescue_orphan(), None)
    check("...which is what stops this becoming a second animation stutter",
          m.writes, [])

    orphan(0x00, 0xDEADBEEF)
    check("an unknown handler is left alone rather than guessed at",
          g.rescue_orphan(), None)

    orphan(T.CAUGHT_STATE, T.EAT_BAD_FOOD_FN)
    check("and the gate is still consulted -- nothing lands in a net",
          g.rescue_orphan(), None)

    print()
    # ...and that hold_traps reaches for it, ahead of everything else.
    r.at(0x00)
    until = g.grant_effect("slippery")
    active = {"slippery": until}
    r.move_to(0x00)
    m.write_u32(r.handler, T.EAT_BAD_FOOD_FN)
    m.write_u32(r.req, 0xFFFFFFFF)
    m.writes.clear()
    r.clock.now += 0.1
    g.hold_traps(active)
    check("hold_traps rescues it", m.read_u32(r.req), T.EAT_BAD_FOOD_STATE)
    check("...and does NOT put him back on the ice on top of it",
          [a for a, _ in m.writes], [r.req])

    print()
    # Only while the trap is running. Outside it, this must not poke at all.
    r.at(0x00)
    m.write_u32(r.handler, T.EAT_BAD_FOOD_FN)
    m.write_u32(r.req, 0xFFFFFFFF)
    m.writes.clear()
    r.clock.now += 0.1
    g.hold_traps({})
    check("with no trap running it does not touch anything", m.writes, [])


def test_main_menu(r):
    head("at_main_menu -- when the save file prompt is allowed to speak")
    T, m, g = r.T, r.mem, r.g

    def settle(times=5):
        for _ in range(times):
            r.clock.now += 0.1
            got = g.at_main_menu()
        return got

    # Boot: no level, and no Taz object to read a state from.
    m.w.clear()
    m.write_u32(T.LEVEL_ID, 0)
    check("booting, with no Taz object at all", settle(), False)

    # The Choose Language screen. Still no menu level built.
    m.write_u32(T.TAZ_PTR, 0)
    check("the Choose Language screen, where players are told to connect",
          settle(), False)

    # Taz exists but is doing something else entirely.
    m.write_u32(T.TAZ_PTR, m.TAZ)
    m.write_u32(m.TAZ + T.O_STATE_PTR, m.STATE)
    m.write_u32(m.STATE + T.S_STATE, 0x00)
    g._menu_since = None
    check("a Taz who exists but is walking about is not a menu",
          settle(), False)

    # The front end.
    m.write_u32(m.STATE + T.S_STATE, 0x3C)      # STATE_FRONTEND
    g._menu_since = None
    r.clock.now += 0.1
    check("one frame of the front end is not yet believed",
          g.at_main_menu(), False)
    check("but a third of a second of it is", settle(), True)

    m.write_u32(m.STATE + T.S_STATE, 0x26)      # STATE_FRONTENDUSE
    check("working a menu counts too", settle(), True)

    # A loaded level ends it, whatever Taz is doing.
    m.write_u32(T.LEVEL_ID, 4)
    check("once a level is loaded it is not the menu any more",
          settle(), False)
    m.write_u32(T.LEVEL_ID, 0)

    # And the settle timer really does reset, rather than latching.
    m.write_u32(m.STATE + T.S_STATE, 0x3C)
    settle()
    m.write_u32(m.STATE + T.S_STATE, 0x00)
    r.clock.now += 0.1
    check("leaving the menu clears the timer, it does not latch",
          g.at_main_menu(), False)
    m.write_u32(m.STATE + T.S_STATE, 0x3C)
    r.clock.now += 0.1
    check("...so coming back has to wait all over again",
          g.at_main_menu(), False)


# ------------------------------------------------------- 5. the plumbing

def test_plumbing():
    head("the trap is wired all the way through")
    import re
    src = {n: open(os.path.join(WORLD, n), encoding="utf-8").read()
           for n in ("client.py", "logic.py", "Options.py", "Items.py")}

    check("client.py maps the item name to the effect",
          '"Slippery Trap": "slippery"' in src["client.py"])
    check("client.py ends it", 'finished == "slippery"' in src["client.py"])
    check("logic.py lists it as a trap",
          '"Slippery Trap": "slippery"' in src["logic.py"])
    check("logic.py gives it a default weight",
          '"slippery": "low"' in src["logic.py"])
    check("logic.py lets a yaml choose that weight",
          '"slippery": WEIGHTS' in src["logic.py"])
    check("Options.py defines the option",
          "class SlipperyTrap(_Weight)" in src["Options.py"])
    check("Options.py puts it on the slot", "slippery: SlipperyTrap"
          in src["Options.py"])
    check("Options.py shows it in the Traps group",
          "SlipperyTrap," in src["Options.py"].split("OptionGroup(\"Traps\"")[1]
          [:200])
    check("Options.py translates its choice to a name",
          '"slippery")' in src["Options.py"])

    print()
    # The code, not the comment beside it -- the comment says the words too.
    check("Items.py no longer sorts the traps into their IDs",
          "for name in sorted(TI.TRAPS):" not in src["Items.py"])
    check("...it uses the frozen order",
          "for name in TI.TRAP_ID_ORDER" in src["Items.py"])
    check("...and checks the two agree", "_check_trap_order()"
          in src["Items.py"])


def test_item_ids():
    head("item IDs, which must never move")
    # logic.py aliases itself through sys.modules, so it has to be registered
    # before it is executed. load_game() already does exactly that.
    load_game()
    L = sys.modules["tazworld.logic"]

    frozen = list(L.TRAP_ID_ORDER)
    check("every trap has a place in the frozen order",
          sorted(frozen), sorted(L.TRAPS))
    check("and no name appears twice", len(frozen), len(set(frozen)))

    # THE point of the frozen list. Sorting is what 1.0.0 did, and adding
    # "Slippery Trap" to a sorted list moves "Squash Trap".
    shipped_1_0_0 = ["Costume Strip Trap", "Dynamite Trap", "Electrocute Trap",
                     "Hiccup Trap", "No Spinning Trap", "Squash Trap"]
    check("the six 1.0.0 traps are still in their 1.0.0 order",
          frozen[:len(shipped_1_0_0)], shipped_1_0_0)
    check("...and the new one was appended, not inserted",
          frozen[len(shipped_1_0_0):], ["Slippery Trap"])
    check("which sorting would NOT have done -- this is the whole point",
          sorted(L.TRAPS)[:len(shipped_1_0_0)] != shipped_1_0_0)

    check("the IDs of the 1.0.0 traps are therefore unchanged",
          [frozen.index(n) for n in shipped_1_0_0], list(range(6)))


def test_version():
    head("the version says 1.0.1")
    import json
    g = open(os.path.join(WORLD, "game.py"), encoding="utf-8").read()
    check('game.py says AP_VERSION = "1.0.1"', 'AP_VERSION = "1.0.1"' in g)
    j = json.load(open(os.path.join(WORLD, "archipelago.json"),
                       encoding="utf-8"))
    check("archipelago.json agrees", j.get("world_version"), "1.0.1")


def main():
    print(__doc__.split("WHAT IT COVERS")[0].strip())
    r = Rig()
    test_gate(r)
    test_tables_match_the_binary(r)
    test_bubblegum(r)
    test_other_traps_unchanged(r)
    test_slippery(r)
    test_slippery_holds(r)
    test_pin_is_narrow(r)
    test_ice_waits_for_other_things(r)
    test_rescue(r)
    test_slippery_sim(r)
    test_main_menu(r)
    test_plumbing()
    test_item_ids()
    test_version()

    total = PASS[0] + FAIL[0]
    print("\n  %d/%d passed" % (PASS[0], total)
          + (", %d skipped" % SKIP[0] if SKIP[0] else ""))
    if FAIL[0]:
        print("  Do not ship this.\n")
        return 1
    print("  All three 1.0.1 changes behave, with nothing running.\n")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "sim":
        sys.exit(cmd_sim())
    sys.exit(main())
