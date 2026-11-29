def freshness(readings):
    """Bakery surplus is a closing-time observation, not the earlier production label."""
    result = {'within_hour': [], 'late': []}
    for row in readings:
        if row.phase != 'current':
            continue
        lag = (row.received_at - row.observed_at).total_seconds() / 3600
        bucket = 'within_hour' if lag <= 1 else 'late'
        result[bucket].append({'key': row.key, 'lag_hours': round(lag, 3)})
    return result


def pastry_ledger(rows):
    """Donation crates and counter stock have separate capacity, though both carry bread."""
    ledger = {}
    for item in rows:
        area = ledger.setdefault(item['area'], {'scheduled': 0, 'held': 0, 'queued': 0, 'units': 0})
        area[item['status']] += 1
        if item['status'] == 'scheduled':
            area['units'] += item['demand']
    return ledger
