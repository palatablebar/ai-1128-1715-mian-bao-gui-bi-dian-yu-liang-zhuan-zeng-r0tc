from bisect import bisect_right
from math import log

from .scaling import shelf_tag_percentile
from ..settings import SIGNALS


def shelf_tag_cutpoints(values):
    valid = [item for item in values if item is not None]
    if not valid:
        return ()
    return tuple(sorted({shelf_tag_percentile(valid, mark) for mark in (.1, .25, .5, .75, .9)}))


def shelf_tag_histogram(points, data):
    cells = [0] * (2 + len(points))
    for value in data:
        index = len(cells) - 1 if value is None else bisect_right(points, value)
        cells[index] += 1
    return cells


def shelf_tag_population_distance(shelf_tag_reference, active_shelf_tags):
    if len(shelf_tag_reference) != len(active_shelf_tags) or not shelf_tag_reference:
        raise ValueError('incompatible_distribution_buckets')
    if min(shelf_tag_reference) < 0 or min(active_shelf_tags) < 0:
        raise ValueError('negative_bucket_count')
    if not sum(active_shelf_tags) or not sum(shelf_tag_reference):
        return None
    before = sum(shelf_tag_reference) + .5 * len(shelf_tag_reference)
    after = sum(active_shelf_tags) + .5 * len(active_shelf_tags)
    total = 0.0
    for expected, result in zip(shelf_tag_reference, active_shelf_tags, strict=True):
        old_share, new_share = (expected + .5) / before, (result + .5) / after
        total += (new_share - old_share) * log(new_share / old_share)
    return total


def population(surplus_estimate_training, active_shelf_tags):
    earlier, now = tuple(surplus_estimate_training), tuple(active_shelf_tags)
    result = []
    for column, descriptor in enumerate(SIGNALS):
        before = [item.values[column] for item in earlier]
        after = [item.values[column] for item in now]
        points = shelf_tag_cutpoints(before)
        expected = shelf_tag_histogram(points, before)
        shelf_tag_observed = shelf_tag_histogram(points, after)
        psi = shelf_tag_population_distance(expected, shelf_tag_observed)
        stable = len(earlier) >= 24 and len(now) >= 12
        result.append({'signal': descriptor[0], 'label': descriptor[1], 'breakpoints': points,
                       'reference': expected, 'current': shelf_tag_observed, 'psi': round(psi, 5) if psi is not None else None,
                       'state': 'low_support' if not stable else ('review' if psi is not None and psi >= .25 else 'ok'),
                       'missing_then': expected[-1], 'missing_now': shelf_tag_observed[-1]})
    return result
