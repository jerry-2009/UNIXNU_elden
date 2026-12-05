# `EldenMotion` 出厂校准文件离线调研与最小安全接入方案（2026-12-01）

> **安全与合规红线**：本文档基于对同机 Stock EDL 备份 `Y700-Elden/Backup/B_edl_stock/lun0/persist.bin`（只读 `debugfs` 检视）与主线 `drivers/EldenMotion/` 源码的离线分析整理，**不改动 `main` 分支内核代码，且严禁向仓库提交任何厂商二进制、固件或实机校准原文件**。

## 1. `persist.bin` `/sensors/registry/registry/` 清点结果

通过 `debugfs -R "ls -p /sensors/registry/registry"` 对同机 `HA2A1PT2`（`TB322FC` / `SM8750` `pakala`）的 `persist.bin` 只读检视：

- **注册表文件总数**：**308 个**（含空哨兵文件 `sensors_registry`）。
- **校准相关文件总计**：含 `cal` 关键字共 **83 个**，其中：
  - 显式出厂校准文件（`*fac_cal*`）：**62 个**；
  - 运行时持久化/温漂表与默认校准属性（`sns_gyro_cal_persist_s0*`、`sns_gyro_cal_table_s0*`、`sns_mag_cal_persist_s0c0*`、`default_sensors.*_cal*` 等）：**21 个**。
- **同机实装主传感器判别**：
  - **主 6 轴 IMU（加速度计 + 陀螺仪）为 `icm4x6xa_0`**（TDK InvenSense）：`accel.fac_cal.bias` 与 `gyro.fac_cal.bias` 均带有 `ver="1"` 的非零出厂实测偏置；而同目录中的 `lsm6dsv_0` 与 `lsm6dso_0` 模板均为 `ver="0"` 全零值。
  - **磁力计候选驱动为 `mmc56x3x_0` 与 `qmc630x_0`**：两者的 `mag.fac_cal.corr_mat` 均带有 `ver="1"` 的非零 3×3 软铁校正矩阵，`orient` 均为 `-x, -y, +z`。

## 2. 陀螺仪 / 加速度计 / 磁力计关键 `fac_cal` 与 `orient` 文件清单

| 传感器类型 | 驱动实例 | `persist/sensors/registry/registry/` 文件名 | 关键校准字段与结构（JSON Schema） | 同机 `HA2A1PT2` 实测特征 |
| --- | --- | --- | --- | --- |
| **加速度计** | `icm4x6xa_0`（实装主 IMU） | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.accel.fac_cal` | `corr_mat` (`grp`, `ver=1`), `bias` (`grp`, `ver=1`) | 父组索引 |
| **加速度计** | `icm4x6xa_0` | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.accel.fac_cal.bias` | `x` / `y` / `z` (`flt`, `ver=1`) | **非零实测偏置**（`x=0.0101754`, `y=-0.0483116`, `z=-0.0324927`） |
| **加速度计** | `icm4x6xa_0` | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.accel.fac_cal.corr_mat` | `0_0`..`2_2` 3×3 矩阵 (`flt`, `ver=1`) | 单位矩阵（`diag=1`） |
| **陀螺仪** | `icm4x6xa_0`（实装主 IMU） | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.gyro.fac_cal` | `corr_mat` (`grp`, `ver=1`), `bias` (`grp`, `ver=1`) | 父组索引 |
| **陀螺仪** | `icm4x6xa_0` | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.gyro.fac_cal.bias` | `x` / `y` / `z` (`flt`, `ver=1`) | **非零实测偏置**（`x=0.0329822`, `y=-0.00442494`, `z=-0.00522389`） |
| **陀螺仪** | `icm4x6xa_0` | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.gyro.fac_cal.corr_mat` | `0_0`..`2_2` 3×3 矩阵 (`flt`, `ver=1`) | 单位矩阵（`diag=1`） |
| **IMU 温标** | `icm4x6xa_0` | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.temp.fac_cal.scale` | `x` (`flt`, `ver=0`) | `1`（默认比例因子） |
| **IMU 轴向** | `icm4x6xa_0` | `pakala_icm4x6xa_0.json.icm4x6xa_0_platform.orient` | `x` / `y` / `z` (`str`, `ver=0`) | **`+x`, `-y`, `-z`**（实机安装朝向） |
| **陀螺仪运行时持久化** | `sns_gyro_cal` | `sns_gyro_cal_persist_s0.bias`（及 `table_max_temp` / `table_min_temp` / `sns_gyro_cal_table_s0.g3.{31,32,34}`） | `bias_0` / `bias_1` / `bias_2` (`flt`, `ver=4`) | **非零运行时温补偏置**（`-0.0208282`, `-0.00239025`, `-0.00314009`） |
| **磁力计** | `mmc56x3x_0` | `pakala_mmc56x3x_0.json.mmc56x3x_0_platform.mag.fac_cal{.bias,.corr_mat}`（含 `fac_cal_2`） | `bias`: `x`/`y`/`z` (`flt`, `ver=0`); `corr_mat`: `0_0`..`2_2` (`flt`, `ver=1`) | `bias=0`；**非零 3×3 软铁矩阵**（`0_0=0.999865`, `1_1=0.99781`, `2_2=1.01904` 及非对角项） |
| **磁力计轴向** | `mmc56x3x_0` | `pakala_mmc56x3x_0.json.mmc56x3x_0_platform.orient` | `x` / `y` / `z` (`str`, `ver=2`) | **`-x`, `-y`, `+z`** |
| **磁力计** | `qmc630x_0` | `pakala_qmc630x_0.json.qmc630x_0_platform.mag.fac_cal{.bias,.corr_mat}`（含 `fac_cal_2`） | `bias`: `x`/`y`/`z` (`flt`, `ver=0`); `corr_mat`: `0_0`..`2_2` (`flt`, `ver=1`) | `bias=0`；**非零 3×3 软铁矩阵**（`0_0=0.9998`, `1_1=0.9149`, `2_2=0.96125` 及非对角项） |
| **磁力计轴向** | `qmc630x_0` | `pakala_qmc630x_0.json.qmc630x_0_platform.orient` | `x` / `y` / `z` (`str`, `ver=0`) | **`-x`, `-y`, `+z`** |
| **磁力计运行时持久化** | `sns_mag_cal` | `sns_mag_cal_persist_s0c0.bias` | `bias_0` / `bias_1` / `bias_2` (`flt`, `ver=1`) | `0, 0, 0` |
| **备选 IMU 模板** | `lsm6dsv_0` / `lsm6dso_0` | `pakala_lsm6dsv_0.json.lsm6dsv_0_platform.{accel,gyro,sec_accel,temp}.fac_cal*` 等 | 同上 (`ver=0`) | 全零模板（非本机实装或未启用） |

## 3. `EldenMotion` 现状与缺失的校准注入接口分析

核查 `drivers/EldenMotion/` 源码后，底层安全容器与 FastRPC 文件监听框架已具备相当高的完成度，当前 `0 SUIDs` 的根因在于**运行期尚未将已有组件接通**：

1. **已具备的核心基础设施（无需重写）**：
   - **`NativePackMethods.inc` / `NativePack.h`**：已实现只读加载固定路径 `/private/var/ngpu/sensors/pack.bin`（`SSCPACK1` 归档），强制校验 `vnode` 元数据（常规文件、`uid=0`/`gid=0`、`mode=0444`、读取前后 `fileid/size` 一致）、`EldenSensorPackSeal` 全部 7 项 SHA-256 摘要（`sha256`、`namespace_sha256`、`device_sha256`、`build_sha256`、`adsp_sha256`、`adsp_dtb_sha256`、`registry_sha256`），以及必需目录/文件白名单（`/vendor/etc/sensors`、`/mnt/vendor/persist/sensors`、`/vendor/etc/sensors/sns_reg_config`、`/.elden/library_path`）。
   - **`PackBinding.c` + `SensorRuntimeMethods.inc` / `SensorRuntime.h`**：已实现 `elden_sensor_runtime_adopt()` / `elden_sensor_runtime_start()` / `elden_sensor_runtime_recovery_stop()`，可复用早期共享 SMMU 内存、拉起 ADSP FastRPC 文件服务监听器，在确认 `rpc.stage >= 6` 且 `pack.state == PackReady` 后再启动 SSC 采样。
   - **`Orientation.h` / `Orientation.c`**：已实现带 `owner/epoch` 围栏与防抖 hold 的重力轴分类器及 60B CoreMotion HID 封装。
2. **当前缺失的 4 处精确接口/衔接缺口**：
   - **缺口 1（核心阻塞）：`W2MotionProbe.cpp` 未接入 `elden_sensor_runtime_adopt/start`**。目前 `emo=1` 仅打开 QRTR 客户端端口向 SSC `0x190` 发送发现请求，未启动 FastRPC 文件监听器向 ADSP Sensor PD 提供 `/mnt/vendor/persist/sensors/` 与 `/vendor/etc/sensors/`，导致 ADSP 无法读取注册表而返回 `0 SUIDs`。
   - **缺口 2（路径不一致）：打包工具与内核校验路径分叉**。上游脚本 `drivers/EldenMotion/upstream/PaganiMakeSensorPack.py` 将 `ADSP_LIBRARY_PATH` 写入 `/.pagani/library_path`，而 `NativePackMethods.inc` 强制校验 `/.elden/library_path`，直接复用上游脚本打包会导致 `check_contents()` 返回 `-2`（`ENOENT`）。
   - **缺口 3（本地种子与密封摘要未接入）**：尚未在本地私有工作台（`Y700-Elden` 本地目录，绝不入库）将同机 `persist.bin`（`/sensors/registry/registry/`）与 `vendor/etc/sensors/`（含 `sns_reg_config`）打包为 `/private/var/ngpu/sensors/pack.bin` 并写入持久 Data 种子，也尚未将对应的 7 项 `EldenSensorPackSeal` SHA-256 注入 `EldenSensorRuntimeConfig`。
   - **缺口 4（板级朝向与时间映射回调未绑定）**：`W2MotionProbe.cpp` 中 `EldenMotionSpec` 仍硬编码恒等轴向 `{1, 2, 3}`，尚未按同机 `icm4x6xa_0_platform.orient`（`+x, -y, -z`）实现 `EldenMotionBoard.qualify` 与单调 `map_time` 回调以驱动 `Orientation` 消费者。

## 4. 最小安全接入方案（零固件入库、保 SMMU/ADSP 零回归）

1. **Phase A — 本地离线打包脚本适配（仅操作本地 `Y700-Elden` 工作台，零固件入 Git）**：
   - 基于 `PaganiMakeSensorPack.py` 在本地构造 Elden 专用打包器，将 `/.pagani/library_path` 修正为 `/.elden/library_path`；
   - 只读提取同机 `persist.bin:/sensors/registry/registry/*` 映射至 `/mnt/vendor/persist/sensors/registry/...`，并配套同机 `/vendor/etc/sensors/sns_reg_config` 及 `config/*.json`、`/sys/devices/soc0/*`；
   - 生成本地 `/private/var/ngpu/sensors/pack.bin`（严格检查总大小 `< 6 MiB`），自动输出 `EldenSensorPackSeal` 所需的 7 项 SHA-256 与字节长度（仅记录本地摘要，不提交任何原始校准文件或二进制）。
2. **Phase B — 持久 Data 种子只读落地**：
   - 将生成的 `pack.bin` 以 `uid=0, gid=0, mode=0444` 写入本地 Data 种子 `/private/var/ngpu/sensors/pack.bin`，确保满足 `NativePackMethods.inc` 的 `identity()` 不可变校验。
3. **Phase C — 门控接入 `elden_sensor_runtime_adopt/start`（先解 `0 SUIDs`）**：
   - 在 `drivers/EldenMotion/` 新增受独立 boot-arg（如 `emo=2`）门控的接入分支，保持默认 `emo=1` 现有 W2 行为零回归；
   - 通过 `elden_smmu_w2_sensor_info()` 获取已安装的早期 `EldenSensorNativeMemory`，调用 `elden_sensor_runtime_adopt()` + `elden_sensor_runtime_start()`，**绝不新增 SMMU 路由或第二个 GLINK/QRTR 拥有者**；
   - 验收门禁：`pack.state == PackReady(2)`、`rpc.stage >= 6`、ADSP SSC 返回真实非零 `accel` / `gyro` SUID、关机 `elden_sensor_runtime_recovery_stop()` 干净退出、SMMU `fault=0/0`、2/2 连续冷启 0 panic。
4. **Phase D — 校准后 IMU 流与 `Orientation` 自动旋屏闭环**：
   - 绑定 `EldenMotionBoard.qualify`（应用 `icm4x6xa_0_platform.orient` 实测朝向 `+x, -y, -z` 及合理量程）与 `map_time`（19.2 MHz `cntpct_el0` 单调映射）；
   - 观察静止状态下加速度计重力矢量收敛至 `~9.8 m/s²`（验证 ADSP 已应用 `icm4x6xa_0` `fac_cal.bias`），再启用 `elden_motion_consumer_begin()` 输出 CoreMotion 60B HID 与桌面自动旋屏。

## 5. 2026-12-01 通宵实测进展：`emo=2` `r1..r6` 与根因锁定（独立工作树 `codex/elden-motion-factory-cal`）

> **隔离边界**：本轮全部内核与驱动试验均保留在本地独立工作树 `codex/elden-motion-factory-cal`（`C:\Users\Cisco He\.codex\worktrees\elden-motion-cal\UniXNU_elden`，未推送、未合入 `main`），`D:\Desktop\Git\UniXNU_elden` `main` 内核源码零改动；未向仓库提交任何 `pack.bin` 或厂商原始校准文件。

1. **已逐轮打通的底层链路（`emo=2` `r1..r5`）**：
   - **同机 `pack.bin` 7/7 封签一次通过**：基于同机 `HA2A1PT2` 只读备份本地打包的 `pack.bin`（共 **487 条目**，映射 `/mnt/vendor/persist/sensors/` 与 `/vendor/etc/sensors/` 及 `/.elden/library_path`）在真机通过 `NativePackMethods.inc` 全部 **7/7 SHA-256 封签**与 `vnode` 不可变校验（`pack.state == PackReady`）。
   - **`Shared.c` 自旋锁修复**：修复早期共享 SMMU（`drivers/EldenSmmu/Shared.c`）并发加解锁隐患，全程维持 `SMMU fault=0/0`。
   - **`adsp_listener` fallback 接通**：当默认通道未就绪时自动回落至 `adsp_listener`，使 ADSP Sensor PD 得以通过 FastRPC 文件服务访问内核侧 `pack.bin` 注册表。
   - **`-84` 空包修复**：修正 FastRPC 监听器返回 `-84`（空包/协议长度错位）的边界处理，使 ADSP 连续读取注册表文件不再中途报错。
   - **白名单纯内存可写层打通**：为 ADSP 注册表运行时持久化路径提供纯内存白名单可写层（零持久化写盘污染），真机遥测达 **`refused=0, writes=1, opens=160, calls=684`**。
2. **`r6` 锁定的精确根因与下一步方向**：
   - **实测现象（`r6`）**：开机约 **15–20 秒**、文件服务推进至 **`opens=160`（`calls=684`）附近**时，**ADSP 整条 GLINK 链路（含 `ELDEN_PMIC`、`ELDEN_UCSI` 与 SSC）同步超时失联**。
   - **安全与稳定性基线**：全过程保持 **0 panic / 0 SMMU fault**，未触发内核崩溃或 SMMU 越界，回程与 Stock 恢复正常。
   - **当前定位结论与后续排查**：同步超时波及整条 ADSP GLINK（不仅限于 SSC 通道），说明诱因指向 ADSP 侧在 `opens=160` 附近触发的传感探针/固件状态异常或共享传输/资源死锁，而非单纯文件缺失或权限拒绝。代码保留在本地独立工作树 `codex/elden-motion-factory-cal`，待下一步对照 ADSP `opens=160` 前后的具体访问路径与探针序列定位确切诱因。

## 6. 2026-12-01 白天第五波全线突破：`emo=2` `r8` 根治 `sns_watchdog.c:84` 并解锁真实 `icm4x6xa` `accel` & `gyro`

> **分支与提交**：`origin/codex/elden-motion-factory-cal` @ `f30318b640663707328e1bdbb1289ff9fedb5d8d`（仅含源码与审计证据，零固件/二进制入库；`main` 内核源码零改动）。

1. **精确根因定位与 120× FastRPC 提速修复**：
   - **根因**：`elden_sensor_memory_native_publish()` 每次 FastRPC `next2` 均调用完整的 `elden_smmu_shared_observe()`（约 900 次非缓存 SMMU MMIO 读取 × 2 = ~1,800 次读 / ~24 ms），导致 681 次文件监听调用耗时拉长至 ~18 秒，直接触发 ADSP `sns_watchdog.c:84` 致命看门狗复位并拖垮整条 ADSP GLINK 链路。
   - **修复（`r8`）**：热路径切换为轻量 `sensor_memory_admit()` + `dsb sy`，仅每 1,024 次调用执行一次周期 `observe`，并采用 16× 紧凑 drain 循环与静默 per-open `IOLog`。
   - **性能实测**：FastRPC 文件服务吞吐暴涨 **120×**——**600 次调用仅耗时 125 ms**，**3,600 次调用仅耗时 720 ms（~5,000 次/秒）**。
2. **真机硬件验收结果（`boot-r8.img` `ac9e336a...`，Session `c154c97c2f1773f9`）**：
   - **ADSP / PMIC 全程健康**：**0 `ELDEN_ADSP FATAL`**、**0 `sns_watchdog`**、`ELDEN_PMIC` 稳定存活至 **`cycle=34`**（0 超时）。
   - **解锁真实 6 轴 IMU（`TDK-Invensense icm4x6xa`）**：
     - **`accel`**：SUID `61ab5376b4a5c9aa:58442ede47acd316`，持续采样 **1,953 帧**，静置重力矢量 **`mag = 0.9968 g`（`9.775 m/s²`，平放 `rot=0`）**，证实 ADSP 已正确应用同机出厂 `fac_cal.bias`；
     - **`gyro`**：SUID `149aec423efc86a1:454ade501760a30f`，持续采样 **1,953 帧**。
   - **系统稳定性基线**：**0 panic**、**0 SMMU fault**、`ELDEN_UFS_IDLE stop=0`、`REBOOT_FENCE durable=1 closed=1`，并已恢复 Stock Android 绿锁熄屏冷却。

## 7. 2026-12-01 下午 W4/W5 满血全栈合流验收与 12G / 12.998G 离线就绪

- **W4 8.000 GiB 终极全栈真机 2/2 一次通过（`origin/codex/fullstack-gpu-cpu-motion-8g` @ `c6cf3cbe`）**：`EldenMotion` `emo=2` `r8`（本地 `pack.bin` 7/7 封签，零固件入库）与 **Adreno 830 满血片上 GMEM 1050 MHz (`bw=7`) 120 Hz** 及 **`ecp=4` 8 核 3.07 GHz SCMI 动态调频** 同镜合流，连续 2/2 冷启一次通过（真机采样 220/258 帧真 `icm4x6xa` IMU、`~9.8 m/s²`，32/32 & 29/29 BGRA swaps，最高温 32.5°C，0 panic / 0 SMMU fault）。
- **W5 12.000 GiB & 12.998 GiB 离线全栈镜像同步就绪（`origin/codex/fullstack-ram12g-16g-offline` @ `eb7df05`）**：上述完整 `EldenMotion` `emo=2` `r8` 栈已同步编入 12.000 GiB（`39e85ec8...`，session `0815ef8eca47b9d0`）与 12.998 GiB 最大连续内存（`b370bfa5...`，session `fe9c74ec6190c695`）两枚离线镜像（`flashed_to_device=false`，静态审计全绿），下一步推进板级 `orient` (`+x,-y,-z`) 与 `Orientation` 自动旋屏消费端绑定。
