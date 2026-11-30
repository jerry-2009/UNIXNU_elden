# Elden 全项目唯一权威路线图（PLAN）· 2026-11-30

> **权威声明**：本文档（`D:\Desktop\Git\UniXNU_elden\docs\PLAN.md`）为 UniXNU Elden（Lenovo Y700 四代 `TB322FC` / `HA2A1PT2` / `SM8750`）全项目**唯一权威路线图**。两仓历史计划、旧版 GPU 路线图与逐轮过程稿均已归档至对应仓库 `docs/archive/`（主线旧快照见 [20261121/PLAN.md](archive/20261121/PLAN.md)）。

## 1. 主线阶段总览（Stage 1–6 全部收口，Stage 7 独立推进中）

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
7. **Stage 7（当前活跃推进中）— GPU Phase 1 独立集成（`codex/elden-gpu-mainline-integration`）**：
   - **隔离原则**：主线 `D:\Desktop\Git\UniXNU_elden` `main` 保持在 `8108703`（纯文档整理外零触碰内核源码），GPU 独立集成在工作树 `C:\Users\Cisco He\.codex\worktrees\elden-gpu-mainline-integration\UniXNU_elden` 推进，完成硬件闭环并经用户拍板后再合回 `main`。
   - **实时推进状态（`p1-r1..p1-r4`）**：`p1-r1` 止步 `prepare_inputs()`（`833000000` 非精确 OPP）；`p1-r2` 打通 `prepare_inputs`（`soc_id=0x27f`、`speed_bin=0xe8`、`832000000` Hz）止步 `GPU power`；`p1-r3` 修复 `wait_mask` 打通 **`prepare_inputs` (`832000000`) / `GPU power` / `CM3 SYSRESET` / `Secure CX` / `bus votes` / `GMU SMMU` (`gmu_step=7`)**；`p1-r4`（`46ffe584...`，0 panic、全主线零回归，Stock 绿锁已恢复）验证 `smmu_plan banks=0/2 slots=0/1/2`，将 `GPU SMMU GPU` `0xe00002d5`（`kIOReturnBusy`）精确定位至 **`NativeAdrenoGpuContext::bringUp()` `Step::Allocate`（`gpu_step=1`）**；下一步 `p1-r5` 排查 `Step::Allocate` 内存/池分配路径并补充 `g.gpu_report` 诊断。

## 2. 待用户拍板 / 在场门禁项（未获授权严禁越界）

1. **短边 PD 实测（`pd-r5`）**：短边 PD 接入与 FCC 覆写实机充电/旁路复测。
2. **Stage 5 W4 Phase 1–5 双马达校准**：双 AW86937 增益/升压/波形/热限与双载校准（未获确认前严格维持 `ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=0/0` 零振动）。
3. **AW88461 扬声器衰减保护讨论**：未与用户完成衰减限幅与硬件保护方案讨论前，音频/扬声器输出严格保持禁用。
4. **Wi-Fi 信道复测**：针对 5220 MHz 信道 EAPOL 卡顿现象与 `r98` 黄金基线的路由器/信道对照复测。
5. **Stage 7 GPU 合回 `main`**：独立集成支线 `codex/elden-gpu-mainline-integration` 硬件验收闭环后，经用户拍板再合回主线 `main`。

## 3. 构建与安全红线

- 源码唯一入口：`D:\Desktop\Git\UniXNU_elden` `main`；仅按显式路径 `git commit --only` 提交并 push，严禁混入未追踪或私有文件。
- 构建通道：`CiscoMac` 在线时单任务显式 `--jobs 1`；WSL `Ubuntu-22.04`（`/opt/unixnu-linux`）作为 2 分钟增量重建与离线回退通道，并诚实记录溯源边界（详见 [WSL-BUILD-STATUS.md](WSL-BUILD-STATUS.md)）。
- 硬件安全红线：唯一目标设备 `HA2A1PT2`（所有 `adb`/`fastboot` 必带 `-s HA2A1PT2`，严禁触碰 `BH905ND69G`）；刷前确认 `battery-voltage >= 3500 mV` 且 `battery-soc-ok=yes`；仅通过 `flash_verified_boot.py --write` 写入 `boot_a`（`floor=1738713600`、`footer=0`、`parent=3`）并验证全量回读；每次实测结束必须恢复 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）并验证回读与 Android 绿锁电量健康（详见工作台 `Y700-Elden/docs/FLASHING-RECOVERY-GUIDE.md`）。

关键入口：[当前状态与文档索引](CURRENT-STATUS.md)、[文档总入口](INDEX.md)、[Wi-Fi](WIFI-STATUS.md)、[充电](CHARGING-STATUS.md)、[WSL 编译手册](WSL-BUILD-STATUS.md)、[目录维护](MAINTENANCE.md)、[复现范围](REPRODUCIBILITY.md)、[从零基础构建](CLEAN-BUILD.md)。
