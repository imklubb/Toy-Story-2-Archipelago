#!/usr/bin/env python3
r"""taz_packages.py -- the resident asset packages, and what is inside them.

This is the tool section 3e needed. It answers "can Taz wear a costume that
belongs to another level" by reading the game's own package directory rather
than by grepping the dump for strings, which is what the previous attempt did
and why it drew the wrong conclusion about `+0x8C`.

    py -3.13 taz_packages.py check              offline. asserts 46 instruction
                                                words, walks both dumps, and
                                                round-trips every name hash
    py -3.13 taz_packages.py walk [dump]        the resident packages, NAMED
    py -3.13 taz_packages.py dir <pkg> [dump]   one package's asset directory
    py -3.13 taz_packages.py costumes [dumps]   which costume actors are resident
    py -3.13 taz_packages.py hash <string>      the game's own CRC-32
    py -3.13 taz_packages.py find <actor>       run the game's binary search
    py -3.13 taz_packages.py live               the list, from the running game
    py -3.13 taz_packages.py load <pkg>         LIVE. force a package resident

THE HASH NEVER NEEDED INVERTING
-------------------------------
Session 11 recorded five package name-hashes shared between two levels and
left "get the NAMES, not hashes" as the next job. There was nothing to
invert: `NewPackageNode` strcpy's the name into the node at **+0x90** and
hashes that copy, so every package name is sitting in the list in plain
ASCII. The five were `taz`, `keeper`, `resobjs`, `glyphs`, `restex`.

    0027941C  addiu s2, s0, 0x90       ; &node->name
    00279440  jal   0x003366EC         ; strcpy(&node->name, arg)
    0027945C  jal   0x002E57B0         ; crc(&node->name, strlen, 0)
    00279464  sw    v0, 0x88(s0)       ; the ONLY store to +0x88, game-wide

The hash is a table-driven MSB-first CRC-32, poly 0x04C11DB7, seed 0, no
final xor, no reflection, table at **0x0047C880** (all 256 entries verified
against a generated table). `0x00336800` is not a hash -- it is a
word-parallel strlen, and it feeds the length argument. A case-FOLDING CRC
variant exists at `0x002E5850` but nothing on this path uses it, so package
and asset names are matched **case-sensitively**.

WHAT A PACKAGE ACTUALLY IS
-------------------------
`+0x8C` is not a payload base. It is a **container object** whose header is a
searchable asset directory, and `FindPackage` returns it rather than the node:

    container +0x00  flags; bit31 set = the data is in memory, not streaming
              +0x0C  entry count          +0x10  directory base
              +0x14  name pool base       +0x2C  pool size
              +0x30  directory size, always count * 0x20
    entry     +0x00  offset into the data, in units of container[+0x04]
              +0x04  CRC-32 of the asset name   <- the search key
              +0x08  byte size
              +0x0C  offset of the name within pool+0x10

`bkFind` (0x002E6140) BINARY SEARCHES that directory on the key, so the
entries are sorted by hash and the names are not needed at runtime at all --
they survive in the pool only as debug data. Verified sorted for all 17
packages across both dumps.

That is why matching costume strings against `+0x8C` failed: the
`costume\*.obe` strings the previous attempt found are the executable's own
rodata literals in 0x0049Cxxx, the arguments passed INTO LoadActor. Package
member names live in the pool, ABOVE the container pointer.

THE ANSWER TO 3e, MEASURED
--------------------------
Walking the real directories rather than grepping:

    level 5  safari   5 costume actors resident -- the skater set
    level 14 ghost    1 costume actor  resident -- tazwerewolf
    the five shared packages carry ZERO costume actors between them

So the blocker is confirmed, and confirmed harder than before: it is not
that the models are hard to find, it is that they are not in the address
space. A costume actor is ~230-250KB (tazskater 232,400; tazwerewolf
246,720).

DO NOT take a package's size from container +0x20. It reads 534KB for safari
and 729KB for ghost and both are wrong by an order of magnitude -- the real
files are safari.ps2 at 8.2MB and ghost.ps2 at 11.1MB. Sizes come from the
disc table; see the `disc` verb.

BUT THERE IS A RUNTIME ROUTE THE HANDOFF DID NOT KNOW ABOUT
----------------------------------------------------------
`LoadWholePackage` at **0x00279608** takes `(const char *name, s8 flag)`,
checks whether the package is already resident, and if not loads `paks\<name>`
from the disc and splices a new node into the list. It returns the container,
or 0 on failure. **Two integer arguments and an observable return value** --
exactly what `notify.call(fn, a0, a1)` provides.

It is NOT reachable from SetCostume or LoadActor (both agents that looked
agreed, and one computed the transitive closure), which is why a missing
costume fails soft instead of streaming itself in. But nothing stops the
CLIENT calling it.

`load` is that experiment, and IT WORKED. Standing in level 5, `load beaky`
made beaky resident from the disc at runtime -- container 0x008CFF90, 9 ->
10 packages, no crash. So a synchronous whole-file disc read from the game's
per-frame tick is fine, which was the thing most likely to kill the idea.

`load ghost` FAILED, and not for any subtle reason: a package file is
`<name>.ps2`, resolved inside the disc's own file table at [0x003FC940], and
**ghost.ps2 is 11,671,552 bytes**. An 11MB file will not fit alongside a
loaded level. beaky.ps2 is 165,888 and 417 of the 609 files on the disc are
under 256KB -- which is one costume. That is the shape of the feature.

Beware the failure message. LoadWholePackage's failure arm calls the game's
"There's a problem with the disk you're using" dialog for EVERY package
failure, so the disc screen says nothing about the actual cause.

Two things `load` gets right that cost nothing to get wrong:

- **The flag argument is 1 by default, not 0.** It lands at node +0x191,
  which the free-by-flag sweep at 0x002798BC filters on. The game passes 1 at
  8 of its 10 call sites and -1 at the other 2, and NEVER 0 -- so passing 0
  would put a value the game has never produced on the field that decides
  whether the thing is ever freed.
- **`bk_find` takes a `read_u32` callable**, so the lookup that runs live is
  the same code `check` runs over a dump, not a second copy of it. Verified
  against haunted.bin's ghost container, which is exactly what a real
  `load ghost` should produce.

A SECOND LEVER, ALSO UNVERIFIED
-------------------------------
`FindLoadedActor` (0x0023C988) keys the global loaded-actor registry on the
**actor name alone** -- the package is not part of the key:

    0023C9B4  lw v1, -0xC20(v0)    ; head = 0x003EF3E0
    0023C9C4  lw v0, 0x2C(v1)      ; node->nameHash
    0023C9D4  lw v0, 0x8(v1)       ; -> node->payload

and LoadActor returns success early when it hits. SetCostume then ignores
LoadActor's return anyway and calls FindLoadedActor itself. So if a costume
actor is registered by ANY package, SetCostume should dress Taz in it
without a single instruction being patched -- and the 14-instruction repoint
below becomes unnecessary. Worth testing right after `load`.

THE ONE-INSTRUCTION REPOINT IS DEAD -- READ THIS BEFORE PLANNING
---------------------------------------------------------------
The handoff says the package pointer is "set by ONE instruction" at
0x001C9C38 and that repointing it is half the fix. **That is wrong.**
SetCostume rebuilds 0x0046C4E0 from scratch in every one of its 15 switch
cases: 14 `addiu rX, rY, -0x3B20` sites and 15 `lui rX, 0x47`, into four
different registers (s0, s1, s2, and a1 directly). Patching 0x001C9C38
repoints case 0, the ninja, and nothing else -- 4 of 50 LoadActor calls.
`check` asserts the count of 14 so this cannot be quietly re-learned.
"""

import argparse
import importlib.util
import os
import struct
import sys
import types

from taz_paths import ROOT as HERE, TOOLS, WORLD    # noqa: F401

DEFAULT = os.path.join(HERE, "ee_dump.bin")
SECOND = os.path.join(HERE, "haunted.bin")

# ---------------------------------------------------------------- constants
CRC_TABLE = 0x0047C880          # 256 words, poly 0x04C11DB7, MSB-first
SENTINEL = 0x003FC950           # the package list head. NOT 0x003FC9D0 --
                                # that address is the sentinel's +0x80 FIELD,
                                # which is why reading it looked right.
N_NEXT, N_PREV, N_HASH = 0x80, 0x84, 0x88
N_CONT, N_NAME, N_STATE = 0x8C, 0x90, 0x190
N_COUNT = 0x214                 # on the sentinel only
NODE_SIZE = 0x214

C_FLAGS, C_UNIT, C_COUNT = 0x00, 0x04, 0x0C
C_DIR, C_POOL, C_DATA = 0x10, 0x14, 0x18
C_POOLSZ, C_DIRSZ, C_TAG = 0x2C, 0x30, 0x40
E_STRIDE, E_OFF, E_KEY, E_SIZE, E_NAME = 0x20, 0x00, 0x04, 0x08, 0x0C

DISC_ARCHIVE_PTR = 0x003FC940       # -> the master archive: the DISC's own
                                    # file table. unit 2048, so entry+0x00 is
                                    # an LBA and entry+0x08 a byte size.
                                    # NO NAME POOL -- hashes only.
LOAD_WHOLE_PACKAGE = 0x00279608     # (const char *name, s8 flag) -> container
FIND_PACKAGE = 0x002799C0           # (const char *name) -> container
LOAD_ACTOR = 0x0023C430             # (actor, package, flags) -> bool
FIND_LOADED_ACTOR = 0x0023C988      # (actor) -> payload, keyed on NAME ONLY
SET_COSTUME = 0x001C9BD0
ACTOR_REGISTRY = 0x003EF3E0

PKG_PTR_ADDIU = 0x2652C4E0          # addiu s2, s2, -0x3B20, at 0x001C9C38
SETCOSTUME_END = 0x001CAA34
N_PKG_PTR_SITES = 14                # NOT one. see the docstring.

PACKSTATE = {0: "NONE", 1: "AWAITINGLOAD", 2: "LOADING", 3: "READING",
             4: "RESIDENT"}

# Every instruction word this tool's reasoning rests on. All 45 verified
# identical in ee_dump.bin and haunted.bin.
EXPECT = [
    (0x002799CC, 0x0C0CDA00, "FindPackage: jal strlen 0x00336800"),
    (0x002799DC, 0x0C0B95EC, "FindPackage: jal crc 0x002E57B0"),
    (0x002799E0, 0x0000302D, "FindPackage: crc seed = 0"),
    (0x002799EC, 0x2442C950, "FindPackage: sentinel is 0x003FC950"),
    (0x002799F0, 0x8C430080, "FindPackage: next is +0x80"),
    (0x00279A00, 0x8C620088, "FindPackage: hash is +0x88"),
    (0x00279A14, 0x8C62008C, "FindPackage: RETURNS +0x8C, not the node"),
    (0x002793B8, 0xAC420080, "Group::Init on the sentinel: next = self"),
    (0x0027940C, 0x24040214, "NewPackageNode: node size 0x214"),
    (0x0027941C, 0x26120090, "NewPackageNode: name buffer at +0x90"),
    (0x00279440, 0x0C0CD9BB, "NewPackageNode: jal strcpy 0x003366EC"),
    (0x0027945C, 0x0C0B95EC, "NewPackageNode: jal crc 0x002E57B0"),
    (0x00279464, 0xAE020088, "NewPackageNode: the ONLY store to +0x88"),
    (0x002E57B8, 0x3C020048, "crc: lui 0x48"),
    (0x002E57BC, 0x2448C880, "crc: table is 0x0047C880"),
    (0x002E57C0, 0x90E30000, "crc: plain lbu -- NO case folding"),
    (0x002E57C4, 0x00061602, "crc: srl v0, a2, 24"),
    (0x002E57C8, 0x00062200, "crc: sll a0, a2, 8"),
    (0x002E57D0, 0x00431026, "crc: xor v0, v0, byte"),
    (0x002E57D8, 0x00021080, "crc: sll v0, v0, 2 -- word index"),
    (0x002E57E8, 0x00833026, "crc: xor a2, a0, table[..]"),
    (0x002E5888, 0x0143182B, "a case-FOLDING crc exists at 0x002E5850, "
                             "and nothing on this path calls it"),
    (0x00279608, 0x27BDFFC0, "LoadWholePackage entry"),
    (0x00279638, 0x0C09E670, "LoadWholePackage: jal FindPackage first"),
    (0x00279654, 0x0C09E348, "LoadWholePackage: jal LoadPackage 0x00278D20"),
    (0x00279668, 0x0C09E4F2, "LoadWholePackage: jal NewPackageNode"),
    (0x00279678, 0x24020004, "LoadWholePackage: sets state 4 RESIDENT"),
    (0x00279680, 0xA2020190, "LoadWholePackage: sb state, +0x190"),
    (0x00279698, 0x0220102D, "LoadWholePackage: returns the container"),
    (0x002796B4, 0x0000102D, "LoadWholePackage: returns 0 on failure"),
    (0x0023C454, 0x0C08F262, "LoadActor: jal FindLoadedActor -- the "
                             "short-circuit, before the package is looked at"),
    (0x0023C478, 0x0C09E670, "LoadActor: jal FindPackage"),
    (0x0023C484, 0x1260001E, "LoadActor: beq -> 'Package %s not loaded'"),
    (0x0023C4B4, 0x24060001, "LoadActor: resource type 1"),
    (0x0023C4E8, 0x0000102D, "LoadActor: soft fail, returns 0"),
    (0x0023C9B4, 0x8C43F3E0, "FindLoadedActor: registry head 0x003EF3E0"),
    (0x0023C9C4, 0x8C62002C, "FindLoadedActor: name hash at node+0x2C"),
    (0x0023C9D4, 0x8C620008, "FindLoadedActor: payload at node+0x08"),
    (0x002E6140, 0x27BDFFF0, "bkFind entry"),
    (0x002E614C, 0x8C82000C, "bkFind: count at container+0x0C"),
    (0x002E6150, 0x8C880010, "bkFind: directory base at container+0x10"),
    (0x002E6164, 0x00041940, "bkFind: entry stride 0x20"),
    (0x002E616C, 0x8C620004, "bkFind: key is entry+0x04"),
    (0x002E6174, 0x0045102B, "bkFind: unsigned compare -- a binary search"),
    (0x001CAA28, 0xA064011C, "SetCostume: C_COSTUME is a BYTE at +0x11C"),
    (0x001C9C38, PKG_PTR_ADDIU, "SetCostume case 0: the addiu the handoff "
                                "believed was the only one"),
    # The filename. NOT `paks\<name>` -- those strings belong to some other
    # path. sprintf("%s%s", name, ".ps2").
    (0x002E4464, 0x24E76958, "the '.ps2' suffix pointer"),
    (0x002E4480, 0x24A56950, "the '%s%s' format pointer"),
    (0x002E4494, 0x0C0CD7F2, "jal sprintf -- so the file is <name>.ps2"),
    (0x002E44B4, 0x0C0B8ADA, "jal 0x002E2B68, the resolve"),
    (0x002E44BC, 0x10400006, "beq v0, zero -> 'bkLoadPackage: Could not load "
                             "file' -- the arm a too-big package lands on"),
    (0x002E2B9C, 0x1200000C, "0x002E2B68 branches on a0: non-null means look "
                             "INSIDE a container, never the file system"),
    (0x002E2BA4, 0x0C0B95FE, "crc_str of the filename"),
    (0x002E2BC0, 0x0C0B9934, "jal 0x002E64D0 -- the in-container lookup"),
    (0x00279658, 0x8C44C940, "LoadWholePackage passes [0x003FC940], so a "
                             "package is resolved inside the disc archive"),
]

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# ---------------------------------------------------------------- the hash
def crc_table(blob):
    return list(struct.unpack_from("<256I", blob, CRC_TABLE))


def build_table(poly=0x04C11DB7):
    """The table the game should have, so `check` compares rather than trusts."""
    out = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ poly) & 0xFFFFFFFF if c & 0x80000000 \
                else (c << 1) & 0xFFFFFFFF
        out.append(c)
    return out


def name_hash(text, tbl):
    """crc(name, strlen(name), 0), byte for byte as 0x002E57B0 does it."""
    c = 0
    raw = text.encode("latin-1") if isinstance(text, str) else text
    for b in raw:
        c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
    return c


# ------------------------------------------------------------- reading a dump
def load(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        d = fh.read()
    if len(d) < 0x02000000:
        sys.exit(f"  {os.path.basename(path)} is {len(d)} bytes, expected 32MB")
    return d


def u32(blob, a):
    return struct.unpack_from("<I", blob, a)[0]


def cstr(blob, a, cap=0x80):
    end = blob.find(b"\0", a, a + cap)
    return blob[a:end if end >= 0 else a + cap]


def walk(blob):
    """Every resident package node, in list order. Head-insertion, so newest
    first. Returns [(node, hash, container, name, state)]."""
    out = []
    n = u32(blob, SENTINEL + N_NEXT)
    while n != SENTINEL and len(out) < 128:
        out.append((n, u32(blob, n + N_HASH), u32(blob, n + N_CONT),
                    cstr(blob, n + N_NAME).decode("latin-1"),
                    blob[n + N_STATE]))
        n = u32(blob, n + N_NEXT)
    return out


def directory(blob, container):
    """[(key, size, name, dataoff)] for one container, in stored order."""
    cnt = u32(blob, container + C_COUNT)
    base = u32(blob, container + C_DIR)
    pool = u32(blob, container + C_POOL)
    out = []
    for i in range(cnt):
        e = base + i * E_STRIDE
        key = u32(blob, e + E_KEY)
        off = u32(blob, e + E_NAME)
        out.append((key, u32(blob, e + E_SIZE),
                    cstr(blob, pool + 0x10 + off, 0x100),
                    u32(blob, e + E_OFF)))
    return out


def bk_find(read_u32, container, key):
    """The binary search at 0x002E6140, reimplemented.

    Takes a `read_u32(addr)` CALLABLE rather than a blob, so the identical
    code runs over a dump and over the live console. The live path is the one
    that matters and it is the one that cannot be tested at will, so it must
    not be a second copy of this.
    """
    lo, hi = 0, read_u32(container + C_COUNT) - 1
    base = read_u32(container + C_DIR)
    while lo <= hi:
        mid = (lo + hi) >> 1
        e = base + mid * E_STRIDE
        k = read_u32(e + E_KEY)
        if k == key:
            return e
        if k < key:
            lo = mid + 1
        else:
            hi = mid - 1
    return None


def reader(blob):
    """A read_u32 over a dump, for bk_find."""
    return lambda a: u32(blob, a)


def costume_actors(blob, container):
    return [d for d in directory(blob, container)
            if d[2].lower().startswith(b"costume\\")
            and d[2].lower().endswith(b".obe")]


# ---------------------------------------------------------------- the verbs
def cmd_check(args):
    d = load(DEFAULT)
    if d is None:
        print("\n  *** SKIPPED LOUDLY, WHICH IS NOT A PASS ***")
        print(f"  no dump at {DEFAULT}")
        print("  take one with:  py -3.13 taz_ramdump.py --out ee_dump.bin\n")
        return 2
    h = load(SECOND)
    tbl = crc_table(d)

    print("\n  the hash\n")
    check("the table at 0x0047C880 IS a CRC-32 table, poly 0x04C11DB7",
          tbl == build_table(),
          "all 256 entries match a generated table")
    check("0x00336800 is not a hash -- it is a strlen, and it feeds the "
          "length argument",
          u32(d, 0x00336810) == 0x3C020101 and u32(d, 0x00336838) == 0x3C048080,
          "builds 0x01010101 and 0x80808080, the word-parallel zero test")

    print("\n  every instruction word this tool depends on\n")
    bad = []
    for a, w, why in EXPECT:
        got = u32(d, a)
        if got != w:
            bad.append((a, w, got, why))
    check(f"all {len(EXPECT)} words are what we recorded",
          not bad,
          "; ".join(f"{a:08X} want {w:08X} got {g:08X}" for a, w, g, _ in bad)
          or "")
    if h is not None:
        drift = [a for a, w, _ in EXPECT if u32(h, a) != w]
        check("and identical in the second dump -- so they are code, not state",
              not drift,
              " ".join("%08X" % a for a in drift))

    print("\n  the one-instruction repoint, which is not one instruction\n")
    sites = [a for a in range(SET_COSTUME, SETCOSTUME_END, 4)
             if (u32(d, a) >> 26) == 0x09 and (u32(d, a) & 0xFFFF) == 0xC4E0]
    check(f"SetCostume rebuilds 0x0046C4E0 in {N_PKG_PTR_SITES} places, "
          f"not 1",
          len(sites) == N_PKG_PTR_SITES,
          f"found {len(sites)}: " + " ".join("%08X" % a for a in sites[:4])
          + (" ..." if len(sites) > 4 else ""))
    check("0x001C9C38 is one of them, so the handoff was not wrong about "
          "the address -- only about the count",
          0x001C9C38 in sites)

    print("\n  the list, and the name hashes, in both dumps\n")
    for path, blob in (("ee_dump.bin", d), ("haunted.bin", h)):
        if blob is None:
            print(f"    ..  {path} absent, so half of this check did not run")
            continue
        t = crc_table(blob)
        nodes = walk(blob)
        cnt = u32(blob, SENTINEL + N_COUNT)
        check(f"{path}: walked {len(nodes)} nodes, sentinel count says {cnt}",
              len(nodes) == cnt)
        check(f"{path}: every name at +0x90 re-hashes to its own +0x88",
              all(name_hash(nm, t) == hsh for _, hsh, _, nm, _ in nodes),
              "the reason no hash ever needed inverting")
        check(f"{path}: every package reads PACKSTATE_RESIDENT",
              all(st == 4 for *_, st in nodes),
              f"states {sorted({st for *_, st in nodes})}")
        check(f"{path}: every directory is sorted by key, as a binary "
              f"search requires",
              all(sorted(k for k, *_ in directory(blob, c))
                  == [k for k, *_ in directory(blob, c)]
                  for _, _, c, _, _ in nodes))
        check(f"{path}: every container's +0x30 equals count * 0x20",
              all(u32(blob, c + C_DIRSZ)
                  == u32(blob, c + C_COUNT) * E_STRIDE
                  for _, _, c, _, _ in nodes))

    print("\n  the answer to 3e\n")
    if h is not None:
        a = {nm: costume_actors(d, c) for _, _, c, nm, _ in walk(d)}
        b = {nm: costume_actors(h, c) for _, _, c, nm, _ in walk(h)}
        shared = {nm for nm in a} & {nm for nm in b}
        check("the five shared packages carry NO costume actor between them",
              not any(a[nm] for nm in shared),
              f"shared: {sorted(shared)}")
        check("the level package carries exactly its own level's costume",
              len(a.get("safari", [])) == 5 and len(b.get("ghost", [])) == 1,
              f"safari {len(a.get('safari', []))}, ghost {len(b.get('ghost', []))}")
        sk = bk_find(reader(d), dict((nm, c) for _, _, c, nm, _ in walk(d))["safari"],
                     name_hash("costume\\tazskater.obe", tbl))
        wf = bk_find(reader(d), dict((nm, c) for _, _, c, nm, _ in walk(d))["safari"],
                     name_hash("costume\\tazwerewolf.obe", tbl))
        check("the game's own binary search finds skater in safari and does "
              "NOT find werewolf",
              sk is not None and wf is None,
              "this is the blocker, reproduced through the engine's own lookup")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


def cmd_walk(args):
    blob = load(args.dump)
    if blob is None:
        sys.exit(f"  no dump at {args.dump}")
    tbl = crc_table(blob)
    lvl = cstr(blob, 0x0046C4E0).decode("latin-1")
    print(f"\n  {os.path.basename(args.dump)}   level package {lvl!r}\n")
    print("    node      hash      container  entries      bytes  cos  "
          "state     name")
    for node, hsh, cont, nm, st in walk(blob):
        n = u32(blob, cont + C_COUNT)
        cos = len(costume_actors(blob, cont))
        sz = u32(blob, cont + 0x20)
        ok = "" if name_hash(nm, tbl) == hsh else "  *** HASH MISMATCH ***"
        print(f"    {node:08X}  {hsh:08X}  {cont:08X}  {n:7d}  {sz:9d}  "
              f"{cos:3d}  {PACKSTATE.get(st, st):<9} {nm}{ok}")
    print()
    return 0


def cmd_dir(args):
    blob = load(args.dump)
    if blob is None:
        sys.exit(f"  no dump at {args.dump}")
    hit = [c for _, _, c, nm, _ in walk(blob) if nm == args.pkg]
    if not hit:
        sys.exit(f"  {args.pkg!r} is not resident in that dump. try: walk")
    cont = hit[0]
    ents = directory(blob, cont)
    tbl = crc_table(blob)
    print(f"\n  package {args.pkg!r}  container {cont:08X}  "
          f"{len(ents)} entries\n")
    for key, size, nm, off in ents:
        txt = nm.decode("latin-1", "replace")
        ok = "ok " if name_hash(nm, tbl) == key else "?  "
        if args.only and args.only.lower() not in txt.lower():
            continue
        print(f"    {ok} {key:08X}  {size:9d}  {txt}")
    print("\n    '?' marks an entry whose pool name does not re-hash to its")
    print("    key. Two per package are the pool and tag blocks rather than")
    print("    assets, and that is expected -- more than two is a bug here.\n")
    return 0


def cmd_costumes(args):
    dumps = args.dumps or [DEFAULT, SECOND]
    seen = []
    print()
    for path in dumps:
        blob = load(path)
        if blob is None:
            print(f"  {path} absent, skipped\n")
            continue
        lvl = cstr(blob, 0x0046C4E0).decode("latin-1")
        print(f"  {os.path.basename(path)}   level package {lvl!r}")
        found = {}
        for _, _, cont, nm, _ in walk(blob):
            cos = costume_actors(blob, cont)
            if cos:
                found[nm] = cos
                print(f"    {nm:<13} {len(cos)} costume actor(s)")
                for key, size, cn, _ in sorted(cos, key=lambda t: -t[1]):
                    print(f"        {key:08X}  {size:8d} bytes  "
                          f"{cn.decode('latin-1')}")
        if not found:
            print("    none resident")
        seen.append(set().union(*(
            {c[2] for c in v} for v in found.values())) if found else set())
        print()
    if len(seen) >= 2:
        common = set.intersection(*seen)
        print("  " + "-" * 66)
        print(f"  costume actors resident in ALL {len(seen)} dumps: "
              f"{len(common)}")
        if not common:
            print("  Every level carries only its own costume. Granting a")
            print("  costume whose actor is absent gives the id, the ability")
            print("  and the AP logic, and renders nothing.")
            print()
            print("  Next: `load` tests whether the client can make a donor")
            print("  package resident at runtime. See the module docstring.")
        print()
    return 0


DISC_GUESSES = (
    "taz", "safari", "ghost", "deptstr", "beaky", "demondog", "keeper",
    "browbear", "alligator", "resobjs", "glyphs", "restex", "irrepresible",
    "frontend",
)


def cmd_disc(args):
    """The disc's own file table, probed by name.

    The table has no name pool -- only CRC-32 keys -- so it cannot be listed.
    It CAN be interrogated: hash a candidate filename and run the game's own
    binary search. That is how `ghost.ps2` was found and measured, and it is
    the only way to get a real size for anything on the disc.

    THIS IS THE VERB THAT EXPLAINS THE FIRST FAILED LOAD. Container +0x20,
    which an earlier session flagged as "size-like, do not rely on it", says
    ghost is 729KB. The disc says 11,671,552. The disc is right.
    """
    blob = load(args.dump)
    if blob is None:
        sys.exit(f"  no dump at {args.dump}")
    tbl = crc_table(blob)
    arc = u32(blob, DISC_ARCHIVE_PTR)
    cnt = u32(blob, arc + C_COUNT)
    unit = u32(blob, arc + C_UNIT)
    names = list(args.names) or list(DISC_GUESSES)

    print(f"\n  disc archive {arc:08X}   {cnt} entries   unit {unit} "
          f"(a sector)   name pool "
          f"{'ABSENT -- hashes only' if not u32(blob, arc + C_POOL) else 'present'}")
    print(f"  probing '<name>.ps2':\n")
    print("    %-20s %12s %10s  %s" % ("file", "bytes", "sectors", "LBA"))
    for nm in names:
        fn = nm if nm.endswith(".ps2") else nm + ".ps2"
        e = bk_find(reader(blob), arc, name_hash(fn, tbl))
        if e is None:
            print("    %-20s %12s" % (fn, "absent"))
            continue
        sz = u32(blob, e + E_SIZE)
        print("    %-20s %12d %10d  %d"
              % (fn, sz, -(-sz // unit), u32(blob, e + E_OFF)))

    # Pair lba and size PER ENTRY. Sorting one list and zipping it against
    # the other pairs unrelated values -- that bug is what produced the bogus
    # "ends at sector 175,642" in an earlier session note.
    dirb = u32(blob, arc + C_DIR)
    ents = [(u32(blob, dirb + i * E_STRIDE + E_OFF),
             u32(blob, dirb + i * E_STRIDE + E_SIZE)) for i in range(cnt)]
    sizes = sorted(s for _, s in ents)
    top = max(o + (s + unit - 1) // unit for o, s in ents)
    print(f"\n  {sum(1 for x in sizes if x <= 262144)} of {cnt} files are "
          f"<= 256KB, so a costume-sized package is unremarkable here.")
    print(f"  largest {sizes[-1]}, total {sum(sizes) / 1048576:.0f}MB.")
    # These LBAs are RELATIVE to TAZ.PS2, the 352,354,304-byte archive that is
    # itself one of only 21 ISO9660 files on the disc. They are NOT absolute
    # disc sectors -- an earlier version of this said "a DVD5 holds 2,298,496
    # sectors" and then "the disc is a CD", and both were answering the wrong
    # question. See tools/taz_iso.py.
    TAZ_PS2_SECTORS = 172048
    print(f"  Entries end at relative sector {top} of TAZ.PS2's "
          f"{TAZ_PS2_SECTORS},")
    print(f"  so there are only {TAZ_PS2_SECTORS - top} spare sectors "
          f"({(TAZ_PS2_SECTORS - top) * unit} bytes) inside the archive.")
    print("  That is NOT room for a costume. Appending to TAZ.PS2 means growing")
    print("  it, which relocates STREAMS.PS2 and everything after it on the")
    print("  disc -- so the memory-injection route in section 3e is the one to")
    print("  build, and the ISO patch is a poor fallback, not an easy one.\n")
    return 0


def cmd_hash(args):
    blob = load(args.dump)
    if blob is None:
        sys.exit(f"  no dump at {args.dump}  (the table lives in it)")
    tbl = crc_table(blob)
    for s in args.strings:
        print(f"    {name_hash(s, tbl):08X}  {s!r}")
    return 0


def cmd_find(args):
    blob = load(args.dump)
    if blob is None:
        sys.exit(f"  no dump at {args.dump}")
    tbl = crc_table(blob)
    key = name_hash(args.actor, tbl)
    print(f"\n  searching for {args.actor!r}  key {key:08X}")
    print("  (this is the engine's own binary search, not a string scan)\n")
    for _, _, cont, nm, _ in walk(blob):
        e = bk_find(reader(blob), cont, key)
        if e is None:
            print(f"    {nm:<13} not found")
        else:
            print(f"    {nm:<13} FOUND  entry {e:08X}  "
                  f"size {u32(blob, e + E_SIZE)}  "
                  f"dataoff {u32(blob, e + E_OFF):08X}")
    print()
    return 0


# ------------------------------------------------------------------ the live
def load_world():
    """game.py, loaded by FILE rather than by package name.

    `from worlds.tazwanted import game` only works when the repo ROOT is on
    sys.path, and running `python tools/taz_packages.py` puts `tools/` there
    instead -- so it failed from the one directory the handoff says to run
    from. This is the same synthetic-package trick taz_bonus.py uses, and it
    works from any depth and any cwd. game.py pulls in notify and pcsx2_mem
    itself through the package __path__, so only these three are preloaded.
    """
    pkg = types.ModuleType("tazworld")
    pkg.__path__ = [WORLD]
    sys.modules["tazworld"] = pkg
    for name in ("_imports", "logic", "game"):
        path = os.path.join(WORLD, name + ".py")
        if not os.path.exists(path):
            sys.exit(f"  {path} is missing -- is this really the repo root?")
        spec = importlib.util.spec_from_file_location("tazworld." + name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["tazworld." + name] = mod
        setattr(pkg, name, mod)
        spec.loader.exec_module(mod)
    return sys.modules["tazworld.game"]


def connect(G):
    """The live preamble every live verb shares, with the errors spelled out."""
    if G.mem is None:
        sys.exit("  pcsx2_mem could not be imported, which usually means "
                 "pine.py\n  is not in worlds/tazwanted/pcsx2_interface/, or "
                 "this is not the\n  venv python. Try:  "
                 "venv\\Scripts\\python.exe tools/taz_packages.py ...")
    g = G.Game()
    if not g.connect():
        sys.exit("  could not reach PCSX2. Booted, PINE on, AP client CLOSED?")
    return g


def get_notify(G):
    """notify, however game.py managed to import it."""
    n = getattr(G, "N", None)
    if n is None:
        n = sys.modules.get("tazworld.notify")
    if n is None:
        sys.exit("  notify.py did not import, and `load` is nothing but a "
                 "call.\n  That is the trampoline -- without it there is "
                 "nothing to test.")
    return n


def cmd_live(args):
    G = load_world()
    connect(G)
    print("\n    node      hash      container  entries  state  name")
    n = G.mem.read_u32(SENTINEL + N_NEXT)
    seen = 0
    while n != SENTINEL and seen < 128:
        hsh = G.mem.read_u32(n + N_HASH)
        cont = G.mem.read_u32(n + N_CONT)
        raw = bytes(G.mem.read_bytes(n + N_NAME, 0x40))
        nm = raw.split(b"\0")[0].decode("latin-1")
        cnt = G.mem.read_u32(cont + C_COUNT) if cont else 0
        st = G.mem.read_u8(n + N_STATE)
        print(f"    {n:08X}  {hsh:08X}  {cont:08X}  {cnt:7d}  "
              f"{PACKSTATE.get(st, st):<9} {nm}")
        n = G.mem.read_u32(n + N_NEXT)
        seen += 1
    print(f"\n    {seen} resident, sentinel count "
          f"{G.mem.read_u32(SENTINEL + N_COUNT)}\n")
    return 0


def cmd_load(args):
    """The experiment. One call, and it reports its own answer."""
    G = load_world()
    connect(G)
    notify = get_notify(G)

    # The trampoline is the only way anything here can make the game call one
    # of its own functions, and `load` is nothing but a call. notify.install()
    # is idempotent and refuses outright if either call site holds something
    # it does not recognise, so doing it here is not a shortcut around a
    # safety check -- it IS the safety check. Sending him to run the AP client
    # and close it again would install exactly these same words.
    installed_by_us = False
    if not notify.installed():
        if args.no_install:
            sys.exit("  the call stub is not installed and --no-install was "
                     "given.\n  Run the client once, or drop the flag.")
        print("  the call stub is not installed. installing it "
              "(idempotent, and it\n  refuses if either call site holds "
              "anything unexpected) ...")
        try:
            notify.install()
        except Exception as exc:
            sys.exit(f"  install refused: {exc}\n"
                     f"  That is the right outcome if the addresses are wrong "
                     f"for this build.\n  Do not force it.")
        if not notify.installed():
            sys.exit("  install returned but installed() is still false. "
                     "Stop here.")
        installed_by_us = True
        print(f"  installed: trampoline at 0x{notify.CODE:08X}, both call "
              f"sites repointed.")

    # The trampoline runs from the game's own per-frame tick, so nothing will
    # happen at all if the game is paused or sitting in the front end.
    import time as _t
    t0 = notify.ticks()
    _t.sleep(0.25)
    if notify.ticks() == t0:
        print("  WARNING: the trampoline is not ticking over 0.25s. The game "
              "is paused,\n  or in the front end. Get into a level and let it "
              "run -- otherwise the\n  call never happens, and that reads "
              "exactly like a failed load.")

    name = args.pkg.encode("latin-1")
    if len(name) > 0x1F:
        sys.exit("  package name too long for the scratch buffer")
    # notify owns this page; TEXT_BUF is its string area and is free between
    # messages. Written well clear of the control block at 0x01F00900.
    scratch = notify.TEXT_BUF + 0x800
    G.mem.write_bytes(scratch, name + b"\0")
    back = bytes(G.mem.read_bytes(scratch, len(name) + 1))
    if back != name + b"\0":
        sys.exit(f"  the scratch write did not stick: {back!r}")

    before = walk_live(G)
    print(f"\n  before: {len(before)} resident -- "
          f"{', '.join(nm for _, nm in before)}")
    if args.pkg in [nm for _, nm in before]:
        print(f"  {args.pkg!r} is ALREADY resident. LoadWholePackage would")
        print("  return it unchanged, so this proves nothing. Pick another.\n")
        return 1

    # The flag goes to node+0x191, which the free-by-flag sweep at 0x002798BC
    # filters on. The game itself NEVER passes 0 here: 8 of its 10 call sites
    # pass 1 and 2 pass -1. Passing 0 would be a value the game has never
    # produced, on the field that decides whether this thing is ever freed.
    flag = args.flag & 0xFF
    print(f"  calling LoadWholePackage({args.pkg!r}, {args.flag}) at "
          f"0x{LOAD_WHOLE_PACKAGE:08X} ...")
    print("  (if this fails the game shows its disc-error dialog and you will")
    print("   need to reset before trying again -- see the note it prints)")
    ret = notify.call(LOAD_WHOLE_PACKAGE, scratch, flag, wait=15.0)
    after = walk_live(G)

    print(f"  returned: {'no answer within 15s' if ret is None else '0x%08X' % ret}")
    print(f"  after:  {len(after)} resident -- "
          f"{', '.join(nm for _, nm in after)}\n")

    if ret is None:
        print("  NO ANSWER. Either the call stub did not run, or the load is")
        print("  still going. Do not read anything into this -- re-run.\n")
        return 1
    if ret == 0:
        print("  RETURNED ZERO -- and the game will have put its own")
        print("  'There's a problem with the disk you're using' dialog on")
        print("  screen. That is LoadWholePackage's failure arm:")
        print()
        print("    00279660  beq s1, zero, 0x0027969C   ; LoadPackage gave 0")
        print("    0027969C  jal 0x0027A670             ; the disc dialog")
        print("    002796B4  move v0, zero")
        print()
        print("  READ THAT CAREFULLY: the arm fires whenever LoadPackage")
        print("  returns 0 FOR ANY REASON. The game conflates 'could not")
        print("  allocate' with 'your disc is bad'. The dialog is NOT")
        print("  evidence of a read error, and RESET before trying again.")
        print()
        print("  Two hypotheses, and one cheap test separates them:")
        print("    memory   -- 729KB will not fit; the heap in the dumps is")
        print("                occupied to ~0x01FB6000 of 0x02000000")
        print("    context  -- a synchronous whole-file read cannot be issued")
        print("                from the per-frame tick at all")
        print()
        print("  THE TEST:  taz_packages.py load beaky     (in level 5)")
        print("  beaky is 10,323 bytes over 9 entries, is on the disc, and is")
        print("  not resident in level 5. If 10KB loads, it is memory and the")
        print("  mechanism works. If 10KB also fails, it is context, and the")
        print("  load path is where this has to hook instead.\n")
        return 1
    print("  NON-ZERO. The package is resident and that is the container.")

    # One call should answer the whole question, not just half of it. Run the
    # engine's own binary search over the new container, live, for the actor
    # the costume actually needs.
    actor = f"costume\\{args.actor}.obe"
    try:
        cnt = G.mem.read_u32(ret + C_COUNT)
        base = G.mem.read_u32(ret + C_DIR)
        tbl = None
        dump = load(DEFAULT)
        if dump is not None:
            tbl = crc_table(dump)
        if tbl is None:
            print("  (no dump on disk, so the CRC table could not be read and")
            print("   the actor lookup was skipped -- the load itself stands)")
            return 0
        key = name_hash(actor, tbl)
        found = bk_find(G.mem.read_u32, ret, key)
        print(f"  container has {cnt} entries; searching for {actor}")
        if found is None:
            print(f"  and it is NOT in there.")
            if cnt < 64:
                print(f"  With only {cnt} entries this is a small non-level "
                      f"package, so that is")
                print(f"  EXPECTED and not a problem -- the load itself is "
                      f"the result you")
                print(f"  wanted. THE MECHANISM WORKS.")
                return 0
            print(f"  Check the actor name, or pick the level that grants it.")
            return 1
        print(f"  FOUND at {found:08X}, {G.mem.read_u32(found + E_SIZE)} bytes.")
        print("  The costume's models are now in the address space.")
    except Exception as exc:
        print(f"  (the follow-up lookup failed: {exc} -- the load still stands)")
        return 0

    print()
    if installed_by_us:
        print()
        print("  Note: this installed the call stub and LEFT it installed -- "
              "the same\n  words the client writes, so running the client "
              "next is unaffected.\n  To put the game back: "
              "notify.uninstall(), or just reset.")
    print("  What this does NOT yet prove: that the costume RENDERS, that the")
    print("  game survives the level transition, or that nothing else was")
    print("  starved of memory. Next: grant the costume while this is up and")
    print("  look at Taz, then walk out of the level and back.")
    print("  If he renders, 1.1.0 needs no ISO work and FindLoadedActor means")
    print("  it needs no code patch either -- see section 3e.\n")
    return 0


def walk_live(G):
    out = []
    n = G.mem.read_u32(SENTINEL + N_NEXT)
    while n != SENTINEL and len(out) < 128:
        raw = bytes(G.mem.read_bytes(n + N_NAME, 0x40))
        out.append((n, raw.split(b"\0")[0].decode("latin-1")))
        n = G.mem.read_u32(n + N_NEXT)
    return out


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="verb", required=True)

    sub.add_parser("check").set_defaults(fn=cmd_check)

    w = sub.add_parser("walk")
    w.add_argument("dump", nargs="?", default=DEFAULT)
    w.set_defaults(fn=cmd_walk)

    dr = sub.add_parser("dir")
    dr.add_argument("pkg")
    dr.add_argument("dump", nargs="?", default=DEFAULT)
    dr.add_argument("--only", default="", help="substring filter")
    dr.set_defaults(fn=cmd_dir)

    c = sub.add_parser("costumes")
    c.add_argument("dumps", nargs="*")
    c.set_defaults(fn=cmd_costumes)

    dc = sub.add_parser("disc")
    dc.add_argument("names", nargs="*", help="filenames to probe; .ps2 added")
    dc.add_argument("--dump", default=DEFAULT)
    dc.set_defaults(fn=cmd_disc)

    hs = sub.add_parser("hash")
    hs.add_argument("strings", nargs="+")
    hs.add_argument("--dump", default=DEFAULT)
    hs.set_defaults(fn=cmd_hash)

    f = sub.add_parser("find")
    f.add_argument("actor")
    f.add_argument("dump", nargs="?", default=DEFAULT)
    f.set_defaults(fn=cmd_find)

    sub.add_parser("live").set_defaults(fn=cmd_live)

    ld = sub.add_parser("load")
    ld.add_argument("pkg", help="a package name, e.g. ghost")
    ld.add_argument("--actor", default="tazwerewolf",
                    help="the costume actor to look for afterwards")
    ld.add_argument("--no-install", action="store_true",
                    help="do not install the call stub; fail instead")
    ld.add_argument("--flag", type=int, default=1,
                    help="the s8 second argument, stored at node+0x191. The "
                         "game passes 1 at 8 of its 10 call sites and -1 at "
                         "the other 2, and NEVER 0. Default 1.")
    ld.set_defaults(fn=cmd_load)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
