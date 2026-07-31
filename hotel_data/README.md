# 成功酒店模拟 PMS 数据

本目录只保存虚构、可重复使用的 PMS 业务数据，不保存真实住客资料。

数据之间保持以下关系：

- `rooms.json` 中的房型必须存在于 `room_types.json`。
- `reservations.json` 中的住客、房型和房间必须存在。
- `stays.json` 只能引用已入住的预订。
- `folios.json` 只能引用有效入住记录，余额由交易金额汇总得到。
- `rates.json` 保存经理已发布的逐日房型价；同一入住日、同一房型只保留一个有效价。
- 停用房不参与可售库存计算。

应用通过统一 `PmsAdapter` 访问这些数据，Agent 不直接读取 JSON。将来连接真实
PMS 时，切换为 HTTP 适配器即可，不需要修改 Agent 或业务流程。
