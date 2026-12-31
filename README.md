# Attack Radar

[Garmin Edge 840 手动安装与更新指南](docs/garmin-install.md) · 将 Attack Radar 数据字段复制到码表

[Edge 触屏骑行界面设计](docs/edge-ui.md) · 机型分组、骑手行数与 60 秒功率图

[UI1 独立演示与安装说明](docs/ui1.md) · 16 页自动轮播，每页 5 秒，无需接收板

[12 种骑行行为图标与配字设计说明](docs/edge-behavior-icons.html) · 下载 HTML 后用浏览器打开，可单独转发

**M9.7 · Edge 840 基础联调通过，下一步验证真实功率计**

[M9.7 实机记录](docs/m97.md) · [M9.8 测试计划](docs/m98.md) · [开发记录](docs/progress.md)

团骑功率采集与 Garmin Edge 840 数据字段。nRF52840 负责接收功率源并通过 BLE 发送快照，Edge 关联本人的活动数据。Python 工具可在没有硬件时运行合成骑行和协议回放。

| 部分 | 当前进度 |
|---|---|
| 采集与协议 | [M9.4 固件](docs/m94.md) 支持 14 路动态发现、12 种行为识别、混合排名和集团 AVG，每 500 ms 通过 BLE v5 发送 Top 6 和 AVG。 |
| Edge 840 | [M9.6 实时 UI1](docs/m96.md) 显示本人、集团 AVG 和四名对手。M9.7 增加联调读数，实机断电后重新供电约 2 秒恢复显示。 |
| 离线分析 | V1 对照、V2 预警与确认、集团识别、骑手画像和十类合成场景已接入联合回放。 |
| 待验证 | 真实功率计与本人匹配、满榜传输、端到端延迟、长时稳定性及户外行为识别效果。 |

已接入 [Confirmation 离线娱乐提醒](docs/confirmation.md)，包含轮换识别、统一决策、评测和挑战场景。原有 [联合测试记录](docs/sub-review.md) 仅描述早期版本。下一步优先验证硬件采集与实际骑行体验，比赛精度留待后续迭代。

## 快速体验

在项目根目录使用 Python 3.10+ 标准库运行。

```powershell
python -m unittest discover
python -m radar.pipeline --attack-demo
python -m radar.pipeline --attack-demo --alerts
python -m radar.pipeline --scenario rotation --peers 4 --seconds 120 --seed 42
```

在 90 秒协议演示中，2 号源从第 61 秒起由 200 W 升至 400 W。V2 在第 62 秒预警，第 63 秒确认。V1 和 V2 是同一段发力的两份判断。

[M5 硬件与连接](docs/m5.md) · [M4 功率计核验](docs/m4.md) · [工程进度](docs/progress.md)

## M2 · Edge 840 本人数据字段

在已配置 SDK 9.3.1、Edge 840 设备包和本地 .vscode/settings.json 的电脑上，从项目根目录用 PowerShell 分别运行以下命令。DEMO 运行期间 monkeydo 保持连接，可用另一终端编译 LIVE。

```powershell
.\tools\Build-M2.ps1 -Mode Test -Run
.\tools\Build-M2.ps1 -Mode Demo -Run
.\tools\Build-M2.ps1 -Mode Live
```

模拟器选 Simulation → Activity Select → Cycling / Road Cycling，再选 Activity Data → Data Simulation。播放按钮生成传感器输入，Start、Pause、Resume 分别控制活动计时。Data Fields → Layout 选 1 Field。底栏依次是分区来源、回调间隔和累计样本数。下限以外或缺心率时区间显示 --。

真机只使用 `build/m2/Live/AttackRadar.prg`。侧载后将 Attack Radar 添加到骑行配置的单字段全屏页，保留原生数据页用于比对。M2 只读取本人原生活动和用户分区，不连接新板，不写入自定义 FIT 字段。

## M3 · 专用 BLE 台架测试

在 PowerShell 中执行以下命令。板端构建使用 M0 工具链，主机测试用 uv 在隔离环境中运行 Zig C 编译器。先生成 C 测试向量，再由同一脚本驱动 Edge 840 模拟器。

```powershell
.\tools\Build-M3.ps1
.\tools\Test-M3.ps1
.\tools\Build-M2.ps1 -M3 -Mode Live
```

- 固件位于 `build/m3/m3/zephyr/zephyr.uf2`，仅用于项目登记的新板。保留 `Enter-Bootloader.cmd`。通过 `.\tools\Test-M0.ps1 -M3 -Samples 5` 读取 USB 心跳。ble=0 表示协议栈启动成功，sub 表示快照订阅，sent 是整帧通知已提交给蓝牙栈的次数，err 是板端发送失败计数。接收成功率需从客户端测量。
- 码表使用 `build/m3-ciq/Live/RadarM3.prg`。程序名 Attack Radar M3，使用独立应用 ID。Live 指实机编译，页面上方为本人的原生数据，SIM 区始终为模拟数据。使用单字段全屏页。无需在原生传感器菜单中配对板子。
- 每 30 秒按 2、20、0、1 路循环。all / peer / W 分别是可见、排除模拟本人后可见、可见且功率有效的数量。健康空帧为 0 / 0 / 0，失联或过期显示 --。P 行轮播完整快照中的一条记录。RX、gap、err 分别为整帧数、同段缺失序号数、错误输入计数。C 为成功订阅次数。dt 是本人样本与映射时刻之差，res 是到达残差，单位 ms。底栏是页面运行秒数、本人回调间隔和回调时采到的最低剩余内存。
- Windows 独立探针只在 Edge 未连接板子时使用。先读 USB 心跳，把当前 sid 和测量秒数传给 `uv run --no-project --with bleak==1.1.1 python tools/probe_m3.py <sid> 125`。板子只接受一个连接，探针退出后再开始码表测试。
- 真机测试先记录稳定连接时的秒数、RX、gap、err、最低剩余内存及本人采样数，连续运行至少 600 秒后再次记录。以 RX 增量除以实际秒数估计完整帧率。另测三次板子断电，每次至少等 5 秒，确认远端变为未知且本人采样继续。复电后看 sid 变化、C 增加和新快照恢复。重连间隔单独记录。

## 在 Windows 上回放

双击 `Replay-M1.cmd` 看双源摘要。当前电脑有 Python 3.11，M1 只依赖标准库。以下命令在仓库根目录的 PowerShell 中运行，文件名已存在时导出会拒绝覆盖。

```powershell
# 一次运行全部测试，导出四份 JSONL，逐秒复核，并生成离线 HTML
.\tools\Test-M1.ps1

# 选择 0、1、2 或 20 路，输出每一秒
python3.11 -m radar.replay --sources 2 --all
python3.11 -m radar.replay --sources 20 --lang en

# 单独导出并核验，输出只包含模拟数据
New-Item -ItemType Directory -Force build | Out-Null
python3.11 -m radar.replay --sources 2 --jsonl build/pair.jsonl
python3.11 -m radar.replay --read build/pair.jsonl --all
python3.11 -m radar.replay --viewer build/demo.html
```

打开生成的 HTML 可切换模拟规模，点击时间条、拖动滑块或逐秒前进。页面内嵌四组预先解码的合成帧。JSONL 核验则从原始通知和本人输入重新计算结果，遇到不一致报出秒数。每次 Test-M1 在 build 下新建输出目录。没有启用现场日志。

## 观察双源回放

| 秒 | 看什么 |
|---|---|
| 1 | P01 本人、P02 其他。三项计数 2 / 1 / 2 |
| 4–7 | 逆序、通知重发、测量重发，随后 16 位序号和 8 位事件计数回绕 |
| 9–13 | P02 真零瓦，随后无效踏频和信息页。第 13 秒仍可见，但功率已过期 |
| 17、19 | P02 离线再出现，别名保持 |
| 23–33 | P03 暂时代替 P02。两次交接有 3 秒滚动窗口重叠，比较第 25 和 33 秒的可见集合 |
| 35–38 | 连丢三帧末片，空帧场景丢唯一片。第 37 秒过期，第 38 秒恢复并记录序号缺口 |
| 41–43、48–51 | 暂停、恢复、断开、重连。本人流保留，远端空缺不补零 |
| 56、60、64、70 | 扫描停止、排队延迟、本人缺心率、板端新会话 |
| 75、80 | 迟到的旧事件和未确认源被排除在新测量之外 |

“2 路”表示基准在线规模。替换场景额外配置一台已确认设备；20 路仅为模拟负载。回放中模拟两路采样时钟，无真实无线、物理距离、行为判断或预警。

## 代码和文档

- [协议和数据字典](docs/protocol.md) · [阶段记录](docs/progress.md) · [需求](Attack-Radar-PRD.md)
- `radar/board.py` 管理源和历史，`wire.py` 编解码并重组，`edge.py` 处理本人样本、时间和观测帧。
- `radar/replay.py` 驱动模拟，`tests/fixtures/` 保存可复现的事件表和固定字节向量。分析入口只返回空列表，显示标签不参与数据运算。
- M0 工具仅在明确需要实机操作时运行。板卡身份、签名密钥、构建产物和现场记录不纳入仓库。

## Phase 3 · 实验性进攻识别

运行 `uv run python -m radar.replay --attack-demo`。模拟 2 号源从第 61 秒开始由 200 W 升到 400 W，持续 10 秒。第 63 秒应输出唯一一次 attack。加 `--jsonl surge.jsonl` 可写入新文件，再用 `uv run python -m radar.replay --read surge.jsonl --attack` 从原始通知重新计算。普通模拟可加 `--attack`。默认回放和 HTML 保持原行为。

[算法说明](docs/attack_algorithm.md)。仅用于 Python DEMO。缺帧会清空 63 秒历史，短暂中断后有漏报风险。踏频仅补充事件原因。

## 四模块联合回放

运行 `uv run python -m radar.pipeline --scenario rotation --peers 4 --seconds 120 --seed 42 --jsonl rotation.jsonl`。输出文件必须不存在。可替换输入为以下任一选项。

- `--attack-demo` 使用项目内置的 90 秒协议演示。
- `--read trace.jsonl` 重建并校验 radar.replay 导出的 DEMO 原始通知。
- `--observations run1/observations.jsonl` 读取 `uv run python -m radar.ride_sim --scenario solo --out run1` 生成的观测，无原始通知校验。

每秒输出 observation 和 signals。v1 为旧版对照，individual 含预警及确认，group 为集团证据，changes 与 profiles 为称号变化和快照。各通道独立，不能相加作为报警数。原 radar.replay 默认和 --attack 选项仍保持原行为。接口见 [Pipeline.update](radar/pipeline.py)。
