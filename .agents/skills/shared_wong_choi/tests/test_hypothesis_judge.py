"""L3 假設驗證：只用 born 之後、預先寫死嘅門檻、判一次就鎖、唔夠數保持盲。"""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from datetime import date, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import hypothesis_judge as J  # noqa: E402


def _rows(days, per_day, hit_rate, p=0.3, cohort="tag:A", start="2026-12-01", seed=0):
    rng = np.random.default_rng(seed)
    d0 = date.fromisoformat(start)
    return [{"date": (d0 + timedelta(days=i)).isoformat(), "y": int(rng.random() < hit_rate), "p": p, "cohorts": {cohort}}
            for i in range(days) for _ in range(per_day)]


H = {"id": "H1", "domain": "au", "born": "2026-11-30", "cohort": ["tag:A"], "direction": "model_under", "state": "watching"}


def test_extra_fields_do_not_change_judgement_with_synthetic_rows_fn():
    def rows_fn(*args):
        return _rows(40, 70, 0.45)
    before = rows_fn('au', '2026-11-30', '2027-01-15')
    after = [dict(row, event_id=f'event-{i}', p_mkt=.4) for i, row in enumerate(before)]
    assert J.judge(H, before) == J.judge(H, after)


def test_sports_existing_keys_and_market(monkeypatch):
    import post_review_sports as S
    row = {'date': '2026-12-01', 'key': 'game|player|pts|20.5|over',
           'hit3': 1, 'p_top3': .6, 'm_top3': .55, 'cohorts': ['tag:A']}
    monkeypatch.setattr(S, 'nba_rows', lambda *args: ([row], {}))
    monkeypatch.setattr(S, 'tennis_rows', lambda *args: [dict(row, key=42, m_top3=None)])
    nba = J.sports_rows('nba', '2026-11-30', '2026-12-01')[0]
    tennis = J.sports_rows('tennis', '2026-11-30', '2026-12-01')[0]
    assert nba['event_id'] == 'nba|2026-12-01|game|player|pts|20.5|over'
    assert nba['p_mkt'] == .55 and tennis['event_id'] == 'tennis|42' and 'p_mkt' not in tennis
    assert {k: nba[k] for k in ('date', 'y', 'p', 'cohorts')} == {
        'date': row['date'], 'y': row['hit3'], 'p': row['p_top3'], 'cohorts': set(row['cohorts'])}


def test_tennis_featured_uses_frozen_probabilities(monkeypatch):
    import post_review_sports as S
    row = {'date': '2026-12-01', 'key': 42, 'hit3': 0, 'p_top3': .6206, 'm_top3': .6373,
           'cohorts': ['family:讓分', 'featured:精選'], 'featured': True,
           'featured_prob': .626, 'featured_market': .5}
    monkeypatch.setattr(S, 'tennis_rows', lambda *args: [row])
    for _ in range(2):
        rows = J.sports_rows('tennis', '2026-11-30', '2026-12-01')
        ordinary, featured = rows
        assert ordinary['p'] == .6206 and ordinary['p_mkt'] == .6373 and ordinary['cohorts'] == {'family:讓分'}
        assert featured['p'] == .626 and featured['p_mkt'] == .5 and featured['cohorts'] == {'family:讓分', 'featured:精選', 'fav:市場熱門（≥50%）', 'gap:' + S._gap_band(.626 - .5)}
        assert ordinary['event_id'] == featured['event_id'] == 'tennis|42'
    row['featured_prob'] = None
    assert len(J.sports_rows('tennis', '2026-11-30', '2026-12-01')) == 1


def test_racing_rows_use_calibration_eligibility(monkeypatch):
    """I376 後續：同日一場頭三齊、一場 [1,3,3,...]；假設樣本只可以有校準合資格嗰場（以前 12 匹）。"""
    import model_probability as M
    import post_review as PR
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
    monkeypatch.setattr(M, "default_root", lambda p: None)
    monkeypatch.setattr(M, "collect", lambda *a, **kw: (races, {}))
    monkeypatch.setattr(M, "meeting_list", lambda *a: [SimpleNamespace(name=f"{day} T")])
    monkeypatch.setattr(PR, "_core", lambda: None)
    monkeypatch.setattr(PR, "meeting_detail", lambda plat, m, core: (
        {(r["race"], x["n"]): {"rank": x["n"], "cohorts": ["tag:A"]}
         for r in races if r["meeting"] == m.name for x in r["rows"]}, {}))
    rows = J.racing_rows("au", "2026-10-20", day)
    assert len(rows) == 6 and {r["event_id"].split("|")[2] for r in rows} == {"1"}


def test_racing_existing_top3_market_and_identity(monkeypatch):
    race = {'date': '2026-12-01', 'meeting': 'meeting', 'race': 2, 'published_at': 'yes'}
    model = SimpleNamespace(default_root=lambda p: None, collect=lambda *a, **kw: ([race], None),
                            walk_forward=lambda *a: {'2026-12-01': {}}, engine_races=lambda r: r,
                            eligible=lambda r, p: r,
                            meeting_list=lambda *a: [SimpleNamespace(name='meeting')])
    review = SimpleNamespace(_core=lambda: None,
                             meeting_detail=lambda *a: ({(2, 3): {'rank': 1, 'cohorts': ['tag:A']}}, None),
                             race_probs=lambda *a: [{'n': 3, 'hit3': 1, 'p_top3': .6, 'm_top3': .5}])
    monkeypatch.setitem(sys.modules, 'model_probability', model)
    monkeypatch.setitem(sys.modules, 'post_review', review)
    assert J.racing_rows('au', '2026-11-30', '2026-12-01') == [{
        'date': '2026-12-01', 'y': 1, 'p': .6, 'cohorts': {'tag:A'},
        'event_id': 'au|meeting|2|3', 'p_mkt': .5}]


def test_not_enough_stays_blind():
    out = J.judge(H, _rows(20, 20, 0.5))
    assert out["state"] == "watching" and "result" not in out and out["progress"]["days"] == 20


def test_supported_rejected_undecided():
    assert J.judge(H, _rows(40, 70, 0.45))["state"] == "supported"          # +15pp
    assert J.judge(H, _rows(40, 70, 0.30, seed=1))["state"] == "rejected"   # 0pp，n=2800 夠功效
    assert J.judge(H, _rows(40, 70, 0.33, seed=4))["state"] == "undecided"  # +3pp：CI 跨 3pp
    over = dict(H, direction="model_over")
    assert J.judge(over, _rows(40, 70, 0.15, seed=2))["state"] == "supported"  # −15pp，方向啱


def test_power_sample_size_blocks_early_judgement():
    out = J.judge(H, _rows(40, 20, 0.30))           # n=800 < 功效樣本量（p=0.3 → ~1,830）
    assert out["state"] == "watching" and out["progress"]["need_n"] > 1800


def test_cohort_must_match_all_atoms():
    h = dict(H, cohort=["tag:A", "days:休 ≥90 日"])
    assert J.judge(h, _rows(40, 20, 0.6))["progress"]["n"] == 0


def test_run_locks_and_only_uses_after_born(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    import review_ai
    monkeypatch.setattr(review_ai, "arm_covers", lambda *a: True)     # H2 有有效 arm 先算 covered
    hs = [H, dict(H, id="H2", state="covered", arm="a1"), dict(H, id="H3", born="2027-01-20")]
    led.write_text("".join(json.dumps(h, ensure_ascii=False) + "\n" for h in hs))
    seen = []

    def fake(domain, since, until):
        seen.append((domain, since, until))
        return [r for r in _rows(40, 70, 0.45) if since < r["date"] <= until]
    r = J.run("2027-01-15", rows_fn=fake)
    assert [h["id"] for h in r["judged"]] == ["H1"] and seen == [("au", "2026-11-30", "2027-01-15")]
    rows = {json.loads(x)["id"]: json.loads(x) for x in led.read_text().splitlines()}
    assert rows["H1"]["state"] == "supported" and rows["H1"]["judged_at"] == "2027-01-15"
    assert rows["H2"]["state"] == "covered" and "progress" not in rows["H3"]      # 未出世夠／唔係 watching 唔郁
    calls = []
    r2 = J.run("2027-01-25", rows_fn=lambda *a: calls.append(a) or [])
    assert r2["judged"] == [] and [c[1] for c in calls] == ["2027-01-20"]        # 只有 H3 會讀；H1 已鎖唔再判
    assert "支持" in J.telegram_text(r["judged"]) and "唔會自動改模型" in J.telegram_text(r["judged"])


def test_concurrent_edit_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    led.write_text(json.dumps(H, ensure_ascii=False) + "\n")
    import review_ai
    monkeypatch.setattr(review_ai, "arm_covers", lambda *a: True)

    def fake(domain, since, until):      # 計緊嗰陣有人將 H1 改咗 covered
        led.write_text(json.dumps(dict(H, state="covered", arm="a1"), ensure_ascii=False) + "\n")
        return [r for r in _rows(40, 70, 0.45) if since < r["date"] <= until]
    r = J.run("2027-01-15", rows_fn=fake)
    assert r["judged"] == [] and json.loads(led.read_text())["state"] == "covered"


def test_success_clears_previous_error(tmp_path, monkeypatch):
    path = tmp_path / 'hypotheses.jsonl'
    monkeypatch.setattr(J, 'ledger_path', lambda: path)
    path.write_text(json.dumps(dict(H, last_error='LedgerIsolationError: old')) + '\n')
    J.run('2026-12-02', rows_fn=lambda *args: [])
    row = json.loads(path.read_text())
    assert 'last_error' not in row and row['last_ok'] == '2026-12-02'
    def failed(*args):
        raise RuntimeError('new')
    J.run('2026-12-03', rows_fn=failed)
    row = json.loads(path.read_text())
    assert row['last_error'] == 'RuntimeError: new' and row['last_ok'] == '2026-12-02'
def test_pytest_default_never_touches_real_control_root(monkeypatch):
    monkeypatch.delenv("WONGCHOI_CONTROL_STATE_ROOT", raising=False)
    monkeypatch.delenv("WC_TEST_CONTROL_ROOT", raising=False)
    assert "WongChoiData" not in str(J.control_root())


def test_pytest_imported_without_test_flags_keeps_real_control_root(monkeypatch, tmp_path):
    assert "pytest" in sys.modules
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("WONGCHOI_CONTROL_STATE_ROOT", raising=False)
    monkeypatch.delenv("WC_TEST_CONTROL_ROOT", raising=False)
    assert J.control_root() == Path.home() / "WongChoiData" / "WongChoiControl"
    monkeypatch.setenv("WC_TEST_CONTROL_ROOT", str(tmp_path))
    assert J.control_root() == tmp_path
    led = tmp_path / "custom.jsonl"
    led.write_text(json.dumps(H, ensure_ascii=False) + "\n", encoding="utf-8")
    out = J.run("2026-12-02", rows_fn=lambda *a: [], ledger=led)
    assert out["watching"] == 1 and json.loads(led.read_text())["last_ok"] == "2026-12-02"


def test_successful_check_clears_stale_last_error(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    stale = dict(H, domain="nba", last_error="LedgerIsolationError: WONGCHOI_NBA_MARKET_LEDGER_ROOT must be set under tests")
    led.write_text(json.dumps(stale, ensure_ascii=False) + "\n")
    J.run("2027-01-05", rows_fn=lambda domain, since, until: _rows(10, 5, 0.5))
    saved = json.loads(led.read_text())
    assert "last_error" not in saved and saved["progress"]["days"] == 10 and saved["progress"]["n"] == 50


def test_legacy_covered_without_valid_arm_is_judged_as_watching(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    led.write_text(json.dumps(dict(H, state="covered", arm=None), ensure_ascii=False) + "\n")
    r = J.run("2027-01-15", rows_fn=lambda d, s_, u: [x for x in _rows(40, 70, 0.45) if s_ < x["date"] <= u])
    assert [h["id"] for h in r["judged"]] == ["H1"] and json.loads(led.read_text())["state"] == "supported"


def test_default_nba_read_entry_point_not_blocked_by_write_isolation(tmp_path, monkeypatch):
    """唔注入 rows_fn：真 NBA 讀取入口喺 pytest 下唔可以拋 LedgerIsolationError；寫入端仍然擋。"""
    nba_dir = HERE.parents[2] / "nba" / "nba_daily_auto"
    sys.path.insert(0, str(nba_dir))
    import nba_market_ledger as L
    monkeypatch.delenv(L.ENV_ROOT, raising=False)
    fake_home = tmp_path / "home"
    (fake_home / "WongChoiData" / "NBA_Market_Eval" / "ledger").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert J.rows_for("nba", "2026-11-30", "2026-12-05") == []
    import pytest
    with pytest.raises(L.LedgerIsolationError):
        L.ledger_root()                                     # 寫入端隔離保留
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "ctl"))
    led = tmp_path / "ctl" / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    led.write_text(json.dumps(dict(H, domain="nba"), ensure_ascii=False) + "\n")
    J.run("2026-12-05")                                      # 預設 rows_fn
    row = json.loads(led.read_text())
    assert "last_error" not in row and row["last_ok"] == "2026-12-05"


def test_changed_basis_during_compute_is_not_written(tmp_path, monkeypatch):
    """計算期間 retag 改咗 cohort／direction／born：舊條件嘅判決唔准寫入新條件，下次重算。"""
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    for change in ({"cohort": ["tag:B"]}, {"direction": "model_over"}, {"born": "2026-12-01"}):
        led.write_text(json.dumps(H, ensure_ascii=False) + "\n")

        def fake(domain, since, until, change=change):
            led.write_text(json.dumps(dict(H, **change), ensure_ascii=False) + "\n")   # 同一 state=watching
            return [r for r in _rows(40, 70, 0.45) if since < r["date"] <= until]
        r = J.run("2027-01-15", rows_fn=fake)
        row = json.loads(led.read_text())
        assert r["judged"] == [] and row["state"] == "watching" and "judged_at" not in row
        assert all(row[k] == v for k, v in change.items())


def test_hkjc_sealed_collection_fails_on_offline_meeting(monkeypatch):
    import pytest
    import model_probability as M
    from wongchoi_paths import SnapshotArchiveOffline
    monkeypatch.setattr(M, '_core', lambda: object())
    monkeypatch.setattr(M, 'default_root', lambda _: None)
    monkeypatch.setattr(M, 'meeting_list', lambda *a: [SimpleNamespace(name='2026-12-01_Test')])
    monkeypatch.setattr(M, 'collect_meeting', lambda *a: ([], 'offline'))
    with pytest.raises(SnapshotArchiveOffline):
        J.racing_rows('hkjc', '2026-11-01', '2026-12-02', sealed_hkjc_atoms=True)


def test_default_judge_uses_hong_kong_date_for_hkjc(tmp_path, monkeypatch):
    monkeypatch.setattr(J, 'hk_today', lambda: date(2026, 12, 9))
    monkeypatch.setattr(J, 'Date', type('SydneyDate', (date,), {'today': classmethod(lambda cls: date(2026, 12, 10))}))
    ledger = tmp_path / 'hypotheses.jsonl'
    ledger.write_text(json.dumps(dict(H, domain='hkjc', born='2026-12-01')) + '\n')
    seen = []
    J.run(rows_fn=lambda domain, since, until: seen.append(until) or [], ledger=ledger)
    assert seen == ['2026-12-09']


def test_au_offline_collection_leaves_judgment_unlocked(tmp_path, monkeypatch):
    import model_probability as M
    from wongchoi_paths import SnapshotArchiveOffline
    monkeypatch.setattr(M, 'default_root', lambda _: None)
    def collect(*args, **kwargs):
        assert kwargs['fail_offline'] is True
        raise SnapshotArchiveOffline('offline')
    monkeypatch.setattr(M, 'collect', collect)
    ledger = tmp_path / 'hypotheses.jsonl'
    ledger.write_text(json.dumps({'id': 'H', 'domain': 'au', 'state': 'watching',
                                  'born': '2026-01-01', 'cohort': [], 'direction': 'model_over'}) + '\n')
    result = J.run(today='2026-12-01', ledger=ledger)
    row = json.loads(ledger.read_text())
    assert not result['judged'] and row['state'] == 'watching'
    assert 'offline' in row['last_error'].lower() and 'judged_at' not in row


def test_supported_judgment_seals_snapshot_and_writes_draft_not_telegram(tmp_path, monkeypatch):
    import hashlib
    import learning_decisions
    import racing_telegram as T
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    hyp = dict(H, id="H-snap-1", title="測試封印快照", born="2026-09-30")
    led.write_text(json.dumps(hyp, ensure_ascii=False) + "\n", encoding="utf-8")
    sent_calls = []
    monkeypatch.setattr(T, "send_message", lambda msg, **kw: sent_calls.append((msg, kw)) or {"ok": True})
    rows = [r for r in _rows(40, 70, 0.45, start="2026-10-01") if "2026-09-30" < r["date"] <= "2026-11-15"]
    out = J.run("2026-11-15", telegram=True, rows_fn=lambda *a: rows)
    assert [h["id"] for h in out["judged"]] == ["H-snap-1"]
    saved = json.loads(led.read_text(encoding="utf-8"))
    snap = saved["evidence_snapshot"]
    snap_raw = (tmp_path / snap["path"]).read_bytes()
    assert hashlib.sha256(snap_raw).hexdigest() == snap["sha256"]
    pending = learning_decisions.dashboard_summary(tmp_path)["pending"]
    assert [c["id"] for c in pending] == ["H-snap-1"]
    assert len(sent_calls) == 1 and "study_digest" not in sent_calls[0][1]
    drafts = [json.loads(line) for line in (tmp_path / "learning" / "study_notification_drafts.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(drafts) == 1 and drafts[0]["id"] == "H-snap-1" and drafts[0]["status"] == "draft_not_sent"


def test_legacy_cohort_names_do_not_match_new_sealed_labels():
    rows = _rows(1, 1, 1, cohort='venue:同場未上過名')
    legacy = dict(H, cohort=['tag:同場未上過名'])
    assert J.judge(legacy, rows)['progress']['n'] == 0
    assert J.judge(dict(H, cohort=['venue:同場未上過名']), rows)['progress']['n'] == 1
    assert J.judge(dict(H, cohort=['純文字假設']), rows)['progress']['n'] == 0
def test_supported_ci_keeps_precision_at_decision_boundary(monkeypatch):
    monkeypatch.setattr(J.np, 'quantile', lambda *a, **k: np.array([.03004, .04]))
    result = J.judge(H, _rows(30, 120, .4))
    assert result['state'] == 'supported'
    assert result['result']['ci_pp'][0] > result['result']['effect_pp']


import pytest  # noqa: E402


@pytest.mark.parametrize("reply", [
    {"ok": False, "status": "request_failed", "sent_parts": 0},
    {"ok": False, "status": "not_configured", "sent_parts": 0},
    {"ok": True, "status": "disabled", "sent_parts": 0},
    None,
])
def test_unsent_judgement_telegram_is_reported_not_swallowed(tmp_path, monkeypatch, capsys, reply):
    """Regression（審計 htele #2）：judged_at 已寫、唔會補發，未送出一定要講出嚟。"""
    import racing_telegram as T
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    led.write_text(json.dumps(dict(H, id="H-unsent", title="未送出", born="2026-09-30"), ensure_ascii=False) + "\n",
                   encoding="utf-8")
    monkeypatch.setattr(T, "send_message", lambda msg, **kw: reply)
    rows = [r for r in _rows(40, 70, 0.45, start="2026-10-01") if "2026-09-30" < r["date"] <= "2026-11-15"]
    out = J.run("2026-11-15", telegram=True, rows_fn=lambda *a: rows)
    assert [h["id"] for h in out["judged"]] == ["H-unsent"]
    assert out["telegram_status"] not in (None, "sent")
    err = capsys.readouterr().err
    assert "Telegram 未送出" in err and "H-unsent" in err


def test_sent_judgement_telegram_reports_sent(tmp_path, monkeypatch, capsys):
    import racing_telegram as T
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    led = tmp_path / "learning" / "hypotheses.jsonl"
    led.parent.mkdir(parents=True)
    led.write_text(json.dumps(dict(H, id="H-sent", born="2026-09-30"), ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setattr(T, "send_message", lambda msg, **kw: {"ok": True, "status": "sent", "sent_parts": 1,
                                                              "total_parts": 1, "sent_targets": 1})
    rows = [r for r in _rows(40, 70, 0.45, start="2026-10-01") if "2026-09-30" < r["date"] <= "2026-11-15"]
    out = J.run("2026-11-15", telegram=True, rows_fn=lambda *a: rows)
    assert out["telegram_status"] == "sent"
    assert "Telegram 未送出" not in capsys.readouterr().err


def test_tennis_featured_combined_conditions_use_frozen_evidence(monkeypatch):
    import post_review_sports as S
    row = {'date': '2026-12-01', 'key': 42, 'hit3': 1, 'p_top3': .8, 'm_top3': .7,
           'cohorts': ['family:首盤勝出', 'tier:ITF', 'fav:市場熱門（≥50%）', 'gap:舊', 'dq:資料質素 ≥70', 'featured:精選'],
           'featured': True, 'featured_prob': .4, 'featured_market': .3, 'featured_dq': 40}
    monkeypatch.setattr(S, 'tennis_rows', lambda *args: [row])
    rows = J.sports_rows('tennis', '2026-11-30', '2026-12-01')
    h = dict(H, domain='tennis', cohort=['featured:精選', 'family:首盤勝出', 'tier:ITF', 'fav:市場冷門（<50%）', 'dq:資料質素 <50'])
    assert J.judge(h, rows)['progress']['n'] == 1
    assert J.judge(dict(h, cohort=['family:首盤勝出']), rows)['progress']['n'] == 1
    assert J.judge(dict(h, cohort=['featured:精選', 'fav:市場熱門（≥50%）']), rows)['progress']['n'] == 0
    row['featured_market'] = row['featured_dq'] = None
    rows = J.sports_rows('tennis', '2026-11-30', '2026-12-01')
    assert J.judge(h, rows)['progress']['n'] == 0
