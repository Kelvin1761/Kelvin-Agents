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
