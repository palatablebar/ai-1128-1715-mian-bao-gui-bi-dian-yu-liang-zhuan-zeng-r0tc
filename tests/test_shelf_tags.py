import csv
import io
from datetime import timedelta

import pytest

from breadshare.shelf_tags.csvio import READING_FIELDS, RECEIPT_FIELDS, instant, parse_shelf_tag
from breadshare.shelf_tags.service import import_closeout_tallys, import_shelf_tags
from breadshare.settings import SIGNALS


def rows_text(records, fields=READING_FIELDS):
    result = io.StringIO(newline='')
    writer = csv.DictWriter(result, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return result.getvalue()


def csv_record(ticket):
    data = {name: value for name, value in zip(
        ('key','revision','area','cohort','observed_at','received_at','due_at','demand','impact','locked','clearance','phase'),
        (ticket.key, ticket.donation_revision, ticket.store_zone, ticket.storefront_class, ticket.counted_at, ticket.bakery_received,
         ticket.collection_limit, ticket.basket_units, ticket.donation_priority, ticket.label_hold, ticket.receipt_checked, ticket.closeout_round), strict=True)}
    for field in ['observed_at', 'received_at', 'due_at']:
        data[field] = data[field].isoformat()
    for field in ['locked', 'clearance']:
        data[field] = 'yes' if data[field] else 'no'
    for (field, *_), value in zip(SIGNALS, ticket.values, strict=True):
        data[field] = '' if value is None else str(value)
    return {key: str(value) for key, value in data.items()}


def test_utf8_header_and_retry_preserve_identity(visible):
    fields = csv_record(visible)
    result = import_shelf_tags('\ufeff' + rows_text([fields, fields]))
    assert result.records == (visible,)
    assert len(result.shelf_tag_rejections) == 0
    assert result.shelf_tag_retries == 1


def test_conflicting_revision_does_not_restore_old_version(visible):
    fields = csv_record(visible)
    changes = {'revision': '3'}
    packet = [fields, fields | changes, fields | changes | {'impact': '1'}]
    result = import_shelf_tags(rows_text(packet))
    assert not result.records
    assert [failure.line for failure in result.shelf_tag_rejections] == [3, 4]
    assert {failure.reason for failure in result.shelf_tag_rejections} == {'conflicting_revision'}


def test_missing_reading_and_zero_are_distinct(visible):
    fields = csv_record(visible)
    signal, _, low, _ = SIGNALS[0]
    missing = parse_shelf_tag(fields | {signal: 'NA'})
    low_edge = parse_shelf_tag(fields | {signal: str(low)})
    assert missing.values[0] is None
    assert low_edge.values[0] == low
    assert low_edge.values != missing.values


@pytest.mark.parametrize('token', ['NaN', 'inf', '-inf', '999999999'])
def test_nonfinite_or_outside_range_quarantines_only_bad_row(visible, token):
    fields = csv_record(visible)
    signal = SIGNALS[0][0]
    payload = rows_text([fields, fields | {'key': '<异常行>', signal: token}])
    result = import_shelf_tags(payload)
    assert result.records == (visible,)
    assert len(result.shelf_tag_rejections) == 1
    assert result.shelf_tag_rejections[0].key == '<异常行>'


def test_timezone_is_required_and_offsets_reconcile():
    with pytest.raises(ValueError, match='timezone_required'):
        instant('2026-07-06T12:00:00')
    assert instant('2026-07-06T12:00:00+08:00') == instant('2026-07-06T04:00:00Z')


def test_headers_disallow_duplicate_columns(visible):
    invalid = ','.join([*READING_FIELDS[:-1], READING_FIELDS[0]])
    with pytest.raises(ValueError, match='invalid_header'):
        import_shelf_tags(invalid + '\n')


def test_receipt_before_confirmation_is_isolated(visible):
    base = {'key': visible.key, 'revision': '1', 'value': '1',
            'received_at': visible.bakery_received.isoformat(), 'confirmed_at': visible.counted_at.isoformat()}
    future_confirmation = (visible.bakery_received + timedelta(minutes=1)).isoformat()
    closeout_tallys, errors = import_closeout_tallys(rows_text([base, base | {'confirmed_at': future_confirmation}], RECEIPT_FIELDS))
    assert len(closeout_tallys) == 1
    assert closeout_tallys[0].value == 1
    assert errors[0].reason == 'invalid_receipt'


@pytest.mark.parametrize('bad', ['minus', '0', '-2', '999'])
def test_demand_contract_rejects_invalid_ranges(visible, bad):
    fields = csv_record(visible)
    with pytest.raises(ValueError, match='invalid_demand'):
        parse_shelf_tag(fields | {'demand': bad})


def test_short_csv_row_does_not_stop_next_record(visible):
    text = rows_text([csv_record(visible)])
    title, body = text.split('\n', 1)
    shelf_tag_imported = import_shelf_tags(f'{title}\nshort,line\n{body}')
    assert shelf_tag_imported.records[0].key == visible.key
    assert shelf_tag_imported.shelf_tag_rejections[0].reason == 'invalid_columns'


def test_fixture_contains_real_quarantined_rows(donation_round_desk):
    audit = donation_round_desk.survey()
    assert audit['retries'] > 0
    assert {item['reason'] for item in audit['rejected']} == {'nonfinite_measurement', 'conflicting_revision'}
    assert all(item['line'] > 1 for item in audit['rejected'])


def test_native_columns_can_be_reordered_but_cannot_be_mixed(visible):
    from breadshare.shelf_tags.csvio import NATIVE_READING_COLUMNS
    source = dict(zip(NATIVE_READING_COLUMNS, (csv_record(visible)[name] for name in READING_FIELDS), strict=True))
    reordered = tuple(reversed(NATIVE_READING_COLUMNS))
    shelf_tag_imported = import_shelf_tags(rows_text([source], reordered))
    assert shelf_tag_imported.records == (visible,)
    assert shelf_tag_imported.shelf_tag_rejections == ()
    mixed = NATIVE_READING_COLUMNS[:-4] + ('due_at',) + NATIVE_READING_COLUMNS[-3:]
    with pytest.raises(ValueError, match='invalid_header'):
        import_shelf_tags(','.join(mixed) + '\n')
