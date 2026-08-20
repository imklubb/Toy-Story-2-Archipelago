#!/usr/bin/env python3
"""taz_dis.py -- a small, honest MIPS reader for ee_dump.bin.

Not a disassembler. It decodes the handful of forms this project keeps
needing and refuses to guess at the rest, because the one time a real
disassembler was trusted here it stopped silently at the first word it
could not decode and reported "no hits" over a range containing fourteen.

In the dump, FILE OFFSET == EE ADDRESS. That is the whole trick.

VERBS
-----
    py -3.13 taz_dis.py refs 0x10C          every lw/sw with that immediate
    py -3.13 taz_dis.py imm 0x1F            every addiu/li of that value
    py -3.13 taz_dis.py calls 0x002C44D8    every jal to that address
    py -3.13 taz_dis.py at 0x0024B7C0 60    decode 60 words from there
    py -3.13 taz_dis.py str NEEDLE          find an ASCII string
"""

import os
import struct
import sys

from taz_paths import ROOT

DUMP = os.path.join(ROOT, "ee_dump.bin")
LO, HI = 0x00100000, 0x00600000          # where the game's code lives

# opcode -> (name, form). form: "i" = rt, imm(rs); "j" = target; "r" = special
LOADSTORE = {
    0x20: "lb", 0x21: "lh", 0x23: "lw", 0x24: "lbu", 0x25: "lhu",
    0x28: "sb", 0x29: "sh", 0x2B: "sw", 0x37: "ld", 0x3F: "sd",
}
IMMED = {0x08: "addi", 0x09: "addiu", 0x0A: "slti", 0x0B: "sltiu",
         0x0C: "andi", 0x0D: "ori", 0x0E: "xori", 0x0F: "lui",
         0x19: "daddiu"}
BRANCH = {0x04: "beq", 0x05: "bne", 0x06: "blez", 0x07: "bgtz",
          0x14: "beql", 0x15: "bnel", 0x16: "blezl", 0x17: "bgtzl"}
SPECIAL = {0x08: "jr", 0x09: "jalr", 0x21: "addu", 0x23: "subu",
           0x25: "or", 0x24: "and", 0x26: "xor", 0x27: "nor",
           0x2A: "slt", 0x2B: "sltu", 0x2D: "daddu", 0x2F: "dsubu"}
# The shift forms take (rd, rt, sa) rather than (rd, rs, rt), so they need
# their own arm. Leaving them out is not harmless: 0x002E57B0 is a CRC-32
# whose whole algorithm is `srl 24` / `sll 8` / `sll 2`, and with those
# printing as "?" it read as an unknowable blob for ten sessions.
SHIFT = {0x00: "sll", 0x02: "srl", 0x03: "sra",
         0x38: "dsll", 0x3A: "dsrl", 0x3B: "dsra",
         0x3C: "dsll32", 0x3E: "dsrl32", 0x3F: "dsra32"}
SHIFTV = {0x04: "sllv", 0x06: "srlv", 0x07: "srav",
          0x14: "dsllv", 0x16: "dsrlv", 0x17: "dsrav"}
REG = ["zero", "at", "v0", "v1", "a0", "a1", "a2", "a3",
       "t0", "t1", "t2", "t3", "t4", "t5", "t6", "t7",
       "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7",
       "t8", "t9", "k0", "k1", "gp", "sp", "fp", "ra"]


def load():
    with open(DUMP, "rb") as f:
        return f.read()


def words(blob, lo=LO, hi=HI):
    """Yield (addr, word) over a range. Address IS the offset."""
    for a in range(lo, min(hi, len(blob)) - 3, 4):
        yield a, struct.unpack_from("<I", blob, a)[0]


def decode(a, w):
    """One instruction, or None where this reader does not commit."""
    op = w >> 26
    rs, rt = (w >> 21) & 31, (w >> 16) & 31
    imm = w & 0xFFFF
    simm = imm - 0x10000 if imm & 0x8000 else imm
    # R5900 128-bit load/store. LQ is opcode 0x1E and SQ is 0x1F -- these
    # were the other way round until session 12, and since the opcode field
    # is only 6 bits the old "0x7F" arm could never run. The visible symptom
    # was every prologue save printing as "lq" and every epilogue restore
    # printing as "?".
    if op == 0x1E:
        return "lq %s, 0x%X(%s)" % (REG[rt], simm, REG[rs])
    if op == 0x1F:
        return "sq %s, 0x%X(%s)" % (REG[rt], simm, REG[rs])
    if op == 0:
        fn = w & 0x3F
        rd, sa = (w >> 11) & 31, (w >> 6) & 31
        if w == 0:
            return "nop"
        if fn == 0x2D and rt == 0:
            return "move %s, %s" % (REG[rd], REG[rs])
        if fn in SHIFT:
            return "%s %s, %s, %d" % (SHIFT[fn], REG[rd], REG[rt], sa)
        if fn in SHIFTV:
            return "%s %s, %s, %s" % (SHIFTV[fn], REG[rd], REG[rt], REG[rs])
        if fn in SPECIAL:
            if fn == 0x08:
                return "jr %s" % REG[rs]
            if fn == 0x09:
                return "jalr %s" % REG[rs]
            return "%s %s, %s, %s" % (SPECIAL[fn], REG[rd], REG[rs], REG[rt])
        return None
    if op in LOADSTORE:
        return "%s %s, 0x%X(%s)" % (LOADSTORE[op], REG[rt], simm, REG[rs])
    if op in IMMED:
        if op == 0x0F:
            return "lui %s, 0x%X" % (REG[rt], imm)
        # andi/ori/xori zero-extend their immediate; the arithmetic ones sign
        # -extend. Printing a logical immediate as signed made `ori a1, a1,
        # 0x9EC0` read as "0x-6140", which looks like a bug that is not there.
        if op in (0x0C, 0x0D, 0x0E):
            return "%s %s, %s, 0x%X" % (IMMED[op], REG[rt], REG[rs], imm)
        return "%s %s, %s, 0x%X" % (IMMED[op], REG[rt], REG[rs], simm)
    if op in BRANCH:
        return "%s %s, %s, 0x%08X" % (BRANCH[op], REG[rs], REG[rt],
                                      a + 4 + simm * 4)
    if op in (0x02, 0x03):
        tgt = ((a + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
        return "%s 0x%08X" % ("j" if op == 0x02 else "jal", tgt)
    return None


def cmd_refs(blob, off):
    """Every load or store at a given structure offset."""
    hits = []
    for a, w in words(blob):
        if (w & 0xFFFF) != (off & 0xFFFF):
            continue
        if (w >> 26) in LOADSTORE:
            hits.append((a, decode(a, w)))
    return hits


def cmd_imm(blob, val):
    """Every addiu/ori of a constant -- how a state id gets into a register."""
    hits = []
    for a, w in words(blob):
        if (w & 0xFFFF) != (val & 0xFFFF):
            continue
        if (w >> 26) in (0x09, 0x0D):        # addiu, ori
            hits.append((a, decode(a, w)))
    return hits


def cmd_calls(blob, target):
    """Every jal to an address."""
    hits = []
    for a, w in words(blob):
        if (w >> 26) != 0x03:
            continue
        tgt = ((a + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
        if tgt == target:
            hits.append((a, decode(a, w)))
    return hits


def cmd_at(blob, addr, count):
    out = []
    for i in range(count):
        a = addr + i * 4
        w = struct.unpack_from("<I", blob, a)[0]
        out.append((a, w, decode(a, w)))
    return out


def cmd_str(blob, needle):
    hits, pos = [], 0
    raw = needle.encode()
    while True:
        pos = blob.find(raw, pos + 1)
        if pos < 0:
            return hits
        hits.append(pos)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    blob = load()
    verb = sys.argv[1]
    if verb == "refs":
        for a, d in cmd_refs(blob, int(sys.argv[2], 0)):
            print("%08X  %s" % (a, d))
    elif verb == "imm":
        for a, d in cmd_imm(blob, int(sys.argv[2], 0)):
            print("%08X  %s" % (a, d))
    elif verb == "calls":
        for a, d in cmd_calls(blob, int(sys.argv[2], 0)):
            print("%08X  %s" % (a, d))
    elif verb == "at":
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 40
        for a, w, d in cmd_at(blob, int(sys.argv[2], 0), n):
            print("%08X  %08X  %s" % (a, w, d or "?"))
    elif verb == "str":
        for a in cmd_str(blob, sys.argv[2]):
            print("%08X" % a)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
