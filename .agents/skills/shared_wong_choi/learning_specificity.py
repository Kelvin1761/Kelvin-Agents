"""Catalogue-backed review-draft grammar. No experiment or live model is run."""
from __future__ import annotations

import json
import math
from pathlib import Path
from collections import Counter

CATALOGUE = Path(__file__).parent / 'resources' / 'learning_field_catalogue.json'


def catalogue(domain):
    data = json.loads(CATALOGUE.read_text(encoding='utf-8'))['domains']
    if domain not in data:
        raise ValueError('未知 domain')
    return data[domain]


def validate(proposal, domain):
    """Return rejection reason, or None. Name matching never establishes PIT provenance."""
    return _validate(proposal, domain, catalogue(domain))


def _validate(proposal, domain, cat):
    if not isinstance(proposal, dict) or proposal.get('domain') != domain:
        return 'domain 唔相符'
    fields = {x['name']: x for x in cat['fields']}
    known = {x['name']: x for x in cat['fields'] + cat['conditions']}
    field = proposal.get('field')
    if not isinstance(field, str) or field not in fields:
        return '欄位唔喺目錄'
    if fields[field]['pit_safe'] is not True:
        return '欄位賽前可用性未核實'
    conditions = proposal.get('condition')
    if not isinstance(conditions, dict):
        return '欠具體條件'
    for name, value in conditions.items():
        if name not in known or known[name]['pit_safe'] is not True:
            return '條件欄位唔喺目錄或賽前可用性未核實'
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and math.isfinite(value):
            continue
        if not isinstance(value, str) or not value.strip() or value.strip().lower() in {'高', '低', '未知', '待定', 'high', 'low', 'unknown'}:
            return '條件值唔具體'
    if proposal.get('direction') not in ('model_under', 'model_over', 'increase', 'decrease'):
        return '方向唔合法'
    comparator = proposal.get('comparator')
    if (not isinstance(comparator, dict) or comparator.get('op') not in ('eq', 'gt', 'lt', 'ge', 'le')
            or 'value' not in comparator or isinstance(comparator['value'], (dict, list))
            or comparator['value'] is None or (isinstance(comparator['value'], str) and not comparator['value'].strip())):
        return '比較方式唔具體'
    if not isinstance(proposal.get('mechanism'), str) or not proposal['mechanism'].strip():
        return '欠機制'
    if proposal.get('pit_safe') is not True:
        return '未確認賽前可用'
    return None


def miss_field_counts(reports):
    """Count explicitly recorded fields once per model-wrong race."""
    counts = Counter()
    for report in reports:
        if not isinstance(report, dict):
            continue
        for race in report.get('races', []):
            if not isinstance(race, dict) or race.get('bucket') != 'model_wrong':
                continue
            fields = race.get('fields', [])
            if isinstance(fields, list):
                counts.update({field for field in fields if isinstance(field, str) and field})
    return counts


def _official_rows(folder, race, rows):
    """AU 評分 CSV 一場 → 正式名次（有效混合收據就套 `blend_receipt.overlay`）；冇 = 原 rows。
    值保持字串（同 csv.DictReader 一樣），下游 `.strip()` 唔使改。"""
    import sys
    shared = str(Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts')
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import blend_receipt
    if not blend_receipt.has_receipts(folder):
        return rows
    try:
        got = blend_receipt.overlay(rows, blend_receipt.official(folder, race))
    except ValueError:
        return rows
    return [{k: v if isinstance(v, str) or v is None else str(v) for k, v in row.items()} for row in got]


def load_dev_misses(root, domain, *, as_of):
    """Read only meetings identified by the sealed dev export; unavailable data is skipped."""
    if domain not in ('au', 'hkjc'):
        return []
    import csv
    import re
    import statistics
    from datetime import datetime
    import learning_split
    try:
        records = learning_split.read_dev(root, domain)
    except (OSError, ValueError, KeyError):
        return []
    days = {str(r.get('date') or r.get('day') or '')[:10] for r in records}
    days = {d for d in days if re.fullmatch(r'\d{4}-\d{2}-\d{2}', d) and d <= as_of.date().isoformat()}
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    import wongchoi_paths
    base = wongchoi_paths.AU_RACING if domain == 'au' else wongchoi_paths.HK_RACING
    known = {x['name'] for x in catalogue(domain)['fields']}
    reports = []
    for day in sorted(days):
        for meeting in list(base.glob(day + '*')) + list((base / 'Archive').glob(day + '*')):
            try:
                report = json.loads((meeting / 'Miss_Autopsy.json').read_text(encoding='utf-8'))
                stamp = datetime.fromisoformat(report['generated_at'].replace('Z', '+00:00'))
                if stamp.tzinfo is None or stamp > as_of or report.get('platform') != domain:
                    continue
                evaluated = report.get('evaluated', '')
                if evaluated.startswith('meeting_dir'):
                    scoring_dir = meeting
                else:
                    relative = Path(evaluated)
                    if relative.is_absolute() or '..' in relative.parts:
                        continue
                    scoring_dir = meeting / relative
                for race in report.get('races', []):
                    if race.get('bucket') != 'model_wrong' or race.get('fields'):
                        continue
                    number = race.get('race')
                    if type(number) is not int or number < 1:
                        continue
                    try:
                        with (scoring_dir / f'Race_{number}_Auto_Scoring.csv').open(encoding='utf-8-sig', newline='') as f:
                            rows = list(csv.DictReader(f))
                    except OSError:
                        continue
                    if domain == 'au':
                        rows = _official_rows(scoring_dir, number, rows)   # 「跟發佈」：有混合收據就用正式名次
                    top = next((r for r in rows if str(r.get('rank')) == '1'), None)
                    if not top:
                        continue
                    deviations = []
                    for field in known:
                        try:
                            values = [float(r[field]) for r in rows if r.get(field, '').strip()]
                            value = float(top[field])
                            if len(values) >= 2 and all(math.isfinite(x) for x in values) and math.isfinite(value):
                                deviations.append((abs(value - statistics.median(values)), field))
                        except (KeyError, ValueError, TypeError):
                            continue
                    race['fields'] = [field for _, field in sorted(deviations, key=lambda x: (-x[0], x[1]))[:3]]
                reports.append(report)
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return reports


def power_at_dev(result):
    """Record a supplied dev precheck; failed seeds are not valid trials."""
    if not isinstance(result, dict) or result.get('window') != 'dev':
        return None
    runs = result.get('runs')
    if not isinstance(runs, list) or not runs or any(
        not isinstance(run, dict) or run.get('verdict') not in ('PASS', 'REJECT') for run in runs
    ):
        return None
    return {'pass_rate': sum(run['verdict'] == 'PASS' for run in runs) / len(runs),
            'seeds': len(runs), 'gap_pp': result.get('gap_pp'),
            'coverage': result.get('coverage'), 'window': 'dev'}


def generate(domain, *, gaps=(), misses=(), limit=50, early_limit=False):
    """Rank concrete, review-only crosses; counts and effect sizes are unknown.

    Comparisons against the event median are draft definitions, never measured
    effects. A researcher must verify historical snapshot coverage, choose an
    effect size and run an appropriate power calculation before preregistration.
    """
    from itertools import product
    from generate_learning_field_catalogue import ROOT, HK, AU, NBA, TENNIS
    import ast

    def literals(path):
        return {n.value for n in ast.walk(ast.parse((ROOT / path).read_text(encoding='utf-8')))
                if isinstance(n, ast.Constant) and isinstance(n.value, (str, int, float))}

    hk_values = literals(HK + 'rail_draw_context.py')
    au_values = literals(AU + 'preparation_cycle.py') | literals(AU + 'stability.py')
    nba_values = literals(NBA + 'nba_data_extractor/scripts/nba_extractor.py')
    tennis_values = literals('tennis-wong-choi/src/tennis_wc/sources/tennisdata_tournament_index.py')
    tennis_rounds = literals(TENNIS + 'round_labels.py')
    templates = {
        'hkjc': (
            [('trainer_score', '騎練部署可能影響狀態，模型未必完全反映'),
             ('jockey_score', '騎師技術可能影響彎位處理'),
             ('trackwork_trend_score', '晨操趨勢可能反映當前狀態'),
             ('speed_score', '過往段速可能反映短途加速能力')],
            [{'venue': v, 'distance': d, '_draw_group': g}
             for v, d, g in product(['跑馬地', '沙田'], [1200, 1650], ['inner', 'outer'])
             if v in hk_values and d in hk_values and g in hk_values]),
        'au': (
            [('timing_600m_avg_speed', '歷仗末段速度可能反映復出後狀態'),
             ('timing_same_dist_600m_speed', '同程末段速度可能反映路程適性'),
             ('days_since_last_run', '休息長短可能改變備戰狀態')],
            [{'stage': stage, 'trip_change_from_runs': trip}
             for stage, trip in product(['first_up', 'second_up', 'third_up', 'established_prep'], ['縮程', '增程'])
             if stage in au_values and trip in au_values]),
        'nba': (
            [('minutes', '背靠背與出場時間預測可能出現系統偏差'),
             ('per_minute', '賽程與球員每分鐘產出可能互相影響'),
             ('opponent_factor', '對手防守對個人表現的影響可能隨賽程改變'),
             ('m_l10', '近十仗上陣時間可能影響預測'), ('season_rate', '季均產出可能影響預測')],
            [{'home_away': side, 'b2b': flag, 'opponent_factor': opp, 'market': market, 'side': direction, 'ou_line': line}
             for side, flag, opp, market, direction, line in product(['home', 'away'], [True, False], [0.9, 1.1], ['points', 'rebounds', 'assists'], ['over', 'under'], [10.5, 20.5])
             if side in nba_values]),
        'tennis': (
            [('current_rank', '排名差可能影響不同場地的賽前預測'),
             ('surface_elo', '場地能力可能影響不同賽事級別的預測'),
             ('rest_days', '休息長短可能影響不同輪次的狀態'), ('hold_rate', '保發能力可能影響預測'), ('break_rate', '接發能力可能影響預測')],
            [{'surface': surface, 'level': level, 'round': rnd, 'tour': tour, 'player_a_odds': odds}
             for surface, level, rnd, tour, odds in product(['Hard', 'Clay', 'Grass'], ['ATP_250', 'ATP_500', 'ATP_1000', 'WTA_250', 'WTA_500', 'WTA_1000'], ['R32', 'QF', 'SF'], ['ATP', 'WTA'], [1.5, 2.5])
             if surface in tennis_values and level in tennis_values and rnd in tennis_rounds and level.startswith(tour + '_')]),
    }
    if domain not in templates or (limit is not None and (type(limit) is not int or limit < 0)):
        raise ValueError('invalid domain or limit')
    cat = catalogue(domain)
    by_name = {x['name']: x for x in cat['fields']}
    gap_names = {str(g.get('field', '')) for g in gaps if isinstance(g, dict)}
    fields, scenarios = templates[domain]
    miss_counts = miss_field_counts(misses)
    coverage = {g.get('field'): g.get('fill_rate') for g in gaps if isinstance(g, dict)
                and type(g.get('fill_rate')) in (int, float)}
    fields.sort(key=lambda x: (-miss_counts[x[0]], x[0] not in gap_names,
                               by_name[x[0]]['scored'] is not False,
                               coverage.get(x[0], 1.0), x[0]))
    from hypothesis_factory import ruler
    drafts = []
    for condition, (field, mechanism), direction in product(scenarios, fields, ('model_under', 'model_over')):
        # NBA minutes are compared with the player's own baseline; racing fields
        # with the race median, tennis fields with the opponent's value.
        reference = {'nba': '球員賽前歷史基準', 'tennis': '對手同欄位',
                     'au': '同場賽前中位數', 'hkjc': '同場賽前中位數'}[domain]
        power = ({str(pp): math.ceil(((1.9599639845 * math.sqrt(2 * ((0.5 + (0.5 + pp / 100)) / 2) * (1 - ((0.5 + (0.5 + pp / 100)) / 2))) + 0.8416212336 * math.sqrt(0.5 * 0.5 + (0.5 + pp / 100) * (0.5 - pp / 100))) / (pp / 100)) ** 2) for pp in (3, 5)} if domain in ('nba', 'tennis') else None)
        draft = {'domain': domain, 'field': field, 'condition': condition,
                 'comparator': {'op': 'gt', 'value': reference}, 'direction': direction,
                 'mechanism': mechanism, 'ruler': ruler(domain), 'needed_n': power,
                 'power_note': ('每組樣本數：獨立二項、基準50%、雙側α=0.05、功效80%；未計群聚及多重比較' if power else '未提供效應量及 dev 覆蓋率；power_precheck 未執行'),
                 'pit_safe': True, 'state': 'pending_review'}
        labels = {item['name']: item['zh'] for item in cat['fields'] + cat['conditions']}
        values = {'inner': '內檔', 'outer': '外檔', 'first_up': '休後首仗',
                  'second_up': '休後第二仗', 'third_up': '休後第三仗',
                  'established_prep': '備戰期', 'home': '主場', 'away': '客場'}
        context = '、'.join(f"{labels[key]}={values.get(value, value)}" for key, value in condition.items())
        draft['hypothesis'] = f"{context}：{labels[field]}高於{reference}時模型可能{'低估' if direction == 'model_under' else '高估'}"
        if _validate(draft, domain, cat) is None:
            drafts.append(draft)
            if early_limit and limit is not None and len(drafts) >= limit:
                break
    drafts.sort(key=lambda draft: -miss_counts[draft['field']])
    return drafts[:limit]
