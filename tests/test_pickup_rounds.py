from dataclasses import replace
from datetime import timedelta

import pytest

from breadshare.pickup_rounds.contracts import DonationRoundCapacity, DonationRoundCandidate
from breadshare.pickup_rounds.domain import donation_round_eligibility, donation_round_protected_units
from breadshare.pickup_rounds.service import prepare_donation_round, propose_donation_round_line
from breadshare.settings import CHANNEL_LIMITS


def job(key, store_zone='东区', donation_round_priority=4, cost=(1, 1, 1), basket_units=1, gate=None):
    return DonationRoundCandidate(key, store_zone, 'fixture-group', cost, basket_units, donation_round_priority, gate, '验证申请', 8, 2)


def test_protected_receipts_hold_even_under_large_budget(donation_round_desk):
    donation_round = donation_round_desk.donation_round(150)
    decisions = {item['key']: item for item in donation_round['rows']}
    protected = [row for row in donation_round_desk.active_shelf_tags.values() if row.label_hold]
    assert protected
    for row in protected:
        assert decisions[row.key]['status'] == 'held'
        assert decisions[row.key]['reason'] == 'custody_locked'


def test_zero_budget_only_queues_eligible_rows(donation_round_desk):
    document = donation_round_desk.donation_round(0)
    assert document['audit']['spent'] == 0
    assert document['audit']['counts']['scheduled'] == 0
    assert document['audit']['counts']['held'] > 0
    assert document['audit']['counts']['queued'] > 0
    assert all(row['reason'] == 'budget_exhausted' for row in document['rows'] if row['status'] == 'queued')


def test_shared_area_quota_prevents_same_area_from_occupying_every_slot():
    rows = [job('C', store_zone='西区'), job('A'), job('B')]
    sheet = prepare_donation_round(rows, DonationRoundCapacity(5, (6, 6, 6), 1))
    decisions = {row.propose_donation_round_line.key: row for row in sheet.rows}
    assert decisions['A'].status == decisions['C'].status == 'scheduled'
    assert decisions['B'].reason == 'area_limit'
    assert sheet.remaining == 3


def test_trap_19_priority_is_order_independent():
    # TRAP-19
    before = [job('B'), job('D', donation_round_priority=10), job('A')]
    cap = DonationRoundCapacity(2, (6, 6, 6), 3)
    a, b = prepare_donation_round(before, cap), prepare_donation_round(list(reversed(before)), cap)
    assert a == b
    assert [r.propose_donation_round_line.key for r in a.donation_round_selected()] == ['D', 'A']


def test_failed_channel_does_not_partially_debit_other_channels():
    cap = DonationRoundCapacity(9, (4, 0, 5), 3)
    impossible = job('X', donation_round_priority=9, cost=(3, 1, 0))
    donation_round_possible = job('Y', donation_round_priority=1, cost=(2, 0, 1))
    sheet = prepare_donation_round([impossible, donation_round_possible], cap)
    assert sheet.rows[0].reason == 'channel_exhausted:1'
    assert sheet.rows[1].status == 'scheduled'
    assert sheet.remaining == 8
    assert all(balance >= 0 for balance in sheet.donation_round_unused_channels)


def test_duplicate_work_order_is_rejected_without_returning_partial_plan():
    with pytest.raises(ValueError, match='duplicate_dispatch_key'):
        prepare_donation_round([job('same'), job('same', store_zone='西区')], DonationRoundCapacity(10, (10, 10, 10), 2))


def test_due_at_exact_freeze_is_hold(donation_round_desk, donation_round_eligible):
    review = donation_round_desk.forecasts[donation_round_eligible.key]
    due = replace(donation_round_eligible, collection_limit=donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at)
    result = propose_donation_round_line(due, review, donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at)
    assert result.donation_round_hours_left == 0
    assert result.donation_round_hold_reason == 'missed_window'


def test_contract_cannot_reserve_more_than_exists():
    for limit in [(0, 0, 0), CHANNEL_LIMITS]:
        reserve = donation_round_protected_units(DonationRoundCapacity(30, limit, 4))
        assert len(reserve) == len(limit)
        assert all(0 <= amount <= count for amount, count in zip(reserve, limit))


def test_domain_constraint_is_seen_from_plan_evidence(donation_round_desk):
    for entry in donation_round_desk.donation_round()['rows']:
        row = donation_round_desk.active_shelf_tags[entry['key']]
        hours = (row.collection_limit - donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at).total_seconds() / 3600
        donation_round_resource_units, hold, rule, weight = donation_round_eligibility(row, hours)
        assert donation_round_resource_units == entry['costs']
        assert rule == entry['rule']
        assert weight > 0


def test_budget_alternative_reports_exactly_the_added_and_removed_work_orders(donation_round_desk):
    before, after = donation_round_desk.donation_round(0), donation_round_desk.donation_round(25)
    net = donation_round_desk.alternatives(0, 25)
    existing = {x['key'] for x in before['rows'] if x['status'] == 'scheduled'}
    upcoming = {x['key'] for x in after['rows'] if x['status'] == 'scheduled'}
    assert set(net['in']) == upcoming - existing
    assert set(net['out']) == existing - upcoming
    assert net['before_scheduled'] == len(existing)
    assert net['after_scheduled'] == len(upcoming)
    label_hold = {x['key'] for x in before['rows'] if x['reason'] == 'custody_locked'}
    assert not label_hold.intersection(row['key'] for row in net['changes'])
    assert not donation_round_desk.alternatives(25,25)['changes']


def test_unmet_orders_reference_a_real_accepted_order_not_an_imaginary_slot():
    from breadshare.pickup_rounds.service import donation_round_unmet
    rows = [job('accepted', store_zone='东区', donation_round_priority=9, cost=(1, 2, 3)), job('waiting', store_zone='东区', donation_round_priority=2, cost=(1, 1, 0))]
    donation_round = prepare_donation_round(rows, DonationRoundCapacity(1, (6, 6, 6), 2))
    blocked = donation_round_unmet(rows, donation_round)
    assert len(blocked) == 1
    assert blocked[0]['blocked'] == 'waiting'
    assert blocked[0]['used'] == 'accepted'
    assert blocked[0]['priority_gap'] > 0
    assert work_order_balance(donation_round) == DonationRoundCapacity(1, (6, 6, 6), 2).total


def work_order_balance(donation_round):
    return sum(row.propose_donation_round_line.basket_units for row in donation_round.donation_round_selected()) + donation_round.remaining
