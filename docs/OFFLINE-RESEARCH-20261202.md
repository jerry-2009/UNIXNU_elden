# Y700 Elden 纯离线深度调研总账 · 2026-12-02

> **执行边界**：本报告由纯离线代码与文档审计产出，严格遵守零触碰真机（`HA2A1PT2` / `BH905ND69G`）、零修改内核/驱动源码、零触碰独立工作树（`codex/stage7-fast-present-outside-20261201`）、零激活音频与线性马达（`ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=[0,0]`）的安全红线。

---

## 1. `research/` 全仓同步与上游关键更新（76 仓）

对 `D:\Desktop\Git\Patch\Y700-Elden\research\` 下全部 76 个 Git 参考仓执行了安全 `git fetch --all --prune` / `git pull --ff-only`（仅 `m2v-cda5-ship` 因远端 `bad pack header` 跳过；`NativeFocusPenPro` 已在位且同步至最新）：

| 参考仓 | 当前本地 / 远端最新 | 日期 | 关键新 PR / Commit 摘要 |
| --- | --- | --- | --- |
| `UniXNU-official` | `origin/main` `1377404` | 2026-12-02 | 锁定合并后的 `AdrenoMetal`（PR #77/#79/#84）与 PR #346 `compositor-worker-scheduling` |
| `AdrenoMetal-official` | `origin/main` `bfb49d4` | 2026-12-02 | **PR #77** (`35f60e8` iOS linear texture alignment clamp 64 B)、**PR #79** (`545f65b` CB monitor deadlock)、**PR #84** (`68c8ea3` interactive compositor worker scheduling) |
| `UniXNU-sheng` | `origin/main` `9a69dc2` | 2026-11-29 | **PR #161** 同步上游 pin；**PR #147** (`73e0c31`: `e321195` 发布 `AppleRawExternalConnected` + `d571d7f` 非 PD 功率覆写与双 FG 缩放)；M4.9 `fb43924` 内核 `PE_builtin_boot_args` 释放 `+49 B` 命令行空间 |
| `NativeFocusPenPro` | `main` `30cd94f` | 2026-12-02 | `30cd94f` 统一小米 Focus Pen Pro 电量发布、`20affb7` 磁吸底座识别为 Pencil Pro |
| `armadaos-freedom` | `main` `06d4485` | 2026-12-01 | PR #253 `sync/tb710fu-ss`；含 TB322FC 充电/笔/音频参考补丁 |
| `tb322fc-linux-kernel` | `v7.2.8-elden` `bf96c3d404897` | 既定基线 | TB322FC / SM8750 权威设备树 `sm8750-lenovo-elden.dts`（双口/WCD9395/DP0/S5KJNS/GC08A8） |
| `metal2vulkan-development` | `origin/development` `6bc41c8b9` | 2026-12-02 | PR #18 `shared-uniform-array-capacity`、PR #22 slot address bias 优化 |

---

## 2. 双口充电与电量显示审计（防电流倒灌 + 电量消失精确根因）

### 2.1 iPadOS 电量显示“之前有、近期消失”的 100% 实锤根因

对比历史成功日志（`live-battery-v96-20261113`）与近期 `W12` / `Wave 24b` / `Wave 25` 串口日志及静态审计 JSON：

- **历史成功状态（`v96-batt`）**：串口输出 `ELDEN_BATTERY ready; registration waits for complete qualified readings; charger SET=0`，`EldenBattery`（继承 `IOPMPowerSource`）正常注册并向 iPadOS 状态栏发布电量。
- **近期失效状态（`Wave 25` `20261202-135342.bin`）**：串口明确记录：
  ```text
  ELDEN_BATTERY refused unqualified OEM units/current profile
  ```
  尽管底层 PMIC GLINK 遥测完全正常（`ELDEN_PMIC cycle=1 valid=1fffffffffff fg1-v=4038000 fg2-v=4036000 fg1-i=-317 fg2-i=-251`），但 `EldenBattery` 从未分配与注册 `IOPMPowerSource`。
- **源码与 `boot-args` 精确锚点**：
  - `drivers/EldenPmicGlink/BatteryRuntime.cpp:116–125` 校验 `if (profile != 1 || multiplier != -1)`，不满足即设置 `elden_battery_stats[0] = -2` 并直接 `return`。
  - `W12`（`boot_args_bytes=1010`）与 `Wave 24b`（`boot_args_bytes=1018`）的 `boot-args` 中仅含 `elden-pmic elden-battery elden-battery-current=-1`，**遗漏了 `elden-battery-profile=1`**（疑因 1023 B 命令行上限被裁切），导致 `profile=0` 触发拒绝。

### 2.2 安全恢复电量显示方案（零充电写入风险）

1. **修复 `profile` / `multiplier` 默认契约**：`BatteryRuntime.cpp:121` 已固化本机认证契约 `contract={1,-1,10000}`。将 `profile` 默认值改为 `1`、`multiplier` 默认值改为 `-1`（或参照 `UniXNU-sheng` `fb43924` 将固定内核开关移入 `PE_builtin_boot_args`，同时节省约 `40 B` `boot-args` 空间），保持 `charger SET=0` 只读。
2. **同步吸收 `UniXNU-sheng` PR #147（`73e0c31`）**：
   - **`e321195`**：在 `EldenBattery::publish()` 补充发布 `AppleRawExternalConnected`，防止 `powerd` 在充电期间锁死 UI 显示百分比不上升；
   - **`d571d7f`**：校验非 PD 适配器功率（仅在 `verified_pd` 时采信 `BmPowerMax`，否则按 `mV × mA` 实测计算）与双电量计原始容量缩放。

### 2.3 双口防电流倒灌与充电保护审计结论

- **防倒灌 / VBUS OVP / 反向路径隔离归属**：TB322FC 的双口 VBUS OVP、反向电流隔离 FET 与 `StepChgJeit` 温控限流**全部由原厂 ADSP PMIC 固件独占托管**；`DUAL-INPUT-CONTRACT.md` 已反汇编实证 UCSI 主分发表（`0x60262a4c`）仅支持 `0..17`，`SET_SINK_PATH`（`0x1c`）越界返回 `0x202`，主机侧无安全的独立选口寄存器。
- **现有主机保护状态**：`EldenPmicGlink` 的断链自恢复（`LinkSource.py` + `ChargePolicy.c` 的 `manual_inhibit_possible` 防粘连复位）与 `PdBootstrap` 干净停机（`stop=1` 回退 `500 mA`）已验证成熟安全。
- **红线与下一步**：严禁强写 votable/FET/OTG 或猜测 `0x2962` 寄存器（防反向灌流与热失控）。当前 `iusb0_tot` 仍由原厂 `i_sdp=500` 限幅胜出 `USB_ICL=1500`；突破正净快充须待用户在场接驳短边 PD 实测 `pd-r5`（`BATTMGR 0x31 prop=10`），或在长边 DWC3 升级真实 USB 3.x SuperSpeed 后再测合法 `900 mA`。

---

## 3. 手写笔（`NativeFocusPenPro` + `UniXNU-sheng` + `AP501U` 改造清单）

### 3.1 上游参考状态

- **`UniXNU-sheng`（`origin/main` `9a69dc2`）**：截至 2026-12-02 **尚未合入独立手写笔 PR**，仓内仍为 `ShengNovatekTouch` + `ShengHidInput`（手指触控与键盘盖）。
- **`NativeFocusPenPro`（`30cd94f`，小米 Focus Pen Pro `0022:5081`，面向 Uke / iPadOS 27）**：采用**面板 + BLE 混合桥接架构**：
  - 面板侧：`UkePenHover.cpp` + `UkePenStroke.h`（`EdgeContact` 防边缘抬笔抖动、`PressureHistory` 压感时序窗口）提供坐标与悬停；
  - 蓝牙侧：`UkePenBleBridge.cpp` + `UkePenRadioProtocol.c` 通过 BLE GATT 回传压感、侧键手势与电量；
  - 系统侧：`UkePenReports.cpp` 经 `IOHIDEventSystemClient` 派发 Pencil/GenericGesture 事件，`UkePenDock.m` / `UkePencilPair.m` 模拟磁吸底座与 Pencil Pro 身份并发布统一电量（`30cd94f`）。

### 3.2 Y700 Elden（`AP501U` / Lenovo Tab Pen Plus `17EF:617F`）精准改造清单

相较小米 Focus Pen Pro，Y700 Elden 具备天然优势：本机 **NT36536 109 B SPI 报文 bytes 66..79 已完整包含笔坐标、压感、倾角、悬停与笔键**，核心书写链路不依赖 BLE 实时回传。

1. **内核 SPI 笔区纯解码器（`drivers/EldenPen`）**：
   - 在复用现有 `EldenNvt36536` 109 B SPI 读链基础上，解析 bytes `66..79`（`66`=格式 `0x01`/`0xFF`/`0xF0`、`67..70`=X/Y u16 BE、`71..72`=压感 `0..4095`、`73..74`=Tilt X/Y **有符号 `int8_t`**、`75..76`=distance、`77`=barrel bit0/1、`78`=battery）；
   - 独立于手指 `same(frame, previous)` 比较门控，增加独立范围/完整性校验（因原厂 bytes `1..65` 校验和**不覆盖**笔区 `66..79`），防异常包卡死按压。
2. **独立 Pencil HID 服务与防抖（借鉴 `gts7xlwifi` + `NativeFocusPenPro/UkePenStroke.h`）**：
   - 暴露独立 Stylus HID 设备（`PrimaryUsagePage=0x0D`、`PrimaryUsage=0x20`、`DisplayIntegrated`、`Built-In`），不与手指 `0x0D/0x04` 冲突；
   - 移植 `UkePenStroke.h` 的 `EdgeContact::deferLift` 防边缘抬笔断触；
   - 适配 21H461 `IOHIDFamily` 压感归一化（对称逻辑范围 `-4095..4095` + `AccurateMaxDigitizerPressureValue`），并在内核/HID 层将 `s8` Tilt X/Y 转为极坐标 `altitude`/`azimuth`（对齐当前屏幕旋转）。
3. **BLE 侧键与电量桥接（借鉴 `UkePenBleBridge.cpp` / `UkePenReports.cpp`）**：
   - 接入蓝牙 `17EF:617F` Consumer 接口（实测 `MSC_SCAN 0xC0600` / `0xC0601`），映射为橡皮/工具切换或 `GenericGesture`，并与 SPI byte 77 去重防双触发；
   - 实证 byte 78 与 BLE 电量一致性后按 `30cd94f` 单一电量源思路发布。
4. **防误触（Palm Rejection）与 PencilKit 验收**：实现笔悬停/接触期间可撤销的手掌抑制状态机，分别在 `PKCanvasView` `.anyInput` 与 `.pencilOnly` 策略下验收。

---

## 4. iPhone (iOS) 线性马达 Waveform 移植至双线性马达 + iPadOS（纯离线）

### 4.1 现状与安全红线

- **离线代码基础已高度完备**：`drivers/EldenHaptics/` 已实现 `AppleEffects.py`（解析 Apple AHAP 与 `SystemSoundVibrationPatterns.plist`）、`EffectCompiler.py`（基于硬件校准模板库编译波形）、`AwRtp.h/.inc`（AW86937 原生 RTP：`reg46&0x60` 支持 `24 kHz` / **`48 kHz` (`0x20`)** / `12 kHz` `int8_t` PCM，≤64 采样分块 + AFS 门控）、`Broker.c`、`Budget.c`、`Mailbox.c`。
- **绝对安全红线**：主线与所有离线工作继续严格锁定 **`ELDEN_HAPTICS_HAS_LIMITS=0`、`max_gain=[0,0]`、`starts=[0,0]`**。未来任何真机起振测试必须**用户在场监护**，且最内层驱动硬编码 **`-30 dB` 物理衰减起步**、占空比上限与热限幅。

### 4.2 iOS `CoreHaptics` / `AudioHaptics` → 双 AW86937 (`0x5a`/`0x5b`) 5 层离线映射架构

| 层级 | iPadOS 17.7.11 (J317 / 21H461) 缺口 | 离线映射与移植方案 |
| --- | --- | --- |
| **1. MobileGestalt 能力门** | `J317` ADT 无 `/product/haptics` 节点，`ProductSupportsClosedLoopHaptics` 返回 false | 硬件服务就绪后在 ADT 注入 `IODeviceTree:/product/haptics`（`supports-3rd-party-haptics=1`；仅在 48 kHz RTP 通过校验后才开放 `closed-loop=1`） |
| **2. 振动表与 Tunings 覆盖层** | `J317` `SystemSoundVibrationPatterns.plist` 仅 55 B 空表；`/Library/Audio/Tunings` 无 J317 触感预设 | 参照 `UniXNU-Pagani_SM8750` `phone-haptics-overlays.patch`，以根卷自带的 iPhone **D83 142 键表（20,577 B）**与 AHAP 资源生成 J317 覆盖层，并核查 `VirtualAudio` `ActuatorSettingsFactory` 对 J317 的产品表校验（避免抛 `Invalid Product Type` 卡死路由） |
| **3. 触感专用 `AudioServerPlugIn`** | 缺少与扬声器解耦的 `UID=Actuator` 节点 | 构建纯触感插件（不触碰 AW88461 扬声器），接收 `48 kHz` mono Float32 连续流，经有界共享 ring 定点转换后直连 AW86937 原生 **`48 kHz` (`reg46=0x20`) `int8_t` RTP**（零重采样延迟） |
| **4. 双马达逻辑单执行器调度** | iOS 面向单一 Taptic Engine，Y700 具备左右两颗 AW86937 (`0x9370`) | 向系统暴露单一逻辑 Actuator；底层 `Broker.c` / `Budget.c` 控制双路合流供电上限、相位一致性与防机壳共振干涉，离散短点击可用 RAM 索引 1，连续 CoreHaptics 走 RTP |
| **5. 物理保护与校准闭环** | 尚未做同机 LRA 谐振/F0 实测校准 | 用户在场时按 Phase 1–5 采集校准模板填充 `EffectCompiler.py`（`hardware_qualified=true`），始终保留 `-30 dB` 起步与欠载即停（STOP + standby） |

---

## 5. SpringBoard / 壁纸 / 小组件残留加载失败与崩溃根因（One-Shot 排查）

结合 Wave 14b / 24 / 24b / 25 串口日志、`EldenWatchdogPolicy.inc` 与 2026-12-02 上游 `AdrenoMetal-official` 提交，确认残余黑壁纸、小组件加载失败及设置/相片触发 SpringBoard 重载由 **3 条共性链叠加**导致：

1. **GPU / `m2v` 线性纹理步长失配与死锁（主渲染根因）**：
   - 2026-12-02 上游 `AdrenoMetal-official`（`bfb49d4`）新合入 3 个高价值修复：
     - **PR #77 (`35f60e8`)**：`fix(bridge): clamp iOS linear texture alignment to 64 bytes` — 根治 Adreno 830 / Turnip 线性纹理 64 texel（BGRA8=256 B / RGBA16F=512 B）对齐与 iOS `IOSurface` / `CoreImage` / `PosterBoard` / `WidgetRenderer` 预期不一致引发的渲染失败与崩溃；
     - **PR #79 (`545f65b`)**：修复调用方持锁时的 CommandBuffer Monitor 死锁（对应 UI 交互卡死后触发 SpringBoard 看门狗重载）；
     - **PR #84 (`68c8ea3`)**：将合成器 runtime worker 迁入 interactive 调度类，缓解合成器饥饿超时。
   - Wave 24/25 日志持续记录 `ELDEN_GPU_TEXT[backboardd/mediaserverd] problem missing NBLibrary` 与 `pipelineLibrary:error: (answered nil)`，表明 `CoreImage`/渲染扩展请求预编译 Metal `MTLPipelineLibrary` 时收到 `nil`，需确认回退着色器即时编译路径不被中断。
2. **AMFI Launch Constraints 与 `launchd` 禁用服务耦合**：
   - Wave 24 日志记录 4 个 `AMFI: Launch Constraint Violation (enforcing) c[8]p[1]m[1]e[6]`：`/usr/libexec/unixnu-wpa_supplicant`、`/usr/libexec/adrenoprobed`、`/System/Library/CoreServices/iconservicesagent`、`/usr/sbin/BlueTool`（前两者已有 `ELDEN_GPU_OWNER_LAUNCH` / `ELDEN_ICON_PROGRESS` 放行，但需核实扩展进程是否受同机制波及）；
   - `EldenWatchdogPolicy.inc` 在 Wave 24b 恢复禁用 `com.apple.locationd` 以消除看门狗重启，因此依赖定位的天气/天文壁纸与小组件空白属预期行为，不可为修复小组件而盲目放开无定位源的 `locationd`。
3. **One-Shot 根治评估结论**：**存在高收益的 One-Shot 组合修复方案** — 将 `AdrenoMetal-a830-opt2` 同步合入 `AdrenoMetal-official` `bfb49d4`（含 PR #77/#79/#84）+ 排查 `NBLibrary`/`pipelineLibrary` 返回 `nil` 时的运行时编译回退 + 核验 `PosterBoard`/`WidgetRenderer` 对 `IOSurface` 与 `bindfs` 沙盒写权限，可在单轮升级中集中解决绝大多数渲染黑屏、死锁与 SpringBoard 重载问题（遵循硬件优先顺序，安排在 16 GiB / 外设主干之后实施）。

---

## 6. 麦克风离线调研（SM8750 / TB322FC 物理链路）

依据 `research/tb322fc-linux-kernel/arch/arm64/boot/dts/qcom/sm8750-lenovo-elden.dts`（L486–615, L2069–2115）：

- **Codec 芯片**：高通 **`WCD9395`**（`compatible = "qcom,wcd9395-codec", "qcom,wcd9390-codec"`，复位引脚 `TLMM GPIO 101`）。
- **物理麦克风与偏置**：机身配置 5 路模拟麦路由 **`AMIC1`–`AMIC5`**（`AMIC1→MIC BIAS1 (2.0 V)`、`AMIC2→MIC BIAS2 (2.7 V)`、`AMIC3→MIC BIAS3 (1.8 V)`、`AMIC4/5→MIC BIAS4`），经 WCD9395 **`ADC1`–`ADC4`** 采样输出（`ADC1..4_OUTPUT → TX SWR_INPUT0..3`），同时保留 `DMIC0..7` 端口定义。
- **SoundWire 与 LPASS 链路**：WCD9395 TX 挂载于 **`swr2` (`codec@0,3`, `sdw20217010e00`)**，`qcom,tx-port-mapping = <2 2 3 4>`，直连 SM8750 LPASS **`tx_macro`**（上层走 ADSP **`q6apmbedai` / AudioReach (GPR/APM)**）。
- **与扬声器的物理隔离优势**：双 AW88461 扬声器走独立 **`Secondary MI2S`**，与麦克风的 **WCD9395 + `swr2`** 物理完全解耦，未来可在**严格不触碰扬声器红线**的前提下独立开展纯只读录音链路开发。
- **UniXNU 落地评估**：需补齐 `swr2` SoundWire 控制器 + LPASS `tx_macro` + WCD9395 初始化 + ADSP AudioReach/GPR 录音图谱 + iOS `AudioServerPlugIn` 输入端，工程量中等偏高，归入台阶 ②/③ 之间。

---

## 7. USB Type-C DisplayPort (DP Alt Mode) 外接显示器可行性

依据 `sm8750-lenovo-elden.dts`（L654–730, L1364–1395, L1705–1720, L2407–2465）：

- **双口硬件拓扑差异（仅长边口具备 DP 物理链路）**：
  - **`connector@0`（长边 USB-C）**：完整连接 `usb_dwc3_hs` + 超高速/DP 组合 PHY **`usb_dp_qmpphy`**（`pmic_glink_ss_in ↔ usb_dp_qmpphy_out`）+ SBU 开关 **`fsa4480@43`**（`pmic_glink_sbu`），且 SM8750 **`mdss_dp0`**（`status = "okay"`）直连 `usb_dp_qmpphy_dp_in` —— **物理硬件完全支持 DP Alt Mode**。
  - **`connector@1`（短边 USB-C）**：仅连接 `usb_dwc3_hs2`（经 `eusb_mux` `mux-state=<1>` 复用 HS）与 `fsa4480@42`，**无 SuperSpeed / DP PHY 连线**，仅支持充电与 USB 2.0。
- **UniXNU 落地 4 大模块与复杂度评估（高复杂度，属台阶 ③）**：
  1. **AltMode 与 SBU 控制**：扩展 `EldenPmicGlink` 消费 ADSP `pmic_glink_altmode` 通知（正反插、HPD、2-lane/4-lane 分配）并驱动 `fsa4480@43` I2C 切换 SBU；
  2. **QMP Combo PHY**：移植 SM8750 `qcom_qmp_combo` PHY 寄存器初始化与 DP PLL/AUX 配置；
  3. **DP 控制器与原生 DPU 输出**：实现 `mdss_dp0`（AUX DPCD、Link Training、EDID）并**强依赖原生 SM8750 MDSS/DPU 驱动**（分配独立 LM/INTF/SSPP，现有 GOP 静态帧缓冲无法驱动外部 DP）；
  4. **iPadOS 多显合成**：暴露第二 `IOMobileFramebuffer` 实例接入 `WindowServer` / Stage Manager。
- **结论与约束**：长边口硬件可行，但强依赖原生 DPU，且当前长边口承担核心 USB CDC 调试与回程通道，故明确排在原生 DPU 之后的**台阶 ③**。

---

## 8. 前置摄像头与后置摄像头进度评估（“还差多远”）

### 8.1 硬件规格实锤（`sm8750-lenovo-elden.dts` L1476–1675）

| 模组 | 传感器型号 | CCI / I2C 地址 | 对焦马达 | 时钟 / Reset | 供电（`willsemi,wl2868c`） | MIPI 链路 | 方向 / 旋转 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **后置摄像头** | **Samsung `S5KJNS`** | `cci0_i2c0` `@0x56` | `giantec,gt9764` | `MCLK3` / `TLMM 11` | `LDO7` (DOVDD) / `LDO1` (DVDD) / `LDO4` (AVDD) | 4-lane `672 MHz` → **CSIPHY3** | `orientation=1`, `rotation=90` |
| **前置摄像头** | **GalaxyCore `GC08A8`** | `cci1_i2c0` `@0x31` | 无（定焦） | `MCLK4` / `TLMM 7` | `LDO7` (DOVDD) / `LDO2` (DVDD) / `LDO3` (AVDD) | 4-lane `336 MHz` → **CSIPHY4** | `orientation=0`, `rotation=270` |

### 8.2 当前进度（~30%–35%）与剩余 4 道关卡

- **已完成**：Stage 5 W3（`e8809b3`）已真机验通 6 路由共享 SMMU（`sid=0x1c00`, `bank=8/slot=9`, `fault=0/0`）、`wl2868c` 上电（`id=0x82`）、DMA/Session/Worker 框架与优雅下电；`drivers/EldenCamera/` 已沉淀 `NativeCci`、`NativeClocks`、`NativeDma`、`NativePipeline`、`Raw10`、`SensorBinding` 及 `ios/{CameraClient.c,CameraProvider.m}` 离线骨架与主机单测。
- **距离“系统相机/FaceTime 可用”还差 4 道核心关卡**：
  1. **CCI + 传感器实机点亮**：实机打开 `cam_cc` / `cambistmclkcc`，验证 `S5KJNS`（`0x56`）与 `GC08A8`（`0x31`）Chip ID 读取与 4-lane MIPI RAW10 出流；
  2. **CSIPHY3/4 + CSID + VFE/IFE RDI 实机抓帧**：打通 VFE RDI DMA 写入 SMMU IOVA 缓冲与帧中断（维持零 SMMU fault）；
  3. **软 ISP（RAW10 → NV12）**：因 SM8750 无公开闭源 Spectra ISP 固件协议，须在 RDI RAW10 之上完成轻量 Demosaic / AWB / AE 转 NV12（基于现有 `Raw10.c` 扩展，后续可由 Metal/NEON 加速）；
  4. **iPadOS CMIO / `mediaserverd` 桥接**：将 NV12 `IOSurface` 接入 iPadOS `AVFoundation` / Camera App（`CameraProvider.m` 仍待实机联调签名、沙盒与 `mediaserverd` 消费）。
- **里程碑预估**：距离“内核捕获首帧真实 RAW10”约 **1–2 轮中等工程量**；距离“系统相机/FaceTime 稳定日用”仍属**台阶 ③（高工作量）**。
