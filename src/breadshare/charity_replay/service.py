from collections import defaultdict

from ..surplus_kernel.service import estimate_shelf_tag_batch
from ..settings import COHORTS, TARGET_MAX, MIN_GROUP, CLASSIFIER
from .contracts import HandoffCheckReport, HandoffCheck
from .validation import surplus_estimate_calibration_bins, surplus_estimate_metric_name, summarize


def replay_donation_round(surplus_estimate_fit, handoff_check_holdout):
    estimates = estimate_shelf_tag_batch(surplus_estimate_fit, (example.shelf_tag for example in handoff_check_holdout))
    all_pairs = []
    groups = defaultdict(list)
    for example, surplus_estimate in zip(handoff_check_holdout, estimates, strict=True):
        actual_estimate = (example.target, surplus_estimate)
        all_pairs.append(actual_estimate)
        groups[example.shelf_tag.storefront_class].append(actual_estimate)
    combined = summarize(all_pairs)
    acceptable = combined.count >= 16 and combined.surplus_estimate_error <= combined.surplus_estimate_baseline_error * 1.05
    reason = ('backcheck_ok' if acceptable else 'holdout_too_small' if combined.count < 16
              else 'baseline_better')
    if acceptable and CLASSIFIER and len({actual for actual, _ in all_pairs}) < 2:
        acceptable, reason = False, 'holdout_single_class'
    return HandoffCheckReport(combined, {group: summarize(groups[group]) for group in COHORTS},
                     surplus_estimate_calibration_bins(all_pairs), acceptable, reason, surplus_estimate_metric_name())


def review_surplus_estimate(shelf_tag, surplus_estimate, handoff_check_report):
    evidence = surplus_estimate.feature_evidence
    group = handoff_check_report.groups.get(shelf_tag.storefront_class)
    reason = None
    requires_review = False
    if not evidence.surplus_estimate_known_group or evidence.surplus_estimate_group_support < MIN_GROUP:
        reason, requires_review = 'unknown_or_sparse_cohort', True
    elif len(evidence.missing) >= 2:
        reason, requires_review = 'insufficient_readings', True
    elif len(evidence.surplus_estimate_out_of_reference) >= 2:
        reason, requires_review = 'outlying_signals', True
    elif not handoff_check_report.usable:
        reason = handoff_check_report.reason
    elif group.count >= MIN_GROUP and group.surplus_estimate_error > group.surplus_estimate_baseline_error * 1.25:
        reason = 'local_baseline_better'
    chosen = surplus_estimate.surplus_estimate_baseline if reason else surplus_estimate.value
    band = group.surplus_estimate_error_width if group and group.count >= MIN_GROUP else handoff_check_report.overall.surplus_estimate_error_width
    width = band if band is not None else TARGET_MAX
    lower, upper = max(0.0, chosen - width), min(TARGET_MAX, chosen + width)
    # Blend expected severity with the holdout-based upper scenario.
    surplus_estimate_exposure = .70 * chosen + .30 * upper if reason is None else upper
    return HandoffCheck(chosen, lower, upper, reason, requires_review, surplus_estimate_exposure)


def handoff_check_register(shelf_tags, surplus_estimates, handoff_check_report):
    result = defaultdict(lambda: {'tickets': 0, 'manual': 0, 'fallback': 0, 'flags': {}})
    for row in shelf_tags:
        decision = review_surplus_estimate(row, surplus_estimates[row.key], handoff_check_report)
        group = result[row.storefront_class]
        group['tickets'] += 1
        if decision.requires_review:
            group['manual'] += 1
        if decision.fallback is not None:
            group['fallback'] += 1
            group['flags'][decision.fallback] = group['flags'].get(decision.fallback, 0) + 1
    return dict(result)


def donation_register_eligibility(handoff_check_report):
    reasons = []
    if not handoff_check_report.usable:
        reasons.append(handoff_check_report.reason)
    if handoff_check_report.overall.count < 16:
        reasons.append('holdout_under_sixteen')
    if handoff_check_report.overall.surplus_estimate_error > handoff_check_report.overall.surplus_estimate_baseline_error:
        reasons.append('model_worse_than_historical_baseline')
    if any(group.count < MIN_GROUP for group in handoff_check_report.groups.values()):
        reasons.append('cohort_support_incomplete')
    return {'blocked': bool(reasons), 'reasons': reasons, 'metric': handoff_check_report.metric,
            'count': handoff_check_report.overall.count, 'model_loss': handoff_check_report.overall.surplus_estimate_error,
            'baseline_loss': handoff_check_report.overall.surplus_estimate_baseline_error}
