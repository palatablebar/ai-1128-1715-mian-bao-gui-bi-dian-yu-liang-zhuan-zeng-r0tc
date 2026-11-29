from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DonationRoundCapacity:
    total: int
    donation_round_channels: tuple[int, ...]
    area_limit: int

    def __post_init__(self):
        if self.total < 0 or self.area_limit < 1 or any(value < 0 for value in self.donation_round_channels):
            raise ValueError('invalid_capacity')


@dataclass(frozen=True, slots=True)
class DonationRoundCandidate:
    key: str
    store_zone: str
    storefront_class: str
    donation_round_resource_units: tuple[int, ...]
    basket_units: int
    donation_round_priority: float
    donation_round_hold_reason: str | None
    rule: str
    donation_round_hours_left: float
    donation_priority: int

    def __post_init__(self):
        if len(self.donation_round_resource_units) != 3 or self.basket_units < 1 or any(cost < 0 for cost in self.donation_round_resource_units):
            raise ValueError('invalid_work_cost')


@dataclass(frozen=True, slots=True)
class DonationRoundLine:
    propose_donation_round_line: DonationRoundCandidate
    status: str
    reason: str

    def shelf_tag_reference(self):
        item = self.propose_donation_round_line
        return {
            'key': item.key, 'area': item.store_zone, 'cohort': item.storefront_class,
            'costs': item.donation_round_resource_units, 'demand': item.basket_units, 'status': self.status, 'reason': self.reason,
            'priority': round(item.donation_round_priority, 4), 'rule': item.rule, 'remaining_hours': item.donation_round_hours_left,
        }


@dataclass(frozen=True, slots=True)
class DonationRound:
    rows: tuple[DonationRoundLine, ...]
    remaining: int
    donation_round_unused_channels: tuple[int, ...]
    donation_round_protected_units: tuple[int, ...]

    def donation_round_selected(self):
        return tuple(row for row in self.rows if row.status == 'scheduled')
