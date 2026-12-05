# 充电当前状态 · 2026-11-29

## Stage 2 最新实机诊断与修复（2026-11-29，基于 Wi-Fi r98 基线）

### Stage 2 增量：`pd-r5` 真旁路 `0x31 prop=10` 安全门禁实测与长边 DWC3 900 mA 核查

- **长边 USB 3.x `900000` 门禁核查结论（未伪造写）**：虽然 Stock Android `dumpsys battery` 观测到 `Max charging current: 900000`（5 V），但 UniXNU 实机日志明确显示当前长边 DWC3 CDC 仍以 **USB 2.0 High-Speed（`ELDEN_USB_BUDGET configured=1 dtr=1 link=0 budget=500000 descriptor-ma=500`）** 枚举；按红线严禁在 USB 2.0 下伪造 `SET 0x33 prop=5 val=900000`，待 DWC3 升级至真实 SuperSpeed 后再测。
- **`BATTMGR_BAT_PROPERTY_SET (0x31) prop=10`（`BATT_CHG_CTRL_LIM`）单步 A/B 状态机落盘与实测（`pd-r5`）**：
  - 在 `drivers/EldenPmicGlink/PdHighIclSource.py` 新增单步 A/B 序列（`0 → 50000 → 100000 → 13000000 µA`，停机及 GLINK 断链强制写回 `13000000 µA` 保留 `StepChgJeit` 温控，并在 ACK 后刷新 `ELDEN_VOTE fcc_1`）。
  - 镜像 `edl_work/live-pd-r5-20261129/boot-signed-pd-r5.img`（SHA256 `e253074bbbffd2d9f8f69cfa1504720c6096c59a8a1390e34ca45ade935151f4`）、审计 `audit-pd-r5.json`（SHA256 `9f3ad657...`，`accepted_static=true`，`1738713600/0/3`，session `d3189889db301756`）、实机日志 `live-pd-r5-20261129/usb/20261129-090904.bin`（295,260 B，SHA256 `84fcacee...`）。
  - 本轮实测时短边 PD 适配器未上线（`WLS-online=0`，仅长边 5 V / 500 mA SDP 在线），`PdBootstrap` 与 `0x31 prop=10` 门禁正确保持未触发、`ELDEN_VOTE fcc_1` 稳定报告 `winner=StepChgJeit value=10000`（`plat=13000`），并实现 `ELDEN_PD_BOOT stop=1` 干净回程 fastboot 与全量回读恢复 Stock。[实录](evidence/charge-fcc-lim-pd-r5-hardware-20261129.json)
  - **下一步**：接入短边 9V PD（或放开单口独立门控）复跑 `pd-r5` 采集 `0 / 50000 / 100000 / 13000000 µA` 下的 `fcc_1 plat` 与双 FG 净电流对比。

### Stage 2 收尾：`LinkSource` 合入、`PdBootstrap` 错峰/无掉电/干净停机与 `elden-wcn-power=4 + ep2` 实机（`pd-r3` / `pd-r4`）

在 `42096bd` 基线上完成两轮增量构建、严格静态审计（`1738713600/0/3`）与 `HA2A1PT2` 实机闭环（[实机实录](evidence/charge-pd-link-r3-r4-hardware-20261129.json)）：

- **`LinkSource` 安全合入 Wi-Fi 电池通道**：`drivers/EldenWifi/BatteryAdmissionSource.py` 切至 `PdStartupSource.recovery_client()` 并导出 `LinkSource.header()` / `LinkSource.policy()`，`tools/build_wifi_battery_admission.py` 同步编入 `ChargePolicy.o`（含 `manual_inhibit_possible` 断链防粘连自恢复与 `pdSettled` 门控）。
- **`PdBootstrap` 错峰、消除 20s 掉电窗口与干净停机**：`drivers/EldenPmicGlink/PdHighIclSource.py` 新增 `pd_bootstrap()`（将热脉冲错峰至 `cycle>=20` 并取消 `mode==2` 无意义的 20s `EldenPdBootSuspend` `suspend_icl=0` 掉电窗口），并在 `bootstrapStop` 时将 `iclBudget` 回退 `500000`。两轮实机均直通 **`phase=1→2(cycle=20)→3→6 error=0 pulse=4 high=1 suspend=0 restored=1`**，停机阶段首次实证 **`ELDEN_PD_BOOT stop=1; no pulse or paused input pending`**（消除 `pd-r2` 的 `stop=0`）。
- **定位并修复 `pd-r2`/`pd-r3` 的 `step=628` 卡死根因**：`pd-r3`（镜像 `d6ee7627...`，session `eaffe5037b6cf38b`，日志 `live-pd-charge-r3-20261129/usb/20261129-043322.bin`）证实缺少 `elden-wcn-power=4` 时 `ELDEN_WCN survey`/`ELDEN_BT_UART` 零触发导致 `step=628` 卡死（`bss=0 mgmt=0`）。`pd-r4`（镜像 `9000eacf...`，session `7c816474c3454802`，审计 `79bf0b59...`，日志 `live-pd-charge-r4-20261129/usb/20261129-044316.bin`）新增紧凑参数 `ep2`（等价 `epd=2 + elden-ucsi-pdos=1`），在 **`boot-args = 1023 B`** 内同时保留 `elden-wcn-power=4` 与 `ep2`：成功突破 `step=628`，完成二轮扫描 **`scan=2 completed=1 bss=32 mgmt=122`** 并进入 `ELDEN_STATION stage=714 start=1 auth=1 assoc=1 EAPOL=2/1`（本轮未完成 `keys=2`/DHCP `192.168.68.50`，如实记录未宣称全量 DHCP 共存通过）。
- **9V PD 输入、净电流与四模式实测**：`pd-r4` 交接后短边稳定 **`WLS-online=1 v=9.009–9.035 V i=506 mA ≈ 4.57 W`**（`iusb0_tot` 仍由原厂 `i_sdp=500` 限幅胜出 `USB_ICL=1500`，98% SOC 电池净电流 `−507..−805 mA`，未强写 votable/FET）；`--charge-sequence bypass,80,40-60,stock` 四模式全部按序生效（cycle 31/41/51/59，`generation 1→4`，`charge_errors=[]`），均安全回程 `fastboot` 并全量回读恢复 Stock Android（`8b8e72...65890`，`green`，97% / 4371 mV / 30.1°C）。

### 此前 `pd-r1` / `pd-r2` 记录

在 `HA2A1PT2` 物理双口均接入（长边 PC USB 2.0 SDP + 短边支持 PPS 3.3–11V/5A 的 PD 适配器）条件下，通过 WSL `Ubuntu-22.04` 增量流水线（CiscoMac 离线）完成两轮严格静态审计与真机闭环验证（[实机实录](evidence/charge-pd-high-icl-hardware-20261129.json)）：

- **修复 PPS APDO 识别缺口**：首轮 `pd-r1`（镜像 `840bdd48...`，session `4b2ea750227788bf`，审计 `2bf7c1c4...`）实测发现当前短边 PD 适配器经热脉冲后协商为 **PPS APDO `type=3`（9000 mV / 5000 mA = 45 W，`wlsV=9.032 V`）**，但既有 `PmicClient.cpp` 仅接受固定档 PDO（`type==0`），导致 `PdBootstrap` 超时（`phase=7 error=2`）。`pd-r2`（镜像 `8cb4e93b...`，session `a809b41f7e05bb55`，审计 `324dfc97...`，`1738713600/0/3`）在 `drivers/EldenPmicGlink/PdHighIclSource.py` 中放开 `type==0 || type==3` 后，`PdBootstrap` 首次在 PPS 9V/5A 适配器上完整通过 **`phase=1→6 error=0 pulse=4 high=1 restored=1`**。
- **实机锁定 9V 双口 500 mA 限幅根因**：`pd-r2` 在 `phase=6` 后由 `PdHighIcl` 发出 `SET 0x33 prop=5 val=1500000`（1.5 A）并获原厂 ADSP 成功应答（`ret=0`）。同期 `ELDEN_VOTE_INPUT` 实测证实共享最小投票器 `iusb0_tot` 同时存在 **`client=USB_ICL value=1500`**（主机 `SET prop=5`）与 **`client=i_sdp value=500`**（ADSP 内部 SDP 投票者），最终由 **`i_sdp=500`** 胜出（`mask=0x18`）。因此短边 9V 轨输入被原厂固件硬限在 **`8.936–8.965 V × 0.494–0.506 A ≈ 4.42–4.53 W`**；正常 GUI 亮度（`ebl=6`，98% SOC）下电池净电流由交接后的 `−140..−30 mA`（cycle 31–35）收敛至 **`0 mA`（cycle 40–49 零放电平衡）**，但仍未突破原厂 `i_sdp=500` 以实现持续正净充电（按安全红线未覆盖 votable 或强写 FET/OTG）。
- **四阶段充电策略实机通过**：同一 `pd-r2` 窗口执行 `--charge-sequence bypass,80,40-60,stock`，四个模式均按序生效（`generation 1→4`，`charge_errors=[]`），`bypass` 期间 `charging_enable=0` 回读一致，结束后恢复 `stock` 并安全回程 `fastboot`。
- **Wi-Fi 共存实测边界（未通过，保持诚实记录）**：`pd-r1` 完成二轮扫描（32 BSS）并关联至 `stage=714 EAPOL=3/1` 但未完成 `keys=2`/DHCP；`pd-r2`（未冷启 Android 的连续 fastboot→EDL 重启）停在 `state=628`（`scan=1 completed=1 htt=6`），未获得 `192.168.68.50`。后续需排查 `epd=2` 热脉冲/启动参数与 `r98` Wi-Fi 冷启时序的交互。
- **Stock 恢复核验**：已全量回读恢复 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），`HA2A1PT2` 回到 Stock Android（`boot_completed=1`、`green`、电量 98% / 4394 mV / 29.1°C）。

以下保留 2026-11-23 及此前历史记录：

合并候选 `f6352810` 已签名并通过独立审查。该镜像在 v144 的 PD 内核上重编 PMIC
客户端和充电策略，复用 v145 实测使用的背光对象，菜单走正常 GUI 亮度。PD 启动交接期间
暂缓充电策略切换。回滚仍为 1738713600／0／3。[合并候选](evidence/charge-link-pd-20261122.json)

11 月 23 日实机窗口保持 CDC 连接。第二口从 5 V／3 A 切到 9 V／3 A，控制器完成
phase 6。交接后 10 个完整样本全部是净放电，电流为 −736 至 −49 mA，均值 −315.2 mA。
实际短口取电仍需同步表计确认。已通过实际 fastboot 回程，并恢复原厂 Android、root、green
和原无线／扫描设置。GLINK 断链恢复、旁路及充电保护周期仍待实测。
[PD 实机记录](evidence/charge-link-pd-hardware-20261123.json)

最新原厂快照为 100%／Full，电池净电流 0 mA。两个 UCSI 连接器均在线，第二口报告
5 V／3 A，原厂 USB 电源驱动仍报告 SDP、输入限额 500 mA，观测电流 47 mA。
四代参考的 UCSI `current_now` 在 PD 模式取自 RDO。验收时用同期表计与双 FG 判定
实际取电和净充电。该快照没有触发充电写入或刷机。[原厂实录](evidence/charge-stock-contract-20261122.json)

ArmadaOS 的 `0903` 添加了电池恒流限制。TB322FC 原厂 Android 的对应属性只读，
实际写路径由温控和限制策略管理。该差异决定当前候选继续使用已审查的原厂窗口接口。
四代同时已有双口 **USB 数据**切换实测，其长边优先策略与供电选择独立。
完整依据见[双口控制接口](DUAL-INPUT-CONTRACT.md#四代参考与原厂对照2026-11-22)。

下一次具备表计和拔插条件时，同步记录双口实际功率、仅短边 PD 对照及接回后的恢复。
80% 与 40–60% 完整周期以实际电量跨过对应边界验收。

拔长边数据线会断开主机日志。CDC 监听器现可在充电试验中重连，核对同一 USB 位置、
镜像会话与启动 nonce，再等待新状态确认。若掉线时已有充电命令在途，只允许一次原厂策略
恢复；已经发送的 stock 命令只等待回读。模拟串口验证了掉线、重连、恢复及回程命令的顺序。
断开主机 USB 的这项保护与候选内的 PMIC GLINK 断链恢复分别验收。[操作说明](../profiles/charge-link-recovery/README.md)

PMIC GLINK 断链后，旧候选可能重放已选旁路。主线现在取消旧旁路请求，重新连接并取得合格
遥测后恢复原厂窗口及可能残留的手动停充状态。这条路径可独立于主机恢复命令运行。34 项
主机断链场景及 CiscoMac ARM64 整核链接通过。签名候选 `f68f681d` 已通过独立静态审查，
session `f642cda0d1e652d5`，回滚索引 1738713600／0／3。Windows 工作台的副本已核对整像摘要。
该独立候选沿用 address17 电源基线。[构建证据](evidence/charge-link-auto-stock-20261122.json)

此前空目录 clean build 候选 SHA `89d37ae3c38a1053805a0ecb3c0b90423ace65dddde632204474f6cf6b9a426a`，session `7825ecbd7e13597e`；更早的独立签名候选是 `ed063e4b`，session `916665e1c3e24274`。两者回滚索引均为 1738713600／0／3，均通过静态审查，尚未刷入。
断链后的原厂放行、双口净充、物理旁路及保护周期仍待实机验收。[复现与候选](../profiles/charge-link-recovery/README.md)

从空输出目录的完整 build_clean.py --charge-link-recovery 构建已通过，28 阶段包含 firmware、loader、entry、signed boot 和独立 AVB 静态审查。BaseCrypto 994 个文件的官方 v1.1.3 manifest 均经 SHA 校验，并复制到临时 EDK II package path，外部解压目录未修改。详细结果见[clean-build 证据](evidence/clean-charge-link-20261121.json)。

2026-11-19充电断链修复：旧v140在SET28=0已排队、但旁路完成前断链时会漏清手动禁止充电。
新独立策略保存“可能已禁止”的事实，只有有效SET28=1成功ACK才清除；已知未入队发送失败则
回退。实际旧24／新30重连场景、18窗口场景、146检查和ASan/UBSan通过；固件行为仍是模型。
两件原生对象均绑定同一新增状态头、完整内核通过；8项打包资格测试及实际导入／导出／30个
Apple执行区／入口7124／菜单ADT信任审查通过，编译0警告、原有链接10警告保留。
[复现入口](../profiles/charge-link-recovery/README.md)及[证据](evidence/charge-link-recovery-20261119.json)。
实机功能验收应按同机接线、SOC 和实际电池电流记录双口数据、电源状态与恢复过程。

2026-11-19重新核对四份历史实机日志与完整stock恢复摘要。v144低背光798的
9份完整后过渡样本中位+190mA，原亮度1597两段为0；v145系统亮度2048尾10份
中位−177.5mA。高SOC短窗口不能推广为常用负载持续净充电。聚合原始电流为放电正，
两个FG及原生发布值为充电正，符号已按实际驱动分别核对；驱动未改。
80%／40–60%仅有高SOC切换实证，完整阈值周期、真实旁路、双口数据与稳定供电、
睡眠和持久设置仍缺验收。[验收范围与复测前提](CHARGING-ACCEPTANCE-REVIEW-20261119.md)。
本轮只审核已有记录，没有访问平板、构建刷写或重试此前被过滤器拦截的操作。

充电驱动尚未完整完成。原厂通信、短口单独取电、模式请求与回读已有证据；
双口取电仲裁、稳定净充电、完整保护周期和设置持久化仍未完成。
完整外设 Goal 保持 active，GPU 最后，声音启用前另行讨论保护。

v156已补上UFS自动空闲低功耗：采用本机Android观察到的5000µs，硬件进入/退出各32次，
空闲后4KiB/128KiB读取都通过块哈希；关闭/唤醒/原配置恢复、同步回程和stock Android均通过。
读取唤醒约0.8–1.0ms，有延迟成本；末10次高SOC电流中位0mA且日志有丢字，不能据此报净充或续航收益。
这是一项真实电源功能完成，不是充电总体验收。[证据](../profiles/ufs-idle-trial/README.md)。

v155的32槽UFS/直接DMA已实机通过，原厂充电设置仍保持enable1/normal095100/EU095100。
本轮99%高SOC尾10次发布电流中位−36mA；这是新记录，不是净充/省电证明。高SOC可能处于
原厂阈值滞回区间，且与旧轮次负载/缓存未匹配，不据此宣称充电故障已消除或仍由某一外设造成。
用户更新Goal后继续优先电源：先复核已有合同、真实电流和高SOC状态，再安排能覆盖阈值
跨越/恢复的有效窗口。选口接口仍无新增已验证证据，旧DC写路/不支持UCSI命令不重试。
持久设置仍受RAM Data限制，不能在持久Data尚未完成时宣布该项验收。

v149把UFS/RAM的非旋转介质属性接入17版，实际ioctl记录三个磁盘单元的isssd均为1，
而旧基线为0。它修正存储分类，并未改UFS单槽轮询。尾10电流仍中位−82mA放电，启动与
输入负载不同，不作省电比较。下一步核早期回程覆盖及UFS等待/队列；不会把Sheng小米
充电器认证/数据角色切换当作Lenovo双口取电解法。

v148已经完成90秒动态调速与恢复实机闭环：191次正常请求准确读回、一次原档位恢复，
SCMI/控制错误为0，最终完整恢复Android。但调速尾10次发布电流中位−191.5mA，恢复后
首10次为−127.5mA，仍均放电；阶段负载不同，不能据此宣称省电或确定增耗。此候选不
提升为省电默认配置。按组织审核继续存储属性/UFS等待与队列优化，减少可能的无谓CPU
开销；不把轮询存在直接当成所有耗电的已证根因。详[v148](../profiles/cpu-governor/README.md)。

v147已完成负载调速的策略/事务控制组件，162场景及原生编译通过；尚未整核或上机，
没有新的功耗/充电实测。首轮将仅使用已读启动档位以内的频率，先接停止恢复与实时准入。
详[调速组件](../drivers/EldenCpuPower/GOVERNOR.md)。不能把组件通过当成净充电问题已解决。

v146为默认亮度仍放电补齐CPU证据：八核负载72条记录、两簇18次频率回读均完整。
NCC0保持表中1996.8MHz，NCC1为最低档1017.6MHz；大多数核负载中位低于10%，CPU1约55%。
窗口含Home/进桌面及抓帧，不能推断特定线程、纯空闲或CPU实际耗电。后续应评估按负载
调速，而非全核满频/盲降频。当前PD/背光恢复正常，默认2048尾10发布样本中位仍−147mA；
不能据此宣布净充电完成或与v145作严格A/B。详[联合采样](../profiles/cpu-power-observation/README.md)。

v145已把PD初始化和正常GUI亮度服务合并验证，复用完整v144内核，仅菜单选择从ebl5
试验切为ebl6服务。9V/暂停恢复、系统亮度2048读回、一次软件Home进入桌面、原亮度
及Android恢复均通过。默认码2048下最后10个合格发布样本中位仍为−177.5mA放电，
所以低码798下的净充电不能直接代表默认亮度。手动滑块、常用亮度净充电及长时/全周期
仍待验；画面有原有占位组件。详[pd-gui](../profiles/pd-gui/README.md)。

## v144：当前双连接条件下出现短窗口净充电

已把原有PD启动/20秒暂停/恢复流程接回当前组合，保留SDP-only2和500mA限制，没有
启用DC直写。原GPIO脉冲101011µs后恢复，9V条件及500mA新读回确认通过；只读状态
经链路代次/3秒有效期检查后，背光试验才开始。失去确认会恢复亮度并结束试验。

原亮度1597、调暗798、恢复1597的三段各45秒，排除前六周期后各9份完整样本。
归一电池电流中位为0/+190/0mA；调暗段九组聚合/双电池及原生发布器都报告净充电。
“减半”是原始码1597→798，不等于滑块50%。零电流不证明无限续航，9V/3A合同也不
证明实际输入27W；峰值快充、长时稳定和完整保护周期仍未验收。

1281918B/drop26，无重连/断点；PD和背光正常停止、同步回程、全SHA恢复Android及原
充电设置一致。状态3出现在试验完成后的停止撤回，控制器仍phase6/error0。详
[pd-power-trial](../profiles/pd-power-trial/README.md)。本次为后端试验，普通GUI候选仍v142。

v143低亮度对照已完成：排除切换后的六个采样轮次后，原亮度/减半/恢复分别剩10/9/10个
完整样本，归一化电池电流中位为−480.5/−212/−368.5mA，全部仍是放电。亮度恢复和
完成触发的同步回程、全SHA恢复Android均通过。原亮度两段存在负载漂移，不把差值
冒称精确背光功耗；短边合同为5V/3A，也不等于实际取15W。详[功耗试验](../profiles/backlight-power-trial/README.md)。

后续需核对已验PD启动流程与当前配置：当前未选elden-pd-bootstrap，thermal模式为2，
已有启动器要求模式3；USB-ICL2已在客户端内部规范化为1且保留SDP-only检查，不应改回
旧ICL1。先复核条件和恢复/时序整合，再决定是否合入，不能只补开关就宣称双口充电解决。

v142已重新启用当前候选遗漏的原生背光服务，这是降低屏幕耗电的控制前提。复用已验
驱动，仅加短参数别名以适配1024字节启动缓冲；系统亮度请求2048、芯片回读及退出恢复
原值1597均通过，随后同步回程/全SHA恢复Android。没有提高USB预算或改变充电仲裁。
手动滑块、低亮度稳态净充电和完整保护周期尚未验证，不能把背光接通当双口充电完成。
详[backlight-service](../profiles/backlight-service/README.md)。

v141做了一次[只读地址翻译检查](../profiles/spmi-translation-survey/README.md)：已正常工作的
SDAM/ADC和历史出错的DC页面，读写AT均成功，DC准确解析到0x0c7c1010，PAR属性一致。
没有访问DC FIFO，不能把翻译成功当总线写权限。旧异常仍未精确定因；目前没有依据靠
改地址、步长或页权限修复它，也不重试旧写候选。Android的第二个SID7是GLINK调试代理，
不是另一条可尝试的物理写总线。同步回程、全SHA恢复Android和原充电设置一致已验证。

主机无人值守确认已补强：旧ChargeSequence会接受不可用状态下保留的历史模式/代次、
倒退代次和超过uint32的值，并误报原厂恢复。三种情况在实际旧类中复现。新逻辑要求
控制可用、有效递增代次和准确模式，观察期失效则重计；仍保留45秒预算和一次原厂恢复。
首次确认还必须在45秒前到达，迟到状态不能补成成功；原类迟到90秒仍成功的问题也已复现。
12项新测试及10项相邻日志/控制测试通过。v139/v140每个已应用代次的首份匹配实录状态
均可用；这是旧记录检查，不是新实机复测。v140正常观察参数仍240秒，不延长回程保护。

## 自动窗口模型更正（不改变 v140 驱动）

v140之后继续核对setter、固件日志字符串和分支，发现先前契约模型把普通/EU标签对应反了。
准确顺序是手动旁路→内部旁路窗口→普通property29→EU property30。普通窗口使用配置的
下限；EU分支才在recharge_setting>0时改用 `floor(上限×续充比例/100)`。
原厂SOC比较先截断到整数百分比，不能按状态栏四舍五入后的百分比判定边界。
本机Android只读续充比例为95，普通/EU窗口均095100；本轮没有写入这些参数。

修正后的模型18场景、原146检查及59处固件指令/表/标签核对通过。v140两份实际编译源
仍逐字相同，真实高SOC旁路退出记录也不受模型标签影响；没有重编新镜像或重复上机。
旧错误模型保留在历史提交/归档，当前[审查证据](evidence/charge-window-model-review.json)
明确更正范围。不要据旧模型修改property31，也不要把新的模型测试当成完整实机周期。

## v140：旁路退出与自动窗口交接

原厂 property28=0 除了停止充电，还置位独立手动旁路标志。v139从旁路切到保护模式时，
若电量高于上限，会把当前停充误认为自动窗口已生效而不清标志；在窗口尚未评估时，
旧主机策略也可能发送28=0，把临时阈值停充变成持续手动停充。实际旧策略配合固定原厂
接口模型复现了两种路径。v140只让明确旁路发送28=0，退出已应用旁路则发送28=1清标志；
其他自动窗口交给原厂阈值、窗口优先级和滞回，不再由主机取两个窗口最小值来强制开关。

27处原固件指令/跳表检查、旧7/新11场景和原146项ASan/UBSan检查通过。整核重链保留
原Apple30、入口、所有core对象和既有运行资产；两PMIC对象重编。一次100%电量实机
旁路→80%→旁路→40–60%→原厂完成代次1..5，两次释放旁路均有实际请求/成功应答，
上限停充仍由固件保持；原厂窗口95100及enabled1恢复。同步回fastboot、全SHA恢复Android，
刷前后充电开关与两窗口一致并熄屏。低SOC续充/完整保护周期仍只在模型验证，不当实机验收。
源码、完整命令与日志边界见[charge-window-handoff](../profiles/charge-window-handoff/README.md)。

## 当前实现与验收边界

| 项目 | 已有证据 | 尚需完成 |
| --- | --- | --- |
| ADSP/GLINK/UCSI | 原厂固件、通知 DA65、合同查询和输入暂停恢复已实测 | 所有源切换、插拔与失败回退 |
| 短边单独 PD | 用户两轮电流表约 14.87W / 15.65W | 较低 SOC 下的持续电池净充电与兼容性 |
| 长边 PC + 短边 PD | PC 接回后短边接近 0W；原厂报告与限流票选择已追踪 | 保留数据连接且由短边 PD 供电的本机安全路径 |
| 暂停充电（命令名 bypass）/ 80% / 40–60% | 原厂属性 28/29 的五阶段请求、回读和恢复已实测；80%模式使用76–80%滞回 | 真实系统供电旁路、持续 UI 负载、完整阈值循环、持久设置 |
| 电池显示 | 双 FG 准入及真实电量/温度/有符号电流已发布；已合入后续 GUI/蓝牙构建 | 异常恢复、插拔和完整保护周期的综合验收 |
| 充电设置确认 | v139 修正过期快照确认、ACK 后无限等待和失效时仍报可用 | 故障分支为主机注入证据，不能替代所有实机失败场景 |

合同电压、online、充电许可、外部输入功率和电池净电流是不同的证据。
尤其不能以满电附近电流小或状态栏图标判断双口快充是否完成。

## v139 验证层修复

此前实际调用方在完整轮次提交后直接确认设置，即使该轮耗时已经达到10秒而过期。
ACK 后的 WaitWindow / WaitEnable 也没有验证超时；公开的可用标记未反映遥测是否仍合格。
现在只接收同一策略轮次、未隔离、完整且小于10秒的快照。未完成的验证由工作线程
给予30秒预算，遥测被隔离则直接失败；没有重新发送 SET，也不会伪造恢复成功。
控制可用标记遵从既有的新鲜度、电量、健康、温度和 online 条件。

主机测试执行真实策略与原/新调用方片段，复现旧问题并通过修复，原146项模式回归保持。
只重编 ChargePolicy 和 PmicClient 两个对象；原电流预算、窗口值、GPIO/FET/OTG和固件保护不变。

实机只做一轮旁路→原厂：cycle17确认旁路 enabled0，cycle24确认原厂 enabled1，
原窗口/EU窗口均95100，应用代次0→1→2，序列无错误。同步回fastboot及完整stock恢复后，
Android的充电开关1、保护设置095100和EU设置095100与刷前一致，已启动完成并熄屏。
故障分支没有在平板上人为触发；详[本轮证据](evidence/charge-verification.json)。

实际构建源是 `profiles/v91/sources/power/PmicClient.cpp`（6c7fbcb…），已经排除了旧直接 DC
写入试验。较早的 `drivers/EldenPmicGlink/PmicClient.cpp` 工作稿包含该历史代码；新变换
严格绑定实际构建源，并检查不会重新引入。见[验证配置](../profiles/charge-verification/README.md)。

## 双口协议与控制范围

原厂 USB-online 是两个输入按优先级汇总的报告：输入0离线时输入1也可更新它。
因此不能把它当作“仅长边在线”，也不能凭字段名称改成 USB || WLS。
WLS GET包装层还可能把底层读取错误记录后返回0，成功应答本身不证明真实测量。
[字段证据](evidence/oem-power-report-map.json)由原固件和反汇编SHA绑定。

原厂 USB SET property5 进入共享投票器，不提供独立短口选择；改变 battery_id 也不选口。
原代码只有旧类型SDP→新类型非SDP的边沿才撤销 i_sdp/USB_ICL 票。双口同时在线时
USB侧可继续是SDP并保留500mA票，即使短口已有PD合同。此处是报告/投票证据，
不能独自当作FET电气路径已完全解释。

保持本机USB2许可的500mA预算；reported current_max900不等于已获得SuperSpeed资格。
不重试已失败的 GLINK WRITE/AP FIFO 路线，不用整个votable override绕过聚合保护。
最新QcomDwc3的MiPPS数据角色请求属于另一平台的兼容充电器认证，不是Y700双口仲裁证据。
本机板级来源继续按ArmadaOS四代README→固定SM8750源码链，不能混用TB321FU/SM8650。

## 电源前置检查与下一步

11月15日[双口接口核对](DUAL-INPUT-CONTRACT.md)排除了三个误用方向：旧
“selected-input-setter”只调整当前输入限流；原厂 UCSI 分发表不接受0x1c；
内部独立 suspend 的已查调用属于升压控制，不能直接当作选口接口。通用 Lenovo HAL
虽引用 bypass_setting，本机 Android 无该节点。现有 bypass 只验到暂停充电，
不等于真实供电旁路已完成。12处固定指令检查通过，未生成候选或执行新的控制写入。

SPMI共享事务锁已实测，v111的54次双口ADC及后续温控/WCN工作通过。
v137另有WCN供电准备stage1/-19拒绝，具体原因未定位；v138在同样的检查下通过。
新增错误日志只打印之前读到的准入快照，不增加寄存器操作；一次通过不能证明瞬态已消除。

后续优先找到原厂可支持的双口输入控制路径，并在有意义的SOC/接线条件下验证净充电、
模式完整周期和恢复。保持现有反灌、温控、过压保护。若需人工改变接线，先准备好一次
可判定的对照；不靠反复同像启动或更高的SDP电流替代证据。

## 复现与历史

新代码及完整构建入口位于[charge-verification](../profiles/charge-verification/README.md)。
原始单/双口对照在工作台 `archive/research-notes/HANDOVER-PD-DISCONNECT-20261111.md`，
原厂投票与入口分析在 `lab/records/charge-control-route-20261111/`。
旧版状态文档已[原样归档](archive/charging-status-before-v139-20261115.md)，其中早期
“v96未刷/尚未合并”及离线限制只代表当时状态，不再作为当前状态。
