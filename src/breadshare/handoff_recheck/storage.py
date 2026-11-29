import json
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

RECHECK_STORE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS rechecks (
    recheck_id TEXT PRIMARY KEY,
    fingerprint TEXT UNIQUE NOT NULL,
    release_version INTEGER NOT NULL,
    release_document TEXT NOT NULL,
    voided_json TEXT NOT NULL,
    handoffs_json TEXT NOT NULL,
    withdrawn_slots INTEGER NOT NULL,
    settlement_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
);
'''


def recheck_fingerprint(release_version, release_document, voids, handoffs):
    """A recheck is identified by the signed version, the voided revisions and the handoffs.

    The voided field is not part of the identity: voiding any reading of a revision drops
    that whole sample, so a replay naming a different field is still the same batch.
    """
    payload = {
        'release_version': int(release_version), 'release_document': release_document,
        'voided': sorted(f'{void.key}|{void.donation_revision}' for void in voids),
        'handoffs': sorted(f'{handoff.key}|{handoff.donation_revision}|{handoff.received_at.isoformat()}'
                           for handoff in handoffs),
    }
    return sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


class RecheckStore:
    """Append-only record of rechecks; applying the same fingerprint is idempotent."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as database:
            database.execute(RECHECK_STORE_SCHEMA)

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self):
        with self.connection() as database:
            database.execute('BEGIN IMMEDIATE')
            try:
                yield database
                database.commit()
            except BaseException:
                database.rollback()
                raise

    def _one(self, sql, parameters):
        with self.connection() as database:
            row = database.execute(sql, parameters).fetchone()
        return None if row is None else dict(row)

    def existing(self, fingerprint):
        row = self._one('SELECT * FROM rechecks WHERE fingerprint = ?', (fingerprint,))
        return None if row is None else self.present(row, replay=True)

    def read(self, recheck_id):
        row = self._one('SELECT * FROM rechecks WHERE recheck_id = ?', (recheck_id,))
        return None if row is None else self.present(row)

    def list(self):
        with self.connection() as database:
            rows = database.execute('SELECT * FROM rechecks ORDER BY created_at DESC, recheck_id DESC').fetchall()
        return [self.present(dict(row)) for row in rows]

    def save(self, recheck_id, fingerprint, release_version, release_document, voids, handoffs, withdrawn_slots,
             settlement, created_at, body):
        with self.transaction() as database:
            database.execute(
                'INSERT INTO rechecks (recheck_id, fingerprint, release_version, release_document, voided_json, '
                'handoffs_json, withdrawn_slots, settlement_json, created_at, body) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (recheck_id, fingerprint, int(release_version), release_document,
                 json.dumps([[void.key, void.donation_revision, void.field] for void in voids], ensure_ascii=False),
                 json.dumps([[handoff.key, handoff.donation_revision, handoff.received_at.isoformat(), handoff.value]
                             for handoff in handoffs], ensure_ascii=False),
                 withdrawn_slots, json.dumps(settlement, ensure_ascii=False, sort_keys=True),
                 created_at, json.dumps(body, ensure_ascii=False, sort_keys=True)))

    @staticmethod
    def present(row, replay=False):
        report = json.loads(row['body'])
        # The stored report is the issue-time record; a replay reports that no withdrawal was issued.
        report['replay'] = replay
        report['withdrawals']['issued'] = False if replay else True
        return {
            'recheck_id': row['recheck_id'], 'fingerprint': row['fingerprint'],
            'release_version': row['release_version'], 'release_document': row['release_document'],
            'voided': [{'key': key, 'revision': revision, 'field': field}
                       for key, revision, field in json.loads(row['voided_json'])],
            'handoffs': [{'key': key, 'revision': revision, 'received_at': received_at, 'value': value}
                         for key, revision, received_at, value in json.loads(row['handoffs_json'])],
            'withdrawn_slots': row['withdrawn_slots'],
            'settlement': json.loads(row['settlement_json']),
            'created_at': row['created_at'], 'replay': replay, 'report': report,
        }
