#!/usr/bin/env python3
"""WCH-LinkE online IAP helper.

Use it to flash a WCH-LinkE (CH32V305) app image over the probe's own USB
connection, without the vendor GUI:

    python linke_iap.py status
    python linke_iap.py roundtrip          # app -> IAP -> app, no flash write
    python linke_iap.py flash FIRMWARE.bin

Requirements:  pip install pyusb libusb
  (the "libusb" package ships a libusb-1.0 DLL, so no system libusb needed on
   Windows; the CH375 DLL is part of the WCH driver / WCH-LinkUtility install)

The LinkE application is reached over CMSIS-DAP/WinUSB (1a86:8012,
bulk EP 0x02 OUT / 0x83 IN).  Command 81 0f 01 01 asks it to reboot into
the WCH ISP/IAP loader (4348:55e0).  That loader is bound to the WCH
CH375WDM driver, so it is accessed through CH375DLL64.DLL rather than
libusb.

If the application is dead, hold the IAP/BOOT button while plugging the probe
in: it then enumerates directly as 4348:55e0 and `flash` still works.

Protocol reverse engineered by cjacker/wlink-iap (see doc/iap-protocol.txt):
  erase app : 81 02 00 00              -> 00 00
  write     : 80 <len> <off_lo> <off_hi> <data...> -> 00 00
  verify    : 82 <len> <off_lo> <off_hi> <data...> -> 00 00
  quit IAP  : 83 02 00 00
"""

import ctypes
import os
import sys
import time

import usb.core
import usb.util
import usb.backend.libusb1 as libusb1
import libusb

DLL = str(libusb._platform.DLL_PATH)
BACKEND = libusb1.get_backend(find_library=lambda name: DLL)

APP_VID, APP_PID = 0x1A86, 0x8012
IAP_VID, IAP_PID = 0x4348, 0x55E0

APP_EP_OUT, APP_EP_IN = 0x02, 0x83
IAP_EP_OUT, IAP_EP_IN = 2, 2      # CH375 pipe numbers (1..8), direction is by API

CH375 = ctypes.WinDLL("CH375DLL64.DLL")
CH375.CH375OpenDevice.argtypes = [ctypes.c_uint32]
CH375.CH375OpenDevice.restype = ctypes.c_uint32
CH375.CH375CloseDevice.argtypes = [ctypes.c_uint32]
CH375.CH375CloseDevice.restype = None
CH375.CH375SetTimeout.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
CH375.CH375SetTimeout.restype = ctypes.c_uint32
CH375.CH375GetDeviceDescr.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
CH375.CH375GetDeviceDescr.restype = ctypes.c_uint32
CH375.CH375GetConfigDescr.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
CH375.CH375GetConfigDescr.restype = ctypes.c_uint32
CH375.CH375WriteEndP.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
CH375.CH375WriteEndP.restype = ctypes.c_uint32
CH375.CH375ReadEndP.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
CH375.CH375ReadEndP.restype = ctypes.c_uint32

INVALID = 0xFFFFFFFF


def log(*a):
    print(*a, flush=True)


def find_dev(vid, pid):
    return usb.core.find(idVendor=vid, idProduct=pid, backend=BACKEND)


def app_open():
    dev = find_dev(APP_VID, APP_PID)
    if dev is None:
        raise SystemExit("WCH-LinkE application (1a86:8012) not found")
    dev.set_configuration()
    usb.util.claim_interface(dev, 0)
    return dev


def app_cmd(dev, payload, length=64, timeout=1500):
    dev.write(APP_EP_OUT, bytes(payload), timeout)
    try:
        return bytes(dev.read(APP_EP_IN, length, timeout))
    except usb.core.USBTimeoutError:
        return b""


def app_info(dev):
    r = app_cmd(dev, [0x81, 0x0D, 0x01, 0x01], 7)
    log("  app info response:", r.hex(" ") if r else "(timeout)")
    if len(r) >= 7:
        kind = {1: "WCH-Link(CH549)", 2: "WCH-LinkE(CH32V305)",
                0x12: "WCH-LinkE(CH32V305)", 3: "WCH-LinkS(CH32V203)",
                5: "WCH-LinkB(CH32V208)", 0x85: "WCH-LinkB(CH32V208)"}.get(r[5], "?")
        log("  type=%s firmware=v%d.%d" % (kind, r[3], r[4]))
    return r


def app_close(dev):
    try:
        usb.util.release_interface(dev, 0)
    except Exception:
        pass
    try:
        usb.util.dispose_resources(dev)
    except Exception:
        pass


def wait_usb(vid, pid, seconds=20.0):
    t0 = time.time()
    while time.time() - t0 < seconds:
        d = find_dev(vid, pid)
        if d is not None:
            return d, time.time() - t0
        time.sleep(0.2)
    return None, time.time() - t0


def switch_to_iap():
    dev = app_open()
    try:
        log("[1] app info")
        app_info(dev)
        log("[2] switch to IAP")
        dev.write(APP_EP_OUT, bytes([0x81, 0x0F, 0x01, 0x01]), 1500)
    finally:
        app_close(dev)
    d, dt = wait_usb(IAP_VID, IAP_PID, 20)
    if d is None:
        raise SystemExit("IAP device 4348:55e0 did not appear after switch")
    log("    IAP device appeared after %.1f s" % dt)
    return d


def open_ch375():
    for i in range(8):
        h = CH375.CH375OpenDevice(i)
        if h != INVALID:
            CH375.CH375SetTimeout(i, 3000, 3000)
            log("    CH375OpenDevice(%d) -> 0x%08x" % (i, h))
            return i
    raise SystemExit("CH375OpenDevice failed for indexes 0..7")


def ch375_descriptor(idx):
    buf = (ctypes.c_ubyte * 64)()
    n = ctypes.c_uint32(64)
    ok = CH375.CH375GetDeviceDescr(idx, buf, ctypes.byref(n))
    data = bytes(buf[:n.value])
    log("    GetDeviceDescr ok=%d len=%d %s" % (ok, n.value, data.hex(" ")))
    if len(data) >= 12:
        log("    idVendor=0x%04x idProduct=0x%04x bcdDevice=0x%04x" %
            (int.from_bytes(data[8:10], "little"),
             int.from_bytes(data[10:12], "little"),
             int.from_bytes(data[12:14], "little")))
    return data


def ch375_read(idx, ep, size=64, timeout=3000):
    buf = (ctypes.c_ubyte * 64)()
    n = ctypes.c_uint32(size)
    ok = CH375.CH375ReadEndP(idx, ep, buf, ctypes.byref(n))
    data = bytes(buf[:n.value])
    return bool(ok), data


def ch375_write(idx, ep, data):
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    n = ctypes.c_uint32(len(data))
    ok = CH375.CH375WriteEndP(idx, ep, buf, ctypes.byref(n))
    return bool(ok), n.value


def iap_quit(idx):
    ok, n = ch375_write(idx, IAP_EP_OUT, bytes([0x83, 0x02, 0x00, 0x00]))
    log("    quit write ok=%d n=%d" % (ok, n))
    CH375.CH375CloseDevice(idx)
    d, dt = wait_usb(APP_VID, APP_PID, 20)
    if d is None:
        raise SystemExit("application 1a86:8012 did not return after quit")
    log("    application returned after %.1f s" % dt)
    return d


def iap_cmd(idx, payload, reply=2, what=""):
    ok, n = ch375_write(idx, IAP_EP_OUT, payload)
    if not ok or n != len(payload):
        raise SystemExit("%s: write failed ok=%d n=%d/%d" % (what, ok, n, len(payload)))
    time.sleep(0.001)
    ok, data = ch375_read(idx, IAP_EP_IN, 64)
    if not ok:
        raise SystemExit("%s: read failed" % what)
    if len(data) < reply:
        raise SystemExit("%s: short reply %s" % (what, data.hex(" ")))
    if data[:reply] != b"\x00" * reply:
        raise SystemExit("%s: NAK/error reply %s" % (what, data.hex(" ")))
    return data


def flash_file(path):
    fw = open(path, "rb").read()
    log("firmware: %s (%d bytes, %d chunks)" % (path, len(fw), (len(fw) + 59) // 60))
    if len(fw) < 1024 or len(fw) > 0x40000:
        raise SystemExit("unexpected firmware size")

    log("=== switch app -> IAP ===")
    switch_to_iap()
    log("=== open via CH375 driver ===")
    idx = open_ch375()
    try:
        ch375_descriptor(idx)

        log("[3] erase application flash")
        iap_cmd(idx, bytes([0x81, 0x02, 0x00, 0x00]), 2, "erase")
        log("    erase OK")

        log("[4] download")
        t0 = time.time()
        off = 0
        while off < len(fw):
            chunk = fw[off:off + 60]
            pkt = bytes([0x80, len(chunk), off & 0xff, (off >> 8) & 0xff]) + chunk
            iap_cmd(idx, pkt, 2, "write@%#x" % off)
            off += len(chunk)
            if off % (60 * 64) == 0 or off >= len(fw):
                log("    %6d/%d bytes (%.1f%%)" % (off, len(fw), 100.0 * off / len(fw)))
        log("    download OK in %.1f s" % (time.time() - t0))

        log("[5] verify")
        t0 = time.time()
        off = 0
        while off < len(fw):
            chunk = fw[off:off + 60]
            pkt = bytes([0x82, len(chunk), off & 0xff, (off >> 8) & 0xff]) + chunk
            iap_cmd(idx, pkt, 2, "verify@%#x" % off)
            off += len(chunk)
            if off % (60 * 64) == 0 or off >= len(fw):
                log("    %6d/%d bytes (%.1f%%)" % (off, len(fw), 100.0 * off / len(fw)))
        log("    verify OK in %.1f s" % (time.time() - t0))

        log("[6] quit IAP")
        d = iap_quit(idx)
        idx = None
        app_close(d)
    finally:
        if idx is not None:
            try:
                CH375.CH375CloseDevice(idx)
            except Exception:
                pass

    log("=== reopen application ===")
    dev = app_open()
    try:
        app_info(dev)
        # bcdDevice is the only reliable version marker on WCH firmware.
        log("    bcdDevice=0x%04x" % dev.bcdDevice)
    finally:
        app_close(dev)
    log("FLASH OK")


def status():
    dev = app_open()
    try:
        log("bcdDevice=0x%04x" % dev.bcdDevice)
        app_info(dev)
    finally:
        app_close(dev)


def roundtrip():
    log("=== switch app -> IAP ===")
    switch_to_iap()
    log("=== open via CH375 driver ===")
    idx = open_ch375()
    try:
        ch375_descriptor(idx)
        log("=== quit IAP -> app ===")
    finally:
        # iap_quit closes the handle
        pass
    d = iap_quit(idx)
    app_close(d)
    log("=== reopen app and verify ===")
    status()
    log("ROUNDTRIP OK")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1].lower()
    if cmd == "roundtrip":
        roundtrip()
    elif cmd == "status":
        status()
    elif cmd == "flash":
        if len(sys.argv) < 3:
            raise SystemExit("usage: python linke_iap.py flash FIRMWARE.bin")
        flash_file(sys.argv[2])
    else:
        raise SystemExit("unknown command: " + cmd)
