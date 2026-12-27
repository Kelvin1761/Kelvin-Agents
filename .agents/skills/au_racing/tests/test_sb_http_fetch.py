"""sb_http_fetch：唔開瀏覽器攞 sportsbetform。唔連網，用假 session。

鎖住：被拒絕即停唔重試；被拒絕先轉 Chrome（網絡斷唔轉）；賽事頁寫 API 賠率 sidecar；
對唔上唯一一場就唔貼賠率；讀賠率 HTML 優先、sidecar 後備；`WC_SB_FETCH=browser` 行舊路。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import claw_sportsbet_form as C  # noqa: E402
import sb_browser_fetch  # noqa: E402
import sb_http_fetch as H  # noqa: E402

RACE = f"{C.BASE}/456227/3475113/"
PAGE = "<html><title>Scone Race 1</title>" + "x" * 6000 + "</html>"


class Resp:
    def __init__(self, status=200, text="", data=None):
        self.status_code, self.text, self._data = status, text, data

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, pages=None, api=None, raise_for=None):
        self.pages, self.api, self.raise_for, self.calls = pages or {}, api or {}, raise_for or {}, []

    def get(self, url, timeout=None):
        self.calls.append(url)
        if url in self.raise_for:
            raise self.raise_for[url]
        if url.startswith(H.API):
            return Resp(200, data=self.api.get(url[len(H.API):], {}))
        status, text = self.pages.get(url, (404, ""))
        return Resp(status, text)


START = 1794877200
ALLRACING = {"dates": [{"sections": [{"raceType": "horse", "meetings": [
    {"name": "Scone", "regionName": "Australia", "events": [
        {"id": 111, "raceNumber": 1, "startTime": START}, {"id": 112, "raceNumber": 2, "startTime": START}]},
    {"name": "Kyneton", "regionName": "Australia", "events": [{"id": 211, "raceNumber": 1, "startTime": START}]}
]}]}]}
RACECARD = {"racecardEvent": {"id": 111, "raceNumber": 1, "startTime": START, "markets": [{"name": "Win or Place", "selections": [
    {"runnerNumber": 1, "isOut": True, "prices": [{"priceCode": "L", "winPrice": 3.0}]},
    {"runnerNumber": 2, "statusCode": "A", "prices": [{"priceCode": "L", "winPrice": 1.45, "placePrice": 1.13}]},
    {"runnerNumber": 3, "statusCode": "A", "prices": [{"priceCode": "NTL"}, {"priceCode": "L", "winPrice": 9.0}]},
]}, {"name": "Head to Head", "selections": [          # 賽日先有；唔可以覆蓋位置價
    {"runnerNumber": 2, "prices": [{"priceCode": "L", "winPrice": 1.9}]},
    {"name": "no number", "prices": [{"priceCode": "L", "winPrice": 2.0}]}]}]}}
API_OK = {"AllRacing/2026-11-17": ALLRACING, "Events/111/RacecardWithContext": RACECARD}


def test_filters_overseas_and_other_codes(tmp_path):
    import copy
    payload = copy.deepcopy(ALLRACING)
    section = payload['dates'][0]['sections'][0]
    section['meetings'].append({'name': 'Scone', 'regionName': 'Australia',
                                'isInternational': True, 'events': [{'id': 222, 'raceNumber': 1, 'startTime': START}]})
    section['meetings'].append({'name': 'Scone', 'regionName': 'United Kingdom',
                                'events': [{'id': 333, 'raceNumber': 1, 'startTime': START}]})
    payload['dates'][0]['sections'].append({'raceType': 'greyhound', 'meetings': [
        {'name': 'Scone', 'regionName': 'Australia', 'events': [{'id': 444, 'raceNumber': 1, 'startTime': START}]}]})
    mapping = tmp_path / 'mapping.json'
    mapping.write_text(json.dumps({'x': {'meetingId': '456227', 'date': '2026-11-17'}}))
    fetcher = H.HttpFetcher(session=FakeSession(api={**API_OK, 'AllRacing/2026-11-17': payload}), mapping_path=mapping)
    assert fetcher.api_odds(RACE, PAGE)[1] == '111'


@pytest.mark.parametrize('title,slug,venue', [('Sandown Hillside', 'sandown_hillside', 'Sandown'),
                                                ('Sandown Lakeside', 'sandown_lakeside', 'Sandown'),
                                                ('Murray Bdge', 'murray_bdge', 'Murray Bridge')])
def test_limited_alias_requires_mapping_and_runner_identity(tmp_path, title, slug, venue):
    import copy
    payload, card = copy.deepcopy(ALLRACING), copy.deepcopy(RACECARD)
    payload['dates'][0]['sections'][0]['meetings'][0]['name'] = venue
    card['racecardEvent']['markets'][0]['selections'][1]['name'] = 'First Horse'
    card['racecardEvent']['markets'][0]['selections'][2]['name'] = 'Second Horse'
    html = f'<title>{title} Race 1</title><table>' + ''.join(
        f'<tr><td>{n}</td><td>{name}</td>' + '<td>x</td>' * 6 + '</tr>'
        for n, name in [(2, 'First Horse'), (3, 'Second Horse')]) + '</table>'
    mapping = tmp_path / 'mapping.json'
    entry = {'meetingId': '456227', 'date': '2026-11-17', 'slug': slug, 'races': ['3475113']}
    mapping.write_text(json.dumps({'x': entry}))
    api = {'AllRacing/2026-11-17': payload, 'Events/111/RacecardWithContext': card}
    fetcher = H.HttpFetcher(session=FakeSession(api=api), mapping_path=mapping)
    assert fetcher.api_odds(RACE, html)[1] == '111'
    assert fetcher.api_odds(RACE, html.replace('Second Horse', 'Wrong Horse')) == ({}, None)
    entry['races'] = ['9999999']
    mapping.write_text(json.dumps({'x': entry}))
    assert fetcher.api_odds(RACE, html) == ({}, None)


@pytest.mark.parametrize('field,value', [('id', 999), ('raceNumber', 2), ('startTime', START + 60)])
def test_racecard_identity_mismatch_is_rejected(tmp_path, field, value):
    import copy
    card = copy.deepcopy(RACECARD)
    card['racecardEvent'][field] = value
    mapping = tmp_path / 'mapping.json'
    mapping.write_text(json.dumps({'x': {'meetingId': '456227', 'date': '2026-11-17'}}))
    fetcher = H.HttpFetcher(session=FakeSession(api={**API_OK, 'Events/111/RacecardWithContext': card}), mapping_path=mapping)
    assert fetcher.api_odds(RACE, PAGE) == ({}, None)


def test_wrong_day_and_missing_mapping_rejected(tmp_path):
    import copy
    payload = copy.deepcopy(ALLRACING)
    payload['dates'][0]['sections'][0]['meetings'][0]['events'][0]['startTime'] = START + 86400
    mapping = tmp_path / 'mapping.json'
    mapping.write_text(json.dumps({'x': {'meetingId': '456227', 'date': '2026-11-17'}}))
    fetcher = H.HttpFetcher(session=FakeSession(api={**API_OK, 'AllRacing/2026-11-17': payload}), mapping_path=mapping)
    assert fetcher.api_odds(RACE, PAGE) == ({}, None)
    mapping.write_text('{}')
    assert fetcher.api_odds(RACE, PAGE) == ({}, None)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._cache = sb_browser_fetch.CACHE_DIR
        sb_browser_fetch.CACHE_DIR = Path(self.tmp.name) / "cache"
        self.mapping = Path(self.tmp.name) / "ids.json"
        self.mapping.write_text(json.dumps({"2026-11-17 Scone Race 1-8": {
            "date": "2026-11-17", "meetingId": "456227", "races": ["3475113"]}}))
        self.logs = []

    def tearDown(self):
        sb_browser_fetch.CACHE_DIR = self._cache
        self.tmp.cleanup()

    def fetcher(self, session):
        f = H.HttpFetcher(delay=0, session=session, mapping_path=self.mapping, log=self.logs.append)
        f.delay = 0          # 測試唔等 12 秒下限
        return f


class HttpFetcherTests(Base):
    def test_race_page_cached_and_odds_sidecar_written(self):
        s = FakeSession({RACE: (200, PAGE)}, API_OK)
        f = self.fetcher(s)
        self.assertEqual(f.get(RACE), PAGE)
        self.assertEqual(sb_browser_fetch.cache_path(RACE).read_text(), PAGE)
        doc = json.loads(H.odds_sidecar_path(RACE).read_text())
        self.assertEqual(doc["event_id"], "111")
        # 退出馬（isOut）唔寫；只收 L 價
        self.assertEqual(doc["odds"], {"2": {"Sportsbet-FixedWin": 1.45, "Sportsbet-FixedPlace": 1.13},
                                       "3": {"Sportsbet-FixedWin": 9.0}})
        self.assertEqual(C.cached_page_odds(sb_browser_fetch.cache_path(RACE)),
                         {2: {"Sportsbet-FixedWin": 1.45, "Sportsbet-FixedPlace": 1.13},
                          3: {"Sportsbet-FixedWin": 9.0}})
        n = len(s.calls)
        self.assertEqual(f.get(RACE), PAGE)                   # cache 有就唔出網
        self.assertEqual(len(s.calls), n)

    def test_refusal_stops_without_retry(self):
        other = f"{C.BASE}/456227/3475114/"
        s = FakeSession({RACE: (403, "denied")})
        f = self.fetcher(s)
        self.assertIsNone(f.get(RACE))
        self.assertIn("HTTP 403", f.stop_reason)
        self.assertIsNone(f.get(other))                       # 拒絕之後一個請求都唔再出
        self.assertEqual(s.calls, [RACE])

    def test_short_body_is_a_block_page(self):
        f = self.fetcher(FakeSession({RACE: (200, "tiny")}))
        self.assertIsNone(f.get(RACE))
        self.assertIn("攔截頁", f.stop_reason)
        self.assertFalse(sb_browser_fetch.cache_path(RACE).exists())

    def test_timeouts_trip_only_after_three_in_a_row(self):
        urls = [f"{C.BASE}/1{i}0000/2000000/" for i in range(3)]
        f = self.fetcher(FakeSession(raise_for={u: TimeoutError("timed out") for u in urls}))
        self.assertIsNone(f.get(urls[0]))
        self.assertIsNone(f.stop_reason)                      # 單版 timeout 唔跳掣
        f.get(urls[1])
        self.assertIsNone(f.stop_reason)
        f.get(urls[2])
        self.assertIn("timeout", f.stop_reason)

    def test_ambiguous_or_missing_race_gets_no_odds(self):
        api = {"AllRacing/2026-11-17": {"a": {"name": "Scone", "events": [{"id": 1, "raceNumber": 1}]},
                                        "b": {"name": "Scone", "events": [{"id": 2, "raceNumber": 1}]}}}
        f = self.fetcher(FakeSession({RACE: (200, PAGE)}, api))
        self.assertEqual(f.get(RACE), PAGE)                   # 頁照攞
        self.assertFalse(H.odds_sidecar_path(RACE).exists())  # 兩個候選 → 唔貼
        self.assertEqual(len(f.odds_missed), 1)

    def test_html_odds_win_over_sidecar(self):
        cache = sb_browser_fetch.cache_path(RACE)
        cache.parent.mkdir(parents=True)
        cache.write_text('<td data-number="04"><span data-key="9-Sportsbet-FixedWin" class="ppodds" '
                         'data-odds="5.5"></span></td>')
        H.odds_sidecar_path(RACE).write_text(json.dumps({"odds": {"4": {"Sportsbet-FixedWin": 9.9}}}))
        self.assertEqual(C.cached_page_odds(cache), {4: {"Sportsbet-FixedWin": 5.5}})


class FakeBrowser:
    def __init__(self):
        self.calls, self.requests_made, self.stop_reason = [], 0, None
        self.network_reason = self.launch_reason = self.last_page_error = None
        self.closed = False

    def get(self, url, force=False):
        self.calls.append(url)
        return "browser:" + url

    def close(self):
        self.closed = True


class HybridTests(Base):
    def test_falls_back_to_chrome_on_refusal_and_stays_there(self):
        other = f"{C.BASE}/456227/3475114/"
        s = FakeSession({RACE: (403, "no")})
        made = []
        hy = H.HybridFetcher(http=self.fetcher(s), browser_factory=lambda: made.append(FakeBrowser()) or made[0],
                             log=self.logs.append)
        self.assertEqual(hy.get(RACE), "browser:" + RACE)
        self.assertEqual(hy.get(other), "browser:" + other)
        self.assertEqual(s.calls, [RACE])                    # HTTP 被拒之後唔再試 HTTP
        self.assertIn("HTTP 403", hy.fallback_reason)
        self.assertIsNone(hy.stop_reason)                    # 而家睇嘅係 Chrome 嘅狀態
        hy.close()
        self.assertTrue(made[0].closed)

    def test_network_failure_does_not_open_chrome(self):
        s = FakeSession(raise_for={RACE: ConnectionError("dns")})
        http = self.fetcher(s)
        http._NETWORK_RETRIES = 0
        hy = H.HybridFetcher(http=http, browser_factory=lambda: self.fail("唔應該開 Chrome"),
                             log=self.logs.append)
        self.assertIsNone(hy.get(RACE))
        self.assertIsNotNone(hy.network_reason)
        self.assertIsNone(hy.stop_reason)

    def test_success_never_opens_chrome(self):
        hy = H.HybridFetcher(http=self.fetcher(FakeSession({RACE: (200, PAGE)}, API_OK)),
                             browser_factory=lambda: self.fail("唔應該開 Chrome"), log=self.logs.append)
        self.assertEqual(hy.get(RACE), PAGE)
        self.assertEqual(hy.requests_made, 1)

    def test_env_selects_old_browser_path(self):
        old = os.environ.get("WC_SB_FETCH")
        try:
            os.environ["WC_SB_FETCH"] = "browser"
            self.assertEqual(type(H.make_fetcher(delay=25, log=self.logs.append)).__name__, "BrowserFetcher")
            os.environ["WC_SB_FETCH"] = ""
            self.assertIsInstance(H.make_fetcher(delay=25, log=self.logs.append,
                                                 origin_candidates=["x"]), H.HybridFetcher)
        finally:
            if old is None:
                os.environ.pop("WC_SB_FETCH", None)
            else:
                os.environ["WC_SB_FETCH"] = old


if __name__ == "__main__":
    unittest.main()


def test_status_sidecar_and_snapshot(tmp_path):
    status = {'scratched': [1], 'runners': [1, 2, 3, 4]}
    races = [(1, {'meta': {'odds': {2: {'Sportsbet-FixedWin': 3.0}}, 'sb_status': status}}, [])]
    old_races = [(1, {'meta': {'odds': races[0][1]['meta']['odds']}}, [])]
    assert C._write_odds_snapshot(old_races, tmp_path, '2026-11-17', 'Scone') == 1
    assert C._write_odds_snapshot(races, tmp_path, '2026-11-17', 'Scone') == 1
    snapshots = json.loads((tmp_path / 'Odds.json').read_text())['snapshots']
    assert json.dumps(snapshots[0]['races']) == json.dumps(snapshots[1]['races'])
    snapshot = snapshots[1]
    assert snapshot['field'] == {'1': status}
    assert json.dumps(snapshot['races'], ensure_ascii=False) == json.dumps(
        {'1': {'2': {'Sportsbet-FixedWin': 3.0}}}, ensure_ascii=False)


def test_status_present_and_unknown():
    case = HttpFetcherTests()
    case.setUp()
    try:
        f = case.fetcher(FakeSession({RACE: (200, PAGE)}, API_OK))
        f.get(RACE)
        sidecar = json.loads(H.odds_sidecar_path(RACE).read_text())
        assert sidecar['scratched'] == [1]
        assert sidecar['runners'] == [1, 2, 3]
    finally:
        case.tearDown()


def test_unknown_runner_status_is_not_reported():
    import copy
    card = copy.deepcopy(RACECARD)
    del card['racecardEvent']['markets'][0]['selections'][1]['statusCode']
    api = dict(API_OK, **{'Events/111/RacecardWithContext': card})
    case = HttpFetcherTests()
    case.setUp()
    try:
        fetcher = case.fetcher(FakeSession({RACE: (200, PAGE)}, api))
        fetcher.get(RACE)
        sidecar = json.loads(H.odds_sidecar_path(RACE).read_text())
        assert 'scratched' not in sidecar
    finally:
        case.tearDown()


def test_cached_sidecar_prices_and_status_read_once(tmp_path, monkeypatch):
    cache = tmp_path / 'page.html'
    cache.write_text('no odds')
    sidecar = cache.with_suffix('.odds.json')
    sidecar.write_text(json.dumps({'odds': {'2': {'Sportsbet-FixedWin': 3.0}},
                                   'runners': [1, 2], 'scratched': [1]}))
    original = Path.read_text
    reads = []
    def read_once(path, *args, **kwargs):
        if path == sidecar:
            reads.append(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read_once)
    odds, status = C.cached_page_data(cache)
    assert odds == {2: {'Sportsbet-FixedWin': 3.0}}
    assert status == {'runners': [1, 2], 'scratched': [1]}
    assert len(reads) == 1


def test_non_numeric_runner_number_keeps_prices():
    """Astra r2: an odd runnerNumber drops the status field, never the race's prices."""
    import copy
    card = copy.deepcopy(RACECARD)
    card['racecardEvent']['markets'][0]['selections'][0]['runnerNumber'] = 'SCR'
    api = dict(API_OK, **{'Events/111/RacecardWithContext': card})
    case = HttpFetcherTests()
    case.setUp()
    try:
        fetcher = case.fetcher(FakeSession({RACE: (200, PAGE)}, api))
        fetcher.get(RACE)
        sidecar = json.loads(H.odds_sidecar_path(RACE).read_text())
        assert 'scratched' not in sidecar
        assert set(sidecar['odds']) == {'2', '3'}
    finally:
        case.tearDown()


def test_topn_racecard_sidecar_and_snapshot(tmp_path, monkeypatch):
    import copy
    card = copy.deepcopy(RACECARD)
    card['racecardEvent']['srmExoticsMarketList'] = [
        {'name': f'Top {n}', 'selections': [
            {'runnerNumber': 2, 'prices': [{'priceCode': 'NTL', 'winPrice': 99},
                                             {'priceCode': 'L', 'winPrice': price}]},
            {'runnerNumber': 1, 'isOut': True, 'prices': [{'priceCode': 'L', 'winPrice': 4}]},
        ]} for n, price in [(2, 1.20), (3, 1.05), (4, 1.02)]
    ]
    cache = tmp_path / 'cache'
    monkeypatch.setattr(sb_browser_fetch, 'CACHE_DIR', cache)
    mapping = tmp_path / 'ids.json'
    mapping.write_text(json.dumps({'meeting': {'date': '2026-11-17', 'meetingId': '456227'}}))
    api = dict(API_OK, **{'Events/111/RacecardWithContext': card})
    fetcher = H.HttpFetcher(delay=0, session=FakeSession({RACE: (200, PAGE)}, api), mapping_path=mapping)
    fetcher.get(RACE)
    sidecar = json.loads(H.odds_sidecar_path(RACE).read_text())
    assert sidecar['topn'] == {'2': {'top2': 1.2, 'top3': 1.05, 'top4': 1.02}}
    races = [(1, {'meta': {'odds': {2: sidecar['odds']['2']}, 'topn': sidecar['topn'],
                           'topn_captured_at': sidecar['captured_at']}}, []),
             (2, {'meta': {'odds': {2: sidecar['odds']['2']}, 'topn': sidecar['topn']}}, [])]  # no quote time: dropped
    C._write_odds_snapshot(races, tmp_path, '2026-11-17', 'Scone')
    snap = json.loads((tmp_path / 'Odds.json').read_text())['snapshots'][0]
    assert snap['races']['1'] == {'2': sidecar['odds']['2']}
    assert snap['topn'] == {'1': sidecar['topn']}
    assert snap['topn_captured_at'] == {'1': sidecar['captured_at']}


def test_topn_maps_by_runner_name_when_number_missing(tmp_path, monkeypatch):
    """Live Top N selections (2026-12-18) have no runnerNumber: map by name, drop ambiguity."""
    import copy
    card = copy.deepcopy(RACECARD)
    sels = card['racecardEvent']['markets'][0]['selections']
    sels[1]['name'], sels[2]['name'] = 'Mountain Magic', 'Twin'
    card['racecardEvent']['markets'].append({'name': 'Other', 'selections': [{'runnerNumber': 9, 'name': 'Twin'}]})
    card['racecardEvent']['srmExoticsMarketList'] = [{'name': 'Top 2', 'selections': [
        {'name': 'Mountain Magic', 'statusCode': 'A', 'prices': [{'priceCode': 'L', 'winPrice': 4.75}]},
        {'name': 'Twin', 'statusCode': 'A', 'prices': [{'priceCode': 'L', 'winPrice': 8.0}]},
        {'name': 'Unknown', 'statusCode': 'A', 'prices': [{'priceCode': 'L', 'winPrice': 3.0}]}]}]
    monkeypatch.setattr(sb_browser_fetch, 'CACHE_DIR', tmp_path / 'cache')
    mapping = tmp_path / 'ids.json'
    mapping.write_text(json.dumps({'meeting': {'date': '2026-11-17', 'meetingId': '456227'}}))
    api = dict(API_OK, **{'Events/111/RacecardWithContext': card})
    fetcher = H.HttpFetcher(delay=0, session=FakeSession({RACE: (200, PAGE)}, api), mapping_path=mapping)
    fetcher.get(RACE)
    sidecar = json.loads(H.odds_sidecar_path(RACE).read_text())
    assert sidecar['topn'] == {'2': {'top2': 4.75}}


@pytest.mark.parametrize('exotics,expected', [
    (None, None),
    ([None, {'name': 'Top 2', 'selections': None},
      {'name': 'Top 3', 'selections': [None, {'runnerNumber': 2, 'prices': None},
       {'runnerNumber': 2, 'prices': [None]},
       {'runnerNumber': 2, 'prices': [{'priceCode': 'L', 'winPrice': None}]},
       {'runnerNumber': 2, 'prices': [{'priceCode': 'L', 'winPrice': 1.5}]}]}],
     {'2': {'top3': 1.5}}),
])
def test_broken_topn_never_blocks_win_place(tmp_path, monkeypatch, exotics, expected):
    import copy
    card = copy.deepcopy(RACECARD)
    card['racecardEvent']['markets'][0]['selections'][0].update(runnerNumber='SCR', name='Scratch')
    card['racecardEvent']['srmExoticsMarketList'] = exotics
    monkeypatch.setattr(sb_browser_fetch, 'CACHE_DIR', tmp_path / 'cache')
    mapping = tmp_path / 'ids.json'
    mapping.write_text(json.dumps({'meeting': {'date': '2026-11-17', 'meetingId': '456227'}}))
    api = dict(API_OK, **{'Events/111/RacecardWithContext': card})
    fetcher = H.HttpFetcher(delay=0, session=FakeSession({RACE: (200, PAGE)}, api), mapping_path=mapping)
    fetcher.get(RACE)
    sidecar = json.loads(H.odds_sidecar_path(RACE).read_text())
    assert set(sidecar['odds']) == {'2', '3'}
    assert sidecar.get('topn') == expected
    if exotics:
        assert sidecar['topn_status']['errors']


def test_discovery_plan_supplies_first_fetch_before_mapping(tmp_path):
    from au_horse_meetings import race_page_plan
    path = tmp_path / 'not_yet_written.json'
    fetcher = H.HttpFetcher(session=FakeSession(api=API_OK), mapping_path=path)
    plan = dict(venue='Scone', slug='scone', meetingId='456227', races=['3475113'])
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, PAGE)[1] == '111'
        with race_page_plan('2026-11-17', dict(plan, races=['0000000'])):
            assert fetcher.api_odds(RACE, PAGE) == ({}, None)
        assert fetcher.api_odds(RACE, PAGE)[1] == '111'
    assert not path.exists()
    assert fetcher.api_odds(RACE, PAGE) == ({}, None)


def test_paper_source_preserves_place_price_and_selection_status():
    event = {'id': 111, 'raceNumber': 1, 'markets': [
        {'name': 'Win or Place', 'selections': [
            {'runnerNumber': 1, 'name': 'Horse', 'statusCode': 'A',
             'isSuspended': True, 'prices': [{'priceCode': 'L', 'winPrice': 4.0, 'placePrice': 2.0}]},
            {'runnerNumber': 2, 'name': 'Other', 'prices': []}]}]}
    source = H.fixed_win_source(event, '2026-11-17', 'Scone', 111, 1, '2026-11-17T00:00:00+00:00')
    first, second = source['event']['markets'][0]['selections']
    assert first['prices'][0]['placePrice'] == 2.0
    assert first['isSuspended'] is True
    assert second['prices'] == []
    assert source == H.fixed_win_source(event, '2026-11-17', 'Scone', 111, 1, '2026-11-17T00:00:00+00:00')


def test_future_paper_source_keeps_event_identity_and_capture(tmp_path, monkeypatch):
    import copy
    import hashlib
    card = copy.deepcopy(RACECARD)
    for number, item in enumerate(card['racecardEvent']['markets'][0]['selections'], 1):
        item['name'] = f'Horse {number}'
    monkeypatch.setattr(sb_browser_fetch, 'CACHE_DIR', tmp_path / 'cache')
    mapping = tmp_path / 'ids.json'
    mapping.write_text(json.dumps({'m': {'date': '2026-11-17', 'meetingId': '456227'}}))
    api = dict(API_OK, **{'Events/111/RacecardWithContext': card})
    fetcher = H.HttpFetcher(session=FakeSession({RACE: (200, PAGE)}, api), mapping_path=mapping)
    fetcher.get(RACE)
    doc = json.loads(H.odds_sidecar_path(RACE).read_text())
    source = doc['paper_source']
    assert source['event_id'] == '111' and source['race_number'] == 1
    assert source['event']['markets'][0]['selections'][1]['name'] == 'Horse 2'
    assert len(source['event']['markets']) == 1
    raw = json.dumps(source['event'], sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    assert hashlib.sha256(raw).hexdigest() == source['event_sha256']
    assert source['captured_at'].endswith('+00:00')
    meta = {'odds': C.parse_odds_html(PAGE)}
    cache_file = H.odds_sidecar_path(RACE).with_suffix('').with_suffix('.html')
    C._attach_cached_markets(meta, cache_file)
    assert meta['paper_source'] == source
    browser = {'odds': meta['odds']}
    C._attach_cached_markets(browser, cache_file)
    assert 'paper_source' not in browser
    C._write_odds_snapshot([(1, {'meta': meta}, [])], tmp_path, '2026-11-17', 'Scone')
    snapshot = json.loads((tmp_path / 'Odds.json').read_text())['snapshots'][0]
    assert snapshot['paper_sources']['1'] == source
    assert snapshot['races']['1'] == doc['odds']


@pytest.mark.parametrize('title,slug,venue', [('Sandown Hillside', 'sandown_hillside', 'Sandown'),
                                              ('Sandown Lakeside', 'sandown_lakeside', 'Sandown'),
                                              ('Murray Bdge', 'murray_bdge', 'Murray Bridge')])
def test_alias_plan_venue_and_origin_suffix_require_unique_names(tmp_path, title, slug, venue):
    import copy
    payload, card = copy.deepcopy(ALLRACING), copy.deepcopy(RACECARD)
    payload['dates'][0]['sections'][0]['meetings'][0]['name'] = venue
    selections = card['racecardEvent']['markets'][0]['selections']
    selections[1]['name'] = 'First Horse (NZ)'
    selections[2]['name'] = 'Second Horse (IRE)'
    html = f'<title>{title} Race 1</title><table>' + ''.join(
        f'<tr><td>{n}</td><td>{name}</td>' + '<td>x</td>' * 6 + '</tr>'
        for n, name in [(2, 'First Horse'), (3, 'Second Horse')]) + '</table>'
    mapping = tmp_path / 'ids.json'
    mapping.write_text(json.dumps({'x': {'meetingId': '456227', 'date': '2026-11-17',
                                        'slug': slug, 'venue': title, 'races': ['3475113']}}))
    api = {'AllRacing/2026-11-17': payload, 'Events/111/RacecardWithContext': card}
    fetcher = H.HttpFetcher(session=FakeSession(api=api), mapping_path=mapping)
    assert fetcher.api_odds(RACE, html)[1] == '111'
    selections[2]['name'] = 'First Horse (NZ)'
    assert fetcher.api_odds(RACE, html) == ({}, None)


def test_conflicting_duplicate_mapping_days_are_never_guessed(tmp_path):
    mapping = tmp_path / 'ids.json'
    mapping.write_text(json.dumps({
        'a': {'meetingId': '456227', 'date': '2026-11-17', 'races': ['3475113']},
        'b': {'meetingId': '456227', 'date': '2026-11-18', 'races': ['3475113']},
    }))
    fetcher = H.HttpFetcher(session=FakeSession(api=API_OK), mapping_path=mapping)
    assert fetcher.api_odds(RACE, PAGE) == ({}, None)


def test_allracing_failure_keeps_legacy_cache_for_other_races():
    class Recovering:
        def __init__(self):
            self.calls = 0
        def get(self, url, timeout=None):
            self.calls += 1
            return Resp(503) if self.calls == 1 else Resp(200, data=ALLRACING)
    session = Recovering()
    fetcher = H.HttpFetcher(session=session)
    assert fetcher._all_racing('2026-11-17') == {}
    assert fetcher._all_racing('2026-11-17') == {}
    assert session.calls == 1


def test_cancelled_without_start_gives_no_price():
    """取消兼 startTime=0：照基準唔揀到任何場（唔加正式價表放行路徑）。"""
    import copy
    api = copy.deepcopy(API_OK)
    api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]['events'][0].update(
        statusCode='B', startTime=0)
    api['Events/111/RacecardWithContext']['racecardEvent'].pop('startTime')
    mapping_plan = dict(venue='Scone', slug='scone', meetingId='456227', races=['3475113'])
    from au_horse_meetings import race_page_plan
    fetcher = H.HttpFetcher(session=FakeSession(api=api))
    with race_page_plan('2026-11-17', mapping_plan):
        assert fetcher.api_odds(RACE, PAGE) == ({}, None)


# ---- I353：時間表短名、頁面／AllRacing 全名（2026-12-26 Morphettville R7–9、Esperance R2–7）----
def _named_case(title, api_name, plan_venue, slug, html_names=('First Horse', 'Second Horse')):
    import copy
    payload, card = copy.deepcopy(ALLRACING), copy.deepcopy(RACECARD)
    payload['dates'][0]['sections'][0]['meetings'][0]['name'] = api_name
    card['racecardEvent']['markets'][0]['selections'][1]['name'] = 'First Horse'
    card['racecardEvent']['markets'][0]['selections'][2]['name'] = 'Second Horse'
    html = f'<title>{title} Race 1</title><table>' + ''.join(
        f'<tr><td>{n}</td><td>{name}</td>' + '<td>x</td>' * 6 + '</tr>'
        for n, name in zip((2, 3), html_names)) + '</table>'
    plan = dict(venue=plan_venue, slug=slug, meetingId='456227', races=['3475113'])
    api = {'AllRacing/2026-11-17': payload, 'Events/111/RacecardWithContext': card}
    return H.HttpFetcher(session=FakeSession(api=api)), plan, html


@pytest.mark.parametrize('title,plan_venue,slug', [
    ('Morphettville Parks', 'Morphettville', 'morphettville_parks'),
    ('Esperance Bay', 'Esperance', 'esperance_bay'),
    ('Beaumont', 'Newcastle', 'beaumont')])
def test_i353_audited_alias_with_runner_evidence_gets_odds(title, plan_venue, slug):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case(title, title, plan_venue, slug)
    with race_page_plan('2026-11-17', plan):
        odds, event_id = fetcher.api_odds(RACE, html)
    assert event_id == '111' and odds and fetcher._api_identity_miss is None


@pytest.mark.parametrize('title,plan_venue,slug', [
    ('Morphettville Parks', 'Morphettville', 'morphettville_parks'),
    ('Esperance Bay', 'Esperance', 'esperance_bay'),
    ('Beaumont', 'Newcastle', 'beaumont')])
def test_i353_alias_without_runner_evidence_is_identity_miss(title, plan_venue, slug):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case(title, title, plan_venue, slug, ('First Horse', 'Wrong Horse'))
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss[0] == f'2026-11-17|{plan_venue}|R1'


@pytest.mark.parametrize('title,plan_venue,slug', [
    ('Gold Coast Poly', 'Gold Coast', 'gold_coast_poly'),
    ('Gold Coast', 'Gold Coast Poly', 'gold_coast'),
    ('Sandown Hillside', 'Sandown Lakeside', 'sandown_hillside'),
    ('Sandown Lakeside', 'Sandown Hillside', 'sandown_lakeside')])
def test_i353_non_alias_venues_never_mix_and_are_reported(title, plan_venue, slug):
    """名單一樣都唔得：唔係審核別名就唔當同一場，而且記做身份配唔到（唔係未開盤）。"""
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case(title, title, plan_venue, slug)
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss[0] == f'2026-11-17|{plan_venue}|R1'


@pytest.mark.parametrize('title,api_name', [('Sandown Hillside', 'Sandown Lakeside'),
                                            ('Gold Coast Poly', 'Gold Coast')])
def test_i353_page_and_allracing_different_tracks_never_matched(title, api_name):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case(title, api_name, '', title.lower().replace(' ', '_'))
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)


def test_i353_identity_miss_is_loud_and_recorded(tmp_path, monkeypatch):
    from au_horse_meetings import race_page_plan
    logs = []
    fetcher, plan, html = _named_case('Gold Coast Poly', 'Gold Coast Poly', 'Gold Coast', 'gold_coast_poly')
    fetcher.log = logs.append
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'race.odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
    assert fetcher.identity_missed == ['2026-11-17|Gold Coast|R1']
    assert any('場名身份配唔到' in line and '唔係未開盤' in line for line in logs)
    assert '場名身份配唔到' in fetcher.odds_missed[0]

@pytest.mark.parametrize('api_name,plan_venue', [('Sandown Lakeside', 'Sandown Hillside'),
                                                ('Sandown Hillside', 'Sandown Lakeside')])
def test_short_page_cannot_bridge_conflicting_tracks(api_name, plan_venue):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Sandown', api_name, plan_venue, 'sandown')
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss


def test_alias_without_market_is_not_identity_miss():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Esperance Bay', 'Esperance Bay', 'Esperance', 'esperance_bay')
    fetcher.api_session.api['Events/111/RacecardWithContext']['racecardEvent']['markets'] = []
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html)[0] == {}
    assert fetcher._api_identity_miss is None


def _add_meeting(fetcher, name, event_id):
    """同日同場號再加一個賽事（另一條跑道）。"""
    import copy
    meetings = fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings']
    extra = copy.deepcopy(meetings[0])
    extra['name'] = name
    for event in extra['events']:
        event['id'] = event_id
    meetings.append(extra)


@pytest.mark.parametrize('title,api_name,plan_venue,slug,other', [
    ('Beaumont', 'Newcastle', 'Newcastle', 'beaumont', None),       # 2026-12-27 真實組合
    ('Newcastle', 'Newcastle', 'Newcastle', 'newcastle', 'Beaumont'),  # 兩條跑道同日：同名嗰個先啱
    ('Beaumont', 'Beaumont', 'Beaumont', 'beaumont', 'Newcastle'),
    ('Beaumont', 'Beaumont', 'Newcastle', 'beaumont', 'Newcastle')])
def test_beaumont_newcastle_prefers_exact_name(title, api_name, plan_venue, slug, other):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case(title, api_name, plan_venue, slug)
    if other:
        _add_meeting(fetcher, other, 999)
    with race_page_plan('2026-11-17', plan):
        odds, event_id = fetcher.api_odds(RACE, html)
    assert event_id == '111' and odds and fetcher._api_identity_miss is None


def test_two_alias_candidates_are_reported_not_treated_as_unopened():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Sandown', 'Sandown Hillside', 'Sandown', 'sandown')
    _add_meeting(fetcher, 'Sandown Lakeside', 999)
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss[0] == '2026-11-17|Sandown|R1'


def test_alias_requires_complete_active_runner_list():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Esperance Bay', 'Esperance Bay', 'Esperance', 'esperance_bay')
    selections = fetcher.api_session.api['Events/111/RacecardWithContext']['racecardEvent']['markets'][0]['selections']
    selections.pop()
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss


def test_refresh_identity_miss_reaches_unopened_classification(tmp_path, monkeypatch):
    from au_horse_meetings import race_page_plan
    sys.path.insert(0, str(HERE / 'au_daily_auto'))
    from odds_quality import split_unopened_markets
    fetcher, plan, html = _named_case('Esperance Bay', 'Esperance Bay', 'Esperance',
                                      'esperance_bay', ('First Horse', 'Wrong Horse'))
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
    horses = lambda win, place, count: [{'market_win_odds': win, 'market_place_odds': place} for _ in range(count)]
    payload = {'meetings': [{'region': 'AU', 'date': '2026-11-17', 'venue': venue}
                            for venue in ('Esperance', 'Wyong')],
               'races': {f'2026-11-17|{venue}': {'races_by_analyst': {'auto': [
                   {'race_number': 1, 'horses': runners}]}} for venue, runners in
                   [('Esperance', horses(None, None, 2)), ('Wyong', horses(3, 1.5, 5))]}}
    issues, unopened = split_unopened_markets(payload, identity_missed=fetcher.identity_missed)
    assert not unopened
    assert any('Esperance: Sportsbet 場名身份配唔到' in issue for issue in issues)


def test_refresh_plan_rejects_duplicate_persisted_meeting_id(tmp_path):
    from au_horse_meetings import race_page_plan
    mapping = tmp_path / 'ids.json'
    plan = dict(venue='Scone', slug='scone', meetingId='456227', races=['3475113'])
    mapping.write_text(json.dumps({'a': dict(plan, date='2026-11-17'),
                                   'b': dict(plan, date='2026-11-18')}))
    fetcher = H.HttpFetcher(session=FakeSession(api=API_OK), mapping_path=mapping)
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, PAGE) == ({}, None)


def test_identity_failure_cleared_when_same_race_retry_succeeds(tmp_path, monkeypatch):
    from au_horse_meetings import race_page_plan
    fetcher, plan, bad = _named_case('Esperance Bay', 'Esperance Bay', 'Esperance',
                                     'esperance_bay', ('First Horse', 'Wrong Horse'))
    _, _, good = _named_case('Esperance Bay', 'Esperance Bay', 'Esperance', 'esperance_bay')
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, bad)
        assert fetcher.identity_missed
        fetcher._write_odds_sidecar(RACE, good)
    assert not fetcher.identity_missed


# ---- I395：API 當日有其他澳洲場次但冇呢個馬場 = 身份配唔到；API 全日冇場次／馬場有列但冇價 = 未開盤 ----
def test_i395_venue_absent_from_populated_api_is_identity_miss(tmp_path, monkeypatch):
    from au_horse_meetings import race_page_plan
    sys.path.insert(0, str(HERE / 'au_daily_auto'))
    from odds_quality import split_unopened_markets
    logs = []
    # API 當日只有 Wyong、Kyneton；頁面／時間表係 Esperance Bay／Esperance
    fetcher, plan, html = _named_case('Esperance Bay', 'Wyong', 'Esperance', 'esperance_bay')
    fetcher.log = logs.append
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
        key, reason = fetcher._api_identity_miss
        assert key == '2026-11-17|Esperance|R1'
        assert 'Kyneton、Wyong' in reason and '核實別名' in reason      # 列出 API 當日場名畀人核實
        assert not any('RacecardWithContext' in c for c in fetcher.api_session.calls)  # 唔自動猜別名攞價
        fetcher._write_odds_sidecar(RACE, html)
    assert fetcher.identity_missed == ['2026-11-17|Esperance|R1']
    assert any('場名身份配唔到' in line and '唔係未開盤' in line for line in logs)
    horses = lambda win, place, count: [{'market_win_odds': win, 'market_place_odds': place} for _ in range(count)]
    payload = {'meetings': [{'region': 'AU', 'date': '2026-11-17', 'venue': venue}
                            for venue in ('Esperance', 'Wyong')],
               'races': {f'2026-11-17|{venue}': {'races_by_analyst': {'auto': [
                   {'race_number': 1, 'horses': runners}]}} for venue, runners in
                   [('Esperance', horses(None, None, 2)), ('Wyong', horses(3, 1.5, 5))]}}
    issues, unopened = split_unopened_markets(payload, identity_missed=fetcher.identity_missed)
    assert not unopened
    assert any('Esperance: Sportsbet 場名身份配唔到' in issue for issue in issues)


def test_i395_empty_api_day_stays_unopened():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Esperance Bay', 'Esperance Bay', 'Esperance', 'esperance_bay')
    fetcher.api_session.api['AllRacing/2026-11-17'] = {}
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss is None


def test_i395_listed_venue_without_this_race_stays_unopened():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Scone', 'Scone', 'scone')
    scone = fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]
    scone['events'] = [e for e in scone['events'] if e['raceNumber'] != 1]
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss is None


def test_i395_retry_matching_card_without_prices_clears_identity_miss(tmp_path, monkeypatch):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Wyong', 'Scone', 'scone')
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        assert fetcher.identity_missed
        fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]['name'] = 'Scone'
        fetcher._allracing.clear()
        fetcher.api_session.api['Events/111/RacecardWithContext']['racecardEvent']['markets'] = []
        fetcher._write_odds_sidecar(RACE, html)
        assert not fetcher.identity_missed


def test_i395_other_day_meetings_do_not_prove_today_identity_miss():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Wyong', 'Scone', 'scone')
    for meeting in fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings']:
        for event in meeting['events']:
            event['startTime'] += 86400
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss is None


@pytest.mark.parametrize('failure', ['http', 'contradictory_card', 'missing_card'])
def test_i395_retry_unverified_card_clears_absence_but_preserves_conflict(tmp_path, monkeypatch, failure):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Wyong', 'Scone', 'scone')
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        fetcher._identity_missed['conflict'] = '2026-11-17|Scone|R9'
        fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]['name'] = 'Scone'
        fetcher._allracing.clear()
        if failure == 'http':
            original_get = fetcher.api_session.get
            monkeypatch.setattr(fetcher.api_session, 'get', lambda url, timeout=None:
                                Resp(503) if 'RacecardWithContext' in url else original_get(url, timeout))
        elif failure == 'contradictory_card':
            fetcher.api_session.api['Events/111/RacecardWithContext']['racecardEvent']['id'] = 999
        else:
            fetcher.api_session.api['Events/111/RacecardWithContext'] = {}
        fetcher._write_odds_sidecar(RACE, html)
        assert fetcher.identity_missed == ['2026-11-17|Scone|R9']


def test_i395_expired_cache_listed_race_card_503_clears_other_races(tmp_path, monkeypatch):
    import copy
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Wyong', 'Scone', 'scone')
    plan['races'] = ['3475113', '3475114']
    now = [1000.0]
    monkeypatch.setattr(H.time, 'time', lambda: now[0])
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        assert fetcher.identity_missed == ['2026-11-17|Scone|R1']
        fresh = copy.deepcopy(fetcher.api_session.api['AllRacing/2026-11-17'])
        meeting = fresh['dates'][0]['sections'][0]['meetings'][0]
        meeting['name'] = 'Scone'
        meeting['events'][0]['raceNumber'] = 2
        fetcher.api_session.api['AllRacing/2026-11-17'] = fresh
        original_get = fetcher.api_session.get
        monkeypatch.setattr(fetcher.api_session, 'get', lambda url, timeout=None:
                            Resp(503) if 'RacecardWithContext' in url else original_get(url, timeout))
        now[0] += 300
        fetcher._write_odds_sidecar(RACE.replace('3475113', '3475114'), html.replace('Race 1', 'Race 2'))
        assert not fetcher.identity_missed

@pytest.mark.parametrize('title,api_name,plan_venue,slug,missing_race', [
    ('Beaumont', 'Newcastle', 'Newcastle', 'beaumont', False),
    ('Scone', 'Scone', 'Scone', 'scone', True),
])
def test_i395_retry_listed_without_market_or_race_clears_absence(tmp_path, monkeypatch, title, api_name, plan_venue, slug, missing_race):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case(title, 'Wyong', plan_venue, slug)
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        assert fetcher.identity_missed
        meeting = fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]
        meeting['name'] = api_name
        if missing_race:
            meeting['events'] = [event for event in meeting['events'] if event['raceNumber'] != 1]
        else:
            fetcher.api_session.api['Events/111/RacecardWithContext']['racecardEvent']['markets'] = []
        fetcher._allracing.clear()
        fetcher._write_odds_sidecar(RACE, html)
        assert not fetcher.identity_missed


def test_i395_empty_events_listed_venue_is_not_absent():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Scone', 'Scone', 'scone')
    fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]['events'] = []
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss is None


def test_i395_malformed_other_event_does_not_block_valid_odds():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Scone', 'Scone', 'scone')
    fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][1]['events'] = [None]
    with race_page_plan('2026-11-17', plan):
        odds, _ = fetcher.api_odds(RACE, html)
    assert odds


def test_i395_listed_retry_keeps_existing_runner_identity_conflict(tmp_path, monkeypatch):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Beaumont', 'Newcastle', 'Newcastle', 'beaumont',
                                     ('First Horse', 'Wrong Horse'))
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        assert fetcher.identity_missed
        fetcher.api_session.api['Events/111/RacecardWithContext']['racecardEvent']['markets'] = []
        fetcher._write_odds_sidecar(RACE, html)
        assert fetcher.identity_missed == ['2026-11-17|Newcastle|R1']


def test_i395_expired_cache_clears_same_venue_across_races(tmp_path, monkeypatch):
    import copy
    from au_horse_meetings import race_page_plan
    sys.path.insert(0, str(HERE / 'au_daily_auto'))
    from odds_quality import split_unopened_markets
    fetcher, plan, html = _named_case('Scone', 'Wyong', 'Scone', 'scone')
    plan['races'] = ['3475113', '3475114', '3475115']
    now = [1000.0]
    monkeypatch.setattr(H.time, 'time', lambda: now[0])
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    url2 = RACE.replace('3475113', '3475114')
    url3 = RACE.replace('3475113', '3475115')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        now[0] += 25
        fetcher._write_odds_sidecar(url2, html.replace('Race 1', 'Race 2'))
        assert len(fetcher.identity_missed) == 2
        # 保留另一日及逐場名單矛盾，唔可以一併清除。
        fetcher._venue_absent['other-day'] = '2026-11-18|Scone|R1'
        fetcher._identity_missed['conflict'] = '2026-11-17|Scone|R9'
        fresh = copy.deepcopy(fetcher.api_session.api['AllRacing/2026-11-17'])
        fresh['dates'][0]['sections'][0]['meetings'][0]['name'] = 'Scone'
        fetcher.api_session.api['AllRacing/2026-11-17'] = fresh
        now[0] += 275
        fetcher._write_odds_sidecar(url3, html.replace('Race 1', 'Race 3'))
        assert set(fetcher.identity_missed) == {'2026-11-18|Scone|R1', '2026-11-17|Scone|R9'}
        fetcher._identity_missed.clear()
        horses = lambda win: [{'market_win_odds': win, 'market_place_odds': win} for _ in range(5)]
        payload = {'meetings': [{'region': 'AU', 'date': '2026-11-17', 'venue': v} for v in ('Scone', 'Wyong')],
                   'races': {f'2026-11-17|{v}': {'races_by_analyst': {'auto': [
                       {'race_number': 1, 'horses': horses(price)}]}} for v, price in [('Scone', None), ('Wyong', 3)]}}
        issues, unopened = split_unopened_markets(payload, identity_missed=fetcher.identity_missed)
        assert not issues and unopened
        fetcher._write_odds_sidecar(url3, html.replace('Race 1', 'Race 3'))
        assert fetcher.identity_missed == ['2026-11-18|Scone|R1']


def test_i395_malformed_events_on_other_meeting_preserves_valid_odds():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Scone', 'Scone', 'scone')
    fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][1]['events'] = 1
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html)[0]


def test_i395_matching_venue_with_unreadable_times_is_not_absent():
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Scone', 'Scone', 'Scone', 'scone')
    fetcher.api_session.api['AllRacing/2026-11-17']['dates'][0]['sections'][0]['meetings'][0]['events'] = [{'raceNumber': 1}]
    with race_page_plan('2026-11-17', plan):
        assert fetcher.api_odds(RACE, html) == ({}, None)
    assert fetcher._api_identity_miss is None

@pytest.mark.parametrize('listed_name,events,clears', [
    ('Scone', [{'id': 112, 'raceNumber': 2, 'startTime': START}], True),
    ('Scone', [], True),
    ('Scone', 1, False),
    ('Scone', [{'id': 112, 'raceNumber': 2, 'startTime': START + 86400}], False),
    ('Murray Bdge', [], True),
])
def test_i395_refresh_other_venue_reconciles_absences(tmp_path, monkeypatch, listed_name, events, clears):
    import copy
    from au_horse_meetings import race_page_plan
    sys.path.insert(0, str(HERE / 'au_daily_auto'))
    from odds_quality import split_unopened_markets
    fetcher, plan, html = _named_case('Scone', 'Wyong', 'Scone', 'scone')
    now = [1000.0]
    monkeypatch.setattr(H.time, 'time', lambda: now[0])
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
    absent = 'Murray Bridge' if listed_name == 'Murray Bdge' else 'Scone'
    fetcher._venue_absent = {'a': f'2026-11-17|{absent}|R1', 'b': f'2026-11-17|{absent}|R2',
                             'other-day': f'2026-11-18|{absent}|R1'}
    fetcher._identity_missed['conflict'] = f'2026-11-17|{absent}|R9'
    fresh = copy.deepcopy(ALLRACING)
    fresh['dates'][0]['sections'][0]['meetings'][0] = {
        'name': listed_name, 'regionName': 'Australia', 'events': events}
    fetcher.api_session.api['AllRacing/2026-11-17'] = fresh
    other_plan = dict(plan, venue='Kyneton', slug='kyneton')
    now[0] += 300
    with race_page_plan('2026-11-17', other_plan):
        fetcher._write_odds_sidecar(RACE, '<title>Kyneton Race 1</title>')
        fetcher._write_odds_sidecar(RACE, '<title>Kyneton Race 1</title>')
    assert (f'2026-11-17|{absent}|R1' not in fetcher.identity_missed) is clears
    assert f'2026-11-18|{absent}|R1' in fetcher.identity_missed
    assert f'2026-11-17|{absent}|R9' in fetcher.identity_missed
    fetcher._identity_missed.clear()
    horses = lambda price: [{'market_win_odds': price, 'market_place_odds': price} for _ in range(5)]
    payload = {'meetings': [{'region': 'AU', 'date': '2026-11-17', 'venue': v} for v in (absent, 'Kyneton')],
               'races': {f'2026-11-17|{v}': {'races_by_analyst': {'auto': [
                   {'race_number': 1, 'horses': horses(price)}]}} for v, price in [(absent, None), ('Kyneton', 3)]}}
    issues, unopened = split_unopened_markets(payload, identity_missed=fetcher.identity_missed)
    assert bool(unopened) is clears
    assert bool(issues) is not clears

@pytest.mark.parametrize('other_first', [False, True])
def test_i395_unverified_page_name_survives_other_meeting_and_races(tmp_path, monkeypatch, other_first):
    from au_horse_meetings import race_page_plan
    fetcher, plan, html = _named_case('Kensington', 'Randwick-Kensington', 'Randwick-Kensington', 'kensington')
    plan['races'] = ['3475113', '3475114']
    monkeypatch.setattr(H, 'odds_sidecar_path', lambda _url: tmp_path / 'odds.json')
    other = dict(plan, venue='Kyneton', slug='kyneton')
    def grab_other():
        with race_page_plan('2026-11-17', other):
            fetcher._write_odds_sidecar(RACE, '<title>Kyneton Race 1</title>')
    if other_first:
        grab_other()
    with race_page_plan('2026-11-17', plan):
        fetcher._write_odds_sidecar(RACE, html)
        fetcher._write_odds_sidecar(RACE.replace('3475113', '3475114'), html.replace('Race 1', 'Race 2'))
    if not other_first:
        grab_other()
    assert set(fetcher.identity_missed) >= {'2026-11-17|Randwick-Kensington|R1', '2026-11-17|Randwick-Kensington|R2'}
