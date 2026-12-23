# 四份外包交付验收记录

审查范围为 sub 中四个 ZIP。每包包含 radar 模块、tests 测试、docs 报告。解包到 build/sub-review，使用仓库 V1。Python 3.14 运行 unittest discover，68 项通过。未改主程序或安装固件。

## 协议回放

沿用 radar.replay.attack_demo 的 90 秒场景。把第 55 秒动作改为 drop，实际经过分片丢失与 Edge 解码。无缺帧时 V1 第 63 秒确认，缺帧时漏报。两种情况下 V2 都在第 62 秒提示、第 63 秒确认。只有一个 peer 时集团模块均给 uncertain，画像无变化。

## 模拟联跑

每场景 generate(dict(scenario=场景名,peers=4,seconds=120),seed)，seed 取 0 到 9。每场重建三个检测器，逐秒传入 observation。只统计 V2 正式事件，命中要求源属于 attack_ids 且时间在标注区间内。按输出条数统计，未做事件去重。集团模块单独计数，response 可多次追加。画像只做接口冒烟检查。

|场景|V2 标注内|V2 其他|集团模块输出|
|---|---:|---:|---|
|steady|0|0|无|
|solo|10|0|10 solo|
|joint|20|0|10 joint|
|group|0|31|10 group|
|climb|0|1|4 group、6 joint、10 response|
|corner|0|0|3 solo、5 joint、2 group、16 response|
|coast|0|0|9 group、1 joint、4 response|
|rotation|0|43|29 solo、40 response|
|sprint|0|40|10 group|
|response|10|30|10 solo、28 response|

模拟器将集体冲刺和轮换视作非进攻，跟进只标先发者为目标。其他输出可能是真实功率突增，不能直接解释为误报率。建议保留个人候选和集团证据，另测合并策略对抢先提醒、跟进抑制和轮换混淆的影响。两分钟不足以验证长期画像。无户外准确率结论。
