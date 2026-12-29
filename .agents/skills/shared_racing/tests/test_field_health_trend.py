"""逐週欄位健康：重演幾單真事故，確認趨勢判斷捉得到。

- 2026-08-22：`pace_figure_score` 十個場次全部中性 60、場內 SD 0.00，佔 12.2%
  權重，九個 suite 全綠。（歸檔 Logic 當日已被修正版覆蓋，真語料回溯唔到，
  所以要喺度用 fixture 重演。）
- 結果 CSV `Time` 由 ~100% 跌到 0%；`Margin` 由 2026-W35 起 0%。
- engine 自己講 exact 60 唔可靠：一個 leaf 可以全部 fallback 但分數唔係 60。
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "shared_racing" / "scripts"))

import pytest

import field_health as fh  # noqa: E402

# 2026-W30 … W35 嘅星期一
WEEK_DAYS = ["2026-07-20", "2026-07-27", "2026-08-03", "2026-08-10", "2026-08-17", "2026-08-24"]
TODAY = dt.date(2026, 8, 31)  # W36 星期一 → 最近完整週係 W35


def _race(n_horses: int, pf_dead: bool = False, sectional_fallback: bool = False) -> dict:
    horses = {}
    for i in range(1, n_horses + 1):
        horses[str(i)] = {"python_auto": {
            "feature_scores": {
                "form_score": 50.0 + i,
                "pace_figure_score": 60.0 if pf_dead else 55.0 + i,
                "sectional_score": 52.0 + i,
            },
            "feature_evidence_state": {
                "form_score": "observed",
                "sectional_score": "fallback" if sectional_fallback else "observed",
            },
            "score_provenance": {"form_score": "recent_form"},
        }}
    return {"horses": horses}


def _corpus(tmp: Path, *, dead_week: str | None = None, fallback_week: str | None = None) -> Path:
    """每週 3 個場次 × 8 場 × 10 匹 = 240 匹（過 MIN_HORSES）。"""
    root = tmp / "AU_Racing"
    for day in WEEK_DAYS:
        week = fh.iso_week(day)
        for venue in ("Alpha", "Beta", "Gamma"):
            meeting = root / f"{day} {venue} Race 1-8"
            meeting.mkdir(parents=True)
            for race in range(1, 9):
                payload = _race(10, pf_dead=(week == dead_week),
                                sectional_fallback=(week == fallback_week))
                (meeting / f"Race_{race}_Logic.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def _results_csv(path: Path, *, dead_from: str | None = None, column: str = "Margin") -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["Date", "Track", "Race", *fh.RESULTS_COLUMNS])
        writer.writeheader()
        for day in WEEK_DAYS:
            for i in range(250):
                dead = dead_from and day >= dead_from
                row = {"Date": day, "Track": "X", "Race": 1, "Distance": 1200,
                       "Condition": "Good 4", "Pos": i % 10 + 1, "Horse": f"H{i}",
                       "Barrier": 1, "Weight": "58kg", "Jockey": "J", "Trainer": "T",
                       "Margin": "1.2L", "SP": "$3.00", "Time": "01:10.000"}
                if dead:
                    row[column] = "—"
                writer.writerow(row)
    return path


class RecordTests(unittest.TestCase):
    def test_record_is_idempotent(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            root = _corpus(tmp)
            ledger = tmp / "ledger.jsonl"
            csv_path = _results_csv(tmp / "results.csv")
            fh.record("au", root, "2026-07-01", ledger, csv_path)
            first = ledger.read_text(encoding="utf-8").splitlines()
            fh.record("au", root, "2026-07-01", ledger, csv_path)
            second = ledger.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(first), len(second))
            keys = [(json.loads(l)["week"], json.loads(l)["source"], json.loads(l)["field"]) for l in second]
            self.assertEqual(len(keys), len(set(keys)), "同一個 (week, source, field) 只可以有一行")

    def test_record_covers_all_four_sources(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            rows = fh.record("au", _corpus(tmp), "2026-07-01", tmp / "l.jsonl",
                             _results_csv(tmp / "results.csv"))
            self.assertEqual({r["source"] for r in rows}, set(fh.SOURCES))


class TrendTests(unittest.TestCase):
    def _findings(self, **corpus_kwargs):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            csv_kwargs = corpus_kwargs.pop("csv", {})
            ledger = tmp / "l.jsonl"
            fh.record("au", _corpus(tmp, **corpus_kwargs), "2026-07-01", ledger,
                      _results_csv(tmp / "results.csv", **csv_kwargs))
            return fh.trend(fh.read_ledger(ledger), today=TODAY)

    def test_healthy_corpus_is_quiet(self):
        week, findings = self._findings()
        self.assertEqual(week, "2026-W35")
        self.assertEqual(findings, [])

    def test_pace_figure_going_dead_is_caught(self):
        """2026-08-22 重演：成週 pace_figure_score 全部 60、SD 0。"""
        _week, findings = self._findings(dead_week="2026-W35")
        hits = {(f["source"], f["field"], f["status"]) for f in findings}
        self.assertIn(("leaf", "pace_figure_score", "dead"), hits)

    def test_fallback_without_sixty_is_caught(self):
        """分數照樣散開、唔係 60，但 evidence 全部 fallback —— neutral_rate 睇唔到。"""
        _week, findings = self._findings(fallback_week="2026-W35")
        hits = {(f["source"], f["field"]) for f in findings}
        self.assertIn(("evidence", "sectional_score"), hits)
        self.assertNotIn(("leaf", "sectional_score"), hits)

    def test_results_csv_column_dying_is_caught_and_dated(self):
        """`Margin` 2026-W35 起寫成「—」：sb_results_csv 個 FIELDS 冇 Margin。"""
        _week, findings = self._findings(csv={"dead_from": "2026-08-17"})
        margin = [f for f in findings if f["source"] == "results_csv" and f["field"] == "Margin"]
        self.assertEqual(len(margin), 1)
        self.assertEqual(margin[0]["status"], "dead")
        self.assertEqual(margin[0]["since"], "2026-W34")

    def test_time_column_dying_is_reported(self):
        """Time has sources now, so a dead column must raise an alarm."""
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            ledger = tmp / "l.jsonl"
            fh.record("au", _corpus(tmp), "2026-07-01", ledger,
                      _results_csv(tmp / "results.csv", dead_from="2026-08-17", column="Time"))
            _week, findings = fh.trend(fh.read_ledger(ledger), today=dt.date(2026, 9, 14))
        time = [f for f in findings if f["field"] == "Time"]
        self.assertEqual([f["status"] for f in time], ["dead"])

    def test_current_partial_week_is_not_the_default_target(self):
        """今個星期未完、CSV 樣本未夠，判咗只會漏報 —— 預設要揀上一個完整週。"""
        rows = [{"week": w, "source": "leaf", "field": "x", "n": 500, "neutral_rate": 0.0, "spread": 5.0}
                for w in ("2026-W33", "2026-W34", "2026-W35", "2026-W36")]
        self.assertEqual(fh.latest_week(rows, TODAY), "2026-W35")

    def test_field_vanishing_is_reported_missing(self):
        rows = []
        for w in ("2026-W32", "2026-W33", "2026-W34"):
            rows.append({"week": w, "source": "leaf", "field": "gone", "n": 500, "neutral_rate": 0.0, "spread": 5.0})
        for w in ("2026-W32", "2026-W33", "2026-W34", "2026-W35"):
            rows.append({"week": w, "source": "leaf", "field": "kept", "n": 500, "neutral_rate": 0.0, "spread": 5.0})
        _week, findings = fh.trend(rows, "2026-W35")
        self.assertEqual([(f["field"], f["status"]) for f in findings], [("gone", "missing")])

    def test_thin_week_is_not_judged(self):
        rows = [{"week": w, "source": "results_csv", "field": "Time", "n": 500, "fill_rate": 1.0}
                for w in ("2026-W32", "2026-W33", "2026-W34")]
        rows.append({"week": "2026-W35", "source": "results_csv", "field": "Time", "n": 50, "fill_rate": 0.0})
        _week, findings = fh.trend(rows, "2026-W35", today=TODAY)
        # Time 係 lagged 欄位：成熟比較週 W33 只有一週基準 → 要明講「未判」，唔可以俾人當冇事
        self.assertEqual([(f["status"], f["week"]) for f in findings], [("unjudged", "2026-W33")])
        self.assertIn("基準只有 1 週", findings[0]["detail"])


if __name__ == "__main__":
    unittest.main()


def test_intentionally_disabled_scores_keep_warning_with_provenance_context():
    rows = []
    for week in ('2026-W40', '2026-W41', '2026-W42', '2026-W43'):
        current = week == '2026-W43'
        rows.extend([
            {'week': week, 'source': 'leaf', 'field': 'trial_score', 'n': 300,
             'neutral_rate': .73 if current else .20, 'spread': 4.0},
            {'week': week, 'source': 'evidence', 'field': 'trial_score', 'n': 300,
             'weak_rate': .725 if current else .20},
            {'week': week, 'source': 'provenance', 'field': 'trial_score', 'n': 300,
             'top_value': 'disabled_neutral' if current else 'trial_table',
             'top_share': .724 if current else 1.0},
        ])
    _, findings = fh.trend(rows, week='2026-W43')
    warnings = [f for f in findings if f['source'] in ('leaf', 'evidence')]
    assert len(warnings) == 2
    assert all(f['status'] == 'degrading' for f in warnings)
    assert all('72.4%' in f['detail'] and '唔等於抽取缺失' in f['detail'] for f in warnings)


def test_mature_week_boundaries():
    monday = dt.date(2026, 8, 31)
    assert not fh.mature_week("2026-W36", today=monday)
    assert fh.mature_week("2026-W35", today=monday)
    assert not fh.mature_week("2026-W34", "results_csv", "Time", monday)
    assert fh.mature_week("2026-W33", "results_csv", "Time", monday)
    assert fh.trend([{"week": "2026-W36", "source": "leaf", "field": "x", "n": 500}],
                    week="2026-W36", today=monday) == ("2026-W36", [])
def test_retired_leaves_do_not_report_missing_after_retirement():
    rows = [
        {"week": week, "source": "leaf", "field": field, "n": 250,
         "neutral_rate": 0.1, "spread": 5.0}
        for field in ("proven_class_feature", "trackwork_trend_score", "active_feature")
        for week in ("2026-W45", "2026-W46")
    ]
    rows.append({"week": "2026-W47", "source": "leaf", "field": "other",
                 "n": 250, "neutral_rate": 0.1, "spread": 5.0})
    _, findings = fh.trend(rows, "2026-W47")
    assert [f["field"] for f in findings] == ["active_feature"]


def test_lagged_time_fixed_mature_week_missing_is_unjudged_and_shows_actual_week():
    today = dt.date(2026, 11, 30)  # 2026-W49 星期一；目標 W48，Time 應檢 W46
    # 1. W46 缺資料：唔可以倒退用 W45 判，要標「未判」同埋顯示 W46
    missing_w46 = [
        {"week": w, "source": "results_csv", "field": "Time", "n": 500, "fill_rate": 0.0 if w == "2026-W45" else 1.0}
        for w in ("2026-W42", "2026-W43", "2026-W44", "2026-W45")
    ]
    missing_w46.append({"week": "2026-W48", "source": "leaf", "field": "x", "n": 500, "neutral_rate": 0.1, "spread": 5.0})
    wk, findings = fh.trend(missing_w46, week="2026-W48", today=today)
    assert wk == "2026-W48"
    assert len(findings) == 1 and findings[0]["status"] == "unjudged" and findings[0]["week"] == "2026-W46"
    txt = fh.format_findings("au", wk, findings, today=today)
    assert "未判" in txt and "2026-W46" in txt and "冇欄位變差" not in txt

    # 2. W46 有資料而且死咗：顯示實際比較週 2026-W46
    dead_w46 = missing_w46 + [{"week": "2026-W46", "source": "results_csv", "field": "Time", "n": 500, "fill_rate": 0.0}]
    wk2, findings2 = fh.trend(dead_w46, week="2026-W48", today=today)
    assert len(findings2) == 1 and findings2[0]["status"] == "dead" and findings2[0]["week"] == "2026-W46"
    txt2 = fh.format_findings("au", wk2, findings2, today=today)
    assert "2026-W48" in txt2 and "比較 2026-W46" in txt2


def test_unfinished_week_cli_prints_unjudged(tmp_path, capsys):
    ledger = tmp_path / "l.jsonl"
    ledger.write_text("", encoding="utf-8")
    current_week = fh.iso_week(dt.date.today().isoformat())
    rc = fh.main(["--platform", "au", "--trend", "--week", current_week, "--ledger", str(ledger)])
    out = capsys.readouterr().out
    assert rc == 0 and "未判" in out and "冇欄位變差" not in out


def _lagged_rows(weeks, fill=1.0, n=500):
    rows = [{"week": w, "source": "results_csv", "field": "Time", "n": n, "fill_rate": fill} for w in weeks]
    rows.append({"week": "2026-W48", "source": "leaf", "field": "x", "n": 500, "neutral_rate": 0.1, "spread": 5.0})
    return rows


def test_lagged_field_missing_week_with_single_week_baseline_is_unjudged_not_clean():
    today = dt.date(2026, 11, 30)
    rows = _lagged_rows(["2026-W45"])                  # W46 缺失、基準得一週
    wk, findings = fh.trend(rows, week="2026-W48", today=today)
    assert len(findings) == 1 and findings[0]["status"] == "unjudged" and findings[0]["week"] == "2026-W46"
    assert "基準只有 1 週" in findings[0]["detail"]
    txt = fh.format_findings("au", wk, findings, today=today)
    assert "未判" in txt and "冇欄位變差" not in txt


def test_lagged_field_thin_comparison_week_is_unjudged_not_clean():
    today = dt.date(2026, 11, 30)
    rows = _lagged_rows(["2026-W43", "2026-W44", "2026-W45"]) + [
        {"week": "2026-W46", "source": "results_csv", "field": "Time", "n": 50, "fill_rate": 0.0}]
    wk, findings = fh.trend(rows, week="2026-W48", today=today)
    assert len(findings) == 1 and findings[0]["status"] == "unjudged" and findings[0]["week"] == "2026-W46"
    assert "樣本不足" in findings[0]["detail"]
    txt = fh.format_findings("au", wk, findings, today=today)
    assert "未判" in txt and "2026-W46" in txt and "冇欄位變差" not in txt


def test_au_ledger_without_any_time_records_is_unjudged_not_all_clear():
    today = dt.date(2026, 11, 30)
    rows = [{"week": w, "source": "leaf", "field": "x", "n": 500, "neutral_rate": 0.1, "spread": 5.0}
            for w in ("2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48")]
    _, findings = fh.trend(rows, week="2026-W48", today=today, platform="au")
    assert [(f["field"], f["status"]) for f in findings] == [("Time", "unjudged")]
    txt = fh.format_findings("au", "2026-W48", findings, today=today)
    assert "未判" in txt and "冇欄位變差" not in txt
    _, plain = fh.trend(rows, week="2026-W48", today=today)           # 冇傳 platform = 舊行為
    assert plain == []
    _, hk = fh.trend(rows, week="2026-W48", today=today, platform="hkjc")
    assert hk == []


LABEL_TODAY = dt.date(2026, 12, 21)  # W52 星期一；目標 W50


def label_rows(weak_now=.59, neutral_now=.10, spread_now=4.0, leaf_races_now=30, prov_now=.70, start=45):
    """重演 AU trial_speed_score 12-11：弱證據 0→0.59。其餘參數用嚟造反例。"""
    rows = []
    for num in range(start, 51):
        week, now = f"2026-W{num}", num == 50
        rows += [
            {"week": week, "source": "leaf", "field": "trial_speed_score", "n": 300,
             "total_horses": 300, "races": leaf_races_now if now else 30, "neutral_rate": neutral_now if now else .10,
             "spread": spread_now if now else 4.0},
            {"week": week, "source": "evidence", "field": "trial_speed_score", "n": 300, "races": 30,
             "weak_rate": weak_now if now else 0.0},
            {"week": week, "source": "provenance", "field": "trial_speed_score", "n": 300,
             "top_value": "trial_table", "top_share": prov_now if now else .70},
        ]
    return rows


def test_weak_jump_with_stable_leaf_is_label_change_hint_with_three_numbers():
    _, findings = fh.trend(label_rows(), week="2026-W50", today=LABEL_TODAY)
    assert [(f["source"], f["status"]) for f in findings] == [("evidence", "label_change")]
    detail = findings[0]["detail"]
    assert "標籤口徑可能改咗" in detail and "fallback／missing 59%" in detail
    assert "中性率 10.0%" in detail and "填充率 100.0%" in detail and "場內 SD 4.00" in detail
    txt = fh.format_findings("au", "2026-W50", findings, today=LABEL_TODAY)
    assert "✅ 冇欄位變差" in txt and "🏷️" in txt
    hints = fh.label_change_hints(label_rows(), [f"2026-W{n}" for n in range(45, 51)],
                                  today=LABEL_TODAY, platform="au")
    assert hints == {("trial_speed_score", "2026-W50"): detail}


def test_weak_jump_with_leaf_change_keeps_degrading_alarm():
    """反例：中性率升 10pp（未到 leaf 自己 25pp 門檻）、填充率跌、SD 跌、來源收窄 —— 警報一條都唔准減。"""
    for kwargs in ({"neutral_now": .20}, {"leaf_races_now": 25}, {"spread_now": 3.0}, {"prov_now": .99}):
        _, findings = fh.trend(label_rows(**kwargs), week="2026-W50", today=LABEL_TODAY)
        ev = [f for f in findings if f["source"] == "evidence"]
        assert [f["status"] for f in ev] == ["degrading"], kwargs
        assert "標籤口徑" not in ev[0]["detail"], kwargs
        assert "label_change" not in {f["status"] for f in findings}, kwargs


def test_weak_dead_with_stable_leaf_stays_dead():
    """弱證據去到 ≥99%（fallback 但分數唔係 60）照報 dead，唔降級。"""
    _, findings = fh.trend(label_rows(weak_now=1.0), week="2026-W50", today=LABEL_TODAY)
    assert [(f["source"], f["status"]) for f in findings] == [("evidence", "dead")]


def test_rolling_record_keeps_oldest_week_complete(tmp_path):
    # Sunday 20 Dec previously passed 25 Oct and replaced W43 with only Sunday.
    for monday in (dt.date(2026, 12, 14), dt.date(2027, 1, 4), dt.date(2021, 2, 22)):
        expected = monday - dt.timedelta(weeks=fh.DEFAULT_RECORD_WEEKS)
        assert {fh.default_since(monday + dt.timedelta(days=i)) for i in range(7)} == {expected.isoformat()}
    assert fh.default_since(dt.date(2026, 12, 20)) == "2026-10-19"
    book = tmp_path / "weekly.jsonl"
    sheet = tmp_path / "results.csv"
    sheet.write_text("Date,Time\n2026-10-21,61.2\n2026-10-25,\n", encoding="utf-8")
    for day in (19, 20):
        fh.record("au", tmp_path, fh.default_since(dt.date(2026, 12, day)), book, sheet)
    rows = [r for r in fh.read_ledger(book) if r["field"] == "Time"]
    assert len(rows) == 1 and rows[0]["n"] == 2 and rows[0]["fill_rate"] == .5


def test_label_hint_requires_known_leaf_races_and_not_all_fallback():
    rows = label_rows(weak_now=1.0)
    for row in rows:
        if row['source'] == 'evidence' and row['week'] != '2026-W50':
            row['weak_rate'] = .24
    assert [f['status'] for f in fh.trend(rows, week='2026-W50', today=LABEL_TODAY)[1] if f['source'] == 'evidence'] == ['degrading']


def test_label_hint_requires_leaf_races():
    rows = label_rows()
    for row in rows:
        if row['source'] == 'leaf':
            row.pop('races')
    assert [f['status'] for f in fh.trend(rows, week='2026-W50', today=LABEL_TODAY)[1] if f['source'] == 'evidence'] == ['degrading']

def _evidence_status(rows, week="2026-W50", today=LABEL_TODAY):
    findings = fh.trend(rows, week, today=today)[1]
    return [f["status"] for f in findings if f["source"] == "evidence"]


@pytest.mark.parametrize("drop_scores", [True, False])
def test_measure_logic_checks_horse_fill_even_when_every_race_has_scores(tmp_path, drop_scores):
    rows = []
    for num in range(46, 51):
        # 同一組六個分數出現兩次；移除一組後，中性率同場內 SD 逐場都相同。
        payload = _race(12)
        for i, horse in enumerate(payload["horses"].values()):
            pa = horse["python_auto"]
            pa["feature_scores"]["sectional_score"] = 40 + i % 6
            if num == 50 and i >= 6:
                pa["feature_evidence_state"]["sectional_score"] = "missing"
                if drop_scores:
                    del pa["feature_scores"]["sectional_score"]
        path = tmp_path / f"week-{num}.json"
        path.write_text(json.dumps(payload))
        week_rows = fh.measure_logic_week(f"2026-W{num}", [path] * 40, "au")
        rows.extend(week_rows)
    leaves = [r for r in rows if (r["source"], r["field"]) == ("leaf", "sectional_score")]
    assert {r["races"] for r in leaves} == {40}
    assert len({(r["neutral_rate"], r["spread"]) for r in leaves}) == 1
    assert (leaves[0]["n"], leaves[-1]["n"]) == (480, 240 if drop_scores else 480)
    for _ in range(2):
        assert _evidence_status(rows) == ["degrading" if drop_scores else "label_change"]
    assert {r["total_horses"] for r in leaves} == {480}


@pytest.mark.parametrize("case", ["thin_recent", "disjoint", "calendar_gap", "missing_denominator",
                                  "over_total", "too_many_races", "bad_rate", "nan_spread"])
def test_downgrade_requires_complete_matching_recent_weeks(case):
    rows = label_rows(start=42)
    for r in rows:
        week = int(r["week"][-2:])
        if case == "thin_recent" and 46 <= week <= 49:
            if r["source"] == "evidence":
                r["n"] = 199
            if r["source"] == "leaf":
                r["neutral_rate"] = 0.0
        if case == "disjoint":
            if week in (46, 47) and r["source"] == "leaf":
                r["n"] = 199
            if week in (48, 49) and r["source"] == "evidence":
                r.pop("weak_rate")
        if week == 48 and r["source"] == "leaf":
            if case == "missing_denominator":
                del r["total_horses"]
            if case == "over_total":
                r["total_horses"] = r["n"] - 1
            if case == "too_many_races":
                r["races"] += 1
            if case == "bad_rate":
                r["neutral_rate"] = -0.1
            if case == "nan_spread":
                r["spread"] = float("nan")
    if case == "calendar_gap":
        rows = [r for r in rows if r["week"] != "2026-W48"]
    assert _evidence_status(rows) == ["degrading"]


@pytest.mark.parametrize("metric,inside", [(m, b) for m in ("neutral", "horse_fill", "race_fill", "spread")
                                           for b in (False, True)])
def test_strict_stability_boundaries(metric, inside):
    rows = label_rows()
    for r in rows:
        now = r["week"] == "2026-W50"
        if r["source"] == "evidence":
            r["races"] = 1000 if metric == "race_fill" and inside else 40
        if r["source"] != "leaf":
            continue
        r.update(total_horses=1000, n=700, races=40)
        if metric == "neutral" and now:
            r["neutral_rate"] = .1499 if inside else .15
        if metric == "horse_fill" and now:
            r["n"] = 651 if inside else 650
        if metric == "race_fill":
            if inside:
                r.update(total_horses=12000, n=7000, races=651 if now else 700)
            else:
                r["races"] = 26 if now else 28
        if metric == "spread":
            r["spread"] = (1.6001 if inside else 1.6) if now else 2.0
    assert _evidence_status(rows) == ["label_change" if inside else "degrading"]


def test_complete_four_week_baseline_across_iso_year():
    rows = label_rows()
    for r in rows:
        monday = dt.date.fromisocalendar(2020, 50, 1)
        target = monday + dt.timedelta(weeks=int(r["week"][-2:]) - 45)
        r["week"] = fh.iso_week(target.isoformat())
    assert _evidence_status(rows, "2021-W02", dt.date(2021, 1, 18)) == ["label_change"]

@pytest.mark.parametrize("source", ["leaf", "evidence"])
def test_contradictory_duplicate_week_preserves_alarm(source):
    rows = label_rows()
    current = next(r for r in rows if r["source"] == source and r["week"] == "2026-W50")
    conflicting = dict(current, n=199)
    # 第一份 evidence 會用嚟判警報；同週另一份紀錄令降級依據有矛盾。
    if source == "evidence":
        rows.append(conflicting)
    else:
        rows.insert(0, conflicting)
    assert _evidence_status(rows) == ["degrading"]


@pytest.mark.parametrize("alarm_week", [43, 48])
@pytest.mark.parametrize("alarm", ["dead", "neutral", "source", "csv", "missing"])
def test_any_real_alarm_in_patrol_window_blocks_all_hints(alarm_week, alarm):
    rows = label_rows(start=39)
    field = "trial_speed_score"
    for n in range(39, 51):
        rows.append(dict(week=f"2026-W{n}", source="results_csv", field=field, n=300,
                         fill_rate=.4 if n == alarm_week and alarm == "csv" else .9))
    for r in rows:
        if r["week"] == "2026-W49" and r["source"] == "evidence":
            r["weak_rate"] = .59
        if r["week"] != f"2026-W{alarm_week}":
            continue
        if r["source"] == "leaf" and alarm in ("dead", "neutral"):
            r["neutral_rate"] = 1.0 if alarm == "dead" else .4
        if r["source"] == "provenance" and alarm == "source":
            r["top_share"] = .99
        if r["source"] == "provenance" and alarm == "missing":
            r["field"] = "another_field"
    assert _evidence_status(rows, "2026-W50") == ["label_change"]
    weeks = [f"2026-W{n}" for n in range(43, 51)]
    assert not fh.label_change_hints(rows, weeks, today=LABEL_TODAY)

def test_record_retries_keep_unkeyed_history_and_complete_legacy_denominators(tmp_path):
    root = _corpus(tmp_path)
    csv_path = _results_csv(tmp_path / "results.csv")
    ledger = tmp_path / "health.jsonl"
    old = [{"week": "2026-W20", "field": "unkeyed"}, {"week": "2026-W20", "source": "leaf"}, None]
    ledger.write_text("\n".join(map(json.dumps, old)))
    for path in root.glob(f"{WEEK_DAYS[-1]}*/*Logic.json"):
        payload = json.loads(path.read_text())
        for horse in list(payload["horses"].values())[:5]:
            horse["python_auto"]["feature_evidence_state"]["sectional_score"] = "missing"
        path.write_text(json.dumps(payload))
    fh.record("au", root, WEEK_DAYS[0], ledger, csv_path)
    rows = fh.read_ledger(ledger)
    assert all(r in rows for r in old)
    assert _evidence_status(rows, "2026-W35", TODAY) == ["label_change"]
    # 模擬上一版週帳；只重錄目標週未夠，重建完整近期基準先可以出提示。
    for r in rows:
        if r and r.get("source") == "leaf":
            r.pop("total_horses", None)
    ledger.write_text("\n".join(map(json.dumps, rows)))
    for since, expected in [(WEEK_DAYS[-1], "degrading"), (WEEK_DAYS[0], "label_change"),
                            (WEEK_DAYS[0], "label_change")]:
        fh.record("au", root, since, ledger, csv_path)
        actual = fh.read_ledger(ledger)
        assert len(actual) == len(rows) and all(r in actual for r in old)
        assert _evidence_status(actual, "2026-W35", TODAY) == [expected]
