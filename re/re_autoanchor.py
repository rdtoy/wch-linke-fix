"""Explore version-independent anchors for the SWJ_Sequence firmware patch.

Tries to find, in any WCH-LinkE app image:
  P  = SWD pin-init function (writes GPIOA CFGHR; called by DAP_Connect)
  H  = DAP_SWJ_Sequence handler (lbu nbits / bnez / li 0xff / addi data / jal E)
  E  = generic bit-sequence emitter called by H
"""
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


def jal_target(i):
    if i.mnemonic not in ("jal", "c.jal"):
        return None
    o = ops(i)
    t = imm(o[-1])
    if t is None:
        return None
    return (i.address + t) & 0xffffffff


def gp_base_40011(insns):
    """Map register -> 0x40010800 when code does lui r,0x40011 / addi r,r,-0x800."""
    out = {}
    for k, i in enumerate(insns):
        if i.mnemonic == "lui":
            o = ops(i)
            v = imm(o[1])
            if v == 0x40011:
                reg = o[0]
                for j in range(1, 6):
                    if k + j >= len(insns):
                        break
                    n = insns[k + j]
                    o2 = ops(n)
                    if n.mnemonic in ("addi", "c.addi") and o2[0] == reg and len(o2) == 3:
                        if o2[1] == reg and imm(o2[2]) == -0x800:
                            out.setdefault(reg, []).append(n.address)
                        break
    return out


def analyze(path):
    data, insns = load(path)
    print("=" * 78)
    print("%s  (%d bytes, %d insns)" % (path.split("\\")[-1], len(data), len(insns)))

    gpio = gp_base_40011(insns)

    # ---- P: CFGHR read-modify-write with the 0xf1000 / 0x3000 masks ----
    p_hits = []
    for k, i in enumerate(insns):
        if i.mnemonic != "lui":
            continue
        o = ops(i)
        if imm(o[1]) != 0xf1000:
            continue
        # look back for lw rX, -0x7fc(rY)
        for j in range(1, 12):
            if k - j < 0:
                break
            b = insns[k - j]
            if b.mnemonic == "lw" and "-0x7fc(" in b.op_str:
                p_hits.append(b.address)
                break
    print("  CFGHR mask sites (0xf1000): %s" % ", ".join("%#x" % a for a in p_hits))

    # resolve each to the enclosing function entry: largest jal target <= site
    all_jal = {}
    for i in insns:
        t = jal_target(i)
        if t is not None:
            all_jal.setdefault(t, 0)
            all_jal[t] += 1
    targets = sorted(all_jal)
    P = None
    for site in p_hits:
        cand = [t for t in targets if t <= site and site - t < 0x200]
        if cand:
            t = cand[-1]
            # no ret between entry and site
            body = [x for x in insns if t <= x.address < site]
            if not any(x.mnemonic == "c.jr" or (x.mnemonic == "jalr" and x.op_str.startswith("zero"))
                       for x in body):
                if P is None:
                    P = t
                print("  pin-init candidate: site %#x -> entry %#x (jal'd %d times)"
                      % (site, t, all_jal[t]))
    print("  P = %s" % ("%#x" % P if P else "NOT FOUND"))

    # ---- H: lbu r,1(base) ; cond-branch r ; li r,0xff ; addi r2,gp,imm ; jal E ----
    hits = []
    for k, i in enumerate(insns):
        if i.mnemonic != "lbu":
            continue
        o = ops(i)
        if len(o) != 2 or not o[1].startswith("1("):
            continue
        dst = o[0]
        for j in (1, 2):
            if k + j >= len(insns):
                break
            b = insns[k + j]
            bo = ops(b)
            if b.mnemonic.startswith(("b", "c.b")) and dst in b.op_str:
                # next: li dst,0xff
                n = insns[k + j + 1] if k + j + 1 < len(insns) else None
                if n and n.mnemonic in ("addi", "c.li"):
                    no = ops(n)
                    val = imm(no[1] if n.mnemonic == "addi" else no[-1])
                    isff = (val in (0xff, -1)) if n.mnemonic == "addi" else (val == -1 or val == 0xff)
                    if no[0] == dst and (("0xff" in n.op_str) or isff):
                        # find a following jal
                        for q in range(k + j + 2, min(len(insns), k + j + 8)):
                            t = jal_target(insns[q])
                            if t is not None:
                                hits.append((i.address, insns[q].address, t))
                                break
                break
    print("  SWJ_Sequence handler candidates: %d" % len(hits))
    for h, cs, t in hits:
        # does the target look like the bit emitter?
        near = [x for x in insns if t <= x.address < t + 0x120]
        has_gpio = any(x.mnemonic in ("sw", "c.sw") and ("0x14(" in x.op_str or "0x10(" in x.op_str)
                       for x in near)
        print("    handler %#x  call %#x -> E %#x   gpio_ops_near=%s" % (h, cs, t, has_gpio))
    return P, hits


if __name__ == "__main__":
    paths = sys.argv[1:]
    if not paths:
        sys.exit("usage: python re_autoanchor.py FIRMWARE1.bin [FIRMWARE2.bin ...]")
    for p in paths:
        try:
            analyze(p)
        except Exception as e:
            print("  ERROR %s: %s" % (p, e))
