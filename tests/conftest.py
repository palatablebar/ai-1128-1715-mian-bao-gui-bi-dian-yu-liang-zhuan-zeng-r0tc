import pytest
from dataclasses import replace

from breadshare.workflow import DonationRoundDesk


@pytest.fixture(scope='session')
def donation_round_desk():
    return DonationRoundDesk()


@pytest.fixture
def visible(donation_round_desk):
    return next(iter(donation_round_desk.active_shelf_tags.values()))


@pytest.fixture
def donation_round_eligible(donation_round_desk):
    return next(donation_round_desk.active_shelf_tags[item['key']] for item in donation_round_desk.donation_round()['rows'] if item['status'] == 'scheduled')
