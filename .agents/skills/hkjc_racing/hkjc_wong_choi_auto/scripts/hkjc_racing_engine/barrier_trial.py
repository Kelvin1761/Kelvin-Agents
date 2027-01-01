"""試閘名次＋時間（EXP-20261223-10 R2；Kelvin 2026-12-23「上」試上線，forward 監察中）。全 repo 試閘只有呢一份定義。

選課：賽前 3–45 日、上仗之後、最近一日；同日兩課放棄；評語空白或者冇試閘 = 0。
加減 = POINTS · [名次, 時間, 1] ＋ 初出馬另加 DEBUT_POINTS · [名次, 時間, 1]，直接加落原始分（冇場內置中）。
名次 = (官方頁組內次序 − 1) ÷ (組內匹數 − 1)，0 = 第一、1 = 包尾；冇時間嘅馬照計匹數。
時間 = (標準 − 完成時間) ÷ 公里；標準只用之前日子嘅試閘、最近 600 筆中位數，少過 30 筆退 (場地, 路程)，再唔夠 = 0；最多當慢 3 秒。
係數只用 2020/21–2023/24 擬合，2024/25–2025/26 單次確認 PASS；唔准再調。撤回 = `ENABLED = False`（標籤一齊消失）。
"""
from __future__ import annotations
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .margins import MARGIN_TOKENS, to_lengths
from .market_history import horse_code

ENABLED = True
POINTS = (-3.941901, 0.236503, 2.443285)          # 名次、時間、有試閘
DEBUT_POINTS = (-6.498718, 3.797977, 0.472107)    # 初出馬另加
MIN_DAYS, MAX_DAYS = 3, 45
MIN_SAMPLE, WINDOW, SLOW_CAP = 30, 600, 3.0
_CACHE = None


def margin_lengths(text):
    # 保留舊試閘 parser 嘅優先次序及接受範圍。
    raw = str(text or '').strip()
    if not raw:
        return 0.0
    u = raw.upper().rstrip('L').strip()
    if u in MARGIN_TOKENS and u in {'SH', 'S/H', 'N', 'NOSE', 'HD', 'NECK', 'DH', '短馬頭位', 'SHORT HEAD', '馬頭位', '頭位', 'HEAD', '鼻位', '頸位', '短頭位', 'NK'}:
        return to_lengths(u)
    abbr = {'SH': .1, 'S/H': .1, 'N': .05, 'NOSE': .05, 'HD': .2, 'NECK': .25, 'DH': 0.0}
    if u in abbr:
        return abbr[u]
    for word, value in (('短馬頭位', .1), ('SHORT HEAD', .1), ('馬頭位', .2), ('頭位', .2), ('HEAD', .2), ('鼻位', .05), ('NOSE', .05), ('頸位', .25), ('NECK', .25)):
        if word in u:
            return value
    if not re.fullmatch(r'(\d+)(?:[ -](\d+)/(\d+))?|(\d+)/(\d+)', u):
        return None
    return to_lengths(u)


def page_date(html):
    """官方頁寫住嘅試閘日期（ISO）；冇就 None。揀錯日 HKJC 會出第二日嘅頁。"""
    text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>|&nbsp;', ' ', html or ''))
    m = re.search(r'試閘日期\s*[:：]\s*(\d{2})/(\d{2})/(\d{4})', text)
    return f'{m[3]}-{m[2]}-{m[1]}' if m else None


def parse_trial_page(html):
    scripts = Path(__file__).resolve().parents[3] / 'hkjc_race_extractor' / 'scripts'
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from extract_trackwork import TableParser
    parser = TableParser()
    parser.feed(html)
    groups = []
    for row in parser.rows:
        cells = row.get('cells') or []
        if not cells:
            continue
        if re.search(r'第\s*\d+\s*組', cells[0]) and len(cells) <= 2:
            h = re.search(r'第\s*\d+\s*組\s*-\s*(.+?)\s*-\s*(\d+)\s*米', cells[0])
            groups.append({'group': cells[0], 'track': h[1].strip() if h else '', 'dist': int(h[2]) if h else None, 'going': '', 'splits': [], 'rows': []})
            continue
        if groups and not groups[-1]['rows']:
            joined = ' '.join(cells)
            g = re.search(r'場地狀況[:：]\s*(\S+)', joined)
            if g:
                groups[-1]['going'] = g[1]
            split = re.search(r'分段時間[:：]\s*([\d.\s]+)', joined)
            if split:
                groups[-1]['splits'] = [float(v) for v in split[1].split() if re.fullmatch(r'\d+(\.\d+)?', v)]
                continue
        match = re.search(r'\(([A-Z]\d{3})\)', cells[0])
        if groups and match and len(cells) >= 9:
            t = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)', cells[7].strip())
            seconds = int(t[1]) * 60 + int(t[2]) + int(t[3]) / 100 if t else None
            groups[-1]['rows'].append({'code': match[1], 'margin': margin_lengths(cells[5]), 'time': seconds,
                                       'order': len(groups[-1]['rows']) + 1,
                                       'comment': cells[9] if len(cells) == 10 else ''})
    for group in groups:
        for row in group['rows']:
            row['field'] = len(group['rows'])
    return groups


def _clean(row):
    """[日期, 距離, 場地, 路程, 狀況, 時間, 次序, 匹數, 評語, 首見, 組別, 評語首見]；前六格舊格式照收（只供時間標準）。壞行 → None。"""
    try:
        if len(row) != 6 and len(row) < 11:      # 舊格式得 6 格；新格式最少 11 格，中間嘅係殘行
            return None
        date.fromisoformat(row[0])
        track, dist, going, seconds = row[2:6]
        if not (isinstance(track, str) and isinstance(going, str)):
            return None
        for value in (dist, seconds):
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
                return None
        if len(row) >= 9:
            order, field, comment = row[6:9]
            if type(order) is not int or type(field) is not int or not 1 <= order <= field or not isinstance(comment, str):
                return None
            if len(row) > 11 and row[11] is not None:
                datetime.fromisoformat(row[11])
        return row
    except (TypeError, ValueError, OverflowError):
        return None


def load_table(path=None):
    """→ 只剩合格紀錄嘅表；冇檔、壞檔 → None（全場試閘中性），唔會令評分失敗。"""
    if path is None:
        import wongchoi_paths
        path = Path(wongchoi_paths.HK_RACING) / 'HKJC_Sections' / 'barrier_trials.json'
    try:
        payload = json.loads(Path(path).read_text(encoding='utf-8'))
        trials = payload['trials']
        items = [(code, rows) for code, rows in trials.items() if isinstance(rows, list)]
        table = {'trials': {code: [r for r in rows if isinstance(r, list) and _clean(r)] for code, rows in items}}
    except FileNotFoundError:
        return None
    except Exception as exc:      # 壞表只可以令試閘中性，唔可以令全場評分失敗
        print(f'⚠️ 試閘表讀唔到，今場試閘唔加減：{type(exc).__name__}')
        return None
    dropped = sum(isinstance(r, list) and len(r) >= 6 and not _clean(r) for _, rows in items for r in rows)
    if dropped or len(items) != len(trials):
        print(f'⚠️ 試閘表有 {dropped} 筆壞紀錄已略過')
    table['checked_days'] = {day for key in ('scraped', 'empty') if isinstance(payload.get(key), list)
                             for day in payload[key] if isinstance(day, str)}
    return table


def _as_of_row(row, race_date):
    """Return the last observation strictly before the registered noon cutoff."""
    if not isinstance(row, list):
        return None
    cutoff = datetime.fromisoformat(f'{race_date}T12:00:00+08:00')
    versions = (row[12] if len(row) > 12 and isinstance(row[12], list) else []) + [row[:12]]
    eligible = []
    for version in versions:
        if not isinstance(version, list) or not _clean(version):
            continue
        seen = version[9] if len(version) > 9 else None
        try:
            if seen is None:
                eligible.append((datetime.min.replace(tzinfo=cutoff.tzinfo), version))
            else:
                observed = datetime.fromisoformat(seen)
                if observed.tzinfo is not None and observed < cutoff:
                    eligible.append((observed, version))
        except (TypeError, ValueError):
            continue
    return max(enumerate(eligible), key=lambda item: (item[1][0], item[0]))[1][1] if eligible else None


def trial_figures(table, race_date=None):
    """{(烙號, 日期): 每公里快過標準幾多秒}。同日先計晒先加入歷史。"""
    global _CACHE
    if _CACHE is not None and _CACHE[0] is table and _CACHE[1] == race_date:
        return _CACHE[2]
    days = defaultdict(list)
    for code, rows in ((table or {}).get('trials') or {}).items():
        for row in rows:
            row = _as_of_row(row, race_date) if race_date else row
            if row and len(row) >= 6 and row[5] and row[5] > 0 and row[3]:
                days[row[0]].append((code, row[5], (row[2], row[3], row[4])))
    pools, out = defaultdict(list), {}
    for day in sorted(days):
        today = sorted(days[day], key=lambda t: (t[0], t[1], str(t[2])))
        for code, seconds, key in today:
            pool = pools[key] if len(pools[key]) >= MIN_SAMPLE else pools[key[:2]]
            if len(pool) >= MIN_SAMPLE:
                standard = statistics.median(pool[-WINDOW:])
                out[code, day] = (standard - min(seconds, standard + SLOW_CAP)) / (key[1] / 1000)
        for _, seconds, key in today:
            pools[key].append(seconds)
            pools[key[:2]].append(seconds)
    _CACHE = (table, race_date, out)
    return out


def choose(code, race_date, last_start, table):
    """→ 合資格嗰課紀錄，冇就 None。last_start = 上仗日期（初出馬 None）。"""
    race = date.fromisoformat(race_date)
    valid = []
    for row in ((table or {}).get('trials') or {}).get(code) or []:
        row = _as_of_row(row, race_date)
        if row is None:
            continue
        try:
            day = date.fromisoformat(row[0])
        except (TypeError, ValueError, IndexError):
            continue
        if MIN_DAYS <= (race - day).days <= MAX_DAYS and (last_start is None or day > last_start):
            valid.append((day, row))
    if not valid:
        return None
    latest = max(day for day, _ in valid)
    rows = [row for day, row in valid if day == latest]
    if len(rows) != 1 or len(rows[0]) < 9:      # 同日兩課 = 分唔到；舊格式冇名次
        return None
    row = rows[0]
    seen = row[11] if len(row) > 11 else None      # live 要賽日中午（香港）之前已經見到評語
    if seen is None and row[9] is not None:        # live 紀錄但評語首見未知 → 唔用；封存頁兩格都係 None
        return None
    if not row[8].strip() or (seen and datetime.fromisoformat(seen) >= datetime.fromisoformat(f'{race_date}T12:00:00+08:00')):
        return None
    return row


def score(row, figure, debut):
    """→ (總加減, {名次／時間／有試閘 各自加減})。"""
    x = ((row[6] - 1) / max(row[7] - 1, 1), figure or 0.0, 1.0)
    parts = [v * (a + (b if debut else 0.0)) for v, a, b in zip(x, POINTS, DEBUT_POINTS)]
    return sum(parts), dict(zip(('rank', 'time', 'present'), parts))


def _is_debut(horse):
    """同研究一樣：睇最終 reason_codes（外隊馬有海外往績已轉普通馬權重，就唔再當初出）。"""
    return any('debut' in str(c).lower() for c in (horse.get('python_auto') or {}).get('reason_codes') or [])


def _last_start(horse, race_date):
    """非初出馬上仗日期 = 引擎重算嘅距今日數；冇或者唔係正數 → 賽日當日，即係冇合資格試閘。"""
    try:
        days = int((horse.get('python_auto') or {}).get('days_since_last'))
    except (TypeError, ValueError, OverflowError):
        days = 0
    return date.fromisoformat(race_date) - timedelta(days=max(days, 0))


def evaluate(horse, race_date, table):
    """→ (加減, 顯示資料) 或 None（冇合資格試閘）。"""
    code = horse_code(horse)
    debut = _is_debut(horse)
    row = choose(code, race_date, None if debut else _last_start(horse, race_date), table) if code else None
    if row is None:
        return None
    figure = trial_figures(table, race_date).get((code, row[0]))
    delta, parts = score(row, figure, debut)
    return round(delta, 4), {'date': row[0], 'track': row[2], 'dist': row[3], 'going': row[4], 'time': row[5],
                             'tf': figure, 'order': row[6], 'field': row[7], 'debut': debut,
                             'parts': {k: round(v, 4) + 0.0 for k, v in parts.items()}}


def apply(horses, race_context=None):
    race_date = str((race_context or {}).get('race_date') or '')[:10]
    if not ENABLED or not race_date:
        if isinstance(race_context, dict):
            race_context.pop('python_auto_barrier_trial', None)
        return 0
    from .scoring import compute_grade, to_display_scale
    table = load_table()
    if table is None:
        race_context['python_auto_barrier_trial'] = {'status': 'unavailable'}
        print('⚠️ 試閘表缺失或讀唔到，今場試閘唔加減')
        return 0
    scored = [h for h in horses.values() if isinstance(h, dict) and isinstance(h.get('python_auto'), dict)
              and h['python_auto'].get('ability_score_raw') is not None]
    try:      # 全場先計齊先套用，唔會半場加咗半場冇
        day = date.fromisoformat(race_date)
        required = [(day - timedelta(days=n)).isoformat() for n in range(MAX_DAYS, MIN_DAYS - 1, -1)]
        checked = table.get('checked_days') or set()
        missing = [d for d in required if d not in checked]
        status = 'covered'
        if missing:
            if not checked:
                status = 'unknown_coverage'
            elif max(checked) < required[-1]:
                status = 'stale'
            else:
                status = 'incomplete'
            print(f'⚠️ 試閘表未能核實 {len(missing)} 日（{missing[0]} 至 {missing[-1]}），沿用已有紀錄')
        race_context['python_auto_barrier_trial'] = {'status': status, 'missing_days': missing}
        found = [(h['python_auto'], evaluate(h, race_date, table)) for h in scored]
    except Exception as exc:
        race_context['python_auto_barrier_trial'] = {'status': 'calculation_failed'}
        print(f'⚠️ 試閘計算失敗，今場試閘唔加減：{type(exc).__name__}: {exc}')
        return 0
    changed = 0
    for auto, result in found:
        if result is None:
            continue
        delta, auto['trial_score'] = result
        auto['trial_score_delta'] = delta
        raw = round(float(auto['ability_score_raw']) + delta, 4)
        auto['ability_score_raw'] = raw
        # 外隊馬三臂對照喺試閘之前存分：三臂同中性排名加同一個試閘分，對照只反映外隊計法
        arms = auto.get('_foreign_arm_scores') or {}
        arms.update({k: round(v + delta, 4) for k, v in arms.items()})
        if auto.get('_foreign_neutral_raw') is not None:
            auto['_foreign_neutral_raw'] = round(auto['_foreign_neutral_raw'] + delta, 4)
        auto['ability_score'] = round(to_display_scale(raw), 2)
        auto['grade'] = compute_grade(auto['ability_score'])
        for shadow in (auto.get('shadow_profiles') or {}).values():
            try:
                shadow_raw = round(float(shadow.get('ability_score_raw')) + delta, 4)
            except (TypeError, ValueError):
                continue
            shown = round(to_display_scale(shadow_raw), 2)
            shadow.update(ability_score_raw=shadow_raw, ability_score=shown, grade=compute_grade(shown),
                          ability_delta=round(shown - auto['ability_score'], 2))
            shadow.setdefault('sip_flags', []).append({'reason': 'trial_score', 'boost': delta, 'boost_scale': 'raw'})
        changed += abs(delta) > 1e-9
    return changed
