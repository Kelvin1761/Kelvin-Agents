"""Foreign assessment scoring and neutral counterfactual."""
FOREIGN_SCORE_LIVE = True
FOREIGN_PROVENANCE = 'foreign_scored'
import re

from . import dimensions, scoring, tags
from .renderer import _horse_number_sort_key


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


def _dimensions(horse):
    if not tags.is_foreign(horse):
        return {}
    dims = (horse.get('foreign_assessment') or {}).get('dimensions') or {}
    return {k: v for k, v in dims.items() if isinstance(v, dict) and isinstance(v.get('score'), (int, float))}


def _plan(horse):
    """外隊馬新分（Kelvin 2026-12-12）：有海外往績嘅初出馬改用普通馬權重，海外往績出分取代初出馬佔位分；
    有本地往績嘅外隊馬只補返中性（=60）嘅格，本地資料優先。冇海外往績就唔郁（中性）。
    回傳 (新分 dict, 舊權重, 新權重, 轉咗普通馬)。"""
    auto = horse.get('python_auto') or {}
    old_scores = {k: float(v) for k, v in (auto.get('matrix_scores') or {}).items() if v is not None}
    dims = _dimensions(horse)
    debut = _is_debut(auto)
    switch = debut and any(k in dims for k in ('stability', 'form_line', 'sectional'))
    new_scores = dict(old_scores)
    replaced = []
    live_w = _base_weights(debut and not switch)
    live_w.update(scoring.CENTRED_MATRIX_WEIGHTS)
    for key, info in dims.items():
        if key not in old_scores or abs(float(live_w.get(key, 0.0))) <= 1e-12:
            continue
        if switch or abs(old_scores[key] - 60.0) <= 1e-6:
            new_scores[key] = float(info['score'])
            replaced.append(key)
    old_w = _base_weights(debut)
    new_w = _base_weights(debut and not switch)
    return new_scores, old_w, new_w, switch, replaced


def _contribution(scores, weights):
    total = sum(float(scores.get(k, 60.0)) * w for k, w in weights.items())
    total += sum(w * (float(scores.get(k, 60.0)) - 60.0) for k, w in scoring.CENTRED_MATRIX_WEIGHTS.items())
    return total


def _replaceable(horse):
    return _plan(horse)[4] if tags.is_foreign(horse) else []


def _arm_sectional(horse):
    auto = horse.get('python_auto') or {}
    sec = float((auto.get('matrix_scores') or {}).get('sectional', 60.0))
    if not tags.is_foreign(horse):
        return sec
    return float(_plan(horse)[0].get('sectional', sec))


def _sectional_clawback_delta(horses):
    """表現數字組件嘅「−0.1285·(段速 − 場均)」係全場置中（Sol r1）：外隊馬段速換分之後，
    每匹馬（包括本地馬）嗰項都要按新場均重計。只喺正式運行真係套用咗表現數字嘅馬先計。"""
    from . import performance_figure as pf
    keys = [k for k, h in horses.items() if isinstance(h, dict)
            and 'performance_figure_delta' in (h.get('python_auto') or {})]
    if not pf.ENABLED or not keys:
        return {}
    old = [float(((horses[k].get('python_auto') or {}).get('matrix_scores') or {}).get('sectional', 60.0)) for k in keys]
    new = [_arm_sectional(horses[k]) for k in keys]
    mo, mn = sum(old) / len(old), sum(new) / len(new)
    return {k: -pf.SECTIONAL_WEIGHT * ((n - mn) - (o - mo)) for k, o, n in zip(keys, old, new)}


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


def _calculate(horses):
    rows = []
    sec_adj = _sectional_clawback_delta(horses)
    switched = [str(k) for k, h in horses.items() if isinstance(h, dict) and tags.is_foreign(h)
                and isinstance(h.get('python_auto'), dict) and _plan(h)[3]]
    dt_shift = _debut_trainer_shift(horses, switched)
    for number, horse in horses.items():
        auto = horse.get('python_auto') or {}
        if 'ability_score_raw' not in auto:
            continue
        raw = float(auto['ability_score_raw'])
        foreign = tags.is_foreign(horse)
        score = _score(horse)
        replaced, switch, new_scores = [], False, None
        if foreign:
            new_scores, old_w, new_w, switch, replaced = _plan(horse)
            old_scores = {k: float(v) for k, v in (auto.get('matrix_scores') or {}).items() if v is not None}
            raw += _contribution(new_scores, new_w) - _contribution(old_scores, old_w)
        raw += sec_adj.get(number, 0.0)
        raw += dt_shift.get(str(number), 0.0)
        rows.append({'horse_number': str(number), 'horse_name': horse.get('horse_name', ''),
                     'arm_raw': round(raw, 6), 'official_rank': auto.get('rank'),
                     'replaced_dimensions': replaced, 'foreign': foreign, 'score': score,
                     'neutral_raw': float(auto['ability_score_raw']), 'sectional_delta': sec_adj.get(number, 0.0),
                     'switch_weights': switch, 'new_scores': new_scores, 'dt_shift': dt_shift.get(str(number), 0.0)})
    rows.sort(key=lambda row: (-row['arm_raw'], _horse_number_sort_key(row['horse_number'])))
    for rank, row in enumerate(rows, 1):
        row['arm_rank'] = rank
    return rows


def apply_live(horses):
    # Calculate everything first: malformed input cannot leave a partially updated field.
    rows = _calculate(horses)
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
        if row['foreign'] and row['replaced_dimensions']:
            dims = _dimensions(horses[row['horse_number']])
            provenance = auto.get('score_provenance')
            breakdown = auto.get('score_breakdown')
            for key in row['replaced_dimensions']:
                value = float(row['new_scores'][key])
                auto['matrix_scores'][key] = value
                display_score = round(scoring.to_dimension_display(key, value), 2)
                if key in auto.get('matrix_scores_display', {}):
                    auto['matrix_scores_display'][key] = display_score
                if key in auto.get('matrix', {}):
                    auto['matrix'][key] = scoring.score_band(display_score)
                spec = dimensions.BY_KEY.get(key)
                for leaf, _ in (spec.leaves if spec else ()):
                    if isinstance(provenance, dict):
                        provenance[leaf] = FOREIGN_PROVENANCE
                    if isinstance(breakdown, dict) and isinstance(breakdown.get(leaf), dict):
                        breakdown[leaf]['source'] = FOREIGN_PROVENANCE
                reasoning = (auto.get('matrix_reasoning') or {}).get(key)
                if isinstance(reasoning, dict):
                    reasoning['text'] = f"外隊馬：{dims[key]['text']} → {value:.0f}分（海外往績換算，未證實改善，forward 追蹤中）。"
                    reasoning['components'] = []
                if key in scoring.CENTRED_MATRIX_WEIGHTS and key == 'distance_fit':
                    adj = auto.setdefault('distance_suitability_adjustment', {})
                    if isinstance(adj, dict):
                        adj['raw_adjustment'] = round(scoring.CENTRED_MATRIX_WEIGHTS[key] * (value - 60.0), 6)
                        adj['source'] = 'foreign_overseas_form'
                        adj['note'] = f"外隊馬：{dims[key]['text']}"
                        near = re.search(r'(\d+) 仗 (\d+) 次前三', dims[key]['text'])
                        if near:
                            adj['same_distance_starts'] = int(near.group(1))
                            adj['same_distance_places'] = int(near.group(2))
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
            auto['foreign_live'] = {'neutral_raw': row['neutral_raw'], 'switched_from_debut': row['switch_weights'],
                                    'replaced_dimensions': row['replaced_dimensions'], 'score': row['score']}
        # Local horses need their original raw too, for the field-wide counterfactual.
        auto['_foreign_neutral_raw'] = row['neutral_raw']


def build(logic):
    horses = logic.get('horses') or {}
    if not any('_foreign_neutral_raw' in (h.get('python_auto') or {}) for h in horses.values()):
        rows = _calculate(horses)
        return {'horses': {row['horse_number']: row for row in rows if row['foreign']}, 'top4': rows[:4]}
    try:
        neutral = sorted(((str(n), (h.get('python_auto') or {}).get('_foreign_neutral_raw'))
                          for n, h in horses.items() if (h.get('python_auto') or {}).get('_foreign_neutral_raw') is not None),
                         key=lambda item: (-item[1], _horse_number_sort_key(item[0])))
        ranks = {n: i for i, (n, _) in enumerate(neutral, 1)}
        result = {}
        for n, h in horses.items():
            auto = h.get('python_auto') or {}
            if tags.is_foreign(h):
                live = auto.get('foreign_live') or {}
                result[str(n)] = {'official_rank': auto.get('rank'), 'neutral_rank': ranks.get(str(n)),
                                  'replaced_dimensions': live.get('replaced_dimensions', []),
                                  'score': live.get('score')}
        return {'horses': result}
    finally:
        for h in horses.values():
            (h.get('python_auto') or {}).pop('_foreign_neutral_raw', None)
