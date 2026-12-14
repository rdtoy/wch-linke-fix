import sys, time
import dap_swd2 as m

case = sys.argv[1] if len(sys.argv) > 1 else "none"

d = m.DAP()
try:
    d.swj_clock(1000)
    d.connect(1)
    d.swd_configure(0)
    d.transfer_configure(0, 200, 0)

    r0 = d.read_dpidr()  # target dormant: poisons the connection

    x = ""
    if case == "none":
        pass
    elif case == "abort":
        x = d.cmd([0x07]).hex()
    elif case == "swj_pins":
        x = d.cmd([0x10, 0x00, 0x00, 0x00, 0x00, 0x00]).hex()
    elif case == "swj_clock":
        x = d.swj_clock(1000).hex()
    elif case == "transfer_configure":
        x = d.transfer_configure(0, 200, 0).hex()
    elif case == "swd_configure":
        x = d.swd_configure(0).hex()
    elif case == "info":
        x = d.info(1).hex()
    elif case == "delay":
        x = d.cmd([0x09, 0x10, 0x00]).hex()
    elif case == "connect":
        x = "conn=" + str(d.connect(1))
    elif case == "disc_conn":
        d.disconnect()
        x = "conn=" + str(d.connect(1))
    elif case == "line_reset":
        x = d.swj_sequence(64, m.SEQ_LINE_RESET).hex()
    elif case == "jtag_to_swd":
        x = d.swj_sequence(136, m.SEQ_JTAG_TO_SWD).hex()
    elif case == "jtag_to_dormant":
        x = d.swj_sequence(40, m.SEQ_JTAG_TO_DORMANT).hex()
    elif case == "alert":
        x = d.swj_sequence(224, m.SEQ_DORMANT_TO_SWD).hex()
    else:
        raise SystemExit("unknown case " + case)

    a = d.swj_sequence(224, m.SEQ_DORMANT_TO_SWD)
    r1 = d.read_dpidr()
    print("case=%-18s r0=%s\n  X=%s alert=%s\n  r1=%s" % (case, r0, x, a.hex(), r1))
finally:
    d.close()
