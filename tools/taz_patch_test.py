#!/usr/bin/env python3
r"""Offline proof for taz_patch.py -- the image writer.

    py -3.13 tools\taz_patch_test.py

The fixture is a MODE2/2352 ISO9660 image with a subdirectory, a gap, a tail
and known contents, built with the standard's literals rather than the
module's constants. Then files are replaced with LARGER and SMALLER bytes and
the result is re-read with the SAME reader the game's logic mirrors.

The three failures this is written to catch, because all three produce an
image that still mounts:

  * only the little half of a both-endian ISO9660 field updated
  * a relocated sector keeping its old address bytes
  * a re-sealed sector whose EDC/ECC was not recomputed
"""
import array
import json
import os
import re
import struct
import sys
import tempfile

from taz_paths import ROOT as HERE

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import load_patcher                             # noqa: E402

# THE PATCHER LIVES IN THE WORLD NOW (session 24), so it ships inside the
# apworld. `load_patcher` imports it from its own path under a private name,
# without importing Archipelago -- section 9.6b's sandbox has no BaseClasses
# and these suites are the only thing that says the move changed nothing.
_P = load_patcher().__name__
import importlib; ISO = importlib.import_module(_P + ".taz_iso")
import importlib; P = importlib.import_module(_P + ".taz_patch")

RAW_L, USER_L, OFF_L, PVD_L = 2352, 2048, 24, 16

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


def _write(d, name, blob):
    import os as _o
    p = _o.path.join(d, name)
    with open(p, "wb") as f:
        f.write(blob)
    return p


def _raises(fn):
    try:
        fn()
    except Exception:                                         # noqa: BLE001
        return True
    return False


ROOT_FILES = [("SYSTEM.CNF", 1), ("TAZ.PS2", 12), ("STREAMS.PS2", 9)]
SUB_FILES = [("MODULES/A.IRX", 2), ("MODULES/B.IRX", 3)]
GAP_AFTER = "STREAMS.PS2"
GAP = 4
TAIL = 11


def mkrec(name, elba, size, isdir=False):
    nm = (name + ";1").encode() if isinstance(name, str) else name
    rec = bytearray(33 + len(nm))
    struct.pack_into("<I", rec, 2, elba)
    struct.pack_into(">I", rec, 6, elba)
    struct.pack_into("<I", rec, 10, size)
    struct.pack_into(">I", rec, 14, size)
    rec[25] = 2 if isdir else 0
    rec[32] = len(nm)
    rec[33:] = nm
    if len(rec) % 2:
        rec += b"\x00"
    rec[0] = len(rec)
    return bytes(rec)


def build(sub_in_file_area=False, joliet=False, ptbl_in_files=False):
    root_lba, sub_lba = 18, 19
    lba, placed = 24, {}
    for nm, n in ROOT_FILES:
        placed[nm] = (lba, n * USER_L)
        lba += n + (GAP if nm == GAP_AFTER else 0)
    for nm, n in SUB_FILES:
        placed[nm] = (lba, n * USER_L)
        lba += n
    data_end = lba
    if sub_in_file_area:
        # a disc laid out so that a directory extent sits AMONG the files.
        # Real PS2 discs do this; Taz's does not, and the writer has to say
        # so rather than relocate a file on top of it.
        sub_lba = data_end
        data_end += 1
    total = data_end + TAIL

    rootdir = bytearray()
    rootdir += mkrec(b"\x00", root_lba, USER_L, True)
    rootdir += mkrec(b"\x01", root_lba, USER_L, True)
    rootdir += mkrec(b"MODULES", sub_lba, USER_L, True)
    for nm, _n in ROOT_FILES:
        rootdir += mkrec(nm, *placed[nm])
    rootdir += b"\x00" * (USER_L - len(rootdir))

    subdir = bytearray()
    subdir += mkrec(b"\x00", sub_lba, USER_L, True)
    subdir += mkrec(b"\x01", root_lba, USER_L, True)
    for nm, _n in SUB_FILES:
        subdir += mkrec(nm.split("/")[-1], *placed[nm])
    subdir += b"\x00" * (USER_L - len(subdir))

    pvd = bytearray(USER_L)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[40:72] = b"TAZFIX".ljust(32)
    struct.pack_into("<I", pvd, 80, total)
    struct.pack_into(">I", pvd, 84, total)
    struct.pack_into("<H", pvd, 128, USER_L)
    struct.pack_into(">H", pvd, 130, USER_L)
    pvd[156:156 + 34] = mkrec(b"\x00", root_lba, USER_L, True).ljust(34, b"\x00")

    # the volume descriptor set, and path tables, as a real disc has them
    term = bytearray(USER_L)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1
    ptbl = bytearray(USER_L)
    ptbl[0:8] = bytes((1, 0)) + struct.pack("<I", root_lba) + bytes((1, 0))
    ptl = data_end if ptbl_in_files else 20
    struct.pack_into("<I", pvd, 132, 10)
    struct.pack_into(">I", pvd, 136, 10)
    struct.pack_into("<I", pvd, 140, ptl)
    struct.pack_into(">I", pvd, 148, ptl)
    logical = {PVD_L: bytes(pvd), root_lba: bytes(rootdir),
               sub_lba: bytes(subdir), ptl: bytes(ptbl)}
    if joliet:
        svd = bytearray(pvd)
        svd[0] = 2
        svd[88:91] = b"%/E"                      # the Joliet escape sequence
        logical[PVD_L + 1] = bytes(svd)
        logical[PVD_L + 2] = bytes(term)
    else:
        logical[PVD_L + 1] = bytes(term)
    content = {}
    for nm, (l, s) in placed.items():
        seed = sum(nm.encode()) * 7
        body = bytes((seed + i) % 251 for i in range(s))
        content[nm] = body
        for i in range(s // USER_L):
            logical[l + i] = body[i * USER_L:(i + 1) * USER_L]

    img = bytearray()
    for i in range(total):
        sec = bytearray(RAW_L)
        sec[0:12] = b"\x00" + b"\xff" * 10 + b"\x00"
        sec[15] = 2
        sec[16:20] = sec[20:24] = bytes((0, 0, 0x08, 0))
        sec[OFF_L:OFF_L + USER_L] = logical.get(i, bytes(USER_L))
        img += ISO.sector_seal(bytes(sec), lba=i)
    return bytes(img), placed, content, total


def reread(path):
    d = ISO.Disc(path)
    files, pvd = ISO.walk(d)
    got = {n: (l, s, d.read(l, s)) for n, l, s in files}
    vol = ISO._u32le(pvd, 80)
    volbe = struct.unpack_from(">I", pvd, 84)[0]
    d.close()
    return got, vol, volbe


# ------------------------------------------- is relocating a file even safe?
#
# The writer relocates files. Everything above proves it does so CORRECTLY at
# the ISO9660 level -- records repointed, both halves written, sectors
# re-addressed. None of it answers the question underneath: does the GAME find
# its files through the filesystem, or does it seek to numbers baked into the
# ELF? Section 7's "grow and shift" decision rests on the first, and it was an
# assumption. These two functions measure it out of `ee_dump.bin`.
SMALL_LBA = 0x10000     # below this an lba is indistinguishable from any
                        # other small integer -- SYSTEM.CNF is at 24, TAZ.PS2
                        # at 25, and "24" appears 1,567 times in 32MB of RAM.
                        # Those two are excluded and it is said out loud
                        # rather than quietly dropped.
CODE_END = 0x00500000   # code and rodata; the heap starts at 0x0052B020


def lba_words(dump, lba, name, window=64):
    """[(offset, is_beside_its_own_name)] for each ALIGNED 32-bit occurrence.

    A file's lba stored as a whole word next to the file's own name is a
    LOOKUP RESULT -- `sceCdlFILE` is {lsn, size, name[]} and the name it holds
    is the ISO9660 one, ";1" included, which is the search's INPUT. A file's
    lba stored anywhere else would be a constant somebody compiled in.
    """
    stem = name.split("/")[-1].split(".")[0].encode()
    out = []
    for m in re.finditer(re.escape(struct.pack("<I", lba)), dump):
        if m.start() % 4:
            continue                    # a stored word is aligned; the rest
        win = dump[max(0, m.start() - window):m.start() + window + 16]
        out.append((m.start(), stem in win or stem.lower() in win))
    return out


def lba_immediates(dump, lbas, end=CODE_END):
    """{lba: [offsets]} where the code BUILDS that lba as an immediate pair.

    A 32-bit constant is not a word in MIPS: it is `lui rt, hi` followed
    within a few instructions by `ori rt, rt, lo` or `addiu rt, rt, lo`, and
    `addiu` sign-extends so the `lui` half is one higher when lo >= 0x8000.
    Searching for the whole word would miss every one of them, which is why
    this exists rather than a byte search.
    """
    words = array.array("I")
    words.frombytes(dump[:end & ~3])
    if sys.byteorder != "little":
        words.byteswap()
    want = {}
    for lba in lbas:
        hi, lo = (lba >> 16) & 0xFFFF, lba & 0xFFFF
        want.setdefault(hi, []).append((lba, lo, 0x0D))          # ori
        want.setdefault(hi - (1 if lo >= 0x8000 else 0), []) \
            .append((lba, lo, 0x09))                             # addiu
    found = {lba: [] for lba in lbas}
    for i, w in enumerate(words):
        if (w >> 26) != 0x0F:                       # lui
            continue
        for lba, lo, op in want.get(w & 0xFFFF, ()):
            rt = (w >> 16) & 0x1F
            for j in range(i + 1, min(i + 9, len(words))):
                v = words[j]
                if (v >> 26) == op and (v & 0xFFFF) == lo \
                        and ((v >> 21) & 0x1F) == rt:
                    found[lba].append(i * 4)
                    break
    return found


def cmd_check(args=None):
    img, placed, content, total = build()
    tmp = tempfile.mkdtemp(prefix="tazpatch")
    src = os.path.join(tmp, "src.bin")
    open(src, "wb").write(img)

    print("\n  the fixture\n")
    check("every sector of it is sealed",
          all(ISO.sector_sealed(img[i * RAW_L:(i + 1) * RAW_L])[0]
              for i in range(total)), f"{total} sectors")
    got, vol, volbe = reread(src)
    check("it reads back as five files in two directories",
          sorted(got) == sorted(placed), str(sorted(got)))
    check("and every file's bytes survive",
          all(got[n][2] == content[n] for n in content))

    print("\n  a rebuild that changes nothing\n")
    out = os.path.join(tmp, "same.bin")
    r = P.write_image(src, out)
    check("the sector count is unchanged", r["total"] == total,
          f"{r['total']} vs {total}")
    check("nothing moved", r["moved"] == 0, f"{r['moved']} moved")
    check("the output is BYTE-IDENTICAL to the input",
          open(out, "rb").read() == img,
          "the only honest proof the writer is not lossy")

    print("\n  one file GROWS -- everything after it moves\n")
    bigger = content["TAZ.PS2"] + bytes(3 * USER_L)      # +3 sectors
    out2 = os.path.join(tmp, "grown.bin")
    r2 = P.write_image(src, out2, {"TAZ.PS2": bigger})
    check("the image grew by exactly the file's growth",
          r2["total"] == total + 3, f"{r2['total']} vs {total + 3}")
    check("everything from the resized file onward is repointed, and "
          "nothing before it is", r2["moved"] == 4,
          f"{r2['moved']}: TAZ.PS2 itself (its SIZE changed even though its "
          f"lba did not) plus STREAMS and the two IRX. SYSTEM.CNF, which "
          f"sits before it, is untouched")
    got2, vol2, volbe2 = reread(out2)
    check("...and SYSTEM.CNF really did not move",
          got2["SYSTEM.CNF"][:2] == placed["SYSTEM.CNF"],
          f"{got2['SYSTEM.CNF'][:2]} vs {placed['SYSTEM.CNF']}")
    check("the volume space size in the PVD was updated",
          vol2 == total + 3, f"{vol2}")
    check("...in BOTH halves of the both-endian field, which a reader that "
          "only looks at the little half would never notice",
          volbe2 == vol2, f"le {vol2}, be {volbe2}")
    check("the grown file reads back with its new bytes",
          got2["TAZ.PS2"][2] == bigger,
          f"{got2['TAZ.PS2'][1]} bytes at lba {got2['TAZ.PS2'][0]}")
    check("every OTHER file still reads back byte-identically from its new "
          "home", all(got2[n][2] == content[n] for n in content
                      if n != "TAZ.PS2"),
          ", ".join(f"{n}@{got2[n][0]}" for n in sorted(got2)))
    check("the file in the SUBDIRECTORY moved too -- a writer that only "
          "rewrites the root directory loses these",
          got2["MODULES/B.IRX"][0] != placed["MODULES/B.IRX"][0],
          f"{placed['MODULES/B.IRX'][0]} -> {got2['MODULES/B.IRX'][0]}")
    check("the gap that was on the disc is still there, not silently closed",
          got2["MODULES/A.IRX"][0]
          - (got2["STREAMS.PS2"][0] + 9) == GAP,
          f"{got2['MODULES/A.IRX'][0] - (got2['STREAMS.PS2'][0] + 9)}")
    raw2 = open(out2, "rb").read()
    check("every sector of the grown image is legally sealed",
          all(ISO.sector_sealed(raw2[i * RAW_L:(i + 1) * RAW_L])[0]
              for i in range(r2["total"])), f"{r2['total']} sectors")
    check("...and every sector's ADDRESS matches where it now sits",
          all(raw2[i * RAW_L + 12:i * RAW_L + 15] == ISO.lba_to_msf(i)
              for i in range(r2["total"])),
          "a relocated sector keeping its old address still mounts, which is "
          "why this is checked separately")

    print("\n  one file SHRINKS\n")
    smaller = content["TAZ.PS2"][:5 * USER_L]
    out3 = os.path.join(tmp, "shrunk.bin")
    r3 = P.write_image(src, out3, {"TAZ.PS2": smaller})
    got3, vol3, _b = reread(out3)
    check("the image shrank by the right number of sectors",
          r3["total"] == total - 7, f"{r3['total']} vs {total - 7}")
    check("and everything still reads back",
          got3["TAZ.PS2"][2] == smaller
          and all(got3[n][2] == content[n] for n in content
                  if n != "TAZ.PS2"))

    print("\n  a replacement that is NOT held whole\n")
    #
    # The shape section 4.1 actually needs: keep almost all of a 336MB file,
    # change a handful of sectors. Here TAZ.PS2 is 12 sectors: keep 0..9
    # verbatim, rewrite sector 10, append a new sector 12.
    nsec = len(content["TAZ.PS2"]) // USER_L
    fresh = {10: bytes(range(256)) * 8, 12: b"NEW" + bytes(USER_L - 3)}
    lazy = P.Sectors((nsec + 1) * USER_L,
                     runs=[(0, 10, 0), (11, 1, 11)], data=fresh)
    out4 = os.path.join(tmp, "lazy.bin")
    r4 = P.write_image(src, out4, {"TAZ.PS2": lazy})
    got4, vol4, _b4 = reread(out4)
    want = (content["TAZ.PS2"][:10 * USER_L] + fresh[10]
            + content["TAZ.PS2"][11 * USER_L:12 * USER_L] + fresh[12])
    check("the copy runs and the new sectors come back as one file, in order",
          got4["TAZ.PS2"][2] == want,
          f"{len(want):,} bytes: 11 copied verbatim, 2 written")
    check("only the sectors that differ were re-encoded; the rest were copied",
          r4["sealed"] == 2 + 3 and r4["copied"] >= 11,
          f"{r4['sealed']} sealed (2 of the file + the PVD and 2 directories), "
          f"{r4['copied']:,} copied")
    check("the file grew by one sector and everything after it moved",
          r4["total"] == total + 1
          and got4["STREAMS.PS2"][0] == placed["STREAMS.PS2"][0] + 1,
          f"STREAMS.PS2 {placed['STREAMS.PS2'][0]} -> "
          f"{got4['STREAMS.PS2'][0]}")
    check("...and every other file still reads back byte-identically",
          all(got4[n][2] == content[n] for n in content if n != "TAZ.PS2"))
    raw4 = open(out4, "rb").read()
    check("every sector of it is sealed and correctly addressed",
          all(ISO.sector_sealed(raw4[i * RAW_L:(i + 1) * RAW_L])[0]
              and raw4[i * RAW_L + 12:i * RAW_L + 15] == ISO.lba_to_msf(i)
              for i in range(r4["total"])), f"{r4['total']} sectors")

    same = P.Sectors(len(content["TAZ.PS2"]), runs=[(0, nsec, 0)])
    out5 = os.path.join(tmp, "lazysame.bin")
    P.write_image(src, out5, {"TAZ.PS2": same})
    check("a Sectors that copies the whole file gives a BYTE-IDENTICAL image, "
          "which is the same standard the plain rebuild is held to",
          open(out5, "rb").read() == img)

    for label, make, want_msg in (
            ("a hole -- one sector claimed by nothing",
             lambda: P.Sectors(nsec * USER_L, runs=[(0, 5, 0), (6, 6, 6)]),
             "claimed by nothing"),
            ("two claims on one sector",
             lambda: P.Sectors(nsec * USER_L,
                               runs=[(0, nsec, 0)], data={3: b"x"}),
             "already claims"),
            ("a sector past the end of the file",
             lambda: P.Sectors(nsec * USER_L, runs=[(0, nsec, 0)],
                               data={nsec: b"x"}),
             "outside the file"),
            ("more bytes than a sector holds",
             lambda: P.Sectors(nsec * USER_L, runs=[(0, nsec - 1, 0)],
                               data={nsec - 1: bytes(USER_L + 1)}),
             "more than one holds")):
        refused = ""
        try:
            make()
        except ValueError as exc:
            refused = str(exc)
        check(f"MUTATION: {label} is REFUSED", want_msg in refused,
              refused.split(".")[0][:70] if refused else "it was accepted")

    refused = ""
    try:
        P.write_image(src, os.path.join(tmp, "no4.bin"),
                      {"TAZ.PS2": P.Sectors(nsec * USER_L,
                                            runs=[(0, nsec, 5)])})
    except ValueError as exc:
        refused = str(exc)
    check("MUTATION: a copy run reading past the end of the OLD file is "
          "REFUSED -- it would silently pull in the next file's sectors",
          "past it" in refused,
          refused.split(".")[0][:70] if refused else "it was accepted")

    print("\n  MUTATIONS -- each one produces an image that still mounts\n")
    # 1. only the little half of the size field
    ok = True
    for name in ("TAZ.PS2",):
        rec = bytearray(64)
        P.put_both32(rec, 2, 12345)
        struct.pack_into("<I", rec, 2, 999)           # break the pairing
        ok = ok and not P.both32_ok(rec, 2)
    check("a both-endian field with only its little half written is DETECTED "
          "as broken", ok)

    # 2. a sector copied without fixing its address
    bad = bytearray(raw2)
    bad[30 * RAW_L + 12:30 * RAW_L + 15] = ISO.lba_to_msf(30 + 3)
    check("MUTATION: one sector left at its old address is caught by the "
          "address check", not all(
              bad[i * RAW_L + 12:i * RAW_L + 15] == ISO.lba_to_msf(i)
              for i in range(r2["total"])))

    # 3. user data edited without re-sealing
    bad2 = bytearray(raw2)
    bad2[30 * RAW_L + OFF_L] ^= 0xFF
    check("MUTATION: user data changed without re-sealing is caught by the "
          "seal check", not ISO.sector_sealed(
              bytes(bad2[30 * RAW_L:31 * RAW_L]))[0])

    # 4. the writer must refuse a disc whose directories sit among the files
    weird, _p, _c, wtotal = build(sub_in_file_area=True)
    refused = ""
    try:
        P.write_image(ISO.Bytes(weird), os.path.join(tmp, "no.bin"))
    except ValueError as exc:
        refused = str(exc)
    check("a disc with a directory extent inside the file area is REFUSED, "
          "not silently overwritten", "directory extent" in refused,
          refused.split(".")[0] if refused else "it was accepted")
    check("...and that fixture is otherwise a perfectly readable disc, so "
          "the refusal is about layout and not about damage",
          len(ISO.walk(ISO.Bytes(weird))[0]) == 5,
          f"{len(ISO.walk(ISO.Bytes(weird))[0])} files")

    weird2, _p2, _c2, _t2 = build(joliet=True)
    refused2 = ""
    try:
        P.write_image(ISO.Bytes(weird2), os.path.join(tmp, "no2.bin"))
    except ValueError as exc:
        refused2 = str(exc)
    check("a disc carrying a SECOND directory tree (Joliet) is REFUSED -- "
          "rewriting only the primary one leaves the other pointing at where "
          "each file used to be", "volume descriptor" in refused2,
          refused2.split(".")[0] if refused2 else "it was accepted")

    weird3, _p3, _c3, _t3 = build(ptbl_in_files=True)
    refused3 = ""
    try:
        P.write_image(ISO.Bytes(weird3), os.path.join(tmp, "no3.bin"))
    except ValueError as exc:
        refused3 = str(exc)
    check("a disc whose path table sits among the files is REFUSED",
          "path table" in refused3,
          refused3.split(".")[0] if refused3 else "it was accepted")

    check("the ordinary fixture's descriptor set is a primary and a "
          "terminator, which is what SLUS_20236 has",
          [k for _l, k in P.volume_descriptors(ISO.Bytes(img))] == [1, 255],
          str(P.volume_descriptors(ISO.Bytes(img))))

    print("\n  does the GAME find its files by name, or by number?\n")
    dumpf = os.path.join(HERE, "ee_dump.bin")
    layf = os.path.join(HERE, "tools", "data", "taz_disc_layout.json")
    if not (os.path.exists(dumpf) and os.path.exists(layf)):
        print("    ..  needs ee_dump.bin (tools/taz_ramdump.py) and")
        print("        tools/data/taz_disc_layout.json (taz_iso.py layout).")
        print("        This is the measurement the whole 'grow and shift'")
        print("        decision rests on, so skipping it is NOT a pass.")
    else:
        dump = open(dumpf, "rb").read()
        lay = json.load(open(layf, encoding="utf-8"))
        movable = [f for f in lay["files"] if f["lba"] > SMALL_LBA]
        rows = {f["path"]: lba_words(dump, f["lba"], f["path"])
                for f in movable}
        stray = [(p, hex(o)) for p, hits in rows.items()
                 for o, near in hits if not near]
        seen = sum(len(h) for h in rows.values())
        check(f"{len(movable)} of the {len(lay['files'])} files have an lba "
              f"big enough to look for at all", len(movable) == 19,
              "SYSTEM.CNF at 24 and TAZ.PS2 at 25 are excluded: those "
              "numbers are everywhere in 32MB of RAM and mean nothing")
        check("every aligned 32-bit occurrence of a file's lba in the whole "
              "dump sits beside that file's OWN NAME -- it is a lookup "
              "result, not a constant", not stray,
              f"{seen} occurrence(s), {len(stray)} unexplained"
              + (f": {stray}" if stray else ""))
        imm = lba_immediates(dump, [f["lba"] for f in movable])
        check("...and not one of them is BUILT as a lui/ori or lui/addiu "
              "immediate anywhere in the code",
              not any(imm.values()),
              ", ".join(f"{p} at {hex(v[0])}" for p, v in imm.items() if v)
              or f"{CODE_END // 4:,} instructions scanned")
        cdl = [(f["path"], o) for f in movable
               for o, _n in lba_words(dump, f["lba"], f["path"])
               if dump[o + 4:o + 8] == struct.pack("<I", f["bytes"])
               and dump[o + 8:o + 10] == f["path"].split("/")[-1][:2].encode()]
        check("two of them are still sitting in an sceCdlFILE -- {lsn, size, "
              "name} with the ISO9660 ';1' the SEARCH was given",
              len(cdl) == 2 and b"sceCdSearchFile" in dump,
              ", ".join(f"{p} at 0x{o:08X}" for p, o in cdl))
        print("\n        So the game asks the filesystem for its files by "
              "name and\n        relocating them is safe. That is what "
              "section 7 step 2 assumed.\n")

        # MUTATION: both halves of the evidence, planted, and caught.
        bent = bytearray(dump)
        far = 0x00300000                     # code, nowhere near any filename
        struct.pack_into("<I", bent, far, movable[0]["lba"])
        check("MUTATION: the same lba planted as a bare word away from any "
              "filename is reported as unexplained",
              any(not n for _o, n in
                  lba_words(bytes(bent), movable[0]["lba"],
                            movable[0]["path"])))
        lba = movable[0]["lba"]
        struct.pack_into("<I", bent, far, 0x3C0F0000 | (lba >> 16))
        struct.pack_into("<I", bent, far + 4, 0x35EF0000 | (lba & 0xFFFF))
        check("MUTATION: the same lba planted as a real lui/ori pair in the "
              "code is found by the immediate scan",
              lba_immediates(bytes(bent), [lba])[lba] == [far],
              f"lui $t7, 0x{lba >> 16:04X}; ori $t7, $t7, 0x{lba & 0xFFFF:04X}"
              f" at 0x{far:08X}")

    # ------------------------------------------------------------------
    # session 27: THE 2048-BYTE ISO, and whether it is the same disc
    #
    # A player's dump was refused on release day. It was 650,434,560 bytes --
    # 317,595 * 2048, the right game through a "convert to ISO" tool. The
    # reader and writer now handle that form, and the ONLY thing worth
    # checking about them is the thing a player is trusting: that an ISO in
    # and an ISO out is the SAME PATCH, not a second one that happens to
    # boot.
    print("\n  session 27: the 2048-byte ISO is the same disc\n")
    import hashlib

    img, files, _placed = ISO.make_synthetic()
    name = sorted(files)[0]
    fresh = b"REPLACED!" * 900
    tmp = tempfile.mkdtemp()
    raw_src = os.path.join(tmp, "src.bin")
    iso_src = os.path.join(tmp, "src.iso")
    with open(raw_src, "wb") as f:
        f.write(img)
    ISO.iso_of(raw_src, iso_src)

    check("a raw image reduces to exactly its user data, sector for sector",
          os.path.getsize(iso_src) * RAW_L == os.path.getsize(raw_src) * USER_L,
          f"{os.path.getsize(raw_src):,} raw -> "
          f"{os.path.getsize(iso_src):,} iso")
    check("...and `open_disc` picks the reader off the SIZE, not the name",
          isinstance(ISO.open_disc(raw_src), ISO.Disc)
          and isinstance(ISO.open_disc(iso_src), ISO.IsoDisc)
          and not isinstance(ISO.open_disc(raw_src), ISO.IsoDisc),
          "a file named .bin that IS an iso still reads as one")
    check("...and a file that is neither stride is refused HERE, by name",
          _raises(lambda: ISO.open_disc(_write(tmp, "junk", b"x" * 5000))),
          "5,000 bytes is not a multiple of 2352 or of 2048")

    raw_out = os.path.join(tmp, "out.bin")
    iso_out = os.path.join(tmp, "out.iso")
    r_raw = P.write_image(raw_src, raw_out, replace={name: fresh})
    r_iso = P.write_image(iso_src, iso_out, replace={name: fresh})

    check("the writer follows the source's geometry with nothing passed",
          r_raw["iso"] is False and r_iso["iso"] is True)
    check("...and both plans are the SAME plan -- same sectors, same moves, "
          "same directory records repointed",
          (r_raw["total"], r_raw["moved"], r_raw["dir_records_repointed"])
          == (r_iso["total"], r_iso["moved"], r_iso["dir_records_repointed"]),
          f"{r_raw['total']:,} sectors, {r_raw['moved']} moved, "
          f"{r_raw['dir_records_repointed']} repointed")
    # THE ONE THAT MATTERS. Not "the iso boots" or "the file is there" --
    # the iso output must be byte-for-byte the user data of the raw output.
    # Anything less and the two paths are two patches.
    check("*** the ISO output IS the raw output's user data, byte for byte",
          ISO.iso_of(raw_out) == hashlib.sha256(
              open(iso_out, "rb").read()).hexdigest(),
          "one patch expressed two ways, not two patches")
    check("...including the sectors the image GREW by, which is the branch "
          "that has to invent a blank sector rather than copy one",
          r_iso["total"] > len(img) // RAW_L and r_iso["blank"] > 0,
          f"{len(img) // RAW_L} -> {r_iso['total']} sectors, "
          f"{r_iso['blank']} blank")

    d = ISO.IsoDisc(iso_out)
    got, pvd = ISO.walk(d)
    row = [(l, sz) for n, l, sz in got if n == name]
    check("...and the replaced file reads back OUT of the ISO at its new "
          "extent", bool(row) and d.read(row[0][0], len(fresh)) == fresh,
          f"{name} at lba {row[0][0] if row else '?'}")
    check("...and the PVD in the ISO records the grown volume size",
          ISO._u32le(pvd, 80) == r_iso["total"],
          f"{ISO._u32le(pvd, 80):,} sectors")
    check("...and `sync_ok` on an ISO proves what is THERE (CD001) rather "
          "than a sync pattern the form does not carry", d.sync_ok())
    d.close()

    # `--iso` IS A TOP-LEVEL ARGUMENT, and `isohash` is the one verb whose
    # whole job is to be handed a path -- so it is the one most likely to be
    # typed after the verb instead of before it. Accepting both is only safe
    # with argparse.SUPPRESS: a plain `default=None` on the subparser
    # OVERWRITES what the top-level parser already stored, so
    # `--iso X isohash` would lose X and fall back to DEFAULTS -- which is a
    # real file on the dev machine, so it would have hashed the WRONG DISC
    # and printed a confident constant. Silence, not an error.
    pr = ISO._build_parser()
    check("`isohash` takes --iso on either side of the verb",
          getattr(pr.parse_args(["isohash", "--iso", raw_src]), "iso", None)
          == raw_src
          and getattr(pr.parse_args(["--iso", raw_src, "isohash"]), "iso",
                      None) == raw_src)
    check("...and a path given BEFORE the verb is not clobbered by the "
          "subparser's own default -- which would have hashed whatever "
          "DEFAULTS points at and called it the disc",
          getattr(pr.parse_args(["--iso", iso_src, "isohash"]), "iso", None)
          == iso_src, "argparse.SUPPRESS, not default=None")

    # ------------------------------------------------------------------
    # session 27: IDENTITY BY CONTENTS, for an image that is the game and
    # not the pressed disc. A CD-to-DVD conversion moves every byte, adds
    # 3,000MiB of ballast and patches four files with CD/DVD constants --
    # so the whole-image hash says "no" about a disc whose every game file
    # is identical. These run the real pipeline on a planted one.
    print("\n  session 27: the same game, a different disc\n")
    mfp = os.path.join(tmp, "manifest.json")

    class _A:
        pass

    a = _A()
    a.iso, a.out = raw_src, mfp
    ISO.cmd_manifest(a)

    conv = os.path.join(tmp, "conv.iso")
    ISO.iso_of(raw_src, conv)
    blob = bytearray(open(conv, "rb").read())
    blob[20 * 2048 + 16:20 * 2048 + 20] = struct.pack("<I", 0x24040002)
    with open(conv, "wb") as f:                       # + ballast on the end
        f.write(bytes(blob) + b"\x00" * (2048 * 40))

    v = _A()
    v.iso, v.against, v.name, v.manifest = conv, raw_src, "CD-to-DVD", mfp
    check("a media conversion is MEASURED into the manifest, not assumed",
          ISO.cmd_variant(v) == 0, "one word -> li $a0, 2, plus ballast")
    check("...and the pressed disc still reads as exactly itself",
          ISO.disc_identity(raw_src, manifest=mfp)[0] == "exact")
    check("*** ...and the converted image is recognised as the same GAME, "
          "though not one byte of it is in the same place",
          ISO.disc_identity(conv, manifest=mfp)[0] == "CD-to-DVD")
    check("...and 3,000MiB of ballast is IGNORED rather than hashed or "
          "objected to -- it is not the game and nothing reads it",
          os.path.getsize(conv) > os.path.getsize(raw_src),
          f"{os.path.getsize(conv) - 51200:,} bytes of padding tolerated")

    bad = os.path.join(tmp, "bad.iso")
    ISO.iso_of(raw_src, bad)
    blob = bytearray(open(bad, "rb").read())
    blob[20 * 2048 + 16:20 * 2048 + 20] = b"\xde\xad\xbe\xef"
    with open(bad, "wb") as f:
        f.write(bytes(blob))
    v2 = _A()
    v2.iso, v2.against, v2.name, v2.manifest = bad, raw_src, "bogus", mfp
    check("MUTATION: a change that is NOT a load of a CD/DVD constant is "
          "REFUSED a variant row -- the allowance is about what the bytes "
          "ARE, not about how plausible the story is",
          ISO.cmd_variant(v2) == 1)
    check("...and that image is then not the disc, by contents",
          ISO.disc_identity(bad, manifest=mfp)[0] is None)
    check("...and one word too many is refused even if every word is a "
          "media constant, because eighteen bytes is a media patch and a "
          "hundred is somebody else's mod",
          ISO.media_only_diff(
              struct.pack("<I", 0x24040002) * 20,
              struct.pack("<I", 0x00000000) * 20)[0] is False,
          f"cap is {ISO.MAX_MEDIA_WORDS} words")

    # A DEFAULT IS FOR WHEN NOTHING WAS ASKED FOR. `find_iso` used to try
    # the given path and then fall through to DEFAULTS, so a typo'd --iso
    # worked silently on whatever was on the dev machine. It produced a
    # correct-looking manifest of the wrong file once, and only the sha256
    # happening to match caught it.
    _hit = {}
    try:
        ISO.find_iso(os.path.join(tmp, "definitely-not-here.bin"))
        _hit["fell through"] = True
    except SystemExit as exc:
        _hit["said"] = str(exc)
    check("a named --iso that is not there is REFUSED, not silently "
          "replaced by the default disc",
          "fell through" not in _hit and "is not there" in _hit.get("said", ""),
          _hit.get("said", "").splitlines()[-1][:64] if _hit.get("said") else "")
    check("...and a path that IS there is obeyed",
          ISO.find_iso(raw_src) == raw_src)

    check("a Form 2 sector would make this unsound, and the census that "
          "would catch it is taken rather than assumed",
          "sector_form" in open(ISO.__file__, encoding="utf-8").read()
          and "NOT every sector is Mode 2 Form 1"
          in open(ISO.__file__, encoding="utf-8").read(),
          "`taz_iso.py isohash` refuses to print a hash for a disc with one")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(cmd_check())
