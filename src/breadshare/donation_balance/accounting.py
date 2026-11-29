from collections import Counter
from math import fsum

from ..settings import HIGH_FIRST, TARGET_MAX, EXPOSURE_LIMIT
from .contracts import Readout


def surplus_estimate_observed_risk(value):
    return value if HIGH_FIRST else TARGET_MAX - value


def balance_donation_round(donation_round, donation_round_capacity):
    legal = ('scheduled', 'held', 'queued')
    quantities = dict.fromkeys(legal, 0)
    assigned = []
    for line in donation_round.rows:
        if line.status not in quantities:
            raise ValueError('invalid_decision_status')
        quantities[line.status] += 1
        if line.status == 'scheduled':
            assigned.append(line.propose_donation_round_line)
    spent = sum(item.basket_units for item in assigned)
    unused = donation_round.remaining
    if unused < 0 or unused + spent != donation_round_capacity.total:
        raise ValueError('dispatch_capacity_mismatch')
    used = [0] * len(donation_round_capacity.donation_round_channels)
    places = Counter()
    for item in assigned:
        places[item.store_zone] += 1
        used = [left + right for left, right in zip(used, item.donation_round_resource_units, strict=True)]
    remainder = donation_round.donation_round_unused_channels
    protected = donation_round.donation_round_protected_units
    for offset, (ending, debit, hold, opening) in enumerate(zip(remainder, used, protected, donation_round_capacity.donation_round_channels, strict=True)):
        if ending < 0 or ending + debit + hold != opening:
            raise ValueError(f'channel_balance_mismatch:{offset}')
    if max(places.values(), default=0) > donation_round_capacity.area_limit:
        raise ValueError('area_cap_mismatch')
    return {'counts': quantities, 'capacity': donation_round_capacity.total, 'spent': spent, 'unused': unused,
            'channels_used': tuple(used), 'channels_remaining': remainder, 'reserved': protected, 'opening': donation_round_capacity.donation_round_channels}


def settle_donation_round(schedule, closeout_tally_outcomes):
    groups = {}
    matched = []
    for verdict in schedule.rows:
        note = verdict.propose_donation_round_line
        if note.key not in closeout_tally_outcomes:
            raise ValueError('outcome_not_matched')
        group = groups.setdefault(note.storefront_class, {'observed': 0, 'high_risk': 0, 'caught': 0})
        group['observed'] += 1
        outcome = surplus_estimate_observed_risk(closeout_tally_outcomes[note.key])
        if outcome >= EXPOSURE_LIMIT:
            group['high_risk'] += 1
            group['caught'] += verdict.status == 'scheduled'
            matched.append((verdict.status, outcome * note.donation_priority))
    unserved = sum(state in ('queued', 'held') for state, _ in matched)
    protected = sum(state == 'held' for state, _ in matched)
    donation_round_desk = fsum(value for state, value in matched if state == 'scheduled')
    return Readout(len(schedule.donation_round_selected()), len(matched), unserved, protected, round(donation_round_desk, 4), groups)


def donation_round_totals(donation_round):
    districts = {}
    for row in donation_round.rows:
        ticket = row.propose_donation_round_line
        item = districts.setdefault(ticket.store_zone, {'scheduled': 0, 'held': 0, 'queued': 0, 'unserved_priority': 0.0,
                                                 'spent': 0, 'channel_use': [0] * len(ticket.donation_round_resource_units)})
        item[row.status] += 1
        if row.status == 'scheduled':
            item['spent'] += ticket.basket_units
            for index, cost in enumerate(ticket.donation_round_resource_units):
                item['channel_use'][index] += cost
        elif row.status == 'queued':
            item['unserved_priority'] += ticket.donation_round_priority
    for item in districts.values():
        item['unserved_priority'] = round(item['unserved_priority'], 4)
    return dict(sorted(districts.items()))
