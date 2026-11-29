from dataclasses import replace
from datetime import timedelta

import pytest

from breadshare.closeout_clock.contracts import ReadingVoid
from breadshare.handoff_recheck.contracts import HandoffReceipt, match_handoff
from breadshare.handoff_recheck.service import RecheckError, run_recheck
from breadshare.handoff_recheck.storage import RecheckStore, recheck_fingerprint
from breadshare.workflow import DonationRoundDesk


def signed_plan(desk, archive, budget=17):
    from breadshare.bakery_registry.export import digest
    from breadshare.bakery_registry.service import sign_donation_round
    plan = desk.donation_round(budget)
    signed = sign_donation_round(archive, plan, digest(plan), 0, '签发值班员')
    return signed, plan


@pytest.fixture
def reviewed(tmp_path, donation_round_desk):
    from breadshare.bakery_registry.storage import DonationRegister
    archive = DonationRegister(tmp_path / 'register.sqlite3')
    store = RecheckStore(tmp_path / 'recheck.sqlite3')
    signed, plan = signed_plan(donation_round_desk, archive)
    return donation_round_desk, archive, store, signed, plan


def training_void(desk, position=5):
    pair = desk.shelf_tag_population.surplus_estimate_training[position]
    return ReadingVoid(pair.shelf_tag.key, pair.shelf_tag.donation_revision)


def scheduled_key(plan):
    return next(row['key'] for row in plan['rows'] if row['status'] == 'scheduled')


def test_voided_training_revision_is_dropped_and_model_retrained(reviewed):
    desk, archive, store, signed, plan = reviewed
    void = training_void(desk)
    reviewed_desk = DonationRoundDesk(voided_readings=(void,))
    assert reviewed_desk.shelf_tag_population.counts()['training'] == desk.shelf_tag_population.counts()['training'] - 1
    assert reviewed_desk.shelf_tag_population.voided_training() == 1
    assert reviewed_desk.shelf_tag_population.excluded['voided_reading'] == 1
    assert reviewed_desk.surplus_estimate_model.surplus_estimate_training_size == desk.surplus_estimate_model.surplus_estimate_training_size - 1
    # A voided sample is removed, not replaced by a later visible revision.
    assert all(pair.shelf_tag.shelf_tag_identity != void.shelf_tag_identity
               for pair in reviewed_desk.shelf_tag_population.surplus_estimate_training)


def test_recheck_reads_the_original_signed_version_and_keeps_deployed_handoffs(reviewed):
    desk, archive, store, signed, plan = reviewed
    void = training_void(desk)
    handoff_key = scheduled_key(plan)
    receipt = HandoffReceipt(handoff_key, 1, desk.pickup_amendment_window.pickup_amendment_frozen_at + timedelta(hours=1), 21.5)
    result = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (void,), (receipt,), '复核员')
    dispositions = {row['key']: row for row in result['report']['observed']['dispositions']}
    settled = dispositions[handoff_key]
    assert settled['decision'] == 'settled'
    assert settled['reason'] == 'handoff_confirmed'
    assert settled['settled']['receipt_value'] == 21.5
    assert settled['signed']['revision'] == 1
    # Everything handed over is settled from the original ledger, never re-decided by the new model.
    assert result['report']['observed']['settlement']['settled_handoffs'] == 1


def test_handoff_for_a_later_revision_does_not_settle_the_signed_shelf(reviewed):
    desk, archive, store, signed, plan = reviewed
    key = scheduled_key(plan)
    wrong_revision = HandoffReceipt(key, 2, desk.pickup_amendment_window.pickup_amendment_frozen_at, None)
    result = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (), (wrong_revision,), '复核员')
    row = next(item for item in result['report']['observed']['dispositions'] if item['key'] == key)
    assert row['decision'] != 'settled'
    assert match_handoff((wrong_revision,), key, 1) is None


def test_retained_shelf_survives_a_whole_order_pause(reviewed):
    desk, archive, store, signed, plan = reviewed
    result = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (), (), '复核员')
    rows = [item for item in result['report']['observed']['dispositions'] if item['slot_committed']]
    assert rows and all(item['decision'] in {'retained', 'withdrawn'} for item in rows)
    # The recheck judges each shelf, not the whole batch: shelves whose surplus still covers
    # pickup are retained even though the reading was voided.
    assert any(item['decision'] == 'retained' for item in rows)
    assert result['report']['model_validated'] is True


def test_insufficient_prediction_withdraws_the_slot(reviewed):
    desk, archive, store, signed, plan = reviewed
    key = scheduled_key(plan)
    unknown = ReadingVoid(key, 1, 'on_hand')
    result = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (unknown,), (), '复核员')
    row = next(item for item in result['report']['observed']['dispositions'] if item['key'] == key)
    assert row['decision'] == 'withdrawn'
    assert row['reason'] == 'reading_voided'
    assert row['signed']['status'] == 'scheduled'
    assert result['report']['withdrawals']['notices'][0]['key'] == key


def test_withdrawn_slot_is_quarantined_and_not_reassigned(reviewed):
    desk, archive, store, signed, plan = reviewed
    key = scheduled_key(plan)
    result = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'],
                         (ReadingVoid(key, 1),), (), '复核员')
    notice = result['report']['withdrawals']['notices'][0]
    assert notice['key'] == key
    assert notice['reassignable'] is False
    assert result['report']['withdrawals']['quarantined_channels'] == list(
        tuple(next(row['costs'] for row in plan['rows'] if row['key'] == key)))
    assert result['report']['summary']['reassignable_withdrawals'] == 0


def test_replaying_the_same_batch_does_not_reissue_withdrawals(reviewed):
    desk, archive, store, signed, plan = reviewed
    void = ReadingVoid(scheduled_key(plan), 1)
    first = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (void,), (), '复核员')
    second = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (void,), (), '复核员')
    assert second['replay'] is True
    assert second['recheck_id'] == first['recheck_id']
    assert second['report']['withdrawals']['issued'] is False
    assert len(store.list()) == 1
    assert store.list()[0]['report']['withdrawals']['issued'] is True


def test_recheck_requires_a_known_sample_and_a_real_release(reviewed):
    desk, archive, store, signed, plan = reviewed
    with pytest.raises(RecheckError, match='void_not_in_dataset'):
        run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'],
                    (ReadingVoid('1715-9999', 3),), (), '复核员')
    with pytest.raises(RecheckError, match='release_not_found'):
        run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, 99, (), (), '复核员')
    with pytest.raises(RecheckError, match='invalid_operator'):
        run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (), (), '   ')


def test_recheck_never_falls_back_to_a_future_revision_that_was_not_visible(reviewed):
    desk, archive, store, signed, plan = reviewed
    pair = desk.shelf_tag_population.surplus_estimate_training[5]
    later = replace(pair.shelf_tag, donation_revision=pair.shelf_tag.donation_revision + 1,
                    bakery_received=pair.shelf_tag.counted_at + timedelta(hours=1))
    reviewed_desk = DonationRoundDesk(voided_readings=(ReadingVoid(pair.shelf_tag.key, pair.shelf_tag.donation_revision),))
    assert reviewed_desk.shelf_tag_population.voided_training() == 1
    assert all(item.shelf_tag.shelf_tag_identity != (later.key, later.donation_revision)
               for item in reviewed_desk.shelf_tag_population.surplus_estimate_training)
    assert reviewed_desk.handoff_check_report.overall.count == desk.handoff_check_report.overall.count


def test_recheck_fingerprint_is_stable_for_reordered_entries():
    freeze = DonationRoundDesk().pickup_amendment_window.pickup_amendment_frozen_at
    void_a = ReadingVoid('1715-0007', 1)
    void_b = ReadingVoid('1715-0008', 1)
    receipt = HandoffReceipt('1715-0622', 1, freeze, None)
    other = HandoffReceipt('1715-0608', 1, freeze, None)
    assert recheck_fingerprint(1, 'a' * 64, (void_a, void_b), (receipt, other)) == \
        recheck_fingerprint(1, 'a' * 64, (void_b, void_a), (other, receipt))


def test_http_recheck_round_trip(reviewed):
    from fastapi.testclient import TestClient

    from breadshare.api import create_app
    desk, archive, store, signed, plan = reviewed
    client = TestClient(create_app(desk, archive, store))
    key = scheduled_key(plan)
    pair = desk.shelf_tag_population.surplus_estimate_training[5]
    preview = client.post('/api/rechecks/preview', json={
        'release_version': signed['version'],
        'voided': [{'key': pair.shelf_tag.key, 'revision': pair.shelf_tag.donation_revision}],
    })
    assert preview.status_code == 200
    assert preview.json()['preview'] is True
    assert preview.json()['withdrawals']['issued'] is False
    assert client.post('/api/rechecks/preview', json={'release_version': 99}).status_code == 404
    payload = {
        'release_version': signed['version'],
        'voided': [{'key': pair.shelf_tag.key, 'revision': pair.shelf_tag.donation_revision}],
        'handoffs': [{'key': key, 'revision': 1, 'received_at': '2026-10-15T16:00:00+00:00', 'value': 20}],
        'operator': '复核员',
    }
    response = client.post('/api/rechecks', json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['report']['observed']['settlement']['settled_handoffs'] == 1
    assert body['report']['acknowledged'] is True
    again = client.post('/api/rechecks', json=payload).json()
    assert again['replay'] is True and again['report']['withdrawals']['issued'] is False
    listed = client.get('/api/rechecks').json()
    assert listed['count'] == 1
    assert client.get(f"/api/rechecks/{body['recheck_id']}").json()['fingerprint'] == body['fingerprint']
    assert client.get('/api/rechecks/does-not-exist').status_code == 404
    assert client.post('/api/rechecks', json={**payload, 'release_version': 99}).status_code == 404
    assert client.post('/api/rechecks', json={**payload, 'voided': [{'key': '1715-9999', 'revision': 3}]}).status_code == 422


def test_preview_does_not_persist_or_issue_withdrawals(reviewed):
    from breadshare.handoff_recheck.service import preview_recheck
    desk, archive, store, signed, plan = reviewed
    key = scheduled_key(plan)
    result = preview_recheck(lambda **kw: DonationRoundDesk(**kw), archive, signed['version'], (ReadingVoid(key, 1),))
    assert result['preview'] is True
    assert result['withdrawals']['issued'] is False
    assert result['summary']['withdrawn_slots'] >= 1
    assert store.list() == []


def test_handoff_outside_the_signed_release_is_rejected(reviewed):
    desk, archive, store, signed, plan = reviewed
    stranger = HandoffReceipt('1715-9999', 1, desk.pickup_amendment_window.pickup_amendment_frozen_at, None)
    with pytest.raises(RecheckError, match='handoff_not_in_release'):
        run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'], (), (stranger,), '复核员')


def test_replay_with_a_different_voided_field_still_hits_the_same_batch(reviewed):
    desk, archive, store, signed, plan = reviewed
    key = scheduled_key(plan)
    first = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'],
                        (ReadingVoid(key, 1, 'on_hand'),), (), '复核员')
    # Same sample voided under another signal must not re-issue the withdrawal.
    second = run_recheck(lambda **kw: DonationRoundDesk(**kw), archive, store, signed['version'],
                         (ReadingVoid(key, 1, 'passers'),), (), '复核员')
    assert second['replay'] is True
    assert second['recheck_id'] == first['recheck_id']
    assert second['report']['withdrawals']['issued'] is False
    assert len(store.list()) == 1
