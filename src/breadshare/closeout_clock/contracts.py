from dataclasses import dataclass
from datetime import datetime, timedelta

from ..shelf_tags.contracts import ShelfTag, CloseoutTally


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

    def counts(self):
        return {
            'training': len(self.surplus_estimate_training), 'holdout': len(self.handoff_check_holdout),
            'current': len(self.active_shelf_tags), 'excluded': dict(sorted(self.excluded.items())),
        }
