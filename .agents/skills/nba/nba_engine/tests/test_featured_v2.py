from nba_engine.featured import V2_RULE, v2_day


def pick(tag, edge=0.1, side="over", line=9.5):
    return {"rule": "nba-featured-ou-v1", "game_tag": tag, "player": tag,
            "market": "pts", "ou_line": line, "side": side, "edge": edge,
            "p_model": 0.6}


def sidecar(p, mu):
    return {"legs": [{"player": p["player"], "market": p["market"], "line": 10,
                      "probability_model_id": "nba_engine:ms2:test", "minutes_ratio": 1.0,
                      "explain": {"expect": {"mu": mu}}}]}


def test_direction_disagreement_including_sharpe_case():
    p = pick("Sharpe")
    selected, shadow, excluded = v2_day([p], {"Sharpe": sidecar(p, 10)})
    assert selected == [] and shadow == [p]
    assert excluded[0]["reason"] == "median_direction_mismatch"


def test_no_replacement_after_v1_daily_cap_and_shadow_is_v1():
    picks = [pick(str(i), edge=0.2 - i * 0.01) for i in range(11)]
    sidecars = {p["game_tag"]: sidecar(p, 12) for p in picks}
    sidecars["0"] = sidecar(picks[0], 10)
    selected, shadow, excluded = v2_day(picks, sidecars)
    assert len(shadow) == 10 and len(selected) == 9
    assert all(p["game_tag"] != "10" for p in selected)
    assert all(p["rule"] == "nba-featured-ou-v1" for p in shadow)
    assert selected[0]["rule"] == V2_RULE and selected[0]["median"] is not None
    assert len(excluded) == 1


def test_missing_input_is_unknown_and_under_probability_is_over_probability():
    missing, under = pick("missing"), pick("under", side="under")
    selected, _, excluded = v2_day([missing, under], {"under": sidecar(under, 7)})
    assert excluded[0]["reason"] == "unknown"
    assert selected[0]["mu"] == 7 and selected[0]["p_over_model"] == 0.4


def test_buffer_threshold():
    p = pick("small")
    _, _, excluded = v2_day([p], {"small": sidecar(p, 9.8)})
    assert excluded[0]["reason"] == "signed_buffer_below_0.5"


def test_missing_minutes_ratio_is_unknown():
    p = pick("unknown_ratio")
    data = sidecar(p, 12)
    data["legs"][0]["minutes_ratio"] = None
    selected, _, excluded = v2_day([p], {p["game_tag"]: data})
    assert not selected and excluded[0]["reason"] == "unknown"


def test_model_minutes_ratio_never_falls_back_to_another_model():
    p = pick("model")
    data = sidecar(p, 12)
    leg = data['legs'][0]
    leg.update(probability_model_id='nba_engine:ms2m3:test', minutes_ratio_m2=1.0)
    from nba_engine.featured_strategy_shadow import signed_buffer
    assert signed_buffer(p, data["legs"]) is None
    selected, _, excluded = v2_day([p], {'model': data})
    assert not selected and excluded[0]['reason'] == 'unknown'
    leg['minutes_ratio_m3'] = 1.0
    assert len(v2_day([p], {'model': data})[0]) == 1
    leg.update(probability_model_id='nba_engine:ms2m2:test', minutes_ratio_m2=None)
    assert v2_day([p], {'model': data})[2][0]['reason'] == 'unknown'


def test_backfill_takes_best_edge_that_passes_every_v2_rule(monkeypatch):
    from nba_engine import featured
    base = dict(market="pts", stat="PTS", ou_line=9.5, price=1.9, team="X", side="over", p_model=.6)
    pool = [{**base, "player": "Unknown", "edge": .13}, {**base, "player": "Good", "edge": .08},
            {**base, "player": "Lower", "edge": .06}, {**base, "player": "Small", "edge": .04},
            {**base, "player": "Dear", "edge": .2, "price": 9.0}]
    monkeypatch.setattr(featured, "candidates", lambda *a: pool)
    monkeypatch.setattr(featured, "v2_day", lambda picks, sidecars: (
        ([], picks, [{"reason": "unknown"}]) if picks[0]["player"] == "Unknown" else ([{**picks[0], "rule": featured.V2_RULE}], picks, [])))
    pick = featured.backfill_pick({}, [], [])
    assert pick["player"] == "Good" and pick["rule"] == featured.BACKFILL_RULE
    pool[:] = [pool[0], pool[3], pool[4]]
    assert featured.backfill_pick({}, [], []) is None
