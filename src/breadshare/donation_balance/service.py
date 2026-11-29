from collections import defaultdict

from ..pickup_rounds.contracts import DonationRoundCapacity
from ..pickup_rounds.service import prepare_donation_round, propose_donation_round_line
from ..charity_replay.service import review_surplus_estimate as make_decision
from ..surplus_kernel.service import estimate_shelf_tag_batch
from .accounting import surplus_estimate_observed_risk, balance_donation_round, settle_donation_round
from .contracts import Comparison, Readout


def donation_round_replay_shift(shelf_tag_observed):
    """门店集配片区和交接日。"""
    pickup_amendment_stamp = shelf_tag_observed.counted_at
    return (pickup_amendment_stamp.date(), shelf_tag_observed.store_zone.split('-')[0])


def donation_round_replay_batches(surplus_estimate_fit, handoff_check_report, shelf_tag_history, donation_round_capacity):
    batches = defaultdict(list)
    for event in shelf_tag_history:
        batches[donation_round_replay_shift(event.shelf_tag)].append(event)
    for operating_period, events in sorted(batches.items()):
        clock = max(item.shelf_tag.bakery_received for item in events)
        shelf_tags = [item.shelf_tag for item in events]
        scorecards = estimate_shelf_tag_batch(surplus_estimate_fit, shelf_tags)
        check = [make_decision(ticket, value, handoff_check_report) for ticket, value in zip(shelf_tags, scorecards, strict=True)]
        standard = (surplus_estimate_observed_risk(value.surplus_estimate_baseline) for value in scorecards)
        trial_orders = [propose_donation_round_line(ticket, result, clock) for ticket, result in zip(shelf_tags, check, strict=True)]
        old_orders = [propose_donation_round_line(ticket, result, clock, risk) for ticket, result, risk in zip(shelf_tags, check, standard, strict=True)]
        trial_result = prepare_donation_round(trial_orders, donation_round_capacity)
        old_result = prepare_donation_round(old_orders, donation_round_capacity)
        balance_donation_round(trial_result, donation_round_capacity)
        balance_donation_round(old_result, donation_round_capacity)
        yield trial_result, old_result, {line.shelf_tag.key: line.target for line in events}


def _aggregate(readouts):
    shelf_tag_population = defaultdict(lambda: defaultdict(int))
    for sheet in readouts:
        for group, counters in sheet.per_group.items():
            for name, delta in counters.items():
                shelf_tag_population[group][name] += delta
    return Readout(sum(sheet.donation_round_selected for sheet in readouts), sum(sheet.exposed for sheet in readouts),
                   sum(sheet.missed for sheet in readouts), sum(sheet.held_exposure for sheet in readouts),
                   round(sum(sheet.value for sheet in readouts), 4), {key: dict(value) for key, value in shelf_tag_population.items()})


def compare(surplus_estimate_fit, handoff_check_report, shelf_tag_history, donation_round_capacity):
    surplus_estimate_model, surplus_estimate_baseline, gained, lost = [], [], set(), set()
    for surplus_estimate, prior, outcome in donation_round_replay_batches(surplus_estimate_fit, handoff_check_report, shelf_tag_history, donation_round_capacity):
        surplus_estimate_model.append(settle_donation_round(surplus_estimate, outcome))
        surplus_estimate_baseline.append(settle_donation_round(prior, outcome))
        a = {row.propose_donation_round_line.key for row in surplus_estimate.donation_round_selected()}
        b = {row.propose_donation_round_line.key for row in prior.donation_round_selected()}
        gained.update(a - b)
        lost.update(b - a)
    return Comparison(_aggregate(surplus_estimate_model), _aggregate(surplus_estimate_baseline), tuple(sorted(lost)), tuple(sorted(gained)))


def districts(donation_round):
    from .accounting import donation_round_totals
    return donation_round_totals(donation_round)


def donation_round_budget_curve(surplus_estimate_fit, handoff_check_report, shelf_tag_history, maximum=30, step=5):
    if not 0 < maximum <= 150 or step < 1:
        raise ValueError('invalid_curve_range')
    curve = []
    for amount in range(0, maximum + 1, step):
        result = compare(surplus_estimate_fit, handoff_check_report, shelf_tag_history, DonationRoundCapacity(amount, tuple([amount * 3] * 3), 6)).json()
        curve.append({'budget': amount, 'selected': result['model']['selected'], 'exposed': result['model']['exposed'],
                      'missed': result['model']['missed'], 'value': result['model']['value'],
                      'delta': result['delta']})
    return curve


def operations_readout(donation_round, closeout_tally_outcomes):
    from .audit import donation_round_channel_summary, surplus_estimate_exposure_by_group, order_key
    accepted = donation_round.donation_round_selected()
    ordered = sorted(
        (order_key(row.propose_donation_round_line.donation_round_priority, row.propose_donation_round_line.donation_round_hours_left, row.propose_donation_round_line.key) for row in accepted)
    )
    return {'channels': donation_round_channel_summary(donation_round), 'groups': surplus_estimate_exposure_by_group(donation_round.rows, closeout_tally_outcomes),
            'first_scheduled': ordered[0][2] if ordered else None,
            'last_scheduled': ordered[-1][2] if ordered else None}


def donation_round_physical_readout(shelf_tag, estimate, assignment, shelf_tag_reference):
    from .physical_cost import donation_round_dispatch_evidence
    centers = tuple(scale.center for scale in shelf_tag_reference.shelf_tag_scales)
    return donation_round_dispatch_evidence(shelf_tag, estimate, assignment.propose_donation_round_line.donation_round_resource_units, centers, assignment.status != 'held')
