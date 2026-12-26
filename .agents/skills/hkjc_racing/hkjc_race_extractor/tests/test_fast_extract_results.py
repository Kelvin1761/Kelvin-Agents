"""賽果抽取：中途一場取消唔可以令之後嘅場次全部冇抓（2026-11-14 沙田 R6 取消，R7–R11 漏抓）。"""
import sys
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import fast_extract_results as fer  # noqa: E402


CARDS = {n: {str(i): f"R{n}馬{i}" for i in range(1, 4)} for n in range(1, 15)}


def fake_fetch(cancelled, last):
    def fetch(date, race, venue):
        if race > last:
            return None
        return {"racedate": date, "venue": venue, "race_no": race, "results": [] if race in cancelled else [
            {"pos": str(n), "horse_no": str(n), "horse_name": f"R{race}馬{n}"} for n in range(1, 4)]}
    return fetch


def _root_with_meeting(tmp_path, day="2026-12-26", venue="ShaTin"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hkjc_daily_auto" / "tests"))
    from verified_fixture import write_card
    meeting = tmp_path / "root" / f"{day}_{venue}"
    meeting.mkdir(parents=True)
    for n in (1, 2):
        write_card(meeting, n, {"1": f"R{n}馬1", "2": f"R{n}馬2"})
    (meeting / "Extraction_Readiness.json").write_text(
        f'{{"meeting_date": "{day}", "expected_races": 2, "races": [{{"race": 1}}, {{"race": 2}}]}}')
    return meeting


def test_cli_partial_without_venue_and_output_elsewhere(tmp_path, monkeypatch):
    """覆核情境：省略場地直接加 --partial、輸出去賽日資料夾以外，都要搵返正式賽日資料夾嘅排位表。"""
    import types
    meeting = _root_with_meeting(tmp_path)
    check = fer._verifier()
    monkeypatch.setattr(check, "default_root", lambda: tmp_path / "root")
    monkeypatch.setitem(sys.modules, "hkjc_live_results", types.SimpleNamespace(race_starts=lambda folder: {}))
    seen = {}
    monkeypatch.setattr(fer, "extract_partial", lambda date, venue, **kw: seen.update(date=date, venue=venue, **kw) or {})
    out = tmp_path / "elsewhere" / "out.json"
    assert fer.main(["2026/12/26", str(out), "--partial"]) == 0
    assert seen["date"] == "2026-12-26" and seen["venue"] == "Unknown"
    assert set(seen["cards"]) == {1, 2} and seen["max_races"] == 2
    assert fer.meeting_folder(out, "2026-12-26", "沙田", root=tmp_path / "root") == meeting
    assert fer.meeting_folder(out, "2026-12-26", "HappyValley", root=tmp_path / "root") == out.parent


def test_cli_full_day_output_elsewhere_reads_official_racecards(tmp_path, monkeypatch):
    meeting = _root_with_meeting(tmp_path)
    check = fer._verifier()
    monkeypatch.setattr(check, "default_root", lambda: tmp_path / "root")
    seen = {}
    monkeypatch.setattr(fer, "extract_meeting", lambda date, venue, **kw: seen.update(kw) or {"1": {}, "2": {}})
    out = tmp_path / "elsewhere" / "out.json"
    assert fer.main(["2026-12-26", str(out), "ShaTin"]) == 0
    assert seen["max_races"] == 2 and set(seen["cards"]) == {1, 2}
    assert out.exists() and not (meeting / "out.json").exists()


def test_cancelled_race_is_skipped_not_the_end():
    calls = []

    def fetch(date, race, venue):
        calls.append(race)
        return fake_fetch({6}, 11)(date, race, venue)

    # 冇可信取消證據，R6 只可以當未齊；之後場次照抓，唔交付全日
    with pytest.raises(RuntimeError, match=r"\[6\]"):
        fer.extract_meeting("2026-11-14", "ShaTin", fetch=fetch, max_races=11, pause=0, cards=CARDS)
    assert calls == list(range(1, 12))


def test_stops_at_known_meeting_size():
    calls = []

    def fetch(date, race, venue):
        calls.append(race)
        return fake_fetch(set(), 9)(date, race, venue)

    races = fer.extract_meeting("2026-11-18", "HappyValley", fetch=fetch, max_races=9, pause=0, cards=CARDS)
    assert len(races) == 9 and calls == list(range(1, 10))


def test_unknown_venue_and_slash_date_follow_the_page():
    """CLI 可以唔講場地、日期用斜線；身份照用頁面自己寫嘅，再逐場核對。"""
    def fetch(date, race, venue):
        assert date == "2026-11-18"
        return dict(fake_fetch(set(), 2)(date, race, venue), venue="跑馬地")

    assert len(fer.extract_meeting("2026/11/18", "Unknown", fetch=fetch, max_races=2, pause=0, cards=CARDS)) == 2


def test_missing_racecard_never_completes():
    with pytest.raises(RuntimeError):
        fer.extract_meeting("2026-11-18", "HappyValley", fetch=fake_fetch(set(), 1), max_races=1, pause=0)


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
            '</table>'
            '<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead>'
            '<tbody><tr><td>獨贏</td><td>12</td><td>49.00</td></tr></tbody></table></div>')
    monkeypatch.setattr(fer.cffi_requests, "get", lambda *a, **k: SimpleNamespace(status_code=200, text=html))
    assert fer.extract_race_data("2026-12-16", 1, "ShaTin", evidence_dir=tmp_path) is None
    assert not list(tmp_path.iterdir())
    truncated = html.replace('</table>', '<tr><td>2</td><td>5</td><td>截斷</td></tr></table>', 1)
    monkeypatch.setattr(fer.cffi_requests, "get", lambda *a, **k: SimpleNamespace(status_code=200, text=truncated))
    assert fer.extract_race_data("2026-12-16", 1, "HappyValley", evidence_dir=tmp_path) is None
    monkeypatch.setattr(fer.cffi_requests, "get", lambda *a, **k: SimpleNamespace(status_code=200, text=html))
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
