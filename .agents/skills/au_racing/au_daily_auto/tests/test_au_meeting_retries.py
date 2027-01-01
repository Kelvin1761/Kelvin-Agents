"""Local fixtures for review, extraction and refresh retries."""
import csv
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S

DAY = date(2026, 12, 21)


def runlog(tmp, mode):
    return S.RunLog(mode, DAY, tmp / 'run.json', notify=False)


def test_unmarked_corpus_meeting_keeps_existing_archive_protection(tmp_path, monkeypatch):
    import au_results_ingest as ingest
    folder = tmp_path / S.meeting_key(str(DAY), 'Kyneton', 2)
    folder.mkdir()
    for race in (1, 2):
        (folder / f'12-21 Race {race} Racecard.md').touch()
    (folder / 'Race_1_Auto_Analysis.md').touch()
    (folder / 'Race_Results_Reflector.md').write_text(
        f'# Kyneton Race Results — {DAY}\n## Race 1\n'
        '1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #4 D\n')
    path = tmp_path / 'AU_Historical_Raw_Race_Results.csv'
    monkeypatch.setattr(sys, 'argv', ['ingest', '--apply', '--archive-root', str(tmp_path),
                                      '--results-csv', str(path)])
    assert ingest.main() == 0
    with path.open() as fh:
        assert [r['Race'] for r in csv.DictReader(fh)] == ['1'] * 4
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'ARCHIVE_ROOT', tmp_path / 'Archive')
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: [])
    review = Mock()
    monkeypatch.setattr(S, 'review_one_meeting', review)
    log = runlog(tmp_path, 'morning')
    assert not S.step_review_archive(log, DAY)
    assert log.data['meetings_processed'][-1]['status'] == 'archive_blocked_corpus'
    review.assert_not_called()


def test_review_defers_both_ingest_sources_until_archive(tmp_path, monkeypatch):
    import au_results_ingest as ingest
    folder = tmp_path / S.meeting_key(str(DAY), 'Mt Isa', 2)
    folder.mkdir()
    for race in (1, 2):
        (folder / f'12-21 Race {race} Racecard.md').touch()
    (folder / 'Race_1_Auto_Analysis.md').touch()
    md = folder / 'Race_Results_Reflector.md'
    md.write_text(f'# Mt Isa Race Results — {DAY}\n## Race 1\n'
                  '1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #4 D\n')
    sb = tmp_path / 'sb.csv'
    sb.write_text('Date,Track,Race,Horse,Pos\n'
                  f'{DAY}T12:00:00,Mount Isa,1,E,5\n{DAY},Other,1,F,1\n')
    path = tmp_path / 'AU_Historical_Raw_Race_Results.csv'
    path.write_text(','.join(ingest.FIELDNAMES) + '\n')
    monkeypatch.setattr(sys, 'argv', ['ingest', '--apply', '--archive-root', str(tmp_path),
                                      '--results-csv', str(path), '--sb-csv', str(sb)])
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'ARCHIVE_ROOT', tmp_path / 'Archive')
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: [])
    monkeypatch.setattr(S, 'mapping_key_for', lambda _: folder.name)
    monkeypatch.setattr(S, 'build_results_file', lambda *_: {'ok': True, 'races_with_results': [1]})
    monkeypatch.setattr(S, 'refresh_result_pages', lambda *_: {'refreshed': 1, 'failed': 1})
    log = runlog(tmp_path, 'evening')
    assert S.step_review_archive(log, DAY) == []
    assert log.data['meetings_processed'][-1]['status'] == 'partial_results'
    for _ in range(2):
        assert ingest.main() == 0
        with path.open() as fh:
            assert [r['Track'] for r in csv.DictReader(fh)] == ['Other']
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: [
        {'key': f'{DAY}|Mt Isa', 'venue': 'Mt Isa', 'date': str(DAY)}])
    with md.open('a') as fh:
        fh.write('## Race 2\n1st: #1 G\n2nd: #2 H\n3rd: #3 I\n4th: #4 J\n')
    (folder / f'{folder.name}_Reflector_Report.md').touch()
    assert S.step_review_archive(log, DAY) == [folder.name]
    for root in (tmp_path / 'Archive', tmp_path):
        sys.argv[sys.argv.index('--archive-root') + 1] = str(root)
        assert ingest.main() == 0
        with path.open() as fh:
            assert sorted(r['Horse'] for r in csv.DictReader(fh)) == list('ABCDEFGHIJ')


@pytest.mark.parametrize('venue,surface', [('Gold Coast', 'Poly'), ('Sunshine Coast', 'Poly'),
                                          ('Ballarat', 'Synthetic'), ('Pakenham', 'Synthetic')])
def test_mapping_and_index_keep_surfaces_apart(monkeypatch, venue, surface):
    slug = venue.lower().replace(' ', '_')
    base = S.meeting_key(str(DAY), venue, 8)
    other = Path(S.meeting_key(str(DAY), f'{venue} {surface}', 6))
    mapping = {base: {'date': str(DAY), 'slug': slug}}
    monkeypatch.setattr(S, 'load_mapping', lambda: mapping)
    assert S.mapping_key_for(other) is None
    assert S.index_slug_for({slug: {}}, other.name) is None
    assert S.mapping_key_for(Path(S.meeting_key(str(DAY), venue, 7))) == base
    assert S.mapping_key_for(Path(base.replace(str(DAY), '2026-12-22'))) is None
    mapping[other.name] = {'date': str(DAY), 'slug': slug + '_' + surface.lower()}
    assert S.mapping_key_for(other) == other.name


def test_morning_completion_refreshes_cached_pages(tmp_path, monkeypatch):
    import sb_browser_fetch
    folder = tmp_path / S.meeting_key(str(DAY), 'Fixture', 1)
    folder.mkdir()
    (folder / '12-21 Race 1 Racecard.md').touch()
    cached = tmp_path / 'page'
    cached.write_text('overnight')
    monkeypatch.setattr(sb_browser_fetch, 'cache_path', lambda _: cached)
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *_: folder)
    monkeypatch.setattr(S, 'repair_postponed_mapping', lambda *_: {})
    fetch = Mock(return_value='morning')
    monkeypatch.setattr(S, 'fetch_page', fetch)
    monkeypatch.setattr(S, 'warm_people_pages', Mock(side_effect=S.TemporaryFailure('fixture stop')))
    plan = {'venue': 'Fixture', 'meetingId': '1', 'races': ['2'], 'slug': 'fixture', 'going': ''}
    log = runlog(tmp_path, 'morning')
    with pytest.raises(S.TemporaryFailure, match='fixture stop'):
        S.analyse_one_meeting(log, str(DAY), plan)
    assert fetch.call_count == 1 and fetch.call_args.kwargs['force']
    log.site_refusing = True
    local_score = Mock(side_effect=AssertionError('stale racecard used for morning scoring'))
    monkeypatch.setattr(S, 'ensure_mapping', local_score)
    with pytest.raises(S.TemporaryFailure):
        S.analyse_one_meeting(log, str(DAY), plan)
    local_score.assert_not_called()


def test_odds_history_preserves_source_day_across_midnight(tmp_path, monkeypatch):
    fg = tmp_path / '12-21 Race 1 Formguide.md'
    fg.write_text('[1] Test (1)\nWinOdds: 3.0   PlcOdds: 1.5\n')
    before_midnight = datetime(2026, 12, 20, 23, 59, 59).timestamp()
    os.utime(fg, (before_midnight, before_midnight))
    (tmp_path / '12-21 Race 1 Racecard.md').write_text('1. Test (1)\n')
    monkeypatch.setattr(S, 'odds_unobtainable', lambda *_: False)
    for _ in range(2):
        S.record_odds_snapshot(tmp_path, 'analysis')
    assert S.missing_race_day_odds(tmp_path, str(DAY)) == [1]
    assert S.missing_race_day_odds(tmp_path, '2026-12-20') == []
    assert len(json.loads((tmp_path / S.ODDS_HISTORY).read_text())['1']) == 1


def test_evening_cooldown_only_reuses_successful_current_pages(tmp_path, monkeypatch):
    import sb_browser_fetch
    def cache(url):
        return tmp_path / url.rstrip('/').split('/')[-1]
    calls = []
    def fetch(log, url, *, force, where):
        assert force
        path = cache(url)
        calls.append(path.name)
        if calls == ['1', '2']:
            return None
        path.write_text('fresh')
        return 'fresh'
    monkeypatch.setattr(sb_browser_fetch, 'cache_path', cache)
    monkeypatch.setattr(S, 'fetch_page', fetch)
    pages = ['1', '2']
    log = runlog(tmp_path, 'evening')
    assert S.warm_race_pages(log, 'm', pages, 'x') == ['1']
    assert S.warm_race_pages(log, 'm', pages, 'x') == pages
    assert calls == ['1', '2', '2']
    old = (tmp_path / '1').stat()
    replacement = tmp_path / 'replacement'
    replacement.write_text('other')
    os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
    replacement.replace(tmp_path / '1')
    assert S.warm_race_pages(log, 'm', pages, 'x') == pages
    assert calls == ['1', '2', '2', '1']
    (tmp_path / '1').unlink()
    assert S.warm_race_pages(log, 'm', pages, 'x') == pages
    assert calls[-1] == '1'
    assert S.warm_race_pages(runlog(tmp_path, 'evening'), 'm', pages, 'x') == pages
    assert calls[-2:] == pages


@pytest.fixture
def refresh(tmp_path, monkeypatch):
    folder = tmp_path / S.meeting_key(str(DAY), 'Fixture', 2)
    folder.mkdir()
    state = {'going': 'Good 4', 'field': ['1'], 'jockeys': {'1': 'A'}, 'barriers': {'1': '1'}}
    stored = {1: dict(state), 2: dict(state)}
    monkeypatch.setattr(S, 'stored_race_state', lambda _: stored)
    for name in ('market_drift', 'record_betfair_prices', 'mapping_key_for', 'step_model_blend',
                 '_merge_meeting_scoring_csv', 'confirm_unchanged_going'):
        monkeypatch.setattr(S, name, Mock())
    monkeypatch.setattr(S, 'record_odds_from_cache', lambda *_: 2)
    monkeypatch.setattr(S, '_race_start_status', lambda *_: 'future')
    log = runlog(tmp_path, 'morning')
    return folder, stored, log


@pytest.mark.parametrize('missing_status,exclude', [('future', True), ('unknown', True),
                                                    ('started', False), ('abandoned', False)])
@pytest.mark.parametrize('changed', [False, True])
def test_missing_refresh_status_at_seal_input(refresh, monkeypatch, missing_status, exclude, changed):
    folder, stored, log = refresh
    monkeypatch.setattr(S, 'live_race_state', lambda *_: ({1: stored[1]}, ''))
    monkeypatch.setattr(S, '_race_start_status', lambda *args: missing_status)
    monkeypatch.setattr(S, 'lpos_races_needing_rescore', lambda _: [1] if changed else [])
    monkeypatch.setattr(S, '_rescore_races_isolated', lambda *_a, **_kw: {
        'updated': [1], 'failed': [], 'skipped_started': [], 'crossed_start': [], 'unknown': []})
    assert S.refresh_one_meeting(log, folder, {}) is changed
    assert (folder.name in S._failed_meeting_names(log)) is exclude
    monkeypatch.setattr(S, 'live_race_state', lambda *_: (stored, ''))
    S.refresh_one_meeting(log, folder, {})
    assert folder.name not in S._failed_meeting_names(log)


def test_partial_rescore_retries_remaining_race(refresh, monkeypatch):
    folder, stored, log = refresh
    board = [{'key': folder.name, 'venue': 'Fixture', 'date': str(DAY)}]
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: board)
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *_: folder)
    monkeypatch.setattr(S, 'api_next_events', lambda _: [])
    monkeypatch.setattr(S, 'live_race_state', lambda *_: (stored, ''))
    work = {1, 2}
    calls = []
    monkeypatch.setattr(S, 'lpos_races_needing_rescore', lambda _: sorted(work))
    def rescore(log, folder, races, *args, **kwargs):
        calls.append(races)
        ok = races[:1]
        work.difference_update(ok)
        return {'updated': ok, 'failed': races[1:], 'unknown': [], 'crossed_start': [], 'skipped_started': []}
    monkeypatch.setattr(S, '_rescore_races_isolated', rescore)
    monkeypatch.setattr(S, 'step_prediction_evidence', Mock())
    assert S.step_refresh_active(log, DAY, rounds=2, round_gap=0) == [folder]
    assert calls == [[1, 2], [2]]
    assert not S._failed_meeting_names(log)
    assert log.data['per_race_refreshed'][folder.name] == [1, 2]


def test_mapping_identity_conflict_and_ambiguity(monkeypatch):
    name = S.meeting_key(str(DAY), 'Pakenham Synthetic', 6)
    meta = {'date': str(DAY), 'slug': 'pakenham_synthetic'}
    mapping = {name: {**meta, 'slug': 'pakenham'}}
    monkeypatch.setattr(S, 'load_mapping', lambda: mapping)
    assert S.mapping_key_for(Path(name)) is None
    mapping[name] = {**meta, 'date': '2026-12-20'}
    assert S.mapping_key_for(Path(name)) is None
    mapping.clear()
    for count in (7, 8):
        mapping[S.meeting_key(str(DAY), 'Pakenham Synthetic', count)] = meta
    assert S.mapping_key_for(Path(name)) is None
    assert S.index_slug_for({'newcastle_east': {}, 'newcastle_west': {}},
                            S.meeting_key(str(DAY), 'Newcastle', 8)) is None
    assert S.index_slug_for({'beaumont': {}, 'newcastle': {}},
                            S.meeting_key(str(DAY), 'Newcastle', 8)) == 'newcastle'
    mapping.clear()
    alias = S.meeting_key(str(DAY), 'Murray Bridge', 8)
    mapping[alias] = {**meta, 'slug': 'murray_bdge'}
    assert S.mapping_key_for(Path(alias)) == alias
    assert S.mapping_key_for(Path(S.meeting_key(str(DAY), "Murray Bridge", 7))) == alias


def test_retry_seals_only_races_updated_this_round(refresh, monkeypatch):
    folder, stored, log = refresh
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: [
        {'key': folder.name, 'venue': 'Fixture', 'date': str(DAY)}])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *_: folder)
    monkeypatch.setattr(S, 'api_next_events', lambda _: [])
    attempts = iter([([1], [2]), ([2], [])])
    def refresh_once(log, folder, api):
        added, failed = next(attempts)
        log.data.setdefault('per_race_refreshed', {}).setdefault(folder.name, []).extend(added)
        log.meeting(folder.name, 'rescored', races=added)
        if failed:
            log.meeting(folder.name, 'refresh_deferred', failed_races=failed)
        return True
    monkeypatch.setattr(S, 'refresh_one_meeting', refresh_once)
    seals = []
    def seal(log, folders, *, early, only_races=None):
        assert early and folders == [folder]
        seals.extend(only_races or log.data['per_race_refreshed'][folder.name])
        return True
    monkeypatch.setattr(S, 'step_prediction_evidence', seal)
    S.step_refresh_active(log, DAY, rounds=2, round_gap=0)
    assert seals == [1, 2]


@pytest.mark.parametrize("source", ["html", "sidecar"])
def test_reextract_keeps_original_quote_timestamp(tmp_path, monkeypatch, source):
    import claw_sportsbet_form as claw
    import sb_people_stats
    from datetime import timezone
    page = tmp_path / 'race.html'
    page.write_text('test')
    stamp = datetime(2026, 12, 20, 23, 59, 59).astimezone()
    os.utime(page, (stamp.timestamp(), stamp.timestamp()))
    odds = {1: {'Sportsbet-FixedWin': 3., 'Sportsbet-FixedPlace': 1.5}}
    meta = {'distance': 1200, 'odds': odds if source == 'html' else {}}
    if source == 'sidecar':
        side = page.with_suffix('.odds.json')
        side.write_text(json.dumps({'odds': odds, 'captured_at': stamp.astimezone(timezone.utc).isoformat()}))
    claw._attach_cached_markets(meta, page)
    folder = tmp_path / S.meeting_key(str(DAY), 'Fixture', 1)
    monkeypatch.setattr(sb_people_stats, 'load_cache', lambda: {})
    parsed = {'meta': meta, 'overview': {1: {'name': 'Test'}}}
    claw.write_meeting([(1, parsed, [])], folder, str(DAY), 'Fixture', verbose=False,
                       pit_mode='live', record_first_seen=False)
    S.record_odds_snapshot(folder, 'analysis')
    when, prices = S.earliest_odds(folder, 1)
    assert datetime.fromisoformat(when.split('|')[0]).timestamp() == stamp.timestamp()
    assert prices == {'1': ['3.0', '1.5']}
    snap, = json.loads((folder / 'Odds.json').read_text())['snapshots']
    assert datetime.fromisoformat(snap['captured_at']).timestamp() == stamp.timestamp()

@pytest.mark.parametrize("going_gap", [False, True])
def test_partial_going_rescore_survives_mixed_stored_going(refresh, monkeypatch, going_gap):
    folder, stored, log = refresh
    monkeypatch.setattr(S, 'confirm_unchanged_going', lambda *_: [])
    stored[3] = dict(stored[1])
    live = {r: {**state, "going": ""} for r, state in stored.items()}
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: [
        {'key': folder.name, 'venue': 'Fixture', 'date': str(DAY)}])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *_: folder)
    monkeypatch.setattr(S, 'api_next_events', lambda _: [])
    conditions = iter(['Soft 6', '', 'Soft 6', 'Soft 6'] if going_gap else ['Soft 6'] * 3)
    monkeypatch.setattr(S, 'official_going_for', lambda *_: next(conditions))
    monkeypatch.setattr(S, 'live_race_state', lambda *_: (live, ''))
    monkeypatch.setattr(S, 'lpos_races_needing_rescore', lambda _: [])
    monkeypatch.setattr(S, 'step_prediction_evidence', Mock())
    monkeypatch.setattr(S, 'record_odds_from_cache', lambda *_: 3)
    calls = []
    def rescore(log, folder, races, going, **kwargs):
        calls.append(races)
        stored[races[0]]['going'] = going
        return {'updated': races[:1], 'failed': races[1:], 'unknown': [],
                'skipped_started': [], 'crossed_start': []}
    monkeypatch.setattr(S, '_rescore_races_isolated', rescore)
    assert S.step_refresh_active(log, DAY, rounds=4 if going_gap else 3, round_gap=0) == [folder]
    assert calls == [[1, 2, 3], [2, 3], [3]]
    assert not S._failed_meeting_names(log)


def test_backfill_dates_existing_html_prices_and_skips_completed_folder(tmp_path, monkeypatch):
    import sb_backfill_archive as archive
    import sb_horse_index
    import sb_people_stats
    import claw_sportsbet_form as claw
    cache = tmp_path / "archive.html"
    cache.write_text("cached")
    epoch = datetime(2026, 12, 20, 22, 30).timestamp()
    os.utime(cache, (epoch, epoch))
    fetch = Mock()
    fetch._cache_path.return_value = cache
    fetch.get.return_value = cache.read_text()
    monkeypatch.setattr(archive, 'SportsbetFormFetcher', lambda **_: fetch)
    parsed = {'meta': {'race_number': 1, 'odds': {1: {'Sportsbet-FixedWin': 3.0}}},
              'overview': {1: {'name': 'Horse'}}}
    monkeypatch.setattr(archive, 'parse_race', lambda _: parsed)
    monkeypatch.setattr(archive, 'parse_runner_blocks', lambda _: [])
    monkeypatch.setattr(sb_horse_index, 'update', lambda _: {'index_size': 0})
    monkeypatch.setattr(sb_people_stats, 'load_cache', lambda: {})
    monkeypatch.setattr(archive, 'write_meeting', lambda *a, **kw:
                        claw.write_meeting(*a, **kw, pit_mode='live', record_first_seen=False))
    name = S.meeting_key(str(DAY), 'Fixture', 1)
    mapping = [(name, str(DAY), 'Fixture', 'm', ['r'])]
    assert archive.backfill(mapping, tmp_path, cache_only=True) == 1
    odds = tmp_path / name / 'Odds.json'
    content = odds.read_bytes()
    assert datetime.fromisoformat(json.loads(content)['snapshots'][0]['captured_at']).timestamp() == epoch
    assert archive.backfill(mapping, tmp_path, cache_only=True) == 0 and odds.read_bytes() == content


def test_bad_sidecar_time_does_not_abort_extraction(tmp_path):
    import claw_sportsbet_form as claw
    page = tmp_path / "page.html"
    page.write_text("racecard")
    page.with_suffix(".odds.json").write_text(json.dumps({
        "captured_at": "broken", "odds": {"1": {"Sportsbet-FixedWin": 2.5}},
        "scratched": [2], "runners": [1]}))
    meta = {"race_number": 1}
    claw._attach_cached_markets(meta, page)
    assert meta["race_number"] == 1 and meta["sb_status"]["scratched"] == [2]
    assert not meta.get("odds") and not meta.get("paper_source")


def test_cross_midnight_rebuild_keeps_odds_batches_in_source_order(tmp_path, monkeypatch):
    import claw_sportsbet_form as claw
    import sb_people_stats
    from zoneinfo import ZoneInfo
    midnight = datetime(2026, 12, 21, tzinfo=ZoneInfo("Australia/Sydney")).timestamp()
    entries = []
    for race, timestamp in [(1, midnight), (2, midnight - 1)]:
        meta = {'race_number': race, 'quote_epoch': timestamp,
                'odds': {1: {'Sportsbet-FixedWin': 3.0}}}
        entries.append((race, {'meta': meta, 'overview': {1: {'name': 'Horse'}}}, []))
    monkeypatch.setattr(sb_people_stats, 'load_cache', lambda: {})
    claw.write_meeting(entries, tmp_path, str(DAY), 'Fixture', verbose=False, pit_mode='live', record_first_seen=False)
    assert [(datetime.fromisoformat(s['captured_at']).timestamp(), list(s['races']))
            for s in json.loads((tmp_path / 'Odds.json').read_text())['snapshots']] == [
                (midnight - 1, ['2']), (midnight, ['1'])]


def test_api_quote_clock_retains_existing_iso_input_contract(tmp_path):
    from claw_sportsbet_form import cached_quote_epoch
    local = datetime(2026, 12, 20, 23, 59, 59)
    assert cached_quote_epoch(tmp_path, {"captured_at": local.isoformat()}) == local.timestamp()
    with pytest.raises(ValueError):
        cached_quote_epoch(tmp_path, {"captured_at": 123})
