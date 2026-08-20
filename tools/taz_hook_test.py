#!/usr/bin/env python3
r"""taz_hook_test.py -- drive worlds/tazwanted/costume_inject.py OFFLINE.

    py -3.13 tools\taz_hook_test.py

No emulator. Needs `ee_dump.bin`; the full-fidelity build case also wants
`aqua.ps2`, `deptstr.ps2` and `cos05.ps2`, and SKIPS LOUDLY without them.

WHY THIS FILE EXISTS AT ALL
---------------------------
The house rule earned three bugs in one session: **write the harness first,
and keep the fake no more capable than the real thing.** `taz_costume_watch.py`
once called `mem.read_f32`, which its fake had and `pcsx2_mem` does not. Every
offline test passed -- because the fake was MORE capable than the real thing --
and it died at the emulator on an AttributeError.

So `FakeMem` below implements EXACTLY `costume_inject.LIVE_MEM_API` and
nothing else, `check` asserts every one of those names is really defined in
`worlds/tazwanted/pcsx2_mem.py`, and it asserts the module calls nothing else.

WHAT IS PROVED HERE
-------------------
  1. the constants mirrored out of tools/taz_inject.py still agree with it,
     parsed from its source -- the same guard `costume_tables_agree()` puts on
     the costume tables, for the same reason
  2. the ported package format is byte-for-byte the same code path taz_iso.py
     uses, checked by rebuilding a real package with both
  3. a full injection against a fake PINE and a fake disc produces a package
     BYTE-IDENTICAL to `cos05.ps2`, which is already proven in play
  4. the ORDER: every texture is loaded before any actor, and the node is
     registered before either
  5. every abort path unwinds completely -- no table row, no effect row and no
     package node is left behind
  6. each of those checks is MUTATION TESTED: broken deliberately, and watched
     to fail, before being believed
"""

import ast
import os
import re
import struct
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT as HERE, WORLD                      # noqa: E402

_fails = 0
FAKE_HEAP = 0x00D00000


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}"
          + (f"   [{note}]" if note else ""))
    return ok


def bump():
    """Count a failure that is not a `check` -- a skip that should not be."""
    global _fails
    _fails += 1


def world():
    """Import the world's modules the way every live tool has to."""
    import importlib.util
    pkg = types.ModuleType("tazworld")
    pkg.__path__ = [WORLD]
    sys.modules["tazworld"] = pkg
    out = {}
    for nm in ("_imports", "logic", "costume_inject"):
        spec = importlib.util.spec_from_file_location(
            "tazworld." + nm, os.path.join(WORLD, nm + ".py"))
        m = importlib.util.module_from_spec(spec)
        sys.modules["tazworld." + nm] = m
        setattr(pkg, nm, m)
        spec.loader.exec_module(m)
        out[nm] = m
    return out["costume_inject"], out["logic"]


# ===========================================================================
#  THE FAKE. Exactly as capable as pcsx2_mem, and not one function more.
# ===========================================================================
class FakeMem:
    def __init__(self, blob):
        self.d = bytearray(blob)
        self.writes = []

    def _room(self, a, n):
        if a + n > len(self.d):
            self.d.extend(b"\0" * (a + n - len(self.d)))

    def read_u8(self, a):
        return self.d[a] if a < len(self.d) else 0

    def read_u32(self, a):
        return struct.unpack_from("<I", self.d, a)[0] \
            if a + 4 <= len(self.d) else 0

    def read_bytes(self, a, n):
        return bytes(self.d[a:a + n])

    def write_u32(self, a, v):
        self._room(a, 4)
        struct.pack_into("<I", self.d, a, v & 0xFFFFFFFF)
        self.writes.append((a, v & 0xFFFFFFFF))

    def write_bytes(self, a, b):
        self._room(a, len(b))
        self.d[a:a + len(b)] = b

    def valid_ptr(self, p):
        return 0x00100000 <= p < 0x02000000


def run_mips(mem, words, base, a0, a1, call, limit=200000):
    """EXECUTE the batch runner's own bytes. Delay slots and all.

    Not a model of what the stub is meant to do -- that would pass whatever
    the stub actually did. This decodes the words `stub_batch` emits and runs
    them, so a wrong branch offset, a register saved as 32 bits that should
    have been 128, or a `t0` clobbered across the call all show up here rather
    than in the emulator.

    `jalr` is where the fiction stops: the functions it reaches are the game's
    and cannot be run, so the delay slot is executed, `call(fn, a0, a1)` is
    asked for the answer, and execution carries on after it. Everything else
    is real.

    Returns v0, the way the trampoline reads it.
    """
    reg = [0] * 32
    reg[4], reg[5] = a0 & 0xFFFFFFFF, a1 & 0xFFFFFFFF
    reg[29] = 0x01FE0000                 # a stack, 16-byte aligned, unused
    DONE = 0xFFFFFFFC                    # the sentinel `jr ra` comes back to
    reg[31] = DONE

    def m32(v):
        return v & 0xFFFFFFFF

    def sext(i):
        return i - 0x10000 if i & 0x8000 else i

    def at(pc):
        i = (pc - base) // 4
        if not 0 <= i < len(words):
            raise AssertionError(f"the stub ran off its own end at 0x{pc:08X}")
        return words[i]

    pc = base
    for _ in range(limit):
        if pc == DONE:
            return reg[2]
        w = at(pc)
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        rd, sa, fn = (w >> 11) & 31, (w >> 6) & 31, w & 0x3F
        imm, targ = w & 0xFFFF, (w & 0x03FFFFFF) << 2
        nxt = pc + 4
        if op == 0 and fn == 0x00:                       # sll (nop when 0)
            if w:
                reg[rd] = m32(reg[rt] << sa)
        elif op == 0 and fn == 0x21:                     # addu
            reg[rd] = m32(reg[rs] + reg[rt])
        elif op == 0 and fn == 0x2D:                     # daddu, ie. move
            reg[rd] = m32(reg[rs] + reg[rt])
        elif op == 0x09:                                 # addiu
            reg[rt] = m32(reg[rs] + sext(imm))
        elif op == 0x23:                                 # lw
            reg[rt] = mem.read_u32(m32(reg[rs] + sext(imm)))
        elif op == 0x2B:                                 # sw
            mem.write_u32(m32(reg[rs] + sext(imm)), reg[rt])
        elif op == 0x1F:                                 # sq
            a = m32(reg[rs] + sext(imm))
            if a & 15:
                raise AssertionError(f"sq to 0x{a:08X} is not 16-byte aligned")
            mem.write_bytes(a, struct.pack("<IIII", reg[rt], 0, 0, 0))
        elif op == 0x1E:                                 # lq
            a = m32(reg[rs] + sext(imm))
            if a & 15:
                raise AssertionError(f"lq from 0x{a:08X} is not aligned")
            reg[rt] = mem.read_u32(a)
        elif op == 0x04:                                 # beq
            taken = reg[rs] == reg[rt]
            run_mips_slot(mem, words, base, reg, nxt, call)
            pc = (nxt + 4 + sext(imm) * 4) if taken else nxt + 4
            continue
        elif op == 0x02:                                 # j
            run_mips_slot(mem, words, base, reg, nxt, call)
            pc = (base & 0xF0000000) | targ
            continue
        elif op == 0 and fn == 0x09:                     # jalr
            fnptr = reg[rs]
            run_mips_slot(mem, words, base, reg, nxt, call)
            reg[2] = m32(call(fnptr, reg[4], reg[5]) or 0)
            pc = nxt + 4
            continue
        elif op == 0 and fn == 0x08:                     # jr
            dest = reg[rs]
            run_mips_slot(mem, words, base, reg, nxt, call)
            pc = dest
            continue
        else:
            raise AssertionError(f"the stub holds an instruction this reader "
                                 f"does not know: 0x{w:08X} at 0x{pc:08X}")
        reg[0] = 0
        pc = nxt
    raise AssertionError("the stub did not finish")


def run_mips_slot(mem, words, base, reg, pc, call):
    """One delay-slot instruction. It must not itself branch."""
    w = words[(pc - base) // 4]
    if w == 0:
        return pc + 4
    op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
    imm = w & 0xFFFF
    sext = imm - 0x10000 if imm & 0x8000 else imm
    if op == 0x09:                                       # addiu
        reg[rt] = (reg[rs] + sext) & 0xFFFFFFFF
    else:
        raise AssertionError(f"delay slot 0x{w:08X} is not one this reader "
                             f"knows how to run")
    reg[0] = 0
    return pc + 4


class FakeGame:
    """sceLseek/sceRead over a synthetic TAZ.PS2, plus the calls the injector
    makes. An unexpected function is an AssertionError, not a zero: a silent
    zero is how a fake teaches you the wrong thing.

    THE FAKE DISC IS THE REAL FILE. Members are placed at the byte offset the
    real archive in ee_dump.bin gives them, so the header parse, the directory
    read and the by-CRC lookup all run against genuine disc bytes.
    """

    def __init__(self, mem, T, members):
        self.mem, self.T = mem, T
        self.members = members            # {byte offset: bytes}
        self.pos = 0
        self.reads = []
        self.seeks = []
        self.next_heap = FAKE_HEAP
        self.order = []                   # what was called, in order
        self.loaded_actors = {}           # name -> handle
        self.resources = {}               # (type, name) -> handle
        self.nodes = {}                   # name -> node address
        # {package name: [entry name]} that LoadWholePackage can serve.
        # EMPTY BY DEFAULT, which is the old behaviour -- "nothing else is on
        # our fake disc". The real game does load these, though, so a fake
        # that never can is LESS capable than the real thing, and `_sound`
        # went three sessions without a single check reaching past its second
        # call because of it. Populate it and the whole phase runs.
        self.packages = {}
        self.next_node = 0x00C00000
        self.next_pkg = 0x01A00000
        # WELL CLEAR OF THE FAKE HEAP, and that is not tidiness.
        #
        # This was 0x00E00000, three megabytes above FAKE_HEAP -- and a
        # session that builds two costumes plus a 256KB disc scratch walks
        # past it. The second package's NAME POOL landed at 0x00E01800 and
        # the handles this hands out were written straight through it, so
        # `costume\z02_basketball.bmp` read back as
        # `costume\z02_basketbal\xe0!\xd9` and the injection aborted with
        # "registered but is not findable by hash".
        #
        # The fake being no MORE capable than the real thing has a sibling:
        # it has to be no less COHERENT than real memory. Two of its own
        # allocators handing out the same addresses is neither.
        self.next_handle = 0x01800000
        # nth alloc returns 0 -- an int, or a container of them, because
        # `_disc_scratch` asks up to three times (256KB, 128KB, 64KB) and
        # takes the first it is given. Refusing the scratch outright is
        # therefore three refusals, not one.
        self.alloc_fail_at = None
        # Refuse anything BIGGER than this. Counting allocations stopped being
        # a stable way to name one the moment a second buffer joined the
        # session; a size says which one you mean and keeps saying it.
        self.alloc_fail_over = None
        self.allocs = 0
        # Depth, so a test counting trampolined calls can ignore the ones the
        # batch runner makes from INSIDE one. Those cost no extra frames --
        # that is the entire point of batching them.
        self.in_batch = 0
        self.bad_write = False
        self.node_miscount = False
        self.find_package_fails = False
        self.stale_actors = set()
        self.double_relocate = False
        self.trampoline = False
        self.install_fails = False
        self._container = 0

    # --- notify's surface ------------------------------------------------
    #
    # NOT installed to begin with, because that is the real state: Notifier
    # only attaches the trampoline when it has a message to show, so a session
    # with a quiet queue has no call stub at all. A fake that answered True
    # here would have hidden the bug that made every injection abort with
    # "notify's call stub is not installed".
    def installed(self):
        return self.trampoline

    def install(self):
        if self.install_fails:
            raise RuntimeError("call site 0x00000000 holds something else")
        self.trampoline = True
        return True

    def call(self, fn, a0=0, a1=0, wait=1.0):
        T = self.T
        if fn == T.STUB_ALLOC:
            self.allocs += 1
            fails = self.alloc_fail_at
            if fails is not None and (self.allocs == fails
                                      if isinstance(fails, int)
                                      else self.allocs in fails):
                return 0
            if self.alloc_fail_over is not None and a0 > self.alloc_fail_over:
                return 0
            p, self.next_heap = self.next_heap, self.next_heap + a0 + 0x20
            self.order.append(("alloc", a0))
            return p
        if fn == T.STUB_TELL:
            # Where the GAME left the file. The client must put it back.
            return self.pos
        if fn == T.STUB_SEEK:
            self.pos = a1
            self.seeks.append(a1)
            return a1
        if fn == T.STUB_READ:
            return self._read(a1)
        if fn == T.NEW_PACKAGE_NODE:
            return self._new_node(a0, a1)
        if fn == T.FIND_PACKAGE:
            nm = self._cstr(a0)
            self.order.append(("find_package", nm))
            if self.find_package_fails:
                return 0
            n = self.nodes.get(nm)
            return self.mem.read_u32(n + 0x88) if n else 0
        if fn == T.STUB_BATCH:
            # The real words, really executed. See `run_mips`.
            words = [self.mem.read_u32(T.STUB_BATCH + i * 4)
                     for i in range(len(T.stub_batch()))]
            self.in_batch += 1
            try:
                return run_mips(self.mem, words, T.STUB_BATCH, a0, a1,
                                lambda f, x, y: self.call(f, x, y))
            finally:
                self.in_batch -= 1
        if fn == T.STUB_LOADCONT:
            return self._load_container(a0, a1)
        if fn == T.STUB_BLOAD:
            return self._bload(a0, a1, T.TYPE_TEXTURE)
        if fn == T.STUB_BLOAD_SOUND:
            return self._bload(a0, a1, T.TYPE_SOUND)
        if fn == T.STUB_LOADACTOR:
            nm = self._cstr(a0)
            self.order.append(("actor", nm))
            # An actor's payload lives INSIDE the package it came from, so the
            # fake hands back a pointer there rather than an invented handle.
            self.loaded_actors.setdefault(nm, self._container + 0x800)
            return 1
        if fn == T.FIND_LOADED_ACTOR:
            nm = self._cstr(a0)
            if nm in self.stale_actors:
                return 0x00BADBAD & ~3
            return self.loaded_actors.get(nm, 0)
        if fn in (T.LOAD_COSTUME_BITS, T.PRELOAD_EXTRAS):
            self.order.append(("call", fn))
            return 1
        if fn == T.LOAD_WHOLE_PACKAGE:
            nm = self._cstr(a0)
            self.order.append(("whole", nm))
            if nm not in self.packages:
                return 0                  # not on our fake disc
            return self._load_whole(nm)
        if fn in (T.ATTACH_INSTANCE, T.FIND_BONE):
            return 0
        raise AssertionError(f"unexpected call to 0x{fn:08X}")

    # --- the pieces -------------------------------------------------------
    def _cstr(self, a):
        return bytes(self.mem.read_bytes(a, 96)).split(b"\0")[0] \
            .decode("latin-1", "replace")

    def _handle(self):
        h, self.next_handle = self.next_handle, self.next_handle + 0x100
        if h < self.next_heap or self.next_handle >= self.next_pkg:
            raise AssertionError(
                f"the fake's resource handles (0x{h:08X}) have run into its "
                f"own heap (0x{self.next_heap:08X}) or its package area "
                f"(0x{self.next_pkg:08X}) -- they must not share memory")
        return h

    def _read(self, dest):
        w0 = self.mem.read_u32(self.T.STUB_READ)
        w1 = self.mem.read_u32(self.T.STUB_READ + 4)
        n = ((w0 & 0xFFFF) << 16) | (w1 & 0xFFFF)
        chunk = bytearray(n)
        for at, blob in self.members.items():
            if at <= self.pos < at + len(blob):
                lo = self.pos - at
                for i in range(n):
                    if lo + i < len(blob):
                        chunk[i] = blob[lo + i]
                break
        self.mem.write_bytes(dest, bytes(chunk))
        self.reads.append((self.pos, n))
        self.pos += n
        return n

    def _load_whole(self, nm):
        """Serve one of `self.packages`, laid out the way the game's are.

        `_container_names` reads a resident package as count at +0x0C, the
        directory at +0x10, the name pool at +0x14, 0x20-byte entries, and
        each name at pool + 0x10 + the word at entry+0x0C. Anything that
        answers those four reads is indistinguishable from a real one, which
        is the whole point -- the injector must not be able to tell.
        """
        names = self.packages[nm]
        base, self.next_pkg = self.next_pkg, self.next_pkg + 0x00040000
        dirb = base + 0x100
        pool = dirb + 0x20 * len(names) + 0x100
        self.mem.write_u32(base + 0x0C, len(names))
        self.mem.write_u32(base + 0x10, dirb)
        self.mem.write_u32(base + 0x14, pool)
        # A REAL TAG BLOCK at pool+0x00, because `_load_container` reads the
        # fourcc out of one and a container without it would answer with
        # whatever the first name's bytes happen to spell. These are sound
        # banks, so every entry is a SAMP.
        self.mem.write_bytes(pool, self.mem.read_bytes(
            self.T.TYPE_TABLE + self.T.TYPE_SOUND * 4, 4).ljust(0x10, b"\0"))
        off = 0
        for i, n in enumerate(names):
            e = dirb + i * 0x20
            self.mem.write_u32(e + 0x04, i + 1)
            self.mem.write_u32(e + 0x0C, off)
            self.mem.write_u32(e + 0x10, 1)      # one fourcc, and a real asset
            self.mem.write_u32(e + 0x14, 0)      # SAMP is at 0 in that block
            raw = n.encode("latin-1") + b"\0"
            self.mem.write_bytes(pool + 0x10 + off, raw)
            off += len(raw)
        node, self.next_node = self.next_node, self.next_node + 0x200
        self.mem.write_u32(node + 0x88, base)
        self.mem.write_bytes(node + 0x90, nm.encode("latin-1") + b"\0")
        self.nodes[nm] = node
        return node

    def _new_node(self, container, name_at):
        nm = self._cstr(name_at)
        self.order.append(("node", nm))
        node, self.next_node = self.next_node, self.next_node + 0x200
        head = self.mem.read_u32(self.T.SENTINEL + 0x80)
        self.mem.write_u32(node + 0x80, head)
        self.mem.write_u32(node + 0x84, self.T.SENTINEL)
        self.mem.write_u32(head + 0x84, node)
        self.mem.write_u32(self.T.SENTINEL + 0x80, node)
        self.mem.write_u32(node + 0x88, container)
        self.mem.write_bytes(node + 0x90, nm.encode("latin-1") + b"\0")
        cnt = self.mem.read_u32(self.T.SENTINEL + 0x214)
        self.mem.write_u32(self.T.SENTINEL + 0x214, cnt + 1)
        if self.node_miscount:
            # A SECOND node really linked in, not just a bumped counter: that
            # is what "NewPackageNode did something unexpected" looks like.
            spare, self.next_node = self.next_node, self.next_node + 0x200
            head = self.mem.read_u32(self.T.SENTINEL + 0x80)
            self.mem.write_u32(spare + 0x80, head)
            self.mem.write_u32(spare + 0x84, self.T.SENTINEL)
            self.mem.write_u32(head + 0x84, spare)
            self.mem.write_u32(self.T.SENTINEL + 0x80, spare)
            self.mem.write_u32(self.T.SENTINEL + 0x214, cnt + 2)
        self.nodes[nm] = node
        self._container = container
        return node

    def _load_container(self, container, mask):
        """0x002E0D30 -- register every asset of the masked TYPES, in one go.

        Written from the disassembly rather than from what the injector wants,
        because a fake that is more generous than the real thing is how this
        project loses a session. The real one, step for step:

          * outer loop over the ELEVEN type indices, low to high -- which is
            why every texture is registered before any actor for free
          * entry +0x10 is a COUNT of fourcc words and a ZERO SKIPS THE ENTRY
            (`beq a0, zero`). That is not a detail. `build_pak` writes
            (0,0,0,0) for the TagTable and name-pool pseudo-entries, so both
            have a tag offset of 0 -- which points straight at "TEXR" -- and
            without this guard a 17-texture package registers 19. Which is
            exactly what the first run of this fake reported, and why it is
            written from the disassembly and not from what would be handy.
          * the fourccs are `count` consecutive words from `pool + entry+0x14`
            and the entry matches if ANY of them is `TYPE_TABLE[type]`
          * the return value is how many the registrar ACCEPTED, not how many
            were looked at

        The type table is read out of the dump at 0x00511288 rather than
        written out here, for the same reason.
        """
        n = self.mem.read_u32(container + 0x0C)
        dirb = self.mem.read_u32(container + 0x10)
        pool = self.mem.read_u32(container + 0x14)
        done = 0
        for t in range(self.T.N_TYPES):
            if not mask & (1 << t):
                continue
            want = self.mem.read_u32(self.T.TYPE_TABLE + t * 4)
            for i in range(min(n, 512)):
                e = dirb + i * 0x20
                words = self.mem.read_u32(e + 0x10)
                at = pool + self.mem.read_u32(e + 0x14)
                if not words or not any(
                        self.mem.read_u32(at + w * 4) == want
                        for w in range(min(words, 8))):
                    continue
                p = pool + 0x10 + self.mem.read_u32(e + 0x0C)
                nm = bytes(self.mem.read_bytes(p, 96)).split(b"\0")[0] \
                    .decode("latin-1", "replace")
                self.order.append(("load", t, nm))
                self.resources[(t, nm)] = h = self._handle()
                far = container + (0x900000 if self.double_relocate else 0x100)
                self.mem.write_u32(h + 0x4C, far)
                self.mem.write_u32(h + 0x50, far + 0x40)
                done += 1
        self.order.append(("container", container, mask, done))
        return done

    def _bload(self, container, name_at, rtype):
        nm = self._cstr(name_at)
        if container:
            self.order.append(("load", rtype, nm))
            h = self._handle()
            self.resources[(rtype, nm)] = h
            # A texture payload holds two pointers the loader relocates from
            # offsets into absolute addresses. Put them inside the container,
            # which is what "relocated exactly once" means.
            far = container + (0x900000 if self.double_relocate else 0x100)
            self.mem.write_u32(h + 0x4C, far)
            self.mem.write_u32(h + 0x50, far + 0x40)
            return h
        return self.resources.get((rtype, nm), 0)


def crc_of(mem, T, text):
    tbl = [mem.read_u32(T.CRC_TABLE + i * 4) for i in range(256)]
    c = 0
    for b in text.encode("latin-1"):
        c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
    return c


def archive_lookup(mem, T, name):
    arc = mem.read_u32(T.ARCHIVE_PTR)
    unit = mem.read_u32(arc + T.C_UNIT)
    cnt = mem.read_u32(arc + T.C_COUNT)
    base = mem.read_u32(arc + T.C_DIR)
    key = crc_of(mem, T, name)
    for i in range(cnt):
        e = base + i * 0x20
        if mem.read_u32(e + 0x04) == key:
            return mem.read_u32(e) * unit, mem.read_u32(e + 0x08)
    return None


def drive(inj, limit=400000, in_world=True):
    """Pump an injection to completion, with no time budget. Returns lines.

    `in_world` is the level being up. The build half runs on a loading screen;
    everything after the barrier waits for this.
    """
    inj.in_world = in_world
    # `_settled` needs two agreeing readings before any build. The client gets
    # that for free by ticking; drive() has to prime it explicitly.
    inj._settled()
    out = []
    for _ in range(limit):
        if inj.state != "working":
            break
        before = len(out)
        out += inj.tick(budget=9e9)
        if inj._waiting and not inj.in_world:
            break
    return out


# ===========================================================================
def death_silence_checks():
    """`on_death` decides whether the client says anything about a death.

    The line it drives reads

        Death not sent (void_out): <reason>

    and it is worth printing for every reason but one. A player who asked for
    DeathLink and had a death held back is owed the reason. A player who
    turned DeathLink OFF is not: they know, and being told on every death is
    the client narrating a feature nobody is using.

    `last_death_skipped` staying None is the whole mechanism -- the caller
    prints nothing when there is no reason to give -- so that is what is
    checked here rather than the formatting of the line.
    """
    import ast as _ast

    src = open(os.path.join(WORLD, "client.py"), encoding="utf-8").read()
    tree = _ast.parse(src)
    fn = next((n for n in _ast.walk(tree)
               if isinstance(n, _ast.FunctionDef) and n.name == "on_death"),
              None)
    if not check("on_death is still in client.py", fn is not None):
        return
    ns = {}
    exec(compile(_ast.Module(body=[fn], type_ignores=[]),
                 "<client.py>", "exec"), ns)
    on_death = ns["on_death"]

    def player(**opt):
        o = {"death_link": True, "death_link_captures": True,
             "death_link_void_outs": True, "void_out_amnesty": 1}
        o.update(opt)
        c = types.SimpleNamespace(opt=o, last_death_skipped="stale",
                                  void_seen=0)
        c.save_state = lambda: None
        return c

    c = player(death_link=False)
    check("with DeathLink off the death is not sent",
          on_death(c, "void_out") is False)
    check("...and NOTHING is said about it",
          c.last_death_skipped is None, repr(c.last_death_skipped))
    c = player(death_link=False)
    on_death(c, "captures")
    check("...whatever killed him", c.last_death_skipped is None,
          repr(c.last_death_skipped))

    # The reasons that ARE worth giving must survive that change.
    c = player(death_link_captures=False)
    check("a source the player switched off still says why",
          on_death(c, "captures") is False and c.last_death_skipped,
          repr(c.last_death_skipped))
    c = player(death_link_void_outs=False)
    check("...and so does the other one",
          on_death(c, "void_out") is False and c.last_death_skipped,
          repr(c.last_death_skipped))
    c = player(void_out_amnesty=3)
    check("...and an amnesty says how far through it is",
          on_death(c, "void_out") is False
          and "amnesty" in (c.last_death_skipped or ""),
          repr(c.last_death_skipped))
    c = player()
    check("and a death that IS sent leaves no reason behind it",
          on_death(c, "captures") is True, repr(c.last_death_skipped))


def env_override_checks(T):
    """The bisect ladder, driven from the environment instead of an edit.

    WHY THIS IS WORTH TESTING AT ALL. It is thirty lines of string handling
    guarding four one-line flags, which sounds like the least important code
    in the project -- except that its whole job is to make a NEGATIVE result
    trustworthy. Somebody sets `TAZ_COSTUME=batch_calls=off`, the level still
    freezes, and they cross a rung off the ladder. If the override silently
    did nothing, that crossing-off is worse than useless: it removes the real
    answer from the list. So the two failure modes that matter are `parse_env`
    accepting a typo, and `apply_env` not actually moving the flag.
    """
    ok = [
        ("", {}),
        ("   ", {}),
        ("off", {"ENABLED": False}),
        ("ON", {"ENABLED": True}),
        ("0", {"ENABLED": False}),
        ("enabled=off", {"ENABLED": False}),
        ("Batch_Calls=OFF", {"BATCH_CALLS": False}),
        ("bulk_register=no,preload_sound=yes",
         {"BULK_REGISTER": False, "PRELOAD_SOUND": True}),
        ("bulk_register=off preload_sound=on",   # spaces work too
         {"BULK_REGISTER": False, "PRELOAD_SOUND": True}),
        ("leak_cap=1m", {"LEAK_CAP": 1024 * 1024}),
        ("leak_cap=512k", {"LEAK_CAP": 512 * 1024}),
        ("leak_cap=2048", {"LEAK_CAP": 2048}),
        ("batch_max=8", {"BATCH_MAX": 8}),
    ]
    for text, want in ok:
        got, bad = T.parse_env(text)
        check(f"{T.ENV_VAR}={text!r} means {want}",
              got == want and not bad, f"{got} + {bad}")

    # ...AND NOTHING ELSE DOES. Each of these has to come back as a complaint,
    # not as an empty dict -- an empty dict is exactly what a correct-looking
    # no-op returns.
    for text in ("bulk_regsiter=off",          # the typo that started this
                 "enabled",                    # no value, not the shorthand
                 "enabled=maybe",
                 "enabled=",
                 "leak_cap=lots",
                 "leak_cap=0",                 # a zero cap is not a cap
                 "leak_cap=-1",
                 "leak_cap=4g",                # only k and m
                 "BATCH_MAX=0",
                 "PRELOAD_BUDGET=9",           # real, deliberately unreachable
                 "STUB_BATCH=0x1000"):
        got, bad = T.parse_env(text)
        check(f"...but {text!r} is refused OUT LOUD, not ignored",
              got == {} and len(bad) == 1, f"{got} + {bad}")

    # A GOOD PIECE AND A BAD ONE IN THE SAME STRING. The good one still lands
    # -- refusing the lot would be defensible, but then a stray comma undoes a
    # test somebody thinks they are running. What matters is that the bad one
    # is still reported.
    got, bad = T.parse_env("batch_calls=off,bulk_regsiter=off")
    check("a bad piece does not swallow the good one, and still complains",
          got == {"BATCH_CALLS": False} and len(bad) == 1, f"{got} + {bad}")

    # APPLY. Into a copy, because the module the rest of this file is testing
    # is not somewhere to leave BATCH_CALLS switched off.
    space = {"ENABLED": True, "BATCH_CALLS": True, "LEAK_CAP": 4 << 20}
    changed = T.apply_env("batch_calls=off,leak_cap=1m", into=space)
    check("apply_env moves the flag it was given",
          space["BATCH_CALLS"] is False and space["LEAK_CAP"] == 1 << 20,
          str(space))
    check("...leaves the ones it was not given alone",
          space["ENABLED"] is True, str(space))
    check("...and reports what it actually changed",
          changed == {"BATCH_CALLS": False, "LEAK_CAP": 1 << 20},
          str(changed))
    check("...with a flag already at that value not counted as a change",
          T.apply_env("enabled=on", into=space) == {}, str(space))
    check("a complaint survives into ENV_NOTES for the client to print",
          (T.apply_env("bulk_regsiter=off", into=dict(space)) == {}
           and len(T.ENV_NOTES) == 1), str(T.ENV_NOTES))
    check("...and the next clean apply clears it, so it cannot go stale",
          (T.apply_env("", into=dict(space)) == {} and not T.ENV_NOTES),
          str(T.ENV_NOTES))

    # THE MODULE ITSELF STILL SHIPS THE SHIPPED VALUES. `apply_env()` runs at
    # import, so a stray TAZ_COSTUME in the environment running these tests
    # would quietly retune everything below. Say so instead.
    check("no TAZ_COSTUME is set in THIS environment, so the flags under test "
          "are the ones that ship",
          not os.environ.get(T.ENV_VAR), os.environ.get(T.ENV_VAR, ""))

    # AND THE REAL THING, END TO END. Everything above applied into a throwaway
    # dict, which proves the parsing and proves nothing about whether the
    # module's OWN globals move at import -- and that is the entire feature. A
    # subprocess is the only honest way to ask: this interpreter has already
    # imported it. If this one check is red and the rest are green, the ladder
    # is decorative.
    import subprocess
    probe = ("import costume_inject as C;"
             "print(C.ENABLED, C.BATCH_CALLS, C.LEAK_CAP, len(C.ENV_NOTES))")
    for text, want in (("", "True True 4194304 0"),
                       ("off", "False True 4194304 0"),
                       ("batch_calls=off,leak_cap=1m", "True False 1048576 0"),
                       ("nonsense=1", "True True 4194304 1")):
        env = dict(os.environ, TAZ_COSTUME=text, PYTHONPATH=WORLD)
        got = subprocess.run([sys.executable, "-c", probe], cwd=WORLD,
                             env=env, capture_output=True, text=True)
        check(f"a REAL import with {T.ENV_VAR}={text!r} comes up "
              f"{want.split()[0]}/{want.split()[1]}",
              got.stdout.strip() == want,
              got.stdout.strip() or got.stderr.strip()[-90:])


def notify_call_checks():
    """How much PINE traffic ONE `notify.call` costs.

    Nothing in here is about whether a call works -- the rest of this file is
    about that. It is about what each one costs, because a preload pays it
    several hundred times and that is the difference between a wait the player
    sits through and one they do not.

    notify is imported against a fake `pcsx2_mem`, which is the only way to
    reach it with no emulator. The fake implements exactly the names notify
    uses out of that module and nothing else.
    """
    import importlib.util

    class Mem:
        def __init__(self):
            self.d = bytearray(0x02000000)
            self.reads = []
            self.writes = []

        def read_bytes(self, a, n):
            self.reads.append((a, n))
            return bytes(self.d[a:a + n])

        def read_u32(self, a):
            self.reads.append((a, 4))
            return struct.unpack_from("<I", self.d, a)[0]

        def write_u32(self, a, v):
            self.writes.append((a, 4))
            struct.pack_into("<I", self.d, a, v & 0xFFFFFFFF)

        def write_bytes(self, a, b):
            self.writes.append((a, len(b)))
            self.d[a:a + len(b)] = b

        def read_float(self, a):
            return struct.unpack_from("<f", self.d, a)[0]

        def valid_ptr(self, p):
            return 0x00100000 <= p < 0x02000000

    fake = Mem()
    sys.modules["pcsx2_mem"] = fake
    spec = importlib.util.spec_from_file_location(
        "tazworld_notify", os.path.join(WORLD, "notify.py"))
    NN = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(NN)
    finally:
        sys.modules.pop("pcsx2_mem", None)

    words = NN._code_words()
    fake.write_bytes(NN.CODE, b"".join(struct.pack("<I", w) for w in words))
    for a in NN.CALL_SITES:
        fake.write_u32(a, 0x0C000000 | (NN.CODE >> 2))
    NN.forget_installed()
    check("the trampoline reads back as installed", NN.installed())

    asked = [0]
    real_intact = NN.code_intact

    def counted():
        asked[0] += 1
        return real_intact()

    NN.code_intact = counted
    NN.forget_installed()
    for _ in range(50):
        NN.installed()
    check("...and asking fifty times reads the game ONCE, not fifty times",
          asked[0] == 1, f"{asked[0]} full reads of the trampoline")
    NN.forget_installed()
    NN.installed()
    check("...but forgetting it makes the next answer real again",
          asked[0] == 2, f"{asked[0]}")
    NN.code_intact = real_intact

    # The traffic of one call. Nothing is running the trampoline here, so this
    # is a TIMEOUT -- the worst case, and therefore the honest one to count.
    NN.forget_installed()
    NN.installed()
    fake.reads.clear()
    fake.writes.clear()
    NN.call(0x00123456, 1, 2, wait=0.02)
    ctrl = [r for r in fake.reads if NN.CTRL <= r[0] < NN.CTRL + 0x40]
    code = [r for r in fake.reads if NN.CODE <= r[0] < NN.CODE + 0x200]
    check("one call does not re-read the whole trampoline body",
          not code, f"{len(code)} reads of the code")
    check("...it takes the control block in ONE read before starting",
          bool(ctrl) and ctrl[0] == (NN.CTRL + NN.C_CALL_FN, 0x14),
          str(ctrl[:1]))
    check("...writes both arguments together and the FUNCTION alone, last, "
          "because the function is the trigger",
          fake.writes[:2]
          == [(NN.CTRL + NN.C_CALL_A0, 8), (NN.CTRL + NN.C_CALL_FN, 4)],
          str(fake.writes[:3]))
    check("...and every poll reads the answer and the counter together",
          all(r == (NN.CTRL + NN.C_CALL_RET, 8) for r in ctrl[1:]),
          str(sorted({r for r in ctrl[1:]})))

    asked[0] = 0
    NN.code_intact = counted
    NN.installed()
    check("a call that TIMED OUT threw the remembered answer away, because "
          "that is the one thing that makes it suspect",
          asked[0] == 1, str(asked[0]))
    NN.code_intact = real_intact


def preload_ui_checks(T):
    """Drive the REAL `TazClient.costume_preload` out of client.py.

    The whole of that method is the answer to two asks: hold the box up until
    the costumes are done, and hold Taz still while they build. Both are
    stateful across ticks, and both have a branch that only shows up in play
    -- Taz's pointer does not resolve on the first tick after a level load, so
    `_pos()` hands back None exactly when the wait is longest.
    """
    import ast as _ast

    src = open(os.path.join(WORLD, "client.py"), encoding="utf-8").read()
    tree = _ast.parse(src)
    want = ("costume_preload", "costume_quiet", "_costume_keepalive",
            "costume_gate", "costume_banner", "costume_env_note")
    fns = {n.name: n for n in _ast.walk(tree)
           if isinstance(n, _ast.FunctionDef) and n.name in want}
    if not check("both halves are still in client.py",
                 set(fns) == set(want), str(sorted(fns))):
        return
    consts = {}
    for n in tree.body:
        if isinstance(n, _ast.Assign) and isinstance(n.targets[0], _ast.Name) \
                and n.targets[0].id.startswith("COSTUME_"):
            consts[n.targets[0].id] = _ast.literal_eval(n.value)
    check("...and every constant they read with them",
          {"COSTUME_PRELOAD_TEXT", "COSTUME_DONE_TEXT", "COSTUME_HOLD_EVERY",
           "COSTUME_QUIET_FOR", "COSTUME_QUIET_CAP", "COSTUME_DONE_WAIT",
           "COSTUME_DONE_SECONDS"} <= set(consts),
          str(sorted(consts)))
    check("...and the quiet window is shorter than the cap that ends it",
          0 < consts["COSTUME_QUIET_FOR"] < consts["COSTUME_QUIET_CAP"],
          f"{consts['COSTUME_QUIET_FOR']} / {consts['COSTUME_QUIET_CAP']}")

    # THE ONE-LINE REGRESSION THAT UNDOES THE WHOLE THING.
    #
    # `NEED_WORLD` splits the procedure into the half that needs the archive
    # and the half that needs the level. `client.py` answered it `True`
    # unconditionally, so the split never held anything back and the build ran
    # with the player stood there watching -- which is the jitter at a level's
    # front door. It is one token, it reads as harmless, and it silently
    # returns the feature to 1.1.0. So it is parsed out of the source, the
    # same guard the mirrored addresses get.
    inw = [n for n in _ast.walk(tree) if isinstance(n, _ast.Assign)
           and any(isinstance(t, _ast.Attribute) and t.attr == "in_world"
                   for t in n.targets)]
    # Kept alongside the `costume_gate` checks above: those prove the
    # DECISION, this proves nobody has quietly gone back to making it inline.
    check("the client does not tell the injector the level is up "
          "unconditionally -- that is what made NEED_WORLD do nothing",
          len(inw) == 1
          and not (isinstance(inw[0].value, _ast.Constant)
                   and inw[0].value.value is True),
          _ast.dump(inw[0].value)[:70] if inw else "no assignment at all")
    holder = next((f for f in _ast.walk(tree)
                   if isinstance(f, _ast.FunctionDef)
                   and any(n is inw[0] for n in _ast.walk(f))), None) \
        if inw else None
    check("...and the method it sits in reads the game's own state to decide",
          holder is not None and "game_state" in _ast.dump(holder)
          and "STATE_ACTIVE" in _ast.dump(holder),
          holder.name if holder else "not inside a method at all")
    # THE FLAG IS OFF, AND THAT IS THE POINT OF HAVING IT. A new save walking
    # into Tazland froze the game with it on -- the heaviest load there is,
    # and the one window where the injector allocates from a heap the level is
    # still carving up and seeks the game's own disc handle out from under its
    # loader. The mechanism above stays wired; the flag decides whether it is
    # used, and until something says otherwise it is not.
    check("BUILD_ON_LOADING_SCREEN is off, after the Tazland freeze",
          T.BUILD_ON_LOADING_SCREEN is False, str(T.BUILD_ON_LOADING_SCREEN))
    # THE MASTER SWITCH, and the client has to actually honour it. One line
    # that turns the whole feature off is worth nothing if the injector is
    # built anyway.
    check("there is a master switch, and it is on by default",
          T.ENABLED is True, str(T.ENABLED))
    check("...and the client will not build an injector without it",
          "CI.ENABLED" in src, "nothing reads CI.ENABLED")
    # AND THE NOTES REACH SOMEBODY. Every unproven thing this feature finds is
    # written into `injector.notes` -- and for four rounds nothing drained it,
    # so it was a diary rather than a measurement. The one time it was wanted,
    # after a freeze, there was nothing to read.
    check("the client drains the injector's notes into the log",
          "ci.notes" in src and "_costume_notes" in src,
          "nothing reads ci.notes" if "ci.notes" not in src else "")

    # The renewal only means anything against how long a box actually lasts,
    # so that number is parsed too rather than remembered.
    ntree = _ast.parse(open(os.path.join(WORLD, "notify.py"),
                            encoding="utf-8").read())
    box = next((_ast.literal_eval(n.value) for n in ntree.body
                if isinstance(n, _ast.Assign)
                and getattr(n.targets[0], "id", "") == "MSG_SECONDS"), None)
    check("a renewal lands before the box it renews expires",
          box is not None and consts["COSTUME_HOLD_EVERY"] < box,
          f"every {consts['COSTUME_HOLD_EVERY']}s, lasts {box}s")

    said = []                         # (when, what, for how long)
    clock = [1000.0]
    quiet = [True]                    # what N.idle() answers this tick
    ns = dict(consts)
    ns["N"] = types.SimpleNamespace(
        raise_text=lambda t, seconds=box: said.append((clock[0], t, seconds)),
        idle=lambda: quiet[0]() if callable(quiet[0]) else quiet[0])
    ns["time"] = types.SimpleNamespace(time=lambda: clock[0])
    # The real module, not a stand-in: PRELOAD_BUDGET is a number the method
    # reads and passes on, and a fake one would prove nothing about it.
    ns["CI"] = T
    # `costume_banner` hashes its OWN module as well as the injector's, and
    # exec'd code has no module of its own -- so point it at a real one. What
    # is being checked is that it names two things and neither is unreadable.
    ns["__name__"] = __name__
    exec(compile(_ast.Module(body=list(fns.values()), type_ignores=[]),
                 "<client.py>", "exec"), ns)
    preload, quiet_fn = ns["costume_preload"], ns["costume_quiet"]
    keep_fn = ns["_costume_keepalive"]
    gate_fn = ns["costume_gate"]

    # ---------------------------------------------- WHICH BUILD IS THIS
    #
    # Several rounds of chasing a level that would not load were spent against
    # a client that was not running the code being changed. Nothing said so.
    # The banner is one line, on the first tick, naming the module's own
    # source and the flags that decide what it does -- and it has to read out
    # of an .apworld zip, because a folder and a zip getting out of step is
    # exactly the failure it exists for.
    banner = ns["costume_banner"](types.SimpleNamespace())
    check("the client says which build of the costume code it is running",
          banner.startswith("costume build ") and len(banner) > 30, banner)
    check("...naming BOTH modules by a fingerprint of their own SOURCE, so "
          "a stale copy of either cannot claim to be a fresh one",
          "/" in banner.split()[2]
          and "unreadable" not in banner.split()[2], banner.split()[2])
    for flag in ("enabled", "batch_calls", "bulk_register", "preload_sound",
                 "build_on_loading_screen", "leak_cap"):
        if not check(f"...and the state of {flag}", flag in banner, banner):
            break
    # THE BANNER READS THE FLAGS LIVE, which is what makes an environment
    # override visible rather than something to be taken on trust. Prove it by
    # moving one and watching the line move with it, instead of assuming
    # `getattr` was used.
    was = T.BATCH_CALLS
    try:
        T.BATCH_CALLS = False
        check("...and the line follows the flag, so an override cannot run "
              "under a banner that says otherwise",
              "batch_calls=off"
              in ns["costume_banner"](types.SimpleNamespace()),
              ns["costume_banner"](types.SimpleNamespace()))
    finally:
        T.BATCH_CALLS = was

    # AND A BAD OVERRIDE IS SAID OUT LOUD, on the same tick as the banner.
    note_fn = ns["costume_env_note"]
    check("nothing is said about TAZ_COSTUME when it is clean",
          note_fn() == [], str(note_fn()))
    T.apply_env("bulk_regsiter=off", into={})
    try:
        said_note = note_fn()
        check("...but a typo in it is reported, in the client window, next to "
              "the banner -- a rung that quietly changed nothing is worse "
              "than no ladder",
              len(said_note) == 1 and "IGNORED" in said_note[0]
              and "bulk_regsiter" in said_note[0], str(said_note))
    finally:
        T.apply_env("", into={})

    # ------------------------------------------------------ THE GATE
    #
    # THIS IS THE ONE THAT FROZE TAZLAND. It was a single expression --
    # `in_world = active or not BUILD_ON_LOADING_SCREEN` -- with nothing
    # gating the block it sat in. Turning the flag OFF, to stop the injector
    # working during a level load, therefore set `in_world` to True
    # unconditionally, `NEED_WORLD` held nothing back, and the injector did
    # the whole procedure while the level was still building. Worse than
    # either thing the flag was meant to choose between, and it read as
    # obviously correct.
    #
    # Two questions, two answers, and both asked of the real function.
    was_flag = T.BUILD_ON_LOADING_SCREEN
    try:
        T.BUILD_ON_LOADING_SCREEN = False
        check("with the flag OFF, nothing runs until the level is up",
              gate_fn(False) == (False, False), str(gate_fn(False)))
        check("...and once it is up, it runs and is told so",
              gate_fn(True) == (True, True), str(gate_fn(True)))
        T.BUILD_ON_LOADING_SCREEN = True
        check("with the flag ON, it runs early and is told the TRUTH -- not "
              "that the level is up when it is not",
              gate_fn(False) == (True, False), str(gate_fn(False)))
        check("...and with the level up, both", gate_fn(True) == (True, True),
              str(gate_fn(True)))
    finally:
        T.BUILD_ON_LOADING_SCREEN = was_flag
    # THE INVARIANT UNDER BOTH, which is the thing that was broken: whatever
    # the flag says, `in_world` is what the game says and nothing else.
    try:
        for flag in (True, False):
            T.BUILD_ON_LOADING_SCREEN = flag
            check(f"...and with the flag {flag}, in_world is the TRUTH about "
                  f"the level, never a consequence of the flag",
                  gate_fn(False)[1] is False and gate_fn(True)[1] is True,
                  f"{gate_fn(False)} / {gate_fn(True)}")
    finally:
        T.BUILD_ON_LOADING_SCREEN = was_flag

    def when(text):
        return [t for t, s, _d in said if s == text]

    def held(text):
        return [d for _t, s, d in said if s == text]

    class Taz:
        def __init__(self, pos=(1.0, 2.0, 3.0)):
            self.pos, self.written = pos, []

        def _pos(self):
            return self.pos

        def _write_pos(self, p):
            self.written.append(tuple(p))
            return True

    class Work:
        def __init__(self, ticks):
            self.left, self.pumped = ticks, 0
            self.budgets, self.keepalives = [], []

        def preload_wanted(self):
            return [0x5] if self.left else []

        def preload_total(self):
            return 11

        def preload_tick(self, budget=None, keepalive=None):
            self.left -= 1
            self.pumped += 1
            self.budgets.append(budget)
            self.keepalives.append(keepalive)
            if keepalive:
                keepalive()          # the injector does; so must the fake
            return []

    def client():
        c = types.SimpleNamespace(_costume_holding=None,
                                  _costume_announced=False,
                                  _costume_said_at=0.0,
                                  _costume_quiet_since=None,
                                  _costume_waiting_since=None,
                                  _costume_waited=False,
                                  # NOT cleared by a level change, which is
                                  # the whole point of it -- see the flashing
                                  # arm further down.
                                  _costume_done_said=False,
                                  _costume_done_due=None)
        c.costume_quiet = lambda now, q: quiet_fn(c, now, q)
        c._costume_keepalive = lambda gg: keep_fn(c, gg)
        return c

    TICK = 0.5                                # ~2 ticks a second, as it runs

    def run(c, g, w, ticks):
        """Tick it the way client.tick() does, half a second apart."""
        out = []
        for _ in range(ticks):
            out += preload(c, g, w)
            clock[0] += TICK
        return out

    def start(c, g, w):
        """Tick past the opening quiet window, as a quiet game does."""
        return run(c, g, w,
                   int(consts["COSTUME_QUIET_FOR"] / TICK) + 2)

    # -- the ordinary run ---------------------------------------------------
    quiet[0] = True
    c, g, w = client(), Taz(), Work(16)
    said.clear()
    lines = start(c, g, w) + run(c, g, w, 20)
    ups = when(consts["COSTUME_PRELOAD_TEXT"])
    check("the box goes up, and is renewed rather than raised every tick",
          len(ups) >= 3 and len(ups) < w.pumped,
          f"{len(ups)} raises over {w.pumped} ticks of work")
    check("...never leaving a gap the box could expire in",
          all(consts["COSTUME_HOLD_EVERY"] <= b - a <= box
              for a, b in zip(ups, ups[1:])),
          str([round(b - a, 2) for a, b in zip(ups, ups[1:])]))
    check("...and it says Done exactly once, at the end",
          len(when(consts["COSTUME_DONE_TEXT"])) == 1
          and said[-1][1] == consts["COSTUME_DONE_TEXT"], str(said[-2:]))
    check("...and Done goes up briefly, where the first line held",
          held(consts["COSTUME_DONE_TEXT"]) == [consts["COSTUME_DONE_SECONDS"]]
          and consts["COSTUME_DONE_SECONDS"] < box
          and held(consts["COSTUME_PRELOAD_TEXT"]) == [box] * len(ups),
          f"done for {consts['COSTUME_DONE_SECONDS']}s, "
          f"the box lasts {box}s")
    check("Taz was pinned for every tick of the build",
          len(g.written) >= 16 and set(g.written) == {(1.0, 2.0, 3.0)},
          f"{len(g.written)} writes")
    # THE ESCAPE WINDOW. `start()` ticks through COSTUME_QUIET_FOR before the
    # build is allowed to begin, and Taz used to be free for every one of
    # those ticks -- two seconds, every level, right where the warps are.
    c2, g2, w2 = client(), Taz(), Work(4)
    said.clear()
    preload(c2, g2, w2)
    check("...and he was already pinned on the FIRST tick, before the quiet "
          "window the build waits out had even elapsed",
          g2.written == [(1.0, 2.0, 3.0)] and w2.pumped == 0,
          f"{g2.written}, {w2.pumped} pumped")
    check("...and released the moment it finished",
          c._costume_holding is None and not c._costume_announced)
    check("the work really was pumped", w.pumped == 16, str(w.pumped))

    # -- AND RELEASED WHEN THE CAP STOPS IT EARLY ---------------------------
    #
    # THE OTHER WAY A PRELOAD ENDS, and the one that froze a player where he
    # stood. `LEAK_CAP` firing does not finish the preload -- it abandons the
    # rest -- so the costumes it skipped stayed in `preload_wanted()` and the
    # hold above never came off. Taz pinned, box re-raised over him, forever,
    # in whatever level he happened to be standing in. That is `leak_cap=1m`,
    # and the ladder rung nobody could use.
    #
    # The end of a preload is "nothing more is WANTED", and there are two ways
    # to get there. Both have to give him back.
    class Capped(Work):
        """Builds `before` costumes, then hits the cap and stops wanting."""
        def __init__(self, before):
            super().__init__(before)
            self.capped = False

        def preload_wanted(self):
            # NON-EMPTY until the cap has been ANNOUNCED, and that ordering is
            # the real latch rather than a convenience: `_leak_said` goes True
            # inside `preload_tick`, so the last tick on which anything is
            # wanted is the tick that emits the line. Keying this on "no work
            # left" instead would empty the list one tick early, the client
            # would return at `not wanted` before calling `preload_tick`
            # again, and the announcement would never be made at all.
            return [] if self.capped else [0x5]

        def preload_tick(self, budget=None, keepalive=None):
            if not self.left and not self.capped:
                self.capped = True           # `_leak_said` goes True here
                return ["costume preload stopped at 1,153,152 bytes; "
                        "8 left to build on entry"]
            return super().preload_tick(budget, keepalive)

    quiet[0] = True
    c3, g3, w3 = client(), Taz(), Capped(3)
    said.clear()
    lines3 = start(c3, g3, w3) + run(c3, g3, w3, 12)
    check("the cap says so out loud before it stops",
          any("preload stopped" in x for x in lines3), str(lines3))
    check("...and Taz IS GIVEN BACK -- a cap must not pin him where he stands",
          c3._costume_holding is None, str(c3._costume_holding))
    check("...and he is told he can go",
          any("go and play" in x for x in lines3), str(lines3))
    pinned_after = len(g3.written)
    run(c3, g3, w3, 10)
    check("...and stays given back, tick after tick",
          c3._costume_holding is None and len(g3.written) == pinned_after,
          f"{len(g3.written)} vs {pinned_after}")
    # MUTATION: a Work that goes on wanting after the cap is the bug, and this
    # block has to be able to see it.
    class Stuck(Capped):
        def preload_wanted(self):
            return [0x5]                     # what the old code did
    c4, g4, w4 = client(), Taz(), Stuck(3)
    lines4 = start(c4, g4, w4) + run(c4, g4, w4, 12)
    check("...and the check can see the freeze: a list that never empties "
          "pins him and never says go",
          c4._costume_holding is not None
          and not any("go and play" in x for x in lines4),
          f"{c4._costume_holding}, {len(g4.written)} writes")

    # -- "Done!" IS ONCE PER SESSION ----------------------------------------
    #
    # THE FLASHING ONE. `_costume_announced` is cleared on every level change,
    # so anything that put a costume back into `preload_wanted` -- a cached
    # package that a level teardown took with it is the likely one -- started
    # another "Preparing...", finished it, and said "Done!" again. Walk into
    # four levels that way and the player is told four times.
    quiet[0] = True
    c, g, w = client(), Taz(), Work(3)
    said.clear()
    lines = start(c, g, w) + run(c, g, w, 6)
    check("Done is said once through the first build",
          len(when(consts["COSTUME_DONE_TEXT"])) == 1, str(said))
    for _round in range(3):
        # exactly what a level change does to this state, and then a costume
        # falling back out of the cache
        c._costume_announced = False
        c._costume_holding = None
        c._costume_quiet_since = None
        c._costume_waiting_since = None
        w.left = 3
        lines += start(c, g, w) + run(c, g, w, 6)
    check("...and NOT again on every level that has to rebuild one",
          len(when(consts["COSTUME_DONE_TEXT"])) == 1,
          f"{len(when(consts['COSTUME_DONE_TEXT']))} times")
    check("...though the log still records each one, because a costume "
          "falling out of the cache is worth seeing",
          sum("ready" in s for s in lines) == 4,
          str(sum("ready" in s for s in lines)))
    # MUTATION: clear the session latch and the extra box comes straight back,
    # so the check above really is watching the latch and not something else.
    c._costume_done_said = False
    c._costume_announced = True
    w.left = 0
    run(c, g, w, 2)
    check("...and clearing that latch brings the extra box back, which is "
          "what 1.1.0 did on every level",
          len(when(consts["COSTUME_DONE_TEXT"])) == 2,
          f"{len(when(consts['COSTUME_DONE_TEXT']))} times")

    # -- pinned WHERE HE STOOD, not wherever he has got to ------------------
    c, g, w = client(), Taz(), Work(4)
    said.clear()
    start(c, g, w)
    for _ in range(4):
        preload(c, g, w)
        g.pos = (g.pos[0] + 50.0, 2.0, 3.0)   # he is being shoved along
    check("the hold is the FIRST position, not re-read as he drifts",
          set(g.written) == {(1.0, 2.0, 3.0)}, str(sorted(set(g.written))))

    # -- the first tick after a level load, when Taz has no pointer yet -----
    c, g, w = client(), Taz(pos=None), Work(8)
    said.clear()
    lines = start(c, g, w)                    # the build gets going without him
    check("a Taz that has not resolved yet does not stop the build",
          w.pumped and not g.written, f"{w.pumped} pumped, {g.written}")
    g.pos = (7.0, 8.0, 9.0)                   # the pointer resolves late
    lines += run(c, g, w, 8)
    check("...and all of the work still gets done", w.pumped == 8,
          str(w.pumped))
    check("...and the hold starts as soon as he does resolve",
          set(g.written) == {(7.0, 8.0, 9.0)}, str(g.written))
    check("...and Done is still said -- this is the wait players see longest",
          len(when(consts["COSTUME_DONE_TEXT"])) == 1, str(said))
    check("...having announced itself exactly once in the log",
          sum("preparing" in s for s in lines) == 1, str(lines))
    # "1 of 11", not a bare "1". The remaining count alone is a puzzle.
    check("...naming BOTH the work left and the seed's total",
          any("1 of this seed's 11" in s for s in lines), str(lines[:1]))
    check("...and saying complete exactly once",
          sum("ready" in s for s in lines) == 1, str(lines))

    # -- a Taz that NEVER resolves -----------------------------------------
    #
    # The one that matters. A costume already cached from an earlier level
    # finishes in a tick or two, which is easily inside the window where Taz's
    # pointer is still null -- so there is no hold to key anything off, and
    # a player who has been reading "hold tight" gets left reading it. Keying
    # "Done!" off the held position is exactly the bug this arm exists for.
    c, g, w = client(), Taz(pos=None), Work(2)
    said.clear()
    lines = start(c, g, w) + run(c, g, w, 4)
    check("a build that finishes before Taz resolves still says Done",
          len(when(consts["COSTUME_DONE_TEXT"])) == 1, str(said))
    check("...and never wrote a position it did not have",
          not g.written, str(g.written))
    check("...and still finished the work", w.pumped == 2, str(w.pumped))

    # -- nothing to do ------------------------------------------------------
    c, g, w = client(), Taz(), Work(0)
    said.clear()
    out = run(c, g, w, 6)
    check("a seed with nothing to build says nothing at all",
          not said and not out and not g.written, f"{said} {out}")

    # -- NEVER A QUEUE, WHICH IS WHERE THE TEN DONES CAME FROM -------------
    #
    # `raise_subtitle` puts a box on the game's own LIST and that list is a
    # QUEUE. Renewing on a timer alone, over a build that takes tens of
    # seconds, put boxes on it faster than they could play. And every message
    # of ours borrows ONE string slot, whose buffer is rewritten per message
    # and resolved when the panel OPENS -- so the queued ones all read the
    # last thing written, which by then was "Done! Go smash some stuff!".
    #
    # Ten Dones, out of one raise of Done and nine stale boxes reading it.
    quiet[0] = False                          # the screen is busy throughout
    # Deliberately more work than the run can finish: this arm is about the
    # renewal, and a build that ENDS inside it would bring Done's own backstop
    # into the picture and prove something else.
    c, g, w = client(), Taz(), Work(500)
    said.clear()
    c._costume_announced = True               # already past the quiet gate
    run(c, g, w, 40)
    check("nothing is raised at a busy screen, so nothing can queue behind "
          "what is already on it",
          not when(consts["COSTUME_PRELOAD_TEXT"]), str(said))
    quiet[0] = True
    run(c, g, w, 1)
    check("...and one goes up the moment it is free",
          len(when(consts["COSTUME_PRELOAD_TEXT"])) == 1, str(said))

    # Done waits for the same thing, and must not be lost waiting for it.
    quiet[0] = False
    c, g, w = client(), Taz(), Work(1)
    said.clear()
    c._costume_announced = True
    run(c, g, w, 2)
    check("Done is not fired at a busy screen either",
          not when(consts["COSTUME_DONE_TEXT"]), str(said))
    check("...but it is REMEMBERED, not dropped",
          c._costume_done_due is not None, str(c._costume_done_due))
    quiet[0] = True
    run(c, g, w, 1)
    check("...and goes up the moment the screen is free",
          len(when(consts["COSTUME_DONE_TEXT"])) == 1, str(said))

    # -- THE LONG SLICE -----------------------------------------------------
    #
    # A quarter of a second per tick meant handing control back dozens of
    # times a costume, each time paying the client's sleep and a whole tick of
    # reads to do nothing with. Taz is pinned and cannot collect anything, so
    # the preload gets a slice measured in seconds -- and the hold has to come
    # with it, because a hold written once a second is a teleport once a
    # second, and a second of falling is enough to void out.
    quiet[0] = True
    c, g, w = client(), Taz(), Work(3)
    said.clear()
    start(c, g, w)
    check("the preload is given the LONG budget, not an injection's",
          bool(w.budgets) and set(w.budgets) == {T.PRELOAD_BUDGET},
          f"{sorted(set(w.budgets))} vs {T.PRELOAD_BUDGET}")
    check("...and it really is longer than an injection's",
          T.PRELOAD_BUDGET > T.TICK_BUDGET,
          f"{T.PRELOAD_BUDGET} vs {T.TICK_BUDGET}")
    check("...with a keepalive, so the hold survives the longer slice",
          bool(w.keepalives) and all(k is not None for k in w.keepalives)
          and set(g.written) == {(1.0, 2.0, 3.0)},
          f"{len(g.written)} writes, "
          f"{sum(k is None for k in w.keepalives)} slice(s) without one")
    # ...and NOT one while there is nothing to hold. A hold at the wrong
    # place is far worse than no hold.
    c, g, w = client(), Taz(pos=None), Work(2)
    start(c, g, w)
    check("...and no keepalive at all while Taz has not resolved yet",
          bool(w.keepalives) and all(k is None for k in w.keepalives)
          and not g.written, str(g.written))

    # ================================================== TWEETY IS TALKING
    #
    # Linear mode walks the player into a level with Tweety saying his piece
    # before control is handed over. Not one byte comes off the disc until he
    # has finished, and no box of ours goes up over his.
    print("\n  and not a byte of it while the game is saying its own lines\n")

    quiet[0] = False                          # the game has words on screen
    c, g, w = client(), Taz(), Work(4)
    said.clear()
    lines = run(c, g, w, 30)                  # fifteen seconds of dialogue
    check("nothing is built while the game is talking",
          w.pumped == 0, str(w.pumped))
    check("...and nothing of ours is put on top of what it is saying",
          not said, str(said))
    check("...and Taz is not pinned during a scene he is not in control of",
          not g.written, str(g.written))
    check("...said once in the log, not thirty times",
          sum("finished its own lines" in s for s in lines) == 1, str(lines))

    quiet[0] = True                           # he stops
    lines += start(c, g, w) + run(c, g, w, 6)
    check("and it starts the moment he stops",
          w.pumped == 4 and len(when(consts["COSTUME_DONE_TEXT"])) == 1,
          f"pumped {w.pumped}, said {[s for _t, s, _d in said]}")

    # -- the gaps BETWEEN his lines -----------------------------------------
    #
    # Dialogue is lines with pauses between them. A single look at a quiet
    # game lands in one of those pauses about as often as it lands after the
    # last line, which is why the quiet has to hold rather than merely be
    # true once.
    flip = [0]

    def gappy():
        flip[0] += 1
        return flip[0] % 2 == 0               # quiet every other look

    quiet[0] = gappy
    c, g, w = client(), Taz(), Work(4)
    said.clear()
    run(c, g, w, 30)
    check("a pause between two lines is not mistaken for the end of them",
          w.pumped == 0, f"{w.pumped} after {flip[0]} looks")
    quiet[0] = True
    start(c, g, w)
    check("...but a real silence is", w.pumped > 0, str(w.pumped))

    # -- the backstop -------------------------------------------------------
    #
    # If the reading were ever stuck on, the cost has to be a wait and not the
    # whole feature.
    quiet[0] = False
    c, g, w = client(), Taz(), Work(2)
    said.clear()
    run(c, g, w, int(consts["COSTUME_QUIET_CAP"] / TICK) - 4)
    check("a signal stuck on has not given up early",
          w.pumped == 0, str(w.pumped))
    # Long enough for BOTH backstops. The quiet cap lets the build start; then
    # "Done!" waits COSTUME_DONE_WAIT for a screen that is never going to come
    # free -- this arm is the signal stuck on -- and says it anyway.
    run(c, g, w, 12 + int(consts["COSTUME_DONE_WAIT"] / TICK) + 2)
    check("...but it does give up, rather than costing the costumes",
          w.pumped == 2 and len(when(consts["COSTUME_DONE_TEXT"])) == 1,
          f"{w.pumped} pumped, "
          f"{len(when(consts['COSTUME_DONE_TEXT']))} Done")

    # -- a read that throws -------------------------------------------------
    def boom():
        raise RuntimeError("no connection")

    quiet[0] = boom
    c, g, w = client(), Taz(), Work(2)
    said.clear()
    run(c, g, w, 4)
    check("a gate that cannot read anything lets the build through",
          w.pumped == 2, str(w.pumped))
    quiet[0] = True


def main():
    T, D = world()
    dump = os.path.join(HERE, "ee_dump.bin")

    # ---------------------------------------------------------- 1. mirrors
    print("\n  the mirrored constants -- parsed out of tools/taz_inject.py\n")
    inj_src = os.path.join(HERE, "tools", "taz_inject.py")
    if not os.path.exists(inj_src):
        check("tools/taz_inject.py is readable", False, inj_src)
        literals = {}
    else:
        tree = ast.parse(open(inj_src, encoding="utf-8").read())
        literals = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for t in node.targets:
                # `C_UNIT, C_COUNT, C_DIR, C_FD = 0x04, 0x0C, 0x10, 0x18` is
                # one Assign with a Tuple target. Missing that is how four
                # real constants read as "not defined any more".
                pairs = (zip(t.elts, node.value.elts)
                         if isinstance(t, ast.Tuple)
                         and isinstance(node.value, ast.Tuple)
                         else [(t, node.value)])
                for name, val in pairs:
                    if not isinstance(name, ast.Name):
                        continue
                    try:
                        literals[name.id] = ast.literal_eval(val)
                    except (ValueError, TypeError):
                        pass
    SHARED = ("ALLOC", "NEW_PACKAGE_NODE", "LOAD_ACTOR", "BLOAD_RESOURCE",
              "FIND_PACKAGE", "FIND_LOADED_ACTOR", "LOAD_WHOLE_PACKAGE",
              "LOAD_COSTUME_BITS", "PRELOAD_EXTRAS", "PRELOAD_TABLE",
              "ATTACH_INSTANCE", "FIND_BONE", "TYPE_TEXTURE", "TYPE_SOUND",
              "FILE_STRING", "ALLOC_LINE", "ALLOC_FLAGS", "SENTINEL",
              "PAK_IN_MEMORY", "CRC_TABLE", "LEVEL_BYTE", "LANG_WORD",
              "LANG_SUFFIX", "O_COSTUME_PTR", "C_COSTUME", "GRANT_TABLE",
              "PARTS_TABLE", "ANIM_TABLE", "VOICE_TABLE", "COSTUME_BITS",
              "N_BITS", "SOUND_BANK_TABLE", "SOUND_BANK_ALT", "ATTACK_TABLE",
              "ATTACK_NONE", "ATTACK_NO_COSTUME", "EFFECT_DRAW_TABLE",
              "EFFECT_DRAW_N", "EFFECT_UPD_TABLE", "EFFECT_UPD_N",
              "BLAST_HOME", "BLAST_LEVELS", "BLAST_SIZE", "O_BLAST",
              "O_ATTACH", "O_INST_SKEL", "BLAST_BONES", "BLAST_PHASE",
              "BLAST_FLAG", "SPEAKERCASE", "RAPPER_ID", "SCE_LSEEK",
              "SCE_READ", "ARCHIVE_PTR", "C_UNIT", "C_COUNT", "C_DIR",
              "C_FD", "SEEK_SET", "SCRATCH_NAME", "STUB_ALLOC",
              "STUB_LOADACTOR", "STUB_BLOAD", "STUB_BLOAD_SOUND", "STUB_SEEK",
              "STUB_READ", "LEVEL_PACKAGE", "NO_COSSIE", "ANIM_SOUND",
              "SOUND_KEYWORD", "TAG_KEY", "POOL_KEY")
    for nm in SHARED:
        if nm not in literals:
            check(f"taz_inject.py still defines {nm}", False)
            continue
        check(f"{nm} agrees with taz_inject.py",
              getattr(T, nm) == literals[nm],
              f"{getattr(T, nm)!r} vs {literals[nm]!r}")
    # COSTUME_ROWS drops the home level, which logic.py owns instead
    rows = literals.get("COSTUME_ROWS", {})
    check("COSTUME_ROWS covers the same eleven costumes",
          set(rows) == set(T.COSTUME_ROWS), f"{sorted(rows)}")
    check("every costume's four case addresses agree with taz_inject.py",
          all(tuple(v[1:]) == T.COSTUME_ROWS.get(k) for k, v in rows.items()))
    # DISC_CHUNK deliberately DIFFERS from the tool's: the client reads while
    # the level is loading, where there is no streamed audio to starve, so it
    # can afford twice the chunk and half the calls. Still a multiple, so the
    # stub encoder is exercised on the same shapes.
    check("DISC_CHUNK is a multiple of the tool's and no smaller",
          T.DISC_CHUNK >= literals.get("DISC_CHUNK", 0)
          and T.DISC_CHUNK % literals.get("DISC_CHUNK", 1) == 0,
          f"{T.DISC_CHUNK} vs {literals.get('DISC_CHUNK')}")
    check("...and still fits the stub's 32-bit immediate",
          T.DISC_CHUNK < 0x80000000)

    check("HOME_LEVEL is exactly logic.COSTUME_LEVELS",
          T.HOME_LEVEL == {cid: lid for lid, cid, _nm in D.COSTUME_LEVELS},
          str(T.HOME_LEVEL))
    check("and taz_inject.py's own homes agree too",
          {k: v[0] for k, v in rows.items()} == T.HOME_LEVEL)
    game_src = open(os.path.join(WORLD, "game.py"), encoding="utf-8").read()
    m = re.search(r"^TAZ_PTR\s*=\s*(0x[0-9A-Fa-f]+)", game_src, re.M)
    check("_TAZ_PTR agrees with game.py",
          bool(m) and int(m.group(1), 0) == T._TAZ_PTR,
          m.group(1) if m else "not found")

    # ------------------------------------------------------ 2. the live API
    print("\n  the live memory API\n")
    pm = os.path.join(WORLD, "pcsx2_mem.py")
    defined = set(re.findall(r"^def\s+(\w+)", open(pm, encoding="utf-8").read(),
                             re.M))
    for nm in T.LIVE_MEM_API:
        check(f"pcsx2_mem defines {nm}()", nm in defined)
    body = open(os.path.join(WORLD, "costume_inject.py"),
                encoding="utf-8").read()
    used = set(re.findall(r"(?:self\.)?mem\.(\w+)\(", body))
    stray = sorted(used - set(T.LIVE_MEM_API))
    check("costume_inject uses only functions the live module has",
          not stray, ", ".join(stray) or ", ".join(sorted(used)))
    fake_api = {n for n in dir(FakeMem)
                if not n.startswith("_") and callable(getattr(FakeMem, n))}
    check("and the FAKE is no more capable than the real thing",
          fake_api == set(T.LIVE_MEM_API),
          f"extra {sorted(fake_api - set(T.LIVE_MEM_API))}")

    # -------------------------------------------------- 3. the package code
    print("\n  the package format, against taz_iso.py's own functions\n")
    try:
        import taz_iso as ISO
    except Exception as exc:                                # noqa: BLE001
        ISO = None
        check("taz_iso imports", False, repr(exc))
    if ISO:
        check("COSTUME_EXTRAS agrees", T.COSTUME_EXTRAS == ISO.COSTUME_EXTRAS)
        check("tag_block agrees on a mixed set",
              T.tag_block([b"a.bmp", b"b.obe"]) ==
              ISO.tag_block([b"a.bmp", b"b.obe"]))
        check("asset_tag agrees on every known extension",
              all(T.asset_tag(f"x{e}") == ISO.asset_tag(f"x{e}")
                  for e in (".bmp", ".gif", ".tga", ".lom", ".dat", ".obe",
                            ".wav", "")))

    if not os.path.exists(dump):
        print("\n  SKIPPED THE LIVE-SHAPED TESTS, NOT PASSED -- no "
              "ee_dump.bin\n")
        print(f"  {_fails} failure(s)\n")
        return 2 if not _fails else 1
    blob = open(dump, "rb").read()

    mem0 = FakeMem(blob)
    tbl = [mem0.read_u32(T.CRC_TABLE + i * 4) for i in range(256)]
    if ISO:
        check("name_crc agrees with taz_iso's",
              T.name_crc(b"costume\\tazwerewolf.obe", tbl) ==
              ISO.name_crc(b"costume\\tazwerewolf.obe", tbl))

    keeper = os.path.join(HERE, "keeper.ps2")
    if os.path.exists(keeper) and ISO:
        kb = open(keeper, "rb").read()
        check("build_pak rebuilds a real package byte-identically",
              ISO.rebuild(kb, tbl) == kb)
        # ...and OUR build_pak is the one doing it
        ents = ISO.pak_entries(kb)
        extras = ISO.pak_extras(kb)
        real = [(nm, kb[o:o + sz], extras[k])
                for k, sz, o, nm in sorted(ents, key=lambda t: t[2])
                if k not in (ISO.TAG_KEY, ISO.POOL_KEY)]
        align = min(o for k, _s, o, _n in ents
                    if k not in (ISO.TAG_KEY, ISO.POOL_KEY))
        tagsz = next(s for k, s, _o, _n in ents if k == ISO.TAG_KEY)
        tags = kb[ISO.pak_pool(kb):ISO.pak_pool(kb) + tagsz]
        check("and costume_inject.build_pak produces the same bytes",
              T.build_pak(real, tbl, unit=ISO.pak_unit(kb), header=kb[:0x40],
                          align=align, tags=tags) == kb)
    else:
        print("      (no keeper.ps2 -- the rebuild oracle is skipped)")

    # ------------------------------------------- 3b. A FULL LEVEL PACKAGE
    #
    # THE CASE THE ORACLE ABOVE CANNOT SEE. `keeper.ps2` and `cos05.ps2` have
    # a TWO-code tag block, `TEXRACTR`. A level package has three,
    # `TEXRACTRSET `, and entry +0x14 is a byte offset into it -- so a level
    # package is the only place a wrong type code can show up at all, and
    # every round-trip test this file ever ran was blind to it.
    #
    # It was wrong. `world.obe` is an .obe whose type is "SET " (offset 8),
    # `build_pak` derived the type from the extension, `.obe` means ACTR
    # (offset 4), and one byte in ten megabytes came back different. That is
    # the first thing a static patcher would have had to do.
    if ISO:
        print("\n  a FULL level package -- the three-code tag block\n")
        for lp in ("aqua.ps2", "deptstr.ps2"):
            p = os.path.join(HERE, lp)
            if not os.path.exists(p):
                print(f"      SKIPPED, NOT PASSED -- no {lp}")
                bump()
                continue
            lb = open(p, "rb").read()
            lents = ISO.pak_entries(lb)
            check(f"{lp} rebuilds byte-identically",
                  ISO.rebuild(lb, tbl) == lb,
                  f"{len(lb):,} B, {len(lents)} entries")
            lpool = ISO.pak_pool(lb)
            ltagsz = next(s for k, s, _o, _n in lents if k == ISO.TAG_KEY)
            ltags = lb[lpool:lpool + ltagsz]
            check(f"...and its tag block really has a third code",
                  ISO.tag_index(ltags, ISO.TAG_SET) is not None, str(ltags))
            # MUTATION: put the extension guess back, which is what shipped.
            lextras = ISO.pak_extras(lb)
            lreal = [(nm, lb[o:o + sz], lextras[k])
                     for k, sz, o, nm in sorted(lents, key=lambda t: t[2])
                     if k not in (ISO.TAG_KEY, ISO.POOL_KEY)]
            lalign = min(o for k, _s, o, _n in lents
                         if k not in (ISO.TAG_KEY, ISO.POOL_KEY))
            guessed = ISO.build_pak(lreal, tbl, unit=ISO.pak_unit(lb),
                                    header=lb[:0x40], align=lalign,
                                    tags=ltags)          # <- no src_tags
            nbad = sum(1 for x, y in zip(guessed, lb) if x != y)
            check("...and guessing the type from the extension instead gets "
                  "exactly one entry wrong, so this check has teeth",
                  len(guessed) == len(lb) and nbad == 1,
                  f"{nbad} byte(s) differ")
            check("...and that entry is world.obe",
                  ISO.rebuild(lb, tbl) == lb and any(
                      n.lower() == b"world.obe" for _k, _s, _o, n in lents))
        check("tag_index will not answer with an unaligned substring",
              ISO.tag_index(b"TEXRACTR", b"RACT") is None
              and ISO.tag_index(b"TEXRACTRSET ", ISO.TAG_SET) == 8)
        check("...and costume_inject's copy of it agrees",
              T.tag_index(b"TEXRACTR", b"RACT") is None
              and T.tag_index(b"TEXRACTRSET ", T.TAG_SET) == 8
              and T.fourcc_at(b"TEXRACTRSET ", 8) == T.TAG_SET)

    # ------------------------------------------- 4. a whole injection, faked
    print("\n  a whole injection: the surfer (0x5) into Looningdale's (9)\n")
    need = {n: os.path.join(HERE, n)
            for n in ("aqua.ps2", "deptstr.ps2", "cos05.ps2")}
    absent = [n for n, p in need.items() if not os.path.exists(p)]
    if absent:
        print(f"      SKIPPED, NOT PASSED -- missing {', '.join(absent)}")
        bump()
        print(f"\n  {_fails} failure(s)\n")
        return 1

    def fresh(**kw):
        mem = FakeMem(blob)
        members = {}
        for nm in ("aqua.ps2", "deptstr.ps2"):
            at, _sz = archive_lookup(mem, T, nm)
            members[at] = open(need[nm], "rb").read()
        g = FakeGame(mem, T, members)
        for k, v in kw.items():
            setattr(g, k, v)
        i = T.CostumeInjector(mem, g, level_costume={9: 0x5})
        return mem, g, i

    mem, g, inj = fresh()
    inj.begin(9)
    check("it decides to work", inj.state == "working", inj.detail)
    lines = drive(inj)
    check("the injection completes", inj.state == "done",
          f"{inj.state}: {inj.detail}")
    ref = open(need["cos05.ps2"], "rb").read()

    # THE BYTE-IDENTICAL PROOF, still here but restated.
    #
    # The live path now gives every texture a name unique to the build, so
    # what lands in memory is deliberately NOT cos05.ps2 any more. The
    # machinery that produces it is unchanged though, and that is what this
    # asserts: run the same pure functions with the OLD reference set and the
    # old tag and the result is still the file that is proven in play.
    tbl2 = [mem.read_u32(T.CRC_TABLE + i * 4) for i in range(256)]
    donor = open(need["aqua.ps2"], "rb").read()
    tgt = open(need["deptstr.ps2"], "rb").read()
    ents, extras = ISO.pak_entries(donor), ISO.pak_extras(donor)
    also = [a.lower().encode() for a in T.COSTUME_EXTRAS.get("aqua", [])]
    picked = [(nm, donor[o:o + sz], extras[k])
              for k, sz, o, nm in sorted(ents, key=lambda t: t[2])
              if nm.lower().startswith(b"costume\\") or nm.lower() in also]
    legacy, _r, _p = T.dedupe(picked, {e[3] for e in ISO.pak_entries(tgt)},
                              tbl2)
    rebuilt = T.build_pak(legacy, tbl2, unit=ISO.pak_unit(donor),
                          tags=T.tag_block([n for n, _b, _e in legacy]))
    check("the build machinery still produces cos05.ps2 byte for byte, which "
          "is the package proven in play", rebuilt == ref, f"{len(ref):,} B")

    # The header in memory is the LOADED form -- dir and pool are absolute
    # addresses now -- so the on-disc parser cannot read it. Walk it the way
    # the live code does.
    live = [n for n, _k in inj._container_names(inj._base)
            if n and not n.startswith("TagTable")]
    tex = [n for n in live
           if not n.lower().endswith(".obe") and "\\" in n]
    act = [n for n in live if n.lower().endswith(".obe")]
    want_act = {T.dec(n) for n, t in T.pak_assets(ref) if t == T.TYPE_ACTOR}
    check("the live package holds the same number of assets as that file",
          len(live) == len(T.pak_assets(ref)) + 1,
          f"{len(live)} vs {len(T.pak_assets(ref))}")
    check("EVERY texture carries a per-build alias, so it can never resolve "
          "to a stale copy from an earlier visit",
          bool(tex) and all(n.rpartition("\\")[2][:1] == "z" for n in tex),
          str(tex[:2]))
    check("...and NO actor is renamed, because SetCostume looks them up by "
          "the names baked into the game's own code",
          set(act) == want_act, str(sorted(set(act) ^ want_act))[:80])
    moved = sum(n for _o, n in g.reads)
    aq = archive_lookup(mem, T, "aqua.ps2")[1]
    check("it read a fraction of the donor, not the whole file",
          moved < aq // 8, f"{moved:,} of {aq:,} ({moved * 100.0 / aq:.1f}%)")
    check("no single disc read exceeded DISC_CHUNK",
          all(n <= inj._scratch[1] for _o, n in g.reads),
          f"largest {max(n for _o, n in g.reads):,} of {inj._scratch[1]:,}")
    # fd 0 is the GAME's descriptor for TAZ.PS2, not ours. Something else may
    # be reading it sequentially -- BSTREAM streams audio off the same file --
    # so wherever the game had it has to be where the game finds it.
    check("it puts the game's own file position back when it is done",
          g.seeks and g.seeks[-1] == 0, f"last seek {g.seeks[-1]}")

    # --- the ORDER, which is what made the model white --------------------
    kinds = [o[0] for o in g.order]
    first_actor = kinds.index("actor") if "actor" in kinds else -1
    loads = [i for i, o in enumerate(g.order)
             if o[0] == "load" and o[1] == T.TYPE_TEXTURE]
    check("the node is registered before any resource is loaded",
          kinds.index("node") < min(loads))
    check("EVERY texture is loaded before the FIRST actor",
          first_actor > max(loads), f"actor at {first_actor}, "
          f"last texture at {max(loads)}")
    n_tex = len({o[2] for o in g.order
                 if o[0] == "load" and o[1] == T.TYPE_TEXTURE})
    n_act = len({o[1] for o in g.order if o[0] == "actor"})
    check("every asset in the package was loaded exactly once",
          n_tex + n_act == len(T.pak_assets(ref)),
          f"{n_tex} textures + {n_act} actors vs {len(T.pak_assets(ref))}")
    check("every actor in the package registered, not just the body",
          n_act == len([1 for _n, t in T.pak_assets(ref) if t == T.TYPE_ACTOR]),
          f"{n_act} actor(s)")

    # ------------------------------------------------- THE BATCH RUNNER
    #
    # The only real code this project runs inside the game. Everything else is
    # a four-instruction thunk that sets an argument and tail-jumps, and a
    # thunk cannot be wrong about much. This one has a loop, a stack frame,
    # saved registers and a branch -- and the branch WAS wrong: written +15
    # where MIPS counts from the delay slot and wanted +14, which skipped
    # `move v0, s1` and returned whatever the last callee had left in v0.
    # Nothing short of running it would have found that.
    print("\n  the batch runner, executed instruction by instruction\n")
    bw = T.stub_batch()
    check("it is a self-contained block with a prologue and an epilogue",
          bw[0] == T.addiu(T.SP, T.SP, -0x50)
          and bw[-2] == T.JR_RA and bw[-1] == T.addiu(T.SP, T.SP, 0x50),
          f"{len(bw)} instructions")
    check("...saving the callee-saved registers as QUADWORDS, because R5900 "
          "registers are 128 bits wide and half of one handed back is worse "
          "than none",
          [bw[i] for i in (1, 2, 3, 4)]
          == [T.sq_(T.S0, 0x00, T.SP), T.sq_(T.S1, 0x10, T.SP),
              T.sq_(T.S2, 0x20, T.SP), T.sq_(T.RA, 0x30, T.SP)],
          str([hex(bw[i]) for i in (1, 2, 3, 4)]))
    check("...and restoring every one of them before it returns",
          {bw[i] for i in (25, 26, 27, 28)}
          == {T.lq_(T.RA, 0x30, T.SP), T.lq_(T.S2, 0x20, T.SP),
              T.lq_(T.S1, 0x10, T.SP), T.lq_(T.S0, 0x00, T.SP)},
          str([hex(bw[i]) for i in (25, 26, 27, 28)]))
    check("every delay slot is a nop, or the epilogue's own addiu",
          all(bw[i] == 0 for i in (9, 16, 23))
          and bw[30] == T.addiu(T.SP, T.SP, 0x50),
          str([hex(bw[i]) for i in (9, 16, 23, 30)]))
    check("the loop jumps back to the loop",
          bw[22] == T.jump(T.STUB_BATCH + 8 * 4), hex(bw[22]))
    check("and the exit branch lands ON `move v0, s1`, not past it -- the "
          "off-by-one this file caught",
          bw[8] == T.beq(T.S1, T.S2, 14) and bw[24] == T.move(T.V0, T.S1),
          f"{hex(bw[8])} / {hex(bw[24])}")

    # NOW RUN IT, against a table we wrote, and check it made exactly the
    # calls asked for, in order, with both arguments intact, and wrote each
    # answer back where the client reads it.
    mem_b, g_b, _ib = fresh()
    arena = 0x00E80000
    want = [(T.FIND_LOADED_ACTOR, arena + 0x800, 0),
            (T.FIND_LOADED_ACTOR, arena + 0x810, 7),
            (T.LOAD_COSTUME_BITS, 9, 0)]
    mem_b.write_u32(arena + T.BATCH_N, len(want))
    mem_b.write_u32(arena + T.BATCH_DONE, 0)
    for n, (fn, a0, a1) in enumerate(want):
        mem_b.write_bytes(arena + T.BATCH_ENTRIES + n * T.BATCH_STRIDE,
                          struct.pack("<IIII", fn, a0, a1, 0xFFFFFFFF))
    mem_b.write_bytes(arena + 0x800, b"one\0")
    mem_b.write_bytes(arena + 0x810, b"two\0")
    g_b.loaded_actors["two"] = 0x00ABCDE0
    mem_b.write_bytes(T.STUB_BATCH, T.words(bw))
    saw = []
    inner_b = g_b.call

    def watch(fn, a0=0, a1=0, wait=1.0):
        saw.append((fn, a0, a1))
        return inner_b(fn, a0, a1, wait)

    g_b.call = watch
    ran = g_b.call(T.STUB_BATCH, arena, 0)
    check("it gets through every entry and says how many",
          ran == len(want)
          and mem_b.read_u32(arena + T.BATCH_DONE) == len(want),
          f"returned {ran}, progress {mem_b.read_u32(arena + T.BATCH_DONE)}")
    check("...making exactly the calls asked for, in order, with BOTH "
          "arguments intact",
          saw[1:] == want, str(saw[1:]))
    rets = [mem_b.read_u32(arena + T.BATCH_ENTRIES + n * T.BATCH_STRIDE + 0x0C)
            for n in range(len(want))]
    check("...and every answer written back where the client reads it",
          rets == [0, 0x00ABCDE0, 1], str([hex(r) for r in rets]))
    mem_b.write_u32(arena + T.BATCH_N, 0)
    check("an empty table is a no-op, not a runaway",
          g_b.call(T.STUB_BATCH, arena, 0) == 0)

    # MUTATION: put the off-by-one back and watch the ANSWER go wrong while
    # the work still happens, which is exactly how it presented.
    bad = list(bw)
    bad[8] = T.beq(T.S1, T.S2, 15)
    mem_b.write_bytes(T.STUB_BATCH, T.words(bad))
    mem_b.write_u32(arena + T.BATCH_N, len(want))
    mem_b.write_u32(arena + T.BATCH_DONE, 0)
    broke = g_b.call(T.STUB_BATCH, arena, 0)
    check("MUTATION: a branch off by one returns the wrong thing while the "
          "progress word still says the work was done",
          broke != len(want)
          and mem_b.read_u32(arena + T.BATCH_DONE) == len(want),
          f"returned {broke}, progress "
          f"{mem_b.read_u32(arena + T.BATCH_DONE)}")

    # ...and the client REFUSES a runner that behaves like that instead of
    # believing whatever came back. That check is what stands between a build
    # of this game where the stub works and one where it does not.
    # `_prove_batch` writes the stub itself, which is right -- installing it
    # is part of proving it -- so the broken version has to come from where
    # the real one does.
    was_stub = T.stub_batch
    try:
        T.stub_batch = lambda at=T.STUB_BATCH: bad
        _mc, _gc, i_c = fresh()
        check("and the client's own proof refuses it, at run time, before "
              "anything depends on it",
              i_c._prove_batch() is False
              and any("batch runner" in n for n in i_c.notes),
              "; ".join(i_c.notes)[:80] or "no note at all")
    finally:
        T.stub_batch = was_stub
    _md, _gd, i_d = fresh()
    check("...while the real one passes that same proof",
          i_d._prove_batch() is True, "; ".join(i_d.notes)[:60])

    # --------------------------------------- the bulk registrar, 0x002E0D30
    #
    # One call instead of one per asset, and it is the GAME'S OWN function --
    # so the constants are checked against the game's own call sites, parsed
    # out of the dump. The same guard the mirrored addresses get, for the same
    # reason: a number that exists only in our source is a number nothing can
    # contradict.
    print("\n  the game's own bulk registrar\n")
    jal = 0x0C000000 | (T.LOAD_CONTAINER >> 2)
    sites, tags, masks = [], set(), set()
    for a in range(0x00100000, 0x00600000, 4):
        if struct.unpack_from("<I", blob, a)[0] != jal:
            continue
        sites.append(a)
        for b in range(a - 32, a + 8, 4):
            w = struct.unpack_from("<I", blob, b)[0]
            if w & 0xFFFF0000 == 0x34060000:          # ori a2, zero, imm
                tags.add(w & 0xFFFF)
            if w & 0xFFFF0000 == 0x24050000:          # addiu a1, zero, imm
                masks.add(w & 0xFFFF)
    check("the game calls it itself, in more than one place",
          len(sites) >= 4, f"{len(sites)} call sites")
    check("...always with the tag we pass", tags == {T.LOAD_CONTAINER_TAG},
          ", ".join(hex(t) for t in sorted(tags)))
    check("...and with both of the masks we pass, so neither is invented",
          {T.MASK_TEXTURE, T.MASK_SOUND} <= masks, f"seen {sorted(masks)}")
    check("...and NEVER with one covering ACTR, which is why actors still go "
          "through LoadActor",
          not any(m & (1 << T.TYPE_ACTOR) for m in masks), str(sorted(masks)))
    check("the type table says what we think it says",
          [bytes(mem0.read_bytes(T.TYPE_TABLE + t * 4, 4))
           for t in (T.TYPE_TEXTURE, T.TYPE_ACTOR, T.TYPE_SOUND)]
          == [b"TEXR", b"ACTR", b"SAMP"],
          str([bytes(mem0.read_bytes(T.TYPE_TABLE + t * 4, 4))
               for t in range(T.N_TYPES)]))
    check("...and our stub sets the two arguments notify cannot pass",
          T.stub_load_container()[:3]
          == [T.ori(T.A2, 0, T.LOAD_CONTAINER_TAG), T.move(T.A3, 0),
              T.jump(T.LOAD_CONTAINER)],
          str([hex(w) for w in T.stub_load_container()]))

    # THE ONE THAT MATTERS. Bulk and one-at-a-time have to register the same
    # set of names -- the entire point of doing it in one call is that nothing
    # else about the result changes.
    def unserial(n):
        """Drop the per-build `zNN_` alias, which differs between two runs.

        Every texture is renamed with a serial that bumps on every build of
        the session -- deliberately, so a second visit cannot resolve onto the
        first visit's copy. Comparing the raw names would only ever prove that
        the counter went up.
        """
        s = str(n)
        head, _, base = s.rpartition("\\")
        return (head + "\\" + base[4:]) if re.match(r"z[0-9a-f]{2}_", base) \
            else s

    def registered(bulk):
        was = T.BULK_REGISTER
        try:
            T.BULK_REGISTER = bulk
            _m, gg, ii = fresh()
            ii.begin(9)
            drive(ii)
            if ii.state != "done":
                return None, ii.detail
            return ({(o[1], unserial(o[2])) for o in gg.order
                     if o[0] == "load"}
                    | {("actor", unserial(o[1])) for o in gg.order
                       if o[0] == "actor"},
                    gg.order)
        finally:
            T.BULK_REGISTER = was

    fast, fast_order = registered(True)
    slow, _slow = registered(False)
    check("bulk registration loads EXACTLY what the per-asset loop loaded",
          fast is not None and fast == slow,
          str(sorted(str(x[1]) for x in (fast or set()) ^ (slow or set())))[:90])
    check("...including SKIPPING the TagTable and the name pool, whose tag "
          "offset is 0 and therefore points straight at TEXR",
          fast is not None
          and not any("TagTable" in str(n) for _t, n in fast),
          str(sorted(str(n) for _t, n in fast or set()))[:70])
    check("...and it really was one call, not seventeen",
          len([o for o in fast_order or [] if o[0] == "container"]) == 1,
          str([o for o in fast_order or [] if o[0] == "container"]))
    fk = [o[0] for o in fast_order or []]
    check("...and the ordering the whole thing turns on still holds: every "
          "texture before the first actor",
          "actor" in fk and "load" in fk
          and fk.index("actor") > max(i for i, o in enumerate(fast_order)
                                      if o[0] == "load"
                                      and o[1] == T.TYPE_TEXTURE))

    # --- the four rows ----------------------------------------------------
    slot = T.GRANT_TABLE + (9 - 3) * 4
    check("the grant row now points at the surfer's case",
          mem.read_u32(slot) == T.COSTUME_ROWS[0x5][0])
    check("all four rows were saved for the way out",
          len(inj._saved_rows) == 4, str(sorted(hex(a) for a in
                                                inj._saved_rows)))

    # --- leaving -----------------------------------------------------------
    before = {a: mem.read_u32(a) for a in inj._saved_rows}
    saved = dict(inj._saved_rows)
    check("the node is unlinked as soon as the injection is done, so it is "
          "never in the list during a level change",
          inj._node_name is None and not inj._find_node("cos05"),
          "; ".join(lines)[-80:])
    check("nothing of ours is left in the package list",
          not inj._find_node("cos05"))
    out = inj.leave()
    check("and every one of the four rows went back",
          all(mem.read_u32(a) == v for a, v in saved.items()))
    check("the rows really had been changed first",
          all(before[a] != v for a, v in saved.items()))
    check("the sentinel's own counter agrees with the walk",
          inj._walk_count() == mem.read_u32(T.SENTINEL + 0x214),
          f"{inj._walk_count()} vs {mem.read_u32(T.SENTINEL + 0x214)}")
    check("the injector is idle again", inj.state == "idle")

    # ------------------------------------------------- 5. the failure arms
    print("\n  the failure arms -- each must unwind COMPLETELY\n")

    def arm(label, expect_in, **kw):
        mem, g, i = fresh(**kw)
        i.begin(9)
        lines = drive(i)
        ok = i.state == "failed" and any(expect_in in s for s in lines)
        check(label, ok, f"{i.state}: " + ("; ".join(lines)[-110:] or "-"))
        # whatever happened, nothing may be left behind
        left = [a for a, v in i._saved_rows.items()]
        check("    ... and it left no table row behind", not left, str(left))
        check("    ... and no node behind", i._node_name is None)
        for a in (T.GRANT_TABLE, T.PARTS_TABLE, T.ANIM_TABLE, T.VOICE_TABLE):
            s = a + (9 - 3) * 4
            if mem.read_u32(s) != FakeMem(blob).read_u32(s):
                check("    ... and the table is pristine", False, hex(s))
                break
        else:
            check("    ... and all four tables are pristine", True)
        return mem, g, i

    # THE ONE THAT REACHED A PLAYER. Every injection aborted with "notify's
    # call stub is not installed", because Notifier.tick returns early on an
    # empty queue and attach() -- the only thing that installs the trampoline
    # -- therefore never ran.
    mem, g, i = fresh()
    check("the trampoline starts absent, as it really does", not g.installed())
    i.begin(9)
    drive(i)
    check("the injector installs the call stub itself rather than assuming it",
          i.state == "done" and g.installed(), f"{i.state}: {i.detail}")
    i.leave()
    mem, g, i = fresh(install_fails=True)
    i.begin(9)
    lines = drive(i)
    check("...and says so plainly when it cannot",
          i.state == "failed"
          and any("could not install the call stub" in s for s in lines),
          "; ".join(lines)[:90])

    arm("a refused allocation aborts", "no room",
        alloc_fail_over=200000)
    arm("a node the game cannot resolve by name aborts", "FindPackage",
        find_package_fails=True)
    arm("an actor left over from an earlier level aborts",
        "already registered",
        stale_actors={"costume\\tazaquasurfer.obe"})
    arm("a double-relocated particle texture aborts", "relocated more than",
        double_relocate=True)

    # the scratch allocation is the FIRST alloc; failing it must also be clean.
    # All three sizes, because a single refusal is now answered by asking for
    # a smaller buffer rather than by giving up.
    mem, g, i = fresh(alloc_fail_at=(1, 2, 3))
    i.begin(9)
    lines = drive(i)
    check("a refused scratch buffer aborts before anything is written",
          i.state == "failed" and i._node_name is None
          and not i._saved_rows, i.state)
    # ...but ONE refusal is not a refusal. A level with no room for 256KB may
    # have room for 64KB, and 64KB is what 1.1.0 shipped -- giving up on the
    # first no would have made a tight level lose its costume entirely.
    mem, g, i = fresh(alloc_fail_at=1)
    i.begin(9)
    drive(i)
    check("...but being refused the BIGGEST buffer just asks for a smaller one",
          i.state == "done" and i._scratch
          and i._scratch[1] == T.DISC_CHUNK_TRY[1],
          f"{i.state}, chunk {i._scratch[1]:,}" if i._scratch else i.state)
    check("...and the smallest it will settle for is what 1.1.0 shipped",
          T.DISC_CHUNK_TRY[-1] == T.DISC_CHUNK
          and T.DISC_CHUNK_TRY == tuple(sorted(T.DISC_CHUNK_TRY, reverse=True)),
          str(T.DISC_CHUNK_TRY))

    # --- vanilla is never touched -----------------------------------------
    print("\n  and the cases that must do NOTHING\n")
    mem, g, i = fresh()
    i.level_costume = {9: 0x6}            # the DJ IS level 9's own costume
    i.begin(9)
    check("a level keeping its own costume is left alone",
          i.state == "vanilla", i.detail)
    check("...having called nothing at all", not g.order, str(g.order[:3]))
    mem, g, i = fresh()
    i.level_costume = {}
    i.begin(9)
    check("a seed with no mapping is left alone", i.state == "vanilla")
    mem, g, i = fresh()
    i.level_costume = {19: 0x5}
    i.begin(19)
    check("a level with no package of its own is refused",
          i.state == "vanilla", i.detail)

    # -------------------------------- 4a. STREAMING IS NOT A TEARDOWN
    #
    # The guard that replaced the teardown race was too strict and it showed
    # up immediately: levels stream packages in as Taz moves, so demanding two
    # identical readings meant the answer was almost always "no" and every
    # swap came back with "the package list is still changing" even with the
    # player stood still in full control. GROWING is normal. Only SHRINKING is
    # a teardown.
    print("\n  a package list that is growing, as a live level's does\n")
    mem, g, i = fresh()
    grown = [0]
    real_walk = T.CostumeInjector._walk_count

    def growing(self):
        grown[0] += 1
        return real_walk(self) + grown[0]        # one more every look

    T.CostumeInjector._walk_count = growing
    try:
        i.begin(9)
        lines = drive(i)
        check("a list that keeps GROWING does not stop anything",
              i.state == "done", f"{i.state}: {i.detail}")
    finally:
        T.CostumeInjector._walk_count = real_walk
    i.leave()

    # ------------------------------------- 4b. THE TEARDOWN RACE, GUARDED
    #
    # `NewPackageNode did not add exactly one node (14 -> 9)` was seen in
    # play. The count went DOWN: the old level's packages were being freed
    # while a node was being registered. Nothing may start until the list has
    # been the same length twice running.
    print("\n  the teardown race\n")

    # The list has to be genuinely, strictly shorter on EVERY look for the
    # whole window, which is what a teardown is. An earlier version of this
    # test freed one node per look out of the handful the fake starts with,
    # ran out after three, and then sat at a constant length -- which is
    # settled, correctly, so the build went ahead and the test passed for the
    # wrong reason. `_walk_count` stops counting at 256, so a list cannot be
    # made long enough to outlast the shipped 240-look window either: the
    # first forty-odd looks would all report the cap and read as level.
    #
    # So: shorten the window, and give the fake enough nodes to keep losing
    # one for all of it. The behaviour under test is "shrinks on every look
    # in the window -> refuse", not the size of the window.
    SHIPPED_WINDOW = T.WAIT_FOR_SETTLED
    check("the shipped window is long enough to sit out a real teardown",
          SHIPPED_WINDOW >= 120, str(SHIPPED_WINDOW))

    WINDOW = 8
    mem, g, i = fresh()

    # decoys: real nodes on the real list, one per look plus room to spare
    decoy = 0x02900000
    for k in range(WINDOW + 4):
        at = decoy + k * 0x200
        head = mem.read_u32(T.SENTINEL + 0x80)
        mem.write_u32(at + 0x80, head)
        mem.write_u32(at + 0x84, T.SENTINEL)
        mem.write_u32(head + 0x84, at)
        mem.write_u32(T.SENTINEL + 0x80, at)
        mem.write_bytes(at + 0x90, b"decoy%02d\0" % k)

    real_walk = T.CostumeInjector._walk_count
    seen = []

    def shrink(self):
        # one node is freed between every reading, exactly as a teardown does
        head = self.mem.read_u32(T.SENTINEL + 0x80)
        nxt = self.mem.read_u32(head + 0x80)
        if nxt and nxt != T.SENTINEL:
            self.mem.write_u32(T.SENTINEL + 0x80, nxt)
            self.mem.write_u32(nxt + 0x84, T.SENTINEL)
        n = real_walk(self)
        seen.append(n)
        return n

    T.CostumeInjector._walk_count = shrink
    T.WAIT_FOR_SETTLED = WINDOW
    try:
        i.begin(9)
        lines = drive(i)
        check("a package list that never stops shrinking stops the build",
              i.state == "failed"
              and any("still tearing down" in s for s in lines),
              f"{i.state}: " + "; ".join(lines)[-70:])
        check("...having really watched it shrink, not just been told so",
              len(seen) > WINDOW and all(b < a for a, b in zip(seen, seen[1:])),
              str(seen))
        check("...before anything of ours is in the game's list",
              i._node_name is None)
        check("...and before a single booth row is written",
              not i._saved_rows)
    finally:
        T.CostumeInjector._walk_count = real_walk
        T.WAIT_FOR_SETTLED = SHIPPED_WINDOW

    # ------------------------------------------------ 4c. THE PRELOAD
    print("\n  building every costume up front\n")
    # FORCED ON FOR THIS SECTION, because it now ships OFF. `PRELOAD_ALL` is
    # answered inside `preload_wanted`, so with the shipped default every check
    # below would be reading an empty list and passing for the wrong reason --
    # the quietest kind of failure this suite has. The mechanism still has to
    # work: it is a rung of the bisect ladder, and a rung nobody tests is a
    # rung that does not work on the day it is finally wanted. Put back at the
    # end of the heap-budget block. Not a try/finally on purpose -- that would
    # reindent three hundred lines to guard against an exception that already
    # takes the whole run down.
    was_preload_all = T.PRELOAD_ALL
    T.PRELOAD_ALL = True
    check("...and the preload it is about to exercise ships OFF, after the "
          "Tazland freeze -- this section turns it on deliberately",
          was_preload_all is False, str(was_preload_all))
    mem, g, i = fresh()
    # Only the two the fake disc can serve -- aqua and deptstr are the
    # packages placed in it, so the surfer and the DJ are buildable here.
    i.level_costume = {9: 0x5, 6: 0x6}
    check("it knows which costumes the seed still needs",
          sorted(i.preload_wanted()) == [0x5, 0x6],
          str(sorted(hex(c) for c in i.preload_wanted())))
    # The number the player is shown is the pair, because the remaining count
    # on its own drops by one the moment the level they walked in on is
    # dressed, and "10" under a seed that moved 11 reads like one went astray.
    check("...and how many the seed moved in total, which does not move",
          i.preload_total() == 2, str(i.preload_total()))
    i.in_world = True
    i._settled()
    spoke = []
    for _ in range(400):
        if not i.preload_wanted():
            break
        spoke += i.preload_tick(budget=9e9)
    spoke += i.preload_tick(budget=9e9)          # and one look past the end
    check("and builds them all without dressing anything",
          not i.preload_wanted() and not i._saved_rows,
          str(sorted(hex(c) for c in i._cache)))
    check("...with the total unchanged by any of it",
          i.preload_total() == 2, str(i.preload_total()))
    # The injector used to announce this too, and the client announces it on
    # the tick it puts "Done!" on screen -- so complete was printed twice.
    # Driving the whole preload and reading everything it said is the only
    # version of this check that can see that; asking an already-finished
    # preload says nothing either way, which is a quiet skip.
    check("...saying nothing about being complete -- that is the client's line",
          not any("ready" in s for s in spoke), str(spoke))
    # A level keeping its own costume is not a costume anybody has to build,
    # so it must not be counted in either number.
    j = fresh()[2]
    j.level_costume = {9: 0x5, 6: 0x6, 10: 0x0}     # 0x0 IS level 10's own
    check("...and a level keeping its own costume is in neither number",
          j.preload_total() == 2 and sorted(j.preload_wanted()) == [0x5, 0x6],
          f"{j.preload_total()} / {sorted(hex(c) for c in j.preload_wanted())}")
    check("...leaving nothing of ours in the game's package list",
          i._node_name is None and not i._find_node("cos05"))
    # THE ONE THAT PUT THE DISC-ERROR SCREEN UP. A build takes far longer
    # than one tick's budget, so a preload driven a slice at a time must
    # RESUME. The first version kept the generator in a local, threw it away
    # every tick and started again -- leaving a package node registered each
    # time, which the game then walked on the next level load.
    mem, g, i = fresh()
    i.level_costume = {9: 0x5}
    i.in_world = True
    i._settled()
    for _ in range(4000):
        if not i.preload_wanted():
            break
        i.preload_tick(budget=0.0005)          # a slice at a time, as it runs
    check("a preload driven in tiny slices still finishes",
          not i.preload_wanted(), str(sorted(hex(c) for c in i._cache)))
    check("...having allocated ONCE, not once per tick",
          len([o for o in g.order if o[0] == "alloc"]) <= 3,
          f"{len([o for o in g.order if o[0] == 'alloc'])} allocations")
    check("...and registered ONE node, which it then removed",
          len(g.nodes) == 1 and not i._find_node("cos05"),
          f"{len(g.nodes)} node(s)")

    # and a level change mid-build must leave nothing behind
    mem, g, i = fresh()
    i.level_costume = {9: 0x5}
    i.in_world = True
    i._settled()
    i.preload_tick(budget=0.02)
    check("a half-finished preload really is half finished",
          i._preload_gen is not None)
    left = i.cancel_preload()
    check("cancelling it leaves nothing of ours in the package list",
          i._node_name is None and not i._find_node("cos05"),
          "; ".join(left)[:50])

    mem, g, i = fresh()
    i.level_costume = {9: 0x5, 6: 0x6}
    i.in_world = True
    i._settled()
    for _ in range(400):
        if not i.preload_wanted():
            break
        i.preload_tick(budget=9e9)
    reads_before = len(g.reads)
    i.begin(9)
    drive(i)
    check("after which entering a level costs NO disc reads at all",
          i.state == "done" and len(g.reads) == reads_before,
          f"{len(g.reads) - reads_before} reads, {i.state}")
    calls = len([o for o in g.order if o[0] in ("alloc", "node", "actor")])
    check("...and allocates nothing and registers nothing",
          calls == len([o for o in g.order
                        if o[0] in ("alloc", "node", "actor")]))
    i.leave()

    # ------------------------------ 4e. WHAT A LEVEL ENTRY COSTS THE PLAYER
    #
    # EVERY CALL COUNTED HERE HAPPENS IN WORLD. `client.py` sets `in_world`
    # unconditionally, inside a block that already sits below its own
    # `g.in_world()` gate -- deliberately, because registering a node while
    # the old level is being torn down was seen to race -- so NEED_WORLD
    # moves nothing onto a loading screen in the shipping client and Taz is
    # stood there for all of it. Each call costs at least one game frame: the
    # trampoline runs it on the game's NEXT frame and `notify.call` polls.
    #
    # It was 21 calls, on EVERY entry, including LoadWholePackage of the
    # donor's cossie bank and its SFX bank -- synchronously, inside a frame.
    # The package cache never covered `_dress` or `_sound`, which is why a
    # preload made no difference at all to the stutter at a level's door.
    print("\n  what a level entry costs, in trampolined calls\n")
    FN = {getattr(T, n): n for n in dir(T)
          if n.isupper() and isinstance(getattr(T, n), int)}
    COSSIE = [f"surfvoice{n}.wav" for n in range(6)]
    SFX = ["surfboardwhack.wav", "surfjump.wav", "sandskid.wav"]

    def sounded():
        """A fake that can serve the two packages a sound phase asks for.

        The wav names are invented, and that is fine: what is asserted below
        is the GATE, and the gate does not care what they are called. What it
        does care about is that LoadWholePackage ANSWERS, which the stock
        fake never did -- so none of this code had ever been reached.
        """
        class Seen(list):
            """The outer calls, with everything the game was asked hanging
            off it. The difference between the two IS the batching."""
            deep = None

        m, gg, ii = fresh()
        gg.packages = {"aquacossie_uk": list(COSSIE), "aquasound": list(SFX)}
        seen = Seen()
        inner = gg.call

        def counted(fn, a0=0, a1=0, wait=1.0):
            # TWO counts, and the difference between them is the whole point
            # of batching. `seen` is the outer calls -- one game frame each,
            # which is the budget. `seen.deep` is everything the game was
            # actually asked to do, including from inside a batch, which is
            # what "did the sound phase run" wants to know.
            if not gg.in_batch:
                seen.append(fn)
            seen.deep.append(fn)
            return inner(fn, a0, a1, wait)
        seen.deep = []
        gg.call = counted
        return m, gg, ii, seen

    def entry(gg, ii, seen, lid=9):
        seen.clear()
        seen.deep.clear()
        ii.begin(lid)
        drive(ii)
        entry.deep = list(seen.deep)
        return list(seen)

    def named(fns):
        return ", ".join(f"{fns.count(f)}x{FN.get(f, hex(f))}"
                         for f in dict.fromkeys(fns))

    mem, g, i, seen = sounded()
    firstin = entry(g, i, seen)
    check("the sound phase runs at all, now the fake can serve a bank",
          firstin.count(T.LOAD_WHOLE_PACKAGE) == 2
          and entry.deep.count(T.STUB_BLOAD_SOUND) >= len(SFX),
          f"{entry.deep.count(T.STUB_BLOAD_SOUND)} sound ops in "
          f"{len(firstin)} calls: {named(firstin)}")
    i.leave()
    backin = entry(g, i, seen)
    check("...and walking back in loads NO package at the door",
          i.state == "done" and T.LOAD_WHOLE_PACKAGE not in backin,
          named(backin))
    check("...and asks the game about sound exactly ONCE, which is the "
          "gate's own probe",
          entry.deep.count(T.STUB_BLOAD_SOUND) == 1,
          str(entry.deep.count(T.STUB_BLOAD_SOUND)))
    # 24 before the gate, against this same fake. What is left is three
    # registry lookups verifying the package cache, the donor's extras
    # preload, LoadCostumeBits, five container-0 SEARCHES for the particle
    # slots -- which cannot load or relocate anything -- and the gate's one
    # probe. Nothing in that list reads the disc.
    check("...so a re-entry is a HANDFUL of calls, where it used to be 24",
          len(backin) <= 8, f"{len(backin)}: {named(backin)}")
    backin_snd = entry.deep.count(T.STUB_BLOAD_SOUND)

    # THE GATE IS EVIDENCE, NOT A FLAG, and this is the difference. Empty the
    # resource list under it -- which is exactly what section 5's open
    # question looks like if the answer turns out to be "they do not survive
    # a level change" -- and it has to NOTICE rather than trust its own
    # bookkeeping and leave the costume mute.
    i.leave()
    g.resources.clear()
    purged = entry(g, i, seen)
    deep_purged = list(entry.deep)
    check("a SOUND list emptied under us is noticed, not trusted",
          deep_purged.count(T.STUB_BLOAD_SOUND) > 1,
          f"{deep_purged.count(T.STUB_BLOAD_SOUND)} sound ops")
    check("...and it says so, because that is the measurement section 5 "
          "asked for",
          any("do NOT survive" in n for n in i.notes),
          "; ".join(i.notes)[-90:])

    # MUTATION: take the gate's memory away with everything still resident.
    # The same entry has to get expensive again -- otherwise the budget above
    # is measuring something other than the gate.
    i.leave()
    i._sound_done.clear()
    ungated = entry(g, i, seen)
    # DEEP, because batching has made the outer counts close together on
    # purpose. What the gate saves is WORK the game does, and that is what
    # the deep count is.
    # SOUND work specifically, and DEEP -- batching has brought the outer
    # counts close together on purpose, so what the gate saves has to be
    # counted as work the game does rather than as frames.
    check("without its memory the same entry does the whole sound phase "
          "again, so the budget above really is watching the gate",
          entry.deep.count(T.STUB_BLOAD_SOUND) > backin_snd * 4,
          f"{entry.deep.count(T.STUB_BLOAD_SOUND)} sound ops vs "
          f"{backin_snd}, in {len(ungated)} calls vs {len(backin)}")

    # THE PRELOAD DOES NOT DO THE SOUNDS, AND THAT IS DELIBERATE NOW.
    #
    # It did, for three rounds, and it worked -- a level entry never loaded a
    # package at its door. What it cost was 1.6MB of the game's heap, read out
    # of the archive directory: eleven cossie banks and the level sound banks,
    # loaded by the game's own LoadWholePackage and never unloaded, on top of
    # the ~4.5MB of costume packages the preload already holds. A new save
    # walking into Tazland stopped loading.
    mem, g, i, seen = sounded()
    i.level_costume = {9: 0x5}
    i.in_world = True
    i._settled()
    for _ in range(4000):
        if not i.preload_wanted():
            break
        i.preload_tick(budget=9e9)
    check("the preload builds the package and leaves the SOUNDS to the door",
          0x5 in i._cache and not i._sound_done,
          str(sorted(i._sound_done.items())))
    firstever = entry(g, i, seen)
    check("...so the door is where the banks are loaded, once, for the "
          "costume that level actually wears",
          i.state == "done" and firstever.count(T.LOAD_WHOLE_PACKAGE) == 2,
          named(firstever))

    # ...and the switch still switches, because a switch nobody tests is a
    # switch that does not work on the day it is finally wanted.
    was_flag = T.PRELOAD_SOUND
    try:
        T.PRELOAD_SOUND = True
        mem, g, i, seen = sounded()
        i.level_costume = {9: 0x5}
        i.in_world = True
        i._settled()
        for _ in range(4000):
            if not i.preload_wanted():
                break
            i.preload_tick(budget=9e9)
        check("PRELOAD_SOUND=True does the sounds in the preload instead",
              0x5 in i._sound_done, str(sorted(i._sound_done.items())))
        on = entry(g, i, seen)
        check("...and then the door loads nothing at all",
              T.LOAD_WHOLE_PACKAGE not in on, named(on))
    finally:
        T.PRELOAD_SOUND = was_flag

    # -- THE HEAP BUDGET ----------------------------------------------------
    #
    # The injector's real cost is that every costume the seed moves sits in
    # RAM for the whole session and nothing frees it. Without a cap, one
    # costume too many is a console that stops; with one, it is a costume that
    # stays vanilla and a line saying which.
    check("there IS a cap, and it is smaller than a PS2",
          0 < T.LEAK_CAP < 32 * 1024 * 1024, f"{T.LEAK_CAP:,} bytes")
    mem, g, i = fresh()
    i.level_costume = {9: 0x5, 6: 0x6}
    i.in_world = True
    i._settled()
    i.leaked = T.LEAK_CAP
    said = []
    for _ in range(50):
        said += i.preload_tick(budget=9e9)
    check("...and past it the preload stops rather than taking more",
          not i._cache and any("stopped" in x for x in said),
          "; ".join(said)[:70] or "said nothing")
    check("...saying so ONCE, not once a tick",
          sum("stopped" in x for x in said) == 1, str(len(said)))
    # THE COSTUMES ARE NOT LOST -- and `preload_wanted` is NOT what decides
    # that, which is why this check used to assert a freeze.
    #
    # `begin` reads `level_costume`, so a level whose costume the cap skipped
    # still dresses at its own door. That is the promise, and it holds. The
    # old version of this check tested it by asserting the skipped costumes
    # were STILL IN `preload_wanted()` -- and that same list is what
    # `client.costume_preload` pins Taz to. A cap that leaves it non-empty
    # forever pins him forever: `_write_pos` every tick, "Preparing
    # costumes..." re-raised over him, and the `not wanted` branch that gives
    # him back never reached. `leak_cap=1m` did exactly that in play, and this
    # check called it correct.
    check("...and the preload stops WANTING them, which is what gives Taz back",
          i.preload_wanted() == [],
          str(sorted(hex(c) for c in i.preload_wanted())))
    # MUTATION: it is the cap's latch that empties the list, not a seed with
    # nothing left in it.
    i._leak_said = False
    check("...and that emptiness is the latch, not an empty seed",
          sorted(i.preload_wanted()) == [0x5, 0x6],
          str(sorted(hex(c) for c in i.preload_wanted())))
    i._leak_said = True
    # ...and the promise itself, asked of the thing that actually keeps it.
    i.begin(9)
    check("...while the door still dresses a costume the cap skipped -- they "
          "are not lost, they are only not preloaded",
          i.state == "working" and i.costume == 0x5,
          f"{i.state}: {i.detail}")
    # MUTATION: under the cap it carries on as before.
    mem, g, i = fresh()
    i.level_costume = {9: 0x5}
    i.in_world = True
    i._settled()
    for _ in range(400):
        if not i.preload_wanted():
            break
        i.preload_tick(budget=9e9)
    check("...while under it, nothing changes",
          0x5 in i._cache and 0 < i.leaked < T.LEAK_CAP,
          f"{i.leaked:,} bytes for one costume")

    # -- AND THE SHIPPED DEFAULT, PUT BACK ----------------------------------
    #
    # OFF, and the four runs that settled it are written over the flag itself.
    # The short version: the game has ONE heap, `bkHeapReset` is reached only
    # from main at boot, and nothing rewinds it on a level load -- so every
    # costume the preload builds is gone from the heap for the session, and no
    # value of `leak_cap` makes ~4.5MB fit in the ~2.19MB of slack the dump
    # records at peak.
    T.PRELOAD_ALL = was_preload_all
    check("the preload ships OFF -- it is what froze Tazland, and the heap "
          "it takes from is never given back",
          T.PRELOAD_ALL is False, str(T.PRELOAD_ALL))
    # ...and with it off, nothing is wanted, which is what keeps the client
    # from pinning Taz and putting a box up for a build that will not happen.
    mem, g, i = fresh()
    i.level_costume = {9: 0x5, 6: 0x6}
    check("...so nothing is preloaded, and the client never takes the hold",
          i.preload_wanted() == [],
          str(sorted(hex(c) for c in i.preload_wanted())))
    # MUTATION: the emptiness is the flag, not the fixture.
    T.PRELOAD_ALL = True
    check("...and that is the flag talking, not an empty seed",
          sorted(i.preload_wanted()) == [0x5, 0x6],
          str(sorted(hex(c) for c in i.preload_wanted())))
    T.PRELOAD_ALL = was_preload_all
    # ...while the door still dresses the level's own costume, which is the
    # whole reason turning it off is affordable.
    i.begin(9)
    check("...while the door still dresses level 9 -- the feature works, it "
          "just builds one costume at a time now",
          i.state == "working" and i.costume == 0x5,
          f"{i.state}: {i.detail}")

    # -------------------------------------- 5a. THE LOADING SCREEN BARRIER
    print("\n  the loading-screen barrier\n")
    mem, g, i = fresh()
    i.begin(9)
    drive(i, in_world=False)
    check("the whole build runs with the level still loading",
          i.state == "working" and i._base and i._blob_len,
          f"{i.state}: {i.detail}")
    # BYTES, not reads. The read COUNT is now deliberately small -- the assets
    # come off in contiguous runs -- so counting reads would have started
    # failing for the exact reason it was written to celebrate.
    check("...and it really did the expensive part there",
          sum(n for _o, n in g.reads) > 100000
          and any(o[0] == "actor" for o in g.order),
          f"{sum(n for _o, n in g.reads):,} B in {len(g.reads)} reads")
    # ...BUT IT DID NOT PROVE THE BATCH RUNNER THERE. The first batch of a
    # session allocates a block and then runs code that has never executed on
    # this machine; doing that while a level is still building puts two
    # first-times inside the busiest window the game has, which is where a new
    # save walking into Tazland froze. The slow path costs frames. This costs
    # the console.
    check("the batch runner is NOT proved while the level is still loading",
          i._batch_ok is None and not i._batch_at,
          f"batch_ok={i._batch_ok}, arena=0x{i._batch_at:X}")
    check("...and the injection got that far anyway, one call at a time",
          i._base and i._our_actors, f"{len(i._our_actors)} actor(s)")
    check("...but NOTHING that needs the level has happened yet",
          not i._saved_rows,
          str(sorted(hex(a) for a in i._saved_rows)))
    for a in (T.GRANT_TABLE, T.PARTS_TABLE, T.ANIM_TABLE, T.VOICE_TABLE):
        pass
    check("...so the four booth rows are untouched",
          all(mem.read_u32(a + (9 - 3) * 4)
              == FakeMem(blob).read_u32(a + (9 - 3) * 4)
              for a in (T.GRANT_TABLE, T.PARTS_TABLE, T.ANIM_TABLE,
                        T.VOICE_TABLE)))
    n_calls = len(g.order)
    drive(i, in_world=True)
    check("and once the level is up it finishes", i.state == "done",
          f"{i.state}: {i.detail}")
    check("...having spent almost nothing after the barrier",
          len(g.order) - n_calls < n_calls,
          f"{len(g.order) - n_calls} calls after vs {n_calls} before")
    i.leave()

    # ------------------------------------------------ 5b. REUSING A BUILD
    #
    # The bug Caleb hit: leave a level, walk back in, and the second build's
    # `BLoadResource(0, name)` finds the FIRST visit's texture -- still
    # registered, pointing into the earlier package. The offset in the error
    # was NEGATIVE, which is what gave it away.
    print("\n  walking back into a level\n")
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    first_base, first_reads = i._base, len(g.reads)
    allocs_after_first = g.allocs
    i.leave()
    # The resource and actor registries survive, which is the real behaviour
    # and exactly what makes the naive path fail.
    i.begin(9)
    lines = drive(i)
    check("a second visit succeeds rather than aborting",
          i.state == "done", f"{i.state}: {i.detail}")
    check("...by REUSING the package already in memory",
          i._base == first_base and len(g.reads) == first_reads,
          f"base 0x{i._base:08X}, {len(g.reads) - first_reads} new disc reads")
    check("...and allocating nothing new either",
          g.allocs == allocs_after_first, f"{g.allocs - allocs_after_first}")
    i.leave()

    # AND IF THE BLOCK HAS BEEN TAKEN OVER. Nothing in the game frees a
    # client-made allocation, so this should never happen -- but if it did,
    # the actors registered out of it are dangling and LoadActor cannot
    # re-resolve them. Refusing is the only honest answer, and it must be a
    # clean refusal rather than Taz wearing freed memory.
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    base = i._base
    i.leave()
    mem.write_bytes(base, b"\x00" * 0x40)          # somebody else took it
    i.begin(9)
    lines = drive(i)
    check("a block that no longer holds our header is NOT trusted",
          i.state == "failed", f"{i.state}: {i.detail[:60]}")
    check("...and it refuses for the right reason -- the actors it would "
          "need are registered out of memory that is gone",
          any("already registered" in s for s in lines),
          "; ".join(lines)[-70:])
    check("...leaving the level pristine",
          not i._saved_rows and i._node_name is None)

    # the names really are unique per build
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    base_a = i._base
    a_names = {n for n, _k in i._container_names(base_a)
               if n and "\\" in n and not n.lower().endswith(".obe")}
    i.leave()
    # Clobber it so the cache refuses and a genuine second build happens --
    # `leave()` has already cleared i._base by this point.
    mem.write_bytes(base_a, b"\x00" * 0x40)
    i.begin(9)
    drive(i)
    b_names = {n for n, _k in i._container_names(i._base)
               if n and "\\" in n and not n.lower().endswith(".obe")}
    check("two builds never share a texture name",
          a_names and not (a_names & b_names),
          f"{len(a_names & b_names)} shared of {len(a_names)}")
    i.leave()

    # -------------------------------------------- 5c. the level lifecycle
    print("\n  the level lifecycle, driven the way client.tick() drives it\n")

    def bits_calls(g):
        return [o for o in g.order
                if o[0] == "call" and o[1] == T.LOAD_COSTUME_BITS]

    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    n_before = len(bits_calls(g))
    i.leave(level_changed=True)
    check("a LEVEL CHANGE does not re-run LoadCostumeBits -- level set-up is "
          "its one caller and runs it anyway",
          len(bits_calls(g)) == n_before, str(len(bits_calls(g)) - n_before))
    check("...but the four rows still went back",
          all(mem.read_u32(a + (9 - 3) * 4)
              == FakeMem(blob).read_u32(a + (9 - 3) * 4)
              for a in (T.GRANT_TABLE, T.PARTS_TABLE, T.ANIM_TABLE,
                        T.VOICE_TABLE)))
    check("and the injector forgets which level it was for", i.level is None)

    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    n_before = len(bits_calls(g))
    i.leave(level_changed=False)
    check("an unwind INSIDE the level does re-run it, or the next catcher "
          "kill throws the donor's particles",
          len(bits_calls(g)) == n_before + 1)

    # the budget: a tick must come back, and the next one must carry on
    mem, g, i = fresh()
    i.begin(9)
    first = i.tick(budget=0.0)
    check("a zero budget does no work and does not finish",
          i.state == "working" and not first, f"{i.state}")
    drive(i)
    check("and pumping it afterwards still completes", i.state == "done")
    i.leave()

    # TWO LEVELS IN A ROW -- the shape a `1 for 1` seed actually has. Only two
    # packages are on the fake disc, so the pair that can be driven end to end
    # is the surfer into Looningdale's and the DJ into Looney Lagoon: donor
    # aqua -> target deptstr, then donor deptstr -> target aqua. The DJ also
    # takes the blast branch, which no other costume does.
    #
    # `purge()` models the level teardown rebuilding the resource lists. The
    # counts DO change per level (752/232/156 in level 5, 714/141/73 in the
    # hub), so something rebuilds them; whether our entries are among them is
    # the one thing section 5 of the handoff still lists as unmeasured, so it
    # is tested BOTH WAYS below.
    def purge(g):
        g.loaded_actors.clear()
        g.resources.clear()

    mem, g, i = fresh()
    i.level_costume = {9: 0x5, 6: 0x6}
    i.begin(9)
    drive(i)
    ok9, detail9 = i.state == "done", i.detail
    i.leave()
    purge(g)
    i.begin(6)
    drive(i)
    check("two different levels in a row both dress",
          ok9 and i.state == "done",
          f"9={ok9} ({detail9}); 6={i.state} ({i.detail})")
    check("the second level's rows are ITS costume's rows",
          mem.read_u32(T.GRANT_TABLE + (6 - 3) * 4)
          == T.COSTUME_ROWS[0x6][0])
    check("the DJ also moved the two ghettoblast effect rows",
          len(i._saved_effect) == 2, str(sorted(hex(a)
                                                for a in i._saved_effect)))
    eff = dict(i._saved_effect)
    i.leave()
    check("and leaving put both effect rows back",
          all(mem.read_u32(a) == v for a, v in eff.items()))
    for lvl in (9, 6):
        check(f"level {lvl}'s four rows are pristine again",
              all(mem.read_u32(a + (lvl - 3) * 4)
                  == FakeMem(blob).read_u32(a + (lvl - 3) * 4)
                  for a in (T.GRANT_TABLE, T.PARTS_TABLE, T.ANIM_TABLE,
                            T.VOICE_TABLE)))

    # RE-ENTERING THE SAME LEVEL. With the purge, this is the ordinary case and
    # must simply work -- a player walks out of a level and back into it all
    # the time.
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    i.leave()
    purge(g)
    i.begin(9)
    drive(i)
    check("walking back into a level dresses it again",
          i.state == "done", f"{i.state}: {i.detail}")
    i.leave()

    # THE SAME COSTUME IN A SECOND LEVEL. This is the case that used to be
    # impossible: the actors are already in the global registry from the first
    # level, LoadActor short-circuits on a name already there without
    # re-resolving anything, and re-registering was refused. Caching by
    # COSTUME rather than by (level, costume) makes it a non-event -- the
    # package is level-independent now, so the second level simply uses it.
    mem, g, i = fresh()
    i.level_costume = {9: 0x5, 14: 0x5}
    i.begin(9)
    drive(i)
    reads_after_first = len(g.reads)
    i.leave()
    i.begin(14)
    lines = drive(i)
    check("the same costume wanted by a SECOND level just works",
          i.state == "done", f"{i.state}: {i.detail}")
    check("...reusing the package rather than re-registering its actors",
          len(g.reads) == reads_after_first,
          f"{len(g.reads) - reads_after_first} new disc reads")
    check("...and level 14 gets ITS OWN four rows",
          mem.read_u32(T.GRANT_TABLE + (14 - 3) * 4)
          == T.COSTUME_ROWS[0x5][0])
    i.leave()

    # The refusal is still there for the case the cache cannot cover: a block
    # that is gone AND actors still registered from it.
    mem, g, i = fresh(stale_actors={"costume\\tazaquasurfer.obe"})
    i.begin(9)
    lines = drive(i)
    check("a stale registration with no usable package is still refused",
          i.state == "failed" and any("already registered" in s
                                      for s in lines),
          f"{i.state}: " + "; ".join(lines)[-70:])
    check("...and leaves the level pristine",
          all(mem.read_u32(a + (9 - 3) * 4)
              == FakeMem(blob).read_u32(a + (9 - 3) * 4)
              for a in (T.GRANT_TABLE, T.PARTS_TABLE, T.ANIM_TABLE,
                        T.VOICE_TABLE)))

    # ----------------------------------- 5c. THE CLIENT'S OWN QUIET HOURS
    print("\n  and nothing said about a feature that is switched off\n")
    death_silence_checks()

    # ------------------------------- 5b. WHAT THE PLAYER SEES DURING A BUILD
    #
    # client.py cannot be imported here -- it drags in the whole of
    # Archipelago's CommonClient -- so the real `costume_preload` is lifted
    # out of the shipped source with `ast` and run against stand-ins. That
    # tests the text that actually ships, which a hand-copied version would
    # not.
    print("\n  the box on screen, and Taz held under it\n")
    print("\n  what one trampolined call costs in PINE traffic\n")
    notify_call_checks()
    print("\n  the bisect ladder, without a rebuild\n")
    env_override_checks(T)
    preload_ui_checks(T)

    # ------------------------------------------------- 6. mutation testing
    print("\n  mutation tests -- break it deliberately and watch it fail\n")
    real_rows = dict(T.COSTUME_ROWS)
    T.COSTUME_ROWS[0x5] = (0xDEADBEE0, 0xDEADBEE4, 0xDEADBEE8, 0xDEADBEEC)
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    check("a wrong grant-row address does NOT silently pass",
          i.state == "done" and mem.read_u32(T.GRANT_TABLE + 6 * 4)
          == 0xDEADBEE0, "the write itself is not the guard")
    i.leave()
    T.COSTUME_ROWS.clear()
    T.COSTUME_ROWS.update(real_rows)

    real_home = dict(T.HOME_LEVEL)
    T.HOME_LEVEL[0x5] = 5                 # lie about where the surfer lives
    mem, g, i = fresh()
    i.begin(9)
    lines = drive(i)
    check("a wrong HOME_LEVEL is caught (the donor has no costume assets)",
          i.state == "failed", f"{i.state}: " + "; ".join(lines)[-90:])
    T.HOME_LEVEL.clear()
    T.HOME_LEVEL.update(real_home)

    real_seek = T.SCE_LSEEK
    T.SCE_LSEEK = real_seek + 8
    check("stub_seek encodes the address it is given",
          T.stub_seek()[1] != T.jump(real_seek))
    T.SCE_LSEEK = real_seek

    saved_build = T.build_pak

    def wrong_build(*a, **kw):
        out = bytearray(saved_build(*a, **kw))
        out[0x2000] ^= 0xFF
        return bytes(out)
    T.build_pak = wrong_build
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    got = bytes(mem.read_bytes(i._base, len(ref)))
    check("a corrupted build is visible in the byte comparison",
          got != T.loaded_header(ref, i._base) + ref[0x40:])
    i.leave()
    T.build_pak = saved_build

    # and prove the check that matters most really does fire
    mem, g, i = fresh()
    i.begin(9)
    drive(i)
    mem.write_u32(T.GRANT_TABLE + 6 * 4, 0x11111111)
    i.leave()
    check("leave() restores a row even after something else moved it",
          mem.read_u32(T.GRANT_TABLE + 6 * 4)
          == FakeMem(blob).read_u32(T.GRANT_TABLE + 6 * 4))

    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
