# WCH-LinkE 固件补丁流程（新固件可复用）

适用对象：WCH-LinkE（CH32V305，USB `1a86:8012`）的 app 固件，即
`FIRMWARE_CH32V305.bin`，或从 `WCH-LinkE-APP-IAP.bin` 的 `0x2000` 偏移提取出的 app
（`re/extract_fw.py` 就是做这个的）。

目标：让 `DAP_SWJ_Sequence` 在每次发码前重新初始化 SWD 引脚，修掉
「冷启动时目标处于 SWD-DORMANT，224 位 selection alert 发不出去」的问题，
**不再需要给 OpenOCD 打补丁**。

背景与根因见 [`root-cause.md`](root-cause.md)。

---

## 1. 一键流程（推荐）

```powershell
# 依赖：pip install capstone pyusb libusb
$py = "python"

# 0) 拿到官方 app 镜像（三选一）
#    - 本仓库已带：vendor/wch-linkutility/Firmware_Link/FIRMWARE_CH32V305.bin
#    - 或从 WCH-LinkUtility 安装目录 / WCH 官网获取
#    - 或用 re\extract_fw.py 从 WCH-LinkE-APP-IAP.bin 提取
& $py re\extract_fw.py vendor\wch-linkutility\Firmware_Link\WCH-LinkE-APP-IAP.bin `
       -o FIRMWARE_CH32V305.bin

# 1) 先只分析，不改文件：打印找到的 handler / emitter / pin-init
& $py firmware-patch\wch_swjfix_patch.py FIRMWARE_CH32V305.bin --check

# 2) 生成补丁后的 bin（默认输出到同目录 *_swjfix.bin）
& $py firmware-patch\wch_swjfix_patch.py FIRMWARE_CH32V305.bin -o FIRMWARE_CH32V305_swjfix.bin

# 3) 烧进探针
& $py tools\linke_iap.py flash FIRMWARE_CH32V305_swjfix.bin
& $py tools\linke_iap.py status
```

脚本会自动完成：定位 `DAP_SWJ_Sequence` → 定位位流发码器 → 定位 SWD 引脚初始化例程
→ 在镜像末尾追加 trampoline → 改一处 `jal` → 重新反汇编自检 → 输出新 bin 和 SHA256。

脚本在以下情况会拒绝执行（避免打错）：

- 找不到唯一的 `DAP_SWJ_Sequence` handler；
- 调用点不是 `jal ra, ...`；
- 找不到可以链接到 `DAP_Connect` 的引脚初始化例程；
- 目标看起来已经被补过（`jal` 指向已追加的 trampoline，或指向镜像外）；
- 补丁后镜像超过 app 区大小（默认 `0x20000`）。

需要人工指定地址时：

```powershell
& $py firmware-patch\wch_swjfix_patch.py FIRMWARE.bin --call-site 0x16938 --pin-init 0x18182
```

---

## 2. 脚本靠什么定位（为什么换版本还能用）

三个锚点都对应 **CMSIS-DAP 协议语义**，而不是某个编译器版本的产物：

| 锚点 | 代码特征 | v2.23 中的地址 |
|---|---|---|
| SWJ handler | `lbu rD, 1(rS)` → 条件跳转 → `li rD, 0xff` → 若干指令 → `jal ra, E` | `lbu 0x1692a`，`jal 0x16938` |
| 发码器 E | 目标函数附近有 `lui r, 0x40011` + `sw ..., 0x10(port)` / `0x14(port)`（GPIOA 置位/清位） | `E = 0x181f6` |
| 引脚初始化 P | `lui r, 0xf1000` 之前有 `lw r, -0x7fc(r)`（GPIOA CFGHR 读改写） | `P = 0x18182` |
| DAP_Connect | `lbu r, 1(...)` 后分别与 `1`、`2` 比较（transport = SWD / JTAG），并 `jal P` | `0x15928` |

其中：

- `li 0xff` 对应 CMSIS-DAP 规范里 "bit_count = 0 表示 256 位" 的转换；
- `cmp 1 / cmp 2` 对应 `DAP_Connect(1=SWD, 2=JTAG)`；
- `0x40010800` 是 CH32V305 的 GPIOA，PA13/PA14 被固件当作 SWDIO/SWCLK 位翻转；
- `jal ra, E` 在整个固件里**唯一**，所以发射器与调用点都能唯一定位。

### 已经验证的版本

| 固件 | handler `lbu` | 调用点 | 发码器 E | 引脚初始化 P | 结果 |
|---|---|---|---|---|---|
| v2.7 | `0xf4f8` | `0xf506` | `0x1013e` | 无法从 DAP_Connect 链接（结构不同） | **无此 bug，不打补丁** |
| v2.8 | `0xfc3a` | `0xfc48` | `0x113ae` | `0x1133a` | 识别成功 |
| v2.9 | `0x125f6` | `0x12604` | `0x13e6a` | `0x13df6` | 识别成功 |
| v2.23 | `0x1692a` | `0x16938` | `0x181f6` | `0x18182` | 识别成功，输出与实机验证过的 bin **逐字节一致** |

> v2.7 检测失败是预期行为：它的 `DAP_Connect` 不调用引脚初始化，因为它本来就没有这个
> 回归 bug。**先用原厂固件测一次冷启动**，如果已经正常就不要打补丁。

补丁固件已在 **RP2350** 与 **RP2040** 两种目标上验证
（`DPIDR 0x4c013477` / `0x0bc12477`，双核 `Examination succeed`，5 MHz 与 100 kHz 均正常），
说明补丁与目标芯片型号无关。

---

## 3. 补丁改了什么

镜像布局：文件偏移 `0` = 链接地址 `0x2000`（烧到 `0x08002000`），即
`linked = file_offset + 0x2000`。

### 3.1 改调用点

把 SWJ handler 里那条调用发码器的 `jal ra, E` 改成 `jal ra, T`（T = 追加的 trampoline）。

以 v2.23 为例：`0x16938`（文件 `0x14938`）

```
ef 10 f0 0b    jal ra, 0x181f6     ->     ef 30 50 30    jal ra, 0x1a43c
```

### 3.2 在镜像末尾追加 trampoline

v2.23 追加在链接地址 `0x1a43c`（文件 `0x1843c`），共 40 字节：

```asm
addi sp, sp, -16
sw   a0, 0(sp)        # 保存位长
sw   a1, 4(sp)        # 保存数据指针
sw   ra, 8(sp)
jal  ra, 0x18182      # <-- 每次发码前重新初始化 SWD 引脚
lw   a0, 0(sp)
lw   a1, 4(sp)
lw   ra, 8(sp)
addi sp, sp, 16
jal  x0, 0x181f6      # 原样进入发码器（尾调用）
```

效果：等价于 OpenOCD 的 `cmsis-dap quirk`（每个非 reset 的 SWJ 序列前重新
`DAP_Connect`），但发生在探针内部，主机侧不需要任何改动。

为什么追加到末尾而不是塞进空隙：发码器内部那些 34 字节的 `c.nop` 是 bit-bang
时序延时，不是对齐填充，复用会破坏时序。app 区（`0x08002000 ~ 0x08020000`）末尾通常
还有几 KB 空闲，追加 40 字节是安全的。

---

## 4. 自动识别失败时的手工流程

### 4.1 准备

```powershell
pip install capstone          # 需要 5.x
python -c "import capstone; print(capstone.__version__)"
```

反汇编浏览（`FW` 环境变量指定镜像）：

```powershell
$env:FW = "FIRMWARE.bin"
python re\re_show.py 16900-16960      # 打印链接地址区间
python re\re_show.py 18180-18200
```

`re_show.py` 会把分支操作数换算成绝对地址，方便跟踪。

其它探索脚本：

- `re/re_autoanchor.py`：列举发码器 / handler 候选和 CFGHR 引脚初始化候选；
- `re/re_autoconnect.py`：列举 `DAP_Connect` 形态的函数及其 `jal` 目标；
- `re/re_tablescan2.py`：扫描"连续代码指针表"，用于人工交叉验证命令表；
- `re/re_callers.py`：列出某个地址的所有直接调用者。

这几个脚本都接受命令行参数或 `FW` 环境变量指定镜像；不带参数时脚本内列出的默认文件名
只是历史调试用的，按提示传参即可。

### 4.2 找 SWJ handler

在反汇编里找这样的形状：

```
lbu   rD, 1(rS)          # 读 bit_count
bnez  rD, +N
li    rD, 0xff           # 0 表示 256 位
...
jal   ra, E              # 调用发码器
```

判据：`0xff` 常量 + `lbu ...,1(...)` + 条件跳转三件套在整份固件里通常唯一。
得到的 `jal` 地址就是 `--call-site`。

### 4.3 找引脚初始化 P

找 GPIOA CFGHR（`0x40010800` 的 `0x04` 偏移）的读改写：

```
lui   r, 0x40011
lw    rX, -0x7fc(r)      # CFGHR
lui   rY, 0xf1000        # 掩码 0xf0ffffff
addi  rY, rY, -1
and   rX, rX, rY
sw    rX, -0x7fc(r)
...
lui   rY, 0x3000         # 设 MODE=11（输出）
or    rX, rX, rY
sw    rX, -0x7fc(r)
lui   rZ, 4
sw    rZ, -0x7f0(r)      # BSHR，把时钟/数据拉高
```

`0xf1000` 这个掩码是特征。把它所在的函数入口（通常是往上最近的 `jal` 目标）作为
`--pin-init`。再用 `re/re_autoconnect.py` 确认这个入口确实被 `DAP_Connect`
（`lbu transport` + `cmp 1` + `cmp 2`）调用。

### 4.4 手工覆盖并生成

```powershell
python firmware-patch\wch_swjfix_patch.py FIRMWARE.bin `
       --call-site 0xXXXX --pin-init 0xYYYY -o FIRMWARE_swjfix.bin
```

脚本仍会做字节断言和反汇编自检。

### 4.5 手工复核输出

```powershell
$env:FW = "FIRMWARE_swjfix.bin"
python re\re_show.py 16930-16940      # 调用点应 jal 到镜像末尾
python re\re_show.py 1a43c-1a470      # trampoline：jal 到 P，尾跳回 E
```

---

## 5. 烧写与验证

### 5.1 烧写

```powershell
python tools\linke_iap.py flash FIRMWARE_swjfix.bin
python tools\linke_iap.py status
```

最后应看到 `FLASH OK` 和 `bcdDevice=0x....`。

### 5.2 复现冷启动（自动化代理）

```powershell
# 把目标打进 SWD-DORMANT，并制造一次失败的 DPIDR 读（即“污染”探针）
python tools\wake_only.py force

# 用原厂 target 配置连接，不应再报 cannot read IDR
$ocd = "$env:USERPROFILE\.pico-sdk\openocd\<version>\openocd.exe"
$scripts = "$env:USERPROFILE\.pico-sdk\openocd\<version>\scripts"
& $ocd -d2 -s $scripts -f interface/cmsis-dap.cfg -f target/rp2350.cfg -c "init; shutdown" 2>&1 |
    Select-String "DPIDR|Examination|cannot read"
```

`<version>` 用本机 `.pico-sdk\openocd` 下实际存在的目录名（撰写时为 `0.12.0+dev`）。

预期：

```
Info : SWD DPIDR 0x4c013477 DPv3
Info : [rp2350.cm0] Examination succeed
Info : [rp2350.cm1] Examination succeed
```

> `wake_only.py` 通过 RP 的 SIO 寄存器把目标打进 DORMANT，所以只能在目标已经连上时使用；
> 目标换成 RP2040 时把 `-f target/rp2350.cfg` 换成 `target/rp2040.cfg`。

### 5.3 复现"串口先开"场景

```powershell
# 用 VS Code 串口监视器扩展自带的 serialport（路径随版本号变化）
$mon = Get-ChildItem "$env:USERPROFILE\.vscode\extensions" -Filter "ms-vscode.vscode-serial-monitor-*" |
       Select-Object -First 1
$env:SP_MODULE = Join-Path $mon.FullName "dist\node_modules\serialport"
node tools\hold_serial.js COM3 1 1 25000     # 打开端口并 set(DTR,RTS)
# 另一个窗口再跑 5.2 的 OpenOCD 命令
```

注意：不同固件版本下 CDC 的接口/COM 号会变化（v2.7 在 MI_02，v2.23 在 MI_01；COM 号由
系统分配），VS Code 里需要重新选口。

### 5.4 速度 / 烧录回归

```powershell
# $tgt 换成目标板对应的配置：RP2040 用 rp2040.cfg，RP2350 用 rp2350.cfg
$tgt = "target/rp2350.cfg"
& $ocd -s $scripts -f interface/cmsis-dap.cfg -f $tgt `
       -c "adapter speed 5000" -c init -c "reset init" -c shutdown
```

应能看到 5 MHz 下双核检测和 Flash 信息，例如：

- RP2350：`RP2350 rev .. QSPI Flash ...`
- RP2040：`RP2040 rev 2, QSPI Flash sfdp id = ...`（`DPIDR 0x0bc12477`）

> 如果连上了但报 `ADIv6 requires DPv3`，说明用错了 target 配置（RP2040 的 DPIDR 是
> `0x0bc12477`/DPv2，RP2350 是 `0x4c013477`/DPv3），换 `rp2040.cfg` / `rp2350.cfg` 即可。
> 补丁本身与目标型号无关，两种板子都已验证。

---

## 6. 回退 / 救砖

- **软件回退**：直接刷官方固件即可（仓库内：
  `vendor/wch-linkutility/Firmware_Link/FIRMWARE_CH32V305.bin`），官方文件会覆盖掉
  末尾的 trampoline。
- **进 IAP**：app 正常运行时发送 `81 0f 01 01`（`linke_iap.py` 自动做）。
  app 崩溃时在探针上按住 IAP/BOOT 键上电进入 `4348:55e0`。
- 本补丁只改 `DAP_SWJ_Sequence` 路径，**不影响上电和 USB 枚举**，所以即使补丁逻辑
  有问题，探针仍能正常启动、仍可通过 `81 0f 01 01` 回刷。

---

## 7. 局限与注意事项

1. 只适用于"用 GPIOA 位翻转实现 SWD"的固件。如果新固件改成硬件 SPI/SWD 外设或换了引脚，
   发码器特征会变，需要重新分析（脚本会报 `emitter check` 警告）。
2. 引脚初始化必须是**无参数直接 `jal` 调用**。如果新固件改成带参数，请先反汇编确认调用
   约定，或先人工验证再用 `--force`。
3. 补丁对 JTAG 场景未验证。
4. 如果新固件本身已经修复了冷启动问题，**不要打补丁**（先按 5.2 用原厂固件测一次）。
5. 官方升级工具会整片擦除 app 区，升级后补丁自动消失，不会留下不兼容状态。
6. 每次给新版本打完补丁，请把版本号、地址、SHA256 补进第 2 节的表格，便于追溯。

---

## 8. 相关文件

| 文件 | 用途 |
|---|---|
| `firmware-patch/wch_swjfix_patch.py` | 自动定位并生成补丁固件（本流程主脚本） |
| `docs/root-cause.md` | 问题记录、已实机验证的结果、旧 OpenOCD 方案 |
| `re/re_show.py` | 带绝对地址换算的反汇编浏览（`FW` 环境变量选镜像） |
| `re/re_autoanchor.py` | handler / 发码器 / CFGHR 初始化候选扫描 |
| `re/re_autoconnect.py` | `DAP_Connect` 形态函数及其 `jal` 目标扫描 |
| `re/re_tablescan2.py` | 连续代码指针表扫描（命令表交叉验证） |
| `re/re_callers.py` | 直接调用者查找 |
| `re/extract_fw.py` | 从 `WCH-LinkE-APP-IAP.bin` 提取 app 镜像 |
| `tools/linke_iap.py` | IAP 刷写 / 校验 / 状态 |
| `tools/wake_only.py` | 强制目标进入 / 验证 SWD-DORMANT |
| `tools/dap_probe_state.py` | 哪些 CMSIS-DAP 命令能清掉"污染"状态（矩阵） |
| `tools/hold_serial.js` | 复现 VS Code 串口监视器的 DTR/RTS 行为 |
| `vendor/wch-linkutility/` | 官方固件镜像与用户手册（WCH 版权，仅用于复现） |
| `host-openocd/wch_linke_openocd_patch.ps1` | 旧的 OpenOCD 侧补丁（现已不需要，仅备选） |
