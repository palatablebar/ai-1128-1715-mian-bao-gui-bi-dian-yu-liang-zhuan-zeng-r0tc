from dataclasses import replace

import pytest

from breadshare.surplus_kernel.service import estimate_shelf_tag
from breadshare.charity_replay.service import replay_donation_round, review_surplus_estimate
from breadshare.charity_replay.validation import surplus_estimate_calibration_bins, surplus_estimate_error_band, loss
from breadshare.settings import CLASSIFIER, QUANTILE, TARGET_MAX


def test_trap_44_empty_reliability_bins_have_no_fake_zero(donation_round_desk):
    # TRAP-44
    calibration = surplus_estimate_calibration_bins([])
    assert len(calibration) == 5
    assert all(item['size'] == 0 for item in calibration)
    assert all(item['predicted'] is None and item['observed'] is None for item in calibration)
    assert sum(item['size'] for item in donation_round_desk.handoff_check_report.reliability) == len(donation_round_desk.shelf_tag_population.handoff_check_holdout)


def test_sample_too_small_for_release_quality(donation_round_desk, visible):
    tiny = replay_donation_round(donation_round_desk.surplus_estimate_model, donation_round_desk.shelf_tag_population.handoff_check_holdout[:2])
    assert not tiny.usable
    assert tiny.reason == 'holdout_too_small'
    assert tiny.overall.count == 2
    handoff_check = review_surplus_estimate(visible, estimate_shelf_tag(donation_round_desk.surplus_estimate_model, visible), tiny)
    assert handoff_check.fallback
    assert 0 <= handoff_check.lower <= handoff_check.chosen <= handoff_check.upper <= TARGET_MAX


def test_trap_43_unknown_cohort_cannot_be_automatically_dispatched(donation_round_desk, visible):
    # TRAP-43
    unknown = replace(visible, storefront_class='迁入待验')
    surplus_estimate = estimate_shelf_tag(donation_round_desk.surplus_estimate_model, unknown)
    result = review_surplus_estimate(unknown, surplus_estimate, donation_round_desk.handoff_check_report)
    assert result.requires_review
    assert result.fallback == 'unknown_or_sparse_cohort'
    assert result.chosen == surplus_estimate.surplus_estimate_baseline


def test_two_missing_signals_route_to_manual_review(donation_round_desk, donation_round_eligible):
    shelf_tag = replace(donation_round_eligible, values=(None, None, donation_round_eligible.values[-1]))
    surplus_estimate = estimate_shelf_tag(donation_round_desk.surplus_estimate_model, shelf_tag)
    evidence = review_surplus_estimate(shelf_tag, surplus_estimate, donation_round_desk.handoff_check_report)
    assert evidence.fallback == 'insufficient_readings'
    assert evidence.requires_review is True


def test_report_compares_against_the_same_holdout(donation_round_desk):
    backtest = donation_round_desk.handoff_check_report
    assert sum(group.count for group in backtest.groups.values()) == backtest.overall.count
    assert backtest.overall.surplus_estimate_error >= 0
    assert backtest.overall.surplus_estimate_baseline_error > 0
    assert backtest.usable
    assert backtest.overall.surplus_estimate_error < backtest.overall.surplus_estimate_baseline_error


def test_non_symmetric_quantile_loss_or_symmetric_baseline():
    under, over = loss(1.0, .5), loss(.5, 1.0)
    if QUANTILE is None:
        assert under == over == (.25 if CLASSIFIER else .5)
    else:
        assert under == pytest.approx(.425)
        assert over == pytest.approx(.075)


def test_uncertainty_band_uses_order_statistic():
    assert surplus_estimate_error_band([]) is None
    assert surplus_estimate_error_band([7, 1, 4, 2], .5) == 4
    assert surplus_estimate_error_band([.2], .9) == .2


def test_extreme_probabilities_land_in_last_bin(donation_round_desk, visible):
    predicted = replace(estimate_shelf_tag(donation_round_desk.surplus_estimate_model, visible), value=TARGET_MAX)
    bins = surplus_estimate_calibration_bins([(TARGET_MAX, predicted)])
    assert bins[-1]['size'] == 1
    assert bins[-1]['observed'] == TARGET_MAX
    assert bins[-1]['predicted'] == TARGET_MAX


def test_replace_gate_names_each_blocker_instead_of_boole(donation_round_desk):
    from breadshare.charity_replay.service import donation_register_eligibility
    assert not donation_register_eligibility(donation_round_desk.handoff_check_report)['blocked']
    weak = replace(donation_round_desk.handoff_check_report, overall=replace(donation_round_desk.handoff_check_report.overall, surplus_estimate_error=donation_round_desk.handoff_check_report.overall.surplus_estimate_baseline_error + 1))
    gate = donation_register_eligibility(weak)
    assert gate['blocked'] and 'model_worse_than_historical_baseline' in gate['reasons']
    assert gate['count'] == weak.overall.count
    assert gate['model_loss'] == weak.overall.surplus_estimate_error
    assert gate['baseline_loss'] == weak.overall.surplus_estimate_baseline_error
