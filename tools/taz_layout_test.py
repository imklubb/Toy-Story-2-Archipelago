#!/usr/bin/env python3
r"""Offline proof that `taz_iso.py layout` reports what is actually there.

    py -3.13 tools\taz_layout_test.py

`layout` is the command that answers question 2 of TAZ_ISO_PATCHER.md, and it
will be run ONCE, on a machine that has the disc, by someone who then has to
believe the number it printed. So the numbers it prints are checked here first,
against an image built with a KNOWN gap, a KNOWN tail and a KNOWN Form 2 run.

The fixture is deliberately not `make_synthetic()`: that one has no gap, no
tail and no Form 2 sector, so every interesting branch of `layout` would go
untested against it. `a quiet skip looks exactly like a pass`.
"""
import io
import json
import os
import struct
import sys
import tempfile
import types
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import load_patcher                             # noqa: E402

# THE PATCHER LIVES IN THE WORLD NOW (session 24), so it ships inside the
# apworld. `load_patcher` imports it from its own path under a private name,
# without importing Archipelago -- section 9.6b's sandbox has no BaseClasses
# and these suites are the only thing that says the move changed nothing.
_P = load_patcher().__name__
import importlib; ISO = importlib.import_module(_P + ".taz_iso")

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# ---------------------------------------------------------------- fixture
#
# Same discipline as make_synthetic: the numbers are the standard's, written
# out again, NOT taken from the module being tested.
RAW_L, USER_L, OFF_L, PVD_L = 2352, 2048, 24, 16

PLAN = [
    # (name, sectors, gap AFTER it)
    ("SYSTEM.CNF", 1, 0),
    ("BIG.PS2", 40, 0),
    ("MIDDLE.PS2", 6, 7),        # <- a 7-sector gap, on purpose
    ("LAST.PS2", 5, 0),
]
TAIL = 23                        # blank sectors after the last file
FORM2_AT = 30                    # a run of Form 2 sectors inside BIG.PS2
FORM2_RUN = 4


def build():
    root_lba = 18
    lba, placed = 20, {}
    for nm, nsec, gap in PLAN:
        placed[nm] = (lba, nsec * USER_L)
        lba += nsec + gap
    data_end = lba
    total = data_end + TAIL

    def mkrec(name, elba, size, isdir=False):
        nm = (name + ";1").encode() if not isdir else name
        rec = bytearray(33 + len(nm))
        rec[2:6] = struct.pack("<I", elba)
        rec[10:14] = struct.pack("<I", size)
        rec[25] = 2 if isdir else 0
        rec[32] = len(nm)
        rec[33:] = nm
        if len(rec) % 2:
            rec += b"\x00"
        rec[0] = len(rec)
        return bytes(rec)

    rootdir = bytearray()
    rootdir += mkrec(b"\x00", root_lba, USER_L, True)
    rootdir += mkrec(b"\x01", root_lba, USER_L, True)
    for nm, (l, s) in placed.items():
        rootdir += mkrec(nm, l, s)
    rootdir += b"\x00" * (USER_L - len(rootdir))

    pvd = bytearray(USER_L)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[40:72] = b"TAZTEST".ljust(32)
    pvd[80:84] = struct.pack("<I", total)          # volume space size
    pvd[128:130] = struct.pack("<H", USER_L)
    pvd[156:156 + 34] = mkrec(b"\x00", root_lba, USER_L, True).ljust(34, b"\x00")

    logical = {PVD_L: bytes(pvd), root_lba: bytes(rootdir)}
    for nm, (l, s) in placed.items():
        for i in range(s // USER_L):
            logical[l + i] = bytes(((l + i) * 7 + j) % 251
                                   for j in range(USER_L))

    img = bytearray()
    for i in range(total):
        form2 = FORM2_AT <= i < FORM2_AT + FORM2_RUN
        sec = bytearray(RAW_L)
        sec[0:12] = b"\x00" + b"\xff" * 10 + b"\x00"
        sec[15] = 2
        sub = bytes((0, 0, 0x20 if form2 else 0x08, 0))
        sec[16:20] = sub
        sec[20:24] = sub
        if not form2:
            sec[OFF_L:OFF_L + USER_L] = logical.get(i, bytes(USER_L))
        img += ISO.sector_seal(bytes(sec), lba=i)
    return bytes(img), placed, data_end, total


def main():
    global PLAN
    img, placed, data_end, total = build()
    tmp = tempfile.mkdtemp(prefix="tazlayout")
    iso = os.path.join(tmp, "fixture.bin")
    with open(iso, "wb") as f:
        f.write(img)
    out_json = os.path.join(tmp, "layout.json")
    sample = os.path.join(tmp, "sample.bin")

    print("\n  the fixture\n")
    check("it is a whole number of sectors", len(img) % RAW_L == 0,
          f"{len(img) // RAW_L} sectors")
    check("every sector of it is validly sealed",
          all(ISO.sector_sealed(img[i * RAW_L:(i + 1) * RAW_L])[0]
              for i in range(total)),
          f"{total} sectors, {FORM2_RUN} of them Form 2")

    args = types.SimpleNamespace(iso=iso, sample=4096, out=out_json,
                                 sample_out=sample, dump=None)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ISO.cmd_layout(args)
    text = buf.getvalue()
    got = json.load(open(out_json))

    print("\n  what layout measured\n")
    check("it ran", rc == 0)
    check("sector count", got["sectors"] == total, f"{got['sectors']} vs {total}")
    check("volume space size is read from the PVD, not assumed",
          got["volume_sectors"] == total, str(got["volume_sectors"]))
    check("every file is listed", len(got["files"]) == len(PLAN),
          f"{[f['path'] for f in got['files']]}")
    check("files come out in LBA order",
          [f["lba"] for f in got["files"]]
          == sorted(f["lba"] for f in got["files"]))
    check("each file's lba and size survive the round trip",
          all(placed[f["path"]] == (f["lba"], f["bytes"])
              for f in got["files"]))

    print("\n  the numbers the patcher is scoped by\n")
    gap = [g for g in got["gaps"]]
    check("the planted 7-sector gap is found, and only it",
          len(gap) == 1 and gap[0]["sectors"] == 7, str(gap))
    check("the gap is reported at the right lba",
          gap and gap[0]["lba"] == placed["MIDDLE.PS2"][0] + 6,
          str(gap[0]["lba"]) if gap else "")
    check("data_end is the end of the LAST file, not of the image",
          got["data_end"] == data_end, f"{got['data_end']} vs {data_end}")
    check("the tail is measured to the end of the image",
          got["tail_sectors"] == TAIL, f"{got['tail_sectors']} vs {TAIL}")
    # 18 = lbas 0..19 minus the two that hold the PVD and the root directory.
    check("blank sectors counted: the tail, the gap, the Form 2 run, and the "
          "system area",
          got["blank_sectors"] == TAIL + 7 + FORM2_RUN + 18,
          f"{got['blank_sectors']} vs {TAIL + 7 + FORM2_RUN + 18}")
    check("the longest blank run is the tail",
          got["longest_blank_run"]["sectors"] == TAIL
          and got["longest_blank_run"]["lba"] == data_end,
          str(got["longest_blank_run"]))
    check("Form 1 and Form 2 are told apart",
          got["sector_kinds"].get("mode2form2") == FORM2_RUN
          and got["sector_kinds"].get("mode2form1") == total - FORM2_RUN,
          str(got["sector_kinds"]))

    print("\n  the last-file question, all three ways\n")
    check("with no TAZ.PS2 present it says so rather than guessing",
          "NOT on this disc" in text, "")
    check("it does not claim TAZ.PS2 is last when there is no TAZ.PS2",
          got["taz_ps2_is_last"] is False)

    # The two branches that matter on the real disc, and neither of them is
    # reachable from the fixture above -- so the fixture is rebuilt with the
    # name moved. Without this the interesting half of `layout` would only
    # ever run for the first time on Caleb's machine.
    for label, target, expect_last in (("in the middle", "BIG.PS2", False),
                                       ("last", "LAST.PS2", True)):
        keep = list(PLAN)
        PLAN = [("TAZ.PS2" if nm == target else nm, n, g) for nm, n, g in PLAN]
        img_v, placed_v, _de, _tot = build()
        PLAN = keep
        p = os.path.join(tmp, f"taz_{expect_last}.bin")
        with open(p, "wb") as f:
            f.write(img_v)
        a = types.SimpleNamespace(iso=p, sample=64,
                                  out=os.path.join(tmp, f"t_{expect_last}.json"),
                                  sample_out=os.path.join(tmp, f"s_{expect_last}.bin"),
                                  dump=None)
        b = io.StringIO()
        with redirect_stdout(b):
            ISO.cmd_layout(a)
        g = json.load(open(os.path.join(tmp, f"t_{expect_last}.json")))
        check(f"TAZ.PS2 {label}: taz_ps2_is_last is {expect_last}",
              g["taz_ps2_is_last"] is expect_last, str(g["after_taz_ps2"]))
        if not expect_last:
            after = [nm for nm, _n, _g in keep][2:]
            check("...and it names every file that would have to move, "
                  "with how many sectors that is",
                  g["after_taz_ps2"] == after
                  and "relocates all of them" in b.getvalue(),
                  str(g["after_taz_ps2"]))

    print("\n  re-sealing real sectors\n")
    check("every sector of the fixture re-seals byte-identically",
          got["seal"]["different"] == 0 and got["seal"]["identical"] > 0,
          f"{got['seal']['identical']} identical, "
          f"{got['seal']['different']} different, "
          f"{got['seal']['skipped']} skipped")

    # MUTATION: corrupt one byte of one sector's parity and require the
    # comparison to notice. Without this, "0 different" could mean "it never
    # actually compared anything".
    broken = bytearray(img)
    broken[25 * RAW_L + 0x8D0] ^= 0x01
    iso2 = os.path.join(tmp, "broken.bin")
    with open(iso2, "wb") as f:
        f.write(broken)
    args2 = types.SimpleNamespace(iso=iso2, sample=4096,
                                  out=os.path.join(tmp, "l2.json"),
                                  sample_out=os.path.join(tmp, "s2.bin"),
                                  dump=None)
    with redirect_stdout(io.StringIO()):
        ISO.cmd_layout(args2)
    g2 = json.load(open(os.path.join(tmp, "l2.json")))
    check("MUTATION: one flipped Q-parity byte makes exactly one sector "
          "fail to reproduce", g2["seal"]["different"] == 1,
          f"{g2['seal']['different']} differ")

    # MUTATION: a byte of user data changed WITHOUT re-sealing must also show
    # up, because that is the failure mode a buggy patcher produces.
    broken2 = bytearray(img)
    broken2[25 * RAW_L + OFF_L + 100] ^= 0xFF
    iso3 = os.path.join(tmp, "broken2.bin")
    with open(iso3, "wb") as f:
        f.write(broken2)
    args3 = types.SimpleNamespace(iso=iso3, sample=4096,
                                  out=os.path.join(tmp, "l3.json"),
                                  sample_out=os.path.join(tmp, "s3.bin"),
                                  dump=None)
    with redirect_stdout(io.StringIO()):
        ISO.cmd_layout(args3)
    g3 = json.load(open(os.path.join(tmp, "l3.json")))
    check("MUTATION: user data edited without re-sealing is caught too",
          g3["seal"]["different"] == 1, f"{g3['seal']['different']} differ")

    print("\n  the fixture it leaves behind\n")
    idx = json.load(open(sample + ".json"))
    blob = open(sample, "rb").read()
    check("the raw-sector sample is whole sectors",
          len(blob) == len(idx["lbas"]) * RAW_L,
          f"{len(idx['lbas'])} sectors, {len(blob)} bytes")
    check("and every sector in it came from the lba it claims",
          all(blob[i * RAW_L:(i + 1) * RAW_L]
              == img[p * RAW_L:(p + 1) * RAW_L]
              for i, p in enumerate(idx["lbas"])))

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
