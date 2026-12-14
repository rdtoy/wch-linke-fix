import os
import sys
from capstone import *

# Point FW at the image to inspect, e.g.  set FW=firmware.bin
PATH = os.environ.get("FW") or (sys.argv[1] if len(sys.argv) > 1 else None)
if not PATH:
    sys.exit("usage: set FW=<firmware app image> && python re_callers.py")
data = open(PATH, "rb").read()
BASE = 0x2000
md = Cs(CS_ARCH_RISCV, CS_MODE_RISCV32 | CS_MODE_RISCVC)
md.detail = False

insns = []
addr = BASE
END = BASE + len(data)
while addr < END:
    got = list(md.disasm(data[addr - BASE:], addr))
    if not got:
        addr += 2
        continue
    insns.extend(got)
    addr = got[-1].address + got[-1].size

def rel_target(ins, operand):
    try:
        off = int(operand, 0)
    except ValueError:
        return None
    return (ins.address + off) & 0xffffffff

# collect direct calls (jal rd != zero, c.jal) and jumps
callers = {}
for i in insns:
    m = i.mnemonic
    ops = [p.strip() for p in i.op_str.split(",")]
    tgt = None
    if m in ("jal", "c.jal"):
        if m == "c.jal":
            tgt = rel_target(i, ops[-1])
        else:
            rd = ops[0]
            tgt = rel_target(i, ops[-1])
            if rd == "zero":
                tgt = None
    if tgt is not None:
        callers.setdefault(tgt, []).append(i.address)

TARGET = int(sys.argv[1], 16) if len(sys.argv) > 1 else 0x181f6
print("callers of %#x: %s" % (TARGET, ", ".join("%#x" % c for c in callers.get(TARGET, []))))

# stores to gp-relative offsets of interest
print("\n=== sb/sw to gp-relative -0x64f / -0x64e / -0x64c ===")
for i in insns:
    if i.mnemonic in ("sb", "sw", "sh", "c.sw"):
        if "gp" in i.op_str and ("-0x64f" in i.op_str or "-0x650" in i.op_str or "-0x64e" in i.op_str or "-0x64d" in i.op_str or "-0x64c" in i.op_str):
            print("  %06x: %-24s %s" % (i.address, i.mnemonic + " " + i.op_str, i.bytes.hex()))

# who references the jump table base 0x1a038 region? look for auipc+addi or lui 0x1a
print("\n=== auipc/lui near 0x1a000-0x1a0c0 ===")
for k, i in enumerate(insns):
    if i.mnemonic == "auipc":
        ops = [p.strip() for p in i.op_str.split(",")]
        try:
            imm = int(ops[1], 0) << 12
        except Exception:
            continue
        base = (i.address + imm) & 0xffffffff
        if 0x19f00 <= base <= 0x1a120:
            print("  %06x: auipc %s, %s -> %#x" % (i.address, ops[0], ops[1], base))
    if i.mnemonic == "lui":
        ops = [p.strip() for p in i.op_str.split(",")]
        try:
            imm = int(ops[1], 0) << 12
        except Exception:
            continue
        if 0x1a000 <= imm <= 0x1a100:
            print("  %06x: lui %s, %s -> %#x" % (i.address, ops[0], ops[1], imm))
