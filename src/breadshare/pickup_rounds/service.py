from collections import Counter
from itertools import zip_longest

from .contracts import DonationRound, DonationRoundCapacity, DonationRoundLine, DonationRoundCandidate
from .domain import donation_round_eligibility, prioritize, donation_round_protected_units
from ..settings import COHORTS, MAX_AREA_SHARES


def propose_donation_round_line(shelf_tag, handoff_check, pickup_amendment_frozen_at, surplus_estimate_baseline=None):
    remaining = (shelf_tag.collection_limit - pickup_amendment_frozen_at).total_seconds() / 3600
    donation_round_resource_units, local_hold, rule, multiplier = donation_round_eligibility(shelf_tag, remaining)
    donation_round_protective_hold = ('custody_locked' if shelf_tag.label_hold else 'missing_clearance' if not shelf_tag.receipt_checked
                       else 'missed_window' if remaining <= 0 else 'requires_evidence' if handoff_check.requires_review
                       else local_hold)
    effect = handoff_check.action_risk if surplus_estimate_baseline is None else surplus_estimate_baseline
    donation_round_priority = prioritize(shelf_tag, remaining, donation_round_resource_units, effect, multiplier)
    return DonationRoundCandidate(shelf_tag.key, shelf_tag.store_zone, shelf_tag.storefront_class, donation_round_resource_units, shelf_tag.basket_units, donation_round_priority,
                  donation_round_protective_hold, rule, round(remaining, 2), shelf_tag.donation_priority)


def prepare_donation_round(donation_round_candidates, donation_round_capacity: DonationRoundCapacity):
    available = list(donation_round_capacity.donation_round_channels)
    reserve = tuple(donation_round_protected_units(donation_round_capacity))
    if len(reserve) != len(available) or any(amount > balance for balance, amount in zip(available, reserve)):
        raise ValueError('invalid_reservation')
    available = [balance - amount for balance, amount in zip(available, reserve, strict=True)]
    remaining = donation_round_capacity.total
    area_used = Counter()
    cohort_used = Counter()
    output = []
    seen = set()
    ordered = sorted(donation_round_candidates, key=lambda item: (-item.donation_round_priority, item.donation_round_hours_left, item.key))
    for item in ordered:
        if item.key in seen:
            raise ValueError('duplicate_dispatch_key')
        seen.add(item.key)
        group_limit = len(ordered) if item.storefront_class not in COHORTS else MAX_AREA_SHARES.get(item.storefront_class, len(ordered))
        if item.donation_round_hold_reason:
            row = DonationRoundLine(item, 'held', item.donation_round_hold_reason)
        elif item.basket_units > remaining:
            row = DonationRoundLine(item, 'queued', 'budget_exhausted')
        elif cohort_used[item.storefront_class] >= group_limit:
            row = DonationRoundLine(item, 'queued', 'cohort_limit')
        elif area_used[item.store_zone] >= donation_round_capacity.area_limit:
            row = DonationRoundLine(item, 'queued', 'area_limit')
        else:
            conflict = next((i for i, (cost, balance) in enumerate(zip_longest(item.donation_round_resource_units, available, fillvalue=-1)) if cost > balance), None)
            if conflict is not None:
                row = DonationRoundLine(item, 'queued', f'channel_exhausted:{conflict}')
            else:
                remaining -= item.basket_units
                available = [balance - cost for balance, cost in zip(available, item.donation_round_resource_units, strict=True)]
                cohort_used[item.storefront_class] += 1
                area_used[item.store_zone] += 1
                row = DonationRoundLine(item, 'scheduled', 'assigned')
        output.append(row)
    return DonationRound(tuple(output), remaining, tuple(available), reserve)


def scenario(donation_round_candidates, regular: DonationRoundCapacity, amended: DonationRoundCapacity):
    original, proposed = prepare_donation_round(donation_round_candidates, regular), prepare_donation_round(donation_round_candidates, amended)
    surplus_estimate_baseline = {row.propose_donation_round_line.key: row for row in original.rows}
    moved = []
    for row in proposed.rows:
        before = surplus_estimate_baseline[row.propose_donation_round_line.key]
        if (before.status, before.reason) == (row.status, row.reason):
            continue
        moved.append({'key': row.propose_donation_round_line.key, 'area': row.propose_donation_round_line.store_zone,
                      'was': before.status, 'now': row.status, 'before_reason': before.reason,
                      'new_reason': row.reason, 'demand': row.propose_donation_round_line.basket_units})
    return {
        'initial': regular.total, 'proposed': amended.total, 'changes': moved,
        'before_scheduled': len(original.donation_round_selected()), 'after_scheduled': len(proposed.donation_round_selected()),
        'in': [row['key'] for row in moved if row['now'] == 'scheduled' and row['was'] != 'scheduled'],
        'out': [row['key'] for row in moved if row['now'] != 'scheduled' and row['was'] == 'scheduled'],
    }


def donation_round_unmet(donation_round_candidates, donation_round):
    accepted = {row.propose_donation_round_line.key: row for row in donation_round.rows}
    findings = []
    for item in sorted(donation_round_candidates, key=lambda ticket: (-ticket.donation_round_priority, ticket.key)):
        if accepted[item.key].status == 'scheduled':
            continue
        for nearby in donation_round_candidates:
            if nearby.key == item.key or nearby.store_zone != item.store_zone or accepted[nearby.key].status != 'scheduled':
                continue
            if nearby.donation_round_priority > item.donation_round_priority and item.donation_round_resource_units[2] < nearby.donation_round_resource_units[2]:
                findings.append({'blocked': item.key, 'used': nearby.key, 'area': nearby.store_zone,
                                 'priority_gap': round(nearby.donation_round_priority - item.donation_round_priority, 4),
                                 'channel_gap': [used - blocked for used, blocked in zip(nearby.donation_round_resource_units, item.donation_round_resource_units)]})
                break
    return findings[:20]
