"""Scan for CMSIS-DAP command tables directly, then map index 0x02/0x12."""
import struct
import sys
from capstone import *

md = Cs(CS_ARCH_RISCV, CS_MODE_RISCV32 | CS_MODE_RISCVC)
BASE = 0x2000


def load(path):
    data = open(path, "rb").read()
    insns = []
    addr = BASE
    end = BASE + len(data)
    while addr < end:
        got = list(md.disasm(data[addr - BASE:], addr))
        if not got:
            addr += 2
            continue
        insns.extend(got)
        addr = got[-1].address + got[-1].size
    return data, insns


def ops(i):
    return [p.strip() for p in i.op_str.split(",")]


def imm(v):
    try:
        return int(v, 0)
    except Exception:
        return None


def li_val(i):
    if i.mnemonic == "addi" and len(ops(i)) == 3 and ops(i)[1] == "zero":
        return imm(ops(i)[2]), ops(i)[0]
    if i.mnemonic == "c.li" and len(ops(i)) == 2:
        v = imm(ops(i)[1])
        return (v & 0xff if v is not None and v < 0 else v), ops(i)[0]
    return None, None


def jal_target(i):
    if i.mnemonic not in ("jal", "c.jal"):
        return None
    t = imm(ops(i)[-1])
    return None if t is None else (i.address + t) & 0xffffffff


def swj_lbu_sites(insns):
    hits = []
    for k, i in enumerate(insns):
        if i.mnemonic != "lbu" or len(ops(i)) != 2 or not ops(i)[1].startswith("1("):
            continue
        dst = ops(i)[0]
        for j in (1, 2):
            if k + j + 1 >= len(insns):
                break
            b = insns[k + j]
            if not b.mnemonic.startswith(("b", "c.b")) or dst not in b.op_str:
                continue
            n = insns[k + j + 1]
            v, rd = li_val(n)
            if rd == dst and v in (0xff, -1):
                hits.append(i.address)
            break
    return hits


def table_runs(data):
    lo, hi = BASE, BASE + len(data)
    n = len(data)
    runs = []
    f = 0
    while f + 4 <= n:
        # count consecutive code pointers
        k = f
        cnt = 0
        while k + 4 <= n:
            w = struct.unpack_from("<I", data, k)[0]
            if lo <= w < hi:
                cnt += 1
                k += 4
            else:
                break
        if cnt >= 20:
            runs.append((f, cnt))
            f = k
        else:
            f += 4
    return runs


def analyze(path):
    data, insns = load(path)
    print("=" * 78)
    print(path.split("\\")[-1])
    lbus = swj_lbu_sites(insns)
    print("  SWJ lbu sites: %s" % ["%#x" % a for a in lbus])

    runs = table_runs(data)
    print("  table-like runs: %d" % len(runs))
    found = []
    for f, cnt in runs:
        words = struct.unpack_from("<%dI" % cnt, data, f)
        # find an index i where words[i] is one of the lbu entries (within 0x20 below)
        for idx, w in enumerate(words):
            for lbu in lbus:
                if 0 <= lbu - w <= 0x20:
                    base = BASE + f
                    print("    run lnk %#x len %d: idx %d -> %#x (lbu %#x, delta %d)"
                          % (base, cnt, idx, w, lbu, lbu - w))
                    if idx >= 0x12:
                        conn = words[idx - 0x10]
                        findex = idx - 0x12
                        print("      => base would be %#x ; table[0x02]=%#x ; table[0x12]=%#x"
                              % (base - 4 * findex, words[0], w))
                        found.append((base - 4 * findex, words))
    return found


if __name__ == "__main__":
    paths = sys.argv[1:]
    if not paths:
        sys.exit("usage: python re_tablescan2.py FIRMWARE1.bin [FIRMWARE2.bin ...]")
    for p in paths:
        try:
            analyze(p)
        except Exception as e:
            print("  ERROR %r" % e)
