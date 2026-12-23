# Confirmation · 娱乐提醒阶段记录

采用 attack-radar-opening-confirmation-1001-1010.zip 根目录已经修复的源码。上一轮 opening-nomination 仅用于重建差异补丁。无需将 relay.patch 再次应用。原压缩包留在本机 sub 目录，含全部评测输入、补丁、对照版本和专项复现实验工具。仓库仅引入运行代码、测试和本记录。

| 任务 | 项目入口 |
|---|---|
| 05 统一决策 | radar/decision.py |
| 06 评测 | radar/evaluate.py |
| 07 轮换证据 | radar/rotation.py |
| 08 挑战场景 | radar/challenge_rides.py |
| 09 数据流审计 | tests/test_stream_audit.py、tests/test_stream_boundaries.py 等 |

同时纳入 attack_v2、edge、group_attack、pipeline、rider_profile 的上游修改。保留原有项目测试。原始回放仍可用于比较个人与集团信号。下列新增入口沿用评测器的逐帧逻辑，在 Pipeline 之后计算轮换证据，再由 DecisionEngine 给出提醒。

~~~powershell
python -m radar.pipeline --attack-demo --alerts
python -m radar.pipeline --scenario rotation --peers 4 --seconds 120 --seed 42 --alerts --jsonl rotation-alerts.jsonl
~~~

控制台只打印统一提醒和总数。JSONL 保留 observation、signals、rotation、alerts。跳过重复或迟到输入时，证据可能为空。提醒总数包括提示、撤销等，不能当作正式进攻数。

## 交付方报告

本轮只做静态接入，未在本地执行代码或测试。数据来自交付包 REPORT.md 与 logs/final_tests.txt，249 项通过是交付环境的记录，未覆盖本地新增的 --alerts 入口。

- 1001–1010 合成回归共 300 场。按发起者匹配，命中 158/211，误报 148，漏报 53。轮换中真实进攻命中 70/75。命中样本首警延迟中位数 1 秒，P95 为 3 秒，正式确认分别为 2 和 5 秒。
- 230–239 首段专项中，四种进攻从 237/240 提高到 239/240。普通首棒误报仍为 4/60。该专项不代表所有场景。无踏频弱发力仍可能漏报。
- 独立种子 460–469 的 300 场合成骑行中命中 165，误报 98，漏报 45。

当前仅用于离线娱乐提醒。没有真实比赛精度结论，未部署到 Edge 或 nRF52840。本阶段暂停阈值优化，后续优先采集实际骑行样本。
