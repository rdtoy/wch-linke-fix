import sys, time
import dap_swd2 as m

SEQ_SWD_TO_DORMANT = bytes([0xff] * 7 + [0xbc, 0xe3])


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "alert"
    d = m.DAP()
    try:
        d.swj_clock(int(sys.argv[2]) if len(sys.argv) > 2 else 1000)
        d.connect(1)
        d.transfer_configure(0, 200, 0)

        if mode == "reset-alert":
            print("line reset:", d.swj_sequence(64, m.SEQ_LINE_RESET).hex())
        elif mode == "alert2":
            pass
        elif mode == "force":
            d.swj_sequence(64, m.SEQ_LINE_RESET)
            print("before:", d.read_dpidr())
            d.swj_sequence(72, SEQ_SWD_TO_DORMANT)
            time.sleep(0.05)
            print("after force:", d.read_dpidr())
            return

        print("alert:", d.swj_sequence(224, m.SEQ_DORMANT_TO_SWD).hex())
        print("dpidr:", d.read_dpidr())
        if mode == "alert2":
            print("alert2:", d.swj_sequence(224, m.SEQ_DORMANT_TO_SWD).hex())
            print("dpidr2:", d.read_dpidr())
    finally:
        d.close()


if __name__ == "__main__":
    main()
