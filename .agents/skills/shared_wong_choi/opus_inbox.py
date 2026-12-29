"""排程診斷同需要人手覆核嘅板項目共用嘅 Opus 收件匣。"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shared_racing/scripts'))
import ledger_io


def put(control, ident, label, cause, diagnosis_path, now):
    path = Path(control) / 'self_repair/opus_inbox.jsonl'

    def update(rows):
        for row in rows:
            if row['id'] == ident:
                if row['status'] == 'resolved' and row.get('resolution') == 'board_cleared':   # 板上復發：重開
                    row.pop('resolved_at', None)
                    row.pop('resolution', None)
                    row.update(status='open', cause=cause, diagnosis_path=str(diagnosis_path), created_at=now.isoformat())
                    return rows
                # 診斷完成後可將原始 bundle 換成診斷書；巡查重跑唔好蓋返舊內容。
                if row['status'] == 'open' and str(diagnosis_path).endswith('.diagnosis.md'):
                    row.update(cause=cause, diagnosis_path=str(diagnosis_path))
                return rows
        rows.append(dict(id=ident, label=label, cause=cause, diagnosis_path=str(diagnosis_path),
                         created_at=now.isoformat(), status='open'))
        return rows

    ledger_io.rewrite_jsonl(path, update)


BOARD_PREFIXES = ('problem_board.', 'data_health.')     # 每日板交嚟嘅覆核：Opus 收，唔提 Kelvin


def close_board_items(control, current, readable_boards, now):
    """每日板交嚟、而家板上已經冇咗嘅項目標 resolved（板讀唔到就唔郁）。"""
    path = Path(control) / 'self_repair/opus_inbox.jsonl'
    if not path.exists():
        return

    def update(rows):
        for row in rows:
            board = str(row.get('id', '')).split('.', 1)[0]
            if (row.get('status') == 'open' and str(row.get('id', '')).startswith(BOARD_PREFIXES)
                    and board in readable_boards and row['id'] not in current):
                row.update(status='resolved', resolved_at=now.isoformat(), resolution='board_cleared')
        return rows

    ledger_io.rewrite_jsonl(path, update)


def follow_up(control, now, send, resolved=()):
    path = Path(control) / 'self_repair/opus_inbox.jsonl'
    if not path.exists():
        return
    with ledger_io.locked(path):
        bad = []
        rows = ledger_io.read_jsonl(path, bad)
        if bad:
            # 壞行唔好拖垮 self_repair 通知步驟（覆核乙）；唔改寫檔案（免得食咗壞行），stderr 留低等人核對。
            print(f'opus_inbox.jsonl 有 {len(bad)} 行壞，略過：{path}', file=sys.stderr)
            return
        if not any(row['status'] == 'open' for row in rows):
            return
        from shared_wong_choi import notice_intake
        processed = {i['opus_id'] for i in notice_intake._incidents(path.parent).values()
                     if i.get('opus_id') and i.get('status') in ('no_fix', 'ready', 'saving', 'saved', 'verified', 'needs_kelvin')}
        for row in rows:
            if row['status'] != 'open':
                continue
            if row['label'] in resolved or row['id'] in processed:
                row.update(status='resolved', resolved_at=now.isoformat())
            elif (not row['id'].startswith(BOARD_PREFIXES) and not row.get('reminded_at') and
                  now.timestamp() - datetime.fromisoformat(row['created_at']).timestamp() >= timedelta(hours=24).total_seconds()):
                label = ' '.join(row['label'].split())[:52]
                if not send(f"排程 {label} 等 Opus 收貨已滿 24 小時，請核對待辦。"):
                    continue
                row['reminded_at'] = now.isoformat()
            else:
                continue
            # 逐件送達即寫收據，下一件失敗都唔會重發上一件。
            ledger_io.atomic_write_text(path, ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
