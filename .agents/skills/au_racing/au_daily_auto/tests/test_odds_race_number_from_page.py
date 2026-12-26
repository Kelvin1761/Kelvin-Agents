"""早更影賠率／市場移動：場次一定要由頁面讀，唔可以用 raceId 喺對應表嘅位置。

2026-11-21 Ascot／Cranbourne／Kembla Grange 嘅 raceId 清單亂序（Cranbourne 第一個 ID 係 Race 2），
`enumerate(meta["races"], 1)` 令 R1 攞咗 R2 嘅賠率，落注單印錯價、市場移動警號亂報。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

DAILY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DAILY))
sys.path.insert(0, str(DAILY.parent))
import au_daily_schedule as S  # noqa: E402
import claw_sportsbet_form as C  # noqa: E402


class _Log:
    def __init__(self):
        self.data, self.steps = {}, []

    def step(self, *a, **k):
        self.steps.append((a, k))

    def warn(self, *a, **k):
        pass


def _pages(tmp_path, monkeypatch, order):
    """建 cache：raceId r{n} 嘅頁係 Race n，賠率 = n（贏）／n/2（位）。對應表用 `order` 次序。"""
    cache = tmp_path / "cache"
    cache.mkdir()
    for n in order:
        page = cache / f"r{n}.html"
        page.write_text(f"<html><head><title>Cranbourne Race {n}</title></head><body></body></html>")
        page.with_suffix(".odds.json").write_text(json.dumps(
            {"odds": {"1": {"Sportsbet-FixedWin": float(n), "Sportsbet-FixedPlace": n / 2}}}))
    monkeypatch.setattr(C.SportsbetFormFetcher, "_cache_path",
                        lambda self, url: cache / f"{url.rstrip('/').split('/')[-1]}.html")
    monkeypatch.setattr(S, "load_mapping", lambda: {"K": {"meetingId": "1", "races": [f"r{n}" for n in order]}})


def test_page_race_number_reads_title():
    assert C.page_race_number("<title>Kembla Grange Race 10</title>") == 10
    assert C.page_race_number("<title>Flemington Race 7</title>") == 7
    assert C.page_race_number("<html>no title</html>") is None


def test_odds_snapshot_keyed_by_page_race_not_list_position(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[2, 3, 1])          # 同 Cranbourne 一樣：第一個 ID 係 Race 2
    folder = tmp_path / "2026-11-21 Cranbourne Race 1-3"
    folder.mkdir()
    assert S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh") == 3
    hist = json.loads((folder / S.ODDS_HISTORY).read_text())
    for race in ("1", "2", "3"):
        (prices,) = hist[race].values()
        assert prices["1"][0] == str(float(race)), (race, prices)   # Race N 嘅價係 N


def test_unreadable_race_number_is_skipped_not_guessed(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[1, 2])
    (tmp_path / "cache" / "r2.html").write_text("<html>title missing</html>")
    folder = tmp_path / "m"
    folder.mkdir()
    assert S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh") == 1
    assert set(json.loads((folder / S.ODDS_HISTORY).read_text())) == {"1"}


def test_market_drift_compares_the_same_race(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[2, 1])
    folder = tmp_path / "m"
    folder.mkdir()
    monkeypatch.setattr(S, "top_picks_snapshot", lambda folder, depth=2: {1: [(1, 1, "A")], 2: [(1, 1, "B")]})
    # 分析時：Race 1 #1 = 1.0、Race 2 #1 = 2.0 —— 同頁面而家嘅價一樣，所以唔應該有警號
    monkeypatch.setattr(S, "market_odds_from_formguide", lambda folder, race: {1: float(race)})
    assert S.market_drift(_Log(), folder, "K") == []


# ---------------------------------------------------------------- 入錯場嘅快照（odds_quality 統一判斷）
import au_betting as B  # noqa: E402
import odds_quality as Q  # noqa: E402


def _card(folder, race, numbers):
    lines = "\n".join(f"{n}. Horse {n} ({n})" for n in numbers)
    (folder / f"11-21 Race {race} Racecard.md").write_text(f"# Race {race}\n{lines}\n")


def _p(**prices):
    return {k.lstrip("n"): [str(w), str(round(w / 3, 2))] for k, w in prices.items()}


def test_outside_field_is_hard_evidence_with_one_late_scratching_allowed():
    field = {1, 2, 3, 4, 5}
    assert Q.outside_field(_p(n1=2.0, n2=3.0, n6=9.0), field) is None            # 1 匹（可能遲退出）唔算
    assert "唔喺出賽名單" in Q.outside_field(_p(n1=2.0, n7=3.0, n8=9.0), field)
    assert Q.outside_field(_p(n1=2.0, n9=3.0, n8=9.0), None) is None              # 冇 Racecard 唔判


def test_price_match_to_other_race_is_only_soft_evidence():
    ref1 = _p(n1=2.0, n2=4.0, n3=6.0, n4=8.0, n5=10.0)
    ref2 = _p(n1=21.0, n2=61.0, n3=71.0, n4=9.0, n5=5.0)
    snap = _p(n1=21.0, n2=61.0, n3=71.0, n4=9.0, n5=5.0)      # 寫喺 R1，但其實係 R2 嘅價
    why = Q.snapshot_problem(snap, 1, field={1, 2, 3, 4, 5}, references={"1": ref1, "2": ref2})
    assert why and "似 R2" in why
    assert Q.outside_field(snap, {1, 2, 3, 4, 5}) is None       # 軟證據唔會令佢被自動跳過


def test_betting_skips_snapshot_with_runners_outside_the_field(tmp_path):
    _card(tmp_path, 1, [1, 2, 3, 4, 5])
    hist = {"1": {"2026-11-21T00:30:29|analysis": _p(n1=2.6, n2=2.25, n3=6.0),
                  "2026-11-21T11:40:29|morning-refresh": _p(n1=21.0, n2=61.0, n6=3.0, n7=4.0, n8=5.0),
                  "2026-11-21T10:14:04|morning-rebuild": _p(n1=2.5, n2=2.3, n3=6.0)}}
    (tmp_path / "odds_history.json").write_text(json.dumps(hist))
    when, prices = B.odds_at(tmp_path, 1, "last")
    assert when.endswith("morning-rebuild") and prices[1][0] == "2.5"


def test_refresh_does_not_write_a_snapshot_that_does_not_fit_the_field(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[1])
    folder = tmp_path / "m"
    folder.mkdir()
    _card(folder, 1, [7, 8, 9, 10])                              # 頁面賠率 #1–#3 全部唔喺名單
    (tmp_path / "cache" / "r1.odds.json").write_text(json.dumps({"odds": {
        str(n): {"Sportsbet-FixedWin": 2.0 + n, "Sportsbet-FixedPlace": 1.5} for n in (1, 2, 3)}}))
    log = _Log()
    warned = []
    log.warn = lambda msg, *a, **k: warned.append(msg)
    assert S.record_odds_from_cache(log, folder, "K", "morning-refresh") == 0
    assert not (folder / S.ODDS_HISTORY).exists() and not (folder / "Odds.json").exists() and warned


def test_healthcheck_reports_misfiled_snapshot_for_today(tmp_path):
    import au_healthcheck as H
    folder = tmp_path / "2026-11-21 Cranbourne Race 1-1"
    folder.mkdir()
    _card(folder, 1, [1, 2, 3, 4, 5])
    (folder / "odds_history.json").write_text(json.dumps({"1": {
        "2026-11-20T22:00:00|analysis": _p(n1=2.6, n2=2.25, n3=6.0),
        "2026-11-21T11:40:29|morning-refresh": _p(n1=21.0, n6=3.0, n7=4.0, n8=5.0)}}))
    issues = H.local_quality_issues("2026-11-21", root=tmp_path, require_morning=False)
    assert any("疑似入錯場" in i for i in issues)


def test_refresh_appends_odds_and_pairs_scoring(tmp_path, monkeypatch):
    import os
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from types import SimpleNamespace
    sys.path.insert(0, str(DAILY.parent / "au_wong_choi_auto" / "scripts"))
    import au_benter_stage2 as stage
    _pages(tmp_path, monkeypatch, order=[1, 2])
    folder = tmp_path / "2026-12-18 Cranbourne Race 1-2"
    folder.mkdir()
    tz = ZoneInfo("Australia/Sydney")
    for n, hour in [(1, 9), (2, 8)]:
        stamp = datetime(2026, 12, 18, hour, 0, tzinfo=tz).timestamp()
        os.utime(tmp_path / "cache" / f"r{n}.html", (stamp, stamp))
        os.utime(tmp_path / "cache" / f"r{n}.odds.json", (stamp, stamp))
    snapdir = folder / "_prediction_snapshots" / "early"
    snapdir.mkdir(parents=True)
    (snapdir / "manifest.json").write_text(json.dumps({"created_at": "2026-12-18T02:30:00+11:00"}))
    (snapdir / "Race_1_Auto_Scoring.csv").write_text("test")
    assert S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh") == 2
    path = folder / "Odds.json"
    evidence = stage.load_sb_evidence(path)
    quote = stage.select_sb_quote(evidence, race_start=datetime(2026, 12, 18, 12, tzinfo=tz), meeting_day="2026-12-18")
    assert quote["captured_at"] == datetime(2026, 12, 18, 9, tzinfo=tz)
    assert set(quote["races"]) == {"1"}
    assert evidence["document"]["snapshots"][0]["oldest_page_at"] == quote["captured_at"].isoformat()
    core = SimpleNamespace(SNAPSHOT_DIRS=("_prediction_snapshots",), load_prediction_rows=lambda *args: ["ok"])
    assert stage.select_sb_scoring_snapshot(core, folder, quote["captured_at"], datetime(2026, 12, 18, 10, 30, tzinfo=tz))[0] == snapdir
    S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh")
    assert len(json.loads(path.read_text())["snapshots"]) == 1


def test_refresh_preserves_corrupt_odds(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[1])
    folder = tmp_path / "2026-12-18 Cranbourne Race 1-1"
    folder.mkdir()
    path = folder / "Odds.json"
    path.write_text("{")
    log = _Log()
    warnings = []
    log.warn = warnings.append
    assert S.record_odds_from_cache(log, folder, "K", "morning-refresh") == 1
    assert path.read_text() == "{" and warnings


def test_old_sidecar_does_not_become_new_quote(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[1])
    side = tmp_path / "cache" / "r1.odds.json"
    data = json.loads(side.read_text())
    data["captured_at"] = "2020-01-01T00:00:00+00:00"
    side.write_text(json.dumps(data))
    folder = tmp_path / "2026-12-18 Cranbourne Race 1-1"
    folder.mkdir()
    assert S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh") == 0
    assert not (folder / S.ODDS_HISTORY).exists()
    assert not (folder / "Odds.json").exists()


def test_malformed_sidecar_time_cannot_write_history(tmp_path, monkeypatch):
    _pages(tmp_path, monkeypatch, order=[1])
    side = tmp_path / "cache" / "r1.odds.json"
    data = json.loads(side.read_text())
    data["captured_at"] = "bad"
    side.write_text(json.dumps(data))
    folder = tmp_path / "2026-12-18 Cranbourne Race 1-1"
    folder.mkdir()
    assert S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh") == 0
    assert not (folder / S.ODDS_HISTORY).exists()


def test_cache_reader_does_not_check_sidecar_capture_time(tmp_path):
    """An old API sidecar survives a failed refresh and remains readable as odds."""
    page = tmp_path / "race.html"
    page.write_text('<title>Cranbourne Race 1</title>')
    page.with_suffix('.odds.json').write_text(json.dumps({
        'captured_at': '2020-01-01T00:00:00+00:00',
        'odds': {'1': {'Sportsbet-FixedWin': 3.0}},
    }))
    assert C.cached_page_odds(page) == {1: {'Sportsbet-FixedWin': 3.0}}


def _quote(n):
    return (n, {"meta": {"odds": {"1": {"Sportsbet-FixedWin": 2.0, "Sportsbet-FixedPlace": 1.2}}}}, None)


def test_partial_refresh_never_replaces_fuller_snapshot(tmp_path):
    import pytest
    args = (tmp_path, "2026-12-18", "Cranbourne")
    assert C._write_odds_snapshot([_quote(1), _quote(2)], *args, captured_at="2026-12-18T08:00:00+11:00")
    with pytest.raises(ValueError, match="少過"):
        C._write_odds_snapshot([_quote(1)], *args, captured_at="2026-12-18T09:00:00+11:00")
    # 同一時間唔可以有兩張唔同嘅快照（讀者會當證據不明而成場作廢）
    assert C._write_odds_snapshot([_quote(1), _quote(2), _quote(3)], *args,
                                  captured_at="2026-12-18T08:00:00+11:00") == 0
    assert C._write_odds_snapshot([_quote(1), _quote(2), _quote(3)], *args,
                                  captured_at="2026-12-17T21:00:00+00:00") == 0   # 同一刻，另一種寫法
    assert len(json.loads((tmp_path / "Odds.json").read_text())["snapshots"]) == 1


def test_later_sidecar_time_is_used(tmp_path, monkeypatch):
    import os
    from datetime import datetime
    _pages(tmp_path, monkeypatch, order=[1])
    side = tmp_path / "cache" / "r1.odds.json"
    data = json.loads(side.read_text())
    data["captured_at"] = "2026-12-18T10:35:00+11:00"
    side.write_text(json.dumps(data))
    early = datetime.fromisoformat("2026-12-18T09:00:00+11:00").timestamp()
    for path in (side, tmp_path / "cache" / "r1.html"):
        os.utime(path, (early, early))
    folder = tmp_path / "2026-12-18 Cranbourne Race 1-1"
    folder.mkdir()
    S.record_odds_from_cache(_Log(), folder, "K", "morning-refresh")
    (snap,) = json.loads((folder / "Odds.json").read_text())["snapshots"]
    assert datetime.fromisoformat(snap["captured_at"]) == datetime.fromisoformat("2026-12-18T10:35:00+11:00")


def test_analysis_snapshot_preserves_cached_topn(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    _pages(tmp_path, monkeypatch, order=[1])
    side = tmp_path / 'cache' / 'r1.odds.json'
    data = json.loads(side.read_text())
    data.update({'captured_at': datetime.now(timezone.utc).isoformat(),
                 'topn': {'1': {'top2': 2.2}}})
    side.write_text(json.dumps(data))
    folder = tmp_path / '2026-12-18 Cranbourne Race 1-1'
    folder.mkdir()
    assert S.record_odds_from_cache(_Log(), folder, 'K', 'analysis') == 1
    snap = json.loads((folder / 'Odds.json').read_text())['snapshots'][0]
    assert snap['topn']['1']['1']['top2'] == 2.2
    assert snap['topn_captured_at']['1'] == data['captured_at']
