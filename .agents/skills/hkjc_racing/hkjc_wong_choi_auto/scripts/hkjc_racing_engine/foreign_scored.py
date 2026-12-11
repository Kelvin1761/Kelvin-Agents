"""Foreign assessment scoring and neutral counterfactual."""
FOREIGN_SCORE_LIVE = True
from . import scoring, tags
from .renderer import _horse_number_sort_key


def _score(horse):
    return (horse.get('foreign_assessment') or {}).get('score') if tags.is_foreign(horse) else None


def _weights(auto):
    debut = any('debut' in str(code).lower() for code in auto.get('reason_codes', []))
    weights = dict(scoring.DEBUT_MATRIX_WEIGHTS if debut else scoring.MATRIX_WEIGHTS)
    weights.update(scoring.CENTRED_MATRIX_WEIGHTS)
    return weights


def _replaceable(horse):
    """唯一判斷（Sol r2）：邊啲維度真係換分 —— 段速扣回同入分共用，零權重唔算入分。"""
    if _score(horse) is None:
        return []
    auto = horse.get('python_auto') or {}
    weights = _weights(auto)
    return [key for key, value in (auto.get('matrix_scores') or {}).items()
            if key not in scoring.CENTRED_MATRIX_WEIGHTS and abs(float(weights.get(key, 0.0))) > 1e-12
            and value is not None and abs(float(value) - 60.0) <= 1e-6]


def _arm_sectional(horse):
    auto = horse.get('python_auto') or {}
    sec = float((auto.get('matrix_scores') or {}).get('sectional', 60.0))
    return float(_score(horse)) if 'sectional' in _replaceable(horse) else sec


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


def _calculate(horses):
    rows = []
    sec_adj = _sectional_clawback_delta(horses)
    for number, horse in horses.items():
        auto = horse.get('python_auto') or {}
        if 'ability_score_raw' not in auto:
            continue
        raw = float(auto['ability_score_raw'])
        foreign = tags.is_foreign(horse)
        score = _score(horse)
        weights = _weights(auto)
        replaced = _replaceable(horse)
        for key in replaced:
            raw += weights[key] * (float(score) - 60.0)
        raw += sec_adj.get(number, 0.0)
        rows.append({'horse_number': str(number), 'horse_name': horse.get('horse_name', ''),
                     'arm_raw': round(raw, 6), 'official_rank': auto.get('rank'),
                     'replaced_dimensions': replaced, 'foreign': foreign, 'score': score,
                     'neutral_raw': float(auto['ability_score_raw']), 'sectional_delta': sec_adj.get(number, 0.0)})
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
        if 'performance_figure_delta' in auto:
            auto['performance_figure_delta'] += row['sectional_delta']
            info = auto.get('performance_figure')
            if isinstance(info, dict) and 'sectional_removed' in info:
                info['sectional_removed'] = round(info['sectional_removed'] + row['sectional_delta'], 4)
        if row['foreign'] and row['score'] is not None:
            for key in row['replaced_dimensions']:
                auto['matrix_scores'][key] = float(row['score'])
                display_score = round(scoring.to_dimension_display(key, float(row['score'])), 2)
                if key in auto.get('matrix_scores_display', {}):
                    auto['matrix_scores_display'][key] = display_score
                if key in auto.get('matrix', {}):
                    auto['matrix'][key] = scoring.score_band(display_score)
                reasoning = (auto.get('matrix_reasoning') or {}).get(key)
                if isinstance(reasoning, dict):
                    reasoning['text'] = f"外隊馬評估分 {float(row['score']):.1f} 取代缺乏本地資料的中性分，樣本細只供參考。"
                    reasoning['components'] = []
            auto['foreign_live'] = {'neutral_raw': row['neutral_raw'],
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
