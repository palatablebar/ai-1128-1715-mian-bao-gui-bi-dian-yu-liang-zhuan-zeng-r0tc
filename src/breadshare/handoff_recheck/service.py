from datetime import datetime, timezone
from uuid import uuid4

from ..bakery_registry.service import read_donation_register
from ..closeout_clock.contracts import ReadingVoid
from ..shelf_tags.csvio import instant
from .contracts import RecheckError, HandoffReceipt, match_handoff, recheck_evidence, signed_capability, summarize
from .storage import recheck_fingerprint


def _known_identities(desk):
    return {row.shelf_tag_identity for row in desk.shelf_tag_intake.records}


def _voided_roles(desk, voids):
    roles = {}
    for pair in desk.shelf_tag_population.surplus_estimate_training:
        roles[pair.shelf_tag.shelf_tag_identity] = 'training'
    for pair in desk.shelf_tag_population.handoff_check_holdout:
        roles[pair.shelf_tag.shelf_tag_identity] = 'holdout'
    for row in desk.active_shelf_tags.values():
        roles[row.shelf_tag_identity] = 'current'
    return {void.shelf_tag_identity: roles.get(void.shelf_tag_identity, 'unused') for void in voids}


def _normalize(voids, handoffs, known, signed_keys):
    voided, seen = [], set()
    for void in voids:
        identity = void.shelf_tag_identity
        if identity in seen:
            continue
        seen.add(identity)
        if identity not in known:
            raise RecheckError('void_not_in_dataset')
        voided.append(void)
    confirmed, seen = [], set()
    for handoff in handoffs:
        identity = (handoff.key, handoff.donation_revision)
        if identity in seen:
            continue
        seen.add(identity)
        if handoff.key not in signed_keys:
            raise RecheckError('handoff_not_in_release')
        confirmed.append(handoff)
    return tuple(voided), tuple(confirmed)


def _quarantined_slots(dispositions):
    """Channel units freed by a withdrawal stay quarantined; they cannot be handed to another shelf."""
    freed = [0, 0, 0]
    for entry in dispositions:
        if entry['decision'] != 'withdrawn' or not entry['slot_committed']:
            continue
        for index, cost in enumerate(entry['signed']['costs']):
            freed[index] += cost
    return tuple(freed)


def preview_recheck(desk_factory, register, release_version, voids=()):
    """Inspect a signed version without persisting: what each shelf can still hand over, and why."""
    release = read_donation_register(register, release_version)
    if release is None:
        raise RecheckError('release_not_found')
    signed_plan = release['plan']
    reviewed = desk_factory(voided_readings=tuple(voids)) if voids else desk_factory()
    dispositions = []
    for row in sorted(signed_plan['rows'], key=lambda item: item['key']):
        capability = signed_capability(row)
        dispositions.append(recheck_evidence(reviewed, capability, None))
    return {
        'release_version': release_version, 'release_document': release['release']['document'],
        'preview': True, 'voided': [{'key': void.key, 'revision': void.donation_revision, 'field': void.field,
                                     'reason': void.reason} for void in voids],
        'dataset': reviewed.shelf_tag_population.counts(), 'model_validated': reviewed.handoff_check_report.usable,
        'summary': summarize(dispositions), 'dispositions': dispositions,
        'withdrawals': {**_withdrawal_notice(dispositions), 'issued': False},
    }


def run_recheck(desk_factory, register, store, release_version, voids=(), handoffs=(), operator=''):
    operator = operator.strip()
    if not operator or len(operator) > 40 or not operator.isprintable():
        raise RecheckError('invalid_operator')
    if not isinstance(release_version, int) or release_version < 1:
        raise RecheckError('invalid_release_version')
    release = read_donation_register(register, release_version)
    if release is None:
        raise RecheckError('release_not_found')
    signed_plan = release['plan']
    signed_keys = {row['key'] for row in signed_plan['rows']}
    base = desk_factory()
    voided, confirmed = _normalize(tuple(voids), tuple(handoffs), _known_identities(base), signed_keys)
    roles = _voided_roles(base, voided)
    fingerprint = recheck_fingerprint(release_version, release['release']['document'], voided, confirmed)
    existing = store.existing(fingerprint)
    if existing is not None:
        # The same batch is replayed: the earlier withdrawals stand, none are issued again.
        return existing

    reviewed = desk_factory(voided_readings=voided)
    report = reviewed.handoff_check_report
    dispositions = []
    for row in sorted(signed_plan['rows'], key=lambda item: item['key']):
        capability = signed_capability(row)
        receipt = match_handoff(confirmed, capability.key, capability.revision)
        dispositions.append(recheck_evidence(reviewed, capability, receipt))
    settlement = _settlement(dispositions)
    unmatched = [{'key': handoff.key, 'revision': handoff.donation_revision} for handoff in confirmed
                 if not any(entry['key'] == handoff.key and entry['signed']['revision'] == handoff.donation_revision
                            and entry['decision'] == 'settled' for entry in dispositions)]
    withdrawal = _withdrawal_notice(dispositions)
    body = {
        'release_version': release_version, 'release_document': release['release']['document'],
        'fingerprint': fingerprint, 'operator': operator, 'acknowledged': True,
        'voided': [{'key': void.key, 'revision': void.donation_revision, 'field': void.field, 'reason': void.reason,
                    'used_in': roles[void.shelf_tag_identity]} for void in voided],
        'handoffs': [{'key': handoff.key, 'revision': handoff.donation_revision,
                      'received_at': handoff.received_at.isoformat(), 'value': handoff.value} for handoff in confirmed],
        'unsettled_handoffs': unmatched,
        'dataset': reviewed.shelf_tag_population.counts(),
        'voided_training': reviewed.shelf_tag_population.voided_training(),
        'backcheck': report.serialize(), 'model_validated': report.usable,
        'summary': summarize(dispositions),
        'observed': {'dispositions': dispositions, 'settlement': settlement},
        'withdrawals': withdrawal,
    }
    created_at = datetime.now(timezone.utc).isoformat()
    recheck_id = f'R{release_version}-{len(store.list()) + 1:03d}-{uuid4().hex[:6]}'
    store.save(recheck_id, fingerprint, release_version, release['release']['document'], voided, confirmed,
               withdrawal['withdrawn_slots'], settlement, created_at, body)
    return store.read(recheck_id)


def _settlement(dispositions):
    settled = [entry for entry in dispositions if entry['decision'] == 'settled']
    retained = [entry for entry in dispositions if entry['decision'] == 'retained']
    return {
        'settled_handoffs': len(settled),
        'retained_slots': len(retained),
        'settled': [entry['key'] for entry in settled],
        'retained': [entry['key'] for entry in retained],
    }


def _withdrawal_notice(dispositions):
    notices = []
    for entry in dispositions:
        if entry['decision'] == 'withdrawn' and entry['slot_committed']:
            notices.append({'key': entry['key'], 'area': entry['area'], 'cohort': entry['cohort'],
                            'revision': entry['signed']['revision'], 'reason': entry['reason'],
                            'costs': entry['signed']['costs'], 'reassignable': False})
    return {'notices': notices, 'withdrawn_slots': len(notices),
            'quarantined_channels': list(_quarantined_slots(dispositions)), 'issued': True}


def void_from_payload(payload):
    if not isinstance(payload, dict) or 'key' not in payload or 'revision' not in payload:
        raise RecheckError('invalid_void')
    return ReadingVoid(payload['key'], int(payload['revision']), payload.get('field') or 'on_hand',
                       payload.get('reason') or 'reading_voided')


def handoff_from_payload(payload):
    if not isinstance(payload, dict) or 'key' not in payload or 'revision' not in payload or 'received_at' not in payload:
        raise RecheckError('invalid_handoff')
    return HandoffReceipt(payload['key'], int(payload['revision']), instant(payload['received_at']), payload.get('value'))
