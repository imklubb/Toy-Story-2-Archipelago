#!/usr/bin/env python3
"""taz_sentinel.py -- prove the free space in SLUS_202.36 stays free.

Section 9.17 found 45KB of zeros at 0x0045CD48 that were still zero in
`ee_dump.bin`, and section 3c of TAZ_NEXT_SESSION says the obvious thing
about that: ONE DUMP IS ONE MOMENT. A region being untouched in one snapshot
is necessary evidence and not sufficient, and a trampoline living in memory
the game reuses is a crash somebody else reports.

So before a single instruction of trampoline is written, this tool fills the
region with a pattern, builds a disc that is otherwise byte-for-byte vanilla,
and gives you something to check a later dump against.

    py -3.13 tools\\taz_sentinel.py plan
        What would be written, and whether the region really is zero -- in
        the FILE and in whatever ee_dump.bin is lying around.

    py -3.13 tools\\taz_sentinel.py write --out D:\\taz_sentinel.bin
        A disc identical to the source except for the sentinel. Self-checks
        that claim by re-reading the output.

    py -3.13 tools\\taz_sentinel.py check ee_dump.bin
        After playing: is it still there, byte for byte?

THE PATTERN IS THE ADDRESS. The word at vaddr V is `V ^ 0xA5A5A5A5`, which
makes three things true at once:

  - it is never zero, so "the region got zeroed again" is distinguishable
    from "the region was never written";
  - every word differs from every other word, so a block that got MOVED
    rather than overwritten still names where it came from;
  - no word is a plausible address (0x0045CD48 becomes 0xA5E068ED, which
    is outside the EE's 32MB), so anything that loads a pointer through
    this region faults loudly instead of wandering off.

A CRASH IS A RESULT. The region is inside the loaded image, not .bss, so if
the game reads it expecting the zeros the linker put there, a sentinel disc
will misbehave -- and that misbehaviour is the answer this tool exists to
get. Do not treat a bad boot as a broken tool; treat it as the region being
refused, narrow with `--bytes`, and try the other candidates.
"""

import argparse
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT, DUMP, load_patcher                   # noqa: E402

_pkg = load_patcher()
E = __import__(_pkg.__name__ + ".taz_elf", fromlist=["*"])
P = __import__(_pkg.__name__ + ".taz_patch", fromlist=["*"])
I = __import__(_pkg.__name__ + ".taz_iso", fromlist=["*"])

# ------------------------------------------------------------- the candidates
# Both come from 9.17. The second is recorded so that `plan` can say out loud
# what the dump says about it, which is not what 9.17 says about it.
REGIONS = {
    "big": (0x0045CD48, 45168),
    "text": (0x00100104, 63),
}
DEFAULT_REGION = "big"
KEY = 0xA5A5A5A5


def sentinel_word(vaddr):
    return (vaddr ^ KEY) & 0xFFFFFFFF


def sentinel_bytes(base, size):
    """The pattern for [base, base+size), 4-byte aligned throughout."""
    if base % 4 or size % 4:
        raise ValueError(f"0x{base:08X}+{size} is not word-aligned -- the "
                         f"pattern is addressed by word and a ragged edge "
                         f"would make `check` disagree with `write`")
    out = bytearray(size)
    for i in range(0, size, 4):
        struct.pack_into("<I", out, i, sentinel_word(base + i))
    return bytes(out)


def region_of(args):
    base, size = REGIONS[args.region]
    if getattr(args, "bytes", None):
        if args.bytes > size:
            raise ValueError(f"{args.bytes} is more than the {size} bytes "
                             f"region '{args.region}' has")
        size = args.bytes - (args.bytes % 4)
    return base, size


# ------------------------------------------------------------------ readers
def zero_run(blob, at, lo=0, hi=None):
    """The contiguous run of zeros containing `at`, as (start, end)."""
    hi = len(blob) if hi is None else hi
    if blob[at]:
        return at, at
    s = at
    while s > lo and blob[s - 1] == 0:
        s -= 1
    e = at
    while e < hi and blob[e] == 0:
        e += 1
    return s, e


def source_elf(iso=None, allow_loose=False):
    """(source, disc, iso name, Elf) for the vanilla executable.

    `allow_loose` lets `plan` answer from the loose SLUS_202.36 in the repo
    root when no disc is to hand -- the same bytes, and the question `plan`
    asks is about the executable rather than about the image. `write` never
    allows it, because there is nothing to write a disc FROM.
    """
    try:
        src = I.find_iso(iso)
    except (ValueError, SystemExit, FileNotFoundError):
        src = None
    if src is None or not os.path.exists(str(src)):
        loose = os.path.join(ROOT, E.ELF_NAME)
        if allow_loose and os.path.exists(loose):
            with open(loose, "rb") as f:
                return loose, None, E.ELF_NAME, E.Elf(f.read())
        raise ValueError(
            f"no disc image, and no loose {E.ELF_NAME} in {ROOT}. "
            f"Pass --iso PATH.")
    disc = I.Disc(src)
    name, blob = E.elf_on_disc(disc)
    return src, disc, name, E.Elf(blob)


def dump_bytes(path):
    """A RAM dump, where file offset IS the EE address. See taz_dis."""
    with open(path, "rb") as f:
        return f.read()


# --------------------------------------------------------------------- plan
def cmd_plan(args):
    base, size = region_of(args)
    print(f"\n  region '{args.region}'  0x{base:08X} .. 0x{base + size:08X}"
          f"   {size:,} bytes\n")

    src, disc, name, elf = source_elf(args.iso, allow_loose=True)
    try:
        off = elf.off(base, size)
    except ValueError as exc:
        print(f"  REFUSED: {exc}\n")
        return 1
    print(f"  {os.path.basename(src)} -> {name}")
    print(f"  file offset 0x{off:08X}"
          f"   (so this is loaded data, not .bss)")
    blob = elf.blob
    clean = all(b == 0 for b in blob[off:off + size])
    s, e = zero_run(blob, off)
    print(f"  zero in the FILE: {'yes' if clean else 'NO'}"
          f"   run 0x{base - (off - s):08X}..0x{base + (e - off):08X}"
          f"  ({e - s:,} bytes)")
    if disc is not None:
        disc.close()

    if os.path.exists(DUMP):
        d = dump_bytes(DUMP)
        seg = d[base:base + size]
        dirty = sum(1 for b in seg if b)
        s2, e2 = zero_run(d, base)
        print(f"  zero in {os.path.basename(DUMP)}: "
              f"{'yes' if not dirty else f'NO -- {dirty} non-zero byte(s)'}"
              f"   run 0x{s2:08X}..0x{e2:08X}  ({e2 - s2:,} bytes)")
    else:
        print(f"  no {os.path.basename(DUMP)} to compare against")

    # What the OTHER candidate looks like, because 9.17 recorded it as clean
    # and the dump in the repo does not agree.
    for key, (b2, n2) in REGIONS.items():
        if key == args.region or not os.path.exists(DUMP):
            continue
        seg = dump_bytes(DUMP)[b2:b2 + n2]
        bad = sum(1 for x in seg if x)
        print(f"\n  (candidate '{key}' 0x{b2:08X}+{n2}: "
              f"{'clean' if not bad else f'{bad} NON-ZERO byte(s) in the dump'})")

    print(f"\n  pattern: word(V) = V ^ 0x{KEY:08X}")
    for i in (0, 4, size - 4):
        print(f"    0x{base + i:08X}  {sentinel_word(base + i):08X}")
    print()
    return 0 if clean else 1


# -------------------------------------------------------------------- write
def cmd_write(args):
    base, size = region_of(args)
    out = args.out or os.path.join(ROOT, "taz_sentinel.bin")
    src, disc, name, elf = source_elf(args.iso)      # a disc, never loose
    if os.path.abspath(out) == os.path.abspath(src):
        print("\n  --out is the source image. Refusing to write over the "
              "player's own disc.\n")
        return 1

    off = elf.off(base, size)
    before = bytes(elf.blob)
    if any(before[off:off + size]):
        print(f"\n  REFUSED: 0x{base:08X}+{size} is not all zero in "
              f"{name}. Sentinelling over real data would be the exact "
              f"failure this test exists to prevent.\n")
        disc.close()
        return 1

    elf.blob[off:off + size] = sentinel_bytes(base, size)
    after = bytes(elf.blob)

    # THE FILE MUST DIFFER EXACTLY WHERE WE SAID AND NOWHERE ELSE. Cheap, and
    # it is the only thing standing between a typo in `off` and a disc that
    # boots into something unrecognisable.
    changed = [i for i in range(len(before)) if before[i] != after[i]]
    if not changed or changed[0] != off or changed[-1] != off + size - 1 \
            or len(changed) != size:
        print(f"\n  REFUSED: the sentinel changed {len(changed):,} bytes, "
              f"expected {size:,} starting at 0x{off:08X}.\n")
        disc.close()
        return 1

    print(f"\n  {os.path.basename(src)} -> {out}")
    print(f"  sentinel 0x{base:08X} .. 0x{base + size:08X}  "
          f"({size:,} bytes) into {name}")
    print("  nothing else is patched: no costume map, no packages, no "
          "textures\n")

    def prog(lba, total):
        print(f"    {lba:>9,} / {total:,}", flush=True)

    rep = P.write_image(disc, out, {name: after}, progress=prog)
    disc.close()
    print()
    print(f"    {rep['total']:,} sectors: {rep['copied']:,} copied, "
          f"{rep['sealed']:,} re-sealed, {rep['blank']:,} new")
    a, b = os.path.getsize(src), os.path.getsize(out)
    print(f"    {a:,} bytes in, {b:,} bytes out"
          + ("   SAME SIZE" if a == b else f"   {b - a:+,}"))
    if a != b:
        print("\n  *** THE IMAGE CHANGED SIZE. The executable did not change "
              "size, so this is the ISO layer and not the sentinel.\n")
        return 1

    # RE-READ THE OUTPUT, the long way round, as `verify_image` does.
    print("\n  re-reading the written image\n")
    d2 = I.Disc(out)
    n2, blob2 = E.elf_on_disc(d2)
    d2.close()
    if n2 != name or len(blob2) != len(after):
        print(f"    FAIL  {n2} is {len(blob2):,} bytes, expected "
              f"{len(after):,}")
        return 1
    diff = [i for i in range(len(after)) if blob2[i] != before[i]]
    ok = (len(diff) == size and diff[0] == off and diff[-1] == off + size - 1
          and bytes(blob2[off:off + size]) == sentinel_bytes(base, size))
    print(f"    {'ok  ' if ok else 'FAIL'}  the executable on the written "
          f"disc differs from the vanilla one in exactly the "
          f"{size:,} sentinel bytes and nowhere else")
    if not ok:
        print(f"          {len(diff):,} byte(s) differ, "
              f"first 0x{(diff[0] if diff else 0):08X}")
        return 1
    print(f"\n  Now: boot {os.path.basename(out)}, play several levels "
          f"including a hub and a boss, then\n"
          f"    py -3.13 tools\\taz_ramdump.py --out after.bin "
          f"--lo 0x{base & ~0xFFFF:08X} --hi 0x{(base + size + 0xFFFF) & ~0xFFFF:08X}\n"
          f"    py -3.13 tools\\taz_sentinel.py check after.bin\n")
    return 0


# -------------------------------------------------------------------- check
def cmd_check(args):
    base, size = region_of(args)
    path = args.dump or DUMP
    if not os.path.exists(path):
        print(f"\n  no dump at {path}\n")
        return 1
    d = dump_bytes(path)
    if len(d) < base + size:
        print(f"\n  {os.path.basename(path)} is {len(d):,} bytes and the "
              f"region ends at 0x{base + size:08X}. Dump at least that far:"
              f"  --lo 0x{base & ~0xFFFF:08X} "
              f"--hi 0x{(base + size + 0xFFFF) & ~0xFFFF:08X}\n")
        return 1

    want = sentinel_bytes(base, size)
    got = d[base:base + size]
    print(f"\n  {os.path.basename(path)}   0x{base:08X} .. "
          f"0x{base + size:08X}   {size:,} bytes\n")

    if got == want:
        print("    ok    the sentinel is intact, byte for byte")
        print("\n  The region survives a running game. Trampolines may be "
              "written here.\n")
        return 0

    if not any(got):
        print("    FAIL  the region is ALL ZERO -- the sentinel is not "
              "there at all.")
        print(f"\n  That is a disc that was not built by `write`, a dump "
              f"taken from the wrong image, or a dump whose --lo was above "
              f"0x{base:08X} (taz_ramdump zero-pads below --lo, so a "
              f"too-narrow range reads exactly like this). It is NOT "
              f"evidence about the region.\n")
        return 1

    bad = [i for i in range(size) if got[i] != want[i]]
    print(f"    FAIL  {len(bad):,} of {size:,} bytes differ "
          f"({100.0 * len(bad) / size:.2f}%)")
    print(f"          first at 0x{base + bad[0]:08X}, "
          f"last at 0x{base + bad[-1]:08X}")

    # A BLOCK MAP, because "where" is the whole question. If the damage is a
    # tail, the head is still usable and the region just has a smaller true
    # size; if it is scattered, the region is a heap and none of it is.
    print("\n    256-byte blocks, '.' intact, '#' touched:\n")
    blocks = []
    for i in range(0, size, 256):
        seg_g, seg_w = got[i:i + 256], want[i:i + 256]
        blocks.append("." if seg_g == seg_w else "#")
    for row in range(0, len(blocks), 64):
        print(f"      0x{base + row * 256:08X}  {''.join(blocks[row:row + 64])}")

    head = 0
    while head < size and got[head] == want[head]:
        head += 1
    print(f"\n    the first {head:,} bytes are intact"
          + ("  -- enough for the trampolines, which need ~250"
             if head >= 512 else
             "  -- NOT enough; use another candidate"))
    print()
    return 1


def _build_parser():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iso", default=None)
    ap.add_argument("--region", default=DEFAULT_REGION, choices=sorted(REGIONS),
                    help="which of 9.17's candidates")
    ap.add_argument("--bytes", type=int, default=None,
                    help="use only the first N bytes of the region")
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("plan").set_defaults(fn=cmd_plan)
    w = sub.add_parser("write")
    w.add_argument("--out", default=None)
    w.set_defaults(fn=cmd_write)
    c = sub.add_parser("check")
    c.add_argument("dump", nargs="?", default=None)
    c.set_defaults(fn=cmd_check)
    return ap


def main():
    args = _build_parser().parse_args()
    try:
        return args.fn(args)
    except ValueError as exc:
        print(f"\n  REFUSED: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
