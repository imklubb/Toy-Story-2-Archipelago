#!/usr/bin/env python3
r"""taz_costume_watch.py -- the recorder TAZ_NEXT_SESSION.md section 5 asked for.

It is much smaller than the planned object-list diff, because the two open
problems turned out not to be object problems at all. Session 13 traced both
chains end to end, offline, and each one now has a handful of named fields that
can simply be WATCHED.

THE DJ'S SOUND WAVES -- what the chain actually is
--------------------------------------------------
`extras\rapperblast.obe` is a DEAD PRELOAD. Nothing consumes it. Its name occurs
once in the executable (PreloadExtras' level-9 case), its CRC 0x02B8C57D occurs
nowhere in either dump, and in `deptstr.ps2` only at its own header +0x0C and in
the package directory -- so no asset, SET or actor references it either. Three
sessions looked for a spawner for an object that is never spawned.

The waves are procedural geometry hung off the DJ's BOOMBOX:

    SetCostume case 6                      0x001CA220
      LoadActor costume\tazrappa.obe / baseballcap.obe / dex.obe
      0x00241EE0(taz, dex, "motion")    -> [taz+0x1CC]+0x124
      0x002428F0(taz, that)             -> the dex INSTANCE   (s0)
        if s0 == 0            -> BAIL 0x001CA988, no bones at all
      SUB = [[taz+0x1CC]+0x1DC]
        if SUB == 0           -> BAIL 0x001CA984, no bones at all
      0x0030DDD0(dexInst+0x134, "speakercase01".."04")
                                        -> SUB+0x1918 / +0x191C / +0x1920 / +0x1924

    attack, costume id 6                   0x002514A8   (table 0x004A7A90[6])
      PlaySound "scratchattack.wav", gated on the global 0x00413E10 being -1
      PlayAnimation(taz, "rapperghettoblast")

    animation event, frame 0x3891, channel `special`, payload `sonicstart`
      -> the event pump 0x00276650, arm 0x00277430
      -> jal 0x001F0A50, a0 = Taz
           0x001F0A9C  lw v0, 0x1CC(a0)
           0x001F0AA0  lw s7, 0x1DC(v0)      ; SUB
           0x001F0AA4  beq s7, zero -> 0x001F0D2C   BAIL, nothing drawn
           0x001F0AA8  addiu v0, s7, 0x1918  ; the four speakercase bones
           ... builds a 3 x 19 point ring buffer ...
           0x001F0D24  li v0, 2
           0x001F0D28  sw v0, 0x192C(s7)     ; ARMED

    per-frame draw 0x001F12F0, gated at 0x001F1330 on SUB+0x192C != 0,
      binds the texture handle at [0x00474E08] (= "mechaelectricity.tga",
      loaded once at 0x002C7468, global, resident in both dumps).

NOTHING IN THAT CHAIN READS THE LEVEL BYTE. So the effect does not care which
level it happens in, and `extras\rapperblast.obe` is not needed for it. That is
why every residency fix in session 12 changed nothing. Whatever is broken is one
of the six fields below, and `blast` prints which.

    SUB          == 0   the costume sub-object never came up
    dex          == 0   the boombox did not attach -- LoadActor/attach failed
    bones any    == 0   the boombox attached but a speakercase bone did not
                        resolve, so 0x001F0A50 has nothing to hang the ring on
    flag stays 0        `sonicstart` never fired -- the animation played but the
                        event did not reach 0x001F0A50
    flag reaches 2      the effect ARMED. If nothing is on screen after that,
                        it is the renderer or the texture, not the setup.

VERBS
-----
    py -3.13 tools\taz_costume_watch.py check     offline. 40 checks over 26
                                                  instruction words and strings,
                                                  BOTH dumps, plus it drives the
                                                  live sampler against the dump
                                                  so the live path is exercised.
    py -3.13 tools\taz_costume_watch.py events    offline. Which sounds each
                                                  costume's animations fire, and
                                                  whether they are resident.
    py -3.13 tools\taz_costume_watch.py events --write   -> data/taz_anim_sounds.json

    venv\Scripts\python.exe tools\taz_costume_watch.py now
                                                  LIVE. One snapshot + verdict.
    venv\Scripts\python.exe tools\taz_costume_watch.py blast [--seconds 90]
                                                  LIVE. Sample at 50Hz, print
                                                  every change, verdict at the
                                                  end. WRITES NOTHING.

Run `blast` twice: once as the DJ natively in Looningdale's, once injected
elsewhere. The first field that differs is the bug.
"""

import argparse
import json
import re
import os
import struct
import sys
import time

from taz_paths import ROOT as HERE, TOOLS

DATA = os.path.join(TOOLS, "data")
DUMPS = (("ee_dump.bin", "level 5, safari"), ("haunted.bin", "level 14, ghost"))

# ---------------------------------------------------------------- constants
# Every one of these is asserted by `check` against BOTH dumps.
TAZ_PTR = 0x003FF060             # game.py's own constant
TAZ_COSTUME_PTR = 0x1CC          # [taz+0x1CC] -> the costume object
TAZ_STATE_PTR = 0x1C8            # [taz+0x1C8] -> the state object
C_COSTUME = 0x11C                # ON THE COSTUME OBJECT, not on Taz. 0xFF = none
S_STATE = 0x0B0                  # ON THE STATE OBJECT, not on Taz
O_DEX = 0x124                    # costumeObj+0x124 -- see below, an INDEX
O_SUB = 0x1DC                    # costumeObj+0x1DC -> SUB, where the blast lives
SUB_BONES = (0x1918, 0x191C, 0x1920, 0x1924)   # speakercase01..04
SUB_PHASE = 0x1928               # float, advanced per frame while armed
SUB_FLAG = 0x192C                # 2 = just armed, counts down 2 -> 1 -> 0
BLAST_TEXTURE = 0x00474E08       # "mechaelectricity.tga", global
SCRATCH_HANDLE = 0x00413E10      # the scratchattack.wav handle; -1 = free
LEVEL_BYTE = 0x0046DD5C
RAPPER = 0x6
ATTACK_STATE = 0x46              # what the rapper's attack case requests

# `costumeObj+0x124` is NOT a pointer. 0x00241EE0 returns an attachment INDEX
# and the equip case stores that, then turns it back into an instance with
# 0x002428F0. It reads 1 in the native level-9 capture. So a small integer here
# is correct and 0 is only suspicious, never conclusive -- SUB and the four
# bones are the real evidence.

# THE NATIVE BASELINE, measured in dj9.bin: level 9, wearing the DJ, PCSX2
# paused on a frame with the sound waves visibly on screen. Every field this
# tool watches, in its known-good state:
#
#   level 9   costume 0x06   state 0x46 (the attack state the case requests)
#   costumeObj  0x0083D660     +0x124 dex index  1
#   SUB         0x0085D5D0
#   speakercase01..04   0x0065DFD0  0x0065E170  0x0065D950  0x0065DAF0
#   +0x1928 phase 0.7352      +0x192C flag 2   <- ARMED
#   [0x00474E08] mechaelectricity  0x01F44080  (identical in ALL FOUR dumps)
#
# and the prediction that the whole diagnosis rests on, confirmed in the same
# capture: `extras\rapperblast.obe` IS in the actor registry (348 nodes) and
# ZERO of the 844 live objects are made of it. It is loaded and never used,
# natively, in its own level, with the DJ attacking.
NATIVE = {"level": 9, "costume": 0x6, "state": 0x46, "dex": 1,
          "bones": 4, "flag": 2, "texture": 0x01F44080}

CRC_TABLE = 0x0047C880

# (address, expected word, what it is). The whole chain, as instruction words.
WORDS = (
    (0x004A7A90 + RAPPER * 4, 0x002514A8, "attack table[6] -> the rapper case"),
    (0x00251508, 0x24A572B8, "addiu a1, a1, 0x72B8   (the animation name)"),
    (0x00251518, 0x0C090220, "jal 0x00240880         PlayAnimation"),
    (0x001CA2E0, 0x0C0907B8, "jal 0x00241EE0         attach dex to 'motion'"),
    (0x001CA2F0, 0xAC620124, "sw v0, 0x124(v1)       the boombox attachment"),
    (0x001CA310, 0x8C4301DC, "lw v1, 0x1DC(v0)       SUB"),
    (0x001CA320, 0x0C0C3774, "jal 0x0030DDD0         resolve a speakercase bone"),
    (0x001CA338, 0xAC621918, "sw v0, 0x1918(v1)      speakercase01"),
    (0x001CA354, 0xAC62191C, "sw v0, 0x191C(v1)      speakercase02"),
    (0x001CA370, 0xAC621920, "sw v0, 0x1920(v1)      speakercase03"),
    (0x001CA388, 0xAC821924, "sw v0, 0x1924(a0)      speakercase04"),
    (0x001F0A9C, 0x8C8201CC, "lw v0, 0x1CC(a0)       sonicstart: a0 IS Taz"),
    (0x001F0AA0, 0x8C5701DC, "lw s7, 0x1DC(v0)       SUB, same field as equip"),
    (0x001F0AA8, 0x26E21918, "addiu v0, s7, 0x1918   the four bones"),
    (0x001F0D24, 0x24020002, "li v0, 2"),
    (0x001F0D28, 0xAEE2192C, "sw v0, 0x192C(s7)      ARMED"),
    (0x001F1330, 0x8E62192C, "lw v0, 0x192C(s3)      the draw gate"),
    (0x00277434, 0x24A59B68, "addiu a1, a1, 0x9B68   'sonicstart'"),
    (0x00277440, 0x0C07C294, "jal 0x001F0A50         the blast builder"),
    (0x002C7468, 0xAE024E08, "sw v0, 0x4E08(s0)      the texture global"),
)
STRINGS = (
    (0x004A72B8, "rapperghettoblast"),
    (0x004A72A0, "scratchattack.wav"),
    (0x004A9B68, "sonicstart"),
    (0x004B4D40, "mechaelectricity.tga"),
    (0x0049CE30, "costume\\dex.obe"),
    (0x0049CE40, "motion"),
    (0x0049CE48, "speakercase01"),
    (0x0049CE58, "speakercase02"),
    (0x0049CE68, "speakercase03"),
    (0x0049CE78, "speakercase04"),
)

# costume id -> (name, home level, booth-exit animation, attack animation)
COSTUMES = {
    0x0: ("ninja", 10, "costumeninja", "ninjakick"),
    0x1: ("cowboy", 16, "costumecowboy", "cowboyshootfinger"),
    0x3: ("reindeer", 3, "costumereindeer", None),
    0x5: ("aquasurfer", 6, "costumesurfer", "surfboardwallop"),
    0x6: ("rapper", 9, "costumerappa", "rapperghettoblast"),
    0x7: ("werewolf", 14, "costumewerewolf", None),
    0x9: ("indy", 15, "costumeindianna", None),
    0xA: ("tarzan", 18, "costumetarzan", None),
    0xB: ("snowboarder", 4, "costumesnowboard", "throwsnowball"),
    0xC: ("swat", 11, "costumeswat", "cheesegun"),
    0xD: ("skater", 5, "costumeskater", None),
}

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# ------------------------------------------------------- reading a dump file
class Dump:
    """A dump presented with the same read_u32/read_bytes shape as G.mem.

    The point is that `sample()` below runs UNCHANGED against a dump and
    against the emulator. Session 12 shipped `sound` with an undefined constant
    because only the reporting path had ever executed offline; a check that
    does not run the code the emulator will run is not covering it.
    """

    def __init__(self, path):
        with open(path, "rb") as f:
            self.d = f.read()

    def read_u32(self, a):
        if a + 4 > len(self.d):
            return 0
        return struct.unpack_from("<I", self.d, a)[0]

    def read_bytes(self, a, n):
        return self.d[a:a + n]


# The ONLY memory functions this tool is allowed to use. `sample()` runs against
# both this file's Dump and the live `pcsx2_mem` module, so it must stay inside
# the intersection of the two.
#
# It did not. The first version called `mem.read_f32`, which Dump had and
# pcsx2_mem does not -- the live module calls it `read_float`. Offline everything
# passed, because the fake was MORE capable than the real thing, and `blast` died
# at the emulator on an AttributeError. That is the same shape as the fake-data
# failures the handoff's section 2 is about: the fake and the code agreed about a
# world neither had checked.
#
# So: no float accessor at all. Read the word and convert it here, which needs
# only read_u32, and `check` now asserts every name below really is defined in
# worlds/tazwanted/pcsx2_mem.py.
LIVE_MEM_API = ("read_u32", "read_bytes", "valid_ptr", "write_u32",
                "write_bytes")


def as_f32(word):
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


def crc_table(mem):
    return [mem.read_u32(CRC_TABLE + i * 4) for i in range(256)]


def crc_of(tbl, text):
    c = 0
    for b in (text if isinstance(text, bytes) else text.encode("latin-1")):
        c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
    return c


def cstr(mem, a, cap=64):
    raw = bytes(mem.read_bytes(a, cap))
    return raw.split(b"\0")[0].decode("latin-1", "replace")


# --------------------------------------------------- THE SAMPLER (shared)
def sample(mem, taz_ptr=TAZ_PTR):
    """One reading of the whole DJ chain. Used live AND by `check`.

    C_COSTUME and S_STATE are offsets on the COSTUME and STATE objects, not on
    Taz. The first version of this file read both off Taz directly and got
    0x00 for the costume in every dump -- which would have made `verdict` say
    "Taz is not wearing the rapper" while he demonstrably was. The two native
    captures caught it before it reached the emulator.
    """
    taz = mem.read_u32(taz_ptr)
    s = {"taz": taz, "level": mem.read_u32(LEVEL_BYTE) & 0xFF,
         "texture": mem.read_u32(BLAST_TEXTURE),
         "scratch": mem.read_u32(SCRATCH_HANDLE)}
    if not taz:
        return s
    sobj = mem.read_u32(taz + TAZ_STATE_PTR)
    s["state"] = (mem.read_u32(sobj + S_STATE) & 0xFF) if sobj else -1
    s["costume_obj"] = cobj = mem.read_u32(taz + TAZ_COSTUME_PTR)
    if not cobj:
        s["costume"] = -1
        return s
    cid = mem.read_u32(cobj + C_COSTUME) & 0xFF
    s["costume"] = -1 if cid == 0xFF else cid
    s["dex"] = mem.read_u32(cobj + O_DEX)
    s["sub"] = sub = mem.read_u32(cobj + O_SUB)
    if not sub:
        return s
    s["bones"] = [mem.read_u32(sub + o) for o in SUB_BONES]
    s["phase"] = as_f32(mem.read_u32(sub + SUB_PHASE))
    s["flag"] = mem.read_u32(sub + SUB_FLAG)
    return s


def verdict(s, saw_flag):
    """Name the FIRST broken link, in the order the game builds them."""
    if not s.get("taz"):
        return "no Taz pointer -- is a level actually up?"
    if s.get("costume") != RAPPER:
        return (f"Taz is not wearing the rapper (costume "
                f"{s.get('costume')}), so nothing here applies")
    if not s.get("costume_obj"):
        return "taz+0x1CC is null -- no costume object at all"
    if not s.get("sub"):
        return ("costumeObj+0x1DC is 0: SUB never came up, so the equip case "
                "bailed at 0x001CA984 and NO bone was ever resolved. "
                "Natively (dj9.bin) this reads 0x0085D5D0.")
    bones = s.get("bones") or []
    if not all(bones):
        miss = [f"speakercase{i+1:02d}" for i, b in enumerate(bones) if not b]
        return ("the boombox attached but these bones did not resolve: "
                + ", ".join(miss)
                + " -- 0x0030DDD0 could not find them inside dex.obe")
    if not saw_flag:
        return ("everything is wired (boombox, SUB, all four bones) but "
                "SUB+0x192C never left 0, so `sonicstart` NEVER FIRED. The "
                "animation played and its event did not reach 0x001F0A50 -- "
                "look at the event pump 0x00276650, not at assets.")
    if not s.get("texture"):
        return ("the effect ARMED (SUB+0x192C reached 2) but [0x00474E08] is "
                "null, so mechaelectricity.tga is not bound and the geometry "
                "draws with no texture.")
    return ("the effect ARMED and the texture is bound. Setup is CORRECT -- "
            "if nothing is on screen the problem is in the renderer "
            "0x001F12F0 or the geometry, not in anything AP does.")


def fmt(s):
    """One line. `bones` prints as four characters, one per speakercase:
    `.` resolved, `X` null, `-` no SUB to read them from."""
    if not s.get("taz"):
        return "taz=0  (no level up?)"
    b = s.get("bones")
    return ("lvl {level:2d}  state 0x{state:02X}  costume {costume:>4}  "
            "dex {dex:<3}  SUB 0x{sub:08X}  bones {bones}  "
            "flag {flag}  phase {phase:7.3f}  tex 0x{texture:08X}").format(
        level=s.get("level", 0), state=s.get("state", 0) & 0xFF,
        costume=("none" if s.get("costume", -1) < 0
                 else "0x%X" % s["costume"]),
        dex=(s.get("dex", 0) if s.get("dex", 0) < 0x1000
             else "0x%X" % s["dex"]), sub=s.get("sub", 0),
        bones="".join("." if x else "X" for x in b) if b else "----",
        flag=s.get("flag", 0), phase=s.get("phase", 0.0),
        texture=s.get("texture", 0))


def compare_native(s):
    """What differs from the level-9 native capture, field by field."""
    out = []
    b = s.get("bones") or []
    got = {"costume": s.get("costume", -1), "dex": s.get("dex", 0),
           "bones": sum(1 for x in b if x), "flag": s.get("flag", 0),
           "texture": s.get("texture", 0)}
    for k in ("costume", "bones", "texture"):
        if got[k] != NATIVE[k]:
            out.append(f"{k}: native {NATIVE[k]!r}, here {got[k]!r}")
    return out


# ------------------------------------------------- animation event table
def anim_events(mem, lo=0x00E00000, hi=0x01800000):
    """[(frame, channel, payload)] -- Taz's animation event table.

    Located by its own CONTENT, never by a remembered heap address: the table
    moves between dumps (0x0106D790 in ee_dump, 0x010B2F90 in haunted) while
    the animation DIRECTORY does not. Records are 0x10 bytes:
    {u32 frame, char *channel, char *payload, u32 0}.
    """
    d = mem.d
    anchor = None
    p = d.find(b"play=surfjump.wav\0")
    if p < 0:
        return []
    for h in _find_words(d, p):
        if h >= 8 and struct.unpack_from("<I", d, h + 4)[0] == 0:
            anchor = h - 8
            break
    if anchor is None:
        return []

    def looks(o):
        if o < 0 or o + 16 > len(d):
            return False
        fr, ch, pl, z = struct.unpack_from("<4I", d, o)
        return (z == 0 and 0x400000 < ch < 0x2000000
                and 0x400000 < pl < 0x2000000 and fr < 0x100000)

    s = e = anchor
    while looks(s - 0x10):
        s -= 0x10
    while looks(e + 0x10):
        e += 0x10
    e += 0x10
    out = []
    for o in range(s, e, 0x10):
        fr, ch, pl, _ = struct.unpack_from("<4I", d, o)
        out.append((fr, cstr(mem, ch, 24), cstr(mem, pl, 48)))
    return out


def _find_words(d, val):
    pat = struct.pack("<I", val)
    out, p = [], -1
    while True:
        p = d.find(pat, p + 1)
        if p < 0:
            return out
        out.append(p)


def anim_spans(mem, tbl):
    """{crc: (firstFrame, lastFrame)} from the animation directory.

    Entries are 0x20 bytes, {crc, startByte, endByte, 0x400}; a frame belongs
    to an animation when frame * 0x400 falls in [startByte, endByte). Anchored
    on `costumesurfer` and then walked outward on its own stride.
    """
    d = mem.d
    anchor = None
    for h in _find_words(d, crc_of(tbl, "costumesurfer")):
        if (h + 16 <= len(d) and struct.unpack_from("<I", d, h + 12)[0] == 0x400
                and struct.unpack_from("<I", d, h + 4)[0]
                < struct.unpack_from("<I", d, h + 8)[0]):
            anchor = h
            break
    if anchor is None:
        return {}

    def ok(o):
        if o < 0 or o + 16 > len(d):
            return False
        c, b, e, u = struct.unpack_from("<4I", d, o)
        return u == 0x400 and 0 < b < e < 0x08000000

    lo = hi = anchor
    while ok(lo - 0x20):
        lo -= 0x20
    while ok(hi + 0x20):
        hi += 0x20
    hi += 0x20
    out = {}
    for o in range(lo, hi, 0x20):
        c, b, e, _ = struct.unpack_from("<4I", d, o)
        out[c] = (b // 0x400, e // 0x400)
    return out


def resident_sounds(mem):
    """The CRCs on the registered type-2 list.

    The list is CIRCULAR and terminates by returning to its SENTINEL, which is
    the thing two earlier walks of mine got wrong -- both ran off into the
    other types' lists and then reported `whip.wav` absent, which is false.
    From the game's own search arm 0x002E11C0:

        002E11D0  addiu v0, v0, -0x4EE0    ; base 0x0047B120
        002E11D4  addu  a0, v1, v0         ; sentinel = base + type * 0x20
        002E11DC  lw    s0, 0x18(v0)       ; link +0x18
        002E11E0  beq   s0, a0, empty      ; <-- stop here
        002E11E8  lw    v0, 0xC(s0)        ; hash +0x0C

    Returns (set_of_crcs, closed_properly). NEVER report absence when the
    second value is False -- a walk that did not close has seen nothing.
    """
    sent = 0x0047B120 + 2 * 0x20
    out, cur, guard = set(), mem.read_u32(sent + 0x18), 0
    while cur and cur != sent and guard < 20000:
        out.add(mem.read_u32(cur + 0x0C))
        cur = mem.read_u32(cur + 0x18)
        guard += 1
    return out, (cur == sent)


def booth_sounds(mem):
    """{costume id: {"booth": [wav], "attack": [wav], "special": [tag]}}

    Straight out of the game's own event table -- no keywords, no guessing.
    """
    tbl = crc_table(mem)
    spans = anim_spans(mem, tbl)
    evs = anim_events(mem)
    out = {}
    for cid, (nm, lvl, booth, atk) in sorted(COSTUMES.items()):
        rec = {"name": nm, "level": lvl, "booth": [], "attack": [],
               "special": []}
        for tag, key in ((booth, "booth"), (atk, "attack")):
            if not tag:
                continue
            span = spans.get(crc_of(tbl, tag))
            if not span:
                continue
            for fr, ch, pl in evs:
                if not (span[0] <= fr < span[1]):
                    continue
                if ch == "sound" and pl.startswith("play="):
                    rec[key].append(pl[5:])
                elif ch == "special":
                    rec["special"].append(pl)
        out[cid] = rec
    return out


# ------------------------------------------------------------------ verbs
def cmd_check(args):
    global _fails
    seen = 0
    for name, what in DUMPS:
        path = os.path.join(HERE, name)
        if not os.path.exists(path):
            print(f"\n  {name} ({what}): NOT PRESENT -- skipping LOUDLY, "
                  f"because a quiet skip looks exactly like a pass.")
            _fails += 1
            continue
        seen += 1
        mem = Dump(path)
        print(f"\n  {name}  ({what})\n")
        for a, w, why in WORDS:
            got = mem.read_u32(a)
            check(f"0x{a:08X}  {why}", got == w,
                  "" if got == w else f"want {w:08X} got {got:08X}")
        for a, want in STRINGS:
            got = cstr(mem, a)
            check(f"0x{a:08X}  {want!r}", got == want,
                  "" if got == want else f"got {got!r}")

        # the animation event table and what it proves
        tbl = crc_table(mem)
        check("the CRC table is the game's own",
              crc_of(tbl, "costumesurfer") == 0xBBA30468,
              f"crc('costumesurfer') = {crc_of(tbl, 'costumesurfer'):08X}")
        evs = anim_events(mem)
        check("Taz's animation event table has 45 records", len(evs) == 45,
              f"{len(evs)} found")
        bs = booth_sounds(mem)
        check("rapperghettoblast carries the `sonicstart` special",
              "sonicstart" in bs[RAPPER]["special"],
              str(bs[RAPPER]["special"]))
        check("costumesurfer fires surfjump.wav THEN sandskid.wav",
              bs[0x5]["booth"] == ["surfjump.wav", "sandskid.wav"],
              str(bs[0x5]["booth"]))
        check("costumeninja fires swipe1/2/3.wav",
              bs[0x0]["booth"] == ["swipe1.wav", "swipe2.wav", "swipe3.wav"],
              str(bs[0x0]["booth"]))

        # the type-2 walk, self-tested against facts recorded in the handoff
        res, closed = resident_sounds(mem)
        check("the type-2 list walk CLOSES on its sentinel", closed,
              f"{len(res)} nodes")
        if closed:
            lvl5 = name == "ee_dump.bin"
            check("whip.wav is resident (it is in a global bank)",
                  crc_of(tbl, "whip.wav") in res)
            check("skateboard.wav resident only in level 5",
                  (crc_of(tbl, "skateboard.wav") in res) == lvl5)
            check("swipe3.wav resident only in level 14",
                  (crc_of(tbl, "swipe3.wav") in res) == (not lvl5))
            check("surfjump.wav is resident in NEITHER",
                  crc_of(tbl, "surfjump.wav") not in res)
            check("sandskid.wav is resident in NEITHER",
                  crc_of(tbl, "sandskid.wav") not in res)

        # AND drive the live sampler, so its code actually executes offline
        s = sample(mem)
        check("the live sampler reads Taz and finds NO costume worn",
              s.get("taz", 0) != 0 and s.get("costume") == -1,
              fmt(s))

    # dj9.bin / surf6.bin are the captures WITH a costume on. They are the only
    # thing that can prove the costume and state offsets are right -- a dump
    # with no costume reads 0xFF either way, which is exactly how the first
    # version of this file shipped with both of them wrong.
    for name, want_lvl, want_cid, want_state in (
            ("dj9.bin", 9, 0x6, 0x46), ("surf6.bin", 6, 0x5, 0x24)):
        path = os.path.join(HERE, name)
        if not os.path.exists(path):
            print(f"\n  {name}: not present -- the costume/state offsets are "
                  f"then UNPROVEN, so this is a skip and not a pass.")
            _fails += 1
            continue
        mem = Dump(path)
        s = sample(mem)
        print(f"\n  {name}\n")
        check(f"level reads {want_lvl}", s.get("level") == want_lvl,
              str(s.get("level")))
        check(f"costume reads 0x{want_cid:X}", s.get("costume") == want_cid,
              str(s.get("costume")))
        check(f"state reads 0x{want_state:02X}",
              (s.get("state", -1) & 0xFF) == want_state,
              "0x%02X" % (s.get("state", 0) & 0xFF))
        if name == "dj9.bin":
            check("SUB is non-null", bool(s.get("sub")),
                  "0x%08X" % s.get("sub", 0))
            check("all four speakercase bones resolved",
                  bool(s.get("bones")) and all(s["bones"])),
            check("SUB+0x192C is armed (paused mid-attack)",
                  s.get("flag") == 2, str(s.get("flag")))
            check("mechaelectricity handle matches the other dumps",
                  s.get("texture") == NATIVE["texture"],
                  "0x%08X" % s.get("texture", 0))
            ac, ob = _registry(mem), _objects(mem)
            check("extras\\rapperblast.obe IS registered as an actor",
                  any("rapperblast" in k.lower() for k in ac), f"{len(ac)} actors")
            check("and ZERO objects are made of it -- the dead preload",
                  not any("rapperblast" in o[2].lower() for o in ob),
                  f"{len(ob)} objects")

    # THE LIVE API. Parsed out of pcsx2_mem.py's source, so it needs no
    # emulator and no import -- and it is the check that would have caught
    # `read_f32` before it cost a run.
    print("\n  the live memory API\n")
    pm = os.path.join(HERE, "worlds", "tazwanted", "pcsx2_mem.py")
    if not os.path.exists(pm):
        check("worlds/tazwanted/pcsx2_mem.py is readable", False, pm)
    else:
        src = open(pm, encoding="utf-8").read()
        defined = set(re.findall(r"^def\s+(\w+)", src, re.M))
        for nm in LIVE_MEM_API:
            check(f"pcsx2_mem defines {nm}()", nm in defined)
        # and the one that bit: anything sample() touches must be in the list
        body = open(os.path.abspath(__file__), encoding="utf-8").read()
        body = body.split("def sample(", 1)[1].split("\ndef ", 1)[0]
        used = set(re.findall(r"mem\.(\w+)\(", body))
        stray = sorted(used - set(LIVE_MEM_API))
        check("sample() uses only functions the live module has",
              not stray, ", ".join(stray) or ", ".join(sorted(used)))

    if not seen:
        print("\n  NO DUMP AT ALL. This verb proves nothing without one.")
    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


def cmd_events(args):
    path = os.path.join(HERE, "ee_dump.bin")
    if not os.path.exists(path):
        sys.exit("  needs ee_dump.bin")
    mem = Dump(path)
    tbl = crc_table(mem)
    res, closed = resident_sounds(mem)
    bs = booth_sounds(mem)
    print("\n  Sounds fired by a costume's own ANIMATION EVENTS.")
    print("  Residency is measured in ee_dump.bin (level 5) only, so it says")
    print("  'is this wav around when you are NOT in its home level'.\n")
    print(f"  {'costume':<13}{'lvl':>4}  {'when':<7} {'wav':<18} resident here")
    for cid, rec in sorted(bs.items()):
        for key in ("booth", "attack"):
            for wav in rec[key]:
                ok = closed and crc_of(tbl, wav) in res
                print(f"  {rec['name']:<13}{rec['level']:>4}  {key:<7} "
                      f"{wav:<18} {'yes' if ok else 'NO'}")
    print("\n  specials (not sounds -- these drive code paths):")
    for cid, rec in sorted(bs.items()):
        if rec["special"]:
            print(f"    {rec['name']:<13} {', '.join(sorted(set(rec['special'])))}")
    if args.write:
        os.makedirs(DATA, exist_ok=True)
        out = os.path.join(DATA, "taz_anim_sounds.json")
        with open(out, "w") as f:
            json.dump({str(k): v for k, v in bs.items()}, f, indent=2)
        print(f"\n  wrote {out}")
    print()
    return 0


def cmd_native(args):
    """Read the chain out of a DUMP instead of the emulator.

    dj9.bin is the reference: level 9, DJ on, paused mid-attack with the waves
    on screen. Point this at an injected dump and the difference is the bug --
    no live run needed at all.
    """
    for name in args.dumps:
        path = name if os.path.isabs(name) else os.path.join(HERE, name)
        if not os.path.exists(path):
            print(f"\n  {name}: not found")
            continue
        mem = Dump(path)
        s = sample(mem)
        print(f"\n  {os.path.basename(path)}")
        print("    " + fmt(s))
        diff = compare_native(s)
        if s.get("costume") == RAPPER:
            print("    " + verdict(s, bool(s.get("flag"))))
        if diff:
            print("    vs the native level-9 capture: " + "; ".join(diff))
        # the prediction: the actor is registered, nothing is made of it
        ac, ob = _registry(mem), _objects(mem)
        hit = [k for k in ac if "rapperblast" in k.lower()]
        use = [o for o in ob if "rapperblast" in o[2].lower()]
        print(f"    actors {len(ac)}, objects {len(ob)};  "
              f"rapperblast actor {'registered' if hit else 'ABSENT'}, "
              f"objects made of it: {len(use)}")
    print()
    return 0


def _registry(mem):
    """The global loaded-actor registry: +0x00 next, +0x0C name, +0x2C crc."""
    out, cur, seen = {}, mem.read_u32(0x003EF3E0), set()
    while cur and cur not in seen and len(seen) < 5000:
        seen.add(cur)
        out[cstr(mem, cur + 0x0C, 0x20)] = cur
        cur = mem.read_u32(cur)
    return out


def _objects(mem):
    """All eleven object group lists: mgr+0x30, stride 0x220, next +0x170."""
    out = []
    for g in range(11):
        head = 0x0046C4E0 + 0x30 + g * 0x220
        cur, seen = mem.read_u32(head + 0x170), set()
        while cur and cur not in seen and len(seen) < 4000:
            seen.add(cur)
            out.append((g, cur, cstr(mem, cur + 0x1A0, 0x40)))
            cur = mem.read_u32(cur + 0x170)
    return out


def _world():
    """Copied from taz_bonus.py / taz_inject.py -- a bare `from worlds...`
    import fails when the tool is run from tools/, which is the directory the
    handoff tells you to run from."""
    import importlib.util
    import types
    world = os.path.join(HERE, "worlds", "tazwanted")
    pkg = types.ModuleType("tazworld")
    pkg.__path__ = [world]
    sys.modules["tazworld"] = pkg
    for nm in ("_imports", "logic", "game"):
        spec = importlib.util.spec_from_file_location(
            "tazworld." + nm, os.path.join(world, nm + ".py"))
        m = importlib.util.module_from_spec(spec)
        sys.modules["tazworld." + nm] = m
        setattr(pkg, nm, m)
        spec.loader.exec_module(m)
    G = sys.modules["tazworld.game"]
    if G.mem is None:
        sys.exit("  pcsx2_mem did not import -- use venv\\Scripts\\python.exe")
    g = G.Game()
    if not g.connect():
        sys.exit("  could not reach PCSX2. Booted, PINE on, AP client CLOSED?")
    return G, g


def cmd_now(args):
    G, _ = _world()
    s = sample(G.mem, G.TAZ_PTR)
    print("\n  " + fmt(s))
    print("\n  " + verdict(s, bool(s.get("flag"))) + "\n")
    return 0


def cmd_blast(args):
    G, _ = _world()
    print(f"\n  recording for {args.seconds:.0f}s. WRITES NOTHING to the game.")
    print("  Wear the DJ and attack a few times. Ctrl-C to stop early.\n")
    log, last, saw_flag, peak = [], None, False, 0
    t0 = time.time()
    try:
        while time.time() - t0 < args.seconds:
            s = sample(G.mem, G.TAZ_PTR)
            if s.get("flag"):
                saw_flag = True
                peak = max(peak, s["flag"])
            key = fmt(s)
            if key != last:
                last = key
                dt = time.time() - t0
                print(f"    [{dt:6.2f}] {key}")
                log.append(dict(s, t=round(dt, 3)))
            time.sleep(0.02)
    except KeyboardInterrupt:
        print("\n  stopped")
    s = sample(G.mem, G.TAZ_PTR)
    print("\n  " + "=" * 68)
    print("  VERDICT: " + verdict(s, saw_flag))
    print(f"  highest SUB+0x192C seen: {peak}   "
          f"({'the effect armed at least once' if saw_flag else 'NEVER ARMED'})")
    print("  " + "=" * 68)
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    out = args.out or os.path.join(HERE, "logs", "taz_blast.json")
    with open(out, "w") as f:
        json.dump(log, f, indent=2)
    print(f"\n  {len(log)} changes written to {out}\n")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="verb")
    sub.add_parser("check")
    e = sub.add_parser("events")
    e.add_argument("--write", action="store_true")
    sub.add_parser("now")
    n = sub.add_parser("native")
    n.add_argument("dumps", nargs="+")
    b = sub.add_parser("blast")
    b.add_argument("--seconds", type=float, default=90.0)
    b.add_argument("--out")
    args = ap.parse_args()
    if args.verb == "check":
        return cmd_check(args)
    if args.verb == "events":
        return cmd_events(args)
    if args.verb == "now":
        return cmd_now(args)
    if args.verb == "native":
        return cmd_native(args)
    if args.verb == "blast":
        return cmd_blast(args)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
