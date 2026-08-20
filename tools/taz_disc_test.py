#!/usr/bin/env python3
r"""taz_disc_test.py -- drive `taz_inject.py disc` against a FAKE PINE.

    py -3.13 tools\taz_disc_test.py

Offline. Needs ee_dump.bin, and deptstr.ps2 for the full-fidelity case; says
so and SKIPS LOUDLY without them.

WHAT IS BEING PROVED, AND WHY IT MATTERS
----------------------------------------
The client does NOT need the player's ISO. The game already has the disc open
-- TAZ.PS2 on EE fd 0 -- and sceLseek/sceRead are linked and callable, so the
client asks the GAME to read the costume assets it wants. That removes the
whole ISO-path problem: nothing to configure, nothing to auto-detect, and it
works with CHD and CSO because PCSX2 handles the container, not us.

THE FAKE DISC IS THE REAL FILE. `sceRead` here serves bytes out of the actual
`deptstr.ps2`, placed at the byte offset the real archive gives it
(LBA 41359 * 2048 = 0x050C7800). So the header parse, the directory read and
the by-CRC asset lookup all run against genuine disc bytes rather than an
invention -- if the arithmetic is wrong anywhere, the header comes back
nonsense here exactly as it would at the emulator.

Two independent facts agree on that placement, which is what makes the fake
trustworthy: the archive directory in ee_dump.bin says deptstr.ps2 is
10,252,288 bytes, and the file taz_iso.py extracts from the real disc is
10,252,288 bytes.
"""

import os
import struct
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT as HERE                            # noqa: E402

import taz_inject as T                                        # noqa: E402

FAKE_HEAP = 0x00D00000
_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


class FakeMem:
    def __init__(self, blob):
        self.d = bytearray(blob)

    def read_u32(self, a):
        return struct.unpack_from("<I", self.d, a)[0] if a + 4 <= len(self.d) else 0

    def write_u32(self, a, v):
        struct.pack_into("<I", self.d, a, v & 0xFFFFFFFF)

    def read_bytes(self, a, n):
        return bytes(self.d[a:a + n])

    def write_bytes(self, a, b):
        if a + len(b) > len(self.d):
            self.d.extend(b"\0" * (a + len(b) - len(self.d)))
        self.d[a:a + len(b)] = b

    def valid_ptr(self, p):
        return 0x00100000 <= p < 0x02000000


class FakeDisc:
    """sceLseek / sceRead over a synthetic TAZ.PS2.

    Only one file is placed in it -- deptstr.ps2, at the offset the real
    archive gives. A read outside that window returns zeros, which is exactly
    what a wrong offset would look like at the emulator, so the failure mode
    is faithful too.
    """

    def __init__(self, mem, member_at, member_bytes, short=None, fail_seek=False):
        self.mem, self.at, self.blob = mem, member_at, member_bytes
        self.extra = {}
        self.pos, self.short, self.fail_seek = 0, short, fail_seek
        self.reads, self.next_heap = [], FAKE_HEAP

    def call(self, fn, a0, a1, wait=0):
        if fn == T.STUB_ALLOC:
            p, self.next_heap = self.next_heap, self.next_heap + a0 + 0x20
            return p
        if fn == T.STUB_SEEK:
            if self.fail_seek:
                return 0xFFFFFFF5
            self.pos = a1
            return a1
        if fn == T.STUB_READ:
            n = self._pending_len()
            if self.short is not None:
                n = min(n, self.short)
            src, lo = self.blob, self.pos - self.at
            for eat, ebytes in self.extra.items():
                if eat <= self.pos < eat + len(ebytes):
                    src, lo = ebytes, self.pos - eat
                    break
            chunk = bytearray(n)
            for i in range(n):
                j = lo + i
                if 0 <= j < len(src):
                    chunk[i] = src[j]
            self.mem.write_bytes(a1, bytes(chunk))
            self.reads.append((self.pos, n))
            self.pos += n
            return n
        raise AssertionError(f"disc called an unexpected function 0x{fn:08X}")

    def _pending_len(self):
        """The length is baked into the stub, so read it back out -- that
        checks the stub encoder as a side effect."""
        w0 = self.mem.read_u32(T.STUB_READ)
        w1 = self.mem.read_u32(T.STUB_READ + 4)
        return ((w0 & 0xFFFF) << 16) | (w1 & 0xFFFF)


def _bump():
    global _fails
    _fails += 1


def run(label, mem, disc, _fn=None, **kw):
    G = types.SimpleNamespace(mem=mem, TAZ_PTR=0x003FF060)
    T._world = lambda: (G, None, disc)
    T.log = lambda m: print("      log| " + m)
    print(f"\n{'=' * 72}\n  {label}\n{'=' * 72}")
    args = types.SimpleNamespace(verb2="header", name="deptstr.ps2",
                                 asset=None, size=0x40)
    for k, v in kw.items():
        setattr(args, k, v)
    rc = (_fn or T.cmd_disc)(args)
    print(f"  -> exit {rc}")
    return rc


def main():
    dump = os.path.join(HERE, "ee_dump.bin")
    pak = os.path.join(HERE, "deptstr.ps2")
    if not os.path.exists(dump):
        print("\n  SKIPPED, NOT PASSED -- no ee_dump.bin\n")
        return 2
    blob = open(dump, "rb").read()
    if not os.path.exists(pak):
        print(f"\n  SKIPPED, NOT PASSED -- no deptstr.ps2 next to ee_dump.bin.")
        print("  Extract it with:  py -3.13 tools\\taz_iso.py archive "
              "--extract deptstr.ps2\n")
        return 2
    member = open(pak, "rb").read()

    mem = FakeMem(blob)
    arc = mem.read_u32(T.ARCHIVE_PTR)
    unit = mem.read_u32(arc + T.C_UNIT)
    cnt = mem.read_u32(arc + T.C_COUNT)
    base = mem.read_u32(arc + T.C_DIR)
    tbl = [mem.read_u32(T.CRC_TABLE + i * 4) for i in range(256)]

    def crc(t):
        c = 0
        for b in t.encode():
            c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
        return c

    key = crc("deptstr.ps2")
    hit = next(((mem.read_u32(base + i * 0x20), mem.read_u32(base + i * 0x20 + 8))
                for i in range(cnt)
                if mem.read_u32(base + i * 0x20 + 4) == key), None)
    print("\n  the fake disc\n")
    check("deptstr.ps2 is in the archive", hit is not None, str(hit))
    lba, size = hit
    check("the archive's size and the extracted file agree",
          size == len(member), f"{size:,} vs {len(member):,}")
    at = lba * unit
    check("its byte offset is LBA * unit", at == lba * 2048, hex(at))

    disc = FakeDisc(mem, at, member)
    rc = run("header -- the whole proof of the approach", mem, disc)
    check("the header read succeeds and looks sane", rc == 0)
    check("it issued exactly one seek+read pair for 64 bytes",
          disc.reads == [(at, 0x40)], str(disc.reads))

    disc = FakeDisc(FakeMem(blob), at, member)
    rc = run("dir -- header, then the directory, then one asset by CRC",
             disc.mem, disc, verb2="dir", size=0x20000,
             asset="costume\\dex.obe")
    check("the directory walk succeeds", rc == 0)
    check("it read the header, then the directory, in that order",
          len(disc.reads) >= 2 and disc.reads[0] == (at, 0x40)
          and disc.reads[1][0] > at, str(disc.reads[:2]))
    check("every read was inside deptstr.ps2's extent",
          all(at <= o and o + n <= at + size for o, n in disc.reads),
          str([(hex(o), n) for o, n in disc.reads[:4]]))
    check("no single read exceeded DISC_CHUNK",
          all(n <= T.DISC_CHUNK for _o, n in disc.reads),
          f"largest {max(n for _o, n in disc.reads)}")

    # failure arms -- a live verb does damage in these, not in the happy path
    disc = FakeDisc(FakeMem(blob), at, member, fail_seek=True)
    rc = run("the seek fails -- must stop, not read garbage", disc.mem, disc)
    check("a failed seek stops before the header is trusted", rc == 1)

    disc = FakeDisc(FakeMem(blob), at, member, short=8)
    rc = run("a short read -- must stop", disc.mem, disc, size=0x40)
    check("a short header read is refused", rc == 1)

    disc = FakeDisc(FakeMem(blob), at + 0x800, member)   # wrong offset
    rc = run("the WRONG offset -- must be caught by the sanity check",
             disc.mem, disc)
    check("a header read from the wrong place is rejected as not sane",
          rc == 1)

    # ---- THE REAL PROOF -------------------------------------------------
    # Build a costume package from disc reads ALONE and compare it byte for
    # byte with one built the old way, from the ISO, that is already working
    # in play. Donor aqua (the surfer), target deptstr, reference cos05.ps2 --
    # the triple that happens to be extractable here. It exercises dedupe
    # properly: the surfer collides with deptstr on 9 names.
    def member_at(nm):
        k = crc(nm)
        h = next(((mem.read_u32(base + i * 0x20),
                   mem.read_u32(base + i * 0x20 + 8))
                  for i in range(cnt)
                  if mem.read_u32(base + i * 0x20 + 4) == k), None)
        return (h[0] * unit, h[1]) if h else None

    need = {n: os.path.join(HERE, n)
            for n in ("aqua.ps2", "deptstr.ps2", "cos05.ps2")}
    absent = [n for n, p in need.items() if not os.path.exists(p)]
    if absent:
        print(f"\n  SKIPPED, NOT PASSED -- missing {', '.join(absent)}")
        print("  aqua.ps2 and deptstr.ps2 come from taz_iso.py archive "
              "--extract; cos05.ps2 is the built surfer package.\n")
        _bump()
    else:
        m2 = FakeMem(blob)
        aq_at, aq_sz = member_at("aqua.ps2")
        dp_at, _ = member_at("deptstr.ps2")
        disc = FakeDisc(m2, aq_at, open(need["aqua.ps2"], "rb").read())
        disc.extra = {dp_at: open(need["deptstr.ps2"], "rb").read()}
        rc = run("discbuild -- the surfer, built from disc reads alone",
                 m2, disc, _fn=T.cmd_discbuild, donor="aqua",
                 target="deptstr", prefix="costume\\",
                 verify=need["cos05.ps2"], out=None)
        check("a package built from disc reads is BYTE-IDENTICAL to the one "
              "built from the ISO, which is proven in play", rc == 0)
        moved = sum(n for _o, n in disc.reads)
        check("it read only a fraction of the donor, not the whole file",
              moved < aq_sz // 8,
              f"{moved:,} bytes of {aq_sz:,} ({moved * 100.0 / aq_sz:.1f}%)")

    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
