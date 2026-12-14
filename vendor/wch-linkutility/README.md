# Vendor files — WCH-LinkUtility

Unmodified copies of the files this fix depends on, taken from a
**WCH-LinkUtility 3.2.0.0** installation (firmware pack `v40`, files dated
2026-09-14 / 2026-09-21). They are kept here so the analysis in `docs/` can be
reproduced exactly: every address, hash and byte offset in this repository is
relative to these images.

Everything in this directory is © WCH (Nanjing Qinheng Microelectronics) and is
**not** covered by this repository's MIT license. It is redistributed unchanged
for interoperability and reproducibility only — if you redistribute the
repository, check WCH's terms first, or drop this directory and obtain the same
files from <https://www.wch.cn/downloads/WCH-LinkUtility_ZIP.html>.

## Firmware_Link/

| File | Size | SHA256 |
|---|---|---|
| `FIRMWARE_CH32V305.bin` | 99388 | `acff78ad06feea305f341081c7ba166f9b4e90028dcfda0b11dde58624201e3b` |
| `WCH-LinkE-APP-IAP.bin` | 107580 | `0574b481202829b5498d09ceb2d95790f21a731765d61bda270d6a1a56a6d535` |
| `firmware_version.txt` | 3 | `7f99454e9601b52cd503486b508cb1727c9b1284cee9b98601a7ae30453cdd1e` |
| `wchlink.wcfg` | 121 | `93509e66a175af1c41825b6071fbc6d542a5f3dee1ee09609bbbf276cf605764` |
| `FIRMWARE_CH32V203.bin` | 28100 | `422c7f2913189e46276b0d08b7dba58017d303b474c877913b76ba1bce2cfa9a` |
| `FIRMWARE_CH32V208.bin` | 114264 | `5c59f42e7d14b4681de89e35860a36915a89a099fdafedba236c622d84152bc8` |
| `FIRMWARE_CH549.bin` | 42712 | `2f198a4512f9c43dfd7381e0e50ca1c5a52e4022abbdd5ccf1e234185fda81d9` |
| `FIRMWARE_DAP_CH549.bin` | 24662 | `b6a789840353b30115f9f6f63b7213efa066d1a78be4d224337e50090fe428a6` |
| `WCH-DAPLink_APP_IAP.bin` | 36292 | `9f15875eb4ec27b738b33164e5c49b57dd7f88646fa956886a12c567247426da` |
| `WCH-LinkW-APP-IAP.bin` | 122456 | `458a037fcc4cde92a7dbca620cd4f45692711a09166249f82298ddf90c426f9b` |
| `WCH-Link_APP_IAP_ARM.bin` | 27734 | `3cf143a3b6061e8f6a4ca7ee809fffe007219cad062adca259d245f996662284` |
| `WCH-Link_APP_IAP_RV.bin` | 45784 | `eee8b4709ad5080a84ac2da80fbdbea868a64bb280f2ed80943f005c50463cba` |

What matters for this fix:

- **`FIRMWARE_CH32V305.bin`** — the WCH-LinkE (CH32V305) *application* image,
  firmware **v2.23** (`bcdDevice=0x0223`). This is the input of
  `firmware-patch/wch_swjfix_patch.py`, and the SHA256 above is the
  `orig sha256` shown by the patcher.
- **`WCH-LinkE-APP-IAP.bin`** — the combined update image (IAP loader +
  application). The app is simply its tail from offset `0x2000`:

  ```powershell
  python re/extract_fw.py vendor/wch-linkutility/Firmware_Link/WCH-LinkE-APP-IAP.bin `
         --compare vendor/wch-linkutility/Firmware_Link/FIRMWARE_CH32V305.bin
  # -> compare : ... -> IDENTICAL
  ```

- The other `*.bin` files belong to the different probe models the same utility
  can update (LinkB CH32V208, LinkS/LinkD CH32V203, Link CH549, WCH-DAPLink, …).
  The patcher's anchors are version-independent, but only the CH32V305 lineage
  has actually been exercised, so treat the rest as untested input.

`wchlink.wcfg` is the utility's version bookkeeping (it records the bundled
firmware revisions) and `firmware_version.txt` contains `v40`, i.e. firmware
pack 4.0.

## Doc/

| File | Pages | SHA256 |
|---|---|---|
| `WCH-LinkUserManual-EN.pdf` | 29 | `32bbaf2bf16e9c9450abc8e3d308ab29df08e5b8439d11b69936c933e6ff3736` |
| `WCH-LinkUserManual.pdf` | — | `775368592fc067c0fe372fbd6d942dfa983441d7fe41c6f6c0b9da1734392346` |
| `WCH-Link使用说明.pdf` | 24 | `1ca6897d1a22224c165acdd287450fbbd016782c350ac274b179789e9d16dc47` |

The English manual is the most useful one for the CMSIS-DAP command set and the
pinout; the Chinese manual is the current edition. `WCH-LinkUserManual.pdf` is
the older 2023 revision and is kept only for completeness.

## Not copied

`WCH-LinkUtility.exe`, the two driver installers in `Drv_Link/` and
`McuCompilerDll.dll` are needed only to run the vendor GUI and to get the probe
into IAP mode. `tools/linke_iap.py` does the latter over USB without them, so
those files are intentionally omitted; download the utility from WCH if you need
them.
