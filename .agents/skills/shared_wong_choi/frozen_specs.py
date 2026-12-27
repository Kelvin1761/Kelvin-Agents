"""各平台登記嘅凍結判決 spec（純資料）。

規則照抄各實驗凍結評估腳本嘅判決式，唔改門檻；要改規則就開新版本 ID，唔准改舊 spec。
未登記嘅測試一律讀成「殘缺：未登記 spec」，唔會顯示 PASS。網球 spec 喺 tennis_wc 自己登記。
"""
from __future__ import annotations

import math

from frozen_verdict import Spec, need

_CI = ("ci95", "ci")


def _exact(field, n):
    """凍結腳本取「頭 N 注」：多咗少咗都唔係登記樣本。"""
    def run(r):
        need(r[field] == n, f"{field} 唔係登記嘅 {n}")
    return run


def _lo_pass(r):
    return r["ci95"][0] > 0


def _three(up, down, mid, field="ci95"):
    return lambda r: up if r[field][0] > 0 else down if r[field][1] < 0 else mid


def _rc(r):
    if r["complete"]:
        need(r["days"] >= 14 and r["n_legs"] >= 10000, "完整判決未夠 14 日／10,000 腿")
    else:
        need(isinstance(r.get("interrupted"), str) and r["interrupted"], "未夠數又冇換模型截止")
    return r["complete"] and r["ci95"][1] < 0


def _f250(r):
    _exact("n_bets", 250)(r)
    need(r["pass"] is False, "中期唔可以 PASS")
    return r["ci95"][1] < 0


def _first(n, then):
    def run(r):
        _exact("n_bets", n)(r)
        return then(r)
    return run


def _backfill(r):
    _exact("n_bets", 100)(r)
    need(r["pass"] == (r["ci95"][0] > 0), "pass 同 CI 唔吻合")
    return round(r["roi"], 9) < -0.05


def _residual(test):
    def above(a, b):
        return a > b and not math.isclose(a, b, rel_tol=0, abs_tol=1e-12)

    def run(r):
        lo, hi = r["ci95"]
        if test == "AST":
            return "supported" if above(lo, .01) else "rejected" if above(.01, hi) else "undecided"
        return "supported" if above(-.01, hi) else "rejected" if above(lo, -.01) else "undecided"
    return run


def _ds(r):
    hp = r.get("holm_p")
    if hp is None:
        return "holm_pending"
    need(type(hp) in (int, float) and math.isfinite(hp), "holm_p 唔係數")
    lo, hi = r["ci95"]
    return "recommend" if hp < 0.05 and hi < 0 else "reject" if lo > 0 else "undecided"


def _rollback(r):
    return "recommend_rollback" if r["ci95"][0] > 0 else "keep"


def _lad(test):
    def run(r):
        lo, hi = r["ci"]
        if test == "LS":
            return "profitable" if lo > 0 else "losing" if hi < 0 else "undecided"
        if test == "BP":
            return "worth" if lo > 0.01 else "not_worth"
        if test == "GAP":
            need(r["n_plus"] + r["n_minus"] <= r["n_rows"], "組別數目超過總行數")
            return "signal" if lo > 0 or hi < 0 else "no_signal"
        return "supported" if lo > 0 else "rejected" if hi < 0 else "undecided"
    return run


def _nba(exp, test, fields, again, verdict="verdict", minimum=(), model_field=""):
    return Spec(f"{exp}-{test}-v1", fields, again, verdict, minimum, model_field)


_BETS = (("n_bets", "int"), ("days", "int"), ("ci95", "ci"))
_LEGS = (("n_legs", "int"), ("days", "int"), ("ci95", "ci"))
_MINUTES = (("n_legs", "int"), ("delta_new_minus_old", "num"), ("ci95", "ci"), ("persist_subset", "dict"),
            ("progress.days", "int"), ("progress.persist_player_games", "int"), ("verdict", "str"))
_MINUTES_MIN = (("progress.days", 21), ("progress.persist_player_games", 400))
_PROFIT = (("probability_model_id", "str"), ("primary_delta", "num"), ("verdict", "str")) + _BETS
_LADBROKES = (("value", "num"), ("ci", "ci"), ("days", "int"), ("n_rows", "int"), ("verdict", "str"))
_LAD_N = {"LS": 100, "BP": 150, "LBE": 600, "SBE": 600}

# key = ForwardTest.test
NBA = {
    "RC": _nba("EXP-20261124-61", "RC", _LEGS + (("experiment", "str"), ("complete", "bool"), ("pass", "bool")), _rc, "pass"),
    "S2": _nba("EXP-20261111-05", "S2", _LEGS + (("primary_delta", "num"), ("pass", "bool")),
               lambda r: r["ci95"][1] < 0, "pass", (("days", 14), ("n_legs", 10000))),
    "F250": _nba("EXP-20261110-01", "F250", _BETS + (("roi", "num"), ("stop", "bool"), ("pass", "bool")), _f250, "stop",
                 (("n_bets", 250),)),
    "F1000": _nba("EXP-20261110-01", "F1000", _BETS + (("roi", "num"), ("pass", "bool")), _first(1000, _lo_pass), "pass",
                  (("n_bets", 1000),)),
    "FU_AVG": _nba("EXP-20261110-03", "FU_AVG", _BETS + (("roi", "num"), ("pass", "bool")), _first(1200, _lo_pass), "pass",
                   (("n_bets", 1200),)),
    "FU_EDGE": _nba("EXP-20261110-03", "FU_EDGE", _BETS + (("roi", "num"), ("pass", "bool")), _first(300, _lo_pass), "pass",
                    (("n_bets", 300),)),
    "FEATURED_BACKFILL": _nba("EXP-20261222-42", "FEATURED_BACKFILL", _BETS + (("roi", "num"), ("pass", "bool"), ("withdraw", "bool")),
                              _backfill, "withdraw", (("n_bets", 100),)),
    "FEATURED_V2_ROLLBACK": _nba("EXP-20261220-01", "FEATURED_V2_ROLLBACK", _BETS + (("primary_delta", "num"), ("verdict", "str")),
                                 lambda r: "recommend_rollback" if r["ci95"][0] < -.05 else "continue",
                                 minimum=(("n_bets", 150), ("days", 2))),
    "BR3": _nba("bet_return_sgm_v1", "BR3", _BETS + (("roi", "num"), ("pass", "bool")), _lo_pass, "pass", (("n_bets", 200),)),
    "BR4": _nba("bet_return_sgm_v1", "BR4", _BETS + (("roi", "num"), ("pass", "bool")), _lo_pass, "pass", (("n_bets", 200),)),
    "SGM_EDGE": _nba("EXP-20261218-09", "SGM_EDGE", _BETS + (("roi", "num"), ("pass", "bool")), _lo_pass, "pass",
                     (("n_bets", 600), ("days", 1))),
    "SR": _nba("EXP-20261202-01", "SR", _BETS + (("roi", "num"), ("verdict", "str")),
               _three("bring_back", "stay_track_only", "undecided"), minimum=(("days", 30), ("n_bets", 100))),
    "MP": _nba("EXP-20261127-41", "MP", _PROFIT, _three("improved", "worse", "no_difference"),
               minimum=(("days", 28), ("n_bets", 600)), model_field="probability_model_id"),
    "SC": _nba("EXP-20261129-10", "SC", _PROFIT, _three("improved", "worse", "no_difference"),
               minimum=(("days", 60), ("n_bets", 150)), model_field="probability_model_id"),
    "3PM_BB": _nba("EXP-20261212-02", "3PM_BB", _LEGS + (("primary_delta", "num"), ("verdict", "str")),
                   lambda r: "建議上線" if r["ci95"][1] < 0 else "交 Kelvin" if r["primary_delta"] < 0 else "REJECT",
                   minimum=(("n_legs", 2000),)),
    "M3F": _nba("EXP-20261203-01", "M3F", _MINUTES + (("probability_model_id", "str"),), _rollback,
                minimum=_MINUTES_MIN, model_field="probability_model_id"),
    "M2F": _nba("EXP-20261202-06", "M2F", _MINUTES, _rollback, minimum=_MINUTES_MIN),
    "H_GAP": _nba("EXP-20261208-01", "H_GAP", _LEGS + (("test", "str"), ("primary_delta", "num"), ("verdict", "str")),
                  _three("supported", "rejected", "undecided"), minimum=(("days", 30), ("n_legs", 3205))),
    "H_MIDBAND": _nba("EXP-20261216-04", "H_MIDBAND", _LEGS + (("test", "str"), ("primary_delta", "num"), ("verdict", "str")),
                      _three("supported", "rejected", "undecided"), minimum=(("days", 30), ("n_legs", 2334))),
    "AST": _nba("EXP-20261201-02", "AST", _LEGS + (("test", "str"), ("primary_delta", "num"), ("verdict", "str")), _residual("AST"),
                minimum=(("days", 30), ("n_legs", 3000))),
    "FG3": _nba("EXP-20261201-03", "FG3", _LEGS + (("test", "str"), ("primary_delta", "num"), ("verdict", "str")), _residual("FG3"),
                minimum=(("days", 30), ("n_legs", 3000))),
    "DS": _nba("EXP-20261202-03", "DS", _BETS + (("verdict", "str"),), _ds, minimum=(("n_bets", 150),)),
    **{t: _nba("EXP-20261203-41", t, _LADBROKES + ((("n_plus", "int"), ("n_minus", "int"), ("progress.bets", "int")) if t == "GAP" else ()), _lad(t), minimum=(("days", 30),) + ((("n_rows", _LAD_N[t]),) if t in _LAD_N else (("progress.bets", 150), ("n_plus", 300), ("n_minus", 300))))
       for t in ("LS", "BP", "GAP", "LBE", "SBE")},
}


def _bootstrap_60(margin, minimum=60):
    """AU／HKJC Benter：頭 minimum（登記 60）個賽日，按日 bootstrap 2,000 次，seed 20261216；下界 > margin 先 PASS。"""
    def run(r):
        days = r["days"]
        need(len(days) == minimum and len(set(days)) == minimum and days == sorted(days), f"入選賽日唔係 {minimum} 個")
        need(sorted(r["evidence"]) == days, "證據摘要日期同入選日唔一致")
        need(all(isinstance(v, list) and v for v in r["evidence"].values()), "有入選日冇場次摘要")
        need(r["bootstrap"] == 2000 and r["seed"] == 20261216, "bootstrap 設定唔同登記")
        return "PASS" if r["lower_95"] > margin else "FAIL"
    return run


_BENTER = (("verdict", "str"), ("lower_95", "num"), ("mean", "num"), ("days", "list"),
           ("bootstrap", "int"), ("seed", "int"), ("evidence", "dict"))

# key = arm → (版本 ID, 下界門檻)；獨贏原登記 > 0，入位原登記 > 1e-9（各自照舊，唔一齊改）
_AU = {"bf_t10": ("au-benter-stage2-bf_t10-v1", 0), "sb_early": ("au-benter-stage2-sb_early-v2", 0),
       "bf_place_t10": ("au-benter-place-bf_place_t10-v1", 1e-9), "sb_place_early": ("au-benter-place-sb_place_early-v2", 1e-9)}


def au(arm, minimum=60):
    """minimum 由 tracker 嘅登記表（ForwardTest.minimum）提供，唔係由凍結檔提供。"""
    version, margin = _AU[arm]
    return Spec(version, _BENTER, _bootstrap_60(margin, minimum))


AU = {arm: au(arm) for arm in _AU}

def hkjc(kind, minimum=60):
    """HKJC 判決存喺 tracker state（唔係檔）；minimum 由登記表提供。"""
    assert kind == "benter_place"
    return Spec("EXP-20261217-01-benter_place-v2", _BENTER + (("count", "int"), ("line", "str"), ("decided_at", "str")),
                _bootstrap_60(1e-9, minimum), minimum=(("count", minimum),))


HKJC = {"benter_place": hkjc("benter_place")}
