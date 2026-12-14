# WCH-LinkE 调试 RP2040 / RP2350 问题分析与修复

自制的 WCH-LinkE（CH32V305，USB `1a86:8012`）在两种场景下会让 SWD 调试失败：

1. **目标真正冷启动**（目标板断电再上电后，RP2350 的 SWD-DP 处于 DORMANT 状态）时，
   OpenOCD 报 `Error connecting DP: cannot read IDR`；
2. 先打开 VS Code 串口监视器（会对 CDC 端口执行 `SET_CONTROL_LINE_STATE`），
   再启动调试时，OpenOCD 报 `Pipe error` / `unable to find a matching CMSIS-DAP device`。

两者其实是**两个独立**的探针固件 bug，出问题的版本区间也不一样。

## 结论

- 探针固件：**官方 v2.23 + SWJ 补丁**，见 [`docs/firmware-patch-guide.md`](firmware-patch-guide.md)。
- OpenOCD 侧：保持原厂 `rp2350.cfg`，不需要任何本地补丁。
- 项目侧：不需要 `.vscode` 唤醒任务，也不需要 `preLaunchTask`。

| 固件 | 串口 `set(DTR/RTS)` 后再连 OpenOCD | 冷启动 DORMANT 恢复 |
|---|---|---|
| v2.7 (`bcdDevice=0x0207`) | ❌ `Pipe error` | ✅ |
| v2.8 / v2.9 / v2.15 / v2.23 | ✅ | ❌ |
| **v2.23 + SWJ 补丁** | ✅ | ✅ |
| v2.23 + OpenOCD quirk 补丁 | ✅ | ✅（旧方案，已被固件补丁取代） |

---

## Bug A — v2.8+ 的 SWD 状态机回归（本仓库的补丁修的就是它）

同一次 CMSIS-DAP 连接中，若先发生过一次失败的 `DAP_Transfer`（DP 处于 DORMANT 时读
DPIDR 必然返回 JUNK，`ackbits=0b111`），SWD 引擎的收尾路径会把 **PA13（SWDIO）留成
输入态**。之后再用 `DAP_SWJ_Sequence` 发送 224 位 `DORMANT-to-SWD` selection alert 时，
SWDIO 处于高阻，报警告根本没被送出去，于是目标一直停在 DORMANT。

`DAP_Connect` 之所以能救回来：它的 SWD 分支每次都调用引脚初始化例程
（PA13/PA14 设为输出推挽并把两条线都拉高，v2.23 中为 `0x18182`）。这也解释了为什么
主机侧"重新 `DAP_Connect`"的 quirk 有效。

固件侧修法：在 `DAP_SWJ_Sequence` 每次发码前调用同一个引脚初始化例程，
等价于 OpenOCD 的 `cmsis-dap quirk`，但发生在探针内部（详见补丁指南）。

### 证据链

- 用 CMSIS-DAP 裸命令逐条试过：`Abort`、`SWJ_Pins`、`SWJ_Clock`、
  `TransferConfigure`、`SWD_Configure`、`Info`、`Delay`、line reset、
  JTAG-to-SWD、JTAG-to-DORMANT、重复发 alert —— **都不能**恢复；
  只有 `DAP_Connect` 能恢复（`tools/dap_probe_state.py` 就是这个矩阵）。
- v2.7 固件在同样条件下原生可用，v2.8 起失效 → 回归发生在 v2.8。
- 反汇编对上了：v2.8+ 的 `DAP_SWJ_Sequence` handler 直接调发码器，途中不再初始化引脚。

## Bug B — v2.7 及更早的 USB CDC 控制请求 bug

只要主机对 CDC 串口执行 `SET_CONTROL_LINE_STATE`（即 Node `serialport` 的
`set({dtr, rts})`，无论电平高低），探针的控制端点就会被 STALL。之后 OpenOCD 枚举报：

```
Warn : could not read product string for device 0x1a86:0x8012: Pipe error
Error: unable to find a matching CMSIS-DAP device
```

只 `open` 而不设置 DTR/RTS 则正常。VS Code 的 Serial Monitor 扩展必然会设置，所以
v2.7 不能用于"先开串口再调试"的场景。该问题在 v2.9 已修复。

> 注意：这与上面 SWD 的 `cannot read IDR` 是**两件不同的事**，不要混为一谈。

---

## 补丁改了什么

完整流程见 [`docs/firmware-patch-guide.md`](firmware-patch-guide.md)；这里只列要点。

镜像布局：文件偏移 `0` = 链接地址 `0x2000`（烧到 `0x08002000`），即
`linked = file_offset + 0x2000`。

一次性改两处（以 v2.23 为例）：

1. 把 `0x16938`（文件 `0x14938`）的 `jal ra, 0x181f6` 改成 `jal ra, 0x1a43c`；
2. 在镜像末尾追加 40 字节 trampoline（链接地址 `0x1a43c`）：

```asm
addi sp, sp, -16
sw   a0, 0(sp)        # 保存位长
sw   a1, 4(sp)        # 保存数据指针
sw   ra, 8(sp)
jal  ra, 0x18182      # SWD 引脚初始化：PA13/PA14 输出、都拉高
lw   a0, 0(sp)
lw   a1, 4(sp)
lw   ra, 8(sp)
addi sp, sp, 16
jal  x0, 0x181f6      # 原样执行发码器
```

`0x18182` 就是 `DAP_Connect` 的 SWD 分支调用的那个引脚初始化例程，所以效果等价于
OpenOCD 的 `cmsis-dap quirk`：**每发一次 SWJ sequence 之前，先把 SWD 引脚恢复成输出态**。
224 位的 alert 因此一定能真正发出去。

为什么不用镜像里的空隙：发码器内部那几段 34 字节的 `c.nop` 是 bit-bang 时序延时，
不是对齐填充，复用会破坏 SWD 时序，所以补丁追加在原镜像末尾（app 区远未用满）。

---

## 验证记录

所有验证都在 **原厂 `rp2350.cfg`**（无本地补丁）下完成：

| 场景 | 结果 |
|---|---|
| `wake_only.py force` 把目标打进 SWD-DORMANT，并让 DPIDR 读失败（复现"探针被污染"） | `SWD DPIDR 0x4c013477 DPv3`，`cm0/cm1 Examination succeed`，连续 2/2 |
| 先打开 CDC 串口并 `set({dtr:true, rts:true})`，再连 | 同样成功，无 `Pipe error` |
| `adapter speed 5000` + `reset init` + 读 flash ID（RP2350 rev3 / p25q32） | 正常，说明补丁不影响调试与烧录速度 |
| 目标换成 RP2040（`DPIDR 0x0bc12477`、Cortex-M0+ ×2） | 同样成功，5 MHz / 100 kHz 均正常 |
| 刷完后探针枚举 | `bcdDevice=0x0223`，`CMSIS-DAP: FW Version = 2.0.0` |

冷启动的自动化代理是"强制 DORMANT + 制造一次失败传输"，它覆盖了 bug 的触发条件；
真正拔插冷启动仍建议物理复测一次：目标板断电再上电 → 打开串口 → 直接启动调试，
预期 `DPIDR 0x4c013477`、双核 `Examination succeed`。

## 刷写

```powershell
# pip install pyusb libusb
python tools\linke_iap.py flash FIRMWARE_CH32V305_v2.23_swjfix.bin
python tools\linke_iap.py status
```

过程是 `app -> IAP (4348:55e0) -> 擦除 / 写入 / 校验 -> 回 app`，最后打印 `FLASH OK`。
IAP 恢复入口是 `81 0f 01 01`；若 app 已崩溃，按住探针的 IAP/BOOT 键上电，它会直接以
`4348:55e0` 枚举，`flash` 仍可用。

## 版本与校验

| 文件 | 大小 | SHA256 |
|---|---|---|
| 官方 v2.23 `FIRMWARE_CH32V305.bin` | 99388 | `ACFF78AD06FEEA305F341081C7BA166F9B4E90028DCFDA0B11DDE58624201E3B` |
| 打补丁后 `FIRMWARE_CH32V305_v2.23_swjfix.bin` | 99428 | `5EF4DC43F43F2FB1955DC6C7BD6802859248CD979A158EBBB5754A8BF8D3B5C9` |

官方文件（WCH-LinkUtility 3.2.0.0，固件包 `v40`）原样收录在
`vendor/wch-linkutility/Firmware_Link/`，WCH 版权、不属于本仓库的 MIT 许可，仅用于复现；
如需自己核对来源，见 `vendor/wch-linkutility/README.md`。

## 回退

- 回官方 v2.23：直接刷官方 `FIRMWARE_CH32V305.bin` 即可（会擦掉末尾的 trampoline，
  枚举仍是 `bcdDevice=0x0223`）。
- 回更早版本：从对应 `WCH-LinkE-APP-IAP.bin` 里按 `0x2000` 偏移取出 app
  （`re/extract_fw.py`）。注意 v2.7 有 Bug B，不能和串口监视器同时用。

## 旧的 OpenOCD 补丁（已不需要，仅作备选）

如果以后又刷回官方固件、暂时不想改固件，可以改主机侧：

```powershell
powershell -ExecutionPolicy Bypass -File host-openocd\wch_linke_openocd_patch.ps1
```

它在 `rp2350.cfg` 末尾包装 `dap init`，仅第一次连接期间启用 `cmsis-dap quirk`
（驱动会在每个非 reset 的 SWJ 序列前重新 `DAP_Connect`），连上后立刻关闭，避免
`packet_count=1` 拖慢后续读写。脚本会备份为同目录 `rp2350.cfg.orig-wch`；恢复原厂
用备份覆盖即可。注意 Pico 扩展的 "Update OpenOCD" 会覆盖该文件，需要重新运行脚本。

## 注意事项

- 固件补丁改的是 `DAP_SWJ_Sequence` 的公共路径；SWD 场景已充分验证，JTAG 未测试。
- 补丁只把引脚恢复成输出态，不改变 SWD 时序和时钟，不需要改任何 launch/task 配置。
- 补丁在镜像末尾追加 40 字节；WCH 官方升级工具会整片擦除 app 区，所以官方升级后
  补丁自动消失，不会留下不兼容状态。
- 本仓库只讨论 SWD；RP2040 不使用 DORMANT，但补丁不影响它与 RP2350 的连接。
