# WSL `Ubuntu-22.04` 增量编译现状与操作手册

> **适用范围**：本说明记录当前 UniXNU 内核/驱动构建环境与 WSL 增量重建规程，供主线任务与独立 GPU 集成支线（`codex/elden-gpu-mainline-integration` / `codex/elden-gpu-offline`）参考。
> **重要门禁**：Stage 6 基础功能综合验收（`8108703`）已 2/2 严格通过；Stage 7 GPU Phase 1 正在独立集成分支 `codex/elden-gpu-mainline-integration` 推进，合回 `main` 仍须等待真机验收闭环并由用户拍板。

## 1. 当前构建主机状态

- **`CiscoMac`（`ciscohe@ciscomac.local`，macOS `15.8.1`，`iPhoneOS26.2.sdk`）已于 2026-11-30 恢复在线**：GPU 离线全量构建（20 阶段 `build_gpu_complete.py` + 原生 Apple 4K `codesign` + `package_gpu_complete.py` + 31 阶段 `verify_gpu_offline_suite.py`）已切回 `CiscoMac` 闭环执行；本机 Windows 下的 **WSL `Ubuntu-22.04`** 继续作为已验证的 2 分钟增量重建与离线回退构建主机。
- **严禁使用默认 `Ubuntu` 发行版**：交叉工具链、LLVM 与基线缓存仅部署在 `Ubuntu-22.04` 的 `root` 环境中。
- **`CiscoMac` 串行规则**：在 `CiscoMac` 上执行构建/打包/验证时，严格遵守**一次一任务**与显式 **`--jobs 1`**，禁止并发构建。

## 2. 标准调用方式与关键环境变量

### 标准命令前缀（Windows → WSL）

```bash
wsl -d Ubuntu-22.04 -u root -- bash --noprofile --norc -c "<你的命令>"
```

### 必需工具链 `PATH` 前置

在执行任何链接、归档（`ar` / `ld` / `prelink`）或构建脚本前，必须将 `/opt/unixnu-linux` 置于 `PATH` 最前面，确保命中 Darwin cctools `ar`/`ld` 而非 Linux GNU `ar`/`ld`：

```bash
export PATH="/opt/unixnu-linux/CommandLineTools/usr/bin:/opt/unixnu-linux/XcodeDefault.xctoolchain/usr/bin:$PATH"
```

- C/C++/ObjC 编译器：`/root/llvm-20/bin/clang`（符号链接至 `clang-20`）。
- 仓库在 WSL 中的挂载路径：`/mnt/d/Desktop/Git/UniXNU_elden`（主工作树）与 `/mnt/d/Desktop/Git/Patch/Y700-Elden`（刷机/工作台）。

## 3. 已验证 WSL 增量基线

- **推荐 `--parent-build`**：`/root/elden-r86-work/r98-chain/kernel`
  - 对应已固化主线联网基线 `r98`（`d6f8bda`，`kernel.macho` + `native.macho` + `link.filelist` + `result.json` 齐全）。
  - 切勿直接覆写或原地修改父目录中的 `native.macho` / `kernel.macho` / `result.json`；每次增量构建应输出到独立目录（如 `/root/elden-r86-work/<tag>-chain/kernel`）。
- **已验证的 `bt-r3` 2 分钟增量预链接产物**：
  - 输出目录：`/root/elden-r86-work/bt-r3-chain/kernel2/`
  - `kernel.macho` SHA256：`5b3a86f5d744de6ba56358bedf04605be95519fa4aee1038c45aa55326a171d7`（55,353,344 B，30 个 Apple 可执行体完整保留，`entry_delta=7124`）。

## 4. 2 分钟增量重建标准流水线（可直接照抄）

```bash
wsl -d Ubuntu-22.04 -u root -- bash --noprofile --norc -c '
set -euo pipefail
export PATH="/opt/unixnu-linux/CommandLineTools/usr/bin:/opt/unixnu-linux/XcodeDefault.xctoolchain/usr/bin:$PATH"
REPO=/mnt/d/Desktop/Git/UniXNU_elden
WORK=/root/elden-r86-work/<tag>-chain
PARENT=/root/elden-r86-work/r98-chain/kernel

# 1) 重建受改动的运行库/驱动对象（示例：Wi-Fi station runtime）
python3 "$REPO/tools/build_wifi_station_runtime.py" ...

# 2) 增量链接与 XnuPrelink 预链接内核（支持 --ubc-subr-object / --pmic-archive）
python3 "$REPO/tools/build_wifi_station_kernel.py" \
  --parent-build "$PARENT" \
  --runtime-build "$WORK/runtime" \
  --native-build "$WORK/native" \
  --core-build "$WORK/core" \
  --assets "$WORK/assets" \
  --clean-build /root/elden-r86-work/clean-build \
  --original-kernelcache /root/elden-r86-work/original-kernelcache \
  --output "$WORK/kernel"

# 3) 入口重定位 → 打包 → 静态审计
python3 "$REPO/tools/prepare_v91_entry.py" ...
python3 "$REPO/tools/build_v91_boot.py" --require-wifi-station --wifi-bluetooth --portable-fat ...
python3 "$REPO/tools/audit_v91_boot.py" --wifi-bluetooth ...
'
```

> **审计硬门槛**：`audit_v91_boot.py` 必须输出 `accepted_static=true`、`rollback_index=1738713600`、`footer_location=0`、`parent_boot_chain_location=3`，且 `boot-args` 总长度 `<= 1023 B`。
> **溯源声明**：WSL 增量重建复用父目录已固定对象与预构建资产，`full_asset_source_closure=false`，审计与文档中须如实标注。

## 5. 常见避坑点（已踩坑并修复）

1. **不要误用 GNU `ar` / `ld`**：
   - 未把 `/opt/unixnu-linux/CommandLineTools/usr/bin:/opt/unixnu-linux/XcodeDefault.xctoolchain/usr/bin` 前置到 `PATH` 时，`ar rcs` 会产出 Linux GNU 归档或 `ld` 无法识别 Darwin Mach-O 参数，导致链接失败。
2. **禁止覆盖父目录 `native.macho`，修改 `-o` / `-filelist` 必须按参数索引替换**：
   - 从 `parent/link-command.json` 复用链接命令时，旧路径可能来自 macOS（`/Users/ciscohe/Desktop/...`）或不同父目录，单纯字符串替换 `str(parent/'native.macho')` 可能未命中，导致直接写回父目录。
   - 正确做法（已在 `tools/build_wifi_station_kernel.py` 修复）：
     ```python
     cmd[cmd.index('-o') + 1] = str(out / 'native.macho')
     cmd[cmd.index('-filelist') + 1] = str(out / 'link.filelist')
     ```
   - 在 Linux 下需将 macOS 仓路径前缀 `/Users/ciscohe/Desktop/UniXNU_elden` 映射为当前 `str(ROOT)`。
3. **Clang 资源目录 / Sysroot 头文件校验过滤**：
   - 父目录 `result.json` 中记录的 `consumed_inputs` 包含 macOS `/Applications/Xcode.app/...` 下的 SDK/clang 资源目录头文件与已有 `.o` 路径，在 WSL 下不存在或路径不同。
   - `tools/wifi_station.py` 已在 `sys.platform == 'linux'` 下通过 `consumed_ok()` 放行不存在的 macOS Xcode SDK / `.o` 消费路径，同时保留仓库内源码与目标文件的严格 SHA256 校验。
4. **符号链接 `normpath` 与 VFS Overlay 路径一致**：
   - Linux 下 `Path(...).resolve()` 会展开符号链接，导致生成的 `-ivfsoverlay` JSON 中 `name` 字段与父编译命令中的逻辑路径不匹配。
   - `tools/wifi_station.py`（`qualify_oem_eapol_critical`）已统一改为 `os.path.normpath(...)` 保留逻辑路径，避免 overlay 校验失配。
5. **复用 `--pmic-archive` / `--ubc-subr-object` 时的 `source_inputs` 与符号检查**：
   - 增量替换 `libEldenPmicClient.a` 或 `ubc_subr.o` 时，链接后 `native.macho` 的导出符号集为父基线的超集（`expected <= defs(out/'native.macho')`），且 `source_inputs` 需对 Stage 2 更新的 `BatteryAdmissionSource.py` / `tools/build_charge_verification.py` 做显式放行。
6. **GPU 分支协作提醒**：
   - GPU 分支（`codex/elden-gpu-mainline-integration` / `codex/elden-gpu-offline`）同样可在 WSL `Ubuntu-22.04` 中使用上述工具链与 `PATH` 前置进行增量编译与验证；合回主线 `main` 须等真机验收闭环并获用户拍板。
