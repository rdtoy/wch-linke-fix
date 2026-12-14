"""Find DAP_Connect-style transport switch handlers (lbu mode / cmp 1 / cmp 2)."""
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


def pininit_sites(insns):
    sites = []
    for k, i in enumerate(insns):
        if i.mnemonic == "lui" and imm(ops(i)[1]) == 0xf1000:
            for j in range(1, 12):
                if k - j < 0:
                    break
                b = insns[k - j]
                if b.mnemonic == "lw" and "-0x7fc(" in b.op_str:
                    sites.append(b.address)
                    break
    return sites


def analyze(path):
    data, insns = load(path)
    print("=" * 78)
    print(path.split("\\")[-1])
    sites = pininit_sites(insns)

    jal_all = {}
    for i in insns:
        t = jal_target(i)
        if t:
            jal_all.setdefault(t, []).append(i.address)

    # candidate pin-init entries
    pin_entries = set()
    for s in sites:
        cand = [t for t in jal_all if t <= s and s - t < 0x200]
        if cand:
            pin_entries.add(max(cand))
    print("  pin-init entries: %s" % ", ".join("%#x" % a for a in sorted(pin_entries)))

    # transport switch: lbu r,1(x) then li rA,1/beq then li rB,2/beq
    seen = 0
    for k, i in enumerate(insns):
        if i.mnemonic != "lbu" or len(ops(i)) != 2 or not ops(i)[1].startswith("1("):
            continue
        dst = ops(i)[0]
        has1 = has2 = False
        for j in range(1, 9):
            if k + j >= len(insns):
                break
            n = insns[k + j]
            v, rd = li_val(n)
            if v in (1, 2):
                nb = insns[k + j + 1] if k + j + 1 < len(insns) else None
                if nb and nb.mnemonic.startswith("b") and dst in nb.op_str and rd in nb.op_str:
                    if v == 1:
                        has1 = True
                    elif v == 2:
                        has2 = True
        if has1 and has2:
            seen += 1
            jt = []
            for q in range(k, min(len(insns), k + 40)):
                t = jal_target(insns[q])
                if t:
                    jt.append((insns[q].address, t, t in pin_entries))
            print("  transport-switch @%#x  jals: %s" % (
                i.address,
                ", ".join("%#x->%#x%s" % (a, t, "*PIN*" if p else "") for a, t, p in jt)))
    print("  transport switches: %d" % seen)


if __name__ == "__main__":
    paths = sys.argv[1:]
    if not paths:
        sys.exit("usage: python re_autoconnect.py FIRMWARE1.bin [FIRMWARE2.bin ...]")
    for p in paths:
        try:
            analyze(p)
        except Exception as e:
            print("  ERROR: %s" % e)
