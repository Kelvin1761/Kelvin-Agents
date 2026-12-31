"""各平台登記嘅凍結判決 spec（純資料）。

規則照抄各實驗凍結評估腳本嘅判決式，唔改門檻；要改規則就開新版本 ID，唔准改舊 spec。
未登記嘅測試一律讀成「殘缺：未登記 spec」，唔會顯示 PASS。網球 spec 喺 tennis_wc 自己登記。
"""
from __future__ import annotations

import math
from dataclasses import replace

import rollback_verdict as rollback
import frozen_verdict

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


def _nba(exp, test, fields, again, verdict="verdict", minimum=(), model_field="", insufficient=None):
    return Spec(f"{exp}-{test}-v1", fields, again, verdict, minimum, model_field, insufficient)


def _profit_insufficient(exp, test, minimum):
    """MP／SC 評估器正式凍結嘅「樣本不足」：live 夠數但其中一邊冇有效已結算注，所以冇差值同 CI。
    只認呢個形狀（差值同 CI 都係 null，而且真係有一邊 ROI 係 null）；唔改判決門檻。"""
    def roi(r, arm):
        sec = r["secondary"]
        return sec[arm]["roi"] if test == "SC" else sec["roi"][arm]["roi"]

    def run(r):
        need(r["primary_delta"] is None and r["ci95"] == [None, None], "樣本不足但有差值或 CI")
        need(roi(r, "live") is None or roi(r, "shadow") is None, "樣本不足但兩邊都有 ROI")
        return "insufficient"
    return _nba(exp, test, (("probability_model_id", "str"), ("verdict", "str"), ("n_bets", "int"), ("days", "int"),
                            ("secondary", "dict")), run, minimum=minimum, model_field="probability_model_id")



def _report_frozen(r):
    need(r.get("frozen", True) is True, "未凍結")
    return None


def _ds_interim(r):
    _exact("n_bets", 60)(r)
    need(r["interim"] is True, "唔係中期結果")
    return "report_only"


def _sgm_av(r):
    for name in ("avoid", "clean"):
        part = r[name]
        n, roi, ci = part["n_bets"], part["roi"], part["ci95"]
        need(type(n) is int and n >= 0, "組別注數錯誤")
        if n == 0:
            need(roi is None and ci == [None, None], "零注數字矛盾")
        else:
            need(type(roi) in (int, float) and math.isfinite(roi) and isinstance(ci, list) and len(ci) == 2
                 and all(type(x) in (int, float) and math.isfinite(x) for x in ci) and ci[0] <= ci[1], "組別 ROI 或 CI 錯誤")
    a, c = r["avoid"], r["clean"]
    diff = None if a["roi"] is None or c["roi"] is None else a["roi"] - c["roi"]
    claimed = r["roi_diff_avoid_minus_clean"]
    need((diff is None and claimed is None) or (diff is not None and type(claimed) in (int, float)
         and math.isclose(diff, claimed, rel_tol=0, abs_tol=1e-12)), "ROI 差唔吻合")
    return "recommend_avoid_rule" if a["ci95"][1] is not None and a["ci95"][1] < 0 and diff is not None and diff < 0 else "no_rule_change"

_BETS = (("n_bets", "int"), ("days", "int"), ("ci95", "ci"))
_LEGS = (("n_legs", "int"), ("days", "int"), ("ci95", "ci"))
_MINUTES = (("n_legs", "int"), ("delta_new_minus_old", "num"), ("ci95", "ci"), ("persist_subset", "dict"),
            ("progress.days", "int"), ("progress.persist_player_games", "int"), ("verdict", "str"))
_MINUTES_MIN = (("progress.days", 21), ("progress.persist_player_games", 400))
_PROFIT = (("probability_model_id", "str"), ("primary_delta", "num"), ("verdict", "str")) + _BETS
_LADBROKES = (("value", "num"), ("ci", "ci"), ("days", "int"), ("n_rows", "int"), ("verdict", "str"))
_LAD_N = {"LS": 100, "BP": 150, "LBE": 600, "SBE": 600}

# key = ForwardTest.test
def _new_base_rollback(result):
    _exact("days", 60)(result)
    days = result["used_days"]
    need(len(days) == result["days"] and days == sorted(set(days)), "賽日唔齊或者重複")
    return _rollback(result)


NBA = {
    "NEW_BASE_60": _nba("EXP-20261224-47", "NEW_BASE_60",
                        _LEGS + (("delta_new_minus_old", "num"), ("used_days", "list"), ("verdict", "str")),
                        _new_base_rollback, minimum=(("days", 60), ("n_legs", 60))),
    # EXP-20261231-01 第二新底（傷停份額）撤回監察：同 NEW_BASE_60 一樣嘅判決式（下界 > 0 = 建議撤回；其餘維持）
    "ABSENCE_BASE_60": _nba("EXP-20261231-01", "ABSENCE_BASE_60",
                            _LEGS + (("delta_new_minus_old", "num"), ("used_days", "list"), ("verdict", "str")),
                            _new_base_rollback, minimum=(("days", 60), ("n_legs", 60))),
    "V2_250": _nba("EXP-20261120-60", "V2_250", _BETS + (("roi", "num"), ("stop", "bool"), ("pass", "bool")), _f250, "stop", (("n_bets", 250),)),
    "FEATURED_V3_POINTS": _nba("EXP-20261223-14", "FEATURED_V3_POINTS", _BETS + (("primary_delta", "num"), ("verdict", "str")),
                                lambda r: "recommend_rollback" if r["primary_delta"] < 0 else "continue", minimum=(("n_bets", 150), ("days", 2))),
    **{name: _nba(exp, name, (("progress.bets", "int"), ("progress.days", "int"), ("roi", "num"), ("ci95", "ci")),
                  _report_frozen, verdict="", minimum=(("progress.bets", count), ("progress.days", 1)))
       for name, exp, count in (("SGM_BUFFER", "EXP-20261221-01", 100), ("OU_SGM_BUFFER", "EXP-20261222-07", 100),
                                ("OU_SGM_LADBROKES", "EXP-20261222-08", 100), ("OU_SGM_OVER", "EXP-20261222-22", 200))},
    "DS_I": _nba("EXP-20261202-03", "DS_I", _BETS + (("roi", "num"), ("interim", "bool"), ("verdict", "str")), _ds_interim, minimum=(("n_bets", 60),)),
    "SGM_AV": _nba("EXP-20261202-03", "SGM_AV", (("progress.bets", "int"), ("progress.days", "int"), ("avoid", "dict"), ("clean", "dict"), ("verdict", "str")),
                   _sgm_av, minimum=(("progress.bets", 100), ("progress.days", 30))),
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
               minimum=(("days", 28), ("n_bets", 600)), model_field="probability_model_id",
               insufficient=_profit_insufficient("EXP-20261127-41", "MP", (("days", 28), ("n_bets", 600)))),
    "SC": _nba("EXP-20261129-10", "SC", _PROFIT, _three("improved", "worse", "no_difference"),
               minimum=(("days", 60), ("n_bets", 150)), model_field="probability_model_id",
               insufficient=_profit_insufficient("EXP-20261129-10", "SC", (("days", 60), ("n_bets", 150)))),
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


def _verify_featured_rollback(result):
    key = result["test"].lower()
    experiment = rollback.NBA_RULES[key][0]
    need(result["experiment"] == experiment, "歷史重跑協議實驗編號唔一致")
    stored = result["rollback_decision"]
    estimate = result["roi"] if key == "featured_backfill" else result["primary_delta"]
    decision = rollback.nba_judgment(key, estimate, result["ci95"], [stored.get("history")])
    need(decision == stored, "撤回判決同凍結證據唔吻合")
    if key == "featured_backfill":
        _exact("n_bets", 100)(result)
        need(result["pass"] == (result["ci95"][0] > 0), "pass 同 CI 唔吻合")
        return decision["state"] == rollback.ROLLBACK
    return decision["state"]


for _key in rollback.NBA_RULES:
    _old = NBA[_key.upper()]
    NBA[_key.upper()] = replace(_old, version=_old.version[:-1] + "2", previous=_old,
                                fields=_old.fields + (("rollback_decision", "dict"), ("experiment", "str")),
                                recompute=_verify_featured_rollback)


def read_featured(path, test):
    reading = frozen_verdict.read(path, NBA[test])
    if not reading.valid or reading.result.get("test") != test:
        raise ValueError(reading.note() or "凍結結果同測試名唔一致")
    return reading.result


def freeze_featured(path, result):
    key = result["test"].lower()
    estimate = result["roi"] if key == "featured_backfill" else result["primary_delta"]
    decision = rollback.nba_judgment(key, estimate, result["ci95"], rollback.load_history(key))
    result["rollback_decision"] = decision
    if key == "featured_backfill":
        result["withdraw"] = decision["state"] == rollback.ROLLBACK
    else:
        result["verdict"] = decision["state"]
    reading = frozen_verdict.write(path, NBA[result["test"]], result)
    if not reading.valid:
        raise ValueError(reading.note())
    return reading.result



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
