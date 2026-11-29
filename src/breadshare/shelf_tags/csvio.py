import csv
from datetime import datetime, timezone
from math import isfinite
from unicodedata import normalize

from .contracts import ShelfTag, CloseoutTally
from ..settings import SIGNALS, COHORTS, CLASSIFIER

FIELDS = tuple(field[0] for field in SIGNALS)
BASE_FIELDS = (
    'key', 'revision', 'area', 'cohort', 'observed_at', 'received_at', 'due_at',
    'demand', 'impact', 'locked', 'clearance', 'phase',
)
READING_FIELDS = (*BASE_FIELDS, *FIELDS)
RECEIPT_FIELDS = ('key', 'revision', 'confirmed_at', 'received_at', 'value')


NATIVE_READING_COLUMNS = ('shelf_batch', 'donation_revision', 'store_zone', 'storefront_class', 'counted_at', 'bakery_received', 'collection_limit', 'basket_units', 'donation_priority', 'label_hold', 'receipt_checked', 'closeout_round') + FIELDS
NATIVE_RECEIPT_COLUMNS = ('shelf_batch', 'donation_revision', 'counted_at', 'handoff_received', 'available_pieces')


def instant(text: str) -> datetime:
    value = datetime.fromisoformat(text.strip())
    if value.utcoffset() is None:
        raise ValueError('timezone_required')
    return value.astimezone(timezone.utc)


def unsigned(text: str, low: int, high: int, label: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(label) from exc
    if not low <= value <= high:
        raise ValueError(label)
    return value


def flag(token: str) -> bool:
    value = token.strip().lower()
    if value not in {'yes', 'no'}:
        raise ValueError('invalid_flag')
    return value == 'yes'


def number(raw: str) -> float:
    value = float(normalize('NFKC', raw.strip()))
    if not isfinite(value):
        raise ValueError('nonfinite_measurement')
    return value


def _reading_cells(row):
    mapped = {}
    for input_name, native_name in zip(READING_FIELDS, NATIVE_READING_COLUMNS, strict=True):
        mapped[native_name] = row[input_name]
    return mapped


def _result_cells(row):
    return {
        'shelf_batch': row['key'],
        'donation_revision': row['revision'],
        'counted_at': row['confirmed_at'],
        'handoff_received': row['received_at'],
        'available_pieces': row['value'],
    }


def _signal(token, label, low, high):
    text = token.strip()
    if text in ('', 'NA', 'NULL'):
        return None
    measured = number(text)
    if low <= measured <= high:
        return measured
    raise ValueError(f'outside_range:{label}')


def parse_shelf_tag(row: dict[str, str]) -> ShelfTag:
    cells = row if 'shelf_batch' in row else _reading_cells(row)
    key, store_zone = cells['shelf_batch'].strip(), cells['store_zone'].strip()
    if not key or not store_zone or len(key) > 48 or any(c in key for c in '\r\n\t'):
        raise ValueError('invalid_ticket_key')
    closeout_round = cells['closeout_round']
    if closeout_round not in {'history', 'current'}:
        raise ValueError('invalid_phase')
    shelf_tag_observed, shelf_tag_received, due = (instant(cells[name]) for name in ('counted_at', 'bakery_received', 'collection_limit'))
    if shelf_tag_received < shelf_tag_observed or due <= shelf_tag_observed:
        raise ValueError('invalid_date_order')
    on_hand = _signal(row['on_hand'], 'on_hand', 2.0, 94.0)
    passers = _signal(row['passers'], 'passers', 8.0, 250.0)
    weather = _signal(row['weather'], 'weather', 0.0, 42.0)
    storefront_class = cells['storefront_class'].strip()
    if not storefront_class:
        raise ValueError('missing_cohort')
    if closeout_round == 'history' and storefront_class not in COHORTS:
        raise ValueError('unknown_training_cohort')
    return ShelfTag(
        key=key, donation_revision=unsigned(cells['donation_revision'], 1, 999, 'invalid_revision'),
        store_zone=store_zone, storefront_class=storefront_class, counted_at=shelf_tag_observed, bakery_received=shelf_tag_received, collection_limit=due,
        values=(on_hand, passers, weather), basket_units=unsigned(cells['basket_units'], 1, 24, 'invalid_demand'),
        donation_priority=unsigned(cells['donation_priority'], 1, 9, 'invalid_impact'), label_hold=flag(cells['label_hold']),
        receipt_checked=flag(cells['receipt_checked']), closeout_round=closeout_round,
    )


def parse_closeout_tally(row: dict[str, str]) -> CloseoutTally:
    cells = row if 'shelf_batch' in row else _result_cells(row)
    key = cells['shelf_batch'].strip()
    confirmed, shelf_tag_received = (instant(cells[field]) for field in ('counted_at', 'handoff_received'))
    value = number(cells['available_pieces'])
    if not key or shelf_tag_received < confirmed or value < 0 or (CLASSIFIER and value not in (0, 1)):
        raise ValueError('invalid_receipt')
    return CloseoutTally(key, unsigned(cells['donation_revision'], 1, 999, 'invalid_revision'), confirmed, shelf_tag_received, value)


def shelf_tag_csv_stream(lines, shelf_tag_columns):
    reader = csv.DictReader(lines, strict=True)
    if not reader.fieldnames:
        raise ValueError('empty_file')
    reader.fieldnames[0] = reader.fieldnames[0].lstrip('\ufeff')
    fields = reader.fieldnames
    if len(fields) != len(set(fields)):
        raise ValueError('invalid_header')
    native = NATIVE_READING_COLUMNS if shelf_tag_columns == READING_FIELDS else NATIVE_RECEIPT_COLUMNS
    if set(fields) not in (set(native), set(shelf_tag_columns)):
        raise ValueError('invalid_header')
    return reader


def shelf_tag_layout_matches(row):
    return None not in row and all(value is not None for value in row.values())


def inbound_key(row):
    return row.get('shelf_batch') or row.get('key') or ''
