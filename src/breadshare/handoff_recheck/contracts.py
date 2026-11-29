from dataclasses import dataclass
from datetime import datetime

from ..settings import SIGNALS

SIGNAL_NAMES = tuple(signal[0] for signal in SIGNALS)


class RecheckError(ValueError):
    pass


class HandoffError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class HandoffReceipt:
    """A confirmed handoff against the original signed revision."""

    key: str
    donation_revision: int
    received_at: datetime
    value: float | None = None

    def __post_init__(self):
        if not self.key or not self.key.strip():
            raise ValueError('invalid_handoff_key')
        if not 1 <= self.donation_revision <= 999:
            raise ValueError('invalid_handoff_revision')
        if self.received_at.utcoffset() is None:
            raise ValueError('handoff_timezone_required')
        if self.value is not None and self.value < 0:
            raise ValueError('invalid_handoff_value')


@dataclass(frozen=True, slots=True)
class SignedCapability:
    """What the original signed version said a shelf could still hand over."""

    key: str
    area: str
    cohort: str
    revision: int
    status: str
    reason: str
    forecast: float
    lower: float
    upper: float
    demand: int
    costs: tuple[int, ...]
    hours_left: float
    handoff_pieces: float

    @property
    def slot_committed(self):
        return self.status == 'scheduled'

    def evidence(self):
        return {
            'revision': self.revision, 'status': self.status, 'reason': self.reason,
            'forecast': round(self.forecast, 4), 'lower': round(self.lower, 4), 'upper': round(self.upper, 4),
            'demand': self.demand, 'costs': list(self.costs), 'remaining_hours': self.hours_left,
            'handoff_pieces': round(self.handoff_pieces, 4),
        }


def signed_capability(row):
    """Read the forecast, interval and capacity evidence already frozen in the signed plan."""
    quantities = (row.get('operational_evidence') or {}).get('quantities') or {}
    pieces = quantities.get('sealed_donation_pieces')
    if pieces is None:
        pieces = row['forecast']
    return SignedCapability(
        key=row['key'], area=row['area'], cohort=row['cohort'], revision=row['revision'],
        status=row['status'], reason=row['reason'], forecast=row['forecast'], lower=row['lower'], upper=row['upper'],
        demand=row['demand'], costs=tuple(row['costs']), hours_left=row['remaining_hours'],
        handoff_pieces=pieces,
    )


def match_handoff(receipts, key, revision):
    """A handoff settles the shelf only when it is recorded against the signed revision."""
    for receipt in receipts:
        if receipt.key == key and receipt.donation_revision == revision:
            return receipt
    return None


def capability_problem(estimate, demand):
    """Return why a still-unhanded shelf should not be dispatched, or None if it can."""
    if estimate.requires_review:
        return estimate.fallback or 'requires_evidence'
    if estimate.chosen <= 0:
        return 'no_remaining_stock'
    # Judge on the conservative floor of the re-estimate, so a pickup is not sent out
    # merely because the point forecast looks generous.
    if estimate.lower < demand:
        return 'conservative_floor_below_demand'
    return None


def recheck_evidence(desk, signed, receipt):
    """Build one shelf's recheck record from the retrained desk and its original ledger."""
    shelf_tag = desk.active_shelf_tags.get(signed.key)
    verdict = {'key': signed.key, 'area': signed.area, 'cohort': signed.cohort,
               'signed': signed.evidence(), 'slot_committed': signed.slot_committed}
    if receipt is not None:
        verdict.update({
            'decision': 'settled', 'reason': 'handoff_confirmed', 'can_handoff': True, 'reassignable': False,
            'settled': {'handoff_pieces': round(signed.handoff_pieces, 4), 'demand': signed.demand,
                        'receipt_value': receipt.value, 'received_at': receipt.received_at.isoformat()},
        })
        return verdict
    if not signed.slot_committed:
        # No channel position was committed, so a hold or queue is left exactly as signed.
        verdict.update({'decision': 'unchanged', 'reason': signed.reason, 'can_handoff': None, 'reassignable': False})
        return verdict
    if shelf_tag is None:
        verdict.update({'decision': 'withdrawn', 'reason': 'reading_voided', 'can_handoff': False,
                        'reassignable': False, 'reestimated': None})
        return verdict
    estimate = desk.forecasts[signed.key]
    problem = capability_problem(estimate, shelf_tag.basket_units)
    verdict.update({
        'decision': 'retained' if problem is None else 'withdrawn',
        'reason': 'surplus_covers_demand' if problem is None else problem,
        'can_handoff': problem is None, 'reassignable': False,
        'reestimated': {
            'revision': shelf_tag.donation_revision, 'forecast': round(estimate.chosen, 4),
            'lower': round(estimate.lower, 4), 'upper': round(estimate.upper, 4),
            'demand': shelf_tag.basket_units, 'fallback': estimate.fallback,
            'requires_review': estimate.requires_review,
            'delta': round(estimate.chosen - signed.forecast, 4),
        },
    })
    return verdict


def summarize(dispositions):
    counts = {'settled': 0, 'retained': 0, 'withdrawn': 0, 'unchanged': 0}
    for entry in dispositions:
        counts[entry['decision']] = counts.get(entry['decision'], 0) + 1
    withdrawn_slots = sum(entry['decision'] == 'withdrawn' and entry['slot_committed'] for entry in dispositions)
    return {**counts, 'withdrawn_slots': withdrawn_slots,
            'reassignable_withdrawals': sum(entry['decision'] == 'withdrawn' and entry['reassignable']
                                            for entry in dispositions)}
