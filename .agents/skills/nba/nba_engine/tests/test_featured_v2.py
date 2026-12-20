from nba_engine.featured import V2_RULE, v2_day


def pick(tag, edge=0.1, side="over", line=9.5):
    return {"rule": "nba-featured-ou-v1", "game_tag": tag, "player": tag,
            "market": "pts", "ou_line": line, "side": side, "edge": edge,
            "p_model": 0.6}


def sidecar(p, mu):
    return {"legs": [{"player": p["player"], "market": p["market"], "line": 10,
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
