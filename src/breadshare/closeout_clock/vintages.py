from collections import defaultdict


def index_shelf_tags(shelf_tags):
    ledger = defaultdict(list)
    for item in shelf_tags:
        ledger[item.key].append(item)
    for entries in ledger.values():
        entries.sort(key=lambda item: item.donation_revision, reverse=True)
    return ledger


def shelf_tag_available_at(versions, moment, exclude=frozenset()):
    for donation_round_candidate in versions:
        if donation_round_candidate.shelf_tag_identity in exclude:
            continue
        if donation_round_candidate.bakery_received <= moment and donation_round_candidate.counted_at <= moment:
            return donation_round_candidate
    return None


def shelf_tag_first_arrival(versions):
    return min(versions, key=lambda item: (item.bakery_received, item.donation_revision))


def closeout_tally_index(closeout_tallys):
    ledger = defaultdict(list)
    for result in closeout_tallys:
        ledger[result.key, result.donation_revision].append(result)
    return {key: sorted(values, key=lambda item: (item.bakery_received, item.closeout_tally_confirmed_at, item.value))
            for key, values in ledger.items()}


def match_closeout_tally(record, results, horizon):
    donation_round_candidates = results.get(record.shelf_tag_identity)
    if donation_round_candidates is None:
        return None, 'no_receipt'
    arrived = [item for item in donation_round_candidates if item.bakery_received <= horizon]
    if not arrived:
        return None, 'late_receipt'
    valid = [item for item in arrived if item.closeout_tally_confirmed_at > record.counted_at]
    if not valid:
        return None, 'premature_receipt'
    if len({item.value for item in valid}) != 1:
        return None, 'conflicting_receipts'
    return valid[-1], None
