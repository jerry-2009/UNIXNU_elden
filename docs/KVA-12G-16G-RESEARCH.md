# 12.000 / 16.000 GiB KVA 47.93 GiB 天花板破解方案预研与 WSL 编译验证

> 分支：`codex/mem12g-kva-research`（纯离线、零刷机，未改动 `main` 代码与内核，未触碰任何设备）。
> 基线实测日志：`edl_work/stage6-mem8g-20261130/live-console/20261130-113437.bin`（SHA256 `c3696a829352c5d33b15e734491f79d678bea035fa46666c4ddfbe96f138317d`）。

## 1. 47.93 GiB 天花板精确根因（XNU 23.6.0 `DEVELOPMENT_ARM64_BCM2837`）

在当前 `DEVELOPMENT_ARM64_BCM2837`（`!ARM_LARGE_MEMORY`、`!KERNEL_INTEGRITY_KTRR`、`!KERNEL_INTEGRITY_CTRR`、4 KiB 页 3 级页表 `T1SZ_BOOT=25`）配置下：

- `VM_MIN_KERNEL_ADDRESS = 0xffffffe0_0000_0000`（-128 GiB）
- `LOW_GLOBAL_BASE_ADDRESS = 0xfffffff0_0000_0000`（-64 GiB）
- `gVirtBase ≈ 0xfffffff0_0427c000`
- `VREGION1_START = 0xfffffffb_ffdfc000`（CPU windows + early boot VA，占顶段 `2.01 MiB`）
- `VM_MAX_KERNEL_ADDRESS = 0xfffffffb_ffffffff`（-16 GiB）

尽管 `VM_MIN_KERNEL_ADDRESS .. VM_MAX_KERNEL_ADDRESS` 名义跨度为 112 GiB，但 `osfmk/arm64/arm_vm_init.c:2166` 仅对 `[dynamic_memory_begin .. VM_MAX_KERNEL_ADDRESS]` 初始化 L1/L2 页表，`osfmk/arm/pmap/pmap.c:2546`（`pmap_virtual_region` `region_select == 3`）将 `[VM_MIN_KERNEL_ADDRESS, LOW_GLOBAL_BASE_ADDRESS)` 共 **64.000 GiB** 整块永久保留。因此有效内核虚拟地址窗仅为 `[0xfffffff0_0000_0000 .. 0xfffffffb_ffdfc000)` = **47.998 GiB**（自 `gVirtBase` 起 **47.934 GiB**）。

### 8.000 GiB 实测子区间账本（`20261130-113437.bin`）

| 子区间 / 用途 | 起始地址 | 结束地址 | 大小 | 备注 |
|---|---|---|---:|---|
| `region_select==3` 保留区 | `0xffffffe000000000` | `0xfffffff000000000` | 64.000 GiB | 未建页表，永久禁用 |
| `LOW_GLOBAL` + 内核 + `physmap` (8G) + padding | `0xfffffff000000000` | `0xfffffff244000000` | 9.063 GiB | `physmap` 8G + `1088 MiB` 静态/对齐 |
| `gIOKitPageableFixed2` | `0xfffffff244000000` | `0xfffffff24a000000` | 96 MiB | 固定 submap |
| `mb` | `0xfffffff24a000000` | `0xfffffff252000000` | 128 MiB | 固定 submap |
| `compressor` | `0xfffffff252000000` | `0xfffffff47a023000` | 8.625 GiB | `max_mem` (8G) + 5×128M swap 预留 + 元数据 |
| `gIOKitPageableFixed3` / `io_submap` / `Fixed0` | `0xfffffff47a023000` | `0xfffffff486823000` | 200 MiB | 96M + 8M + 96M |
| `ipc_kernel_map` + `ipc_kernel_copy_map` | `0xfffffff486823000` | `0xfffffff489023000` | 40 MiB | 32M + 8M |
| `zone_meta` (`metadata` 96M + `metabits` 23M) | `0xfffffff489023000` | `0xfffffff49080e000` | 119.92 MiB | 随 `ZONE_MAP_VA_SIZE` 线性缩放 |
| `zones` (`VM`/`RO`/`GEN0..3`/`DATA`/`pgzalloc`) | `0xfffffff49080e000` | `0xfffffffa9080e000` | **24.000 GiB** | `ZONE_MAP_VA_SIZE` 固定 24 GiB |
| `kmem_data_range` (50% 剩余 KVA) | `0xfffffffa9080e000` | `0xfffffffb446e8000` | 2,878 MiB | 动态吃尽剩余 `largest_free_size` |
| `bsd_pageable` | `0xfffffffb446e8000` | `0xfffffffb457aa000` | 16.76 MiB | 固定 submap |
| `kmem_sprayqtn_range` (25% 剩余 KVA) | `0xfffffffb457aa000` | `0xfffffffb9f714000` | 1,439 MiB | 动态吃尽剩余 `largest_free_size` |
| `kmem_ptr_range` (25% 剩余 KVA) | `0xfffffffb9f714000` | `0xfffffffbf9634000` | 1,439 MiB | 动态吃尽剩余 `largest_free_size` |
| `bufferhdr` + `gIOKitPageableFixed1` + `ptr_meta` | `0xfffffffbf9634000` | `0xfffffffbffdfc000` | 103.78 MiB | 7.52M + 96M + 272K |
| `VREGION1` 保留区 | `0xfffffffbffdfc000` | `0xfffffffbffffffff` | 2.01 MiB | 固定尾段保留 |

**根因修正**：8.000 GiB 尾段顶到 `0xfffffffbffdfc000` 并非“只剩 2.01 MiB”，而是 `kmem_init_submaps()` 将全部剩余 **`5.621 GiB`** 动态切分给 `kmem_data/sprayqtn/ptr`；12.000 GiB 未改 KVA 时，`physmap` (+4 GiB) 使可用 KVA 降至 `34.936 GiB`，而 `compressor` (+4 GiB 达 `12.627 GiB`) + 固定 `zones` (`24.000 GiB`) + 其他 submaps (`0.713 GiB`) 合计 **`37.340 GiB`**，缺口 **`-2.404 GiB`**，直接触发 `osfmk/vm/vm_kern.c:3545` `largest_free_size -= total_claims` 无符号下溢并在 USB CDC 初始化前停机。

## 2. 路线 A vs 路线 B 对比与最终选型

| 维度 | 路线 A（`ARM_LARGE_MEMORY=1` / 扩大 KVA） | 路线 B（KVA 内部 submap 压缩，**选定**） |
|---|---|---|
| 页表级数 & `T1SZ_BOOT` | 需由 3 级 (`T1SZ=25`, 512G) 改 4 级 (`T1SZ<=22`, >=4T)，重写 `start.s`/`arm_vm_init.c`/`pmap.c` | **零改动**（保持 `T1SZ_BOOT=25`、4 KiB 3 级页表） |
| `gVirtBase` & 链接地址 | 由 `0xfffffff0...` 迁至 `0xfffffe00...`，需改 `DarwinBoot` loader | **零改动**（100% 兼容现有 `DarwinBoot` / `boot_a`） |
| 30/30 Apple 预链接区 | 需全量重定位至 `0xfffffe0004004000`，破坏 iPadOS 17.7.11 预链接 ABI | **零改动**（30/30 原版 Apple 区原样保留） |
| 代码改动面 | 大规模侵入（MakeInc.def + vm_param.h + proc_reg.h + start.s + pmap + loader + prelink） | **极小侵入**：仅 4 处源码（`zalloc.c` 1 行、`vm_compressor.c` 3 行、`pmap.h`/`arm_vm_init.c` 页表池 36 页） |
| 12 GiB / 16 GiB KVA 富余 | >500 GiB（收益大但风险与改动面极高） | **12 GiB: `11.629 GiB`** / **16 GiB: `7.613 GiB`**（均远超 4.0 GiB 红线且高于 8 GiB 基线 5.62 GiB） |

## 3. 路线 B 定量 KVA 账本（`tools/kva_budget_audit.py`）

| 配置 | 物理内存 | 可用 KVA | `zones` | `compressor` | 固定 + `zone_meta` | `total_claims` | `kmem_*` 富余 KVA | 状态 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 基线未改 | 8.000 GiB | 38.936 GiB | 24.000 GiB | 8.627 GiB | 0.696 GiB | 33.323 GiB | **+5.613 GiB** | 通过 |
| 基线未改 | 12.000 GiB | 34.936 GiB | 24.000 GiB | 12.627 GiB | 0.713 GiB | 37.340 GiB | **-2.404 GiB** | **下溢停机** |
| 基线未改 | 16.000 GiB | 30.936 GiB | 24.000 GiB | 16.627 GiB | 0.728 GiB | 41.355 GiB | **-10.419 GiB** | **下溢停机** |
| **路线 B** | 8.000 GiB | 38.936 GiB | 16.000 GiB | 6.627 GiB | 0.665 GiB | 23.291 GiB | **+15.644 GiB** | 充裕 |
| **路线 B** | **12.000 GiB** | **34.936 GiB** | **16.000 GiB** | **6.627 GiB** | **0.680 GiB** | **23.307 GiB** | **+11.629 GiB** | **达标（>=8G）** |
| **路线 B** | **16.000 GiB** | **30.936 GiB** | **16.000 GiB** | **6.627 GiB** | **0.696 GiB** | **23.322 GiB** | **+7.613 GiB** | **达标（>=4G）** |

## 4. WSL `Ubuntu-22.04` 增量编译与静态审计结果（纯离线，零刷机）

运行 `tools/build_stage6_mem12g_kva_wsl.py`（输出在 WSL `/root/elden-r86-work/mem12g-kva-research`，不入库任何二进制）：

- 5 个增量重编对象全部通过符号绑定一致检查与 `0` FP/SIMD 向量指令差异检查：
  - `zalloc.o` (`idx=135`, `1,096,288 B`, SHA256 `273e75df2ad5e04d...`, `fp_simd_diff=0`)
  - `vm_compressor.o` (`idx=189`, `337,448 B`, SHA256 `9aac908cbb6e15e1...`, `fp_simd_diff=0`)
  - `pmap.o` (`idx=266`, `723,152 B`, SHA256 `bdde1545a11d0cb9...`, `fp_simd_diff=0`)
  - `arm_vm_init.o` (`idx=293`, `307,776 B`, SHA256 `27147fc57ae853ee...`, `fp_simd_diff=0`)
  - `start.o` (`idx=304`, `10,696 B`, SHA256 `7362d2429cd50835...`, 精确 3 条 `#0x10 -> #0x24` 指令变更)
- `_bootstrap_pagetables` = `36` 页（`147,456 B`）
- `native.macho` SHA256: `b4487e2a107256563241ba038c18a11187cf4d74d535a52f944389bb21560c5f`
- `kernel.macho` (prelinked) SHA256: `ec92f51486189d2f259286fb13faa7062b7730fd26ed761a83bf1585bf3c5bb2`
- `entry/kernel.macho` SHA256: `31aba2a6b6774144be2498157b5bc3fe992fa4b1e53f542ead33be326cdad3db`
- 静态审计门禁全绿：`original_regions_preserved = 30/30`、`added_mod_init_func = 0`、`fp_simd_diff_total = 0`、`zero_audio = true`、`max_gain = [0, 0]`、`boot_args_bytes = 1020 <= 1023`、`flashed_to_device = false`。
