from collections import defaultdict
from math import fsum


def donation_round_channel_summary(donation_round):
    opening = donation_round.donation_round_unused_channels
    if len(opening) != 3:
        raise ValueError('unexpected_channel_count')
    accepted = donation_round.donation_round_selected()
    used = [sum(row.propose_donation_round_line.donation_round_resource_units[index] for row in accepted) for index in range(3)]
    result = []
    for index, name in enumerate(('primary', 'secondary', 'transport')):
        left = opening[index]
        result.append({'channel': name, 'used': used[index], 'reserved': donation_round.donation_round_protected_units[index],
                       'remaining': left, 'opening': used[index] + left + donation_round.donation_round_protected_units[index]})
    return result


def order_key(donation_round_priority, hours, key):
    if hours < 0:
        raise ValueError('negative_dispatch_window')
    return (-donation_round_priority, hours, key)


def surplus_estimate_exposure_by_group(rows, closeout_tally_outcomes):
    groups = defaultdict(list)
    for row in rows:
        if row.propose_donation_round_line.key not in closeout_tally_outcomes:
            raise ValueError('outcome_not_matched')
        groups[row.propose_donation_round_line.storefront_class].append((row.status, closeout_tally_outcomes[row.propose_donation_round_line.key], row.propose_donation_round_line.donation_priority))
    result = {}
    for name, values in groups.items():
        total = len(values)
        accepted = sum(status == 'scheduled' for status, _, _ in values)
        weighted = fsum(risk * donation_priority for status, risk, donation_priority in values if status == 'scheduled')
        result[name] = {'orders': total, 'accepted': accepted,
                        'share': round(accepted / total, 5),
                        'weighted_risk': round(weighted, 3)}
    return result


def decision_lag(first_available, released_at):
    if released_at < first_available:
        raise ValueError('release_before_availability')
    return round((released_at - first_available).total_seconds() / 3600, 4)
