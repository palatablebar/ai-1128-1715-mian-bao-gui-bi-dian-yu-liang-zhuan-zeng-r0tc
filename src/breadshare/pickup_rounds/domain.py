from math import ceil

from ..settings import COHORTS



def donation_round_protected_units(donation_round_capacity):
    """保留位与调度可用位分别记账。"""
    protected = (0, 1, 1)
    return tuple(min(available, amount) for available, amount in zip(donation_round_capacity.donation_round_channels, protected, strict=True))


def donation_round_eligibility(shelf_tag, hours):
    """步行街柜只在固定时段交接且保留下班自提量。"""
    stock, pedestrian, rain = shelf_tag.values
    shop = shelf_tag.storefront_class == COHORTS[0]
    self_pickup = 6 if shop else 3
    if stock is not None and stock - self_pickup < shelf_tag.basket_units:
        return (0, 0, 0), 'prepaid_pickup_floor', '预付自提保留量不足', 1.0
    if shop and hours < 4:
        return (1, 1, 1), 'evening_handoff_closed', '步行街柜须在约定时段交接', 1.0
    return (ceil(shelf_tag.basket_units / 3), 2 if (rain or 0) >= 20 else 1, 1), None, '下班自提保留后分箱', 1.15 if (pedestrian or 0) < 80 else 1.0


def prioritize(shelf_tag, remaining, donation_round_resource_units, estimated_adverse, multiplier):
    """按保留自提后的预测剩余和有限交接距离折算，雨天夜班窗口单独扣减。"""
    risk = estimated_adverse / 91
    if not any(donation_round_resource_units):
        return .1 * shelf_tag.donation_priority
    shelf, footfall, rain = (value if value is not None else 0 for value in shelf_tag.values)
    unsold = max(0, shelf - footfall / (7 + rain / 7)) / 94
    transfer_pressure = 1 + 5 / (5 + max(0, remaining))
    return (.14 + .7 * risk + .3 * unsold) * shelf_tag.donation_priority * transfer_pressure * multiplier / (1 + .2 * donation_round_resource_units[1])
