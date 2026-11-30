"""shrunk_edge shadow arm（EXP-20261201-09）：edge／EV 用 blended_prob 重新計，同 live 一樣嘅數據門檻。"""
import sqlite3
from datetime import datetime, timezone

import pytest

from tennis_wc.select import featured, featured_shadow as S

NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def cand(pid, mid, raw_edge=0.15, fair=0.50, blended=0.58, odds=2.0, data_ok=True,
         market_key="first_set_winner_1"):
    return featured.Candidate(
        prop_id=pid, match_id=mid, market_key=market_key, selection="A", match_label=f"M{mid}",
        start_time_utc="2026-12-02T10:00:00Z", odds=odds, edge=raw_edge, ev=0.2, model_prob=(fair or 0.5) + raw_edge,
        blended_prob=blended, fair_prob=fair, data_ok=data_ok)


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, result_status TEXT, actual_value REAL)")
    return c


def test_candidate_defaults_unchanged_for_other_callers():
    c = featured.Candidate(1, 1, "m", "A", "x", "t", 2.0, 0.1, 0.1, 0.6)
    assert (c.blended_prob, c.fair_prob, c.data_ok) == (None, None, None)


def test_arm_registered_with_label():
    arm = S.ARMS["shrunk_edge"]
    assert arm.experiment == "EXP-20261201-09" and arm.shrunk_edge
    assert S.ARM_LABELS["shrunk_edge"] == "用收縮後機率揀注（edge／EV 用 blended_prob 計）"


def test_recomputes_edge_ev_and_drops_nonpositive_shrunk_edge():
    keep = cand(1, 1, fair=0.50, blended=0.60, odds=2.0)
    weak = cand(2, 2, raw_edge=0.2, fair=0.50, blended=0.52, odds=2.0)       # 收縮後 edge 0.02 < min_edge
    neg = cand(3, 3, raw_edge=0.2, fair=0.50, blended=0.49, odds=2.0)         # 收縮後 edge < 0
    out = S.shrunk_candidates([keep, weak, neg])
    assert [c.prop_id for c in out] == [1]
    assert out[0].edge == pytest.approx(0.10) and out[0].ev == pytest.approx(0.20)
    assert out[0].model_prob == pytest.approx(0.60)


def test_ev_must_be_positive_after_shrink():
    # blended 0.60 × 1.6 − 1 < 0：edge 夠但 EV 唔夠
    assert S.shrunk_candidates([cand(1, 1, fair=0.50, blended=0.60, odds=1.6)]) == []


def test_ranks_by_blended_edge_not_raw(conn):
    a = cand(1, 1, raw_edge=0.30, fair=0.50, blended=0.58)    # raw 大，blended edge 0.08
    b = cand(2, 2, raw_edge=0.10, fair=0.50, blended=0.62)    # raw 細，blended edge 0.12
    added = S.record(conn, "2026-12-02", "21:00", NOW, candidates=[a, b])["shrunk_edge"]
    assert [r["prop_id"] for r in added] == [2, 1]
    assert added[0]["edge"] == pytest.approx(0.12) and added[0]["rank"] == 1


def test_one_per_match_and_cap(conn):
    pool = [cand(i, i, blended=0.58 + i / 1000) for i in range(1, 15)]
    pool.append(cand(99, 14, blended=0.70))                       # 同場第二個，唔會再揀
    added = S.record(conn, "2026-12-02", "21:00", NOW, candidates=pool)["shrunk_edge"]
    assert len(added) == featured.MAX_PER_DAY
    assert len({r["match_id"] for r in added}) == featured.MAX_PER_DAY


def test_data_gate_applied_only_to_this_arm(conn):
    pool = [cand(1, 1, data_ok=False), cand(2, 2, data_ok=None)]
    added = S.record(conn, "2026-12-02", "21:00", NOW, candidates=pool)
    assert added["shrunk_edge"] == []
    assert len(added["no_data_gate"]) == 2                         # 舊規則 arm 唔受門檻影響


def test_missing_blended_or_fair_skipped():
    assert S.shrunk_candidates([cand(1, 1, blended=None), cand(2, 2, fair=None)]) == []
