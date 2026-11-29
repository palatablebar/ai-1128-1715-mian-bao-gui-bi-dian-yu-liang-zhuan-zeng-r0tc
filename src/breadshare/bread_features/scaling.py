from math import floor
from statistics import median

from .contracts import Scale
from ..settings import SIGNALS


def shelf_tag_percentile(items, rank):
    if not items:
        raise ValueError('quantile_of_empty_signal')
    if not 0 <= rank <= 1:
        raise ValueError('invalid_quantile')
    ordered = sorted(items)
    offset = (len(ordered) - 1) * rank
    left = floor(offset)
    right = min(left + 1, len(ordered) - 1)
    return ordered[left] + (ordered[right] - ordered[left]) * (offset - left)


def shelf_tag_scale_for(values, field):
    name, _, low, high = field
    finite = [v for v in values if v is not None]
    if not finite:
        raise ValueError(f'training_signal_empty:{name}')
    mid = median(finite)
    spread = shelf_tag_percentile(finite, 0.75) - shelf_tag_percentile(finite, 0.25)
    spread = max(spread, (high - low) / 120)
    return Scale(mid, spread, shelf_tag_percentile(finite, 0.05), shelf_tag_percentile(finite, 0.95), len(finite))


def fit_shelf_tag_scales(shelf_tags):
    result = []
    for i, field in enumerate(SIGNALS):
        result.append(shelf_tag_scale_for((row.values[i] for row in shelf_tags), field))
    return tuple(result)


def shelf_tag_clip_scaled(normalized, high=5.0):
    return max(-high, min(high, normalized))
