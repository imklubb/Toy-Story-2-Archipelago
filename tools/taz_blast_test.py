#!/usr/bin/env python3
"""taz_blast_test.py -- drive `taz_inject.py blast fix` against a FAKE PINE.

    py -3.13 tools\\taz_blast_test.py

Offline. No emulator, no server. Needs dj9.bin and djX.bin in the repo root and
SKIPS LOUDLY without them, because a quiet skip looks exactly like a pass.

WHY THIS EXISTS. `sound` shipped last session with LOAD_WHOLE_PACKAGE undefined
and died at the emulator with a NameError, because offline only --check-only
had ever run and the line that builds the load message had never executed. The
first run of THIS harness caught the identical bug in `blast` -- C_COSTUME
undefined -- before it cost a run. A check that does not execute the code the
emulator will execute is not covering it.

Six cases, and the last four are the failure arms, which is where a live verb
does damage:

  1. djX.bin -- level 4, rapper worn, +0x1DC null. THE REAL SCENARIO. Asserts
     the buffer is allocated, all four bones written, phase and flag zeroed,
     and THE PUBLISH-LAST ORDERING: costumeObj+0x1DC must be the very last
     write, or a frame can read a garbage +0x192C out of fresh heap and try to
     draw it. The trampoline fires from the game's own per-frame tick, so that
     window is real.
  2. dj9.bin -- level 9. Must refuse: the game allocates its own, and a second
     one would orphan it (teardown frees only what is in the field).
  3. +0x1DC already set. Must refuse, same reason.
  4. A speakercase bone fails to resolve. Must NOT publish -- null is the safe
     state.
  5. The allocator returns nothing.
  6. The boombox has no instance.

ATTACH_INSTANCE is emulated exactly rather than stubbed -- it is three
instructions -- so case 1 resolves the boombox out of his REAL level-4 memory
rather than out of an invention.
"""
import os
import struct
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT as HERE                            # noqa: E402

import taz_inject as T                                        # noqa: E402

FAKE_HEAP = 0x00C00000



class FakeMem:
    def __init__(self, blob):
        self.d = bytearray(blob)
        self.writes = []

    def read_u32(self, a):
        return struct.unpack_from("<I", self.d, a)[0] if a + 4 <= len(self.d) else 0

    def write_u32(self, a, v):
        self.writes.append((a, v))
        if a + 4 <= len(self.d):
            struct.pack_into("<I", self.d, a, v & 0xFFFFFFFF)

    def read_bytes(self, a, n):
        return bytes(self.d[a:a + n])

    def write_bytes(self, a, b):
        self.d[a:a + len(b)] = b

    def valid_ptr(self, p):
        return 0x00100000 <= p < 0x02000000


class FakeNotify:
    """Emulates the three functions blast calls, from their real semantics.

    ATTACH_INSTANCE is only three instructions, so it is emulated exactly
    rather than stubbed:
        002428F0  lw v0, 0x1CC(a0)      ; the costume object
        002428F8  sll v1, a1, 2
        00242904  addu v1, v0, v1
        0024290C  lw v0, 0x10(v1)       ; -> [cobj + index*4 + 0x10]
    """

    def __init__(self, mem, alloc_ok=True, bones_ok=True, inst_ok=True):
        self.mem, self.calls = mem, []
        self.alloc_ok, self.bones_ok, self.inst_ok = alloc_ok, bones_ok, inst_ok
        self.next_heap = FAKE_HEAP

    def call(self, fn, a0, a1, wait=0):
        self.calls.append((fn, a0, a1))
        if fn == T.STUB_ALLOC:
            if not self.alloc_ok:
                return 0
            p, self.next_heap = self.next_heap, self.next_heap + a0 + 0x20
            return p
        if fn == T.ATTACH_INSTANCE:
            if not self.inst_ok:
                return 0
            cobj = self.mem.read_u32(a0 + 0x1CC)
            return self.mem.read_u32(cobj + (a1 << 2) + 0x10)
        if fn == T.FIND_BONE:
            return (0x00650000 + len(self.calls) * 0x40) if self.bones_ok else 0
        raise AssertionError(f"blast called an unexpected function 0x{fn:08X}")


def run(case, blob, **kw):
    mem = FakeMem(blob)
    G = types.SimpleNamespace(mem=mem, TAZ_PTR=0x003FF060)
    notify = FakeNotify(mem, **kw)
    T._world = lambda: (G, None, notify)
    T.log = lambda m: print("      log| " + m)
    print(f"\n{'=' * 72}\n  CASE: {case}\n{'=' * 72}")
    rc = T.cmd_blast(types.SimpleNamespace(verb2="fix"))
    print(f"  -> exit {rc}")
    return rc, mem, notify




def main():
    dj9p, djXp = os.path.join(HERE, "dj9.bin"), os.path.join(HERE, "djX.bin")
    missing = [p for p in (dj9p, djXp) if not os.path.exists(p)]
    if missing:
        print("\n  SKIPPED, NOT PASSED -- missing "
              + ", ".join(os.path.basename(p) for p in missing))
        print("  dj9.bin  = level 9, DJ worn, paused mid-attack (the baseline)")
        print("  djX.bin  = the DJ injected into another level (the bug)\n")
        return 2
    dj9, djX = open(dj9p, "rb").read(), open(djXp, "rb").read()
    res = []

    if os.path.exists(T.BLAST_SAVED):
        os.remove(T.BLAST_SAVED)
    rc, mem, _ = run("djX.bin -- level 4, rapper worn, +0x1DC null", djX)
    taz = mem.read_u32(0x003FF060)
    cobj = mem.read_u32(taz + 0x1CC)
    sub = mem.read_u32(cobj + 0x1DC)
    pub = [i for i, (a, _v) in enumerate(mem.writes) if a == cobj + 0x1DC]
    last = len(pub) == 1 and pub[0] == len(mem.writes) - 1
    ok = (rc == 0 and sub == FAKE_HEAP
          and all(mem.read_u32(sub + o) for o in T.BLAST_BONES)
          and mem.read_u32(sub + T.BLAST_FLAG) == 0
          and mem.read_u32(sub + T.BLAST_PHASE) == 0 and last)
    print(f"\n  buffer 0x{sub:08X}   publish-last held: {last}")
    res.append(("allocates, wires four bones, publishes LAST", ok))

    # THE SECOND GATE: both per-level effect rows must now hold level 9's arms
    rows_ok = (mem.read_u32(T.EFFECT_DRAW_TABLE + (4 - 1) * 4) == 0x00227E34
               and mem.read_u32(T.EFFECT_UPD_TABLE + 4 * 4) == 0x00228414)
    res.append(("repoints BOTH per-level effect rows to level 9's arms",
                rows_ok))
    saved_ok = os.path.exists(T.BLAST_SAVED)
    if saved_ok:
        import json as _j
        sv = _j.load(open(T.BLAST_SAVED))["rows"]
        saved_ok = (sv.get(str(T.EFFECT_DRAW_TABLE + 12)) == 0x00227E44
                    and sv.get(str(T.EFFECT_UPD_TABLE + 16)) == 0x00228420)
    res.append(("saves the ORIGINAL no-op arms, not its own", saved_ok))

    # a re-run must not overwrite the saved originals with our own values
    rc, mem2, _ = run("re-run on an already-fixed level -- must not "
                      "re-save its own values", bytes(mem.d))
    import json as _j2
    sv2 = _j2.load(open(T.BLAST_SAVED))["rows"]
    res.append(("a re-run keeps the first-seen originals",
                sv2.get(str(T.EFFECT_DRAW_TABLE + 12)) == 0x00227E44))

    rc, m, _ = run("dj9.bin -- level 9 allocates it itself", dj9)
    res.append(("refuses in level 9, writes nothing", rc == 0 and not m.writes))

    b = bytearray(djX)
    struct.pack_into("<I", b, cobj + 0x1DC, 0x00AAAAAA)
    rc, m, nf = run("+0x1DC already set -- must not allocate a SECOND buffer",
                    bytes(b))
    # it may still repoint the rows -- that half is idempotent and necessary --
    # but it must not allocate, and must not touch +0x1DC.
    res.append(("leaves an existing buffer alone and does not allocate",
                rc == 0 and m.read_u32(cobj + 0x1DC) == 0x00AAAAAA
                and not any(f == T.STUB_ALLOC for f, _a, _b in nf.calls)))

    for label, kw in (("a speakercase bone does not resolve", {"bones_ok": False}),
                      ("the allocator returns nothing", {"alloc_ok": False}),
                      ("the boombox has no instance", {"inst_ok": False})):
        rc, m, _ = run(label + " -- must not publish", djX, **kw)
        c = m.read_u32(m.read_u32(0x003FF060) + 0x1CC)
        res.append((label + ": leaves +0x1DC null",
                    rc == 1 and m.read_u32(c + 0x1DC) == 0))

    print("\n" + "=" * 72)
    for label, ok in res:
        print(f"    {'ok  ' if ok else 'FAIL'}  {label}")
    bad = sum(1 for _l, o in res if not o)
    print(f"\n  {len(res) - bad}/{len(res)} passed\n")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
