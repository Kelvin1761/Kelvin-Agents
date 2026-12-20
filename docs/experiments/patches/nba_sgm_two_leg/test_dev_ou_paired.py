from collections import Counter
from datetime import date
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_ou_paired as lab
import dev_ou_decomposition as dec


def fixture():
    cfg = lab.model.config()
    version = lab.model.legacy_probability_model_id()
    p = round(lab.model.ms_prob('AST', 1.85, .35, cfg), 4)
    leg = dict(player='P', team='BOS', side='over', market='ast', line=6, price=1.85,
               p_market=round(1/1.85,4), p_s=.35, p_s2=.5, p_final=p,
               availability='ok', probability_model_id=version)
    side = dict(legs=[leg], away='BOS', home='NYK')
    odds = dict(player_props_two_way={'assists': {'P': {'5.5': {'over':1.4, 'under':2.4}}}})
    return cfg, leg, side, odds


def test_asymmetric_under_quote_and_both_recomputed_versions():
    cfg, leg, side, odds = fixture()
    entries = lab.dev.predictions(side, odds)
    row, = lab.pairer(cfg)(date(2026,11,12), side, odds, entries, Counter())
    assert row['market'] == round((1/2.4)/(1/1.4+1/2.4), 4)
    assert row['market'] != .5
    assert row['comparison']['ms'] == round(1-round(lab.model.ms_prob('AST',1.85,.35,cfg), 4),4)
    assert row['comparison']['ms2'] == round(1-round(lab.model.ms2_prob('AST',1.85,.5,cfg),4),4)
    with pytest.raises(ValueError):
        lab.pairer(cfg)(date(2026,12,1), side, odds, entries, Counter())


def test_missing_candidate_cancels_game_selection_but_keeps_paired_line():
    cfg, leg, side, odds = fixture()
    other = dict(leg, player='Q', p_s2=None)
    side['legs'].append(other)
    odds['player_props_two_way']['assists']['Q'] = {'5.5': {'over':1.4, 'under':2.4}}
    entries = lab.dev.predictions(side, odds)
    counts = Counter()
    row, = lab.pairer(cfg)(date(2026,11,12), side, odds, entries, counts)
    assert counts['unpaired_lines'] == 1 and counts['selection_incomplete_games'] == 1
    assert row['comparison']['selected_ms'] is None and row['comparison']['selected_ms2'] is None


def test_summary_uses_selected_side_for_hits_and_game_weights():
    day=date(2026,11,12)
    def row(y, ms, ms2, pick):
        return dict(y=y, ms=ms, ms2=ms2, market=.5, selected_ms=pick, selected_ms2=None)
    cohort=[dict(day=day, rows=[row(1,.8,.7,'under'),row(0,.8,.7,None)]),
            dict(day=day, rows=[row(0,.8,.7,'over')])]
    out=lab.evaluate(cohort,{2026:[day]}, {},trials=10)
    assert out['groups']['all']['brier']['model'] == pytest.approx((.34+.64)/2)
    assert out['groups']['selected_ms']['hits'] == 2
    assert out['groups']['selected_ms']['under'] == 1
    assert all(v is None for v in out['simultaneous_95_bonferroni'].values())
