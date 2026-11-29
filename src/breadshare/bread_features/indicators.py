from math import isfinite

from .scaling import shelf_tag_clip_scaled

DERIVED_SIGNALS = (('shelf_turn_pressure', '受降雨影响的每件商品有效客流', (0, 1, 2)), ('low_traffic_leftovers', '按客流和降雨折算的预计留存压力', (0, 1, 2)))


def _indicators(values):
    on_hand, passers, weather = values
    shelf_turn_pressure = passers / (on_hand * (1 + weather / 42))
    low_traffic_leftovers = on_hand / (1 + passers / (50 + weather))
    return shelf_turn_pressure, low_traffic_leftovers


def derived_profile(shelf_tag_scales, values):
    centers = tuple(scale.center for scale in shelf_tag_scales)
    filled = tuple(center if raw is None else raw for raw, center in zip(values, centers, strict=True))
    raw_indicators = _indicators(filled)
    reference_indicators = _indicators(centers)
    width = 125
    return tuple({'signal': name, 'label': label, 'value': round(value, 5),
                   'uses_imputation': any(values[index] is None for index in indices),
                   'feature': shelf_tag_clip_scaled((value - center) / max(minimum_width, abs(center)))}
                 for (name, label, indices), value, center, minimum_width in zip(
                     DERIVED_SIGNALS, raw_indicators, reference_indicators, (width / 6, .5), strict=True)
                 if isfinite(value))
