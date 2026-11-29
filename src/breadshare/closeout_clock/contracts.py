from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..shelf_tags.contracts import ShelfTag, CloseoutTally
from ..settings import SIGNALS

SIGNAL_NAMES = tuple(signal[0] for signal in SIGNALS)


@dataclass(frozen=True, slots=True)
class ReadingVoid:
    """A reading that was used while training and has since been voided."""

    key: str
    donation_revision: int
    field: str = SIGNAL_NAMES[0]
    reason: str = 'reading_voided'

    def __post_init__(self):
        if not self.key or not self.key.strip():
            raise ValueError('invalid_voided_key')
        if not 1 <= self.donation_revision <= 999:
            raise ValueError('invalid_voided_revision')
        if self.field not in SIGNAL_NAMES:
            raise ValueError('invalid_voided_field')

    @property
    def shelf_tag_identity(self) -> tuple[str, int]:
        return self.key.strip(), self.donation_revision


@dataclass(frozen=True, slots=True)
class PickupAmendmentWindow:
    handoff_check_holdout_start: datetime
    handoff_check_holdout_end: datetime
    pickup_amendment_frozen_at: datetime
    embargo_hours: int

    def __post_init__(self):
        dates = (self.handoff_check_holdout_start, self.handoff_check_holdout_end, self.pickup_amendment_frozen_at)
        if any(point.utcoffset() is None for point in dates):
            raise ValueError('window_timezone_required')
        if not self.handoff_check_holdout_start < self.handoff_check_holdout_end <= self.pickup_amendment_frozen_at or self.embargo_hours < 0:
            raise ValueError('window_order')

    @property
    def surplus_estimate_fit_end(self):
        return self.handoff_check_holdout_start - timedelta(hours=self.embargo_hours)


@dataclass(frozen=True, slots=True)
class ShelfTagEvidence:
    shelf_tag: ShelfTag
    closeout_tally: CloseoutTally

    @property
    def target(self):
        return self.closeout_tally.value


@dataclass(frozen=True, slots=True)
class ShelfTagWindowedPopulation:
    surplus_estimate_training: tuple[ShelfTagEvidence, ...]
    handoff_check_holdout: tuple[ShelfTagEvidence, ...]
    active_shelf_tags: tuple[ShelfTag, ...]
    excluded: dict[str, int]
    pickup_amendment_window: PickupAmendmentWindow
    exclusion_counts: dict[str, int] = field(default_factory=dict)

    def counts(self):
        return {
            'training': len(self.surplus_estimate_training), 'holdout': len(self.handoff_check_holdout),
            'current': len(self.active_shelf_tags), 'excluded': dict(sorted(self.excluded.items())),
        }

    def voided_training(self):
        return self.exclusion_counts.get('training', 0)
