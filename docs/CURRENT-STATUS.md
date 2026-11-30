# Elden 当前状态 · 2026-11-30

> **构建环境与路线入口**：`CiscoMac` 已恢复在线（单任务显式 `--jobs 1`），本机 WSL `Ubuntu-22.04` 继续作为 2 分钟增量重建与离线回退通道（见 [WSL 编译现状与手册](WSL-BUILD-STATUS.md)）。全项目唯一权威路线图见 [PLAN.md](PLAN.md)。

## 已固化基线：Wi-Fi r98（Stage 1 完成）

Wi-Fi `r98` 已在真机 EDL 首次冷启一次通过完整 WPA2 四次握手、受控端口开放、DHCP DORA 及 `en0` L3 双向收发，固化为后续所有阶段的唯一主线联网基线：[r98 实机实录](evidence/wifi-station-r98-hardware-20261129.json)。

- **源码 commit**：`d6f8bda`（`d6f8bdaa940c8424e2714019f44c9de47f2b1a8c`，核心文件 `drivers/EldenWifi/portable/station/StationOemEapolCritical.py`）。
- **成功镜像**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-station-r98-20261129\boot-signed-r98.img`，SHA256 `8058d2edffb617f513cb23a4790918f982dba88504f1e64801cd4e73f2966d6d`，session `df7ebf17fc46d426`（`boot_nonce` `dc1f6f0adfe8b231`）。
- **严格静态审计**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-station-r98-20261129\audit-r98.json`，SHA256 `4de820b42961165321152511c8a83284dec76415d31a91dd75066798dacfa7ac`（`accepted_static=true`、`rollback_index=1738713600`、`footer_location=0`、`parent_boot_chain_location=3`）。溯源边界：`full_asset_source_closure=false`，本镜像采用 WSL `Ubuntu-22.04` 增量重建，复用已固定的父级内核/原生/核心对象及预构建启动资产，不冒称从零完整源码闭环。
- **WSL 2 分钟增量构建要点**：在 WSL `Ubuntu-22.04` 中使用 `/opt/unixnu-linux` 工具链与 `/root/llvm-20/bin/clang`，同步 `StationOemEapolCritical.py` 后依次执行 `build_wifi_station_runtime.py` → `build_wifi_station_kernel.py` → `prepare_v91_entry.py` → `build_v91_boot.py --require-wifi-station --wifi-bluetooth --portable-fat` → `audit_v91_boot.py --wifi-bluetooth`。
- **真机验收日志**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-r98-20261129-run1\usb\20261129-015233.bin`（207,435 B，SHA256 `85a49a4b7d5b979ff92a0927280980ae847ebcebe397edd7978218576847bb37`）。EDL 首次冷启一次通过：`port=1 keys=2 RX=112 TX=71 EAPOL=4/2 done=42 ack=14`，完整 DHCP DORA 获取 `192.168.68.50`，并验证 ARP、IGMPv3、mDNS、SSDP 双向收发。

这份文档只列当前事实；逐轮旧记录已原样保存在[历史快照](archive/20261121/CURRENT-STATUS.md)，源码／构建与实机日志各自保持原 SHA。

| 项目 | 当前证据 | 仍缺验收 |
| --- | --- | --- |
| Wi-Fi（Stage 1 基线） | `r98`（`d6f8bda`，`8058d2ed...`）EDL 首次冷启一次通过：`port=1 keys=2 RX=112 TX=71 EAPOL=4/2 done=42 ack=14`，DHCP DORA 获取 `192.168.68.50`，ARP/IGMPv3/mDNS/SSDP 双向收发。[r98 实录](evidence/wifi-station-r98-hardware-20261129.json) | 系统设置交互、重连、睡眠恢复及与蓝牙共享 WCN 共存 |
| 电源（Stage 2 收尾） | `pd-r3`/`pd-r4` 已合入 `LinkSource`、`PdBootstrap` 错峰/无 20s 掉电/干净 `stop=1` 与 `elden-wcn-power=4 + ep2`（1023 B）：PPS 9V/5A 交接 `phase=1→6 error=0 restored=1`、`WLS 9.035V×506mA≈4.57W`（原厂 `i_sdp=500` 限幅）、`bypass,80,40-60,stock` 四模式 `charge_errors=[]`，突破 `step=628`（`bss=32` `EAPOL=2/1`）。[实录](evidence/charge-pd-link-r3-r4-hardware-20261129.json) | 突破原厂 `i_sdp=500` 的合法持续正净充电、9V PD 并发完成 DHCP `192.168.68.50`、真实物理旁路及完整低 SOC 周期 |
| 根卷／GUI | 128GiB UFS 根卷，launchd、SpringBoard、Settings、真实上滑与点击已有记录 | 持久应用 Data、长时稳定与流畅度 |
| 触控／显示 | 独立 Digitizer/HID、抬指链；CPU 显示约 60ms 样本，实指反馈明显改善 | 长时鬼触排除、完整 GPU 显示 |
| CPU／RAM | 八核实际 online/work/timers/ipis=ff；诊断 RAM 6GiB、GUI 8GiB 有独立实录 | 全 16GB 安全地址压力验证；不要强制全核满载 |
| UFS／Data（Stage 3 验收通过） | 持久 2GiB APFS Data（`sdp=2 edw`，镜像 `48ea27f4...`，审计 `97c936c9...`，`1738713600/0/3`，`boot-args=1002 B`）连续 2 次冷重启通过：`ELDEN_RAM_PERSIST state=2 present>=149440 errors=0`、`ELDEN_ICON_CPU error=0`、`ELDEN_BT_RUNTIME prepared=1 error=0`、`ELDEN_KEY_EVENTS selector=11 result=0`、零 panic 干净卸载 `/private/var`（`err=0`）并捕获 `ELDEN_DATA REBOOT_FENCE durable=1 closed=1` 与 `ELDEN_UFS_IDLE stop=0` 回程 fastboot。[实录](evidence/stage3-persistent-data-hardware-20261129.json) | 完整 16GB 压力验证与长时耐久性 |
| USB／回程 | 内核 CDC 日志、会话绑定 RPC、panic 定时 SDAM 返回 fastboot，完整 stock 恢复 | 断线／异常供电长期恢复 |
| 蓝牙（Stage 4 推进） | ASPM 三联补丁镜像（`30bb1224...`，审计 `7f2e995c...`，`1738713600/0/3`，`boot-args=1002 B`）连续 2 次冷重启彻底消除 `CEPWR_SCAN`（`0` 次、`rewake=0`），BLE 扩展扫描（Boot #1 `ext=100` `out=69/up=169 dropped=0`，Boot #2 `ext=54` `out=63/up=117 dropped=0`）与 Stage 3 持久 Data（`present=167883`，0 panic `REBOOT_FENCE durable=1 closed=1`）全通；但 Boot #1 TX #1 后 `WBM=0` 且 WMI `events=851` 冻结，`CEPWR_TX scratch=2 wake=1 win=4000003c ee=2 err=cafecace` 证伪 PCIe/UMAC 休眠为 TX 冻结唯一根因，而 Boot #2（`TX=0`）WMI 持续运行至 `events=1247` 不冻结。[ASPM 实录](evidence/stage4-aspm-wifi-bt-coex-hardware-20261129.json) · [bt-r2/r3 实录](evidence/bt-wifi-coex-r2-r3-hardware-20261129.json) | 定位并修复并发 BLE 扫描下 TX #1 后 WBM=0/WMI 冻结（BTCOEX/BTC 或 TX DMA），打通同一窗口内 Wi-Fi `port=1 keys=2` + DHCP `192.168.68.50` + ≥60s L3 双向并发、Settings 列表、配对与睡眠恢复 |
| 其他外设 | `offline-peripheral-fixes` 有笔/触觉/运动/RTC/相机离线交付；GPU 另在独立工作树 | 主线逐项评审及实机（Stage 5）；GPU 最后独立衔接（Stage 7）；马达和喇叭未经讨论衰减保护保持禁用 |

## 当前主线阶段顺序

1. **Stage 1（已收口）**：固化 Wi-Fi `r98`（`d6f8bda` / `71459fd`）联网基线。
2. **Stage 2（基线收口，短边 PD `pd-r5` 待拍板）**：完成 `pd-r3`/`pd-r4` 链路收口与 `pd-r5` FCC 覆写准备。
3. **Stage 3（已收口）**：2GiB 持久可写 APFS Data（`6ef839d`）连续 2 次冷重启零 panic、`REBOOT_FENCE durable=1 closed=1` 与 `ELDEN_UFS_IDLE stop=0` 通过。
4. **Stage 4（基线收口，Wi-Fi 信道复测待拍板）**：PCIe RC ASPM L0s/L1 清除与 BLE 扩展扫描共存（`ff8d435`）。
5. **Stage 5（W1–W4 Phase 0 全部收口）**：W1 RTC+Pen（`b9ddfdc`）、W2 SMMU+Motion（`dd3c2bd`）、W3 Camera+Wake+Backlight（`e8809b3`）、W4 Phase 0 双 AW86937 零振动探针（`b76e9f7`）全部真机验收通过。
6. **Stage 6（严格 2/2 连续冷重启终验通过）**：`8108703` 统一主线镜像 `boot-signed-stage6-r2.img`（`38328703...`，`1738713600/0/3`，`boot-args=1020 B`）完成 2/2 连续冷重启严格验收（0 panic + `ELDEN_DATA REBOOT_FENCE durable=1 closed=1` + `ELDEN_UFS_IDLE stop=0` + W1–W4 Phase 0 全通，[终验实录](evidence/stage6-basic-integration-pass-20261130.json)）。
7. **Stage 7（Phase 1 严格 2/2 连续冷启验收通过，合入 `main` 待拍板）**：GPU Phase 1 `p1-r7`（`da5b140b...`，审计 `64ec0391...`，独立分支 `codex/elden-gpu-mainline-integration`）通过 `wait_adsp_scm_idle()` + `elden_scm_invoke` 有界 `tr=2` 重试修复 ADSP/GPU TrustZone SMC 竞争，无重刷连续 2 次冷重启**严格 2/2 全通**（0 panic、`ZAP rc=0 phase=6 auth=1`、`BO fence scratch=0x8750830 health=0`、`startup rc=0`、`ELDEN_GPU RPC quiesce=0` 严格先于 `ELDEN_UFS_IDLE stop=0`、`ELDEN_ADSP stage=13`、Stage 3/W1–W4/BLE 全零回归，Stock 绿锁已恢复），合入 `main` 与 Phase 1.5 待用户拍板。

源码唯一入口是本仓 `main`。详见唯一权威计划 [PLAN.md](PLAN.md)、[Wi-Fi 状态](WIFI-STATUS.md)、[充电状态](CHARGING-STATUS.md) 与 [维护记录](MAINTENANCE.md)。

## Stage 5 Window 1（`EldenRtc` + `EldenPen`）真机验收完成（2026-11-30）
- **镜像与审计**：`boot-signed-stage5-w1-r7.img`（SHA256 `3e1c10a62ccce257ad251e4750c30d7c5193810b5c3042deac8df44eadee66a9`，session `4b80de37c3f607a2`，`accepted_static=true`，`1738713600/0/3`，`boot-args=1014 B <= 1023 B`，30 个 Apple 区域完好，`full_asset_source_closure=false`）。
- **实机日志**：`20261129-165429.bin`（SHA256 `82f3751e4e9e6a3c2aac4aadb9d378018ce17c06b8d496636af83a163d5acb8d`），证据归档 `docs/evidence/stage5-w1-rtc-pen-hardware-20261130.json`。
- **RTC（`ert=1`）**：PMK8550 `SID0 PPID=0x061` SPMI v7 只读观察通道、`ArmDTPlatform` 直接时钟回退注册与 `ELDEN_RTC stopped` 严格先于 `ELDEN_UFS_IDLE stop=0`（见证据 JSON 逐行记录）。
- **AP501U 触控笔（`epn=1`）**：`ELDEN_PEN` 109B SPI 只读旁路（`rx=1 bytes=109`）与独立 Stylus HID 启动/安全停止（`released=1 result=0`），指触 `ELDEN_TOUCH` 3367 帧零回归。
- **主线零回归**：Stage 3 持久 Data（`state=2 writes=38969 syncs=4939 present=214533 errors=0`）+ 零 panic `ELDEN_DATA REBOOT_FENCE durable=1 closed=1` + 蓝牙 BLE `ext=82` 零回归。
- **Stock 绿锁恢复**：已通过 `flash_verified_boot.py --write` 刷回 Stock `boot_signed.img`（`8b8e72...65890`），核验 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `87%` / `4308 mV`。

## Stage 5 Window 2（共享早期 SMMU `0x1401` + `EldenMotion`）真机验收完成（2026-11-30）
- **镜像与审计**：`boot-signed-stage5-w2-r3.img`（SHA256 `4088a0fcb035b0b7d75b0ca9909e6ce2bbe66aa56cd44ea56be0ce73742728e9`，session `5b42b3e02a62ea2c`，审计 SHA256 `3deb88f7d7fc4b6cebfb505accda441552f39b975863554647751b3d8fc166db`，`accepted_static=true`，`1738713600/0/3`，`boot-args=1020 B <= 1023 B`，30 个 Apple 区域完好，`full_asset_source_closure=false`）。
- **实机日志**：`20261129-181343.bin`（206,894 B，SHA256 `7c523aebccb629a9b0f19cae09a1e528af6d077e0df902d9634750bf60a65c71`，0 panic），证据归档 [stage5-w2-smmu-motion-hardware-20261130.json](evidence/stage5-w2-smmu-motion-hardware-20261130.json)。
- **共享早期 SMMU（5 路由原子提交）**：`ELDEN_SMMU_SHARED ready=1 groups=5 routes=5 wifi=bank7/slot8/asid1 sensor=bank8/slots9..12/asid2/pa=8d4772000/iova=40000000 fault=0/0`（Wi-Fi `0x1401` + ADSP compute session 3 `0x1003/0x1043/0x1063/0x1083`，摄像头槽位 `camera=0` 保持空置），Wi-Fi 与触控 `slot 7`（3397 帧 `detach=0 stage=8`）零回归。
- **运动传感器与 CoreMotion（`emo=1`）**：`ELDEN_MOTION` 完成 `qrtr-prepare rc=0`、HID 60B 加速度/陀螺仪描述符与 Orientation 消费者就绪、ADSP SSC `0x190`（`node=5 port=21`）双向 QMI 握手（`raw_client=0` 32B `SNS_CLIENT_RESP_V01` 与 68B accel / 67B gyro `SNS_CLIENT_REPORT_IND_V01`；精确记录无 Android `persist/sensors/registry` 预置时 ADSP 返回 0 SUIDs 的真实硬件边界）以及优雅停机 `ELDEN_MOTION stopped; maps retained`。
- **全主线零回归**：W1 `ELDEN_RTC`（`+105s`）+ `ELDEN_PEN`（109B SPI 旁路）+ Stage 3 持久 Data（`state=2 writes=38695 syncs=5035 present=227123 errors=0`，0 panic `REBOOT_FENCE durable=1 closed=1`）+ `ELDEN_UFS_IDLE stop=0` + BLE `ext=76` 零回归。
- **Stock 绿锁恢复**：已通过 `flash_verified_boot.py --write` 恢复 Stock `boot_signed.img`（`8b8e72...65890`）并核验 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `91%` / `4309 mV`。

## Stage 5 Window 3（`EldenCamera` + `EldenWake` + `SharedI2c10` + 6 路由 SMMU）真机验收完成（2026-11-30）
- **镜像与审计**：`boot-signed-stage5-w3-r5.img`（SHA256 `c24ec9a4067ce31faec3e4168dd357f2f88587504d4247d1f3fa850f421e9048`，session `20ccc89f33353cc2`，审计 SHA256 `9272357307a951792b459b12afffc90c156f77f472dedd0ce918b9dd4f8ea218`，`accepted_static=true`，`1738713600/0/3`，`boot-args=1014 B <= 1023 B`，30/30 Apple 区域完好，零 `__mod_init_func`，零音频/马达/GPU，`full_asset_source_closure=false`）。
- **实机日志**：`20261129-204759.bin`（182,180 B，SHA256 `3002c80fa1f1ac1f43dafaab6e87f5b97cf58f956753b319d8f0b8a1beb5af3f`，0 panic），证据归档 [stage5-w3-camera-wake-hardware-20261130.json](evidence/stage5-w3-camera-wake-hardware-20261130.json)。
- **6 路由共享早期 SMMU**：`ELDEN_SMMU_SHARED ready=1 groups=7 routes=6 wifi=bank7/slot8/asid1 sensor=bank9/slots10..13/asid3/pa=8d47a5000/iova=40000000 camera=bank8/slot9/asid2/sid=0x1c00/bufs=4/iova=20000000 fault=0/0`；`W2SharedBridge.inc` 识别 Slot 7 触控对等路由，零故障零冲突。
- **摄像头（`eca=1`）与共享 I2C10 背光**：`ELDEN_CAMERA` 完成 `wl2868c_id=0x82(rc=0)`、`en=0x80`、`pins_rc=0`、`dma_rc=0 session_rc=0`、`w3-worker ready=1` 及优雅停机 `ELDEN_CAMERA stopped session_rc=0 clocks_rc=0 power_rc=0`；`ELDEN_BACKLIGHT` 共享 SE2 总线 `mode=6` 发布 `AppleARMBacklight` 并在关机前干净 `stop=1 worker-done=1 restored=1`。
- **唤醒与休眠（`etw=1`）**：`ELDEN_WAKE` 完成 `ready=1 bind_rc=0 gen=1 sync_self_ack_rc=-16 nvt_0x50_13=1 nvt_0x50_11=1 rejected=1` 及优雅停机 `ELDEN_WAKE stopped stop_rc=0 retire_rc=0`。
- **全主线零回归**：Stage 3 持久 Data 补全 `--keep-packed-data` 后完整恢复 `ELDEN_DATA_STORE open mode=2 ok=1 first=218624000 blocks=524305 why=ok`、`ELDEN_DATA_PERSIST_SUMMARY state=2 writes=23067 syncs=4018 present=227423 errors=0`、`ELDEN_DATA REBOOT_FENCE durable=1 closed=1`、`ELDEN_UFS_IDLE stop=0` + W1 RTC `+150s` / Pen 109B + W2 Motion `svc=0x190` + BLE `ext=251` + `MACH Reboot`（0 panic）。
- **Stock 绿锁恢复**：已通过 `flash_verified_boot.py --write` 立即恢复 Stock `boot_signed.img`（`8b8e72...65890`）并核验 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `98%` / `4415 mV`。

## Stage 5 Window 4 Phase 0（`EldenHaptics` 双 AW86937 零输出探针 `p0-r3`）真机验收完成（2026-11-30）
- **镜像与审计**：`boot-signed-stage5-w4-p0-r3.img`（`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage5-w4-p0-r3-20261130\boot-signed-stage5-w4-p0-r3.img`，SHA256 `6a7659c7fecf7aa8f50be764bfc229ef0e11c8c129d6a92f922aacad19af28d7`，session `f5ea92aa7df61273`，审计 SHA256 `97acdf726cf6fb2344b386c3842c650c264a00a1ad8bdde907405ff06fd7496b`，`accepted_static=true`，`1738713600/0/3`，`boot-args=1020 B <= 1023 B`，30/30 Apple 区域完好，0 个 `__mod_init_func`，`ELDEN_HAPTICS_HAS_LIMITS=0`、`max_gain=0/0`、零音频/扬声器/`PlugIn.c`/GPU，`full_asset_source_closure=false`）。
- **实机日志**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-stage5-w4-p0-r3-20261130\usb\20261130-005749.bin`（206,740 B，SHA256 `8e5025475f30d1a6102b805298fc45812698580f2b4f5cb9907ec00d44689926`，0 panic），证据归档 [stage5-w4-haptics-phase0-hardware-20261130.json](evidence/stage5-w4-haptics-phase0-hardware-20261130.json)。
- **关键修复（`p0-r3`）**：定位 `p0-r2` `platform_acquire rc=-16` 根因为 SM8750 QUPv3 SE6 RCG 默认开启 DFS（`dfs & 1`），在 `drivers/EldenHaptics/Platform.c` 中实现精确 19.2 MHz `SE_PERF_DFSR(0..7)` 档位扫描与 `GENI_CLK_SEL` 选择（不改写 `CFG_RCGR`/`UPDATE`）、兼容硬件门控 AHB CBCR（`CLK_HW_CTL` bit 1）并保留 `sm8750_gcc_vote_owner` 互斥锁。
- **双 AW86937 零输出验收（`eha=1`）**：`ELDEN_HAPTICS phase0 rc=0 ready_mask=0x3 id=0x9370/0x9370 waves=5/5 limits=0 max_gain=0/0 starts=0/0 thermal_ready=0 batt=1 temp=2650 ep=1 cyc=16`、`ELDEN_HAPTICS service ready; raw register/gain access disabled`，关机链首位干净退出 `ELDEN_HAPTICS stopped; maps retained`（零物理振动）。
- **全主线零回归**：W1 RTC（`+186s`）/ Pen（109B SPI 旁路）+ W2 6 路由 SMMU（`fault=0/0`）/ Motion（`ssc_up=1 rx=4`）+ W3 Camera / Wake / Backlight（`mode=6`, `stop=1 restored=1`）+ Stage 3 持久 Data（`present=236027 errors=0`、`ELDEN_UFS_IDLE stop=0`）+ BLE（`ext=131`）全项零回归，0 panic。
- **Stock 绿锁恢复**：已通过 `flash_verified_boot.py --write` 立即刷回 Stock `boot_signed.img`（`8b8e72...65890`，全量回读匹配），`adb -s HA2A1PT2` 实测确认 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `97%` / `4412 mV` / 温度 `28.1°C`（USB 供电）。

## Stage 6 基础功能综合集成验收 · 连续 2 次冷重启首轮实测（2026-11-30 · 部分通过 / 关机末期 Panic 待收口）
- **复用镜像与基线**：复用 `b76e9f7` 主线签名镜像 `boot-signed-stage5-w4-p0-r3.img`（SHA256 `6a7659c7fecf7aa8f50be764bfc229ef0e11c8c129d6a92f922aacad19af28d7`，session `f5ea92aa7df61273`，`accepted_static=true`，`boot-args=1020 B <= 1023 B`，`1738713600/0/3`，零音频/零马达起振/零 GPU），证据归档 [stage6-basic-integration-20261130.json](evidence/stage6-basic-integration-20261130.json)。
- **双次冷启动日志**：
  - **Boot #1**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-stage6-integration-20261130\boot1-console\20261130-011355.bin`（196,544 B，SHA256 `f2e7a3cee0c1e5b64ad65ad454fd9da0f44e2f1ff3ec746c64fe30ff53e5c837`；JSON SHA256 `28b9e85828963143cf56c1bafc69d94496c1ca8d4b0f1812eef1b0f06e06a46e`）。
  - **Boot #2（不重刷镜像，经 `fastboot -s HA2A1PT2 reboot` 冷启动）**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-stage6-integration-20261130\boot2-console\20261130-012037.bin`（205,147 B，SHA256 `595bbf0e8ea8264cef78a015a4624c4bdd4d778fe354ccf2e85090f6f1c5a5a1`；JSON SHA256 `52a9078ff5ff11ff5eec3aef0882d69f288f2defdb152b764bf8b3d861be8c16`）。
- **功能与零回归子项（2/2 全通）**：
  - Stage 3 持久 Data：两次均 `ELDEN_RAM_PERSIST state=2 errors=0`，`present` 跨冷重启由 `236027` 干净增长至 `241187`（`+5160` 页），`ELDEN_UFS_IDLE stop=0`、APFS `EldenData`（`disk1s1`）均干净卸载（`nx_num_vols_mounted is 0`），AppleKeyStore `selector=11 result=0`（Boot #1 `34/34`、Boot #2 `40/40`）。
  - Stage 4 BLE：两次均 `incomplete=0 malformed=0`（Boot #1 `ext=54`，Boot #2 `ext=64`）。
  - Stage 5 W1–W4 全开零回归：W1 `ELDEN_RTC` 两次均 `+105s` 干净停机 + `ELDEN_PEN` 109B SPI 旁路干净释放；W2 `ELDEN_SMMU_SHARED ready=1 routes=6 fault=0/0` + `ELDEN_MOTION ssc_up=1` 干净停机；W3 `ELDEN_CAMERA`（`session_rc=0 clocks_rc=0 power_rc=0`）+ `ELDEN_WAKE`（`stop_rc=0 retire_rc=0`）+ `ELDEN_BACKLIGHT`（`mode=6`, `stop=1 restored=1`）；W4 Phase 0 双 AW86937 `rc=0 ready_mask=0x3 id=0x9370/0x9370 limits=0 max_gain=0/0 starts=0/0`（零振动）+ 干净停机。
- **未通过门禁（严格据实记录）**：
  - **Boot #1 关机末期 Kernel Panic**：在 `EldenData` 与 `SystemCryptex` 干净卸载之后、执行根 OS 卷 `unmount(0) /`（`disk5s1`）时触发 `L3641: panic(cpu 0 caller 0xfffffff0076abbdc): vnode_rele_ext: vp 0xfffffff6bfdb4f10 usecount -ve : -1.  v_tag = 0, v_type = 8, v_flag = 84801. @vfs_subr.c:2692`，导致未到达 `ELDEN_DATA REBOOT_FENCE durable=1 closed=1`，设备经 `PANIC_WAIT seconds=180 route=sdam-v7` 自动安全回落至 fastboot（`4397 mV`、`battery-soc-ok=yes`）。
  - **Boot #2 关机末期超时 / 疑似同类回落**：180s 日志窗口内为 `0 panic`，但截断于 `L3759: unmount(0) /` 未捕获 `ELDEN_DATA REBOOT_FENCE`，设备于 `ELDEN_RPC ACK_COMMITTED` 后约 `184s` 回落至 fastboot，与同类根卷卸载末期 `PANIC_WAIT 180s` 行为一致。
- **Stock 绿锁恢复**：已立即通过 `flash_verified_boot.py --write` 刷回官方 Stock `boot_signed.img`（`8b8e72...65890`，全量回读匹配），`adb -s HA2A1PT2` 实测确认 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `97%` / `4421 mV` / 温度 `30.7°C`（USB 供电）。
- **待用户拍板的后续门禁项**：
  1. 短边 PD 实测（`pd-r5` FCC 覆写）；
  2. Stage 5 W4 Phase 1–5 双马达校准（未获确认前严禁起振）；
  3. AW88461 扬声器衰减与硬件保护方案讨论（未讨论前保持禁音）；
  4. Wi-Fi 路由器/信道复测（5220 MHz 信道 EAPOL 卡顿 vs `r98` 黄金基线）；
  5. Stage 7 GPU（`codex/elden-gpu-offline` @ `883417c` 按 `GPU-MERGE.md` 合入）待用户拍板启动。

## Stage 6 基础功能综合集成验收 · 严格 2/2 连续冷重启终验通过（`stage6-r2`，2026-11-30）
- **根因与最小修复**：定位首轮 `unmount(0) /`（`disk5s1`）`vnode_rele_ext`（`v_type=8/VBAD @vfs_subr.c:2692`）panic 根因为 `tools/link_stage5_w4_kernel.py` 读取的 WSL 缓存 `stage3-data-chain/objs12/ufs_src/guard-fc9d518f90f2-EldenSdamRecovery.inc` 生成于 `6ef839d` 之前，保留了 `if(storeMode()==2)rebootFlags=0;` 而未合入 `eldenShutdownPersistentData()` + `RB_QUICK`。已在 `tools/link_stage5_w4_kernel.py` 自动注入 `6ef839d` 的 `eldenShutdownPersistentData()` 与 `RB_QUICK` 并加编译期断言禁止回退（零触碰音频/马达 `max_gain={0,0}`/GPU）。
- **镜像与严格静态审计**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\live-stage6-r2-20261130\boot-signed-stage6-r2.img`（SHA256 `38328703387bf01a24ff003833b646e48b3588c39be255a0ade2572de0b22a0d`，`--keep-packed-data`，session `d041fdced753e16e`，审计 `audit-w4-resume.json` SHA256 `58cd8232ad2fcf8209d155fa0eb88d92df7b58b5f5ab8c79ded4c9b8d092a1af`，`accepted_static=true`，`boot-args=1020 B <= 1023 B`，`1738713600/0/3`，0 `__mod_init_func`，30/30 Apple regions 完好，`full_asset_source_closure=false`），证据归档 [stage6-basic-integration-pass-20261130.json](evidence/stage6-basic-integration-pass-20261130.json)。
- **双次连续冷重启实测（不重刷镜像，2/2 严格通过）**：
  - **Boot #1**：`20261130-015421.bin`（205,124 B，SHA256 `2fd443d4bd3214e83db218618b8d7dd25a3320f88972b287322e56b1c194698b`；JSON SHA256 `febadf50aae12f86e7671dbe82458c3b4b0ca32ff216143938435cf9dff3e74c`）：**0 panic**，5/5 `ELDEN_DATA UNMOUNT err=0`，`ELDEN_DATA REBOOT_FENCE durable=1 closed=1`，`ELDEN_UFS_IDLE stop=0`，`ELDEN_RPC RESET_AFTER_SYNC route=sdam-v7`；持久 Data `present=245132 -> 247032 (+1900) errors=0`，AppleKeyStore `selector=11` `29/29`，BLE `ext=88 incomplete=0 malformed=0`，W1 RTC `+121s`/Pen 109B、W2 SMMU 6-route `fault=0/0`/Motion `ssc_up=1`、W3 Camera/Wake/Backlight `mode=6`、W4 Phase 0 双 AW86937 `0x9370/0x9370 max_gain=0/0 starts=0/0` 全通干净停机。
  - **Boot #2（`fastboot -s HA2A1PT2 reboot` 无重刷冷启）**：`20261130-015743.bin`（201,145 B，SHA256 `947387188e9ca537d37401790d3783d017580577229f60f52541dfa68cff7ba7`；JSON SHA256 `76bd7a88f392c6a10b55df579a02f5340ea7db230d9697b7e65c8ce58b118c40`）：**0 panic**，5/5 `ELDEN_DATA UNMOUNT err=0`，`ELDEN_DATA REBOOT_FENCE durable=1 closed=1`，`ELDEN_UFS_IDLE stop=0`，`ELDEN_RPC RESET_AFTER_SYNC route=sdam-v7`；持久 Data `present=247032 -> 253500 (+6468) errors=0`，AppleKeyStore `selector=11` `31/31`，BLE `ext=67 incomplete=0 malformed=0`，W1 RTC `+105s`/Pen 109B、W2–W4 Phase 0 全通干净停机。
- **Stock 绿锁恢复**：已立即通过 `flash_verified_boot.py --write` 刷回 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`，全量回读匹配），`adb -s HA2A1PT2` 实测确认 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `99%` / `4412 mV` / 温度 `29.1°C`（USB 供电）。

## Stage 7 GPU Phase 1 实时推进状态（`codex/elden-gpu-mainline-integration`，2026-11-30）
- **独立工作树与分支**：`C:\Users\Cisco He\.codex\worktrees\elden-gpu-mainline-integration\UniXNU_elden`（分支 `codex/elden-gpu-mainline-integration`，主线 `main` 内核源码零改动，合入 `main` 待用户拍板）。
- **单次全链通过与归档（`p1-r6`）**：镜像 `boot-signed-stage7-gpu-p1-r6.img`（SHA256 `791e1678da5d72f1ab1d5603bb2768591285d6bdc7c2f55aadea34dc96aecc63`，`1738713600/0/3`，`boot-args=998 B`，零音频/马达 `max_gain=0/0`/无 `NativeAdrenoMetal.publish`）单次实测（`20261130-061129.bin`，`9f45d989...`）100% 通过 `ZAP rc=0 phase=6 auth=1`、`fence sub=0 wait=0 obs=3 scratch=0x8750830 health=0`、`startup rc=0 requested=832000000`、`display integration rc=0` 与 `ELDEN_GPU RPC quiesce=0`（严格先于 `ELDEN_UFS_IDLE stop=0`）。4 处真机修复（`RuntimeSource.py`、`prepare_gpu_firmware.py`）与证据 JSON 已推送至 `origin/codex/elden-gpu-mainline-integration`（不含任何二进制固件）。
- **连续 2 次冷重启稳定性验收（未过 GPU 门禁，暴露 SCM `tr=2` 竞争）**：复用已审计 `p1-r6` 镜像刷入 `boot_a` 并无重刷连续冷启 2 次（Boot #1 `20261130-062618.bin` `aa9e23ae...`，Boot #2 `20261130-062947.bin` `3e40c3a7...`）：两次均 **0 panic**，Stage 3（`present 276355→279373→287703 errors=0`、`REBOOT_FENCE durable=1 closed=1`、`ELDEN_UFS_IDLE stop=0`）、W1–W4（马达 `starts=0/0`）与 BLE（`ext=60`/`46`）零回归，且 `ELDEN_GPU RPC quiesce` 严格先于 `ELDEN_UFS_IDLE stop=0`；但 GPU 在 Boot #1 止步 `L544: Elden GPU zap rc=-536870198 phase=2 auth=0 tr=2 res=0x80000000`，Boot #2 止步 `L525: Elden GPU secure_cx rc=-5 tr=2 res=0x2 calls=1`，共同根因为 `Sm8750ScmInvoke` 未对 QCOM SCM `tr=2`（忙/并发竞争）做串行化与重试。
- **Stock 绿锁恢复**：已立即刷回 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`，全量回读匹配），`adb -s HA2A1PT2` 实测 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `98%` / `4387 mV` / 温度 `32.5°C`。
- **严格 2/2 连续冷重启验收通过（`p1-r7`，2026-11-30）**：定位 `p1-r6` `tr=2`（`QCOM_SCM_WAITQ_SLEEP`）根因为 GPU 与 `ELDEN_ADSP` PAS 加载（`stage 9→10`）并发争抢 TrustZone SMC。在工作树 `drivers/EldenGpu/RuntimeSource.py` 中新增 `wait_adsp_scm_idle()`（等待 `native_adsp_stats[0] >= 10` 后再调用 GPU Secure CX / ZAP SCM）与 `elden_scm_invoke` 有界 `tr=2`（`GET_WQ_CTX` + `WAITQ_RESUME` + `IODelay` 2–5 ms，保留 `tr=1`/`tr=-12` 处理）包装。
- **镜像与审计（`p1-r7`）**：`boot-signed-stage7-gpu-p1-r7.img`（SHA256 `da5b140b9cfe2a3398239936094f76b2e0370c1bf209a4d0eb1e6d7aaa56ef20`，session `190b6514eba072a9`，审计 SHA256 `64ec03912fa9247d7ef0d68c4e33ed8ff1ec039c1251ffe895bee73c47469b3f`，`accepted_static=true`，`1738713600/0/3`，`boot-args=998 B <= 1023 B`，零音频/马达 `max_gain=0/0`/无 `NativeAdrenoMetal.publish`）。
- **无重刷连续 2 次冷重启实测（2/2 全通）**：
  - **Boot #1**（`20261130-065926.bin`，SHA256 `5eaf77eeee9b6c7cd2ba9a0b36289d0bdd1a724cc89a5f67f20b6f8596e9fe04`）：**0 panic**，`adsp_scm_wait st0=9 st1=10 waited_ms=130`，`secure_cx rc=0`，`ZAP rc=0 phase=6 auth=1`，`fence sub=0 wait=0 obs=3 scratch=0x8750830 health=0`，`startup rc=0 requested=832000000`，`display integration rc=0`，`ELDEN_GPU RPC quiesce=0`（L3460）严格先于 `ELDEN_UFS_IDLE stop=0`（L3461），`ELDEN_ADSP stage=13 error=0`，`ELDEN_RAM_PERSIST state=2 present=292458→295776 errors=0`，`REBOOT_FENCE durable=1 closed=1`，W1–W4（马达 `max_gain=0/0 starts=0/0`）与 BLE（`ext=166`）零回归。
  - **Boot #2**（`20261130-070221.bin`，SHA256 `5c4949d93cd4df5b125bceb4d376b212e598705d5ee32c9d5f5544129e9db7a0`）：**0 panic**，`adsp_scm_wait st0=9 st1=10 waited_ms=70`，`secure_cx rc=0`，`ZAP rc=0 phase=6 auth=1`，`fence sub=0 wait=0 obs=3 scratch=0x8750830 health=0`，`startup rc=0 requested=832000000`，`display integration rc=0`，`ELDEN_GPU RPC quiesce=0`（L3476）严格先于 `ELDEN_UFS_IDLE stop=0`（L3477），`ELDEN_ADSP stage=13 error=0`，`ELDEN_RAM_PERSIST state=2 present=295776→299747 errors=0`，`REBOOT_FENCE durable=1 closed=1`，W1–W4（马达 `max_gain=0/0 starts=0/0`）与 BLE（`ext=130`）零回归。
- **Stock 绿锁恢复（`p1-r7`）**：已立即刷回 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`，全量回读匹配），`adb -s HA2A1PT2` 实测 `sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、电量 `96%` / `4343 mV` / `34.5°C`。
- **下一步**：Phase 1 已达成严格 2/2 连续冷启收口并归档推送至 `origin/codex/elden-gpu-mainline-integration`（`e55deca`，零二进制固件）；合入 `main` 与启动 Phase 1.5（`adrenoprobed`，需同步在 `eldenShutdownPersistentData()` 补充 `/System/Library/Extensions` 与 `/System/Library/LaunchDaemons` 关机前强制卸载）待用户拍板。

## 文档索引（活跃文档 vs `archive/`）

### 活跃主线文档（`UniXNU_elden/docs/`）
- **核心路线与状态**：[PLAN.md](PLAN.md)（全项目唯一权威计划）、[CURRENT-STATUS.md](CURRENT-STATUS.md)、[INDEX.md](INDEX.md)
- **构建与协作维护**：[WSL-BUILD-STATUS.md](WSL-BUILD-STATUS.md)、[CLEAN-BUILD.md](CLEAN-BUILD.md)、[CLEAN-INPUTS.md](CLEAN-INPUTS.md)、[REPRODUCIBILITY.md](REPRODUCIBILITY.md)、[MAINTENANCE.md](MAINTENANCE.md)、[DEVIN-WORKER-WORKFLOW.md](DEVIN-WORKER-WORKFLOW.md)
- **活跃子系统状态与契约**：[WIFI-STATUS.md](WIFI-STATUS.md)、[CHARGING-STATUS.md](CHARGING-STATUS.md)、[INPUT-STATUS.md](INPUT-STATUS.md)、[DUAL-INPUT-CONTRACT.md](DUAL-INPUT-CONTRACT.md)、[DATA-SEED-OWNERSHIP.md](DATA-SEED-OWNERSHIP.md)、[USER-GUI-STORAGE.md](USER-GUI-STORAGE.md)、[FRAMEBUFFER-WC.md](FRAMEBUFFER-WC.md)、[MEMORY-EXPANSION.md](MEMORY-EXPANSION.md)、[TOUCH-REFERENCE-CHECK.md](TOUCH-REFERENCE-CHECK.md)、[NETWORK-INITIALIZATION.md](NETWORK-INITIALIZATION.md)、[BLUETOOL-LIFECYCLE.md](BLUETOOL-LIFECYCLE.md)、[WCN-PARENT-CLOCK.md](WCN-PARENT-CLOCK.md)、[WCN-SHARED-POWER.md](WCN-SHARED-POWER.md)、[WCN-SHUTDOWN.md](WCN-SHUTDOWN.md)、[WIFI-PLATFORM-SHUTDOWN.md](WIFI-PLATFORM-SHUTDOWN.md)、[WLAN-POWER-NATIVE.md](WLAN-POWER-NATIVE.md)
- **实证记录**：`docs/evidence/*.json`（原始只读证据，保留原路径与 SHA）
- **工作台硬件/刷机手册（跨仓）**：`D:\Desktop\Git\Patch\Y700-Elden\docs\INDEX.md`（含 `FLASHING-RECOVERY-GUIDE.md` 及 Devin/多子代理操作指南）

### 历史归档（`UniXNU_elden/docs/archive/`）
- `archive/20261130/`：已完成阶段的历史可行性/复用审计/评审报告（`AP501U-PENCIL-FEASIBILITY-20261114.md`、`HAPTICS-IPADOS-FEASIBILITY-20261114.md`、`UNIXNU-ORG-REUSE-AUDIT-20261115.md`、`CHARGING-ACCEPTANCE-REVIEW-20261119.md`、`PERIPHERAL-DELIVERY-REVIEW-20261119.md`、`SM8750-WIFI-REUSE-AUDIT-20261120.md`）
- `archive/20261121/`：2026-11-21 文档整合前原样快照（`PLAN.md`、`CURRENT-STATUS.md`、`WIFI-STATUS.md`、`HANDOVER-20261118.md`、`AGENTS-source-20261121.md`）
- `archive/pre-cleanup-20261111/`：早期 bringup 逐轮阶段报告与排查笔记
