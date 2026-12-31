"""Unit tests for the Sackmann/TML history ingestion helpers (pure functions)."""


def test_normalise_level_maps_low_tier_codes():
    from tennis_wc.sources.ingest_sackmann import _normalise_level

    assert _normalise_level("ATP", "C") == "CHALLENGER"
    assert _normalise_level("ATP", "250") == "ATP_250"
    assert _normalise_level("WTA", "500") == "WTA_500"
    assert _normalise_level("ATP", "G") == "GRAND_SLAM"
    assert _normalise_level("ATP", "M") == "ATP_1000"
    assert _normalise_level("WTA", "M") == "WTA_1000"
    assert _normalise_level("ATP", "A") == "UNKNOWN"


def test_numeric_parsers_tolerate_dirty_tml_cells():
    from tennis_wc.sources.ingest_sackmann import _float_or_none, _int_or_none

    # TML season files contain malformed stat cells (e.g. "2s") — these must
    # read as missing, not abort the whole file.
    assert _float_or_none("2s") is None
    assert _int_or_none("2s") is None
    assert _float_or_none("12") == 12.0
    assert _int_or_none("12.0") == 12
    assert _float_or_none("") is None
    assert _int_or_none(None) is None


def test_low_tier_history_skips_rows_with_missing_provider_identity():
    from tennis_wc.sources.ingest_sackmann import _has_valid_player_identities, _ingest_rows

    invalid_row = {
        "winner_id": "",
        "winner_name": "Jordan Lee",
        "loser_id": "12345",
        "loser_name": "Valid Player",
    }
    assert not _has_valid_player_identities(invalid_row)
    assert _ingest_rows("ATP", [invalid_row], raw_id=1) == {
        "matches": 0,
        "player_rows": 0,
        "ranking_rows": 0,
        "skipped_duplicates": 0,
        "skipped_invalid_identities": 1,
        "held_identity_conflicts": 0,
        "held": [],
    }
    assert _has_valid_player_identities(
        {
            "winner_id": "67890",
            "winner_name": "Jordan Lee",
            "loser_id": "12345",
            "loser_name": "Valid Player",
        }
    )


def test_elo_builder_consumes_both_history_providers():
    from tennis_wc.sources.ingest_sackmann import HISTORY_PROVIDERS

    assert "jeff_sackmann" in HISTORY_PROVIDERS
    assert "tennismylife_history" in HISTORY_PROVIDERS


def test_one_identity_conflict_holds_that_match_and_keeps_the_rest(monkeypatch):
    """2026-10-28..11-26: TML KE64 'Toby Samuel' -> 'Stefan Kozlov' aborted the whole season file
    on every run, so no Challenger / ATP history arrived for a month. Hold the row, keep the rest."""
    from tennis_wc.sources import ingest_sackmann as s
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict

    rows = [{"winner_id": str(w), "winner_name": f"P{w}", "loser_id": str(w + 100), "loser_name": f"Q{w}",
             "tourney_id": "2026-9999", "tourney_date": "20261116", "tourney_name": "X"} for w in (1, 2, 3)]
    inserted = []

    def fake_player(provider, pid, name, tour, raw_id, current_rank=None, *, history_date=None):
        assert history_date == "2026-11-16"
        if pid == "2":
            raise PlayerIdentityConflict("provider player identity changed: tennismylife_history/2: 'A' -> 'B'")
        return int(pid)

    monkeypatch.setattr(s, "upsert_tournament", lambda *a, **k: 1)
    monkeypatch.setattr(s, "get_or_create_player", fake_player)
    monkeypatch.setattr(s, "_upsert_rank", lambda *a, **k: 0)
    monkeypatch.setattr(s, "_insert_history_pair", lambda tour, row, *a, **k: inserted.append(row["winner_id"]))
    stats = s._ingest_rows("ATP", rows, raw_id=1, provider=s.TML_PROVIDER_NAME)
    assert inserted == ["1", "3"]
    assert stats["matches"] == 2 and stats["held_identity_conflicts"] == 1
    assert stats["held"][0]["winner_id"] == "2" and "identity changed" in stats["held"][0]["detail"]


def test_held_details_bounded_and_summary_reaches_source_errors(monkeypatch):
    from tennis_wc.sources import ingest_sackmann as s
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict

    rows = [{"winner_id": "X", "winner_name": "New Name", "loser_id": "Y",
             "loser_name": "Other Name", "tourney_id": "2026-1",
             "tourney_date": "20260101"} for _ in range(100)]
    downloads = iter([rows, []])
    monkeypatch.setattr(s, "_download_csv", lambda url: next(downloads))
    monkeypatch.setattr(s, "store_raw_response", lambda *args: 1)
    monkeypatch.setattr(s, "upsert_tournament", lambda *args: 1)
    def conflict(*args, **kwargs):
        raise PlayerIdentityConflict("changed", old_name="Old Name")
    monkeypatch.setattr(s, "get_or_create_player", conflict)
    result = s.ingest_tml_low_tier_history(2026, 2026, include_quali=False)
    assert result["held_identity_conflicts"] == 100
    assert len(result["errors"]) == 20
    assert result["held_by_identity"] == [{"provider_id": "X", "old_name": "Old Name",
                                           "new_name": "New Name", "count": 100}]
    from tennis_wc import run
    stages = run.Stages()
    stages.run("history_lowtier", lambda: result)
    captured = {}
    from tennis_wc.sources import raw_response_store
    monkeypatch.setattr(raw_response_store, "store_raw_response", lambda *args: captured.update(payload=args[3]))
    run._record_run("2026-01-01", {"source_errors": stages.errors, "source_warnings": stages.warnings})
    summary = next(w for w in captured["payload"]["warnings"] if w["warning"] == "identity_conflicts_summary")
    assert summary["held_identity_conflicts"] == 100
    assert summary["held_by_identity"] == result["held_by_identity"]


def test_audit_score_helpers_current_edge_cases():
    from tennis_wc.sources.ingest_sackmann import _tiebreak_won, _deciding_set_won
    assert _tiebreak_won('6-4 6-3', True) is None
    assert _tiebreak_won('7-6(5) 6-4', True) is True
    assert _tiebreak_won('7-5 6-4', True) is True  # regular set counted as tiebreak
    assert _tiebreak_won('10-8', True) is True
    assert _deciding_set_won('6-4 6-3', True) is None
    assert _deciding_set_won('6-4 3-6 6-3', True) is True
    assert _deciding_set_won('6-4 6-4 6-4', True) is True  # BO5 straight sets


def test_previous_year_download_failure_does_not_block_current_year(monkeypatch):
    from urllib.error import HTTPError
    from tennis_wc.sources import ingest_sackmann as s
    from tennis_wc.run import Stages

    attempted = []
    def download(url):
        attempted.append(url)
        if '2026_challenger' in url:
            raise TimeoutError('old file timed out')
        if '2026_atp_quali' in url:
            raise HTTPError(url, 502, 'bad gateway', {}, None)
        return []
    monkeypatch.setattr(s, '_download_csv', download)
    monkeypatch.setattr(s, 'store_raw_response', lambda *args: 1)
    stages = Stages()
    result = stages.run('history_lowtier', lambda: s.ingest_tml_low_tier_history(2026, 2027))
    assert result['files'] == 4
    assert len([url for url in attempted if '2027' in url]) == 3
    assert {w['year'] for w in stages.warnings} == {2026}
    assert any('TimeoutError' in w['warning'] for w in stages.warnings)
    assert any('HTTPError' in w['warning'] for w in stages.warnings)
    assert not stages.errors

    # A subsequent successful retry imports every file and clears the warning.
    monkeypatch.setattr(s, '_download_csv', lambda url: [])
    retry = Stages()
    assert retry.run('history_lowtier', lambda: s.ingest_tml_low_tier_history(2026, 2027))['files'] == 6
    assert not retry.warnings and not retry.errors


def test_current_year_download_failure_remains_a_stage_error(monkeypatch):
    from tennis_wc.sources import ingest_sackmann as s
    from tennis_wc.run import Stages

    def download(url):
        if '2027' in url:
            raise TimeoutError('current file timed out')
        return []
    monkeypatch.setattr(s, '_download_csv', download)
    monkeypatch.setattr(s, 'store_raw_response', lambda *args: 1)
    stages = Stages()
    assert stages.run('history_lowtier', lambda: s.ingest_tml_low_tier_history(2026, 2027)) is None
    assert 'TimeoutError' in stages.errors[0]['error']


def test_incomplete_old_download_and_current_failure_preserve_warning(monkeypatch):
    from http.client import IncompleteRead
    from tennis_wc.sources import ingest_sackmann as s
    from tennis_wc.run import Stages
    attempted = []
    def download(url):
        attempted.append(url)
        if '2026_challenger' in url:
            raise IncompleteRead(b'partial', 10)
        if '2027_challenger' in url:
            raise TimeoutError('current')
        return []
    monkeypatch.setattr(s, '_download_csv', download)
    monkeypatch.setattr(s, 'store_raw_response', lambda *args: 1)
    stages = Stages()
    stages.run('history_lowtier', lambda: s.ingest_tml_low_tier_history(2026, 2027))
    assert any('2027_challenger' in url for url in attempted)
    assert any(w.get('year') == 2026 and 'IncompleteRead' in w['warning'] for w in stages.warnings)
    assert stages.errors and 'TimeoutError' in stages.errors[0]['error']


def test_sportsbet_missing_events_is_not_empty_list(monkeypatch):
    import pytest
    from tennis_wc.sources.providers.sportsbet_scrape_provider import SportsbetScrapeProvider
    provider = SportsbetScrapeProvider()
    monkeypatch.setattr(provider, '_fetch_html', lambda url: '')
    monkeypatch.setattr(provider, '_extract_preloaded_state', lambda html: {'entities': {'sportsbook': {}}})
    with pytest.raises(ValueError):
        provider.fetch_upcoming_odds_for_date(None)


def test_incomplete_previous_year_does_not_block_any_current_files(monkeypatch):
    from http.client import IncompleteRead
    from tennis_wc.sources import ingest_sackmann as s
    attempted = []
    def download(url):
        attempted.append(url)
        if '2026_challenger' in url:
            raise IncompleteRead(b'partial', 10)
        return []
    monkeypatch.setattr(s, '_download_csv', download)
    monkeypatch.setattr(s, 'store_raw_response', lambda *args: 1)
    result = s.ingest_tml_low_tier_history(2026, 2027)
    assert len([url for url in attempted if '2027' in url]) == 3
    assert result['files'] == 5 and result['errors'][0]['year'] == 2026


def test_old_year_bad_response_does_not_block_current(monkeypatch):
    from http.client import BadStatusLine
    from tennis_wc.sources import ingest_sackmann as s
    for error in (BadStatusLine('bad'), UnicodeDecodeError('utf8', b'\xff', 0, 1, 'bad')):
        attempted = []
        def download(url):
            attempted.append(url)
            if '2026_challenger' in url:
                raise error
            return []
        monkeypatch.setattr(s, '_download_csv', download)
        monkeypatch.setattr(s, 'store_raw_response', lambda *args: 1)
        result = s.ingest_tml_low_tier_history(2026, 2027)
        assert len([url for url in attempted if '2027' in url]) == 3
        assert result['errors'][0]['year'] == 2026


def test_sportsbet_missing_market_structures_are_not_empty_list(monkeypatch):
    import pytest
    from tennis_wc.sources.providers.sportsbet_scrape_provider import SportsbetScrapeProvider
    provider = SportsbetScrapeProvider()
    monkeypatch.setattr(provider, '_fetch_html', lambda url: '')
    for missing in ('markets', 'outcomes'):
        book = {'events': {}, 'markets': {}, 'outcomes': {}}
        del book[missing]
        monkeypatch.setattr(provider, '_extract_preloaded_state', lambda html: {'entities': {'sportsbook': book}})
        with pytest.raises(ValueError):
            provider.fetch_upcoming_odds_for_date(None)


def test_odds_failure_is_recorded_before_pipeline_continues(monkeypatch):
    import pytest
    from types import SimpleNamespace
    from tennis_wc.sources import ingest_odds as odds
    def fail(day):
        raise TimeoutError('timeout')
    monkeypatch.setattr(odds, 'get_odds_provider', lambda: SimpleNamespace(provider_name='sportsbet', fetch_upcoming_odds_for_date=fail))
    recorded = []
    monkeypatch.setattr(odds, 'store_raw_response', lambda *args: recorded.append(args))
    with pytest.raises(TimeoutError):
        odds.ingest_odds('2027-01-01')
    assert len(recorded) == 1
    assert recorded[0][0:2] == ('sportsbet', '/mock/odds')
    assert recorded[0][4] >= 400 and recorded[0][5:] == ('odds', '2027-01-01')
