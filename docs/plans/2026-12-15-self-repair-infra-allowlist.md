# 自修基礎設施白名單：現有生產檔

按 AGENTS 收窄範圍規則由 Opus 定：以下八個檔案修正、獨立覆核及驗證後交 `needs_opus`，不進 ready。原有評分及安全限制仍然生效。

## 須 Opus 收貨

- `.agents/scripts/job_freshness.py`
- `.agents/scripts/unsaved_work_audit.py`
- `.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py`
- `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_daily_schedule.py`
- `.agents/skills/nba/nba_daily_auto/nba_daily_schedule.py`
- `tennis-wong-choi/scripts/tennis_daily_schedule.py`
- `tennis-wong-choi/src/tennis_wc/publish/telegram.py`
- `.agents/skills/au_racing/au_daily_auto/au_telegram_bot.py`

## Ready 白名單（11 個）

Astra／Sol 覆核 brief 逐項確認無改參數／flag、退出碼、判定條件、推送條件及收件人 audience；SHIP 覆核必須有獨立一行 `CONTENT_RULES: OK`，欠缺即 `needs_opus`。實際修復仍須通過輸入生產者、評分直接依賴及 golden 等檢查。

- `.agents/scripts/send_telegram_msg.py`
- `.agents/skills/au_racing/au_daily_auto/au_notify.py`
- `.agents/skills/au_racing/au_daily_auto/au_reflect_notify.py`
- `.agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh`
- `.agents/skills/hkjc_racing/hkjc_daily_auto/run_hkjc_daily_schedule.sh`
- `.agents/skills/nba/nba_daily_auto/run_nba_daily_schedule.sh`
- `.agents/skills/shared_racing/post_success_hooks/scripts/cloudflare_deploy_hook.py`
- `.agents/skills/shared_racing/scripts/racing_telegram.py`
- `.agents/skills/shared_wong_choi/dashboard_publish_lock.py`
- `Horse_Racing_Dashboard/deploy.sh`
- `tennis-wong-choi/scripts/run_tennis_daily_schedule.sh`
