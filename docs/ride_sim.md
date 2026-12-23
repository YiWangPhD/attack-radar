# Attack Radar 团骑模拟器

## 运行与复现

在解压后的根目录执行下列命令。仅需 Python 3.10+ 标准库。无需安装、初始化包或接入硬件。

~~~bash
python -m radar.ride_sim --scenario solo --peers 4 --seconds 300 --seed 42 --out demo
python -m unittest discover -s tests -p "test_ride_sim.py" -v
~~~

输出路径必须尚未存在。程序独占创建目录，再用独占模式创建三个 UTF-8 文件。已存在的空目录也会拒绝，CLI 返回 2。中途若遇到磁盘错误，可能留下部分输出，应换用新路径。模拟数据只用于离线回放，不含 BLE 通知，现有 `--read` 无法据此重建协议。

| 文件 | 用途 |
|---|---|
| `observations.jsonl` | 每个计划秒一行，从 1 连续递增。仅把每行的 `observation` 提供给算法。 |
| `labels.jsonl` | 每个事件一行，起止秒均包含在内。保存所有行为，包括完全漏帧的发力。 |
| `manifest.json` | `format_version=1`、种子、补全默认值和终止秒的配置、实际故障数组。不写路径或时钟时间。 |

### Python 接口

~~~python
import json
from pathlib import Path
from radar.ride_sim import Config, Fault, generate

rows, labels = generate({"scenario": "solo", "peers": 4, "seconds": 300}, 42)
fixture = Config(public=True, peers=1, faults=(Fault("gap", 55),))
gaps, truth = generate(fixture, 42)
manifest = json.loads(Path("demo/manifest.json").read_text(encoding="utf-8"))
assert generate(manifest["config"], manifest["seed"]) == (rows, labels)
json.dumps([rows, labels], allow_nan=False)
~~~

`generate(config, seed)` 接受只读映射或 `Config`，返回两个 `list[dict]`。映射中的 `faults` 可用字典列表，如 `[{"kind":"drop","start_s":62,"end_s":65,"source_id":2}]`。大任务可调用 `write_run(config, seed, out)` 流式写盘。CLI 参数的连字符对应配置字段的下划线。

| 参数 | 默认值和边界 |
|---|---|
| `--scenario` | 默认 `solo`，可选值见下表。 |
| `--peers` | 默认 4，整数 1–20。可见远端的短编号为 2 至 peers + 1。ME 单独放入原生 self。 |
| `--seconds` | 正整数，默认 300。每秒恰好关闭一个桶，边缘时间每次增加 1000 ms。 |
| `--seed` | 默认 42，整数 0 至 4294967295，也用作本次模拟的 session_id。不同运行复用种子时应分开回放。 |
| `--public` | 无噪声 solo，固定 90 秒。可叠加指定故障，默认全部帧健康。 |
| `--seq-start` | 首秒序号，默认 1，允许 0–65535，按 65536 取模。 |
| `--drop-rate` | 每包独立丢失概率，默认 0，允许 0 至 1。 |
| `--fault` | 可重复指定 `种类:起秒[-止秒][:远端编号]`。省略止秒只作用一秒，省略编号作用于全体远端。 |
| `--out` | CLI 必填，新目录名称。 |

## 行为与标签

模拟器先安排事件、参与者和动作，再逐秒生成所有骑手的潜在功率与踏频，最后注入采样误差和链路故障。后两步不回写计划。随机流按种子、用途及骑手拆分，掉线时照常推进各路随机序列。丢包率改变不会推进或重置骑手的发力计划。观测中只放时间、状态、原生 self 和远端测量，不暴露动作、个人参数、意图或标签。

普通模式下，每位骑手有独立的巡航功率 145–240 W、短时能力 410–630 W、惯常踏频 72–95 rpm、疲劳系数 0.08–0.28 和响应延迟 2–6 秒。动作动用一定比例的功率余量，得到目标功率后乘以 `1 − 疲劳系数 × t / (3600 + t)`。全队共享波动和各人波动分别按一阶自回归更新，系数 0.90、0.72，创新项标准差 2.3 W、4 W。踏频另加标准差 1.2 rpm 的扰动。滑行单独设定真实零值。这些是假设的行为参数，标签不依赖滑动均值、涨幅阈值或检测结果。

除 steady 外，首个事件从第 61 秒开始，每 300 秒重复，领骑名单依次轮换。短于 70 秒时首个起点改为 `seconds // 3 + 1`。所有事件在最后一个计划秒截断，未到响应时刻的骑手不列入 responders。下表给出 4 路、300 秒、种子 42 的实际首个标签与设计含义。

| 场景 | 事件秒 | attack_ids | 行为假设 |
|---|---|---|---|
| steady | 1–300 | [] | 全程巡航作为一个负例区间 |
| solo | 61–70 | [2] | 单人动用 73% 功率余量 |
| joint | 61–75 | [2,3] | 两人同步动用 67% 余量 |
| group | 61–84 | [] | 全体同时提速 |
| climb | 61–125 | [] | 全体用 8 秒逐步升功率并降低踏频 |
| corner | 61–76 | [] | 全体先滑行，再按个人延迟出弯加速 |
| coast | 61–78 | [] | 全体停止踩踏，功率和踏频均为有效零 |
| rotation | 61–100 | [] | 轮流领骑，每 5 秒换人 |
| sprint | 61–68 | [] | 本模型选择全体短冲刺，按群体负例计 |
| response | 61–80 | [2] | 2 号先动，3、4、5 号按各自延迟跟进，响应者不算发起人 |

`leaders` 记录远端主动发起人或轮换领骑者，`responders` 仅列 response 中实际跟进的远端，最多 3 人。没有个别发起人的群体动作两列均空。ME 可参加全体动作、轮换和响应。只有一个 peer 时，joint 的另一位发起者和 response 的跟进者由 ME 担任。所有编号数组只列远端，ME 不产生远端来源。

### 十场景批量命令

~~~bash
for name in steady solo joint group climb corner coast rotation sprint response; do
  python -m radar.ride_sim --scenario "$name" --peers 4 --seconds 300 --seed 42 --out "batch/$name"
done
~~~

## 采样和故障

正常情况下，每名远端每秒有两次测量，分别距桶尾 600、100 ms。功率、踏频叠加对称的整数扰动，幅度最多 3 W、1 rpm。最新值可能偏离秒均值。RSSI 只是合成的整数遥测，功率曲线不使用它。公共场景移除全部扰动并固定 RSSI 为 −42。

`sums` 和 `counts` 的次序为 W、rpm、RSSI。对每个通道逐秒以和除以次数，窗口内有效秒等权。次数为 0 代表缺测，即使最新值仍可见也不能用它补样。最新值从未收到时为 null。`ages` 依次为收包、功率、踏频、RSSI 的年龄，单位 100 ms，255 表示从未收到或已饱和。原生 self 独立生成，仅在 aligned 且 running 时可用。

| 故障 | 对观测与记录的影响 |
|---|---|
| zero | 将本秒实际收到的功率样本设为零，计数照常增加，保留骑行动作标签。 |
| missing_cadence | 缺踏频，踏频计数为 0，最近值可继续显示。 |
| stale | 只收到 RSSI，功率和踏频缓存变旧，这两个计数为 0。 |
| duplicate | 第二次通知重复第一条测量，同一测量在桶内只计一次。两包均到时记录丢弃的第 2 包，收包年龄仍更新，ages 为 [1,6,6,6]。若仅后者到达，则接纳该次测量。 |
| drop | 强制丢失两包，来源仍可见，缓存随时间变旧。随机丢包和强制丢包都在 packets 中列出实际丢失的包号。 |
| offline | 该来源从 sources 消失，清除它的缓存，不影响其他来源。 |
| gap | 整帧缺失，保留 confirmed，seq 为 null，sources 为空，seq_gap 为 1。下一有序号的帧补报累计缺口。计划秒已经连续，回放不能再次补秒。 |
| pause | 暂停帧带序号，self.timer_state 为 paused，不提供可用测量。 |
| reconnect | 指定区间为 disconnected，随后首个健康秒记录 link_restored。这里模拟同一会话的链路重连，维持原时间轴和序号进度。 |
| wrap | 通过 seq_start 配置，计划序号由 65535 回到 0 时自动记录。 |

gap、pause、reconnect 作用于整条链路，不能指定远端编号。这些帧的 aligned 为 false，清空接收缓存。重叠时先取 reconnect、pause、gap 中优先级最高的一项，再考虑远端。离线优先于收包，已丢的包不再去重。stale 优先于 zero 和 missing_cadence。清单中 `config.faults` 保留配置窗口，顶层 `faults` 逐秒记录生效故障，含秒、类型和适用的来源或包号。

### 无噪声小样本与故障复现

~~~bash
python -m radar.ride_sim --public --peers 1 --out public
python -m radar.ride_sim --public --fault gap:55 --out gap55
python -m radar.ride_sim --public --peers 1 --seq-start 65534 \
  --fault zero:5:2 --fault missing_cadence:6:2 --fault stale:7:2 \
  --fault duplicate:8:2 --fault drop:9-10:2 --fault offline:11-12:2 \
  --fault pause:20 --fault reconnect:30-31 --fault gap:61-70 --out faults
cmp public/labels.jsonl faults/labels.jsonl
~~~

公共场景第 63 秒完整观测行如下。

~~~json
{"observation":{"aligned":true,"complete":true,"edge_tick_ms":63000,"mode":"demo","scan_ok":true,"self":{"cadence_rpm":82,"edge_ms":63000,"power_w":180,"timer_state":"running"},"self_binding":"confirmed","seq":63,"seq_gap":0,"session_id":42,"sources":[{"ages":[1,1,1,1],"cadence_rpm":96,"counts":[2,2,2],"power_w":400,"role":"peer","source_id":2,"sums":[800,192,-84],"visible":true}],"state":"ok","truncated":false},"second":63}
~~~

对应标签在两份文件中完全相同。

~~~json
{"attack_ids":[2],"end_s":70,"episode_id":1,"kind":"solo","leaders":[2],"responders":[],"session_id":42,"start_s":61}
~~~

第 1–60 秒和第 71–90 秒，2 号均为 200 W、80 rpm。第 61–70 秒为 400 W、96 rpm。因此第 63 秒最近三秒平均 400 W，之前不重叠的 60 秒平均 200 W，增幅 100%。故障版的 61–70 秒没有一条有效观测，标签仍然存在。第 55 秒单独漏帧时，第 54–57 秒序号依次为 54、null、56、57，seq_gap 依次为 0、1、1、0。

## 验证记录与边界

在 Linux x86_64 6.18.64、glibc 2.41、CPython 3.12.16 上运行。未在 Python 3.10、3.11、其他操作系统、真机或户外数据上验证。字节复现只对相同代码、解释器环境、输入配置及种子作保证。

- 执行文首单测，12 项全部通过。覆盖全部场景、端点裁切、输入不变、整数和计数、字段隔离、随机丢包明细、缓存与去重、序号、重连、拒绝覆盖、真值稳定性和长时运行。
- 两次执行文首生成命令，第二次用新目录 again，三个文件分别经 cmp 验证逐字节一致。demo 的 observations.jsonl 的 SHA-256 为 `7c8f6e5e09a44e80e3639166b7066c3c251599fadc2ca52c93472c54c07b1747`。再写 demo 时返回码 2。单测确认换种子后骑手测量改变。
- 实跑十场景循环，每场景 300 行观测与 1 行标签。公共故障示例产生 23 条故障记录，标签与无故障版本逐字节相同。

长时运行命令如下。

~~~bash
python -m radar.ride_sim --scenario solo --peers 20 --seconds 3600 --seed 73 --drop-rate 0.23 --out hour
~~~

本次 CLI 实测耗时 0.679 秒，子进程峰值常驻内存 11,264 KiB，三个文件合计 12,287,583 字节。输出 3,600 行观测、12 行标签。72,000 个远端秒桶中，收到 2、1、0 包的分别为 42,627、25,506、3,867 个。清单记录 29,373 个受影响的桶，共丢失 33,240 包，与计数核算一致。性能数字仅代表这次运行，生成数据未附在 ZIP 中。

设 S 为秒数，P 为远端数，F 为故障窗口数。每秒扫描窗口并按骑手筛选，时间上界为 O(S × P × (1 + F))，常见的固定窗口数下随骑手秒数线性增加。CLI 每源只保留随机状态、缓存和当前桶，额外空间 O(P + F)。`generate` 还保留全部返回列表，占 O(S × P + F) 空间。

可复现的失败案例包括整段发力丢失、旧值看似持续高功率、出弯或集体冲刺像个人进攻，以及重连后缺少历史。标签由预先设定的模拟意图决定，不能从功率推断真实位置、主观意图或跟风关系。这里没有建模真实地形、风阻、原始 BLE 重传协议或跨会话身份。所有结果仅验证合成输入和接口，不能解读为户外识别准确率。
