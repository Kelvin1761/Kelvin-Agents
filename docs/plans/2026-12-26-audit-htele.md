# 2026-12-26 審計 htele：Telegram 指令同通知（Gemini 只讀審計，逐項核實）

五項全部讀 code 證實為真，全部屬通知傳輸層，**唔郁評分輸入、勝率、推介／注單揀選、歷史帳、發佈批准規則**，
所以冇項目要留低唔改。以下記低改法同保守取捨。測試已寫，**未行**（今次環境行唔到指令）。

| # | 項目 | 結論 | 改動 |
|---|---|---|---|
| 1 | `research_notifications._valid_sent` 要求 4 key，真 `racing_telegram.send_message()` 成功回 5 key（多 `total_parts`） | 真 | 新增 `_HELPER_SENT`／`_valid_helper_reply()` 只用嚟驗 helper 回覆；落盤 `helper_reply` 仍係 4 key 正規化版，`_existing()` 驗舊 outcome 嘅規則冇放寬 |
| 2 | `hypothesis_judge.run()` 唔睇 `send_message()` 回傳 | 真 | 未送出寫 stderr（列 id），回傳加 `telegram_status`；**唔改** `judged_at` 鎖定語義、唔自動補發 |
| 3–5 | `post_review_sports`／`health_sweep`／`field_health_sports` 只睇 `ok`，disabled／dry_run 都寫 marker／冷卻 | 真 | `racing_telegram.delivered()` 一處定義（`ok is True and status == "sent"`），三個 call site 改用 |

## 保守取捨
- #1：真 helper 唔會出 4 key 成功回覆，所以 4 key 而家當未確認（`reconcile_required`），唔係兩款都收。
  已經因為呢個 bug 留咗 `reconcile_required` 嘅 outbox 唔會自動重發（設計如此：intent 已寫就唔重試），要人手對數。
- #2：冇加「未送出就重發」機制，因為會改假設帳寫入次序；如果要補發，另開設計（例如未送出清單），唔喺今次範圍。
- #3–5：`partial_failure`（content 有部分讀者收到）仍然唔寫 marker，下次會對全部讀者重發，可能重複；屬現狀，未改。

## 新增／改動測試（未行）
- `shared_wong_choi/tests/test_research_notifications.py`：`SENT` 對齊真 helper；`test_real_racing_telegram_success_reply_is_accepted`（用真 `send_message()` 產生回覆）；4 key／`total_parts` 錯值當未確認。
- `shared_wong_choi/tests/test_hypothesis_judge.py`：`test_unsent_judgement_telegram_is_reported_not_swallowed`、`test_sent_judgement_telegram_reports_sent`。
- `shared_wong_choi/tests/test_post_review_sports.py`、`test_health_sweep.py`、`test_field_health_sports.py`：disabled／dry_run 唔寫 marker／唔入冷卻，sent 先寫。
- `shared_racing/tests/test_racing_telegram_retry.py`：`test_delivered_only_for_real_send`。

建議行：
`python3 -m pytest .agents/skills/shared_wong_choi/tests/test_research_notifications.py .agents/skills/shared_wong_choi/tests/test_research_notification_runtime.py .agents/skills/shared_wong_choi/tests/test_research_notification_catchup.py .agents/skills/shared_wong_choi/tests/test_hypothesis_judge.py .agents/skills/shared_wong_choi/tests/test_post_review_sports.py .agents/skills/shared_wong_choi/tests/test_health_sweep.py .agents/skills/shared_wong_choi/tests/test_field_health_sports.py .agents/skills/shared_racing/tests/test_racing_telegram_retry.py`
