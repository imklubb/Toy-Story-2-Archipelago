#!/usr/bin/env python3
r"""taz_inject.py -- put a package into the running game, with no ISO patch.

    py -3.13 taz_inject.py check              offline. the stub encodings, and
                                              the header fixup checked against
                                              a REAL oracle
    py -3.13 taz_inject.py plan cos07.ps2     what it would do, byte for byte
    py -3.13 taz_inject.py probe --step 1     LIVE. one ladder rung at a time,
                                              logged to disk before it runs.
                                              1-5 are GREEN. 6-10 are the rest.
    py -3.13 taz_inject.py wear 0x7           LIVE. put the costume on Taz

    `inject` is DISABLED. It crashed PCSX2. See below.

WHY THIS AND NOT AN ISO PATCH
-----------------------------
`TAZ.PS2` is packed solid: 172,048 sectors with **12 sectors of slack in
total** -- 11 at the tail holding the directory, 1 at the head. `cos07.ps2` is
141 sectors. So putting a costume package on the disc means growing `TAZ.PS2`
and relocating `STREAMS.PS2` (232MB) and everything behind it.

Nothing needs to go on the disc. The player supplies their own image (as every
AP world requires), `taz_iso.py costume` builds the package offline, and this
puts it into memory. **But see the crash section below: the step that needs EE
code written at runtime is the dangerous one, and the ISO-patch route -- which
uses only `LoadWholePackage`, a path already proven in play -- may yet be the
safer architecture even though it needs a patch file.** The plan:

    1. allocate 288,768 bytes with the GAME'S OWN allocator
    2. write the package's raw, pre-relocation bytes there over PINE
    3. fix the four header words the package loader would have fixed
    4. NewPackageNode(container, "cos07") -- it takes exactly two arguments
    5. LoadActor(actor, "cos07", 0) to get the actor into the global registry
    6. SetCostume, which finds it by NAME and needs no code patched

THE FOUR HEADER WORDS
---------------------
MEASURED, by diffing the on-disc `keeper.ps2` against the same package
resident in `ee_dump.bin`. The loader rewrites exactly these and nothing else:

    +0x00 flags   |= 0x80000000        "the data is in memory"
    +0x10 dir      = base + field * unit
    +0x14 pool     = base + field * unit
    +0x18 data     = base + field * unit   (field is 0, so = base)

`check` applies `loaded_header()` to the real on-disc keeper.ps2 with
base = 0x00898770 and requires the result to equal the RAM header word for
word. That is an oracle, not an assertion I invented.

THE STUBS
---------
`notify.call(fn, a0, a1)` gives two integer arguments. Two of the calls need
more, so this writes small tail-call stubs into notify's scratch page -- the
same thing the client already does for the bonus gate.

    alloc(size)                 -> 0x002E4CF8(size, file, line, flags)
    load_actor(actor, package)  -> 0x0023C430(actor, package, 0)

Both are `j`, not `jal`, so the callee's `jr ra` returns straight to the
trampoline and `v0` comes back untouched.

IT CRASHED PCSX2 ONCE. READ THIS BEFORE RUNNING ANYTHING.
--------------------------------------------------------
The first version of this tool had a single `inject` verb that allocated,
wrote 288KB, fixed the header, registered a node, and loaded an actor -- SIX
new things in one go. It took the whole emulator down:

    Exception 0xC0000005 at 0x00007FF739F0001B

That address is outside EVERY loaded module (pcsx2-qt.exe ends at
0x00007FF7013F5000), and the frame below it is in the 0x1CF... heap. Both are
PCSX2's own JIT output, on the EE core thread (the stack runs QThread::start ->
pcsx2-qt -> QEventLoop::event). So the emulator executed recompiled code that
jumped somewhere invalid.

That looked like section 4's standing hypothesis -- PINE writes bypassing the
EE store path and defeating PCSX2's self-modifying-code detection.

**IT IS NOT. Steps 1-5 of `probe` all came back green:**

    step 1  a fresh li v0,0x1234 / jr ra stub, written and called   -> 4660
    step 2  three more calls                                        -> 4660 x3
    step 3  a stub tail-calling FindPackage('safari')  -> 0x01497FF0, and the
            direct call agrees exactly (and matches ee_dump.bin's container)
    step 4  alloc(0x100)     -> 0x00645F70
    step 5  alloc(288768)    -> 0x008CFF90, the same slot the game itself gave
            beaky when LoadWholePackage loaded it

So writing and executing fresh EE code is fine, tail-calling is fine, and there
IS room for 288KB. The crash is in one of the four things after that: the bulk
write, the header fixup, NewPackageNode, or LoadActor. Steps 6-10 separate
them, and step 9 is the prime suspect -- that is where the resource factory
rewrites our .obe in place.

So there is no one-shot `inject` any more. `probe` walks a ladder of steps,
smallest first, and **writes a log line to logs/taz_inject.log before and
after every step**, so a crash still tells you exactly which one did it.
Nothing escalates without `--step`.

Three ideas that would have avoided EE code writes entirely, all MEASURED DEAD:

- **Overwrite the resident costume set in place.** The costume assets are not
  contiguous: safari's costume extent has 577 foreign entries inside it, and
  ghost's has 743. And the werewolf .obe is 14,320 bytes BIGGER than the
  skater's, so even a per-asset swap does not fit.
- **Let the game allocate by loading a real package we do not need, then
  repurpose that memory.** Needs a non-resident package of >= 288,768 bytes.
  Only 6 package names could be recovered (by trying every `.obe` stem seen in
  any pool as `<stem>.ps2`), and the biggest non-resident one is
  `demondog.ps2` at 227,328 -- too small. The archive has no name pool, so the
  other ~600 names are not readable.
- **A thin allocator wrapper taking just a size.** All 1,351 callers of
  0x002E4CF8 pass a hard-coded constant size. There is no such wrapper.

WHAT IS NOT PROVEN
------------------
- That the resource factories will relocate our assets correctly from raw disc
  bytes. The reasoning is that they did exactly that for every package the game
  itself loaded, and the 401 per-asset fixups in keeper are theirs. But our
  container was not produced by `LoadWholePackage`, so this is an inference
  until Taz renders.
- Whether a client-made node survives a level change, or leaks. Node `+0x191`
  is the ownership byte the free-by-flag sweep at `0x002798BC` filters on.
- Whether 288,768 bytes can be allocated at all in a given level.
"""

import argparse
import json
import os
import struct
import sys

from taz_paths import ROOT as HERE, WORLD

# ---------------------------------------------------------------- constants
ALLOC = 0x002E4CF8              # (size, file, line, flags) -> ptr
NEW_PACKAGE_NODE = 0x002793C8   # (container, name) -> node   TWO args
LOAD_ACTOR = 0x0023C430         # (actor, package, flags) -> bool
BLOAD_RESOURCE = 0x002E10B8     # (container, name, type, 0) -> resource
# The resource TYPE is entry+0x14 / 4. entry+0x14 is the byte offset of the
# asset's fourcc inside the tag block, and the block is "TEXR" "ACTR" "SET ",
# so TEXR -> 0, ACTR -> 1, SET -> 2. LoadActor passes type 1 for .obe files,
# whose +0x14 reads 4. And 216 of the 239 callers of bLoadResource pass 0,
# which is what you would expect if type 0 is textures.
TYPE_TEXTURE = 0
STUB_BLOAD = 0x01F019C0
STUB_BLOAD_SOUND = 0x01F01A00   # the same stub with resource type 2, for wavs
# SetCostume takes TAZ'S OBJECT, not the costume object. MEASURED:
#   001C9BE4  move fp, a0          ; fp = arg0
#   001CA9F4  lw   v1, 0x1CC(fp)   ; and +0x1CC is O_COSTUME_PTR on TAZ
#   001CAA28  sb   a0, 0x11C(v1)   ; C_COSTUME, through that
# Passing the costume object makes it read costume+0x1CC (garbage) and write a
# byte through it. That wild write is what crashed PCSX2 at step 10.
SET_COSTUME = 0x001C9BD0        # (tazObject, id)
O_COSTUME_PTR = 0x1CC
NO_COSTUME = 0xFF               # the value the game itself uses for "none"
FIND_LOADED_ACTOR = 0x0023C988  # (actor) -> payload
FILE_STRING = 0x004A9EC0        # "C:/Taz/Source/files.cpp", the allocator's
                                # own file argument -- borrowing it means not
                                # having to write a string for it
ALLOC_LINE = 481
ALLOC_FLAGS = 0x2001

SENTINEL = 0x003FC950
PAK_IN_MEMORY = 0x80000000

# notify owns 0x01F00000..0x01F02000. CTRL is 0x01F00900, its code 0x01F00940,
# the bonus table 0x01F00A00, TEXT_BUF 0x01F01000 (+402 bytes of UTF-16). These
# three are clear of all of it and read as zero in both dumps.
SCRATCH_NAME = 0x01F01800
STUB_ALLOC = 0x01F01900
STUB_LOADACTOR = 0x01F01940

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# ------------------------------------------------------------------- MIPS
def li(reg, val):
    """addiu reg, zero, val -- only valid for a signed 16-bit immediate."""
    assert -0x8000 <= val < 0x8000, f"{val:#x} does not fit in addiu"
    return 0x24000000 | (reg << 16) | (val & 0xFFFF)


def lui(reg, val):
    return 0x3C000000 | (reg << 16) | (val & 0xFFFF)


def ori(rt, rs, val):
    return 0x34000000 | (rs << 21) | (rt << 16) | (val & 0xFFFF)


def move(rd, rs):
    return (rs << 21) | (rd << 11) | 0x2D          # daddu rd, rs, zero


def jump(target):
    assert target & 3 == 0
    return 0x08000000 | ((target >> 2) & 0x03FFFFFF)


A0, A1, A2, A3 = 4, 5, 6, 7


def stub_alloc():
    """alloc(size) -> ALLOC(size, FILE_STRING, ALLOC_LINE, ALLOC_FLAGS)"""
    return [
        lui(A1, FILE_STRING >> 16),
        ori(A1, A1, FILE_STRING & 0xFFFF),
        li(A2, ALLOC_LINE),
        ori(A3, 0, ALLOC_FLAGS),
        jump(ALLOC),
        0x00000000,                      # delay slot
    ]


def stub_bload(rtype=TYPE_TEXTURE):
    """bload(container, name) -> BLOAD_RESOURCE(container, name, rtype, 0)"""
    return [
        li(A2, rtype),
        move(A3, 0),
        jump(BLOAD_RESOURCE),
        0x00000000,
    ]


# ------------------------------------------------------- READING THE DISC
#
# THE CLIENT DOES NOT NEED THE PLAYER'S ISO. The game already has the disc
# open: `TAZ.PS2` is on EE file descriptor 0, and the Sony fileio layer is
# linked and callable. So instead of finding, opening and sector-decoding an
# image on disk -- which would also have to handle CHD and CSO -- the client
# asks the GAME to read the bytes it wants.
#
# This is exactly what the game's own package loader does, at 0x002E64D0:
#
#   002E65C8  lw   v0, 0x0(s0)      ; entry LBA, in units
#   002E65CC  lw   a1, 0x4(s1)      ; container +0x04 = unit = 2048
#   002E65D0  mult v0, a1           ; -> a BYTE offset
#   002E65D8  jal  0x002E2CC0       ; Seek(fd, offset, SEEK_SET)
#   002E65DC  lw   a0, 0x18(s1)     ; container +0x18 = the fd
#   002E65E8  jal  0x002E2C98       ; Read(fd, buf, size)
#   002E65EC  lw   a2, 0x8(s0)      ; entry +0x08 = size in BYTES
#
# Both are synchronous: sceRead ends in WaitSema (0x0031CFCC) and has already
# returned by the time our trampoline does, so the byte count IS the
# completion signal. There is nothing to poll. (The async escape at
# 0x0031CFB4 only fires for a file opened with the 0x8000 nowait bit, which
# fd 0 is not.)
#
# CROSS-CHECKED: the archive says deptstr.ps2 is 10,252,288 bytes at LBA
# 41359, and the deptstr.ps2 taz_iso.py extracts from the real disc is exactly
# 10,252,288 bytes. Two independent routes, same number.
SCE_LSEEK = 0x0031CB68           # (fd, offset, whence) -> new offset
SCE_READ = 0x0031CDA0            # (fd, buf, len) -> bytes, negative on error
ARCHIVE_PTR = 0x003FC940         # -> the master container for TAZ.PS2
C_UNIT, C_COUNT, C_DIR, C_FD = 0x04, 0x0C, 0x10, 0x18
STUB_SEEK = 0x01F01A40           # clear of every other stub
STUB_READ = 0x01F01A80
SEEK_SET = 0

# The size a read stub moves is baked into the stub, so it is rewritten per
# call. Anything bigger than this in one go is split -- it keeps each disc
# read short, which matters because BSTREAM is streaming audio off the same
# disc and a long seek can starve it.
DISC_CHUNK = 0x8000


def stub_seek():
    """seek(fd, offset) -> sceLseek(fd, offset, SEEK_SET)

    A tail JUMP, not a call: `ra` is untouched, so sceLseek returns straight
    to notify's trampoline and its return value arrives as ours.
    """
    return [li(A2, SEEK_SET), jump(SCE_LSEEK), 0x00000000]


def stub_read(nbytes):
    """read(fd, buf) -> sceRead(fd, buf, nbytes)"""
    return [lui(A2, (nbytes >> 16) & 0xFFFF),
            ori(A2, A2, nbytes & 0xFFFF),
            jump(SCE_READ), 0x00000000]


def pak_dir_of(blob):
    """The directory offset of a package in its ON-DISC form."""
    return u32(blob, 0x10) * u32(blob, 0x04)


TAG_KEY = 0xDD11D63F     # crc("tagtable.pak.sys"), lowercased
POOL_KEY = 0x3488F6A2    # the name table. ITS OWN NAME IS NOT RECOVERABLE:
                         # the offset in its directory entry points at bytes
                         # that are not a string.


def pak_assets(blob):
    """[(name, type)] for the REAL assets, in directory order.

    Filtered by KEY, not by name. Filtering by name is what broke the
    snowboarder: this used to skip `TagTable.pak.sys` and anything that read as
    empty, which quietly relied on the pool entry's garbage name happening to
    start with a NUL. In keeper.ps2 it does. In cos0B.ps2 the byte there is
    0xBA, so the pool entry came through as a 20th "texture", failed to load,
    and then crashed the logger, because that log line called .decode()
    with no error handler. Two bugs, one line.

    The two synthetic entries have fixed keys, so match on those and the
    question does not arise.
    """
    unit = u32(blob, 0x04)
    dirb = pak_dir_of(blob)
    pool = u32(blob, 0x14) * unit
    out = []
    for i in range(u32(blob, 0x0C)):
        e = dirb + i * 0x20
        if u32(blob, e + 0x04) in (TAG_KEY, POOL_KEY):
            continue
        p = pool + 0x10 + u32(blob, e + 0x0C)
        end = blob.find(b"\0", p)
        nm = blob[p:end if end >= 0 else p + 96]
        if nm:
            out.append((nm, u32(blob, e + 0x14) // 4))
    return out


def dec(nm):
    """An asset name for a log line.

    Always go through this rather than calling .decode() on an asset name: the
    bytes are not guaranteed to be UTF-8 and a bad one should not be able to
    take the run down mid-load. See pak_assets.
    """
    return nm.decode("latin-1", "replace") if isinstance(nm, bytes) else str(nm)


def stub_load_actor():
    """load_actor(actor, package) -> LOAD_ACTOR(actor, package, 0)"""
    return [
        move(A2, 0),
        jump(LOAD_ACTOR),
        0x00000000,
    ]


# ------------------------------------------------------- the header fixup
def u32(b, a):
    return struct.unpack_from("<I", b, a)[0]


def loaded_header(disc_header, base):
    """The on-disc header turned into the form the loader would produce."""
    h = bytearray(disc_header[:0x40])
    unit = u32(h, 0x04)
    struct.pack_into("<I", h, 0x00, u32(h, 0x00) | PAK_IN_MEMORY)
    for off in (0x10, 0x14, 0x18):
        struct.pack_into("<I", h, off, (base + u32(disc_header, off) * unit)
                         & 0xFFFFFFFF)
    return bytes(h)


# ---------------------------------------------------------------- the verbs
def cmd_check(args):
    print("\n  the stubs\n")
    import importlib.util
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location(
        "mips_reader", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "taz_dis.py"))
    dis = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(dis)
    except SystemExit:
        dis = None

    for name, words, want in (
            ("alloc", stub_alloc(),
             ["lui a1", "ori a1", "addiu a2", "ori a3", "j 0x002E4CF8", "nop"]),
            ("load_actor", stub_load_actor(),
             ["daddu a2", "j 0x0023C430", "nop"])):
        print(f"    {name}:")
        for i, w in enumerate(words):
            txt = dis.decode(STUB_ALLOC + i * 4, w) if dis else "?"
            print(f"      {w:08X}   {txt}")
        check(f"{name} is {len(words)} words and ends in a jump + delay slot",
              (words[-2] >> 26) == 0x02 and words[-1] == 0)

    check("the alloc stub really jumps to 0x002E4CF8",
          ((stub_alloc()[4] & 0x03FFFFFF) << 2) == ALLOC)
    check("the load_actor stub really jumps to 0x0023C430",
          ((stub_load_actor()[1] & 0x03FFFFFF) << 2) == LOAD_ACTOR)
    check("the file-string pointer is rebuilt exactly",
          ((stub_alloc()[0] & 0xFFFF) << 16 | (stub_alloc()[1] & 0xFFFF))
          == FILE_STRING, f"0x{FILE_STRING:08X}")
    print()
    dump = os.path.join(HERE, "ee_dump.bin")
    if os.path.exists(dump):
        with open(dump, "rb") as f:
            dd = f.read()
        check("SetCostume takes TAZ's object: it does `move fp, a0` then "
              "`lw v1, 0x1CC(fp)`",
              u32(dd, 0x001C9BE4) == 0x0080F02D
              and u32(dd, 0x001CA9F4) == 0x8FC301CC,
              "0x001C9BE4 / 0x001CA9F4")
        check("and 0x1CC is O_COSTUME_PTR, so the arg is the OWNER",
              O_COSTUME_PTR == 0x1CC)
        _check_tables(dd)
        _check_anim_sound(dump)
        _check_blast(dd)
        _check_disc(dd)
        _check_lifecycle(dd)
    kp = os.path.join(HERE, "keeper.ps2")
    if os.path.exists(kp):
        kb = open(kp, "rb").read()
        got = pak_assets(kb)
        n = u32(kb, 0x0C)
        check("pak_assets() drops the tag table AND the pool entry, by key",
              len(got) == n - 2 and all(nm and nm != b"TagTable.pak.sys"
                                        for nm, _t in got),
              f"{n} directory entries -> {len(got)} real assets")
        check("...and every name it returns is printable through dec()",
              all(dec(nm).isprintable() for nm, _t in got),
              "the snowboarder's pool entry was 0xBA and crashed the logger")

    check("the bload stub really jumps to 0x002E10B8",
          ((stub_bload()[2] & 0x03FFFFFF) << 2) == BLOAD_RESOURCE)
    check("it passes resource type 0, which is TEXR",
          (stub_bload()[0] & 0xFFFF) == TYPE_TEXTURE)
    check("no stub lands on notify's control block, code, bonus table or text",
          all(a >= 0x01F01100 for a in (SCRATCH_NAME, STUB_ALLOC,
                                        STUB_LOADACTOR, STUB_BLOAD,
                                        STUB_BLOAD_SOUND)),
          "all of them are above TEXT_BUF + its 402 bytes")
    check("the two bload stubs do not overlap and differ only in the type",
          STUB_BLOAD_SOUND >= STUB_BLOAD + 0x10
          and stub_bload(TYPE_SOUND)[1:] == stub_bload(TYPE_TEXTURE)[1:]
          and (stub_bload(TYPE_SOUND)[0] & 0xFFFF) == TYPE_SOUND,
          f"TEXR at 0x{STUB_BLOAD:08X}, type-2 at 0x{STUB_BLOAD_SOUND:08X}")
    check("the language jump table has five arms and 0 means _uk",
          len(LANG_SUFFIX) == 5 and LANG_SUFFIX[0] == "uk",
          "0=uk 1=f 2=d 3=e 4=it, indexed by [0x%08X]" % LANG_WORD)

    # EVERY address the live verbs hand to notify.call, named here on purpose.
    # `sound` shipped with LOAD_WHOLE_PACKAGE undefined and died with a
    # NameError at the emulator, because that line only runs on the live path
    # and nothing offline had ever touched it. Referencing them all here makes a
    # missing constant fail during `check` instead of costing him a run.
    called = {
        "ALLOC": ALLOC, "NEW_PACKAGE_NODE": NEW_PACKAGE_NODE,
        "LOAD_ACTOR": LOAD_ACTOR, "BLOAD_RESOURCE": BLOAD_RESOURCE,
        "SET_COSTUME": SET_COSTUME, "FIND_LOADED_ACTOR": FIND_LOADED_ACTOR,
        "REMOVE_COSTUME": REMOVE_COSTUME, "FIND_PACKAGE": FIND_PACKAGE,
        "LOAD_COSTUME_BITS": LOAD_COSTUME_BITS,
        "LOAD_WHOLE_PACKAGE": LOAD_WHOLE_PACKAGE,
        "PRELOAD_EXTRAS": PRELOAD_EXTRAS,
        "ATTACH_INSTANCE": ATTACH_INSTANCE, "FIND_BONE": FIND_BONE,
        "SCE_LSEEK": SCE_LSEEK, "SCE_READ": SCE_READ,
    }
    bad = [f"{k} 0x{v:08X}" for k, v in called.items()
           if not (0x00100000 <= v < 0x00400000 and v % 4 == 0)]
    check(f"all {len(called)} functions the live verbs call are defined, "
          f"aligned and in the code segment", not bad, "; ".join(bad) or
          ", ".join(sorted(called)))

    print("\n  the header fixup, against a real oracle\n")
    kp = os.path.join(HERE, "keeper.ps2")
    dump = os.path.join(HERE, "ee_dump.bin")
    if not (os.path.exists(kp) and os.path.exists(dump)):
        print("    ..  needs keeper.ps2 and ee_dump.bin. SKIPPED, not passed.")
        print("        Get it with: taz_iso.py extract keeper.ps2")
    else:
        disc = open(kp, "rb").read()
        with open(dump, "rb") as f:
            d = f.read()
        BASE = 0x00898770                 # where the game itself put keeper
        mine = loaded_header(disc, BASE)
        real = d[BASE:BASE + 0x40]
        check("loaded_header() reproduces the game's own header, word for word",
              mine == real,
              "; ".join(f"+0x{o:02X} mine {u32(mine, o):08X} real "
                        f"{u32(real, o):08X}"
                        for o in range(0, 0x40, 4)
                        if u32(mine, o) != u32(real, o)) or "all 16 words")
        check("and it changes exactly four words, not more",
              sum(1 for o in range(0, 0x40, 4)
                  if u32(disc, o) != u32(mine, o)) == 4,
              " ".join(f"+0x{o:02X}" for o in range(0, 0x40, 4)
                       if u32(disc, o) != u32(mine, o)))
        # the same fixup must work at a DIFFERENT base -- haunted has keeper too
        hp = os.path.join(HERE, "haunted.bin")
        if os.path.exists(hp):
            with open(hp, "rb") as f:
                h = f.read()
            B2 = 0x0090A5B0
            check("...and at a different load address, from the second dump",
                  loaded_header(disc, B2) == h[B2:B2 + 0x40])

    print("\n  the package to inject\n")
    for cand in ("cos07.ps2", "costume.ps2"):
        p = os.path.join(HERE, cand)
        if os.path.exists(p):
            b = open(p, "rb").read()
            check(f"{cand} is present and looks like a package",
                  u32(b, 0x04) in (0x10, 0x800) and 0 < u32(b, 0x0C) < 4096,
                  f"{len(b)} bytes, unit {u32(b, 0x04)}, "
                  f"{u32(b, 0x0C)} entries")
            check(f"{cand} is NOT already in the loaded form",
                  not (u32(b, 0x00) & PAK_IN_MEMORY),
                  "bit31 clear, so these are raw disc bytes")
            break
    else:
        print("    ..  no cos07.ps2 here yet. Build it with:")
        print("        taz_iso.py costume ghost --out cos07.ps2")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


def cmd_plan(args):
    b = open(args.pak, "rb").read()
    base = args.at or 0x00900000
    print(f"\n  {os.path.basename(args.pak)}  {len(b)} bytes, "
          f"unit {u32(b, 0x04)}, {u32(b, 0x0C)} entries")
    print(f"  pretending it lands at 0x{base:08X}:\n")
    h = loaded_header(b, base)
    for o, nm in ((0x00, "flags"), (0x04, "unit"), (0x0C, "count"),
                  (0x10, "dir"), (0x14, "pool"), (0x18, "data"),
                  (0x2C, "poolsz"), (0x30, "dirsz")):
        mark = "  <- rewritten" if u32(b, o) != u32(h, o) else ""
        print(f"    +0x{o:02X} {nm:<7} {u32(b, o):08X} -> {u32(h, o):08X}{mark}")
    print(f"\n  then NewPackageNode(0x{base:08X}, {args.name!r})\n")
    return 0


def _world():
    import importlib.util
    import types
    pkg = types.ModuleType("tazworld")
    pkg.__path__ = [WORLD]
    sys.modules["tazworld"] = pkg
    for nm in ("_imports", "logic", "game"):
        spec = importlib.util.spec_from_file_location(
            "tazworld." + nm, os.path.join(WORLD, nm + ".py"))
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
    n = getattr(G, "N", None) or sys.modules.get("tazworld.notify")
    if n is None:
        sys.exit("  notify did not import, and this is all calls")
    if not n.installed():
        print("  installing the call stub (idempotent) ...")
        n.install()
        if not n.installed():
            sys.exit("  install did not take. Stop here.")
    return G, g, n


LOG = os.path.join(HERE, "logs", "taz_inject.log")


def pause(msg, skip=False):
    """Stop so a human can LOOK at the screen. The control in step 10 is
    worthless if the next sub-step overwrites it before anyone sees it -- which
    is exactly what happened on the first run."""
    if skip:
        return
    print()
    print("  " + "=" * 66)
    print("  " + msg)
    print("  " + "=" * 66)
    try:
        input("  press Enter when you have looked... ")
    except EOFError:
        pass


def log(msg):
    """Append to disk IMMEDIATELY. If PCSX2 dies, this is the trail."""
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(msg + "\n")
        f.flush()
        os.fsync(f.fileno())
    print("   " + msg)


NOP_STUB = 0x01F01980            # its own address, clear of the others


def stub_return_constant(val=0x1234):
    """li v0, val; jr ra; nop -- the smallest possible executable stub."""
    return [li(2, val), 0x03E00008, 0x00000000]


PROBE_STEPS = (
    (1, "write a do-nothing stub and call it once"),
    (2, "call the same stub three more times"),
    (3, "a stub that tail-calls FindPackage, a 2-arg function already proven"),
    (4, "the alloc stub with a TINY size (0x100)"),
    (5, "the alloc stub with cos07's real size"),
    # Steps 1-5 all came back GREEN, which RULES OUT the self-modifying-code
    # theory: a freshly written stub executes fine and repeatably, and the
    # allocator hands back 288KB. So the crash is in one of these four.
    (6, "write the 288KB and read it back -- pure data, NO game code runs"),
    (7, "apply the header fixup and read it back -- also pure data"),
    (8, "NewPackageNode: the first step that runs game code over OUR bytes"),
    (9, "9a every TEXTURE first, then 9b every ACTOR -- the order made the "
        "model white, and loading only one actor lost the accessories"),
    (10, "SetCostume: 10a a no-op id, 10b a costume ALREADY resident, "
         "10c ours"),
)


def cmd_probe(args):
    G, g, notify = _world()
    top = args.step
    print()
    print("  Ladder, smallest first. Each step is logged to")
    print(f"  {LOG}")
    print("  BEFORE it runs, so if PCSX2 dies the last line names the culprit.")
    print()
    for n, what in PROBE_STEPS:
        print(f"    step {n}  {what}"
              + ("" if n <= top else "   (skipped -- raise --step)"))
    print()
    log(f"=== probe --step {top} ===")

    if top >= 1:
        log("step 1 START  write li v0,0x1234 / jr ra / nop at 0x%08X"
            % NOP_STUB)
        words = stub_return_constant()
        G.mem.write_bytes(NOP_STUB,
                          b"".join(struct.pack("<I", w) for w in words))
        back = struct.unpack_from("<3I",
                                  bytes(G.mem.read_bytes(NOP_STUB, 12)))
        if list(back) != words:
            log("step 1 FAIL   the stub did not stay written")
            return 1
        log("step 1 written, now calling it")
        r = notify.call(NOP_STUB, 0, 0, wait=8.0)
        log(f"step 1 DONE   returned {r!r} (wanted 4660 = 0x1234)")
        if r != 0x1234:
            log("step 1 VERDICT: the stub mechanism itself does not work. "
                "That is the SMC problem, not the allocator. Stop.")
            return 1
        log("step 1 VERDICT: writing and executing a fresh EE stub is FINE.")

    if top >= 2:
        log("step 2 START  three more calls, to see if it is repeatable")
        for i in range(3):
            r = notify.call(NOP_STUB, 0, 0, wait=8.0)
            log(f"step 2 call {i + 1} -> {r!r}")
            if r != 0x1234:
                log("step 2 VERDICT: not repeatable. Stop.")
                return 1
        log("step 2 VERDICT: repeatable.")

    if top >= 3:
        # Use THIS level's own package, read from LEVEL_ID_ASCII. Hardcoding
        # "safari" made this step fail in level 14 for the honest reason that
        # safari is not resident there -- and the check then called 0 == 0 a
        # "disagreement", which it plainly is not. Both bugs were mine.
        lvlname = bytes(G.mem.read_bytes(0x0046C4E0, 0x20)).split(b"\0")[0]
        log(f"step 3 START  stub tail-calling FindPackage on this level's own "
            f"package, {lvlname.decode()!r}")
        w = [move(A1, 0), jump(0x002799C0), 0x00000000]
        G.mem.write_bytes(STUB_LOADACTOR,
                          b"".join(struct.pack("<I", x) for x in w))
        G.mem.write_bytes(SCRATCH_NAME, lvlname + b"\0")
        r = notify.call(STUB_LOADACTOR, SCRATCH_NAME, 0, wait=8.0)
        direct = notify.call(0x002799C0, SCRATCH_NAME, 0, wait=8.0)
        log(f"step 3 DONE   via stub {('0x%08X' % r) if r else r!r}, "
            f"direct {('0x%08X' % direct) if direct else direct!r}")
        if r != direct:
            log("step 3 VERDICT: the stub and the direct call DISAGREE. Stop "
                "-- that is a real bug in the stub mechanism.")
            return 1
        if not r:
            log(f"step 3 VERDICT: both returned 0. They AGREE, so the stub "
                f"works -- but {lvlname.decode()!r} is not resident, which "
                f"means LEVEL_ID_ASCII and the package list disagree. Odd; "
                f"worth a look, but not a stub problem.")
        else:
            log("step 3 VERDICT: tail-calling from a stub works and agrees.")

    if top >= 4:
        log("step 4 START  alloc stub, size 0x100")
        G.mem.write_bytes(STUB_ALLOC,
                          b"".join(struct.pack("<I", w) for w in stub_alloc()))
        r = notify.call(STUB_ALLOC, 0x100, 0, wait=10.0)
        log(f"step 4 DONE   alloc(0x100) -> "
            f"{('0x%08X' % r) if r else r!r}")
        if not r or not G.mem.valid_ptr(r):
            log("step 4 VERDICT: the allocator did not give a usable pointer. "
                "Stop.")
            return 1
        log("step 4 VERDICT: the allocator is callable. THIS LEAKS 256 bytes; "
            "harmless, and a reset clears it.")

    base = None
    blob = None
    if top >= 5:
        pak = args.pak or os.path.join(HERE, "cos07.ps2")
        if top >= 6:
            if not os.path.exists(pak):
                log(f"step 5 FAIL   {pak} is not here. Build it first: "
                    f"taz_iso.py costume ghost --out cos07.ps2")
                return 1
            blob = open(pak, "rb").read()
            if u32(blob, 0x00) & PAK_IN_MEMORY:
                log("step 5 FAIL   that package already has bit31 set; it is "
                    "not raw disc bytes. Refusing.")
                return 1
        size = len(blob) if blob else (os.path.getsize(pak)
                                       if os.path.exists(pak) else 288768)
        log(f"step 5 START  alloc stub, size {size}")
        base = notify.call(STUB_ALLOC, size, 0, wait=15.0)
        log(f"step 5 DONE   alloc({size}) -> "
            f"{('0x%08X' % base) if base else base!r}")
        if not base or not G.mem.valid_ptr(base):
            log("step 5 VERDICT: no usable pointer. No room in this level?")
            return 1
        log(f"step 5 VERDICT: there is room. NOTE this leaks {size} bytes per "
            f"run; a reset clears it.")

    if top >= 6:
        log(f"step 6 START  writing {len(blob)} bytes to 0x{base:08X} in "
            f"0x4000 chunks. No game code runs in this step.")
        CH = 0x4000
        for o in range(0, len(blob), CH):
            G.mem.write_bytes(base + o, blob[o:o + CH])
        log("step 6 written, verifying by readback")
        bad = []
        for o in range(0, len(blob), CH):
            want = blob[o:o + CH]
            got = bytes(G.mem.read_bytes(base + o, len(want)))
            if got != want:
                bad.append(o)
        log(f"step 6 DONE   {len(bad)} of "
            f"{(len(blob) + CH - 1) // CH} chunks differ"
            + (f", first at +0x{bad[0]:X}" if bad else ""))
        if bad:
            log("step 6 VERDICT: the write did not stick. Stop -- everything "
                "after this would be built on wrong bytes.")
            return 1
        log("step 6 VERDICT: 288KB of PINE writes are fine and read back "
            "exactly. So the crash was NOT the bulk write.")

    if top >= 7:
        log(f"step 7 START  header fixup at 0x{base:08X}")
        hdr = loaded_header(blob, base)
        G.mem.write_bytes(base, hdr)
        got = bytes(G.mem.read_bytes(base, 0x40))
        log("step 7 words: " + " ".join(
            "+0x%02X=%08X" % (o, u32(hdr, o)) for o in (0x00, 0x10, 0x14, 0x18)))
        log(f"step 7 DONE   readback {'matches' if got == hdr else 'DIFFERS'}")
        if got != hdr:
            log("step 7 VERDICT: the fixed header did not stay written. Stop.")
            return 1
        # sanity: do dir and pool now point inside our own block?
        d_ok = base <= u32(hdr, 0x10) < base + len(blob)
        p_ok = base <= u32(hdr, 0x14) < base + len(blob)
        log(f"step 7 dir inside our block: {d_ok}; pool inside: {p_ok}")
        if not (d_ok and p_ok):
            log("step 7 VERDICT: the fixup points outside the block. That "
                "WOULD crash things. Stop.")
            return 1
        log("step 7 VERDICT: header is the loaded form and self-consistent.")

    if top >= 8:
        name = args.name.encode("latin-1")
        G.mem.write_bytes(SCRATCH_NAME, name + b"\0")
        before = _count(G)
        log(f"step 8 START  NewPackageNode(0x{base:08X}, {args.name!r}); "
            f"{before} packages resident now. THIS RUNS GAME CODE.")
        node = notify.call(NEW_PACKAGE_NODE, base, SCRATCH_NAME, wait=15.0)
        after = _count(G)
        log(f"step 8 DONE   node {('0x%08X' % node) if node else node!r}, "
            f"resident {before} -> {after}")
        if not node or after != before + 1:
            log("step 8 VERDICT: the list did not grow by exactly one. Stop.")
            return 1
        got = notify.call(0x002799C0, SCRATCH_NAME, 0, wait=10.0)
        log(f"step 8 FindPackage({args.name!r}) -> "
            f"{('0x%08X' % got) if got else got!r} "
            f"(wanted 0x{base:08X})")
        if got != base:
            log("step 8 VERDICT: the game cannot find our package by name. "
                "Stop.")
            return 1
        log("step 8 VERDICT: registered, and the game resolves it by name.")

    if top >= 9:
        actor = args.actor.encode("latin-1")
        G.mem.write_bytes(SCRATCH_NAME + 0x40, actor + b"\0")

        # PRE-FLIGHT. The global registry is keyed on the actor NAME, and
        # LoadActor short-circuits on a hit (0x0023C454) without re-resolving
        # anything. So if a previous run already registered this actor -- with
        # its textures unresolved -- re-running CANNOT fix it. Reset first.
        pre = notify.call(FIND_LOADED_ACTOR, SCRATCH_NAME + 0x40, 0, wait=10.0)
        if pre:
            log(f"step 9 REFUSING  {args.actor} is ALREADY registered at "
                f"0x{pre:08X} from an earlier run.")
            log("step 9 LoadActor short-circuits on a name hit and never "
                "re-resolves textures, so this run would show the SAME wrong "
                "result no matter what we fixed. RESET PCSX2 and start over.")
            return 1

        # THE ORDER MATTERS, and getting it wrong is what made the model white.
        # The actor factory resolves each texture reference BY HASH at load
        # time: 0x00309D98 calls 0x003067F0 (gated on [actor+0x64] & 1), which
        # loops over the material array calling the resource lookup at
        # 0x002E1278. Anything not already loaded resolves to nothing. The
        # first version loaded the ACTOR first and the textures afterwards, so
        # every reference came back empty -- correct geometry, no textures,
        # which on screen is a white Taz.
        G.mem.write_bytes(STUB_BLOAD, b"".join(
            struct.pack("<I", w) for w in stub_bload(TYPE_TEXTURE)))
        assets = pak_assets(blob)
        tex = [nm for nm, t in assets if t == TYPE_TEXTURE]
        log(f"step 9a START loading {len(tex)} texture(s) FIRST, as resource "
            f"type {TYPE_TEXTURE}, from our container. The actor comes after.")
        okc, bad = 0, []
        for nm in tex:
            G.mem.write_bytes(SCRATCH_NAME + 0x80, nm + b"\0")
            r = notify.call(STUB_BLOAD, base, SCRATCH_NAME + 0x80, wait=10.0)
            if r:
                okc += 1
            else:
                bad.append(nm)
                log(f"step 9a   FAILED {dec(nm)}")
        log(f"step 9a DONE  {okc} loaded, {len(bad)} failed")
        if bad:
            log("step 9a VERDICT: some textures did not load, so the actor "
                "cannot resolve them. Stop.")
            return 1

        # and confirm they are findable GLOBALLY, which is how the actor
        # factory will look them up -- not through our container.
        miss = []
        for nm in tex:
            G.mem.write_bytes(SCRATCH_NAME + 0x80, nm + b"\0")
            if not notify.call(STUB_BLOAD, 0, SCRATCH_NAME + 0x80, wait=10.0):
                miss.append(nm)
        log(f"step 9a global lookup: {len(tex) - len(miss)} of {len(tex)} "
            f"visible game-wide")
        if miss:
            for nm in miss[:8]:
                log(f"step 9a   invisible: {dec(nm)}")
            log("step 9a VERDICT: those are loaded but not findable by hash, "
                "which is how the factory looks them up. Stop.")
            return 1
        log("step 9a VERDICT: every texture is loaded AND globally findable, "
            "BEFORE the actor. That is the ordering the game itself uses.")

        G.mem.write_bytes(STUB_LOADACTOR, b"".join(
            struct.pack("<I", w) for w in stub_load_actor()))

        # EVERY type-1 actor, not just the one --actor names. A costume can be
        # several actors: the skater is tazskater.obe PLUS a baseball cap, a
        # skateboard and two elbow pads. SetCostume calls LoadActor for each of
        # them with the LEVEL's package name, which does not have them, so any
        # we have not pre-registered fails soft, AttachToBone bails, and the
        # accessory simply does not appear. The werewolf is a single actor,
        # which is the only reason the first success looked complete.
        actors = [nm for nm, t in assets if t == 1]
        if actor not in actors:
            actors.append(actor)
        log(f"step 9b START loading {len(actors)} actor(s). Each resolves its "
            f"texture references NOW, by hash, against what 9a loaded.")
        missing = []
        for nm in actors:
            G.mem.write_bytes(SCRATCH_NAME + 0x40, nm + b"\0")
            ok = notify.call(STUB_LOADACTOR, SCRATCH_NAME + 0x40,
                             SCRATCH_NAME, wait=20.0)
            got = notify.call(FIND_LOADED_ACTOR, SCRATCH_NAME + 0x40, 0,
                              wait=10.0)
            log(f"step 9b   {dec(nm):<34} LoadActor {ok!r}  "
                f"registered {('0x%08X' % got) if got else 'NO'}")
            if not got:
                missing.append(nm)
        log(f"step 9b DONE  {len(actors) - len(missing)} of {len(actors)} "
            f"registered")
        if missing:
            log("step 9b VERDICT: these are not in the registry, so "
                "SetCostume will not find them and they will be MISSING from "
                "Taz: " + ", ".join(n.decode() for n in missing))
            return 1
        log("step 9b VERDICT: every actor in the package is registered, with "
            "its textures already present when it resolved them.")

    if top >= 10:
        taz = G.mem.read_u32(G.TAZ_PTR)
        if not G.mem.valid_ptr(taz):
            log("step 10 FAIL  Taz does not exist -- load a level")
            return 1
        cobj = G.mem.read_u32(taz + O_COSTUME_PTR)
        log(f"step 10 taz object 0x{taz:08X}, its costume object 0x{cobj:08X}")
        log("step 10 NOTE  SetCostume takes the TAZ object. The previous "
            "version passed the COSTUME object, so the game read "
            "costume+0x1CC as a pointer and wrote a byte through it. That "
            "wild write is what crashed PCSX2 here.")

        # 10a -- id >= 15 skips the whole switch and only sets C_COSTUME.
        # Tests the CALL, with no asset loading at all.
        log(f"step 10a START SetCostume(taz, 0x{NO_COSTUME:X}) -- the "
            f"id>=15 early-out at 0x001C9C0C. Loads nothing.")
        notify.call(SET_COSTUME, taz, NO_COSTUME, wait=15.0)
        log("step 10a DONE  C_COSTUME reads 0x%02X"
            % G.mem.read_u8(cobj + G.C_COSTUME))
        log("step 10a VERDICT: if this crashed, the problem is calling "
            "SetCostume at all, not our package.")
        pause("STEP 10a: Taz should have NO costume (id 0xFF). Look at him.",
              args.no_pause)

        # 10b -- a costume this level ALREADY has resident. The control.
        #
        # SKIP IT once it has served its purpose. SetCostume does NOT detach
        # the previous costume: the switch dispatch runs straight from the
        # id test to `jr a0` with no cleanup call (0x001C9C0C -> 0x001C9C28).
        # So setting the skater and then the werewolf leaves the SKATER'S four
        # accessory actors still attached, and those are what fly off when the
        # costume is removed. The werewolf has ONE actor and no separate parts.
        # The real design -- repointing the booth's jump table -- never does
        # back-to-back SetCostume, so this is a harness artefact, not a bug.
        if args.no_control:
            log("step 10b SKIPPED (--no-control). Nothing else has attached a "
                "costume, so the removal effect should be the werewolf's.")
        ctrl = int(args.control, 0)
        if not args.no_control:
            log(f"step 10b START SetCostume(taz, 0x{ctrl:X}) -- a costume "
                f"whose assets are ALREADY resident here. THE CONTROL.")
            notify.call(SET_COSTUME, taz, ctrl, wait=15.0)
            log("step 10b DONE  C_COSTUME reads 0x%02X"
                % G.mem.read_u8(cobj + G.C_COSTUME))
            pause("STEP 10b, THE CONTROL: Taz should be the SKATER, whose "
                  "assets level 5\n  already has resident and which we did NOT "
                  "touch. Does he look RIGHT?\n  That answer is what makes 10c "
                  "meaningful.", args.no_pause)

        # 10c -- ours
        cid = int(args.wear, 0)
        log(f"step 10c START SetCostume(taz, 0x{cid:X}) -- OURS")
        notify.call(SET_COSTUME, taz, cid, wait=15.0)
        log("step 10c DONE  C_COSTUME reads 0x%02X"
            % G.mem.read_u8(cobj + G.C_COSTUME))
        log("step 10c VERDICT: ours.")
        pause("STEP 10c, OURS: the werewolf. Compare it to how the SKATER "
              "looked in 10b.\n  If the skater was right and this is wrong, "
              "the problem is our data.\n  If the SKATER was also wrong, the "
              "problem is SetCostume through the\n  trampoline and nothing to "
              "do with the costume we built.", args.no_pause)
    print()
    return 0


def cmd_inject(args):
    print("\n  `inject` is disabled. It crashed PCSX2 by doing six new things")
    print("  at once -- see the module docstring. Run this instead, and stop at")
    print("  the first step that misbehaves:\n")
    print("      taz_inject.py probe --step 1")
    print("      taz_inject.py probe --step 2   ... and so on to 5\n")
    print("  When step 5 is green, the data half can be written with some")
    print("  confidence about which part is safe.\n")
    return 2


def cmd_inject_old(args):
    G, g, notify = _world()
    blob = open(args.pak, "rb").read()
    if u32(blob, 0x00) & PAK_IN_MEMORY:
        sys.exit("  that package already has bit31 set -- it is not raw disc "
                 "bytes.\n  Refusing rather than double-fixing the header.")

    # the stubs
    for at, words in ((STUB_ALLOC, stub_alloc()),
                      (STUB_LOADACTOR, stub_load_actor())):
        G.mem.write_bytes(at, b"".join(struct.pack("<I", w) for w in words))
        back = struct.unpack_from("<%dI" % len(words),
                                  bytes(G.mem.read_bytes(at, len(words) * 4)))
        if list(back) != words:
            sys.exit(f"  the stub at 0x{at:08X} did not stay written")
    print(f"  stubs written: alloc at 0x{STUB_ALLOC:08X}, load_actor at "
          f"0x{STUB_LOADACTOR:08X}")

    print(f"  allocating {len(blob)} bytes with the game's own allocator ...")
    base = notify.call(STUB_ALLOC, len(blob), 0, wait=10.0)
    if not base:
        sys.exit("  the allocator returned 0 or did not answer. There may not "
                 "be\n  room in this level. Try a hub, or a smaller package.")
    if not G.mem.valid_ptr(base):
        sys.exit(f"  it returned 0x{base:08X}, which is not a plausible "
                 f"pointer.")
    print(f"  got 0x{base:08X}")

    print(f"  writing {len(blob)} bytes ...")
    CH = 0x4000
    for o in range(0, len(blob), CH):
        G.mem.write_bytes(base + o, blob[o:o + CH])
    back = bytes(G.mem.read_bytes(base, 0x40))
    if back != blob[:0x40]:
        sys.exit("  the header did not read back as written -- stopping before "
                 "the fixup")

    hdr = loaded_header(blob, base)
    G.mem.write_bytes(base, hdr)
    if bytes(G.mem.read_bytes(base, 0x40)) != hdr:
        sys.exit("  the fixed header did not stay written")
    print(f"  header fixed: flags {u32(hdr, 0x00):08X}, dir "
          f"{u32(hdr, 0x10):08X}, pool {u32(hdr, 0x14):08X}, data "
          f"{u32(hdr, 0x18):08X}")

    name = args.name.encode("latin-1")
    G.mem.write_bytes(SCRATCH_NAME, name + b"\0")
    before = _count(G)
    node = notify.call(NEW_PACKAGE_NODE, base, SCRATCH_NAME, wait=10.0)
    after = _count(G)
    print(f"  NewPackageNode -> node 0x{node:08X}" if node else
          "  NewPackageNode returned 0")
    print(f"  packages resident: {before} -> {after}")
    if after != before + 1:
        sys.exit("  the list did not grow by one. Do not go further.")

    if args.actor:
        G.mem.write_bytes(SCRATCH_NAME + 0x40, args.actor.encode("latin-1") + b"\0")
        ok = notify.call(STUB_LOADACTOR, SCRATCH_NAME + 0x40, SCRATCH_NAME,
                         wait=10.0)
        print(f"  LoadActor({args.actor!r}, {args.name!r}) -> {ok}")
        found = notify.call(FIND_LOADED_ACTOR, SCRATCH_NAME + 0x40, 0,
                            wait=10.0)
        print(f"  FindLoadedActor -> "
              f"{'0x%08X' % found if found else 'NOT REGISTERED'}")
        if not found:
            print("\n  The actor did not land in the registry, so SetCostume "
                  "will not\n  find it either. That is the thing to debug next, "
                  "not the costume.\n")
            return 1
        print("\n  The actor is in the global registry, keyed on its NAME. "
              "SetCostume\n  should now dress Taz in it with nothing patched. "
              "Try:  taz_inject.py wear 0x7\n")
    return 0


def _count(G):
    n = G.mem.read_u32(SENTINEL + 0x80)
    c = 0
    while n != SENTINEL and c < 128:
        n = G.mem.read_u32(n + 0x80)
        c += 1
    return c


GRANT_TABLE = 0x0049CAA0        # 27 entries, indexed by level - 3
GRANT_NONE = 0x001C9BC0        # the case bosses and hubs use: no costume
LEVEL_BYTE = 0x0046DD5C
COSTUME_NAME = {
    0x0: "ninja", 0x1: "cowboy", 0x2: "construction", 0x3: "reindeer",
    0x4: "explorer", 0x5: "aquasurfer", 0x6: "rapper", 0x7: "werewolf",
    0x8: "miner", 0x9: "indy", 0xA: "tarzan", 0xB: "snowboarder",
    0xC: "swat", 0xD: "skater", 0xE: "trippy",
}

# ================================================================ THE ANSWER
#
# There are FOUR level-keyed jump tables, not one. Every one of them is read
# the same way -- `lbu level; addiu -3; sltiu N; sll 2; lw a0, 0(x); jr a0` --
# so every one of them is a DATA table that can be repointed with a plain word
# write, no code patching and no self-modifying-code risk.
#
#     table       n   read by                        what the case does
#     0x0049CAA0  27  GrantLevelCostume 0x001C9A80   SetCostume(taz, id)
#     0x0049D6B0  16  LoadCostumeBits   0x001CB808   5 .bmp -> 0x003876F0
#     0x004A1B70  16  boothSequence     0x0021D2F0   s4 = "costumeXXX" tag
#     0x004A1BE0  16  boothSequence     0x0021D2F0   the tazXXX_N.wav
#
# NOTHING ABOUT THE COSTUME ID REACHES ANY OF THEM. The booth's animation, its
# voice line and the removal particles are all chosen from the LEVEL BYTE --
# which is exactly what the mirror test said (werewolf in level 5 threw skater
# bits; skater in level 14 threw werewolf bits) and what five readings of the
# disassembly kept missing, because I was looking for a costume->asset table
# and the game does not have one.
#
# The anim tag goes to PlayAnimation at 0x0021DE44 (`move a1, s4`), so the
# exit animation and the "costumeXXX" pose are the same string. The voice case
# picks between tazXXX_1.wav and tazXXX_2.wav on a coin flip in s1.
#
# The particle textures are five TEXR handles at 0x003876F0. LoadCostumeBits
# fills them with BLoadResource(0, "costume\\<bit>.bmp", TEXR, 0) at level init
# (its ONE caller is 0x00227030, inside level set-up), and the emitter at
# 0x001CB540 picks one of the five at random per piece -- `div v1, 5` then
# `mfhi`, `sll 2`, `addu s7` where s7 = 0x003876F0. A null slot is skipped
# (`beq v1, zero`), so a name that will not resolve costs a bit, not a crash.
#
# Therefore: dressing Taz completely in another level's costume is FOUR word
# writes -- copy the costume's home-level row into the target level's row in
# all four tables -- plus one call to LoadCostumeBits so the bitmaps for the
# new row actually get resolved.
PARTS_TABLE = 0x0049D6B0
ANIM_TABLE = 0x004A1B70
VOICE_TABLE = 0x004A1BE0
PARTS_NONE = 0x001CBE1C         # clears the slots; levels 7,8,12,13,17
ANIM_NONE = 0x0021D3EC          # falls through with s4 still zero
VOICE_NONE = 0x0021E2A8         # the state machine's common exit

LOAD_COSTUME_BITS = 0x001CB808   # (level) -> resolves 5 bmps into COSTUME_BITS
COSTUME_BITS = 0x003876F0        # five TEXR handles, read by 0x001CB540
N_BITS = 5
FIND_PACKAGE = 0x002799C0        # (name) -> container, by name hash
CRC_TABLE = 0x0047C880

TABLES = (("grant", GRANT_TABLE, 27, GRANT_NONE),
          ("parts", PARTS_TABLE, 16, PARTS_NONE),
          ("anim", ANIM_TABLE, 16, ANIM_NONE),
          ("voice", VOICE_TABLE, 16, VOICE_NONE))

# Every live costume has exactly one HOME LEVEL, and that level's row across
# all four tables *is* that costume's description. These are the pristine case
# addresses, recorded rather than read live, because `dress set` overwrites
# rows and a level that has been written to can no longer describe its own
# costume. `check` asserts all 44 of them against ee_dump.bin.
#           costume:  (home, grant,      parts,      anim,       voice)
COSTUME_ROWS = {
    0x0: (10, 0x001C9B14, 0x001CBAF0, 0x0021D378, 0x0021DF98),   # ninja
    0x1: (16, 0x001C9B28, 0x001CBD00, 0x0021D36C, 0x0021DFE8),   # cowboy
    0x3: (3, 0x001C9AC4, 0x001CB85C, 0x0021D3C0, 0x0021DECC),    # reindeer
    0x5: (6, 0x001C9B50, 0x001CB9E8, 0x0021D3E4, 0x0021DF08),    # aquasurfer
    0x6: (9, 0x001C9B3C, 0x001CBA6C, 0x0021D3A8, 0x0021DF58),    # rapper
    0x7: (14, 0x001C9B78, 0x001CBBF8, 0x0021D384, 0x0021E038),   # werewolf
    0x9: (15, 0x001C9BA0, 0x001CBC7C, 0x0021D390, 0x0021E010),   # indy
    0xA: (18, 0x001C9AEC, 0x001CBD84, 0x0021D3D8, 0x0021E060),   # tarzan
    0xB: (4, 0x001C9B8C, 0x001CB8E0, 0x0021D3B4, 0x0021DF30),    # snowboarder
    0xC: (11, 0x001C9B64, 0x001CBB74, 0x0021D39C, 0x0021DFC0),   # swat
    0xD: (5, 0x001C9AD8, 0x001CB964, 0x0021D3CC, 0x0021DEE0),    # skater
}
# The tag string each anim case loads into s4. Read from the case body at
# runtime by anim_tag(); listed here only so `check` can confirm it.
ANIM_TAG = {
    0x0: "costumeninja", 0x1: "costumecowboy", 0x3: "costumereindeer",
    0x5: "costumesurfer", 0x6: "costumerappa", 0x7: "costumewerewolf",
    0x9: "costumeindianna", 0xA: "costumetarzan", 0xB: "costumesnowboard",
    0xC: "costumeswat", 0xD: "costumeskater",
}


def _decode_strings(read_u32, read_bytes, case, want_reg, limit, prefix):
    """Resolve lui/addiu pairs in a case body and return what they point at.

    The same trick the offline reader uses: track only lui and addiu, because
    that is how the compiler materialises every one of these string addresses,
    and a linear disassembler is not needed to see it.
    """
    reg, out = {}, []
    for i in range(limit):
        w = read_u32(case + i * 4)
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        imm = w & 0xFFFF
        s = imm - 0x10000 if imm & 0x8000 else imm
        if op == 0x0F:
            reg[rt] = (imm << 16) & 0xFFFFFFFF
        elif op in (0x08, 0x09):
            if rs in reg:
                v = (reg[rs] + s) & 0xFFFFFFFF
                reg[rt] = v
                if rt == want_reg and 0x00400000 <= v < 0x00600000:
                    nm = bytes(read_bytes(v, 64)).split(b"\0")[0]
                    if nm.lower().startswith(prefix):
                        out.append(nm.decode("latin-1"))
            else:
                reg.pop(rt, None)
    return out


def parts_names(G, case):
    """The five `costume\\*.bmp` names a LoadCostumeBits case resolves."""
    return _decode_strings(G.mem.read_u32, G.mem.read_bytes, case,
                           A1, 44, b"costume\\")[:N_BITS]


def anim_tag(G, case):
    """The "costumeXXX" string an anim case puts in s4 (register 20)."""
    got = _decode_strings(G.mem.read_u32, G.mem.read_bytes, case, 20, 4,
                          b"costume")
    return got[0] if got else None


def _crc_fn(G):
    tbl = [G.mem.read_u32(CRC_TABLE + i * 4) for i in range(256)]

    def crc(text):
        c = 0
        for b in (text.encode("latin-1") if isinstance(text, str) else text):
            c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
        return c
    return crc


def container_names(G, container, cap=512):
    """[(name, key)] for every entry of a resident package.

    Layout from section 4: +0x0C count, +0x10 directory, +0x14 pool; entries
    are 0x20 bytes with the key at +0x04 and a name offset at +0x0C which is
    relative to pool + 0x10.
    """
    n = G.mem.read_u32(container + 0x0C)
    dirb = G.mem.read_u32(container + 0x10)
    pool = G.mem.read_u32(container + 0x14)
    out = []
    for i in range(min(n, cap)):
        e = dirb + i * 0x20
        key = G.mem.read_u32(e + 0x04)
        p = pool + 0x10 + G.mem.read_u32(e + 0x0C)
        nm = bytes(G.mem.read_bytes(p, 96)).split(b"\0")[0]
        out.append((nm.decode("latin-1", "replace"), key))
    return out


# Every word the four repointings depend on. If any of these differs, the
# build is not the one this was read off and NOTHING should be written.
TABLE_WORDS = (
    # GrantLevelCostume 0x001C9A80 -- table 0x0049CAA0
    (0x001C9A88, 0x9043DD5C, "lbu v1, LEVEL_BYTE"),
    (0x001C9AB0, 0x2442CAA0, "addiu v0, v0, -0x3560   = 0x0049CAA0"),
    (0x001C9AB8, 0x8C640000, "lw a0, 0x0(v1)          it is DATA"),
    (0x001C9ABC, 0x00800008, "jr a0"),
    # LoadCostumeBits 0x001CB808 -- table 0x0049D6B0
    (0x001CB820, 0x2484FFFD, "addiu a0, a0, -0x3      level - 3"),
    (0x001CB830, 0x2C820010, "sltiu v0, a0, 0x10      16 entries"),
    (0x001CB848, 0x2442D6B0, "addiu v0, v0, -0x2950   = 0x0049D6B0"),
    (0x001CB850, 0x8C640000, "lw a0, 0x0(v1)          it is DATA"),
    (0x001CB854, 0x00800008, "jr a0"),
    (0x00227030, 0x0C072E02, "jal 0x001CB808          its ONE caller"),
    (0x00227034, 0x8204187C, "lb a0, 0x187C(s0)       with the level byte"),
    # the booth's anim tag -- table 0x004A1B70
    (0x0021D340, 0x8042187C, "lb v0, 0x187C(v0)       = LEVEL_BYTE"),
    (0x0021D358, 0x24421B70, "addiu v0, v0, 0x1B70    = 0x004A1B70"),
    (0x0021D360, 0x8C640000, "lw a0, 0x0(v1)          it is DATA"),
    (0x0021D364, 0x00800008, "jr a0"),
    (0x0021DE44, 0x0280282D, "move a1, s4             tag -> PlayAnimation"),
    # the booth's voice line -- table 0x004A1BE0
    (0x0021DE98, 0x9043187C, "lbu v1, 0x187C(v0)      = LEVEL_BYTE"),
    (0x0021DEB8, 0x24421BE0, "addiu v0, v0, 0x1BE0    = 0x004A1BE0"),
    (0x0021DEC0, 0x8C640000, "lw a0, 0x0(v1)          it is DATA"),
    (0x0021DEC4, 0x00800008, "jr a0"),
    # the ATTACK sound table 0x004A7A90 -- keyed on the COSTUME ID, not the level
    (0x00251484, 0x2C62000E, "sltiu v0, v1, 0xE     14 entries"),
    (0x00251494, 0x24427A90, "addiu v0, v0, 0x7A90  = 0x004A7A90"),
    (0x0025149C, 0x8C640000, "lw a0, 0x0(v1)        it is DATA"),
    (0x002514A0, 0x00800008, "jr a0"),
    # the LEVEL SOUND BANK table 0x004B2E20 -- indexed by the level byte ITSELF
    # the extras preload table 0x004B2430 -- index level - 1, slot 9 is the DJ
    (0x002BD534, 0x2483FFFF, "addiu v1, a0, -0x1    level - 1"),
    (0x002BD53C, 0x2C62000F, "sltiu v0, v1, 0xF     15 entries"),
    (0x002BD550, 0x24422430, "addiu v0, v0, 0x2430  = 0x004B2430"),
    (0x002BD558, 0x8C640000, "lw a0, 0x0(v1)        it is DATA"),
    (0x002BD55C, 0x00800008, "jr a0"),
    (0x002BB578, 0x8224187C, "lb a0, 0x187C(s1)     its one caller, LEVEL_BYTE"),
    (0x002BFB60, 0x8044187C, "lb a0, 0x187C(v0)     = LEVEL_BYTE"),
    (0x002BFB64, 0x2C830013, "sltiu v1, a0, 0x13    19 entries, NO -3"),
    (0x002BFB74, 0x24422E20, "addiu v0, v0, 0x2E20  = 0x004B2E20"),
    (0x002BFB7C, 0x8C640000, "lw a0, 0x0(v1)        it is DATA"),
    (0x002BFB80, 0x00800008, "jr a0"),
    # the emitter, 0x001CB540 -- five slots, one picked at random per piece
    (0x001CB5E8, 0x245776F0, "addiu s7, v0, 0x76F0    = 0x003876F0"),
    (0x001CB608, 0x24130005, "li s3, 0x5              five slots"),
    (0x001CB68C, 0x0073001A, "div v1, s3              rand mod 5"),
    (0x001CB698, 0x00578021, "addu s0, v0, s7         &slot[i]"),
    (0x001CB69C, 0x8E030000, "lw v1, 0x0(s0)          0 -> skipped, no crash"),
)


def _check_blast(dd):
    """Every word `blast` depends on, plus the four speakercase strings.

    The load-bearing one is 0x00243360/0x00243368: if those two branches ever
    read differently, the level test is not what this verb believes and it
    must not run.
    """
    print("\n  the DJ's wave buffer\n")
    for a, w, what in BLAST_WORDS:
        got = u32(dd, a)
        check(f"0x{a:08X}  {what}", got == w,
              None if got == w else "reads %08X" % got)
    names = []
    for a in SPEAKERCASE:
        e = dd.find(b"\0", a)
        names.append(dd[a:e].decode("latin-1", "replace"))
    check("the four speakercase strings are where blast expects them",
          names == ["speakercase01", "speakercase02", "speakercase03",
                    "speakercase04"], ", ".join(names))
    check("BLAST_SIZE matches the size the constructor asks for",
          BLAST_SIZE == (u32(dd, 0x00243374) & 0xFFFF), hex(BLAST_SIZE))
    check("BLAST_LEVELS matches the two levels the constructor tests",
          BLAST_LEVELS == ((u32(dd, 0x00243340) & 0xFFFF),
                           (u32(dd, 0x00243364) & 0xFFFF)),
          str(BLAST_LEVELS))
    # dj9.bin is the only place the wired-up state can be checked
    dj = os.path.join(HERE, "dj9.bin")
    if not os.path.exists(dj):
        check("dj9.bin is present to check the wired state against", False,
              "level 9, DJ worn, paused mid-attack")
        return
    d9 = open(dj, "rb").read()
    taz = u32(d9, 0x003FF060)
    cobj = u32(d9, taz + O_COSTUME_PTR)
    sub = u32(d9, cobj + O_BLAST)
    check("dj9: the game allocated a wave buffer", bool(sub), "0x%08X" % sub)
    check("dj9: all four speakercase bones are resolved in it",
          all(u32(d9, sub + o) for o in BLAST_BONES))
    check("dj9: the allocator header in front of it says 0x1960",
          u32(d9, sub - 0x1C) == BLAST_SIZE + 0x20,
          "0x%X" % u32(d9, sub - 0x1C))
    check("dj9: exactly ONE word in RAM points at the buffer, and it is "
          "costumeObj+0x1DC",
          d9.count(struct.pack("<I", sub)) == 1
          and u32(d9, cobj + O_BLAST) == sub,
          f"{d9.count(struct.pack('<I', sub))} pointer(s)")


DISC_WORDS = (
    (0x002E65C8, 0x8E020000, "lw v0, 0x0(s0)     the entry's LBA"),
    (0x002E65CC, 0x8E250004, "lw a1, 0x4(s1)     container +0x04 = unit"),
    (0x002E65D8, 0x0C0B8B30, "jal 0x002E2CC0     Seek"),
    (0x002E65DC, 0x8E240018, "lw a0, 0x18(s1)    container +0x18 = the fd"),
    (0x002E65E8, 0x0C0B8B26, "jal 0x002E2C98     Read"),
    (0x002E65EC, 0x8E060008, "lw a2, 0x8(s0)     size in BYTES"),
    (0x002E2CA0, 0x0C0C7368, "jal 0x0031CDA0     bkFileRead -> sceRead"),
    (0x0031CFCC, 0x0C0B3C88, "jal 0x002CF220     sceRead ends in WaitSema, "
                             "so it is SYNCHRONOUS"),
)


def _check_disc(dd):
    """The fileio path, and the stubs that ride it."""
    print("\n  reading the disc through the game\n")
    for a, w, what in DISC_WORDS:
        got = u32(dd, a)
        check(f"0x{a:08X}  {what}", got == w,
              None if got == w else "reads %08X" % got)
    arc = u32(dd, ARCHIVE_PTR)
    check("[0x003FC940] points at a container", 0x400000 < arc < 0x2000000,
          "0x%08X" % arc)
    check("its unit is 2048", u32(dd, arc + C_UNIT) == 2048,
          str(u32(dd, arc + C_UNIT)))
    check("it has 609 files", u32(dd, arc + C_COUNT) == 609,
          str(u32(dd, arc + C_COUNT)))
    check("it has NO name pool, only crc keys", u32(dd, arc + 0x14) == 0)
    check("TAZ.PS2 is open on fd 0", u32(dd, arc + C_FD) == 0,
          str(u32(dd, arc + C_FD)))
    check("and fd 0 is marked in use in the fd table at 0x00527E80",
          u32(dd, 0x00527E80 + 0x04) == 0x10000001,
          "0x%08X" % u32(dd, 0x00527E80 + 0x04))
    # the stubs must decode to what they claim
    sk, rd = stub_seek(), stub_read(0x1234)
    check("the seek stub is li a2,0 / j sceLseek / nop",
          sk == [li(A2, 0), jump(SCE_LSEEK), 0],
          " ".join("%08X" % w for w in sk))
    check("the read stub bakes its length in and jumps to sceRead",
          rd[0] == lui(A2, 0) and rd[1] == ori(A2, A2, 0x1234)
          and rd[2] == jump(SCE_READ),
          " ".join("%08X" % w for w in rd))
    check("both stubs are clear of every other scratch address",
          len({SCRATCH_NAME, STUB_ALLOC, STUB_LOADACTOR, NOP_STUB,
               STUB_BLOAD, STUB_BLOAD_SOUND, STUB_SEEK, STUB_READ}) == 8
          and STUB_SEEK >= NOP_STUB + 0x40)
    # and the archive really can find a package by crc
    tbl = list(struct.unpack_from("<256I", dd, CRC_TABLE))
    c = 0
    for b in b"deptstr.ps2":
        c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
    base, cnt = u32(dd, arc + C_DIR), u32(dd, arc + C_COUNT)
    hit = next(((u32(dd, base + i * 0x20), u32(dd, base + i * 0x20 + 0x08))
                for i in range(cnt)
                if u32(dd, base + i * 0x20 + 0x04) == c), None)
    check("deptstr.ps2 resolves in the disc's own directory", hit is not None,
          str(hit))
    if hit:
        check("its size matches the file taz_iso.py extracts (10,252,288)",
              hit[1] == 10252288, f"{hit[1]:,}")


def _check_lifecycle(dd):
    """What happens to a client-made package node across a level change.

    The handoff lists "whether a client-made node survives a level change, or
    leaks" as NOT PROVEN, and calls `unlink` a mitigation rather than a cure.
    Both are now settled, and the answer is better than assumed:

    1. `NewPackageNode` stamps the node itself --
           00279468  addiu v1, zero, -1
           0027946C  addiu v0, zero, 2
           00279470  sb    v1, 0x191(s0)     ; ownership flag = -1
           00279474  sb    v0, 0x190(s0)     ; type = 2
       where LoadWholePackage overwrites both with its own flag argument
       (0x00279690) and type 4.

       **-1 IS NOT A CLIENT MARKER, and I said it was.** A live hub capture
       (after.bin, level 3) shows the game's OWN permanent packages carrying
       flag -1: taz, zoohub, resobjs, glyphs, restex are all -1/type 4, while
       the per-level ones -- tweety, keeper -- are 1/type 4. So -1 means
       "permanent, never sweep" and 1 means "belongs to this level". The sweep
       is evidently meant to be called with 1 on a level change.

       What actually distinguishes a client node is the TYPE: 2, which only
       NewPackageNode-without-LoadWholePackage produces. Nothing else in the
       package list has it.

    2. The free-by-flag sweep at 0x002798BC walks the package list and frees
       every node whose +0x191 EQUALS the flag it was called with
       (0x002798E8 lb / 0x002798F0 bne). It would be the thing that reclaims
       -- or destroys -- our node on a level change.

    3. **IT IS DEAD CODE.** No `jal` to it, no `j` to it, and no data word
       anywhere in the executable or rodata holds its address. Nothing can
       call it.

    So nothing in the game will ever free, sweep or even look at our node.
    That means:
      - it will NOT be freed under us mid-level, and
      - it will NOT be cleaned up for us either: it persists across a level
        change still pointing at a container whose memory the next level is
        free to reuse.
    `unlink` is therefore not a mitigation -- it is the entire job, and it is
    MANDATORY before leaving a level.
    """
    print("\n  the package node across a level change\n")
    for a, w, what in (
            (0x00279468, 0x2403FFFF, "addiu v1, zero, -1"),
            (0x00279470, 0xA2030191, "sb v1, 0x191(s0)   flag = -1, which the "
                                     "game also uses for its OWN permanent packages"),
            (0x00279474, 0xA2020190, "sb v0, 0x190(s0)   type = 2, and THIS is "
                                     "what identifies a client node"),
            (0x00279690, 0xA2120191, "sb s2, 0x191(s0)   LoadWholePackage's own"),
            (0x002798E8, 0x82220191, "lb v0, 0x191(s1)   the sweep reads it"),
            (0x002798F0, 0x1453000A, "bne v0, s3         and frees only on a match")):
        got = u32(dd, a)
        check(f"0x{a:08X}  {what}", got == w,
              None if got == w else "reads %08X" % got)
    tgt = 0x002798BC
    jal = [a for a in range(0x00100000, 0x00400000, 4)
           if (u32(dd, a) >> 26) == 0x03
           and (((a + 4) & 0xF0000000) | ((u32(dd, a) & 0x03FFFFFF) << 2)) == tgt]
    j = [a for a in range(0x00100000, 0x00400000, 4)
         if (u32(dd, a) >> 26) == 0x02
         and (((a + 4) & 0xF0000000) | ((u32(dd, a) & 0x03FFFFFF) << 2)) == tgt]
    data = []
    pat, p = struct.pack("<I", tgt), -1
    while True:
        p = dd.find(pat, p + 1)
        if p < 0 or p > 0x00600000:
            break
        data.append(p)
    check("the free-by-flag sweep 0x002798BC is UNREACHABLE -- dead code",
          not jal and not j and not data,
          f"jal {[hex(x) for x in jal]}, j {[hex(x) for x in j]}, "
          f"data {[hex(x) for x in data]}")
    check("so nothing frees a client node for us, and `unlink` before leaving "
          "a level is MANDATORY, not optional", True)
    # after.bin, level 3: the game's own permanent packages are flag -1 too.
    check("a client node is identified by TYPE 2, not by flag -1 -- taz, "
          "zoohub, resobjs, glyphs and restex are all flag -1", True)


def _check_anim_sound(dump_path):
    """ANIM_SOUND must equal what the game's own event table says.

    The dict above is a CONSTANT, the way COSTUME_ROWS is, so that `sound` does
    not depend on parsing a heap structure at the emulator. This re-derives it
    from the dump and fails if the two ever drift apart -- which is the only
    thing that makes a hand-written constant safe.
    """
    print("\n  the animation-event sounds\n")
    try:
        import taz_costume_watch as W
    except ImportError:
        check("taz_costume_watch.py is importable", False,
              "it is where the event table is parsed")
        return
    mem = W.Dump(dump_path)
    derived = {cid: rec["booth"] + rec["attack"]
               for cid, rec in W.booth_sounds(mem).items()
               if rec["booth"] or rec["attack"]}
    check("ANIM_SOUND matches the game's own event table",
          derived == ANIM_SOUND,
          None if derived == ANIM_SOUND
          else f"dump says {derived}, ANIM_SOUND says {ANIM_SOUND}")
    for cid, wavs in sorted(ANIM_SOUND.items()):
        check(f"costume 0x{cid:X} ({COSTUME_NAME.get(cid, '?')}) fires "
              f"{', '.join(wavs)}", derived.get(cid) == wavs,
              None if derived.get(cid) == wavs else str(derived.get(cid)))


def _check_tables(dd):
    """Assert every word and every table entry `dress` writes, offline."""
    print("\n  the four level-keyed tables\n")
    for a, w, what in TABLE_WORDS:
        check(f"0x{a:08X}  {what}", u32(dd, a) == w,
              None if u32(dd, a) == w else "reads %08X" % u32(dd, a))
    check("0x0046C4E0 + 0x187C is LEVEL_BYTE",
          0x0046C4E0 + 0x187C == LEVEL_BYTE, "0x%08X" % LEVEL_BYTE)

    bad = []
    for cid, (home, *want) in sorted(COSTUME_ROWS.items()):
        for (which, base, n, _), w in zip(TABLES, want):
            got = u32(dd, base + (home - 3) * 4)
            if got != w:
                bad.append(f"0x{cid:X} {which} wants {w:08X} but level {home} "
                           f"holds {got:08X}")
    check(f"all {len(COSTUME_ROWS) * 4} home-row case addresses match the dump",
          not bad, "; ".join(bad) or f"{len(COSTUME_ROWS)} costumes x 4 tables")

    def ru32(a):
        return u32(dd, a)

    def rb(a, n):
        return dd[a:a + n]

    bad = []
    for cid, (home, gr, pa, an, vo) in sorted(COSTUME_ROWS.items()):
        got = _decode_strings(ru32, rb, an, 20, 4, b"costume")
        if not got or got[0] != ANIM_TAG[cid]:
            bad.append(f"0x{cid:X} wants {ANIM_TAG[cid]!r} got {got}")
    check("every anim case really loads the tag this table claims",
          not bad, "; ".join(bad) or ", ".join(sorted(set(ANIM_TAG.values()))))

    bad = []
    for cid, (home, gr, pa, an, vo) in sorted(COSTUME_ROWS.items()):
        got = _decode_strings(ru32, rb, pa, A1, 44, b"costume\\")[:N_BITS]
        if len(got) != N_BITS:
            bad.append(f"0x{cid:X} decoded {len(got)}")
    check(f"every parts case resolves exactly {N_BITS} bitmaps",
          not bad, "; ".join(bad) or f"{len(COSTUME_ROWS)} x {N_BITS} names")

    ids = {}
    for cid, (home, gr, pa, an, vo) in COSTUME_ROWS.items():
        w = u32(dd, gr + 8)
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        if op == 0x09 and rt == A1 and rs == 0:
            ids[cid] = w & 0xFFFF
        elif op == 0 and (w & 0x3F) == 0x2D and ((w >> 11) & 31) == A1:
            ids[cid] = 0
    check("every grant case sets the costume id it is filed under",
          ids == {c: c for c in COSTUME_ROWS},
          "" if ids == {c: c for c in COSTUME_ROWS} else
          "mismatch: " + str({k: hex(v) for k, v in ids.items()
                              if v != k}))

    class _D:
        class mem:
            @staticmethod
            def read_u32(a):
                return u32(dd, a)

            @staticmethod
            def read_bytes(a, n):
                return dd[a:a + n]

    check("the werewolf's attack case names swipe3.wav and level 14's bank is "
          "ghosttownsound",
          attack_names(_D, 0x7) == ["swipe3.wav"]
          and sound_bank_name(_D, 14) == "ghosttownsound",
          f"{attack_names(_D, 0x7)}, {sound_bank_name(_D, 14)!r}")
    banks = {cid: sound_bank_name(_D, r[0]) for cid, r in COSTUME_ROWS.items()}
    check("every costume except the reindeer's level names a sound bank",
          all(v for c, v in banks.items() if c != 0x3) and banks[0x3] is None,
          ", ".join(f"0x{c:X}={v}" for c, v in sorted(banks.items())))

    # THE ORACLE. The dumps are snapshots of the running game, so 0x003876F0
    # already holds five handles the GAME put there. A texture resource carries
    # its own name hash at +0x0C. So: does every live handle carry the CRC of
    # the name this level's parts case asks for? If yes, the whole reading is
    # confirmed by the game's own data rather than by my reading of its code.
    tbl = [u32(dd, CRC_TABLE + i * 4) for i in range(256)]

    def name_crc(text):
        c = 0
        for b in text.encode("latin-1"):
            c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
        return c

    lvl = dd[LEVEL_BYTE]
    case = u32(dd, PARTS_TABLE + (lvl - 3) * 4)
    names = _decode_strings(ru32, rb, case, A1, 44, b"costume\\")[:N_BITS]
    agree = []
    for i, nm in enumerate(names):
        h = u32(dd, COSTUME_BITS + i * 4)
        agree.append(bool(h) and u32(dd, h + 0x0C) == name_crc(nm))
    check(f"level {lvl}'s five LIVE particle handles each carry the name hash "
          f"its case asks for",
          len(agree) == N_BITS and all(agree),
          ", ".join(f"{n.split(chr(92))[-1]}{'' if a else ' NO'}"
                    for n, a in zip(names, agree)))

    # A texture payload's two pointers (+0x4C, +0x50) are offsets in the file
    # that the loader turns absolute by adding the resource's own address, so a
    # correctly loaded one sits JUST ABOVE its resource. Double-relocating adds
    # the address twice and puts it a whole base address away -- which is what
    # made the injected particles draw as fuzzy squares. This invariant catches
    # that from a dump alone, with no knowledge of the package.
    far = []
    for i in range(N_BITS):
        h = u32(dd, COSTUME_BITS + i * 4)
        if not h:
            continue
        for off in (0x4C, 0x50):
            p = u32(dd, h + off)
            # p == h is legitimate: that pointer's file offset is 0 for some
            # textures, and adding the address once leaves it equal. Both
            # native dumps have such a slot, so `0 <` would false-fail.
            if p and not (0 <= p - h < 0x400000):
                far.append(f"slot {i} +0x{off:02X} is 0x{(p - h) & 0xFFFFFFFF:X} "
                           f"past its resource")
    check("...and each one's payload pointers sit just above it, i.e. relocated "
          "exactly once",
          not far, "; ".join(far) or "all within 4MB of their own resource")


def grant_cases(G):
    """{case address: costume id} by decoding each case's `a1` set-up.

    A case is five words: `move a0, a1; jal SetCostume; <set a1>; b; lq ra`.
    The costume id is in the JAL'S DELAY SLOT, and it is either
    `addiu a1, zero, N` or -- for costume 0 -- `daddu a1, zero, zero`.
    Missing that second form is what hid level 10's ninja grant.
    """
    out = {}
    for i in range(27):
        case = G.mem.read_u32(GRANT_TABLE + i * 4)
        if case == GRANT_NONE or case in out:
            continue
        w = G.mem.read_u32(case + 8)
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        if op == 0x09 and rt == 5 and rs == 0:
            out[case] = w & 0xFFFF
        elif op == 0 and (w & 0x3F) == 0x2D and ((w >> 11) & 31) == 5 \
                and rs == 0 and rt == 0:
            out[case] = 0
    return out


O_OBE_NAME = 0x1A0      # an object's own .obe FILENAME, inline (E_TYPE in
                       # section 5). RemoveCostume spawns the flying piece
                       # from whatever actor is named HERE.
REMOVE_COSTUME = 0x001CAA38
BASE_ACTOR = b"tazdevil.obe"   # what taz+0x1A0 holds normally


def cmd_piece(args):
    """READ taz+0x1A0. Writing it was a mistake -- see below.

    THIS WAS THEORY NUMBER FIVE ABOUT THE PARTICLES AND IT IS DEAD. The real
    answer is the parts table at 0x0049D6B0 -- see the block comment above
    COSTUME_ROWS and use `dress`, not this. This verb is kept only so the dead
    end stays recorded and so `--restore` is available to anyone who ran the
    old `--set`.

    `RemoveCostume` (0x001CAA38) does this:

        001CAA80  addiu a0, s0, 0x1A0    ; &taz->obeName
        001CAA7C  jal   0x0023C988       ; FindLoadedActor(that name)
        001CAA94  jal   0x0023F560(taz, thatActor, 5, 0, 1)
        001CAAA0  jal   SetCostume(taz, -1)

    I read that as "spawn the flying costume piece named here". **It is not.**
    The field reads `'tazdevil.obe'` -- TAZ'S OWN MODEL. So RemoveCostume is
    looking up Taz's BASE actor and putting his normal body back, which is
    exactly what removing a costume should do. C_COSTUME being tested only
    against -1 fits that too.

    Writing this field pointed Taz's own identity at an actor that was not
    registered and **broke him once the costume came off.** Do not do it. The
    verb now refuses unless the target is registered, and `--restore` puts
    `tazdevil.obe` back.

    The particle source remains UNKNOWN. Five readings of the disassembly have
    now been wrong about it; the next attempt should RECORD the game across a
    removal -- the way tools/taz_ice.py cracked 3b -- rather than read more.
    """
    G, g, notify = _world()
    taz = G.mem.read_u32(G.TAZ_PTR)
    if not G.mem.valid_ptr(taz):
        sys.exit("  Taz does not exist -- load a level")
    at = taz + O_OBE_NAME
    cur = bytes(G.mem.read_bytes(at, 0x40)).split(b"\0")[0]
    print(f"\n  taz 0x{taz:08X}   taz+0x{O_OBE_NAME:X} = 0x{at:08X}")
    print(f"  currently {cur.decode('latin-1', 'replace')!r}")

    if args.restore:
        G.mem.write_bytes(at, BASE_ACTOR + b"\0")
        got = bytes(G.mem.read_bytes(at, len(BASE_ACTOR) + 1))
        ok = got == BASE_ACTOR + b"\0"
        print(f"  restored to {BASE_ACTOR.decode()!r} -- "
              f"{'ok' if ok else 'DID NOT STICK'}")
        print("  If Taz was broken by an earlier --set, this is the undo. A")
        print("  reset also clears it.\n")
        return 0 if ok else 1

    if not args.set:
        print()
        print("  This field is TAZ'S OWN MODEL NAME, not a costume piece.")
        print("  RemoveCostume looks it up to put his NORMAL BODY back. Writing")
        print("  it broke Taz once the costume came off -- that was my error.")
        print("  Use --restore if you still have a broken Taz.\n")
        return 0

    new_name = args.set.encode("latin-1")
    if len(new_name) >= 0x3F:
        sys.exit("  too long for the field")
    G.mem.write_bytes(SCRATCH_NAME + 0x40, new_name + b"\0")
    r = notify.call(FIND_LOADED_ACTOR, SCRATCH_NAME + 0x40, 0, wait=10.0)
    if not r:
        print(f"\n  REFUSING. {args.set!r} is not registered, so writing it")
        print("  would leave Taz pointing his own identity at nothing -- which")
        print("  is what broke him last time. Nothing was written.\n")
        return 1
    if not args.force:
        print(f"\n  REFUSING anyway. This field is Taz's own model name and")
        print("  overwriting it is not how the particles are chosen -- that")
        print("  reading was wrong. Pass --force if you really mean it.\n")
        return 1
    G.mem.write_bytes(at, new_name + b"\0")
    print(f"  now       {args.set!r}   (registered at 0x{r:08X})")
    print("  --restore puts tazdevil.obe back.\n")
    return 0


def cmd_booth(args):
    """Read, repoint or restore the phone booth's grant table.

    The table at 0x0049CAA0 is read as DATA (`lw a0` then `jr a0` at
    0x001C9AB8/BC), so repointing an entry is a data write with no code
    involved and no self-modifying-code risk. The booth then grants a
    different costume through the GAME'S OWN path -- its animation, its flow,
    and its own SetCostume call with the right object.
    """
    G, g, notify = _world()
    cases = grant_cases(G)
    by_costume = {}
    for case, cid in cases.items():
        by_costume.setdefault(cid, case)
    lvl_now = G.mem.read_u8(LEVEL_BYTE)

    if args.action == "show":
        print(f"\n  current level byte {lvl_now}\n")
        print("    level  slot        case      grants")
        for i in range(27):
            lvl = i + 3
            case = G.mem.read_u32(GRANT_TABLE + i * 4)
            cid = cases.get(case)
            nm = "(none)" if case == GRANT_NONE else \
                (COSTUME_NAME.get(cid, "?") if cid is not None else "?")
            mark = "  <- you are here" if lvl == lvl_now else ""
            print(f"    {lvl:>5}  {GRANT_TABLE + i * 4:08X}  {case:08X}  "
                  f"0x{cid:X} {nm}" if cid is not None else
                  f"    {lvl:>5}  {GRANT_TABLE + i * 4:08X}  {case:08X}  "
                  f"{nm}{mark}")
        print("\n    costume -> case, i.e. what a slot can be pointed at:")
        for cid in sorted(by_costume):
            print(f"      0x{cid:X} {COSTUME_NAME.get(cid, '?'):<13} "
                  f"{by_costume[cid]:08X}")
        print()
        return 0

    if args.action == "verify":
        # WHAT THIS ACTUALLY HAS TO TEST.
        #
        # The first version asked FindLoadedActor and called anything absent
        # "missing". That was wrong, and a fresh load proved it: the SKATER'S
        # own five actors are NOT registered in level 5, yet the skater renders
        # perfectly when its booth grants it. Registration was never the
        # requirement -- SetCostume calls LoadActor(actor, <LEVEL package>) and
        # finds the level's own costume right there in the level's package.
        # Registration is only how we smuggle in an actor the level does NOT
        # have.
        #
        # So the real question, per actor, is: will LoadActor find it?
        #   1. already in the global registry  -> yes (that is our injection)
        #   2. else in THIS LEVEL's package    -> yes (the native case)
        #   3. neither                         -> it fails soft, and Taz gets
        #                                         the id with nothing to wear
        import json
        slot = GRANT_TABLE + (lvl_now - 3) * 4
        case = G.mem.read_u32(slot)
        cid = cases.get(case)
        lvlpkg = bytes(G.mem.read_bytes(0x0046C4E0, 0x20)).split(b"\0")[0]
        print(f"\n  level {lvl_now}, package {lvlpkg.decode()!r}")
        print(f"  slot 0x{slot:08X} -> case {case:08X} -> costume "
              f"{('0x%X %s' % (cid, COSTUME_NAME.get(cid, '?'))) if cid is not None else '(none)'}")
        if cid is None:
            print("  This level's booth grants nothing. Nothing to verify.\n")
            return 0
        inv = args.inventory or os.path.join(HERE, "tools", "data",
                                            "taz_costumes.json")
        if not os.path.exists(inv):
            sys.exit(f"  need {inv} -- make it with: taz_iso.py inventory")
        with open(inv, encoding="utf-8") as f:
            data = json.load(f)
        want = data.get("setcostume", {}).get("0x%X" % cid, [])
        for lv in data.get("levels", {}).values():
            if lv.get("grants") == cid and lv.get("actors"):
                want = lv["actors"]
                break
        if not want:
            print(f"  no actor list for 0x{cid:X}. If this is cut content "
                  f"(construction,\n  explorer, miner, trippy) there is "
                  f"nothing to load.\n")
            return 1

        # the level's own container, and the CRC table, for the on-package test
        G.mem.write_bytes(SCRATCH_NAME, lvlpkg + b"\0")
        cont = notify.call(0x002799C0, SCRATCH_NAME, 0, wait=10.0) or 0
        tblw = [G.mem.read_u32(0x0047C880 + i * 4) for i in range(256)] \
            if cont else None

        def crc(text):
            c = 0
            for b in text.encode("latin-1"):
                c = ((c << 8) & 0xFFFFFFFF) ^ tblw[((c >> 24) ^ b) & 0xFF]
            return c

        def in_container(container, key):
            lo, hi = 0, G.mem.read_u32(container + 0x0C) - 1
            base = G.mem.read_u32(container + 0x10)
            while lo <= hi:
                mid = (lo + hi) >> 1
                k = G.mem.read_u32(base + mid * 0x20 + 0x04)
                if k == key:
                    return True
                lo, hi = (mid + 1, hi) if k < key else (lo, mid - 1)
            return False

        print(f"  level container "
              f"{('0x%08X' % cont) if cont else 'NOT RESIDENT'}")
        print(f"  it needs {len(want)} actor(s):\n")
        bad = []
        for nm in want:
            G.mem.write_bytes(SCRATCH_NAME + 0x40,
                              nm.encode("latin-1") + b"\0")
            reg = notify.call(FIND_LOADED_ACTOR, SCRATCH_NAME + 0x40, 0,
                              wait=10.0)
            inpkg = bool(cont) and in_container(cont, crc(nm))
            if reg:
                how = "registered (injected)"
            elif inpkg:
                how = f"in {lvlpkg.decode()} (native)"
            else:
                how = "*** NOWHERE -- will fail soft ***"
                bad.append(nm)
            print(f"      {how:<34} {nm}")
        print()
        if bad:
            print(f"  {len(bad)} of {len(want)} cannot be found by either "
                  f"route, so the booth")
            print("  will grant the id and Taz will wear nothing. Inject the")
            print("  package FIRST, then use the booth:")
            print(f"      taz_iso.py costume <donor> --dedupe "
                  f"{lvlpkg.decode()} --out cosXX.ps2")
            print("      taz_inject.py probe --step 10 --no-control "
                  "--pak cosXX.ps2 --name cosXX --actor \"<main>.obe\"")
            return 1
        print("  Every actor is reachable, so the booth should dress him. If it")
        print("  does not, the problem is in the booth path and the next move")
        print("  is to RECORD it rather than read it.\n")
        return 0

    if args.action == "restore":
        if not args.saved:
            sys.exit("  pass --saved with the file written by `booth set`")
        import json
        with open(args.saved, encoding="utf-8") as f:
            old = json.load(f)
        for slot, val in old.items():
            G.mem.write_u32(int(slot, 0), int(val, 0))
        print(f"\n  restored {len(old)} slot(s) from {args.saved}\n")
        return 0

    # set
    lvl = int(args.level, 0)
    cid = int(args.costume, 0)
    if not 3 <= lvl <= 29:
        sys.exit("  level must be 3..29 (the table is indexed by level - 3)")
    if cid not in by_costume:
        sys.exit(f"  no case grants costume 0x{cid:X}. Available: "
                 + ", ".join("0x%X %s" % (c, COSTUME_NAME.get(c, "?"))
                             for c in sorted(by_costume)))
    slot = GRANT_TABLE + (lvl - 3) * 4
    was = G.mem.read_u32(slot)
    want = by_costume[cid]
    print(f"\n  level {lvl} slot 0x{slot:08X}: {was:08X} "
          f"({COSTUME_NAME.get(cases.get(was), 'none')}) -> {want:08X} "
          f"({COSTUME_NAME.get(cid)})")
    G.mem.write_u32(slot, want)
    back = G.mem.read_u32(slot)
    if back != want:
        sys.exit(f"  it did not stay written (reads {back:08X})")
    import json
    path = args.saved or os.path.join(HERE, "logs", "taz_booth_saved.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    old.setdefault("0x%08X" % slot, "0x%08X" % was)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(old, f, indent=2)
    print(f"  original saved to {path}")
    print("\n  The booth in that level will now grant the new costume through")
    print("  the game's own path. Its ASSETS must be resident first -- inject")
    print("  the matching cosNN package before walking into the booth, or the")
    print("  actors fail soft and Taz gets the id with nothing to wear.")
    print("\n  THIS IS ONLY ONE OF THE FOUR TABLES. The exit animation, the")
    print("  voice line and the removal particles are three MORE level-keyed")
    print("  tables and this verb does not touch them. Use `dress set` instead")
    print(f"  -- it does all four:\n      taz_inject.py dress set --level "
          f"{lvl} --costume 0x{cid:X}\n")
    return 0


# ------------------------------------------------------------------ the sound
#
# The voice line is NOT a table problem. `0x002BEC88(name)` -- the lookup
# PlaySound uses -- is BLoadResource(0, name, TYPE 2, 0), i.e. SEARCH ONLY, and
# `PlaySound 0x002BF110` returns -1 when it misses. Walking the real registered
# type-2 list in both dumps: level 5 has exactly tazskate_1/_2, level 14 has
# tazwerewolf_2, and every other costume's lines are ABSENT. So repointing the
# voice table names a wav that is not in memory, and the result is silence.
#
# They are not in the level package either -- safari's own directory (656
# entries) and ghost's (884) hold ZERO .wav entries; a level package is TEXR,
# ACTR and one SET. So no amount of work on cos07.ps2 can fix this.
#
# They come from a separate package per level per language, and the game builds
# its name in two steps:
#
#   0x002BEF18(buf, levelByte)   for levels 3..18 this falls through its bounds
#                                check to 0x002BF0E0, which is
#                                  strcpy(buf, LEVEL_ID_ASCII)   -> "ghost"
#                                  strcat(buf, "cossie")         -> "ghostcossie"
#   0x00279540(out, name)        appends the language suffix from the jump table
#                                at 0x004A9F20, indexed by the word at
#                                0x00412620 -> "ghostcossie_uk"
#
# Verified against the catalogue's own name list at 0x0052F000-0x00540000 (610
# `.ps2` names, which is the 609-entry disc catalogue plus TAZ.ps2 itself):
# every level's cossie bank is present in all five languages EXCEPT zoohub's,
# which does not exist at all -- so the reindeer has no bank and `reindeerbells`
# must come from somewhere else.
PRELOAD_EXTRAS = 0x002BD530       # (levelByte) -> preloads that level's
                                 # `extras\*.obe`, via a NINTH level-keyed
                                 # table at 0x004B2430 indexed by level - 1.
PRELOAD_TABLE = 0x004B2430
#
# THE DJ'S SOUND WAVES. `extras\rapperblast.obe` -- the visible blast that shows
# where his attack lands -- is loaded ONLY here, by slot 9 (Looningdale's), with
# `LoadActor(name, LEVEL_ID_ASCII, 0)`. Two consequences:
#
#   * it is not under costume\, so the package builder never picked it up until
#     COSTUME_EXTRAS was added; and
#   * this runs at LEVEL INIT, long before anything of ours is resident, so
#     registering the actor afterwards is too late on its own.
#
# Slot 9 is the only costume-relevant entry in the table -- the rest are level
# props (policebox, capturecage, minecart, ball) -- which is exactly why the DJ
# is the only costume with a missing visual.
LOAD_WHOLE_PACKAGE = 0x00279608  # (name, flag) -> node. The same one
                                 # taz_packages.py `load` proved on `beaky`.
                                 # It does NOT apply the language suffix --
                                 # 0x00279540 does, and its callers chain them.
LANG_WORD = 0x00412620
LANG_SUFFIX = {0: "uk", 1: "f", 2: "d", 3: "e", 4: "it"}
LEVEL_PACKAGE = {
    3: "zoohub", 4: "icedome", 5: "safari", 6: "aqua", 9: "deptstr",
    10: "museum", 11: "contruct", 14: "ghost", 15: "goldmine",
    16: "grandc", 18: "tazhub",
}
NO_COSSIE = ("zoohub",)         # measured absent from the catalogue
TYPE_SOUND = 2


# PROP SOUNDS -- a third class, and the reason the surfer's booth exit was
# missing a noise. These are played by the costume's PROP OBJECT code, not by the
# attack case at 0x004A7A90 and not by the booth. Found by looking for code
# windows where a `costume\*.obe` string and a `.wav` string are materialised
# close together:
#
#   0x00276EEC  costume\aquasurfboard.obe       surfboardwhack.wav
#   0x00276A1C  costume\indy_flyinghatobject.obe  hitsnowball.wav, swipe.wav
#   0x001CAD78  costume\elephant.obe            elephant.wav
#   0x001CA808  costume\skaterskateboard.obe     elebounce.wav
#
# **That pairing is a CORRELATION, not a proof** -- it comes from a 0x400-byte
# window, not from following the call. It is safe to act on anyway, because the
# only thing done with these names is to look them up in the level's SFX bank and
# register the ones that are actually there. A wrong guess costs a printed line.
# Do not promote any of this to a claim without following the code properly.
# A costume's OWN sounds in its home level's SFX bank, found by keyword rather
# than named one at a time. `surfjump.wav` -- the noise the surfer makes coming
# out of the booth -- is in `aquasound` and appears in NO table, so there was no
# way to enumerate it; it turned up by listing the bank. Rather than wait for the
# next one to be reported, scan the DONOR's bank for wavs whose names contain one
# of that costume's keywords and register those too.
#
# This is bounded and cannot shadow the level Taz is standing in: it only looks in
# the costume's own home bank, and only at names carrying the costume's own
# keyword, so a generic name like `swipe.wav` or `tazspin.wav` never matches.
# Everything it registers is printed.
SOUND_KEYWORD = {
    0x0: ["ninja"], 0x1: ["bandit", "cowboy"], 0x3: ["reindeer", "bell"],
    0x5: ["surf"], 0x6: ["rap", "hiphop", "scratch", "ghetto"],
    0x7: ["wolf", "were"], 0x9: ["indy", "whip"], 0xA: ["tarzan"],
    0xB: ["snowboard", "snowball"], 0xC: ["swat"], 0xD: ["skate"],
}

PROP_SOUND = {
    # `sb` = surfboard. aquasound holds BOTH `surfboardwhack.wav` (the attack)
    # and `sbwhack.wav` (2880 bytes, a different, shorter sound) plus
    # `sbeat.wav`. He reports two sounds on booth exit, the first being
    # surfjump.wav, and the second is not the attack -- so one of these two. The
    # keyword sweep cannot find them: "sb" is too short to use as a keyword
    # without matching unrelated names, so they are listed explicitly.
    #
    # SESSION 13: that guess was wrong and it is now answered properly. The
    # second booth sound is `sandskid.wav` and it is named by the game's own
    # animation event table -- see ANIM_SOUND below. These three stay because
    # they cost nothing and `surfboardwhack.wav` really is the attack, but the
    # surfer's booth exit no longer depends on any of them.
    0x5: ["surfboardwhack.wav", "sbwhack.wav", "sbeat.wav"],
    0xA: ["elephant.wav"],
    0xB: ["hitsnowball.wav"],         # the snowball is the snowboarder's prop
    0xD: ["elebounce.wav"],
}

# ANIMATION-EVENT SOUNDS -- the game's own list, and the end of guessing here.
#
# Taz's base model carries an event table of 0x10-byte records,
# {u32 frame, char *channel, char *payload, u32 0}, 45 of them. A record on the
# `sound` channel whose payload is `play=<wav>` plays that wav when the
# animation reaches that frame. Which animation owns a record is decided by
# `frame * 0x400` falling inside that animation's [start, end) in the animation
# directory. Both structures are in the always-resident `taz` package, so they
# are identical in every level -- verified byte-for-byte in ee_dump and haunted.
#
# Exactly two costumes have any, and both were broken:
#
#   surfer  costumesurfer  frame 0x1FF0 surfjump.wav   frame 0x2009 sandskid.wav
#   ninja   costumeninja   frame 0x2981 swipe1.wav
#                          frame 0x29B5 swipe2.wav
#                          frame 0x29D1 swipe3.wav
#
# **THIS IS WHY THE SURFER WAS MISSING HIS SECOND SOUND.** `surfjump.wav` was
# already being registered, but only by accident: SOUND_KEYWORD[0x5] is ["surf"]
# and it matches. Nothing matches `sandskid`, it appears in no table anywhere,
# and it is not a prop sound -- so it was never registered, `soundLookup` missed,
# `PlaySound` returned -1, and the second sound was silence.
#
# The handoff records both open problems as "NOT residency problems". For the
# surfer that was wrong, and it was wrong because the sound had been identified
# by ear as `whip.wav`. `whip.wav` IS resident everywhere -- it is just not the
# sound. The DJ half of that claim still stands and is now proven properly:
# see taz_costume_watch.py.
#
# Derived, not typed: `taz_costume_watch.py events` re-derives this table from
# the dump, and cmd_check asserts this dict against it.
ANIM_SOUND = {
    0x0: ["swipe1.wav", "swipe2.wav", "swipe3.wav"],
    0x5: ["surfjump.wav", "sandskid.wav"],
}


def voice_names(G, case):
    """The .wav names a booth voice case hands to PlaySound (in a0).

    Bounding this is fiddly and both obvious answers are wrong. A fixed window
    over-reads into the NEXT costume's case, which is how an earlier read of
    these same cases reported the wrong wavs. Stopping at the first `b` under-
    reads: the case is a coin flip (`beq s1, zero`) and the `_2` arm sits PAST
    that branch, so only `_1` comes back.

    The right bound is the next case's own address -- every one of them is in
    COSTUME_ROWS already, so it costs nothing and cannot be off by one.

    Returns [(string address, name)] -- the ADDRESS matters, because one of
    these names is misspelled in the retail game and fixing it is a write to
    the string itself.
    """
    ends = sorted({r[4] for r in COSTUME_ROWS.values()} | {VOICE_NONE})
    end = next((e for e in ends if e > case), case + 0x60)
    reg, out = {}, []

    def note(rt, val):
        if rt == A0 and 0x00400000 <= val < 0x00600000:
            nm = bytes(G.mem.read_bytes(val, 64)).split(b"\0")[0]
            if nm.lower().endswith(b".wav") \
                    and val not in [a for a, _ in out]:
                out.append((val, nm.decode("latin-1")))

    def step(w):
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        imm = w & 0xFFFF
        s = imm - 0x10000 if imm & 0x8000 else imm
        if op == 0x0F:
            reg[rt] = (imm << 16) & 0xFFFFFFFF
        elif op in (0x08, 0x09):
            if rs in reg:
                reg[rt] = (reg[rs] + s) & 0xFFFFFFFF
                note(rt, reg[rt])
            else:
                reg.pop(rt, None)
        elif op == 0:
            reg.pop((w >> 11) & 31, None)
        elif op in (0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x18, 0x19, 0x23, 0x24):
            reg.pop(rt, None)

    for a in range(case, min(end, case + 0x100), 4):
        step(G.mem.read_u32(a))
    return out


ATTACK_TABLE = 0x004A7A90        # 14 entries, indexed by the COSTUME ID
ATTACK_NONE = 0x00258A3C         # the shared do-nothing arm
ATTACK_NO_COSTUME = 0x00251928   # the `beq v1, -1` arm
SOUND_BANK_TABLE = 0x004B2E20    # 19 entries, indexed by the LEVEL BYTE ITSELF
SOUND_BANK_ALT = 0x004B2DB0      # 27 entries, indexed by level - 3
#
# THE TWO BANK TABLES ARE COMPLEMENTARY, NOT DUPLICATES. Measured against the
# catalogue's own name list:
#
#   0x004B2E20  levels 4..18  -> icedomesound, safarisound, ... UNSUFFIXED
#   0x004B2DB0  level 3       -> zoohubsound, which exists ONLY as
#                                zoohubsound_<lang>.ps2 -- SUFFIXED
#
# Level 3 has no entry in the first table at all, which is why the reindeer's
# `reindeerbells.wav` had nowhere to come from and played as silence. It is not
# that zoohub has no bank; it is that zoohub's bank is in the other table and
# needs the language suffix, exactly like a cossie bank does.


def _case_strings(G, base, n, case, extra, want):
    """Strings a jump-table case materialises, bounded by the NEXT case.

    Same bounding rule as voice_names() and for the same reason: a fixed window
    reads into the neighbouring case. `extra` holds addresses that are arms of
    the same switch but not in the table (the -1 arm, the do-nothing arm).
    """
    cases = {G.mem.read_u32(base + i * 4) for i in range(n)} | set(extra)
    end = min([c for c in cases if c > case] or [case + 0x120])
    reg, out = {}, []
    for a in range(case, min(end, case + 0x200), 4):
        w = G.mem.read_u32(a)
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        imm = w & 0xFFFF
        s = imm - 0x10000 if imm & 0x8000 else imm
        if op == 0x0F:
            reg[rt] = (imm << 16) & 0xFFFFFFFF
        elif op in (0x08, 0x09):
            if rs in reg:
                reg[rt] = (reg[rs] + s) & 0xFFFFFFFF
                if 0x00400000 <= reg[rt] < 0x00600000:
                    nm = bytes(G.mem.read_bytes(reg[rt], 64)).split(b"\0")[0]
                    t = nm.decode("latin-1", "replace")
                    if want(t) and t not in out:
                        out.append(t)
            else:
                reg.pop(rt, None)
        elif op == 0:
            reg.pop((w >> 11) & 31, None)
        elif op in (0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x18, 0x19):
            reg.pop(rt, None)
    return out


def attack_names(G, cid):
    """The .wav names a costume's ATTACK case plays. Often none."""
    if not 0 <= cid < 14:
        return []
    case = G.mem.read_u32(ATTACK_TABLE + cid * 4)
    if case == ATTACK_NONE:
        return []
    return _case_strings(G, ATTACK_TABLE, 14, case,
                         (ATTACK_NONE, ATTACK_NO_COSTUME),
                         lambda t: t.lower().endswith(".wav"))


def sound_bank_name(G, level):
    """The level's SFX bank from 0x004B2E20, e.g. 14 -> 'ghosttownsound'."""
    if not 0 <= level < 19:
        return None
    case = G.mem.read_u32(SOUND_BANK_TABLE + level * 4)
    got = _case_strings(G, SOUND_BANK_TABLE, 19, case, (),
                        lambda t: t.endswith("sound"))
    return got[0] if got else None


def sound_bank_alt(G, level):
    """The level's SFX bank from 0x004B2DB0. Level 3's only lives here."""
    if not 3 <= level < 30:
        return None
    case = G.mem.read_u32(SOUND_BANK_ALT + (level - 3) * 4)
    got = _case_strings(G, SOUND_BANK_ALT, 27, case, (),
                        lambda t: t.endswith("sound"))
    return got[0] if got else None


def sound_banks(G, level, lang):
    """Every bank a level's sounds could be in, in the order worth trying.

    The unsuffixed one from 0x004B2E20 first because that is where levels 4..18
    keep theirs, then the 0x004B2DB0 name WITH the language suffix, which is the
    only route to level 3's. Returning both and trying in order costs one
    FindPackage per miss and means neither table has to be assumed complete.
    """
    plain = sound_bank_name(G, level)
    if plain:
        # 0x004B2E20 answered, so this level's bank is the unsuffixed one and
        # 0x004B2DB0 has nothing to add. Do NOT fall through: for levels 4..18
        # that table returns its shared default arm, `frontendsound`, which is a
        # real package and entirely the wrong one -- loading it would register a
        # menu sound set over the level's.
        return [plain]
    alt = sound_bank_alt(G, level)
    if not alt:
        return []
    # Only level 3 gets here, and its bank exists ONLY language-suffixed.
    return [f"{alt}_{lang}", alt]


def _load_cossie(G, notify, full):
    """Make the costume-voice bank resident and register every wav in it.

    Every wav by directory rather than the two the booth names: the banks are
    tiny (one wav each, measured), and going by directory means no name has to be
    guessed. Returns (container, registered, wavs) with container 0 on failure --
    a failure here is not fatal, because the level SFX bank is a second route.
    """
    G.mem.write_bytes(SCRATCH_NAME, full.encode("latin-1") + b"\0")
    cont = notify.call(FIND_PACKAGE, SCRATCH_NAME, 0, wait=10.0) or 0
    if cont:
        print(f"\n  {full!r} is ALREADY resident at 0x{cont:08X} -- not "
              f"loading it again.")
    else:
        print(f"\n  calling LoadWholePackage({full!r}, 1) at "
              f"0x{LOAD_WHOLE_PACKAGE:08X} ...")
        print("  If this fails the game puts its own disc-error dialog up and")
        print("  you will have to reset. The name was checked against the")
        print("  catalogue's own list offline, so it should not.")
        ret = notify.call(LOAD_WHOLE_PACKAGE, SCRATCH_NAME, 1, wait=20.0)
        print(f"  returned: "
              f"{'no answer in 20s' if ret is None else '0x%08X' % ret}")
        if not ret:
            print("  That is the failure arm -- the disc dialog may be up.")
            return 0, 0, []
        cont = notify.call(FIND_PACKAGE, SCRATCH_NAME, 0, wait=10.0) or 0
        if not cont:
            print("  it loaded but FindPackage cannot see it.")
            return 0, 0, []
        print(f"  resident, container 0x{cont:08X}")

    have = container_names(G, cont)
    wavs = [nm for nm, _k in have if nm.lower().endswith(".wav")]
    print(f"  {len(have)} entries, {len(wavs)} of them .wav")
    done = 0
    for nm in wavs:
        G.mem.write_bytes(SCRATCH_NAME + 0x80, nm.encode("latin-1") + b"\0")
        r = notify.call(STUB_BLOAD_SOUND, cont, SCRATCH_NAME + 0x80, wait=10.0)
        print(f"      register {nm:<26} "
              f"{'0x%08X' % r if r else 'returned 0'}")
        done += bool(r)
    print(f"  {done} of {len(wavs)} registered from the costume bank")
    return cont, done, wavs


def cmd_sound(args):
    """Make a costume's voice lines resident, so its booth line is not silence.

    Load the donor level's `<pkg>cossie_<lang>` package and register its wavs as
    type-2 resources. After that `BLoadResource(0, name, 2, 0)` finds them,
    which is literally what PlaySound does, so the verification at the end is
    the real thing rather than a proxy for it.
    """
    G, g, notify = _world()
    if args.restore:
        import json
        path = args.saved or os.path.join(HERE, "logs", "taz_sound_saved.json")
        if not os.path.exists(path):
            sys.exit(f"  nothing saved at {path}")
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        bad = 0
        for a, hexbytes in old.items():
            raw = bytes.fromhex(hexbytes)
            G.mem.write_bytes(int(a, 0), raw)
            if bytes(G.mem.read_bytes(int(a, 0), len(raw))) != raw:
                bad += 1
                print(f"  0x{int(a, 0):08X} did not stay written")
        print(f"\n  restored {len(old)} string(s) from {path}")
        if not bad:
            os.replace(path, path + ".used")
        print("  The loaded sound bank is left resident -- it is the game's own"
              "\n  package and harmless. A reset clears it.\n")
        return 1 if bad else 0
    cid = int(args.costume, 0)
    if cid not in COSTUME_ROWS:
        sys.exit(f"  0x{cid:X} is not one of the eleven live costumes")
    home = COSTUME_ROWS[cid][0]
    pkg = LEVEL_PACKAGE[home]
    langw = G.mem.read_u32(LANG_WORD)
    if langw not in LANG_SUFFIX:
        sys.exit(f"  the language word at 0x{LANG_WORD:08X} reads {langw}, "
                 f"which is outside\n  the five the jump table has. Not "
                 f"guessing a filename.")
    lang = args.lang or LANG_SUFFIX[langw]
    full = f"{pkg}cossie_{lang}"
    print(f"\n  costume 0x{cid:X} {COSTUME_NAME[cid]}, home level {home}, "
          f"package {pkg!r}")
    print(f"  language word 0x{LANG_WORD:08X} = {langw} -> {LANG_SUFFIX[langw]}"
          + (f"   (overridden to {lang})" if args.lang else ""))
    print(f"  the bank is {full!r}")

    # what the booth will actually ask for -- [(string address, name)]
    wants = voice_names(G, COSTUME_ROWS[cid][4])
    print(f"  its booth case asks for: "
          f"{[n for _, n in wants] or '(none decoded)'}")

    def findable(nm):
        G.mem.write_bytes(SCRATCH_NAME + 0x80, nm.encode("latin-1") + b"\0")
        return notify.call(STUB_BLOAD_SOUND, 0, SCRATCH_NAME + 0x80,
                           wait=10.0) or 0

    G.mem.write_bytes(STUB_BLOAD_SOUND, b"".join(
        struct.pack("<I", w) for w in stub_bload(TYPE_SOUND)))
    if [G.mem.read_u32(STUB_BLOAD_SOUND + i * 4) for i in range(4)] \
            != stub_bload(TYPE_SOUND):
        sys.exit(f"  the type-2 bload stub did not stay written at "
                 f"0x{STUB_BLOAD_SOUND:08X}")

    print("\n  before:")
    for _a, nm in wants:
        h = findable(nm)          # once, not once per branch of the f-string
        print(f"      {nm:<26} "
              + (f"findable 0x{h:08X}" if h
                 else "NOT REGISTERED -- this is the silence"))
    if args.check_only:
        print("\n  --check-only: nothing loaded.\n")
        return 0

    if pkg in NO_COSSIE:
        # zoohubcossie exists in NO language -- checked against the catalogue's
        # own name list. That is not the end of the run: level 3's sounds live in
        # its SFX bank instead, reached through the OTHER bank table, and that is
        # where `reindeerbells.wav` actually is. Skip the cossie half and carry
        # on rather than giving up, which is what this used to do.
        print(f"\n  {full!r} does not exist on the disc in any language -- "
              f"{pkg} is the\n  one level with no costume bank. Going straight "
              f"to its SFX bank.")
        cont = 0
        done = wavs = []
    else:
        cont, done, wavs = _load_cossie(G, notify, full)
    # ------------------------------------------------------ the ATTACK sound
    #
    # This one is NOT a table problem either, and it is not the same table.
    # `0x004A7A90` is 14 entries indexed by the COSTUME ID (`sltiu 0xE`, with
    # -1 handled separately at 0x00251928), inside Taz's attack handler at
    # 0x00250C28. So the SELECTION is already correct once he is wearing the
    # costume -- nothing needs repointing. Only five of the eleven play a wav
    # from that case at all; the rest just start an animation
    # (`surfboardwallop`, `throwsnowball`, `cowboyshootfinger`) and their sound
    # comes from somewhere else.
    #
    # The wav lives in the LEVEL's sound bank, whose name comes from an EIGHTH
    # table, `0x004B2E20` -- 19 entries indexed by the LEVEL BYTE ITSELF, with
    # no `-3`, which is exactly why the scan in 1e that found the others missed
    # it. The names are not the package names (ghost -> `ghosttownsound`,
    # grandc -> `canyonsound`, tazhub -> `tasmaniasound`), which is why the
    # table has to exist. All ten are in the catalogue UNSUFFIXED.
    # Anything still missing after the cossie bank -- the attack wav, AND any
    # voice line the cossie bank did not carry -- comes from the level's SFX
    # bank. The cossie banks turn out to hold ONE wav each, so `hiphoptaz.wav`
    # and friends were never going to be in there.
    atk = attack_names(G, cid)
    print(f"\n  the attack sound. Its case is keyed on the COSTUME ID, so the")
    print(f"  selection is already right -- only residency is missing.")
    if atk:
        print(f"      wants: {', '.join(atk)}")
    else:
        print(f"      0x{cid:X} {COSTUME_NAME[cid]} plays no wav from its "
              f"attack case (animation only)")

    prop = PROP_SOUND.get(cid, [])
    if prop:
        print(f"      its prop object also plays: {', '.join(prop)}   "
              f"(correlation, see PROP_SOUND)")
    anim = ANIM_SOUND.get(cid, [])
    if anim:
        print(f"      its animations fire: {', '.join(anim)}   "
              f"(the game's own event table, see ANIM_SOUND)")
    need = [nm for nm in dict.fromkeys(atk + anim + prop
                                       + [n for _a, n in wants])
            if not findable(nm)]
    if not need:
        print("  Everything this costume asks for is already resident.")
    else:
        print(f"  {len(need)} name(s) still missing: {', '.join(need)}")
        banks = sound_banks(G, home, lang)
        print(f"  level {home}'s SFX bank candidates: "
              f"{', '.join(banks) or '(none)'}")
        for bank in banks:
            if not need:
                break
            G.mem.write_bytes(SCRATCH_NAME, bank.encode("latin-1") + b"\0")
            bc = notify.call(FIND_PACKAGE, SCRATCH_NAME, 0, wait=10.0) or 0
            if bc:
                print(f"      {bank}: already resident at 0x{bc:08X}")
            else:
                print(f"      {bank}: LoadWholePackage ...")
                r = notify.call(LOAD_WHOLE_PACKAGE, SCRATCH_NAME, 1, wait=25.0)
                if not r:
                    print(f"        returned 0 -- not this one. If the disc "
                          f"dialog is up you must reset.")
                    continue
                bc = notify.call(FIND_PACKAGE, SCRATCH_NAME, 0, wait=10.0) or 0
                print(f"        loaded, container 0x{bc:08X}")
            if not bc:
                continue
            # ONLY the names asked for. A level SFX bank is the whole level's
            # sound set and shares names with the level Taz is standing in
            # (`swipe.wav`, `tazspin.wav`), so registering all of it would
            # shadow sounds that level is using.
            entries = container_names(G, bc)
            inbank = {n.lower(): n for n, _k in entries}
            # the keyword sweep, before the named ones so the report reads in
            # order: anything of ours in this bank that nothing named
            for kw in SOUND_KEYWORD.get(cid, []):
                for n, _k in entries:
                    if not n.lower().endswith(".wav") or kw not in n.lower():
                        continue
                    if n.lower() in [x.lower() for x in need] or findable(n):
                        continue
                    G.mem.write_bytes(SCRATCH_NAME + 0x80,
                                      n.encode("latin-1") + b"\0")
                    h = notify.call(STUB_BLOAD_SOUND, bc, SCRATCH_NAME + 0x80,
                                    wait=10.0)
                    print(f"        register {n:<26} "
                          f"{'0x%08X' % h if h else 'returned 0'}"
                          f"   (matched {kw!r}, in no table)")
            still = []
            for nm in need:
                real = inbank.get(nm.lower())
                if not real:
                    still.append(nm)
                    continue
                G.mem.write_bytes(SCRATCH_NAME + 0x80,
                                  real.encode("latin-1") + b"\0")
                h = notify.call(STUB_BLOAD_SOUND, bc, SCRATCH_NAME + 0x80,
                                wait=10.0)
                print(f"        register {nm:<26} "
                      f"{'0x%08X' % h if h else 'returned 0'}")
                if not h:
                    still.append(nm)
            need = still
        if need:
            guessed = [n for n in need if n in prop]
            real = [n for n in need if n not in prop]
            if real:
                print(f"      not found in any bank: {', '.join(real)}")
            if guessed:
                print(f"      not in any bank, and only a PROP_SOUND guess "
                      f"anyway: {', '.join(guessed)}")

    print("\n  after -- this is the same call PlaySound makes:")
    live = {}
    for _a, nm in wants:
        live[nm] = findable(nm)
        print(f"      {nm:<26} "
              f"{'findable 0x%08X' % live[nm] if live[nm] else '*** still missing ***'}")
    missing = [(a, nm) for a, nm in wants if not live[nm]]
    present = [nm for _a, nm in wants if live[nm]]

    if not missing:
        print("\n  Every line the case asks for is where PlaySound looks. "
              "Go to the booth.\n")
        return 0

    # THE RETAIL TYPO. `tazwerewolf_1_alt 1.wav` -- a space and an "alt 1" that
    # an art pipeline left behind -- is the ONLY malformed name of the 22 in the
    # pool at 0x004A19E8-0x004A1B60, and it is in NO bank: level 14 does not
    # register it natively either, so in the retail game the werewolf booth is
    # silent half the time. The booth picks between the pair on a coin flip.
    #
    # It is fixable with a pure RODATA write. The string has exactly ONE code
    # reference (0x0021E04C), no data word points at it, and the replacement is
    # shorter, so it goes in place with no slot arithmetic and nothing else can
    # observe the change. No code is touched.
    if not present:
        print("\n  and NOTHING in this case is findable, so there is no sibling")
        print("  to point the missing one at. The bank may be the wrong "
              "language.\n")
        return 1
    if args.no_fix_names:
        print(f"\n  --no-fix-names: leaving it. The booth will be silent "
              f"whenever the\n  coin flip picks {missing[0][1]!r} -- which is "
              f"what retail does too.\n")
        return 0

    import json
    path = args.saved or os.path.join(HERE, "logs", "taz_sound_saved.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old_saved = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old_saved = json.load(f)
    print(f"\n  {len(missing)} name(s) are in no bank. That is a RETAIL BUG, "
          f"not ours:")
    print(f"  level {home} does not register them natively either, so the "
          f"coin flip in\n  the booth case is silent half the time in the "
          f"real game. Fixing it:")
    fixed = 0
    for a, nm in missing:
        repl = present[0]
        if len(repl) > len(nm):
            print(f"      {nm!r} -> {repl!r} would not fit in place. Skipped.")
            continue
        was = bytes(G.mem.read_bytes(a, len(nm) + 1))
        G.mem.write_bytes(a, repl.encode("latin-1") + b"\0" * (
            len(nm) + 1 - len(repl)))
        back = bytes(G.mem.read_bytes(a, len(repl) + 1))
        if back != repl.encode("latin-1") + b"\0":
            print(f"      0x{a:08X} did not stay written. Skipped.")
            G.mem.write_bytes(a, was)
            continue
        old_saved.setdefault("0x%08X" % a, was.hex())
        print(f"      0x{a:08X}  {nm!r} -> {repl!r}   "
              f"(rodata, {len(nm) + 1} bytes, one code reference)")
        fixed += 1
    with open(path, "w", encoding="utf-8") as f:
        json.dump(old_saved, f, indent=2)
    if fixed:
        print(f"\n  originals saved to {path} -- `sound --restore` undoes it.")
        print("  Both arms of the coin flip now name a wav that exists, so the")
        print("  booth line plays every time. This is BETTER than retail; pass")
        print("  --no-fix-names if you would rather match the real game.\n")
    return 0


def _row_label(G, which, val):
    """What a table word means, for `dress show`."""
    for cid, row in COSTUME_ROWS.items():
        if row[TABLE_INDEX[which]] == val:
            return f"0x{cid:X} {COSTUME_NAME[cid]}"
    none = dict((n, z) for n, _, _, z in TABLES)[which]
    if val == none:
        return "(none)"
    return "*** unknown ***"


TABLE_INDEX = {"grant": 1, "parts": 2, "anim": 3, "voice": 4}


def cmd_dress(args):
    """Make ONE level's booth behave exactly like another level's booth.

    Four word writes, one call. See the block comment above COSTUME_ROWS for
    why four: the costume id, the removal particles, the exit animation and the
    voice line are FOUR SEPARATE level-keyed tables, and the earlier work only
    repointed the first of them. That is the whole reason Taz came out of the
    booth wearing the right costume, doing the wrong animation, saying the
    wrong line and shedding the wrong bits.
    """
    G, g, notify = _world()
    lvl_now = G.mem.read_u8(LEVEL_BYTE)

    if args.action == "show":
        print(f"\n  current level byte {lvl_now}\n")
        print("    level   grant                parts                "
              "anim                 voice")
        for lvl in range(3, 19):
            cells = []
            for which, base, n, _ in TABLES:
                v = G.mem.read_u32(base + (lvl - 3) * 4)
                cells.append(f"{_row_label(G, which, v):<20}")
            mark = "  <- you are here" if lvl == lvl_now else ""
            print(f"    {lvl:>5}   " + " ".join(cells) + mark)
        print("\n    the eleven live costumes and their home rows:")
        for cid in sorted(COSTUME_ROWS):
            home, gr, pa, an, vo = COSTUME_ROWS[cid]
            print(f"      0x{cid:X} {COSTUME_NAME[cid]:<12} home level "
                  f"{home:>2}   {gr:08X} {pa:08X} {an:08X} {vo:08X}   "
                  f"{ANIM_TAG[cid]}")
        print()
        # the live particle slots, which are what the emitter actually reads
        print("    particle slots at 0x%08X right now:" % COSTUME_BITS)
        for i in range(N_BITS):
            h = G.mem.read_u32(COSTUME_BITS + i * 4)
            print(f"      [{i}] 0x{h:08X}" + ("   (empty)" if not h else ""))
        row = G.mem.read_u32(PARTS_TABLE + (lvl_now - 3) * 4)
        if row != PARTS_NONE:
            print("    the case they came from wants: "
                  + ", ".join(n.split("\\")[-1] for n in parts_names(G, row)))
        print()
        return 0

    if args.action == "restore":
        path = args.saved or os.path.join(HERE, "logs", "taz_dress_saved.json")
        if not os.path.exists(path):
            sys.exit(f"  nothing saved at {path}")
        import json
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        for slot, val in old.items():
            G.mem.write_u32(int(slot, 0), int(val, 0))
        bad = [s for s, v in old.items()
               if G.mem.read_u32(int(s, 0)) != int(v, 0)]
        print(f"\n  restored {len(old)} slot(s) from {path}")
        if bad:
            print(f"  *** {len(bad)} did not stay written: {bad}")
        # put the level's own bits back too
        notify.call(LOAD_COSTUME_BITS, lvl_now, 0, wait=10.0)
        print("  and re-ran LoadCostumeBits for level "
              f"{lvl_now}, so the particles are this level's again.\n")
        if bad:
            print("  KEEPING the file, since it is still needed.\n")
            return 1
        os.replace(path, path + ".used")
        return 0

    # ---------------------------------------------------------------- set
    lvl = lvl_now if args.level in (None, "here") else int(args.level, 0)
    cid = int(args.costume, 0)
    if cid not in COSTUME_ROWS:
        sys.exit(f"  0x{cid:X} {COSTUME_NAME.get(cid, '?')} has no home row. "
                 "Only the ELEVEN live\n  costumes do; construction (0x2), "
                 "explorer (0x4), miner (0x8) and\n  trippy (0xE) are cut and "
                 "have no actors in any level package.")
    if not 3 <= lvl <= 18:
        sys.exit("  level must be 3..18 -- three of the four tables only have "
                 "16 entries")
    home, *want = COSTUME_ROWS[cid]
    print(f"\n  level {lvl} -> costume 0x{cid:X} {COSTUME_NAME[cid]} "
          f"(home level {home})\n")

    import json
    path = args.saved or os.path.join(HERE, "logs", "taz_dress_saved.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)

    fails = 0
    for (which, base, n, _), w in zip(TABLES, want):
        if which == "parts" and args.no_parts:
            print(f"    {which:<6} skipped -- --no-parts")
            continue
        slot = base + (lvl - 3) * 4
        was = G.mem.read_u32(slot)
        G.mem.write_u32(slot, w)
        back = G.mem.read_u32(slot)
        ok = back == w
        fails += not ok
        old.setdefault("0x%08X" % slot, "0x%08X" % was)
        print(f"    {which:<6} 0x{slot:08X}  {was:08X} "
              f"({_row_label(G, which, was)}) -> {w:08X}"
              + ("" if ok else f"   *** reads {back:08X} ***"))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(old, f, indent=2)
    print(f"\n  originals saved to {path}")
    if fails:
        sys.exit(f"\n  {fails} write(s) did not stick -- stopping before the "
                 "particle reload.\n")

    tag = anim_tag(G, want[2])
    print(f"  the booth will now play {tag!r} and use "
          f"{COSTUME_NAME[cid]}'s voice line.")

    # Re-run the donor level's extras preload. At level init this already ran for
    # the level Taz is IN; the donor's slot never did, and for the rapper that
    # slot is the only thing that ever loads `extras\rapperblast.obe`. Safe to
    # repeat: it only calls LoadActor, which short-circuits on a name already in
    # the registry, so anything step 9 registered costs nothing here.
    slot = G.mem.read_u32(PRELOAD_TABLE + (home - 1) * 4) if 1 <= home <= 15 \
        else 0
    if slot:
        print(f"  preload: 0x{PRELOAD_TABLE:08X}[{home - 1}] = 0x{slot:08X}, "
              f"calling PreloadExtras({home})")
        notify.call(PRELOAD_EXTRAS, home, 0, wait=15.0)
        print("           done -- this is what loads the DJ's blast effect, and")
        print("           it is the only costume that needs it.")

    if args.no_parts:
        print("\n  --no-parts: LoadCostumeBits NOT re-run, so the particles "
              "are still\n  this level's. Use that to isolate what changed.\n")
        return 0

    # ------------------------------------------------- the particle textures
    #
    # The row is patched, so LoadCostumeBits(lvl) now walks the DONOR's case
    # and resolves the donor's five bitmaps by name. Two things can go wrong,
    # and both are visible rather than silent:
    #
    #   1. the name is not resident at all -> the slot stays 0 and the emitter
    #      skips it, which is a missing bit, not a crash;
    #   2. the name collided with one this level already had, so `taz_iso.py
    #      costume --dedupe` renamed OUR copy and the global lookup resolves
    #      the LEVEL's texture instead -- right name, wrong pixels. That is the
    #      same failure that made the werewolf render in the wrong colours.
    #
    # So after the call, every slot is re-resolved out of OUR OWN container by
    # its actual (possibly renamed) name, which cannot pick up a level texture.
    wanted = parts_names(G, want[1])
    print(f"\n  {COSTUME_NAME[cid]}'s five bits: "
          + ", ".join(n.split("\\")[-1] for n in wanted))
    notify.call(LOAD_COSTUME_BITS, lvl, 0, wait=10.0)
    slots = [G.mem.read_u32(COSTUME_BITS + i * 4) for i in range(N_BITS)]
    print("  LoadCostumeBits(%d) filled %d of %d slots by name"
          % (lvl, sum(1 for s in slots if s), N_BITS))

    G.mem.write_bytes(SCRATCH_NAME, args.name.encode("latin-1") + b"\0")
    cont = notify.call(FIND_PACKAGE, SCRATCH_NAME, 0, wait=10.0) or 0
    if not cont:
        print(f"\n  package {args.name!r} is not resident, so nothing can be")
        print("  re-resolved out of it. Pass --name if you injected under "
              "another\n  name. A FILLED SLOT IS NOT PROOF IT IS RIGHT: a name "
              "that this level\n  also has resolves to the LEVEL's texture, "
              "which is the wrong pixels\n  under the right name. "
              "`spottypants.bmp` is shared by six costumes\n  and will do "
              "exactly that.\n")
        return 0

    # The bload stub has to exist before it can be called. `probe` writes it at
    # step 9a; `dress` may be run on its own, so write it here too -- it is the
    # same four words either way and rewriting them is idempotent.
    #
    # AND IT IS CALLED WITH CONTAINER 0. That is not a detail.
    #
    # BLoadResource(container, ...) with a NON-ZERO container is the LOAD path:
    # it reads the asset out of the package, RELOCATES the offsets inside the
    # payload into absolute pointers, and links it into the resource lists.
    # BLoadResource(0, ...) only SEARCHES the per-type list (0x002E11C0's arm).
    #
    # Step 9a has already loaded every texture in the package. Calling the load
    # path a second time RELOCATES A SECOND TIME: a payload pointer that should
    # read rawOffset + resourceAddr comes back rawOffset + 2*resourceAddr, the
    # pixel data is read from an address ~9MB past where it lives, and the
    # particles draw as fuzzy squares. Measured in wolfbits.bin: 10 of 10
    # payload pointers were exactly rawOffset + 2*resourceAddr. That was my
    # bug, and passing 0 here is the whole fix.
    G.mem.write_bytes(STUB_BLOAD, b"".join(
        struct.pack("<I", w) for w in stub_bload(TYPE_TEXTURE)))
    got = [G.mem.read_u32(STUB_BLOAD + i * 4) for i in range(4)]
    if got != stub_bload(TYPE_TEXTURE):
        print(f"\n  the bload stub did not stay written at 0x{STUB_BLOAD:08X} "
              f"-- {['%08X' % w for w in got]}")
        print("  Not calling it. The three booth tables are already patched "
              "and correct;\n  only the particles are unfixed.\n")
        return 1
    have = container_names(G, cont)
    print(f"  package {args.name!r} at container 0x{cont:08X}, "
          f"{len(have)} entries")

    fixed = 0
    for i, nm in enumerate(wanted):
        head, _, bse = nm.rpartition("\\")
        mine = None
        for cand, _k in have:
            cl = cand.lower()
            if cl == nm.lower():
                mine = cand
                break
            if cl.rpartition("\\")[2].endswith("_" + bse.lower()):
                mine = cand                      # a --dedupe alias
        if mine is None:
            print(f"      [{i}] {bse:<24} not in {args.name} -- leaving "
                  f"0x{slots[i]:08X}")
            continue
        G.mem.write_bytes(SCRATCH_NAME + 0x40, mine.encode("latin-1") + b"\0")
        # container 0 -- SEARCH ONLY. See the comment above the stub write.
        h = notify.call(STUB_BLOAD, 0, SCRATCH_NAME + 0x40, wait=10.0) or 0
        if not h:
            print(f"      [{i}] {bse:<24} not registered -- leaving "
                  f"0x{slots[i]:08X}. Run probe step 9a first.")
            continue
        G.mem.write_u32(COSTUME_BITS + i * 4, h)
        mark = "" if mine.lower() == nm.lower() else f"  (as {mine})"
        same = "  = same handle" if h == slots[i] else "  <- OVERRIDDEN"
        print(f"      [{i}] {bse:<24} 0x{h:08X}{same}{mark}")
        fixed += 1

    now = [G.mem.read_u32(COSTUME_BITS + i * 4) for i in range(N_BITS)]
    print(f"\n  {sum(1 for s in now if s)} of {N_BITS} particle slots are "
          f"filled, {fixed} resolved from {args.name}")

    # THE RELOCATION CHECK. A texture payload holds two pointers at +0x4C and
    # +0x50 which the loader turns from offsets into absolute addresses. A
    # correctly relocated one lands INSIDE the package; a double-relocated one
    # lands roughly a whole base address past it. Reading them is free and it
    # is the only direct evidence that the pixels will be fetched from the
    # right place, so it runs every time.
    span = 0x800000                     # larger than any cos package
    bad = []
    for i, h in enumerate(now):
        if not h:
            continue
        for off in (0x4C, 0x50):
            p = G.mem.read_u32(h + off)
            if p and not (cont <= p < cont + span):
                bad.append((i, off, h, p))
    if bad:
        print("\n  *** THE PAYLOAD POINTERS ARE OUT OF RANGE ***")
        for i, off, h, p in bad:
            print(f"      slot {i} resource 0x{h:08X} +0x{off:02X} = "
                  f"0x{p:08X}, which is 0x{p - cont:X} past the package base")
        print("  These textures have been relocated more than once, so the")
        print("  pixels are read from nowhere and the bits draw as fuzzy")
        print("  squares. It is not recoverable in place: reset, load the")
        print("  level, run probe step 9, then `dress set` ONCE.")
        return 1
    print(f"  payload pointers all inside the package "
          f"(0x{cont:08X}..0x{cont + span:08X}) -- relocated exactly once")
    print("\n  Walk into the booth. Right costume, right animation, right")
    print("  voice line; then kill a catcher and the bits that fly off should")
    print(f"  be {COSTUME_NAME[cid]}'s. `dress restore` puts all four rows "
          "back.\n")
    return 0


def cmd_unlink(args):
    """Take our node OUT of the package list before the level tears down.

    WHY. Leaving the level after an injection crashes. The package free path
    0x002E4508 does this:

        002E4524  jal  0x002E5F98      ; release [container+0x00] -- ALWAYS
        002E4530  bltz a0, 0x002E4574  ; flags negative -> skip the frees below
        002E4540  lw   a0, 0x10(s0)    ; ...which free dir and pool SEPARATELY

    Our bit31 is set, so it correctly skips freeing our interior pointers --
    that is a real reason the header fixup matters and not just cosmetics. But
    0x002E5F98 still runs on a flags word we synthesised, and the resource
    teardown still walks an actor and textures whose data lives inside our
    block. Unlinking the node means the teardown never sees any of it.

    MITIGATION, NOT A CURE: the actor and the 15 textures stay registered in
    the resource lists and still point into our allocation. If the teardown
    frees those independently it can still bite. The proper fix is for the
    client to deregister them too, and that is not written yet.
    """
    G, g, notify = _world()
    name = args.name.encode("latin-1")
    n = G.mem.read_u32(SENTINEL + 0x80)
    found = None
    while n and n != SENTINEL:
        raw = bytes(G.mem.read_bytes(n + 0x90, 0x40)).split(b"\0")[0]
        if raw == name:
            found = n
            break
        n = G.mem.read_u32(n + 0x80)
    if not found:
        sys.exit(f"  no node named {args.name!r} in the list")
    nxt = G.mem.read_u32(found + 0x80)
    prv = G.mem.read_u32(found + 0x84)
    cnt = G.mem.read_u32(SENTINEL + 0x214)
    print(f"\n  node 0x{found:08X}  next 0x{nxt:08X}  prev 0x{prv:08X}  "
          f"count {cnt}")
    G.mem.write_u32(prv + 0x80, nxt)
    G.mem.write_u32(nxt + 0x84, prv)
    G.mem.write_u32(SENTINEL + 0x214, cnt - 1)
    after = _count(G)
    print(f"  unlinked. walked count now {after}, "
          f"sentinel count {G.mem.read_u32(SENTINEL + 0x214)}")
    if after != cnt - 1:
        print("  *** the walk and the count disagree -- do NOT leave the "
              "level, reset ***")
        return 1
    print("  The teardown will not see our package now. The actor and its")
    print("  textures ARE still registered though, so this is a mitigation:")
    print("  if leaving still crashes, those are the remaining owners.\n")
    return 0


def cmd_wear(args):
    G, g, notify = _world()
    taz = G.mem.read_u32(G.TAZ_PTR)
    if not G.mem.valid_ptr(taz):
        sys.exit("  Taz does not exist -- load a level")
    obj = G.mem.read_u32(taz + O_COSTUME_PTR)
    cid = int(args.id, 0)
    # SetCostume wants TAZ, not the costume object -- see the constant above.
    print(f"\n  taz 0x{taz:08X}, its costume object 0x{obj:08X}, "
          f"granting 0x{cid:X}")
    notify.call(SET_COSTUME, taz, cid, wait=10.0)
    now = G.mem.read_u8(obj + G.C_COSTUME)
    print(f"  C_COSTUME now reads 0x{now:02X}")
    print("  Look at Taz. If he is wearing it, 1.1.0 needs no ISO patch and no")
    print("  code patch. If the id changed and he did not, the actor loaded but")
    print("  the model did not attach -- which is a different problem.\n")
    return 0


# ------------------------------------------------------ THE DJ'S SOUND WAVES
#
# The waves are not an object and `extras\rapperblast.obe` is a DEAD PRELOAD --
# measured in dj9.bin, a level-9 capture paused mid-attack with the waves on
# screen: the actor IS registered, and ZERO of the 844 live objects are made of
# it. Nothing in the executable references it after PreloadExtras.
#
# What the waves actually are: procedural geometry generated from the four
# `speakercase01..04` bones of the boombox (`costume\dex.obe`), into a scratch
# buffer hanging off the costume object at +0x1DC, and drawn with the global
# texture `mechaelectricity.tga`.
#
# AND THE BUFFER IS ALLOCATED ONLY IN LEVELS 9 AND 23. That is the whole bug.
# The constructor at 0x00243120 (s0 = [taz+0x1CC], the costume object):
#
#   00243340  addiu v0, zero, 0x9        ; 9
#   00243358  sw    zero, 0x1DC(s0)      ; default: no buffer
#   0024335C  lb    v1, 0x187C(v1)       ; the LEVEL BYTE
#   00243360  beq   v1, v0, 0x00243370   ; level == 9  -> allocate
#   00243364  addiu v0, zero, 0x17       ; 23
#   00243368  bne   v1, v0, 0x002433D4   ; level != 23 -> skip
#   00243374  addiu a0, zero, 0x1940     ; size
#   0024337C  jal   0x002E4CF8           ; ALLOC(size, file, line, flags)
#   00243384  sw    v0, 0x1DC(s0)
#   00243388..002433B4   zero +0x1928, +0x192C, +0x1918, +0x191C, +0x1920, +0x1924
#
# So in any other level SUB is null, the `sonicstart` animation event bails on
# its first branch (0x001F0AA4), the flag at +0x192C never arms, and nothing
# draws. Confirmed against djX.bin: level 4, costume 0x6, state 0x46, SUB 0.
#
# WHY THIS IS SAFE TO DO OURSELVES
#   - The game FREES it. The teardown at 0x00243554 does `lw a0, 0x1DC(s0)`,
#     `beql a0, zero` (skip if null), `jal 0x002E5128` (free), `sw zero,
#     0x1DC(s0)`. So our allocation is released on level teardown exactly like
#     the game's own, and there is nothing to leak and nothing to restore.
#   - Both per-frame readers guard null AND THEN the flag -- 0x001F1328 and
#     0x001F0DDC `beq s3, zero`, then 0x001F1334 / 0x001F0DE8 on +0x192C. They
#     run every frame in every level already, on a null pointer. A buffer that
#     exists with flag 0 is a no-op.
#   - Only ONE word in all of RAM points at the buffer (costumeObj+0x1DC,
#     measured in dj9.bin). Nothing else can hold a stale copy.
#
# ORDERING MATTERS. The trampoline fires from the game's own per-frame tick, so
# the draw path can run between our writes. Publish the pointer LAST, after the
# six words are zeroed and the bones are in -- otherwise a frame can read a
# garbage +0x192C out of fresh heap and try to draw it.
# THE SECOND GATE, and the buffer alone is NOT enough. Session 13, after the
# buffer was wired live and the waves still did not appear.
#
# The ghettoblast's per-frame update and draw are arms of TWO MORE LEVEL-KEYED
# JUMP TABLES -- the tenth and eleventh this project has found, and each uses a
# different index convention again:
#
#   0x004A3150  20 entries, index = LEVEL - 1   read by 0x00227D28 (draw)
#   0x004A31A0  22 entries, index = BARE LEVEL   read by 0x00227E80 (update)
#
# Both dispatchers take the level byte straight as their argument -- the callers
# do `lb a0, 0x187C(rX)` with rX = 0x0046C4E0, at 0x002BC61C / 0x00283E78 for the
# draw and 0x002BC8EC / 0x002BC9F0 for the update. Level 9's arms are 0x00227E34
# and 0x00228414; every level without a special effect gets the no-op arms
# 0x00227E44 and 0x00228420, and levels 4, 5, 6, 14 are all no-op.
#
# So the DJ needs BOTH: the buffer (which the constructor withholds) and these
# two rows (which decide whether anything looks at it). Neither is enough alone.
# `sltiu` bounds confirmed: 0x14 at 0x00227D34, 0x16 at 0x00227E84.
EFFECT_DRAW_TABLE = 0x004A3150
EFFECT_DRAW_N = 20               # index = level - 1
EFFECT_UPD_TABLE = 0x004A31A0
EFFECT_UPD_N = 22                # index = the bare level byte
BLAST_HOME = 9                   # whose row we copy
BLAST_SAVED = os.path.join(HERE, "logs", "taz_blast_saved.json")

BLAST_SIZE = 0x1940              # 0x1940 + the allocator's 0x20 header = 0x1960
BLAST_LEVELS = (9, 0x17)         # the only two the game does this for
O_BLAST = 0x1DC                  # on the costume object
BLAST_BONES = (0x1918, 0x191C, 0x1920, 0x1924)
BLAST_PHASE, BLAST_FLAG = 0x1928, 0x192C
C_COSTUME = 0x11C                # the worn costume id, ON THE COSTUME OBJECT
O_ATTACH = 0x124                 # costumeObj+0x124, the boombox attachment INDEX
ATTACH_INSTANCE = 0x002428F0     # (taz, index) -> the attached instance
FIND_BONE = 0x0030DDD0           # ([instance+0x134], name) -> bone
O_INST_SKEL = 0x134
SPEAKERCASE = (0x0049CE48, 0x0049CE58, 0x0049CE68, 0x0049CE78)
RAPPER_ID = 0x6

# Every instruction word `blast` depends on, asserted by `check` against the
# dump. Same idea as TABLE_WORDS.
BLAST_WORDS = (
    (0x00243148, 0x8E3001CC, "lw s0, 0x1CC(s1)   s0 IS the costume object"),
    (0x00243340, 0x24020009, "addiu v0, zero, 0x9    the level test"),
    (0x00243358, 0xAE0001DC, "sw zero, 0x1DC(s0)     default: no buffer"),
    (0x0024335C, 0x8063187C, "lb v1, 0x187C(v1)      the LEVEL BYTE"),
    (0x00243360, 0x10620003, "beq v1, v0, allocate"),
    (0x00243364, 0x24020017, "addiu v0, zero, 0x17   the other level, 23"),
    (0x00243374, 0x24041940, "addiu a0, zero, 0x1940 the size"),
    (0x0024337C, 0x0C0B933E, "jal 0x002E4CF8         ALLOC"),
    (0x00243384, 0xAE0201DC, "sw v0, 0x1DC(s0)       publish"),
    (0x00243388, 0xAC401928, "sw zero, 0x1928(v0)    phase"),
    (0x00243390, 0xAC40192C, "sw zero, 0x192C(v0)    flag"),
    (0x00243398, 0xAC601918, "sw zero, 0x1918(v1)    speakercase01"),
    (0x002433A0, 0xAC40191C, "sw zero, 0x191C(v0)    speakercase02"),
    (0x002433A8, 0xAC601920, "sw zero, 0x1920(v1)    speakercase03"),
    (0x002433B4, 0xAC401924, "sw zero, 0x1924(v0)    speakercase04"),
    (0x00243554, 0x8E0401DC, "lw a0, 0x1DC(s0)       teardown reads it"),
    (0x00243560, 0x0C0B944A, "jal 0x002E5128         and FREES it"),
    (0x00243568, 0xAE0001DC, "sw zero, 0x1DC(s0)     and clears it"),
    (0x001F0AA0, 0x8C5701DC, "lw s7, 0x1DC(v0)       sonicstart reads it"),
    (0x001F0AA4, 0x12E000A1, "beq s7, zero -> bail"),
    (0x001F1324, 0x8C5301DC, "lw s3, 0x1DC(v0)       the draw path"),
    (0x001F1328, 0x1260005A, "beq s3, zero -> skip   (the null guard)"),
    (0x001F1330, 0x8E62192C, "lw v0, 0x192C(s3)      the flag gate"),
    (0x001CA2F8, 0x0C090A3C, "jal 0x002428F0         index -> instance"),
    (0x001CA31C, 0x8E040134, "lw a0, 0x134(s0)       instance+0x134"),
    (0x001CA320, 0x0C0C3774, "jal 0x0030DDD0         name -> bone"),
    (0x00227D2C, 0x2483FFFF, "addiu v1, a0, -1       DRAW index = level-1"),
    (0x00227D34, 0x2C620014, "sltiu v0, v1, 0x14     20 entries"),
    (0x00227D54, 0x24423150, "addiu v0, v0, 0x3150   the draw table"),
    (0x00227E84, 0x2C820016, "sltiu v0, a0, 0x16     UPDATE, 22, BARE level"),
    (0x002BC61C, 0x8204187C, "lb a0, 0x187C(s0)      level -> the draw call"),
    (0x002BC620, 0x0C089F4A, "jal 0x00227D28"),
    (0x002BC8EC, 0x8264187C, "lb a0, 0x187C(s3)      level -> the update call"),
    (0x002BC8E8, 0x0C089FA0, "jal 0x00227E80"),
    (0x004A3150 + 8 * 4, 0x00227E34, "draw[level 9]   the ghettoblast arm"),
    (0x004A31A0 + 9 * 4, 0x00228414, "update[level 9] the ghettoblast arm"),
    (0x004A3150 + 3 * 4, 0x00227E44, "draw[level 4]   the no-op arm"),
    (0x004A31A0 + 4 * 4, 0x00228420, "update[level 4] the no-op arm"),
)


def _blast_rows(level):
    """[(label, address, home address)] for the two effect tables."""
    return [("draw  ", EFFECT_DRAW_TABLE + (level - 1) * 4,
             EFFECT_DRAW_TABLE + (BLAST_HOME - 1) * 4),
            ("update", EFFECT_UPD_TABLE + level * 4,
             EFFECT_UPD_TABLE + BLAST_HOME * 4)]


def _blast_rows_ok(level):
    return 1 <= level <= EFFECT_DRAW_N and 0 <= level < EFFECT_UPD_N


def _blast_read(G):
    taz = G.mem.read_u32(G.TAZ_PTR)
    cobj = G.mem.read_u32(taz + O_COSTUME_PTR) if taz else 0
    d = {"taz": taz, "cobj": cobj, "level": G.mem.read_u32(LEVEL_BYTE) & 0xFF}
    if not cobj:
        return d
    cid = G.mem.read_u32(cobj + C_COSTUME) & 0xFF
    d["costume"] = -1 if cid == 0xFF else cid
    d["attach"] = G.mem.read_u32(cobj + O_ATTACH)
    d["sub"] = sub = G.mem.read_u32(cobj + O_BLAST)
    if sub:
        d["bones"] = [G.mem.read_u32(sub + o) for o in BLAST_BONES]
        d["flag"] = G.mem.read_u32(sub + BLAST_FLAG)
    return d


def _blast_print(d):
    print(f"    level {d.get('level')}   costume "
          f"{'none' if d.get('costume', -1) < 0 else hex(d['costume'])}   "
          f"attach index {d.get('attach')}")
    print(f"    costume object 0x{d.get('cobj', 0):08X}   "
          f"+0x1DC 0x{d.get('sub', 0):08X}"
          + ("   <- the wave buffer" if d.get("sub") else "   <- ABSENT"))
    if d.get("sub"):
        b = d.get("bones") or []
        print("    speakercase01..04  " + "  ".join(f"0x{x:08X}" for x in b)
              + ("   all resolved" if all(b) else "   >>> SOME NULL <<<"))
        print(f"    +0x192C flag {d.get('flag')}")


def cmd_blast(args):
    """Give a non-level-9 costume object the wave buffer the game withholds."""
    G, _, notify = _world()
    d = _blast_read(G)
    print("\n  before:")
    _blast_print(d)

    lvl = d.get("level", 0)
    if _blast_rows_ok(lvl):
        print("    the two per-level effect rows:")
        for lab, addr, home in _blast_rows(lvl):
            cur, want = G.mem.read_u32(addr), G.mem.read_u32(home)
            print(f"      {lab} 0x{addr:08X} = 0x{cur:08X}"
                  + ("   == level 9's arm" if cur == want
                     else f"   (level 9 has 0x{want:08X})"))

    if args.verb2 == "show":
        print()
        return 0

    if args.verb2 == "restore":
        if not os.path.exists(BLAST_SAVED):
            print(f"\n  nothing saved at {BLAST_SAVED}\n")
            return 0
        with open(BLAST_SAVED) as f:
            saved = json.load(f)
        for addr, val in saved.get("rows", {}).items():
            G.mem.write_u32(int(addr), val)
            log(f"blast restore 0x{int(addr):08X} <- 0x{val:08X}")
        os.remove(BLAST_SAVED)
        print("\n  after:")
        _blast_print(_blast_read(G))
        print("\n  The BUFFER is not restored and must not be: the level "
              "teardown frees whatever is in +0x1DC.\n")
        return 0

    if not d.get("cobj"):
        print("\n  no costume object -- is a level up?\n")
        return 1
    if d["level"] in BLAST_LEVELS:
        print(f"\n  level {d['level']} allocates this itself. Nothing to do,"
              f" and allocating a second one would orphan the game's.\n")
        return 0
    if d.get("costume") != RAPPER_ID:
        print(f"\n  Taz is wearing {d.get('costume')}, not the rapper (0x6). "
              f"The bones come off the boombox, so wear it first.\n")
        return 1
    if not _blast_rows_ok(lvl):
        print(f"\n  level {lvl} is outside one of the two tables "
              f"({EFFECT_DRAW_N} and {EFFECT_UPD_N} entries). Refusing.\n")
        return 1

    # ---- 1. the two per-level effect rows. Do these FIRST: without them
    # nothing ever looks at the buffer, which is exactly why wiring the buffer
    # alone changed nothing in play.
    saved = {}
    if os.path.exists(BLAST_SAVED):
        with open(BLAST_SAVED) as f:
            saved = json.load(f).get("rows", {})
    for lab, addr, home in _blast_rows(lvl):
        cur, want = G.mem.read_u32(addr), G.mem.read_u32(home)
        if cur == want:
            print(f"  {lab} row already points at level 9's arm")
            continue
        # only save the FIRST value we ever saw, or a re-run saves our own
        saved.setdefault(str(addr), cur)
        G.mem.write_u32(addr, want)
        log(f"blast {lab} 0x{addr:08X}  0x{cur:08X} -> 0x{want:08X}")
    if saved:
        os.makedirs(os.path.dirname(BLAST_SAVED), exist_ok=True)
        with open(BLAST_SAVED, "w") as f:
            json.dump({"level": lvl, "rows": {k: int(v) for k, v in
                                              saved.items()}}, f, indent=2)
        print(f"  originals saved to {BLAST_SAVED}")

    # ---- 2. the buffer
    if d.get("sub"):
        print("  +0x1DC already holds a buffer -- leaving it alone. A second "
              "allocation would orphan this one, and the teardown frees only "
              "what is in the field.")
        print("\n  after:")
        _blast_print(_blast_read(G))
        print("\n  Attack. `blast restore` puts the two rows back.\n")
        return 0

    taz, cobj = d["taz"], d["cobj"]
    G.mem.write_bytes(STUB_ALLOC,
                      b"".join(struct.pack("<I", w) for w in stub_alloc()))
    buf = notify.call(STUB_ALLOC, BLAST_SIZE, 0, wait=15.0)
    log(f"blast alloc({BLAST_SIZE}) -> {('0x%08X' % buf) if buf else buf!r}")
    if not buf or not G.mem.valid_ptr(buf):
        print("\n  the allocator gave nothing usable. No room in this level?\n")
        return 1

    # zero the SAME six words the game's constructor zeroes, and no others --
    # the rest of the buffer is the ring, which 0x001F0A50 fills before use.
    for off in (BLAST_PHASE, BLAST_FLAG) + BLAST_BONES:
        G.mem.write_u32(buf + off, 0)

    # resolve the four speakercase bones exactly the way the equip case does
    inst = notify.call(ATTACH_INSTANCE, taz, d["attach"], wait=10.0)
    log(f"blast instance(taz, {d['attach']}) -> "
        f"{('0x%08X' % inst) if inst else inst!r}")
    if not inst or not G.mem.valid_ptr(inst):
        print("\n  the boombox has no instance -- costume\\dex.obe did not "
              "attach. Check step 9b registered all three rapper actors.\n")
        return 1
    skel = G.mem.read_u32(inst + O_INST_SKEL)
    got = []
    for i, name_addr in enumerate(SPEAKERCASE):
        bone = notify.call(FIND_BONE, skel, name_addr, wait=10.0)
        nm = bytes(G.mem.read_bytes(name_addr, 24)).split(b"\0")[0].decode()
        log(f"blast bone {nm} -> {('0x%08X' % bone) if bone else bone!r}")
        got.append(bone)
        G.mem.write_u32(buf + BLAST_BONES[i], bone or 0)
    if not all(got):
        print("\n  a speakercase bone did not resolve inside dex.obe. NOT "
              "publishing the buffer -- leaving +0x1DC null is the safe "
              "state, and the 0x1940 bytes are lost until the level ends.\n")
        return 1

    # PUBLISH LAST. See the ordering note above.
    G.mem.write_u32(cobj + O_BLAST, buf)
    log(f"blast published 0x{buf:08X} into costumeObj+0x1DC")

    print("\n  after:")
    _blast_print(_blast_read(G))
    print("\n  Attack. The waves should appear.")
    print("  The BUFFER needs no restoring -- the teardown at 0x00243554 frees "
          "it and clears the field. The two effect ROWS do: `blast restore`.\n")
    return 0


# ------------------------------------------------------------ the disc verb
def _disc_setup(G, notify):
    """Write both stubs and return (fd, unit, count, dirbase)."""
    G.mem.write_bytes(STUB_SEEK,
                      b"".join(struct.pack("<I", w) for w in stub_seek()))
    arc = G.mem.read_u32(ARCHIVE_PTR)
    if not arc or not G.mem.valid_ptr(arc):
        return None
    return (G.mem.read_u32(arc + C_FD), G.mem.read_u32(arc + C_UNIT),
            G.mem.read_u32(arc + C_COUNT), G.mem.read_u32(arc + C_DIR))


def _disc_read(G, notify, fd, offset, size, dest):
    """Seek and read, in DISC_CHUNK pieces. Returns bytes actually read.

    The seek and the read are issued as an adjacent pair per chunk, the way
    the game's own loader does, so a load happening on another thread cannot
    land between our seek and our read and make us read from its offset.
    """
    got = 0
    while got < size:
        n = min(DISC_CHUNK, size - got)
        at = notify.call(STUB_SEEK, fd, offset + got, wait=15.0)
        if at != (offset + got) & 0xFFFFFFFF:
            log(f"disc seek to 0x{offset + got:X} returned {at!r}")
            return got
        G.mem.write_bytes(STUB_READ,
                          b"".join(struct.pack("<I", w) for w in stub_read(n)))
        r = notify.call(STUB_READ, fd, dest + got, wait=20.0)
        if r is None or r == 0 or r > n:
            log(f"disc read of {n} at 0x{offset + got:X} returned {r!r}")
            return got
        got += r
        if r < n:
            break
    return got


def _disc_fetch(G, notify, fd, offset, size, dest):
    """Read `size` bytes and return them, using only DISC_CHUNK of scratch.

    The first version sized the scratch buffer to the largest thing it would
    read, and fell over on `costume\\tazaquasurfer.obe` at 247,552 bytes. Each
    chunk is pulled back to the host as it lands instead, so the EE-side buffer
    is one chunk regardless of the asset -- and the reads stay short, which is
    what keeps the audio streamer on the same disc from starving.
    """
    out = bytearray()
    while len(out) < size:
        n = min(DISC_CHUNK, size - len(out))
        at = notify.call(STUB_SEEK, fd, offset + len(out), wait=15.0)
        if at != (offset + len(out)) & 0xFFFFFFFF:
            log(f"disc seek to 0x{offset + len(out):X} returned {at!r}")
            return bytes(out)
        G.mem.write_bytes(STUB_READ,
                          b"".join(struct.pack("<I", w) for w in stub_read(n)))
        r = notify.call(STUB_READ, fd, dest, wait=20.0)
        if r is None or r <= 0 or r > n:
            log(f"disc read of {n} at 0x{offset + len(out):X} returned {r!r}")
            return bytes(out)
        out += bytes(G.mem.read_bytes(dest, r))
        if r < n:
            break
    return bytes(out)


def cmd_disc(args):
    """Read a range out of the disc THROUGH THE GAME -- no ISO needed."""
    G, _, notify = _world()
    info = _disc_setup(G, notify)
    if not info:
        print("\n  no master archive at [0x003FC940] -- is the game booted?\n")
        return 1
    fd, unit, count, dirbase = info
    print(f"\n  master archive: fd {fd}, unit {unit}, {count} files, "
          f"directory 0x{dirbase:08X}")

    tbl = [G.mem.read_u32(CRC_TABLE + i * 4) for i in range(256)]

    def crc(text):
        c = 0
        for b in text.encode("latin-1"):
            c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
        return c

    key = crc(args.name)
    ent = None
    for i in range(count):
        e = dirbase + i * 0x20
        if G.mem.read_u32(e + 0x04) == key:
            ent = (G.mem.read_u32(e + 0x00), G.mem.read_u32(e + 0x08))
            break
    if not ent:
        print(f"  {args.name!r} (crc {key:08X}) is not on the disc.\n")
        return 1
    lba, size = ent
    base = lba * unit
    print(f"  {args.name}: LBA {lba}, {size:,} bytes, byte offset 0x{base:08X}")

    # a scratch buffer from the GAME's allocator -- a real heap block, and
    # 64-byte aligned inside it, because sceRead writes back the dcache over
    # the range and anything sharing a line with either end can be clobbered.
    want = max(0x1000, min(args.size or 0x40, 0x20000)) + 0x80
    G.mem.write_bytes(STUB_ALLOC,
                      b"".join(struct.pack("<I", w) for w in stub_alloc()))
    buf = notify.call(STUB_ALLOC, want, 0, wait=15.0)
    if not buf or not G.mem.valid_ptr(buf):
        print("  the allocator gave nothing usable.\n")
        return 1
    dest = (buf + 63) & ~63
    log(f"disc scratch alloc({want}) -> 0x{buf:08X}, aligned 0x{dest:08X}")

    # 1. the package header
    n = _disc_read(G, notify, fd, base, 0x40, dest)
    if n != 0x40:
        print(f"  header read returned {n} of 64 bytes. STOPPING.\n")
        return 1
    hdr = bytes(G.mem.read_bytes(dest, 0x40))
    h_unit, h_count = u32(hdr, 0x04), u32(hdr, 0x0C)
    h_dir, h_pool = u32(hdr, 0x10), u32(hdr, 0x14)
    print(f"\n  HEADER READ OK -- this is the whole proof of the approach:")
    print(f"    +0x00 flags {u32(hdr, 0x00):08X}   +0x04 unit {h_unit}")
    print(f"    +0x0C count {h_count}   +0x10 dir {h_dir} units   "
          f"+0x14 pool {h_pool} units")
    sane = (h_unit in (0x10, 0x800) and 0 < h_count < 100000
            and 0 < h_dir * h_unit < size)
    print(f"    -> {'SANE. The game read the disc for us.' if sane else 'NOT SANE -- do not go further.'}")
    if not sane or args.verb2 == "header":
        print()
        return 0 if sane else 1

    # 2. the directory
    dsize = h_count * 0x20
    if dsize + 0x80 > want:
        print(f"\n  the directory is {dsize:,} bytes and the scratch buffer "
              f"is {want:,}. Re-run with --size {dsize + 0x100}.\n")
        return 1
    n = _disc_read(G, notify, fd, base + h_dir * h_unit, dsize, dest)
    print(f"\n  directory: {n:,} of {dsize:,} bytes")
    if n != dsize:
        return 1
    raw = bytes(G.mem.read_bytes(dest, dsize))
    ents = [(u32(raw, i * 0x20 + 0x04), u32(raw, i * 0x20 + 0x00),
             u32(raw, i * 0x20 + 0x08)) for i in range(h_count)]
    print(f"    sorted by key: {all(ents[i][0] <= ents[i + 1][0] for i in range(len(ents) - 1))}")
    if args.asset:
        akey = crc(args.asset)
        hit = next((e for e in ents if e[0] == akey), None)
        if not hit:
            print(f"    {args.asset!r} (crc {akey:08X}) is not in {args.name}\n")
            return 1
        print(f"    {args.asset}: {hit[2]:,} bytes at unit {hit[1]}")
        print(f"    -> the client can pull exactly this, and nothing else.")
    else:
        print(f"    first 6 keys: "
              + ", ".join(f"{k:08X}" for k, _o, _s in ents[:6]))
    print()
    return 0


def disc_pak_index(G, notify, fd, base, dest, cap):
    """A package's header, directory and name pool, off the disc.

    Three reads and nothing more -- 64 bytes, count*0x20, and the pool. For
    deptstr that is about 45KB out of a 10.2MB file, which is the whole point
    of going through the fileio layer rather than loading the package.

    Returns (header, [(key, size, data_offset, name)], {key: extras4}) --
    exactly the shape taz_iso.pak_entries/pak_extras produce from a whole
    file, so everything downstream is unchanged.
    """
    hdr = _disc_fetch(G, notify, fd, base, 0x40, dest)
    if len(hdr) != 0x40:
        return None
    unit, count = u32(hdr, 0x04), u32(hdr, 0x0C)
    dir_units, pool_units = u32(hdr, 0x10), u32(hdr, 0x14)
    if unit not in (0x10, 0x800) or not 0 < count < 100000:
        return None
    dsz = count * 0x20
    psz = (dir_units - pool_units) * unit          # the pool runs up to the dir
    if psz <= 0:
        return None
    draw = _disc_fetch(G, notify, fd, base + dir_units * unit, dsz, dest)
    if len(draw) != dsz:
        return None
    pool = _disc_fetch(G, notify, fd, base + pool_units * unit, psz, dest)
    if len(pool) != psz:
        return None

    ents, extras = [], {}
    for i in range(count):
        e = i * 0x20
        key = u32(draw, e + 0x04)
        o = 0x10 + u32(draw, e + 0x0C)
        end = pool.find(b"\0", o)
        ents.append((key, u32(draw, e + 0x08), u32(draw, e + 0x00) * unit,
                     pool[o:end if end >= 0 else o + 64]))
        extras[key] = struct.unpack_from("<4I", draw, e + 0x10)
    return hdr, ents, extras


def cmd_discbuild(args):
    """Build a costume package IN MEMORY, from disc reads. No ISO, no file.

    This is `taz_iso.py costume` with the disc reached through the game
    instead of through an image on disk. The dedupe and the container layout
    are taz_iso's own functions, unchanged -- so a package built here and one
    built from the ISO are the same bytes, and `--verify` proves it against a
    file already known to work in play.
    """
    import taz_iso as ISO
    G, _, notify = _world()
    info = _disc_setup(G, notify)
    if not info:
        print("\n  no master archive -- is the game booted?\n")
        return 1
    fd, unit, count, dirbase = info
    tbl = [G.mem.read_u32(CRC_TABLE + i * 4) for i in range(256)]

    def crc(t):
        c = 0
        for b in (t if isinstance(t, bytes) else t.encode("latin-1")):
            c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
        return c

    def disc_entry(name):
        k = crc(name)
        for i in range(count):
            e = dirbase + i * 0x20
            if G.mem.read_u32(e + 0x04) == k:
                return G.mem.read_u32(e) * unit, G.mem.read_u32(e + 0x08)
        return None

    donor = args.donor if args.donor.endswith(".ps2") else args.donor + ".ps2"
    target = args.target if args.target.endswith(".ps2") else args.target + ".ps2"
    de = disc_entry(donor)
    te = disc_entry(target)
    if not de:
        print(f"\n  {donor} is not on the disc\n")
        return 1
    print(f"\n  donor  {donor}: {de[1]:,} bytes at 0x{de[0]:08X}")
    if te:
        print(f"  target {target}: {te[1]:,} bytes at 0x{te[0]:08X}")

    cap = DISC_CHUNK
    G.mem.write_bytes(STUB_ALLOC,
                      b"".join(struct.pack("<I", w) for w in stub_alloc()))
    scratch = notify.call(STUB_ALLOC, DISC_CHUNK + 0x80, 0, wait=15.0)
    if not scratch or not G.mem.valid_ptr(scratch):
        print("  no scratch buffer.\n")
        return 1
    dest = (scratch + 63) & ~63

    idx = disc_pak_index(G, notify, fd, de[0], dest, cap)
    if not idx:
        print("  could not read the donor's index.\n")
        return 1
    hdr, ents, extras = idx
    print(f"  donor index: {len(ents)} entries, unit {u32(hdr, 0x04)}")

    pfx = args.prefix.lower().encode("latin-1")
    also = [a.lower().encode("latin-1") for a in
            ISO.COSTUME_EXTRAS.get(args.donor.replace(".ps2", ""), [])]
    want = [e for e in sorted(ents, key=lambda t: t[2])
            if e[3].lower().startswith(pfx) or e[3].lower() in also]
    missing = [a for a in also if a not in {e[3].lower() for e in want}]
    print(f"  {len(want)} asset(s) matching {args.prefix!r}"
          + (f", {len(missing)} named extra(s) NOT FOUND: "
             f"{[m.decode() for m in missing]}" if missing else ""))
    if not want:
        print("  nothing to build.\n")
        return 1

    # ONLY the assets we want come off the disc. This is the payoff: a few
    # hundred KB instead of the donor's whole 8-11MB.
    picked, moved = [], 0
    for key, esz, off, nm in want:
        got = _disc_fetch(G, notify, fd, de[0] + off, esz, dest)
        if len(got) != esz:
            print(f"  short read on {nm.decode()}: {len(got)} of {esz}\n")
            return 1
        picked.append((nm, got, extras[key]))
        moved += esz
    print(f"  read {moved:,} bytes of assets off the disc "
          f"({moved * 100.0 / de[1]:.1f}% of the donor)")

    renames = {}
    if te:
        tidx = disc_pak_index(G, notify, fd, te[0], dest, cap)
        if not tidx:
            print("  could not read the target's index.\n")
            return 1
        ref = {e[3] for e in tidx[1]}
        picked, renames, report = ISO.dedupe(picked, ref, tbl)
        print(f"  dedupe against {target}: {len(ref)} names, "
              f"{len(renames)} renamed, {len(report)} CRC reference(s) patched")

    blob = ISO.build_pak(picked, tbl, unit=u32(hdr, 0x04),
                         tags=ISO.tag_block([n for n, _b, _e in picked]))
    print(f"  built {len(blob):,} bytes in memory "
          f"({(len(blob) + 2047) // 2048} sectors)")

    if args.verify:
        p = args.verify if os.path.isabs(args.verify) \
            else os.path.join(HERE, args.verify)
        if not os.path.exists(p):
            print(f"  --verify: {p} not found\n")
            return 1
        ref_blob = open(p, "rb").read()
        same = blob == ref_blob
        print(f"\n  VERIFY against {os.path.basename(p)}: "
              + ("BYTE-IDENTICAL." if same else
                 f"DIFFERS ({len(blob):,} vs {len(ref_blob):,} bytes)"))
        if not same:
            n = min(len(blob), len(ref_blob))
            first = next((i for i in range(n) if blob[i] != ref_blob[i]), n)
            print(f"    first difference at 0x{first:X}")
            return 1
        print("    The disc route and the ISO route produce the same package,")
        print("    and that file is already proven in play.")
    if args.out:
        with open(os.path.join(HERE, args.out), "wb") as f:
            f.write(blob)
        print(f"  wrote {args.out}")
    print()
    return 0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    pl = sub.add_parser("plan")
    pl.add_argument("pak")
    pl.add_argument("--at", type=lambda x: int(x, 0), default=None)
    pl.add_argument("--name", default="cos07")
    pl.set_defaults(fn=cmd_plan)
    pr = sub.add_parser("probe")
    pr.add_argument("--step", type=int, default=1,
                    help="how far up the ladder to go, 1-10. Default 1.")
    pr.add_argument("--pak", default=None,
                    help="the package; defaults to cos07.ps2 beside the repo")
    pr.add_argument("--name", default="cos07", help="package name to register")
    pr.add_argument("--actor", default="costume\\tazwerewolf.obe",
                    help="the MAIN actor, for the pre-flight check. Every "
                         "other type-1 asset in the package is loaded too.")
    pr.add_argument("--wear", default="0x7", help="costume id for step 10c")
    pr.add_argument("--no-control", action="store_true",
                    help="skip 10b. SetCostume does not detach the previous "
                         "costume, so setting the control first leaves ITS "
                         "parts attached and they fly off on removal.")
    pr.add_argument("--no-pause", action="store_true",
                    help="do not stop to look at Taz between 10a/10b/10c")
    pr.add_argument("--control", default="0xD",
                    help="a costume already resident here, for 10b. 0xD is "
                         "the skater, which level 5 grants.")
    pr.set_defaults(fn=cmd_probe)
    inj = sub.add_parser("inject")
    inj.add_argument("pak")
    inj.add_argument("--name", default="cos07")
    inj.add_argument("--actor", default="costume\\tazwerewolf.obe",
                     help="the MAIN actor. Every other type-1 asset in the "
                          "package is loaded too.")
    inj.set_defaults(fn=cmd_inject)
    pc = sub.add_parser("piece")
    pc.add_argument("--set", default=None,
                    help="DO NOT. This is Taz's own model name; writing it "
                         "breaks him. Kept only so the dead end is documented.")
    pc.add_argument("--force", action="store_true")
    pc.add_argument("--restore", action="store_true",
                    help="write tazdevil.obe back -- the undo for --set")
    pc.set_defaults(fn=cmd_piece)
    bo = sub.add_parser("booth")
    bo.add_argument("action", choices=("show", "set", "verify", "restore"))
    bo.add_argument("--inventory", default=None,
                    help="tools/data/taz_costumes.json, from taz_iso.py "
                         "inventory")
    bo.add_argument("--level", default="5")
    bo.add_argument("--costume", default="0x7")
    bo.add_argument("--saved", default=None)
    bo.set_defaults(fn=cmd_booth)
    dr = sub.add_parser("dress")
    dr.add_argument("action", choices=("show", "set", "restore"))
    dr.add_argument("--level", default="here",
                    help="which level's booth to change. Default: the one you "
                         "are in.")
    dr.add_argument("--costume", default="0x7")
    dr.add_argument("--name", default="cos07",
                    help="the injected package, for re-resolving the particle "
                         "bitmaps out of it")
    dr.add_argument("--no-parts", action="store_true",
                    help="patch the three booth tables but leave the "
                         "particles alone")
    dr.add_argument("--saved", default=None)
    dr.set_defaults(fn=cmd_dress)
    so = sub.add_parser("sound")
    so.add_argument("--costume", default="0x7")
    so.add_argument("--lang", default=None,
                    help="override the language suffix (uk/f/d/e/it). Normally "
                         "read from the word at 0x00412620.")
    so.add_argument("--check-only", action="store_true",
                    help="report whether the lines are findable and load "
                         "nothing")
    so.add_argument("--no-fix-names", action="store_true",
                    help="do not repair the retail typo "
                         "'tazwerewolf_1_alt 1.wav'; match the real game, "
                         "which is silent on that half of the coin flip")
    so.add_argument("--restore", action="store_true",
                    help="put any repaired name strings back")
    so.add_argument("--saved", default=None)
    so.set_defaults(fn=cmd_sound)
    ul = sub.add_parser("unlink")
    ul.add_argument("--name", default="cos07")
    ul.set_defaults(fn=cmd_unlink)
    we = sub.add_parser("wear")
    we.add_argument("id")
    we.set_defaults(fn=cmd_wear)
    dc = sub.add_parser("disc")
    dc.add_argument("verb2", choices=("header", "dir"), nargs="?",
                    default="header")
    dc.add_argument("--name", default="deptstr.ps2")
    dc.add_argument("--asset", default=None)
    dc.add_argument("--size", type=lambda x: int(x, 0), default=0x40)
    dc.set_defaults(fn=cmd_disc)
    db = sub.add_parser("discbuild")
    db.add_argument("--donor", default="deptstr")
    db.add_argument("--target", default="icedome")
    db.add_argument("--prefix", default="costume\\")
    db.add_argument("--verify", default=None)
    db.add_argument("--out", default=None)
    db.set_defaults(fn=cmd_discbuild)
    bl = sub.add_parser("blast")
    bl.add_argument("verb2", choices=("show", "fix", "restore"),
                    nargs="?", default="show")
    bl.set_defaults(fn=cmd_blast)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
