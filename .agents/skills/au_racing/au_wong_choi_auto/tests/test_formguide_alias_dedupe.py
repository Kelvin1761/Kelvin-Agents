"""Venue aliases must not consume multiple recent-form or trial slots."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts'))
from au_racing_engine import data_prep
import inject_fact_anchors as facts


def row(venue, race, date, distance, prize, finish, cls='BM64'):
    return (f'{venue} R{race} {date} {distance}m cond:Good ${prize} '
            f'Jockey (1) 55kg margin:2.0L starters:10 finish:{finish}/10 RaceClass:[{cls}]\n')


def test_aliases_are_removed_before_recent_form_and_last10_indexing():
    a = row('Cranbourne', 1, '2026-10-01', 1200, 40000, 7)
    alias = row('Southside Cranbourne', 1, '2026-10-01', 1200, 40000, 7)
    b = row('Pakenham', 2, '2026-09-01', 1400, 50000, 2)
    section = '[1] Horse (1)\n' + a + alias + b
    entries = data_prep._parse_formguide_entries(section, 'Horse')
    assert len(entries) == 2
    assert data_prep._form_quality_digest(entries, meeting_date='2026-11-01') == data_prep._form_quality_digest(
        data_prep._parse_formguide_entries('[1] Horse (1)\n' + a + b, 'Horse'), meeting_date='2026-11-01')
    dossier = facts.parse_formguide_for_horse(section, 1, 'Horse', [7, 2], as_of='2026-11-01')
    assert [e['finish_pos'] for e in dossier] == [7, 2]


def test_distinct_events_are_retained_in_both_parsers():
    section = '[1] Horse (1)\n' + ''.join([
        row('Cranbourne', 1, '2026-10-01', 1200, 40000, 7),
        row('Southside Cranbourne', 2, '2026-10-01', 1200, 40000, 7),
        row('Southside Cranbourne', 1, '2026-10-01', 1400, 40000, 7),
        row('Southside Cranbourne', 1, '2026-10-01', 1200, 0, 4, 'Barrier Trial'),
        row('Pakenham', 1, '2026-10-01', 1200, 40000, 7),
        row('Southside Cranbourne', 1, '2026-09-01', 1200, 40000, 7),
    ])
    assert len(data_prep._parse_formguide_entries(section, 'Horse')) == 6
    assert len(facts.parse_formguide_for_horse(section, 1, 'Horse', [7]*5, as_of='2026-11-01')) == 6


def test_duplicate_trial_is_removed():
    section = '[1] Horse (1)\n' + row('Cranbourne', 1, '2026-10-01', 800, 0, 4, 'Barrier Trial') + row('Southside Cranbourne', 1, '2026-10-01', 800, 0, 4, 'Barrier Trial')
    assert len(data_prep._parse_formguide_entries(section, 'Horse')) == 1
    assert len(facts.parse_formguide_for_horse(section, 1, 'Horse', [], as_of='2026-11-01')) == 1


def test_repeated_aliases_match_main_facts_semantics():
    for venues, expected in [
        (['Cranbourne', 'Southside Cranbourne', 'Cranbourne'], 1),
        (['Southside Cranbourne', 'Cranbourne', 'Southside Cranbourne', 'Cranbourne'], 1),
        (['Cranbourne', 'Cranbourne', 'Southside Cranbourne', 'Cranbourne'], 2),
    ]:
        section = '[1] Horse (1)\n' + ''.join(
            row(v, 1, '2026-10-01', 1200, 40000, 7) for v in venues)
        assert len(data_prep._parse_formguide_entries(section, 'Horse')) == expected
        assert len(facts.parse_formguide_for_horse(section, 1, 'Horse', [], as_of='2026-11-01')) == expected


def test_refresh_paths_use_deduplicated_rows(tmp_path, monkeypatch):
    a = row('Cranbourne', 1, '2026-10-01', 1200, 40000, 7)
    b = row('Pakenham', 2, '2026-09-01', 1400, 50000, 2)
    trial = row('Cranbourne', 3, '2026-10-05', 800, 0, 4, 'Barrier Trial')
    guide = tmp_path / 'Formguide.md'
    guide.write_text('[1] Horse (1)\n' + a + a.replace('Cranbourne', 'Southside Cranbourne') + b + trial + trial.replace('Cranbourne', 'Southside Cranbourne'))
    monkeypatch.setattr(data_prep, '_formguide_path_for_facts', lambda *_: guide)
    logic = {'race_analysis': {'race_number': 1}, 'horses': {'1': {}}}
    facts_path = tmp_path / '2026-11-01 Meeting' / 'Facts.md'
    data_prep.refresh_form_quality(logic, facts_path, meeting_date='2026-11-01')
    data_prep.refresh_trial_runs(logic, facts_path)
    horse = logic['horses']['1']['_data']
    assert horse['form_quality_run_count'] == 2
    assert len(horse['fg_trials']) == 1
