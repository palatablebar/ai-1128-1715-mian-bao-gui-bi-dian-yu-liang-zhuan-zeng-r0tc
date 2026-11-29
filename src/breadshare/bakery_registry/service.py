import json
from datetime import datetime, timezone

from .contracts import PublishError, DonationRegisterEntry, StalePlan
from .export import canonical, digest
from .storage import DonationRegister, version

HEAD = 'version, document, issued_at, operator, budget, item_count'


def active_shelf_tags(donation_register: DonationRegister):
    with donation_register.connection() as database:
        return version(database)


def donation_register_history(donation_register: DonationRegister, limit=30, before=None):
    if not 1 <= limit <= 100 or (before is not None and before < 1):
        raise PublishError('invalid_history_window')
    with donation_register.connection() as database:
        if before is None:
            rows = database.execute(f'SELECT {HEAD} FROM releases ORDER BY version DESC LIMIT ?', (limit,)).fetchall()
        else:
            rows = database.execute(f'SELECT {HEAD} FROM releases WHERE version < ? ORDER BY version DESC LIMIT ?',
                                    (before, limit)).fetchall()
    return [DonationRegisterEntry(**dict(record)).present() for record in rows]


def read_donation_register(donation_register: DonationRegister, requested):
    with donation_register.connection() as database:
        row = database.execute(f'SELECT {HEAD}, body FROM releases WHERE version = ?', (requested,)).fetchone()
    if row is None:
        return None
    metadata = dict(row)
    document = json.loads(metadata.pop('body'))
    return {'release': DonationRegisterEntry(**metadata).present(), 'plan': document}


def sign_donation_round(donation_register: DonationRegister, donation_round, claimed_digest, expected_version, operator):
    operator = operator.strip()
    if not operator or len(operator) > 40 or not operator.isprintable():
        raise PublishError('invalid_operator')
    fingerprint = digest(donation_round)
    if claimed_digest != fingerprint:
        raise StalePlan('plan_changed')
    scheduled = sum(row['status'] == 'scheduled' for row in donation_round['rows'])
    if scheduled == 0:
        raise PublishError('nothing_to_publish')
    body = canonical(donation_round)
    with donation_register.transaction() as database:
        existing = database.execute(f'SELECT {HEAD} FROM releases WHERE document = ?', (fingerprint,)).fetchone()
        if existing:
            return DonationRegisterEntry(**dict(existing), replay=True).present()
        latest = version(database)
        if latest != expected_version:
            raise StalePlan('register_changed')
        donation_register_entry = DonationRegisterEntry(latest + 1, fingerprint, datetime.now(timezone.utc).isoformat(), operator, donation_round['budget'], scheduled)
        database.execute(f'INSERT INTO releases ({HEAD}, body) VALUES (?, ?, ?, ?, ?, ?, ?)',
                         (donation_register_entry.version, donation_register_entry.document, donation_register_entry.issued_at, donation_register_entry.operator,
                          donation_register_entry.budget, donation_register_entry.item_count, body))
    return donation_register_entry.present()


def compare_donation_register_entries(donation_register, left_version, right_version):
    from .export import compare_plans
    left, right = read_donation_register(donation_register, left_version), read_donation_register(donation_register, right_version)
    if left is None or right is None:
        return None
    return {'from': left['release'], 'to': right['release'], 'changed': compare_plans(left['plan'], right['plan'])}


def summarize_donation_register(donation_register, version_number):
    from .export import donation_register_signed_summary
    data = read_donation_register(donation_register, version_number)
    return None if data is None else donation_register_signed_summary(data['release'], data['plan'])
