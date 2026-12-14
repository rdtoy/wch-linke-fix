# wch-linke-fix

Fix SWD debugging with a WCH-LinkE (`1a86:8012`, CH32V305) on Raspberry Pi
RP2040 / RP2350 targets — by patching the probe firmware itself, so neither
OpenOCD nor your per-project VS Code configuration needs to change.

修复用 WCH-LinkE（CH32V305）调试 RP2040 / RP2350 时的冷启动失败问题，
做法是**直接给探针固件打补丁**，因此 OpenOCD 和项目配置都不需要改。

---

## The two problems / 两个问题

**A. Cold-boot SWD failure (firmware v2.8 … v2.23)**

An RP2350 that was just powered up sits with its SWD debug port in `DORMANT`.
The host reads `DPIDR`, the transfer fails (expected), and from then on the
LinkE firmware leaves `PA13`/SWDIO as an **input**. The 224-bit
`DORMANT -> SWD` selection alert is then clocked out with SWDIO floating, the
target never sees it, and OpenOCD gives up:

```
Error: Error connecting DP: cannot read IDR
```

Only a new `DAP_Connect` recovers, because that is the one CMSIS-DAP command
whose SWD branch re-runs the pin-init routine.

**B. Serial monitor breaks the probe (firmware v2.7 and older)**

Any `SET_CONTROL_LINE_STATE` on the probe's CDC port (i.e. what VS Code's
Serial Monitor does when it opens the port) stalls the control endpoint:

```
Warn : could not read product string for device 0x1a86:0x8012: Pipe error
Error: unable to find a matching CMSIS-DAP device
```

Versions v2.8+ fixed B but introduced A. **v2.23 + the SWJ patch is the first
combination that is fine in both cases.**

| Firmware | Serial open + `set(DTR,RTS)`, then debug | Cold boot (DORMANT) |
|---|---|---|
| v2.7 | ❌ `Pipe error` | ✅ |
| v2.8 / v2.9 / v2.15 / v2.23 | ✅ | ❌ |
| **v2.23 + SWJ patch** | ✅ | ✅ |

## The fix / 修复方式

`DAP_SWJ_Sequence` in firmware v2.8+ calls the bit-stream emitter without
re-initialising the SWD pins. The patch retargets that one `jal` through a
40-byte trampoline that calls the same pin-init routine `DAP_Connect` uses, and
then tail-calls the emitter — the exact equivalent of OpenOCD's
`cmsis-dap quirk`, but inside the probe.

```
jal ra, <pin_init>  ->  ...  ->  jal x0, <emitter>
```

Nothing about SWD timing or clocking changes; the pins are simply restored to
push-pull output before every sequence.

Details: [`docs/root-cause.md`](docs/root-cause.md) ·
Patch pipeline: [`docs/firmware-patch-guide.md`](docs/firmware-patch-guide.md)

## Quick start / 快速开始

```powershell
pip install capstone pyusb libusb

# 1. official app image: the v2.23 one is bundled in this repository
python re/extract_fw.py vendor/wch-linkutility/Firmware_Link/WCH-LinkE-APP-IAP.bin -o FIRMWARE_CH32V305.bin
python re/extract_fw.py vendor/wch-linkutility/Firmware_Link/WCH-LinkE-APP-IAP.bin `
       --compare vendor/wch-linkutility/Firmware_Link/FIRMWARE_CH32V305.bin   # -> IDENTICAL

# 2. analyse (no file written), then patch
python firmware-patch/wch_swjfix_patch.py FIRMWARE_CH32V305.bin --check
python firmware-patch/wch_swjfix_patch.py FIRMWARE_CH32V305.bin -o FIRMWARE_CH32V305_swjfix.bin

# 3. flash it into the probe over its own USB connection
python tools/linke_iap.py flash FIRMWARE_CH32V305_swjfix.bin
python tools/linke_iap.py status
```

The patcher finds the three anchors by **code shape**, not by hard-coded
addresses, and refuses to write anything if the image does not match. It was
verified against v2.7 (correctly declines: no such bug), v2.8, v2.9 and v2.23 —
for v2.23 the output is byte-identical to the image that was flashed and
validated on hardware.

### Verified on hardware / 实机验证

With a completely stock OpenOCD (`rp2350.cfg` unpatched), after forcing the
target into DORMANT and poisoning the CMSIS-DAP connection with a failed
transfer:

| Check | Result |
|---|---|
| Stock OpenOCD connect | `SWD DPIDR 0x4c013477 DPv3`, both cores `Examination succeed`, repeatable |
| VS Code serial monitor equivalent open first (`set(DTR,RTS)`) | same result, no `Pipe error` |
| `adapter speed 5000` + `reset init` + flash ID | normal (RP2350 rev3 / p25q32) |
| Same probe on an RP2040 target | both M0+ cores, `reset init`, flash ID — normal |
| Probe enumeration after flashing | `bcdDevice=0x0223`, `CMSIS-DAP: FW Version = 2.0.0` |

## Repository layout

```
docs/root-cause.md              problem analysis, evidence, verification log
docs/firmware-patch-guide.md    how to patch a firmware image (and re-patch future ones)
firmware-patch/wch_swjfix_patch.py   version-independent patcher (RISC-V, capstone)
tools/linke_iap.py              flash / verify / status over IAP (CH375 + WinUSB)
tools/dap_swd2.py               minimal CMSIS-DAP client used by the debug scripts
tools/wake_only.py              force the target into SWD DORMANT (reproduce the bug)
tools/dap_probe_state.py        which DAP command clears the poisoned state
tools/hold_serial.js            emulate the VS Code serial monitor's DTR/RTS handling
re/                             small reverse-engineering helpers for FHO/CH32V images
vendor/wch-linkutility/         unmodified vendor firmware images and PDF manuals
host-openocd/wch_linke_openocd_patch.ps1   legacy host-side workaround (not needed any more)
```

## Vendor files / 附带原厂文件

`vendor/wch-linkutility/` holds **unmodified** copies of the firmware pack
(`v40`) and manuals from WCH-LinkUtility 3.2.0.0 — the v2.23 LinkE app, the
combined IAP image, the other probe models' images, and the PDF manuals. They
are © WCH and **not** MIT-licensed; they are included so that every address,
offset and hash in `docs/` can be reproduced. Details and per-file hashes:
[`vendor/wch-linkutility/README.md`](vendor/wch-linkutility/README.md).

| Image | Size | SHA256 |
|---|---|---|
| `FIRMWARE_CH32V305.bin` (official v2.23 app) | 99388 | `ACFF78AD06FEEA305F341081C7BA166F9B4E90028DCFDA0B11DDE58624201E3B` |
| `FIRMWARE_CH32V305_swjfix.bin` (patcher output) | 99428 | `5EF4DC43F43F2FB1955DC6C7BD6802859248CD979A158EBBB5754A8BF8D3B5C9` |

The patched image is deliberately not committed — regenerate it with the
patcher, the result is byte-for-byte reproducible.

## Caveats / 注意事项

- Only SWD is covered; JTAG was not tested.
- The patcher assumes SWD is bit-banged on GPIOA. A future firmware that uses a
  hardware SWD/SPI peripheral would need new anchors (the script says so).
- Flashing over IAP erases the whole app region, so a vendor upgrade simply
  removes the patch — no incompatible leftovers.
- If the application ever fails to boot, hold the IAP/BOOT button while plugging
  the probe in; it enumerates as `4348:55e0` and `tools/linke_iap.py flash` still works.
- Not affiliated with WCH or Raspberry Pi. Use at your own risk.

## License

MIT — see [LICENSE](LICENSE).
