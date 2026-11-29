from collections import defaultdict
from math import isfinite
from statistics import fmean, median

import numpy as np

from ..bread_features.service import encode_shelf_tag, fit_shelf_tag_reference
from ..settings import CLASSIFIER, SIGNALS, TARGET_MAX
from .contracts import SurplusEstimateFit, SurplusEstimate
from .estimator import fit_surplus_estimate_estimator


def historical_reference(closeout_tally_outcomes):
    return median(closeout_tally_outcomes)


def fit(shelf_tag_history):
    pairs = tuple(shelf_tag_history)
    if len(pairs) < 24:
        raise ValueError('insufficient_fit_history')
    shelf_tag_reference = fit_shelf_tag_reference(pair.shelf_tag for pair in pairs)
    closeout_tally_outcomes = [pair.target for pair in pairs]
    if CLASSIFIER and len(set(closeout_tally_outcomes)) < 2:
        raise ValueError('single_class_history')
    if not all(isfinite(value) and 0 <= value <= TARGET_MAX for value in closeout_tally_outcomes):
        raise ValueError('outcome_outside_target')
    pooled = historical_reference(closeout_tally_outcomes)
    grouped = defaultdict(list)
    for pair in pairs:
        grouped[pair.shelf_tag.storefront_class].append(pair.target)
    baselines = {group: (historical_reference(values) * len(values) + 6 * pooled) / (len(values) + 6)
                 for group, values in grouped.items()}
    matrix = np.asarray([encode_shelf_tag(shelf_tag_reference, pair.shelf_tag).vector for pair in pairs], dtype=float)
    surplus_estimate_model = fit_surplus_estimate_estimator(matrix, np.asarray(closeout_tally_outcomes))
    return SurplusEstimateFit(surplus_estimate_model, shelf_tag_reference, pooled, baselines, len(pairs))


def bulk(surplus_estimate_fit, entries):
    array = np.asarray(entries, dtype=float)
    surplus_estimate = surplus_estimate_fit.surplus_estimate_estimator.predict_proba(array)[:, 1] if CLASSIFIER else surplus_estimate_fit.surplus_estimate_estimator.predict(array)
    return np.clip(surplus_estimate, 0, TARGET_MAX).tolist()


def estimate_shelf_tag(surplus_estimate_fit, shelf_tag, attribution=False):
    actual = encode_shelf_tag(surplus_estimate_fit.shelf_tag_reference, shelf_tag)
    variants = [actual.vector]
    if attribution:
        for index, scale in enumerate(surplus_estimate_fit.shelf_tag_reference.shelf_tag_scales):
            variants.append(encode_shelf_tag(surplus_estimate_fit.shelf_tag_reference, shelf_tag, (index, scale.center)).vector)
    predicted, *counterfactual = bulk(surplus_estimate_fit, variants)
    if not isfinite(predicted):
        raise ValueError('nonfinite_prediction')
    differences = [(signal[1], predicted - result) for signal, result in zip(SIGNALS, counterfactual)]
    ordered = tuple(sorted(differences, key=lambda item: (-abs(item[1]), item[0])))
    return SurplusEstimate(shelf_tag.key, predicted, surplus_estimate_fit.baseline_for(shelf_tag.storefront_class), actual, ordered)


def estimate_shelf_tag_batch(surplus_estimate_fit, shelf_tags):
    rows = tuple(shelf_tags)
    if not rows:
        return ()
    encodings = [encode_shelf_tag(surplus_estimate_fit.shelf_tag_reference, shelf_tag) for shelf_tag in rows]
    values = bulk(surplus_estimate_fit, [item.vector for item in encodings])
    return tuple(SurplusEstimate(row.key, value, surplus_estimate_fit.baseline_for(row.storefront_class), shelf_tag_vector, ())
                 for row, value, shelf_tag_vector in zip(rows, values, encodings, strict=True))


def surplus_estimate_sensitivity(surplus_estimate_fit, shelf_tag, fractions=(.1, .25)):
    from .sensitivity import signed_perturbations, summarize_perturbation
    base = estimate_shelf_tag(surplus_estimate_fit, shelf_tag).value
    result = []
    for field, shelf_tag_observed, raw_probes, probes in signed_perturbations(shelf_tag, surplus_estimate_fit.shelf_tag_reference, fractions):
        variations = estimate_shelf_tag_batch(surplus_estimate_fit, probes)
        result.append({'signal': field, **summarize_perturbation(base, variations, raw_probes, fractions, shelf_tag_observed)})
    return {'key': shelf_tag.key, 'base': base, 'signals': result}


def spot_effect(surplus_estimate_fit, shelf_tags, chosen):
    from .spotcheck import group_effect
    return group_effect(surplus_estimate_fit, shelf_tags, chosen)


def worst_cases(surplus_estimate_fit, handoff_check_holdout, limit=6):
    if not 1 <= limit <= 20:
        raise ValueError('invalid_failure_limit')
    rows = []
    for pair in handoff_check_holdout:
        result = estimate_shelf_tag(surplus_estimate_fit, pair.shelf_tag)
        error = abs(result.value - pair.target)
        surplus_estimate_baseline = abs(result.surplus_estimate_baseline - pair.target)
        if error > surplus_estimate_baseline:
            rows.append({'key': pair.shelf_tag.key, 'cohort': pair.shelf_tag.storefront_class,
                         'estimate': round(result.value, 3), 'baseline': round(result.surplus_estimate_baseline, 3),
                         'residual': round(result.value - pair.target, 3), 'miss': round(error, 3)})
    return sorted(rows, key=lambda row: (-row['miss'], row['key']))[:limit]
