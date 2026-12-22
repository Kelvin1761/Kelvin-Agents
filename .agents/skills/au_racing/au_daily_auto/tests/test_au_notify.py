#!/usr/bin/env python3
"""通知內容測試。

點解重要：呢個通知係 Kelvin 唔喺電腦前**唯一**知道出事嘅途徑。2026-08-07 發佈
撞到 Cloudflare 25 MiB 上限失敗咗兩晚，log 寫得清清楚楚但冇人睇，兩日之後先由
「點解冇今日賽事」發現。所以一條「發佈失敗」嘅訊息一定要出到，而且一眼睇得明。
"""
from __future__ import annotations

import json
import os
import sys
import unittest.mock
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import au_notify as N  # noqa: E402


def run(**kw):
    base = {"status": "ok", "mode": "evening", "review_day": "2026-08-09",
            "duration_seconds": 600}
    base.update(kw)
    return base


class SummaryTests(unittest.TestCase):
    def test_failed_deploy_is_named_in_the_body(self):
        # 就係呢一句喺 08-07 應該出而冇出。
        _, body = N.summarise(run(status="failed", cloudflare_deployment={
            "ok": False, "detail": "Pages only supports files up to 25 MiB in size"}))
        self.assertIn("發佈：失敗", body)
        self.assertIn("25 MiB", body)

    def test_status_and_mode_are_in_the_title(self):
        title, _ = N.summarise(run(status="failed"))
        self.assertIn("❌", title)
        self.assertIn("晚更", title)

    def test_verified_publish_says_so(self):
        _, body = N.summarise(run(cloudflare_deployment={
            "ok": True, "verified": {"ok": True}}))
        self.assertIn("已核實上線", body)

    def test_publish_that_could_not_be_verified_is_distinguished(self):
        # 「發佈成功」同「發佈成功但核實唔到」係兩件事 —— 後者正正係假綠燈。
        _, body = N.summarise(run(cloudflare_deployment={
            "ok": True, "verified": {"ok": False}}))
        self.assertIn("核實唔到", body)

    def test_no_deploy_at_all_is_not_reported_as_success(self):
        _, body = N.summarise(run())
        self.assertIn("發佈：冇行到", body)

    def test_pending_work_is_listed(self):
        _, body = N.summarise(run(meetings_processed=[
            {"status": "pending_extraction"}, {"status": "analysed"}]))
        self.assertIn("pending_extraction", body)

    def test_engine_drift_is_surfaced(self):
        _, body = N.summarise(run(code_version={"engine_dirty": ["a.py", "b.py"]}))
        self.assertIn("未 commit", body)

    def test_a_stale_production_branch_is_visible_on_the_phone(self):
        _, body = N.summarise(run(code_version={
            "engine_dirty": None,
            "update_warning": "production branch 已分叉（ahead 41 / behind 13）",
        }))
        self.assertIn("版本更新", body)
        self.assertIn("behind 13", body)

    def test_counts_races_not_meetings(self):
        _, body = N.summarise(run(races_added=[{"races": [1, 2, 3]},
                                               {"races": [1, 2]}]))
        self.assertIn("2 個場次", body)
        self.assertIn("5 場", body)

    def test_new_speed_gate_explains_pass_and_follow_up_in_human_language(self):
        _, body = N.summarise(run(steps=[{
            "step": "speed-stage4-gate",
            "status": "created",
            "candidate_status": "passed",
        }]))
        self.assertIn("Stage 4 通過", body)
        self.assertIn("現行模型未改", body)
        self.assertIn("準備 speed candidate release", body)
        self.assertIn("真正 commit SHA", body)
        self.assertNotIn("gate_sha", body)

    def test_existing_speed_gate_is_not_announced_again(self):
        _, body = N.summarise(run(steps=[{
            "step": "speed-stage4-gate",
            "status": "existing",
            "candidate_status": "passed",
        }]))
        self.assertNotIn("WinningTime 速度盲測完成", body)

    def test_rejected_speed_gate_needs_no_human_action(self):
        _, body = N.summarise(run(steps=[{
            "step": "speed-stage4-gate",
            "status": "created",
            "candidate_status": "rejected",
        }]))
        self.assertIn("Stage 4 未通過", body)
        self.assertIn("唔使批准或做任何操作", body)


class SendTests(unittest.TestCase):
    KEYS = ("WC_NOTIFY_NTFY_TOPIC", "WC_NOTIFY_WEBHOOK", "WC_NOTIFY_ONLY_PROBLEMS",
            "WC_NOTIFY_TELEGRAM_TOKEN", "WC_NOTIFY_TELEGRAM_CHAT")

    def setUp(self):
        patcher = unittest.mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("WC_TELEGRAM_DISABLE", None)
        for k in self.KEYS:
            os.environ.pop(k, None)

    def tearDown(self):
        for k in self.KEYS:
            os.environ.pop(k, None)

    def test_telegram_needs_both_halves(self):
        # 只設 token 唔設 chat id 係一個容易犯又完全靜音嘅錯 —— 要講出嚟。
        os.environ["WC_NOTIFY_TELEGRAM_TOKEN"] = "t"
        self.assertEqual(N.send(run()), ["telegram: 只設咗一半（token 同 chat id 兩樣都要）"])

    def test_telegram_sends_plain_text_not_markdown(self):
        # 場次名同錯誤訊息帶住 `_` `*` `[`，行 Markdown 嘅話 Telegram 會拒收成條
        # 訊息 —— 即係最需要通知嗰陣反而收唔到。
        sent = {}

        def fake_post(url, data, headers):
            sent["url"] = url
            sent["payload"] = json.loads(data.decode("utf-8"))
            return None

        os.environ["WC_NOTIFY_TELEGRAM_TOKEN"] = "tok"
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "42"
        with unittest.mock.patch.object(N, "post", fake_post):
            N.send(run(status="failed", cloudflare_deployment={
                "ok": False, "detail": "file_too_big [25 MiB] *limit*"}))
        self.assertIn("/bottok/sendMessage", sent["url"])
        self.assertEqual(sent["payload"]["chat_id"], "42")
        self.assertNotIn("parse_mode", sent["payload"])
        self.assertIn("25 MiB", sent["payload"]["text"])

    def test_no_configuration_sends_nothing(self):
        # 唔可以默默把場次資料送去一個冇人揀過嘅第三方服務。
        self.assertEqual(N.send(run()), [])

    def test_only_problems_mode_skips_a_clean_run(self):
        os.environ["WC_NOTIFY_ONLY_PROBLEMS"] = "1"
        os.environ["WC_NOTIFY_NTFY_TOPIC"] = "should-not-be-used"
        self.assertEqual(N.send(run(status="ok")), ["skipped: 只報問題"])

    def test_only_problems_mode_still_reports_a_failure(self):
        os.environ["WC_NOTIFY_ONLY_PROBLEMS"] = "1"
        sent = N.send(run(status="failed"))
        self.assertNotIn("skipped: 只報問題", sent)

    def test_only_problems_mode_does_not_hide_the_one_off_speed_result(self):
        os.environ["WC_NOTIFY_ONLY_PROBLEMS"] = "1"
        os.environ["WC_NOTIFY_TELEGRAM_TOKEN"] = "tok"
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "42"
        payloads = []

        def fake_post(_url, data, _headers):
            payloads.append(json.loads(data.decode("utf-8")))
            return None

        with unittest.mock.patch.object(N, "post", fake_post):
            sent = N.send(run(status="ok", steps=[{
                "step": "speed-stage4-gate",
                "status": "created",
                "candidate_status": "passed",
            }]))
        self.assertEqual(sent, ["telegram: ok"])
        self.assertIn("Stage 4 通過", payloads[0]["text"])


if __name__ == "__main__":
    unittest.main()


class AudienceTests(unittest.TestCase):
    """額外收件人只收內容，唔收運維訊息。

    Kelvin 想加一個朋友睇賽事分析。但診斷入面有檔案路徑、commit、log 節錄 ——
    對第三者係雜訊，亦唔應該外傳。所以收件人分兩層，而且預設係最窄嗰層：
    要明確講 `audience="content"` 先會多發。
    """

    def setUp(self):
        for k in ("WC_NOTIFY_TELEGRAM_CHAT", "WC_NOTIFY_TELEGRAM_EXTRA"):
            os.environ.pop(k, None)

    tearDown = setUp

    def test_default_audience_is_the_owner_only(self):
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "111"
        os.environ["WC_NOTIFY_TELEGRAM_EXTRA"] = "222"
        self.assertEqual(N.telegram_targets(), ["111"])

    def test_content_reaches_the_extra_readers(self):
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "111"
        os.environ["WC_NOTIFY_TELEGRAM_EXTRA"] = "222, 333"
        self.assertEqual(N.telegram_targets("content"), ["111", "222", "333"])

    def test_the_owner_is_never_sent_the_same_message_twice(self):
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "111"
        os.environ["WC_NOTIFY_TELEGRAM_EXTRA"] = "111,222"
        self.assertEqual(N.telegram_targets("content"), ["111", "222"])

    def test_no_extras_configured_changes_nothing(self):
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "111"
        self.assertEqual(N.telegram_targets("content"), ["111"])

    def test_semicolons_and_spaces_are_tolerated(self):
        os.environ["WC_NOTIFY_TELEGRAM_CHAT"] = "111"
        os.environ["WC_NOTIFY_TELEGRAM_EXTRA"] = " 222 ; 333 "
        self.assertEqual(N.telegram_targets("content"), ["111", "222", "333"])


class RunSummaryTests(unittest.TestCase):
    """兩條摘要：早更講變咗乜，晚更講做好咗乜、上咗線冇。"""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import au_run_summary
        self.S = au_run_summary

    def test_a_quiet_morning_says_nothing(self):
        # 冇變動嗰朝出一條「一切照舊」係雜訊，而雜訊嘅代價係下次真出事嗰條
        # 會俾人一齊略過。
        self.assertIsNone(self.S.morning({"scratchings_detected": [],
                                          "track_changes_detected": [],
                                          "analysis_changes": []}))

    def test_scratchings_and_going_are_both_reported(self):
        text = self.S.morning({
            "review_day": "2026-08-09",
            "scratchings_detected": [{"meeting": "2026-08-09 Wagga Race 1-7",
                                      "race": 1, "scratched": ["8", "9"],
                                      "emergencies_in": []}],
            "track_changes_detected": [{"meeting": "2026-08-09 Wagga Race 1-7",
                                        "race": 1, "change": ["Soft 5", "Good 4"]}],
            "analysis_changes": []})
        self.assertIn("退出 #8、#9", text)
        self.assertIn("Soft 5 → Good 4", text)

    def test_not_checked_is_not_reported_as_no_movement(self):
        # 舊 run 冇 ranking_moved 呢個 key。報「頭三揀冇郁」等於畀假保證。
        text = self.S.morning({
            "scratchings_detected": [{"meeting": "2026-08-09 X Race 1-7", "race": 1,
                                      "scratched": ["1"], "emergencies_in": []}],
            "track_changes_detected": [],
            "analysis_changes": [{"meeting": "2026-08-09 X Race 1-7"}]})
        self.assertIn("未有記錄", text)
        self.assertNotIn("冇郁", text)

    def test_checked_and_unmoved_says_so(self):
        text = self.S.morning({
            "scratchings_detected": [{"meeting": "2026-08-09 X Race 1-7", "race": 1,
                                      "scratched": ["1"], "emergencies_in": []}],
            "track_changes_detected": [],
            "analysis_changes": [{"meeting": "2026-08-09 X Race 1-7",
                                  "ranking_moved": []}]})
        self.assertIn("冇郁", text)

    def test_a_ranking_move_shows_before_and_after(self):
        text = self.S.morning({
            "scratchings_detected": [], "track_changes_detected": [],
            "analysis_changes": [{"meeting": "2026-08-09 X Race 1-7",
                                  "ranking_moved": [{"race": 3,
                                                     "before": ["1 A", "2 B"],
                                                     "after": ["2 B", "1 A"]}]}]})
        self.assertIn("R3", text)
        self.assertIn("前：1 A / 2 B", text)
        self.assertIn("後：2 B / 1 A", text)

    def test_evening_distinguishes_verified_from_merely_deployed(self):
        base = {"races_added": [{"meeting": "2026-08-10 Dubbo Race 1-7",
                                 "races": [1, 2], "going": "Good 4"}]}
        ok = self.S.evening({**base, "cloudflare_deployment":
                             {"ok": True, "verified": {"ok": True}}})
        self.assertIn("已上線並核實", ok)
        # 「發佈完成」唔等於「上到線」—— 呢個分別救過我哋一次。
        unver = self.S.evening({**base, "cloudflare_deployment": {"ok": True}})
        self.assertIn("核實唔到", unver)
        failed = self.S.evening({**base, "cloudflare_deployment": {"ok": False}})
        self.assertIn("未發佈得到", failed)

    def test_evening_says_nothing_when_no_new_analysis(self):
        self.assertIsNone(self.S.evening({"races_added": []}))


def test_disabled_senders_do_not_read_credentials_or_send(monkeypatch):
    import au_telegram_bot
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', ' YES ')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'fake')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_CHAT', 'fake')
    def unexpected(*args, **kwargs):
        raise AssertionError('network used')
    monkeypatch.setattr(N, 'post', unexpected)
    monkeypatch.setattr(au_telegram_bot.urllib.request, 'urlopen', unexpected)
    assert N.push('message') == ['telegram: skipped (disabled)']
    assert N.send(run()) == ['telegram: skipped (disabled)']
    assert au_telegram_bot.api('sendMessage', text='message') is None


def test_disabled_telegram_preserves_other_channels(monkeypatch):
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    monkeypatch.setenv('WC_NOTIFY_NTFY_TOPIC', 'topic')
    monkeypatch.setenv('WC_NOTIFY_WEBHOOK', 'https://example.test/hook')
    monkeypatch.delenv('WC_NOTIFY_ONLY_PROBLEMS', raising=False)
    urls = []
    monkeypatch.setattr(N, 'post', lambda url, *args: urls.append(url))
    assert N.push('message') == ['telegram: skipped (disabled)', 'ntfy: ok']
    assert N.send(run()) == ['telegram: skipped (disabled)', 'ntfy: ok', 'webhook: ok']
    assert len(urls) == 3 and all('telegram.org' not in url for url in urls)


def test_disabled_bot_still_polls_and_handles_commands(monkeypatch, tmp_path):
    import au_telegram_bot as bot
    import io
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'fake')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_CHAT', '123')
    monkeypatch.setenv('WC_TELEGRAM_OFFSET_FILE', str(tmp_path / 'offset.json'))
    called = []
    monkeypatch.setitem(bot.COMMANDS, '/test', lambda: called.append(True) or 'reply')
    class Response(io.BytesIO):
        pass
    def open_request(req, timeout):
        assert req.full_url.endswith('/getUpdates')
        return Response(b'{"ok":true,"result":[{"update_id":10,"message":{"chat":{"id":123},"text":"/test"}}]}')
    monkeypatch.setattr(bot.urllib.request, 'urlopen', open_request)
    assert bot.main() == 0
    assert called == [True] and bot.load_offset() == 11


def test_study_command_and_callback_record_only(monkeypatch, tmp_path):
    import au_telegram_bot as bot
    repo_root = Path(__file__).resolve().parents[5]
    skills = str(repo_root / '.agents' / 'skills')
    if skills not in sys.path:
        sys.path.insert(0, skills)
    from shared_wong_choi import learning_decisions

    monkeypatch.setattr(bot, '_central_repo_root', lambda: repo_root)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'fake')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_CHAT', '123')
    monkeypatch.setenv('WC_TELEGRAM_OFFSET_FILE', str(tmp_path / 'offset.json'))

    calls = []
    monkeypatch.setattr(learning_decisions, 'decide',
                        lambda root, sel, act, *, actor: calls.append(('decide', sel, act, actor)) or {'action': act, 'title': 'Test H1'})
    monkeypatch.setattr(learning_decisions, 'decide_button',
                        lambda root, cb, *, actor: calls.append(('button', cb, actor)) or {'action': 'yes', 'title': 'Test H2'})
    api_calls = []
    monkeypatch.setattr(bot, 'api', lambda method, **kw: api_calls.append((method, kw)) or {'ok': True})

    digest = 'a' * 40
    private_chat = {'id': 123, 'type': 'private'}
    owner = {'id': 123, 'is_bot': False}
    reply = bot._study(private_chat, owner, '123', selector='H1-' + 'b' * 16, action='no')
    assert '已拒絕研究' in reply and '冇改模型' in reply
    assert calls[-1] == ('decide', 'H1-' + 'b' * 16, 'no', bot.AUTHORISED_TELEGRAM_ACTOR)

    assert bot._study({'id': 123, 'type': 'group'}, owner, '123', selector='x', action='yes') is None
    assert bot._study(private_chat, {'id': 999, 'is_bot': False}, '123', selector='x', action='yes') is None
    assert bot._study(private_chat, {'id': 123, 'is_bot': True}, '123', selector='x', action='yes') is None

    valid_query = {'id': 'cb1', 'data': f'study:yes:{digest}', 'from': owner,
                   'message': {'chat': private_chat, 'from': {'is_bot': True}}}
    assert bot._study_callback(valid_query, '123') is True
    assert calls[-1] == ('button', f'study:yes:{digest}', bot.AUTHORISED_TELEGRAM_ACTOR)
    assert [m for m, _ in api_calls] == ['answerCallbackQuery', 'sendMessage']
    assert '已接受研究' in api_calls[-1][1]['text']

    assert bot._study_callback({**valid_query, 'data': 'study:yes:short'}, '123') is False
    assert bot._study_callback({**valid_query, 'message': {'chat': private_chat, 'from': {'is_bot': False}}}, '123') is False
    assert bot._study_callback({**valid_query, 'from': {'id': 999, 'is_bot': False}}, '123') is False


def test_study_main_dispatch_and_usage(monkeypatch, tmp_path):
    import au_telegram_bot as bot
    repo_root = Path(__file__).resolve().parents[5]
    skills = str(repo_root / '.agents' / 'skills')
    if skills not in sys.path:
        sys.path.insert(0, skills)
    from shared_wong_choi import learning_decisions

    monkeypatch.setattr(bot, '_central_repo_root', lambda: repo_root)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'fake')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_CHAT', '123')
    monkeypatch.setenv('WC_TELEGRAM_OFFSET_FILE', str(tmp_path / 'offset.json'))

    digest = 'c' * 40
    sent = []
    monkeypatch.setattr(learning_decisions, 'decide_button',
                        lambda root, cb, *, actor: {'action': 'no', 'title': 'Btn'})
    monkeypatch.setattr(learning_decisions, 'decide',
                        lambda root, sel, act, *, actor: {'action': act, 'title': 'Cmd'})

    def fake_api(method, **kw):
        if method == 'getUpdates':
            return {'ok': True, 'result': [
                {'update_id': 1, 'message': {'chat': {'id': 123, 'type': 'private'}, 'from': {'id': 123, 'is_bot': False}, 'text': '/study yes'}},
                {'update_id': 2, 'message': {'chat': {'id': 123, 'type': 'private'}, 'from': {'id': 123, 'is_bot': False}, 'text': '/study yes H1-' + 'd' * 16}},
                {'update_id': 3, 'callback_query': {'id': 'q3', 'data': f'study:no:{digest}', 'from': {'id': 123, 'is_bot': False},
                                                     'message': {'chat': {'id': 123, 'type': 'private'}, 'from': {'is_bot': True}}}},
            ]}
        sent.append((method, kw))
        return {'ok': True}

    monkeypatch.setattr(bot, 'api', fake_api)
    assert bot.main() == 0
    assert bot.load_offset() == 4
    texts = [kw['text'] for method, kw in sent if method == 'sendMessage']
    assert any('用法：/study yes|no ID' in t for t in texts)
    assert any('已接受研究｜Cmd' in t for t in texts)
    assert any('已拒絕研究｜Btn' in t for t in texts)


def test_publication_timeout_list_survives_other_errors():
    import au_notify
    names = "、".join(f"2026-12-24 Venue{i} Race 1-8" for i in range(7))
    errors = [{"step": "publication-rejected", "message": f"bad {i}"} for i in range(4)]
    errors.append({"step": "progressive-publication", "message": f"未確認上網：{names}"})
    _, body = au_notify.summarise({"status": "failed", "mode": "evening", "errors": errors})
    assert names in body
