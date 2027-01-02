# Tennis Wong Choi

Prices Sportsbet tennis player props from a match model and tracks 精選 on paper.
From the 2026-12-29 match date, K253 records one pick per qualifying match with no daily cap.
Earlier match dates retain the ten-pick limit.

Rebuilt 2026-11-06 (`docs/plans/2026-11-06-tennis-rebuild-log.md`): one
ledger, seven priced families, prices proven identical to the old engine by
replay (`docs/experiments/patches/tennis_rebuild/`).

## Layout (`src/tennis_wc/`)

| Package | Does |
|---|---|
| `sources/` | Sportsbet / ESPN / TennisMyLife / TennisExplorer / rankings → SQLite (`providers/` = the fetchers), with event-id, pre-match, identity and fixture-integrity guards |
| `store/` | schema and migrations, the ledger, pricing evidence, market captures, result consensus, predictions, manual live bets |
| `model/` | match model (`match.py`, Elo, `features/`), serve/hold, simulator, set table, market blend, as-of history reads |
| `pricing/` | prop quotes → ledger rows (`props.price_date`) |
| `select/featured.py` | 精選: one per match, edge → EV → odds, frozen at first selection |
| `settle/` | results fetch and prop settlement |
| `publish/` | report file, Telegram, weekly timing check, dashboard deploy |
| `run.py`, `monitor.py` | the daily pipeline (`price_day`, `review_day`, `settle_backlog`, `readiness`) and silent-failure alarms |

## 勝算用邊套實力分（試上線・forward 監察中，2026-12-24 起）

- 正式勝算用 v2：讀**開波前最新**評分（`player_elo_history_v2`），場地分佔 35%、整體分佔 65%。舊版 v1 讀遲一場嘅評分，場地分佔 65%。
- 任何一位球員冇開波前評分，成場照用 v1，唔會兩把尺撈埋。v2 重建失敗就清走 v2 表，全部退返 v1。
- 每場兩套都會寫低。`select/elo_forward.py` 喺 600／1,500 場（最少 20 個賽日）各判一次：新版減舊版 log-loss 嘅 95% CI 下界 >0 就建議退回，否則維持。
- Elo v2 試行初期用 `featured-elo2-cap3-max20-v1`。2026-12-29 賽日起用 `featured-k253-v1`，實力分退回 v1 就用 `featured-k253-elo1-v1`；兩條序列分開計。
- 退回：`model/match.py` 將 `ELO_VERSION` 改返 `"v1"`，標籤同規則會跟住退。
- 證據同限制（更準，但**未贏到市場**）：[EXP-20261224-38](../docs/experiments/EXP-20261224-38-tennis-elo-shadow-forward.md)。

## 機器學習勝率（試上線・forward 監察）

- Kelvin 已批准試用 EXP-20261227-02 A。Manifest 嘅現行公式對比、12% 收縮、年度凍結同程式一致性都過閘。12-28 核對時正式資料根未有模型檔，A 未啟用，照用現行公式。
  33,327 場配對嘅每場 log-loss 差（A 減現行公式）係 −0.007806 [−0.009603, −0.006010]；兩邊同做 12% 收縮後係 −0.006853 [−0.008389, −0.005318]；年度凍結係 −0.007733 [−0.009594, −0.005872]。
- 輸入由 `model/features/ml_inputs.py` 砌，同訓練表（tennis2）同一份 code；模型係凍結純數字樹（`model/ml_alone.py` 純 Python 計），
  檔放資料根 `models/`，repo 只放 `model/resources/ml_alone_manifest.json`（sha256、樹數、訓練截止日、輸入欄、上線閘結果）。
- 正式快照冇場地時，A 用已喺定價同開賽之前入庫嘅往年同站場地版本。`pricing.model.ml_alone.surface_source` 記低來自正式場地定往年版本。舊公式照用正式快照。
- 舊公式（v2 底＋加減分）照計；只有成功使用 A 嘅場次先記 `pricing.model.ml_alone.formula_probability`。冇開波前 v2 評分、級別／巡迴賽唔喺訓練範圍、女子賽（2026-05-19 起往績冇場地同發球數據，EXP-20270102-20）、
  模型讀唔到或者 sha 對唔上 → 該場用返舊公式，`ml_alone.reason` 寫明原因。manifest 未填或者未證明好過正式勝率 → 全部用舊公式。
- 撤回監察（上線前寫死，`select/ml_forward.py`）：3,000 場（最少 20 個賽日），A 減舊公式 log-loss 95% CI 下界 >0 就建議撤回，夠數推 Telegram。
  v2 實力分監察（`elo_forward.py`）照舊比 v2 公式對 v1，唔受 A 影響。
- 退回：環境變數 `TENNIS_ML_ALONE=0`。
- 模型用到 2025-12-17，年度凍結實測最長 399 日，2027-01-21 前要重新凍結。387 場程式一致性核對最大 logit 差係 0，歷史賽前入庫時點仍未證實。
  **未證明贏到莊家**。淡季冇有效 A 精選對照。K253 首 250 注嘅 ROI 量度成套揀注規則嘅表現；A 對精選回報嘅獨立影響仍然未知。A 沿用該賽日嘅精選規則。查某注有冇用 A，跟封存嘅 `match_prediction_id` 睇預測嘅 `pricing.model.ml_alone.used`。
- 過往賠率實力（EXP-20270102-17，Kelvin D39，`model/past_odds.py`，試上線、紙上）：A 用咗而且係男子 ATP 主巡迴賽／大滿貫先套用 z = a·z_A + b·x，結果就係正式勝率；
  x 只用比賽日早過今場、快照早過決定時間嘅乾淨賽前價（`select/clean_price.py`），今場所屬成組編號（同一 event ID 串、supersedes 串、同對球員同賽事或 14 日內）嘅價唔理掛喺邊日都排走。
  挑戰賽、UNKNOWN、團體賽、所有資格賽（連大滿貫／ATP 1000，用 `round_labels.draw_round` 判）、女子賽（A 停用；將來 A 重開都要另外重驗，`WTA_ENABLED`）、雙方各 <3 場、係數檔（`model/resources/past_odds_coef.json`）未齊 → 照用 A，`pricing.model.past_odds.reason` 寫明。
  係數 a=0.49175、b=0.49399（EXP-20270102-19 記錄，2023-04～2024-12 共 5,335 場），固定唔再調。實力索引只用正式球員編號，唔夾巡迴賽（研究版用巡迴賽＋書價縮寫名）。
  `ml_alone.probability` 照記 A 本身。撤回監察 `select/past_odds_forward.py`（600／1,500 場）；退回：`TENNIS_PAST_ODDS=0`。2024 年 −0.0041 [−0.0079, −0.0007]；自己價 433 場未見改善；仍輸市場。

## Commands

```bash
cd tennis-wong-choi
PYTHONPATH=src .venv/bin/python -m tennis_wc.cli --help      # init-db, price, review, featured, record-live-prop-bet
PYTHONPATH=src .venv/bin/python -m pytest -q
```

## Schedule (Sydney, `scripts/tennis_daily_schedule.py`, launchd in `launchd/`)

| When | Job | Telegram |
|---|---|---|
| 21:00 | price tomorrow, record 精選 (frozen at this price) | none |
| 23:00 | re-price tomorrow, record new 精選 | **main card** to Kelvin + Heison (always, 0 or more picks, no daily cap from 2026-12-29, the 21:00 ones included; Kelvin 2026-11-20) |
| 09:00 | re-price today | 補充精選, only if new picks |
| 18:00 | settle yesterday, ROI board, archive, warm tomorrow; Sundays the timing check | ROI board row (if settled picks); weekly check to Kelvin |
| 10:30, 12:30 | recovery of a failed 09:00 run | failures only |
| every 30 min | near-start price capture for 精選 matches | none |
| hourly at :35 | settle 精選 whose match started 90 min–12 h ago; redeploy the dashboard only if one settled | none |
| every 15 min | Betfair tennis MATCH_ODDS capture (read-only) + frozen Sportsbet-vs-Betfair paper decisions (EXP-20261116-23) | 300／1,000 milestones via 18:00 daily |

Install: `WC_TENNIS_RUNTIME_ROOT=<live checkout>/tennis-wong-choi scripts/install_macos_launchd.sh`.

## Provider Notes

- Tennis stats: `bsd_tennis` adapter targets BSD Tennis API (`https://tennis.bzzoiro.com/api`) because its docs currently list free JSON endpoints for tournaments, players, matches, live scores, predictions, and ATP/WTA rankings.
- The imported Sackmann snapshots in the local history tables are historical material. The rebuilt CLI has no `bootstrap-sackmann-history` command. The active import in `sources/ingest_sackmann.py` is TennisMyLife ATP main draw, Challenger and qualifying.
- **Sackmann backbone is frozen (2026-10-14).** `JeffSackmann/tennis_atp` and `tennis_wta` both return 404 on GitHub; the last imported rows are ATP 2026-05-17 / WTA 2026-05-18 (tourney dates). ATP tour-level history stays fresh through TennisMyLife (`ATP_MAIN`, with serve stats). **TML also publishes WTA CSVs** (`<year>_wta.csv`), but a serve-only import behind a default-off flag was **rejected** in [EXP-20261208-03](../docs/experiments/EXP-20261208-03-tennis-tml-wta-serve.md): per-match coverage rose only 0–3pp and settled log-loss got slightly worse while the gap to market widened. The importer stays on branch `claude-tennis-tml-wta-20261208`, not in main. Sackmann 404s are stored as `raw_api_responses` rows (`entity_type='match_history_not_found'`, status 404) and surface in run-daily `source_warnings` and the daily health line (`來源錯誤 N · 降級 M`) instead of being dropped.
- **WTA serve history**. The November rebuild (227e5fc4) retired the official fetcher and its `ingest-wta-stats` command. The old `wta_match_stats` table is research material. Production uses eligible `player_match_history` rows. The [official overlay study](../docs/experiments/EXP-20261026-04-tennis-wta-fresh-history.md) found no improvement in pricing. The [development inventory](../docs/experiments/EXP-20261220-22.md) documents the remaining identity and availability gaps. For daily monitoring, distinguish the latest history date across all WTA players from the current priced players’ coverage. A current row for an unrelated player can mask a stale slate.

- **Sportsbet market restructure (2026-08-23, fixed 2026-10-15, EXP-20261015-05).** Three silent breaks at once, all "empty output, no error": (1) the event page stopped server-rendering every market tab except *Top Markets* — measured 2026-10-15, a WTA 1000 fixture advertised `numMarkets` 52 and rendered 4; weekly stored/advertised fell from 62–73% to 27–38%. `fetch_event_odds` now also reads each tab's `httpLink` (`/apigw/sportsbook-sports/...MarketGroupings/<id>/Markets`, skipping *Top Markets* and the single-game micro tabs), dedupes by market id, and writes `market_coverage` (advertised / page / added / failed tabs) into the stored raw response; live probe on 15 singles: 29% → 90% stored. Opt out with `TENNIS_SPORTSBET_MARKET_GROUPS=0`. (2) Handicap selections lost their brackets (`Name -3.5`, was `Name (-3.5)`), so no game / set / first-set handicap matched a player; `_spread_odds` now reads both, and for the unbracketed Alternative markets (both orientations of every line) keeps one pair per |line| — main market first, then the most balanced pair. (3) `<Player> Total Games 12.5` became `<Player> Total Games`; the registry required the trailing number, so player totals fell into `match_total_games` **and were priced there as match totals at a ~12.5 line** (125 such rows 08-23..10-15, 119 settled, never staked — legacy generic contracts without a saved feed market name are now reported as unverified and excluded by the versioned evidence contract; the original records remain intact). Bracketed / old-key rows keep their old meaning (08-15 re-price is identical). *To win/lose 1st set and win match* is withdrawn by Sportsbet (no tab has it) — `player_first_set_match` is listed in `family_health.WITHDRAWN_FAMILIES`. run-daily now also emits `prop_family_absent` (a family with history that has written nothing inside the 28-day window — the silent check alone loses a family once it has been dead longer than its baseline) and `sportsbet_market_coverage` (< 60% of advertised markets stored, or most events with a failed tab). Bets: nothing about staking changed; the restored families go through the same gates as before.
- Odds: `sportsbet` adapter prefers a licensed/approved structured API. A scrape fallback exists only when explicitly enabled with `SPORTSBET_SOURCE_MODE=scrape` and `SPORTSBET_ALLOWED_SCRAPE_FALLBACK=true`; raw payloads are still stored and invalid/missing odds block betting output.
- NBA Wong Choi reference applied: Python-first extraction, schema-normalised JSON, odds provenance, fake-data firewall, and deterministic math outside the LLM.

## Real Data Setup

Create `.env` from `.env.example`, then set:

```bash
TENNIS_PROVIDER=bsd_tennis
TENNIS_API_KEY=...
TENNIS_API_BASE_URL=https://tennis.bzzoiro.com/api

ODDS_PROVIDER=sportsbet
SPORTSBET_SOURCE_MODE=api
SPORTSBET_API_KEY=...
SPORTSBET_API_BASE_URL=https://wagerwise-odds.com
```

For the explicit Sportsbet scrape exception:

```bash
ODDS_PROVIDER=sportsbet
SPORTSBET_SOURCE_MODE=scrape
SPORTSBET_ALLOWED_SCRAPE_FALLBACK=true
python -m tennis_wc.cli sportsbet-urls --date 2026-05-10
python -m tennis_wc.cli fetch-odds --date 2026-05-10
```

Before real daily analysis, bootstrap the stable historical backbone:


Safety guard: if core Elo inputs are missing, the bet filter forces `NO_BET`.

## Stage Gates

- Stage 1-3: data foundation and feature snapshots.
- Stage 4: deterministic pricing engine and bet filter.
- Stage 5: data-grounded agent reviews that only read feature snapshots and pricing JSON.
- Stage 6: reports and Streamlit dashboard.
- Stage 7: settlement, CLV, backtesting.

## Design Notes

Real provider adapters intentionally contain placeholders. Do not map Sportradar, Stats Perform, Odds API, Betfair, or news endpoints until credentials and exact endpoint contracts are confirmed.
