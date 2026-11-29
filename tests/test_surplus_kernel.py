from dataclasses import replace
from math import isfinite

import pytest

from breadshare.surplus_kernel.service import fit, estimate_shelf_tag, estimate_shelf_tag_batch
from breadshare.settings import CLASSIFIER, SIGNALS, TARGET_MAX


def test_trap_54_batch_order_does_not_change_a_forecast(donation_round_desk):
    # TRAP-54
    live = list(donation_round_desk.active_shelf_tags.values())
    forward = estimate_shelf_tag_batch(donation_round_desk.surplus_estimate_model, live)
    reverse = {p.key: p.value for p in estimate_shelf_tag_batch(donation_round_desk.surplus_estimate_model, reversed(live))}
    for shelf_tag, result in zip(live, forward, strict=True):
        direct = estimate_shelf_tag(donation_round_desk.surplus_estimate_model, shelf_tag)
        assert result.key == shelf_tag.key
        assert result.value == pytest.approx(reverse[shelf_tag.key])
        assert result.value == pytest.approx(direct.value)


def test_effects_are_one_measurement_at_a_time(donation_round_desk, visible):
    result = estimate_shelf_tag(donation_round_desk.surplus_estimate_model, visible, attribution=True)
    assert set(label for label, _ in result.effects) == {row[1] for row in SIGNALS}
    magnitudes = [abs(delta) for _, delta in result.effects]
    assert magnitudes == sorted(magnitudes, reverse=True)
    assert all(isfinite(delta) for delta in magnitudes)


def test_model_outcomes_in_declared_units(donation_round_desk):
    outputs = estimate_shelf_tag_batch(donation_round_desk.surplus_estimate_model, donation_round_desk.active_shelf_tags.values())
    assert all(0 <= item.value <= TARGET_MAX for item in outputs)
    assert len({round(item.value, 5) for item in outputs}) >= 3
    assert all(0 <= item.surplus_estimate_baseline <= TARGET_MAX for item in outputs)


def test_empty_inputs_do_not_pass_to_estimator(donation_round_desk):
    assert estimate_shelf_tag_batch(donation_round_desk.surplus_estimate_model, []) == ()
    with pytest.raises(ValueError, match='insufficient_fit_history'):
        fit(donation_round_desk.shelf_tag_population.surplus_estimate_training[:2])


def test_trap_31_nonfinite_training_target_is_rejected(donation_round_desk):
    # TRAP-31
    shelf_tag_history = list(donation_round_desk.shelf_tag_population.surplus_estimate_training[:80])
    sample = shelf_tag_history[0]
    shelf_tag_history[0] = replace(sample, closeout_tally=replace(sample.closeout_tally, value=float('nan')))
    with pytest.raises(ValueError, match='outcome_outside_target'):
        fit(shelf_tag_history)


def test_unknown_cohort_falls_back_to_pooled_value(donation_round_desk, visible):
    watch = replace(visible, storefront_class='未纳入校验类别')
    result = estimate_shelf_tag(donation_round_desk.surplus_estimate_model, watch)
    assert result.surplus_estimate_baseline == donation_round_desk.surplus_estimate_model.pooled
    assert not result.feature_evidence.surplus_estimate_known_group


def test_trap_51_retraining_same_frozen_window_is_reproducible(donation_round_desk, visible):
    # TRAP-51
    second = fit(donation_round_desk.shelf_tag_population.surplus_estimate_training)
    first_scored = estimate_shelf_tag(donation_round_desk.surplus_estimate_model, visible, attribution=True)
    second_scored = estimate_shelf_tag(second, visible, attribution=True)
    assert first_scored.value == pytest.approx(second_scored.value)
    assert second.surplus_estimate_training_size == donation_round_desk.surplus_estimate_model.surplus_estimate_training_size
    assert second.shelf_tag_reference.shelf_tag_scales == donation_round_desk.surplus_estimate_model.shelf_tag_reference.shelf_tag_scales


def test_probe_keeps_units_and_respects_contract(donation_round_desk, donation_round_eligible):
    from breadshare.surplus_kernel.service import surplus_estimate_sensitivity
    result = surplus_estimate_sensitivity(donation_round_desk.surplus_estimate_model, donation_round_eligible)
    assert result['base'] == estimate_shelf_tag(donation_round_desk.surplus_estimate_model, donation_round_eligible).value
    assert result['key'] == donation_round_eligible.key
    for series, (_, name, low, high), measured in zip(result['signals'], SIGNALS, donation_round_eligible.values, strict=True):
        assert series['signal'] == name
        if measured is None:
            assert not series['samples']
            assert series['swing'] is None
            continue
        assert len(series['samples']) == 4
        for sample in series['samples']:
            assert low <= sample['value'] <= high
            assert 0 <= sample['forecast'] <= TARGET_MAX
            assert sample['shift'] == pytest.approx(sample['forecast'] - result['base'], abs=1e-5)


@pytest.mark.parametrize('fraction', [-1, 0, .51, float('nan')])
def test_probe_rejects_out_of_contract_perturbation(donation_round_desk, donation_round_eligible, fraction):
    from breadshare.surplus_kernel.service import surplus_estimate_sensitivity
    with pytest.raises(ValueError, match='invalid_perturbation_fraction'):
        surplus_estimate_sensitivity(donation_round_desk.surplus_estimate_model, donation_round_eligible, (fraction,))


def test_worst_case_list_never_claims_cases_where_baseline_was_better(donation_round_desk):
    from breadshare.surplus_kernel.service import worst_cases
    results = worst_cases(donation_round_desk.surplus_estimate_model, donation_round_desk.shelf_tag_population.handoff_check_holdout)
    assert len(results) <= 6
    assert all(row['miss'] > 0 for row in results)
    assert [row['miss'] for row in results] == sorted((row['miss'] for row in results), reverse=True)
    assert all(row['miss'] == round(abs(row['residual']), 3) for row in results)
    with pytest.raises(ValueError, match='invalid_failure_limit'):
        worst_cases(donation_round_desk.surplus_estimate_model, donation_round_desk.shelf_tag_population.handoff_check_holdout, 0)


def test_no_fabricated_spot_group_is_accepted(donation_round_desk):
    from breadshare.surplus_kernel.service import spot_effect
    from breadshare.surplus_kernel.spotcheck import group_effect
    with pytest.raises(ValueError, match='unknown_spot_group'):
        group_effect(donation_round_desk.surplus_estimate_model, donation_round_desk.active_shelf_tags.values(), '不存在的分类')
    handoff_check_report = spot_effect(donation_round_desk.surplus_estimate_model, donation_round_desk.active_shelf_tags.values(), next(iter(donation_round_desk.active_shelf_tags.values())).storefront_class)
    assert all(isinstance(item['mean_shift'], float) for item in handoff_check_report['groups'])
