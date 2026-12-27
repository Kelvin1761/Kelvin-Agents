"""Visitor assessment; class weights were preregistered without selecting on results."""
from __future__ import annotations

import csv
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from . import margins, scoring
# 預先登記的級別權重，並非用賽果挑選。
CLASS_WEIGHTS = {'G1': 1.0, 'G2': 0.9, 'G3': 0.85, 'L': 0.8, '其他': 0.7}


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


def _formsheet_section(text, horse_no, horse_name):
    header = re.search(rf"(?m)^\s*{re.escape(str(horse_no))}\s+{re.escape(horse_name)}(?:\s|\s*\([^\n]*?\))[^\n]*\b\d+\s*磅", text)
    if not header:
        return ''
    tail = text[header.end():]
    race_title = r"(?m)^[ \t]*第[一二三四五六七八九十]+場[ \t]*RACE[ \t]*(\d+)"
    previous_titles = list(re.finditer(race_title, text[:header.start()]))
    current_race = previous_titles[-1].group(1) if previous_titles else None
    boundaries = (
        r"(?m)^[ \t]*\d+[ \t]+[^\n]{1,100}\s+\(\d+\)\s+\d+\s*磅",
        r"(?m)^[ \t]*\d+[ \t]*匹出賽馬匹",
    )
    matches = [m.start() for pattern in boundaries if (m := re.search(pattern, tail))]
    matches.extend(m.start() for m in re.finditer(race_title, tail)
                   if current_race is None or m.group(1) != current_race)
    return tail[:min(matches)] if matches else tail


def formsheet_stats(text, horse_no, horse_name):
    """Return PDF summary counts without inferring unavailable categories."""
    section = _formsheet_section(text, horse_no, horse_name)
    labels = ('右轉跑道', '同程', '快地', '好地', '黏地', '軟/爛地', '一級賽', '久休復出')
    result = {}
    for label in labels:
        match = re.search(rf"(?<![\w]){re.escape(label)}\s*:\s*(\d+)\s*\((\d+(?:-\d+){{4}})\)", section)
        if match:
            result[label] = {'starts': int(match.group(1)), 'finishes': [int(n) for n in match.group(2).split('-')]}
    return result


def _parse_formsheet_tail(rest, rank, runners):
    """解析排位表 PDF 檔位之後嘅時間／分段名次／勝負距離欄。

    兼容兩種官方走位格式：
    - 三段走位（如 1600–2400m，馬匹末段為 `-`）：`<頭馬時間> - p1 p2 p3 <名次+勝負距離> <賠率+冠軍>`
    - 兩段走位（如日本 1000–1200m，馬匹末段為 `34.70`）：`<頭馬時間> 34.70 - p2 p3 <名次+勝負距離> <賠率+冠軍>`
    勝負距離只讀對應嗰一欄，認唔到回 None，永遠唔讀下一欄（賠率）。
    """
    after_wt_str = None
    wt = re.search(r'(?:^|\s|\d\.\d{2})(\d\.\d{2}\.\d{1,2})\s+(.*)$', rest)
    if wt:
        after_wt_str = wt.group(2)
    else:
        wt_dash = re.match(
            r'^(?:-|\d{1,2}\.\d{2})\s+(?:-|\d{1,2}\.\d{2})\s+(?:-|\d{1,2}\.\d{2})\s+-\s+(.*)$',
            rest.strip(),
        )
        if wt_dash:
            after_wt_str = wt_dash.group(1)
        elif rest.lstrip().startswith('- '):
            after_wt_str = rest.lstrip()
    if not after_wt_str:
        return None

    tokens = after_wt_str.split()
    max_pos = runners if isinstance(runners, int) and runners > 0 else 30

    def _is_pos(tok):
        return tok == '-' or (tok.isdigit() and 1 <= int(tok) <= max_pos)

    def _is_last_sec_float(tok):
        return bool(re.fullmatch(r'\d{1,2}\.\d{2}', tok))

    def _looks_like_odds_col(tok):
        # 賠率（例 41、23.13、12/1、Evens）＋可選熱門標記（F/CF/EF/JF），之後只准接冠軍馬名：
        # 中文字或大楷英文開頭（日本賽事冠軍馬係英文，例 `2.7FMon`）。純英文字（例 Evensong、Mon）
        # 唔算賠率 —— Astra r4。
        return bool(re.fullmatch(r'(?:\d+(?:\.\d+|/\d+)?|Evens(?![a-z]))(?:[CEJ]?F)?(?:(?:[^\x00-\x7F]|[A-Z]).*)?', tok))

    # 勝負距離欄後面必定有賠率／冠軍欄（margin_token 永遠唔可以係行尾最後一個 token），
    # 防止行尾任何數字（例如 `- 6 5 4 41.0` 嘅 `41.0`）被誤當成勝負距離。
    pos_tokens = None
    margin_token = None
    if len(tokens) >= 6 and _is_last_sec_float(tokens[0]) and all(_is_pos(t) for t in tokens[1:4]):
        pos_tokens = tokens[1:4]
        margin_idx = 4
    elif len(tokens) >= 6 and tokens[0] == '-' and all(_is_pos(t) for t in tokens[1:4]) and _looks_like_odds_col(tokens[5]):
        pos_tokens = tokens[1:4]
        margin_idx = 4
    elif len(tokens) >= 5 and tokens[0] == '-' and _is_pos(tokens[1]) and _is_pos(tokens[2]):
        pos_tokens = tokens[0:3]
        margin_idx = 3
    else:
        return None
    # Astra r3：勝負距離欄後面一定要跟住賠率欄先信；冇（例如尾段 `- 6 5 41.0 冠軍馬`
    # 缺勝負距離欄，41.0 其實係賠率）就當冇勝負距離，馬位留空。
    margin_token = tokens[margin_idx]
    if margin_idx + 1 >= len(tokens) or not _looks_like_odds_col(tokens[margin_idx + 1]):
        margin_token = ''

    sectional_positions = [int(x) if x.isdigit() else None for x in pos_tokens]
    final_section_position = sectional_positions[-1]
    if rank == 1:
        beaten_lengths = 0.0
    else:
        rank_str = str(rank)
        margin = margin_token[len(rank_str):] if margin_token.startswith(rank_str) else ''
        if margin and '/' not in margin:  # 冇勝負距離或認唔到時回 None，永遠唔讀下一欄（賠率）
            bl = margins.to_lengths(margin)
            beaten_lengths = bl if isinstance(bl, (int, float)) and 0 < bl <= 60 else None
        else:
            beaten_lengths = None
    return sectional_positions, final_section_position, beaten_lengths


def formsheet_rows(text, horse_no, horse_name, as_of):
    """Read the already-extracted starter PDF, in newest-first order.
    日期截斷一律經 `pre_race_rows`：日期必須嚴格早過今仗賽日（date < as_of），同日／未來／冇日期一律丟棄。"""
    if _parse_race_date(as_of) is None:
        return []
    tail = _formsheet_section(text, horse_no, horse_name)
    rows = []
    for line in tail.splitlines():
        if '港沙田' in line or '港跑馬地' in line:
            continue
        match = re.match(
            r"^\s*(\d+/\d+)(?:\([^)]*\)\s*|\s+)(\d{1,2}/\d{1,2}/\d{2,4})\s+(\d+|-)(?:\s+|(?=G[123]))(\S+)",
            line, re.I,
        )
        perf_ok = bool(match)
        if not match:
            # 舊格式回退（Sol）：表現評分欄認唔到就照舊收名次／級別，表現評分當冇。
            match = re.match(
                r"^\s*(\d+/\d+)(?:\([^)]*\)\s*|\s+)(\d{1,2}/\d{1,2}/\d{2,4})\s+(\S+)\s+(\S+)",
                line,
            )
        if not match:
            continue
        try:
            raw = match.group(2)
            parsed_date = datetime.strptime(raw, '%d/%m/%Y' if len(raw.rsplit('/', 1)[1]) == 4 else '%d/%m/%y').date()
        except ValueError:
            continue
        date_iso = parsed_date.isoformat()
        token = match.group(4)
        group = re.match(r'^(G[123])', token, re.I)
        level = group.group(1).upper() if group else ('L' if token == 'L' else '其他')
        rank, runners = map(int, match.group(1).split('/'))
        row = {'date': date_iso, 'rank': match.group(1), 'finish_position': rank,
               'runners': runners, 'class_level': level,
               'performance_rating': int(match.group(3)) if perf_ok and match.group(3).isdigit() else None}
        # Anchor on distance and direction; the race name itself can contain spaces.
        details = re.search(r'(?P<venue>\S+)\s+(?P<distance>\d{3,4})\s+(?P<direction>[左右])\s+(?P<going>\S+)\s+(?P<weight>\d{2,3})\s*\S+?\s+(?P<draw>\d+)\s+', line[match.end():])
        if details:
            row.update(venue=details.group('venue'), distance=int(details.group('distance')),
                       direction=details.group('direction'), going=details.group('going'),
                       weight=int(details.group('weight')), draw=int(details.group('draw')))
            rest = line[match.end():][details.end():]
            parsed_tail = _parse_formsheet_tail(rest, rank, runners)
            if parsed_tail is not None:
                row['sectional_positions'], row['final_section_position'], row['beaten_lengths'] = parsed_tail
        rows.append(row)
    return sorted(pre_race_rows(rows, as_of), key=lambda r: r['date'], reverse=True)


def _parse_race_date(raw):
    """Facts 用 20/07/2024，formsheet 轉咗 ISO；亦兼容 2026/05/01；其他（空、'-'）當冇日期。"""
    if isinstance(raw, datetime):
        return raw.astimezone(timezone(timedelta(hours=8))).date() if raw.utcoffset() is not None else raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw or '').strip()
    if not text:
        return None
    formats = (
        (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"),
        (r"\d{4}/\d{1,2}/\d{1,2}", "%Y/%m/%d"),
        (r"\d{1,2}/\d{1,2}/\d{4}", "%d/%m/%Y"),
        (r"\d{1,2}/\d{1,2}/\d{2}", "%d/%m/%y"),
        (r"\d{8}", "%Y%m%d"),
        (r"\d{8}T\d{6}", "%Y%m%dT%H%M%S"),
        (r"\d{1,2}-\d{1,2}-\d{4}", "%d-%m-%Y"),
        (r"\d{4}\.\d{2}\.\d{2}", "%Y.%m.%d"),
    )
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", text):
        try:
            return _parse_race_date(datetime.fromisoformat(text.replace('Z', '+00:00')))
        except ValueError:
            return None
    for pattern, fmt in formats:
        if re.fullmatch(pattern, text):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                return None
    return None


def pre_race_rows(rows, race_date):
    """單一日期截斷入口：日期嚴格早過 race_date（date < race_date）先留；
    冇日期／無法解析／同日／未來／無有效 race_date 一律丟棄。"""
    cutoff = _parse_race_date(race_date)
    if cutoff is None:
        return []
    result = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        parsed = _parse_race_date(row.get('date') or row.get('Date'))
        if parsed is not None and parsed < cutoff:
            result.append(row)
    return result


def past_rows(rows, as_of):
    return pre_race_rows(rows, as_of)


def _drop_same_day_and_future(rows, race_date):
    """所有馬共用嚴格賽前日期過濾。"""
    return pre_race_rows(rows, race_date)


def truncate_foreign_overseas_rows(horses, race_date):
    """喺本地引擎（騎練／近績／段速）讀 horse dict 之前截斷 `pdf_overseas_races`：
    本地及外隊馬一律只留日期可確認、嚴格早過賽日嘅列。"""
    if not isinstance(horses, dict):
        return
    from . import foreign_scored
    for h in horses.values():
        if not isinstance(h, dict):
            continue
        cut = (pre_race_rows if (is_visitor(h) or foreign_scored.is_zero_hk_pp(h))
               else _drop_same_day_and_future)
        data = h.get('_data')
        if isinstance(data, dict) and 'pdf_overseas_races' in data:
            data['pdf_overseas_races'] = cut(data.get('pdf_overseas_races'), race_date)
        if 'pdf_overseas_races' in h:
            h['pdf_overseas_races'] = cut(h.get('pdf_overseas_races'), race_date)


def rating_score(value, top_rating):
    """同一評分差映射供國際評分及表現評分共用。"""
    if value is None or top_rating is None:
        return None
    gap = top_rating - value
    if gap <= scoring.WEIGHT_RATING_GAP_HEAVY:
        return scoring.WEIGHT_MICRO_WEIGHTS.get('heavy_weight_base', 70.0)
    if gap >= scoring.WEIGHT_RATING_GAP_LIGHT:
        return scoring.WEIGHT_MICRO_WEIGHTS.get('light_weight_base', 54.0)
    return scoring.WEIGHT_MICRO_WEIGHTS.get('base', 64.0)


# ---- 外隊馬逐維度（Kelvin 2026-12-12：當普通香港馬咁用往績計分，賽績線用賽事級別量對手強度）----
# 換算係預先定低、對齊本地馬分佈（12-13 沙田本地馬：穩定性 61.6±12.5、段速 63.2±10.6、
# 賽績線 80.2±11.5），冇用賽果揀。§7 未證實改善上線，forward 追蹤。
CLASS_ADJUST = {'G1': 0.0, 'G2': -5.0, 'G3': -10.0, 'L': -15.0, '其他': -20.0}
CLASS_LINE = {'G1': 96.0, 'G2': 88.0, 'G3': 80.0, 'L': 72.0, '其他': 64.0}
MIN_RUNS = 2


def _clip(value, low, high):
    return max(low, min(high, value))


def _rank(row):
    rank = row.get('finish_position')
    if isinstance(rank, int):
        return rank
    try:
        return int(str(row.get('rank', '')).split('/')[0])
    except ValueError:
        return None


def _finish_score(row):
    rank = _rank(row)
    if rank is None or rank <= 0:
        return None
    if rank == 1:
        return 100.0
    bl = row.get('beaten_lengths')
    if isinstance(bl, (int, float)):
        return _clip(100.0 - 8.0 * float(bl), 20.0, 95.0)
    key = 'rank_2' if rank == 2 else 'rank_3' if rank == 3 else 'rank_4_5' if rank <= 5 else 'rank_other'
    return float(scoring.FORM_MICRO_WEIGHTS.get(key, {'rank_2': 85, 'rank_3': 75, 'rank_4_5': 60, 'rank_other': 40}[key]))


def _weighted(pairs):
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def dimension_scores(rows, stats, race_distance, people_score=None, performance=None, top_rating=None):
    """由海外往績逐維度出分（0–100、60 中性）。資料唔夠嘅維度唔出（保持中性）。"""
    recent = rows[:6]
    dims = {}
    finishes = [(_finish_score(r), r) for r in recent]
    finishes = [(f, r) for f, r in finishes if f is not None]
    if len(finishes) >= MIN_RUNS:
        q = _weighted([(f + CLASS_ADJUST.get(r.get('class_level'), -20.0), 1.0 / (i + 1)) for i, (f, r) in enumerate(finishes)])
        form_part = _clip(60.0 + 0.8 * (q - 65.0), 40.0, 90.0)
        text = f"海外近{len(finishes)}仗（按級別調整、近仗較重）名次表現值 {q:.0f}"
        if isinstance(performance, (int, float)) and isinstance(top_rating, (int, float)):
            # 表現評分同國際評分同一把尺：近 3 仗最佳表現評分對全場最高評分。
            rating_part = _clip(75.0 - 2.0 * (float(top_rating) - float(performance)), 40.0, 85.0)
            stability = (form_part + rating_part) / 2.0
            text += f"；近3仗最佳表現評分 {performance}（全場最高 {top_rating}）"
        else:
            stability = form_part
        dims['stability'] = (round(stability, 2), text)
        line = []
        for i, (f, r) in enumerate(finishes):
            close = _rank(r) in (1, 2, 3) or (isinstance(r.get('beaten_lengths'), (int, float)) and r['beaten_lengths'] <= 5)
            line.append((CLASS_LINE.get(r.get('class_level'), 64.0) - (0 if close else 16.0), 1.0 / (i + 1)))
        levels = '、'.join(str(r.get('class_level')) for _, r in finishes)
        dims['form_line'] = (round(_clip(_weighted(line), 50.0, 96.0), 2), f"海外賽事級別（{levels}），輸 5 個馬位以外打折")
    # 段速：PDF「分段名次」係沿途走位，唔係末段速度（Sol r2）；海外冇同香港可比嘅段速時間 → 保持中性。
    # 只用有日期、早過今仗嘅逐仗往績（Sol r1：統計行總數冇日期截點）。
    starts = places = 0
    src = '海外 ±200 米往績'
    today = re.search(r'\d{3,4}', str(race_distance or ''))
    if today:
        today = int(today.group(0))
        near = [r for r in rows if isinstance(r.get('distance'), int) and abs(r['distance'] - today) <= 200]
        starts = len(near)
        places = sum(1 for r in near if _rank(r) in (1, 2, 3))
    if starts >= MIN_RUNS:
        rate = places / starts
        dims['distance_fit'] = (round(_clip(60.0 + 30.0 * (rate - 0.3), 50.0, 85.0), 2),
                                f"{src} {starts} 仗 {places} 次前三")
    if people_score is not None:
        dims['trainer_signal'] = (round(_clip(62.0 + 0.2 * (people_score - 25.0), 52.0, 72.0), 2),
                                  f"騎練歷屆香港國際賽日入三率 {people_score:.0f}%")
    return dims


def assess(horse, top_rating, counts, as_of=None, race_distance=None):
    info = horse.setdefault('foreign_assessment', {})
    rating = rating_value(horse)
    gap = top_rating - rating if top_rating is not None and rating is not None else None
    data = horse.get('_data') or {}
    local_dates = str(data.get('recent_6_detail') or '')
    rows = [r for r in pre_race_rows(data.get('pdf_overseas_races', []), as_of)
            if str(r.get('rank', '')).split('/')[0].strip().isdigit()
            and int(str(r['rank']).split('/')[0].strip()) > 0
            and not (str(r.get('date') or '').strip() not in ('', '-', 'N/A') and str(r['date']).strip() in local_dates)]
    rows.sort(key=lambda r: _parse_race_date(r.get('date')) or date.min, reverse=True)
    weighted = []
    for i, row in enumerate(rows[:6]):
        rank = int(str(row['rank']).split('/')[0])
        key = 'rank_1' if rank == 1 else 'rank_2' if rank == 2 else 'rank_3' if rank == 3 else 'rank_4_5' if rank <= 5 else 'rank_other'
        default = {'rank_1': 100, 'rank_2': 85, 'rank_3': 75, 'rank_4_5': 60, 'rank_other': 40}[key]
        weighted.append((scoring.FORM_MICRO_WEIGHTS.get(key, default), CLASS_WEIGHTS.get(row.get('class_level'), CLASS_WEIGHTS['其他']) / (i + 1)))
    form = sum(v * w for v, w in weighted) / sum(w for _, w in weighted) if weighted else None
    recent_ratings = [r.get('performance_rating') for r in rows[:3] if type(r.get('performance_rating')) is int]
    performance = max(recent_ratings) if recent_ratings else None
    people = {}
    for group, key in [('Jockey', 'jockey'), ('Trainer', 'trainer')]:
        n, places = counts.get((group, str(horse.get(key) or '').strip()), (0, 0))
        people[key] = {'starts': n, 'score': 100 * places / n if n >= 5 else None}
    rates = [p['score'] for p in people.values() if p['score'] is not None]
    people_score = sum(rates) / len(rates) if rates else None
    components = {'rating': rating_score(rating, top_rating), 'performance_rating': rating_score(performance, top_rating), 'overseas_form': form, 'people': people_score}
    # 騎練係「國際賽日入三率 %」，同另外兩項（60 中性嘅 0–100 分）唔同尺，唔可以平均；
    # 只顯示、唔入 shadow 總分（Opus 2026-12-11）。
    present = [v for k, v in components.items() if k != 'people' and v is not None]
    info.update({'status': 'shadow', 'rating_gap': gap, 'components': components,
                 'people_detail': people, 'performance_rating': performance, 'overseas_classes': [r.get('class_level') for r in rows[:6]],
                 'score': sum(present) / len(present) if present else None})
    try:  # 出錯就冇逐維度分（保持中性），但要喺 log 講出嚟，唔准靜靜吞
        info['dimensions'] = {k: {'score': v, 'text': t} for k, (v, t) in
                              dimension_scores(rows, data.get('pdf_stats') or {}, race_distance, people_score,
                                                               performance, top_rating).items()}
    except (TypeError, ValueError, KeyError, ZeroDivisionError) as exc:
        print(f"⚠️ 外隊馬逐維度分計唔到（{horse.get('horse_name')}）：{type(exc).__name__}: {exc}")
        info['dimensions'] = {}
    return info


def apply(horses, race_date, history_path=None, meeting_dir=None, race_distance=None):
    if history_path is None:
        from wongchoi_paths import HK_RACING
        history_path = HK_RACING / 'HKJC_Race_Results_Database/comprehensive_stats/Full/race_results_Full.csv'
    counts = international_day_stats(str(history_path), str(race_date or ''))
    pdf_text = ''
    if meeting_dir:
        candidates = sorted(Path(meeting_dir).glob('*全日出賽馬匹資料 (PDF).md'))
        if candidates:
            try:
                pdf_text = candidates[0].read_text(encoding='utf-8')
            except OSError:
                pass
    # 頂分只用全場國際評分（同 rating component 一樣）；表現評分同一把尺對佢比。
    ratings = [rating_value(h) for h in horses.values() if isinstance(h, dict)]
    ratings = [r for r in ratings if r is not None]
    top = max(ratings) if ratings else None
    from . import foreign_scored
    hk_std_on = bool(foreign_scored.FOREIGN_HK_STANDARD)
    for no, h in horses.items():
        if not isinstance(h, dict):
            continue
        visitor = is_visitor(h)
        zero_hk_pp = hk_std_on and not visitor and foreign_scored.is_zero_hk_pp(h)
        if not visitor and not zero_hk_pp:
            continue
        data = h.get('_data') or {}
        parsed = formsheet_rows(pdf_text, no, str(h.get('horse_name') or ''), str(race_date or '')) if pdf_text else []
        if zero_hk_pp:
            # 零港績 PP 截完冇 row 照寫截點（空 list），後續一律唔准退讀原表。
            overseas = pre_race_rows(
                parsed if parsed else foreign_scored.overseas_rows_from_data(data, race_date),
                race_date,
            )
            h.setdefault('foreign_assessment', {})
            view = dict(h)
            view['_data'] = dict(data, pdf_overseas_races=overseas, pdf_stats={})
            assess(view, top, counts, race_date, race_distance)
            h['foreign_assessment']['formsheet_rows'] = overseas
            h['foreign_assessment']['race_distance'] = race_distance
            h['foreign_assessment']['race_date'] = str(race_date or '')
            continue
        h.setdefault('foreign_assessment', {})
        view = dict(h)
        # PDF 行同 Facts 行按日期合併（一律經 pre_race_rows 嚴格截日期 < 今仗賽日），同日重疊用 PDF。
        seen = {_parse_race_date(r.get('date')) for r in parsed}
        facts = [r for r in pre_race_rows(data.get('pdf_overseas_races') or [], str(race_date or ''))
                 if _parse_race_date(r.get('date') or r.get('Date')) not in seen]
        stats = formsheet_stats(pdf_text, no, str(h.get('horse_name') or '')) if pdf_text else {}
        view['_data'] = dict(data, pdf_overseas_races=parsed + facts, pdf_stats=stats)
        assess(view, top, counts, race_date, race_distance)
        if hk_std_on and foreign_scored.hk_starts(h) == 0:
            # Opus 2026-12-14：只限香港 0 場 VIS／PP，只用 PDF 海外逐場 rows，唔合併香港資料。
            h['foreign_assessment']['formsheet_rows'] = pre_race_rows(
                parsed if parsed else foreign_scored.overseas_rows_from_data(data, race_date),
                race_date,
            )
            h['foreign_assessment']['race_distance'] = race_distance
            h['foreign_assessment']['race_date'] = str(race_date or '')
