from collections import defaultdict
from math import fsum

from .service import estimate_shelf_tag_batch


def group_effect(surplus_estimate_fit, shelf_tags, chosen):
    rows = tuple(shelf_tags)
    if len(rows) < 4:
        raise ValueError('too_few_spot_rows')
    estimates = estimate_shelf_tag_batch(surplus_estimate_fit, (row for row in rows))
    buckets = defaultdict(list)
    for row, estimate in zip(rows, estimates, strict=True):
        buckets[row.storefront_class].append(estimate.value - estimate.surplus_estimate_baseline)
    result = []
    for storefront_class in sorted(buckets):
        values = buckets[storefront_class]
        result.append({'cohort': storefront_class, 'rows': len(values), 'mean_shift': round(fsum(values) / len(values), 5)})
    ordered = {entry['cohort']: entry for entry in result}
    if chosen not in ordered:
        raise ValueError('unknown_spot_group')
    return {'chosen': chosen, 'groups': result, 'completed': ordered[chosen]['rows'] >= 2}
