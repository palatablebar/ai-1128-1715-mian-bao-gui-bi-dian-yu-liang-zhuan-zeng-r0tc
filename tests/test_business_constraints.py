from dataclasses import replace
from datetime import timedelta

import pytest

from breadshare.pickup_rounds.domain import donation_round_eligibility
from breadshare.pickup_rounds.service import propose_donation_round_line
from breadshare.settings import COHORTS


@pytest.mark.parametrize('case', ((0, (8, 67, 22), 8, 'prepaid_pickup_floor', (0, 0, 0)), (0, (10, 67, 22), 8, None, (1, 2, 1))))
def test_specific_domain_transition(case, donation_round_desk, donation_round_eligible):
    group, values, remaining, expected_hold, expected_channels = case
    due = donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at + timedelta(hours=remaining)
    row = replace(donation_round_eligible, storefront_class=COHORTS[group], values=values, basket_units=3,
                  label_hold=False, receipt_checked=True, collection_limit=due)
    donation_round_channels, hold, rule, multiplier = donation_round_eligibility(row, remaining)
    assert donation_round_channels == expected_channels
    assert hold == expected_hold
    assert rule.strip()
    assert multiplier > 0
    dispatched = propose_donation_round_line(row, donation_round_desk.forecasts[donation_round_eligible.key], donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at)
    assert dispatched.donation_round_resource_units == expected_channels
    assert dispatched.donation_round_hold_reason == expected_hold
    assert dispatched.rule == rule
    assert dispatched.donation_round_hours_left == remaining


def test_domain_hold_cannot_consume_capacity(donation_round_desk, donation_round_eligible):
    from breadshare.pickup_rounds.service import prepare_donation_round
    config = donation_round_desk.donation_round_capacity(80)
    group, values, hours, hold, _ = (0, (8, 67, 22), 8, 'prepaid_pickup_floor', (0, 0, 0))
    shelf_tag = replace(donation_round_eligible, storefront_class=COHORTS[group], values=values, basket_units=3,
                      label_hold=False, receipt_checked=True,
                      collection_limit=donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at + timedelta(hours=hours))
    handoff_check = donation_round_desk.forecasts[donation_round_eligible.key]
    job = propose_donation_round_line(shelf_tag, handoff_check, donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at)
    decision = prepare_donation_round([job], config)
    assert decision.rows[0].reason == hold
    assert decision.rows[0].status == 'held'
    assert decision.remaining == config.total
    assert tuple(a+b for a,b in zip(decision.donation_round_unused_channels,decision.donation_round_protected_units)) == config.donation_round_channels
