"""Foreign assessment scoring and neutral counterfactual."""
FOREIGN_SCORE_LIVE = False  # Kelvin 2026-12-27 D20（EXP-20261227-06）：正式分用中性，海外往績只做紙上版
FOREIGN_PROVENANCE = 'foreign_scored'
FOREIGN_HK_STANDARD = True
import copy
import os
import re

from . import dimensions, distance_move, margins, scoring, tags
from .renderer import _horse_number_sort_key

# 同程容差共用 distance_move.HOME_TOL（±100m）：涵蓋英愛等非整百米賽道（如 1993m／2051m 對 2000m），
# 唔會將 1000m 混入 1200m 或 1400m 混入 1600m；非按賽果挑選。
SAME_DISTANCE_TOLERANCE = distance_move.HOME_TOL


def _score(horse):
    return (horse.get('foreign_assessment') or {}).get('score') if tags.is_foreign(horse) else None


def _is_debut(auto):
    return any('debut' in str(code).lower() for code in auto.get('reason_codes', []))


def _base_weights(debut):
    return dict(scoring.DEBUT_MATRIX_WEIGHTS if debut else scoring.MATRIX_WEIGHTS)


def _weights(auto):
    weights = _base_weights(_is_debut(auto))
    weights.update(scoring.CENTRED_MATRIX_WEIGHTS)
    return weights


def _import_category(horse):
    info = horse.get('foreign_assessment') or {}
    data = horse.get('_data') or {}
    for source in (horse, info, data):
        for key in ('import_category', 'visiting_category'):
            value = str(source.get(key) or '').strip().upper()
            if value and value not in ('-', '--', 'N/A', 'UNKNOWN'):
                return value
    return ''


def hk_starts(horse, *, _legacy=False):
    """在港正式出賽場數；有任一本地出賽紀錄（>0 或本地近績字串）即回正數。"""
    if not isinstance(horse, dict):
        return 0
    data = horse.get('_data') or {}
    unverified = 'HISTORY_UNVERIFIED' in (str(horse.get('career_tag') or ''), str(data.get('career_tag') or ''))
    if not _legacy and os.environ.get('WC_HKJC_FIX_FOREIGN_STARTS') != '0' and not unverified:
        # Explicit HK counts take precedence over total_starts, which may include overseas rows.
        # A local race record contradicting zero wins over an unverified zero.
        form = str(horse.get('last_6_finishes') or data.get('last_6_finishes') or '').strip()
        detail = str(data.get('recent_6_detail') or horse.get('recent_6_detail') or '')
        local_n = len([x for x in re.findall(r'\d+', form) if int(x) > 0])
        from .starts import is_valid_start

        # Logic appends 名 to the raw finish, including withdrawals and empty cells.
        finishes = re.findall(r'第\d+仗\([^|]*?\):[ \t]*([^\s|]*)', detail)
        local_n = max(local_n, sum(is_valid_start(raw.removesuffix('名')) for raw in finishes))
        for source in (horse, data):
            if source.get('hk_starts_source') != 'facts_hk_starts':
                continue
            val = source.get('hk_starts')
            if val is not None and str(val).strip() != '':
                try:
                    n = int(str(val))
                    if n >= 0:
                        selected = max(n, local_n)
                        flags = horse.get('fix_flags') or {}
                        if selected != hk_starts(horse, _legacy=True):
                            flags = horse.setdefault('fix_flags', {})
                            flags['foreign_starts_fixed'] = True
                            flags.pop('samedist_fixed', None)
                        else:
                            flags.pop('foreign_starts_fixed', None)
                        return selected
                except (ValueError, TypeError):
                    pass
    for val in (horse.get('hk_starts'), data.get('hk_starts'),
                horse.get('career_race_starts'), data.get('total_starts')):
        if val is not None and str(val).strip() != '':
            try:
                n = int(float(val))
                if n > 0:
                    return n
            except (TypeError, ValueError):
                pass
    hk_form = str(horse.get('last_6_finishes') or data.get('last_6_finishes') or '').strip()
    if hk_form not in ('', 'N/A', '-', '--'):
        digits = [int(x) for x in re.findall(r'\d+', hk_form) if int(x) > 0]
        if digits:
            return len(digits)
    detail = str(data.get('recent_6_detail') or horse.get('recent_6_detail') or '').strip()
    local_entries = re.findall(r'第\d+仗\(', detail)
    if local_entries:
        return len(local_entries)
    return 0


def is_zero_hk_pp(horse):
    return isinstance(horse, dict) and _import_category(horse) == 'PP' and hk_starts(horse) == 0


def is_hk_standard_eligible(horse):
    """Opus 2026-12-14：只限香港 0 場（hk_starts == 0）嘅 VIS／PP 外隊馬。"""
    if not isinstance(horse, dict) or hk_starts(horse) != 0:
        return False
    # Astra r3：Facts 核實唔到往績（HISTORY_UNVERIFIED）唔等於香港 0 場 —— 維持現行。
    data = horse.get('_data') or {}
    if 'HISTORY_UNVERIFIED' in (str(horse.get('career_tag') or ''), str(data.get('career_tag') or '')):
        return False
    return tags.is_foreign(horse) or _import_category(horse) == 'PP'


def _is_target(horse, hk_standard):
    if not isinstance(horse, dict):
        return False
    return tags.is_foreign(horse) or (bool(hk_standard) and is_zero_hk_pp(horse))


def _uses_hk_standard(horse, hk_standard):
    if not hk_standard or not is_hk_standard_eligible(horse):
        return False
    info = horse.get('foreign_assessment') or {}
    if 'formsheet_rows' in info:
        return True
    data = horse.get('_data') or {}
    return bool(overseas_rows_from_data(data, info.get('race_date')))


def _parse_pos_int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if not text or text in ('-', '--', 'N/A'):
        return None
    m = re.match(r'^(\d+)$', text)
    if m:
        n = int(m.group(1))
        return n if n > 0 else None
    return None


def _parse_distance(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 600 <= value <= 4000 else None
    m = re.search(r'(?<!\d)(\d{3,4})(?!\d)', str(value))
    if not m:
        return None
    dist = int(m.group(1))
    return dist if 600 <= dist <= 4000 else None


def _parse_weight(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    m = re.search(r'\d+(?:\.\d+)?', str(value))
    if not m:
        return None
    val = float(m.group(0))
    return val if val > 0 else None


def _clean_text(value):
    text = str(value or '').strip()
    return None if not text or text in ('-', '--', 'N/A') else text


def _format_margin(value):
    if value is None:
        return '-'
    num = float(value)
    if num == 0.0:
        return '0'
    return f'{num:.4f}'.rstrip('0').rstrip('.') or '0'


def _is_hk_venue(row):
    for key in ('venue', 'region', 'racecourse', 'track_dist'):
        text = str(row.get(key) or '').strip().upper()
        if not text:
            continue
        if any(tok in text for tok in ('港沙田', '港跑馬地', '香港', 'SHA TIN', 'HAPPY VALLEY')):
            return True
        if key == 'region' and text in ('港', 'HK', 'HKG'):
            return True
    return False


def adapt_formsheet_row(row):
    """PDF 海外往績 row → 香港往績 row 格式；冇對應嘅欄一律 None（行香港缺數據路徑；永遠唔讀賠率）。"""
    from . import foreign_shadow

    if not isinstance(row, dict):
        row = {}
    parsed_date = foreign_shadow._parse_race_date(row.get('date') or row.get('Date'))
    iso_date = parsed_date.isoformat() if parsed_date else None
    dmy_date = parsed_date.strftime('%d/%m/%Y') if parsed_date else None

    finish_pos = _parse_pos_int(row.get('finish_position'))
    runners = _parse_pos_int(row.get('runners'))
    rank_text = str(row.get('rank') or '').strip()
    if finish_pos is None:
        finish_pos = _parse_pos_int(row.get('placing'))
    if finish_pos is None and rank_text:
        finish_pos = _parse_pos_int(rank_text.split('/')[0].split('(')[0].strip())
    if runners is None:
        runners = _parse_pos_int(row.get('field_size'))
    if runners is None and '/' in rank_text:
        runners = _parse_pos_int(rank_text.split('/', 1)[1].split('(')[0].strip())

    margin = None
    if 'beaten_lengths' in row:
        bl = row.get('beaten_lengths')
        if isinstance(bl, (int, float)) and not isinstance(bl, bool) and bl >= 0:
            margin = float(bl)
    elif 'margin' in row:
        if finish_pos == 1:
            margin = 0.0
        else:
            bl = margins.to_lengths(row.get('margin'))
            if isinstance(bl, (int, float)) and 0 <= bl <= 60:
                margin = float(bl)

    distance = _parse_distance(row.get('distance'))
    if distance is None and row.get('track_dist'):
        distance = _parse_distance(row.get('track_dist'))

    return {
        'date': iso_date,
        'date_dmy': dmy_date,
        'rank': finish_pos,
        'placing': finish_pos,
        'runners': runners,
        'margin': margin,
        'distance': distance,
        'race_class': _clean_text(row.get('class_level')),
        'going': _clean_text(row.get('going')),
        'draw': _parse_pos_int(row.get('draw')),
        'weight': _parse_weight(row.get('weight')),
        # 香港專用欄（海外無對應或禁用）：一律 None
        'venue': None,
        'course': None,
        'l400': None,
        'splits': None,
        'finish_time': None,
        'odds': None,
        'run_position': None,
        'consumption': None,
        'medical': None,
    }


def _filter_past_overseas_rows(rows, race_date=None):
    """日期截斷最先做：一律經 `foreign_shadow.pre_race_rows` 嚴格截斷（date < race_date；
    冇日期／同日／未來／無賽日一律丟棄），再排除香港場地。"""
    from . import foreign_shadow

    return [
        raw for raw in foreign_shadow.pre_race_rows(rows, race_date)
        if not _is_hk_venue(raw)
    ]


def overseas_rows_from_data(data, race_date=None):
    """由 `_data.pdf_overseas_races` 抽非香港、日期嚴格早過賽日嘅海外往績行（轉成 formsheet_rows 格式）。"""
    if not isinstance(data, dict):
        return []
    rows = []
    for raw in _filter_past_overseas_rows(data.get('pdf_overseas_races') or [], race_date):
        adapted = adapt_formsheet_row(raw)
        if adapted['rank'] is None:
            continue
        rows.append({
            'date': adapted['date'],
            'rank': f"{adapted['rank']}/{adapted['runners']}" if adapted['runners'] else str(adapted['rank']),
            'finish_position': adapted['rank'],
            'runners': adapted['runners'],
            'beaten_lengths': adapted['margin'],
            'distance': adapted['distance'],
            'class_level': adapted['race_class'],
            'going': adapted['going'],
            'draw': adapted['draw'],
            'weight': adapted['weight'],
        })
    if any(r['date'] for r in rows):
        rows.sort(key=lambda r: r['date'] or '', reverse=True)
    return rows


def adapt_overseas_to_hk_horse(rows, race_distance=None, race_date=None):
    """將 PDF 海外逐場 rows 轉成香港 RacingEngine／FormScorer 讀嘅輸入結構（只用海外 rows）。
    日期截斷最先做：同日／未來 row 喺進入 adapter 之前已丟棄。"""
    from . import foreign_shadow

    cutoff = foreign_shadow._parse_race_date(race_date) if race_date is not None else None
    adapted = []
    for raw in _filter_past_overseas_rows(rows, race_date):
        item = adapt_formsheet_row(raw)
        if item['rank'] is None:
            continue
        adapted.append(item)
    if any(r['date'] for r in adapted):
        adapted.sort(key=lambda r: r['date'] or '', reverse=True)

    recent = adapted[:6]
    last_6 = '-'.join(str(r['rank']) for r in recent) if recent else 'N/A'
    detail_parts = []
    for idx, r in enumerate(recent, 1):
        date_tok = r['date_dmy'] or '-'
        cls_tok = re.sub(r'[:|,()]', '', str(r['race_class'] or '-')).strip() or '-'
        detail_parts.append(f"第{idx}仗({date_tok} {cls_tok}): {r['rank']}名 {_format_margin(r['margin'])}")
    recent_6_detail = ' | '.join(detail_parts) if detail_parts else 'N/A'

    today = _parse_distance(race_distance)
    wins = seconds = thirds = rest = 0
    if today is not None:
        for r in adapted:
            if r['distance'] is not None and abs(r['distance'] - today) <= SAME_DISTANCE_TOLERANCE:
                if r['rank'] == 1:
                    wins += 1
                elif r['rank'] == 2:
                    seconds += 1
                elif r['rank'] == 3:
                    thirds += 1
                else:
                    rest += 1
    season_stats = f"季內 (0-0-0-0) | 同程 ({wins}-{seconds}-{thirds}-{rest})"

    hk_horse = {
        'is_debut': False,
        'debut_runner': False,
        'career_tag': 'ESTABLISHED',
        'last_6_finishes': last_6,
        'season_stats': season_stats,
        '_data': {
            'recent_6_detail': recent_6_detail,
            'season_stats_line': season_stats,
            # 清空 pdf_overseas_races，防止 FormScorer 重複計一次海外往績
            'pdf_overseas_races': [],
        },
    }
    race_ctx = {
        'distance': f'{today}m' if today is not None else '',
        'race_date': cutoff.isoformat() if cutoff else '',
    }
    return hk_horse, race_ctx, adapted


def hk_standard_dimensions(horse, rows=None, race_distance=None, race_date=None):
    """用 adapter rows（只用海外 rows）直接 call 香港 leaf function 計 stability 與 distance_fit。
    唔重寫公式；常數唔按賽果揀。

    設計原則（2026-12-14 Astra／Opus 確認）：
    - 班次盲：香港 `FormScorer` 與 `_distance_suitability_adjustment` 不按賽事班次／級別打折
      （本地同程一次前三即達 81.42），海外低級別／弱賽有潛在高估風險；此風險目前未證實，
      刻意保持香港公式原樣、不另加級別係數，交由 forward（shadow_old／shadow_neutral）以賽果判。
    - 段速強制中性：此路徑不輸出 sectional／speed 維度分，原引擎與 live 路徑段速一律 60
      （provenance = foreign_neutral_policy），任何段速 leaf 均不讀海外 row。
    """
    from .engine_core import RacingEngine
    from .features.form import FormScorer
    from .matrix_mapper import map_features_to_matrix_scores

    info = (horse.get('foreign_assessment') or {}) if isinstance(horse, dict) else {}
    data = (horse.get('_data') or {}) if isinstance(horse, dict) else {}
    if race_distance is None:
        race_distance = info.get('race_distance')
    if race_date is None:
        race_date = info.get('race_date')
    if rows is None:
        if 'formsheet_rows' in info:
            rows = info.get('formsheet_rows') or []
        else:
            rows = overseas_rows_from_data(data, race_date)

    hk_horse, race_ctx, adapted = adapt_overseas_to_hk_horse(
        rows, race_distance=race_distance, race_date=race_date,
    )
    if not adapted:
        return {}

    # 1. 近績 leaf：直接 call 香港 FormScorer
    form_raw, _form_note = FormScorer(hk_horse, race_ctx).compute()
    form_score = scoring.clip_score(form_raw)

    # 2. 穩定性 leaf：直接 call 香港 RacingEngine._consistency_score + _consistency_from_runs
    engine = RacingEngine(hk_horse, race_ctx)
    feature_scores = {'form_score': form_score}
    cons_raw, _cons_note, _cons_src = engine._consistency_score(feature_scores)
    consistency_score = scoring.clip_score(cons_raw)
    runs_consistency = engine._consistency_from_runs()
    if runs_consistency is not None:
        consistency_score = scoring.clip_score(runs_consistency['score'])
    feature_scores['consistency_score'] = consistency_score

    # 3. stability 維度：直接 call 香港 matrix_mapper（dimensions.py 唯一真源）
    matrix_scores = map_features_to_matrix_scores(feature_scores, debut=False)
    stability_score = float(matrix_scores['stability'])

    # 4. distance_fit 維度：直接 call 香港 RacingEngine._distance_suitability_adjustment
    dist_adj = engine._distance_suitability_adjustment(feature_scores, matrix_scores)
    dist_weight = scoring.CENTRED_MATRIX_WEIGHTS.get('distance_fit')

    dims = {
        'stability': {
            'score': stability_score,
            'text': (
                f"香港標準計法（海外近{min(len(adapted), 6)}仗："
                f"近績 {form_score:.1f}、穩定 {consistency_score:.1f}）"
            ),
            'form_score': round(form_score, 2),
            'consistency_score': round(consistency_score, 2),
        },
    }
    if dist_weight and int(dist_adj.get('same_distance_starts') or 0) > 0:
        distance_fit_score = round(60.0 + float(dist_adj['raw_adjustment']) / dist_weight, 4)
        starts = int(dist_adj['same_distance_starts'])
        places = int(dist_adj['same_distance_places'])
        dims['distance_fit'] = {
            'score': distance_fit_score,
            'text': f"海外同程（±{SAME_DISTANCE_TOLERANCE}米）{starts} 仗 {places} 次前三（香港標準同程計法）",
            'same_distance_starts': starts,
            'same_distance_places': places,
            'raw_adjustment': float(dist_adj['raw_adjustment']),
            'signal': dist_adj.get('signal'),
        }
    return dims


def _old_dimensions(horse):
    dims = (horse.get('foreign_assessment') or {}).get('dimensions') or {}
    return {k: v for k, v in dims.items() if isinstance(v, dict) and isinstance(v.get('score'), (int, float))}


def _dimensions(horse, hk_standard=None):
    if hk_standard is None:
        hk_standard = FOREIGN_HK_STANDARD
    if not _is_target(horse, hk_standard):
        return {}
    old_dims = _old_dimensions(horse)
    if not _uses_hk_standard(horse, hk_standard):
        return old_dims if tags.is_foreign(horse) else {}
    hk_dims = hk_standard_dimensions(horse)
    dims = {}
    if 'stability' in hk_dims:
        dims['stability'] = hk_dims['stability']
    if 'distance_fit' in hk_dims:
        dims['distance_fit'] = hk_dims['distance_fit']
    # 賽績線保持 CLASS_LINE；段速／賠率中性
    if 'form_line' in old_dims:
        dims['form_line'] = old_dims['form_line']
    if tags.is_foreign(horse) and 'trainer_signal' in old_dims:
        dims['trainer_signal'] = old_dims['trainer_signal']
    return dims


def _plan(horse, hk_standard=None):
    """外隊馬新分（Kelvin 2026-12-12／2026-12-14）：
    - 香港 0 場 VIS／PP（FOREIGN_HK_STANDARD=True）：用 PDF 海外往績經香港標準 leaf 出分。
    - 有香港往績嘅外隊馬或開關 False：維持 EXP-20261212-01 現行行為。
    回傳 (新分 dict, 舊權重, 新權重, 轉咗普通馬, replaced list)。"""
    if hk_standard is None:
        hk_standard = FOREIGN_HK_STANDARD
    auto = horse.get('python_auto') or {}
    old_scores = {k: float(v) for k, v in (auto.get('matrix_scores') or {}).items() if v is not None}
    use_hk_std = _uses_hk_standard(horse, hk_standard)
    dims = _dimensions(horse, hk_standard=hk_standard)
    debut = _is_debut(auto)
    switch = debut and any(k in dims for k in ('stability', 'form_line', 'sectional'))
    new_scores = dict(old_scores)
    replaced = []
    live_w = _base_weights(debut and not switch)
    live_w.update(scoring.CENTRED_MATRIX_WEIGHTS)
    for key, info in dims.items():
        if key not in old_scores or abs(float(live_w.get(key, 0.0))) <= 1e-12:
            continue
        if use_hk_std:
            if key in ('stability', 'distance_fit', 'form_line') or abs(old_scores[key] - 60.0) <= 1e-6:
                new_scores[key] = float(info['score'])
                replaced.append(key)
        elif switch or abs(old_scores[key] - 60.0) <= 1e-6:
            new_scores[key] = float(info['score'])
            replaced.append(key)
    if use_hk_std:
        # 段速強制中性（2026-12-14 Opus 規則）：外隊馬香港標準路徑 sectional 一律 60。
        if 'sectional' in new_scores:
            new_scores['sectional'] = 60.0
        # 未有海外同程紀錄時，同程保持中性 60（唔繼承本地 best_distance 嘅 route_fit 扣分）。
        if 'distance_fit' in new_scores and 'distance_fit' not in dims:
            new_scores['distance_fit'] = 60.0
        # 零港績 PP 截完冇有效海外往績時，穩定性／賽績線一律中性 60（唔退讀原表）。
        if is_zero_hk_pp(horse):
            for key in ('stability', 'form_line'):
                if key in new_scores and key not in dims:
                    new_scores[key] = 60.0
    old_w = _base_weights(debut)
    new_w = _base_weights(debut and not switch)
    return new_scores, old_w, new_w, switch, replaced


def _contribution(scores, weights):
    total = sum(float(scores.get(k, 60.0)) * w for k, w in weights.items())
    total += sum(w * (float(scores.get(k, 60.0)) - 60.0) for k, w in scoring.CENTRED_MATRIX_WEIGHTS.items())
    return total


def _replaceable(horse, hk_standard=None):
    if hk_standard is None:
        hk_standard = FOREIGN_HK_STANDARD
    return _plan(horse, hk_standard=hk_standard)[4] if _is_target(horse, hk_standard) else []


def _arm_sectional(horse, hk_standard=None):
    if hk_standard is None:
        hk_standard = FOREIGN_HK_STANDARD
    auto = horse.get('python_auto') or {}
    sec = float((auto.get('matrix_scores') or {}).get('sectional', 60.0))
    if not _is_target(horse, hk_standard):
        return sec
    return float(_plan(horse, hk_standard=hk_standard)[0].get('sectional', sec))


def _sectional_clawback_for_targets(horses, new_sec_by_key):
    """表現數字組件嘅「−0.1285·(段速 − 場均)」係全場置中（Sol r1）：任何馬段速改動之後，
    每匹馬（包括本地馬）嗰項都要按新場均重計。只喺正式運行真係套用咗表現數字嘅馬先計。"""
    from . import performance_figure as pf
    keys = [k for k, h in horses.items() if isinstance(h, dict)
            and 'performance_figure_delta' in (h.get('python_auto') or {})]
    if not pf.ENABLED or not keys:
        return {}
    old = [float(((horses[k].get('python_auto') or {}).get('matrix_scores') or {}).get('sectional', 60.0)) for k in keys]
    new = [float(new_sec_by_key.get(k, o)) for k, o in zip(keys, old)]
    mo, mn = sum(old) / len(old), sum(new) / len(new)
    return {k: -pf.SECTIONAL_WEIGHT * ((n - mn) - (o - mo)) for k, o, n in zip(keys, old, new)}


def _sectional_clawback_delta(horses, hk_standard=None):
    new_sec = {k: _arm_sectional(h, hk_standard=hk_standard)
               for k, h in horses.items() if isinstance(h, dict)}
    return _sectional_clawback_for_targets(horses, new_sec)


def _debut_trainer_shift(horses, switched):
    """Sol r1：轉咗普通馬嘅外隊馬唔再食「初出馬練馬師」分；呢項全場置中，所以全場都要按新場均重計。
    由已寫低嘅 debut_trainer_delta 反推（delta = BETA·(z − 場均)；非初出馬 z = 0）。"""
    from . import debut_trainer as dt
    keyed = {k: h['python_auto'] for k, h in horses.items() if isinstance(h, dict)
             and isinstance(h.get('python_auto'), dict) and 'debut_trainer_delta' in h['python_auto']}
    gone = [k for k in switched if k in keyed and isinstance(keyed[k].get('debut_trainer'), dict)]
    if not gone or not dt.BETA:
        return {}
    plain = [k for k, a in keyed.items() if not isinstance(a.get('debut_trainer'), dict)]
    if plain:
        mean_old = -float(keyed[plain[0]]['debut_trainer_delta']) / dt.BETA
        z = {k: float(keyed[k]['debut_trainer_delta']) / dt.BETA + mean_old for k in gone}
    else:
        z = {k: float(keyed[k]['debut_trainer']['z']) for k in gone}
    common = dt.BETA * sum(z.values()) / len(keyed)
    return {k: common - (dt.BETA * z[k] if k in z else 0.0) for k in keyed}


def _neutral_counterfactual(horses):
    """全中性反事實分與名次（唔入分，寫入 foreign_live['shadow_neutral'] 供 forward 追蹤）。
    含全場段速置中重算（同 main 中性路徑一樣）。"""
    neutral_sec_by_key = {}
    neutral_scores_by_key = {}
    for number, horse in horses.items():
        if not isinstance(horse, dict):
            continue
        auto = horse.get('python_auto') or {}
        if 'ability_score_raw' not in auto:
            continue
        old_scores = {k: float(v) for k, v in (auto.get('matrix_scores') or {}).items() if v is not None}
        neutral_scores = dict(old_scores)
        if _uses_hk_standard(horse, True) and is_zero_hk_pp(horse) and not _is_debut(auto):
            for k in ('stability', 'distance_fit', 'form_line', 'sectional'):
                if k in neutral_scores:
                    neutral_scores[k] = 60.0
        elif _uses_hk_standard(horse, True) and 'sectional' in neutral_scores:
            neutral_scores['sectional'] = 60.0
        neutral_scores_by_key[number] = (old_scores, neutral_scores)
        neutral_sec_by_key[number] = float(neutral_scores.get('sectional', 60.0))

    sec_adj = _sectional_clawback_for_targets(horses, neutral_sec_by_key)
    rows = []
    for number, horse in horses.items():
        if number not in neutral_scores_by_key:
            continue
        auto = horse.get('python_auto') or {}
        raw = float(auto['ability_score_raw'])
        old_scores, neutral_scores = neutral_scores_by_key[number]
        if neutral_scores != old_scores:
            old_w = _base_weights(_is_debut(auto))
            raw += _contribution(neutral_scores, old_w) - _contribution(old_scores, old_w)
        raw += sec_adj.get(number, 0.0)
        rows.append({
            'horse_number': str(number),
            'raw': round(raw, 6),
            'ability_score': round(scoring.to_display_scale(raw), 2),
        })
    rows.sort(key=lambda r: (-r['raw'], _horse_number_sort_key(r['horse_number'])))
    for rank, row in enumerate(rows, 1):
        row['rank'] = rank
    return rows


def _calculate_shadow_old(horses):
    """計算 shadow_old（等於 parity 基準 = origin/main + A段串馬修正，即 FOREIGN_HK_STANDARD=False）。
    原引擎（含 SpeedScorer、route_fit、performance_figure）與 origin/main 完全一致，
    直接以 hk_standard=False 計算即與 parity 基準精確相等（容差 < 1e-9）。"""
    return _calculate(horses, hk_standard=False)


def _calculate(horses, hk_standard=None):
    if hk_standard is None:
        hk_standard = FOREIGN_HK_STANDARD
    rows = []
    sec_adj = _sectional_clawback_delta(horses, hk_standard=hk_standard)
    switched = [str(k) for k, h in horses.items() if isinstance(h, dict) and _is_target(h, hk_standard)
                and isinstance(h.get('python_auto'), dict) and _plan(h, hk_standard=hk_standard)[3]]
    dt_shift = _debut_trainer_shift(horses, switched)
    for number, horse in horses.items():
        auto = horse.get('python_auto') or {}
        if 'ability_score_raw' not in auto:
            continue
        raw = float(auto['ability_score_raw'])
        foreign = _is_target(horse, hk_standard)
        use_hk_std = _uses_hk_standard(horse, hk_standard)
        score = _score(horse)
        replaced, switch, new_scores = [], False, None
        if foreign:
            new_scores, old_w, new_w, switch, replaced = _plan(horse, hk_standard=hk_standard)
            old_scores = {k: float(v) for k, v in (auto.get('matrix_scores') or {}).items() if v is not None}
            raw += _contribution(new_scores, new_w) - _contribution(old_scores, old_w)
        raw += sec_adj.get(number, 0.0)
        raw += dt_shift.get(str(number), 0.0)
        rows.append({'horse_number': str(number), 'horse_name': horse.get('horse_name', ''),
                     'arm_raw': round(raw, 6), 'official_rank': auto.get('rank'),
                     'replaced_dimensions': replaced, 'foreign': foreign, 'score': score,
                     'neutral_raw': float(auto['ability_score_raw']), 'sectional_delta': sec_adj.get(number, 0.0),
                     'switch_weights': switch, 'new_scores': new_scores, 'dt_shift': dt_shift.get(str(number), 0.0),
                     'use_hk_standard': use_hk_std})
    rows.sort(key=lambda row: (-row['arm_raw'], _horse_number_sort_key(row['horse_number'])))
    for rank, row in enumerate(rows, 1):
        row['arm_rank'] = rank
    return rows


def apply_live(horses):
    # Calculate everything first: malformed input cannot leave a partially updated field.
    rows = _calculate(horses)
    dims_by_num = {r['horse_number']: _dimensions(horses[r['horse_number']]) for r in rows if r['foreign']}
    old_by_num = {}
    neutral_by_num = {}
    if FOREIGN_HK_STANDARD and any(r['use_hk_standard'] for r in rows):
        old_by_num = {r['horse_number']: r for r in _calculate_shadow_old(horses)}
        neutral_by_num = {r['horse_number']: r for r in _neutral_counterfactual(horses)}
    updates = []
    for row in rows:
        auto = horses[row['horse_number']]['python_auto']
        raw = row['arm_raw']
        display = round(scoring.to_display_scale(raw), 2)
        updates.append((auto, row, display, scoring.compute_grade(display)))
    for auto, row, display, grade in updates:
        add = round(float(row['arm_raw']) - float(auto.get('ability_score_raw', row['arm_raw'])), 4)
        auto['ability_score_raw'] = row['arm_raw']
        auto['ability_score'] = display
        auto['grade'] = grade
        # Shadow arms were built before this replacement: carry the same raw shift
        # (as a sip_flag, like straight_figure/debut_trainer) so each arm still
        # compares like-for-like and SHADOW-024/027 stay consistent.
        if abs(add) > 1e-9:
            for shadow in (auto.get('shadow_profiles') or {}).values():
                try:
                    s_raw = round(float(shadow.get('ability_score_raw')) + add, 4)
                except (TypeError, ValueError):
                    continue
                s_score = round(scoring.to_display_scale(s_raw), 2)
                shadow['ability_score_raw'] = s_raw
                shadow['ability_score'] = s_score
                shadow['grade'] = scoring.compute_grade(s_score)
                shadow['ability_delta'] = round(s_score - display, 2)
                shadow.setdefault('sip_flags', []).append({'reason': 'foreign_live', 'boost': add, 'boost_scale': 'raw'})
        if row['dt_shift'] and 'debut_trainer_delta' in auto:
            auto['debut_trainer_delta'] = round(float(auto['debut_trainer_delta']) + row['dt_shift'], 4)
        if 'performance_figure_delta' in auto:
            auto['performance_figure_delta'] += row['sectional_delta']
            info = auto.get('performance_figure')
            if isinstance(info, dict) and 'sectional_removed' in info:
                info['sectional_removed'] = round(info['sectional_removed'] + row['sectional_delta'], 4)
        if row['use_hk_standard']:
            # 段速強制中性 60 ＋ provenance foreign_neutral_policy（防止任何非 60 段速殘留）
            sec_msg = '外隊馬香港標準路徑段速強制中性60分，不讀海外往績。'
            if 'sectional' in (auto.get('matrix_scores') or {}):
                auto['matrix_scores']['sectional'] = 60.0
                sec_disp = round(scoring.to_dimension_display('sectional', 60.0), 2)
                sec_band = scoring.score_band(sec_disp)
                if 'sectional' in auto.get('matrix_scores_display', {}):
                    auto['matrix_scores_display']['sectional'] = sec_disp
                if 'sectional' in auto.get('matrix', {}):
                    auto['matrix']['sectional'] = sec_band
                if isinstance(auto.get('feature_scores'), dict) and 'speed_score' in auto['feature_scores']:
                    auto['feature_scores']['speed_score'] = 60.0
                prov = auto.setdefault('score_provenance', {})
                if isinstance(prov, dict):
                    prov['speed_score'] = 'foreign_neutral_policy'
                    prov['sectional'] = 'foreign_neutral_policy'
                auto['speed_detail'] = [{
                    'factor': '外隊馬段速政策',
                    'value': '中性 60',
                    'delta': 0.0,
                    'why': '外隊馬香港標準路徑段速不讀海外往績，按政策中性 60 分',
                }]
                sb = auto.get('score_breakdown')
                if isinstance(sb, dict) and isinstance(sb.get('speed_score'), dict):
                    sb['speed_score']['score'] = 60.0
                    sb['speed_score']['note'] = sec_msg
                    sb['speed_score']['source'] = 'foreign_neutral_policy'
                sec_r = (auto.get('matrix_reasoning') or {}).get('sectional')
                if isinstance(sec_r, dict):
                    sec_r['score'] = sec_disp
                    sec_r['score_raw'] = 60.0
                    sec_r['symbol'] = sec_band
                    sec_r['tone'] = scoring.matrix_score_tone(sec_disp)
                    sec_r['evidence'] = sec_msg
                    sec_r['text'] = sec_msg
                    sec_r['components'] = []
                    sec_r.pop('adjustment', None)
            if ('distance_fit' not in row['replaced_dimensions']
                    and 'distance_fit' in (auto.get('matrix_scores') or {})
                    and abs(float(auto['matrix_scores'].get('distance_fit', 60.0)) - 60.0) > 1e-6):
                no_dist_msg = f"外隊馬海外往績未見今仗同程（±{SAME_DISTANCE_TOLERANCE}米）紀錄，路程適性調整為0。"
                auto['matrix_scores']['distance_fit'] = 60.0
                df_disp = round(scoring.to_dimension_display('distance_fit', 60.0), 2)
                df_band = scoring.score_band(df_disp)
                if 'distance_fit' in auto.get('matrix_scores_display', {}):
                    auto['matrix_scores_display']['distance_fit'] = df_disp
                if 'distance_fit' in auto.get('matrix', {}):
                    auto['matrix']['distance_fit'] = df_band
                adj = auto.get('distance_suitability_adjustment')
                if isinstance(adj, dict):
                    adj['raw_adjustment'] = 0.0
                    adj.pop('route_fit_points', None)
                    adj.pop('route_fit_label', None)
                    adj['signal'] = 'neutral'
                    adj['note'] = no_dist_msg
                df_r = (auto.get('matrix_reasoning') or {}).get('distance_fit')
                if isinstance(df_r, dict):
                    df_r['score'] = df_disp
                    df_r['score_raw'] = 60.0
                    df_r['symbol'] = df_band
                    df_r['tone'] = scoring.matrix_score_tone(df_disp)
                    df_r['evidence'] = no_dist_msg
                    df_r['text'] = no_dist_msg
                    df_r['components'] = []
                    df_r.pop('adjustment', None)
            if is_zero_hk_pp(horses[row['horse_number']]):
                no_ovr_msg = '零港績海外馬截點前無有效海外往績，按中性60分。'
                for nkey in ('stability', 'form_line'):
                    if (nkey not in row['replaced_dimensions']
                            and nkey in (auto.get('matrix_scores') or {})
                            and abs(float(auto['matrix_scores'].get(nkey, 60.0)) - 60.0) > 1e-6):
                        auto['matrix_scores'][nkey] = 60.0
                        ndisp = round(scoring.to_dimension_display(nkey, 60.0), 2)
                        nband = scoring.score_band(ndisp)
                        if nkey in auto.get('matrix_scores_display', {}):
                            auto['matrix_scores_display'][nkey] = ndisp
                        if nkey in auto.get('matrix', {}):
                            auto['matrix'][nkey] = nband
                        if nkey == 'stability' and isinstance(auto.get('feature_scores'), dict):
                            if 'form_score' in auto['feature_scores']:
                                auto['feature_scores']['form_score'] = 60.0
                            if 'consistency_score' in auto['feature_scores']:
                                auto['feature_scores']['consistency_score'] = 60.0
                            sb = auto.get('score_breakdown')
                            if isinstance(sb, dict):
                                for fk in ('form_score', 'consistency_score'):
                                    if isinstance(sb.get(fk), dict):
                                        sb[fk]['score'] = 60.0
                                        sb[fk]['note'] = no_ovr_msg
                                        sb[fk]['source'] = 'missing_neutral'
                        nr = (auto.get('matrix_reasoning') or {}).get(nkey)
                        if isinstance(nr, dict):
                            nr['score'] = ndisp
                            nr['score_raw'] = 60.0
                            nr['symbol'] = nband
                            nr['tone'] = scoring.matrix_score_tone(ndisp)
                            nr['evidence'] = no_ovr_msg
                            nr['text'] = no_ovr_msg
                            nr['components'] = []
                            nr.pop('adjustment', None)
        if row['foreign'] and row['replaced_dimensions']:
            horse = horses[row['horse_number']]
            dims = dims_by_num.get(row['horse_number']) or {}
            old_dims_snapshot = _old_dimensions(horse)
            provenance = auto.get('score_provenance')
            breakdown = auto.get('score_breakdown')
            for key in row['replaced_dimensions']:
                value = float(row['new_scores'][key])
                auto['matrix_scores'][key] = value
                display_score = round(scoring.to_dimension_display(key, value), 2)
                band = scoring.score_band(display_score)
                if key in auto.get('matrix_scores_display', {}):
                    auto['matrix_scores_display'][key] = display_score
                if key in auto.get('matrix', {}):
                    auto['matrix'][key] = band
                spec = dimensions.BY_KEY.get(key)
                for leaf, _ in (spec.leaves if spec else ()):
                    if isinstance(provenance, dict):
                        provenance[leaf] = FOREIGN_PROVENANCE
                    if isinstance(breakdown, dict) and isinstance(breakdown.get(leaf), dict):
                        breakdown[leaf]['source'] = FOREIGN_PROVENANCE
                if row['use_hk_standard'] and key == 'stability':
                    if isinstance(auto.get('feature_scores'), dict):
                        if 'form_score' in dims.get(key, {}):
                            auto['feature_scores']['form_score'] = float(dims[key]['form_score'])
                        if 'consistency_score' in dims.get(key, {}):
                            auto['feature_scores']['consistency_score'] = float(dims[key]['consistency_score'])
                    prov = auto.get('score_provenance')
                    if isinstance(prov, dict):
                        prov['form_score'] = FOREIGN_PROVENANCE
                        prov['consistency_score'] = FOREIGN_PROVENANCE
                    sb = auto.get('score_breakdown')
                    if isinstance(sb, dict):
                        if 'form_score' in sb and isinstance(sb['form_score'], dict) and 'form_score' in dims.get(key, {}):
                            sb['form_score']['score'] = float(dims[key]['form_score'])
                            sb['form_score']['note'] = f"外隊馬：{dims[key]['text']}"
                            sb['form_score']['source'] = FOREIGN_PROVENANCE
                        if 'consistency_score' in sb and isinstance(sb['consistency_score'], dict) and 'consistency_score' in dims.get(key, {}):
                            sb['consistency_score']['score'] = float(dims[key]['consistency_score'])
                            sb['consistency_score']['note'] = f"外隊馬：{dims[key]['text']}"
                            sb['consistency_score']['source'] = FOREIGN_PROVENANCE
                reasoning = (auto.get('matrix_reasoning') or {}).get(key)
                if isinstance(reasoning, dict):
                    mode_label = '香港標準計法・試上線・forward 監察中' if (row['use_hk_standard'] and key in ('stability', 'distance_fit')) else '海外往績換算'
                    reasoning['text'] = f"外隊馬：{dims[key]['text']} → {value:.0f}分（{mode_label}，未證實改善，forward 追蹤中）。"
                    reasoning['components'] = []
                    if row['use_hk_standard']:
                        reasoning['score'] = display_score
                        reasoning['score_raw'] = round(value, 2)
                        reasoning['symbol'] = band
                        reasoning['tone'] = scoring.matrix_score_tone(display_score)
                        reasoning['evidence'] = f"外隊馬：{dims[key]['text']}"
                        reasoning.pop('adjustment', None)
                if key in scoring.CENTRED_MATRIX_WEIGHTS and key == 'distance_fit':
                    adj = auto.setdefault('distance_suitability_adjustment', {})
                    if isinstance(adj, dict):
                        adj['raw_adjustment'] = round(scoring.CENTRED_MATRIX_WEIGHTS[key] * (value - 60.0), 6)
                        adj.pop('route_fit_points', None)
                        adj.pop('route_fit_label', None)
                        adj['source'] = 'foreign_hk_standard' if row['use_hk_standard'] else 'foreign_overseas_form'
                        adj['note'] = f"外隊馬：{dims[key]['text']}"
                        if 'same_distance_starts' in dims[key]:
                            adj['same_distance_starts'] = int(dims[key]['same_distance_starts'])
                            adj['same_distance_places'] = int(dims[key]['same_distance_places'])
                        else:
                            near = re.search(r'(\d+) 仗 (\d+) 次前三', dims[key]['text'])
                            if near:
                                adj['same_distance_starts'] = int(near.group(1))
                                adj['same_distance_places'] = int(near.group(2))
                        if row['use_hk_standard']:
                            adj['signal'] = dims[key].get('signal') or (
                                'same_distance_placed' if int(adj.get('same_distance_places') or 0) > 0
                                else ('same_distance_unplaced' if int(adj.get('same_distance_starts') or 0) > 0 else 'neutral')
                            )
                            prov = auto.get('score_provenance')
                            if isinstance(prov, dict):
                                prov['distance_fit_score'] = 'foreign_hk_standard'
            if row['use_hk_standard'] and row['switch_weights'] and 'distance_fit' not in row['replaced_dimensions']:
                # 已改用海外往績、唔再當初出馬，但海外未跑過今程：同步走「初出馬未有同程正式賽績」與 debut_neutral。
                no_dist_msg = f"外隊馬海外往績未見今仗同程（±{SAME_DISTANCE_TOLERANCE}米）紀錄，路程適性調整為0。"
                adj = auto.get('distance_suitability_adjustment')
                if isinstance(adj, dict) and (adj.get('signal') == 'debut_neutral' or '初出馬' in str(adj.get('note') or '')):
                    adj['signal'] = 'neutral'
                    adj['note'] = no_dist_msg
                df_r = (auto.get('matrix_reasoning') or {}).get('distance_fit')
                if isinstance(df_r, dict) and ('初出馬' in str(df_r.get('evidence') or '') or '初出馬' in str(df_r.get('text') or '')):
                    df_disp = round(scoring.to_dimension_display('distance_fit', 60.0), 2)
                    df_r['score'] = df_disp
                    df_r['score_raw'] = 60.0
                    df_r['symbol'] = scoring.score_band(df_disp)
                    df_r['tone'] = scoring.matrix_score_tone(df_disp)
                    df_r['evidence'] = no_dist_msg
                    df_r['text'] = no_dist_msg
            if row['switch_weights']:
                # 有海外往績＝唔係初出馬：之後嘅驗證、說明同 dashboard 都用普通馬權重。
                live_w = _base_weights(False)
                for trow in ((auto.get('grade_transparency') or {}).get('rows') or []):
                    key = trow.get('key') if isinstance(trow, dict) else None
                    if key in scoring.CENTRED_MATRIX_WEIGHTS:
                        trow['weight'] = scoring.CENTRED_MATRIX_WEIGHTS[key]
                    elif key in live_w or key in auto.get('matrix_scores', {}):
                        trow['weight'] = live_w.get(key, 0.0)
                tr = auto.get('grade_transparency')
                if isinstance(tr, dict) and isinstance(tr.get('summary'), str) and '外隊馬：有海外往績' not in tr['summary']:
                    tr['summary'] += ('\n**外隊馬：有海外往績，唔當初出馬 —— 已改用普通馬權重重算'
                                      '（上面總覽係初出馬計法，以下面維度同最終分為準）**')
                if isinstance(auto.get('debut_trainer'), dict):
                    auto['debut_trainer']['removed'] = '外隊馬有海外往績，唔當初出馬（只剩全場置中部分）'
                auto['reason_codes'] = [c for c in auto.get('reason_codes', []) if 'debut' not in str(c).lower()]
                auto['reason_codes'].append('foreign_overseas_form')
                if isinstance(auto.get('risk_flags'), list):
                    auto['risk_flags'] = [f for f in auto['risk_flags'] if f != 'debut_race_experience_unknown']
            live_entry = {'neutral_raw': row['neutral_raw'], 'switched_from_debut': row['switch_weights'],
                          'replaced_dimensions': row['replaced_dimensions'], 'score': row['score']}
            if row['use_hk_standard']:
                old_r = old_by_num.get(row['horse_number'])
                neu_r = neutral_by_num.get(row['horse_number'])
                old_raw = float(old_r['arm_raw']) if old_r else row['neutral_raw']
                live_entry['hk_standard'] = True
                live_entry['shadow_old'] = {
                    'raw': round(old_raw, 6),
                    'ability_score': round(scoring.to_display_scale(old_raw), 2),
                    'rank': old_r['arm_rank'] if old_r else None,
                    'dimensions': {k: round(float(v['score']), 4) for k, v in old_dims_snapshot.items()},
                    'replaced_dimensions': list(old_r['replaced_dimensions']) if old_r else [],
                    'switched_from_debut': bool(old_r['switch_weights']) if old_r else False,
                }
                live_entry['shadow_neutral'] = {
                    'raw': neu_r['raw'] if neu_r else row['neutral_raw'],
                    'ability_score': neu_r['ability_score'] if neu_r else round(scoring.to_display_scale(row['neutral_raw']), 2),
                    'rank': neu_r['rank'] if neu_r else None,
                    'dimensions': {k: 60.0 for k in ('stability', 'distance_fit', 'form_line', 'sectional')},
                }
                fa = horse.setdefault('foreign_assessment', {})
                fa.setdefault('old_dimensions', old_dims_snapshot)
                fa['dimensions'] = dict(dims)
            auto['foreign_live'] = live_entry
        # Local horses need their original raw too, for the field-wide counterfactual.
        auto['_foreign_neutral_raw'] = row['neutral_raw']
        if old_by_num and neutral_by_num:
            n = row['horse_number']
            auto['_foreign_arm_scores'] = {'new': row['arm_raw'], 'old': old_by_num[n]['arm_raw'],
                                           'neutral': neutral_by_num[n]['raw']}


def _ranks(raws):
    """{馬號: 原始分} → {馬號: 名次}（同分按馬號，同正式排名一樣）。"""
    ordered = sorted(raws.items(), key=lambda item: (-item[1], _horse_number_sort_key(item[0])))
    return {n: i for i, (n, _) in enumerate(ordered, 1)}


def paper(horses, race_context):
    """紙上版（D20）：喺複本行 apply_live，正式馬匹完全唔郁。

    neutral_rank／paper_rank 係未加試閘、未混合嘅同階段名次；arm_scores 照舊口徑連試閘分。
    official_rank 要等正式排名完咗先由呼叫位填。"""
    from . import barrier_trial

    trial = copy.deepcopy(horses)
    apply_live(trial)
    autos = {str(n): h['python_auto'] for n, h in trial.items() if '_foreign_neutral_raw' in (h.get('python_auto') or {})}
    neutral = _ranks({n: a['_foreign_neutral_raw'] for n, a in autos.items()})
    scored = _ranks({n: a['ability_score_raw'] for n, a in autos.items()})
    barrier_trial.apply(trial, dict(race_context or {}))
    result = build({'horses': trial})
    for n, entry in result['horses'].items():
        entry.update(neutral_rank=neutral.get(n), paper_rank=scored.get(n))
    return {**result, 'paper_only': True}


def build(logic):
    horses = logic.get('horses') or {}
    if not any('_foreign_neutral_raw' in (h.get('python_auto') or {}) for h in horses.values()):
        rows = _calculate(horses)
        return {'horses': {row['horse_number']: row for row in rows
                           if tags.is_foreign(horses.get(row['horse_number']) or {})
                           or (row['foreign'] and row['replaced_dimensions'])},
                'top4': rows[:4]}
    try:
        ranks = _ranks({str(n): h['python_auto']['_foreign_neutral_raw'] for n, h in horses.items()
                        if (h.get('python_auto') or {}).get('_foreign_neutral_raw') is not None})
        result = {}
        for n, h in horses.items():
            auto = h.get('python_auto') or {}
            if tags.is_foreign(h) or (FOREIGN_HK_STANDARD and is_zero_hk_pp(h) and 'foreign_live' in auto):
                live = auto.get('foreign_live') or {}
                entry = {'official_rank': auto.get('rank'), 'neutral_rank': ranks.get(str(n)),
                         'replaced_dimensions': live.get('replaced_dimensions', []),
                         'score': live.get('score')}
                if live.get('hk_standard'):
                    entry['hk_standard'] = True
                    entry['shadow_old'] = live.get('shadow_old')
                    entry['shadow_neutral'] = live.get('shadow_neutral')
                result[str(n)] = entry
        arm_scores = {arm: {str(n): h['python_auto']['_foreign_arm_scores'][arm]
                            for n, h in horses.items()
                            if '_foreign_arm_scores' in (h.get('python_auto') or {})}
                      for arm in ('new', 'old', 'neutral')}
        return {'horses': result, 'arm_scores': arm_scores} if arm_scores['new'] else {'horses': result}
    finally:
        for h in horses.values():
            (h.get('python_auto') or {}).pop('_foreign_neutral_raw', None)
            (h.get('python_auto') or {}).pop('_foreign_arm_scores', None)
