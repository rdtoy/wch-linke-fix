#!/usr/bin/env python3
"""Patch a WCH-LinkE (CH32V305) firmware image so SWD DORMANT wake works.

Problem
-------
Firmware v2.8 .. v2.23 has a bug: after a failed DAP_Transfer (which always
happens when the target's debug port is in SWD-DORMANT and the host reads
DPIDR), the SWD engine leaves SWDIO (PA13) configured as an input.  The next
DAP_SWJ_Sequence therefore clocks out the 224-bit DORMANT->SWD selection alert
with SWDIO high-Z, the target never sees it, and OpenOCD reports
"Error connecting DP: cannot read IDR".

DAP_Connect clears the state because its SWD branch calls the pin-init routine.
This script inserts a trampoline that calls the same pin-init routine right
before every SWJ sequence, i.e. the same effect as OpenOCD's
"cmsis-dap quirk" but done inside the probe.

Usage
-----
    python wch_swjfix_patch.py FIRMWARE.bin [-o OUT.bin] [--check]
    python wch_swjfix_patch.py FIRMWARE.bin --pin-init 0x18182 \
                                          --call-site 0x16938

The script locates everything by code patterns, so it should work on a future
firmware build without editing constants.  If auto-detection fails it prints
what was found and you can pass the two addresses manually.

Requires: capstone 5.x   (pip install capstone)
"""
import argparse
import hashlib
import os
import struct
import sys

try:
    from capstone import Cs, CS_ARCH_RISCV, CS_MODE_RISCV32, CS_MODE_RISCVC
except ImportError:  # pragma: no cover
    sys.exit("capstone is required:  pip install capstone")

LINK_BASE = 0x2000          # file offset 0 is linked at 0x2000 (flash 0x08002000)
APP_LIMIT = 0x20000         # app region 0x08002000..0x08020000 -> 0x1e000 bytes
SP, A0, A1, RA, ZERO = 2, 10, 11, 1, 0

md = Cs(CS_ARCH_RISCV, CS_MODE_RISCV32 | CS_MODE_RISCVC)


# --------------------------------------------------------------------------
# tiny RISC-V encoder
# --------------------------------------------------------------------------
def _i(imm, rs1, funct3, rd, opcode):
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (funct3 << 12) | (rd << 7) | opcode


def _s(imm, rs2, rs1, funct3, opcode):
    imm &= 0xFFF
    return (((imm >> 5) & 0x7F) << 25) | (rs2 << 20) | (rs1 << 15) | \
           (funct3 << 12) | ((imm & 0x1F) << 7) | opcode


def _j(offset, rd=RA, opcode=0x6F):
    if offset % 2 or not -(1 << 20) <= offset < (1 << 20):
        raise ValueError("jal offset out of range: %#x" % offset)
    imm = offset & 0x1FFFFF
    return (((imm >> 20) & 1) << 31) | (((imm >> 1) & 0x3FF) << 21) | \
           (((imm >> 11) & 1) << 20) | (((imm >> 12) & 0xFF) << 12) | \
           (rd << 7) | opcode


def addi(rd, rs1, imm):
    return _i(imm, rs1, 0, rd, 0x13)


def sw(rs2, rs1, imm):
    return _s(imm, rs2, rs1, 2, 0x23)


def lw(rd, rs1, imm):
    return _i(imm, rs1, 2, rd, 0x03)


def jal(rd, here, target):
    return _j(target - here, rd)


# --------------------------------------------------------------------------
# decoding helpers
# --------------------------------------------------------------------------
def decode(data):
    insns = []
    addr = LINK_BASE
    end = LINK_BASE + len(data)
    while addr < end:
        got = list(md.disasm(data[addr - LINK_BASE:], addr))
        if not got:
            addr += 2
            continue
        insns.extend(got)
        addr = got[-1].address + got[-1].size
    return insns


def ops(i):
    return [p.strip() for p in i.op_str.split(",")]


def imm(v):
    try:
        return int(v, 0)
    except (TypeError, ValueError):
        return None


def li_val(i):
    """(value, rd) for `li rd, imm` in 32-bit or compressed form."""
    o = ops(i)
    if i.mnemonic == "addi" and len(o) == 3 and o[1] == "zero":
        return imm(o[2]), o[0]
    if i.mnemonic == "c.li" and len(o) == 2:
        v = imm(o[1])
        return (v & 0xFF if v is not None and v < 0 else v), o[0]
    return None, None


def branch_target(i):
    """Target of any PC-relative jump (jal / c.jal / j / c.j)."""
    if i.mnemonic not in ("jal", "c.jal", "j", "c.j"):
        return None
    t = imm(ops(i)[-1])
    return None if t is None else (i.address + t) & 0xFFFFFFFF


def jal_target(i):
    """Target of a *call* (jal / c.jal). capstone prints 'jal off' for rd=ra."""
    if i.mnemonic not in ("jal", "c.jal"):
        return None
    t = imm(ops(i)[-1])
    return None if t is None else (i.address + t) & 0xFFFFFFFF


# --------------------------------------------------------------------------
# pattern discovery
# --------------------------------------------------------------------------
def find_swj_handler(insns):
    """Locate `DAP_SWJ_Sequence`: lbu nbits,1(buf); bnez; li nbits,0xff; jal emitter."""
    hits = []
    for k, i in enumerate(insns):
        o = ops(i)
        if i.mnemonic != "lbu" or len(o) != 2 or not o[1].startswith("1("):
            continue
        dst = o[0]
        for j in (1, 2):
            if k + j + 1 >= len(insns):
                break
            br = insns[k + j]
            if not br.mnemonic.startswith(("b", "c.b")) or dst not in br.op_str:
                continue
            nxt = insns[k + j + 1]
            v, rd = li_val(nxt)
            if rd == dst and v in (0xFF, -1):
                for q in range(k + j + 2, min(len(insns), k + j + 9)):
                    t = jal_target(insns[q])
                    if t is not None:
                        hits.append({"lbu": i.address, "call": insns[q].address,
                                     "emitter": t})
                        break
            break
    return hits


def pin_init_sites(insns):
    """CFGHR read-modify-write sites: lw r,-0x7fc(x) ... lui r,0xf1000."""
    sites = []
    for k, i in enumerate(insns):
        if i.mnemonic == "lui" and imm(ops(i)[1]) == 0xF1000:
            for j in range(1, 14):
                if k - j < 0:
                    break
                b = insns[k - j]
                if b.mnemonic == "lw" and "-0x7fc(" in b.op_str:
                    sites.append(b.address)
                    break
    return sites


def enclosing_entries(insns, sites):
    """Map each site to the largest jal target at/below it (the function entry)."""
    callers = {}
    for i in insns:
        t = jal_target(i)
        if t is not None:
            callers.setdefault(t, []).append(i.address)
    targets = sorted(callers)
    out = {}
    for s in sites:
        cand = [t for t in targets if t <= s and s - t < 0x200]
        if not cand:
            continue
        t = cand[-1]
        if any(x.mnemonic == "c.jr" or (x.mnemonic == "jalr" and x.op_str.startswith("zero"))
               for x in insns if t <= x.address < s):
            continue
        out.setdefault(t, []).extend(callers[t])
    return out


def find_connect_handler(insns):
    """Handlers shaped like DAP_Connect: lbu mode; compare 1; compare 2; jal ..."""
    hits = []
    for k, i in enumerate(insns):
        o = ops(i)
        if i.mnemonic != "lbu" or len(o) != 2 or not o[1].startswith("1("):
            continue
        dst = o[0]
        seen1 = seen2 = False
        for j in range(1, 9):
            if k + j + 1 >= len(insns):
                break
            v, rd = li_val(insns[k + j])
            if v in (1, 2):
                br = insns[k + j + 1]
                if br.mnemonic.startswith("b") and dst in br.op_str and rd in br.op_str:
                    seen1 |= v == 1
                    seen2 |= v == 2
        if seen1 and seen2:
            hits.append(i.address)
    return hits


def find_pin_init(insns):
    """Return (P, callers) or (None, reason)."""
    entries = enclosing_entries(insns, pin_init_sites(insns))
    if not entries:
        return None, "no CFGHR pin-init candidate found"

    pairs = []
    for h in find_connect_handler(insns):
        for i in insns:
            if h <= i.address < h + 0x40:
                t = jal_target(i)
                if t is not None and t in entries:
                    pairs.append((t, i.address, entries[t]))
    if len(pairs) == 1:
        return pairs[0], None
    if len(pairs) > 1:
        uniq = {p[0] for p in pairs}
        if len(uniq) == 1:
            return pairs[0], None
        return None, "ambiguous pin-init: %s" % ", ".join(
            "%#x(connect %#x)" % (p[0], p[1]) for p in pairs)
    if len(entries) == 1:
        return (next(iter(entries)), next(iter(entries.values()))), None
    return None, "could not link DAP_Connect to a pin-init routine: %s" % ", ".join(
        "%#x" % a for a in entries)


def looks_like_trampoline(insns, t):
    """True if `t` starts with the trampoline this script appends.

    Shape: addi sp,sp,-16 / sw a0,0(sp) / sw a1,4(sp) / sw ra,8(sp) / jal ra,<pin-init>
    """
    body = [x for x in insns if t <= x.address < t + 20]
    if len(body) < 5:
        return False
    want = [("addi", "sp"), ("sw", "a0", "0("), ("sw", "a1", "4("), ("sw", "ra", "8(")]
    for ins, exp in zip(body, want):
        o = ops(ins)
        if ins.mnemonic != exp[0] or not o or o[0] != exp[1]:
            return False
        if exp[0] == "addi":
            if len(o) != 3 or o[1] != "sp" or imm(o[2]) != -16:
                return False
        elif len(o) != 2 or not o[1].startswith(exp[2]):
            return False
    return body[4].mnemonic == "jal"


def emitter_looks_right(insns, e):
    near = [x for x in insns if e <= x.address < e + 0x200]
    has_port = any(x.mnemonic == "lui" and imm(ops(x)[1]) == 0x40011 for x in near)
    has_toggle = any(x.mnemonic in ("sw", "c.sw") and
                     ("0x14(" in x.op_str or "0x10(" in x.op_str) for x in near)
    return has_port and has_toggle


# --------------------------------------------------------------------------
# patch
# --------------------------------------------------------------------------
def build_trampoline(t, pin_init, emitter):
    words = [
        addi(SP, SP, -16),
        sw(A0, SP, 0),
        sw(A1, SP, 4),
        sw(RA, SP, 8),
        jal(RA, t + 16, pin_init),
        lw(A0, SP, 0),
        lw(A1, SP, 4),
        lw(RA, SP, 8),
        addi(SP, SP, 16),
        jal(ZERO, t + 36, emitter),
    ]
    return b"".join(struct.pack("<I", w) for w in words)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="firmware app image (e.g. FIRMWARE_CH32V305.bin)")
    ap.add_argument("-o", "--output", help="output file (default: <input>_swjfix.bin)")
    ap.add_argument("--pin-init", help="override pin-init address, e.g. 0x18182")
    ap.add_argument("--call-site", help="override SWJ_Sequence jal address, e.g. 0x16938")
    ap.add_argument("--check", action="store_true", help="analyse only, do not write")
    ap.add_argument("--force", action="store_true", help="continue even if sanity checks fail")
    args = ap.parse_args()

    data = bytearray(open(args.input, "rb").read())
    orig_len = len(data)
    insns = decode(data)
    print("input            : %s" % args.input)
    print("size             : %d bytes (end lnk %#x)" % (orig_len, LINK_BASE + orig_len))

    # ---- locate handler / emitter ----
    hits = find_swj_handler(insns)
    print("SWJ_Sequence hits: %s" % ", ".join("%#x" % h["lbu"] for h in hits))
    if args.call_site:
        cs = int(args.call_site, 0)
        ins = next((x for x in insns if x.address == cs), None)
        if ins is None:
            sys.exit("call site %#x: no instruction decoded" % cs)
        e = jal_target(ins)
        if e is None:
            sys.exit("call site %#x is not a jal" % cs)
        hit = {"lbu": cs, "call": cs, "emitter": e}
    else:
        if len(hits) != 1:
            sys.exit("expected exactly one DAP_SWJ_Sequence handler, found %d.\n"
                     "Re-run with --call-site <addr of the jal to the bit emitter>."
                     % len(hits))
        hit = hits[0]
    cs, e = hit["call"], hit["emitter"]
    word = struct.unpack_from("<I", data, cs - LINK_BASE)[0]
    rd_num = (word >> 7) & 0x1F
    print("SWJ handler      : lbu @%#x  call site @%#x  emitter %#x" % (hit["lbu"], cs, e))

    if (word & 0x7F) != 0x6F or rd_num != 1:
        sys.exit("call site %#x is not `jal ra, ...` (opcode/rd=0x%x) - trampoline needs ra"
                 % (cs, word))
    if e >= LINK_BASE + orig_len:
        sys.exit("call site already points outside the image (%#x) - already patched?" % e)
    if looks_like_trampoline(insns, e):
        sys.exit("this image is already patched (call site %#x -> trampoline %#x).\n"
                 "Patch the original vendor image instead." % (cs, e))

    ok_emit = emitter_looks_right(insns, e)
    print("emitter check    : %s" % ("ok" if ok_emit else "WARNING: no GPIOA bit-bang near target"))
    if not ok_emit and not args.force:
        sys.exit("refusing to patch (use --force to override)")

    # ---- locate pin init ----
    if args.pin_init:
        p = int(args.pin_init, 0)
        callers = [i.address for i in insns if jal_target(i) == p]
    else:
        res, why = find_pin_init(insns)
        if res is None:
            sys.exit("pin-init detection failed: %s\n"
                     "Re-run with --pin-init <SWD pin-init entry address>." % why)
        p, callers = res[0], res[2]
    print("pin init         : %#x  (jal callers: %s)" % (
        p, ", ".join("%#x" % c for c in callers) or "none"))

    if p >= LINK_BASE + orig_len or p < LINK_BASE:
        sys.exit("pin init address %#x outside image" % p)

    # ---- build patch ----
    while len(data) % 4:
        data.append(0)
    t = LINK_BASE + len(data)
    tramp = build_trampoline(t, p, e)
    old = bytes(data[cs - LINK_BASE: cs - LINK_BASE + 4])
    expect = struct.pack("<I", jal(RA, cs, e))
    if old != expect:
        sys.exit("call site %#x bytes %s are not the expected %s"
                 % (cs, old.hex(" "), expect.hex(" ")))

    data += tramp
    data[cs - LINK_BASE: cs - LINK_BASE + 4] = struct.pack("<I", jal(RA, cs, t))

    # ---- self-check by re-decoding the patched image ----
    out = bytes(data)
    insns2 = decode(out)
    got = next((x for x in insns2 if x.address == cs), None)
    assert got is not None and jal_target(got) == t, "self-check: call site did not retarget"
    tins = [x for x in insns2 if t <= x.address < t + len(tramp)]
    assert len(tins) == 10, "self-check: trampoline did not decode to 10 insns"
    assert tins[4].mnemonic == "jal" and jal_target(tins[4]) == p, "self-check: pin-init call"
    assert tins[9].mnemonic in ("jal", "j") and branch_target(tins[9]) == e, \
        "self-check: emitter tail call"

    print("trampoline       : lnk %#x (%d bytes)" % (t, len(tramp)))
    for k, w in enumerate(struct.unpack("<%dI" % (len(tramp) // 4), tramp)):
        print("    %#06x: %08x" % (t + 4 * k, w))

    if LINK_BASE + len(data) > APP_LIMIT:
        msg = "WARNING: image end %#x exceeds typical app region %#x" % (
            LINK_BASE + len(data), APP_LIMIT)
        print(msg)
        if not args.force:
            sys.exit(msg + " (use --force to override)")

    if args.check:
        print("--check: no file written")
        return 0

    outpath = args.output or (os.path.splitext(args.input)[0] + "_swjfix.bin")
    open(outpath, "wb").write(out)
    print("output           : %s (%d bytes)" % (outpath, len(out)))
    print("sha256           : %s" % hashlib.sha256(out).hexdigest())
    print("orig sha256      : %s" % hashlib.sha256(open(args.input, "rb").read()).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
