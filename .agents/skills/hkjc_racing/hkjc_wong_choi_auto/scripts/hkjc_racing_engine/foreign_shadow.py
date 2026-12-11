"""Display-only visitor assessment; never changes the model's scoring inputs."""
from __future__ import annotations

import csv
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import scoring
from .features.form import FormScorer


def is_visitor(horse):
    from .tags import is_foreign
    return is_foreign(horse)


def rating_value(horse):
    info = horse.get('foreign_assessment') or {}
    return info.get('international_rating') if info.get('international_rating') is not None else info.get('hk_rating')


@lru_cache(maxsize=8)
def international_day_stats(path, as_of):
    """Identify international meeting dates from race names, then use all races that day."""
    if not as_of:
        return {}
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as f:
            rows = [r for r in csv.DictReader(f) if r.get('Date', '') and r['Date'] < as_of]
    except (OSError, csv.Error):
        return {}
    names = ('香港盃', '冠軍一哩賽', '主席短途獎', '女皇盃')
    # 歷史 CSV 的 Course 欄實際是賽事名，Going 才是班次／途程；資料由 2024-09 起。
    days = {r['Date'] for r in rows if any(name in (r.get('Course') or '') for name in names)}
    counts = {}
    for row in rows:
        if row.get('Date') not in days:
            continue
        try:
            rank = int(row['Rank'])
        except (KeyError, ValueError, TypeError):
            continue
        if rank <= 0:
            continue
        for group in ('Jockey', 'Trainer'):
            name = row.get(group, '').strip()
            if name:
                tally = counts.setdefault((group, name), [0, 0])
                tally[0] += 1
                tally[1] += rank <= 3
    return counts


def formsheet_rows(text, horse_no, horse_name, as_of):
    """Read the already-extracted starter PDF, in newest-first order."""
    header = re.search(rf"(?m)^\s*{re.escape(str(horse_no))}\s+{re.escape(horse_name)}(?:\s|\s*\([^\n]*?\))[^\n]*\b\d+\s*磅", text)
    if not header:
        return []
    tail = text[header.end():]
    next_header = re.search(r"(?m)^\s*\d+\s+[^\n]{1,100}\s+\(\d+\)\s+\d+\s*磅", tail)
    if next_header:
        tail = tail[:next_header.start()]
    rows = []
    for line in tail.splitlines():
        match = re.match(r"^\s*(\d+/\d+)(?:\([^)]*\))?\s+(\d{1,2}/\d{1,2}/\d{2,4})\s+\S+\s+(\S+)", line)
        if not match or '港沙田' in line or '港跑馬地' in line:
            continue
        try:
            raw = match.group(2)
            date = datetime.strptime(raw, '%d/%m/%Y' if len(raw.rsplit('/', 1)[1]) == 4 else '%d/%m/%y').date().isoformat()
        except ValueError:
            continue
        if not as_of or date >= as_of:
            continue
        token = match.group(3)
        group = re.match(r'^(G[123])', token, re.I)
        level = group.group(1).upper() if group else ('L' if token == 'L' else '其他')
        rows.append({'date': date, 'rank': match.group(1), 'class_level': level})
    return sorted(rows, key=lambda r: r['date'], reverse=True)


def _parse_race_date(raw):
    """Facts 用 20/07/2024，formsheet 轉咗 ISO；兩種都收，其他（空、'-'）當冇日期。"""
    text = str(raw or '').strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def past_rows(rows, as_of):
    try:
        cutoff = datetime.strptime(as_of or '', '%Y-%m-%d').date()
    except ValueError:
        return []
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        date = _parse_race_date(row.get('date'))
        if date is not None and date < cutoff:
            result.append(row)
    return result


def assess(horse, top_rating, counts, as_of=None):
    info = horse.setdefault('foreign_assessment', {})
    rating = rating_value(horse)
    gap = top_rating - rating if top_rating is not None and rating is not None else None
    if gap is None:
        rating_score = None
    elif gap <= scoring.WEIGHT_RATING_GAP_HEAVY:
        rating_score = scoring.WEIGHT_MICRO_WEIGHTS.get('heavy_weight_base', 70.0)
    elif gap >= scoring.WEIGHT_RATING_GAP_LIGHT:
        rating_score = scoring.WEIGHT_MICRO_WEIGHTS.get('light_weight_base', 54.0)
    else:
        rating_score = scoring.WEIGHT_MICRO_WEIGHTS.get('base', 64.0)
    data = horse.get('_data') or {}
    local_dates = str(data.get('recent_6_detail') or '')
    rows = [r for r in past_rows(data.get('pdf_overseas_races', []), as_of)
            if str(r.get('rank', '')).split('/')[0].strip().isdigit()
            and int(str(r['rank']).split('/')[0].strip()) > 0
            and not (str(r.get('date') or '').strip() not in ('', '-', 'N/A') and str(r['date']).strip() in local_dates)]
    form = FormScorer({'_data': {'pdf_overseas_races': rows}}, {}).compute()[0] if rows else None
    people = {}
    for group, key in [('Jockey', 'jockey'), ('Trainer', 'trainer')]:
        n, places = counts.get((group, str(horse.get(key) or '').strip()), (0, 0))
        people[key] = {'starts': n, 'score': 100 * places / n if n >= 5 else None}
    rates = [p['score'] for p in people.values() if p['score'] is not None]
    people_score = sum(rates) / len(rates) if rates else None
    components = {'rating': rating_score, 'overseas_form': form, 'people': people_score}
    # 騎練係「國際賽日入三率 %」，同另外兩項（60 中性嘅 0–100 分）唔同尺，唔可以平均；
    # 只顯示、唔入 shadow 總分（Opus 2026-12-11）。
    present = [v for k, v in components.items() if k != 'people' and v is not None]
    info.update({'status': 'shadow', 'rating_gap': gap, 'components': components,
                 'people_detail': people, 'overseas_classes': [r.get('class_level') for r in rows[:6]],
                 'score': sum(present) / len(present) if present else None})
    return info


def apply(horses, race_date, history_path=None, meeting_dir=None):
    if history_path is None:
        from wongchoi_paths import HK_RACING
        history_path = HK_RACING / 'HKJC_Race_Results_Database/comprehensive_stats/Full/race_results_Full.csv'
    counts = international_day_stats(str(history_path), str(race_date or ''))
    ratings = [rating_value(h) for h in horses.values() if isinstance(h, dict)]
    ratings = [r for r in ratings if r is not None]
    top = max(ratings) if ratings else None
    pdf_text = ''
    if meeting_dir:
        candidates = sorted(Path(meeting_dir).glob('*全日出賽馬匹資料 (PDF).md'))
        if candidates:
            try:
                pdf_text = candidates[0].read_text(encoding='utf-8')
            except OSError:
                pass
    for no, h in horses.items():
        if isinstance(h, dict) and is_visitor(h):
            data = h.get('_data') or {}
            existing = past_rows(data.get('pdf_overseas_races') or [], str(race_date or ''))
            has_ranks = any(isinstance(r, dict) and str(r.get('rank', '')).split('/')[0].strip().isdigit() and int(str(r['rank']).split('/')[0]) > 0 for r in existing)
            if not has_ranks and pdf_text:
                # Copy into a temporary assessment view: never change scoring inputs.
                view = dict(h)
                view['_data'] = dict(data, pdf_overseas_races=formsheet_rows(
                    pdf_text, no, str(h.get('horse_name') or ''), str(race_date or '')))
                assess(view, top, counts, race_date)
            else:
                assess(h, top, counts, race_date)
