# 一板多码表通信方案研究

归档基线为 [M9.4 板端](m94.md)、[M9.7 Edge 840](m97.md) 和 [BLE v5 接口](m9-interface.md)。本次只核对了源码、SDK 和接口文档。**现行版本继续使用单连接 BLE。广播保留为待办，未选型、未排期。** [数据包压缩](#compression)可在现有连接上独立研究。

## 现状与证据

最早入库的 [PRD 第 4 节](../Attack-Radar-PRD.md) 已指定自定义 BLE GATT，未找到当时比较并排除 ANT 的记录。现在板子统一计算 Top 6 和集团 AVG，码表各自识别本人，多台码表可以消费同一份快照。

- 板端为 nRF52840，使用 nRF Connect SDK v3.2.4。M94 构建的 `build/m5-m94/m5/zephyr/.config` 中，ANT 分配 15 个通道，BLE 最大连接数和外设角色数均为 1，已启用传统广播。当前任一时刻只能连一台码表。
- [通道初始化](../firmware/m5/src/main.c)用 CH0 持续搜索、CH1–14 跟踪功率计。所用 [ANT SDK](https://github.com/ant-nrfconnect/sdk-ant) 的 `include/ant_parameters.h` 在版本 `08cecef4` 定义 `MAX_ANT_CHANNELS=15`。这是本版协议栈的上限。
- 满榜每 500 ms 一帧，每帧 8 条 20 B 通知，单台每秒 320 B 应用载荷。M9.7 的 USB 实测只覆盖单台空榜，板端每秒提交两帧。尚无 14 路同时工作时的多码表收齐率、延迟或功耗数据。

## 三种方案

| 方案 | 保留 14 路跟踪和持续扫描 | 增加接收者的影响 | 主要限制 |
|---|---|---|---|
| BLE 多连接 | 不额外占用 ANT 通道 | 每台增加一条连接和一份传输 | 调度、缓冲和独立断线恢复 |
| 自定义 ANT 广播 | 当前通道分配下无法同时保留 | 同一广播可供多台接收 | 需腾出一个通道，常规每包 8 B |
| BLE 无连接广播 | 不额外占用 ANT 通道 | 发送次数可与接收人数无关 | Edge 连续扫描的有效回调频率未知 |

三种方案都共享板端射频时间。14 路功率计按 8182 个时钟周期计算，每秒合计约 56 次跟踪接收机会，另有搜索。通知数、广播事件数和接收机会的时长不同，不能相加推算无线占用率。

### BLE 多连接

Nordic SDK 的 `nrf/subsys/bluetooth/controller/Kconfig` 支持多个外设连接。[Zephyr GATT](https://docs.zephyrproject.org/latest/doxygen/html/group__bt__gatt__server.html) 可向多个订阅者通知。当前[连接回调](../firmware/m5/src/radio.inc)和[发送队列](../firmware/m5/src/send_v5.inc)共用连接及订阅状态，一台断开会清理发送状态。还需处理连接后继续广播、逐台订阅、慢连接隔离和重连。四台满榜合计 64 条通知/秒、1,280 B/秒，未含链路开销。四台只是假设负载。

### 自定义 ANT 广播

Edge 840 数据字段可通过 [Toybox.Ant](https://developer.garmin.com/connect-iq/api-docs/Toybox/Ant.html) 和 [GenericChannel](https://developer.garmin.com/connect-iq/api-docs/Toybox/Ant/GenericChannel.html) 接收。自定义链路须遵守 [ANT 网络和频率规则](https://developer.garmin.com/ant-program/licensing/)，不能沿用 ANT+ 专用网络密钥和 2457 MHz。

- 固定分配可保留 13 路跟踪、1 路搜索、1 路发送。也可研究满员时把搜索通道改为第 14 路跟踪，空位出现后恢复搜索，代价是满员期间无法持续发现候补。
- [常规广播每包 8 B](https://thisisant.developer.garmin.com/assets/assets/resources/Deprecated_D00000652_ANT_Message_Protocol_and_Usage_Rev_5.1_1.pdf#page=106)。直接搬运现有字节流至少需要 40 包/秒。若能把每名骑手压到一包、头和 AVG 各一包，则主数据降至 16 包/秒，另需身份映射和冗余。可配置消息周期不代表码表能持续收齐。

### BLE 无连接广播

Edge 840 支持 [BLE 扫描](https://developer.garmin.com/connect-iq/api-docs/Toybox/BluetoothLowEnergy.html)、[扫描回调](https://developer.garmin.com/connect-iq/api-docs/Toybox/BluetoothLowEnergy/BleDelegate.html)和[原始广播内容读取](https://developer.garmin.com/connect-iq/api-docs/Toybox/BluetoothLowEnergy/ScanResult.html)。现有程序仅用扫描发现板子。未找到逐包回调保证或可控扫描窗口，也未确认应用可用扩展广播及周期同步。

按[传统广播 31 B 上限](https://www.bluetooth.com/bluetooth-le-primer/)估算，须扣除广播结构、板号、会话及序号。若每包能放两名 8 B 骑手，满榜可尝试三个双人包加一个汇总包，即每秒 8 个不同业务包，尚未计入映射和重复发送。需要实测同一设备变更内容时是否合并回调、持续扫描耗电和其他传感器受影响程度。

### 判断广播是否可用

若未来启动评估，可先发送递增序号，比较各码表实际收到的不同序号、重复数、最长缺口和延迟。通过后再叠加满榜和 14 路采集，与单连接基线比较。若单包独立成功率假设为 95%，每包只发一次，八包收齐概率约 66%，四包约 81%。实际干扰可能导致连续丢包。若改为分组更新，需保证会话、身份和排名一致，避免旧数据挂到新骑手名下。

<a id="compression"></a>

## 独立研究：现有 BLE 连接的数据包压缩

目标是减少实际通知数、发送等待与无线负担，同时保留本人匹配、显示精度和异常恢复。可直接使用现有单板单码表和 [M9.0 样例](../tests/fixtures/m90.json)比较，不依赖广播。

| 满榜估算 | 业务字节/帧 | 通知数/帧 | 应用载荷/秒 |
|---|---:|---:|---:|
| v5 现状，每片 6 B 头 | 112 | 8 | 320 B |
| 仅去掉 AVG 的 8 B 保留位，仍用 6 B 头 | 104 | 8 | 320 B |
| 试算去掉保留位，改为连续装填、每片 4 B 头 | 104 | 7 | 280 B |

表中假设每条通知仍固定 20 B、每秒两帧。第三行只说明跨过分片边界的收益，尚未解决短头如何携带会话、序号、片号和总片数。按现有 15 ms 提交间隔，少一片可将理想首末提交跨度从 105 ms 降到 90 ms，实际显示收益还取决于 Edge 绘制时机。

另一思路是把低频身份映射和高频读数分开。8 B 骑手草案可分配短编号 8 位、瞬时和均功率各 12 位、踏频 8 位、行为与标志共 8 位、序号 8 位、排名及类型 8 位。连接模式可进一步评估共享帧序号和按位置表示排名。需明确短编号复用、功率越界、缺失值、首次接入、映射丢失和换人时的处理。映射流量计入总成本。

比较空榜、双人、满榜和频繁换人的结果。核对解码后与 v5 的本人、AVG、排名及事件一致，再比较通知数、端到端延迟、CPU、内存和功耗。任何线格式变更需另行版本协商，现行 v5 保持不变。
