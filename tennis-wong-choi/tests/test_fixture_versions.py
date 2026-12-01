"""A reused provider key must not move old forecasts/results to new players."""
from __future__ import annotations

import pytest

from conftest import configure_test_db
from tennis_wc.store.db import get_connection
from tennis_wc.store.migrations import init_db
from tennis_wc.sources import ingest_matches, ingest_odds


@pytest.fixture
def fixture_feed(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    init_db()
    class Feed:
        provider_name = 'mock'
        rows = []
        def fetch_upcoming_matches(self, day):
            return self.rows
    feed = Feed()
    monkeypatch.setattr(ingest_matches, 'get_tennis_provider', lambda: feed)
    return feed


def fixture_row(a='11', b='1', day='2026-10-26'):
    names={'11':'Stefanos Tsitsipas','1':'Taylor Fritz','35':'Rinky Hijikata'}
    return dict(id='185138',market_event_id='185138',tour='ATP',match_date=day,
                tournament_id='23-2026',tournament_name='Basel',round='R1',
                player_a_id=a,player_b_id=b,player_a_name=names[a],player_b_name=names[b],
                start_time_utc=f'{day}T12:00:00Z')


def test_reused_key_preserves_old_pair_and_result(fixture_feed):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    with get_connection() as c:
        old=dict(c.execute('SELECT * FROM matches').fetchone())
        c.execute("INSERT INTO match_results(match_id,winner_player_id,source_provider,created_at) VALUES (?,?,'test','2026-10-26T15:00:00Z')",(old['id'],old['player_a_id']))
    fixture_feed.rows=[fixture_row('35','1','2026-10-27')]
    assert ingest_matches.ingest_upcoming_matches('2026-10-27')==1
    with get_connection() as c:
        kept=dict(c.execute('SELECT * FROM matches WHERE id=?',(old['id'],)).fetchone())
        assert (kept['player_a_id'],kept['player_b_id'],kept['match_date'])==(old['player_a_id'],old['player_b_id'],old['match_date'])
        current=dict(c.execute("SELECT * FROM matches WHERE provider_match_id='185138'").fetchone())
        assert current['id']!=old['id']
        assert kept['fixture_status']=='SUPERSEDED' and kept['market_event_id'] is None
        assert current['supersedes_match_id']==old['id']
        assert c.execute('SELECT match_id FROM match_results').fetchone()[0]==old['id']
    # Repeated refresh must update the current generation, not create duplicates.
    ingest_matches.ingest_upcoming_matches('2026-10-27')
    with get_connection() as c:
        assert c.execute('SELECT COUNT(*) FROM matches').fetchone()[0]==2


def test_swapped_source_order_keeps_positional_meaning(fixture_feed):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    with get_connection() as c:
        old=dict(c.execute('SELECT * FROM matches').fetchone())
    fixture_feed.rows=[fixture_row('1','11')]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    with get_connection() as c:
        now=dict(c.execute('SELECT * FROM matches').fetchone())
        assert (now['player_a_id'],now['player_b_id'])==(old['player_a_id'],old['player_b_id'])
        assert c.execute('SELECT COUNT(*) FROM matches').fetchone()[0]==1
        assert now['start_time_utc']=='2026-10-26T12:00:00Z'


def test_resulted_same_pair_on_new_date_is_new_generation(fixture_feed):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    with get_connection() as c:
        old=dict(c.execute('SELECT * FROM matches').fetchone())
        c.execute("INSERT INTO match_results(match_id,winner_player_id,source_provider,created_at) VALUES (?,?,'test','2026-10-26T15:00:00Z')",(old['id'],old['player_a_id']))
    fixture_feed.rows=[fixture_row(day='2026-11-01')]
    ingest_matches.ingest_upcoming_matches('2026-11-01')
    with get_connection() as c:
        assert c.execute('SELECT match_date FROM matches WHERE id=?',(old['id'],)).fetchone()[0]=='2026-10-26'
        assert c.execute('SELECT COUNT(*) FROM matches').fetchone()[0]==2


@pytest.mark.parametrize('preclose',[False,True])
def test_event_odds_mismatched_pair_is_quarantined(fixture_feed,monkeypatch,preclose):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    class Book:
        provider_name='sportsbet'
        def fetch_event_odds(self,*args):
            return dict(event_id='185138',player_a_name='Rinky Hijikata',player_b_name='Taylor Fritz',
                        bookmaker='Sportsbet',market='match_winner',player_a_odds=2.1,player_b_odds=1.8)
    monkeypatch.setattr(ingest_odds,'get_odds_provider',lambda: Book())
    with get_connection() as c:
        mid=c.execute('SELECT id FROM matches').fetchone()[0]
    assert ingest_odds.ingest_event_odds('185138',mid,preclose=preclose)==0
    with get_connection() as c:
        assert c.execute('SELECT fixture_status FROM matches WHERE id=?',(mid,)).fetchone()[0]=='DISPUTED'
        assert c.execute('SELECT COUNT(*) FROM odds_snapshots').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM market_odds_snapshots').fetchone()[0]==0
        assert c.execute("SELECT COUNT(*) FROM fixture_observations WHERE observation_kind='EVENT_PAIR_CONFLICT'").fetchone()[0]==1
    from tennis_wc.model.features.feature_builder import assemble_match_feature_snapshot
    with pytest.raises(ValueError,match='identity disputed'):
        assemble_match_feature_snapshot(mid)


def test_new_generation_does_not_enter_old_daily_feature_population(fixture_feed):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    fixture_feed.rows=[fixture_row('35','1','2026-10-27')]
    ingest_matches.ingest_upcoming_matches('2026-10-27')
    from tennis_wc.model.features.feature_builder import build_sportsbet_feature_snapshots_for_date
    assert build_sportsbet_feature_snapshots_for_date('2026-10-26')==[]


def test_delisting_keeps_price_history_and_returning_pair_can_reactivate(fixture_feed):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    with get_connection() as c:
        c.execute("UPDATE matches SET source_provider='sportsbet'")
        mid=c.execute('SELECT id FROM matches').fetchone()[0]
        c.execute("INSERT INTO odds_snapshots(event_id,match_id,bookmaker,market,player_a_odds,player_b_odds,source_provider,raw_response_id,fetched_at,created_at) VALUES ('185138',?,'book','match_winner',1.9,1.9,'sportsbet',0,'now','now')",(mid,))
    ingest_odds._prune_stale_sportsbet_odds_for_date('sportsbet','2026-10-26',{'other-event'})
    with get_connection() as c:
        assert c.execute('SELECT COUNT(*) FROM odds_snapshots').fetchone()[0]==1
        m=dict(c.execute('SELECT * FROM matches').fetchone())
        assert m['fixture_status']=='NOT_LISTED'
        from tennis_wc.sources.fixture_versions import upsert_fixture
        upsert_fixture(c,m,'later')
        assert c.execute('SELECT fixture_status FROM matches').fetchone()[0]=='ACTIVE'


def test_prediction_store_freezes_pair_and_refuses_inactive_fixture(fixture_feed):
    import json
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    from tennis_wc.store.predictions import store_prediction
    pid=store_prediction(1,'test',{})
    with get_connection() as c:
        evidence=json.loads(c.execute('SELECT pricing_json FROM predictions WHERE id=?',(pid,)).fetchone()[0])['fixture_at_prediction']
        assert evidence['start_time_utc']=='2026-10-26T12:00:00Z'
        c.execute("UPDATE matches SET fixture_status='DISPUTED'")
    with pytest.raises(ValueError,match='Inactive fixture identity'):
        store_prediction(1,'test',{})


def test_ambiguous_name_only_odds_do_not_choose_first_fixture(fixture_feed):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    with get_connection() as c:
        m=dict(c.execute('SELECT * FROM matches').fetchone())
        from tennis_wc.sources.fixture_versions import upsert_fixture
        upsert_fixture(c,{**m,'source_provider':'another','provider_match_id':'another','market_event_id':'another'},'now')
        row=dict(event_id='unmapped',player_a_name='Stefanos Tsitsipas',player_b_name='Taylor Fritz')
        assert ingest_odds._resolve_odds_fixture(c,row,'2026-10-26',provider_name='sportsbet')==(None,True,None)


def test_provisional_book_event_reuse_creates_new_pair_version(fixture_feed):
    row=dict(event_id='book-1',player_a_name='Stefanos Tsitsipas',player_b_name='Taylor Fritz',competition='ATP Basel')
    first=ingest_odds._create_provisional_match_for_odds('sportsbet','2026-10-26',row,0)
    with get_connection() as c:
        original=tuple(c.execute('SELECT player_a_id,player_b_id FROM matches WHERE id=?',(first,)).fetchone())
    second=ingest_odds._create_provisional_match_for_odds('sportsbet','2026-10-27',{**row,'player_a_name':'Rinky Hijikata'},0)
    assert second!=first
    with get_connection() as c:
        assert tuple(c.execute('SELECT player_a_id,player_b_id FROM matches WHERE id=?',(first,)).fetchone())==original
        assert c.execute('SELECT supersedes_match_id FROM matches WHERE id=?',(second,)).fetchone()[0]==first


@pytest.mark.parametrize('preclose', [False, True])
@pytest.mark.parametrize('same_pair', [False, True])
def test_wrong_sportsbet_response_id_is_retained_but_never_attached_or_quarantined(fixture_feed, monkeypatch, preclose, same_pair):
    import json
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    page=dict(event_id='185139',player_a_name='Stefanos Tsitsipas' if same_pair else 'Rinky Hijikata',
              player_b_name='Taylor Fritz',bookmaker='Sportsbet',market='match_winner',
              player_a_odds=2.1,player_b_odds=1.8)
    class Book:
        provider_name='sportsbet'
        def fetch_event_odds(self,*args): return page
    monkeypatch.setattr(ingest_odds,'get_odds_provider',lambda: Book())
    ref='https://www.sportsbet.com.au/betting/tennis/event-185138'
    with get_connection() as c:
        mid=c.execute('SELECT id FROM matches').fetchone()[0]
    with pytest.raises(ValueError,match='sportsbet_event_response_mismatch: requested=185138 received=185139'):
        ingest_odds.ingest_event_odds(ref,mid,preclose=preclose)
    with get_connection() as c:
        assert c.execute('SELECT fixture_status FROM matches WHERE id=?',(mid,)).fetchone()[0]=='ACTIVE'
        for table in ('odds_snapshots','market_odds_snapshots','preclose_odds_snapshots','preclose_market_odds_snapshots'):
            assert c.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]==0
        receipt=c.execute("SELECT * FROM raw_api_responses WHERE endpoint=? ORDER BY id DESC LIMIT 1",
                          ('/event-odds-preclose' if preclose else '/event-odds',)).fetchone()
        assert receipt['status_code']==200 and json.loads(receipt['response_json'])==page
        assert json.loads(receipt['request_params_json'])['event_id']==ref
        assert c.execute("SELECT COUNT(*) FROM fixture_observations WHERE observation_kind='EVENT_PAIR_CONFLICT'").fetchone()[0]==0


def test_matching_event_id_still_quarantines_wrong_pair(fixture_feed, monkeypatch):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    class Book:
        provider_name='sportsbet'
        def fetch_event_odds(self,*args):
            return dict(event_id='185138',player_a_name='Rinky Hijikata',player_b_name='Taylor Fritz',
                        bookmaker='Sportsbet',market='match_winner',player_a_odds=2.1,player_b_odds=1.8)
    monkeypatch.setattr(ingest_odds,'get_odds_provider',lambda: Book())
    with get_connection() as c: mid=c.execute('SELECT id FROM matches').fetchone()[0]
    assert ingest_odds.ingest_event_odds('https://www.sportsbet.com.au/betting/tennis/event-185138',mid)==0
    with get_connection() as c:
        assert c.execute('SELECT fixture_status FROM matches WHERE id=?',(mid,)).fetchone()[0]=='DISPUTED'


def test_matching_sportsbet_event_and_swapped_pair_remains_usable(fixture_feed, monkeypatch):
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    class Book:
        provider_name='sportsbet'
        def fetch_event_odds(self,*args):
            return dict(event_id='185138',player_a_name='Taylor Fritz',player_b_name='Stefanos Tsitsipas',
                        bookmaker='Sportsbet',market='match_winner',player_a_odds=1.8,player_b_odds=2.1)
    monkeypatch.setattr(ingest_odds,'get_odds_provider',lambda: Book())
    with get_connection() as c: mid=c.execute('SELECT id FROM matches').fetchone()[0]
    assert ingest_odds.ingest_event_odds('https://www.sportsbet.com.au/betting/tennis/event-185138?x=1',mid)==1
    with get_connection() as c:
        assert c.execute('SELECT fixture_status FROM matches WHERE id=?',(mid,)).fetchone()[0]=='ACTIVE'
        odds=c.execute('SELECT player_a_odds,player_b_odds FROM odds_snapshots').fetchone()
        assert tuple(odds)==(2.1,1.8)


def test_unverifiable_reference_does_not_invent_an_event_id():
    ingest_odds._validate_sportsbet_event_response('sportsbet','123',{'event_id':'different-namespace'})
    ingest_odds._validate_sportsbet_event_response('sportsbet','https://example.com/event-123',{'event_id':'456'})
    ingest_odds._validate_sportsbet_event_response('mock','https://www.sportsbet.com.au/event-123',{'event_id':'456'})
    with pytest.raises(ValueError,match='received=missing'):
        ingest_odds._validate_sportsbet_event_response('sportsbet','https://www.sportsbet.com.au/event-123',{})


def test_rejected_enrichment_is_not_counted_as_a_success(fixture_feed, monkeypatch):
    from tennis_wc.sources.raw_response_store import store_raw_response
    fixture_feed.rows=[fixture_row()]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    event={'event_id':'185138','event_url':'https://www.sportsbet.com.au/betting/tennis/event-185138'}
    raw=store_raw_response('sportsbet','/mock/odds',{},[event],200,'odds','2026-10-26')
    with get_connection() as c:
        mid=c.execute('SELECT id FROM matches').fetchone()[0]
        c.execute("""INSERT INTO odds_snapshots(event_id,match_id,bookmaker,market,player_a_odds,player_b_odds,
                     source_provider,raw_response_id,fetched_at,created_at)
                     VALUES ('185138',?,'Sportsbet','match_winner',1.9,1.9,'sportsbet',?,'now','now')""",(mid,raw))
    class Book:
        def fetch_event_odds(self,*args): return {}
    monkeypatch.setattr(ingest_odds,'get_odds_provider',lambda: Book())
    monkeypatch.setattr(ingest_odds,'ingest_event_odds',lambda *a, **kw: 0)
    result=ingest_odds.enrich_sportsbet_event_markets('2026-10-26')
    assert result['events']==1 and result['enriched']==0 and result['failed']==1
    assert result['errors'][0]['error']=='event_identity_rejected'


def test_full_name_upgrade_allows_sportsbet_event(fixture_feed, monkeypatch):
    from tennis_wc.sources.entity_mapping import get_or_create_player
    pid = get_or_create_player('mock', '1', 'T Fritz', 'ATP', 0)
    row = fixture_row()
    row['player_b_name'] = 'T Fritz'
    fixture_feed.rows = [row]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    assert get_or_create_player('mock', '1', 'Taylor Fritz', 'ATP', 0) == pid
    class Book:
        provider_name = 'sportsbet'
        def fetch_event_odds(self, *args):
            return dict(event_id='185138', player_a_name='Stefanos Tsitsipas', player_b_name='Taylor Fritz',
                        bookmaker='Sportsbet', market='match_winner', player_a_odds=2.1, player_b_odds=1.8)
    monkeypatch.setattr(ingest_odds, 'get_odds_provider', lambda: Book())
    with get_connection() as c:
        mid = c.execute('SELECT id FROM matches').fetchone()[0]
    assert ingest_odds.ingest_event_odds('185138', mid) > 0
    with get_connection() as c:
        assert c.execute('SELECT name FROM players WHERE id=?', (pid,)).fetchone()[0] == 'Taylor Fritz'
        assert c.execute('SELECT fixture_status FROM matches WHERE id=?', (mid,)).fetchone()[0] != 'DISPUTED'


@pytest.mark.parametrize('preclose', [False, True])
@pytest.mark.parametrize('swapped', [False, True])
def test_sportsbet_accepts_compatible_stored_player_name(fixture_feed, monkeypatch, preclose, swapped):
    row = fixture_row()
    row['player_b_name'] = 'Taylor Harry Fritz'
    fixture_feed.rows = [row]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    class Book:
        provider_name = 'sportsbet'
        def fetch_event_odds(self, *args):
            a, b = ('Taylor Fritz', 'Stefanos Tsitsipas') if swapped else ('Stefanos Tsitsipas', 'Taylor Fritz')
            return dict(event_id='185138', player_a_name=a, player_b_name=b,
                        bookmaker='Sportsbet', market='match_winner',
                        player_a_odds=1.8 if swapped else 2.1, player_b_odds=2.1 if swapped else 1.8)
    monkeypatch.setattr(ingest_odds, 'get_odds_provider', lambda: Book())
    with get_connection() as c:
        mid = c.execute('SELECT id FROM matches').fetchone()[0]
    assert ingest_odds.ingest_event_odds('185138', mid, preclose=preclose) == 1
    with get_connection() as c:
        assert c.execute('SELECT fixture_status FROM matches WHERE id=?', (mid,)).fetchone()[0] == 'ACTIVE'
        prefix = 'preclose_' if preclose else ''
        assert tuple(c.execute(f'SELECT player_a_odds, player_b_odds FROM {prefix}odds_snapshots').fetchone()) == (2.1, 1.8)
        assert dict(c.execute(f'SELECT selection_name, selection_side FROM {prefix}market_odds_snapshots').fetchall()) == {'Stefanos Tsitsipas': 'player_a', 'Taylor Fritz': 'player_b'}


def test_sportsbet_rejects_ambiguous_compatible_pair():
    match = {'player_a_name': 'Taylor Fritz', 'player_b_name': 'Taylor Harry Fritz'}
    row = {'player_a_name': 'Taylor Fritz', 'player_b_name': 'Taylor Harry Fritz'}
    assert not ingest_odds._pair_matches(match, row)


@pytest.mark.parametrize('preclose', [False, True])
@pytest.mark.parametrize('collision', [True, False])
def test_initial_collision_and_reversed_cerundolo(fixture_feed, monkeypatch, preclose, collision):
    row = fixture_row()
    row.update(player_a_name='I Sabanov' if collision else 'Juan Manuel Cerundolo',
               player_b_name='Taylor Fritz' if collision else 'Francisco Cerundolo')
    fixture_feed.rows = [row]
    ingest_matches.ingest_upcoming_matches('2026-10-26')
    class Book:
        provider_name = 'sportsbet'
        def fetch_event_odds(self, *args):
            return dict(event_id='185138', player_a_name='Igor Sabanov' if collision else 'Francisco Cerundolo',
                        player_b_name='Taylor Fritz' if collision else 'Juan Cerundolo',
                        bookmaker='Sportsbet', market='match_winner', player_a_odds=2.1, player_b_odds=1.8)
    monkeypatch.setattr(ingest_odds, 'get_odds_provider', lambda: Book())
    with get_connection() as c:
        mid = c.execute('SELECT id FROM matches').fetchone()[0]
    assert ingest_odds.ingest_event_odds('185138', mid, preclose=preclose) == (0 if collision else 1)
    with get_connection() as c:
        assert c.execute('SELECT fixture_status FROM matches').fetchone()[0] == ('DISPUTED' if collision else 'ACTIVE')
        prefix = 'preclose_' if preclose else ''
        if collision:
            for table in ('odds_snapshots', 'market_odds_snapshots', 'preclose_odds_snapshots', 'preclose_market_odds_snapshots'):
                assert c.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
        else:
            assert tuple(c.execute(f'SELECT player_a_odds, player_b_odds FROM {prefix}odds_snapshots').fetchone()) == (1.8, 2.1)
            assert dict(c.execute(f'SELECT selection_name, selection_side FROM {prefix}market_odds_snapshots').fetchall()) == {'Francisco Cerundolo': 'player_b', 'Juan Cerundolo': 'player_a'}


def test_cerundolo_initial_does_not_identify_full_given_name():
    match = {'player_a_name': 'Juan Manuel Cerundolo', 'player_b_name': 'Francisco Cerundolo'}
    row = {'player_a_name': 'F Cerundolo', 'player_b_name': 'Juan Manuel Cerundolo'}
    assert not ingest_odds._pair_matches(match, row)
