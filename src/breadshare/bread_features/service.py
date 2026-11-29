from collections import Counter

from .contracts import ShelfTagFeatureVector, ShelfTagFeatureReference
from .scaling import fit_shelf_tag_scales, shelf_tag_clip_scaled
from .indicators import DERIVED_SIGNALS, derived_profile
from ..settings import SIGNALS, COHORTS


def fit_shelf_tag_reference(shelf_tags) -> ShelfTagFeatureReference:
    rows = tuple(shelf_tags)
    if len(rows) < 12:
        raise ValueError('too_few_training_tickets')
    names = tuple(signal[0] for signal in SIGNALS)
    out = (*names, *(f'missing:{name}' for name in names),
           *(item[0] for item in DERIVED_SIGNALS),
           *(f'cohort:{name}' for name in COHORTS))
    return ShelfTagFeatureReference(fit_shelf_tag_scales(rows), dict(Counter(r.storefront_class for r in rows)), out)


def describe_surplus_estimate_inputs(shelf_tag_reference: ShelfTagFeatureReference):
    return {
        'cohort_support': shelf_tag_reference.support,
        'feature_order': shelf_tag_reference.names,
        'training_bounds': {
            name: {'center': stats.center, 'scale': stats.span, 'p05': stats.lower,
                   'p95': stats.upper, 'nonmissing': stats.nonmissing}
            for (name, *_), stats in zip(SIGNALS, shelf_tag_reference.shelf_tag_scales, strict=True)
        },
    }


def encode_shelf_tag(shelf_tag_reference: ShelfTagFeatureReference, shelf_tag, replacement=None):
    values = list(shelf_tag.values)
    if replacement is not None:
        index, value = replacement
        values[index] = value
    normalized = []
    missing = []
    beyond = []
    shelf_tag_missing_flags = []
    for item, scale, (name, *_) in zip(values, shelf_tag_reference.shelf_tag_scales, SIGNALS, strict=True):
        if item is None:
            missing.append(name)
            normalized.append(0.0)
            shelf_tag_missing_flags.append(1.0)
        else:
            normalized.append(shelf_tag_clip_scaled(scale.position(item)))
            shelf_tag_missing_flags.append(0.0)
            if not scale.covers(item):
                beyond.append(name)
    interactions = [trace['feature'] for trace in derived_profile(shelf_tag_reference.shelf_tag_scales, values)]
    known = shelf_tag.storefront_class in shelf_tag_reference.support
    cohort_encoding = [float(known and shelf_tag.storefront_class == name) for name in COHORTS]
    return ShelfTagFeatureVector(tuple([*normalized, *shelf_tag_missing_flags, *interactions, *cohort_encoding]), tuple(missing), tuple(beyond), known,
                    shelf_tag_reference.support.get(shelf_tag.storefront_class, 0))


def drift_report(surplus_estimate_training, active_shelf_tags):
    from .drift import population
    return population((pair.shelf_tag for pair in surplus_estimate_training), active_shelf_tags)


def dispersion_report(shelf_tag_population):
    from .dispersion import target_spread
    labels = {pair.shelf_tag.storefront_class for pair in shelf_tag_population.surplus_estimate_training}
    spread = target_spread(shelf_tag_population.surplus_estimate_training)
    return {'support': len(shelf_tag_population.surplus_estimate_training), 'total_groups': len(labels),
            'groups': {name: {'value': value, 'supported': name in labels} for name, value in sorted(spread.items())}}


def explain_indicators(shelf_tag_reference, shelf_tag):
    return derived_profile(shelf_tag_reference.shelf_tag_scales, shelf_tag.values)
