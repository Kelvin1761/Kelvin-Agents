#!/usr/bin/env python3
"""One-off Astra ledger retag; dry-run by default, guarded against reordered rows."""
import argparse
import fcntl
import json
import os
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_ai

EXPECTED = {
    3: 'H-au-2026-11-26-1', 4: 'H-au-2026-11-26-2', 5: 'H-au-2026-11-26-3',
    6: 'H-tennis-2026-11-25-1', 7: 'H-tennis-2026-11-25-2', 8: 'H-au-2026-11-27-1',
    9: 'H-au-2026-11-27-2', 10: 'H-tennis-2026-11-27-1', 12: 'H-nba-2026-11-28-2',
    14: 'H-au-2026-11-28-1', 15: 'H-tennis-2026-11-28-1', 16: 'H-tennis-2026-11-28-2',
    17: 'H-tennis-2026-11-28-3', 18: 'H-hkjc-2026-11-29-1', 19: 'H-hkjc-2026-11-29-2',
}


ALLOWED_OLD_STATES = frozenset({'covered', 'watching'})
EXPECTED_OLD_STATES = {i: ALLOWED_OLD_STATES for i in EXPECTED}


def _append_note(row: dict, note: str) -> None:
    prev = (row.get('note') or '').strip()
    if not prev:
        row['note'] = note
    elif note not in prev:
        row['note'] = f'{prev}；{note}'


def _merge_evidence(parent: dict, child: dict) -> None:
    ev = parent.setdefault('evidence', [])
    entry = {k: child[k] for k in ('id', 'cohort', 'why', 'direction') if child.get(k) is not None}
    day = child.get('source_day') or child.get('born')
    if day is not None:
        entry['date'] = day
    if entry and entry not in ev:
        ev.append(entry)
    for item in child.get('evidence') or []:
        if item not in ev:
            ev.append(item)


def retag(rows):
    if len(rows) < 19:
        raise ValueError('ledger rows changed or reordered; refuse retag')
    for i, ident in EXPECTED.items():
        row = rows[i - 1]
        if row.get('id') != ident:
            raise ValueError(f'ledger row #{i} id mismatch ({row.get("id")!r} != {ident!r}); refuse retag')
        if row.get('judged_at'):
            raise ValueError(f'ledger row #{i} {ident} already judged ({row.get("judged_at")}); refuse retag')
        old_state = row.get('state')
        if old_state not in EXPECTED_OLD_STATES[i]:
            raise ValueError(f'ledger row #{i} {ident} unexpected state {old_state!r}; refuse retag')
    for i in (3, 4, 5, 7, 8, 12, 18, 19):
        rows[i - 1]['state'] = 'watching'
    _append_note(rows[6], '市場收縮假設；全盤校準未有直接 arm，精選為子群。')
    if isinstance(rows[8].get('cohort'), list):
        rows[8]['cohort'] = ['days:休 ≥90 日' if c == 'days:休 >90 日' else c for c in rows[8]['cohort']]
    _append_note(rows[8], '合併第 14 條（>90 日與 ≥90 日）；主列統一用 ≥90，判決須註明邊界。H3 為對應 arm。')
    for i in (6, 10, 15, 16, 17):
        _merge_evidence(rows[6], rows[i - 1])
        rows[i - 1].update(state='merged', merged_into=rows[6]['id'])
    _merge_evidence(rows[8], rows[13])
    rows[13].update(state='merged', merged_into=rows[8]['id'])
    _append_note(rows[17], 'surface_move_post_live 只部分覆蓋：測整個轉場組件。')
    _append_note(rows[18], 'draw70 只部分覆蓋：測整體檔位權重；原條件未限定沙田。')
    return rows


def execute(path, apply=False):
    def work():
        original = path.read_text(encoding='utf-8')
        rows = [json.loads(line) for line in original.splitlines() if line.strip()]
        after = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in retag(rows))
        # Pretty print the changed rows only, keeping the dry-run reviewable.
        before_rows = [json.loads(line) for line in original.splitlines() if line.strip()]
        for i, (old, new) in enumerate(zip(before_rows, rows), 1):
            if old != new:
                print(f'#{i} {old["id"]}: ' + ', '.join(f'{k}: {old.get(k)!r} → {new.get(k)!r}'
                      for k in ('state', 'merged_into', 'cohort', 'evidence', 'note') if old.get(k) != new.get(k)))
        if apply and after != original:
            backup = path.with_name(path.name + '.bak_' + date.today().isoformat())
            if backup.exists():
                raise FileExistsError(f'backup already exists: {backup}')
            shutil.copy2(path, backup)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.hypotheses.', suffix='.tmp')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                    fh.write(after)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            print(f'backup: {backup}')
    if not apply:
        work()
        return
    with path.with_suffix('.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            work()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--ledger', type=Path, default=review_ai.ledger_path())
    args = parser.parse_args()
    execute(args.ledger, args.apply)


if __name__ == '__main__':
    main()
