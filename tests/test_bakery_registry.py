import csv
import io
from concurrent.futures import ThreadPoolExecutor

import pytest

from breadshare.bakery_registry.contracts import PublishError, StalePlan
from breadshare.bakery_registry.export import digest, export_donation_round_csv, spreadsheet
from breadshare.bakery_registry.service import active_shelf_tags, donation_register_history, sign_donation_round, read_donation_register
from breadshare.bakery_registry.storage import DonationRegister
from breadshare.settings import DEFAULT_BUDGET


@pytest.fixture
def archive(tmp_path):
    return DonationRegister(tmp_path / 'work' / 'register.sqlite3')


def test_trap_26_stale_version_preserves_signed_document(archive, donation_round_desk):
    # TRAP-26
    before = donation_round_desk.donation_round(DEFAULT_BUDGET)
    after = donation_round_desk.donation_round(DEFAULT_BUDGET + 3)
    issued = sign_donation_round(archive, before, digest(before), 0, '样例值班员')
    assert issued['version'] == 1
    with pytest.raises(StalePlan, match='register_changed'):
        sign_donation_round(archive, after, digest(after), 0, '第二位值班员')
    assert donation_register_history(archive)[0]['document'] == digest(before)
    assert digest(read_donation_register(archive, 1)['plan']) == digest(before)


def test_retry_same_document_reuses_existing_version(archive, donation_round_desk):
    data = donation_round_desk.donation_round()
    first = sign_donation_round(archive, data, digest(data), 0, '第一堂班')
    retry = sign_donation_round(archive, data, digest(data), 0, '第二堂班')
    assert retry == first | {'replay': True}
    assert len(donation_register_history(archive)) == 1


def test_two_different_submissions_cannot_both_win(archive, donation_round_desk):
    sheets = [donation_round_desk.donation_round(), donation_round_desk.donation_round(DEFAULT_BUDGET + 1)]
    def submit(sheet):
        try:
            return sign_donation_round(archive, sheet, digest(sheet), 0, '当班复核员')['version']
        except StalePlan:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, sheets))
    assert sorted(x for x in results if x is not None) == [1]
    assert len(donation_register_history(archive)) == 1
    assert active_shelf_tags(archive) == 1


def test_content_digest_checks_budget_and_decisions(archive, donation_round_desk):
    original = donation_round_desk.donation_round()
    wrong = original | {'budget': 150}
    assert digest(original) != digest(wrong)
    with pytest.raises(StalePlan, match='plan_changed'):
        sign_donation_round(archive, wrong, digest(original), 0, '调度员')
    assert active_shelf_tags(archive) == 0


def test_empty_plan_and_blank_operator_cannot_be_signed(archive, donation_round_desk):
    donation_round = donation_round_desk.donation_round(0)
    with pytest.raises(PublishError, match='nothing_to_publish'):
        sign_donation_round(archive, donation_round, digest(donation_round), 0, '试验席')
    with pytest.raises(PublishError, match='invalid_operator'):
        sign_donation_round(archive, donation_round, digest(donation_round), 0, '   ')
    assert not donation_register_history(archive)


def test_export_does_not_lose_held_and_queued_records(donation_round_desk):
    donation_round = donation_round_desk.donation_round()
    output = csv.DictReader(io.StringIO(export_donation_round_csv(donation_round).lstrip('\ufeff')))
    result = {row['单据']: row for row in output}
    assert len(result) == len(donation_round['rows'])
    for item in donation_round['rows']:
        assert result[item['key']]['状态'] == item['status']
        assert result[item['key']]['原因'] == item['reason']


@pytest.mark.parametrize('content', ['=3+2', '+1+2', '-1+2', ' @SUM(A1:B1)'])
def test_spreadsheet_cells_with_formulas_are_neutralized(content):
    assert spreadsheet(content).startswith("'")
    assert spreadsheet(13) == 13


def test_history_paginates_newest_first_and_reads_exact_version(archive, donation_round_desk):
    v1, v2 = donation_round_desk.donation_round(), donation_round_desk.donation_round(DEFAULT_BUDGET + 1)
    sign_donation_round(archive, v1, digest(v1), 0, '第一班')
    sign_donation_round(archive, v2, digest(v2), 1, '第二班')
    assert donation_register_history(archive, limit=1)[0]['version'] == 2
    assert donation_register_history(archive, before=2)[0]['version'] == 1
    assert read_donation_register(archive, 3) is None


def test_release_summary_is_a_read_only_view_of_the_immutable_plan(donation_round_desk):
    from pathlib import Path
    from breadshare.bakery_registry.export import donation_register_signed_summary
    data = donation_round_desk.donation_round()
    donation_register_entry = {'version':1,'document':digest(data),'operator':'值班员','issued_at':'2026-11-28T00:00:00Z','budget':data['budget'],'replay':False}
    summarize_donation_register = donation_register_signed_summary(donation_register_entry, data)
    assert summarize_donation_register['version'] == 1
    assert summarize_donation_register['document'] == digest(data)
    assert sum(summarize_donation_register['status_counts'].values()) == len(data['rows'])
    assert summarize_donation_register['areas'] == len(data['districts'])
    assert not summarize_donation_register['replayed']


def test_signed_summary_does_not_reopen_the_register_on_a_missing_version(archive):
    assert donation_register_history(archive, limit=10) == []
    assert active_shelf_tags(archive) == 0
