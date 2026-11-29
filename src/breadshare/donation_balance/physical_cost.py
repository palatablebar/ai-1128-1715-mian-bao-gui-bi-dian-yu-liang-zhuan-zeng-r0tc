from ..settings import COHORTS

from ..settings import SIGNALS


def physical_projection(shelf_tag, surplus_estimate, donation_round_channels, centers=(48.0, 129.0, 21.0)):
    shelf_tags = tuple(value if value is not None else fallback for value, fallback in zip(shelf_tag.values, centers, strict=True))
    shelf, visitors, rain_mm = shelf_tags
    cohort_index = COHORTS.index(shelf_tag.storefront_class) if shelf_tag.storefront_class in COHORTS else -1
    protected = 6 if cohort_index == 0 else 3
    shrinkage_allowance = min(shelf, visitors / (7 + rain_mm / 7))
    available = min(surplus_estimate, max(0, shelf - protected - shrinkage_allowance))
    return {'sealed_donation_pieces': available, 'prepaid_pieces_held': protected,
            'walkup_pieces_holdback': shrinkage_allowance, 'handoff_baskets': donation_round_channels[0]}


def donation_round_dispatch_evidence(shelf_tag, surplus_estimate, assigned, centers, enabled=True):
    """Return the native proof attached to a decision and its immutable release."""
    substituted = tuple(spec[1] for value, spec in zip(shelf_tag.values, SIGNALS, strict=True) if value is None)
    if not enabled:
        physical = {}
    else:
        physical = physical_projection(shelf_tag, surplus_estimate, assigned, centers)
    return {'name': '闭店转赠容量', 'unit': '件', 'missing_inputs': substituted,
             'quantities': {metric: round(quantity, 4) for metric, quantity in physical.items()}}
