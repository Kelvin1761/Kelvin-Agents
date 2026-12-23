from nba_engine import featured
from nba_engine.run import analyse
from nba_engine.tests.test_featured_v2 import sidecar


def pick(market, line=9.5, side="over"):
    return {"rule": featured.RULE, "game_tag": "g", "player": "g", "market": market, "stat": market.upper(),
            "ou_line": line, "side": side, "price": 1.9, "edge": .1, "p_model": .6}


def test_only_points_need_the_larger_buffer():
    for market, mu, v2, v3 in (("pts", 8.1, 1, 0), ("pts", 8.0, 1, 1), ("reb", 8.1, 1, 1), ("ast", 9.0, 1, 1), ("reb", 9.1, 0, 0)):
        p = pick(market, side="under")
        cars = {"g": sidecar(p, mu)}
        assert len(featured.v2_day([p], cars)[0]) == v2, (market, mu)
        kept, _, excluded = featured.v3_day([p], cars)
        assert len(kept) == v3, (market, mu, excluded)
        if kept:
            assert kept[0]["rule"] == featured.V3_RULE
    p = pick("pts", side="under")
    assert featured.v3_day([p], {"g": sidecar(p, 8.1)})[2][0]["reason"] == "signed_buffer_below_1.5"


def test_v3_start_keeps_the_whole_v2_card_as_shadow(monkeypatch):
    from nba_engine.report import sidecar as render
    from nba_engine.tests.test_engine import game
    odds, package = game()
    original, alt = pick("pts"), {**pick("reb"), "player": "Alt", "rule": featured.BACKFILL_V2_RULE}
    v2 = {**original, "rule": featured.V2_RULE}
    monkeypatch.setattr(featured, "game_pick", lambda *a, **k: original)
    monkeypatch.setattr(featured, "v2_day", lambda picks, cars: ([v2], picks, []))
    monkeypatch.setattr(featured, "v3_day", lambda picks, cars: ([], picks, [{"reason": "signed_buffer_below_1.5"}]))
    monkeypatch.setattr(featured, "backfill_pick", lambda *a, v3=False, **k: alt if v3 else None)
    package["meta"]["date"] = "2026-12-23"
    _, _, _, old = analyse(odds, package, paused="test")
    assert old["featured"] == v2 and "featured_v2_shadow" not in old
    package["meta"]["date"] = "2026-12-24"
    legs, _, _, new = analyse(odds, package, paused="test")
    side = render("", odds, package, legs, [], None, new)
    assert side["featured"] == [] and side["featured_backfill"] == [alt]
    assert side["featured_v2_shadow"] == [v2] and side["featured_v2_backfill_shadow"] == []


def test_activation_uses_the_sydney_game_day():
    day = lambda raw, odds=None: featured.sydney_day(odds or {}, {"meta": {"date": raw}})
    assert day("2026-12-23T00:30Z") == "2026-12-23"
    assert day("2026-12-23T23:30Z") == day("2026-12-24T00:30Z") == "2026-12-24"
    assert day("2026-12-23T00:30Z", {"target_analysis_date": "2026-12-24"}) == "2026-12-24"
