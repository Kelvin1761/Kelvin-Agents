# EXP-20261221-07：NBA 大細盤精選「朝早補揀」（紙上盤）

> 2026-12-26 由舊分支 `claude-nba-featured-morning-sup-20261221` 原文補返（最後改動 2026-12-22）；當時冇入 main，同之後嘅記錄有出入時以較新嘅為準。文中提到嘅 code 或證據檔可能只喺嗰條分支。

- **日期**：2026-12-21（Kelvin 拍板；首個適用賽日 2026-12-22）
- **平台**：NBA（紙上盤，不落真錢）
- **規則標籤**：`nba-featured-ou-v2-morning`（`slot: "morning_supplement"`）

## 背景

2026-12-22 賽日 21:00 production card 出 0 注：當日 10 場賽事入面只有 3 場喺 21:00 開咗 Sportsbet 球員雙邊大細盤（`two_way_capture.ou_pairs > 0`），其餘 7 場 `ou_pairs == 0`、`player_props_two_way` 空。Kelvin 批准開設類似網球 09:00 補充 card 嘅「朝早補揀」機制。

## 規則

1. **21:00 注單凍結**：21:00 production 已出嘅精選一律凍結，唔換、唔作廢、唔重揀（同 AGENTS「朝早唔換注單」一致）。
2. **補揀資格（嚴格）**：
   - 該場喺 21:00 production 快照必須**完全冇任何球員雙邊大細盤**（`player_props_two_way` 空、`two_way_capture.ou_pairs == 0`、`two_way_legs` 空，且無 `featured`／`featured_v1_shadow`）。
   - **21:00 有盤但被 v2 剔走**（例如 `signed_buffer_below_0.5`、`mean_direction_mismatch`、`median_direction_mismatch`）嘅場次**唔准補揀**，避免變成事後重揀。
   - 補揀時距離開波時間（取 ESPN 賽程同 Sportsbet `event_start_time` 較早者）必須 ≥ 30 分鐘。
3. **補揀時機與單次鎖定**：
   - 掛鈎 `nba_daily_schedule.py` `FINAL_REFRESH` 流程；澳洲悉尼時間 08:30 起，第一次見到至少一場符合上述條件且已經開盤嘅場次就執行補揀一次。
   - 寫入 `Featured_Morning_Supplement.json`（`os.link` 原子單次建立，唔可覆寫），就算 `v2_day` 篩出 0 注都會鎖定當日紀錄，唔再於 10:00／11:30／13:00 重揀。
   - 價錢凍結喺首次補揀對應嘅 `final_refresh` 快照（`manifest.json` sha256 驗證）。
4. **選注與上限**：
   - 完全重用未改動嘅 `nba_engine.featured.daily_top` 與 `nba_engine.featured.v2_day`（0.5 緩衝等），唔改 v1／v2 本身。
   - 每日總上限沿用 `DAILY_LIMIT`（10 注），計埋 21:00 已出注數；剩餘額度用 `daily_top(v1_candidates, limit=remaining)` 取最高 edge，再過 `v2_day`（不補選）。
5. **記帳、顯示與推送**：
   - 寫入 dashboard `featured_records`（`tracking_kind: "featured"`、`slot: "morning_supplement"`、`rule: "nba-featured-ou-v2-morning"`），ROI 板 `nba_featured` 照計，結算與 `Featured_Availability.json` 收盤作廢規則同 21:00 注完全一樣。
   - Dashboard 精選卡標示「朝早補揀」（tooltip：「21:00 未開盤場次，朝早首次見盤補揀；試上線・forward 監察中」）。
   - Telegram：補揀有注先發一張 content card（標題「⭐ 大細盤精選・朝早補揀」，`notify_once` 防重發）；0 注唔發。

## 預先登記判決（Forward 監察）

- 追蹤腳本：`docs/experiments/patches/nba_featured_morning/forward_eval.py`
- 登記位置：`.agents/skills/nba/nba_daily_auto/nba_forward_tracker.py`（`FEATURED_MORNING_SUPPLEMENT`）
- 判決點：**100 注**已結算非作廢朝早補揀注（連同達標當日完整賽日）。
- 撤回準則：100 注後按賽日 cluster bootstrap（10,000 次，seed `20261221`）計算平注 ROI 95% CI；若 **CI 下界 < 0 且朝早補揀 ROI 低於同期 21:00 v2 注 ROI**，則標記 `recommend_rollback` 建議撤回；否則繼續監察。永遠唔會自動改 live，由 Kelvin 決定。

## 限制

- 朝早盤口流動性及球員上場狀態與 21:00 快照唔同，兩者不可直接視為同一市場條件。
- 若 Sportsbet 於 08:30 至最後一場開波前一直未對某場開盤，該場唔會補揀。
- 若某日僅有少於 2 個賽日即達 100 注，bootstrap 會退化為單注抽樣（實際 NBA 每日上限 10 注，正常需 ≥10 日）。
- 100 注對小於 5pp 嘅 ROI 差異統計功效有限，屬撤回監察而非賺錢證明。
