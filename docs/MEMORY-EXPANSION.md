# Y700四代内存扩展顺序

用户要求尽量用满16GB，本项现在进入准备阶段，不等待所有外设完成。
v109首次实机已将窗口扩大到8GiB，8个CPU保持上线；增加内存不会自动扩大512MiB的RAM Data。
v106修复Settings图像清零异常后，已保留6GiB基线并独立验证扩容启动。

11月14日v109：原加载器成功分配0x8c007c000+0x200000000，XNU实际报告8GiB，
锁屏采样图通过CRC，六次IOKit检查busy0/providers3、八核持续onlineff，同步回程及
stock恢复通过。日志drop17，尚非逐页压力/长时验证。页表池16→24页、汇编清零和
边界常量同步；仅重编三个核心对象，保留v106 RT和v108原版网络组件。
细节及初次生成头覆盖错误见profiles/v109-memory8。扩大到8GiB没有改变512MiB Data。

上游已有可用的额外内存方法，固定参考官方4f3ff5c的window-outside-memory-adoption：
sheng实测接纳458MiB，并用受控读取拒绝固件误标的不可访问区域。该补丁属XNU12377/
macOS profile，Y700的XNU10063需要逐项回移pa_index/pa_valid/页表与KVA边界，不能直接粘贴。
其window-memory-excluded-ranges同时处理范围内空洞，必须与准确EFI地图/本机保留区配套。
下一步先评估8GiB工作负载和更大连续窗口对KVA的挤占，再决定12GiB窗口及剩余分散页，
保留16GB最大利用目标；不把旧照片当当前可分配凭据。

历史原厂MemTotal为15517668KiB，旧EFI照片给出0x8c0000000起13GiB可用大区。
两者均是历史快照，不能据此直接授予未来分配。旧DarwinBoot请求上限8GiB，native4KiB
早期页表只按6GiB预留16页，且XNU还有KVA约束；只修改ADT容量不足以安全扩展。

下一阶段要同时核对当前固件的AllocatePages可用区、原厂DTS/保留区、加载器窗口上限、
XNU bootstrap页表/KVA和DMA地址宽度。优先沿ArmadaOS TB322FC/SM8750的实际布局，
并参考sheng已实现的窗口外可用内存收编；不能把sheng的PA或TB321FU/SM8650范围搬来。
更大连续窗口先单独验证，剩余非连续可用段再逐段纳入，保留原厂固件/DSP/安全区。
OS可用量应扣除真实保留区，目标不是强行显示一个16GB数字。

RAM Data扩容也单独记录：调整实际APFS容器和RAM块设备大小、容量上限及原始inode/UUID
校验，再确认正常设置和日志写入。v105的ENOSPC发生在重复崩溃之后；v106本轮未再出现，
不能将其直接归因6GiB内存不足，也不必继续制造崩溃填满原盘。

---

## 2026-11-30 实测：TB322FC 16 GB 完整物理内存布局与全部硬件保留区

> 数据来源：实机 `HA2A1PT2` Stock Android `/proc/meminfo`（`MemTotal: 15517668 kB` ≈ `14.80 GiB`）、实机抓包 FDT（`edl_work/rescue-compressed-20261106/elden-fdt-normalized-test.dtb` / `edl_work/prerequisites-20261106/memory-plan.json`）、实机 `/proc/iomem`（`edl_work/root-install-20261107/android-iomem.txt`）及 UEFI `EfiConventionalMemory` 实拍快照（`0x8c0000000 + 0x340000000 = 13 GiB`）。注意仓库中 `dts/elden-firmware-memory.dts` 是 12 GiB 设备的脱敏 FDT（高位截断至 `0xb00000000`），而 `HA2A1PT2` 为 16 GB 机型（高位延伸至 `0xc00000000`）。

### 1. `/memory` 全部 14 段物理 DRAM（总计 15,520.934 MiB ≈ 15.157 GiB）

| 区域 | 起始地址 | 结束地址 (exclusive) | 大小 (Hex) | 大小 (MiB / GiB) | 备注 |
|---|---|---|---:|---:|---|
| 低 4 GiB #1 | `0x0081960000` | `0x0081a00000` | `0x0000a0000` | 0.625 MiB | 碎片 |
| 低 4 GiB #2 | `0x0081a40000` | `0x0081c00000` | `0x0001c0000` | 1.750 MiB | 碎片 |
| 低 4 GiB #3 | `0x0081cf4000` | `0x0081d00000` | `0x00000c000` | 0.047 MiB | 碎片 |
| 低 4 GiB #4 | `0x0082460000` | `0x00824a0000` | `0x000040000` | 0.250 MiB | 碎片 |
| 低 4 GiB #5 | `0x0082800000` | `0x0084a00000` | `0x002200000` | 34.000 MiB | 含 `qdss_apps` 32 MiB |
| 低 4 GiB #6 | `0x0089d80000` | `0x008ba00000` | `0x001c80000` | 28.500 MiB | 碎片 |
| 低 4 GiB #7 | `0x00a2880000` | `0x00b8000000` | `0x015780000` | 343.500 MiB | Android 内核/initrd；UEFI DXE 堆 |
| 低 4 GiB #8 | `0x00b81c0000` | `0x00d4e23000` | `0x01cc63000` | 460.387 MiB | 含 `ramoops@0xc2000000` 4 MiB 及 Linux CMA |
| 低 4 GiB #9 | `0x00d5100000` | `0x00d8000000` | `0x002f00000` | 47.000 MiB | 碎片 |
| 低 4 GiB #10 | `0x00e3720000` | `0x00ff800000` | `0x01c0e0000` | 448.875 MiB | 含 `trust_ui_vm` / `oem_vm` / `splash` / `uefi-fd` |
| **高 4 GiB #1** | **`0x0880000000`** | **`0x08af700000`** | **`0x02f700000`** | **759.000 MiB** | **非连续高位候选段 #1**（Android 动态 `dump_mem_region` 占 90 MiB，无硬件保留） |
| **高 4 GiB #2** | **`0x08b0000000`** | **`0x08b5500000`** | **`0x005500000`** | **85.000 MiB** | **非连续高位候选段 #2**（无硬件保留） |
| **高 4 GiB #3** | **`0x08c0000000`** | **`0x0a00000000`** | **`0x140000000`** | **5.000 GiB** | **与 #4 物理连续** |
| **高 4 GiB #4** | **`0x0a00000000`** | **`0x0c00000000`** | **`0x200000000`** | **8.000 GiB** | **与 #3 合计 13.000 GiB 连续大窗**（仅顶端 4 KiB 为 Linux `debug_kinfo`） |

- **低 4 GiB 合计**：1,364.934 MiB（约 1.333 GiB），高度碎片化且混杂安全区/UEFI/GOP/initrd；`darwinboot_preflight.py` 设置了低 4 GiB 红线（`< 0x100000000` 禁止纳入 `outside-memory`）。
- **高 4 GiB 合计**：14,156 MiB（**13.824 GiB**），**无任何静态硬件/固件保留区**，仅存在两处 DRAM 空洞：`0x8af700000..0x8b0000000`（9 MiB）与 `0x8b5500000..0x8c0000000`（171 MiB）。
- **最大连续物理窗口**：`0x8c0000000 .. 0xc00000000` = **13.000 GiB**（`0x340000000` B）；考虑 `kernel.Base` 低位对齐偏移（`+0x7c000`）与 `2 MiB` 块对齐，实际最大可分配连续窗口为 **12.998 GiB（规整值 12 GiB = `0x300000000`）**。

### 2. 全部硬件/固件静态保留区（44 个 FDT `reserved-memory` + 2 个固定固件区，均位于 `< 4 GiB`）

| 物理地址范围 | 大小 | 节点 / 归属 | 性质 |
|---|---:|---|---|
| `0x80000000..0x81200000` | 18.000 MiB | `gunyah_hyp_region@80000000` (Gunyah Hypervisor) | `no-map` |
| `0x81200000..0x81400000` | 2.000 MiB | `cpucp_pdp_region@81200000` (CPUCP/PDP) | `no-map` |
| `0x81a00000..0x81a40000` | 0.250 MiB | `xbl_dtlog_region@81a00000` (XBL DT Log) | `no-map` |
| `0x81c00000..0x81c60000` | 0.375 MiB | `aop_image_region@81c00000` (AOP 固件) | `no-map` |
| `0x81c60000..0x81c80000` | 0.125 MiB | `aop_cmd_db_region@81c60000` (`qcom,cmd-db`) | `no-map` |
| `0x81c80000..0x81cf4000` | 0.453 MiB | `aop_tme_uefi_merged_region@81c80000` (AOP/TME/UEFI) | `no-map` |
| `0x81d00000..0x81f00000` | 2.000 MiB | `smem_region@81d00000` (`qcom,smem`) | `no-map` |
| `0x81f00000..0x82000000` | 1.000 MiB | `pdp_ns_shared_region@81f00000` (PDP NS 共享) | `no-map` |
| `0x82000000..0x82380000` | 3.500 MiB | `cpucp_scandump_region@82000000` (CPUCP Scandump) | `no-map` |
| `0x82380000..0x823a0000` | 0.125 MiB | `adsp_mhi_region@82380000` (ADSP MHI) | `no-map` |
| `0x823a0000..0x823e0000` | 0.250 MiB | `soccp_sdi_region@823a0000` (SOCCP SDI) | `no-map` |
| `0x823e0000..0x82460000` | 0.500 MiB | `pmic_minii_dump_region@823e0000` (PMIC MiniDump) | `no-map` |
| `0x824a0000..0x825a0000` | 1.000 MiB | `pvm_fw_region@824a0000` (pVM 固件) | `no-map` |
| `0x82600000..0x82700000` | 1.000 MiB | `global_sync_region@82600000` (全局同步区) | `no-map` |
| `0x82700000..0x82800000` | 1.000 MiB | `tz_stat_region@82700000` (TZ/QTEE 统计) | `no-map` |
| `0x82800000..0x84800000` | 32.000 MiB | `qdss_apps_region@82800000` (QDSS 追踪缓冲) | `no-map` |
| `0x84a00000..0x89300000` | 73.000 MiB | `dsm_partition_1_region@84a00000` (DSM 安全分区 1) | `no-map` |
| `0x89300000..0x89d80000` | 10.500 MiB | `dsm_partition_2_region@89300000` (DSM 安全分区 2) | `no-map` |
| `0x8ba00000..0x9b000000` | 246.000 MiB | `mpss_region@8ba00000` (Modem/MPSS PIL) | `no-map` |
| `0x9b000000..0x9b080000` | 0.500 MiB | `q6_mpss_dtb_region@9b000000` (MPSS DTB) | `no-map` |
| `0x9b080000..0x9b090000` | 0.063 MiB | `ipa_fw_region@9b080000` (IPA 固件) | `no-map` |
| `0x9b090000..0x9b09a000` | 0.039 MiB | `ipa_gsi_region@9b090000` (IPA GSI) | `no-map` |
| `0x9b09a000..0x9b09c000` | 0.008 MiB | `gpu_microcode_region@9b09a000` (GPU ZAP Shader) | `no-map` |
| `0x9b09c000..0x9b0a0000` | 0.016 MiB | `lost_reg_mem` (保留寄存器区 1) | `no-map` |
| `0x9b0a0000..0x9b280000` | 1.875 MiB | `spss_region_region@9b0a0000` (SPSS 安全子系统) | `no-map` |
| `0x9b280000..0x9b2c0000` | 0.250 MiB | `spu_secure_shared_memory_region@9b280000` (SPU-TZ) | `no-map` |
| `0x9b2c0000..0x9b300000` | 0.250 MiB | `spu_secure_shared_memory_region@9b2c0000` (SPU-Modem) | `no-map` |
| `0x9b300000..0x9bb00000` | 8.000 MiB | `camera_region@9b300000` (Camera PIL 1) | `no-map` |
| `0x9bb00000..0x9c300000` | 8.000 MiB | `camera_2_region@9bb00000` (Camera PIL 2) | `no-map` |
| `0x9c300000..0x9cb00000` | 8.000 MiB | `video_region@9c300000` (Video/Venus PIL) | `no-map` |
| `0x9cb00000..0x9d200000` | 7.000 MiB | `cvp_region@9cb00000` (CVP PIL) | `no-map` |
| `0x9d200000..0x9eb00000` | 25.000 MiB | `cdsp_region@9d200000` (CDSP PIL) | `no-map` |
| `0x9eb00000..0x9eb80000` | 0.500 MiB | `q6_cdsp_dtb_region@9eb00000` (CDSP DTB) | `no-map` |
| `0x9eb80000..0x9ec00000` | 0.500 MiB | `lost_reg_mem2` (保留寄存器区 2) | `no-map` |
| `0x9ec00000..0x9ed80000` | 1.500 MiB | `soccp_region@9ec00000` (SOCCP PIL) | `no-map` |
| `0x9ed80000..0x9ee00000` | 0.500 MiB | `q6_adsp_dtb_region@9ed80000` (ADSP DTB) | `no-map` |
| `0x9ee00000..0xa2880000` | 58.500 MiB | `adspslpi_region@9ee00000` (ADSP/SLPI PIL) | `no-map` |
| `0xb74ac000..0xb7ffee30` | 11.324 MiB | `android-initrd` (固定启动 initrd) | 固件/启动 |
| `0xb8000000..0xb81c0000` | 1.750 MiB | `xbl_ramdump_region@b8000000` (XBL Ramdump) | `no-map` |
| `0xc2000000..0xc2400000` | 4.000 MiB | `ramoops-region@0xc2000000` (pstore/ramoops) | `no-map` |
| `0xd4e23000..0xd5100000` | 2.863 MiB | `hwfence-shmem` (HW Fence 共享内存) | 静态保留 |
| `0xd8000000..0xd8600000` | 6.000 MiB | `tz_merged_region@d8000000` (TZ/QTEE 合并区) | `no-map` |
| `0xf3800000..0xf7c00000` | 68.000 MiB | `trust_ui_vm_region@f3800000` (TrustUI VM) | `no-map` |
| `0xf7c00000..0xfc800000` | 76.000 MiB | `oem_vm_region@f7c00000` (OEM VM) | `no-map` |
| `0xfc800000..0xff300000` | 43.000 MiB | `splash_region` (UEFI/GOP Framebuffer `1904×3040`) | `no-map` |
| `0xff300000..0xff700000` | 4.000 MiB | `uefi-fd` (UEFI FD 驻留区) | 固件常驻 |
| `0xff800000..0x100000000` | 8.000 MiB | `llcc_lpi_region@ff800000` (LLCC LPI) | `no-map` |

- **动态 Linux 保留区**（15 个，非固件硬保留）：`dump_mem_region`（90 MiB，Android 分配在 `0x880000000..0x885a00000`）、`debug_kinfo_region`（4 KiB，Android 分配在 `0xbfffff000..0xc00000000`）、`ramoops`（4 MiB，已列入上表）、以及 12 个 `< 4 GiB` `reusable` `shared-dma-pool`（`non_secure_display` 200M、`secure_cdsp` 72M、`linux,cma` 36M、`cnss_wlan` 32M、`qseecom` 20M、`qseecom_ta` 20M、`qmc_dma` 16M、`sp_region` 16M、`va_md_mem` 16M、`adsp_heap` 12M、`vm_comm_mem` 8M、`cdsp_eva` 4M）。

### 3. Stage 6 r2 全外设 8 GiB 窗口真机验证通过（2026-11-30）

- **构建方式**：在不改动 `main` 源码与 `p2-r1` 预制镜像的前提下，仅使用 `tools/memory_window_patch.py` 重编 Stage 6 r2（`8108703`）的 3 个 XNU 核心对象（`pmap.o`、`arm_vm_init.o`、`start.o`：`BOOTSTRAP_TABLE_SIZE` `16 -> 24` 页 = `98,304 B`，`start.o` 精确 3 条 `#0x10 -> #0x18` 指令变更，保持 `TCR_EL1` 比特一致），将 ADT `darwinboot-memory-size` 由 `0x180000000`（6 GiB）扩至 `0x200000000`（8 GiB），保留 `--keep-packed-data`、`30/30` 原版 Apple 区域、Stock AVB `1738713600/0/3`、`max_gain=[0,0]`、零音频。
- **构建与审计产物**：
  - 镜像：`edl_work/stage6-mem8g-20261130/boot-signed-stage6-mem8g.img`（SHA256 `a3aa00ebb597ebb54f6ade44fef63859cbd35020f5c36484919c6bcd5c8c2bb4`，session `ce71f06c603107de`，`boot_args=1020 B <= 1023 B`，`accepted_static=true`，`darwinboot_preflight=OK`）。
- **真机实测结果**（`edl_work/stage6-mem8g-20261130/live-console/20261130-113437.bin`，`157,680 B`，SHA256 `c3696a829352c5d33b15e734491f79d678bea035fa46666c4ddfbe96f138317d`）：
  - `ELDEN_FBWC policy=1 console=1 physbase=8c007c000 physsize=200000000`（实际分配 **8.000 GiB**）；
  - `vm_page_bootstrap: 2046986 free pages, 50166 wired pages`（合计 **2,097,152 页 = 8,589,934,592 B = 8.000 GiB**）；
  - `ELDEN_SMP action=0 phase=2 expected=ff online=ff work=ff timers=ff ipis=ff error=0 vdog=1`（**8/8 核全程在线**）；
  - 全外设零回归：`ELDEN_SMMU` (`ready=1 fault=0`)、W1 `ELDEN_PEN`、W2 `ELDEN_MOTION` (`groups=7 routes=6 fault=0/0`)、W3 `ELDEN_CAMERA`/`ELDEN_WAKE` (`fault=0/0`)、W4 Phase 0 `ELDEN_HAPTICS` (`id=0x9370/0x9370 max_gain=0/0 starts=0/0`)、持久 Data `ELDEN_DATA REBOOT_FENCE durable=1 closed=1`；
  - **`PANIC_COUNT = 0`**，自动重启回 fastboot 并已刷回官方 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）。

### 4. 迈向 12 GiB 连续窗口与满血 ~13.8–14.8 GiB 的精确代码改动点

### 4. 2026-12-01 实测：`stage6-mem12g` 12 GiB 窗口早期停机与 47.93 GiB KVA 硬上限根因

- **构建与刷机记录（`stage6-mem12g`）**：
  - 镜像：`edl_work/stage6-mem12g-20261130/boot-signed-stage6-mem12g.img`（SHA256 `4bc09c7e98317983e5226020cf70735123c3f162231173fd9602d14fd2a543db`，session `9b2162d2b19b491d`，`boot_args=1020 B <= 1023 B`，`accepted_static=true`，零音频、`max_gain=[0,0]`）；
  - 关键改动：`BOOTSTRAP_TABLE_SIZE` 由 `16 -> 36` 页（`147,456 B`，`start.o` 精确 3 处 `#0x10 -> #0x24`），UEFI `QcomPkg.fd` `DarwinWindowSizeValid` 窗口上限由 `8 GiB` 扩至 `16 GiB`（`0x400000000`），ADT `darwinboot-memory-size` 设为 `0x300000000`（**12.000 GiB**）；
  - 刷机验证：刷前 `battery_mv=4227 mV`、`battery_soc_ok=yes`，`flash_verified_boot.py --write` 写入 `boot_a` 全量回读 SHA256 一致。
- **实测现象**：Boot #1 在 USB CDC 串口枚举前即发生早期停机（无串口输出，未自动落回 fastboot；需物理长按“电源键 + 音量减 10 秒”进 fastboot 恢复 Stock `boot_signed.img`）。
- **47.93 GiB KVA 硬上限根因（由 8.000 GiB 实测日志 `20261130-113437.bin` 精确证实）**：
  - 当前 `DEVELOPMENT_ARM64_BCM2837` 配置下，有效内核虚拟地址空间（`gVirtBase ≈ 0xfffffff00427c000` 至 `VM_MAX_KERNEL_ADDRESS = 0xfffffffbffffffff`）总跨度仅 **47.93 GiB**；
  - 在已验收的 **8.000 GiB** 实测日志中，KVA 分配已逼近天花板：
    - `physmap`：8 GiB；
    - `compressor`：`0xfffffff252000000 - 0xfffffff47a023000`（8 GiB）；
    - `zone_init` 各子映射：`VM` / `GEN0`–`GEN3` 各 `3684 MiB`、`RO` `1228 MiB`、`DATA` `4912 MiB`、外加 `metadata` `96 MiB` / `metabits` `23 MiB` / `pgzalloc` `15 MiB`（合计约 **24.1 GiB**）；
    - `kmem_large_ranges` 与尾段分配实测顶至 **`0xfffffffbffdfc000`**，距离 `VM_MAX_KERNEL_ADDRESS`（`0xfffffffbffffffff`）**仅剩 2.01 MiB**！
  - 当物理窗口扩至 **12.000 GiB**（+4 GiB 物理内存）时，XNU 10063 按物理内存线性扩张 KVA 子映射：
    - `physmap` **+4 GiB**、`compressor` **+4 GiB**、`zones` **+12 GiB**（合计新增 ~20 GiB KVA）；
    - 总 KVA 需求飙升至 **~68 GiB**，远超 **47.93 GiB** 硬上限，直接在 `kmem_init` / `zone_init` 阶段耗尽虚拟地址空间并早期停机（在 USB CDC 驱动初始化之前）。
  - *勘误说明*：先前仅按 `(VM_MAX - VM_MIN)/2 = 56 GiB` 静态估算忽略了 `gVirtBase` 起点偏移与 `zones`/`compressor` 多倍放大系数；47.93 GiB 实测硬上限已彻底闭环解释 8 GiB 刚好擦边（余 2.01 MiB）而 12 GiB 必撞墙的物理根因。

### 5. 解锁 12 GiB / 16 GiB 与收编高位非连续段的精准技术路径

1. **第一步：突破 47.93 GiB KVA 硬上限（解锁 12 GiB / 16 GiB 连续窗口的必经前提）**：
   - **路径 A（推荐，标准架构方案）**：在 XNU 10063 配置中启用 **`ARM_LARGE_MEMORY`**（切换大内存虚拟地址布局，大幅扩展内核 VA 跨度，从根源消除 47.93 GiB 天花板），同步核验 `TCR_EL1.T1SZ`、页表级数与 `pmap` / `arm_vm_init` 边界；
   - **路径 B（增量低改动方案）**：保持当前页表级数的前提下，**下移 `gVirtBase`**（拉大 `gVirtBase .. VM_MAX_KERNEL_ADDRESS` 可用净跨度）并**收紧 `zones` / `compressor` 子映射比例**（限制 `zone_init` 各 submap 乘数与 `compressor` KVA 预留上限），确保 12 GiB / 16 GiB 下 `physmap + compressor + zones + kmem_large_ranges` 总和严格低于可用 KVA 并保留充足安全余量；
   - **配套已就绪改动**：`DarwinBootPkg/Driver/WindowSize.h`（窗口上限 16 GiB，`QcomPkg.fd` 已验证）与 `BOOTSTRAP_TABLE_SIZE`（12 GiB 36 页 / 16 GiB 48 页）继续沿用。
2. **第二步：收编剩余非连续高位段（`0x880000000..0x8af700000` 759 MiB + `0x8b0000000..0x8b5500000` 85 MiB + `0xbc007c000..0xc00000000` ~1 GiB ≈ 额外 +1.8 GiB，合计 ~13.8 GiB；若连同低 4G 安全可探段可达 ~14.8 GiB）**：
   - 将上游 XNU 12377 的 `window-outside-memory-adoption.patch`（621 行）逐项回移至 XNU 10063：
     - `osfmk/arm/pmap/pmap_data.h`：新增 `vm_outside_first_phys`/`vm_outside_last_phys`/`vm_outside_first_index`/`vm_outside_valid` 位图，扩展 `pa_valid()`、`pa_index()` 与 `pai_to_pa()`；
     - `osfmk/arm/pmap/pmap_data.c`：扩展 `npages` 与 `pp_attr_table`/`pv_head_table` 及 `pmap_object` 偏移；
     - `osfmk/arm/pmap/pmap.c`：新增 `pmap_adopt_outside_page()`（按页映射 aperture + 探测可读性 + 置位管理位图）、`pmap_has_managed_page()` 与 aperture 移除保护；
     - `osfmk/arm64/arm_vm_init.c`：新增 `arm_vm_outside_init()` 解析 `/chosen/darwinboot-memory-outside` 与 `darwinboot-memory-outside-kept`、在 `gVirtBase` 下方分配 `arm_vm_outside_va` 并写入 `temp_ptov_table`；
     - `osfmk/arm64/machine_routines.c` + `osfmk/arm64/sleh.c`：实现 `ml_memory_probe()`（同步外部中止跳过而不 panic）与 `STARTUP(EARLY_BOOT, ml_adopt_outside_memory)`（按页 `vm_page_create_canonical()` 入池并更新 `max_mem`/`sane_size`）；
     - `dts/elden-firmware-memory.dts`：补充 16 GB TB322FC 高位段至 `0xc00000000`（区分 12 GB / 16 GB 机型），配套 `darwinboot_preflight.py` 校验 `darwinboot-memory-outside`。

### 6. 2026-12-01 离线突破：12 / 16 GiB KVA 路线 B 破解与 WSL 编译全绿（`origin/codex/mem12g-kva-research`）

> **分支与提交**：`origin/codex/mem12g-kva-research` @ `316a063a366dd6beb17664c3c00c65d1f7be5e51`（纯离线编译与静态审计，**`flashed_to_device=false`**，`main` 内核源码零改动，留待白天目视验机）。

- **路线 B 核心改动（零改页表级数 / 零改装载器 / 保留全部 30 个 Apple regions）**：
  - `ZONE_MAP_VA_SIZE`：**`24 GiB -> 16 GiB`**（收紧 `zone_init` 各 submap 线性扩张比例）；
  - `compressor_pool_max_size`：**`<= 6 GiB`**（封顶压缩池 KVA 预留，避免随物理内存 1:1 吃穿 47.93 GiB 上限）；
  - `BOOTSTRAP_TABLE_SIZE`：**`36` 页**（`147,456 B`，`start.o` 精确 3 条 `#0x10 -> #0x24` 指令变更）；
  - 配套补丁与审计工具：`patches/xnu/elden-kva-submap-budget-12g.patch`、`tools/kva_budget_audit.py`、`tools/mem12g_kva_patch.py`、`tools/build_stage6_mem12g_kva_wsl.py` 及专题说明 `docs/KVA-12G-16G-RESEARCH.md`。
- **KVA 预算静态审计结果（`>= 4 GiB` 安全余量门禁全达标）**：
  - **12.000 GiB 连续窗口**：KVA 净富余 **`+11.629 GiB`**；
  - **16.000 GiB 连续窗口**：KVA 净富余 **`+7.613 GiB`**（可用 `30.936 GiB` 对比 `zone=16.000 GiB` + `compressor=6.627 GiB` + 其余 `0.696 GiB` = `23.322 GiB`）。
- **WSL `Ubuntu-22.04` 增量编译与静态门禁结果**：
  - 5 个核心增量重编对象全部通过符号绑定一致与 `fp_simd_diff=0` 检查：
    - `zalloc.o`（`idx=135`, `1,096,288 B`, SHA256 `273e75df2ad5e04d...`）
    - `vm_compressor.o`（`idx=189`, `337,448 B`, SHA256 `9aac908cbb6e15e1...`）
    - `pmap.o`（`idx=266`, `723,152 B`, SHA256 `bdde1545a11d0cb9...`）
    - `arm_vm_init.o`（`idx=293`, `307,776 B`, SHA256 `27147fc57ae853ee...`）
    - `start.o`（`idx=304`, `10,696 B`, SHA256 `7362d2429cd50835...`）
  - 内核产物摘要（仅本地 WSL 构建目录留存，绝不入库）：
    - `native.macho` SHA256：`b4487e2a107256563241ba038c18a11187cf4d74d535a52f944389bb21560c5f`
    - `kernel.macho`（prelinked）SHA256：`ec92f51486189d2f259286fb13faa7062b7730fd26ed761a83bf1585bf3c5bb2`
    - `entry/kernel.macho` SHA256：`31aba2a6b6774144be2498157b5bc3fe992fa4b1e53f542ead33be326cdad3db`
  - 静态门禁全绿：`original_regions_preserved = 30/30`、`added_mod_init_func = 0`、`fp_simd_diff_total = 0`、`zero_audio = true`、`max_gain = [0, 0]`、`boot_args_bytes = 1020 <= 1023`、`flashed_to_device = false`，留待白天目视验机。

### 7. 2026-12-01 白天合流：GPU Phase 2 (120 Hz / 900 MHz) + 8 GiB 实测通关与 12 GiB 离线预打包就绪

- **GPU Phase 2 120 Hz / 900 MHz + 8.000 GiB RAM 真机 2/2 一次通过**（`origin/codex/gpu-p2-ram8g-combined` @ `e2b8f12b0d96734e0f243aebaeccf2c1c0d3b50d`）：
  - 镜像 `boot-signed-gpu-p2-ram8g-120hz.img`（SHA256 `b31f87d6f8821fdb95def51d37bbbd9a0ec24b00e423980e1bf15bf083fed7ae`，session `b8806b3563f80b03`）在 8.000 GiB（`2,097,152` 页）基线上启用 `sheng-vsync=120` + `elden-gpu-hz=900000000` 并去除常态 WC 显存读回抖动（`frame_begin_count=0`，`elden-frame-preview` 改为显式 opt-in），连续 **2/2 次冷启全通**（19/19 & 31/31 BGRA swaps，最高温 **27.9°C**，0 panic / 0 SMMU fault）。
- **GPU Phase 2 120 Hz / 900 MHz + 12.000 GiB KVA 路线 B 纯离线预打包与静态审计全绿**（`origin/codex/gpu-p2-ram12g-120hz` @ `edbeb62`）：
  - 离线合流 `e2b8f12b`（120 Hz / 900 MHz / opt-in preview）与 `316a063a`（路线 B：`ZONE_MAP_VA_SIZE` `24->16 GiB`、`compressor_pool_max_size <= 6 GiB`、`BOOTSTRAP_TABLE_SIZE=36` 页，12 GiB 富余 **`+11.629 GiB`**），搭配已验证的 `UEFI-mem16g-bound.fd`（`5d26734c25e1918a487ca2505f3a5fef6d3ac3b822c5c8083a93d73c226ace1d`）与 `12.000 GiB`（`0x300000000`）ADT 窗口；
  - 本地签名镜像：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-gpu-p2-ram12g-120hz-20261201\boot-signed-gpu-p2-ram12g-120hz.img`
    - SHA256：`46adf4363c2be206191531c577e54138e0de7c5cfe23b9a78880d4bc2eafcbfd`（`100,663,296 B`，`gzip_bytes=30,405,549`，唯一 session `c01228810b6bc7b4`）；
    - 静态审计全过：`accepted_static=true`、`flashed_to_device=false`、AVB `1738713600/0/3`、`boot_args_bytes=1017 <= 1023`、`30/30` Apple regions、`fp_simd_diffs=0`、`mod_init_func_added=0`、`_bootstrap_pagetables=36` 页（`147,456 B`）、零音频、`ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=[0, 0]`；
  - 纯构建脚本与静态审计 JSON 已推送至 `origin/codex/gpu-p2-ram12g-120hz`（零二进制入库），留待用户下班回家在平板前一键目视验机。

### 8. 2026-12-01 下午 W4/W5 终极全栈合流与 12.000 GiB / 12.998 GiB 最大连续内存离线构建

- **下午 W4 — 8.000 GiB 终极全栈大合流真机 2/2 一次通过（`origin/codex/fullstack-gpu-cpu-motion-8g` @ `c6cf3cbe`）**：
  - 在 8.000 GiB 基线上一次性合流下午 W1/W2 **Adreno 830 满血片上 GMEM (`tu_debug=""`) + 并发分块 + 1050 MHz (`bw=7`) + 120 Hz**（`9fcd7264`）、下午 W3 **8 核 SM8750 SCMI 动态调频 (`ecp=4`：Silver 2745.6 MHz / Prime 3072.0 MHz，3.02×)**（`3641b0b5`）与 **`EldenMotion` `emo=2` `r8` 真 `icm4x6xa` IMU**（`f30318b6`），连续 **2/2 次冷启一次通过**（32/32 & 29/29 BGRA swaps，220/258 帧真 IMU、`~9.8 m/s²`，最高温 32.5°C，0 panic / 0 SMMU fault）。
- **下午 W5 — `HA2A1PT2` 物理最大安全连续窗口核验与满血全栈 12.000 GiB / 12.998 GiB 纯离线预打包（`origin/codex/fullstack-ram12g-16g-offline` @ `eb7df05`）**：
  - **真实物理最大连续窗口精确核算（绝不虚报）**：
    - 反汇编 `UEFI-mem16g-bound.fd` 中的 `darwinboot_new.efi`（`0x22b0..0x22f0`）并对照 `HA2A1PT2` 实机 `memory-plan.json` 证实：物理最大连续 DRAM 块为 `0x8c0000000..0xc00000000`（`0x340000000` = **13.000 GiB**）；
    - 因 `DarwinBoot` 按 `2 MiB + 0x7c000` 对齐内核基址（`physbase = 0x8c007c000`），剩余连续可用空间为 `0xc00000000 - 0x8c007c000 = 0x33ff84000`；若请求 `0x340000000`（13.000 GiB）将越界 `496 KiB` 被加载器拒绝；
    - 因此在 `2 MiB` 块对齐约束下，**Elden 真实最大安全连续可分配窗口为 `0x33fe00000`（`13,310 MiB` = `12.998047 GiB`）**，末端落于 `0xbffe7c000`，距 `0xc00000000` 保留 `+1.516 MiB` 安全余量（亦完全低于 Linux 动态 `debug_kinfo@0xbfffff000`）；超出 `13 GiB` 的高位非连续段（`759 + 85 = 844 MiB`）仍需回移 `window-outside-memory-adoption` 方可收编。
  - **两枚纯离线待验镜像（`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-12g-16g-20261201\`，`flashed_to_device=false`）**：
    1. **12.000 GiB 满血全栈版**（`boot-signed-fullstack-12g.img`）：
       - 窗口：`0x300000000`（`12,288 MiB` = `12.000 GiB`），路线 B KVA 净富余 **`+11.629 GiB`**；
       - SHA256：`39e85ec864271405662744d0df793cf069e20ebf0b3ae0c358f24034600c3785`（`100,663,296 B`，`gzip_bytes=30,533,184`，唯一 session `0815ef8eca47b9d0`）；
    2. **12.998 GiB 最大安全连续内存满血全栈版**（`boot-signed-fullstack-maxram.img`）：
       - 窗口：`0x33fe00000`（`13,310 MiB` = `12.998 GiB`），路线 B KVA 净富余 **`+10.625 GiB`**（按 13 GiB 保守上界核算；16 GiB 理论富余 `+7.613 GiB`）；
       - SHA256：`b370bfa5f39401079ac268a00f8f0e128186413c3051e46a7673e27d97f15b12`（`100,663,296 B`，`gzip_bytes=30,533,191`，唯一 session `fe9c74ec6190c695`）；
  - **统一静态审计结论**：两枚镜像均 `accepted_static=true`、`flashed_to_device=false`、搭配 `UEFI-mem16g-bound.fd`（`5d26734c...`）、AVB `1738713600/0/3`、`boot_args_bytes=1010 <= 1023`、`30/30` Apple regions、`fp_simd_diffs=0`、`mod_init_func_added=0`（`824 B`）、`_bootstrap_pagetables=36` 页（`147,456 B`）、零音频、`ELDEN_HAPTICS_HAS_LIMITS=0` / `max_gain=[0, 0]`；仅纯脚本与审计 JSON 提交至 `origin/codex/fullstack-ram12g-16g-offline` @ `eb7df05`。

### 9. 2026-12-01 下午 W10：`window-outside-memory-adoption` 13.822 GiB 纯离线完整构建与静态审计（`origin/codex/fullstack-ram13p8g-outside-offline` @ `fccd2f2`）

- **XNU 23.6.0 7 文件隔离回移与 5 处冲突解决（`tools/mem13p8g_outside_patch.py`，绝不污染 `/root/xnu-tree` 或 `BASE_XNU`）**：
  - 完整保留路线 B KVA（`ZONE_MAP_VA_SIZE=16 GiB`、`compressor_pool_max_size <= 6 GiB`、`BOOTSTRAP_TABLE_SIZE=36` 页 = `147,456 B`）与上游 `memory-outside=0` 一键关闭开关、`sleh.c` 受控同步外部中止 probe-read 跳过保护（`PLAT_ERR_SRC_SYNC` -> `add_saved_state_pc(state, 4)`）；
  - **5 处 XNU 23.6.0 适配点**：① `pmap.c` `_vm_object_allocate()` 为 2 参数签名（无 `VM_MAP_SERIAL_SPECIAL`）；② `pmap_data.c` 保留 `const unsigned int npages` 并叠加 `outside_pages` + `vm_outside_valid` 位图；③ `pmap_data.c` `pmap_flush_noncoherent_page(pai_to_pa(pai))` 对齐；④ `arm_vm_init.c` 本地定义 `arm_vm_outside_range_t`（XNU 23.6.0 无 `arm_vm_excluded_range_t`）并与路线 B `BOOTSTRAP_TABLE_SIZE` 页数修正协同；⑤ `sleh.c` 将 `arm_vm_outside_va` 异常保护插在 `static_memory_end` 检查前（并在 `machine_routines.c` 使用 XNU 23.6.0 等效的 `vm_page_create(pn, pn + 1)`）。
- **KVA 富余核算（12.998 GiB 连续 + 844.000 MiB 窗外 = 13.822 GiB）**：
  - `arm_vm_outside_va` 位于 `gVirtBase` 下方 `0xffffffeec0000000..0xffffffeef5600000`（远高于 `VM_MIN_KERNEL_AND_KEXT_ADDRESS + 4 GiB = 0xffffffe100000000`），不占用 `virtual_space_start..vregion1_start` 动态 KVA 池，**实际动态 KVA 净富余保持 `+10.625 GiB`**；
  - 按线性孔径保守上界模型（全量 14,154 MiB 计入线性空间）核算，KVA 净富余仍达 **`+9.799 GiB`**（远超 `>= 4 GiB` 安全门禁）。
- **UEFI `DarwinOutsideRanges` 核验与精确缺口**：
  - 现用 `UEFI-mem16g-bound.fd`（SHA256 `5d26734c25e1918a487ca2505f3a5fef6d3ac3b822c5c8083a93d73c226ace1d`）内的 `darwinboot_new.efi` 仅含 `darwinboot-memory-size`，尚未包含上游 `DarwinBoot` @ `98f528d`（commit `5243c68` + `869e2af`）的 `DarwinOutsideRanges`；
  - 当前 Windows/WSL 宿主机缺失 EDK2 / Project Mu 构建树（`third_party/mu_wide_platforms`、`Mu_Basecore`、`GenFw`、`CryptoDriver.inc.dsc` 位于 CiscoMac），严守红线不强行拼凑未验证 FD，`UEFI-mem16g-bound.fd` 保持原样未篡改；
  - 打包脚本已在 ADT 预置 256 B（16 槽位全零）`/chosen/darwinboot-memory-outside` 属性：在 `UEFI-mem16g-bound.fd` 下 XNU 安全跳过空表按 12.998 GiB 连续窗口启动，待 CiscoMac 重编 `UEFI-mem16g-outside.fd` 替换后即自动收编高位 759 MiB + 85 MiB = **844.000 MiB**（总计 **13.822 GiB**）。
- **13.822 GiB 终极日用干净版镜像与全套静态审计（`flashed_to_device=false`）**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-m2v-new-gop-pll-ram13p8g-outside-20261201\boot-signed-fullstack-m2v-new-gop-pll-13p8g-outside-clean.img`
  - SHA256：`af3cbb2f430ae573160493268faeef9b4908475024243008867a097c9ea2a4c6`（`100,663,296 B`，唯一 session `be09edacde76990c`）；
  - 全套静态门禁全绿：`accepted_static=true`、AVB `1738713600/0/3`、`boot_args_bytes=1010 <= 1023`、`30/30` Apple regions、`fp_simd_diffs=0`（5 个窗外补丁 `.o` 均强制 `-target-feature -neon -fp-armv8` 零 FP/SIMD）、`mod_init_func_added=0`（`824 B`）、`_bootstrap_pagetables=36` 页（`147,456 B`）、`tu_debug=""`、零音频、`ELDEN_HAPTICS_HAS_LIMITS=0`/`max_gain=[0,0]`、无 `elden-frame-preview`。

### 10. 2026-12-01 下午 W11：CiscoMac 隔离编出 `UEFI-mem16g-outside.fd` 与 13.822 GiB 满血激活日用干净版

- **CiscoMac 隔离构建 `DarwinBoot.efi` 与 `UEFI-mem16g-outside.fd`（`/tmp/elden-uefi-outside-build`，零修改 `/Users/ciscohe/Desktop/UniXNU_elden`）**：
  - 同步 Windows `research/DarwinBoot @ 98f528d`（含 `5243c68` + `869e2af` 完整 `DarwinOutsideRanges` 实现）至隔离目录 `/tmp/elden-uefi-outside-build/DarwinBoot`，在 `WindowSize.h` 保持 **16 GiB 窗口上限**（`0x400000000ULL`，经 `llvm-objdump` 验证 ARM64 机器码 `423c: mov x9, #-0x400000001`）；
  - 只读复用 CiscoMac EDK2 `CLANGPDB`（`/Users/ciscohe/toolchains/llvm-20/bin`）与 `MU_BASECORE/BaseTools` 编译出 **`DarwinBoot.efi`**（`36,864 B`，SHA256 `85fee238bed750281dcf32340b4b667a71b6d082e422166b21b2a6e9bde67ef6`），实测包含 `darwinboot-memory-outside`、`darwinboot-memory-size`、`darwinboot-memory-excluded`、`darwinboot-loader-inputs` 与 `payload-disk-outside=0`；
  - 使用 EDK2 `GenSec` + `GenFfs` + `LzmaCompress` 在已验 `UEFI-mem16g-bound.fd`（`5d26734c...`）内将旧 `1B64AF87-8415-4B57-9B16-680D70913B9F` 替换为等长 `EFI_FV_FILETYPE_FFS_PAD`（其余 222 个 FFS 零偏移），并在 `FVMAIN.Fv` 末尾追加新 `DarwinBoot.ffs`（`0x9036 B`，`State=0xF8`），合成 **`UEFI-mem16g-outside.fd`**（`4,194,304 B`，SHA256 `e351b02c3135b7816351acc5e806495fdbc5e5da412e2da0c63756e2c632c446`）；
  - 通过 EDK2 递归 `VolInfo`（加载 `GuidedSectionTools.txt`，224/3 文件 0 错误）与 WSL 独立解压回读核验（提取出的 `DarwinBoot.efi` SHA256 逐字节匹配），已拉回 `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-m2v-new-gop-pll-ram13p8g-outside-20261201\UEFI-mem16g-outside.fd`（旧 `UEFI-mem16g-bound.fd` 完好未覆盖）。
- **回填重打包 13.822 GiB 满血激活日用干净版（`flashed_to_device=false`）**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-m2v-new-gop-pll-ram13p8g-outside-20261201\boot-signed-fullstack-m2v-new-gop-pll-13p8g-outside-active-clean.img`
  - SHA256：`9c58c57adc4cab848be946d03828d12808cb85b1b25bc2a28efa8bd38a73f969`（`100,663,296 B`，`gzip_bytes=24,015,513`，唯一 session `1710c59743627f43`）；
  - 全套静态门禁全绿：`accepted_static=true`、AVB `1738713600/0/3`、`boot_args_bytes=1010 <= 1023`、`30/30` Apple regions、`fp_simd_diffs=0`、`mod_init_func_added=0`（`824 B`）、`_bootstrap_pagetables=36` 页（`147,456 B`）、UEFI `darwinboot-memory-outside` 字符串与 XNU 20 个新符号全部在位、`tu_debug=""`、零音频、`ELDEN_HAPTICS_HAS_LIMITS=0`/`max_gain=[0,0]`、无 `elden-frame-preview`。

### 11. 2026-12-01 下午 W14：四档今晚日用镜像 100% 特性对齐（合入 W12 `IODTNVRAM` 解除遮蔽）

- **同步内容**：将 W12（`065ffac`，8.000 GiB 2/2 实机 A/B 实锤 0 → 6 条用户态 NVRAM 写入）的 `ArmDTPlatform::excludeList() -> "('options')"` 纯离线同步至 `codex/fullstack-ram12g-16g-offline`（`9e48e1a`）与 `codex/fullstack-ram13p8g-outside-offline`（`850d59c`，沿用 `UEFI-mem16g-outside.fd` `e351b02c...`），使今晚下班目视验机的全部四档镜像实现 **100% 特性对齐**（新版 `m2v` `7494126` + W8 `GopFramebuffer` PLL/Fence + 片上 GMEM `1050 MHz` `bw=7` + `120 Hz` + 8 核 `3.07 GHz` `ecp=4` + `EldenMotion` `icm4x6xa` `emo=2` `r8` + W12 `IODTNVRAM` 解除遮蔽；无 `elden-frame-preview`、零音频、`ELDEN_HAPTICS_HAS_LIMITS=0`/`max_gain=[0,0]`、AVB `1738713600/0/3`、`boot_args_bytes=1010 <= 1023`、`30/30` Apple regions、`0` FP/SIMD、`0` 新增 `__mod_init_func`、`_bootstrap_pagetables=36` 页、`ArmDTPlatform.o` 含 `('options')`、`flashed_to_device=false`）：

| 梯队 | 窗口大小 / KVA 富余 | 完整镜像路径 | SHA256 | Session | 备注 |
| --- | --- | --- | --- | --- | --- |
| **① 保底档（8.000 GiB）** | `0x200000000`（8,192 MiB） | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-nvram-unshadow-8g-20261201\boot-signed-fullstack-nvram-unshadow-8g-clean.img` | `2861c1a959919dfea923122d693d7f2c12cc42385bca3023c638da675192d96a` | `392a323c27786c67` | W12 `065ffac` **2/2 实机已过** |
| **② 首选档（12.000 GiB）** | `0x300000000`（12,288 MiB，KVA `+11.629 GiB`） | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-final-parity-20261201\boot-signed-fullstack-final-12g-clean.img` | `830b773b79a5757220c00f26f4d1ada182f0d1d980d74cd04611093918a759e5` | `07973f322eab9216` | W14 `9e48e1a` 静态全绿 |
| **③ 连续上限档（12.998 GiB）** | `0x33fe00000`（13,310 MiB，KVA `+10.625 GiB`） | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-final-parity-20261201\boot-signed-fullstack-final-12p998g-clean.img` | `59af4f93c4aa0200f9041fc4015035a24a330737438aad93796b98479d8ebf53` | `8e20579f016192c0` | W14 `9e48e1a` 静态全绿 |
| **④ 满血激活档（13.822 GiB）** | `0x33fe00000` + 844 MiB（14,154 MiB，动态 KVA `+10.627 GiB` / 线性下界 `+9.799 GiB`） | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-final-parity-20261201\boot-signed-fullstack-final-13p822g-active-clean.img` | `daff9d17ad7b93451d342b0539400e400f1ee78e11eef7875e6f5b0a032b8adb` | `a096e0234f38a326` | W14 `850d59c` 含 `UEFI-mem16g-outside.fd` 静态全绿 |
