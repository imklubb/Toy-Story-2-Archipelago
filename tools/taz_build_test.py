#!/usr/bin/env python3
r"""Offline proof for taz_build.py -- the assembly, end to end.

    py -3.13 tools\taz_build_test.py

WHAT IS SYNTHETIC HERE AND WHAT IS NOT
--------------------------------------
The DISC is synthetic: a MODE2/2352 ISO9660 image with a subdirectory, built
from the standard's literals, small enough to run in a second. Everything
inside it is real:

  * a real archive, laid out by `taz_archive.plan`, with a real header, name
    pool, directory and trailer
  * real packages, built by `taz_iso.build_pak`, with real `SAMP` tag blocks
    and real wavs -- the same function that rebuilds `zoohubsound_uk.ps2`
    byte-identically
  * the real level and costume tables, so `taz_voice.plan` runs against the
    same eleven levels and five languages it will meet on the disc

And the proof is done the long way round: the patched image is re-opened as a
disc, walked as a filesystem, its TAZ.PS2 parsed as an archive, each cossie
name resolved to an extent, and those bytes compared against the DONOR'S bytes
on the original disc. The patcher is not asked what it did.

THE FOUR FAILURES THIS IS WRITTEN TO CATCH, all of which produce an image
that mounts, boots, and looks fine:

  * a name repointed in the directory while its DATA was never placed
  * the name pool rewritten and the directory left pointing into the old one
  * a copy run off by a sector, so a package resolves to its neighbour
  * a language quietly skipped, which sounds exactly like a costume with no
    lines
"""

import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import load_patcher                             # noqa: E402

# THE PATCHER LIVES IN THE WORLD NOW (session 24), so it ships inside the
# apworld. `load_patcher` imports it from its own path under a private name,
# without importing Archipelago -- section 9.6b's sandbox has no BaseClasses
# and these suites are the only thing that says the move changed nothing.
_P = load_patcher().__name__
import importlib; A = importlib.import_module(_P + ".taz_archive")
import importlib; B = importlib.import_module(_P + ".taz_build")
import importlib; E = importlib.import_module(_P + ".taz_elf")
import importlib; ISO = importlib.import_module(_P + ".taz_iso")
import importlib; P = importlib.import_module(_P + ".taz_patch")
import importlib; TX = importlib.import_module(_P + ".taz_texture")
import importlib; V = importlib.import_module(_P + ".taz_voice")
from taz_patch_test import mkrec                               # noqa: E402

RAW_L, USER_L, OFF_L, PVD_L = 2352, 2048, 24, 16
LANGS = V.LANGS
TBL = ISO.crc_table()

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


# ------------------------------------------------------------ the packages
def wav(tag, size):
    """Distinctive bytes, so a package that ends up in the wrong place is
    obvious rather than plausible."""
    seed = sum(tag) % 251 + 1
    return bytes((seed * (i + 1)) % 256 for i in range(size))


def samp(members):
    """A sound package: `SAMP` tag block, one entry per wav. The same shape
    every voice and SFX bank on the disc has."""
    return ISO.build_pak([(nm, blob, (1, 0, 0, 0)) for nm, blob in members],
                         TBL, unit=0x10, align=2048, tags=b"SAMP",
                         src_tags=b"SAMP".ljust(0x10, b"\x00"))


def texture(name, w, h, seed=0):
    """One texture asset, the shape `taz_texture` measured on restex.ps2:
    a 240-byte header carrying the name's own CRC, then w*h PSMCT16 pixels.

    Built from `taz_texture`'s constants rather than from literals here, so a
    fixture that stops matching the reader fails loudly instead of drifting.
    """
    blob = bytearray(TX.HDR + w * h * 2)
    struct.pack_into("<I", blob, TX.DATA_OFF, ISO.name_crc(name, TBL))
    struct.pack_into("<HH", blob, TX.DIMS, w, h)
    struct.pack_into("<I", blob, TX.FMT, TX.FMT_16)
    struct.pack_into("<I", blob, TX.PIXELS, TX.HDR)
    # A TEX0 that AGREES with +0x40, because `taz_texture.check` requires the
    # two readings to agree on the real package and a fake that could not
    # satisfy that check would be less capable than the real thing.
    tw = max(0, (w - 1).bit_length())
    th = max(0, (h - 1).bit_length())
    struct.pack_into("<Q", blob, TX.TEX0,
                     (max(1, w // 64) << 14) | (2 << 20) | (tw << 26)
                     | (th << 30) | (1 << 34))
    for n in range(w * h):
        struct.pack_into("<H", blob, TX.HDR + n * 2,
                         ((n * 7 + seed) & 0x7FFF) | 0x8000)
    return bytes(blob)


def texr(members):
    """A texture package: `TEXR` tag block, the shape restex.ps2 has."""
    return ISO.build_pak([(nm, blob, (1, 0, 0, 0)) for nm, blob in members],
                         TBL, unit=0x10, align=2048, tags=b"TEXR",
                         src_tags=b"TEXR".ljust(0x10, b"\x00"))


BELLS = b"reindeerbells.wav"
PFX = b"costume\\"
LEVEL_TAGS = b"TEXRACTRSET "
# Taz's own body: the SAME BYTES in every level package, which is what makes
# `taz_model.shared_names` find them and what the real disc does -- nine names
# across seven to nine of the eleven, byte-identical in all of them.
BODY = ((PFX + b"noseshine.bmp", 784), (PFX + b"spottypants.bmp", 1024))


def level_pak(lv, drop=None, body=BODY):
    """A miniature level package: a costume, Taz's body, and the level's own.

    The same THREE-group shape section 0j measured on the real eleven, small
    enough to hold in a fixture:

        costume\\taz<costume>.obe + two textures   the costume. Travels.
        costume\\noseshine.bmp, spottypants.bmp    Taz's own. Identical in
                                                   every level, so it is
                                                   `shared` and stays.
        costume\\<level>pickup.bmp                 the level's own, and the
                                                   sprite bank NAMES IT by
                                                   CRC -- so `level_needs`
                                                   finds it and it stays. This
                                                   is the asset a prefix move
                                                   would have deleted.

    `drop` removes one member, for the mutation that dresses a level perfectly
    and quietly loses one of its own textures.
    """
    cid = B.VANILLA[lv]
    cname = ISO.COSTUME_NAME[cid].encode()
    lname = ISO.LEVEL_PACKAGE[lv].encode()
    pick = PFX + lname + b"pickup.bmp"
    # The sprite bank references the pickup the way a real one does: the
    # texture's full-name CRC, 4-aligned, little-endian.
    sprite = (b"\x00" * 16 + struct.pack("<I", ISO.name_crc(pick, TBL))
              + b"\x00" * 12)
    members = [
        (b"world.obe", wav(b"world" + lname, 2048), b"SET "),
        (b"objects\\sprite bank.obe", sprite, b"ACTR"),
        (PFX + b"taz" + cname + b".obe", wav(b"actor" + lname, 4096), b"ACTR"),
        (PFX + cname + b"hat.bmp", wav(b"hat" + lname, 784), b"TEXR"),
        (PFX + cname + b"boots.bmp", wav(b"boot" + lname, 1024), b"TEXR"),
        (pick, wav(b"pick" + lname, 512), b"TEXR"),
        (b"textures\\" + lname + b"wall.bmp", wav(b"wall" + lname, 2048),
         b"TEXR"),
        # INDY'S PROJECTILE. It sits under `costume\` on the real disc, so it
        # travels with the costume like everything else here; what makes it
        # different is that NOTHING INSTANTIATES IT except one level-keyed
        # word -- see `taz_elf.hat_rows`. The fixture carries it for indy's
        # home level only, the way the real `goldmine.ps2` does, so
        # `verify_image`'s projectile row is exercised on the half that
        # succeeds and not only on the half that refuses.
        *([(E.HAT_ASSET, wav(b"hatobj" + lname, 6800), b"ACTR")]
          if cid == E.HAT_COSTUME else []),
    ]
    members += [(nm, wav(b"body" + nm, sz), b"TEXR") for nm, sz in body]
    if drop is not None:
        members = [m for m in members if m[0] != drop]
    # +0x14 is the byte offset of this asset's fourcc in the tag block, which
    # is what `world.obe` being `SET ` and not `ACTR` is about -- section
    # 9.9's fourth trap. Written from the type rather than the extension.
    picked = [(nm, blob, (1, ISO.tag_index(LEVEL_TAGS, t), 0, 0))
              for nm, blob, t in members]
    hdr = bytearray(0x40)
    struct.pack_into("<I", hdr, 0x04, 0x10)
    struct.pack_into("<I", hdr, 0x1C, len(LEVEL_TAGS) // 4)   # 3, not 1
    struct.pack_into("<I", hdr, 0x24, 1)
    struct.pack_into("<I", hdr, 0x38, 64)                     # the build number
    return ISO.build_pak(picked, TBL, unit=0x10, align=2048, header=bytes(hdr),
                         tags=LEVEL_TAGS, src_tags=LEVEL_TAGS)


def ISO_members(blob):
    """`taz_model.members`, re-exported so the mutations can take a package
    apart without importing the module they are testing through."""
    ex = ISO.pak_extras(blob)
    return [(nm, blob[o:o + sz], ex[k])
            for k, sz, o, nm in sorted(ISO.pak_entries(blob),
                                       key=lambda t: t[2])
            if k not in (ISO.TAG_KEY, ISO.POOL_KEY)]


def _relevel(members, like):
    """Rebuild a level package from `members`, keeping `like`'s shape.

    Padded back out to the original length so the mutation changes the
    CONTENT and not the layout -- the point is an image that mounts, boots,
    and is wrong, not one that fails to parse.
    """
    hdr = bytearray(like[:0x40])
    struct.pack_into("<I", hdr, 0x1C, len(LEVEL_TAGS) // 4)
    out = ISO.build_pak(members, TBL, unit=ISO.pak_unit(like), align=2048,
                        header=bytes(hdr), tags=LEVEL_TAGS,
                        src_tags=LEVEL_TAGS)
    return out.ljust(len(like), b"\x00")


def make_packages(it_spelling=BELLS, bells_langs=LANGS, extra_size=31760,
                  level_drop=None):
    """Every package the fixture's archive holds, as {name: bytes}.

    Ten levels' cossie banks in five languages, zoohub's five SFX banks, and
    two fillers so the archive is not made entirely of voices.
    """
    out = {}
    for lv in V.SHUFFLE_LEVELS:
        if ISO.LEVEL_PACKAGE[lv] in V.NO_COSSIE:
            continue
        cid = B.VANILLA[lv]
        # The asset name is the one the ELF's voice stub asks for -- named
        # after the COSTUME, which is what the real banks do and the whole
        # reason section 4.3a exists. The CONTENT still varies per level and
        # language, so a bank that lands in the wrong place is obvious.
        nm = f"taz{ISO.COSTUME_NAME[cid]}_1.wav".encode()
        for lang in LANGS:
            out[V.cossie(lv, lang)] = samp(
                [(nm, wav(nm + lang.encode(), 3000 + lv * 64))])
    for lang in LANGS:
        spell = it_spelling if lang == "_it" else BELLS
        members = [(b"zoocrowd.wav", wav(b"zoocrowd" + lang.encode(), 2048)),
                   (b"monkeychatter.wav", wav(b"monkey", 1024))]
        if lang in bells_langs:
            members.append((spell, wav(b"bells" + lang.encode(), 13200)))
        out[V.sound_bank(3, lang)] = samp(members)
    # EVERY LEVEL'S OWN SFX BANK -- ten unsuffixed, plus zoohub's five above.
    # These exist for section 0f: the DJ sounds are delivered by GROWING the
    # destination level's, so each one needs assets of its own that the check
    # can then insist are still there afterwards. That second half is what
    # section 0e cost a broken level to learn.
    #
    # deptstr's carries the asset the rapper's voice reaches outside its own
    # cossie bank for. The real one holds 13 and hiphoptaz.wav is the largest.
    for lv in V.SHUFFLE_LEVELS:
        if lv in V.SFX_SUFFIXED:
            continue
        members = [(f"{ISO.LEVEL_PACKAGE[lv]}ambient.wav".encode(),
                    wav(f"amb{lv}".encode(), 2048 + lv * 32)),
                   (f"{ISO.LEVEL_PACKAGE[lv]}footsteps.wav".encode(),
                    wav(f"feet{lv}".encode(), 1024))]
        if lv == V.HOME_LEVEL[0x6]:
            members.insert(0, (b"hiphoptaz.wav", wav(b"hiphop", extra_size)))
        out[V.sfx_bank(lv, "_uk")] = samp(members)
    out[b"taz.ps2"] = samp([(b"tazgrowl.wav", wav(b"growl", 5000))])
    # restex.ps2 is a TEXTURE package on the real disc and it is one here,
    # because the custom-texture stage reads it. The slot is 256x256 so the
    # art actually shipped in tools/textures/ applies to this synthetic disc
    # unchanged -- the suite then answers "does what we ship fit the slot we
    # ship it into", which no hermetic fixture could. The second texture is
    # there to be the asset that must NOT change.
    out[b"restex.ps2"] = texr([
        (b"tazbiglogo.bmp", texture(b"tazbiglogo.bmp", 256, 256)),
        (b"white.bmp", texture(b"white.bmp", 16, 16, seed=9))])
    # THE ELEVEN LEVEL PACKAGES -- section 4.2 step 1. `level_drop` is
    # {level: name} and removes one member from that level's package, which is
    # how the 0j-shaped mutation is made.
    level_drop = level_drop or {}
    for lv in V.SHUFFLE_LEVELS:
        out[(ISO.LEVEL_PACKAGE[lv] + ".ps2").encode("latin-1")] = \
            level_pak(lv, drop=level_drop.get(lv))
    return out


def make_archive(packages):
    """A whole TAZ.PS2: header, packages, pool, directory, trailer."""
    A.plan.tbl = TBL
    order = sorted(packages)
    hdr, pool, dirb, places, tail, total = A.plan(
        [(nm, len(packages[nm])) for nm in order], bytes(USER_L))
    blob = bytearray(total * USER_L)
    blob[0:USER_L] = hdr
    for nm, sec, _sz in places:
        blob[sec * USER_L:sec * USER_L + len(packages[nm])] = packages[nm]
    pool_s, dir_s = ISO._u32le(hdr, 0x28), ISO._u32le(hdr, 0x10)
    dirsz = ISO._u32le(hdr, 0x30)
    blob[pool_s * USER_L:pool_s * USER_L + len(pool)] = pool
    blob[dir_s * USER_L:dir_s * USER_L + len(dirb)] = dirb
    trail = dir_s + -(-dirsz // USER_L)
    blob[trail * USER_L:trail * USER_L + len(tail)] = tail
    return bytes(blob)


# ---------------------------------------------------------------- the disc
def make_disc(taz):
    """A MODE2/2352 image holding SYSTEM.CNF, TAZ.PS2, STREAMS.PS2 and a
    subdirectory -- the same shape as SLUS_20236, three orders smaller."""
    root_lba, sub_lba, ptl = 18, 19, 20
    elf, _where = E._fake_elf()
    sizes = [("SYSTEM.CNF", USER_L), ("TAZ.PS2", len(taz)),
             ("STREAMS.PS2", 3 * USER_L), (E.ELF_NAME, len(elf)),
             ("MODULES/A.IRX", 2 * USER_L)]
    content = {n: (taz if n == "TAZ.PS2" else elf if n == E.ELF_NAME
                   else wav(n.encode(), s)) for n, s in sizes}
    lba, placed = 24, {}
    for n, s in sizes:
        placed[n] = (lba, s)
        lba += -(-s // USER_L)
    total = lba + 9

    rootdir = bytearray()
    rootdir += mkrec(b"\x00", root_lba, USER_L, True)
    rootdir += mkrec(b"\x01", root_lba, USER_L, True)
    rootdir += mkrec(b"MODULES", sub_lba, USER_L, True)
    for n, _s in sizes[:4]:
        rootdir += mkrec(n, *placed[n])
    subdir = bytearray()
    subdir += mkrec(b"\x00", sub_lba, USER_L, True)
    subdir += mkrec(b"\x01", root_lba, USER_L, True)
    subdir += mkrec("A.IRX", *placed["MODULES/A.IRX"])

    pvd = bytearray(USER_L)
    pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
    pvd[40:72] = b"TAZBUILD".ljust(32)
    struct.pack_into("<I", pvd, 80, total)
    struct.pack_into(">I", pvd, 84, total)
    struct.pack_into("<H", pvd, 128, USER_L)
    struct.pack_into(">H", pvd, 130, USER_L)
    struct.pack_into("<I", pvd, 132, 10)
    struct.pack_into(">I", pvd, 136, 10)
    struct.pack_into("<I", pvd, 140, ptl)
    struct.pack_into(">I", pvd, 148, ptl)
    pvd[156:156 + 34] = mkrec(b"\x00", root_lba, USER_L, True).ljust(34, b"\0")
    term = bytearray(USER_L)
    term[0], term[1:6], term[6] = 255, b"CD001", 1
    ptbl = bytearray(USER_L)
    ptbl[0:8] = bytes((1, 0)) + struct.pack("<I", root_lba) + bytes((1, 0))

    logical = {PVD_L: bytes(pvd), PVD_L + 1: bytes(term),
               root_lba: bytes(rootdir).ljust(USER_L, b"\x00"),
               sub_lba: bytes(subdir).ljust(USER_L, b"\x00"),
               ptl: bytes(ptbl)}
    for n, (at, s) in placed.items():
        body = content[n]
        for i in range(-(-s // USER_L)):
            logical[at + i] = body[i * USER_L:(i + 1) * USER_L] \
                .ljust(USER_L, b"\x00")

    img = bytearray()
    for i in range(total):
        sec = bytearray(RAW_L)
        sec[0:12] = b"\x00" + b"\xff" * 10 + b"\x00"
        sec[15] = 2
        sec[16:20] = sec[20:24] = bytes((0, 0, 0x08, 0))
        sec[OFF_L:OFF_L + USER_L] = logical.get(i, bytes(USER_L))
        img += ISO.sector_seal(bytes(sec), lba=i)
    return bytes(img), placed, content, total


def got_sz(path, name):
    d = ISO.Disc(path)
    hit = {n: s for n, _l, s in ISO.walk(d)[0]}
    d.close()
    return hit[name]


def sealed_and_addressed(path):
    raw = open(path, "rb").read()
    n = len(raw) // RAW_L
    return all(ISO.sector_sealed(raw[i * RAW_L:(i + 1) * RAW_L])[0]
               and raw[i * RAW_L + 12:i * RAW_L + 15] == ISO.lba_to_msf(i)
               for i in range(n)), n


def wavs_in(blob):
    """{name: bytes} of every asset in a package, tag table excluded."""
    return {nm: blob[o:o + z] for k, z, o, nm in ISO.pak_entries(blob)
            if k not in (ISO.TAG_KEY, ISO.POOL_KEY)}


# ------------------------------------------------------------------- check
def cmd_check(args=None):
    tmp = tempfile.mkdtemp(prefix="tazbuild")
    packages = make_packages()
    taz = make_archive(packages)
    img, placed, content, total = make_disc(taz)
    src = os.path.join(tmp, "src.bin")
    open(src, "wb").write(img)

    print("\n  every verb can actually be run\n")
    # The same check `taz_iso.check` grew after `archive` crashed on Caleb's
    # machine with `'Namespace' object has no attribute 'out'`, and one step
    # further: these verbs hand `args` to `map_from`, so reading only the
    # verb's own body would miss every option the map comes from. Any
    # module-level function a verb calls with `args` is followed.
    import argparse
    import ast as _ast
    import inspect as _insp
    import textwrap as _tw

    def _reads(fn, seen=None):
        seen = seen if seen is not None else set()
        if fn.__name__ in seen:
            return set()
        seen.add(fn.__name__)
        tree = _ast.parse(_tw.dedent(_insp.getsource(fn)))
        want = {n.attr for n in _ast.walk(tree)
                if isinstance(n, _ast.Attribute)
                and isinstance(n.value, _ast.Name) and n.value.id == "args"}
        for n in _ast.walk(tree):
            if (isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name)
                    and any(isinstance(a, _ast.Name) and a.id == "args"
                            for a in n.args)):
                nxt = getattr(B, n.func.id, None)
                if callable(nxt) and getattr(nxt, "__module__", "") == B.__name__:
                    want |= _reads(nxt, seen)
        return want

    ap = B._build_parser()
    subs = [a for a in ap._actions
            if isinstance(a, argparse._SubParsersAction)][0]
    top = {a.dest for a in ap._actions} - {"help"}
    missing = []
    for verb, sp in subs.choices.items():
        fn = sp.get_default("fn")
        have = (top | {a.dest for a in sp._actions}) - {"help"}
        missing += [(verb, m) for m in sorted(_reads(fn) - have - {"fn"})]
    check("all three verbs declare every option their own code reads, "
          "including the ones map_from reads on their behalf",
          not missing, ", ".join(f"{v} is missing {m}" for v, m in missing)
          or " ".join(sorted(subs.choices)))

    print("\n  the fixture, which has to be a real disc before it can prove "
          "anything\n")
    disc = ISO.Disc(src)
    path, lba, size, arc = B.archive_of(disc)
    check("it walks as a filesystem and TAZ.PS2 is on it",
          path == "TAZ.PS2" and (lba, size) == placed["TAZ.PS2"],
          f"lba {lba}, {size:,} bytes, {size // USER_L:,} sectors")
    check(f"its archive parses: {len(arc.packages)} packages, a pool, a "
          f"directory and a trailer",
          len(arc.packages) == len(packages)
          and arc.total_sectors == size // USER_L,
          f"pool at {arc.pool_s}, directory at {arc.dir_s}, "
          f"{arc.total_sectors:,} sectors")
    check("every name in it re-hashes to its own key, as the real one's does",
          all(ISO.name_crc(nm, TBL) == k for k, _s, _z, nm in arc.packages))
    stock = arc.names()
    check("...and every package's bytes are exactly what was put in",
          all(disc.read(lba + s, z) == packages[nm]
              for nm, (s, z) in stock.items()),
          f"{len(stock)} packages, {sum(z for _s, z in stock.values()):,} "
          f"bytes")
    check("Archive.from_disc and Archive(fixture blob) agree, so reading the "
          "metadata off a disc is the same act as reading it from the file "
          "`taz_iso.py archive` writes",
          A.Archive(taz[:USER_L]
                    + taz[arc.pool_s * USER_L:arc.pool_s * USER_L + arc.poolsz]
                    + taz[arc.dir_s * USER_L:arc.dir_s * USER_L + arc.dirsz]
                    ).names() == stock)

    print("\n  VANILLA -- the patch that must change nothing\n")
    same = os.path.join(tmp, "vanilla.bin")
    # `textures=False`, and the reason is the same one `_textures_wanted`
    # encodes for the CLI: this is not a build, it is THE ACCEPTANCE TEST,
    # and "a patch that changes nothing produces the input's own sha256" is
    # the standard every session since 18 has recorded. Shipping custom art
    # under it would make that sentence quietly false.
    pat0, rep0 = B.patch_image(disc, same, dict(B.VANILLA), textures=False)
    check("a map granting every level its own costume produces no edits and "
          "no builds", not pat0.edits and not pat0.synth,
          f"{len(pat0.edits)} edits, {len(pat0.synth)} to build")
    check("...so the archive re-lays to the same size", pat0.grew == 0,
          f"{pat0.total:,} sectors")
    check("...and the output image is BYTE-IDENTICAL to the input. Every "
          "layer is exercised; nothing is skipped; the answer is the disc it "
          "started from", open(same, "rb").read() == img,
          f"{rep0['total']:,} sectors, {rep0['copied']:,} copied, "
          f"{rep0['sealed']:,} re-sealed")

    print("\n  a DERANGEMENT -- eleven levels, five languages, 55 voices\n")
    cmap = B.derange()
    wears = [lv for lv, c in cmap.items() if c == V.REINDEER][0]
    out = os.path.join(tmp, "voices.bin")
    pat, rep = B.patch_image(disc, out, cmap)
    nc = len(V.NO_COSSIE_LEVELS) * len(LANGS)
    check("45 directory edits and 5 banks to build -- 50 of the 55 slots, and "
          "the other 5 are the zoo, which has no cossie slot to fill",
          len(pat.edits) + len(pat.synth) == 55 - nc and len(pat.synth) == 5,
          f"{len(pat.edits)} + {len(pat.synth)} + {nc} in the zoo's SFX bank; "
          f"{ISO.LEVEL_PACKAGE[wears]} wears the reindeer")
    wears_rapper = [lv for lv, c in cmap.items() if c == 0x6][0]
    check("five banks are BUILT -- the bells, in five languages -- and they "
          "are the only NEW package data",
          len(pat.synth) == len(LANGS) and len(pat.built) == len(LANGS)
          and not (set(pat.built) & set(pat.grown)),
          f"{sum(len(b) for b in pat.built.values()):,} bytes, "
          f"{len(pat.built)} distinct -- this fixture gives every language a "
          f"DIFFERENT bells wav on purpose, where the real disc's five are "
          f"byte-identical and share one extent")
    dest = V.sfx_bank(wears_rapper, "_uk")
    zoo = {V.sfx_bank(3, L) for L in LANGS}
    check("...and SIX level SFX banks are GROWN -- one for the DJ cue (0f) "
          "and the zoo's five, one per language, because level 3 asks for no "
          "cossie package at all (0i)",
          set(pat.grown) == {dest} | zoo,
          f"{dest.decode()} +{len(pat.grown[dest]) - len(packages[dest]):,}, "
          f"and {len(zoo)} of {ISO.LEVEL_PACKAGE[3]}'s for "
          f"{ISO.COSTUME_NAME[cmap[3]]}")
    check("...and the archive grows by exactly the new bank plus the grown "
          "one's delta, and by nothing else",
          pat.grew * USER_L
          == sum(len(b) for b in pat.built.values())
          + sum(len(b) - len(packages[nm]) for nm, b in pat.grown.items()),
          f"{pat.grew} sectors = "
          f"{sum(len(b) for b in pat.built.values()) // USER_L} of bells + "
          f"{sum(len(b) - len(packages[nm]) for nm, b in pat.grown.items()) // USER_L}"
          f" of DJ cue")
    check("the only extents a derangement orphans are the five belonging to "
          "the costume the ZOO was granted -- its own level repointed away, "
          "and the zoo took its assets by merge rather than by pointing at "
          "them", len(pat.orphans) == len(LANGS),
          f"{len(pat.orphans)} orphan(s), "
          f"{ISO.COSTUME_NAME[cmap[3]]}'s own banks")
    check("the image grew by exactly that and no more",
          rep["total"] == total + pat.grew,
          f"{total:,} -> {rep['total']:,} sectors")

    got = {n: (at, s) for n, at, s in ISO.walk(ISO.Disc(out))[0]}
    check("SYSTEM.CNF sits before TAZ.PS2 and did not move",
          got["SYSTEM.CNF"] == placed["SYSTEM.CNF"], str(got["SYSTEM.CNF"]))
    check("...and every file AFTER it moved by the growth, including the one "
          "in the subdirectory",
          all(got[n][0] == placed[n][0] + pat.grew
              for n in ("STREAMS.PS2", "MODULES/A.IRX")),
          ", ".join(f"{n} {placed[n][0]}->{got[n][0]}"
                    for n in ("STREAMS.PS2", "MODULES/A.IRX")))
    ok, n = sealed_and_addressed(out)
    check("every sector of the patched image is legally sealed AND correctly "
          "addressed", ok, f"{n:,} sectors")

    print("\n  and the voices themselves, resolved out of the PATCHED disc\n")
    rows, bad = B.verify_image(disc, out, cmap)
    voice_rows = [r for r in rows if str(r[1]).endswith(" voice")]
    sfx_rows = [r for r in rows if " sfx " in str(r[1])]
    model_rows = [r for r in rows if str(r[1]).endswith(" model")]
    # `bank_rows` is defined by SUBTRACTION, so every new kind of row has to
    # be named here or it silently becomes a cossie slot and the count that
    # guards all 55 of them stops meaning anything.
    proj_rows = [r for r in rows if str(r[1]).endswith(" projectile")]
    tex_rows = [r for r in rows if str(r[1]).endswith(" textures")]
    bank_rows = [r for r in rows if r not in voice_rows and r not in sfx_rows
                 and r not in model_rows and r not in proj_rows
                 and r not in tex_rows]
    check("all 50 cossie slots resolve, and every one carries the granted "
          "costume's own assets BYTE FOR BYTE",
          not bad and len(bank_rows) == 55 - nc,
          f"{sum(1 for r in bank_rows if r[2] == 'ok')} repointed, "
          f"{sum(1 for r in bank_rows if r[2] == 'merged')} merged, "
          f"{sum(1 for r in bank_rows if r[2] == 'built')} built, "
          f"{sum(1 for r in bank_rows if r[2] == 'quiet')} left quiet")
    check("...and for all eleven levels THE NAME THE GAME WILL ASK FOR IS IN "
          "THE PACKAGE THE GAME WILL LOAD -- the only check that tests 4.1 "
          "and 4.3a together, both halves read out of the OUTPUT image",
          len(voice_rows) == 11 and all(r[2] == "ok" for r in voice_rows),
          ", ".join(f"{r[1].split()[0]}:{r[3].split(',')[0]}"
                    for r in voice_rows[:3]) + " ...")
    check("all eleven LEVEL packages report dressed, so each level carries "
          "the actor and textures of the costume it grants -- section 4.2 "
          "step 1",
          len(model_rows) == 11 and all(r[2] == "dressed" for r in model_rows),
          ", ".join(f"{r[1].split()[0]}:{r[2]}" for r in model_rows[:3])
          + " ...")
    # INDY'S PROJECTILE -- BOTH halves, read out of the OUTPUT image. The
    # asset arriving is the model rows above; this is the word that makes the
    # game ask for it. Section 0l is the reason they are separate rows: an
    # asset arriving byte-identically proves nothing about whether the game
    # will ever instantiate it, and three sessions were spent learning that.
    check("indy's flying hat is BOTH in the destination package and pointed "
          "at by that level's specials word -- the asset and the thing that "
          "instantiates it, checked apart",
          len(proj_rows) == 1 and proj_rows[0][2] == "ok",
          f"{proj_rows[0][1]}: {proj_rows[0][3]}" if proj_rows
          else "no projectile row at all")
    # THE CUSTOM TEXTURES. The fixture's restex.ps2 has a 256x256 slot on
    # purpose, so this row asks whether the art actually shipped in
    # tools/textures/ fits the slot it is shipped into -- a question no
    # hermetic fixture could ask. An empty folder is a LOUD SKIP, not a pass.
    if not TX.sources():
        print("    ..  nothing in tools/textures/, so the custom-texture "
              "rows did not run")
    else:
        check("every custom texture is in the package the game will LOAD, and "
              "every other asset in that package is byte-identical -- the "
              "second half is the one sections 0e and 0j are about",
              bool(tex_rows) and all(r[2] == "ok" for r in tex_rows),
              "; ".join(f"{r[1]}: {r[3]}" for r in tex_rows[:2])
              or "no texture rows at all")
    # THE COUPLING. `parts` names the ACTORS and the actors live in the level
    # package, so the 33 words and the eleven packages are one change made in
    # two files. Either half alone asks a level for actors it does not hold,
    # which is WORSE than shipping neither -- so this asserts they move
    # together and, below, that `--no-models` moves neither.
    def _elf_of(path):
        d = ISO.Disc(path)
        n, l, s = [x for x in ISO.walk(d)[0]
                   if x[0].split("/")[-1] == E.ELF_NAME][0]
        blob = d.read(l, s)
        d.close()
        return E.Elf(blob)

    outelf = _elf_of(out)
    # THE STUB TABLE IS READ FROM THE STOCK EXECUTABLE, not the patched one.
    # `stubs` works by "every level grants its own costume", which is true of
    # the disc going in and false of the disc coming out -- so asking the
    # OUTPUT what each costume's stub is gives the derangement applied twice.
    stock_parts = E.stubs(_elf_of(src), "parts")
    rowsm = pat.model_elf or {}
    check("all 33 grant/parts/anim words were rewritten in the OUTPUT's "
          "executable, which is what makes a moved model visible -- without "
          "them the level is asked for the actors it no longer holds",
          sorted(rowsm) == ["anim", "grant", "parts"]
          and sum(len(v) for v in rowsm.values()) == 33
          and all(outelf.u32(E.slot(lv, "parts")) == stock_parts[cmap[lv]]
                  for lv in V.SHUFFLE_LEVELS),
          "read back out of the patched image, not out of the planner")
    nm_out = os.path.join(tmp, "nomodels.bin")
    pat_nm, _rep_nm = B.patch_image(src, nm_out, cmap, models=False)
    nm_elf = _elf_of(nm_out)
    stock_elf = _elf_of(src)
    check("...and `--no-models` writes NEITHER half: no package re-dressed "
          "and all 33 words left alone, so it rebuilds exactly the disc "
          "session 20 confirmed in play",
          pat_nm.models == {} and pat_nm.model_elf is None
          and all(nm_elf.u32(E.slot(lv, t)) == stock_elf.u32(E.slot(lv, t))
                  for lv in V.SHUFFLE_LEVELS for t in E.MODEL_TABLES),
          f"TAZ.PS2 {pat_nm.grew:+,} sectors against {pat.grew:+,} with the "
          f"models in")
    check("...and it still rewrites the ELEVEN VOICE words, because 4.1 and "
          "4.2 are independent -- which is the whole reason the voice slice "
          "could ship a session before the models",
          sum(1 for r in pat_nm.elf[1] if r[2] != r[3]) == 11
          and any(nm_elf.u32(E.slot(lv, "voice"))
                  != stock_elf.u32(E.slot(lv, "voice"))
                  for lv in V.SHUFFLE_LEVELS))
    check("...and each level's OWN sprite-bank texture survived the swap, "
          "which is the half section 0j is about and the half a prefix move "
          "would have broken",
          all("all " in r[3] and " of the level's own kept" in r[3]
              for r in model_rows),
          model_rows[0][3] if model_rows else "")
    check("the executable's eleven voice words were rewritten, and it did NOT "
          "change size, so patching it shifts nothing",
          pat.elf is not None
          and sum(1 for r in pat.elf[1] if r[2] != r[3]) == 11
          and got_sz(out, E.ELF_NAME) == got_sz(src, E.ELF_NAME),
          f"{E.ELF_NAME}, {got_sz(out, E.ELF_NAME):,} bytes both sides")

    outdisc = ISO.Disc(out)
    _p2, lb2, _s2, arc2 = B.archive_of(outdisc)
    new = arc2.names()
    check("the zoo gains NO cossie bank -- the name session 19 created was "
          "dead weight, because the switch at 0x004B2C90 never sets the gate "
          "for level 3 and the load at 0x002BF884 is skipped",
          not any(V.cossie(3, L) in new for L in LANGS))
    zwav = wavs_in(outdisc.read(lb2 + new[V.sfx_bank(3, "_uk")][0],
                                new[V.sfx_bank(3, "_uk")][1]))
    zdonor = wavs_in(packages[V.cossie(V.HOME_LEVEL[cmap[3]], "_uk")])
    zown = wavs_in(packages[V.sfx_bank(3, "_uk")])
    check("...and instead the granted costume's whole voice is merged into "
          "zoohubsound_<lang>, which level 3 DOES load, byte for byte",
          all(zwav.get(n) == d for n, d in zdonor.items())
          and all(zwav.get(n) == d for n, d in zown.items()),
          f"{ISO.COSTUME_NAME[cmap[3]]}: "
          + ", ".join(sorted(n.decode() for n in zdonor))
          + f" beside the zoo's own {len(zown)}")
    bells_pkg = outdisc.read(lb2 + new[V.cossie(wears, "_uk")][0],
                             new[V.cossie(wears, "_uk")][1])
    donor_bells = wavs_in(packages[V.sound_bank(3, "_uk")])[BELLS]
    check("the level that wears the reindeer got a BUILT bank, and the wav "
          "inside it is byte-identical to the one in zoohub's SFX bank",
          wavs_in(bells_pkg) == {BELLS: donor_bells},
          f"{len(bells_pkg):,} bytes, {len(donor_bells):,} of bells")
    print("\n  THE DJ SOUNDS -- section 0f, out of the patched disc\n")
    rap = outdisc.read(lb2 + new[V.cossie(wears_rapper, "_uk")][0],
                       new[V.cossie(wears_rapper, "_uk")][1])
    donor = packages[V.cossie(V.HOME_LEVEL[0x6], "_uk")]
    check("the level that wears the rapper gets the donor's cossie bank as a "
          "PLAIN REPOINT, like every other costume -- the merge MAX_COSSIE "
          "refused is not the route any more",
          rap == donor,
          f"{len(rap):,} bytes, the donor's own package exactly -- and note "
          f"the donor's NAME has itself been repointed elsewhere, which is "
          f"the whole reason a name and an extent are different things")
    grew_blob = outdisc.read(lb2 + new[dest][0], new[dest][1])
    own = wavs_in(packages[dest])
    cue = wavs_in(packages[V.VOICE_EXTRAS[0x6][0]])[b"hiphoptaz.wav"]
    check("...and the DJ cue travelled instead, into the destination LEVEL's "
          "own SFX bank, byte-identical to the copy in the rapper's home "
          "level's bank",
          wavs_in(grew_blob).get(b"hiphoptaz.wav") == cue,
          f"{len(cue):,} bytes of hiphoptaz.wav now resident on "
          f"{ISO.LEVEL_PACKAGE[wears_rapper]}")
    check("...and that level kept EVERY ONE of its own sound effects, byte "
          "for byte. This is the half section 0e was not tested for, and a "
          "level that loses its own sounds is what it cost to learn",
          all(wavs_in(grew_blob).get(n) == d for n, d in own.items())
          and set(wavs_in(grew_blob)) == set(own) | {b"hiphoptaz.wav"},
          ", ".join(f"{n.decode()} {len(d):,}" for n, d in sorted(own.items())))
    untouched_sfx = {V.sfx_bank(lv, L) for lv in V.SHUFFLE_LEVELS
                     for L in LANGS} - set(pat.grown)
    check("...and every SFX bank the plan did not name is untouched, so "
          "growing six did not disturb the rest",
          all(outdisc.read(lb2 + new[nm][0], new[nm][1]) == packages[nm]
              for nm in untouched_sfx),
          f"{len(untouched_sfx)} banks byte-identical")
    # ELEVEN rows, not six. Session 21 added the third merge -- a costume's
    # OWN sound effects out of its home level's SFX bank -- so every moved
    # costume names its destination's bank, not just the two that reach into
    # one for a VOICE. The fixture's synthetic banks carry none of the real
    # wav names, so most of those merges correctly find nothing to move; what
    # is asserted here is that every row the planner named comes back either
    # grown or accounted for, and none of them broken.
    check("...and verify_image says so for every bank the plan named, from "
          "the OUTPUT, having been told only what the map is",
          sfx_rows and all(r[2] == "grown" for r in sfx_rows)
          and {r[1].rsplit(" ", 1)[-1] for r in sfx_rows}
          >= {n.decode("latin-1") for n in pat.grown},
          "; ".join(f"{r[1].split()[0]} {r[2]}" for r in sfx_rows))
    check("THE DJ CUE NEEDS NO ELF WORD. Measured session 20 out of "
          "SLUS_202.36: the rapper's stub calls 0x002BED20(name, 255, obj=0, "
          "flags=0), which LOOKS THE NAME UP AND PLAYS IT and returns -1 when "
          "it is absent -- and the result is discarded. So residency is the "
          "whole fix, and a missing cue costs the cue and nothing else",
          E.stub_names(E.Elf(E.elf_on_disc(disc)[1]), E.stubs(
              E.Elf(E.elf_on_disc(disc)[1]))[0x6],
              E.stub_bounds(E.stubs(E.Elf(E.elf_on_disc(disc)[1])))[
                  E.stubs(E.Elf(E.elf_on_disc(disc)[1]))[0x6]]),
          "the rapper is the one stub of eleven that names a wav its own "
          "cossie bank does not carry")
    check("...and it is a valid SAMP package, not just bytes at an offset",
          ISO.pak_entries(bells_pkg)
          and bells_pkg[ISO.pak_pool(bells_pkg):
                        ISO.pak_pool(bells_pkg) + 4] == b"SAMP")

    # Every package the patch did not BUILD or GROW has to come back byte for
    # byte. This used to be stated as "sectors 1..pool are identical", which
    # was true only while nothing inside the archive ever changed size. A
    # grown bank moves every package after it, so the claim is now made about
    # the PACKAGES rather than about the sectors -- which is what it always
    # meant.
    # Read by the LABEL's placement, not by the name: 50 of the names have
    # been repointed at somebody else's extent, so `new[nm]` is a different
    # package by design. `places` is where each package's DATA went.
    place = {lb: (sec, sz) for lb, sec, sz in pat.places}
    untouched = [nm for nm in packages
                 if nm not in pat.grown and nm not in pat.models
                 and nm not in pat.textures]
    check("every package the patch did not build, grow, re-dress or re-skin "
          "BYTE FOR BYTE, wherever the re-lay put it",
          all(outdisc.read(lb2 + place[nm][0], place[nm][1]) == packages[nm]
              for nm in untouched),
          f"{len(untouched)} of {len(packages)} packages, "
          f"{sum(len(packages[nm]) for nm in untouched):,} bytes")
    moved_in_archive = [nm for nm in untouched
                        if place[nm][0] != arc.names()[nm][0]]
    check("...and a lot of them MOVED inside the archive to make room, which "
          "is the first time that has happened and is what 4.2 will do at "
          "eleven times the scale",
          moved_in_archive,
          f"{len(moved_in_archive)} packages shifted, "
          f"{len(untouched) - len(moved_in_archive)} stayed put")
    check("every name in the patched archive points inside the file",
          all(0 < s and s + -(-z // USER_L) <= arc2.total_sectors
              for s, z in new.values()),
          f"{len(new)} names, {arc2.total_sectors:,} sectors")
    check("...and no name is in the directory twice",
          len({k for k, _s, _z, _n in arc2.entries})
          == len(arc2.entries), f"{len(arc2.entries)} entries")

    print("\n  completely_random, where the sharing is real and free\n")
    allsurf = {lv: 0x5 for lv in V.SHUFFLE_LEVELS}
    out2 = os.path.join(tmp, "surfer.bin")
    pat2, rep2 = B.patch_image(disc, out2, allsurf)
    check("eleven levels granted the same costume need nothing BUILT, and "
          "grow only the zoo's five banks -- it has no cossie slot whoever "
          "it is granted",
          not pat2.synth and set(pat2.grown) == {V.sfx_bank(3, L)
                                                 for L in LANGS},
          f"{len(pat2.edits)} edits, {pat2.grew} sectors, "
          f"{len(pat2.grown)} banks grown")
    rows2, bad2 = B.verify_image(disc, out2, allsurf)
    check("every one of the eleven levels resolves to the surfer's own bytes",
          not bad2, f"{len(rows2)} slots")
    _p3, lb3, _s3, arc3 = B.archive_of(ISO.Disc(out2))
    n3 = arc3.names()
    shared = [lv for lv in V.SHUFFLE_LEVELS if lv not in V.NO_COSSIE_LEVELS]
    check("...by pointing TEN names at ONE extent per language, which is the "
          "sharing `verify` had to learn to tell from an overlap -- and the "
          "eleventh has no name to point, which is the zoo",
          len({n3[V.cossie(lv, "_uk")] for lv in shared}) == 1
          and V.cossie(3, "_uk") not in n3,
          str(n3[V.cossie(shared[0], "_uk")]))
    check("the voices no level points at any more are REPORTED rather than "
          "reclaimed", len(pat2.orphans) == 45,
          f"{len(pat2.orphans)} extents, "
          f"{sum(z for _l, z in pat2.orphans):,} bytes of dead weight")

    print("\n  the bells in a language nobody has read\n")
    odd = make_packages(it_spelling=b"campanelli.wav")
    odd_disc, _pl, _c, _t = make_disc(make_archive(odd))
    od = ISO.Bytes(odd_disc)
    out3 = os.path.join(tmp, "italian.bin")
    pat3, _r3 = B.patch_image(od, out3, cmap)
    check("an Italian bank that spells the wav differently does NOT silence "
          "the costume: it falls back to the English bells",
          len([e for e in pat3.synth if e[4] is None]) == 5
          and any("fell back" in n for n in pat3.notes),
          [n for n in pat3.notes if "fell back" in n][0][:88]
          if any("fell back" in n for n in pat3.notes) else "no note")
    check("...and it SAYS SO, once, naming the language -- a silent fallback "
          "and a successful build look identical from outside",
          sum(1 for n in pat3.notes if "fell back" in n) == 1)
    check("...and the fallen-back bank shares an extent with the English one "
          "rather than being written twice",
          len(pat3.built) == 4,
          f"{len(pat3.built)} distinct banks of bells for 5 languages "
          f"(Italian shares English's), "
          f"{sum(len(b) for b in pat3.built.values()):,} bytes")
    _p4, lb4, _s4, arc4 = B.archive_of(ISO.Disc(out3))
    n4 = arc4.names()
    check("...and on the disc, Italian and English resolve to the same extent",
          n4[V.cossie(wears, "_it")] == n4[V.cossie(wears, "_uk")],
          str(n4[V.cossie(wears, "_uk")]))

    print("\n  a size class, refused rather than shipped\n")
    big = make_packages(extra_size=V.MAX_SFX)
    bd = ISO.Bytes(make_disc(make_archive(big))[0])
    out6 = os.path.join(tmp, "toobig.bin")
    pat6, _r6 = B.patch_image(bd, out6, cmap)
    over = [n for n in pat6.notes if "largest sound package" in n]
    check("a level SFX bank that growing would push past MAX_SFX is NOT "
          "shipped -- the bank is left alone and it says why, by name",
          len(over) >= 1 and dest not in pat6.grown,
          over[0][:110] if over else "it shipped one")
    _p7, lb7, _s7, arc7 = B.archive_of(ISO.Disc(out6))
    n7 = arc7.names()
    check("...so the destination level keeps its own SFX bank exactly as it "
          "was, which is what an unpatched disc gives it",
          ISO.Disc(out6).read(lb7 + n7[dest][0], n7[dest][1]) == big[dest],
          f"{n7[dest][1]:,} bytes, unchanged")
    _r8, bad8 = B.verify_image(bd, out6, cmap)
    check("...and every voice still resolves, so a refused cue costs the CUE "
          "and not the costume: the two ordinary lines are a plain repoint "
          "and are untouched by any of this",
          not bad8
          and [r[2] for r in _r8
               if str(r[1]).endswith(dest.decode())] == ["not resident"],
          f"{len(_r8)} slots; the DJ bank says "
          f"{[r[3] for r in _r8 if str(r[1]).endswith(dest.decode())]}")

    print("\n  what it refuses\n")
    none_at_all = make_packages(bells_langs=())
    nd = ISO.Bytes(make_disc(make_archive(none_at_all))[0])
    refused = ""
    try:
        B.patch_image(nd, os.path.join(tmp, "no.bin"), cmap)
    except ValueError as exc:
        refused = str(exc)
    check("with the bells in NO language there is nothing to fall back to, "
          "and it writes no image at all",
          "ANY language" in refused and "nothing behind it" in refused,
          refused.split(":")[0] if refused else "it wrote one")

    refused2 = ""
    try:
        B.plan(arc, {3: 0x5}, {})
    except ValueError as exc:
        refused2 = str(exc)
    check("a costume map missing levels is refused here too, not just in the "
          "voice planner", "missing level" in refused2, refused2[:60])

    refused3 = ""
    try:
        B.plan(arc, {**cmap, 9: 0x4}, {})
    except ValueError as exc:
        refused3 = str(exc)
    check("a cut costume with no home level is refused by name",
          "no home" in refused3, refused3[:60])

    print("\n  MUTATIONS -- each one boots, mounts, and is wrong\n")
    #
    # 1. THE DIRECTORY EDIT THAT NEVER HAPPENED. One entry left pointing at
    #    the extent it had before the patch. The archive parses, the package
    #    at that extent is a real voice bank, the game loads it and a costume
    #    speaks in somebody else's voice. Nothing but comparing bytes catches
    #    this, which is why `verify_image` reads the donor rather than
    #    trusting the plan.
    victim = V.cossie(9, "_uk")
    bent = bytearray(pat.dir)
    key = ISO.name_crc(victim, TBL)
    at = [i for i in range(len(bent) // 0x20)
          if ISO._u32le(bent, i * 0x20 + 4) == key][0] * 0x20
    struct.pack_into("<I", bent, at, stock[victim][0])
    struct.pack_into("<I", bent, at + 8, stock[victim][1])
    pat.dir = bytes(bent)
    out4 = os.path.join(tmp, "stale.bin")
    binary = E.Elf(E.elf_on_disc(disc)[1])
    E.apply_voices(binary, cmap)
    P.write_image(disc, out4, {path: pat.sectors(),
                               E.ELF_NAME: binary.bytes()})
    _r5, bad5 = B.verify_image(disc, out4, cmap)
    check("MUTATION: one entry left pointing at its OLD extent is caught -- "
          "the level speaks in its own voice and the image is otherwise "
          "perfect",
          [b for b in bad5 if not b.endswith(" voice")] == ["deptstr_uk <- ninja"],
          f"{bad5}")
    ok5, _n5 = sealed_and_addressed(out4)
    check("...and that image is a legally sealed, correctly addressed, "
          "mountable disc, which is the whole problem with this class of bug",
          ok5)

    # 2. A COPY RUN OFF BY ONE. Every package resolves to its neighbour --
    #    same length class, real tag block, real names, all wrong.
    pat.dir = arc2.dir                       # put the good directory back
    good = pat.sectors()
    slid = P.Sectors(good.nbytes,
                     runs=[(d, c, s + 1 if c > 2 else s)
                           for d, c, s in good.runs],
                     data=good.data)
    out5 = os.path.join(tmp, "slid.bin")
    P.write_image(disc, out5, {path: slid, E.ELF_NAME: binary.bytes()})
    _r6, bad6 = B.verify_image(disc, out5, cmap)
    check("MUTATION: the stock copy run slid by ONE sector puts every "
          "package one sector off, and the voice check catches it",
          len(bad6) >= 40, f"{len(bad6)} slots wrong")

    # 3. THE 0e FAILURE, REPRODUCED. A grown SFX bank that carries the DJ cue
    #    and has quietly lost one of the LEVEL'S OWN sounds. Everything a
    #    check that only asked "is the cue there?" would look at is perfect:
    #    the cue is byte-identical, the package parses, the archive is sound,
    #    the disc mounts. This is the shape of what happened to Looney Lagoon,
    #    and it is the reason `verify_image` asks the second question.
    victim_own = sorted(own)[0]
    pat.blobs = dict(pat.blobs)
    pat.blobs[dest] = samp([(nm, d) for nm, d in
                            sorted(wavs_in(pat.grown[dest]).items())
                            if nm != victim_own]) \
        .ljust(len(pat.grown[dest]), b"\x00")
    out7 = os.path.join(tmp, "lostsfx.bin")
    P.write_image(disc, out7, {path: pat.sectors(),
                               E.ELF_NAME: binary.bytes()})
    r7, bad7 = B.verify_image(disc, out7, cmap)
    lost = [r for r in r7 if str(r[1]).endswith(dest.decode())]
    check("MUTATION: a grown SFX bank that carries the DJ cue and has LOST "
          "one of the level's own sounds is caught -- the cue alone would "
          "have passed, and that is precisely what section 0e cost",
          [r[2] for r in lost] == ["LOST ITS OWN"]
          and victim_own.decode() in lost[0][3]
          and wavs_in(ISO.Disc(out7).read(
              lb2 + pat.places[[i for i, (lb, _s, _z)
                                in enumerate(pat.places)
                                if lb == dest][0]][1],
              len(pat.blobs[dest]))).get(b"hiphoptaz.wav") == cue,
          f"{lost[0][2]}: {lost[0][3]}" if lost else "no sfx row")
    ok7, _n7 = sealed_and_addressed(out7)
    check("...and that image too is a legally sealed, correctly addressed, "
          "mountable disc", ok7)

    # 4. THE SAME FAILURE ONE LAYER UP -- SECTION 0j's SHAPE. A level package
    #    whose granted costume arrived perfectly and which has quietly lost
    #    one of its OWN costume\ textures: the one its sprite bank references.
    #    Everything a check that only asked "did the costume arrive?" would
    #    look at is perfect. This is exactly what moving the `costume\` prefix
    #    wholesale would have done to eight of the eleven levels, and it is
    #    why `verify_image` asks the second question about models too.
    victim_lvl = 6
    victim_pkg = (ISO.LEVEL_PACKAGE[victim_lvl] + ".ps2").encode("latin-1")
    victim_tex = (PFX + ISO.LEVEL_PACKAGE[victim_lvl].encode()
                  + b"pickup.bmp")
    pat.blobs = dict(pat.blobs)
    kept = [(nm, b, e) for nm, b, e in ISO_members(pat.models[victim_pkg])
            if nm != victim_tex]
    pat.blobs[victim_pkg] = _relevel(kept, pat.models[victim_pkg])
    out8 = os.path.join(tmp, "lostpickup.bin")
    P.write_image(disc, out8, {path: pat.sectors(),
                               E.ELF_NAME: binary.bytes()})
    r8, bad8 = B.verify_image(disc, out8, cmap)
    lostm = [r for r in r8 if r[1] == f"{ISO.LEVEL_PACKAGE[victim_lvl]} model"]
    arrived = {nm for nm, _b, _e in ISO_members(pat.blobs[victim_pkg])}
    check("MUTATION: a level package whose costume arrived perfectly and "
          "which has quietly lost the texture its OWN sprite bank references "
          "is caught -- the costume alone would have passed, and that is the "
          "failure section 0j exists to prevent",
          [r[2] for r in lostm] == ["LOST ITS OWN"]
          and victim_tex.decode() in lostm[0][3]
          and PFX + b"tazrappa.obe" not in arrived  # the costume is all there
          and any(n.startswith(PFX + b"taz") for n in arrived),
          f"{lostm[0][2]}: {lostm[0][3]}" if lostm else "no model row")
    ok8, _n8 = sealed_and_addressed(out8)
    check("...and that image too is a legally sealed, correctly addressed, "
          "mountable disc", ok8)

    # 5. THE HALF THAT IS NOT THE ASSET -- section 0l. A destination whose
    #    specials word is patched and whose package does NOT hold the flying
    #    hat: the ELF asks for an object that is not there, `0x00276B50` bails
    #    and indy has no attack at all. Everything a check that only asked
    #    "was the word written?" would look at is perfect.
    hat_lvl = [lv for lv in ISO.SHUFFLE_LEVELS
               if cmap[lv] == E.HAT_COSTUME and lv != E.HAT_HOME][0]
    hat_pkg = (ISO.LEVEL_PACKAGE[hat_lvl] + ".ps2").encode("latin-1")
    pat.blobs = dict(pat.blobs)
    pat.blobs[hat_pkg] = _relevel(
        [(nm, b, e) for nm, b, e in ISO_members(pat.models[hat_pkg])
         if nm != E.HAT_ASSET], pat.models[hat_pkg])
    # A FRESH executable, patched the way `patch_image` patches one, because
    # the mutations above deliberately write a voice-only ELF and this
    # mutation is about a word none of them writes.
    full = E.Elf(E.elf_on_disc(disc)[1])
    E.apply_voices(full, cmap)
    E.apply_models(full, cmap)
    E.apply_hat(full, cmap)
    out9 = os.path.join(tmp, "nohat.bin")
    P.write_image(disc, out9, {path: pat.sectors(),
                               E.ELF_NAME: full.bytes()})
    r9, bad9 = B.verify_image(disc, out9, cmap)
    nohat = [r for r in r9 if str(r[1]).endswith(" projectile")]
    check("MUTATION: the specials word is written and the flying hat is NOT "
          "in the destination's package -- caught, because the asset and the "
          "thing that instantiates it are checked apart",
          [r[2] for r in nohat] == ["NO OBJECT"] and bad9
          and E.HAT_ASSET.decode() in nohat[0][3],
          f"{nohat[0][2]}: {nohat[0][3]}" if nohat else "no projectile row")

    # 6. THE TEXTURE'S TWO HALVES, one mutation each. Both keep every length
    #    identical, so the archive does not move and the image mounts -- which
    #    is the whole point: these are the failures that look like success.
    if TX.sources():
        rest = b"restex.ps2"
        ents = {nm: (z, o) for _k, z, o, nm in ISO.pak_entries(pat.textures[rest], TBL)}
        for label, victim, want in (
                ("the shipped art did not arrive", b"tazbiglogo.bmp", "WRONG ART"),
                ("an asset nobody asked to change did", b"white.bmp",
                 "LOST ITS OWN")):
            z, o = ents[victim]
            bent = bytearray(pat.textures[rest])
            bent[o + TX.HDR] ^= 0xFF          # one pixel, inside the data
            pat.blobs = dict(pat.blobs)
            pat.blobs[rest] = bytes(bent)
            outx = os.path.join(tmp, "tex_%s.bin" % want.split()[0].lower())
            P.write_image(disc, outx, {path: pat.sectors(),
                                       E.ELF_NAME: full.bytes()})
            rx, bx = B.verify_image(disc, outx, cmap)
            got = [r for r in rx if str(r[1]).endswith(" textures")]
            check("MUTATION: %s -- caught, and the image is still a legally "
                  "sealed, mountable disc" % label,
                  [r[2] for r in got] == [want] and bx
                  and sealed_and_addressed(outx)[0],
                  f"{got[0][2]}: {got[0][3]}" if got else "no texture row")
            pat.blobs[rest] = pat.textures[rest]

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(cmd_check())
