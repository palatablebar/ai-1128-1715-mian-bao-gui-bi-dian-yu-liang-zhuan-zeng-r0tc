from collections import Counter
from dataclasses import replace

import pytest

from breadshare.pickup_rounds.service import prepare_donation_round, propose_donation_round_line
from breadshare.donation_balance.accounting import surplus_estimate_observed_risk, balance_donation_round, settle_donation_round
from breadshare.donation_balance.service import compare, donation_round_replay_batches
from breadshare.settings import DEFAULT_BUDGET, EXPOSURE_LIMIT, HIGH_FIRST, TARGET_MAX


def actual_plan(donation_round_desk, budget):
    donation_round_capacity = donation_round_desk.donation_round_capacity(budget)
    choices = [propose_donation_round_line(shelf_tag, donation_round_desk.forecasts[key], donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at) for key, shelf_tag in donation_round_desk.active_shelf_tags.items()]
    return prepare_donation_round(choices, donation_round_capacity), donation_round_capacity


@pytest.mark.parametrize('available', [0, 1, 4, DEFAULT_BUDGET, 55, 150])
def test_conservation_and_channel_balances(donation_round_desk, available):
    sheet, budget = actual_plan(donation_round_desk, available)
    audit = balance_donation_round(sheet, budget)
    counts = Counter(item.status for item in sheet.rows)
    assert audit['counts'] == {key: counts[key] for key in ('scheduled', 'held', 'queued')}
    assert audit['spent'] + audit['unused'] == available
    assert all(x + y + z == n for x, y, z, n in zip(audit['channels_used'], audit['channels_remaining'], audit['reserved'], audit['opening']))


def test_manual_overbooking_cannot_reconcile(donation_round_desk):
    schedule, donation_round_capacity = actual_plan(donation_round_desk, DEFAULT_BUDGET)
    bad = replace(schedule, remaining=schedule.remaining + 1)
    with pytest.raises(ValueError, match='dispatch_capacity_mismatch'):
        balance_donation_round(bad, donation_round_capacity)


def test_channel_debit_mismatch_is_identified(donation_round_desk):
    schedule, cap = actual_plan(donation_round_desk, DEFAULT_BUDGET)
    modified = replace(schedule, donation_round_unused_channels=(schedule.donation_round_unused_channels[0] + 1, *schedule.donation_round_unused_channels[1:]))
    with pytest.raises(ValueError, match='channel_balance_mismatch:0'):
        balance_donation_round(modified, cap)


def test_loss_orientation_matches_business_meaning():
    assert surplus_estimate_observed_risk(0) == (0 if HIGH_FIRST else TARGET_MAX)
    assert surplus_estimate_observed_risk(TARGET_MAX) == (TARGET_MAX if HIGH_FIRST else 0)


def test_zero_budget_has_no_realized_priority_value(donation_round_desk):
    donation_round_comparison = compare(donation_round_desk.surplus_estimate_model, donation_round_desk.handoff_check_report, donation_round_desk.shelf_tag_population.handoff_check_holdout, donation_round_desk.donation_round_capacity(0))
    assert donation_round_comparison.surplus_estimate_model.value == donation_round_comparison.surplus_estimate_baseline.value == 0
    assert donation_round_comparison.surplus_estimate_model.missed == donation_round_comparison.surplus_estimate_model.exposed
    assert donation_round_comparison.gained == donation_round_comparison.lost == ()


def test_replay_never_compares_different_work_orders(donation_round_desk):
    days = list(donation_round_replay_batches(donation_round_desk.surplus_estimate_model, donation_round_desk.handoff_check_report, donation_round_desk.shelf_tag_population.handoff_check_holdout, donation_round_desk.donation_round_capacity(4)))
    assert len(days) > 1
    for donation_round_candidate, prior, outcome in days:
        assert {row.propose_donation_round_line.key for row in donation_round_candidate.rows} == {row.propose_donation_round_line.key for row in prior.rows} == set(outcome)
        assert settle_donation_round(donation_round_candidate, outcome).exposed == settle_donation_round(prior, outcome).exposed


def test_unpaired_actual_does_not_silently_become_zero(donation_round_desk):
    sheet, _ = actual_plan(donation_round_desk, DEFAULT_BUDGET)
    with pytest.raises(ValueError, match='outcome_not_matched'):
        settle_donation_round(sheet, {})


def test_held_high_value_is_visible_and_never_counted_as_caught(donation_round_desk):
    sheet, _ = actual_plan(donation_round_desk, 0)
    closeout_tally_outcomes = {row.propose_donation_round_line.key: (TARGET_MAX if HIGH_FIRST else 0) for row in sheet.rows}
    audit = settle_donation_round(sheet, closeout_tally_outcomes)
    assert audit.held_exposure > 0
    assert audit.exposed == len(sheet.rows) == audit.missed
    assert audit.value == audit.donation_round_selected == 0


def test_district_spend_reconciles_with_the_total_and_separates_waiting_exposure(donation_round_desk):
    donation_round = donation_round_desk.donation_round(4)
    totals = donation_round['districts']
    assert sum(value['spent'] for value in totals.values()) == donation_round['audit']['spent']
    assert sum(value['held'] for value in totals.values()) == donation_round['audit']['counts']['held']
    assert sum(value['queued'] for value in totals.values()) == donation_round['audit']['counts']['queued']
    assert any(value['unserved_priority'] > 0 for value in totals.values())
    for channel, donation_round_consumed in enumerate(donation_round['audit']['channels_used']):
        assert sum(value['channel_use'][channel] for value in totals.values()) == donation_round_consumed


def test_budget_curve_is_monotonic_in_capacity_and_uses_same_order_population(donation_round_desk):
    from breadshare.donation_balance.service import donation_round_budget_curve
    curve = donation_round_budget_curve(donation_round_desk.surplus_estimate_model, donation_round_desk.handoff_check_report, donation_round_desk.shelf_tag_population.handoff_check_holdout, 25, 5)
    assert [row['budget'] for row in curve] == [0, 5, 10, 15, 20, 25]
    assert all(row['selected'] >= row['exposed'] - row['missed'] >= 0 for row in curve)
    with pytest.raises(ValueError, match='invalid_curve_range'):
        donation_round_budget_curve(donation_round_desk.surplus_estimate_model, donation_round_desk.handoff_check_report, donation_round_desk.shelf_tag_population.handoff_check_holdout, 0, 5)


def test_channel_accounting_has_three_independent_ledgers(donation_round_desk):
    from breadshare.donation_balance.audit import donation_round_channel_summary
    donation_round = donation_round_desk.donation_round()
    handoff_check_report = donation_round_desk.donation_round_channel_audit()
    total = donation_round_desk.donation_round_capacity(donation_round['budget'])
    assert {item['channel'] for item in handoff_check_report['channels']} == {'primary','secondary','transport'}
    assert all(item['used'] + item['remaining'] + item['reserved'] == item['opening'] for item in handoff_check_report['channels'])
    assert [item['opening'] for item in handoff_check_report['channels']] == list(total.donation_round_channels)


def test_exposure_per_group_does_not_mix_observed_groups(donation_round_desk):
    from breadshare.donation_balance.audit import surplus_estimate_exposure_by_group
    from breadshare.pickup_rounds.service import prepare_donation_round, propose_donation_round_line
    choices = [propose_donation_round_line(row, donation_round_desk.forecasts[key], donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at) for key,row in list(donation_round_desk.active_shelf_tags.items())[:18]]
    sheet = prepare_donation_round(choices, donation_round_desk.donation_round_capacity(12))
    closeout_tally_outcomes = {row.propose_donation_round_line.key: 1.0 for row in sheet.rows}
    handoff_check_report = surplus_estimate_exposure_by_group(sheet.rows, closeout_tally_outcomes)
    assert sum(item['orders'] for item in handoff_check_report.values()) == 18
    assert all(item['accepted'] <= item['orders'] for item in handoff_check_report.values())
    assert all(-1e-6 <= item['share'] <= 1 for item in handoff_check_report.values())
    assert sum(item['accepted'] for item in handoff_check_report.values()) == len(sheet.donation_round_selected())


def test_negative_wait_window_or_release_before_availability_is_refused():
    from breadshare.donation_balance.audit import decision_lag, order_key
    from datetime import datetime, timezone
    with pytest.raises(ValueError, match='negative_dispatch_window'):
        order_key(1, -1, 'bad')
    with pytest.raises(ValueError, match='release_before_availability'):
        decision_lag(datetime(2026,10,1,tzinfo=timezone.utc), datetime(2026,9,30,tzinfo=timezone.utc))
    assert order_key(2, 4, 'b') < order_key(1, 1, 'a')
