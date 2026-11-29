# 模块与边界

领域 AI/ML / 传统ML。步行街柜只在固定时段交接且保留下班自提量。模型是核岭回归。

## 功能模块

| 模块 | 职责 | 子包 | 核心源码 | 独立验证 |
| --- | --- | --- | --- | --- |
| M1 | 单据接收与隔离 | shelf_tags | `src/breadshare/shelf_tags/service.py` `src/breadshare/shelf_tags/contracts.py` | `tests/test_shelf_tags.py` |
| M2 | 时点修订与回执切片 | closeout_clock | `src/breadshare/closeout_clock/service.py` `src/breadshare/closeout_clock/contracts.py` | `tests/test_closeout_clock.py` |
| M3 | 信号编码与样本分布 | bread_features | `src/breadshare/bread_features/service.py` `src/breadshare/bread_features/contracts.py` | `tests/test_bread_features.py` |
| M4 | 模型训练和单据估值 | surplus_kernel | `src/breadshare/surplus_kernel/service.py` `src/breadshare/surplus_kernel/contracts.py` | `tests/test_surplus_kernel.py` |
| M5 | 基线回验与拒识 | charity_replay | `src/breadshare/charity_replay/service.py` `src/breadshare/charity_replay/contracts.py` | `tests/test_charity_replay.py` |
| M6 | 工位和容量分派 | pickup_rounds | `src/breadshare/pickup_rounds/service.py` `src/breadshare/pickup_rounds/contracts.py` | `tests/test_pickup_rounds.py` |
| M7 | 渠道会计和历史效果回放 | donation_balance | `src/breadshare/donation_balance/service.py` `src/breadshare/donation_balance/contracts.py` | `tests/test_donation_balance.py` |
| M8 | 签发事务、重试与归档 | bakery_registry | `src/breadshare/bakery_registry/service.py` `src/breadshare/bakery_registry/contracts.py` | `tests/test_bakery_registry.py` |
| M9 | 已签版本复核、读数作废重训与撤回 | handoff_recheck | `src/breadshare/handoff_recheck/service.py` `src/breadshare/handoff_recheck/contracts.py` | `tests/test_handoff_recheck.py` |

## 边界复核

| 编号 | 业务或模型后果 | 处理位置 | 验证用例 |
| --- | --- | --- | --- |
| TRAP-31 | 非有限标签会污染拟合 | `src/breadshare/surplus_kernel/service.py` | `tests/test_surplus_kernel.py::test_trap_31_nonfinite_training_target_is_rejected` |
| TRAP-32 | 常量读数导致缩放除零 | `src/breadshare/bread_features/service.py` | `tests/test_bread_features.py::test_trap_32_constant_signal_keeps_nonzero_scale` |
| TRAP-37 | 缺失和真实中位数不可混成一类 | `src/breadshare/bread_features/service.py` | `tests/test_bread_features.py::test_trap_37_missing_flag_has_its_own_feature` |
| TRAP-41 | 未来修订污染当时计划 | `src/breadshare/closeout_clock/service.py` | `tests/test_closeout_clock.py::test_trap_41_future_revision_is_not_visible` |
| TRAP-42 | 未成熟标签进训练窗 | `src/breadshare/closeout_clock/service.py` | `tests/test_closeout_clock.py::test_trap_42_training_label_at_cutoff_is_mature` |
| TRAP-43 | 未知类别静默自动派工 | `src/breadshare/charity_replay/service.py` | `tests/test_charity_replay.py::test_trap_43_unknown_cohort_cannot_be_automatically_dispatched` |
| TRAP-44 | 空校准桶显示假零 | `src/breadshare/charity_replay/service.py` | `tests/test_charity_replay.py::test_trap_44_empty_reliability_bins_have_no_fake_zero` |
| TRAP-51 | 相同冻结窗重复拟合漂移 | `src/breadshare/surplus_kernel/service.py` | `tests/test_surplus_kernel.py::test_trap_51_retraining_same_frozen_window_is_reproducible` |
| TRAP-54 | 批推理顺序影响个单结果 | `src/breadshare/surplus_kernel/service.py` | `tests/test_surplus_kernel.py::test_trap_54_batch_order_does_not_change_a_forecast` |
| TRAP-19 | 裁决顺序随输入排序变化 | `src/breadshare/pickup_rounds/service.py` | `tests/test_pickup_rounds.py::test_trap_19_priority_is_order_independent` |
| TRAP-23 | 隔离窗边界被重复归档 | `src/breadshare/closeout_clock/service.py` | `tests/test_closeout_clock.py::test_trap_23_embargo_membership_is_half_open` |
| TRAP-26 | 旧版本覆盖签发 | `src/breadshare/bakery_registry/service.py` | `tests/test_bakery_registry.py::test_trap_26_stale_version_preserves_signed_document` |
| TRAP-61 | 作废修订被后补修订顶替，回填可见性优势 | `src/breadshare/closeout_clock/service.py` | `tests/test_handoff_recheck.py::test_voided_training_revision_is_dropped_and_model_retrained` |
| TRAP-62 | 复核沿用已交接柜的新预测 | `src/breadshare/handoff_recheck/service.py` | `tests/test_handoff_recheck.py::test_recheck_reads_the_original_signed_version_and_keeps_deployed_handoffs` |
| TRAP-63 | 整单暂停连带撤回仍够货的柜 | `src/breadshare/handoff_recheck/contracts.py` | `tests/test_handoff_recheck.py::test_retained_shelf_survives_a_whole_order_pause` |
| TRAP-64 | 只看新预测让取货人白跑 | `src/breadshare/handoff_recheck/contracts.py` | `tests/test_handoff_recheck.py::test_insufficient_prediction_withdraws_the_slot` |
| TRAP-65 | 撤回的交接位被另派 | `src/breadshare/handoff_recheck/service.py` | `tests/test_handoff_recheck.py::test_withdrawn_slot_is_quarantined_and_not_reassigned` |
| TRAP-66 | 重跑同批复核重复发出撤回 | `src/breadshare/handoff_recheck/service.py` | `tests/test_handoff_recheck.py::test_replaying_the_same_batch_does_not_reissue_withdrawals` |
