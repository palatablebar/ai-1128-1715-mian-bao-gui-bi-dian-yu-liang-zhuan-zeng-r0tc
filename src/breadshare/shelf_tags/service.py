from collections import defaultdict
import csv
from io import StringIO
from itertools import groupby
from operator import attrgetter
from pathlib import Path

from .contracts import ShelfTagIntake, ShelfTagRejection
from .csvio import READING_FIELDS, RECEIPT_FIELDS, shelf_tag_csv_stream, inbound_key, parse_closeout_tally, parse_shelf_tag, shelf_tag_layout_matches


def _decode(text, shelf_tag_columns, decode, receipt_book=False):
    table = shelf_tag_csv_stream(StringIO(text), shelf_tag_columns)
    good, invalid = [], []
    try:
        for cells in table:
            record_id = inbound_key(cells)
            if not shelf_tag_layout_matches(cells):
                invalid.append(ShelfTagRejection(table.line_num, record_id, 'invalid_columns'))
                continue
            try:
                good.append((table.line_num, decode(cells)))
            except ValueError as failure:
                invalid.append(ShelfTagRejection(table.line_num, record_id, str(failure)))
    except csv.Error as failure:
        kind = 'malformed_receipts' if receipt_book else 'malformed_csv'
        raise ValueError(f'{kind} at line {table.line_num}') from failure
    return good, invalid


def _resolve_release(revisions):
    approved, inconsistent = [], []
    retry_count = 0
    for _, lines in groupby(revisions, key=lambda pair: pair[1].donation_revision):
        first_line, claimed = next(lines)
        dissent_found = False
        for line, contender in lines:
            if dissent_found or contender != claimed:
                if not dissent_found:
                    inconsistent.append(ShelfTagRejection(first_line, claimed.key, 'conflicting_revision'))
                dissent_found = True
                inconsistent.append(ShelfTagRejection(line, contender.key, 'conflicting_revision'))
            else:
                retry_count += 1
        if not dissent_found:
            approved.append(claimed)
    return approved if not inconsistent else [], inconsistent, retry_count


def import_shelf_tags(text):
    entries, invalid = _decode(text, READING_FIELDS, parse_shelf_tag)
    ledgers = defaultdict(list)
    for ticket_line, shelf_tag in entries:
        ledgers[shelf_tag.key].append((ticket_line, shelf_tag))
    verified = []
    repeated = 0
    for key in sorted(ledgers):
        ordered = sorted(ledgers[key], key=lambda pair: pair[1].donation_revision)
        accepted, shelf_tag_rejections, shelf_tag_retries = _resolve_release(ordered)
        verified.extend(accepted)
        invalid.extend(shelf_tag_rejections)
        repeated += shelf_tag_retries
    return ShelfTagIntake(tuple(verified), tuple(sorted(invalid, key=attrgetter('line'))), repeated)


def import_closeout_tallys(text):
    valid, shelf_tag_rejections = _decode(text, RECEIPT_FIELDS, parse_closeout_tally, receipt_book=True)
    return tuple(result for _, result in valid), tuple(shelf_tag_rejections)


def load_shelf_tag_packet(directory: Path):
    release_book = directory.joinpath('shelf_tags.csv').read_text(encoding='utf-8')
    result_book = directory.joinpath('closeout_clock_receipts.csv').read_text(encoding='utf-8')
    confirmed, failures = import_closeout_tallys(result_book)
    return import_shelf_tags(release_book), confirmed, failures
