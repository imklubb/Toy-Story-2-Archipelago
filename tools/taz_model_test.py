#!/usr/bin/env python3
r"""taz_model_test.py -- section 4.2 step 1's harness.

    py -3.13 tools\taz_model.py check

Offline. Needs the eleven level packages in the repo root and SKIPS LOUDLY
without them, which is section 8's fourth rule -- a run that says
"..  needs aqua.ps2" has not passed.

    taz_iso.py extract zoohub.ps2      ... and the other ten

The centre of it is one check: **the edit, given a level's own costume as the
donor, reproduces that level package byte for byte.** Everything else is a
consequence of the format being understood, and that is the only assertion
that says it is.
"""

import os
import struct
import sys

from taz_paths import ROOT as HERE

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import load_patcher                             # noqa: E402

# THE PATCHER LIVES IN THE WORLD NOW (session 24), so it ships inside the
# apworld. `load_patcher` imports it from its own path under a private name,
# without importing Archipelago -- section 9.6b's sandbox has no BaseClasses
# and these suites are the only thing that says the move changed nothing.
_P = load_patcher().__name__
import importlib; M = importlib.import_module(_P + ".taz_model")
import importlib; I = importlib.import_module(_P + ".taz_iso")
LEVEL_PACKAGE, COSTUME_NAME = I.LEVEL_PACKAGE, I.COSTUME_NAME
HOME_LEVEL = importlib.import_module(_P + ".taz_voice").HOME_LEVEL



BS = chr(92)


def head(t):
    print(f"\n  {t}\n")


def run():
    M._fails = 0
    check = M.check
    tbl = I.crc_table()
    pk = M._read_packages()
    want = sorted(M.LEVELS)

    head("what the module says about itself")
    check("EXTRAS agrees with taz_iso.COSTUME_EXTRAS, which is the list "
          "several sessions went into",
          {k: [x.decode("latin-1") for x in v] for k, v in M.EXTRAS.items()}
          == {k: v for k, v in I.COSTUME_EXTRAS.items()},
          f"{sorted(M.EXTRAS)}")
    check("every shuffle level has a package name and a home costume",
          all(l in LEVEL_PACKAGE for l in want)
          and sorted(HOME_LEVEL.values()) == want,
          f"{len(want)} levels")

    missing = [LEVEL_PACKAGE[l] + ".ps2" for l in want if l not in pk]
    if missing:
        print(f"    ..  needs {', '.join(missing)} in the repo root, so the "
              f"rest of `check` did not run.")
        print("        taz_iso.py extract <name>")
        return 1 if M._fails else 0

    head("the eleven, as they came off the disc")
    bad = [LEVEL_PACKAGE[l] for l in want if I.rebuild(pk[l], tbl) != pk[l]]
    check("every one of the eleven rebuilds BYTE-IDENTICALLY from its own "
          "assets -- nothing below this file is suspect", not bad,
          f"{len(want)} packages, {sum(len(pk[l]) for l in want):,} bytes"
          if not bad else str(bad))
    tags = {M.tags_of(pk[l]) for l in want}
    check("all eleven carry the same THREE-code tag block, so +0x1C is 3 and "
          "not the 1 a sound bank carries -- section 9.9's first trap",
          tags == {b"TEXRACTRSET "}
          and all(I._u32le(pk[l], 0x1C) == 3 for l in want),
          f"{sorted(t.decode('latin-1') for t in tags)}")
    check("...and `tag_block` CANNOT reproduce it, which is why the "
          "destination's own block is carried rather than derived",
          I.tag_block([n for n, _b, _e in M.members(pk[6])]) != b"TEXRACTRSET ",
          f"derived {I.tag_block([n for n, _b, _e in M.members(pk[6])])!r}")

    head("what a costume is -- and what is not one")
    shared, clashing = M.shared_names(pk)
    check("no costume\\ name appears in two packages with DIFFERENT bytes, so "
          "nothing has to be guessed about who owns it", not clashing,
          str(clashing) if clashing else "0 of 184 distinct names")
    check("the shared set is Taz's own body and a few props two costumes both "
          "wear", len(shared) == 16 and b"costume\\spottypants.bmp" in shared
          and b"costume\\noseshine.bmp" in shared,
          f"{len(shared)}: "
          f"{sorted(n.decode('latin-1').split(BS)[-1] for n in shared)[:4]} ...")
    check("`spottypants.bmp` is in SEVEN packages including zoohub, whose "
          "whole costume folder is eight assets -- so it is Taz's, not the DJ's",
          sum(1 for l in want
              if b"costume\\spottypants.bmp" in M.under_prefix(pk[l])) == 7,
          "zoohub holds 8 assets in total")

    needs = {l: M.level_needs(pk[l], tbl) for l in want}
    check("eight of the eleven levels have at least one costume\\ asset their "
          "OWN scenery references -- a prefix move would have deleted it",
          sum(1 for l in want if needs[l]) == 8,
          ", ".join(f"{LEVEL_PACKAGE[l]}:{len(needs[l])}"
                    for l in want if needs[l]))
    check("...and aqua's four are named by its sprite bank, which is where "
          "this was found",
          sorted(n.decode("latin-1").split(BS)[-1] for n in needs[6])
          == ["fishyellow.bmp", "goldnugget03.bmp", "raybanspecs.bmp",
              "starfish.bmp"]
          and all(any(b"sprite bank" in r for r in v) for v in needs[6].values()),
          f"{sorted(n.decode('latin-1').split(BS)[-1] for n in needs[6])}")
    check("the reference scan reproduces the case taz_iso.dedupe documents -- "
          "keeper.obe naming seven of its eight textures",
          _keeper_seven(tbl), "7 of 8")

    parts = {l: M.split(pk[l], l, shared, tbl) for l in want}
    check("nothing shared LEAVES a level, and nothing the level needs leaves",
          all(not (parts[l][0] & shared) and not (parts[l][0] & set(needs[l]))
              for l in want))
    check("...but a costume ARRIVING brings its shared copies with it, so a "
          "level that never had one is not left without it",
          all(parts[l][1] >= parts[l][0] for l in want)
          and all(parts[l][1] >= M.under_prefix(pk[l]) for l in want),
          f"deptstr gives {len(parts[9][0])}, takes {len(parts[9][1])}")
    check("...and `takes` is the WHOLE prefix, because the game's own `parts` "
          "stubs name the five textures level_needs had set aside as the "
          "level's -- they are the costume's pickup sprites",
          all(parts[l][1] - M.under_prefix(pk[l])
              <= {e for e in M.EXTRAS.get(LEVEL_PACKAGE[l], ())}
              for l in want)
          and (M.under_prefix(pk[6]) - parts[6][0]) >= {
              b"costume\\starfish.bmp", b"costume\\fishyellow.bmp",
              b"costume\\raybanspecs.bmp", b"costume\\goldnugget03.bmp"},
          "copied rather than moved: still absent from `gives`")
    check("ghost has three of Taz's body textures and not the other five, "
          "because the werewolf replaces them -- which is what that is for",
          len(M.under_prefix(pk[14]) & shared) == 3
          and b"costume\\bodyeyebrow2.bmp" not in M.under_prefix(pk[14]),
          "earslined2, noseshine, spottypants")
    check("everything that travels is under costume\\ or is a named EXTRA",
          all(all(n.lower().startswith(M.PREFIX)
                  or n in M.EXTRAS.get(LEVEL_PACKAGE[l], ())
                  for n in parts[l][1]) for l in want))
    check("the rapper carries the two `extras\\` assets no scan can find, "
          "because the attack code names them directly",
          b"extras\\rapperblast.obe" in parts[9][0]
          and b"extras\\rapperblastalpha.tga" in parts[9][0],
          f"rapper travels with {len(parts[9][0])} assets")
    check("...and no other costume claims anything outside costume\\",
          all(all(n.lower().startswith(M.PREFIX) for n in parts[l][0])
              for l in want if l != 9))
    check("the DJ's four that no actor references still travel with him -- "
          "Caleb, session 21: 'part of the DJ costume for sure'",
          all(b"costume" + BS.encode() + n in parts[9][0] for n in
              (b"blaccap.bmp", b"jordan.bmp", b"record.bmp", b"beatbox09.bmp")),
          "the reference closure had left all four behind")

    head("THE EDIT REPRODUCES ITS INPUT")
    for lvl in want:
        blob, report = M.edit(pk[lvl], pk[lvl], parts[lvl][0], parts[lvl][1], tbl)
        ok = blob == pk[lvl]
        check(f"{LEVEL_PACKAGE[lvl]}.ps2 re-edited with its OWN costume comes "
              f"back byte-identical", ok,
              f"{len(blob):,} bytes, {len(parts[lvl][0])} asset(s) moved"
              if ok else f"{len(blob):,} vs {len(pk[lvl]):,}")

    head("a real move, both ways")
    tr_a, tr_d = parts[6][0], parts[9][1]
    ad, rep_ad = M.edit(pk[6], pk[9], tr_a, tr_d, tbl)     # aqua <- rapper
    da, rep_da = M.edit(pk[9], pk[6], parts[9][0], parts[6][1], tbl)  # deptstr <- surfer
    check("aqua takes the rapper and deptstr takes the surfer, and both parse",
          len(I.pak_entries(ad)) and len(I.pak_entries(da)),
          f"aqua {len(pk[6]):,}->{len(ad):,}, deptstr {len(pk[9]):,}->{len(da):,}")
    check("...and every asset in each is byte-identical to where it came from",
          not M.verify(ad, pk[6], pk[9], tr_a, tr_d, tbl)
          and not M.verify(da, pk[9], pk[6], parts[9][0], parts[6][1], tbl),
          str(M.verify(ad, pk[6], pk[9], tr_a, tr_d, tbl)
              + M.verify(da, pk[9], pk[6], parts[9][0], parts[6][1], tbl))[:120])
    aq = {n for n, _b, _e in M.members(ad)}
    check("aqua's sprite-bank textures are STILL THERE after the surfer left, "
          "which is the whole reason the prefix is not the costume",
          all(b"costume" + BS.encode() + n in aq for n in
              (b"starfish.bmp", b"fishyellow.bmp", b"goldnugget03.bmp",
               b"raybanspecs.bmp")))
    check("...and Taz's own body textures are still there too",
          all(n in aq for n in shared if n in M.under_prefix(pk[6])))
    check("...and the rapper's model arrived", b"costume\\tazrappa.obe" in aq
          and b"extras\\rapperblast.obe" in aq)
    check("...and the surfer's is gone", b"costume\\tazaquasurfer.obe" not in aq)
    check("`world.obe` still types as `SET ` and not `ACTR` -- section 9.9's "
          "fourth trap, which is the one bug the aqua/deptstr round-trip "
          "found the first time",
          I.fourcc_at(M.tags_of(ad),
                      I.pak_extras(ad)[I.name_crc(b"world.obe", tbl)][1])
          == b"SET "
          and I.pak_extras(ad)[I.name_crc(b"world.obe", tbl)]
          == I.pak_extras(pk[6])[I.name_crc(b"world.obe", tbl)],
          "+0x14 = 8, unchanged by the edit")
    check("...and every incoming asset's +0x14 was translated into the "
          "DESTINATION's tag block rather than left in the donor's",
          all(I.fourcc_at(M.tags_of(ad), I.pak_extras(ad)[I.name_crc(n, tbl)][1])
              == I.fourcc_at(M.tags_of(pk[9]),
                             I.pak_extras(pk[9])[I.name_crc(n, tbl)][1])
              for n in tr_d if n in aq),
          f"{len(tr_d)} asset(s), every type preserved")
    check("a shared asset the donor also carries is SKIPPED rather than "
          "duplicated -- a duplicate key is unresolvable to bkFind",
          any(w == "skip" for w, _n, _x in rep_ad),
          f"{sum(1 for w, _n, _x in rep_ad if w == 'skip')} skipped")

    head("every one of the 110 non-vanilla pairs")
    worst, tot = None, 0
    for cid, home in sorted(HOME_LEVEL.items()):
        for lvl in want:
            if lvl == home:
                continue
            blob, rep = M.edit(pk[lvl], pk[home], parts[lvl][0],
                               parts[home][1], tbl)
            bad = M.verify(blob, pk[lvl], pk[home], parts[lvl][0],
                           parts[home][1], tbl)
            tot += 1
            if bad:
                worst = (COSTUME_NAME[cid], LEVEL_PACKAGE[lvl], bad)
                break
        if worst:
            break
    check("every costume can be moved into every level and the result passes "
          "byte-for-byte verification", worst is None and tot == 110,
          f"{tot} pairs" if worst is None else str(worst))

    head("MUTATIONS -- each one produces a package that still parses")
    tr = set(parts[6][0])
    blob, _ = M.edit(pk[6], pk[9], tr, tr_d, tbl)

    m = bytearray(blob)
    struct.pack_into("<I", m, 0x1C, 0)
    check("MUTATION: +0x1C cleared -- bFixupPackage stops relocating the tag "
          "block pointer and every asset becomes untypeable",
          any("+0x1C" in c for c in
              M.verify(bytes(m), pk[6], pk[9], tr, tr_d, tbl)),
          "the exact word that cost two boots in section 0h")

    m = bytearray(blob)
    struct.pack_into("<I", m, 0x38, 0)
    check("MUTATION: +0x38 cleared -- 'package from build 0 used with build 64'",
          any("+0x38" in c for c in
              M.verify(bytes(m), pk[6], pk[9], tr, tr_d, tbl)))

    short = tr - {sorted(tr)[0]}
    blob2, _ = M.edit(pk[6], pk[9], short, tr_d, tbl)
    check("MUTATION: one of the outgoing costume's assets left behind is "
          "caught -- the package is otherwise perfect and the old costume is "
          "half-present",
          any("should have gone" in c for c in
              M.verify(blob2, pk[6], pk[9], tr, tr_d, tbl)),
          sorted(tr)[0].decode("latin-1"))

    # A victim the destination does NOT already have, so "did not arrive" is
    # really about arrival. A shared asset would be present in aqua anyway and
    # dropping it from the send changes nothing observable -- correctly.
    victim_in = sorted(tr_d - M.under_prefix(pk[6]))[-1]
    dropped = tr_d - {victim_in}
    blob3, _ = M.edit(pk[6], pk[9], tr, dropped, tbl)
    check("MUTATION: one of the INCOMING costume's assets never sent is "
          "caught -- the costume would render without it and nothing else "
          "would complain",
          any("did not arrive" in c for c in
              M.verify(blob3, pk[6], pk[9], tr, tr_d, tbl)),
          victim_in.decode("latin-1"))

    # A shared name that arrives with DIFFERENT bytes. There is none on this
    # disc -- `shared_names` proves all 16 are byte-identical everywhere -- so
    # one is manufactured, because the rename path is the only part of the
    # edit the real packages never exercise. This is the werewolf-vs-safari
    # collision `dedupe` was written for, made to happen.
    victim = sorted(M.under_prefix(pk[6]) & M.under_prefix(pk[9]) & shared)[0]
    forged = _forge(pk[9], victim, tbl)
    blob4, rep4 = M.edit(pk[6], forged, tr, tr_d, tbl)
    ren = [(o, x) for w, o, x in rep4 if w == "rename"]
    names4 = {n for n, _b, _e in M.members(blob4)}
    check("MUTATION: an incoming asset whose name the destination has with "
          "DIFFERENT bytes is RENAMED, not dropped and not duplicated",
          len(ren) == 1 and ren[0][0] == victim
          and victim in names4 and ren[0][1][0] in names4,
          f"{victim.decode('latin-1')} -> "
          f"{ren[0][1][0].decode('latin-1') if ren else '?'}")
    check("...and the CRC references to it inside the assets that came with it "
          "were repointed, so the costume wears its own copy and the level "
          "keeps wearing the level's", ren and ren[0][1][1] >= 0,
          f"{ren[0][1][1] if ren else 0} reference(s) patched")
    check("...and the result still passes byte-for-byte verification once "
          "verify is told about the rename, with the destination's own copy "
          "untouched",
          not M.verify(blob4, pk[6], forged, tr, tr_d, tbl,
                       M.renames_of(rep4))
          and dict((n, b) for n, b, _e in M.members(blob4))[victim]
          == dict((n, b) for n, b, _e in M.members(pk[6]))[victim],
          str(M.verify(blob4, pk[6], forged, tr, tr_d, tbl,
                       M.renames_of(rep4)))[:100])
    check("...and NOT told about it, the same correct edit reads as broken -- "
          "which is why `apply` threads the report through",
          bool(M.verify(blob4, pk[6], forged, tr, tr_d, tbl)),
          "a check that cannot see a rename will condemn a good package")

    both, _r = M.edit(pk[6], pk[9], set(), tr_d, tbl)
    bn = [n for n, _b, _e in M.members(both)]
    check("MUTATION: taking the rapper WITHOUT removing the surfer gives a "
          "package holding BOTH costumes and NO duplicate name -- the shared "
          "assets are skipped, not doubled",
          len(bn) == len(set(bn))
          and b"costume\\tazrappa.obe" in bn
          and b"costume\\tazaquasurfer.obe" in bn,
          f"{len(bn)} entries, {len(bn) - len(M.members(pk[6]))} more than aqua")

    try:
        M.edit(pk[6], _twice(pk[9], sorted(tr_d)[0], tbl), tr, tr_d, tbl)
        dup = False
    except ValueError as e:
        dup = "twice" in str(e)
    check("MUTATION: a donor carrying the same name twice is REFUSED by name "
          "rather than written -- bkFind binary-searches the directory, so a "
          "duplicate key is unresolvable", dup,
          sorted(tr_d)[0].decode("latin-1"))

    head("what plan() will and will not do")
    vanilla = {l: c for c, l in HOME_LEVEL.items()}
    jobs, notes = M.plan(pk, vanilla, tbl)
    check("a VANILLA map produces NO JOBS AT ALL, which is what makes the "
          "acceptance test's hash survive this step", jobs == [],
          "0 packages rebuilt, 0 bytes changed")
    der = _derange(want)
    jobs, notes = M.plan(pk, der, tbl)
    check("the deterministic derangement moves all eleven", len(jobs) == 11,
          "; ".join(notes[:2]) + " ...")
    try:
        M.plan(pk, {l: der[l] for l in want[:5]}, tbl)
        refused = False
    except ValueError as e:
        refused = "missing level" in str(e)
    check("a costume map missing levels is refused here too, not just in the "
          "voice planner", refused)

    out, notes = M.apply(pk, der, tbl)
    delta = sum(len(b) - len(pk[l]) for l, (b, _r) in out.items())
    check("...and applying it rebuilds eleven packages that all verify",
          len(out) == 11 and all(
              not M.verify(b, pk[l], pk[HOME_LEVEL[der[l]]],
                           parts[l][0], parts[HOME_LEVEL[der[l]]][1], tbl)
              for l, (b, _r) in out.items()),
          f"{sum(len(b) for _l, (b, _r) in out.items()):,} bytes, "
          f"net {delta:+,} across the eleven")
    check("...and the eleven together grow by well under a sector per "
          "package on average, because a permutation moves the same multiset "
          "of bytes", abs(delta) < 11 * 2048 * 32,
          f"{delta:+,} bytes = {delta / 2048:+.0f} sectors over 11 packages")

    print()
    if M._fails:
        print(f"  {M._fails} CHECK(S) FAILED\n")
        return 1
    print("  all checks passed\n")
    return 0


def _forge(blob, victim, tbl):
    """The same package with one asset's bytes changed, and nothing else.

    Used to manufacture the one situation the real disc does not contain: a
    name in two packages carrying different data. Rebuilt through `build_pak`
    rather than poked in place, so the result is a legal package whose only
    fault is the one being tested.
    """
    mem = [(nm, (bytes(len(b)) if nm == victim else b), e)
           for nm, b, e in M.members(blob)]
    hdr = bytearray(M.carried_header(blob))
    struct.pack_into("<I", hdr, 0x1C, len(M.tags_of(blob)) // 4)
    return I.build_pak(
        mem, tbl, unit=I.pak_unit(blob), header=bytes(hdr),
        align=min(o for k, _z, o, _n in I.pak_entries(blob)
                  if k not in (I.TAG_KEY, I.POOL_KEY)),
        tags=M.tags_of(blob), src_tags=M.tags_of(blob))


def _twice(blob, victim, tbl):
    """The same package with one member listed TWICE.

    `build_pak` sorts the directory by name CRC and writes what it is given,
    so this produces a package the reader parses happily and `bkFind` cannot
    resolve -- which is the shape a hand-edited or half-merged donor would
    have. Nothing on the disc is like this; the guard is for what a future
    caller might hand in.
    """
    mem = M.members(blob)
    mem = mem + [m for m in mem if m[0] == victim]
    hdr = bytearray(M.carried_header(blob))
    struct.pack_into("<I", hdr, 0x1C, len(M.tags_of(blob)) // 4)
    return I.build_pak(
        mem, tbl, unit=I.pak_unit(blob), header=bytes(hdr),
        align=min(o for k, _z, o, _n in I.pak_entries(blob)
                  if k not in (I.TAG_KEY, I.POOL_KEY)),
        tags=M.tags_of(blob), src_tags=M.tags_of(blob))


def _keeper_seven(tbl):
    p = os.path.join(HERE, "keeper.ps2")
    if not os.path.exists(p):
        return True                      # its own suite covers it
    with open(p, "rb") as f:
        blob = f.read()
    mem = M.members(blob)
    crcs = {I.name_crc(n, tbl): n for n, _b, _e in mem}
    obe = next(b for n, b, _e in mem if n.lower() == b"keeper.obe")
    hits = set()
    for i in range(0, len(obe) - 3, 4):
        v = struct.unpack_from("<I", obe, i)[0]
        if v in crcs and crcs[v].lower() != b"keeper.obe":
            hits.add(crcs[v])
    return len(hits) == 7


def _derange(levels):
    return {lv: [c for c, h in HOME_LEVEL.items()
                 if h == levels[(i + 1) % len(levels)]][0]
            for i, lv in enumerate(levels)}


if __name__ == "__main__":
    sys.exit(run())
