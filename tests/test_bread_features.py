from dataclasses import replace

import pytest

from breadshare.bread_features.scaling import shelf_tag_percentile, shelf_tag_scale_for
from breadshare.bread_features.service import describe_surplus_estimate_inputs, encode_shelf_tag, fit_shelf_tag_reference
from breadshare.settings import COHORTS, SIGNALS


def test_trap_32_constant_signal_keeps_nonzero_scale():
    # TRAP-32
    name, _, minimum, maximum = SIGNALS[1]
    estimate_shelf_tag = shelf_tag_scale_for([minimum] * 10, SIGNALS[1])
    assert estimate_shelf_tag.span > 0
    assert estimate_shelf_tag.position(minimum) == 0
    assert estimate_shelf_tag.position(maximum) > 0
    assert estimate_shelf_tag.lower == minimum == estimate_shelf_tag.upper


def test_trap_37_missing_flag_has_its_own_feature(donation_round_desk, visible):
    # TRAP-37
    ref = donation_round_desk.surplus_estimate_model.shelf_tag_reference
    blank = replace(visible, values=(None, *visible.values[1:]))
    refilled = replace(visible, values=(ref.shelf_tag_scales[0].center, *visible.values[1:]))
    a, b = encode_shelf_tag(ref, blank), encode_shelf_tag(ref, refilled)
    assert a.vector[0] == b.vector[0] == 0
    assert a.vector[3] == 1 and b.vector[3] == 0
    assert SIGNALS[0][0] in a.missing
    assert SIGNALS[0][0] not in b.missing


def test_unknown_group_has_all_zero_one_hot(donation_round_desk, visible):
    ref = donation_round_desk.surplus_estimate_model.shelf_tag_reference
    row = replace(visible, storefront_class='新工业区')
    shelf_tag_vector = encode_shelf_tag(ref, row)
    assert not shelf_tag_vector.surplus_estimate_known_group
    assert shelf_tag_vector.surplus_estimate_group_support == 0
    assert sum(shelf_tag_vector.vector[-len(COHORTS):]) == 0
    assert len(shelf_tag_vector.vector) == len(ref.names)


def test_fit_requires_training_data_only_and_minimum_size(donation_round_desk):
    with pytest.raises(ValueError, match='too_few_training_tickets'):
        fit_shelf_tag_reference([donation_round_desk.shelf_tag_population.surplus_estimate_training[0].shelf_tag])
    for field in describe_surplus_estimate_inputs(donation_round_desk.surplus_estimate_model.shelf_tag_reference)['training_bounds'].values():
        assert field['nonmissing'] <= len(donation_round_desk.shelf_tag_population.surplus_estimate_training)
        assert field['p05'] <= field['center'] <= field['p95']


def test_scale_detects_all_missing_training_column():
    field = SIGNALS[2]
    with pytest.raises(ValueError, match=f'training_signal_empty:{field[0]}'):
        shelf_tag_scale_for([None, None, None], field)


@pytest.mark.parametrize(('cut', 'expected'), [(0, 2), (.25, 5), (.5, 8), (.75, 10), (1, 12)])
def test_percentile_linear_interpolation(cut, expected):
    assert shelf_tag_percentile([8, 12, 2], cut) == expected


def test_counterfactual_preserves_other_feature_coordinates(donation_round_desk, visible):
    shelf_tag_reference = donation_round_desk.surplus_estimate_model.shelf_tag_reference
    original = encode_shelf_tag(shelf_tag_reference, visible)
    changed = encode_shelf_tag(shelf_tag_reference, visible, (0, shelf_tag_reference.shelf_tag_scales[0].center))
    assert changed.vector[0] == 0.0
    assert changed.vector[1:3] == original.vector[1:3]
    assert changed.vector[-3:] == original.vector[-3:]


def test_outside_reference_is_recorded_before_clipping(donation_round_desk, visible):
    shelf_tag_reference = donation_round_desk.surplus_estimate_model.shelf_tag_reference
    row = replace(visible, values=(1e9, visible.values[1], visible.values[2]))
    result = encode_shelf_tag(shelf_tag_reference, row)
    assert result.vector[0] == 5
    assert SIGNALS[0][0] in result.surplus_estimate_out_of_reference


def test_population_counts_reconcile_to_training_and_live(donation_round_desk):
    handoff_check_report = donation_round_desk.handoff_check_signal_summary()
    populations = handoff_check_report['population']
    assert {row['signal'] for row in populations} == {field[0] for field in SIGNALS}
    for row in populations:
        assert sum(row['reference']) == len(donation_round_desk.shelf_tag_population.surplus_estimate_training)
        assert sum(row['current']) == len(donation_round_desk.active_shelf_tags)
        assert row['missing_now'] == row['current'][-1]
        assert row['psi'] >= 0
        assert row['missing_then'] == row['reference'][-1]
    groups = handoff_check_report['cohorts']
    assert sum(row['tickets'] for row in groups.values()) == len(donation_round_desk.active_shelf_tags)
    assert any(row['manual'] for row in groups.values())


def test_population_index_uses_one_frozen_bin_definition():
    from breadshare.bread_features.drift import shelf_tag_cutpoints, shelf_tag_histogram, shelf_tag_population_distance
    surplus_estimate_training = [0, 0, 1, 2, None, 1, 3]
    bins = shelf_tag_cutpoints(surplus_estimate_training)
    clean = shelf_tag_histogram(bins, surplus_estimate_training)
    drifted = shelf_tag_histogram(bins, [None] * len(surplus_estimate_training))
    assert len(clean) == len(drifted)
    assert clean[-1] == 1
    assert drifted[-1] == len(surplus_estimate_training)
    assert shelf_tag_population_distance(clean, clean) == 0
    assert shelf_tag_population_distance(clean, drifted) > .25
    assert shelf_tag_population_distance(clean, [0] * len(clean)) is None
    with pytest.raises(ValueError, match='incompatible'):
        shelf_tag_population_distance(clean, [1])


def test_group_dispersion_uses_shrinkage_and_names_supported_groups(donation_round_desk):
    handoff_check_report = donation_round_desk.handoff_check_signal_summary()
    spread = handoff_check_report['cohorts']
    dispersion = __import__(f'breadshare.bread_features.service', fromlist=['dispersion_report']).dispersion_report(donation_round_desk.shelf_tag_population)
    assert dispersion['support'] == len(donation_round_desk.shelf_tag_population.surplus_estimate_training)
    assert set(dispersion['groups']) == set(donation_round_desk.surplus_estimate_model.shelf_tag_reference.support)
    assert all(0 <= value['value'] < 4 for value in dispersion['groups'].values())
    assert all(value['supported'] for value in dispersion['groups'].values())
    assert dispersion['total_groups'] == len({pair.shelf_tag.storefront_class for pair in donation_round_desk.shelf_tag_population.surplus_estimate_training})


def test_dispersion_refuses_single_row_or_negative_support(donation_round_desk):
    from breadshare.bread_features.dispersion import target_spread
    with pytest.raises(ValueError, match='invalid_spread_support'):
        target_spread(donation_round_desk.shelf_tag_population.surplus_estimate_training, 0)
    with pytest.raises(ValueError, match='insufficient_target_rows'):
        target_spread(donation_round_desk.shelf_tag_population.surplus_estimate_training[:1])


def test_group_effect_reports_counts_and_requires_live_rows(donation_round_desk):
    from breadshare.surplus_kernel.service import spot_effect
    chosen = next(iter(donation_round_desk.active_shelf_tags.values())).storefront_class
    handoff_check_report = spot_effect(donation_round_desk.surplus_estimate_model, donation_round_desk.active_shelf_tags.values(), chosen)
    assert handoff_check_report['chosen'] == chosen
    assert sum(item['rows'] for item in handoff_check_report['groups']) == len(donation_round_desk.active_shelf_tags)
    assert all(item['rows'] > 0 for item in handoff_check_report['groups'])
    with pytest.raises(ValueError, match='too_few_spot_rows'):
        spot_effect(donation_round_desk.surplus_estimate_model, list(donation_round_desk.active_shelf_tags.values())[:2], chosen)
