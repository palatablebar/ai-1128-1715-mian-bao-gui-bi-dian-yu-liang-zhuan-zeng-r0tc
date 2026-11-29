# 模拟业务单据

`shelf_tags.csv` 保存面包柜闭店余量转赠的历史和当前单。`closeout_clock_receipts.csv` 保存历史回执，当前单刻意没有真值。

样例含重复传输、同修订冲突、空读数、未来补录、迟到回执和新分类。`phase` 确定分区，`locked` 和 `clearance` 是受理状态。退回原因可由 `/api/inbox` 或 `inbox` 命令复查。
