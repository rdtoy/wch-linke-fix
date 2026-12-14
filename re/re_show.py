import os
import sys
from capstone import *

# Point FW at the image to inspect, e.g.  set FW=firmware.bin
PATH = os.environ.get("FW")
if not PATH:
    sys.exit("set FW=<firmware app image> (file offset 0 is linked at 0x2000)")
data = open(PATH, "rb").read()
md = Cs(CS_ARCH_RISCV, CS_MODE_RISCV32 | CS_MODE_RISCVC)
BASE = 0x2000

BR = ("jal", "j", "beq", "bne", "blt", "bge", "bltu", "bgeu", "beqz", "bnez",
      "blez", "bgez", "bltz", "bgtz", "bgt", "ble", "bgtu", "bleu")


def fmt(i):
    m = i.mnemonic
    s = m + " " + i.op_str
    if m in BR or m.startswith("c.j") or m.startswith("c.b"):
        parts = [p.strip() for p in i.op_str.split(",")]
        last = parts[-1]
        try:
            off = int(last, 0)
            tgt = (i.address + off) & 0xffffffff
            s = m + " " + ", ".join(parts[:-1] + ["%#x" % tgt]) if len(parts) > 1 else "%s %#x" % (m, tgt)
        except ValueError:
            pass
    return s


def show(lo, hi, title=""):
    print("\n===== %s  [lnk %#x .. %#x] =====" % (title, lo, hi))
    off = lo - BASE
    for i in md.disasm(data[off:off + (hi - lo)], lo):
        print("  %06x: %-10s %s" % (i.address, i.bytes.hex(), fmt(i)))


if __name__ == "__main__":
    for a in sys.argv[1:]:
        if "-" in a:
            lo, hi = a.split("-")
            show(int(lo, 16), int(hi, 16))
        else:
            show(int(a, 16), int(a, 16) + 0x40)
