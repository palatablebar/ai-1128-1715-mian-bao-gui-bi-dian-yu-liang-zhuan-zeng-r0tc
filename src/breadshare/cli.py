import argparse
import json
import os
from pathlib import Path

from .shelf_tags.service import import_shelf_tags
from .bakery_registry.export import export_donation_round_csv
from .bakery_registry.service import donation_register_history, sign_donation_round
from .bakery_registry.storage import DonationRegister
from .handoff_recheck.storage import RecheckStore
from .settings import DEFAULT_BUDGET, TITLE
from .workflow import DonationRoundDesk


def build_parser():
    parser = argparse.ArgumentParser(prog='breadshare', description=TITLE)
    parser.add_argument('--data', type=Path, help='带原始记录与回执的输入目录')
    parser.add_argument('--state', type=Path, default=Path(os.environ.get('APP_STATE', '.state')) / 'registrar.sqlite3')
    commands = parser.add_subparsers(dest='task', required=True)
    commands.add_parser('inbox', help='接收和隔离统计')
    commands.add_parser('backcheck', help='按时间窗口对比历史基线')
    commands.add_parser('history', help='查看签发历史')
    detail = commands.add_parser('ticket', help='查看单据的模型和复核证据')
    detail.add_argument('key')
    shelf_tag_intake = commands.add_parser('check-csv', help='校验外部数据并列出故障行')
    shelf_tag_intake.add_argument('file', type=Path)
    draw = commands.add_parser('plan', help='生成待签发计划')
    draw.add_argument('--budget', type=int, default=DEFAULT_BUDGET)
    draw.add_argument('--export', type=Path)
    draw.add_argument('--summary', dest='compact', action='store_true')
    issue = commands.add_parser('publish', help='用已审计划摘要和台账版本签发')
    issue.add_argument('--budget', type=int, default=DEFAULT_BUDGET)
    issue.add_argument('--expect', type=int, required=True)
    issue.add_argument('--document', required=True)
    issue.add_argument('--operator', required=True)
    recheck = commands.add_parser('recheck', help='按已签版本复核，剔除作废读数并重估余量')
    recheck.add_argument('--release', type=int, required=True)
    recheck.add_argument('--void', action='append', default=[], metavar='KEY:REVISION[:FIELD]')
    recheck.add_argument('--handoff', action='append', default=[], metavar='KEY:REVISION:RECEIVED_AT')
    recheck.add_argument('--operator', required=True)
    rechecks = commands.add_parser('rechecks', help='列出已登记复核')
    rechecks.add_argument('recheck_id', nargs='?')
    return parser


def present_plan(donation_round_desk, args):
    data = donation_round_desk.preview_donation_round(args.budget)
    if args.export:
        args.export.write_text(export_donation_round_csv(data['plan']), encoding='utf-8')
    if args.compact:
        return {'document': data['document'], 'model': data['model'], 'audit': data['plan']['audit'],
                'backcheck': data['backcheck']['overall'], 'metric': data['backcheck']['metric']}
    return data


def parse_voids(entries):
    from .closeout_clock.contracts import ReadingVoid
    voids = []
    for entry in entries:
        parts = entry.split(':')
        if len(parts) not in (2, 3):
            raise ValueError(f'invalid_void:{entry}')
        key, revision = parts[0], int(parts[1])
        voids.append(ReadingVoid(key, revision, parts[2] if len(parts) == 3 else 'on_hand'))
    return tuple(voids)


def parse_handoffs(entries):
    from .handoff_recheck.service import handoff_from_payload
    return tuple(handoff_from_payload({'key': key, 'revision': int(revision), 'received_at': received})
                 for key, revision, received in (entry.split(':', 2) for entry in entries))


def run(args):
    if args.task == 'check-csv':
        result = import_shelf_tags(args.file.read_text(encoding='utf-8-sig'))
        return {'accepted': len(result.records), 'retries': result.shelf_tag_retries,
                'rejected': [{'line': row.line, 'key': row.key, 'reason': row.reason} for row in result.shelf_tag_rejections]}
    if args.task == 'history':
        return donation_register_history(DonationRegister(args.state))
    if args.task == 'rechecks':
        store = RecheckStore(Path(args.state).parent / 'recheck.sqlite3')
        if args.recheck_id:
            result = store.read(args.recheck_id)
            if result is None:
                raise ValueError('unknown_recheck')
            return result
        return {'count': len(store.list()), 'items': [{'recheck_id': item['recheck_id'], 'release_version': item['release_version'],
                                                      'created_at': item['created_at'],
                                                      'summary': item['report']['summary']} for item in store.list()]}
    if args.task == 'recheck':
        from .handoff_recheck.service import run_recheck
        factory = (lambda **kwargs: DonationRoundDesk(args.data, **kwargs)) if args.data else (lambda **kwargs: DonationRoundDesk(**kwargs))
        return run_recheck(factory, DonationRegister(args.state), RecheckStore(Path(args.state).parent / 'recheck.sqlite3'),
                           args.release, parse_voids(args.void), parse_handoffs(args.handoff), args.operator)
    donation_round_desk = DonationRoundDesk(args.data) if args.data else DonationRoundDesk()
    if args.task == 'inbox':
        return donation_round_desk.survey()
    if args.task == 'backcheck':
        return donation_round_desk.handoff_check_report.serialize()
    if args.task == 'ticket':
        result = donation_round_desk.detail(args.key)
        if result is None:
            raise ValueError('unknown_ticket')
        return result
    if args.task == 'plan':
        return present_plan(donation_round_desk, args)
    return sign_donation_round(DonationRegister(args.state), donation_round_desk.donation_round(args.budget), args.document, args.expect, args.operator)


def main():
    parser = build_parser()
    try:
        print(json.dumps(run(parser.parse_args()), ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError) as exc:
        parser.exit(2, f'{exc}\n')


if __name__ == '__main__':
    main()
