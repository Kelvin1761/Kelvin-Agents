"""Current preparation excludes trials preceding the latest formal start."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from au_racing_engine.engine_core import RacingEngine, trial_speed_raw


def test_nowra_old_trial_excluded_from_speed_and_preparation():
    data = {'fg_last_formal_date': '2026-11-28',
            'fg_trials': [{'date': '2026-10-13', 'finish_pos': 1, 'starters': 8},
                          {'date': '2026-09-29', 'finish_pos': 2, 'starters': 8}],
            'pf_metrics': {'pf_runs': [{'run_kind': 'trial', 'run_date': '2026-10-13', 'l600_delta': 0.6}]}}
    horse = {'career_race_starts': 3, '_data': data}
    assert trial_speed_raw(horse, "2026-12-14") is None
    assert RacingEngine(horse, {"date": "2026-12-14"})._formguide_trial_counts() == (0, 0)


def test_nowra_current_trials_and_debut_trials_are_retained():
    data = {'fg_last_formal_date': '2026-08-17',
            'fg_trials': [{'date': '2026-11-24', 'finish_pos': 5, 'starters': 9},
                          {'date': '2026-11-16', 'finish_pos': 4, 'starters': 10},
                          {'date': '2026-07-17', 'finish_pos': 1, 'starters': 10}],
            'pf_metrics': {'pf_runs': [{'run_kind': 'trial', 'run_date': '2026-11-24', 'l600_delta': -0.28},
                                        {'run_kind': 'trial', 'run_date': '2026-07-17', 'l600_delta': -0.68}]}}
    horse = {'career_race_starts': 2, '_data': data}
    assert trial_speed_raw(horse, "2026-12-14") == -0.28
    assert RacingEngine(horse, {"date": "2026-12-14"})._formguide_trial_counts() == (2, 1)
    data['fg_last_formal_date'] = ''
    horse['career_race_starts'] = 0
    assert RacingEngine(horse, {"date": "2026-12-14"})._formguide_trial_counts() == (3, 2)


def test_undated_and_same_day_trials_cannot_prove_preparation():
    data = {'fg_last_formal_date': '2026-11-28', 'fg_trials': [
        {'date': '2026-11-28', 'finish_pos': 1, 'starters': 5},
        {'finish_pos': 1, 'starters': 5}]}
    assert RacingEngine({'_data': data}, {})._formguide_trial_counts() == (0, 0)


def test_present_l600_but_small_field_is_fallback_not_missing():
    engine = RacingEngine({'_data': {}}, {})
    assert engine._feature_evidence_state('trial_speed_score', 'trial_pf_insufficient_field') == 'fallback'


def test_facts_cutoff_fallback_and_invalid_dates():
    facts = '''| 1 | 試閘 | 2026-10-01 | A | 1000 | Good | 1 | 1 | - | - |
| 2 | HC60 | 2026-11-01 | A | 1000 | Good | 1 | 3 | - | - |
| 3 | 試閘 | 2026-11-15 | A | 1000 | Good | 1 | 2 | - | - |
| 4 | 試閘 | 2026-02-30 | A | 1000 | Good | 1 | 1 | - | - |
| 5 | 試閘 | 2026-12-14 | A | 1000 | Good | 1 | 1 | - | - |'''
    engine = RacingEngine({'career_race_starts': 2, '_data': {}}, {'date': '2026-12-14'}, facts)
    assert engine._formguide_trial_counts() == (1, 1)
    assert '今輪 1 次試閘' in engine._trial_summary_text()
    engine._jockey_horse_fit_score()
    engine._preparation_score()
    assert engine.preparation_detail['trial_count'] == 1


def test_unverified_cutoff_and_full_engine():
    data = {'fg_trials': [{'date': '2026-11-01', 'finish_pos': 1, 'starters': 8},
                          {'date': '2026-11-02', 'finish_pos': 2, 'starters': 8}]}
    eng = RacingEngine({'horse_name': 'Test', 'career_race_starts': 2, '_data': data}, {'date': '2026-12-14'})
    result = eng.analyze_horse()
    assert result['preparation_detail']['trial_count'] == 2
    assert result['preparation_detail']['trial_cutoff_unverified'] is True
    assert 'trial_cutoff_unverified' in eng.provenance['preparation_score']
