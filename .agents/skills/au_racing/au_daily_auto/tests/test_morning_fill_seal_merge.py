"""Morning evidence includes only races analysed or successfully refreshed."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys

import pytest

AU_AUTO = Path(__file__).resolve().parent.parent
if str(AU_AUTO) not in sys.path:
    sys.path.insert(0, str(AU_AUTO))
import au_daily_schedule as S


@pytest.mark.parametrize("added,first,second,expected", [
    ([1, 2, 3], [], [2], [1, 2, 3]),
    ([], [2], [], [2]),
    ([], [2], [3], [2, 3]),
    ([], [2], None, [2]),
    ([], [], [], [1, 2, 3]),
    ([1, 2, 3], [2], [2], [1, 2, 3]),
])
def test_fill_evidence_tracks_actual_changes(tmp_path, monkeypatch, added, first, second, expected):
    folder = tmp_path / "2026-12-26 Randwick Race 1-3"
    folder.mkdir()
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    runlog = S.RunLog("morning", date(2026, 12, 26), tmp_path / "run.json", notify=False)

    def refresh(log, *_a, **_k):
        if first:
            log.data.setdefault("per_race_refreshed", {})[folder.name] = first[:]
        return [folder]

    def analyse(log, *_a, **_k):
        if added:
            log.data["races_added"].append({"meeting": folder.name, "races": added})
        return [folder]

    def fill_refresh(log, *_a):
        if second is None:
            raise S.TemporaryFailure("failed race")
        if second:
            # Simulate the successful refresh recording its updated races.
            per_race = log.data.setdefault("per_race_refreshed", {})
            per_race[folder.name] = sorted(set(per_race.get(folder.name, [])) | set(second))
        return bool(second)

    sealed = []
    for name in ("step_au_tabicl_paper_health", "step_race_start_times", "step_exotic_shadow",
                 "_check_refresh_cutoffs", "step_mirror_reports", "push_run_summary", "push_betting"):
        monkeypatch.setattr(S, name, mock.Mock(return_value=True))
    monkeypatch.setattr(S, "step_refresh_active", refresh)
    monkeypatch.setattr(S, "step_analyse_next_day", analyse)
    monkeypatch.setattr(S, "missing_race_day_odds", lambda *_: [2])
    monkeypatch.setattr(S, "odds_not_open_for_meeting", lambda *_: False)
    monkeypatch.setattr(S, "api_next_events", lambda *_: {})
    monkeypatch.setattr(S, "events_by_day", lambda *_: {"2026-12-26": [1]})
    monkeypatch.setattr(S, "refresh_one_meeting", fill_refresh)
    monkeypatch.setattr(S, "race_numbers", lambda _f: [1, 2, 3])
    monkeypatch.setattr(S, "_race_is_future", lambda _f, r: r != 3 or 3 in expected)
    monkeypatch.setattr(S, "step_prediction_evidence", lambda log, meetings, **_k: sealed.append(
        (list(meetings), dict(log.data["per_race_refreshed"]))) or True)
    monkeypatch.setattr(S, "step_dashboard", mock.Mock(return_value=True))
    monkeypatch.setattr(S, "_card_delivery", mock.Mock(return_value=(False, True)))
    monkeypatch.setattr(S, "finish_run", mock.Mock(return_value=S.EXIT_OK))
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=True, max_meetings=None, rounds=1, round_gap=0)
    S.run_morning(runlog, args, date(2026, 12, 26))
    assert sealed[0][1].get(folder.name, []) == expected
    assert (folder in sealed[0][0]) == bool(expected)


@pytest.mark.parametrize("has_seal,expected,first_card", [
    (False, [1, 2, 3], True),    # 通宵做完未封：補賠率重評 R2 唔可以蓋過成場，要封全場（I272）
    (True, [2], False),          # 已經封過全場：照舊只封重評咗嗰場
])
def test_fill_odds_rescore_keeps_unsealed_meeting_whole(tmp_path, monkeypatch, has_seal, expected, first_card):
    folder = tmp_path / "2026-12-26 Randwick Race 1-3"
    folder.mkdir()
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    runlog = S.RunLog("morning", date(2026, 12, 26), tmp_path / "run.json", notify=False)

    def analyse(log, *_a, **_k):
        log.meeting(folder.name, "skipped_already_analysed", races=3)
        log._first_card_expected = {folder: {1, 2, 3}}
        return [folder]

    def fill_refresh(log, *_a):
        log.data.setdefault("per_race_refreshed", {})[folder.name] = [2]
        return True

    sealed = []
    for name in ("step_au_tabicl_paper_health", "step_race_start_times", "step_exotic_shadow",
                 "_check_refresh_cutoffs", "step_mirror_reports", "push_run_summary", "push_betting"):
        monkeypatch.setattr(S, name, mock.Mock(return_value=True))
    monkeypatch.setattr(S, "step_refresh_active", lambda *_a, **_k: [])
    monkeypatch.setattr(S, "step_analyse_next_day", analyse)
    monkeypatch.setattr(S, "missing_race_day_odds", lambda *_: [2])
    monkeypatch.setattr(S, "odds_not_open_for_meeting", lambda *_: False)
    monkeypatch.setattr(S, "api_next_events", lambda *_: {})
    monkeypatch.setattr(S, "events_by_day", lambda *_: {"2026-12-26": [1]})
    monkeypatch.setattr(S, "refresh_one_meeting", fill_refresh)
    monkeypatch.setattr(S, "race_numbers", lambda _f: [1, 2, 3])
    monkeypatch.setattr(S, "_race_is_future", lambda *_: True)
    monkeypatch.setattr(S, "_has_meeting_seal", lambda _f: has_seal)
    monkeypatch.setattr(S, "step_prediction_evidence", lambda log, meetings, **_k: sealed.append(
        (list(meetings), dict(log.data["per_race_refreshed"]), set(log._first_cards))) or True)
    monkeypatch.setattr(S, "step_dashboard", mock.Mock(return_value=True))
    monkeypatch.setattr(S, "_card_delivery", mock.Mock(return_value=(False, True)))
    monkeypatch.setattr(S, "finish_run", mock.Mock(return_value=S.EXIT_OK))
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=True, max_meetings=None, rounds=1, round_gap=0)
    S.run_morning(runlog, args, date(2026, 12, 26))
    meetings, per_race, first_cards = sealed[0]
    assert folder in meetings
    assert per_race[folder.name] == expected
    assert (folder in first_cards) is first_card
