"""賽果抽取：中途一場取消唔可以令之後嘅場次全部冇抓（2026-11-14 沙田 R6 取消，R7–R11 漏抓）。"""
import sys
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import fast_extract_results as fer  # noqa: E402


def fake_fetch(cancelled, last):
    def fetch(date, race, venue):
        if race > last:
            return None
        return {"race_no": race, "results": [] if race in cancelled else [{"pos": "1"}]}
    return fetch


def test_cancelled_race_is_skipped_not_the_end():
    races = fer.extract_meeting("2026-11-14", "ShaTin", fetch=fake_fetch({6}, 11), pause=0)
    assert sorted(map(int, races)) == [1, 2, 3, 4, 5, 7, 8, 9, 10, 11]


def test_checks_bounded_range_when_race_does_not_exist():
    calls = []

    def fetch(date, race, venue):
        calls.append(race)
        return fake_fetch(set(), 9)(date, race, venue)

    races = fer.extract_meeting("2026-11-18", "HappyValley", fetch=fetch, pause=0)
    assert len(races) == 9 and calls == list(range(1, 13))


def test_page_identity_uses_active_header_not_other_dates_in_menu():
    soup = fer.BeautifulSoup('<div class="raceMeeting_select">賽事日期: 16/12/2026 跑馬地 20/12/2026</div>'
                              '<div class="race_tab">第 1 場 (277)</div>', 'html.parser')
    assert fer._page_identity(soup, "2026-12-16", 1, "HappyValley") == "跑馬地"
    assert fer._page_identity(soup, "2026-12-16", 1, "ShaTin") is None
    assert fer._page_identity(soup, "2026-12-20", 1, "HappyValley") is None
    assert fer._page_identity(soup, "2026-12-16", 2, "HappyValley") is None


def test_dividends_do_not_use_odds_or_mix_winners():
    html = ('<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead>'
            '<tbody><tr><td>獨贏</td><td>12</td><td>49.00</td></tr></tbody></table></div>')
    results = [{"horse_no": "12", "pos": "1", "win_odds": "4.9"}]
    assert fer._verified_dividends(html, results)["WIN"][0]["dividend_hkd_per_10"] == 49
    assert not fer._verified_dividends("", results)
    assert not fer._verified_dividends(html.replace("49.00", "退款"), results)
    assert not fer._verified_dividends(html.replace(">12<", ">5<"), results)
    dead_heat = [{"horse_no": n, "pos": "1 平頭馬"} for n in ("12", "5")]
    assert not fer._verified_dividends(html, dead_heat)
    both = html.replace("</tbody>", "<tr><td>5</td><td>20.50</td></tr></tbody>")
    assert len(fer._verified_dividends(both, dead_heat)["WIN"]) == 2


def test_each_exotic_dividend_must_match_official_podium():
    html = ('<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead>'
            '<tbody><tr><td>獨贏</td><td>12</td><td>49.00</td></tr>'
            '<tr><td>連贏</td><td>1,12</td><td>190.00</td></tr>'
            '<tr><td>位置Q</td><td>5,12</td><td>5.00</td></tr>'
            '<tr><td>三重彩</td><td>12,1,5</td><td>490.00</td></tr></tbody></table></div>')
    finish = [{"horse_no": no, "pos": pos} for pos, no in enumerate(("12","1","5"),1)]
    assert set(fer._verified_dividends(html, finish)) == {"WIN", "QIN", "TCE"}
    assert set(fer._verified_dividends(html.replace("12,1,5", "1,12,5"), finish)) == {"WIN", "QIN"}


def test_official_payload_and_short_rows_are_recheckable(tmp_path, monkeypatch):
    import hashlib
    import gzip
    from types import SimpleNamespace
    cells = "".join(f"<td>{v}</td>" for v in ["1", "12", "馬名(A123)"] + ["x"] * 9)
    html = ('<div class="raceMeeting_select">賽事日期: 16/12/2026 跑馬地</div>'
            '<div class="race_tab">第 1 場 (277)</div><table class="f_tac"><tr><th>名次</th></tr>'
            f'<tr>{cells}</tr><tr><td>退出</td><td>3</td><td>退出馬</td></tr>'
            '<tr><td>2</td><td>5</td><td>截斷</td></tr></table>'
            '<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead>'
            '<tbody><tr><td>獨贏</td><td>12</td><td>49.00</td></tr></tbody></table></div>')
    monkeypatch.setattr(fer.cffi_requests, "get", lambda *a, **k: SimpleNamespace(status_code=200, text=html))
    assert fer.extract_race_data("2026-12-16", 1, "ShaTin", evidence_dir=tmp_path) is None
    assert not list(tmp_path.iterdir())
    race = fer.extract_race_data("2026-12-16", 1, "HappyValley", evidence_dir=tmp_path)
    assert race["dividends_verified"] and race["dividends"]["WIN"][0]["dividend_hkd_per_10"] == 49
    assert len(race["results"]) == 2
    assert set(race["results"][0]) == set(race["results"][1])
    assert not race["results"][1]["trainer"]
    sha = hashlib.sha256(html.encode()).hexdigest()
    witness = tmp_path / "_official_results" / f"{sha}.html.gz"
    assert race["result_page_sha256"] == sha
    assert gzip.decompress(witness.read_bytes()) == html.encode()
    fer._retain_result_page(tmp_path, html.encode(), sha)
    assert len(list(witness.parent.iterdir())) == 1
    assert "WIN" in fer._verified_dividends(html, race["results"] + [{"pos": "2", "horse_no": "?"}])
    witness.write_bytes(b"broken")
    assert fer.extract_race_data("2026-12-16", 1, "HappyValley", evidence_dir=tmp_path)["results"]
    assert witness.read_bytes() == b"broken"
    broken = gzip.compress(html.encode())[:10] + b"\x07" * 64
    witness.write_bytes(broken)
    assert fer.extract_race_data("2026-12-16", 1, "HappyValley", evidence_dir=tmp_path)["results"]
    assert witness.read_bytes() == broken


def test_cli_uses_page_venue_and_normalizes_date(tmp_path, monkeypatch):
    import json
    import runpy
    from types import SimpleNamespace
    rows = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in [str(n), str(n), f'馬{n}(A12{n})'] + ['x'] * 9) + '</tr>' for n in (1, 2, 3))
    html = ('<div class="raceMeeting_select">賽事日期: 23/12/2026 跑馬地</div>'
            '<div class="race_tab">第 1 場 (277)</div><table class="f_tac"><tr><th>名次</th></tr>' + rows + '</table>')
    monkeypatch.setattr(fer.cffi_requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, text=html))
    monkeypatch.setattr(fer.time, 'sleep', lambda _: None)
    target = tmp_path / 'batch' / 'full_day_results.json'
    monkeypatch.setattr(sys, 'argv', ['fast_extract_results.py', '2026/12/23', str(target)])
    runpy.run_path(fer.__file__, run_name='__main__')
    result = json.loads(target.read_text())
    assert result['1']['venue'] == 'HappyValley'
    assert result['1']['racedate'] == '2026-12-23'


def test_cli_reports_canonical_output_and_empty_is_normal(tmp_path, monkeypatch, capsys):
    import runpy
    from types import SimpleNamespace
    rows = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in [str(n), str(n), f'馬{n}(A12{n})'] + ['x'] * 9) + '</tr>' for n in (1, 2, 3))
    html = ('<div class="raceMeeting_select">賽事日期: 23/12/2026 跑馬地</div>'
            '<div class="race_tab">第 1 場 (277)</div><table class="f_tac"><tr><th>名次</th></tr>' + rows + '</table>')
    monkeypatch.setattr(fer.cffi_requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, text=html))
    monkeypatch.setattr(fer.time, 'sleep', lambda _: None)
    target = tmp_path / '全日賽果.json'
    monkeypatch.setattr(sys, 'argv', ['fast_extract_results.py', '2026-12-23', str(target), 'hv'])
    runpy.run_path(fer.__file__, run_name='__main__')
    actual = tmp_path / '2026-12-23_HappyValley_全日賽果.json'
    assert actual.exists() and str(actual) in capsys.readouterr().out
    monkeypatch.setattr(fer.cffi_requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, text=''))
    runpy.run_path(fer.__file__, run_name='__main__')


def test_transient_missing_race_does_not_hide_later_races():
    calls = []
    def fetch(date, race, venue):
        calls.append(race)
        return None if race == 6 else fake_fetch(set(), 8)(date, race, venue)
    with pytest.raises(ValueError, match='R6'):
        fer.extract_meeting('2026-12-20', 'ShaTin', fetch=fetch, max_races=9, pause=0)
    assert calls == list(range(1, 10))


def test_first_race_failure_cannot_publish_partial_day_and_retry_succeeds():
    def fetch(date, race, venue):
        return None if race == 1 else fake_fetch(set(), 9)(date, race, venue)

    with pytest.raises(ValueError, match='R1'):
        fer.extract_meeting('2026-12-23', 'HappyValley', fetch=fetch, pause=0)
    assert len(fer.extract_meeting('2026-12-23', 'HappyValley',
                                   fetch=fake_fetch(set(), 9), pause=0)) == 9
