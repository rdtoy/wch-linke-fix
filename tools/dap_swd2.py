import sys, time
import usb.core, usb.util
import usb.backend.libusb1 as libusb1
import libusb

DLL = str(libusb._platform.DLL_PATH)
backend = libusb1.get_backend(find_library=lambda name: DLL)
VID, PID = 0x1A86, 0x8012
EP_OUT, EP_IN = 0x02, 0x83

SEQ_LINE_RESET      = bytes([0xff]*7 + [0x00])                             # 64
SEQ_JTAG_TO_SWD     = bytes([0xff]*7 + [0x9e, 0xe7] + [0xff]*7 + [0x00])   # 136
SEQ_JTAG_TO_DORMANT = bytes([0xff, 0x75, 0x77, 0x77, 0x67])                # 40
SEQ_DORMANT_TO_SWD  = bytes([0xff,
    0x92, 0xf3, 0x09, 0x62, 0x95, 0x2d, 0x85, 0x86,
    0xe9, 0xaf, 0xdd, 0xe3, 0xa2, 0x0e, 0xbc, 0x19,
    0xa0, 0xf1, 0xff,
    0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
    0x00])                                                                 # 224

class DAP:
    def __init__(self):
        self.dev = usb.core.find(idVendor=VID, idProduct=PID, backend=backend)
        if self.dev is None:
            raise SystemExit("device not found")
        self.dev.set_configuration()
        usb.util.claim_interface(self.dev, 0)
        self.drain()

    def close(self):
        try:
            usb.util.release_interface(self.dev, 0)
        except Exception:
            pass
        try:
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass

    def drain(self):
        for _ in range(8):
            try:
                self.dev.read(EP_IN, 64, 30)
            except Exception:
                return

    def cmd(self, payload, timeout=1500):
        self.dev.write(EP_OUT, bytes(payload), timeout)
        return bytes(self.dev.read(EP_IN, 64, timeout))

    def info(self, info_id):
        return self.cmd([0x00, info_id])

    def connect(self, port=1):
        r = self.cmd([0x02, port])
        return r[1] if len(r) > 1 else None

    def disconnect(self):
        return self.cmd([0x03])

    def swj_clock(self, khz):
        v = int(khz) & 0xffffffff
        return self.cmd([0x11, v & 0xff, (v>>8)&0xff, (v>>16)&0xff, (v>>24)&0xff])

    def swj_sequence(self, bits, data):
        assert 1 <= bits <= 256, bits
        return self.cmd([0x12, bits & 0xff] + list(data[:(bits+7)//8]))

    def swd_configure(self, cfg=0):
        return self.cmd([0x13, cfg])

    def transfer_configure(self, idle=0, wait=200, match=0):
        return self.cmd([0x04, idle & 0xff, (idle>>8)&0xff,
                         wait & 0xff, (wait>>8)&0xff,
                         match & 0xff, (match>>8)&0xff])

    def transfer(self, reqs):
        payload = [0x05, 0, len(reqs)]
        for ap, rnw, addr, val in reqs:
            payload.append((1 if ap else 0) | (2 if rnw else 0) | (addr & 0x0c))
            if not rnw:
                v = val or 0
                payload += [v & 0xff, (v>>8)&0xff, (v>>16)&0xff, (v>>24)&0xff]
        return self.cmd(payload)

    def read_dpidr(self):
        r = self.transfer([(0, True, 0x00, None)])
        if len(r) < 3:
            return "SHORT " + r.hex()
        count = r[1]
        ack = (r[2] & 0x07) if count else (r[2] & 0x07)
        if not count:
            return "count=0 ackbits=%s(JUNK) raw=%s" % (bin(r[2]), r.hex())
        if ack == 1 and len(r) >= 7:
            return "OK count=%d ack=1 DPIDR=0x%08x raw=%s" % (
                count, int.from_bytes(r[3:7], "little"), r.hex())
        return "count=%d ack=0x%x raw=%s" % (count, ack, r.hex())

def wake_and_read(d, seqs, clk):
    d.swj_clock(clk)
    d.connect(1)
    d.swd_configure(0)
    d.transfer_configure(0, 200, 0)
    out = []
    for bits, data, name in seqs:
        ack = d.swj_sequence(bits, data)
        res = d.read_dpidr()
        out.append((name, ack.hex(), res))
    d.disconnect()
    return out

def main():
    d = DAP()
    try:
        print("DAP_Info raw responses:")
        for i, name in [(1,"Vendor"),(2,"Product"),(3,"Serial"),(4,"FW"),(9,"ProductFW"),
                        (0x0a,"Caps"),(0x0c,"PacketCount"),(0x0e,"PacketSize"),(0x0f,"SWOBufferSize")]:
            r = d.info(i)
            print("  %-12s id=0x%02x raw=%s" % (name, i, r.hex()))
        print("DAP_Connect(SWD) =", d.connect(1))

        plans = [
            ("line-reset",  [(64,  SEQ_LINE_RESET,      "line-reset")]),
            ("jtag-to-swd", [(64,  SEQ_LINE_RESET,      "line-reset"),
                             (136, SEQ_JTAG_TO_SWD,     "jtag-to-swd")]),
            ("dormant",     [(40,  SEQ_JTAG_TO_DORMANT, "jtag-to-dormant"),
                             (224, SEQ_DORMANT_TO_SWD,  "dormant-to-swd")]),
        ]
        for clk in (100, 1000):
            for label, seqs in plans:
                print("\n[%s @ %d kHz]" % (label, clk))
                for name, ack, res in wake_and_read(d, seqs, clk):
                    print("  %-24s seqresp=%s  %s" % (name, ack, res))
                time.sleep(0.3)

        print("\n-- 10x line-reset + DPIDR @1000 kHz --")
        d.swj_clock(1000)
        d.connect(1)
        d.transfer_configure(0, 200, 0)
        good = 0
        for i in range(10):
            d.swj_sequence(64, SEQ_LINE_RESET)
            res = d.read_dpidr()
            good += res.startswith("OK")
            print("  #%d %s" % (i, res))
            time.sleep(0.1)
        print("  success %d/10" % good)
        d.disconnect()
    finally:
        d.close()

if __name__ == "__main__":
    main()
