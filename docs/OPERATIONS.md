# 签发和排查

1. `GET /api/inbox` 确认隔离原因，`GET /api/model/backcheck` 检查历史表现。
2. `GET /api/plan` 获取待签发计划。在候补和留置中抽查单据去向，核对 `opening = used + remaining + reserved`。
3. 按预览内容原样提交 `budget` 和 `document`，把读到的登记 `version` 填入 `expected_version`。`operator` 填当班签发人。重新提交同一份计划返回原版本和 `replay=true`，使用旧台账请求签发另一份计划返回 409。
4. `GET /api/releases/版本号` 读取实际落库结果。生成 CSV 可用 `docker compose exec -T app python -m breadshare.cli plan --export /tmp/plan.csv`。导出包含签发范围外的候补和留置行。
5. 复核：`POST /api/rechecks` 提交 `release_version`、作废读数 `voided`（`key`、`revision`、可选 `field`）、交接回执 `handoffs`（`key`、`revision`、`received_at`）与 `operator`。服务按原签发版本逐柜裁决；`GET /api/rechecks/{recheck_id}` 读取完整复核记录，`GET /api/rechecks` 列出历史。同一批重跑返回原 `recheck_id` 且 `replay=true`、`withdrawals.issued=false`。命令行可用 `recheck --release 1 --void KEY:REVISION[:FIELD] --handoff KEY:REVISION:TIME --operator 姓名`，`rechecks` 列出已登记复核。
6. `docker compose down` 停止服务。卷 `register` 保留签发版本与复核记录，本地服务监听环回地址，适合演练和评测。
