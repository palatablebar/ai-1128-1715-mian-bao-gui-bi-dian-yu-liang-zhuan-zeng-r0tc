# 面包柜闭店余量转赠

连锁烘焙门店站长用这套服务处理待决单据。根据余货预测安排转赠取货，保留食品交接可追溯。模型采用核岭回归，预估「闭店可转赠件数」，派工阶段执行「步行街柜只在固定时段交接且保留下班自提量」。标签或批次未核对留置复核，原单号与版本保留在台账中。

## 从样例单据走一遍

```sh
docker compose up -d --build --wait
docker compose exec -T app python -m breadshare.cli plan --summary
docker compose exec -T app pytest -q
```

打开 [业务工作台](http://127.0.0.1:19754/)。选一张待办单据看读数、模型依据和去向，修改额度后重算，核对签发结果和 CSV。已签版本可进复核：作废当时的货量读数会剔除对应修订并在同一冻结窗重训，回执照原台账结清，未交接柜按复核证据去留，撤回的交接位不另派。

## 接口

| 路径 | 结果 |
| --- | --- |
| `GET /healthz` | 进程状态、可见单据和登记版本 |
| `GET /api/inbox` | 来源摘要、冲突隔离行和迟到排除统计 |
| `POST /api/inbox/check` | 校验外部 CSV 文本，返回可接受和隔离数量 |
| `GET /api/plan?budget=0` | 零额度演练，留置保留，合规单转候补 |
| `GET /api/tickets/{key}` | 业务读数、点时版本、模型估值和退回原因 |
| `GET /api/model/backcheck` | 留出窗与历史中位数或正例率基线对照 |
| `GET /api/plan.csv` | 导出全量去向 |
| `POST /api/releases` | 提交 `budget`、`document`、`expected_version`、`operator` 签发 |
| `GET /api/releases/{version}` | 固定版本的完整计划 |
| `POST /api/rechecks` | 按已签版本复核；提交作废读数与交接回执，逐柜裁决 |
| `GET /api/rechecks/{recheck_id}` | 复核证据、重训回验与撤回/结清结果 |

[数据与模型约定](docs/SPEC.md) · [模块与边界](docs/DEPTH.md) · [运行和签发](docs/OPERATIONS.md) · [样例数据](sample_data/README.md)。
