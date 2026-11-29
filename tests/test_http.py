import csv
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from breadshare.api import create_app
from breadshare.bakery_registry.storage import DonationRegister
from breadshare.settings import DEFAULT_BUDGET


@pytest.fixture
def client(donation_round_desk, tmp_path):
    return TestClient(create_app(donation_round_desk, DonationRegister(tmp_path / 'integration.sqlite3')))


def test_health_and_model_backcheck(client, donation_round_desk):
    health = client.get('/healthz').json()
    assert health['status'] == 'ok' and health['live'] == len(donation_round_desk.active_shelf_tags)
    validation = client.get('/api/model/backcheck').json()
    assert validation['usable']
    assert validation['overall']['count'] == len(donation_round_desk.shelf_tag_population.handoff_check_holdout)
    assert client.get('/docs').status_code == 200


def test_http_publish_replay_and_csv_readback(client):
    result = client.get('/api/plan').json()
    payload = {'document': result['document'], 'expected_version': result['version'],
               'budget': result['plan']['budget'], 'operator': '接口回归验证'}
    published = client.post('/api/releases', json=payload)
    assert published.status_code == 200
    retry = client.post('/api/releases', json=payload)
    assert retry.json()['replay']
    frozen = client.get('/api/releases/1').json()
    assert frozen['plan'] == result['plan']
    sheet = client.get('/api/plan.csv')
    assert sheet.status_code == 200
    assert 'attachment' in sheet.headers['content-disposition']
    records = list(csv.reader(io.StringIO(sheet.text.lstrip('\ufeff'))))
    assert len(records) == len(frozen['plan']['rows']) + 1


def test_conflict_and_not_found_have_explicit_codes(client):
    result = client.get('/api/plan').json()
    payload = {'document': result['document'], 'expected_version': 2,
               'budget': result['plan']['budget'], 'operator': '未刷新台账'}
    assert client.post('/api/releases', json=payload).status_code == 409
    assert client.get('/api/releases/99').status_code == 404
    assert client.get('/api/tickets/missing').status_code == 404


def test_http_rejects_invalid_capacity_and_streams_sample_intake(client):
    assert client.get('/api/plan?budget=151').status_code == 422
    assert client.post('/api/inbox/check', content=b'wrong').status_code == 422
    assert client.post('/api/inbox/check', content=b'ab' * (128*1024 + 1)).status_code == 413
    count = client.get('/api/inbox').json()['counts']['training']
    assert count > 200


def test_root_ui_public_surface_matches_delivery(client):
    has_page = (Path(__file__).resolve().parents[1] / 'frontend' / 'index.html').is_file()
    root = client.get('/')
    assert root.status_code == (200 if has_page else 404)
    if has_page:
        assert '<html lang="zh-CN">' in root.text
        assert client.get('/assets/workbench.js').status_code == 200


def test_secondary_workflow_routes_read_actual_observations(client, donation_round_eligible, donation_round_desk):
    donation_revision = client.get(f'/api/tickets/{donation_round_eligible.key}/observations').json()
    assert donation_revision['key'] == donation_round_eligible.key
    assert any(event['selected'] for event in donation_revision['events'])
    surplus_estimate_sensitivity = client.get(f'/api/tickets/{donation_round_eligible.key}/sensitivity').json()
    assert len(surplus_estimate_sensitivity['signals']) == 3
    population = client.get('/api/model/population').json()
    assert all(sum(row['current']) == len(donation_round_desk.active_shelf_tags) for row in population['population'])
    delta = client.get('/api/plan/compare?before=0&after=30').json()
    assert delta['after_scheduled'] >= len(delta['in']) and delta['after_scheduled'] > delta['before_scheduled']
    assert client.get('/api/release-compare?before=1&after=2').status_code == 404


def test_release_comparison_only_reads_immutable_issued_versions(client):
    for number, budget in enumerate((DEFAULT_BUDGET, DEFAULT_BUDGET + 1)):
        pickup_amendment_snapshot = client.get('/api/plan', params={'budget': budget}).json()
        payload = {'document': pickup_amendment_snapshot['document'], 'expected_version': number,
                   'budget': budget, 'operator': '当班登记人'}
        assert client.post('/api/releases', json=payload).json()['version'] == number + 1
    over = client.get('/api/release-compare?before=1&after=2').json()
    assert over['from']['version'] == 1
    assert over['to']['version'] == 2
    assert all(item['fields'] for item in over['changed'])
    same = client.get('/api/release-compare?before=1&after=1').json()
    assert same['from'] == same['to']
    assert not same['changed']


def test_audit_endpoints_read_existing_plan_and_model_reports(client):
    from breadshare.settings import DEFAULT_BUDGET
    donation_register_history = client.get('/api/dispatch-history',params={'area':'东区-1'})
    assert donation_register_history.status_code == 200 and 'rows' in donation_register_history.json()
    for path in ['/api/model/dispersion','/api/model/worst-cases?limit=3','/api/model/release-gate','/api/budget-curve?maximum=15&step=5']:
        response = client.get(path)
        assert response.status_code == 200, (path,response.text)
    donation_round_unmet = client.get('/api/plan/unmet').json()
    assert isinstance(donation_round_unmet['rows'],list)
    assert client.get('/api/dispatch-history?area=',).status_code == 422
    assert client.get('/api/model/worst-cases?limit=21').status_code == 422
    pickup_amendment_snapshot = client.get('/api/plan').json()
    client.post('/api/releases',json={'document':pickup_amendment_snapshot['document'],'expected_version':0,'budget':DEFAULT_BUDGET,'operator':'核验员'})
    summarize_donation_register = client.get('/api/releases/1/summary')
    assert summarize_donation_register.status_code == 200
    assert summarize_donation_register.json()['issued_at'] and summarize_donation_register.json()['document'] == pickup_amendment_snapshot['document']
    assert client.get('/api/releases/0/summary').status_code == 404


def test_operations_audit_routes_have_real_payloads(client, donation_round_desk):
    donation_round_channels = client.get('/api/plan/channels')
    assert donation_round_channels.status_code == 200
    assert [item['opening'] for item in donation_round_channels.json()['channels']] == list(donation_round_desk.donation_round_capacity(donation_round_desk.donation_round()['budget']).donation_round_channels)
    donation_revision = client.get('/api/vintages')
    assert donation_revision.status_code == 200
    assert donation_revision.json()['to'] > donation_revision.json()['from']
    assert len(donation_revision.json()['changes']) >= 1


def test_native_evidence_survives_export_and_immutable_release(client):
    donation_round = client.get('/api/plan').json()
    rows = donation_round['plan']['rows']
    scheduled = next(row for row in rows if row['status'] == 'scheduled')
    label_hold = next(row for row in rows if row['status'] == 'held')
    proof = scheduled['operational_evidence']
    assert len(proof['quantities']) == 4
    assert all(isinstance(amount, (int, float)) and amount >= 0 for amount in proof['quantities'].values())
    assert not label_hold['operational_evidence']['quantities']
    details = client.get('/api/tickets/' + scheduled['key']).json()
    assert len(details['indicators']) == 2
    assert all({'signal', 'label', 'value', 'uses_imputation'} <= item.keys() for item in details['indicators'])
    shelf_tag_columns = next(csv.reader(io.StringIO(client.get('/api/plan.csv').text.lstrip('\ufeff'))))
    assert proof['name'] == shelf_tag_columns[-1]
    request = {'budget': donation_round['plan']['budget'], 'document': donation_round['document'],
               'expected_version': donation_round['version'], 'operator': '原始表字段验收'}
    assert client.post('/api/releases', json=request).status_code == 200
    issued = client.get('/api/releases/1').json()['plan']['rows']
    assert next(row for row in issued if row['key'] == scheduled['key'])['operational_evidence'] == proof
