"""Paper-only foreign-runner counterfactual; never modifies official scores."""
from . import scoring, tags
from .renderer import _horse_number_sort_key


def _arm_sectional(horse):
    auto = horse.get('python_auto') or {}
    sec = float((auto.get('matrix_scores') or {}).get('sectional', 60.0))
    score = (horse.get('foreign_assessment') or {}).get('score') if tags.is_foreign(horse) else None
    if score is not None and abs(sec - 60.0) <= 1e-6:
        return float(score)
    return sec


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


def build(logic):
    horses = logic.get('horses') or {}
    rows = []
    sec_adj = _sectional_clawback_delta(horses)
    for number, horse in horses.items():
        auto = horse.get('python_auto') or {}
        if 'ability_score_raw' not in auto:
            continue
        raw = float(auto['ability_score_raw'])
        replaced = []
        foreign = tags.is_foreign(horse)
        score = (horse.get('foreign_assessment') or {}).get('score') if foreign else None
        debut = any('debut' in str(code).lower() for code in auto.get('reason_codes', []))
        weights = dict(scoring.DEBUT_MATRIX_WEIGHTS if debut else scoring.MATRIX_WEIGHTS)
        weights.update(scoring.CENTRED_MATRIX_WEIGHTS)
        if score is not None:
            for key, value in (auto.get('matrix_scores') or {}).items():
                if value is not None and abs(float(value) - 60.0) <= 1e-6:
                    replaced.append(key)
                    raw += weights.get(key, 0.0) * (float(score) - 60.0)
        raw += sec_adj.get(number, 0.0)
        rows.append({'horse_number': str(number), 'horse_name': horse.get('horse_name', ''),
                     'arm_raw': round(raw, 6), 'official_rank': auto.get('rank'),
                     'replaced_dimensions': replaced, 'foreign': foreign})
    rows.sort(key=lambda row: (-row['arm_raw'], _horse_number_sort_key(row['horse_number'])))
    for rank, row in enumerate(rows, 1):
        row['arm_rank'] = rank
    return {'horses': {row['horse_number']: row for row in rows if row['foreign']}, 'top4': rows[:4]}
