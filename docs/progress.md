# Attack Radar 开发记录

## 2026-12-22 · M0 环境盘点

已初始化独立本地仓库。只读取 Edge Remote 的文档和构建方式。以下命令使用本机通用 SDK，不调用旧工程的脚本、虚拟环境、配置或固件。

### 已验证

| 项目 | 本机结果 |
|---|---|
| Windows | 26H2，build 26300.10251，x64，PowerShell 7.7.0 |
| 编辑器与版本管理 | VS Code 用户版 1.147.0，Git 2.52.0.windows.1。当前终端未找到 code 命令 |
| 离线回放环境 | uv 0.9.5，已用 CPython 3.11.14 导入 unittest、struct、json。另有 3.14.0 |
| Nordic 启动器 | ~/ant2/nrfutil.exe 9.0.0，工具链位于 C:/ncs/toolchains/fd21892d0f |
| west 工作区 | ~/ant2/ws 内 nrf v3.2.4、zephyr ncs-v3.2.4、ant v2.1.1。维持现有版本，不在共享目录更新或修改 SDK |
| 隔离工具链 | Python 3.12.4，west 1.4.0，CMake 3.21.0，Ninja 1.10.2，Zephyr SDK 0.17.0，arm-zephyr-eabi-gcc 12.2.0 |
| 参考板编译 | ant_bgnd_scan 链接成功，FLASH 102504 B，RAM 26432 B。已核对 ANT、评估密钥模式和 MPSL 均启用 |

从仓库根目录运行以下 PowerShell 命令。使用 SDK 示例指定的 DK 目标，仅供编译检查。输出不适用于待确认的新板，禁止烧录。

```powershell
uv --cache-dir .uv-cache run --offline --no-project --python 3.11 python -c "import sys,unittest,struct,json; print(sys.version)"
$out = Join-Path $PWD 'build\scan'
Push-Location "$HOME\ant2\ws"
try {
    & "$HOME\ant2\nrfutil.exe" sdk-manager toolchain launch --ncs-version v3.2.4 -- west build --sysbuild -b nrf52840dk/nrf52840 -d $out ant/samples/ant_bgnd_scan -- -DCONFIG_ANT_EVALUATION_KEY=y
    if ($LASTEXITCODE -ne 0) { throw "SDK sample build failed" }
} finally { Pop-Location }
```

### 可用线索与未测项

- 本机 ant/samples/ant_bgnd_scan 源码请求 RSSI 和设备 ID。另有 ant/samples/ant_plus/ant_bpwr/bpwr_rx、标准功率页 16 的实现和 ble_ant_app_hrm 共存示例。后两项示例未编译。未运行任何板端示例，尚无逐包归属、dBm 单位、并发容量或 BLE 共存实测。
- 仅核对 SDK 评估模式和[官方许可说明](https://developer.garmin.com/ant-program/licensing/)。未验证个人授权记录，未代为接受协议。旧工程使用的 Pro Micro UF2 目标不自动沿用。新板身份、引导程序、内存布局和烧录方法待核实。
- 当前 PATH 和 JAVA_HOME 未配置 Java。以下运行时均通过 java.exe -version，尚未验证 Monkey C 兼容性。优先试用第一项，仅在当前进程指定路径。
  - C:/Program Files/JetBrains/IntelliJ IDEA 2024.3.1.1/jbr/bin/java.exe，OpenJDK 21.0.5
  - C:/Program Files/Visual Paradigm CE 17.2/jre/bin/java.exe，Temurin 11.0.16.1
- 在常用安装目录、用户 Garmin 目录、VS Code 扩展和命令搜索路径中未找到完整 Connect IQ 环境。按[官方指南](https://developer.garmin.com/connect-iq/connect-iq-basics/getting-started/)补齐 SDK Manager、SDK、模拟器、Edge 840 设备包和 Monkey C 扩展。登录及接受协议由用户完成。签名密钥状态待确认，私钥保存在仓库外。
- M0 尚未验收。下一步用 Edge 840 目标编译并在模拟器运行 Garmin 示例，记录数据字段内存限制和 API 支持。硬件测试独立记录。

### 2026-12-22 · Connect IQ 安装进展

- 已安装 garmin.monkey-c 1.1.3。仅在本地 .vscode/settings.json 为本工作区指定 JetBrains Runtime 21 和仓库外专用开发者密钥。未修改全局 Java 配置。
- 按扩展使用的 RSA 4096、PKCS#8 DER 格式新建签名密钥，已通过本地签名与验签。尚未验证 Garmin 编译签名。
- [Garmin 下载页](https://developer.garmin.com/connect-iq/sdk/)声明下载即接受开发者协议。等待本人确认后继续 SDK Manager、SDK、Edge 840 设备包和模拟器验证。

### 2026-12-22 · Connect IQ 环境验证通过

- 用户完成官方下载。SDK Manager 1.0.17 的 EXE 未附 Windows 数字签名，安装包 SHA-256 与 Garmin 官方同一下载地址返回的文件一致。安装在 %LOCALAPPDATA%\Programs\Garmin\ConnectIQ-SDK-Manager。
- 当前 SDK 和 monkeyc 均为 9.3.1。Edge 840 / 840 Solar 设备包报告 Connect IQ 6.0.0、246 × 322 触摸屏、datafield 上限 131072 字节。设备 API 索引包含 BluetoothLowEnergy、registerProfile、setScanState、pairDevice、getCurrentSport、getHeartRateZones、currentPower 和 currentCadence。索引检查未验证权限和真机行为。
- 官方 SimpleDataField 示例默认目标不含 edge840。脚本仅替换 build/ciq-smoke 副本的目标列表，保留原 SDK。Java 21 编译和开发者密钥签名通过，模拟器已显示 HR, Dist, Timer。未侧载真机。
- 在仓库根目录使用 PowerShell 7 运行下列命令。依赖本机 .vscode/settings.json 中的 monkeyC.javaPath 和 monkeyC.developerKeyPath。模拟器运行期间 monkeydo 会保持连接，关闭示例后返回。

```powershell
.\tools\Test-ConnectIQ.ps1
.\tools\Test-ConnectIQ.ps1 -Simulate
```

新板身份、Bootloader、实际布局和无线实测仍待核实。不要将参考板编译结果用于烧录。

### M0 新板只读核验与离线构建

- Windows 只发现一块 Adafruit nRF UF2，USB 239A:00B3。与旧工程两条历史序列号均不同。已将新板 USB 序列号和回读摘要写入 Git 忽略的 .local/board.local.json。用磁盘实例中的序列号反查分区和卷，未打开串口或写盘。
- INFO_UF2.TXT 报告 nice!nano、nRF52840-nicenano、UF2 0.6.0（2021-06-19）、S140 6.1.1。与旧板报告一致，不能凭此确认 PCB 修订版和引脚。
- CURRENT.UF2 两次读取一致，2752 块，虚拟文件标识 0x239A00B3，回读范围 [0x1000,0xAD000)。[0x26000,0xAD000) 所有载荷字节均为 FF。仅将此范围作为保守应用窗口，不能将设备树声明的 792 KiB 全部视作可写。
- 默认 sysbuild 生成的 UF2 起址为 0x26000，但复位向量为 0xB75，检查脚本已拒绝，原 UF2 改名为 REJECTED.uf2.invalid。禁止使用 build/m0-hello 下任何产物。
- 关闭动态分区后，Hello World 的 UF2 覆盖 [0x26000,0x31800)，初始 SP 0x20002900，复位向量 0x26B75，184 块，载荷与 BIN 一致。只通过离线检查。未验证复位重入、实机启动、USB CDC 输出、ANT+ 或 BLE。

```powershell
$out = Join-Path $PWD 'build\m0-fixed'
Push-Location "$HOME\ant2\ws"
try {
    & "$HOME\ant2\nrfutil.exe" sdk-manager toolchain launch --ncs-version v3.2.4 -- west build --sysbuild -b promicro_nrf52840/nrf52840/uf2 -d $out zephyr/samples/hello_world -- -DSB_CONFIG_PARTITION_MANAGER=n
    if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
} finally { Pop-Location }
& "$HOME\.local\bin\python3.11.exe" -I tools\inspect_uf2.py "$out\hello_world\zephyr\zephyr.uf2"
```

### M0.1 首次上板

- 首次写入前用 USB 序列号、磁盘关联、引导程序版本及初始 CURRENT.UF2 摘要锁定新板。只写入一次 M0.1，UF2 SHA-256 为 3871319a1e15f7e31d16e1c9462c1a17ce4712e1bbc4df9d10d7625aded9e454。Windows Flush 时卷已消失，未重试。
- 同一 USB 序列号以 2FE3:0004 枚举。实机输出 part=52840，芯片 ID 与本地记录一致，VTOR=0x26000。序号 1–20，运行时间从 46844 到 65853 ms，间隔 1000–1001 ms。重新打开串口又收到 21–24。原始日志仅存 .local/。未开启 ANT 和 BLE。
- M0.1 发送回引导命令超时，仍在应用模式。固件只轮询串口，未启用 Zephyr CDC ACM 接收中断。M0.2 改为中断接收、主线程重启，编译检查通过。等手动双复位后核对 M0.1 回读并验证 M0.2。
- 编译用 `./tools/Build-M0.ps1`。M0.2 运行时用 `./tools/Test-M0.ps1 -Samples 20` 检查心跳，另加 `-EnterUF2` 将在心跳验证后请求重启。回引导成功须再检查新板 USB 身份和实际 UF2 卷。

### M0.2 实机通过 · 2026-12-22

- 手动双复位后，按新板序列号定位 UF2 卷，确认 M0.1 全部 46396 字节与原 BIN 一致。单次写入 M0.2，UF2 SHA-256 为 281883d9d78d0d9583befe7258d91e5e0f17a88bbe825db63d1390627ab3cb4f。Windows Flush 时磁盘已断开，未重写。
- 实机 M0.2 输出 part=52840、指定芯片 ID 和 VTOR=0x26000。序号 0–19 连续，9836–28845 ms，间隔 1000–1001 ms。重新打开后收到 20–22 及 AR M0 entering UF2。同序列号 NICENANO 卷重新出现，CURRENT.UF2 两次读取一致，应用区 46492 字节与 M0.2 BIN 完全一致。
- 关闭串口监视器后双击根目录 Enter-Bootloader.cmd。终端可用 `.\Enter-Bootloader.cmd --no-pause`。脚本使用本地绑定，核对 M0.2 的三条心跳并请求重启，验证 USB 磁盘身份和 INFO_UF2.TXT。实测已在 UF2 时再次运行直接返回。脚本不写固件，不调用 Edge Remote。后续固件须保留接收逻辑并同步更新版本检查。
- 板子停在 UF2 模式。尚未验证断电冷启动、ANT+ 或 BLE。

### M1 · 2026-12-22 · 离线验收通过

以 [v1 协议](protocol.md) 为准。CPython 3.11.14 标准库分别模拟板端采集、GATT 通知和 Edge 接收。命令 `.\tools\Test-M1.ps1` 执行 27 项测试，生成 0、1、2、20 路各 100 秒的合成轨迹和单文件 HTML。四份 JSONL 重新解码共 400 个观测帧，逐帧一致。复现入口见 [README](../README.md)。

| 验证对象 | 结果 |
|---|---|
| 固定向量与 20 字节通知 | 空帧和双源双向一致。0、1、2、20 路正常帧分别 1、3、5、41 片。乱序重组、重复去重、冲突拒收、丢片过期、相邻交错、旧会话隔离通过 |
| 采集 | 复合键、本人绑定未知、无许可源过滤、事件回绕、零瓦与零踏频、无效值、RSSI 缺失、分项过期、空桶、截断和历史滚动通过 |
| 合并 | 本人分区边界、最近样本、超容差、时钟回绕与跳变、断开、重启、暂停、序号缺口通过。分析为空且中英文切换不改变观测 |
| 每组 100 秒 | 正常 91、缺帧 2、过期 1、暂停 2、断开 3、扫描停止 1。均为脚本注入的场景，不能作为链路成功率 |
| 浏览器 | 双源第 9 秒零瓦和第 37 秒过期，20 路第 38 秒恢复、41 片、P20 行及单步控制通过 |

M1 没有写入板子、侧载 Edge 或进行真实无线通信。尚未测量 GATT 吞吐、实机内存、RSSI 或硬件并发能力。后续 M2 验证 Edge 本人原生活动数据，M3 再将向量用于真实 C 和 Monkey C 端互操作。

### M2 · Edge 840 模拟器通过，真机待测

SDK 9.3.1，Edge 840 / 840 Solar 6.0.0，Road Cycling。复现命令见 [README](../README.md)。独立 Demo、Test 和 Live 构建均成功。仅使用 UserProfile 权限。每个 compute 回调读取原生信息和当前分区，onUpdate 只做显示。修正了计时事件和下一次状态变化可能重复增加分段号的问题。

- 模拟器无输入时 0.0 km/h，心率、分区、功率、踏频均为 --。播放后观测到 11.3 km/h、112 bpm、197 W、90 rpm。最终 DEMO 显示 13.6 km/h、132 bpm、Z1、200 W、98 rpm，模拟器内存栏约 9.5/124.5 kB。模拟输入播放与活动计时可独立运行。
- 活动切换后 sport 从 1 变为 2，来源显示 Bike。模拟器 Biking 阈值为 [128, 153, 179, 204, 230, 255]，125 bpm 显示 Below，132 bpm 显示 Z1。未改写分区。阈值仅用于测试，正式构建使用设备配置。
- 首次 DEMO 运行的第 10 至 360 次采样跨度 350000 ms，平均 1000 ms。分段内最大间隔 1235 ms，超过 1500 ms 的记录为 0。第 237 次显示 Paused，253 次回到 Riding。暂停中继续读数，切换状态不跨段计算间隔。
- 全屏切双字段显示 Full page，恢复单字段后正常显示。模拟器强制 onHide / onShow 菜单不可用。测试代码显式调用隐藏、采样、恢复与重置，仅证明应用处理逻辑。真实切页后系统是否仍调度 compute 待测。
- [Monkey C 测试](../ciq/tests/RiderTests.mc) 5 组通过，0 失败，0 错误。覆盖分区边界、分区变化、异常阈值与缺心率、单位换算、零与缺失、计时切换、间隔异常、隐藏回调和重置。
- LIVE 产物 12492 字节，SHA-256 为 6762E17D7A4AD8FED1414F0ED61C88F781FEE24551A9037E6C6B8C50E60141BD。尚未侧载。真机核对原生页即时功率、速度、踏频、心率和分区，检查心率缺失、停止与恢复、切页前后采样数和原生活动记录。屏幕语言也待真机确认。

### M2 · Edge 840 LIVE 侧载

通过 Windows MTP 确认唯一的 Edge 840，在 Internal Storage/GARMIN/APPS 新增 AttackRadar.prg 一次。Shell 的 Size 属性显示 0，System.Size 返回 12492 字节。重新从码表读回的 SHA-256 与上述 LIVE 产物一致。未改动已有应用、活动页或传感器配对。待断开 USB 后在骑行活动模式中添加单字段页，验证设备加载及原生数据对照。

### M2 · Edge 840 首次真机画面

用户照片确认单字段全屏页加载成功，显示 AR LIVE、Ready、0.9 km/h、Bike，底栏单次回调间隔约 1 秒。心率与区间为 No HR / --，功率和踏频显示 --。背景电脑上的 DEMO 读数不纳入真机结果。仅凭单张照片无法验证持续采样、速度准确度、传感器连接或分区边界。下一步与原生即时读数对照，并记录翻页前后采样数、暂停和恢复状态。

### M2 · 添加心率传感器后返回页面异常（已修复，真机复测通过）

真机返回时只见 IQ 和圆形三点标记。不能仅凭照片确定是加载、系统调度或应用异常。已保留原 LIVE 二进制及对应 debug.xml。新增 sensorAddedOffPage 测试，模拟无心率、隐藏后获得心率、不同分区、缺失和重新显示，使用 246 × 322 离屏画布实际执行 onUpdate。模拟器六项测试全部通过，未复现真机问题。测试没有模拟系统蓝牙配对或设备固件的页面调度。

Edge 840 固件 31.76 的 CIQ_LOG.BAK 记录两次 Unexpected Type Error。原版符号表将 0x1000036e、0x10000519 对应到 RadarField.mc 的 timerLabel 第 44 行和 onUpdate 第 100 行。新增 renderBeforeCompute 在首次采样前绘制，复现相同异常与调用行。现在 timerState 为空时先显示 --，避免对空值执行 switch。首帧、状态恢复及重置后重绘等 7 项模拟器测试全部通过。修复版 LIVE 已写入并读回校验，SHA256 为 36762BFBB290322B41A5C0CCF0EE83A1F8B20C5BCB55DDDFDF228593D99D95CE。用户确认修复后心率和区间正常显示，切出再返回正常。

### M2 · 计时及分区补测

运行 `.\tools\Build-M2.ps1 -Mode Test -Run`，9 项通过，0 失败，0 错误。测试脚本现在要求模拟器明确给出通过摘要，避免 monkeydo 退出码为 0 时漏报异常。本轮未改 LIVE 程序。

- ridePauseResumeStop 模拟计时事件和对应的活动状态。开始、暂停、恢复、停止各分段一次，暂停前后的时间差不计为采样缺口，重置清空计数。
- zoneSweepAndSignalLoss 使用合成边界 [95,115,135,155,175,195] 逐一检查 1 到 255 bpm，覆盖通用分区标记、心率丢失、分区读取错误、无效数组和恢复。不能据此确认真机的个性化边界。

### M2 · Edge 840 台架复测（核心功能通过，可进入 M3）

以下为用户在修复版 LIVE 上的实测反馈。

- 切到原生页约 30 秒，返回后累计样本从 20 多增至 50 多，估算约 1 Hz。支持切页期间持续采样，无法据此排除个别漏采。
- 暂停后能恢复，静止时恢复后会再次自动暂停。页面正常。
- 原生页与 Attack Radar 心率一致，均为 80 多 bpm，均显示 Below。增加踩踏强度后心率升至 90 多至 100 多 bpm，Attack Radar 显示 Z1。未记录精确切换点。
- 台架踩踏后功率与踏频自动接入，用户确认两项显示正确。此前未接入时均显示 --。

后续实骑补核对原生即时速度、功率及踏频的成对读数，记录分区临界值、心率断开重连及原生活动保存结果。M3 可用本次约 1 Hz 的切页采样频率作为 BLE 接入前的参考。

### M3 · BLE 台架实现和前置验证

- [构建与测试命令](../README.md) 和 [协议说明](protocol.md) 已更新。板端使用 Zephyr GATT，Garmin 使用独立的 Attack Radar M3 数据字段。沿用 M2 原生采集逻辑。M2 的应用 ID、安装文件和传感器配对保持原样。
- M3 固件静态链接 FLASH 143132 B，RAM 73532 B。UF2 起始 0x26000，结束地址不含 0x49000，已对照 BIN、向量表及边界。核对新板 USB 序列号与芯片身份后，从 M0.2 经串口切换 NICENANO 并烧录。M3 复位后连续 4 条心跳正常，ble=0。保留原串口引导命令。
- C 编码器与 M1 空帧、双源向量逐字节一致。600 个合成快照逆序送入 Python 后再编码一致。M1 回归 27 项通过。Edge 840 模拟器 14 项通过，含 C 生成的双源与 41 片样本、乱序重复、冲突、相邻交错、缺片超时、换会话、序号和毫秒回绕、本人缓冲及 UI。测试发现并修复首次收到本人样本误清时钟基准的问题。以上不包含模拟器无线通信。
- RadarM3.prg 20956 B，SHA256 为 3EB45F0B9CAB180157C8C9AEBDA52662DA1799351F1E73E4B5F6FCDF2F62C96F。
- 新板 → Windows 实际 BLE 链路。按服务和名称过滤，读 Status 与 USB 会话核对成功。125 秒内收到一次状态通知、1677 个快照片，提交 124 个完整帧（20 路 34 帧，其余三档各 30 帧），约 0.992 帧/秒。完整帧之间序号缺口 0，解码错误 0。完整帧占 1664 片，另有 13 片未组成整帧，不推断零丢包。结束后 USB 显示 sub=0、sent=124、err=0。电脑断开后再次发现同一会话，8 秒收到 8 个健康空帧，随后断开。

### M3 · Edge 840 首次侧载

已通过 MTP 核对目标 Edge 840，写入独立的 GARMIN/APPS/RadarM3.prg。读回 20956 B，SHA256 与上述构建一致。未覆盖 M2。已在本机保留对应的 PRG 和调试符号。侧载时日志清单仅有之前的 CIQ_LOG.BAK（622 B）。

板子接车灯电源后，Windows 在 6 秒扫描窗口内发现 1 个服务 UUID 与名称 AR-M3 均匹配的广播源，电脑未发起连接。尚待 Edge 实际订阅。首轮观察中间状态是否变为 Demo、C 是否至少为 1、RX 是否持续递增。记录起止画面，连续 10 分钟核对四档、帧率、内存、时钟残差和本人采样。随后单独验证三次板子断电与恢复，电脑重连不计入验收。

### M3 · 首次 Edge 840 无线接收

照片按底栏秒数排序。两张均为 Ready、sid 34552、C1、gap 0、err 0、最低剩余内存 96 KiB。

| 秒 | 本人样本 | 回调 ms | RX | seq | 可见 / 其他 / 功率有效 | 模拟记录 | res ms |
|---|---|---|---|---|---|---|---|
| 152 | 153 | 994 | 148 | 266 | 2 / 1 / 2 | P1 160 W、73 rpm、−41 dBm | 53 |
| 157 | 158 | 1001 | 153 | 271 | 20 / 19 / 20 | P7 189 W、79 rpm、−47 dBm | 637 |

5 秒内新增 5 个完整快照与 5 次本人采样，模拟值符合固件公式。两档分片数相差 36，以每片约 15 ms 估算，相差约 540 ms，与残差增加 584 ms 的量级一致。不能由此测得单向延迟。以 157 秒为起点，待同一会话至少 757 秒时复核长测，之后另测三次断电。

两图 dt 均为空。原代码整帧提交清空 alignment，等待下一次 compute 才匹配。已在 Link 收齐快照时立即匹配最近本人样本，下一次采样可更新匹配。超过 1000 ms 仍留空。新增到帧先于重绘测试，15 项通过。修复版 SHA256 A6AB8C624186CF21B0DB06B3E46B1DBD36EC39BE5DE745C89259474E00DF7A62 已编译，未安装，需真机确认。
模拟器重跑时曾在注册 BLE Profile 处出现 System Error。现将离线测试与实机注册隔离，离线注入分片，15 项复测通过。Live 仍启用 BLE 注册。

### M3 · Edge 840 首次 10 分钟长测（原始侧载版）

同一 sid 34552、C1，最低剩余内存读数均为 96 KiB。157 s → 784 s → 799 s，seq 271 → 898 → 913，RX 153 → 778 → 793，gap 0 → 2 → 2，err 0 → 1 → 1，本人计数 158 → 780 → 795。784 s 的 P16 为 212 W、88 rpm、−56 dBm，符合模拟公式。799 s 为健康空帧 0/0/0。642 秒间收到 640/642 个完整帧，约 0.997 帧/秒，完整率约 99.69%。本人回调增加 637，约 0.992 Hz。不能确定少于标称值的原因，也不能把 err 另算为一帧缺失。

20 路 res 从 637 ms 变至 −4488 ms，空帧时 −5096 ms，dt 均为空。原版相邻增量检查可能漏掉累计偏移，缺少逐帧证据确认诱因。新版 Edge 增加防护和诊断，见协议。16 项离线测试通过，含累计偏移超限后恢复。Live SHA256 EE9C41291B6402148328CADE1D43E8E552AB83D51D72285C1D585C7E3A7BABDF，未侧载。待三次断电复测及新版对齐验证。

### M3 · 三次断电自动重连通过（原始侧载版）

用户确认板子断电复电三次，每次均自动恢复。长测结束至第三次复电，成功订阅计数 C1 → C4，799 s 至 999 s 本人采样 #795 → #995，200 秒新增 200 次。期间 gap 2、err 1 未增加，最低剩余内存显示 96 KiB。gap 只统计会话内跳号，不包含断电时间。

- 949 s，C3，sid 61184，seq 30，RX 893，#945，20/19/20，dt 472 ms，res 451 ms。
- 999 s，C4，sid 657，seq 15，RX 923，#995，2/1/2，dt --，res 51 ms。

两张照片均为恢复后画面，可确认会话切换和新帧接收。本人采样平均约 1 Hz，未逐秒验证。断电时远端计数是否显示未知尚待确认。无需重复三轮重连。下一步只更新 Edge 端，复核累计时间偏移处理。

### M3 · 时间对齐修正版已侧载，等待真机复测

已核对原 Edge 840 的 MTP 身份，向 GARMIN/APPS 写入 RadarM3.prg。读回 21196 字节，SHA256 与 EE9C4129…3A7BABDF 构建完整一致。已保留对应 PRG 和 debug.xml。未修改 nRF 固件及 M2。侧载时仅见原 CIQ_LOG.BAK 622 字节。

运行 tools/Test-M3.ps1，C 与 M1 的固定向量和 600 个合成快照通过，模拟器 17 项通过。新增 longClockRecovery 为测试代码，分别注入每秒 +8 和 −8 ms 的合成偏移，板钟跨度 642 秒，含起始帧共 643 个序号，各跳过两帧。两方向各收齐 641 帧、gap 2、err 0、R 5，超限帧不对齐，下一个完整帧重新定基。测试使用空快照隔离时钟逻辑，不能推断真实时钟偏移原因。
真机检查 dt / res 行末 R 计数。稳定接收后保留起点和至少 600 秒后的同会话画面，核对 RX、gap、err、本人计数、最低剩余内存与 R。若 R 增加，检查后续帧是否恢复匹配。

### M3 · 时间对齐修正版真机复测

两图同为 Ready、sid 657、C1、gap 0、err 0、R0，最低剩余内存均为 95 KiB。101 秒时本人 #102，RX 98，seq 305，0/0/0，dt −324 ms，res 30 ms。642 秒时本人 #644，RX 640，seq 847，2/1/2，dt −324 ms，res 75 ms。P1 为 141 W、73 rpm、−41 dBm，符合模拟源公式。

运行时长 10 分 42 秒，累计收到 640 个完整快照。两图间隔 541 个显示秒，序号、整帧数和本人采样均增加 542，区间整帧接收率 542/542，约 1 Hz。显示秒为整数，时间与计数的 1 秒差不据此判定重复帧。两次匹配均在 ±1000 ms 内。负号表示本人样本早于映射时刻。未触发异常重建，不能由两张照片推断逐帧误差或实机超限恢复。原版已完成 642 秒对照和三次断电重连。本次复测未再观察到数秒残差，支持进入 M4。失联时远端显示未知仍待目视确认。

### M4 · 新板独立接收与 A 初测

已在登记的新板安装 M4。ANT 启动返回 0，背景扫描状态 2，BLE 关闭。当前 UF2 起点 0x26000，末地址不含 0x3f900，Flash 104520 B，RAM 48504 B。板端 C 模拟测试及 27 项 Python 回归通过。操作流程见 [M4](m4.md)。

用户单独唤醒 A 后，10 秒内只有一个候选，按完整身份在本机绑定本人。初版后台扫描收到 0x52 和 0x10，15 秒静态观测只收到 3 包，3 秒窗口多次过期，不能判定为休眠。换成独立跟踪通道后 12 秒收到 18 包，12 帧均为 1/0/1，0 W、0 rpm，帧末 RSSI −82 至 −77 dBm。两份本机秒帧回放通过。以上仅覆盖 A 静态在线，不证明实际滑行、运动功率、双路稳定性或断电恢复。0x52 未解码，保留页类型。原始身份及实测记录只留本机。

### M4 · B 单独转动

排除 A 后只出现一个不同的完整身份，已在本机绑定 B 为 peer。双通道配置下，B 单动记录 12 帧均为 1/1/1，A 零包，B 45 包、6 个新测量，帧末 36–55 rpm、0 W、−73 至 −47 dBm。0x10 解码，0x12、0x13、0x51、0x52 仅记录页类型；随后另见 0x50。重复事件与未支持页未当成新功率。不能据空转 0 W 验证非零功率准确性。新增回放测试后 Python 共 30 项通过。

## M4 暂停交接 · 两套已识别，双在线待验收

按用户要求暂停实机测试。无需再连接或操作设备。M0–M3 已完成进入下一阶段所需的验证，M3 使用模拟源。新板最后刷入的是 M4 独立 ANT 接收固件，USB 输出，BLE 关闭。Edge 840 保留 M3 时间对齐修正版。尚未进入 M5。

核对 .local 中 5 份独立采集，共 92 个秒帧，均已通过 tools/replay_m4.py 的一致性检查。不能将分段记录当作连续 92 秒。A 的两份记录见上文。双绑定后的 B_only、B_stop、transition 分别为 12、8、45 帧，共 65 帧，A 0 包，B 239 包、27 次新测量。B_stop 仍显示 38–48 rpm，文件名不证明实际停转。45 帧中 35 帧为 1/1/1，10 帧为 1/1/0。例 seq 212，B 当秒收到 4 包，末包距帧末 154 ms，最近有效功率和踏频已有 3650 ms，故仍可见但两项均过期。不能把缺失填为零，也不能把该情况判成 B 断电。后续应评估 B 的 0x10 新事件间隔和 0x12 页支持，再决定是否调整新鲜度。

恢复时保留本地 .local/meters.local.json，按 docs/m4.md 核验新板状态，重启后用 Bind 恢复 A 本人、B 其他的配置。优先在双绑定下只动 A、B 静止在线，再同时运动并分别停一套，核对两路数值归属、总数 2/其他 1、非零负载和滑行零瓦。最后明确断电再恢复，核对超时缺失和原别名恢复。以上未完成，不判 M4 通过。

## 2026-12-23 · M5-A 新板共存台架验证

新增 firmware/m5 和 [构建及复现说明](m5.md)。M3、M4 保留。COEX、DEMO、LIVE 独立构建和 UF2 校验通过，只向登记的新板写入 COEX。实装 SHA-256 为 3d560a499d61bed54671979e9cd1ad0f9eeccfed0f9f0e876ac9c30155baf79b，地址 [0x26000,0x50a00)，Flash 174524 B，RAM 62332 B（链接时）。M4 C 核心、8 帧 C 到 Python 跨端向量和 30 项 Python 测试通过。

电脑通过 BLE 分三次订阅同一 USB 确认的板端会话。45 秒、30 秒、15 秒各收到 45、30、15 个完整快照，分别 225、150、75 个分片，零瓦样本 5、3、2 次。各段内部序号缺口、重组错误和字段不符均为 0，板端帧间隔范围 998–1002 ms。第二轮同时抽查 USB 序号 143–147，ANT 搜索状态 2，BLE 已连接并订阅，sent 从 53 增到 57，err 为 0。最后一次测试后累计发送 90 帧。测试分段，不代表连续 90 秒或断电重连。

COEX 只处理两路模拟输入，真实 ANT 包不参与统计。LIVE 绑定工具及 DEMO、LIVE 固件尚未实机验证。未改 Edge，未操作功率计。M4 实测继续暂停。下一步 M5-B 对接 Edge，核验模式、绑定、断连清空及恢复。完整 M5 仍需双功率计对照及 20 分钟测试。

## 2026-12-23 · M5-B Edge 840 接入与侧载

独立应用 Attack Radar M5，保留 M3 和 M2。状态读取及通知支持 DEMO、LIVE，检查板别名和同一会话内模式、范围、容量、能力的一致性。模式切换需新会话。身份冲突、快照不全或扫描失败时不显示可信数量或源详情。连接中断清空远端，三秒无完整帧时过期。新会话重建时钟映射，保留本人采样。见 [复现和实机步骤](m5.md)。

通过 30 项 Python 回归、M4 C 测试、8 帧 M5 C 分片跨端验证、600 帧 M3 合成对照。Edge 840 模拟器 M3 17 项和 M5 21 项通过。修正隐藏模拟器的启动检查，避免依赖可见窗口。M5 实机包 21916 字节，SHA-256 31BF5B90418FC7B836376B05AEC8DD4CD714D5465C457A4566AE520E2D22A6F5。通过 MTP 向唯一 Edge 840 新增 GARMIN/APPS/RadarM5.prg 并读回核对一致，PRG 和调试符号已留在本机。未重刷新板。待真机确认字段启动、自动订阅、断连清空和恢复，暂不接功率计。

侧载后 USB 观测到数次连接、订阅、中断和重新订阅。sid 60531 未变，seq 928 至 956 的 28 秒内，sent 从 123 到 151，err 保持 0，ANT 搜索状态 2，模拟计数 2/1/2。此时电脑仅监听 USB，未运行电脑 BLE 客户端。尚需对照 Edge 屏幕的标题、RX、gap、err 和 C，板端发送计数不能证明码表完整接收，也无法单独确定断开的原因。

### M5-B · Edge 840 首次实机接收确认

按运行时间排序，照片 2（约 40 秒）与照片 1（159 秒）均显示 M5 DEMO / On / Ready、SIM A、2/1/2、sid 60531、C1、gap 0、err 0、R0。seq 964 对应 P2 142 W、74 rpm、−42 dBm，seq 1082 对应 P1 136 W、73 rpm、−41 dBm，均与模拟公式相符。RX 37→155、seq 964→1082、本人 #41→#159，各增加 118。两次 dt 均为 −291 ms，res 约 +82 ms 和 −17 ms。本人无心率、功率和踏频时显示缺失，未混入模拟功率。

随后 USB 核对同一会话 seq 1144–1146，ANT 搜索健康，link/sub 均为 1，sent 339→341，err 0。COEX 短时接收通过。尚待新板单独断电时本人采样与远端清空、重新供电后的自动订阅及新会话对齐。此项不覆盖 LIVE 或真实功率计接收。

### M5-B · Edge 840 单次断电重连通过（COEX）

用户确认退回主页后重新进入字段从 0 秒开始。本轮独立计数，不与上轮 159 秒的读数相减。底部秒数从该字段第一次 compute 起算，C 含首次订阅。

- 77 秒，Scan / Ready，本人 #79，RX 11，C1。远端计数、源详情、sid、seq 和时间映射均已清空，未把失联显示为零人。
- 133 秒，DEMO / On / Ready，本人 #135，RX 48，C2。SIM A 2/1/2，P2 138 W、74 rpm、−42 dBm。sid 57655，seq 40，dt +399 ms，res +90 ms。两图均为 1000 ms、gap 0、err 0、R0。
- 随后 USB 只读核对 sid 57655，seq 172→174，link/sub 均为 1，sent 168→170，err 0，ok 1，counts 2/1/2。

两张照片间隔 56 秒，本人采样增加 56，远端完整帧增加 37。确认断连清空、本人采样继续、自动重新订阅和新会话对齐。照片无法确定清空及重连的精确耗时。本轮未验证 LIVE 或真实功率计。

### M5-C · 全屏源列表，待实机目视确认

Edge 840 单字段页显示模式、连接、计时状态、本人五项指标、All/Peer/W 和按编号升序的源表。Age s 是快照时最近收包年龄，精度 0.1 秒，25.4+ 表示饱和。离线行用黄色。页脚显示已展示行数/快照记录数及 RX、Gap、Err。行数按屏高和字体计算，不影响接收。模拟器 23 项通过，含 20 条记录绘制、过期、零瓦和缺失字段。MTP 读回 RadarM5.prg 22268 字节，SHA-256 02D01659E70694BB5E1925C7910DBCAC79B2756528EDA95C3B312957FBF4FF1F。USB 下 COEX sid 57655 seq 482–484，2/1/2，未订阅，板端 err 1 未增长，重连后复核。未验证 LIVE。
M5-C 首版真机照片确认两行同屏，RX 36 Gap 0 Err 0。按骑行可读性反馈改为最多四行，动态分配行高，优先放大功率和踏频。23 项模拟测试通过，待重新接入 Edge 安装复核。

### M5-C · 双字中文四人演示版，Edge 840 实机显示验收通过

用户确认字体、排版及四组双字昵称效果良好。保留 ME、AVG、四行骑手和底栏。昵称为 52×34 透明字图，24 px 粗体逐字绘制，独立于设备语言。淡蓝表示新鲜，土黄表示离线或收包、有效功率或踏频年龄达到 2 秒。整帧 3 秒过期。照片中吸轮、丧彪、胖子、休闲分别为 134、138、169、161 W，均值 151 W、78 rpm。25 项模拟测试通过。已安装 PRG 24252 字节，SHA-256 354FCFDB046197655DE09CEAE5DF9F5D35B7266AFA019ED221F7CBE6F4B2990D。

DEMO 4/4 为板端两路模拟加 Edge 两路展示补充，AVG 包含四路，未修改原始接收。昵称按会话分配，未实现行为识别。LIVE 不补数据。后续保留底栏供预警，角色图标建议 24×24 透明 PNG。真实功率计实测仍暂停，M5 长时验证待做。本地存档 build/archive/M5C-Chinese.zip。

### Phase 3 · Python 离线集成，2026-12-23

导入外部 Detector、24 项测试与算法说明，另加两项协议回放测试。Python 3.14 下 python -m unittest discover 共 56 项通过。python -m radar.replay --attack-demo 的 90 秒合成流仅第 63 秒触发源 2，JSONL 重建不采信原事件。另在第 55 秒注入 gap 后，同一发力未触发，符合清空历史约定。需用实际丢帧分布评估预热盲区。未更改固件或 Edge，未验证真实骑行。

### 四模块正式接入 Python 离线回放

四包源码、测试和说明已纳入项目。radar.pipeline 支持协议重建、观测文件与模拟场景。新增四项集成测试，Python 3.14 下 unittest discover 共 128 项通过。保留 V1 和默认采集，尚未实施统一决策或硬件部署。当前联合回放接口见 radar/pipeline.py。

### v0.6.0-alpha.1 · Confirmation 第二轮离线娱乐提醒整合

已采用完整修复版，接入 05–09，增加 radar.pipeline --alerts。保留旧版原始信号入口。阶段目标为娱乐体验，比赛精度以后迭代。仅做静态整合，未本地复跑，未部署硬件。详见 [交付记录](confirmation.md)。

### v0.6.0-alpha.2 · M5-C 头像加单字 DEMO

四张 56×43 透明资源按原昵称顺序替换，按位图尺寸居中。模拟器 25 项通过，含四张资源尺寸和独立性。Edge 840 MTP 读回 RadarM5.prg 28044 字节，SHA-256 3CABA7DEB7D7FCB41199FF629AC95334093BE1E025086D51B4F30C749BFCA599。用户已确认 Edge 840 真机显示效果。未改板端或 LIVE 编号。

### M4 实机续测 · 2026-12-23 · T1–T5

板端从 M5 COEX 切回 M4，恢复原双绑定。A 为 3T Strada（本人，4geyi 牙盘功率计），B 为 Specialized Diverge（Favero Assioma 双侧脚踏）。四段独立 USB 日志 dualWake、T2_firstBike、T3_secondBike、T4_dualMotion 已回放。板端 BLE 关闭。

- T1 静止 30 秒均双在线。A 99 包、96 次新测量，B 84 包、无新测量。
- T2 仅踩 3T，骑行台未通电。45 秒中 A 第 21–22 秒不可见，末 19 秒读数 15–54 W、41–71 rpm。B 未出现有效测量。未录到 A 停踩。
- T3 仅转 Diverge，90 秒均双在线，A 全程 0 W / 0 rpm。B 第 19–61 秒有 39 个有效秒帧，0 W、23–80 rpm。第 28、33、34、58 秒仍收包但测量超过 3 秒。第 59 秒最后一次新测量为 80 rpm，第 62 秒起显示缺失。第 39–57 秒连续有效。不将重复值或过期值当作新测量。
- T4 双车运动 120 秒。第 49–119 秒连续双在线。第 51–72 秒中 19 秒双路踏频同时非零，10 秒两路均有新测量。第 65、70、71 秒 B 测量过期，仍可见。第 73 秒 A 归零，B 继续更新至第 93 秒，第 96 秒起过期。第 120 秒仅 B 可见，无法确定 A 失联原因。
- T5_reconnect 回放通过 120 帧。前 19 秒均无包，第 20 秒先收到 A（0 W、0 rpm），第 29 秒收到 B，至结束连续 92 秒双在线。B 第 31 秒先出现非零踏频，A 第 51 秒才出现。确认两路从不可见状态按原身份恢复。实际唤醒原因未知，未覆盖 B 先上线或明确断电。
- T5B_peerFirst 回放通过 60 帧。第 1–20 秒均不可见，21–39 秒仅 B 可见（1/1），40–60 秒 A 加入（2/1）。反向上线身份验证通过。
- 优先 M5 LIVE 实机验证功率与踏频。明确断电恢复、B 非零负载待测，Assioma 兼容性优化留到最后。

### M5 LIVE · 2026-12-23 · Edge 840 双源显示

真机照片确认 LIVE On 2/2。ME 31 W / 94 rpm，AVG 12 W / 62 rpm，P01 24 W / 97 rpm / −75 dBm，P02 0 W / 26 rpm / −73 dBm。LIVE 使用编号，头像仅在 DEMO 绘制。黄色表示离线或数据老化，未接入行为判断。照片仅确认单帧显示，连续性待核验。

### M5-D · Edge 840 动态行为头像

2026-12-23 已写入 Garmin/Apps/RadarM5.prg，刷新后从 Edge 读回 30364 字节，SHA-256 84438875F555CEB0763AA0228960183AF20BADB99D9F9AD7426F308D0C8A7BFE 与 LIVE 构建一致。模拟器未连接，拔线后启动和动态显示待真机验证。

### M5-D 真机确认及 M6 交接 · 2026-12-23

照片确认 ACT、LIVE On 1/1，ME 0 W / 0 rpm，AVG 0 W / 38 rpm，其他行 0 W / 75 rpm / −70 dBm。隐藏本人重复行，零瓦未显示头像，动态头像切换仍待验证。见 [M6 全阶段方案及续测入口](m6.md)。M6.1 仅完成调研和工程检查。

### M6.1 · 2026-12-24 · 独立功率源诊断

Radar M6.1 Power 已通过 Edge 840 编译及模拟器 2 项逻辑测试。通过 MTP 新增 Garmin/Apps/RadarM61.prg，读回 16956 字节，SHA-256 6E21EFB9D7EF67E706595F78E644C2FECE8703D0CA669E24FC6D3FDEC17AD349 与 Live 一致。未覆盖 M5。待拔线验证启动、真实编号、断连清空及与 M5 BLE 共存，见 [真机步骤](m6.md)。

### M6.2 · 双车换车验证进行中

Edge 840 真机照片确认 M6.1 可读 A（3T Strada，14 W / 82 rpm），CLOSED 时 RAW 保留 A 而候选已清空。新增模拟往返及直接换号测试，模拟器 3/3 通过。未改变正式程序。下一步见 [B 与回切实测](m6.md)。M5 BLE 共存尚待独立验证。

M6.2 T1 通过。Diverge 的 Assioma 在 Edge 上显示 TRACKING、3 W / 78 rpm，RAW 和 ID 均匹配本机 B，未沿用 A。待测 B 停踩与断连、回切 A、双在线选择。

M6.2 双在线初测。Assioma 仍连接时唤醒 4geyi，Edge 保持原连接，用户手动连接 4geyi 后可显示。按单车骑行场景跟随 Edge 当前选择，不要求自动抢连。回切 ID 和 B 断连清空尚未核实，可在联调时补测。

### M6.3 · v2 双源映射

独立 Radar M6.3 Map 已写入 Edge，读回 31676 字节，SHA-256 1B345E904641B50CF4BAAC14F5C7CE2D9AAB56EBA049172169A46991E9796A52。M63 UF2 已构建及检查，352256 字节，SHA-256 96f6ede5ca428de4bb5071b2b710498964e2d582785e8e58815875d3b13c61e5。尚未上板或无线联调。见 [联调步骤](m6.md) 和 [协议](protocol.md)。

模拟器 M63 31、M5 26、M3 17 项通过。M1 与 M4 回放 21 项通过。全仓 Python 373 项中两项未通过，test_recorded_digest_identifies_bytes_used_for_scoring 出现 Windows 文件访问错误，test_plateau_rearms_without_repeating 预期 2 次实际 4 次。未改动评分与平台判定代码。

### M6.3 · 板端刷写及订阅

核对 USB 序列号、芯片身份、NICENANO 卷和 M63 镜像摘要后刷写。CURRENT.UF2 两次读取一致，0x26000 起 175952 字节与 zephyr.bin 一致。弹出后仍在引导模式，重发同一镜像启动，未再次进入引导模式。USB 下发 A/B，bound=1，ch=2/2。同一会话连续五条心跳 link=1、sub=1、sent 从 0 到 4、err=0、counts=0/0/0。已确认板端空帧发送，待唤醒功率计验证 Edge MAP P01/P02。

### M6.4 · 修复换车后本人重复显示

三张真机照片确认 MAP P01 → P02 → P02，旧版列表仍排除 P01。Edge v2 现在按当帧唯一匹配的短号过滤，行为头像按源行关联，无头像显示短号。ME 仍用原生读数，AVG 仍在 Edge 对所有板端有效值按列求均值。photoSwitch 覆盖三图、回切及未确认。模拟器 M63 32、M5 26、M3 17 项通过。沿用 RadarM63.prg，修复版 SHA-256 088E59330E638946DED50F3B48C6F89AF8C0E964AC366734B3FA2E02F94A156F。待更新 Edge 并实测，无需重刷板子。

M6.4 修复版已写入 Edge 840 的 Garmin/Apps/RadarM63.prg，MTP 读回本地文件 31820 字节，SHA-256 与上述修复版一致。待拔线启动、板端重新绑定及双车实测。

### M6.5 · 离线管理与本人头像

用户确认 M6.4 换车实测通过。针对 MAP ? 2/2 且 P02 全空的照片增加回归，修复后 MAP ? 1/1，AVG 29 W / 75 rpm。本人行为头像无特征回退 ME。模拟器 M63 34、M5 26、M3 17 项通过。Live RadarM63.prg 32620 字节，SHA-256 6AB2E4D67376474F496A93642F4D925DACD49A3666363A629AB6321D570BC30B。待连接 Edge 安装及实测。

M6.5 已写入 Edge 840 的 Garmin/Apps/RadarM63.prg。刷新 MTP 目录后读回 32620 字节，SHA-256 与上述正式版一致。待拔线验证启动、本人头像及离线行退场。

M6.5.1 · 真机照片 MAP -- 1/1 和 2/2 均重复显示本人。模拟器在下一帧首片到达后复现。修复后已发布帧的读数与映射同步保留及失效，单车 MAP P01 0/0，双车 MAP P01 1/1。M63 模拟器 36 项通过。RadarM63.prg 32636 字节，SHA-256 07E818C5603BFD0B24254BAC929759795A8910CCBDF14B194132495DAC8F2AD3，待安装和真机复测。

M6.5.1 已写入 Edge 840 的 Garmin/Apps/RadarM63.prg。刷新设备目录后读回 32636 字节，SHA-256 与上述正式版一致。待拔线启动并复测单车和双车的本人过滤。

### 收工交接 · M6.5.1 真机复测通过

Edge 840 更新后重新下发 A/B 绑定，板端确认 BLE 已订阅，连续发包且观测期间 err=0。用户复测确认幽灵骑手未再出现。模拟器 M63 36、M5 26、M3 17 项全部通过。此前全仓 Python 回归的两项失败仍待处理，未复跑全套。下一步从 [M6 交接](m6.md) 进入 M7 动态发现。保留固定双源作为回归基线，后续补测 20 分钟稳定性与断电恢复。
