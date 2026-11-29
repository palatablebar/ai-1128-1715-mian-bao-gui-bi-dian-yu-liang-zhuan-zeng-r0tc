from dataclasses import replace
from datetime import timedelta

import pytest

from breadshare.shelf_tags.contracts import CloseoutTally
from breadshare.shelf_tags.service import load_shelf_tag_packet
from breadshare.closeout_clock.contracts import PickupAmendmentWindow
from breadshare.closeout_clock.service import reconstruct_shelf_tag_history
from breadshare.workflow import ROOT


def test_trap_41_future_revision_is_not_visible(donation_round_desk, visible):
    # TRAP-41
    later = replace(visible, donation_revision=visible.donation_revision + 1, bakery_received=donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at + timedelta(seconds=1))
    result = reconstruct_shelf_tag_history([visible, later], [], donation_round_desk.pickup_amendment_window)
    assert result.active_shelf_tags == (visible,)
    now = replace(later, bakery_received=donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at)
    result = reconstruct_shelf_tag_history([visible, now], [], donation_round_desk.pickup_amendment_window)
    assert result.active_shelf_tags == (now,)


def test_trap_42_training_label_at_cutoff_is_mature(donation_round_desk):
    # TRAP-42
    sample = donation_round_desk.shelf_tag_population.surplus_estimate_training[2]
    edge = replace(sample.closeout_tally, bakery_received=donation_round_desk.pickup_amendment_window.surplus_estimate_fit_end)
    future = replace(edge, bakery_received=edge.bakery_received + timedelta(microseconds=1))
    visible = reconstruct_shelf_tag_history([sample.shelf_tag], [edge], donation_round_desk.pickup_amendment_window)
    excluded = reconstruct_shelf_tag_history([sample.shelf_tag], [future], donation_round_desk.pickup_amendment_window)
    assert visible.surplus_estimate_training[0].closeout_tally == edge
    assert not excluded.surplus_estimate_training
    assert excluded.excluded == {'late_receipt': 1}


def test_training_and_holdout_partition_disjoint(donation_round_desk):
    storefront_class = donation_round_desk.shelf_tag_population
    assert not {p.shelf_tag.key for p in storefront_class.surplus_estimate_training} & {p.shelf_tag.key for p in storefront_class.handoff_check_holdout}
    assert max(p.shelf_tag.counted_at for p in storefront_class.surplus_estimate_training) < donation_round_desk.pickup_amendment_window.surplus_estimate_fit_end
    assert min(p.shelf_tag.counted_at for p in storefront_class.handoff_check_holdout) >= donation_round_desk.pickup_amendment_window.handoff_check_holdout_start
    for pair in storefront_class.surplus_estimate_training:
        assert pair.closeout_tally.bakery_received <= donation_round_desk.pickup_amendment_window.surplus_estimate_fit_end
        assert pair.closeout_tally.closeout_tally_confirmed_at > pair.shelf_tag.counted_at


def test_trap_23_embargo_membership_is_half_open(donation_round_desk, visible):
    # TRAP-23
    embargo = donation_round_desk.pickup_amendment_window.surplus_estimate_fit_end
    historical = replace(visible, closeout_round='history', counted_at=embargo, bakery_received=embargo)
    result = reconstruct_shelf_tag_history([historical], [], donation_round_desk.pickup_amendment_window)
    assert result.excluded == {'embargo': 1}
    next_phase = replace(historical, counted_at=donation_round_desk.pickup_amendment_window.handoff_check_holdout_start,
                         bakery_received=donation_round_desk.pickup_amendment_window.handoff_check_holdout_start)
    assert reconstruct_shelf_tag_history([next_phase], [], donation_round_desk.pickup_amendment_window).excluded == {'no_receipt': 1}


def test_conflicting_outcomes_not_picked_by_input_order(donation_round_desk):
    pair = donation_round_desk.shelf_tag_population.surplus_estimate_training[4]
    a, b = pair.closeout_tally, replace(pair.closeout_tally, value=pair.closeout_tally.value + 1)
    x = reconstruct_shelf_tag_history([pair.shelf_tag], [a, b], donation_round_desk.pickup_amendment_window)
    y = reconstruct_shelf_tag_history([pair.shelf_tag], [b, a], donation_round_desk.pickup_amendment_window)
    assert not x.surplus_estimate_training and not y.surplus_estimate_training
    assert x.excluded == y.excluded == {'conflicting_receipts': 1}


def test_no_cross_phase_revision_can_promote_a_work_order(donation_round_desk, visible):
    wrong_phase = replace(visible, donation_revision=2, closeout_round='history')
    result = reconstruct_shelf_tag_history([visible, wrong_phase], [], donation_round_desk.pickup_amendment_window)
    assert not result.active_shelf_tags
    assert result.excluded == {'mixed_phase_revision': 1}


def test_point_in_time_evidence_does_not_read_the_reinspection(donation_round_desk):
    shelf_tag_intake, closeout_tallys, _ = load_shelf_tag_packet(ROOT / 'sample_data')
    pair = next(row for row in donation_round_desk.shelf_tag_population.surplus_estimate_training if any(r.key == row.shelf_tag.key and r.donation_revision == 2 for r in shelf_tag_intake.records))
    active_shelf_tags = donation_round_desk.detail(pair.shelf_tag.key)['evidence']
    assert active_shelf_tags['revision'] == 1
    assert active_shelf_tags['known_target'] == pair.closeout_tally.value
    assert active_shelf_tags['role'] == 'training'


def test_naive_or_inverted_window_refused(donation_round_desk):
    pickup_amendment_window = donation_round_desk.pickup_amendment_window
    with pytest.raises(ValueError, match='window_order'):
        PickupAmendmentWindow(pickup_amendment_window.handoff_check_holdout_end, pickup_amendment_window.handoff_check_holdout_start, pickup_amendment_window.pickup_amendment_frozen_at, 5)
    with pytest.raises(ValueError, match='window_timezone_required'):
        replace(pickup_amendment_window, pickup_amendment_frozen_at=pickup_amendment_window.pickup_amendment_frozen_at.replace(tzinfo=None))


def test_area_history_excludes_future_and_unlabelled_orders(donation_round_desk):
    from breadshare.closeout_clock.service import shelf_tag_dispatch_history
    store_zone = next(iter(sorted({row.store_zone for row in donation_round_desk.active_shelf_tags.values()})))
    before = shelf_tag_dispatch_history(donation_round_desk.shelf_tag_population, donation_round_desk.shelf_tag_intake.records, store_zone)
    assert before['area'] == store_zone
    assert before['rows']
    for row in before['rows']:
        assert row['observed_at'] < donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at.isoformat()
        assert row['status'] in {'matured', 'waiting_evidence'}
    with pytest.raises(ValueError, match='invalid_history_limit'):
        shelf_tag_dispatch_history(donation_round_desk.shelf_tag_population, donation_round_desk.shelf_tag_intake.records, store_zone, 0)


def test_revision_diff_does_not_invent_an_unseen_revision(donation_round_desk):
    from breadshare.closeout_clock.service import compare_pickup_amendments
    second = next(row for row in donation_round_desk.shelf_tag_intake.records if row.donation_revision>1)
    first = next(row for row in donation_round_desk.shelf_tag_intake.records if row.key==second.key and row.donation_revision==1)
    result = compare_pickup_amendments(first, second)
    assert result['key'] == first.key
    assert result['to'] > result['from']
    assert any(item['field']=='impact' for item in result['changes'])
    assert result['received_gap_hours'] == pytest.approx((second.bakery_received-first.bakery_received).total_seconds()/3600)
    with pytest.raises(ValueError, match='revision_not_forward'):
        compare_pickup_amendments(second, first)
    with pytest.raises(ValueError, match='different_work_orders'):
        other = next(row for row in donation_round_desk.shelf_tag_intake.records if row.key!=first.key and row.donation_revision==1)
        compare_pickup_amendments(first, replace(other, donation_revision=2))
