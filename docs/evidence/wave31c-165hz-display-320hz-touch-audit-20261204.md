# Wave 31c-Prep: 165 Hz Display & 320 Hz Touch Parameterization Audit (2026-12-04)

- **Base Commit**: `573fb4e` (`codex/stage7-fast-present-outside-20261201`)
- **Live Hardware Champion (Unchanged)**: Wave 28g `15a9d02` (2/2 PASS, DSI TE @ 120 Hz, `LOCK.json = IDLE_STOCK`)
- **Execution Mode**: Pure offline, zero hardware / ADB / Fastboot / serial operations, zero `NT36536` firmware writes, zero `main` mutations.

## 1. Core Principle

Hardware DSI panel TE continues running at live **120 Hz** (`sheng-vsync=120 sheng-vsync-fixed`). Wave 31c-Prep eliminates hardcoded 120 Hz (`8333 us` / `8000 us`) software caps, frame budgets, estimators, and touch filter cadence assumptions across `drivers/` so that:
1. **120 Hz live behavior is 100% backward-compatible** with zero regression.
2. **60–165 Hz dynamic display pacing** (`165 Hz = 6,060,606 ns`, strict GPU frame budget `6060 us`) and **120/240/320 Hz touch sampling** (`320 Hz = 3125 us`) are natively supported in pure scalar ARM64 C11 (`0 FP/SIMD`, `0 __DATA,__mod_init_func`).

## 2. Class A — Safe Offline Parameterization (Upgraded)

| Track / File | Prior Limitation | Wave 31c-Prep Pure-Scalar Upgrade | 120 Hz Live Compatibility |
|---|---|---|---|
| **AG-14** `drivers/EldenFramebuffer/EldenDisplay165HzPacing.{h,c}` | Discrete switch only; no unified 60–165 Hz clamped period/budget helpers; `now_ns - anchor_vsync_ns` lacked underflow guard | Added `ELDEN_DISP_MIN_HZ=60`, `ELDEN_DISP_DEFAULT_LIVE_HZ=120`, `ELDEN_DISP_MAX_HZ=165`, `ELDEN_DISP_MIN/MAX_PERIOD_NS`, `ELDEN_DISP_BUDGET_US_{60,90,120,144,165}HZ`, `elden_disp_period_ns_clamped()`, `elden_disp_frame_budget_us_for_hz()` (`6060 us` @ 165 Hz), `elden_disp_phase_budget_ns()`, and `now_ns > anchor_vsync_ns` guard | 100% identical discrete switch (`99 Hz -> -22`) and 120 Hz (`8,333,333 ns`) behavior |
| **AG-18b** `drivers/EldenFramebuffer/EldenPeriodEstimator.{h,c}` | No legal period envelope clamp; IRQ spikes or suspend gaps could poison `estimated_period_ns`; no mode-switch reset helper | Added 60–165 Hz ±10% envelope (`ELDEN_PERIOD_MIN_VALID_NS=5,454,545 ns`, `ELDEN_PERIOD_MAX_VALID_NS=18,333,334 ns`), `outlier_clamps` telemetry counter, and `elden_period_est_reset_nominal()` for clean 60↔120↔165 Hz transitions | 100% identical `< 3 us` convergence under ±50 us jitter at 60/120/165 Hz |
| **AG-25B** `drivers/EldenFramebuffer/EldenDisplayFlipFsm.{h,c}` | Only `ELDEN_FLIP_165HZ_NS` defined; no dynamic period update with armed watchdog deadline recomputation | Added `ELDEN_FLIP_{60,90,120,144,165}HZ_NS`, `ELDEN_FLIP_MIN/MAX_PERIOD_NS`, clamped init, and `elden_disp_flip_set_period()` (recomputes `wdog_deadline_ns` when armed) | 100% identical 2-frame watchdog & suspend/resume FSM at 120 Hz and 165 Hz |
| **AG-17** `drivers/EldenNvt36536/EldenTouchFilter165Hz.{h,c}` | Assumed 165 Hz cadence with no sample-rate parameterization, no `320 Hz (3125 us)` period / Nyquist `dt` bounds, and no display phase-budget check | Added `60..320 Hz` touch rate & `60..165 Hz` display rate parameterization (`elden_touch_sample_period_us_for_hz()`, `elden_touch_filter_set_rates()`, default `320 Hz / 3125 us` touch + `165 Hz / 6061 us` display), per-slot `last_sample_us`/`last_dt_us`, `dt_underflow_count` (`< period/2` or backwards timestamp), `dt_gap_count` (`> 50 ms`), and `elden_touch_filter_phase_aligned()` (`3030 us` @ 165 Hz, `4166 us` @ 120 Hz) | 100% backward-compatible with `elden_touch_filter_init()` and `drivers/EldenRtc/Native.cpp` |
| **AG-23** `drivers/EldenPen/EldenStylusPalmBle.{h,c}` | Fixed `ELDEN_BLE_BTN_DEBOUNCE_US = 8000` us (~120 Hz frame) | Parameterized `EldenBleBtnDedup.debounce_us` (default `8000 us`) + `elden_ble_btn_set_debounce_us()` bounded to `[3125..50000 us]` (1× 320 Hz period floor) | Default remains `8000 us`; zero behavioral change at 120 Hz |
| **AG-29** `drivers/EldenRtc/EldenSleepDtwRtc.{h,c}` | Millisecond-only API (`elden_dtw_feed_tap`) | Added `ELDEN_DTW_MIN_US=40000`, `ELDEN_DTW_MAX_US=450000`, `ELDEN_DTW_TOUCH_PERIOD_320HZ_US=3125`, and pure-integer `elden_dtw_feed_tap_us()` wrapper | Existing ms API unchanged; 40..450 ms physical window rate-invariant |
| **GPU Submit Telemetry** `drivers/EldenGpu/SubmitSource.py` | Hardcoded `us > 8000` (120 Hz frame) in `NativeAdrenoSubmit::noteJobTime()` | Parameterized via `extern "C" volatile uint32_t native_adreno_frame_budget_us = 8000u;` (can be lowered to `6060u` when 165 Hz is active) | Default `8000 us` preserves 120 Hz telemetry and `TestSubmitTiming.cpp` 100% |

## 3. Class B — Hardware-Coupled Sites (NOT Modified; Switch Checklist for Future 165 Hz Panel / 320 Hz Touch Bringup)

| Component / Location | Current State | Why Hardware-Coupled (Do Not Blindly Change) | Future Live Switch Point |
|---|---|---|---|
| `profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp` (`getRefreshAttributes`, `registerService`, `startVsync`) & boot-args | `sheng-vsync=120 sheng-vsync-fixed` (code already accepts `hz <= 240` and dynamically wires `EldenDisplay165HzPacing`) | Declaring `IOMFBDisplayRefresh = 165 Hz` while hardware DSI TE stays 120 Hz causes WindowServer frame-pacing tear/drops | Switch boot-arg to `sheng-vsync=165` **only** after DSI panel TE mode switches to 165 Hz |
| `drivers/EldenNvt36536/Runtime.cpp` (`IOSleep(8)` / `poll-ms=8`) & `drivers/EldenPen/TouchSource.py` | Polls at ~125 Hz (`8 ms`); `Runtime.cpp` is SHA-256 pinned (`50b8e985...`) by `TouchSource.py::derive()` | Modifying `Runtime.cpp` breaks `TouchSource.py::derive()` and alters live SPI/IRQ timing | Migrate to GPIO162 IRQ-driven wake or `3125 us` cadence together with `TouchSource.py` pin update during live touch bringup |
| `drivers/EldenNvt36536/Protocol.c` & NT36536 firmware commands | Standard init/readout; zero firmware report-rate write commands issued | Blindly writing NT36536 report-rate registers risks touch lockup | Validate OEM NT36536 320 Hz report-rate command sequence on live hardware before enabling |
| `drivers/EldenCamera/upstream/sm8750-lenovo-elden.dts` (`mdp_vsync` GPIO 86/87/97/98) & MDSS/DSI timing | Panel initialized at 120 Hz by bootloader | Requires DSI panel mode-switch command set + MDSS clock/porch reconfiguration | Dedicated MDSS/DSI 165 Hz panel mode bringup wave |
| `drivers/EldenGpu/EldenGpuVotes.c` (`elden-gpu-hz=900000000`) & `NativeAdrenoRotatePresent.inc` (`timeoutUs = 200000ULL`) | 900 MHz OPP (DDR bw=6); 200 ms fence hang ceiling | 200 ms is a hardware hang safety ceiling, not a frame budget; OPP changes require thermal/speed-bin validation | Re-evaluate OPP only under live 165 Hz sustained fill-rate profiling |

## 4. Offline Verification Gate Results

- **Host C Unit Tests** (`clang -std=c11 -O2 -Wall -Wextra -Werror` in WSL `Ubuntu-22.04`): **14/14 PASS**
  - `TestDisplayPacingWave31a`: 60 checks passed (0 failures) — covers 60/90/120/144/165 Hz budgets, PeriodEstimator ±50 us jitter & outlier clamping, Flip FSM dynamic watchdog recomputation.
  - `TestEldenTouchFilter165Hz`: 67 checks passed (0 failures) — covers 120/240/320 Hz (`8333/4167/3125 us`), `dt` underflow/backwards/gap telemetry, 165 Hz (`3030 us`) & 120 Hz (`4166 us`) phase budget.
  - `TestEldenStylusPalmBle`: 20 checks passed (0 failures) — covers 320 Hz (`3125 us`) BLE debounce bounds.
  - `TestEldenSleepDtwRtc`: 87 checks passed (0 failures) — covers 320 Hz microsecond DTW wrapper.
  - Remaining 10 suites (`TestPointReport`, `TestRunControl`, `TestEldenNvramDualSlot`, `TestEldenRtcMonotonic`, `TestEldenThermalShutdown`, `TestWcPolicy`, `TestSingleSink`, `TestEldenHapticsSafetyGate`, `TestEldenDataExpandGuard`, `TestEldenCameraCciRdi`): all PASS.
- **ARM64 Cross-Compile Audit** (`clang-14 --target=arm64-apple-ios17.0 -arch arm64 -mgeneral-regs-only -O2 -std=c11 -Wall -Wextra -Werror -ffreestanding -fno-builtin`):
  - `EldenDisplay165HzPacing.o` (1944 B): `fp_simd=0`, `mod_init_func=0`
  - `EldenPeriodEstimator.o` (968 B): `fp_simd=0`, `mod_init_func=0`
  - `EldenDisplayFlipFsm.o` (1056 B): `fp_simd=0`, `mod_init_func=0`
  - `EldenTouchFilter165Hz.o` (1920 B): `fp_simd=0`, `mod_init_func=0`
  - `EldenStylusPalmBle.o` (1184 B): `fp_simd=0`, `mod_init_func=0`
  - `EldenSleepDtwRtc.o` (3744 B): `fp_simd=0`, `mod_init_func=0`
- **Derivation Chain Check**: `TouchSource.derive()` intact (`20481 B`, SHA-256 unchanged), `SubmitSource.py` import clean.
- **AG-26 Guardrails Scan**: `Scanned 877 files, findings=0`.
- **Repro Closure (`tools/build_clean.py --check-repro-closure`)**: `ok: true` (`live_champion_commit: 15a9d02`).
- **Merge Cleanliness (`git merge-tree --write-tree main HEAD`)**: 0 conflicts.
