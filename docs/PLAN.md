# Elden 主线计划 · 2026-11-29

按新主线阶段顺序连续推进，成功参考优先（板级优先 ArmadaOS-Freedom TB322FC/SM8750 Gen4，驱动与用户态优先 Sheng），所有后续验证均建立在已固化的 **Wi-Fi r98** 联网基线之上。完整基本外设 Goal active，GPU 最后。旧逐轮计划保存在[历史快照](archive/20261121/PLAN.md)。

1. **Stage 1（已完成）— 固化 Wi-Fi r98 联网基线**：将 `d6f8bda`（镜像 SHA `8058d2edffb617f513cb23a4790918f982dba88504f1e64801cd4e73f2966d6d`，session `df7ebf17fc46d426`，静态审计 SHA `4de820b42961165321152511c8a83284dec76415d31a91dd75066798dacfa7ac`，EDL 冷启 DHCP `192.168.68.50` 实录 `evidence/wifi-station-r98-hardware-20261129.json`）固化为主线基线，后续阶段保持联网正常。
2. **Stage 2（当前推进）— 收尾充电与电源**：基于 `r98` 基线解决双口仲裁（长边 PC 数据 + 短边 PD 9V）下正常亮度的净放电问题，推进稳定净充电、真实旁路、80%／40–60% 完整保护周期与拔插／GLINK 断链恢复。验收同时记录输入电压／电流／功率、电池净电流与 Wi-Fi 联网共存；以本机原厂代码／HAL／实测仪表为准，失败不强写 FET／OTG 或绕温控。
3. **Stage 3（持久 Data 收口已完成）— 持久 Data 与稳定性**：2GiB 持久可写 APFS Data（`sdp=2 edw`，镜像 `48ea27f4...`，session `2ab6d38ac85b3fd8`，审计 `97c936c9...`，`1738713600/0/3`，`boot-args=1002 B`）已通过真机连续 2 次冷重启与零 panic `ELDEN_DATA REBOOT_FENCE durable=1 closed=1` + `ELDEN_UFS_IDLE stop=0` 验收（`evidence/stage3-persistent-data-hardware-20261129.json`）；后续按需补充 16GB 独立压力验证。
4. **Stage 4 — 日常蓝牙（基于 Wi-Fi 基线）**：在 `r98` 基线上合并验证蓝牙发现、配对、双向数据、重连、睡眠恢复以及与 WLAN 共享 WCN owner 的共存。
5. **Stage 5 — 逐项验证并合入 `offline-peripheral-fixes`**：按独立工作树 `docs/peripherals/STATUS.md` 逐件评审、单件编译并实机验证（RTC／唤醒／双击、AP501U 笔、加速度计／陀螺仪 + CoreMotion、前后摄 + AVFoundation、双马达校准）。音频输出在未与用户讨论衰减保护方案前保持禁用。
6. **Stage 6 — 基础功能综合集成验收**：在统一主线镜像上完成全部基础外设与日常可用性综合回归。
7. **Stage 7 — GPU 独立衔接**：最后按 `codex/elden-gpu-offline` 的 `GPU-MERGE.md` 独立衔接 A830／Metal／系统显示，不整份旧树覆盖。

### 构建与安全红线

- 源码唯一入口：`D:\Desktop\Git\UniXNU_elden` `main`；仅按显式路径 `git commit --only` 提交并 push，严禁混入未追踪或私有文件。
- 构建通道：CiscoMac 在线时单任务显式 `--jobs 1`；离线时使用 WSL `Ubuntu-22.04`（`/opt/unixnu-linux`）增量流水线，并诚实记录溯源边界。
- 硬件安全红线：唯一目标设备 `HA2A1PT2`（所有 `adb`/`fastboot` 必带 `-s HA2A1PT2`，严禁触碰 `BH905ND69G`）；刷前确认 `battery-voltage >= 3500 mV` 且 `battery-soc-ok=yes`；仅通过 `flash_verified_boot.py --write` 写入 `boot_a`（`floor=1738713600`、`footer=0`、`parent=3`）并验证全量回读；每次实测结束必须恢复 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）并验证回读与 Android 电量健康。

关键入口：[当前状态](CURRENT-STATUS.md)、[Wi-Fi](WIFI-STATUS.md)、[充电](CHARGING-STATUS.md)、
[目录维护](MAINTENANCE.md)、[复现范围](REPRODUCIBILITY.md)、[从零基础构建](CLEAN-BUILD.md)。

### Stage 5 Window 1 验收里程碑（2026-11-30）
- [x] Stage 5 W1（`EldenRtc` + `EldenPen` 默认关闭、`--w1-rtc-pen` `ert=1 epn=1`、`1014 B <= 1023 B`）：已完成 WSL `Ubuntu-22.04` 增量编译、静态审计、`HA2A1PT2` 真机验收与 Stock Android 绿锁恢复（证据：`docs/evidence/stage5-w1-rtc-pen-hardware-20261130.json`）。
- [x] Stage 5 W2（共享早期 SMMU `0x1401` + ADSP compute session 3 + 默认关闭 `EldenMotion`、`--w2-motion` `emo=1`、`1020 B <= 1023 B`）：已完成 WSL 增量编译、静态审计、`HA2A1PT2` 真机验收（5 路由 `fault=0/0` + ADSP SSC `0x190` 双向握手 + 全主线零回归）与 Stock Android 绿锁恢复（证据：`docs/evidence/stage5-w2-smmu-motion-hardware-20261130.json`）。
- [x] Stage 5 W3（默认关闭 `EldenCamera` + `EldenWake` + `SharedI2c10` + 6 路由 SMMU、`--w3-camera-wake` `eca=1 etw=1`、`1014 B <= 1023 B`，零音频/马达/GPU）：已完成 WSL 增量编译、静态审计、`HA2A1PT2` `r5` 真机终验（6 路由 `fault=0/0` + Camera `wl2868c_id=0x82`/`pins_rc=0`/`dma_rc=0`/`session_rc=0`/`stopped=0` + Wake `ready=1`/`stopped=0` + Backlight `mode=6`/`stop=1` + Stage 3 `REBOOT_FENCE durable=1 closed=1` + W1/W2/BLE 全项零回归 + 0 panic）与 Stock Android 绿锁恢复（证据：`docs/evidence/stage5-w3-camera-wake-hardware-20261130.json`）。
- [x] Stage 5 W4 Phase 0（默认关闭双马达 `EldenHaptics` AW86937 零输出探针 `ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=0` + `sm8750_gcc_vote_owner` 共享投票锁，零音频/扬声器/`PlugIn.c`/GPU、`--w4-haptics` `eha=1`、`1020 B <= 1023 B`）：已完成 `p0-r3` DFS 19.2 MHz 档位与硬件门控 CBCR 修复、WSL 编译/预链接/静态审计、`HA2A1PT2` 真机验收（双 AW86937 `0x5a`/`0x5b` `id=0x9370/0x9370`、`waves=5/5` SRAM 回读通过、`ready_mask=0x3`、`starts=0/0` 零振动、`ELDEN_HAPTICS stopped; maps retained` + W1/W2/W3/Stage 3/BLE 全项零回归 + 0 panic）与 Stock Android 绿锁恢复（证据：`docs/evidence/stage5-w4-haptics-phase0-hardware-20261130.json`）。
- [x] Stage 6 基础功能综合集成验收（严格 2/2 连续冷重启终验通过，`stage6-r2` 镜像 `38328703...`，session `d041fdced753e16e`，`1738713600/0/3`，`boot-args=1020 B <= 1023 B`）：在 `tools/link_stage5_w4_kernel.py` 修复 `EldenSdamRecovery.inc` 漏合入 `6ef839d` `eldenShutdownPersistentData()` + `RB_QUICK` 路径后，连续 2 次冷重启（无重刷）全部严格通过：**2/2 零 panic**、2/2 5/5 `ELDEN_DATA UNMOUNT err=0` + `ELDEN_DATA REBOOT_FENCE durable=1 closed=1` + `ELDEN_UFS_IDLE stop=0` + `ELDEN_RPC RESET_AFTER_SYNC route=sdam-v7`、Stage 3 持久 Data 连续增长（`present` `245132 -> 247032 -> 253500`，`errors=0`）、AppleKeyStore `selector=11`（`29/29` & `31/31`）、BLE `ext=88/67`（`incomplete=0 malformed=0`）、W1–W4 Phase 0（双 AW86937 `0x9370/0x9370` `max_gain=0/0` `starts=0/0` 零振动）全通干净停机，并已恢复 Stock Android 绿锁（`99%` / `4412 mV` / `29.1°C`）（终验实录：`docs/evidence/stage6-basic-integration-pass-20261130.json`；保留首轮实录 `docs/evidence/stage6-basic-integration-20261130.json`）。后续仍严格保留待用户拍板的短边 PD（`pd-r5`）、W4 Phase 1–5 马达校准、AW88461 扬声器衰减保护讨论、Wi-Fi 信道复测与 Stage 7 GPU 合入。
