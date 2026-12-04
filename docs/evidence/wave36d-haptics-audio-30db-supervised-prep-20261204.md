# Wave 36d-Prep — 震动马达 + 扬声器 `-30 dB` 双重硬限幅压轴人工现场测试包（纯离线验收与风险清单）

- **日期**：`2026-12-04`
- **模式**：**严格纯离线（零硬件触碰、零 ADB/Fastboot/串口、未刷机、`_relay/LOCK.json = IDLE_STOCK` 未改）**
- **基线提交**：`codex/stage7-fast-present-outside-20261201` @ `a425b55`（继承 **Wave 28g `15a9d02`** 最新 2/2 实机静音冠军基线，绝不覆盖 Wave 28g 冠军镜像）
- **压轴独立人工监督镜像**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave36d-haptics-audio-30db-supervised-20261204\boot-signed-fullstack-13p822g-m2v-pr84-wave36d-haptics-audio-30db-supervised.img`
  - SHA256：`e782e7cbf1d939ecfaf7f65106469685a8d3e5919c32b38a3f0b62977169265d`
  - Session：`36fd615147b26632`
  - `boot_args`：`555 B`（`<= 1023 B`，保留 `efcc=0 / writes=0`，新增显式 opt-in `elden-haptics-attended=1 elden-audio-attended=1`）
  - AVB：`rollback_index=1738713600`、`footer_location=0`、`parent_boot_chain_location=3`、`100,663,296 B`（全量回读校验 PASS）

---

## 1. 仓内硬件驱动实际就绪度盘点（无虚报、零盲写）

| 子系统 | 硬件拓扑（TB322FC DTS） | 仓内已就绪模块 | 今晚实机可直接验证路径 | 仍需现场抓寄存器/后续带起缺口 |
| --- | --- | --- | --- | --- |
| **震动马达（Haptics）** | 双 `AW86937`（I2C `0x5a` Left / `0x5b` Right） | `drivers/EldenHaptics/` 全套驱动 + `AG-2` `EldenHapticsSafetyGate.{h,c}`（已扩展 Q15 `<= 1035`、100 ms 脉冲上限、DC 归零保护） | 1) 内核显式 `elden-haptics-attended=1` 武装 `-30 dB` 门控并串口输出 `ELDEN_HAPTICS_SAFETY_GATE ok=1 has_limits=1 max_gain=128/128 attended_unlock=1 clamp_db_minus30=1 peak_abs=4/4`；2) 独立镜像 ADT `/product/haptics`（`supports-3rd-party-haptics=1`, `supports-closed-loop-haptics=0`）暴露检查 | 端到端 iOS 系统触感物理起振仍需后续完成：`AW86937` 实机 I2C 总线挂接 + `raw1436B` 固件哈希校准 + 根卷 D83 142 键覆盖层与 `AudioServerPlugIn (UID=Actuator)`；本包启动阶段严格 `starts=0/0 hw_writes=0` |
| **扬声器（Speaker Audio）** | 双 `AW88461`（`&i2c9` `0x34` Left / `0x37` Right，GPIO 120/128 复位，固件 `awinic/y700-gen4-speakers.bin`，**非 `TAS2563`**） | `drivers/EldenAudio/EldenAudioSafetyGate.{h,c}`（新增纯标量 `-30 dB` 双重硬限幅安全门控）、`drivers/EldenMic/Wcd9395MicProbe.{h,c}`（`AG-1` 纯只读麦克风）、`AG-9` `verify_austrip_bypass.py`（9 级 DSP 旁路 `-30 dB`） | 内核显式 `elden-audio-attended=1` 武装 `-30 dB` 音频门控并串口输出 `ELDEN_AUDIO_SAFETY_GATE ok=1 audio_out=1 attended_unlock=1 clamp_db_minus30=1 pcm_max_abs=1023 pa_gain_mb=-3000 pa_atten_half_db=60 dc_guard_ok=1 kill_switch_ok=1 hw_pa_ready=0 hw_writes=0` | 仓内**尚无 `AW88461` I2C/Secondary-MI2S 硬件初始化驱动与 `y700-gen4-speakers.bin` 固件加载器**；恪守“绝不盲写未知寄存器”铁律，本包 `hw_pa_ready=0 / hw_writes=0`，今晚实机不会直接出声，需现场抓 `i2c9` `0x34`/`0x37` 寄存器快照后再带起功放 |

---

## 2. `-30 dB` 双重硬限幅验证数值（不可绕过）

1. **默认静音基线保护**：不传 `elden-haptics-attended=1` / `elden-audio-attended=1` 时，内核默认保持 `has_limits=0, max_gain=0/0, audio_out=0, attended_unlock=0`，所有输入强制归零；Wave 28g 冠军镜像（`111c7b22...`）完全未动且绝不暴露 `/product/haptics`。
2. **震动马达 `-30 dB` 硬限幅**：
   - Q15 / PCM16 侧：`32767` / `-32768` → **`±1035`**（`1035 / 32767 = 0.031586 <= 0.0316`，**`-30.010 dB`**）；
   - AW86937 `int8_t` RTP 侧：`+1.0f` / `-10.0f` → **`±4`**（`4 / 127 = 0.031496 <= 0.0316`，**`-30.035 dB`**）；
   - 单次脉冲上限：**`4800` 帧（48 kHz 下 `100 ms`）**，超长立刻置位 `stopped_on_fault` 并全帧归零；
   - DC 直流保护：连续 `>= 192` 个相同非零样本（`4 ms`）立即触发 `EldenHapticsErrDcFault` 并全帧归零。
3. **扬声器 `-30 dB` 双重硬限幅**：
   - **PCM 样本层**：纯标量右移 `>> 5`（`-30.103 dB`）+ `INT16_MIN (-32768)` 对称限幅保护 → 全量 `65,536` 个 `int16_t` 输入输出严格落在 **`[-1023, +1023]`**（`1023 / 32767 = 0.03122 <= 0.0316`，**`-30.11 dB`**）；
   - **PA 数字音量寄存器层**：即使上层非法请求 `0 dB`、`+6 dB (+600 mB)`、`INT32_MAX` 或强传 `enforce_minus30db=false`，仍强制钳位在 **`<= -3000 mB`（`-30.0 dB`）**、硬件 `0.5 dB` 衰减步进 **`>= 60`（`>= 30.0 dB` 衰减）**；
   - **DC 保护与单帧静音 Kill-Switch**：连续非零 DC 或帧均值偏移超限立即锁存 `dc_fault_latched` 并全帧清零；`elden_audio_gate_kill_switch()` 单帧瞬时静音锁存。

---

## 3. 离线静态门禁实测结果

- **宿主 C11 & Python 单测（13/13 PASS，0 failures）**：
  - `TestEldenAudioSafetyGate`：**`131,288` checks passed (0 failures)**
  - `TestWave36dDualSafetyGate`：**`65,557` checks passed (0 failures)**
  - `TestEldenHapticsSafetyGate` (`AG-2`)：**`1,811` checks passed (0 failures)**
  - `verify_haptics_overlays.py`、`AG-9 verify_austrip_bypass.py` 及 8 项 Wave 28g 继承单测：全部 PASS
- **ARM64 纯标量与构造函数门禁**：`EldenRtc/Native.o`（`7e15a896407d7c6c...`）**0 FP/SIMD 回归**、**0 新增 `__DATA,__mod_init_func`**
- **Prelink 与触控防回归**：Prelink **30/30** 原始可执行段完整；`TouchSource.py::route()` 派生 `EldenNvtDmaRoute.o` 4 符号完整保留
- **UEFI FD 不可变性**：`UEFI-mem16g-outside-earlywdt.fd`（`22f6d1dd69372c45...`）未动
- **`AG-26` 全仓护栏**：`881` 个 `drivers/` 文件扫描 **0 findings**

---

## 4. 风险清单与现场回滚

- **风险 1（ADT `/product/haptics` 暴露）**：仅注入 `supports-3rd-party-haptics=1`、`supports-closed-loop-haptics=0`，未暴露闭环表；若观察到 `AVHapticServer` 异常报错或启动时长退化，立即回刷 Wave 28g 或 Stock。
- **风险 2（扬声器无硬件输出预期）**：因 `AW88461` I2C/MI2S 硬件驱动尚未落地（`hw_pa_ready=0`），本包现场应保持绝对无爆音/无杂音，切勿误判为门控失效。
- **异常立即回刷 Stock 命令**（逐条单独执行）：
  1. `python tools/device/flash_verified_boot.py --serial HA2A1PT2 --write --image D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`
  2. `fastboot -s HA2A1PT2 reboot`
  3. 回到 Stock 后逐条验证 `sys.boot_completed`、`ro.boot.verifiedbootstate`（`green`）、`dumpsys battery`、`input keyevent 223`。
