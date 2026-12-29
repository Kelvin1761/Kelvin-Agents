"""Settle sealed exotic combinations separately; never modify the shadow."""
from __future__ import annotations

import json
import math
import os
import random

MIN_DAYS = 10  # EXP-20261218-11 pre-registration
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from au_betting import RE_FINISH
import re

LABELS = ('Q', 'Exacta', 'Trifecta')


def atomic_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write('\n')
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def results(path):
    # Same reflector and finish parser as au_betting.settle_data.
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    parts = re.split(r'^## Race (\d+)\s*$', text, flags=re.M)
    out = {}
    for i in range(1, len(parts), 2):
        body = parts[i + 1]
        # The existing betting regex omits "1st=:" dead-heat lines.
        if re.search(r'^[123](?:st|nd|rd)=\s*:', body, flags=re.M):
            out[parts[i]] = {}
        else:
            out[parts[i]] = {int(n): int(pos) for pos, n in RE_FINISH.findall(body)}
    return out


def valid_price(item, start, sealed_at):
    try:
        price = item['price']
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 1:
            return False
        at = datetime.fromisoformat(item['price_captured_at'])
        race_start = datetime.fromisoformat(start)
        sealed = datetime.fromisoformat(sealed_at)
        return (at.utcoffset() is not None and race_start.utcoffset() is not None
                and sealed.utcoffset() is not None and at < race_start and sealed < race_start)
    except (KeyError, TypeError, ValueError):
        return False


def preview_meeting(meeting):
    """Compute the same rows as nightly settlement without writing them."""
    meeting = Path(meeting)
    shadow = json.loads((meeting / 'AU_Exotic_Shadow.json').read_text(encoding='utf-8'))
    result_path = meeting / 'Race_Results_Reflector.md'
    finishes = results(result_path)
    result_text = result_path.read_text(encoding='utf-8', errors='replace')
    parts = re.split(r'^## Race (\d+)\s*$', result_text, flags=re.M)
    result_scratches = {parts[i]: {int(n) for n in re.findall(
        r'^.*?#(\d+)\b[^\n]*(?:scratched|退出)[^\n]*$', parts[i + 1], flags=re.M | re.I)}
        for i in range(1, len(parts), 2)}
    rows = []
    for race, data in shadow.get('races', {}).items():
        if not data.get('sealed_at'):
            continue
        finish = finishes.get(str(race), {})
        scratches = {int(n) for n in (data.get('scratched') or []) if str(n).isdigit()}
        scratches |= result_scratches.get(str(race), set())
        for label in LABELS:
            for item in data.get(label) or []:
                combo = [int(n) for n in item['combo']]
                result = 'pending'
                reason = None
                positions = list(finish.values())
                # Ties require special dividend rules, so leave the whole race pending.
                if any(n in scratches for n in combo):
                    result, reason = 'void', 'confirmed_scratched'
                elif all(positions.count(i) == 1 for i in range(1, len(combo) + 1)):
                    if all(n in finish for n in combo):
                        actual = [next(n for n, p in finish.items() if p == i) for i in range(1, len(combo) + 1)]
                        won = set(combo) == set(actual) if label == 'Q' else combo == actual
                        result = 'win' if won else 'loss'
                priced = valid_price(item, data.get('race_start'), data.get('sealed_at'))
                rows.append({'race': str(race), 'type': label, 'combo': combo, 'result': result,
                             'void_reason': reason, 'price': item.get('price'), 'priced': priced,
                             'price_captured_at': item.get('price_captured_at'), 'race_start': data.get('race_start'),
                             'ev': item.get('ev'), 'bonus_conversion': item.get('bonus_conversion')})
    return {'meeting': meeting.name, 'day': meeting.name[:10], 'rows': rows}


def settle_meeting(meeting):
    meeting = Path(meeting)
    doc = preview_meeting(meeting)
    atomic_json(meeting / 'AU_Exotic_Shadow_Settlement.json', doc)
    return doc


def summary(rows):
    def section(items):
        live = [r for r in items if r['result'] in ('win', 'loss') and r['priced']]
        profit = sum(r['price'] - 1 if r['result'] == 'win' else -1 for r in live)
        bonus = sum(r['price'] - 1 for r in live if r['result'] == 'win')
        return {'bets': len(live), 'wins': sum(r['result'] == 'win' for r in live),
                'profit': profit, 'roi': profit / len(live) if live else None,
                'bonus_conversion': bonus / len(live) if live else None,
                'voids': sum(r['priced'] and r['result'] == 'void' for r in items)}
    report = {}
    for label in (*LABELS, 'total'):
        selected = [r for r in rows if label == 'total' or r['type'] == label]
        report[label] = {'all': section(selected),
                         'ev_positive': section([r for r in selected if isinstance(r.get('ev'), (int, float)) and r['ev'] > 0])}
    return report


def update(root, archive, work, review_day):
    """Retry recent meetings, then aggregate settlement files once per meeting."""
    roots = [Path(root), Path(archive)]
    folders = {}
    for base in roots:
        if base.is_dir():
            for folder in sorted(base.iterdir()):
                if (folder.is_dir() and '2026-12-18' <= folder.name[:10] <= review_day.isoformat()
                        and (folder / 'AU_Exotic_Shadow.json').is_file()):
                    folders[folder.name] = folder  # archive wins
    errors = []
    for folder in folders.values():
        if folder.name[:10] <= review_day.isoformat() and (folder / 'Race_Results_Reflector.md').is_file():
            try:
                settle_meeting(folder)
            except Exception as exc:
                errors.append(f'{folder.name}: {type(exc).__name__}: {exc}')
    rows = []
    for folder in folders.values():
        path = folder / 'AU_Exotic_Shadow_Settlement.json'
        if path.is_file():
            doc = json.loads(path.read_text(encoding='utf-8'))
            rows.extend(dict(r, day=doc['day']) for r in doc['rows'])
    report = summary(rows)
    count = report['total']['all']['bets']
    # Count the same eligible records as the pre-registered day clusters.
    groups = defaultdict(list)
    for r in rows:
        if r['priced'] and r['result'] in ('win', 'loss'):
            groups[r['day']].append(r['price'] - 1 if r['result'] == 'win' else -1)
    status_path = Path(work) / 'au-exotic-shadow-forward-status.json'
    previous = json.loads(status_path.read_text(encoding='utf-8')) if status_path.exists() else {}
    evaluation = previous.get('evaluation')
    if count >= 300 and evaluation is None and not errors:
        chosen = []
        n = 0
        for day in sorted(groups):
            chosen.append(day)
            n += len(groups[day])
            if n >= 300 and len(chosen) >= MIN_DAYS:
                break
        # A day-clustered bootstrap needs enough days: judge only at >=300 bets AND >=MIN_DAYS days.
        if n >= 300 and len(chosen) >= MIN_DAYS:
            rng = random.Random(20261218)
            values = []
            for _ in range(2000):
                sample = [groups[rng.choice(chosen)] for _ in chosen]
                values.append(sum(map(sum, sample)) / sum(map(len, sample)))
            lower = sorted(values)[49]
            evaluation = {'verdict': 'PASS' if lower > 0 else 'FAIL', 'lower_95': lower,
                          'days': chosen, 'bets': n, 'bootstrap': 2000, 'seed': 20261218}
    # 只讀報告：用凍結判決嗰批日子重計 ROI（evaluation 本身一字不改；total 之後會繼續變）。
    frozen_report = None
    if isinstance(evaluation, dict) and isinstance(evaluation.get('days'), list):
        picked = [v for day in evaluation['days'] for v in groups.get(day, [])]
        frozen_report = {'bets': len(picked), 'roi': sum(picked) / len(picked) if picked else None}
    status = {'races_collected': count, 'target_races': 300, 'min_days': MIN_DAYS, 'evaluation': evaluation,
              'frozen_report': frozen_report,
              'eligible_days': len(groups), 'report': report, 'errors': errors,
              'ready': evaluation is not None and not errors}
    atomic_json(status_path, status)
    if errors:
        raise RuntimeError('; '.join(errors))
    return status
