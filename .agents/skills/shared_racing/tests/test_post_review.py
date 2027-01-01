"""自動覆盤（自學循環 L1）：核數、對市場、逐場表、跨日描述、輸出、排程接駁。"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1] / "scripts"
SKILLS = HERE.parents[2]
sys.path.insert(0, str(SCRIPTS))

import post_review as P  # noqa: E402


def test_snapshot_diagnosis_io_error_does_not_interrupt_reviews(monkeypatch, tmp_path):
    import errno
    import pair_autopsy
    import wongchoi_paths
    from datetime import datetime, timezone

    core = P._core()
    results = {1: []}
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *a: tmp_path / 'results.json')
    monkeypatch.setattr(core, 'load_structured_results', lambda *a: results)
    monkeypatch.setattr(core, 'select_prerace_snapshot', lambda *a: (None, None, datetime.now(timezone.utc)))
    monkeypatch.setattr(pair_autopsy, '_core', lambda: core)
    def broken_scandir(path):
        raise OSError(errno.EIO, 'disk error', '/private/secret')
    monkeypatch.setattr(P.os, 'scandir', broken_scandir)
    for _ in range(2):
        _, recon = P.meeting_detail('au', tmp_path, core)
        reason, got_results, snapshot = pair_autopsy._open_meeting_prerace('au', tmp_path)
        assert recon['reason'] == reason == 'snapshot_read_error'
        assert recon['results_races'] == 1 and got_results == results and snapshot is None
        assert P.reason_text(recon) == '快照讀取失敗'


def test_snapshot_diagnosis_sealed_names_io_error(monkeypatch, tmp_path):
    import json
    core = P._core()
    meeting = tmp_path / '2026-12-18 Test Race 1-7'
    snap = meeting / '_prediction_snapshots' / 'one'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T11:39:00+11:00'}))
    def fail(*args):
        raise OSError('disk read failed')
    monkeypatch.setattr(P.SealedSnapshot, 'names', fail)
    assert P.snapshot_reason(meeting, core, core.au_prerace_cutoff(meeting)) == {'reason': 'snapshot_read_error'}


@pytest.mark.parametrize("failure", ["directory", "manifest"])
def test_snapshot_diagnosis_permission_denied(monkeypatch, tmp_path, failure):
    import json
    import os
    core = P._core()
    meeting = tmp_path / '2026-12-18 Test Race 1-7'
    root = meeting / '_prediction_snapshots'
    for name, time in [('early', '11:39:00'), ('late', '12:54:19')]:
        snap = root / name
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'created_at': f'2026-12-18T{time}+11:00'}))
        (snap / 'Race_1_Auto_Scoring.csv').write_text('')
    cutoff = core.au_prerace_cutoff(meeting)
    assert P.snapshot_reason(meeting, core, cutoff)['earliest_snapshot'].endswith('11:39:00+11:00')
    if failure == 'directory':
        original = os.scandir
        def denied(path):
            if Path(path) == root:
                raise PermissionError('denied')
            return original(path)
        monkeypatch.setattr(os, 'scandir', denied)
    else:
        original = Path.stat
        def denied(self, *args, **kwargs):
            if self == root / 'early' / 'manifest.json':
                raise PermissionError('denied')
            return original(self, *args, **kwargs)
        monkeypatch.setattr(Path, 'stat', denied)
    for _ in range(2):
        assert P.snapshot_reason(meeting, core, cutoff) == {'reason': 'snapshot_read_error'}


def test_snapshot_reason_classification(tmp_path):
    import json
    from datetime import datetime
    core = P._core()
    meeting = tmp_path / '2026-12-18 Test Race 1-7'
    meeting.mkdir()
    cutoff = core.au_prerace_cutoff(meeting)
    assert P.snapshot_reason(meeting, core, cutoff)['reason'] == 'no_snapshot'
    snap = meeting / '_prediction_snapshots' / 'one'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T11:39:00+11:00'}))
    (snap / 'Race_1_Auto_Scoring.csv').write_text('')
    result = P.snapshot_reason(meeting, core, cutoff)
    assert result['reason'] == 'late_snapshot'
    assert datetime.fromisoformat(result['earliest_snapshot']).hour == 11
    (snap / 'Race_Snapshot_Scope.json').write_text('{"scope":"per_race"}')
    assert P.snapshot_reason(meeting, core, cutoff)['reason'] == 'per_race_only'
    (snap / 'Race_Snapshot_Scope.json').unlink()
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T11:30:00+11:00'}))
    assert P.snapshot_reason(meeting, core, cutoff)['reason'] == 'late_snapshot'
    assert P.snapshot_reason(meeting, core, cutoff) == P.snapshot_reason(meeting, core, cutoff)
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T11:29:59+11:00'}))
    assert core.select_prerace_snapshot(meeting, 'au')[0] == snap
    assert P.snapshot_reason(meeting, core, cutoff)['reason'] == 'snapshot_unusable'
    (snap / 'Race_Snapshot_Scope.json').write_text('[]')
    from sealed_snapshot import SnapshotCorrupt
    with pytest.raises(SnapshotCorrupt):
        P.snapshot_reason(meeting, core, cutoff)


def test_exclusion_report_does_not_change_counts(monkeypatch, tmp_path):
    import live_record_exclusions
    monkeypatch.setattr(live_record_exclusions, 'exclusion', lambda *args: {'reason': 'bad', 'detail': '原因'})
    monkeypatch.setattr(P, '_meeting_detail', lambda *a, **kw: ({}, {'meeting': 'm', 'results_races': 7, 'detail_races': 0, 'reason': None}))
    _, row = P.meeting_detail('hkjc', tmp_path, None)
    assert row['reason'] == 'excluded' and row['exclusion_reason'] == '原因'
    result = P._reconcile([row], [], 'date')
    assert result['missing_races'] == 7 and result['meetings'][0]['prob_races'] == 0
    assert '原因' in result['meetings'][0]['reason_text']


def _row(day, meeting, race, n, rank, pos, sp, p3=0.3, m3=0.3, cohorts=(), tags=()):
    return {"date": day, "meeting": meeting, "race": race, "n": n, "name": f"H{n}", "rank": rank, "pos": pos,
            "sp": sp, "p_top3": p3, "m_top3": m3, "p_win": 0.1, "m_win": 0.1, "hit3": int(pos <= 3),
            "cohorts": list(cohorts), "tags": list(tags)}


def test_generic_cohort_names_merge_variants():
    assert P._generic("久休 179 日復出") == P._generic("久休 200 日復出") == "久休 N 日復出"
    assert P._generic("騎練實績弱（Dan McGillivray）") == "騎練實績弱"
    assert P._cohort_key({"key": "dim:stability", "label": "近績質素高過同場（近3仗 5-9-8）"}) == "tag:近績質素高過同場"


def test_days_bins():
    assert P._days_bin(7) == "隔 ≤14 日" and P._days_bin(14) == "隔 ≤14 日"
    assert P._days_bin(90) == "休 ≥90 日" and P._days_bin(None) is None and P._days_bin("") is None
    assert P._days_bin(0) is None


def test_explain_uses_tag_impacts():
    x = {"tags": [{"label": "A", "impact": 3.0}, {"label": "B", "impact": -2.0}, {"label": "C", "impact": 1.0},
                  {"label": "D", "impact": -5.0}, {"label": "E", "impact": None}]}
    assert P._explain(x, True) == ["A（+3.0）", "C（+1.0）"]
    assert P._explain(x, False) == ["D（-5.0）", "B（-2.0）"]


def test_summary_counts_model_vs_market():
    day = "2026-12-01"
    rr = [_row(day, "m", 1, 1, 1, 1, 2.0), _row(day, "m", 1, 2, 2, 5, 3.0), _row(day, "m", 1, 3, 3, 2, 9.0),
          _row(day, "m", 1, 4, 4, 3, 4.0), _row(day, "m", 1, 5, 5, 4, 20.0)]
    for x, k in zip(rr, (1, 2, 4, 3, 5)):
        x["sp_rank"] = k
    s = P._summary(rr, {("m", 1): rr}, day)
    assert s["races"] == 1 and s["slots"] == 3
    assert s["model_top3_hits"] == 2          # 1、3 號
    assert s["market_top3_hits"] == 2         # SP 頭三 = 1、2、4 → 1、4 入
    assert s["model_top1_wins"] == 1 and s["fav_wins"] == 1 and s["winner_in_model_top5"] == 1


def test_reconcile_flags_missing_races():
    races = [{"meeting": "A", "date": "d"}] * 7 + [{"meeting": "B", "date": "d"}] * 8
    rc = P._reconcile([{"meeting": "A", "results_races": 8, "detail_races": 8, "reason": None},
                       {"meeting": "B", "results_races": 8, "detail_races": 8, "reason": None}], races, "d")
    assert not rc["ok"] and rc["missing_races"] == 1
    assert [m["missing"] for m in rc["meetings"]] == [1, 0]
    from collections import Counter
    full = [{"meeting": "A", "date": "d"}] * 8 + [{"meeting": "B", "date": "d"}] * 8
    rc = P._reconcile([{"meeting": "A", "results_races": 8, "detail_races": 8, "reason": None}], full, "d",
                      Counter({"A": 2}), Counter())
    assert not rc["ok"] and rc["unjoined_horses"] == 2 and rc["missing_races"] == 0   # 配唔到馬都唔准報 OK


def test_cohort_trail_excludes_today_and_reads_direction():
    rng = np.random.default_rng(0)
    rows = []
    for d in range(10):
        day = f"2026-11-{d + 10:02d}"
        for i in range(10):                     # 跨日：組別 X 實際入位率高過模型 0.3
            rows.append(_row(day, f"m{d}", 1, i, i + 1, 1 if i < 6 else 9, 5.0, p3=0.3, m3=0.6, cohorts=["tag:X"]))
    today = "2026-11-25"
    rows += [_row(today, "t", 1, i, i + 1, 1, 5.0, p3=0.3, m3=0.6, cohorts=["tag:X"]) for i in range(5)]
    out = P._cohorts(rows, today, [], rng)
    (c,) = out
    assert c["today_n"] == 5 and c["trail_n"] == 100          # 今日唔入跨日
    assert c["trail_model_resid_pp"] == 30.0 and c["trail_model_ci_pp"][0] > 0
    assert "跨日同方向" in c["reading"] and "配對 log-loss 市場較佳" in c["reading"]


def test_bootstrap_assigns_stable_order_to_simultaneous_cohorts(monkeypatch):
    # A set has process-specific ordering. Make the old iteration order
    # adversarial without relying on the machine's PYTHONHASHSEED.
    class ReversedSet(set):
        def __iter__(self):
            return iter(sorted(super().__iter__(), reverse=True))

    today = "2026-11-25"
    labels = ["tag:Z", "tag:A", "tag:A"]
    rows = [_row(today, "t", 1, i, i + 1, 1, 5.0, cohorts=labels) for i in range(P.TODAY_MIN_N)]
    monkeypatch.setattr(P, "set", ReversedSet, raising=False)
    out = P._cohorts(rows, today, [], np.random.default_rng(7))
    assert [c["cohort"] for c in out] == ["tag:A", "tag:Z"]
    assert all(c["today_n"] == len(rows) for c in out)


def test_small_cohorts_not_reported():
    today = "2026-11-25"
    rows = [_row(today, "t", 1, i, i + 1, 1, 5.0, cohorts=["tag:Y"]) for i in range(P.TODAY_MIN_N - 1)]
    assert P._cohorts(rows, today, [], np.random.default_rng(0)) == []


def test_render_and_telegram_text():
    rv = {"platform": "au", "date": "2026-12-01", "rules": "描述唔係判決",
          "reconciliation": {"ok": False, "missing_races": 1,
                             "meetings": [{"meeting": "A", "missing": 1, "reason": None}]},
          "summary": {"races": 1, "slots": 3, "model_top3_hits": 2, "market_top3_hits": 2, "model_top1_wins": 1,
                      "fav_wins": 1, "winner_in_model_top5": 1, "model_logloss_top3": 0.5, "market_logloss_top3": 0.48},
          "meetings": [{"meeting": "A", "labels": {"Good": 1}, "buckets": {}, "races": [
              {"race": 1, "label": "Good", "bucket": None,
               "under": [{"name": "U", "rank": 5, "pos": 2, "sp": 9.0, "why": ["X（-2.0）"]}], "over": []}]}],
          "cohorts": [], "window": {"n_days": 0}}
    md = P.render_md(rv)
    assert "核數" in md and "U（模型5→第2，$9.0）X（-2.0）" in md and "0.5000" in md
    tg = P.telegram_text(rv)
    assert "頭三入前三：模型 2/3・市場 2/3" in tg and "Good 1" in tg
    assert "error" not in tg.lower() and "失敗" not in tg        # 內容訊息唔夾錯誤句


def test_scheduler_wiring():
    au = (SKILLS / "au_racing" / "au_daily_auto" / "au_daily_schedule.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(au).body if isinstance(n, ast.FunctionDef) and n.name == "step_post_review")
    assert not [c for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                and c.func.attr == "warn"]
    assert "step_post_review(runlog, review_day)" in au
    hk = (SKILLS / "hkjc_racing" / "hkjc_daily_auto" / "hkjc_daily_schedule.py").read_text(encoding="utf-8")
    assert "update_post_review_async([meeting_dir])" in hk and 'POST_REVIEW = SHARED_SCRIPTS / "post_review.py"' in hk


def test_health_flags_missing_review(tmp_path, monkeypatch):
    import json as _json
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))

    class Mt:
        def __init__(self, name):
            self.name = name
    monkeypatch.setattr(P.M, "default_root", lambda plat: tmp_path)
    monkeypatch.setattr(P.M, "meeting_list", lambda plat, root: [Mt("2026-11-24 X"), Mt("2026-11-25 Y")])
    sys.path.insert(0, str(SKILLS / "shared_wong_choi"))
    import post_review_sports as SP
    monkeypatch.setattr(SP, "latest_settled", lambda plat, cutoff: "2026-11-25")
    ok, lines = P.health("2026-11-26")
    assert ok and all("未有覆盤" in x for x in lines)          # 未開始 = 提示
    d = tmp_path / "reviews" / "au"
    d.mkdir(parents=True)
    (d / "2026-11-24.json").write_text(_json.dumps({"reconciliation": {"ok": True}}))
    ok, lines = P.health("2026-11-26")
    assert not ok and "2026-11-25 未有覆盤" in lines[0]
    (d / "2026-11-25.json").write_text(_json.dumps({"reconciliation": {"ok": False, "missing_races": 2}}))
    ok, lines = P.health("2026-11-26")
    assert not ok and "2 場用唔到" in lines[0]


def test_health_names_unjoined_horses_not_zero_races(tmp_path, monkeypatch):
    """審計 2026-12-26 #7：淨係配唔到馬（missing 0）以前印「0 場用唔到」。"""
    import json as _json
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(P.M, "default_root", lambda plat: tmp_path)
    monkeypatch.setattr(P.M, "meeting_list", lambda plat, root: [])
    import post_review_sports as SP
    monkeypatch.setattr(SP, "latest_settled", lambda plat, cutoff: None)
    d = tmp_path / "reviews" / "au"
    d.mkdir(parents=True)
    (d / "2026-11-25.json").write_text(_json.dumps(
        {"reconciliation": {"ok": False, "missing_races": 0, "unjoined_horses": 3}}))
    ok, lines = P.health("2026-11-26")
    assert not ok and "3 匹馬配唔到" in lines[0] and "0 場用唔到" not in lines[0], lines


def test_health_hkjc_cutoff_uses_hong_kong_date(tmp_path, monkeypatch):
    """審計 2026-12-26 #6：悉尼 00:30 = 香港 21:30，當晚跑馬地未完，唔可以當「尋日完賽」。"""
    import json as _json
    from datetime import datetime, date
    from zoneinfo import ZoneInfo
    class FixedDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 21)
    monkeypatch.setattr(P, "Date", FixedDate)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(P.M, "default_root", lambda plat: tmp_path)

    class Mt:
        def __init__(self, name):
            self.name = name
    monkeypatch.setattr(P.M, "meeting_list", lambda plat, root:
                        [Mt("2026-12-19 ShaTin"), Mt("2026-12-20 HappyValley")] if plat == "hkjc" else [])
    import post_review_sports as SP
    monkeypatch.setattr(SP, "latest_settled", lambda plat, cutoff: None)
    d = tmp_path / "reviews" / "hkjc"
    d.mkdir(parents=True)
    (d / "2026-12-19.json").write_text(_json.dumps({"reconciliation": {"ok": True}}))
    now = datetime(2026, 12, 21, 0, 30, tzinfo=ZoneInfo("Australia/Sydney"))
    _ok, lines = P.health(now=now)
    hk = [x for x in lines if x.startswith("hkjc")]
    assert hk == ["hkjc：最新覆盤 2026-12-19，核數 OK"], lines
    _ok, lines = P.health(now=datetime(2026, 12, 21, 3, 0, tzinfo=ZoneInfo("Australia/Sydney")))
    assert any("hkjc：最近完賽 2026-12-20 未有覆盤" in x for x in lines)


def test_tennis_health_describes_scheduled_review_without_changing_verdict(tmp_path, monkeypatch):
    import json
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import post_review_sports as SP
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(P.M, "default_root", lambda plat: tmp_path)
    monkeypatch.setattr(P.M, "meeting_list", lambda plat, root: [])
    monkeypatch.setattr(SP, "latest_settled", lambda plat, cutoff: "2026-12-19" if plat == "tennis" else None)
    path = tmp_path / "reviews" / "tennis"
    path.mkdir(parents=True)
    (path / "2026-12-18.json").write_text(json.dumps({"reconciliation": {"ok": True}}))
    syd = ZoneInfo("Australia/Sydney")
    ok, lines = P.health("2026-12-20", now=datetime(2026, 12, 20, 5, tzinfo=syd))
    assert not ok and any("2026-12-19 未有覆盤" in s and "等今日 18:00 排程" in s for s in lines), lines
    ok, lines = P.health("2026-12-20", now=datetime(2026, 12, 20, 18, tzinfo=syd))
    assert not ok and any("2026-12-19 未有覆盤" in s and "等今日" not in s for s in lines)
    monkeypatch.setattr(SP, "latest_settled", lambda plat, cutoff: "2026-12-18" if plat == "tennis" else None)
    (path / "2026-12-18.json").unlink()
    (path / "2026-12-17.json").write_text(json.dumps({"reconciliation": {"ok": True}}))
    ok, lines = P.health("2026-12-20", now=datetime(2026, 12, 20, 5, tzinfo=syd))
    assert not ok and any("2026-12-18 未有覆盤" in s and "等今日" not in s for s in lines)


def test_build_joins_and_window(monkeypatch, tmp_path):
    """build：只用有賽前快照嘅場；配唔到排名嘅馬唔入低估表、核數唔 OK；跨日唔包今日。"""
    from collections import Counter
    day = "2026-11-25"
    def race(d, m, rk_ok=True, snap=True):
        return {"date": d, "meeting": m, "race": 1, "published_at": "x" if snap else None,
                "rows": [{"n": i, "ability": 70 - i, "pos": i, "sp": 2.0 + i} for i in (1, 2, 3, 4, 5)]}
    races = [race("2026-11-24", "2026-11-24 Old"), race(day, "2026-11-25 Today"), race(day, "2026-11-25 Post", snap=False)]
    params = {"a": 0.0, "alpha": 0.08, "gamma": 1.1, "beta_win": 0.08}
    monkeypatch.setattr(P.M, "collect", lambda plat, root, until, shared_au: (races, {}))
    def walk_forward(rs, plat, *, output_days):
        assert output_days == 6 and plat == "au"
        assert len(rs) == 2 and all(r["published_at"] for r in rs)
        return {"2026-11-24": params, day: params}
    monkeypatch.setattr(P.M, "walk_forward", walk_forward)

    class Mt:
        def __init__(self, name):
            self.name = name
    monkeypatch.setattr(P.M, "meeting_list", lambda plat, root: [Mt("2026-11-24 Old"), Mt("2026-11-25 Today")])
    monkeypatch.setattr(P, "_core", lambda: type("Core", (), {"au_prerace_cutoff": staticmethod(lambda m: True)})())

    def detail(plat, m, core, *, snapshot_out=None):
        ranks = {1: 4, 2: 1, 3: 2, 4: 3} if m.name == "2026-11-25 Today" else {i: i for i in (1, 2, 3, 4, 5)}  # 5 號冇排名
        return ({(1, n): {"name": f"H{n}", "rank": r, "tags": [], "cohorts": ["tag:X"]} for n, r in ranks.items()},
                {"meeting": m.name, "results_races": 1, "detail_races": 1, "reason": None})
    monkeypatch.setattr(P, "meeting_detail", detail)
    monkeypatch.setattr(P, "_meetings", lambda *a: [])
    rv = P.build("au", day, root=tmp_path, trail_days=5)
    rc = rv["reconciliation"]
    assert rc["unjoined_horses"] == 1 and not rc["ok"]            # today 5 號
    assert rv["summary"]["races"] == 1                           # post（冇快照）唔計
    assert rv["window"]["days"] == ["2026-11-24"]                # 跨日唔包今日


def _au_mixed_fixture():
    """20 個暖身賽日 + 目標日兩場六匹：一場頭三齊、一場 [1,3,3,...]（欠第二名）。"""
    from datetime import date, timedelta
    rng = np.random.default_rng(3)
    races, d0 = [], date(2026, 10, 1)
    for i in range(20):
        d = (d0 + timedelta(days=i)).isoformat()
        for k in (1, 2):
            size = 5 + k
            pos = rng.permutation(size) + 1
            races.append({"date": d, "meeting": f"{d} W", "race": k, "published_at": "x",
                          "rows": [{"n": n, "ability": float(70 - 3 * n + rng.normal(0, 4)), "pos": int(pos[n - 1]),
                                    "sp": 2.0 + n} for n in range(1, size + 1)]})
    day = "2026-10-21"
    for k, pos in ((1, [1, 2, 3, 4, 5, 6]), (2, [1, 3, 3, 4, 5, 6])):
        races.append({"date": day, "meeting": f"{day} T", "race": k, "published_at": "x",
                      "rows": [{"n": n, "ability": 70.0 - 3 * n, "pos": p, "sp": 2.0 + n}
                               for n, p in zip(range(1, 7), pos)]})
    return races, day


def test_ineligible_race_same_sample_as_calibration_and_reconciled(monkeypatch, tmp_path):
    """I376 後續：校準剔走頭三唔完整嘅場，覆盤摘要／明細／核數要用同一份合資格清單，剔走嘅另列原因。"""
    races, day = _au_mixed_fixture()
    for name in {r["meeting"] for r in races}:
        (tmp_path / name).mkdir(exist_ok=True)
    monkeypatch.setattr(P.M, "collect", lambda plat, root, until, shared_au: (races, {}))
    monkeypatch.setattr(P.M, "meeting_list", lambda plat, root: sorted(tmp_path.iterdir()))
    real = P.M._core()
    core = type("Core", (), {"au_prerace_cutoff": staticmethod(lambda m: True),
                             "performance_label_from_rows": staticmethod(real.performance_label_from_rows)})()
    monkeypatch.setattr(P, "_core", lambda: core)

    def detail(plat, m, core, *, snapshot_out=None):
        mine = [r for r in races if r["meeting"] == m.name]
        return ({(r["race"], x["n"]): {"name": f"H{x['n']}", "rank": x["n"], "tags": [], "cohorts": ["tag:X"]}
                 for r in mine for x in r["rows"]},
                {"meeting": m.name, "results_races": len(mine), "detail_races": len(mine), "reason": None})
    monkeypatch.setattr(P, "meeting_detail", detail)
    monkeypatch.setattr(P, "_pair_autopsy", lambda *a: {})
    assert len([r for r in P.M.eligible(races, "au") if r["date"] == day]) == 1      # 校準 1 場
    rv = P.build("au", day, root=tmp_path, trail_days=5)
    assert rv["probability"]["available"]
    assert rv["summary"]["races"] == 1                                      # 以前 2
    assert sum(len(m["races"]) for m in rv["meetings"]) == 1
    rc = rv["reconciliation"]
    assert not rc["ok"] and rc["missing_races"] == 1                        # 以前 ok=True
    (m,) = rc["meetings"]
    assert m["ineligible_races"] == [{"race": 2, "reason": "incomplete_top_three"}]
    assert m["reason"] == "ineligible:incomplete_top_three"


def test_hkjc_incidents_parse_and_flag(tmp_path):
    import json as _json
    raw = {"1": {"race_no": 1, "incident_report":
                 "1 4 頌星 (K343) 賽後須抽取樣本檢驗。 2 10 銳一 (J037) 接近千四米處時受阻，須收慢。 "
                 "3 5 獎星 (H087) 大部分途程在沒有遮擋下走外疊。 4 8 快樂老撾 (J115) 出閘緩慢。",
                 "results": [{"horse_no": "4", "horse_name": "頌星(K343)"}, {"horse_no": "10", "horse_name": "銳一(J037)"},
                             {"horse_no": "5", "horse_name": "獎星(H087)"}, {"horse_no": "8", "horse_name": "快樂老撾(J115)"},
                             {"horse_no": "2", "horse_name": "無報告(K001)"}]}}
    f = tmp_path / "2026-11-25_HappyValley_全日賽果.json"
    f.write_text(_json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    inc = P.hkjc_incidents(f)[1]
    assert inc[4]["labels"] == [] and "樣本" in inc[4]["text"]
    assert inc[10]["labels"] == ["受阻"] and inc[5]["labels"] == ["走外疊冇遮擋"] and inc[8]["labels"] == ["出閘慢"]
    assert 2 not in inc


def test_render_shows_incident_column():
    inc = {"labels": ["受阻"], "text": "接近千四米處時受阻。"}
    rv = {"platform": "hkjc", "date": "2026-11-25", "rules": "r",
          "reconciliation": {"ok": True, "missing_races": 0, "meetings": []},
          "summary": {"races": 1, "slots": 3, "model_top3_hits": 1, "market_top3_hits": 1, "model_top1_wins": 0,
                      "fav_wins": 0, "winner_in_model_top5": 1, "model_logloss_top3": None, "market_logloss_top3": None},
          "meetings": [{"meeting": "HV", "labels": {"Miss": 1}, "buckets": {}, "incident_reports": True,
                        "over_total": 1, "over_with_incident": 1, "races": [
                            {"race": 1, "label": "Miss", "bucket": None, "under": [],
                             "over": [{"name": "O", "rank": 1, "pos": 9, "sp": 3.0, "why": [], "incident": inc}],
                             "model_top3_report": [{"name": "O", "rank": 1, "pos": 9, "labels": ["受阻"], "text": inc["text"]}]}]}],
          "cohorts": [], "window": {"n_days": 0}}
    md = P.render_md(rv)
    assert "賽後報告（模型頭三）" in md and "〔受阻〕" in md and "1 匹有賽中事件" in md
    assert "賽後報告：被高估 1 匹入面 1 匹有賽中事件" in P.telegram_text(rv)


def test_missing_cutoff_excludes_snapshot(monkeypatch, tmp_path):
    meeting = tmp_path / "2026-11-25 Test"
    meeting.mkdir()
    (meeting / "全日賽果.json").write_text("{}")
    class Core:
        def load_structured_results(self, *args): return {1: {}}
        def select_prerace_snapshot(self, *args): return (tmp_path, "published", None)
        def load_prediction_rows(self, *args): raise AssertionError("must not load")
    detail, recon = P.meeting_detail("hkjc", meeting, Core())
    assert detail == {} and recon["reason"] == "缺開跑時間"
    result = P._reconcile([recon], [], "2026-11-25")
    assert result["missing_races"] == 1 and not result["ok"]


def test_new_atom_cohorts_reach_quarter_filter():
    import post_review as review
    keys = [review._cohort_key({'key': 'x', 'label': label}) for label in
            ('同場未上過名（Randwick 2戰）', '大幅縮程（1600→1200米）', '休後第三仗')]
    assert keys == ['venue:同場未上過名', 'trip:大幅縮程', 'prep:休後第三仗']
    from quarterly_screen import evaluate
    for key in keys:
        result = evaluate(('au', (key,), 'model_over'),
                          [{'cohorts': keys, 'date': '2026-12-01', 'p': 0.3, 'y': 0}], 1)
        assert result['n'] == 1


def test_meeting_detail_hkjc_dates_and_au_legacy(monkeypatch, tmp_path):
    import json
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text('{}')
    horses = {'1': {'horse_number': 1, 'days_since_last': 20,
                     '_data': {'recent_6_detail': '第1仗(26/04/2026 第三班): 5名'}},
              '2': {'horse_number': 2, 'days_since_last': 20, '_data': 'invalid'}}
    (meeting / 'Race_1_Logic.json').write_text(json.dumps({'race_analysis': {'race_date': '2026-09-06'}, 'horses': horses}))
    class Core:
        def find_existing_results_file(self, *args): return meeting / '全日賽果.json'
        def load_structured_results(self, *args): return {1: {'results': []}}
        def select_prerace_snapshot(self, *args): return meeting, 'published', 'cutoff'
        def load_prediction_rows(self, *args): return {1: [{'horse_no': 1}, {'horse_no': 2}]}
    monkeypatch.setattr(P, 'hkjc_incidents', lambda _: {})
    hk, _ = P.meeting_detail('hkjc', meeting, Core())
    assert hk[(1, 1)]['cohorts'] == ['days:休 ≥90 日']
    assert hk[(1, 2)]['cohorts'] == []
    au, _ = P.meeting_detail('au', meeting, Core())
    assert au[(1, 1)]['cohorts'] == ['days:隔 15–35 日']
    assert au[(1, 2)]['cohorts'] == ['days:隔 15–35 日']


def test_meeting_detail_ignores_appended_postrace_snapshot(monkeypatch, tmp_path):
    import json
    from datetime import datetime, timezone
    core = P._core()
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text('{}')
    root = meeting / 'Prediction_Snapshots'
    early = root / 'early'
    early.mkdir(parents=True)
    (early / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-08T02:00:00+00:00'}))
    (early / 'Race_1_Auto_Scoring.csv').write_text('')
    logic = {'race_analysis': {'race_date': '2026-12-08'}, 'horses': {'1': {
        'horse_number': 1, 'days_since_last': 20,
        '_data': {'recent_6_detail': '第1仗(29/10/2026 第四班): 5名'}}}}
    (early / 'Race_1_Logic.json').write_text(json.dumps(logic))
    monkeypatch.setattr(core, 'first_post_time', lambda _: datetime(2026, 12, 8, 6, tzinfo=timezone.utc))
    monkeypatch.setattr(core, 'load_structured_results', lambda *args: {1: {'results': []}})
    monkeypatch.setattr(core, 'load_prediction_rows', lambda *args: {1: [{'horse_no': 1}]})
    monkeypatch.setattr(P, 'hkjc_incidents', lambda _: {})
    before, _ = P.meeting_detail('hkjc', meeting, core)
    late = root / 'late'
    late.mkdir()
    (late / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-08T07:00:00+00:00'}))
    (late / 'Race_1_Auto_Scoring.csv').write_text('')
    logic['horses']['1']['_data']['recent_6_detail'] = '第1仗(01/12/2026 第四班): 5名'
    (late / 'Race_1_Logic.json').write_text(json.dumps(logic))
    after, _ = P.meeting_detail('hkjc', meeting, core)
    assert before[(1, 1)]['cohorts'] == ['days:隔 36–89 日']
    assert after == before
def test_au_new_cohort_uses_only_selected_snapshot(tmp_path, monkeypatch):
    import json
    import hashlib
    import sys
    from datetime import datetime, timezone
    sys.path.insert(0, str(P.REPO / '.agents/skills/shared_wong_choi/tests'))
    from test_learning_time_join import _fixture, _raw
    import learning_snapshot_observer as observer
    _, key, manifest, sources = _fixture('au')
    meeting = tmp_path / key['meeting']
    meeting.mkdir()
    snapshot = tmp_path / 'sealed'
    snapshot.mkdir()
    logic = json.loads(sources['Race_1_Logic.json'])
    logic['horses']['1'].update(career_race_starts=0, _data={'career_record_line': '0 : 0-0-0'})
    sources['Race_1_Logic.json'] = _raw(logic)
    manifest['files'] = [{'name': n, 'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b)} for n, b in sources.items()]
    (snapshot / 'manifest.json').write_bytes(_raw(manifest))
    for name, data in sources.items():
        (snapshot / name).write_bytes(data)
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 1, tzinfo=timezone.utc))

    class Core:
        def find_existing_results_file(self, *args): return meeting / 'results.json'
        def load_structured_results(self, *args): return {1: {'results': [{'horse_no': 1, 'placing': 1}]}}
        def select_prerace_snapshot(self, *args): return snapshot, 'before', 'start'
        def load_prediction_rows(self, *args): return {1: [{'horse_no': 1, 'horse_name': 'A', 'rank': 1}]}

    detail, _ = P.meeting_detail('au', meeting, Core())
    assert 'career:初出' in detail[(1, 1)]['cohorts']
    (meeting / 'Race_1_Logic.json').write_text('{"horses":{"1":{"career_race_starts":5}}}')
    assert P.meeting_detail('au', meeting, Core())[0] == detail
    rows = [_row('2026-12-08', 'm', 1, i, i + 1, 1, 5, cohorts=detail[(1, 1)]['cohorts']) for i in range(4)]
    assert any(c['cohort'] == 'career:初出' for c in P._cohorts(rows, '2026-12-08', [], np.random.default_rng(1)))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: None)
    assert 'career:初出' not in P.meeting_detail('au', meeting, Core())[0][(1, 1)]['cohorts']
    (snapshot / 'Race_Start_Times.sealed.json').unlink()
    assert 'career:初出' not in P.meeting_detail('au', meeting, Core())[0][(1, 1)]['cohorts']


def test_legacy_logic_and_bootstrap_isolation(tmp_path):
    import json
    for value in ([], None, {'horses': []}, {'horses': {'1': None}}):
        (tmp_path / 'Race_1_Logic.json').write_text(json.dumps(value))
        assert P._logic_horses(tmp_path, 1) == {}
    rows = [_row(f'2026-11-{d:02}', 'm', 1, i, i + 1, (i % 4) + 1, 5,
                 p3=.1 + i * .03, cohorts=['tag:old'])
            for d in range(1, 7) for i in range(8)]
    rows += [_row('2026-12-08', 'm', 1, i, i + 1, 1, 5, cohorts=['tag:old']) for i in range(4)]
    before = P._cohorts(rows, '2026-12-08', [], np.random.default_rng(42))
    for row in rows:
        row['cohorts'].insert(0, 'career:初出')
    after = P._cohorts(rows, '2026-12-08', [], np.random.default_rng(42))
    assert before == [c for c in after if c['cohort'] == 'tag:old']


def test_bad_horse_numbers_and_nested_logic_do_not_abort(tmp_path):
    import json
    (tmp_path / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {'horse_number': float('inf')}, '2': {'python_auto': []}, '3': {'python_auto': {'summary': [], 'preparation_cycle': []}}}}))
    horses = P._logic_horses(tmp_path, 1)
    assert 1 not in horses
    assert P._tags(horses[2]['python_auto']) == []
    assert P._tags(horses[3]['python_auto']) == []


def test_tags_ignore_numeric_keys_and_labels():
    pa = {"tags": {"good": [{"key": 7, "label": "x"}, {"key": "k", "label": 5}]}}
    rows = P._tags(pa)
    assert [(r["key"], r["label"]) for r in rows] == [("k", "k")]


def test_build_keeps_report_when_witness_goes_offline_at_close(monkeypatch):
    import contextlib
    import learning_snapshot_observer as obs

    @contextlib.contextmanager
    def flaky_batch():
        yield
        raise obs.WitnessOffline("offline")

    monkeypatch.setattr(obs, "observation_batch", flaky_batch)
    monkeypatch.setattr(P, "_build", lambda *a, **k: {"day": "2026-12-01"})
    got = P.build("au", "2026-12-01")
    assert got == {"day": "2026-12-01", "atoms_witness": "pending"}


def test_build_drops_new_atoms_when_witness_changes_at_close(monkeypatch):
    import contextlib
    import learning_snapshot_observer as obs

    @contextlib.contextmanager
    def changed_batch():
        yield
        raise obs.WitnessChanged("conflict")

    monkeypatch.setattr(obs, "observation_batch", changed_batch)
    monkeypatch.setattr(P, "_build", lambda *a, **k: {"skip": P._SKIP_NEW_ATOMS.get()})
    assert P.build("au", "2026-12-01") == {"skip": True, "atoms_witness": "pending"}


def test_au_candidate_prefilter_definite_negatives_and_uncertainty():
    horse = {'horse_number': 1, 'career_race_starts': 0,
             '_data': {'career_record_line': '0: 0-0-0'},
             'python_auto': {'score_provenance': {'jockey_score': 'official',
                 'sectional_score': 'official', 'pace_figure_score': 'official'},
                 'feature_evidence_state': {'jockey_score': 'observed',
                 'sectional_score': 'observed', 'pace_figure_score': 'observed'}}}
    race = {'speed_map': {'official_settle': {'1': 1}, 'our_settle': {'1': 2}}}
    doc = {'horses': {'1': horse}, 'race_analysis': race}
    assert P._au_candidates(doc, 1) == (P.AU_NEW_ATOMS[0],)
    horse['career_race_starts'] = 1
    horse['_data']['career_record_line'] = '1: 0-0-0'
    horse['python_auto']['feature_evidence_state']['jockey_score'] = 'fallback'
    horse['python_auto']['feature_evidence_state']['sectional_score'] = 'missing'
    race['speed_map']['our_settle']['1'] = 5
    assert P._au_candidates(doc, 1) == P.AU_NEW_ATOMS[1:]
    horse['career_race_starts'] = 3
    horse['_data']['career_record_line'] = '3: 0-0-0'
    horse['python_auto']['feature_evidence_state'].update(jockey_score='observed', sectional_score='observed')
    race['speed_map']['our_settle']['1'] = 2
    assert P._au_candidates(doc, 1) == ()
    horse['_data']['career_record_line'] = 'bad'
    assert P._au_candidates(doc, 1) == P.AU_NEW_ATOMS[:2]
    assert P._au_candidates(doc, 2) == P.AU_NEW_ATOMS
    doc['horses']['duplicate'] = dict(horse)
    assert P._au_candidates(doc, 1) == P.AU_NEW_ATOMS
    del doc['horses']['duplicate']
    horse['python_auto'] = 'bad'
    assert P._au_candidates(doc, 1) == P.AU_NEW_ATOMS


def test_au_prefilter_keeps_evidence_verification(monkeypatch, tmp_path):
    import learning_sealed_extract as sealed
    calls = []
    def reject(snapshot, key, candidates):
        calls.append(tuple(candidates))
        return set()
    monkeypatch.setattr(sealed, 'verified_au_atoms', reject)
    candidates = (P.AU_NEW_ATOMS[0], P.AU_NEW_ATOMS[3])
    assert P._au_sealed_atoms(tmp_path, 'meeting', 1, 1, candidates) == []
    assert P._au_sealed_atoms(tmp_path, 'meeting', 1, 1, ()) == []
    assert calls == [candidates]


def test_au_prefilter_empty_cannot_claim_a_positive_atom(monkeypatch, tmp_path):
    import learning_sealed_extract as sealed
    horse = {'horse_number': 1, 'career_race_starts': 3,
             '_data': {'career_record_line': '3: 0-0-0'},
             'python_auto': {'score_provenance': {'jockey_score': 'official',
                 'sectional_score': 'official', 'pace_figure_score': 'official'},
                 'feature_evidence_state': {'jockey_score': 'observed',
                 'sectional_score': 'observed', 'pace_figure_score': 'observed'}}}
    doc = {'horses': {'1': horse}, 'race_analysis': {'speed_map':
           {'official_settle': {'1': 1}, 'our_settle': {'1': 2}}}}
    candidates = P._au_candidates(doc, 1)
    assert not candidates
    def forbidden(*args):
        raise AssertionError('empty candidates should not require verifier')
    monkeypatch.setattr(sealed, 'verified_au_atoms', forbidden)
    assert P._au_sealed_atoms(tmp_path, 'meeting', 1, 1, candidates) == []


def test_au_prefilter_uncertainty_requires_all_verification(monkeypatch, tmp_path):
    import learning_sealed_extract as sealed
    candidates = P._au_candidates({'horses': {}, 'race_analysis': {}}, 1)
    assert candidates == P.AU_NEW_ATOMS
    calls = []
    def offline(snapshot, key, tested):
        calls.append(tuple(tested))
        raise P.WitnessOffline('unavailable')
    monkeypatch.setattr(sealed, 'verified_au_atoms', offline)
    with pytest.raises(P.WitnessOffline):
        P._au_sealed_atoms(tmp_path, 'meeting', 1, 1, candidates)
    assert calls == [P.AU_NEW_ATOMS]


def test_au_detail_rank_follows_official_rows_and_keeps_engine_rank(tmp_path):
    """收據式（K187）：rank 跟正式排名（official_prediction_rows），組別用 engine_rank（純引擎）。"""
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    result = meeting / 'results.json'
    result.write_text('{}')
    class Core:
        def find_existing_results_file(self, *args): return result
        def load_structured_results(self, *args): return {1: {'results': []}, 2: {'results': []}}
        def select_prerace_snapshot(self, *args): return meeting, 'published', 'cutoff'
        def load_prediction_rows(self, *args): raise AssertionError('must read official rows')
        def official_prediction_rows(self, *args):
            return {1: [{'horse_no': 1, 'rank': 2, 'engine_rank': 1}, {'horse_no': 3, 'rank': 1, 'engine_rank': 2}],
                    2: [{'horse_no': 2, 'rank': 1}]}
    detail, _recon = P.meeting_detail('au', meeting, Core())
    assert detail[(1, 1)]['rank'] == 2 and detail[(1, 1)]['engine_rank'] == 1
    assert detail[(1, 3)]['rank'] == 1 and detail[(1, 3)]['engine_rank'] == 2
    assert 'engine_rank' not in detail[(2, 2)]          # 冇收據嘅場次：同以前一樣冇 engine_rank
def test_cohort_market_claim_requires_paired_logloss_evidence():
    rows = []
    for day in range(4):
        for i in range(100):
            rows.append({'date': f'2026-01-0{day + 1}', 'cohorts': ['x'], 'tags': [],
                         'hit3': i % 2, 'p_top3': .5, 'm_top3': .25})
    rows.extend(dict(rows[0], date='2026-01-05') for _ in range(P.TODAY_MIN_N))
    entry = P._cohorts(rows, '2026-01-05', [], np.random.default_rng(7))[0]
    assert entry['trail_paired_n'] == 400
    assert entry['trail_paired_ll_ci'][0] > 0
    assert '市場啱、模型錯' not in entry['reading']
    reading = P._reading({'today_resid_pp': 1, 'trail_model_ci_pp': [1, 5],
                          'trail_market_ci_pp': [-30, 30], 'trail_paired_ll_ci': [.1, .2]})
    assert '模型較佳' in reading and '市場啱、模型錯' not in reading


def test_sports_reconciliation_failure_does_not_claim_zero_races(tmp_path, monkeypatch):
    import json
    import post_review_sports as SP
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(P.M, 'default_root', lambda plat: tmp_path)
    monkeypatch.setattr(P.M, 'meeting_list', lambda plat, root: [])
    monkeypatch.setattr(SP, 'latest_settled', lambda plat, cutoff: None)
    path = tmp_path / 'reviews' / 'nba'
    path.mkdir(parents=True)
    (path / '2026-12-19.json').write_text(json.dumps({'reconciliation': {'ok': False, 'legs_settled': 0}}))
    ok, lines = P.health('2026-12-20')
    nba = next(line for line in lines if line.startswith('nba'))
    assert not ok and '核數' in nba and '0 場用唔到' not in nba


def test_reconciliation_reason_text_complete_legacy_and_corrupt():
    rc = P._reconcile([{'meeting': 'A', 'results_races': 1, 'reason': None}],
                      [{'meeting': 'A', 'date': 'd'}], 'd')
    assert rc['meetings'][0]['reason_text'] == ''
    assert P.reason_text({'reason': 'no_snapshot', 'missing': 1}) == '未有合資格快照（舊覆盤未細分）'
    assert P.reason_text({'reason': 'no_snapshot', 'reason_text': '完全冇快照', 'missing': 1}) == '完全冇快照'
    assert P.reason_text({'reason': '封存快照壞咗：/Users/imac/private/manifest.json', 'missing': 1}) == '封存快照損壞／讀取失敗'


def test_au_update_uses_latest_completed_prejump_and_keeps_baseline(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    import sys
    sys.path.insert(0, str(P.SHARED.parent / "au_racing/au_wong_choi_auto/scripts"))
    import au_sectional_audit as audit
    when = datetime(2026, 12, 28, 1, tzinfo=timezone.utc)
    meeting = tmp_path / "2026-12-28 Test Race 1-1"
    def snapshot(name, minute, rows):
        doc = {"horses": {str(n): {"horse_name": horse, "jockey": rider, "horse_number": str(n)}
                          for n, horse, rider in rows}}
        return SimpleNamespace(path=meeting / name, created=when + timedelta(minutes=minute),
                               completed=when + timedelta(minutes=minute + 1),
                               verified=lambda _: json.dumps(doc).encode())
    old = snapshot("full", 0, [(1, "One", ""), (2, "Two", "J"), (3, "Three", "T")])
    new = snapshot("early", 7, [(1, "One", "New Jockey")])
    boundary = snapshot("at-jump", 9, [(1, "One", "Too Late")])
    options = [(old, False), (new, True), (boundary, True)]
    monkeypatch.setattr(audit, "_options", lambda *_: ({1: options}, {1: when + timedelta(minutes=10)}))
    def predictions(path, platform):
        names = ["One", "Two", "Three"] if path == old.path else ["One"]
        return {1: [dict(horse_no=i, horse_name=name, rank=len(names)-i+1) for i, name in enumerate(names, 1)]}
    core = SimpleNamespace(official_prediction_rows=predictions, find_existing_results_file=lambda *_: "results",
                           load_structured_results=lambda *_: {1: {"scratched_horse_numbers": [2]}},
                           scratched_numbers=P._core().scratched_numbers)
    for _ in range(2):
        item = P.au_race_updates(meeting, old.path, core)["1"]
        assert (item["baseline"], item["update"]) == ("full", "early")
        assert [c["status"] for c in item["changes"]] == ["更新", "退出", "逐場未列"]
        assert "正式排名 3 → 1" in P.render_race_update(item)
    options.append((snapshot("tie", 7, [(1, "One", "R")]), True))
    assert "同時" in P.au_race_updates(meeting, old.path, core)["1"]["status"]
    options[:] = [(old, False), (boundary, True)]
    assert "未有" in P.au_race_updates(meeting, old.path, core)["1"]["status"]
    options.append((snapshot("mismatch", 7, [(1, "Another", "R")]), True))
    assert "未核實" in P.au_race_updates(meeting, old.path, core)["1"]["status"]


def test_au_update_refuses_conflicting_numbers_and_unknown_published_rank():
    import json
    from types import SimpleNamespace
    entries = {"1": {"horse_number": 1, "horse_name": "One"}}
    seal = SimpleNamespace(verified=lambda _: json.dumps({"horses": entries}).encode())
    rows = [dict(horse_no=1, horse_name="One", rank=999, derived_rank=1)]
    field = P._comparison_field(seal, 1, rows)
    assert field[1]["rank"] is None and field[1]["engine_rank"] is None
    entries["2"] = {"horse_number": 1, "horse_name": "One"}
    with pytest.raises(ValueError, match="馬號"):
        P._comparison_field(seal, 1, rows)


def test_result_coverage_distinguishes_absent_void_and_conflicting_marker(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    day = "2026-12-18"
    folder = tmp_path / (day + " Example Race 1-2")
    folder.mkdir()
    core = SimpleNamespace(find_existing_results_file=lambda *a: None)
    marker = folder / "AU_Settlement_Status.json"
    for status, identity, expected in [(None, None, "未能核實"), ("void", "wrong", "未能核實"),
                                       ("void", folder.name, "已取消")]:
        if status:
            marker.write_text(json.dumps({"schema_version": "wong-choi-au-settlement-status/v1",
                "event_id": identity, "settlement_state": status, "reason": "weather",
                "recorded_at": day, "expected_races": [1, 2], "races_with_results": []}))
        _, row = P.meeting_detail("au", folder, core)
        rc = P._reconcile([row], [], day)
        assert rc["ok"] and rc["missing_races"] == 0  # frozen forward reads these
        review = {"platform": "au", "date": day, "summary": {"races": 0},
                  "reconciliation": rc, "meetings": [], "cohorts": []}
        md = P.render_md(review)
        assert folder.name in md and expected in md


@pytest.mark.parametrize("delivery", ["disabled", "dry_run"])
def test_racing_review_marker_only_on_delivery(tmp_path, monkeypatch, delivery):
    import racing_telegram as T
    import review_ai
    day = "2026-12-18"
    monkeypatch.setattr(P, "build", lambda *a: {"summary": {"races": 1}, "reconciliation": {"ok": True}})
    monkeypatch.setattr(P, "render_md", lambda *a: "day")
    monkeypatch.setattr(P, "telegram_text", lambda *a: "message")
    monkeypatch.setattr(review_ai, "spawn_daily", lambda *a: None)
    statuses = iter([delivery, "sent"])
    def send(text, *, audience):
        assert audience == "content"
        return {"ok": True, "status": next(statuses)}
    monkeypatch.setattr(T, "send_message", send)
    for delivered in [False, True, True]:
        assert P.main(["--platform", "au", "--date", day, "--telegram", "--output-dir", str(tmp_path)]) == 0
        assert (tmp_path / f".{day}.telegram-sent").exists() is delivered


def test_unverified_meeting_is_visible_in_manual_and_health_summary(tmp_path, monkeypatch, capsys):
    import post_review_sports as sports
    day = "2026-12-18"
    row = {"meeting": "Example", "reason": "no_results", "results_races": 0}
    review = {"summary": {"races": 0}, "reconciliation": P._reconcile([row], [], day)}
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(P, "build", lambda *a: review)
    monkeypatch.setattr(P, "render_md", lambda *a: "report")
    monkeypatch.setattr(P.M, "default_root", lambda plat: tmp_path)
    monkeypatch.setattr(P.M, "meeting_list", lambda *a: [])
    monkeypatch.setattr(sports, "latest_settled", lambda *a: None)
    assert P.main(["--platform", "au", "--date", day]) == 0
    ok, lines = P.health("2026-12-19")
    assert ok
    for text in [capsys.readouterr().out, lines[0]]:
        assert "Example" in text and "原因未能核實" in text and "有賽果場次核數 OK" in text
