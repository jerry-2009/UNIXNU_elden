# Wave 28i (`5fb2ae2`) 2/2 无人值守实机冷启动验收证据（2026-12-05）

## 1. 总结判定

- **结论**：**FAIL（阻断性回归：Keystore 解锁绕过失效，滑动解锁弹出「输入密码」；不可晋级，最新实机冠军保持 Wave 28g `15a9d02`）**。
- **硬件与安全闭环**：已完成 2/2 独立冷启动完整采集，并按红线第一时间将 `HA2A1PT2` 恢复至官方 Stock Android 绿锁熄屏充电状态（`sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、`level=75%`、`voltage=4173 mV`、`temperature=29.3°C`、`input keyevent 223`），`_relay\LOCK.json` 已置回 `IDLE_STOCK`。
- **三项新特性实证**：
  - **真·自动旋屏（Autorotate 3-in-1）**：**2/2 PASS**（`SscCodec` 消除 `rc=-84`、陀螺仪恢复 `±2000 dps`、`ReportInterval` hook 解除 10Hz 锁至 `125 Hz`、原生 `IOHIDEvent` 稳定分发 3,306 / 3,828 帧并正确判定平放 `state=5(face-up)`）。
  - **非阻塞 `ELDEN_TEAR_WAIT`**：**2/2 PASS**（同步短忙等 `timeouts=0`；非阻塞 `tearTimer` defer 分别 `576` 次 `max_us=5961` / `608` 次 `max_us=5902`，Boot #2 超时率仅 `0.49%`；`gpu_present accepted=638/724`，0 panic / 0 WorkLoop 死锁）。
  - **蓝牙探针 + Wi-Fi 基线**：**无崩溃 / Wi-Fi 零回退**（H4 传输 24 阶段全绿、`en0 attached` / `bss=32` / `CEPWR_SCAN=0`；受用户态 `bluetoothd` AMFI 约束及 Keystore 未注册影响，`client=0` 未产生动态 LE HCI 流量）。
  - **P0 阻断回归（`EldenKeyStore`）**：**2/2 FAIL** — `ELDEN_KEY_EVENTS refused: volatile Data/recovery qualification`，导致软件 `AppleKeyStore` 服务未注册，用户现场实机滑动解锁直接弹出「输入密码」无法进入主页。

## 2. 镜像与采集元数据

| 项目 | 数值 |
|---|---|
| 待测 Commit | `5fb2ae2`（Wave 28i: autorotate + nonblocking tearwait + btprobe） |
| 待测签名镜像 | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28i-autorotate-tearwait-btprobe-20261204\boot-signed-fullstack-13p822g-m2v-pr84-wave28i-autorotate-tearwait-btprobe.img` |
| 待测镜像 SHA256 | `32e7e5eea1fc1215e4cd77f010dce9e6d840b66fc733cb03bc5e99c26453b4a3`（全量回读一致） |
| Session ID | `c80686d5352e011e` |
| 刷前健康门禁 | ADB `device` / `green` / `78%` / `4219 mV` / `25.9°C`；Fastboot `4189 mV` / `battery-soc-ok=yes` |
| Boot #1 串口日志 | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28i-20261204\boot1\20261204-161413.bin`（`279,949 B`，`5,158` 行） |
| Boot #2 串口日志 | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28i-20261204\boot2\20261204-161747.bin`（`283,119 B`，`5,331` 行） |
| Stock 恢复镜像 SHA256 | `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`（全量回读一致） |
| Stock 恢复后状态 | `sys.boot_completed=1` / `ro.boot.verifiedbootstate=green` / `75%` / `4173 mV` / `29.3°C` / 熄屏充电 |

## 3. P0 阻断回归根因分析（Keystore 解锁绕过失效）

### 3.1 串口原句（2/2 100% 复现）
- **Boot #1（第 608 行）**：`ELDEN_KEY_EVENTS refused: volatile Data/recovery qualification`
- **Boot #2（第 608 行）**：`ELDEN_KEY_EVENTS refused: volatile Data/recovery qualification`
- **伴随现象（Boot #1 / #2）**：
  - `ELDEN_KEY_EVENTS registered`：**0 次**（对比 Wave 28g：`registered AppleKeyStore notification service; state-client=2 key-operations=software`）
  - `ELDEN_KEY_STATE`：**0 次**（对比 Wave 28g：48+ 次 `result=0`）
  - `ELDEN_KEY_OPERATION`：**0 次**（对比 Wave 28g：32+ 次 `result=0`）
  - `ELDEN_KEY_ERR`：**0 次**（因服务未注册，探针未被调用）
  - `com.apple.xpc.launchd ... (keybag) <Notice>: Doing boot task`（Boot #1 行 2212 / Boot #2 行 2192）
  - 关机卸载：`fillEncryptionInfoForVolume:1287: disk1s1 apfs_vek_get_aks_state failed with error 22`（Boot #1 行 5095 / Boot #2 行 5293）

### 3.2 精确代码根因
- Wave 28i 为接入 `ELDEN_KEY_ERR` 探针，通过 `drivers/EldenKeyStore/SourcePatch.py` 重编了 `EldenKeyEventsGlue.o`。
- 源模板 `profiles/v91/sources/tree/scripts/driver-patches/EldenKeyEventsGlue.cpp` 第 28 行与第 55 行硬编码要求 `native_owner_data_seed_size == 536870912ULL`（512 MiB）。
- `SourcePatch.py` 仅放宽了 `native_data_persist_state ∈ {0, 2, 3}`，**遗漏了 `native_owner_data_seed_size` 的 2 GiB 适配**；而 `HA2A1PT2` 实机 LUN0 持久 Data 卷实际大小为 **2 GiB**（`ELDEN_DATA preflight target=0 spec=0 device=/dev/disk1s1 bytes=2147483648`，`ELDEN_RAM_PERSIST state=2 ... pages=524288`），触发 `worker()` 直接打印 `refused: volatile Data/recovery qualification` 并退出。
- **下轮修复建议（Wave 28i-fix）**：在 `drivers/EldenKeyStore/SourcePatch.py` 将 `native_owner_data_seed_size==536870912ULL` 与 `native_owner_data_seed_size!=536870912ULL` 放宽为支持 `536870912ULL` 和 `2147483648ULL`（或 `>= 536870912ULL`），仅增量重编 `EldenKeyEventsGlue.o` 并做 2/2 复测。

## 4. 2/2 硬指标全量对比表

| 类别 | 检查项 | Boot #1 (`20261204-161413.bin`) | Boot #2 (`20261204-161747.bin`) | 判定 |
|---|---|---|---|---|
| **Keystore（阻断）** | `ELDEN_KEY_EVENTS` | `refused: volatile Data/recovery qualification`（0 注册 / 0 state / 0 err） | `refused: volatile Data/recovery qualification`（0 注册 / 0 state / 0 err） | **FAIL (P0)** |
| **触控 DMA** | `ELDEN_TOUCH_DMA attach` | `attach=0 stage=5 writes=2 held=1 poison=0` | `attach=0 stage=5 writes=2 held=1 poison=0` | PASS |
| **触控 DMA** | `ELDEN_TOUCH stop` | `stop error=0 protocol-stage=8 platform-stage=5 reports=40 invalid=0` | `stop error=0 protocol-stage=8 platform-stage=5 reports=100 invalid=0` | PASS |
| **触控 DMA** | `edge` / 驱动树 / `AUHD` | `edge=1,10,6,0` / `IOHIDEventDriver state=1e` / `AUHD=0` | `edge=1,15,7,0` / `IOHIDEventDriver state=1e` / `AUHD=0` | PASS |
| **静音/马达** | `audio_out` / 马达门控 | `audio_out=0` / `has_limits=0 max_gain=0/0 starts=0/0 hw_writes=0` | `audio_out=0` / `has_limits=0 max_gain=0/0 starts=0/0 hw_writes=0` | PASS |
| **充电/电池** | `efcc` / `write_back_pmic` | `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` | `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` | PASS |
| **电池健康** | 12/12 只读探针 + `supports-lotx` | `valid=0xfff err=0x0` / `max_cap_pct=98` (`full=7426`) / 0 DT 告警 | `valid=0xfff err=0x0` / `max_cap_pct=98` (`full=7433`) / 0 DT 告警 | PASS |
| **自动旋屏** | `SscCodec` `rc=-84` & 量程 | `rc=-84` = 0；gyro `count=4 max_abs_q16=2287636` (`±2000 dps`)；accel `10283018` (`±16g`) | `rc=-84` = 0；gyro `count=4 max_abs_q16=2287636` (`±2000 dps`)；accel `10283018` (`±16g`) | PASS |
| **自动旋屏** | `ReportInterval` hook | `interval-catch kind=0(accel) hz=125`、`kind=1(gyro) hz=125`、`hooked=1` | `interval-catch kind=0(accel) hz=125`、`kind=1(gyro) hz=125`、`hooked=1` | PASS |
| **自动旋屏** | 原生 `IOHIDEvent` + `face-up` | `sent=3306/3306/7 err=0/0/0 orient=5(face-up) cl=1/1/1` | `sent=3828/3828/7 err=0/0/0 orient=5(face-up) cl=1/1/1` | PASS |
| **非阻塞 TearWait** | 同步短忙等路径 | `call=608 waited=282 timeouts=0` | `call=704 waited=146 timeouts=0` | PASS |
| **非阻塞 TearWait** | `tearTimer` defer 分布 | `defer count=576 max_us=5961 timeouts=24`（`4.17%`） | `defer count=608 max_us=5902 timeouts=3`（`0.49%`） | PASS |
| **显示 / 稳定性** | GPU 提交 / Panic / SError | `gpu_present accepted=638`（关机 `declined=1`） / `flips=128+` / 0 Panic / 0 SError | `gpu_present accepted=724`（关机 `declined=1`） / `flips=128+` / 0 Panic / 0 SError | PASS |
| **蓝牙 / Wi-Fi** | H4 / `en0` / `CEPWR_SCAN` | H4 24/24 `error=0`, `tx=318382 rx=821`, `client=0`；`en0 attached`, `bss=32`, `CEPWR_SCAN=0` | H4 24/24 `error=0`, `tx=318382 rx=821`, `client=0`；`en0 attached`, `bss=32`, `CEPWR_SCAN=0` | PASS |
