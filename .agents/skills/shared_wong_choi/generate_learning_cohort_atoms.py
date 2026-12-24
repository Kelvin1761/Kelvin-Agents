"""Generate the closed review-cohort catalogue; no production data is read."""
import ast
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RACING = HERE.parent / 'shared_racing' / 'scripts'
sys.path.insert(0, str(RACING))
import cohort_defs
import au_learning_atoms
import post_review_sports as sports

OUTPUT = HERE / 'resources' / 'learning_cohort_atoms.json'
SOURCES = {
    'post_review': (RACING / 'post_review.py', ['meeting_detail', '_cohort_key', '_generic', '_days_bin']),
    'probability_gap': (HERE / 'probability_gap.py', ['at_least']),
    'cohort_defs': (RACING / 'cohort_defs.py', ['days_bin', 'hkjc_days_from_logic']),
    'hkjc_facts': (HERE.parent / 'hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/_facts.py',
                   ['_last_race_iso_from_detail', 'days_since_last_from_dates']),
    'au_learning_atoms': (RACING / 'au_learning_atoms.py', ['atom_value']),
    'post_review_sports': (HERE / 'post_review_sports.py', ['nba_rows', 'tennis_rows', '_band', '_gap_band', '_gap_band_open', '_family']),
    'tennis_props': (HERE.parents[2] / 'tennis-wong-choi/src/tennis_wc/pricing/props.py', ['tier_of']),
}


def source_hashes():
    result = {}
    for module, (path, names) in SOURCES.items():
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source)
        nodes = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for name in names:
            result[f'{module}.{name}'] = hashlib.sha256(ast.get_source_segment(source, nodes[name]).encode()).hexdigest()
        # Constants and helper changes also require review, even outside the functions.
        result[f'{module}.__file__'] = hashlib.sha256(source.encode()).hexdigest()
    return result


def generate():
    days = {'days:' + cohort_defs.days_bin(n) for n in (1, 15, 36, 90)}
    nba = {'side:大', 'side:細'} | {'band:模型 ' + sports._band(n) for n in (0.2, 0.5, 0.7, 0.9)}
    nba |= {'gap:' + sports._gap_band_open(n) for n in (-0.1, 0, 0.07, 0.2)}
    tennis = {'tier:' + x for x in ('ITF', 'UTR', 'CHALLENGER', 'TOUR', 'UNKNOWN')}
    tennis |= {'fav:市場熱門（≥50%）', 'fav:市場冷門（<50%）', 'featured:精選'}
    tennis |= {'gap:' + sports._gap_band(n) for n in (-0.1, 0, 0.07, 0.2)}
    tennis |= {'dq:資料質素 ' + x for x in ('<50', '50–69', '≥70')}
    # Parse the declarative constant without importing the pricing runtime.
    props_tree = ast.parse(SOURCES['tennis_props'][0].read_text(encoding='utf-8'))
    priced = next(ast.literal_eval(n.value) for n in props_tree.body
                  if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'PRICED_FAMILIES' for t in n.targets))
    tennis |= {'family:' + sports.FAMILY_ZH.get(fam, fam) for fam in priced if fam != 'player_first_set_match'}
    return {'version': 1, 'source_sha256': source_hashes(),
            'atoms': {'au': sorted(days | set(au_learning_atoms.ATOMS) | {'venue:同場未上過名', 'prep:休後第三仗', 'trip:大幅縮程'}), 'hkjc': sorted(days | {'draw:1檔'}), 'nba': sorted(nba), 'tennis': sorted(tennis)},
            'excluded_prefixes': {'au': {'tag': 'label and key are open input strings', 'prep': 'label is an open input string'},
                'hkjc': {'tag': 'label and key are open input strings', 'prep': 'label is an open input string'},
                'nba': {'market': 'unknown market is emitted unchanged'},
                'tennis': {'family_other': 'families outside PRICED_FAMILIES are excluded', 'player_first_set_match_': 'combination keys are not normalized consistently by post-review'}}}


def render():
    return json.dumps(generate(), ensure_ascii=False, sort_keys=True, indent=2) + '\n'


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        if OUTPUT.read_text(encoding='utf-8') != render():
            sys.exit('❌ 假設目錄過期：來源檔改過但未重新生成。\n'
                     '   睇清楚個改動有冇影響分組，再行：python3 .agents/skills/shared_wong_choi/generate_learning_cohort_atoms.py')
        print('✅ 假設目錄同來源檔一致')
    elif sys.argv[1:]:
        sys.exit('用法：generate_learning_cohort_atoms.py [--check]')
    else:
        OUTPUT.write_text(render(), encoding='utf-8')
