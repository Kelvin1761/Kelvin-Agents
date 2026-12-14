from nba_engine.featured_strategy_shadow import select_balanced, select_buffer, signed_buffer


def test_buffer_direction_ratio_and_missing():
    pick = {"game_tag": "A_B", "player": "P", "market": "ast", "ou_line": 4.5, "side": "under"}
    leg = {"player": "P", "market": "ast", "line": 5, "probability_model_id": "nba_engine:ms2m3:v1",
           "minutes_ratio_m3": 0.8, "explain": {"expect": {"mu": 5}}}
    assert signed_buffer(pick, [leg]) == 0.5
    assert signed_buffer({**pick, "side": "over"}, [leg]) == -0.5
    assert signed_buffer(pick, [leg, leg]) is None
    retained, unknown = select_buffer([pick, {**pick, "game_tag": "C_D"}], {"A_B": {"legs": [leg]}})
    assert len(retained) == len(unknown) == 1


def test_balanced_uses_both_sides_and_caps_one_per_game():
    def pair(player, p, price=2.0):
        return [{"player": player, "market": "pts", "line": 9.5, "side": side,
                 "p_final": prob, "price": price} for side, prob in (("over", p), ("under", 1-p))]
    sidecars = {"A_B": {"two_way_legs": pair("One", .65) + pair("Two", .6)},
                "C_D": {"two_way_legs": pair("Three", .35)},
                "E_F": {"two_way_legs": pair("Four", .9, 2.31)}}
    picks = select_balanced(sidecars, 2)
    assert [(p["game_tag"], p["player"], p["side"]) for p in picks] == [("A_B", "One", "over"), ("C_D", "Three", "under")]
    assert select_balanced(sidecars, 0) == []
    assert select_balanced({"A_B": {"two_way_legs": pair("One", .7)[:1]}}, 1) == []
