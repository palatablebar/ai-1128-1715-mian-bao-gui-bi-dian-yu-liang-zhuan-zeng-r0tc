import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, StrictInt

from .shelf_tags.service import import_shelf_tags
from .bakery_registry.contracts import PublishError, StalePlan
from .bakery_registry.export import export_donation_round_csv
from .bakery_registry.service import compare_donation_register_entries, active_shelf_tags, summarize_donation_register, donation_register_history, sign_donation_round, read_donation_register
from .bakery_registry.storage import DonationRegister
from .handoff_recheck.service import RecheckError, handoff_from_payload, preview_recheck, run_recheck, void_from_payload
from .handoff_recheck.storage import RecheckStore
from .settings import DEFAULT_BUDGET, TITLE
from .workflow import DonationRoundDesk


def _versions(donation_round_desk):
    from .closeout_clock.vintages import index_shelf_tags
    return [rows for key, rows in sorted(index_shelf_tags(donation_round_desk.shelf_tag_intake.records).items()) if key in donation_round_desk.active_shelf_tags]
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

class PublishRequest(BaseModel):
    budget: StrictInt = Field(ge=0, le=150)
    expected_version: StrictInt = Field(ge=0)
    document: str = Field(pattern=r'^[0-9a-f]{64}$')
    operator: str = Field(min_length=1, max_length=40)


class VoidEntry(BaseModel):
    key: str = Field(min_length=1, max_length=48)
    revision: StrictInt = Field(ge=1, le=999)
    field: str | None = Field(default=None, max_length=24)
    reason: str | None = Field(default=None, max_length=40)


class HandoffEntry(BaseModel):
    key: str = Field(min_length=1, max_length=48)
    revision: StrictInt = Field(ge=1, le=999)
    received_at: str = Field(min_length=1, max_length=40)
    value: float | None = Field(default=None, ge=0)


class RecheckRequest(BaseModel):
    release_version: StrictInt = Field(ge=1)
    voided: list[VoidEntry] = Field(default_factory=list, max_length=64)
    handoffs: list[HandoffEntry] = Field(default_factory=list, max_length=64)
    operator: str = Field(min_length=1, max_length=40)


class RecheckPreviewRequest(BaseModel):
    release_version: StrictInt = Field(ge=1)
    voided: list[VoidEntry] = Field(default_factory=list, max_length=64)


def create_app(donation_round_desk=None, donation_register=None, recheck_store=None):
    donation_round_desk = donation_round_desk if donation_round_desk is not None else DonationRoundDesk()
    state = Path(os.environ.get('APP_STATE', '.state'))
    donation_register = donation_register if donation_register is not None else DonationRegister(state / 'registrar.sqlite3')
    recheck_store = recheck_store if recheck_store is not None else RecheckStore(state / 'recheck.sqlite3')
    app = FastAPI(title=TITLE, version='1.0.0', description='样例训练、业务裁决与签发登记')
    static = Path(__file__).resolve().parents[2] / 'frontend'
    app.mount('/assets', StaticFiles(directory=static), name='assets')

    @app.get('/', include_in_schema=False)
    def index():
        return FileResponse(static / 'index.html')


    @app.get('/healthz')
    def health():
        return {'status': 'ok', 'service': TITLE, 'live': len(donation_round_desk.active_shelf_tags), 'version': active_shelf_tags(donation_register)}

    @app.get('/api/plan')
    def donation_round(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150)):
        return {**donation_round_desk.preview_donation_round(budget), 'version': active_shelf_tags(donation_register)}

    @app.get('/api/inbox')
    def inbox():
        return donation_round_desk.survey()

    @app.post('/api/inbox/check')
    async def check_csv(request: Request):
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > 256 * 1024:
                raise HTTPException(413, '本次校验最多接收 256 KiB 文本')
        try:
            handoff_check_report = import_shelf_tags(content.decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {'accepted': len(handoff_check_report.records), 'rejected': handoff_check_report.shelf_tag_rejections, 'retries': handoff_check_report.shelf_tag_retries}

    @app.get('/api/tickets/{key}')
    def detail(key: str):
        item = donation_round_desk.detail(key)
        if item is None:
            raise HTTPException(404, '未找到可见单据')
        return item

    @app.get('/api/tickets/{key}/observations')
    def timestamps(key: str):
        if donation_round_desk.detail(key) is None:
            raise HTTPException(404, '未找到可见单据')
        return {'key': key, 'events': donation_round_desk.stamps(key)}

    @app.get('/api/tickets/{key}/sensitivity')
    def surplus_estimate_sensitivity(key: str):
        item = donation_round_desk.surplus_estimate_stability(key)
        if item is None:
            raise HTTPException(404, '未找到当前单据')
        return item

    @app.get('/api/model/population')
    def population():
        return donation_round_desk.handoff_check_signal_summary()

    @app.get('/api/plan/compare')
    def budget_replay(before: int = Query(DEFAULT_BUDGET, ge=0, le=150), after: int = Query(0, ge=0, le=150)):
        return donation_round_desk.alternatives(before, after)

    @app.get('/api/release-compare')
    def release_replay(before: int = Query(ge=1), after: int = Query(ge=1)):
        changes = compare_donation_register_entries(donation_register, before, after)
        if changes is None:
            raise HTTPException(404, '至少一份签发版本不存在')
        return changes

    @app.get('/api/dispatch-history')
    def shelf_tag_dispatch_history(store_zone: str = Query(min_length=1, max_length=32, alias='area')):
        from .closeout_clock.service import shelf_tag_dispatch_history as history_of_area
        return history_of_area(donation_round_desk.shelf_tag_population, donation_round_desk.shelf_tag_intake.records, store_zone)

    @app.get('/api/model/dispersion')
    def dispersion():
        from .bread_features.service import dispersion_report
        return dispersion_report(donation_round_desk.shelf_tag_population)

    @app.get('/api/model/worst-cases')
    def surplus_estimate_residuals(limit: int = Query(6, ge=1, le=20)):
        from .surplus_kernel.service import worst_cases
        return {'rows': worst_cases(donation_round_desk.surplus_estimate_model, donation_round_desk.shelf_tag_population.handoff_check_holdout, limit)}

    @app.get('/api/model/release-gate')
    def release_gate_gate():
        from .charity_replay.service import donation_register_eligibility
        return donation_register_eligibility(donation_round_desk.handoff_check_report)

    @app.get('/api/plan/unmet')
    def unmet_review():
        from .pickup_rounds.service import donation_round_unmet
        from .pickup_rounds.service import prepare_donation_round, propose_donation_round_line
        candidates = [propose_donation_round_line(row, donation_round_desk.forecasts[key], donation_round_desk.pickup_amendment_window.pickup_amendment_frozen_at) for key, row in donation_round_desk.active_shelf_tags.items()]
        return {'rows': donation_round_unmet(candidates, prepare_donation_round(candidates, donation_round_desk.donation_round_capacity(DEFAULT_BUDGET)))}

    @app.get('/api/budget-curve')
    def curve(maximum: int = Query(30, ge=5, le=80), step: int = Query(5, ge=1, le=15)):
        from .donation_balance.service import donation_round_budget_curve
        return {'rows': donation_round_budget_curve(donation_round_desk.surplus_estimate_model, donation_round_desk.handoff_check_report, donation_round_desk.shelf_tag_population.handoff_check_holdout, maximum, step)}

    @app.get('/api/releases/{version}/summary')
    def release_summary(version: int):
        result = summarize_donation_register(donation_register, version)
        if result is None:
            raise HTTPException(404, '未找到签发版本')
        return result

    @app.get('/api/vintages')
    def vintage_overview():
        from .closeout_clock.service import compare_pickup_amendments
        found = next((rows for rows in _versions(donation_round_desk) if len(rows) > 1), None)
        if not found:
            raise HTTPException(404, '没有可供比较的修订')
        return compare_pickup_amendments(*sorted(found, key=lambda row: row.donation_revision))

    @app.get('/api/plan/channels')
    def donation_round_channels():
        return donation_round_desk.donation_round_channel_audit()

    @app.get('/api/ledger/rule')
    def ledger_rule():
        from .bakery_registry.tax_rule import pickup_share
        candidates = tuple(donation_round_desk.active_shelf_tags.values())
        scheduled = {item['key'] for item in donation_round_desk.donation_round()['rows'] if item['status'] == 'scheduled'}
        return {'rule': '自提保留',
                'rows': [{'key': row.key, 'share': pickup_share(row, row.key in scheduled)} for row in candidates]}

    @app.get('/api/model/reference')
    def shelf_tag_reference():
        return donation_round_desk.features()

    @app.get('/api/model/backcheck')
    def validation():
        return donation_round_desk.handoff_check_report.serialize()

    @app.get('/api/plan.csv')
    def csv_plan(budget: int = Query(DEFAULT_BUDGET, ge=0, le=150)):
        body = export_donation_round_csv(donation_round_desk.donation_round(budget))
        return Response(body, media_type='text/csv; charset=utf-8', headers={
            'Content-Disposition': 'attachment; filename="breadshare-plan.csv"', 'Cache-Control': 'no-store',
        })

    @app.get('/api/releases')
    def releases(limit: int = Query(30, ge=1, le=100), before: int | None = Query(None, ge=1)):
        return {'version': active_shelf_tags(donation_register), 'items': donation_register_history(donation_register, limit, before)}

    @app.get('/api/releases/{version}')
    def released(version: int):
        data = read_donation_register(donation_register, version)
        if data is None:
            raise HTTPException(404, '未找到签发版本')
        return data

    @app.post('/api/releases')
    def issue(request: PublishRequest):
        try:
            return sign_donation_round(donation_register, donation_round_desk.donation_round(request.budget), request.document, request.expected_version, request.operator)
        except StalePlan as exc:
            raise HTTPException(409, str(exc)) from exc
        except PublishError as exc:
            raise HTTPException(422, str(exc)) from exc

    def _recheck_voids(entries):
        try:
            return [void_from_payload(entry.model_dump()) for entry in entries]
        except (RecheckError, ValueError) as exc:
            raise HTTPException(422, f'作废读数无效：{exc}') from exc

    def _recheck_handoffs(entries):
        try:
            return [handoff_from_payload(entry.model_dump()) for entry in entries]
        except (RecheckError, ValueError) as exc:
            raise HTTPException(422, f'交接回执无效：{exc}') from exc

    def _recheck_desk(**kwargs):
        # Rebuild from the same input packet the live desk was loaded from.
        return DonationRoundDesk(donation_round_desk.records, **kwargs)

    @app.post('/api/rechecks/preview')
    def preview_signed_recheck(request: RecheckPreviewRequest):
        try:
            return preview_recheck(_recheck_desk, donation_register,
                                   request.release_version, _recheck_voids(request.voided))
        except RecheckError as exc:
            raise HTTPException(404 if str(exc) == 'release_not_found' else 422, str(exc)) from exc

    @app.post('/api/rechecks')
    def create_recheck(request: RecheckRequest):
        try:
            return run_recheck(_recheck_desk, donation_register, recheck_store,
                               request.release_version, _recheck_voids(request.voided), _recheck_handoffs(request.handoffs),
                               request.operator)
        except RecheckError as exc:
            raise HTTPException(404 if str(exc) == 'release_not_found' else 422, str(exc)) from exc

    @app.get('/api/rechecks')
    def list_rechecks():
        items = recheck_store.list()
        return {'count': len(items), 'items': [{'recheck_id': item['recheck_id'], 'release_version': item['release_version'],
                                                'created_at': item['created_at'],
                                                'summary': item['report']['summary'],
                                                'withdrawn_slots': item['withdrawn_slots']} for item in items]}

    @app.get('/api/rechecks/{recheck_id}')
    def read_recheck(recheck_id: str):
        item = recheck_store.read(recheck_id)
        if item is None:
            raise HTTPException(404, '未找到复核记录')
        return item

    return app
