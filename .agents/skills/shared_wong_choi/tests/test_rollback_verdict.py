import json
from pathlib import Path

import pytest

import rollback_verdict as rule


KEY = "featured_v3_points"
ROW = dict(key=KEY, experiment="EXP-20261223-14", metric="v3_minus_v2_roi", harm="below",
           version=rule.MODEL_COMMIT, commit=rule.MODEL_COMMIT, estimate=-.1, ci95=[-.2, -.01],
           corpus="synthetic dev", date_range=["2026-12-01", "2026-12-23"])


@pytest.mark.parametrize("ci,point,state", [
    ((-.2, -.01), -.1, rule.ROLLBACK), ((.01, .2), .1, rule.PASS),
    ((-.2, .1), -.1, rule.UNDECIDED), ((-.1, 0), -.1, rule.UNDECIDED),
    ((0, .1), .1, rule.UNDECIDED), ((.2, -.2), 0, rule.UNDECIDED),
    ((float("nan"), -.1), -.1, rule.UNDECIDED), ((False, 1), 0, rule.UNDECIDED),
    ((-.2, -.1), .1, rule.UNDECIDED), (None, None, rule.UNDECIDED),
])
def test_two_intervals(ci, point, state):
    assert rule.nba_judgment(KEY, point, ci, [ROW])["state"] == state


@pytest.mark.parametrize("change", [
    {"version": "other"}, {"commit": "f" * 40}, {"experiment": "other"}, {"key": "other"},
    {"metric": "roi"}, {"harm": "above"}, {"date_range": ["2026-12-01", "2026-12-24"]},
    {"date_range": ["bad"]}, {"date_range": ["2026-12-23", "2026-12-22"]},
    {"ci95": [.2, -.2]}, {"corpus": "  "}, {"estimate": None},
])
def test_history_must_match_frozen_comparison(change):
    got = rule.nba_judgment(KEY, -.1, [-.2, -.01], [{**ROW, **change}])
    assert got["state"] == rule.UNDECIDED and "未有歷史重跑" in got["note"]


@pytest.mark.parametrize("rows", [[], [ROW, ROW], [dict(ROW, estimate=.2, ci95=[.1, .3])],
                                  [dict(ROW, ci95=[-.1, .1])], [dict(ROW, estimate=.2)]])
def test_missing_ambiguous_and_opposing_history(rows):
    assert rule.nba_judgment(KEY, -.1, [-.2, -.01], rows)["state"] == rule.UNDECIDED


def test_unreadable_registry_and_valid_round_trip(monkeypatch, tmp_path):
    path = tmp_path / "history.json"
    monkeypatch.setattr(rule, "REGISTRY", path)
    for raw in (None, b'\xff', b'{', b'[]', b'{"schema":"rollback-history/v1","tests":null}'):
        if raw is not None:
            path.write_bytes(raw)
        assert rule.load_history(KEY) == []
    path.write_text(json.dumps({"schema": "rollback-history/v1", "tests": {KEY: [ROW]}}))
    assert rule.nba_judgment(KEY, -.1, [-.2, -.01], rule.load_history(KEY))["history"] == ROW


def test_margin_and_v2_registered_lower_guard():
    def check(key, point, ci):
        exp, metric, _, _ = rule.NBA_RULES[key]
        history = [dict(ROW, key=key, experiment=exp, metric=metric, date_range=["2026-01-01", "2026-01-02"])]
        return rule.nba_judgment(key, point, ci, history)["state"]

    assert check("featured_backfill", -.06, [-.08, -.05 - 1e-16]) == rule.UNDECIDED
    assert check("featured_v2_rollback", -.04, [-.06, -.02]) == rule.ROLLBACK
    assert check("featured_v2_rollback", -.03, [-.05, -.02]) == rule.UNDECIDED
    assert check("featured_v2_rollback", -.04, [-.06, 0]) == rule.UNDECIDED


def test_backfill_accepts_confirmed_loss_and_original_gain():
    key = "featured_backfill"
    exp, metric, _, _ = rule.NBA_RULES[key]
    record = dict(ROW, key=key, experiment=exp, metric=metric, estimate=-.09, ci95=[-.12, -.06],
                  date_range=["2026-12-01", "2026-12-22"])
    assert rule.nba_judgment(key, -.10, [-.14, -.08], [record])["state"] == rule.ROLLBACK
    assert rule.nba_judgment(key, .1, [.01, .2], [])["state"] == rule.PASS


@pytest.mark.parametrize("folder,module", [
    ("au_racing/au_daily_auto", "au_tabicl_paper"), ("au_racing/au_daily_auto", "au_model_blend_forward"),
    ("au_racing/au_wong_choi_auto/scripts", "au_lpos_live_forward"),
    ("au_racing/au_wong_choi_auto/scripts", "au_residual_shadow")])
def test_modules_keep_the_queue_colab_job(folder, module):
    """加共用資料夾之後，`import colab_job` 仍然要係 .agents/scripts 嗰個。"""
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[4]
    code = ("import sys; sys.path[:0] = sys.argv[1:3]; __import__(sys.argv[3]); import colab_job; "
            "print(colab_job.__file__)")
    out = subprocess.run([sys.executable, "-c", code, str(root / ".agents/skills" / folder), str(root / ".agents/scripts"), module],
                         cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    assert Path(out).resolve() == (root / ".agents/scripts/colab_job.py").resolve()


def test_shared_and_scripts_have_no_same_name_modules():
    """兩個資料夾都會上 sys.path，同名 .py 一變搜尋次序就叫錯（舊時 colab_job.py 撞名）。"""
    root = Path(__file__).resolve().parents[4]
    scripts = {p.name for p in (root / ".agents/scripts").glob("*.py")}
    shared = {p.name for p in (root / ".agents/skills/shared_wong_choi").glob("*.py")}
    assert scripts & shared == set()
