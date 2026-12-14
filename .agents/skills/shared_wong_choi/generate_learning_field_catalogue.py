"""Build a conservative field inventory from named symbols in repository code.

The reviewed mapping below gives human descriptions, not measurements. Presence in
code is not proof that an individual historical snapshot contains the field.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUTPUT = HERE / 'resources' / 'learning_field_catalogue.json'
HK = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/'
AU = '.agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/'
NBA = '.agents/skills/nba/'
TENNIS = 'tennis-wong-choi/src/tennis_wc/model/features/'
# (source, exact Python string or identifier, Chinese label, role, PIT review)
# PIT = code has a pre-event use or explicit historical cutoff. Source-level
# availability is weaker than snapshot-level availability: all drafts need audit.
MARKET_INPUTS = {'nba': {'market', 'side', 'ou_line'}, 'tennis': {'player_a_odds'}}


def current_racing_market(name):
    lower = name.lower()
    tokens = set(re.split(r'[^a-z0-9\u4e00-\u9fff]+', lower))
    return not lower.startswith(('prev_', 'previous_', 'last_')) and bool(
        tokens & {'odds', 'market', 'price', 'sp', '賠率', '盤口'}
    )


SPECS = {
 'hkjc': [
  (HK+'dimensions.py','trainer_signal','騎練訊號','field',True),
  (HK+'dimensions.py','jockey_score','騎師分','field',True),
  (HK+'dimensions.py','trainer_score','練馬師分','field',True),
  (HK+'dimensions.py','trackwork_trend_score','晨操趨勢','field',True),
  (HK+'tags.py','trainer_trials_21d','練馬師親自試閘','field',True),
  (HK+'tags.py','trainer_gallops_21d','練馬師親自快操','field',True),
  (HK+'barrier_trial.py','last_trial','賽前試閘','field',True),
  (HK+'_explain.py','swimming','游水紀錄','field',True),
  (HK+'features/draw.py','draw','檔位','condition',True),
  (HK+'_facts.py','venue','場地','condition',True),
  (HK+'features/draw.py','distance','路程','condition',True),
  ('.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_expanded_corpus.py','class_level','班次','condition',False),
  (HK+'_facts.py','rail','欄位','condition',True),
  (HK+'draw_style.py','draw_band','檔位段','condition',True),
  (HK+'rail_draw_context.py','_draw_group','欄位分析檔位段','condition',True),
  (HK+'rail_draw_context.py','_distance_band','路程段','condition',True),
  (HK+'run_style.py','classify','預計跑法','condition',True),
  (HK+'run_style.py','classify','預計跑法','field',True),
  (HK+'gear.py','first','配備','field',True),
  (HK+'_facts.py','_is_jockey_changed','換騎','condition',True),
  (HK+'_facts.py','jockey_trainer_combo_prior','騎練組合','field',True),
  (HK+'dimensions.py','speed_score','段速','field',True),
  (HK+'market_history.py','prev_log_odds','上仗市場資料','field',True),
  (HK+'foreign_shadow.py','foreign_assessment','外隊馬','condition',False),
  ('.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_expanded_corpus.py','trainer_30d_rate','練馬師近30日上名率（研究語料）','field',False),
 ],
 'au': [
  (AU+'preparation_cycle.py','stage','備戰階段','condition',True),
  (AU+'preparation_cycle.py','days_since_last_run','距上仗日數','field',True),
  (AU+'stability.py','trip_change_from_runs','上仗至今路程變化','condition',True),
  (AU+'stability.py','trip_change_from_runs','上仗至今路程變化','field',True),
  (AU+'data_prep.py','official_settle','官方預計走位','field',True),
  (AU+'data_prep.py','our_settle','自家預計走位','field',True),
  (AU+'data_prep.py','timing_600m_avg_speed','歷仗末600米均速','field',True),
  (AU+'data_prep.py','timing_same_dist_600m_speed','歷仗同程末600米速度','field',True),
  (AU+'narrative.py','barrier','檔位','condition',True),
  (AU+'sb_full_time.py','distance','路程','condition',True),
  (AU+'sb_full_time.py','going','場地狀況','condition',True),
  (AU+'winning_time_speed.py','track','場地','condition',True),
  (AU+'sb_full_time.py','class','班次','condition',True),
 ],
 'nba': [
  (NBA+'nba_engine/model.py','minutes','預計上場時間','field',True),
  (NBA+'nba_engine/model.py','per_minute','每分鐘產出','field',True),
  (NBA+'nba_team_context.py','opponent_context','對手防守','field',True),
  (NBA+'nba_engine/model.py','opponent_factor','對手因子','field',True),
  (NBA+'nba_minutes.py','b2b','背靠背','condition',True),
  (NBA+'nba_data_extractor/scripts/nba_extractor.py','home_away','主客場','condition',True),
  (NBA+'nba_data_extractor/scripts/nba_extractor.py','injuries','傷停','condition',False),
  (NBA+'nba_daily_auto/tests/test_stage5_research_evidence.py','pace','球隊節奏','condition',False),
 ],
 'tennis': [
  (TENNIS+'feature_builder.py','surface','場地','condition',True),
  (TENNIS+'feature_builder.py','level','賽事級別','condition',True),
  (TENNIS+'feature_builder.py','round','輪次','condition',True),
  (TENNIS+'feature_builder.py','current_rank','排名數字','field',True),
  (TENNIS+'feature_builder.py','surface_elo','場地Elo','field',True),
  (TENNIS+'feature_builder.py','head_to_head','對賽往績','field',True),
  (TENNIS+'feature_builder.py','rest_days','休息日數','field',True),
  (TENNIS+'feature_builder.py','serve_return','發球接發（此快照為佔位）','field',False),
  ('tennis-wong-choi/src/tennis_wc/model/serve.py','serve_return_profile','歷仗發球及接發概況','field',True),
 ],
}


# Explicitly inventoried source symbols. A code symbol is not a guarantee that
# a historical pre-event snapshot exists; unavailable placeholders stay excluded.
SPECS['nba'] += [
 (NBA+'nba_data_extractor/scripts/nba_extractor.py', 'usage_redistribution', '傷停後使用率重分配', 'field', True),
 (NBA+'nba_engine/model.py', 'season_rate', '季均每分鐘產出', 'field', True),
 (NBA+'nba_engine/model.py', 'efficiency_prior', '效率先驗', 'field', True),
 (NBA+'nba_engine/legs.py', 'l10', '近十仗數據', 'field', True),
 (NBA+'nba_minutes.py', 'm_last', '上仗上場時間', 'field', True),
 (NBA+'nba_minutes.py', 'm_l10', '近十仗平均上場時間', 'field', True),
 (NBA+'nba_minutes.py', 'm_season', '季均上場時間', 'field', True),
 (NBA+'nba_minutes.py', 'rest', '休息日數', 'field', True),
 (NBA+'nba_minutes.py', 'start_share', '歷史首發比例', 'field', True),
 (NBA+'nba_engine/legs.py', 'injuries', '傷停資料', 'field', True),
 (NBA+'nba_engine/legs.py', 'start_known', '首發狀態是否已知', 'field', True),
 (NBA+'nba_engine/featured.py', 'market', '市場類別', 'condition', True),
 (NBA+'nba_engine/featured.py', 'side', '大細方向', 'condition', True),
 (NBA+'nba_engine/featured.py', 'ou_line', '大小盤線位', 'condition', True),
 (NBA+'nba_engine/model.py', 'opponent_factor', '對手防守因子', 'condition', True),
]
SPECS['tennis'] += [
 (TENNIS+'feature_builder.py', 'overall_elo', '整體 Elo', 'field', True),
 (TENNIS+'feature_builder.py', 'fatigue', '疲勞與休息', 'field', True),
 ('tennis-wong-choi/src/tennis_wc/model/serve.py', 'hold_rate', '保發率', 'field', True),
 ('tennis-wong-choi/src/tennis_wc/model/serve.py', 'break_rate', '破發率', 'field', True),
 ('tennis-wong-choi/src/tennis_wc/model/serve.py', 'first_serve_points_won_pct', '一發得分率', 'field', True),
 ('tennis-wong-choi/src/tennis_wc/model/serve.py', 'return_points_won_pct', '接發得分率', 'field', True),
 (TENNIS+'feature_builder.py', 'tour', '男女巡迴賽', 'condition', True),
 (TENNIS+'feature_builder.py', 'player_a_odds', '賽前賠率', 'condition', True),
]


def _symbols(path):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.add(node.value)
        elif isinstance(node, (ast.Name, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.id if isinstance(node, ast.Name) else node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
    return names


def generate():
    sources, symbols, domains = {}, {}, {}
    for domain, specs in SPECS.items():
        fields, conditions = [], []
        for path, name, label, role, safe in specs:
            if path not in symbols:
                raw = (ROOT / path).read_bytes()
                symbols[path] = _symbols(ROOT / path)
                sources[path] = hashlib.sha256(raw).hexdigest()
            if name not in symbols[path]:
                raise ValueError(f'{path}: missing Python symbol {name}')
            if domain in ('au', 'hkjc') and current_racing_market(name):
                safe = False
            entry = {'market_input': name in MARKET_INPUTS.get(domain, set()), 'name': name, 'zh': label, 'source': path, 'pit_safe': safe,
                     'coverage': None, 'scored': None, 'available_now': None if safe else False,
                     'availability': '需逐個賽前快照核實' if safe else '賽前歷史可用性未核實'}
            (conditions if role == 'condition' else fields).append(entry)
        domains[domain] = {'fields': fields, 'conditions': conditions}
    # Requested but not yet mapped to a verifiable pre-event snapshot.
    # The source is a related entry point, not evidence that the field exists.
    placeholders = {
        'nba': [('matchup_history', '對位歷史（待 stat sweep）', NBA+'nba_engine/legs.py'),
                ('team_pace', '球隊節奏（待核實快照）', NBA+'nba_engine/legs.py')],
        'tennis': [('weather', '天氣（待接入）', TENNIS+'feature_builder.py'),
                   ('handedness', '左右手（待核實快照）', TENNIS+'feature_builder.py'),
                   ('age', '年齡（待核實快照）', TENNIS+'feature_builder.py'),
                   ('home_country', '主場國（待核實快照）', TENNIS+'feature_builder.py'),
                   ('ranking_difference', '排名差（待核實快照）', TENNIS+'feature_builder.py')],
    }
    for domain, entries in placeholders.items():
        for name, zh, path in entries:
            domains[domain]['fields'].append({'name': name, 'zh': zh, 'source': path,
                'pit_safe': False, 'available_now': False, 'coverage': None, 'scored': None,
                'availability': '佔位：未確認欄位來源及賽前快照'})
    # Dimension labels and leaf names are read from the declarative registry;
    # do not import the engine or evaluate expressions with side effects.
    for domain, path in [('hkjc', HK + 'dimensions.py'), ('au', AU + 'dimensions.py')]:
        raw = (ROOT / path).read_bytes()
        sources[path] = hashlib.sha256(raw).hexdigest()
        tree = ast.parse(raw, filename=path)
        existing = {item['name'] for item in domains[domain]['fields']}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != 'DimensionSpec':
                continue
            kw = {k.arg: k.value for k in node.keywords}
            key = kw.get('key') or (node.args[0] if node.args else None)
            label = kw.get('label') or (node.args[1] if len(node.args) > 1 else None)
            leaves = kw.get('leaves') or (node.args[2] if len(node.args) > 2 else None)
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str) and isinstance(label, ast.Constant) and isinstance(label.value, str)):
                continue
            weight = kw.get('weight') or (node.args[3] if len(node.args) > 3 else None)
            scored = bool(weight.value) if isinstance(weight, ast.Constant) and type(weight.value) in (int, float) else None
            entries = [(key.value, label.value)]
            if isinstance(leaves, ast.Tuple):
                entries += [(leaf.elts[0].value, label.value + ' / ' + leaf.elts[0].value)
                            for leaf in leaves.elts if isinstance(leaf, ast.Tuple) and leaf.elts
                            and isinstance(leaf.elts[0], ast.Constant) and isinstance(leaf.elts[0].value, str)]
            for name, zh in entries:
                if name in existing:
                    current = next(x for x in domains[domain]['fields'] if x['name'] == name)
                    if current['scored'] is None and scored is not None:
                        current['scored'] = scored
                else:
                    safe = not current_racing_market(name)
                    domains[domain]['fields'].append({'name': name, 'zh': zh, 'source': path,
                        'market_input': False, 'pit_safe': safe, 'available_now': None, 'coverage': None, 'scored': scored,
                        'availability': '需逐個賽前快照核實'})
                    existing.add(name)
    return {'version': 1, 'source_sha256': dict(sorted(sources.items())), 'domains': domains}


def render():
    return json.dumps(generate(), ensure_ascii=False, sort_keys=True, indent=2) + '\n'


if __name__ == '__main__':
    OUTPUT.write_text(render(), encoding='utf-8')
