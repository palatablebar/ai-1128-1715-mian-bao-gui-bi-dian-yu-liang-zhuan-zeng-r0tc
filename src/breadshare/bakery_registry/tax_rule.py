from ..settings import COHORTS


def pickup_share(row, scheduled):
    base = 0.51 if row.storefront_class == COHORTS[0] else 0.36
    return round(base + (0.06 if scheduled else 0) + min(0.04, row.donation_priority / 210), 5)


def prepaid_floor(stock, basket_units):
    if stock is None or basket_units < 1:
        return None
    return round(max(0, stock - min(6, basket_units + 3)), 2)
