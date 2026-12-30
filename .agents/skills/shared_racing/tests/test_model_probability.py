"""校準模型機率（EXP-20261125-07）：防前視、同 AU 判決尺 bit-identical、機率加總。"""
from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "shared_racing" / "scripts"))

import model_probability as MP  # noqa: E402
import au_logloss_ruler as L  # noqa: E402


def fixture(days=35, races_per_day=4, seed=3, start="2026-08-10"):
    rng = np.random.default_rng(seed)
    d0 = date.fromisoformat(start)
    out = []
    for i in range(days):
        d = (d0 + timedelta(days=i)).isoformat()
        for r in range(races_per_day):
            n = int(rng.integers(5, 15))
            ab = rng.normal(60, 6, n)
            order = np.argsort(-(ab * 0.15 + rng.gumbel(size=n)))
            pos = np.empty(n, int)
            pos[order] = np.arange(1, n + 1)
            out.append({"date": d, "meeting": f"{d} Track", "race": r + 1,
                        "rows": [{"ability": float(a), "pos": int(p)} for a, p in zip(ab, pos)]})
    return out


class ModelProbabilityTests(unittest.TestCase):
    def test_future_days_never_change_past_params(self):
        races = fixture()
        for platform in ("au", "hkjc"):
            past = MP.params_before([r for r in races if r["date"] < "2026-09-05"], "2026-09-05", platform)
            full = MP.params_before(races, "2026-09-05", platform)
            self.assertEqual(past, full)
            wf_short = MP.walk_forward(races[:110], platform)
            wf_full = MP.walk_forward(races, platform)
            for d, p in wf_short.items():
                if d < max(wf_short):
                    self.assertEqual(p, wf_full[d])

    def test_report_tail_preserves_every_fit_and_all_training_rows(self):
        from unittest.mock import patch
        races = fixture(days=19, races_per_day=2)
        # Realistic gaps and a dead heat. No result from the fitted day is used.
        del races[4:8]
        races[12]["rows"][1]["pos"] = 1
        for platform in ("au", "hkjc"):
            baseline = MP.walk_forward(races, platform, warmup=5)
            assert len(baseline) >= 7
            with patch.object(MP, "fit_params", wraps=MP.fit_params) as fit:
                tail = MP.walk_forward(races, platform, warmup=5, output_days=4)
                self.assertEqual(fit.call_count, 4)
            self.assertEqual(list(tail.items()), list(baseline.items())[-4:])
            self.assertEqual(MP.walk_forward(races, platform, warmup=5, output_days=45), baseline)
            self.assertEqual(MP.walk_forward(races, platform, warmup=45, output_days=4), {})
            for count in (0, -1, True, 1.5):
                with self.assertRaises(ValueError):
                    MP.walk_forward(races, platform, output_days=count)

    def test_target_day_itself_not_used(self):
        races = fixture()
        target = "2026-09-04"
        a = MP.params_before(races, target, "au")
        b = MP.params_before([r for r in races if r["date"] < target], target, "au")
        self.assertEqual(a, b)

    def _receipted(self, races, since, root):
        """收據式（K187）：since 起每場賽前快照有純引擎檔＋有效收據；`ability` 永遠純引擎。"""
        import datetime as dt
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import blend_fixture as BF
        out = []
        for r in races:
            rows = [{**x, "n": i, "ability": round(x["ability"], 4)} for i, x in enumerate(r["rows"], 1)]
            r = {**r, "published_at": f"{r['date']}T01:00:00+00:00", "rows": rows}
            if r["date"] >= since:
                snap = Path(root) / f"{r['date']}-R{r['race']}" / r["meeting"]
                snap.mkdir(parents=True)
                lg = BF.logic(r["race"], scores=tuple(x["ability"] for x in rows))
                now = dt.datetime.fromisoformat(f"{r['date']}T00:00:00+00:00")
                probs = {str(x["n"]): 0.02 + 0.9 * ((x["n"] * 7) % len(rows)) / len(rows) for x in rows}
                pred = BF.prediction(r["meeting"], {r["race"]: lg}, generated=now - dt.timedelta(minutes=5),
                                     start=now + dt.timedelta(hours=3), probs=probs)
                BF.write_race(snap, lg)
                BF.R.write_atomic(snap, BF.R.build(lg, pred, r["race"], now, meeting=r["meeting"]))
                r["snapshot_path"] = str(snap)
            out.append(r)
        return out

    def test_engine_and_blend_calibration_never_mix(self):
        import tempfile
        kw = dict(mid="m", epoch="2026-08-01T00:00:00+00:00")
        stamp = lambda p: {k: v for k, v in p.items() if k != "built_at"}  # noqa: E731
        with tempfile.TemporaryDirectory() as root:
            plain = self._receipted(fixture(days=50), "2099-01-01", root)
            mixed = self._receipted(fixture(days=50), "2026-08-30", root)
            self.assertEqual([r["rows"] for r in plain], [r["rows"] for r in mixed])     # 收據唔改純引擎分
            a, b = MP.build("au", plain, "2026-12-01", **kw), MP.build("au", mixed, "2026-12-01", **kw)
        self.assertNotIn("blend", a)                       # 冇收據：輸出同以前一樣
        blend = b.pop("blend")
        self.assertEqual(stamp(a), stamp(b))               # 純引擎嗰套完全唔受混合影響
        self.assertNotEqual(blend["model_id"], MP.model_id("au"))

    def test_blend_calibration_uses_only_receipt_days_and_waits_for_warmup(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            mixed = self._receipted(fixture(days=50), "2026-08-30", root)
            with patch.object(MP, "au_model_epoch", return_value="2026-08-01T00:00:00+00:00"):
                early = MP.build("au", [r for r in mixed if r["date"] < "2026-09-10"], "2026-09-10", mid="m", epoch="2026-08-01T00:00:00+00:00")
                full = MP.build("au", mixed, "2026-12-01", mid="m", epoch="2026-08-01T00:00:00+00:00")
            blended = MP._blend_races(mixed)
            self.assertEqual({r["date"] for r in blended}, {r["date"] for r in mixed if r["date"] >= "2026-08-30"})
            self.assertTrue(any(x["ability"] != y["ability"] for r, s in zip(blended, mixed[-len(blended):])
                                for x, y in zip(r["rows"], s["rows"])))
        self.assertEqual((early["blend"]["status"], early["blend"]["n_days"], early["status"]), ("insufficient", 11, "ok"))
        only = MP.params_before(blended, "2026-12-01", "au")
        self.assertEqual({k: full["blend"][k] for k in only}, only)

    def test_broken_receipt_race_is_left_out_of_blend_calibration(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            mixed = self._receipted(fixture(days=3, races_per_day=2), "2026-08-10", root)
            snap = Path(mixed[0]["snapshot_path"])
            path = snap / f"Race_{mixed[0]['race']}_Blend_Receipt.json"
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["horses"]["1"]["score"] += 5                                  # 冇重新封印
            path.write_text(json.dumps(doc), encoding="utf-8")
            got = MP._blend_races(mixed)
        self.assertEqual(len(got), len(mixed) - 1)
        self.assertNotIn((mixed[0]["date"], mixed[0]["race"]), {(r["date"], r["race"]) for r in got})

    def test_blend_id_and_frozen_formula(self):
        import blend_receipt
        self.assertEqual(MP.AU_BLEND_FROZEN.resolve(), blend_receipt.FROZEN_PATH.resolve())
        ab, w = [60.0, 63.5, 48.0], blend_receipt.frozen()["engine_weight"]
        z = np.exp(w * np.array(ab) / 10 - 40)
        np.testing.assert_allclose(MP.blend_win_probs(ab), z / z.sum())

    def test_warmup_insufficient(self):
        races = fixture(days=10)
        p = MP.params_before(races, "2099-01-01", "au")
        self.assertEqual(p["status"], "insufficient")
        self.assertIsNone(p["a"])

    def test_au_top3_bit_identical_to_ruler(self):
        races = L.eligible(fixture())
        cal = L.calibrations(races, "v2")
        days = sorted({r["date"] for r in races})
        refit_day = days[L.WARMUP_DAYS + L.REFIT_EVERY]       # 一個 ruler 會重 fit 嘅日子
        ours = MP.params_before(races, refit_day, "au")
        self.assertEqual((ours["a"], ours["alpha"], ours["gamma"]), cal[refit_day])
        for r in races[:20]:
            x1, y1 = MP.top3_xy(r, "au")
            x2, y2 = L._xy(r, version="v2")
            np.testing.assert_array_equal(x1, x2)
            np.testing.assert_array_equal(y1, y2)

    def test_au_calibration_needs_complete_top_three(self):
        """I376：AU 欠第二名（`[1,3,3]`）嘅場唔入校準樣本；合法平頭照收；HKJC 結果唔變。"""
        def race(pos, r):
            return {"date": "2026-09-01", "meeting": "m", "race": r,
                    "rows": [{"n": i, "ability": 60.0 + i, "pos": p} for i, p in enumerate(pos, 1)]}
        races = [race([1, 2, 3, 4, 5], 1), race([1, 3, 3, 4, 5], 2), race([1, 1, 3, 4, 5], 3),
                 race([1, 2, 2, 4, 5], 4), race([1, 2, 4, 5, 6], 5)]
        self.assertEqual([r["race"] for r in L.eligible(races)], [1, 2, 3, 4])   # 判決尺照舊收 [1,3,3]
        self.assertEqual([r["race"] for r in MP.eligible(races, "au")], [1, 3, 4])
        self.assertEqual([r["race"] for r in MP.eligible(races, "hkjc")], [1, 3, 4])

    def test_field_logit_rules(self):
        self.assertEqual(MP.field_logit(8, "au"), MP.field_logit(8, "hkjc"))
        self.assertAlmostEqual(MP.field_logit(3, "hkjc"), np.log(3.0))
        self.assertGreater(MP.field_logit(3, "au"), 20)       # AU 尺：max(N−3, 1e-9)

    def test_probability_sums(self):
        races = fixture()
        for platform in ("au", "hkjc"):
            p = MP.params_before(races, "2099-01-01", platform)
            self.assertEqual(p["status"], "ok")
            self.assertGreater(p["beta_win"], 0)
            sums3 = []
            for r in MP.eligible(races, platform):
                ab = [x["ability"] for x in r["rows"]]
                self.assertAlmostEqual(float(MP.win_probs(ab, p["beta_win"]).sum()), 1.0, places=12)
                s3 = float(MP.top3_probs(ab, p, platform).sum())
                self.assertLess(abs(s3 - 3), 0.8)
                sums3.append(s3)
            # 有截距嘅 logistic MLE：訓練集 Σp = Σy，所以平均每場 ≈ 3
            self.assertAlmostEqual(float(np.mean(sums3)), 3.0, places=4)

    def test_current_model_filter(self):
        races = [{"date": "2026-11-10", "model_ids": {"A"}, "published_at": "2026-11-10T10:00:00+11:00"},
                 {"date": "2026-11-10", "model_ids": {"A", "B"}, "published_at": "2026-11-01T10:00:00+11:00"}]
        self.assertEqual(len(MP.current_model_races(races, "hkjc", "A", None)), 1)
        self.assertEqual(len(MP.current_model_races(races, "au", "x", "2026-11-05T00:00:00+11:00")), 1)
        self.assertEqual(MP.current_model_races(races, "au", "x", None), [])

    def test_model_ids(self):
        self.assertTrue(MP.model_id("au").startswith("au_golden:"))
        self.assertTrue(MP.model_id("hkjc").startswith("HKJC_"))

    def test_build_flags_model_change(self):
        races = fixture()
        out = MP.build("hkjc", races, "2099-01-01", mid="NEW", epoch=None, previous={"model_id": "OLD"})
        self.assertEqual(out["status"], "insufficient")          # fixture 冇 model_ids = 唔係現行模型
        self.assertEqual(out["model_changed_from"], "OLD")
        self.assertEqual(out["reference_all_models"]["status"], "ok")

class SharedHistoryCacheTests(unittest.TestCase):
    """K303：同一個 run 補幾日，來源冇變嘅場次只讀一次；變咗、離線、未齊就照舊重讀。"""

    def setUp(self):
        import tempfile
        from unittest import mock
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.meetings, self.calls, self.src = [], [], {}
        for d in (20, 21, 22):
            m = self.root / f"2026-12-{d} Track"
            snap = m / "_prediction_snapshots" / "s1"
            snap.mkdir(parents=True)
            (snap / "manifest.json").write_text("{}")
            (snap / "Race_1_Auto_Scoring.csv").write_text("a")
            (m / "Race_Results_x.json").write_text("1")
            loser = m / "_prediction_snapshots" / "s0"      # 落選快照
            loser.mkdir()
            (loser / "Race_Snapshot_Scope.json").write_text("per_race")
            self.meetings.append(m)

        def fake(platform, m, core=None):
            self.calls.append(m.name)
            src = self.src.get(m.name, "snapshot")
            n = int((m / "Race_Results_x.json").read_text())
            snap = str(m / "_prediction_snapshots" / "s1")
            return ([{"date": m.name[:10], "rows": [{"n": i}], "snapshot_path": snap} for i in range(n)]
                    if src == "snapshot" else []), src

        from types import SimpleNamespace
        core = SimpleNamespace(SNAPSHOT_DIRS=("Prediction_Snapshots", "_prediction_snapshots"))
        for name, value in (("meeting_list", lambda *a: self.meetings), ("_core", lambda: core),
                            ("collect_meeting", fake)):
            p = mock.patch.object(MP, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_collect(self, cache, until="2026-12-23", platform="au", **kw):
        self.calls.clear()
        got = MP.collect(platform, self.root, until=until, cache=cache, **kw)
        return got, list(self.calls)

    def test_reads_once_and_matches_uncached(self):
        cache, seen = {}, []
        for until in ("2026-12-22", "2026-12-23", "2026-12-21"):
            want, _ = self.run_collect(None, until)
            got, calls = self.run_collect(cache, until)
            self.assertEqual(got, want)
            seen += calls
            for race in got[0]:
                race["rows"][0]["n"] = 99      # 呼叫者改咗唔可以污染下一日
        self.assertEqual(sorted(seen), [m.name for m in self.meetings])

    def test_changed_sources_are_read_again(self):
        m = self.meetings[0]
        snap = m / "_prediction_snapshots" / "s1"
        def new_snapshot():
            (snap.parent / "s2").mkdir()
            (snap.parent / "s2" / "manifest.json").write_text("{}")
        def lose_snapshot():
            (snap.parent / "s0" / "Race_Snapshot_Scope.json").unlink()
            (snap.parent / "s0").rmdir()
        for change in (lose_snapshot, lambda: (m / "Race_Results_x.json").write_text("2 "), new_snapshot):
            cache = {}
            self.run_collect(cache)
            change()
            got, calls = self.run_collect(cache)
            self.assertEqual(calls, [m.name])
            self.assertEqual(got, self.run_collect(None)[0])

    def test_empty_results_are_not_remembered(self):
        m = self.meetings[0]
        (m / "Race_Results_x.json").write_text("0")
        cache = {}
        self.run_collect(cache)
        self.assertEqual(self.run_collect(cache)[1], [m.name])

    def test_offline_or_corrupt_after_first_read_still_raises(self):
        m = self.meetings[0]
        for src, exc in (("offline", MP.SnapshotArchiveOffline), ("corrupt", MP.SnapshotCorrupt)):
            cache = {}
            self.src.clear()
            self.run_collect(cache)
            self.assertIn(str(m), cache)
            (m / f"_prediction_snapshots.{src}.json").write_text("x")      # 場次夾有嘢變
            self.src[m.name] = src
            with self.assertRaises(exc):
                self.run_collect(cache, fail_offline=True)

    def test_change_during_read_is_not_remembered(self):
        from unittest import mock
        m, inner, cache = self.meetings[0], MP.collect_meeting, {}

        def reading(platform, meeting, core=None):
            got = inner(platform, meeting, core)
            if meeting == m:                       # 讀完舊賽果、未記住之前先補齊
                (m / "Race_Results_x.json").write_text("2 ")
            return got

        with mock.patch.object(MP, "collect_meeting", reading):
            self.run_collect(cache)
        self.assertNotIn(str(m), cache)
        self.assertEqual(self.run_collect(cache)[0], self.run_collect(None)[0])

    def test_unreadable_marker_means_read_again(self):
        from unittest import mock
        import wongchoi_paths
        with mock.patch.object(wongchoi_paths, "prediction_snapshot_dir", side_effect=ValueError("symlink")):
            cache = {}
            self.run_collect(cache)
            self.assertEqual(cache, {})

    def test_hkjc_ignores_cache(self):
        cache = {}
        self.run_collect(cache, platform="hkjc")
        self.assertEqual(cache, {})
        self.assertEqual(len(self.run_collect(cache, platform="hkjc")[1]), 3)


if __name__ == "__main__":
    unittest.main()


def test_optional_top2_singular_fit_does_not_break_existing_calibration(monkeypatch):
    rows = fixture()
    for r in rows:
        r['model_ids'] = {'current'}
    target = '2026-11-01'
    control = MP.params_before(rows, target, 'hkjc')
    assert control['status'] == 'ok'
    def fail(*args):
        raise np.linalg.LinAlgError('singular top2 design')
    monkeypatch.setattr(MP, 'top2_params_before', fail)
    built = MP.build('hkjc', rows, target, mid='current', epoch=None)
    assert built['top2']['status'] == 'fit_failed'
    assert all(built[key] == value for key, value in control.items())
    monkeypatch.setattr(MP, 'top2_params_before', lambda *a: {'status': 'ok', 'a': float('nan')})
    assert MP.build('hkjc', rows, target, mid='current', epoch=None)['top2']['status'] == 'fit_failed'


def test_missing_hkjc_results_aborts_publishing(tmp_path, monkeypatch, capsys):
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    output = tmp_path / 'calibration.json'
    output.write_text('{"old": true}')
    monkeypatch.setattr(MP, 'meeting_list', lambda platform, root: [meeting])
    monkeypatch.setattr(MP, '_core', lambda: object())
    import hkjc_results_db
    monkeypatch.setattr(hkjc_results_db, 'find_meeting_results_file', lambda meeting: None)
    assert MP.main(['--platform', 'hkjc', '--data-root', str(tmp_path), '--target-date', '2026-12-21', '--output', str(output)]) == 1
    assert output.read_text() == '{"old": true}'
    assert meeting.name in capsys.readouterr().err


def test_hkjc_database_fallback_and_target_date_boundary(tmp_path, monkeypatch):
    import hkjc_results_db
    from types import SimpleNamespace
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    database = tmp_path / 'full_day_results.json'
    database.write_text('{}')
    calls = []
    monkeypatch.setattr(hkjc_results_db, 'find_meeting_results_file', lambda m: database)
    core = SimpleNamespace(select_prerace_snapshot=lambda *args: (calls.append(args) or (None, None, None)))
    for _ in range(2):
        assert MP.collect_meeting('hkjc', meeting, core) == ([], 'unverified_cutoff')
    assert len(calls) == 2
    monkeypatch.setattr(MP, '_core', lambda: core)
    monkeypatch.setattr(MP, 'meeting_list', lambda platform, root: [meeting])
    assert MP.collect('hkjc', tmp_path, until='2026-12-20', fail_offline=True) == ([], {})
    assert len(calls) == 2


def test_formal_refit_preserves_previous_when_past_results_missing(tmp_path, monkeypatch):
    import calibration_board as board
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    output = tmp_path / MP.OUTPUT_NAMES['hkjc']
    output.write_text('{"old": true}')
    monkeypatch.setattr(MP, 'meeting_list', lambda *args: [meeting])
    monkeypatch.setattr(MP, '_core', lambda: object())
    monkeypatch.setattr(MP, 'default_target', lambda platform: '2026-12-29')
    monkeypatch.setattr(MP, 'collect_meeting', lambda *args: ([], 'no_results'))
    monkeypatch.setattr(MP, 'model_id', lambda *args: 'current')
    monkeypatch.setattr(board, 'racing_domain', lambda *args: {})
    result = board.build_board(['hkjc'], refit=['hkjc'], roots={'hkjc': tmp_path})
    assert output.read_text() == '{"old": true}'
    assert 'missing' in str(result['domains']['hkjc']).lower()
    monkeypatch.setattr(MP, 'collect_meeting', lambda *args: ([], 'snapshot'))
    board.build_board(['hkjc'], refit=['hkjc'], roots={'hkjc': tmp_path})
    assert output.read_text() != '{"old": true}'


def test_forward_ignores_missing_today_and_future(tmp_path, monkeypatch):
    meetings = [tmp_path / f'{day}_HappyValley' for day in ('2026-12-29', '2026-12-30')]
    monkeypatch.setattr(MP, 'meeting_list', lambda *args: meetings)
    monkeypatch.setattr(MP, '_core', lambda: object())
    monkeypatch.setattr(MP, 'default_target', lambda platform: '2026-12-29')
    monkeypatch.setattr(MP, 'collect_meeting', lambda *args: ([], 'no_results'))
    assert MP.collect('hkjc', tmp_path, until='2026-12-30', fail_offline=True) == ([], {'no_results': 1})
    meetings.insert(0, tmp_path / '2026-12-26_ShaTin')
    assert MP.collect('hkjc', tmp_path, until='2026-12-30', fail_offline=True)[1]['missing_results'] == 1
