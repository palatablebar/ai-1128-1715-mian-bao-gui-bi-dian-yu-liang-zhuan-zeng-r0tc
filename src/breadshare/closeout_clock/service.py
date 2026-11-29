from collections import Counter
from datetime import timedelta

from .contracts import ShelfTagWindowedPopulation, ShelfTagEvidence, PickupAmendmentWindow
from .vintages import index_shelf_tags, shelf_tag_first_arrival, match_closeout_tally, closeout_tally_index, shelf_tag_available_at
from ..settings import HISTORIC_SNAPSHOT_HOURS


def reconstruct_shelf_tag_history(shelf_tags, closeout_tallys, pickup_amendment_window: PickupAmendmentWindow, voided_readings=None):
    ticket_history = index_shelf_tags(shelf_tags)
    calendar = {key: shelf_tag_first_arrival(stream) for key, stream in ticket_history.items()}
    receipt_index = closeout_tally_index(closeout_tallys)
    voided = {void.shelf_tag_identity for void in (voided_readings or ())}
    donation_round_eligible = {'training': [], 'holdout': [], 'current': []}
    voided_training = 0
    exclusions = Counter()
    for key in sorted(calendar):
        origin = calendar[key]
        versions = ticket_history[key]
        if any(packet.closeout_round != origin.closeout_round for packet in versions):
            exclusions['mixed_phase_revision'] += 1
            continue
        if origin.closeout_round == 'current':
            last_available = shelf_tag_available_at(versions, pickup_amendment_window.pickup_amendment_frozen_at,
                                                    exclude=voided)
            if last_available is None:
                exclusions['voided_reading' if any(packet.shelf_tag_identity in voided for packet in versions)
                           else 'future_ticket'] += 1
                continue
            donation_round_eligible['current'].append(last_available)
            continue
        time = origin.counted_at
        if time < pickup_amendment_window.surplus_estimate_fit_end:
            bucket, stop = 'training', pickup_amendment_window.surplus_estimate_fit_end
        elif pickup_amendment_window.handoff_check_holdout_start <= time < pickup_amendment_window.handoff_check_holdout_end:
            bucket, stop = 'holdout', pickup_amendment_window.handoff_check_holdout_end
        else:
            exclusions['embargo' if time < pickup_amendment_window.handoff_check_holdout_start else 'outside_backcheck'] += 1
            continue
        dispatch_point = origin.counted_at + timedelta(hours=HISTORIC_SNAPSHOT_HOURS)
        closed_copy = shelf_tag_available_at(versions, min(dispatch_point, stop))
        if closed_copy is None:
            exclusions['snapshot_absent'] += 1
            continue
        if closed_copy.shelf_tag_identity in voided:
            # The snapshot revision used the voided reading. Drop the sample instead of
            # substituting the later correction, which was not visible at prediction time.
            exclusions['voided_reading'] += 1
            if bucket == 'training':
                voided_training += 1
            continue
        response, problem = match_closeout_tally(closed_copy, receipt_index, stop)
        if problem:
            exclusions[problem] += 1
            continue
        donation_round_eligible[bucket].append(ShelfTagEvidence(closed_copy, response))
    order = lambda example: (example.shelf_tag.counted_at, example.shelf_tag.key)
    surplus_estimate_training = tuple(sorted(donation_round_eligible['training'], key=order))
    verification = tuple(sorted(donation_round_eligible['holdout'], key=order))
    return ShelfTagWindowedPopulation(surplus_estimate_training, verification, tuple(donation_round_eligible['current']), dict(exclusions),
                                      pickup_amendment_window, exclusion_counts={'training': voided_training})


def trace_pickup_amendment(shelf_tag_population: ShelfTagWindowedPopulation, key: str):
    for role, items in [('training', shelf_tag_population.surplus_estimate_training), ('holdout', shelf_tag_population.handoff_check_holdout)]:
        for pair in items:
            if pair.shelf_tag.key == key:
                return {
                    'role': role, 'revision': pair.shelf_tag.donation_revision,
                    'snapshot_received': pair.shelf_tag.bakery_received.isoformat(),
                    'receipt_received': pair.closeout_tally.bakery_received.isoformat(),
                    'known_target': pair.target,
                }
    for item in shelf_tag_population.active_shelf_tags:
        if item.key == key:
            return {'role': 'current', 'revision': item.donation_revision, 'snapshot_received': item.bakery_received.isoformat()}
    return None


def shelf_tag_offered_versions(shelf_tag_population, shelf_tags, key):
    donation_round_selected = trace_pickup_amendment(shelf_tag_population, key)
    events = []
    for row in sorted((r for r in shelf_tags if r.key == key), key=lambda item: (item.bakery_received, item.donation_revision)):
        if row.bakery_received > shelf_tag_population.pickup_amendment_window.pickup_amendment_frozen_at:
            continue
        events.append({'revision': row.donation_revision, 'received_at': row.bakery_received.isoformat(),
                       'observed_at': row.counted_at.isoformat(), 'locked': row.label_hold,
                       'selected': donation_round_selected is not None and donation_round_selected['revision'] == row.donation_revision})
    return events


def shelf_tag_dispatch_history(shelf_tag_population, shelf_tags, store_zone, limit=18):
    if limit < 1 or limit > 50:
        raise ValueError('invalid_history_limit')
    candidates = sorted((row for row in shelf_tags if row.closeout_round == 'history' and row.store_zone == store_zone),
                        key=lambda row: row.counted_at, reverse=True)
    rows = []
    for row in candidates[:limit]:
        known = next((pair for pair in (*shelf_tag_population.surplus_estimate_training, *shelf_tag_population.handoff_check_holdout) if pair.shelf_tag.key == row.key), None)
        rows.append({'key': row.key, 'observed_at': row.counted_at.isoformat(),
                     'revision': row.donation_revision, 'status': 'matured' if known else 'waiting_evidence',
                     'cohort': row.storefront_class, 'impact': row.donation_priority})
    return {'area': store_zone, 'rows': rows}


def compare_pickup_amendments(first, second):
    if first.key != second.key:
        raise ValueError('different_work_orders')
    if second.donation_revision <= first.donation_revision:
        raise ValueError('revision_not_forward')
    def tracked(ticket):
        return {'area': ticket.store_zone, 'cohort': ticket.storefront_class, 'demand': ticket.basket_units, 'impact': ticket.donation_priority,
                'locked': ticket.label_hold, 'clearance': ticket.receipt_checked, 'phase': ticket.closeout_round}
    prior, later = tracked(first), tracked(second)
    differences = [{'field': field, 'before': initial, 'after': later[field]}
                   for field, initial in prior.items() if initial != later[field]]
    if first.values != second.values:
        differences.append({'field': 'readings', 'before': len(first.values), 'after': len(second.values)})
    created, shelf_tag_received = second.counted_at - first.counted_at, second.bakery_received - first.bakery_received
    return {'key': first.key, 'from': first.donation_revision, 'to': second.donation_revision, 'changes': differences,
            'observed_gap_hours': round(created.total_seconds() / 3600, 6),
            'received_gap_hours': round(shelf_tag_received.total_seconds() / 3600, 6),
            'corrects_after_entry': shelf_tag_received > created}
