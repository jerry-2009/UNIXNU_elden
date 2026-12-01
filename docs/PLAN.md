# Elden 全项目唯一权威路线图（PLAN）· 2026-12-01

> **权威声明**：本文档（`D:\Desktop\Git\UniXNU_elden\docs\PLAN.md`）为 UniXNU Elden（Lenovo Y700 四代 `TB322FC` / `HA2A1PT2` / `SM8750`）全项目**唯一权威路线图**。两仓历史计划、旧版 GPU 路线图与逐轮过程稿均已归档至对应仓库 `docs/archive/`（主线旧快照见 [20261121/PLAN.md](archive/20261121/PLAN.md)）。

## 1. 全景移植进度条与缺口总账（13 大子系统）

| # | 子系统 | 进度条 | 已完成项（含硬件验收基线） | 明确缺口 | 门禁与约束 |
| --- | --- | --- | --- | --- | --- |
| 1 | **启动 / UFS / 持久 Data** | `████████░░ 80%` | 128 GiB UFS 根卷、Stage 3 (`6ef839d`) & Stage 6 (`8108703`) 2 GiB 持久可写 APFS Data (`sdp=2 edw`, 起始 LBA `218624000`) 连续 2/2 冷启 0 panic、`REBOOT_FENCE durable=1 closed=1`、`ELDEN_UFS_IDLE stop=0`、AppleKeyStore `selector=11` | 2 GiB 持久 Data 在不改 GPT 前提下的扩容上线、长时写入耐久与断电恢复 | 严禁修改 GPT 或破坏 Stock AVB 链（`1738713600/0/3`） |
| 2 | **RAM（6 / 8 / 16 GB）** | `█████████░ 85%` | **8.000 GiB 终极全栈**（`origin/codex/fullstack-gpu-cpu-motion-8g` @ `c6cf3cbe`，GPU GMEM 1050 MHz 120 Hz + `ecp=4` 8 核 3.07 GHz SCMI + `EldenMotion` `r8` 真 `icm4x6xa`）2/2 一次通过；**满血全栈 12.000 GiB（`0x300000000`, `39e85ec8...`）与最大安全连续内存 12.998 GiB（`0x33fe00000`, `b370bfa5...`）路线 B KVA 离线镜像就绪**（`origin/codex/fullstack-ram12g-16g-offline` @ `eb7df05`，`flashed_to_device=false`，[详情](MEMORY-EXPANSION.md)） | 目视验机 12.000 GiB / 12.998 GiB 满血全栈镜像、回移 `window-outside-memory-adoption` 收编高位非连续 844 MiB 段 | 严禁强制全核满载压测；需确保物理地址与 KVA 边界零冲突 |
| 3 | **GPU（Adreno 830）** | `█████████░ 95%` | Phase 1 (`p1-r7`) / 1.5 (`p15-r3`) / 2 (`p2-r6`) 2/2 冷启；**下午 W1/W2 解锁满血片上 GMEM (`tu_debug=""`) + 并发分块 + 1050 MHz (`bw=7`) + 120 Hz** 2/2 零花屏通过（`9fcd7264`）；**下午 W4 8.000 GiB 终极全栈合流** 2/2 一次通过（`c6cf3cbe`）；**下午 W5 12.000 GiB & 12.998 GiB 满血全栈离线镜像就绪**（`eb7df05`）；**新版 `m2v` (`a4f768f`, `0001`–`0014`) A830 变基就绪**（`a830-sm8750-m2v-new` @ `7494126`，CiscoMac SSH + Xcode 26.3 + Cargo 1.99.0 已探通） | CiscoMac 隔离目录编译新版 `m2v` `NativeAdrenoMetal.bundle`、经用户拍板合回 `main`（软件向问题按硬件优先顺延） | 合入 `main` 需用户现场看屏并拍板 |
| 4 | **显示 / 背光 / DPU 高刷** | `██████░░░░ 60%` | GOP/CPU 显示通路、SpringBoard/Settings 渲染、`sheng-vsync=120` 软 VSync + 零常态 WC 读回抖动（`e2b8f12b`）、W3 `SharedI2c10` (`mode=6`) `AppleARMBacklight` 与关机恢复 (`stop=1 restored=1`) | 原生 DPU 硬件合成与物理高刷（144/165 Hz）切换、熄屏/亮屏时序与色域校准 | 需在 GPU Phase 2 稳定后衔接，防止撕裂或黑屏 |
| 5 | **触控 & 手写笔** | `███████░░░ 70%` | 独立 Digitizer/HID 指触（>3300 帧实测、抬指与手势改善）、W1 `EldenPen`（AP501U 109B SPI 只读旁路 + 独立 Stylus HID 释放） | 长时鬼触彻底排除、AP501U 压感/倾角/悬停完整写链与防误触 | 保持指触 `slot 7` 与 SMMU 零回归 |
| 6 | **Wi-Fi & 蓝牙（WCN7750）** | `██████░░░░ 60%` | Stage 1 Wi-Fi `r98` (`d6f8bda`) WPA2 + DHCP `192.168.68.50` + L3 双向收发；Stage 4 (`ff8d435`) PCIe RC ASPM 清除与 BLE 扩展扫描（`incomplete=0 malformed=0`） | 并发 BLE 扫描下 Wi-Fi TX #1 后 `WBM=0`/WMI 冻结修复、5220 MHz 信道 EAPOL 卡顿复测、系统 Settings 交互/重连/配对 | 5220 MHz 路由器/信道复测待用户拍板 |
| 7 | **电池 / 快充 / 旁路** | `█████░░░░░ 50%` | 电量/温度/电压 UI 上报、Stage 2 `pd-r3`/`pd-r4` PPS 9V/5A 交接与 `bypass,80,40-60,stock` 策略、`pd-r5` BATTMGR `prop=10` FCC 覆写准备 | 突破原厂 `i_sdp=500` 实现持续正净快充、真实物理旁路供电、完整低 SOC 充放电周期 | 短边 PD `pd-r5` 实测需用户接驳物理 PD 适配器并拍板 |
| 8 | **USB-C 双口 / OTG / DP** | `████░░░░░░ 40%` | 内核 USB CDC 控制台、会话绑定 RPC、panic 定时 SDAM 回程 fastboot、双口路由基础识别 | USB-C 双口热插拔/角色切换、USB Host/OTG 外设、DP Alt-Mode 视频输出、异常供电断线恢复 | 严禁破坏 USB CDC 救援日志与 SDAM fastboot 回程通道 |
| 9 | **音频 / 扬声器（AW88461）** | `█░░░░░░░░░ 10%` | 硬件拓扑识别与安全隔离（主线与 GPU 支线严格零音频注入、完全禁音） | AW88461 功放驱动、ADSP 音频通路、音量映射与麦克风/蓝牙音频 | **物理输出安全红线**：无人值守绝不测试；后续默认至少 `-30 dB` 衰减起步且须现场监护 |
| 10 | **双马达触觉（双 AW86937）** | `███░░░░░░░ 30%` | W4 Phase 0 (`b76e9f7`) 双 AW86937 (`0x5a`/`0x5b`, `0x9370`) 零输出探针（`waves=5/5`, `limits=0`, `max_gain=0/0`, `starts=0/0`）与 SE6 DFS 时钟修复 | W4 Phase 1–5 增益/升压/波形/热限与双载校准、系统触觉对接 | **物理输出安全红线**：无人值守绝不起振；未获现场确认前锁定 `max_gain=0/0` |
| 11 | **运动传感器（`EldenMotion`）** | `█████████░ 85%` | W2 (`dd3c2bd`) 基线 + `emo=2` `r8`（`f30318b6`）解锁真实 `TDK-Invensense icm4x6xa` `accel`/`gyro`（120× FastRPC）；**下午 W4 已合流进 8.000 GiB 终极全栈**（`origin/codex/fullstack-gpu-cpu-motion-8g` @ `c6cf3cbe`，2/2 冷启一次通过，真机采样 220/258 帧、`~9.8 m/s²`），并同步打包进 W5 12G/12.998G 离线镜像（`eb7df05`，[详情](MOTION-FACTORY-CAL.md)） | 绑定板级 `orient` (`+x,-y,-z`) 与 `Orientation` 桌面自动旋屏消费端 | 只读核查同机备份与本地安全注入（严禁固件入库），维持 ADSP/SMMU 零故障 |
| 12 | **前后摄像头（`EldenCamera`）** | `███░░░░░░░ 30%` | W3 (`e8809b3`) 6 路由 SMMU (`sid=0x1c00`, `fault=0/0`)、`wl2868c_id=0x82` 上电、DMA/session/worker 就绪与干净停机 | 前后传感器 CCI 初始化、ISP/CSID 帧流捕获、Camera/AVFoundation 预览与拍摄 | 维持 SMMU 零故障与上电/下电时序安全 |
| 13 | **RTC & 真睡眠（`EldenRtc`/`EldenWake`）** | `████░░░░░░ 40%` | W1 `EldenRtc`（PMK8550 `SID0 PPID=0x061` SPMI 只读观察）与 W3 `EldenWake`（`ready=1`、优雅停机） | RTC 持久写回/校准、真低功耗休眠（Suspend-to-RAM）与按键唤醒、休眠前后外设状态保存恢复 | 防止休眠死锁导致无法回程 fastboot 或异常耗电 |

## 2. 三台阶路线图

### 台阶 ①：流畅桌面演示（4 项核心闭环）
1. **GPU Phase 2 亮屏合成**：开启 `NativeAdrenoMetal.publish` 完成现场看屏验证（按需补齐沙盒 `bindfs` 3D-0），验证 SpringBoard / Settings / 桌面动画硬件加速。
2. **GPU 支线合回 `main`**：将 `codex/elden-gpu-mainline-integration` 硬件验收闭环代码经用户拍板后合入主线 `main`，统一后续构建基线。
3. **持久 Data 扩容**：在不改 GPT 前提下，将 2 GiB 持久可写 APFS Data 扩展至 LUN0 `ipados` 分区安全上限，满足应用安装与缓存需求。
4. **运动传感器旋屏打通**：利用同机 `persist/sensors/registry` 补齐 ADSP SSC 注册表，解除 `0 SUIDs` 限制，打通加速度/陀螺仪与自动旋屏。

### 台阶 ②：可带出门日用（5 座大山）
1. **Wi-Fi 与蓝牙稳定共存**：根治并发 BLE 扫描下的 Wi-Fi TX `WBM=0`/WMI 冻结与 5220 MHz 信道 EAPOL 卡顿，打通 Settings 交互、自动重连与蓝牙配对。
2. **真正快充与物理旁路**：完成短边 PD `pd-r5` 现场实测，突破原厂 `i_sdp=500` 实现稳定正净快充与插电旁路供电。
3. **真睡眠与可靠唤醒**：打通低功耗休眠/熄屏、按键唤醒及休眠前后 GPU/Wi-Fi/UFS/显示的状态恢复，控制待机功耗。
4. **安全受控的音频与触觉**：在用户现场监护下，以至少 `-30 dB` 默认衰减起步推进 AW88461 扬声器，并按 Phase 1–5 逐步校准双 AW86937 马达。
5. **显示高刷与内存满配**：衔接原生 DPU 合成/高刷与 16 GiB RAM 全量安全压测，保障长时高负载流畅稳定。

### 台阶 ③：接近完美移植（长尾项）
- **前后摄像头成像**：完成传感器 CCI 初始化、ISP/CSID 帧管线与系统相机预览/拍摄。
- **手写笔完整能力**：补齐 AP501U 压感、倾角、悬停与防误触体验。
- **USB-C 双口全功能**：实现双口热插拔、USB OTG/Host 外设及 DP Alt-Mode 外接显示。
- **完整源码闭环与长期维护**：逐步消除增量构建对预构建父级对象的依赖，收敛 `full_asset_source_closure`。

## 3. 物理输出设备安全红线（用户明令强制执行）

- **严禁无人值守测试任何物理输出设备**：扬声器（AW88461 音频）与振动马达（双 AW86937 触觉）在用户不在现场监护时**绝对禁止**激活、发声或起振。
- **默认强衰减起步**：后续任何音频/扬声器驱动构建与安装，必须默认内置**至少 `-30 dB` 衰减起步**与硬限幅保护，并在用户现场监护下逐步试听验证；双马达在获准进入 Phase 1–5 校准前，必须严格锁定 `ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=0/0` / `starts=0/0`。

## 4. 主线阶段总览（Stage 1–6 全部收口，Stage 7 独立推进中）

1. **Stage 1（已收口）— Wi-Fi `r98` 联网基线**：`d6f8bda` / `71459fd`（镜像 `8058d2ed...`，session `df7ebf17fc46d426`，EDL 冷启 DHCP `192.168.68.50`）已固化为主线联网基线（[r98 实录](evidence/wifi-station-r98-hardware-20261129.json)）。
2. **Stage 2（基线已收口，短边 PD 实测待用户拍板）— 充电与电源**：`8154cdb` / `1e2574a` 已完成 `pd-r3`/`pd-r4` 链路收口与 `pd-r5` BATTMGR `prop=10` FCC 覆写准备（[pd-r3/r4 实录](evidence/charge-pd-link-r3-r4-hardware-20261129.json)、[pd-r5 实录](evidence/charge-fcc-lim-pd-r5-hardware-20261129.json)）；短边 PD 进一步实测列为待用户拍板门禁项。
3. **Stage 3（已收口）— 持久 Data 与稳定性**：`6ef839d` 完成 2GiB 持久可写 APFS Data（`sdp=2 edw`）连续 2 次冷重启零 panic、`ELDEN_DATA REBOOT_FENCE durable=1 closed=1` 与 `ELDEN_UFS_IDLE stop=0` 验收（[实录](evidence/stage3-persistent-data-hardware-20261129.json)）。
4. **Stage 4（基线已收口，Wi-Fi 信道复测待拍板）— PCIe ASPM 与蓝牙共存**：`ff8d435` 清除 PCIe RC ASPM L0s/L1，消除 `CEPWR_SCAN`，BLE 扩展扫描（`incomplete=0 malformed=0`）与持久 Data 全通（[ASPM 实录](evidence/stage4-aspm-wifi-bt-coex-hardware-20261129.json)、[bt-r2/r3 实录](evidence/bt-wifi-coex-r2-r3-hardware-20261129.json)）。
5. **Stage 5（W1–W4 Phase 0 全部收口）— 外设逐项合入与真机验收**：
   - [x] **W1（`b9ddfdc`）**：`EldenRtc`（PMK8550 SID0 PPID `0x061`）+ `EldenPen`（AP501U 109B SPI 旁路）真机验收通过（[实录](evidence/stage5-w1-rtc-pen-hardware-20261130.json)）。
   - [x] **W2（`dd3c2bd`）**：共享早期 SMMU `0x1401` + ADSP compute session 3 + `EldenMotion`（SSC `0x190` 双向握手）真机验收通过（[实录](evidence/stage5-w2-smmu-motion-hardware-20261130.json)）。
   - [x] **W3（`e8809b3`）**：`EldenCamera` + `EldenWake` + `SharedI2c10` 背光（`mode=6`）+ 6 路由 SMMU（`fault=0/0`）真机验收通过（[实录](evidence/stage5-w3-camera-wake-hardware-20261130.json)）。
   - [x] **W4 Phase 0（`b76e9f7`）**：双 AW86937 `EldenHaptics` 零输出探针（`0x5a`/`0x5b` `id=0x9370/0x9370`、`waves=5/5`、`limits=0`、`max_gain=0/0`、`starts=0/0` 零振动）真机验收通过（[实录](evidence/stage5-w4-haptics-phase0-hardware-20261130.json)）。
6. **Stage 6（已收口）— 基础功能综合集成验收（`8108703`）**：统一主线镜像 `boot-signed-stage6-r2.img`（`38328703...`，session `d041fdced753e16e`，`1738713600/0/3`，`boot-args=1020 B <= 1023 B`）在连续 2 次无重刷冷重启中**严格 2/2 通过**：**0 panic**、`5/5 ELDEN_DATA UNMOUNT err=0`、`ELDEN_DATA REBOOT_FENCE durable=1 closed=1`、`ELDEN_UFS_IDLE stop=0`、`ELDEN_RPC RESET_AFTER_SYNC route=sdam-v7`，Stage 3 持久 Data 连续增长（`245132 -> 247032 -> 253500`，`errors=0`），AppleKeyStore、BLE、W1–W4 Phase 0 全通且零回归（[终验实录](evidence/stage6-basic-integration-pass-20261130.json)；首轮记录见 [stage6-basic-integration-20261130.json](evidence/stage6-basic-integration-20261130.json)）。
7. **Stage 7（Phase 1 / 1.5 / 2 及 GPU+8GiB 合流均已硬件通关，待拍板合回 `main`）— GPU 独立集成（`origin/codex/elden-gpu-mainline-integration` @ `a4255270` & `origin/codex/gpu-p2-ram8g-combined` @ `ec5f7e18`）**：
   - **隔离原则**：主线 `D:\Desktop\Git\UniXNU_elden` `main` 保持在 `8108703`（纯文档整理外零触碰内核源码），GPU 独立集成在工作树 `C:\Users\Cisco He\.codex\worktrees\elden-gpu-mainline-integration\UniXNU_elden` 推进，完成硬件闭环并经用户拍板后再合回 `main`。
   - **Phase 1 严格 2/2 连续冷启验收通过（`p1-r7`）**：定位 `p1-r6` `tr=2`（`QCOM_SCM_WAITQ_SLEEP`）根因为与 `ELDEN_ADSP` PAS 加载（`stage 9→10`）并发争抢 TrustZone SMC；在工作树 `drivers/EldenGpu/RuntimeSource.py` 中新增 `wait_adsp_scm_idle()`（等待 `native_adsp_stats[0] >= 10`）与 `elden_scm_invoke` 有界 `tr=2`（`GET_WQ_CTX` + `WAITQ_RESUME` + `IODelay` 2–5 ms）退避包装。`p1-r7` 镜像（`da5b140b...`，审计 `64ec0391...`，`1738713600/0/3`，`boot-args=998 B`，零音频/马达 `max_gain=0/0`/无 `NativeAdrenoMetal.publish`）在 `HA2A1PT2` 无重刷连续 2 次冷重启中**严格 2/2 全通**：两次均 **0 panic**、`adsp_scm_wait` 精准避让（`130 ms` / `70 ms`）、GPU 全链贯通（`ZAP rc=0 phase=6 auth=1`、`BO fence sub=0 wait=0 obs=3 scratch=0x8750830 health=0`、`startup rc=0 requested=832000000`、`display integration rc=0`、`ELDEN_GPU RPC quiesce=0` 严格先于 `ELDEN_UFS_IDLE stop=0`）、`ELDEN_ADSP stage=13 error=0`、Stage 3 持久 Data 连续增长（`292458→295776→299747 errors=0`，`REBOOT_FENCE durable=1 closed=1`）、W1–W4（`max_gain=0/0 starts=0/0`）与 BLE（`ext=166`/`130`）零回归，并已强制恢复 Stock Android 绿锁（`8b8e72...65890`，`96%` / `4343 mV` / `34.5°C`）。源码与证据已推送至 `origin/codex/elden-gpu-mainline-integration`（零二进制固件）；合入 `main` 及后续 Phase 1.5（`adrenoprobed`）仍待用户拍板。
   - **Phase 1.5 独立 `adrenoprobed` + 真实用户态 Metal/Turnip 验收通过（`p15-r3`，2026-11-30）**：在独立工作树新增 `drivers/EldenGpu/Phase15LaunchSource.py`、`RuntimeSource.py` 用户态遥测与 `tools/build_gpu_recovery.py` 6 挂载点 `bindfs` 关机卸载；将 `adrenoprobed` 通过 `/usr/libexec` `bindfs`（`MNT_RDONLY|MNT_UNION`）叠加层暴露为 `/usr/libexec/adrenoprobed`，并在 563-job `launchd.plist` 配置 `ProcessType=Background`、4K detached ad-hoc 签名及 TrustCache 同步。`p15-r3` 镜像（`75e87d77...`，session `2935b87e54376c7e`，`1738713600/0/3`，`boot-args=1016 B <= 1023 B`，30/30 Apple regions，0 新增 `__mod_init_func`，严格无 `NativeAdrenoMetal.publish`，`tu_debug=sysmem,nocb`，零音频/马达 `max_gain=0/0`）实测（`20261130-085948.bin`，`a96eba25...`）一次通过：独立 `/usr/libexec/adrenoprobed`（`pid=57`）通过 `ELDEN_GPU_OWNER_LAUNCH` exact-CDHash 放行并成功执行 `AGXDeviceUserClient` `mount ok=1` + 2/2 `submit rc=0x0` + `ELDEN_GPU_PROBE[adrenoprobed] s34 e0 v4/4 a256/0`，同时 `backboardd`（5/5）、`SpringBoard`、`WidgetRenderer_Defa` 全通真实用户态提交与探针；关机 7/7 `bindfs`（含双层 `/usr/libexec`）+ `/private/var` APFS `err=0`、`ELDEN_GPU RPC quiesce=0` 严格先于 `ELDEN_UFS_IDLE stop=0`、`REBOOT_FENCE durable=1 closed=1`、**0 panic**、W1–W4/ADSP/Wi-Fi/BLE 零回归，Stock Android 绿锁已恢复（`8b8e72...65890`，`98%` / `4452 mV` / `31.1°C`）。源码与证据已归档推送至 `origin/codex/elden-gpu-mainline-integration`（零二进制固件）；合入 `main` 与后续 Phase 2（GPU 显示发布）待用户拍板。
   - **Phase 2 亮屏合成真机验收通过（`p2-r6`，`origin/codex/elden-gpu-mainline-integration` @ `a4255270`，2026-11-30）**：镜像 `boot-signed-stage7-gpu-p2-r6.img`（SHA256 `a27de047b1d742546a909c576a410c97972afda2df964bb7dda606356a0481b5`，session `cbaa926ae884bf1a`，`boot-args=1016 B`）根治 `'b3a8'` `bplist00` 截断 bug 与断串口看门狗复位，在 `HA2A1PT2` 连续 **2/2 次冷重启全通**（**0 panic**、**0 SMMU fault**、**0 `'b3a8'`**），捕获 **8 张 CRC32 全行校验 Adreno 830 实机亮屏 PNG 截图**（`Y700-Elden/edl_work/stage7-gpu-p2-r6-20261130/screenshots/`：`boot1/frame-1..7*.png` + `boot2/frame-1*.png`，含全彩锁屏壁纸与时钟 `boot1/frame-7-3x.png` CRC32 `338d9b2c` 及 Boot #2 锁屏 `boot2/frame-1-3x.png` CRC32 `5f7ae9a0`）；代码与证据已推送至 `origin/codex/elden-gpu-mainline-integration` @ `a4255270bddb9a515ccc4732091e8f331bd7e9d6`，待用户现场看屏并拍板合回 `main`。
   - **Phase 2 + 8.000 GiB RAM 合流 2/2 连续冷重启一次通过（`origin/codex/gpu-p2-ram8g-combined` @ `ec5f7e18945731813d511673e6ce27b5e917586e`，2026-12-01）**：镜像 `boot-signed-gpu-p2-ram8g.img`（SHA256 `71f4de4bcd6de6f505ce8cd84fd45fa112af501bdf5b88f85db42e98cd4ad901`，session `7c35d57e7088e8ef`，`boot-args=1016 B`，`BOOTSTRAP_TABLE_SIZE=24` 页 `98,304 B`，`30/30` Apple regions，`fp_simd_diffs=0`，`mod_init_func_added=0`，零音频、`max_gain=[0,0]`）在 `HA2A1PT2` **2/2 连续冷重启一次通过**：实测 **8.000 GiB（`2,097,152` 页）**、**17/17 & 13/13 BGRA swaps**、**0 `'b3a8'`**、**7 张 CRC32 校验 PNG**（含 Boot #2 锁屏 `70ed74be`）、**0 panic / 0 SMMU fault**、关机序 `ELDEN_GPU RPC quiesce=0` < `ELDEN_UFS_IDLE stop=0` < `REBOOT_FENCE durable=1 closed=1`，全外设 W1–W4 / ADSP / BLE / Wi-Fi 零回归，并已恢复 Stock Android 绿锁熄屏冷却。
   - **Phase 2 丝滑优化 2/2 连续冷重启一次通过（`origin/codex/gpu-p2-ram8g-combined` @ `e2b8f12b`，2026-12-01）**：镜像 `boot-signed-gpu-p2-ram8g-120hz.img`（SHA256 `b31f87d6f8821fdb95def51d37bbbd9a0ec24b00e423980e1bf15bf083fed7ae`，session `b8806b3563f80b03`）在 8.000 GiB 基线上升级 **120 Hz + 900 MHz + 零常态 WC 显存读回卡顿**（`frame_begin_count=0`，最高温 **27.9°C**），2/2 一次通过（19/19 & 31/31 BGRA swaps，0 panic / 0 SMMU fault）。
   - **Phase 2 (120 Hz / 900 MHz) + 12.000 GiB KVA 离线合流镜像就绪（`origin/codex/gpu-p2-ram12g-120hz` @ `edbeb62`，2026-12-01）**：纯离线预打包 `boot-signed-gpu-p2-ram12g-120hz.img`（SHA256 `46adf4363c2be206191531c577e54138e0de7c5cfe23b9a78880d4bc2eafcbfd`，session `c01228810b6bc7b4`，搭配 `UEFI-mem16g-bound.fd` 与 12.000 GiB 路线 B KVA `+11.629 GiB` 富余，静态审计全过、`flashed_to_device=false`），留待今晚下班回家一键目视验机。
   - **76 个参考仓全量同步 & 新版 `m2v`（`a4f768f`）A830 变基就绪（2026-12-01）**：`research/AdrenoMetal-a830-opt2` 保留原分支 `a830-sm8750-opt2`（`8f90243`）不动，拉出新分支 `a830-sm8750-m2v-new`（HEAD `7494126`）完成 A830 改动向 `AdrenoMetal-official` `a4f768f`（含 PR #78 新版 `m2v` 补丁 `0001`–`0014`）的干净变基与冲突解决，待 CiscoMac 一键编译新版 `NativeAdrenoMetal.bundle`。
   - **下午 W1/W2 — Adreno 830 满血片上 GMEM (`tu_debug=""`) + 并发分块 + 1050 MHz (`bw=7`) + 120 Hz 2/2 零花屏通过（`9fcd7264`，2026-12-01）**：在 8.000 GiB 基线上移除 `tu_debug=sysmem,nocb` 限制，开启 Adreno 830 片上 GMEM 与并发分块（Concurrent Binning）并提频至 1050 MHz（`bw=7`）+ 120 Hz，连续 2/2 冷启零花屏、0 panic / 0 SMMU fault 通过。
   - **下午 W3 — 8 核 SM8750 SCMI 动态调频 (`ecp=4`) 2/2 通过（`3641b0b5`，2026-12-01）**：在 8.000 GiB 基线上解锁完整 8 核 SM8750 SCMI 负载感知 DVFS（`ecp=4`：Silver 核 `2745.6 MHz` / Prime 核 `3072.0 MHz`，相对默频提升 **3.02×**，40°C 热护栏 + 关机恢复钩子），连续 2/2 冷启通过。
   - **下午 W4 — 8.000 GiB 终极全栈大合流 2/2 一次通过（`origin/codex/fullstack-gpu-cpu-motion-8g` @ `c6cf3cbe`，2026-12-01）**：将 **Adreno 830 满血 GMEM 1050 MHz (`bw=7`) 120 Hz** + **`ecp=4` 8 核 3.07 GHz SCMI 动态调频** + **`EldenMotion` `emo=2` `r8` 真 `icm4x6xa` IMU** 合入 8.000 GiB 统一镜像（`boot-signed-fullstack-8g.img`，session `12e1a032`），连续 **2/2 次冷重启一次通过**（32/32 & 29/29 BGRA swaps，220/258 帧真 IMU、`~9.8 m/s²`，最高温 32.5°C，0 panic / 0 SMMU fault）。
   - **下午 W5 — 满血全栈 12.000 GiB & 12.998 GiB 最大连续内存离线镜像就绪 + CiscoMac 连通性探明（`origin/codex/fullstack-ram12g-16g-offline` @ `eb7df05`，2026-12-01）**：将路线 B KVA 补丁（`316a063a`）合入 `c6cf3cbe` 满血全栈，搭配 `UEFI-mem16g-bound.fd` 纯离线构建并静态审计两枚待验镜像（`flashed_to_device=false`，AVB `1738713600/0/3`，`boot_args_bytes=1010 <= 1023`，30/30 Apple regions，`_bootstrap_pagetables=36` 页，0 FP/SIMD，0 新增 `__mod_init_func`，零音频，`max_gain=[0,0]`）：**12.000 GiB**（`boot-signed-fullstack-12g.img`，`0x300000000`，SHA256 `39e85ec8...`，session `0815ef8eca47b9d0`，KVA `+11.629 GiB`）与**实测最大安全连续窗口 12.998 GiB**（`boot-signed-fullstack-maxram.img`，`0x33fe00000` / `13,310 MiB`，SHA256 `b370bfa5...`，session `fe9c74ec6190c695`，KVA `+10.625 GiB`）；同期只读探通 **`CiscoMac.local` SSH**（macOS 15.8.1 Build `24H32` x86_64，**Xcode 26.3** Build `17C519`，**Cargo 1.99.0** / Rustc 1.99.0；因 `/Users/ciscohe/Desktop/UniXNU_elden` 与 `third_party/UniXNU` 含未提交变更严守只读未触碰，后续可在隔离目录远程编译 `a830-sm8750-m2v-new` @ `7494126`）。
8. **16 GiB 内存扩容进度（`docs/MEMORY-EXPANSION.md`）**：
   - **8.000 GiB 已通过终极全栈真机验收**：单机 `stage6-mem8g`（`a3aa00eb...`）、GPU 120Hz/900MHz（`e2b8f12b`）及 **W4 终极全栈**（`c6cf3cbe`：GMEM 1050 MHz 120 Hz + `ecp=4` 8 核 3.07 GHz + `EldenMotion` `r8`）均 2/2 一次通过。
   - **12.000 GiB & 12.998 GiB 最大安全连续窗口满血全栈离线镜像全绿**（`origin/codex/fullstack-ram12g-16g-offline` @ `eb7df05`）：在路线 B KVA 补丁（`316a063a`：12 GiB `+11.629 GiB`、13 GiB 保守上界 `+10.625 GiB`、16 GiB 理论 `+7.613 GiB`）之上合入 W4 满血全栈，反汇编确认 `DarwinBoot` 在 `HA2A1PT2` 物理最大连续块 `0x8c0000000..0xc00000000`（13.000 GiB）与 `physbase=0x8c007c000` 约束下的精确最大可分配 2 MiB 对齐窗口为 **`0x33fe00000`（13,310 MiB = 12.998 GiB）**，两枚离线签名镜像均静态审计全绿（`flashed_to_device=false`），留待目视验机；突破 13 GiB 收编高位非连续 844 MiB 仍需回移 `window-outside-memory-adoption`。
9. **`EldenMotion` 出厂校准与 ADSP 注册表接入进度（`docs/MOTION-FACTORY-CAL.md`）**：
   - **`emo=2` `r8` 突破并完成 W4/W5 满血全栈合流（`f30318b6` -> `c6cf3cbe` -> `eb7df05`，2026-12-01）**：根治 `sns_watchdog.c:84`（120× FastRPC 提速）并解锁真实 `TDK-Invensense icm4x6xa` `accel`/`gyro`；下午 W4 已随 GMEM 1050 MHz 120 Hz GPU + `ecp=4` 8 核 3.07 GHz CPU 在 8.000 GiB 全栈 **2/2 冷启一次通过**（220/258 帧真 IMU、`~9.8 m/s²`），下午 W5 已同步打入 12.000 GiB & 12.998 GiB 离线全栈镜像，待绑定板级 `orient` (`+x,-y,-z`) 与 `Orientation` 自动旋屏消费端。
10. **用户实测软件向待修项（按硬件优先顺序顺延至 16 GiB 内存 / 全核 CPU / 外设之后）**：
    - 打开「设置」或「相片」时偶发触发 `SpringBoard` 重载；
    - 桌面壁纸与部分小组件呈现黑屏（待硬件主干收口后，结合新版 `m2v` `0001`–`0014` 与 `PosterBoard`/`WidgetRenderer` 渲染日志专项排查）。

## 5. 待用户拍板 / 在场门禁项（未获授权严禁越界）

1. **短边 PD 实测（`pd-r5`）**：短边 PD 接入与 FCC 覆写实机充电/旁路复测。
2. **Stage 5 W4 Phase 1–5 双马达校准**：双 AW86937 增益/升压/波形/热限与双载校准（未获确认前严格维持 `ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=0/0` 零振动）。
3. **AW88461 扬声器衰减保护讨论**：未与用户完成衰减限幅与硬件保护方案讨论前，音频/扬声器输出严格保持禁用。
4. **Wi-Fi 信道复测**：针对 5220 MHz 信道 EAPOL 卡顿现象与 `r98` 黄金基线的路由器/信道对照复测。
5. **Stage 7 GPU 合回 `main`**：独立集成支线 `codex/elden-gpu-mainline-integration` 硬件验收闭环后，经用户拍板再合回主线 `main`。

## 6. 构建与安全红线

- 源码唯一入口：`D:\Desktop\Git\UniXNU_elden` `main`；仅按显式路径 `git commit --only` 提交并 push，严禁混入未追踪或私有文件。
- 构建通道：`CiscoMac` 在线时单任务显式 `--jobs 1`；WSL `Ubuntu-22.04`（`/opt/unixnu-linux`）作为 2 分钟增量重建与离线回退通道，并诚实记录溯源边界（详见 [WSL-BUILD-STATUS.md](WSL-BUILD-STATUS.md)）。
- 硬件安全红线：唯一目标设备 `HA2A1PT2`（所有 `adb`/`fastboot` 必带 `-s HA2A1PT2`，严禁触碰 `BH905ND69G`）；刷前确认 `battery-voltage >= 3500 mV` 且 `battery-soc-ok=yes`；仅通过 `flash_verified_boot.py --write` 写入 `boot_a`（`floor=1738713600`、`footer=0`、`parent=3`）并验证全量回读；每次实测结束必须恢复 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）并验证回读与 Android 绿锁电量健康（详见工作台 `Y700-Elden/docs/FLASHING-RECOVERY-GUIDE.md`）。

关键入口：[当前状态与文档索引](CURRENT-STATUS.md)、[文档总入口](INDEX.md)、[内存扩展](MEMORY-EXPANSION.md)、[运动传感器出厂校准接入](MOTION-FACTORY-CAL.md)、[Wi-Fi](WIFI-STATUS.md)、[充电](CHARGING-STATUS.md)、[WSL 编译手册](WSL-BUILD-STATUS.md)、[目录维护](MAINTENANCE.md)、[复现范围](REPRODUCIBILITY.md)、[从零基础构建](CLEAN-BUILD.md)。
