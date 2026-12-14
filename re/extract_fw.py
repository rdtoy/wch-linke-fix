#!/usr/bin/env python3
"""Extract the WCH-LinkE application image from a combined IAP update image.

WCH ships firmware two ways:

  FIRMWARE_CH32V305.bin      the app image alone   -> flash this at 0x08002000
  WCH-LinkE-APP-IAP.bin      app + IAP loader      -> app starts at offset 0x2000

Both are the raw bytes the IAP loader writes, so the app file is simply
`combined[0x2000:]`.  Byte-identical for every version checked (v2.7, v2.8,
v2.9, v2.23) against the standalone app files.

Usage
-----
    python extract_fw.py WCH-LinkE-APP-IAP.bin [-o FIRMWARE_CH32V305.bin]
    python extract_fw.py WCH-LinkE-APP-IAP.bin --compare FIRMWARE_CH32V305.bin

The app image is linked at 0x2000 and runs from 0x08002000, so
`linked = file_offset + 0x2000` (file offset 0 == 0x2000).
"""
import argparse
import hashlib
import os
import sys

APP_OFFSET = 0x2000


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("combined", help="WCH-LinkE-APP-IAP.bin (app + IAP loader)")
    ap.add_argument("-o", "--output",
                    help="output app image (default: <input stem>_app.bin)")
    ap.add_argument("--offset", default=str(APP_OFFSET),
                    help="app offset in the combined image (default 0x2000)")
    ap.add_argument("--compare", metavar="APP",
                    help="compare the extracted part with an existing app image")
    args = ap.parse_args()

    off = int(args.offset, 0)
    data = open(args.combined, "rb").read()
    if len(data) <= off:
        sys.exit("%s is only %d bytes, no data at offset %#x"
                 % (args.combined, len(data), off))
    app = data[off:]

    print("combined : %s (%d bytes)" % (args.combined, len(data)))
    print("offset   : %#x" % off)
    print("app      : %d bytes, sha256 %s" % (len(app), hashlib.sha256(app).hexdigest()))

    if args.compare:
        other = open(args.compare, "rb").read()
        same = other == app
        print("compare  : %s (%d bytes) -> %s"
              % (args.compare, len(other), "IDENTICAL" if same else "DIFFERENT"))
        if not same:
            n = min(len(other), len(app))
            diff = next((i for i in range(n) if other[i] != app[i]), n)
            print("           first difference at offset %#x" % diff)

    out = args.output or (os.path.splitext(args.combined)[0] + "_app.bin")
    open(out, "wb").write(app)
    print("wrote    : %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
