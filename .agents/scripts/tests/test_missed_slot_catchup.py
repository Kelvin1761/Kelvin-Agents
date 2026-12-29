"""missed_slot_catchup：fake launchctl／網絡／Telegram，唔會真係 kickstart 或者發訊息。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import missed_slot_catchup as mc  # noqa: E402

SYD = mc.SYDNEY


class FakeSystem(mc.System):
    def __init__(self, *, online=True, pids=None, notify_ok=True, paused=(), not_installed=(), loaded="loaded",
                 late=timedelta(0)):
        self._online, self.pids, self.notify_ok = online, dict(pids or {}), notify_ok
        self._paused, self.not_installed, self.loaded = set(paused), set(not_installed), loaded
        self.kicks, self.sent = [], []
        self.clock, self.late = None, late        # late：模擬核對期間時鐘行咗幾耐

    def online(self):
        return self._online

    def now(self):
        return self.clock + self.late

    def installed(self, label):
        return label not in self.not_installed

    def paused(self):
        return frozenset(mc.PREFIX + label for label in self._paused)

    def launchctl(self, label):
        return self.loaded, self.pids.get(label)

    def kickstart(self, label):
        self.kicks.append(label)
        return 0, ""

    def notify(self, key, text, state_dir):
        self.sent.append(text)
        return "sent" if self.notify_ok else "unsent"


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, day, h, m, tzinfo=SYD)


def only(*labels):
    return tuple(s for s in mc.SLOTS if s.label in labels)


@pytest.fixture
def env(tmp_path):
    class Env:
        control = tmp_path / "control"
        aud = tmp_path / "aud"
        state = tmp_path / "control/missed_slot_catchup/state.json"

        def ctx(self, now):
            return mc.Ctx(control=self.control, aud=self.aud, now=now)

        def run(self, now, system, slots, **kw):
            system.clock = now
            return mc.tick(self.ctx(now), system, self.state, slots=slots, **kw)

        def manifest(self, domain, target, mode, slot, state, attempt=1):
            p = self.control / "runs" / domain / target / mode / quote(slot, safe="") / f"attempt-{attempt}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"domain": domain, "target_date": target, "mode": mode,
                                     "scheduled_slot": slot, "state": state}), encoding="utf-8")

        def install(self, now):
            """模擬早就裝咗：installed_at 喺測試時間之前。"""
            self.state.parent.mkdir(parents=True, exist_ok=True)
            self.state.write_text(json.dumps({"version": 1, "installed_at": now.isoformat(),
                                              "instances": {}, "pending": []}), encoding="utf-8")

        def load(self):
            return json.loads(self.state.read_text(encoding="utf-8"))
    e = Env()
    e.install(at(20, "00:00"))
    return e


MORNING = only("au-wong-choi.morning")


def test_short_outage_missing_slot_is_kicked_then_reported_once(env):
    sys_ = FakeSystem()
    rep = env.run(at(27, "10:45"), sys_, MORNING)
    assert sys_.kicks == ["au-wong-choi.morning"] and not sys_.sent  # 補緊：等埋先發
    env.manifest("au", "2026-12-27", "morning", "10:00", "succeeded")
    rep = env.run(at(27, "11:15"), sys_, MORNING)
    assert sys_.kicks == ["au-wong-choi.morning"] and rep["notified"]
    assert len(sys_.sent) == 1 and "✅ 補跑成功" in sys_.sent[0] and "AU 早更" in sys_.sent[0]
    assert "未能自動核對" in sys_.sent[0]
    env.run(at(27, "11:25"), sys_, MORNING)
    assert len(sys_.sent) == 1


def test_not_due_until_twenty_minutes_after_schedule(env):
    sys_ = FakeSystem()
    env.run(at(27, "10:19"), sys_, MORNING)
    assert sys_.kicks == []


def test_long_outage_past_deadline_reports_missed_without_kick(env):
    off = FakeSystem(online=False)
    rep = env.run(at(27, "10:45"), off, MORNING)
    assert off.kicks == [] and off.sent == [] and rep["rows"][-1]["status"] == "等網重新核對"
    on = FakeSystem()
    env.run(at(27, "12:00"), on, MORNING)
    assert on.kicks == []                                   # 時限過咗唔准遲補
    assert len(on.sent) == 1 and "❌ 錯過咗" in on.sent[0] and "要人手：有" in on.sent[0]


def test_cross_midnight_au_evening_not_kicked_but_settle_is(env):
    sys_ = FakeSystem()
    rep = env.run(at(28, "09:01"), sys_, only("au-wong-choi.evening"))
    assert sys_.kicks == []                                 # 過咗午夜會變成 28 日班次
    assert "AU 晚更 22:30" in sys_.sent[0] and "❌" in sys_.sent[0]
    sys2 = FakeSystem()
    env.run(at(28, "01:00"), sys2, only("au-wong-choi.betfair-settle"))
    assert sys2.kicks == ["au-wong-choi.betfair-settle"]


def test_settle_evidence_must_be_after_this_slot(env):
    status = env.aud / "work/au-betfair-log-status.json"
    status.parent.mkdir(parents=True)
    status.write_text(json.dumps({"generated_at": "2026-12-26T13:00:00+00:00"}))  # 27 日 00:00 悉尼 = 上一班
    sys_ = FakeSystem()
    env.run(at(28, "01:00"), sys_, only("au-wong-choi.betfair-settle"))
    assert sys_.kicks == ["au-wong-choi.betfair-settle"]
    status.write_text(json.dumps({"generated_at": "2026-12-27T13:30:00+00:00"}))  # 28 日 00:30 悉尼
    env.run(at(28, "09:01"), sys_, only("au-wong-choi.betfair-settle"))
    assert sys_.kicks == ["au-wong-choi.betfair-settle"] and "✅" in sys_.sent[0]


def test_outage_again_keeps_count_and_caps_two_kicks(env):
    sys_ = FakeSystem()
    env.run(at(27, "10:30"), sys_, MORNING)
    env.run(at(27, "10:50"), FakeSystem(online=False), MORNING)         # 又斷：唔郁
    assert len(env.load()["instances"]["au-wong-choi.morning@2026-12-27"]["kicks"]) == 1
    env.run(at(27, "11:00"), sys_, MORNING)
    env.run(at(27, "11:20"), sys_, MORNING)
    assert sys_.kicks == ["au-wong-choi.morning"] * 2 and not sys_.sent
    env.run(at(27, "11:40"), sys_, MORNING)
    assert "⚠️ 補咗仍未成功" in sys_.sent[0] and "啟動 2 次" in sys_.sent[0]


def test_running_job_is_not_kicked(env):
    sys_ = FakeSystem(pids={"au-wong-choi.morning": 4321})
    env.run(at(27, "10:45"), sys_, MORNING)
    env.manifest("au", "2026-12-27", "morning", "10:00", "running")
    later = FakeSystem()
    env.run(at(27, "11:15"), later, MORNING)
    assert sys_.kicks == [] and later.kicks == []


def test_existing_attempt_is_left_to_own_recovery(env):
    env.manifest("au", "2026-12-27", "evening", "22:30", "failed")      # 被殺／失敗：AU 自己恢復
    sys_ = FakeSystem()
    env.run(at(27, "23:00"), sys_, only("au-wong-choi.evening"))
    env.run(at(28, "09:01"), sys_, only("au-wong-choi.evening"))
    assert sys_.kicks == [] and sys_.sent == []


def test_deadline_passed_nba_warmup_and_production_only_notify(env):
    sys_ = FakeSystem()
    env.run(at(27, "20:45"), sys_, only("nba-wong-choi.warmup", "nba-wong-choi.production"))
    assert sys_.kicks == []
    env.run(at(27, "22:10"), sys_, only("nba-wong-choi.warmup", "nba-wong-choi.production"))
    assert sys_.kicks == []
    env.run(at(28, "09:01"), sys_, only("nba-wong-choi.warmup", "nba-wong-choi.production"))
    text = "\n".join(sys_.sent)
    assert "NBA warmup" in text and "NBA 出單" in text and "唔補" in text


def test_nba_warmup_uses_next_day_target(env):
    env.manifest("nba", "2026-12-28", "pregame", "19:00", "succeeded")
    sys_ = FakeSystem()
    env.run(at(27, "19:30"), sys_, only("nba-wong-choi.warmup"))
    assert sys_.kicks == []


def test_one_kick_per_tick_in_priority_order(env):
    slots = only("au-wong-choi.evening-analyse", "nba-wong-choi.warmup", "tennis-wong-choi.daily")
    sys_ = FakeSystem()
    for n, clock in enumerate(("19:30", "20:00", "20:30")):
        env.run(at(27, clock), sys_, slots)
        sys_.pids[sys_.kicks[-1]] = 100 + n               # 踢咗就跑緊
    assert sys_.kicks == ["au-wong-choi.evening-analyse", "tennis-wong-choi.daily", "nba-wong-choi.warmup"]


def test_notification_failure_retries_next_tick(env):
    bad = FakeSystem(notify_ok=False)
    rep = env.run(at(27, "12:00"), bad, MORNING)
    assert len(bad.sent) == 1 and rep["pending"]
    good = FakeSystem()
    env.run(at(27, "12:30"), good, MORNING)
    assert len(good.sent) == 1 and env.load()["pending"] == []
    env.run(at(27, "13:00"), good, MORNING)
    assert len(good.sent) == 1


def test_corrupt_state_no_kick_then_recovers(env):
    env.state.write_text("{not json", encoding="utf-8")
    sys_ = FakeSystem()
    rep = env.run(at(27, "10:45"), sys_, MORNING)
    assert sys_.kicks == [] and any("狀態檔壞咗" in n for n in rep["notes"])
    assert list(env.state.parent.glob("state.json.corrupt-*"))
    env.run(at(27, "11:15"), sys_, MORNING)
    assert sys_.kicks == ["au-wong-choi.morning"]


def test_dry_run_prints_without_kick_state_or_notify(env):
    before = env.state.read_text()
    sys_ = FakeSystem()
    rep = env.run(at(27, "12:00"), sys_, mc.SLOTS, dry_run=True)
    assert sys_.kicks == [] and sys_.sent == [] and env.state.read_text() == before
    assert {r["key"].split("@")[0] for r in rep["rows"]} == {s.label for s in mc.SLOTS}


def test_paused_or_unloaded_label_not_kicked(env):
    paused = FakeSystem(paused={"au-wong-choi.morning"})
    env.run(at(27, "10:45"), paused, MORNING)
    sys_ = FakeSystem(loaded="missing")
    env.run(at(27, "11:15"), sys_, MORNING)
    assert paused.kicks == [] and sys_.kicks == []


def test_missed_before_install_not_reported(env):
    env.install(at(27, "12:00"))
    sys_ = FakeSystem()
    env.run(at(27, "12:30"), sys_, MORNING)
    assert sys_.sent == []


def test_mobile_sectionals_network_error_retried_http_refusal_not(env):
    status = env.aud / "work/au-mobile-sectionals-fetch.json"
    status.parent.mkdir(parents=True)
    slots = only("au-wong-choi.mobile-sectionals")
    status.write_text(json.dumps({"started_at": "2026-12-27T04:30:05", "state": "stopped",
                                  "stop_reason": "AllRacing 2026-12-26: HTTP 403"}))
    sys_ = FakeSystem()
    env.run(at(27, "05:00"), sys_, slots)
    assert sys_.kicks == []
    status.write_text(json.dumps({"started_at": "2026-12-27T04:30:05", "state": "stopped",
                                  "stop_reason": "AllRacing 2026-12-26: ConnectionError"}))
    env.run(at(27, "05:30"), sys_, slots)
    assert sys_.kicks == ["au-wong-choi.mobile-sectionals"]


def test_central_evidence_functions(env):
    day = datetime(2026, 12, 27).date()
    ctx = env.ctx(at(27, "12:00"))
    assert mc.data_health(ctx, day)[0] == mc.MISSING
    (env.control / "data_health").mkdir(parents=True)
    (env.control / "data_health/2026-12-27.json").write_text(json.dumps({"date": "2026-12-27", "generated_at": "x"}))
    assert mc.data_health(ctx, day)[0] == mc.OK
    (env.control / "bugs").mkdir()
    (env.control / "bugs/last_run.json").write_text(json.dumps({"date": "2026-12-26", "status": "succeeded"}))
    assert mc.problem_board(ctx, day)[0] == mc.MISSING
    (env.control / "bugs/last_run.json").write_text(json.dumps({"date": "2026-12-27", "status": "failed"}))
    assert mc.problem_board(ctx, day)[0] == mc.FAILED
    folder = env.control / "runs/central/2026-12-27/durability"
    folder.mkdir(parents=True)
    (folder / "1.json").write_text(json.dumps({"target_date": "2026-12-27", "status": "failed"}))
    assert mc.durability(ctx, day)[0] == mc.FAILED
    (folder / "2.json").write_text(json.dumps({"target_date": "2026-12-27", "status": "succeeded"}))
    assert mc.durability(ctx, day)[0] == mc.OK
    assert mc.offsite_backup(ctx, day)[0] == mc.MISSING
    receipt = env.control / "runs/central/2026-12-27/offsite-backup/attempt-1.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"state": "ok", "status": "ok", "started_at": "2026-12-27T04:00:00+11:00",
                                   "completed_at": "2026-12-27T04:30:00+11:00"}))
    assert mc.offsite_backup(ctx, day)[0] == mc.OK


def test_unreadable_evidence_is_unknown_not_kicked(env):
    p = env.control / "runs/au/2026-12-27/morning/10%3A00/attempt-1.json"
    p.parent.mkdir(parents=True)
    p.write_text("{broken")
    sys_ = FakeSystem()
    env.run(at(27, "10:45"), sys_, MORNING)
    assert sys_.kicks == []


def test_disabled_by_env(monkeypatch, capsys):
    monkeypatch.setenv(mc.ENV_SWITCH, "0")
    monkeypatch.setattr(mc, "tick", lambda *a, **k: pytest.fail("關咗仲跑"))
    assert mc.main([]) == 0
    assert "已關" in capsys.readouterr().out


@pytest.mark.skipif(not (Path('/bin/zsh').exists() and Path('/usr/bin/caffeinate').exists()),
                    reason='要 macOS /bin/zsh 同 /usr/bin/caffeinate')
@pytest.mark.parametrize('args, live', [
    (('--live', '--allow-llm-diagnosis'), True),      # 正式 plist
    (('--live', '--help'), False),
    ((), False),
    (('--live',), True), (('-h', '--live'), False),
])
def test_wrapper_live_without_help_enables_catchup(tmp_path, args, live):
    """真係成個 wrapper 行一次：複製去假 repo，wc_python.sh 指去 stub python，記低每次調用參數。"""
    root = tmp_path / 'repo'
    scripts = root / '.agents/skills/central_wong_choi/scripts'
    scripts.mkdir(parents=True)
    shutil.copy(mc.REPO / '.agents/skills/central_wong_choi/scripts/run_self_repair.sh', scripts)
    log = tmp_path / 'calls.log'
    stub = tmp_path / 'stub_python'
    stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n')
    stub.chmod(0o755)
    wc_python = root / '.agents/scripts/wc_python.sh'
    wc_python.parent.mkdir(parents=True)
    wc_python.write_text(f'#!/bin/sh\necho "{stub}"\n')
    wc_python.chmod(0o755)
    home = tmp_path / 'home'
    home.mkdir()
    subprocess.run(['/bin/zsh', str(scripts / 'run_self_repair.sh'), *args], check=True, capture_output=True,
                   text=True, env={'HOME': str(home), 'PATH': '/usr/bin:/bin',
                                   'WONGCHOI_CONTROL_STATE_ROOT': str(tmp_path / 'control')})
    *scorecard, catchup, repair = log.read_text().splitlines()
    py = root.resolve() / '.agents/scripts'        # wrapper 用 ${0:A}，macOS /var → /private/var
    assert scorecard == ([f'{py}/weekly_scorecard.py'] if live else [])     # dry-run 唔准出成績單
    assert catchup == f'{py}/missed_slot_catchup.py' + ('' if live else ' --dry-run')
    assert repair == ' '.join([f'{py}/self_repair.py', *args])     # 維修班參數照傳


def test_durability_deferred_is_not_success_not_kicked_and_only_rides_next_notice(env):
    folder = env.control / "runs/central/2026-12-27/durability"
    folder.mkdir(parents=True)
    (folder / "182000.000000Z.json").write_text(json.dumps({
        "target_date": "2026-12-27", "status": "deferred",
        "backup": {"status": "deferred", "warm": {"status": "deferred", "reason": "Operation not permitted"}}}))
    day = datetime(2026, 12, 27).date()
    assert mc.durability(env.ctx(at(27, "06:00")), day) == (
        mc.DEFERRED, "本機備份已驗證，外置碟副本未完成（Operation not permitted）")
    dur = only("central-wong-choi.durability")
    sys_ = FakeSystem()
    rep = env.run(at(27, "06:30"), sys_, dur)
    assert sys_.kicks == [] and sys_.sent == []                       # 唔重踢；自己唔觸發通知
    assert "外置碟副本未完成" in rep["rows"][-1]["status"]
    env.run(at(27, "12:00"), sys_, dur + MORNING)                     # 早更錯過 → 開批，deferred 跟埋
    assert sys_.kicks == [] and len(sys_.sent) == 1
    text = sys_.sent[0]
    assert "2026-12-27 班 durability" in text and "本機備份已驗證，外置碟副本未完成（Operation not permitted）" in text
    assert "唔算成功、唔重踢" in text and "✅" not in text
    env.run(at(27, "18:30"), sys_, dur + MORNING)
    assert len(sys_.sent) == 1 and env.load()["instances"]["central-wong-choi.durability@2026-12-27"]["closed"] == "deferred"


def test_durability_deferred_then_succeeded_is_withdrawn(env):
    folder = env.control / "runs/central/2026-12-27/durability"
    folder.mkdir(parents=True)
    (folder / "1.json").write_text(json.dumps({"target_date": "2026-12-27", "status": "deferred", "backup": {}}))
    dur = only("central-wong-choi.durability")
    sys_ = FakeSystem()
    env.run(at(27, "06:30"), sys_, dur)
    (folder / "2.json").write_text(json.dumps({"target_date": "2026-12-27", "status": "succeeded"}))
    env.run(at(27, "07:00"), sys_, dur)
    assert env.load()["pending"] == [] and sys_.kicks == []


def test_offline_after_deadline_rechecks_success(env):
    sys_ = FakeSystem()
    env.run(at(27, '10:30'), sys_, MORNING)
    env.run(at(27, '11:45'), FakeSystem(online=False), MORNING)
    env.manifest('au', '2026-12-27', 'morning', '10:00', 'succeeded')
    env.run(at(27, '12:00'), sys_, MORNING)
    assert len(sys_.sent) == 1 and '補跑成功' in sys_.sent[0]


def test_orphan_running_manifest_does_not_hide_missed_production(env):
    env.manifest('nba', '2026-12-28', 'pregame', '21:00', 'running')
    sys_ = FakeSystem()
    env.run(at(27, '22:10'), sys_, only('nba-wong-choi.production'))
    env.run(at(28, '09:01'), sys_, only('nba-wong-choi.production'))
    assert sys_.sent and 'NBA 出單' in sys_.sent[0]


def test_failed_kick_is_not_reported_as_started(env):
    sys_ = FakeSystem()
    sys_.kickstart = lambda label: (1, 'failed')
    rep = env.run(at(27, '10:30'), sys_, MORNING)
    assert not rep['kicked']
    env.run(at(27, '11:00'), sys_, MORNING)
    env.run(at(27, '11:45'), sys_, MORNING)
    assert '補咗 2 次' not in sys_.sent[0]


def test_evening_notifications_combined(env):
    sys_ = FakeSystem()
    slots = only('nba-wong-choi.warmup', 'nba-wong-choi.production')
    env.run(at(27, '20:54'), sys_, slots)
    env.run(at(27, '22:10'), sys_, slots)
    env.run(at(28, '09:01'), sys_, slots)
    assert len(sys_.sent) == 1 and 'NBA warmup' in sys_.sent[0] and 'NBA 出單' in sys_.sent[0]


def test_production_miss_does_not_claim_no_picks(env):
    sys_ = FakeSystem()
    env.run(at(27, '22:10'), sys_, only('nba-wong-choi.production'))
    env.run(at(28, '09:01'), sys_, only('nba-wong-choi.production'))
    assert '今晚冇 NBA 單' not in sys_.sent[0]


def test_failed_kicks_report_zero_started_even_if_later_success(env):
    sys_ = FakeSystem()
    sys_.kickstart = lambda label: (1, 'failed')
    env.run(at(27, '10:30'), sys_, MORNING)
    env.run(at(27, '11:00'), sys_, MORNING)
    env.manifest('au', '2026-12-27', 'morning', '10:00', 'succeeded')
    env.run(at(27, '11:15'), sys_, MORNING)
    assert '啟動 0 次' in sys_.sent[0]


def test_evening_waits_for_overnight_settlement(env):
    sys_ = FakeSystem()
    slots = only('nba-wong-choi.production', 'au-wong-choi.betfair-settle')
    env.run(at(27, '22:29'), sys_, slots)
    env.run(at(28, '00:01'), sys_, slots)
    assert not sys_.sent
    env.run(at(28, '00:32'), sys_, slots)
    status = env.aud / 'work/au-betfair-log-status.json'
    status.parent.mkdir(parents=True)
    status.write_text(json.dumps({'generated_at': '2026-12-28T01:00:00+11:00'}))
    env.run(at(28, '01:03'), sys_, slots)
    assert not sys_.sent
    env.run(at(28, '09:01'), sys_, slots)
    assert len(sys_.sent) == 1 and 'NBA 出單' in sys_.sent[0] and 'Betfair' in sys_.sent[0]


def test_uncertain_delivery_is_not_resent(env, monkeypatch):
    import racing_telegram
    calls = []
    def uncertain(*args, **kwargs):
        calls.append(args[0])
        return {'status': 'request_failed'}
    monkeypatch.setattr(racing_telegram, 'send_message', uncertain)
    sys_ = FakeSystem()
    sys_.notify = mc.System.notify.__get__(sys_)
    env.run(at(27, '12:00'), sys_, MORNING)
    env.run(at(27, '12:30'), sys_, MORNING)
    assert len(calls) == 1


def test_evening_late_event_does_not_send_second_notice(env):
    sys_ = FakeSystem()
    slots = only('nba-wong-choi.production', 'au-wong-choi.betfair-settle')
    env.run(at(27, '22:29'), sys_, slots)
    env.run(at(28, '09:01'), sys_, slots)
    assert len(sys_.sent) == 1
    state = env.load()
    state['pending'].append({'key': 'au-wong-choi.betfair-settle@2026-12-27',
                             'kind': 'recovered', 'text': '遲到結算'})
    env.state.write_text(json.dumps(state))
    rep = env.run(at(28, '09:30'), sys_, slots)
    assert len(sys_.sent) == 1 and rep['pending']
    assert any('同晚已通知' in n for n in rep['notes'])


def test_sent_then_state_save_interrupted_does_not_resend(env, monkeypatch):
    import racing_telegram
    calls = []
    def sent(*args, **kwargs):
        calls.append(args[0])
        return {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}
    monkeypatch.setattr(racing_telegram, 'send_message', sent)
    sys_ = FakeSystem()
    sys_.notify = mc.System.notify.__get__(sys_)
    original = mc.save_state
    saves = []
    def interrupted(path, state):
        saves.append(1)
        if len(saves) == 2:
            raise OSError('simulated interruption')
        original(path, state)
    monkeypatch.setattr(mc, 'save_state', interrupted)
    with pytest.raises(OSError):
        env.run(at(27, '12:00'), sys_, MORNING)
    monkeypatch.setattr(mc, 'save_state', original)
    env.run(at(27, '12:30'), sys_, MORNING)
    assert len(calls) == 1 and env.load()['pending'] == []


_SENT = {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}


def test_uncertain_batch_does_not_block_later_batch_and_is_on_shared_register(env, monkeypatch):
    """覆核情境：27 日 NBA 錯過，28 日發送逾時；28 日再錯過，29 日要照送第二批。"""
    import racing_telegram
    replies = [{'status': 'request_failed'}, _SENT]
    calls = []
    def send(text, **kwargs):
        calls.append(text)
        return replies[len(calls) - 1]
    monkeypatch.setattr(racing_telegram, 'send_message', send)
    sys_ = FakeSystem()
    sys_.notify = mc.System.notify.__get__(sys_)
    slots = only('nba-wong-choi.production')
    rep = env.run(at(28, '09:01'), sys_, slots)
    assert len(calls) == 1 and any('待人手核實' in n for n in rep['notes'])
    env.run(at(28, '12:00'), sys_, slots)                 # 送達不明：唔重發
    assert len(calls) == 1
    env.run(at(29, '09:01'), sys_, slots)                 # 新一批照送
    assert len(calls) == 2 and '2026-12-28 班 NBA 出單' in calls[1] and '2026-12-27 班' not in calls[1]
    # 第一批登記喺共用 notify_once，健康.sh／--pending-notices 預設目錄見到
    rows = racing_telegram.pending_notices(state_dir=env.control / 'notify_once', prefix='missed-slot:')
    assert len(rows) == 1 and not (env.control / 'missed_slot_catchup/notices').exists()


def test_uncertain_batch_resolved_unsent_is_resent_once(env, monkeypatch):
    import racing_telegram
    replies = [{'status': 'request_failed'}, _SENT]
    calls = []
    monkeypatch.setattr(racing_telegram, 'send_message',
                        lambda text, **kw: (calls.append(text), replies[len(calls) - 1])[1])
    sys_ = FakeSystem()
    sys_.notify = mc.System.notify.__get__(sys_)
    env.run(at(27, '12:00'), sys_, MORNING)
    key = env.load()['notice_batches'][0]['key']
    racing_telegram.resolve_notice(key, 'unsent', state_dir=env.control / 'notify_once')
    env.run(at(27, '12:30'), sys_, MORNING)
    env.run(at(27, '13:00'), sys_, MORNING)
    assert len(calls) == 2 and env.load()['notice_batches'] == []


def test_notice_names_slot_date_and_affected_day_across_midnight(env):
    """覆核情境：26 日晚漏班，27 日 09:19 先發，唔可以寫今晚／明日／昨日。"""
    sys_ = FakeSystem()
    slots = only('au-wong-choi.evening', 'tennis-wong-choi.daily')
    env.run(at(26, '21:00'), sys_, slots)
    env.run(at(27, '09:19'), sys_, slots)
    text = sys_.sent[0]
    assert '2026-12-26 班 AU 晚更 22:30' in text and '2026-12-26 AU 賽果覆盤' in text
    assert '目標賽日未能確定' in text
    assert '2026-12-26 班 網球 daily 18:00' in text and '網球 2026-12-25 賽日' in text
    assert not re.search('今晚|明日|昨日|今日', text)


def test_slot_texts_have_no_relative_dates():
    day = datetime(2026, 12, 27).date()
    for slot in mc.SLOTS:
        for template in (slot.impact, slot.affects):
            assert not re.search('今晚|明日|昨日|今日', template), slot.label
            assert '2026-12-' in mc._fmt(template, day), slot.label


def test_deadline_is_exclusive_and_rechecked_before_kick(env):
    evening = only('au-wong-choi.evening')
    late = FakeSystem(late=timedelta(minutes=1))           # 23:49 開始核對，踢之前已到 23:50
    env.run(at(27, '23:49'), late, evening)
    assert late.kicks == []
    assert not env.load()['instances'].get('au-wong-choi.evening@2026-12-27', {}).get('kicks')
    on_time = FakeSystem()
    env.run(at(27, '23:50'), on_time, evening)              # 正 23:50 唔踢
    assert on_time.kicks == []


def test_au_evening_target_date_is_not_assumed(env):
    sys_ = FakeSystem()
    slots = only('au-wong-choi.evening')
    env.run(at(24, '23:00'), sys_, slots)
    env.manifest('au', '2026-12-24', 'evening', '22:30', 'succeeded')
    env.run(at(25, '09:01'), sys_, slots)
    text = sys_.sent[0]
    assert '目標賽日未能確定' in text
    assert '2026-12-25（發佈）' not in text


@pytest.mark.parametrize('label,domain,target,mode,slot,start,deadline,wrong', [
    ('au-wong-choi.evening', 'au', '2026-12-27', 'evening', '22:30', '23:00', '23:51', '賽果覆盤／'),
    ('nba-wong-choi.warmup', 'nba', '2026-12-28', 'pregame', '19:00', '19:30', '20:41', '冇預熱'),
])
def test_partial_after_catchup_does_not_claim_everything_missing(env, label, domain, target, mode, slot, start, deadline, wrong):
    sys_ = FakeSystem()
    slots = only(label)
    env.run(at(27, start), sys_, slots)
    env.manifest(domain, target, mode, slot, 'partial')
    env.run(at(27, deadline), sys_, slots)
    env.run(at(28, '09:01'), sys_, slots)
    text = sys_.sent[0]
    assert 'partial' in text and '未完整成功' in text
    assert wrong not in text


def test_offsite_checks_requested_day_even_with_newer_receipt(env):
    for day in (26, 27):
        p = env.control / f"runs/central/2026-12-{day}/offsite-backup/attempt-1.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"state": "ok", "started_at": f"2026-12-{day}T04:00:00+11:00",
                                 "completed_at": f"2026-12-{day}T05:00:00+11:00"}))
    assert mc.offsite_backup(env.ctx(at(27, "09:00")), at(26, "00:00").date())[0] == mc.OK


def test_mobile_partial_reports_actual_progress_after_catchup(env):
    status = env.aud / "work/au-mobile-sectionals-fetch.json"
    status.parent.mkdir(parents=True)
    system = FakeSystem()
    slots = only("au-wong-choi.mobile-sectionals")
    env.run(at(27, "08:20"), system, slots)
    status.write_text(json.dumps({"started_at": "2026-12-27T08:20:00", "state": "window_closed",
                                  "fetched": 96, "stop_reason": "09:00 時間窗已過"}))
    env.run(at(27, "09:10"), system, slots)
    assert "96" in system.sent[0] and "未完整" in system.sent[0]
    assert "✅ 補跑成功" not in system.sent[0] and "要人手：有" in system.sent[0]


def test_mobile_partial_timeout_reports_progress_without_retry(env):
    status = env.aud / "work/au-mobile-sectionals-fetch.json"
    status.parent.mkdir(parents=True)
    status.write_text(json.dumps({"started_at": "2026-12-27T04:30:00", "state": "stopped",
                                  "fetched": 6, "stop_reason": "11241886: Timeout"}))
    system = FakeSystem()
    env.run(at(27, "09:20"), system, only("au-wong-choi.mobile-sectionals"))
    assert not system.kicks
    assert "6" in system.sent[0] and "Timeout" in system.sent[0] and "未完整" in system.sent[0]


def test_offsite_requested_day_latest_attempt_and_conflict(env):
    day = at(26, "00:00").date()
    folder = env.control / "runs/central/2026-12-26/offsite-backup"
    folder.mkdir(parents=True)
    ctx = env.ctx(at(27, "09:00"))
    assert mc.offsite_backup(ctx, day)[0] == mc.MISSING
    doc = {"state": "ok", "started_at": "2026-12-26T04:00:00+11:00",
           "completed_at": "2026-12-26T05:00:00+11:00"}
    (folder / "attempt-1.json").write_text(json.dumps(doc))
    assert mc.offsite_backup(ctx, day)[0] == mc.OK
    (folder / "attempt-2.json").write_text(json.dumps({**doc, "status": "failed"}))
    assert mc.offsite_backup(ctx, day)[0] == mc.UNKNOWN
    (folder / "attempt-2.json").write_text(json.dumps({**doc, "started_at": "2026-12-27T04:00:00+11:00"}))
    assert mc.offsite_backup(ctx, day)[0] == mc.UNKNOWN


@pytest.mark.parametrize("state", ["page_cap", "window_closed"])
def test_mobile_partial_is_not_success_and_normal_ok_is_accepted(env, state):
    path = env.aud / "work/au-mobile-sectionals-fetch.json"
    path.parent.mkdir(parents=True)
    ctx = env.ctx(at(27, "09:15"))
    day = at(27, "00:00").date()
    assert mc.mobile_sectionals(ctx, day)[0] == mc.MISSING
    doc = {"started_at": "2026-12-27T08:29:59", "state": state, "fetched": 0}
    path.write_text(json.dumps(doc))
    assert mc.mobile_sectionals(ctx, day)[0] == mc.PARTIAL
    path.write_text(json.dumps({**doc, "state": "ok", "fetched": 10}))
    assert mc.mobile_sectionals(ctx, day)[0] == mc.OK
    path.write_text(json.dumps({**doc, "started_at": "2026-12-28T04:30:00"}))
    assert mc.mobile_sectionals(ctx, day)[0] == mc.MISSING


def test_deferred_manual_archive_withdraws_pending_even_after_deadline(env, tmp_path):
    from artifact_archive import archive_copy

    snapshot = env.control / 'dashboard_d1/snapshots/example'
    snapshot.mkdir(parents=True)
    (snapshot / 'data.sql').write_text('verified snapshot')
    folder = env.control / 'runs/central/2026-12-27/durability'
    folder.mkdir(parents=True)
    (folder / '1.json').write_text(json.dumps({'target_date': '2026-12-27', 'status': 'deferred',
        'backup': {'snapshot': str(snapshot), 'warm': {'status': 'deferred', 'reason': 'offline'}}}))
    dur = only('central-wong-choi.durability')
    sys_ = FakeSystem()
    env.run(at(27, '18:01'), sys_, dur)
    assert env.load()['pending'][0]['kind'] == mc.DEFERRED
    warm = tmp_path / 'warm'
    warm.mkdir()
    archive_copy(snapshot, warm_root=warm, catalog_root=env.control / 'storage/catalog',
                 domain='central', artifact_class='d1-ledger-backup', allowed_roots=[env.control])
    assert mc.durability(env.ctx(at(27, '18:10')), at(27, '18:10').date())[0] == mc.OK
    env.run(at(27, '18:15'), sys_, dur + MORNING)
    assert not any(p['kind'] == mc.DEFERRED for p in env.load()['pending'])
    assert all('外置碟副本未完成' not in msg for msg in sys_.sent)


@pytest.mark.parametrize('fault', ['missing', 'other_snapshot', 'corrupt', 'contradiction', 'cold_deferred'])
def test_deferred_archive_requires_matching_verified_snapshot(env, tmp_path, fault):
    from artifact_archive import archive_copy
    snapshot = env.control / 'dashboard_d1/snapshots/example'
    snapshot.mkdir(parents=True)
    (snapshot / 'data').write_text('original')
    backup = {'snapshot': str(snapshot), 'warm': {'status': 'deferred'},
              'cold': {'status': 'deferred', 'reason': 'cold root not configured'}}
    folder = env.control / 'runs/central/2026-12-27/durability'
    folder.mkdir(parents=True)
    run = folder / '1.json'
    def write():
        run.write_text(json.dumps({'target_date': '2026-12-27', 'status': 'deferred', 'backup': backup}))
    write()
    if fault != 'missing':
        warm = tmp_path / 'warm'
        warm.mkdir()
        rec = archive_copy(snapshot, warm_root=warm, catalog_root=env.control / 'storage/catalog',
                           domain='central', artifact_class='d1-ledger-backup', allowed_roots=[env.control])
        if fault == 'other_snapshot':
            backup['snapshot'] += '-other'
        elif fault == 'corrupt':
            (Path(rec['destination']) / 'data').write_text('corrupt')
        elif fault == 'contradiction':
            record = Path(rec['manifest'])
            doc = json.loads(record.read_text())
            doc['source_digest'] = {'sha256': 'wrong'}
            record.write_text(json.dumps(doc))
        elif fault == 'cold_deferred':
            backup['cold']['reason'] = 'offline'
        write()
    assert mc.durability(env.ctx(at(27, '12:00')), at(27, '12:00').date())[0] == mc.DEFERRED


def test_midday_uses_plist_and_resumes_only_temporary_attempts(env):
    import plistlib
    label = "au-wong-choi.midday"
    (slot,) = only(label)
    spec = plistlib.loads(next(mc.REPO.glob(".agents/skills/au_racing/*/launchd/*midday.plist.template")).read_bytes())
    assert spec["Label"] == mc.PREFIX + label
    assert spec["ProgramArguments"][2:] == ["morning", "--slot", "12:00", "--skip-review",
                                            "--skip-analysis", "--rounds", "2", "--round-gap", "300"]
    system = FakeSystem()
    env.manifest("au", "2026-12-27", "morning", "10:00", "succeeded")
    env.run(at(27, "12:19"), system, (slot,))
    assert not system.kicks
    env.run(at(27, "12:20"), system, (slot,))
    assert system.kicks == [label]
    env.manifest("au", "2026-12-27", "morning", "12:00", "partial")
    path = next(env.control.glob("runs/au/*/morning/12%3A00/*.json"))
    doc = json.loads(path.read_text())
    assert slot.evidence(env.ctx(at(27, "13:00")), at(27, "13:00").date())[0] not in mc.KICKABLE
    doc.update(attempt=1, operations=[{"detail": {"exit_code": 75}}])
    path.write_text(json.dumps(doc))
    env.run(at(27, "13:00"), system, (slot,))
    assert system.kicks == [label, label]
    env.manifest("au", "2026-12-27", "morning", "12:00", "succeeded", attempt=2)
    success = path.with_name("attempt-2.json")
    latest = json.loads(success.read_text())
    latest.update(attempt=2, operations=[{"detail": {"exit_code": 75}}])
    success.write_text(json.dumps(latest))
    assert slot.evidence(env.ctx(at(27, "13:30")), at(27, "13:30").date())[0] == mc.UNKNOWN
    latest["operations"][-1]["detail"]["exit_code"] = 0
    success.write_text(json.dumps(latest))
    result = env.run(at(27, "13:30"), system, (slot,))
    assert result["rows"][-1]["evidence"] == mc.OK and system.kicks == [label, label]
    assert not env.run(at(28, "14:00"), system, (slot,))["kicked"]


@pytest.mark.parametrize("case", ["failed", "bad_identity", "broken_json", "active", "other_exit", "gap",
                                   "pid", "paused", "offline", "late", "absent"])
def test_midday_does_not_reopen_unverified_or_ineligible_job(env, case):
    label = "au-wong-choi.midday"
    system = FakeSystem(online=case != "offline", paused=[label] if case == "paused" else [],
                        not_installed=[label] if case == "absent" else [],
                        pids={label: 42} if case == "pid" else {},
                        late=timedelta(minutes=1) if case == "late" else timedelta())
    attempt = 2 if case == "gap" else 1
    env.manifest("au", "2026-12-27", "morning", "12:00", "partial", attempt)
    p = next(env.control.glob("runs/au/*/morning/12%3A00/attempt-*.json"))
    doc = json.loads(p.read_text())
    doc.update(attempt=attempt, operations=[{"detail": {"exit_code": 1 if case == "other_exit" else 75}}])
    if case in {"failed", "active"}:
        doc["state"] = "failed" if case == "failed" else "running"
    if case == "bad_identity":
        doc["scheduled_slot"] = "10:00"
    p.write_text("{" if case == "broken_json" else json.dumps(doc))
    env.run(at(27, "13:59"), system, only(label))
    assert not system.kicks
