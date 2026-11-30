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

# 每個會改嘅列：id 同「改之前」嘅 (state, cohort, direction) 一律鎖死；任何一樣唔同 = 拒絕嗰列（同相關合併組）。
LOCK = {
    3: ('H-au-2026-11-26-1', 'covered', ['tag:同場未上過名'], 'model_over'),
    4: ('H-au-2026-11-26-2', 'covered', ['prep:休後第三仗'], 'model_under'),
    5: ('H-au-2026-11-26-3', 'covered', ['days:隔 36–89 日'], 'model_over'),
    6: ('H-tennis-2026-11-25-1', 'covered', ['gap:模型高過市場 ≥10pp'], 'model_over'),
    7: ('H-tennis-2026-11-25-2', 'watching', ['gap:模型低過市場 ≥5pp'], 'model_under'),
    8: ('H-au-2026-11-27-1', 'covered', ['tag:大幅縮程'], 'model_over'),
    9: ('H-au-2026-11-27-2', 'covered', ['prep:久休復出'], 'model_over'),
    10: ('H-tennis-2026-11-27-1', 'covered', ['fav:市場熱門（≥50%）'], 'model_under'),
    11: ('H-nba-2026-11-28-1', 'covered', ['band:模型 ≥80%'], 'model_over'),
    12: ('H-nba-2026-11-28-2', 'covered', ['market:三分'], 'model_over'),
    14: ('H-au-2026-11-28-1', 'covered', ['days:休 ≥90 日'], 'model_over'),
    15: ('H-tennis-2026-11-28-1', 'covered', ['fav:市場冷門（<50%）', 'gap:模型高過市場 ≥10pp'], 'model_over'),
    16: ('H-tennis-2026-11-28-2', 'watching', ['fav:市場熱門（≥50%）', 'gap:模型低過市場 ≥5pp'], 'model_under'),
    17: ('H-tennis-2026-11-28-3', 'covered', ['featured:精選'], 'model_over'),
    18: ('H-hkjc-2026-11-29-1', 'covered', ['tag:跑馬地轉沙田草地'], 'model_under'),
    19: ('H-hkjc-2026-11-29-2', 'covered', ['tag:內檔優勢'], 'model_over'),
}
EXPECTED = {i: v[0] for i, v in LOCK.items()}
# 合併組：主列 → 子列。一組要全部驗證過先會動。
GROUPS = {7: (6, 10, 15, 16, 17), 9: (14,)}
SINGLES = (3, 4, 5, 8, 11, 12, 18, 19)
NEW_COHORT_9 = ['days:休 ≥90 日']
NEW_BORN_9 = '2026-12-01'   # owner 決定：合併後起算日，排除 11-28 或之前（提出 ≥90 日假設時用過嘅賽果）

TENNIS_NOTE = ('網球 row 6/10/15/16/17 合併入本列（row 7）作證據；「向市場收縮」機制由獨立預先登記 forward '
               '（0.9 市場＋0.1 模型；EXP-20261201-04）判。本列保持 watching，L3 只判本列自己嘅 cohort '
               '（模型低過市場 ≥5pp、低估），唔設聯合判尺。')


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


def _check(rows, i):
    """回傳拒絕原因（None = 可以改）。id 唔對係致命（帳被重排）。"""
    ident, state, cohort, direction = LOCK[i]
    row = rows[i - 1]
    if row.get('id') != ident:
        raise ValueError(f'ledger row #{i} id mismatch ({row.get("id")!r} != {ident!r}); refuse retag')
    if row.get('judged_at'):
        return f'#{i} {ident} already judged ({row.get("judged_at")})'
    for key, want in (('state', state), ('cohort', cohort), ('direction', direction)):
        if row.get(key) != want:
            return f'#{i} {ident} {key} {row.get(key)!r} != expected {want!r}'
    return None


def retag(rows, refused=None):
    if len(rows) < 19:
        raise ValueError('ledger rows changed or reordered; refuse retag')
    refused = refused if refused is not None else []
    problems = {i: _check(rows, i) for i in LOCK}
    ok = {i for i, why in problems.items() if not why}
    refused.extend(why for why in problems.values() if why)

    # 1) 舊 covered 重驗（arm 要存在、cohort＋方向對得上）：唔過 = watching
    for i in SINGLES:
        if i in ok and review_ai.effective_state(rows[i - 1]) != 'covered':
            rows[i - 1]['state'] = 'watching'
    for i, row in enumerate(rows, 1):
        if (i not in LOCK and row.get('state') == 'covered' and not row.get('judged_at')
                and not row.get('merged_into') and review_ai.effective_state(row) != 'covered'):
            row['state'] = 'watching'
            _append_note(row, '舊 covered 冇有效 arm（重驗不過）→ watching')

    _TAIL = {18: 'surface_move_post_live 只部分覆蓋：測整個轉場組件。',
             19: 'draw70 只部分覆蓋：測整體檔位權重；原條件未限定沙田。'}
    for i, note in _TAIL.items():
        if i in ok:
            _append_note(rows[i - 1], note)

    # 2) 網球：六合一，主列 7 保持 watching，只判自己嘅 cohort
    kids = GROUPS[7]
    if 7 in ok and all(k in ok for k in kids):
        main = rows[6]
        _append_note(main, TENNIS_NOTE)
        for k in kids:
            _merge_evidence(main, rows[k - 1])
            rows[k - 1].update(state='merged', merged_into=main['id'])
    elif any(k in ok for k in (7,) + kids):
        refused.append('tennis merge group skipped (not every member validated)')

    # 3) AU：row 9（prep:久休復出 >90 日）同 row 14（days:休 ≥90 日）合併，主列明確改用 ≥90 日 cohort
    if 9 in ok and 14 in ok:
        main = rows[8]
        old = list(main['cohort'])
        main['cohort'] = list(NEW_COHORT_9)
        old_born = main.get('born')
        main['born'] = NEW_BORN_9
        main['state'] = 'watching'
        main['arm'] = None
        ev = main.setdefault('evidence', [])
        entry = {'old_born': old_born, 'new_born': NEW_BORN_9, 'note': 'cohort 重新定義（owner 決定合併 row 9／14，用 ≥90 日）', 'old_cohort': old,
                 'new_cohort': list(NEW_COHORT_9), 'old_definition': 'prep:久休復出（休 >90 日，唔含啱啱 90 日）'}
        if entry not in ev:
            ev.append(entry)
        _append_note(main, f'cohort 由 {old} 改為 {NEW_COHORT_9}（≥90 日，含啱啱 90 日；舊定義 >90 日）；'
                           f'合併第 14 條；判決須註明邊界。born 由 {old_born} 重設為 {NEW_BORN_9}（排除 11-28 及之前賽果）；'
                           'state 改 watching、arm 清空，由 L3 判。')
        _merge_evidence(main, rows[13])
        rows[13].update(state='merged', merged_into=main['id'])
    elif 9 in ok or 14 in ok:
        refused.append('AU 9/14 merge group skipped (not every member validated)')
    return rows


def execute(path, apply=False):
    def work():
        original = path.read_text(encoding='utf-8')
        rows = [json.loads(line) for line in original.splitlines() if line.strip()]
        refused = []
        after = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in retag(rows, refused))
        for why in refused:
            print(f'REFUSED {why}')
        # Pretty print the changed rows only, keeping the dry-run reviewable.
        before_rows = [json.loads(line) for line in original.splitlines() if line.strip()]
        for i, (old, new) in enumerate(zip(before_rows, rows), 1):
            if old != new:
                print(f'#{i} {old["id"]}: ' + ', '.join(f'{k}: {old.get(k)!r} → {new.get(k)!r}'
                      for k in ('state', 'merged_into', 'cohort', 'born', 'arm', 'evidence', 'note') if old.get(k) != new.get(k)))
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
