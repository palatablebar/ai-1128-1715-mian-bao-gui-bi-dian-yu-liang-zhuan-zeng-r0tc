from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ShelfTag:
    key: str
    donation_revision: int
    store_zone: str
    storefront_class: str
    counted_at: datetime
    bakery_received: datetime
    collection_limit: datetime
    values: tuple[float | None, ...]
    basket_units: int
    donation_priority: int
    label_hold: bool
    receipt_checked: bool
    closeout_round: str

    @property
    def shelf_tag_identity(self) -> tuple[str, int]:
        return self.key, self.donation_revision


@dataclass(frozen=True, slots=True)
class CloseoutTally:
    key: str
    donation_revision: int
    closeout_tally_confirmed_at: datetime
    bakery_received: datetime
    value: float


@dataclass(frozen=True, slots=True)
class ShelfTagRejection:
    line: int
    key: str
    reason: str


@dataclass(frozen=True, slots=True)
class ShelfTagIntake:
    records: tuple[ShelfTag, ...]
    shelf_tag_rejections: tuple[ShelfTagRejection, ...]
    shelf_tag_retries: int = 0
