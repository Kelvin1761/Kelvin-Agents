"""退款優惠精選 refund_fav_v1（EXP-20261222-23）：市場第 1 熱門而 Sportsbet 朝早價 <4，紙上 1u。

10:30（悉尼）前寫 AU_Refund_Pick_Preview.json（暫定，forward 唔讀）；之後開跑前封存 AU_Refund_Pick.json（唔再改）。
唔入評分、唔改排名。`python3 au_refund_pick.py` = 對今日起嘅場次跑一次預覽／封存。
"""
from __future__ import annotations

import math
import random
from collections import defaultdict


def pick(prices):
    """Select the unique lowest fixed-win price, requiring a complete field."""
    if not prices:
        return {'status': 'no_pick', 'reason': 'no_prices'}
    if len(prices) < 5:
        return {'status': 'no_pick', 'reason': 'fewer_than_five_runners'}
    if any(isinstance(p, bool) or not isinstance(p, (int, float)) or
           not math.isfinite(p) or p <= 1 for p in prices.values()):
        return {'status': 'no_pick', 'reason': 'missing_price'}
    ordered = sorted(prices.items(), key=lambda pair: pair[1])
    if ordered[0][1] == ordered[1][1]:
        return {'status': 'no_pick', 'reason': 'joint_favourite'}
    if ordered[0][1] >= 4:
        return {'status': 'no_pick', 'reason': 'price_not_below_four'}
    return {'horse_number': str(ordered[0][0]), 'price': ordered[0][1],
            'runners': len(ordered), 'runner_up_price': ordered[1][1]}


def _profits(row):
    result = row['result']
    ordinary = row['price'] - 1 if result == 'win' else -1
    return (ordinary, ordinary + (0.7 if result == 'second' or
            (result == 'third' and row['actual_runners'] >= 8) else 0))


def summarise(rows, *, _groups=True):
    """Return current ROI and day-cluster bootstrap; void/pending never count."""
    groups = defaultdict(list)
    for row in rows:
        if row.get('result') in ('win', 'second', 'third', 'loss'):
            groups[row['day']].append(_profits(row))
    days = sorted(groups)
    count = sum(len(groups[d]) for d in days)
    metrics = {}
    rng = random.Random(20261222)
    samples = [[] for _ in range(2)]
    if days:
        for _ in range(2000):
            drawn = [groups[rng.choice(days)] for _ in days]
            n = sum(map(len, drawn))
            for i in range(2):
                samples[i].append(sum(p[i] for group in drawn for p in group) / n)
    for i, name in enumerate(('ordinary', 'actual_refund')):
        values = sorted(samples[i])
        metrics[name] = {'roi': sum(p[i] for day in days for p in groups[day]) / count if count else None,
                         'ci95': [values[49], values[1949]] if values else None}
    return {'bets': count, 'days': len(days), 'pending': sum(r.get('result') == 'pending' for r in rows),
            'void': sum(r.get('result') == 'void' for r in rows),
            'excluded': sum(r.get('result') == 'excluded' for r in rows), 'metrics': metrics,
            'by_field': ({label: summarise([r for r in rows if isinstance(r.get('actual_runners'), int)
                            and r['actual_runners'] >= low and (high is None or r['actual_runners'] <= high)], _groups=False)
                          for label, low, high in (('8_plus', 8, None), ('under_8', 0, 7))} if _groups else {})}


def evaluation(rows, previous=None):
    """Freeze the earliest complete day on which both registered gates are met."""
    if previous is not None:
        return previous
    days = sorted({r['day'] for r in rows if r.get('result') in ('win', 'second', 'third', 'loss')})
    chosen = []
    for day in days:
        chosen.append(day)
        subset = [r for r in rows if r.get('day') in chosen]
        count = sum(r.get('result') in ('win', 'second', 'third', 'loss') for r in subset)
        if count >= 1000 and len(chosen) >= 30:
            if any(r.get('result') == 'pending' and r.get('day') <= day for r in rows):
                return None   # 截止日或之前仲有未核實賽果：等齊先判
            report = summarise(subset)
            low, high = report['metrics']['actual_refund']['ci95']
            return {'verdict': 'PASS' if low > 1e-9 else 'STOP' if high < -1e-9 else '未分到',
                    'bets': report['bets'], 'days': chosen, 'ci95': [low, high],
                    'bootstrap': 2000, 'seed': 20261222}
    return None


def _latest_scratched(meeting, race, before):
    """開跑前最後一張有呢場名單嘅快照 → 退出馬號。"""
    import json
    from datetime import datetime
    from au_exotic_shadow import exotic
    try:
        snaps = json.loads((meeting / 'Odds.json').read_text(encoding='utf-8')).get('snapshots') or []
    except (OSError, ValueError):
        return set()
    best = None
    for snap in snaps:
        field = (snap.get('field') or {}).get(race)
        if not isinstance(field, dict) or not isinstance(field.get('scratched'), list):
            continue
        at = datetime.fromisoformat(snap['captured_at'])
        at = at if at.tzinfo else at.replace(tzinfo=exotic.early.SYD)
        if at < before and (best is None or at > best[0]):
            best = (at, {str(n) for n in field['scratched']})
    return best[1] if best else set()


def settle_meeting(meeting, *, today=None):
    """只結已封存嘅注。冇賽果 = pending（14 日後 excluded）；頭三名並列 = excluded；
    精選冇名次：開跑前名單寫明退出先 void，否則當輸（保守，寧願估低）。出賽匹數 = 有名次嘅匹數。"""
    import json
    import re
    from datetime import date, datetime, time
    from pathlib import Path
    from zoneinfo import ZoneInfo
    from au_exotic_settlement import atomic_json, results, valid_price
    from au_timetable_evidence import confirmed_abandoned

    meeting = Path(meeting)
    syd = ZoneInfo('Australia/Sydney')
    day = date.fromisoformat(meeting.name[:10])
    today = today or datetime.now(syd).date()
    sealed = json.loads((meeting / 'AU_Refund_Pick.json').read_text(encoding='utf-8'))
    timetable = json.loads((meeting / 'Race_Start_Times.json').read_text(encoding='utf-8'))
    abandoned = {str(n) for n in timetable.get('abandoned') or []} | {str(n) for n in confirmed_abandoned(meeting, datetime.now(syd))}
    result_path = meeting / 'Race_Results_Reflector.md'
    finishes = results(result_path) if result_path.exists() else {}
    text = result_path.read_text(encoding='utf-8', errors='replace') if result_path.exists() else ''
    parts = re.split(r'^## Race (\d+)\s*$', text, flags=re.M)
    unread = {parts[i] for i in range(1, len(parts), 2) if re.search(r'^\d+(?:st|nd|rd|th)=?\s*:\s*#\?', parts[i + 1], flags=re.M)}
    tied = {parts[i] for i in range(1, len(parts), 2) if re.search(r'^[123](?:st|nd|rd)=\s*:', parts[i + 1], flags=re.M)}
    level = {parts[i]: {int(n): int(pos) for pos, n in re.findall(r'^(\d+)th=\s*:\s*#(\d+)\b', parts[i + 1], flags=re.M)}
             for i in range(1, len(parts), 2)}     # 第四名之後並列「4th=:」，共用 parser 唔識
    cutoff = datetime.combine(day, time(10, 30), syd)
    rows = []
    for race, item in sealed.get('races', {}).items():
        if not item.get('sealed_at') or item.get('status') == 'no_pick':
            continue
        race, number = str(race), str(item['horse_number'])
        sealed_at = datetime.fromisoformat(item['sealed_at'])
        captured_at = datetime.fromisoformat(item['price_captured_at'])
        if (sealed_at.tzinfo is None or captured_at.tzinfo is None or sealed_at < cutoff or captured_at >= cutoff
                or not 1 < item['price'] < 4 or not valid_price(item, item['race_start'], item['sealed_at'])):
            raise ValueError(f'invalid seal for race {race}')
        epoch = (timetable.get('races') or {}).get(race)
        start = datetime.fromtimestamp(int(epoch), syd) if epoch else datetime.fromisoformat(item['race_start'])
        positions = {**(finishes.get(race) or {}), **level.get(race, {})}
        placed = list(positions.values())
        if race in abandoned or number in _latest_scratched(meeting, race, start):
            result = 'void'
        elif sealed_at >= start:                       # 更正後開跑時間早過封存 = 唔計
            result = 'excluded'
        elif race in tied or any(placed.count(i) > 1 for i in (1, 2, 3)):
            result = 'excluded'
        elif race in unread or any(i not in placed for i in (1, 2, 3)) or max(placed) > len(placed):   # 冇賽果／未抽齊／欠馬號
            result = 'pending' if (today - day).days <= 14 else 'excluded'
        else:
            result = {1: 'win', 2: 'second', 3: 'third'}.get(positions.get(int(number)), 'loss')
        rows.append({'race': race, 'horse_number': number, 'price': item['price'], 'result': result,
                     'actual_runners': len(placed) or None})
    doc = {'meeting': meeting.name, 'day': meeting.name[:10], 'rows': rows}
    atomic_json(meeting / 'AU_Refund_Pick_Settlement.json', doc)
    return doc


def update(root, archive, work, review_day, *, public=None):
    """Rebuild cumulative paper results once per meeting, preferring Archive."""
    import json
    from pathlib import Path
    from au_exotic_settlement import atomic_json

    folders = {}
    for base in (Path(root), Path(archive)):
        if base.is_dir():
            for folder in sorted(base.iterdir()):
                if (folder.is_dir() and '2026-12-22' <= folder.name[:10] <= review_day.isoformat()
                        and (folder / 'AU_Refund_Pick.json').is_file()):
                    folders[folder.name] = folder
    rows, errors = [], []
    for folder in folders.values():
        try:
            doc = settle_meeting(folder)
            rows.extend(dict(row, day=doc['day']) for row in doc['rows'])
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append(f'{folder.name}: {type(exc).__name__}: {exc}')
    path = Path(work) / 'au-refund-pick-status.json'
    verdict = None
    for source in (public, path):       # 凍結判決以共用副本為先，換 checkout 都唔會重判
        if verdict is None and source is not None and Path(source).exists():
            verdict = json.loads(Path(source).read_text(encoding='utf-8')).get('evaluation')
    if not errors:
        verdict = evaluation(rows, verdict)
    report = summarise(rows)
    status = {**report, 'races_collected': report['bets'], 'eligible_days': report['days'],
              'target_races': 1000, 'min_days': 30, 'evaluation': verdict,
              'ready': verdict is not None and not errors, 'errors': errors}
    atomic_json(path, status)
    if public is not None:   # dashboard 讀呢份（唔同 checkout 出版都搵到）
        atomic_json(public, status)
    if errors:
        raise RuntimeError('; '.join(errors))
    return status


def run_for_meeting(meeting, now, *, clock=None):
    """Build a preview or seal eligible races using the shared early-price reader."""
    import fcntl
    import json
    import tempfile
    from datetime import datetime, time
    from pathlib import Path
    from au_exotic_shadow import exotic
    from au_exotic_settlement import atomic_json

    meeting = Path(meeting)
    if now.utcoffset() is None:
        raise ValueError('timezone-aware clock required')
    clock = clock or (lambda: datetime.now(exotic.early.SYD))
    day = meeting.name[:10]
    cutoff = datetime.combine(datetime.fromisoformat(day).date(), time(10, 30), exotic.early.SYD)
    before = now < cutoff
    path = meeting / ('AU_Refund_Pick_Preview.json' if before else 'AU_Refund_Pick.json')
    with (meeting / '.au_refund_pick.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None        # 另一個程序做緊，下一輪再試；出版唔等
        doc = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {
            'schema_version': 1, 'rule': 'refund_fav_v1', 'races': {}}
        odds = json.loads((meeting / 'Odds.json').read_text(encoding='utf-8'))
        snapshots = []
        for snap in odds.get('snapshots') or []:
            try:
                at = datetime.fromisoformat(snap['captured_at'])
                if at.utcoffset() is None:
                    at = at.replace(tzinfo=exotic.early.SYD)
                if at <= now and at < cutoff:
                    snapshots.append((at, snap))
            except (KeyError, TypeError, ValueError):
                continue
        if not snapshots:
            return doc
        # 價同出賽名單都用同一張 10:30 前快照：之後先退出嘅係作廢，唔會換馬。
        captured, latest = max(snapshots, key=lambda pair: pair[0])
        # Delegate price parsing and the cutoff rule to the one canonical implementation.
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'Odds.json'
            source.write_text(json.dumps({'snapshots': [s for _, s in snapshots]}), encoding='utf-8')
            prices = exotic.early.early_prices(source, day)
        timetable = json.loads((meeting / 'Race_Start_Times.json').read_text(encoding='utf-8'))
        abandoned = {str(n) for n in timetable.get('abandoned') or []}
        for key, epoch in sorted((timetable.get('races') or {}).items(), key=lambda kv: int(kv[0])):
            race = int(key)
            if key in abandoned:
                continue
            if not before and key in doc['races']:
                continue
            start = datetime.fromtimestamp(int(epoch), exotic.early.SYD)
            if start.date().isoformat() != day or clock() >= start:
                continue
            quoted = (latest.get('races') or {}).get(key) or {}
            names, _ = exotic._racecard_field(meeting, race, now)      # 只攞馬名
            field = (latest.get('field') or {}).get(key) or {}
            if isinstance(field.get('runners'), list) and isinstance(field.get('scratched'), list):
                active = {str(n) for n in field['runners']} - {str(n) for n in field['scratched']}
            else:   # 舊格式冇名單：都係用同一張快照有報價嘅馬，唔用之後嘅排位表
                active = {str(n) for n in quoted if str(n).isdigit()}
            active -= {str(n) for n, item in quoted.items() if exotic._scratched(item)}
            result = pick({n: prices.get(key, {}).get(n) for n in active})
            if 'horse_number' in result:
                result.update(horse_name=names.get(result['horse_number'], ''),
                              price_captured_at=captured.isoformat(), race_start=start.isoformat(),
                              active_numbers=sorted(active, key=int))
                if not before:
                    sealed_at = clock()
                    if sealed_at >= start:
                        continue
                    result['sealed_at'] = sealed_at.isoformat()
            doc['races'][key] = result
            atomic_json(path, doc)
        return doc


def run_all(root, now=None):
    """今日起每個場次預覽／封存一次；一個場次壞唔影響其他。→ {'meetings', 'errors'}"""
    import re
    import sys
    from datetime import datetime
    from pathlib import Path
    from zoneinfo import ZoneInfo

    now = now or datetime.now(ZoneInfo('Australia/Sydney'))
    done, errors = 0, []
    for meeting in sorted(Path(root).iterdir()):
        if not (re.match(r'\d{4}-\d{2}-\d{2} .+ Race \d+-\d+$', meeting.name) and meeting.name[:10] >= now.date().isoformat()
                and not (meeting / '.analysis_pending').exists()   # 未准出版／已取消
                and all((meeting / f).is_file() for f in ('Odds.json', 'Race_Start_Times.json'))):
            continue
        try:
            done += run_for_meeting(meeting, now) is not None
        except Exception as exc:  # noqa: BLE001 - 逐場獨立
            errors.append(f'{meeting.name}: {type(exc).__name__}: {exc}')
            print(errors[-1], file=sys.stderr)
    return {'meetings': done, 'errors': errors}


if __name__ == '__main__':
    import json
    import sys
    from au_exotic_shadow import exotic
    report = run_all(exotic.model_probability.default_root('au'))
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(1 if report['errors'] else 0)
