# dashboard 新版面同 QP 過關合併（2026-12-25，雲端）

狀態：**未發佈**。分支 `claude-dash-merge-cloud-20261225`，原本底係 `origin/main` `e009240`，第五輪已合併到 `b2bdccfdc`。
冇改評分、排名或者機率公式。雲端冇真資料，所有畫面都係用合成資料睇，未用真資料核對。

## 點樣合併
| 步驟 | 來源 | 結果 |
|---|---|---|
| 1 | `claude-wip-picksui-r5-20261225` 對共同底 `6302715` 嘅差異，`git apply --3way --index` | 只有 `static_template.html` 撞。撞嘅全部係第一批樣式；核對過 main 同來源嘅樣式底 `9ccebda` 一字不差，所以用 picksui 版等於「main 樣式＋新版面」，冇掉走 main 嘢 |
| 2 | `claude-wip-qpparlay-r5-20261225` | 呢個分支本身由 picksui 第四版 `212f1bc` 開出，所以用 `212f1bc` 做底三方合併（`cherry-pick -n 17b55d6`）。冇撞檔 |
| 3 | 由頭讀 diff 之後嘅修正 | 見下面 |

`hkjc_benter_display.py`（I199 位置測試 12-26 重新起計）保留 main 版本。

### 三邊逐個名對過，冇靜靜唔見嘢
比較函數名、元素 id 同測試名（main、兩個來源、合併後）。冇咗嘅只有以下幾個，全部係來源刻意改名：
- `ticket_preview.parlay` → `qp_parlay`（Kelvin 12-24 晚指定一膽兩腳）。
- `test_each_way_parlay_uses_three_likeliest_placers` → `test_qp_parlay_uses_the_three_likeliest_banker_races`。
- `test_parlay_leg_places_follow_the_field_size` → `test_parlay_leg_picks_the_best_banker_and_counts_shared_finishes`。舊測試驗三匹 Each Way 嘅派位數，呢個玩法已經冇咗。
- `Each-way parlay binds every leg to the current top pick` → `QP banker parlay binds every leg to the current field`。
- `Race takeaways and featured use the same identified and active pair` → `Featured picks trust only the backend verdict…`。原本 11 個身份檢查跟住唔見咗，但 `wcLeaderPair` 仲有用，所以今次補返做 `HKJC race background needs the same identified and active leader pair`。

## 修咗乜
1. **澳洲精選獨贏同入位唔同模型**：獨贏係合併數、入位係原有模型，並排易睇錯。而家寫「合併獨贏｜原有獨贏｜原有入位」，入位旁邊一定有同一模型嘅獨贏率。
2. **有馬退出而未重評**：合併獨贏會剔走退出馬重計，但原有獨贏／入位仲係舊名單。而家兩個原有數寫「—」。
3. **精選判完先退出**：開跑後會保留賽前判斷，首選如果之後喺退出名單，仍然會上榜。而家唔列。
4. **門檻喺頁面重複計**：香港試驗頁「獨贏率夠唔夠覆蓋全場」（2%、匹數）同退款「8 匹」本來 JS 都有一份。改由 Python 出 `win_covers_field`、`third_refund`、`third_refund_edge`，頁面淨係讀。另加測試對住頁面寫嘅「3 分、1.5 倍」同真門檻。
5. **NBA「今日表現」**：晚上 21:00 出咗聽日單之後，聽日都會叫「今日」；改為「下個比賽日表現」。資料來源停咗更新時，條嘢自己寫明「資料未更新」（精選分頁原本冇提）。
6. **舊過關靜靜消失**：剛發佈時快照仲係 Each Way 舊格式，成個過關會冇咗。而家未開跑就寫「過關已改做位置 Q，下次更新分析先會列出」。
7. **試驗頁空白馬名**：試驗資料冇名就用賽卡個名，再冇就寫「馬名待核對」。
8. **退款卡退出馬**：唔再叫人「嗰場有優惠先落」。
9. **字眼**：睇第日賽程唔再寫「今日冇精選」；「馬匹或者分數改過」改為「馬匹、分數或者機率未對得上」，因為冇機率都會去到呢度。
10. **手機版面**：澳洲精選三個數一行擺得晒；NBA 盈虧同待結唔再黐埋。

## 第五輪（覆核 `review-dash1.md`，九點全部對過 code，全部成立）
| 點 | 修法 |
|---|---|
| 高 1 位置 Q 過關 | 只准 7 匹或以上入選（`QP_MIN_RUNNERS`）。「核對過幾多場」同「合資格幾多場」分開計，有小馬場唔會收起成張；真係核對唔到照舊收起 |
| 高 2 港馬兩邊唔同版 | `same_hk_version`：馬號一樣、合併分換算後逐匹同賽卡一樣、名次次序一樣，先會判。唔夾就 `changed`（頁面寫「資料更新緊」），試驗頁合併獨贏亦留空 |
| 高 3 港馬分差 | 保留**原始分** ≥3.0（`HK_RAW_GAP`），唔再餵入 `classify_gap`。寫出街同 `gap` 換算做顯示分（約 6.8 分）。歷史數講法冇改 |
| 中 4 退出馬 | 唔再用悉尼午夜切，頁面有嘅賽日全部讀 |
| 中 5 冇開跑時間 | 唔判、唔覆寫、唔清舊紀錄 |
| 中 6 借舊日校準 | 資料根同 code 指紋都要同今日一樣。今日計過但唔收斂，頁面寫明，唔再靜靜借舊嗰份 |
| 中 7 讀唔到退出名單 | 澳洲未開跑嗰啲唔判，香港照判。一場壞資料只影響嗰場，兩樣都會喺 log 出聲 |
| 低 8 快照先後 | 用真時間比，唔用文字；冇時區當悉尼時間 |
| 低 9 | 同分首選跟封存分再跟馬號，唔睇排列；今日起嘅封存賽日全部列；取消場次清走精選；搬運同回寫補咗測試 |
| I260 | 港馬有馬退出未重評，精選寫「N 場有馬退出，等重評」；澳洲精選卡同試驗頁一樣有寫 |

要知：港馬以前寫「3 分」，其實係原始分；頁面上嘅分差要去到約 6.8 分先過第一關。揀到邊啲馬冇變，只係講法改啱。
轉 code 版本嗰日朝早冇舊校準可以借，澳洲組合會遲啲先出，等當日校準計好。

第五輪測試：dashboard 兩個資料夾＋相關檔 816 過、18 跳過；`node --test tests/*.mjs` 312 全過；ruff 過。仍然全部係合成資料。

## 測試結果（第五輪之前）
```
node --test tests/*.mjs（Horse_Racing_Dashboard/）
main：  # tests 305  # pass 305  # fail 0
合併後：# tests 310  # pass 310  # fail 0

pytest Horse_Racing_Dashboard/tests Horse_Racing_Dashboard/backend/tests ＋用到 ticket_preview 嘅測試
main：    671 passed, 18 skipped, 31 subtests passed
兩批套上：710 passed, 18 skipped, 31 subtests passed
修正後（再加用到 leader_gap 嘅測試檔）：720 passed, 18 skipped, 31 subtests passed

./檢查.sh --quick：全部過 ✅（AU／HKJC golden 120 匹一致、評分常數冇變）
```
雲端 Node 係 v22.24.0，唔係工作單寫嘅 20。
雲端機裝咗唔夾嘅 protobuf（7.36.1，`numbers_parser` 要 7.36.2），13 個 Python 測試檔 import 就死，main 一樣。
另放一份新版 protobuf 喺 repo 外面，用 `PYTHONPATH` 指住先跑到上面結果；冇改 repo 或者跳過測試。18 個 skip 兩邊一樣。

## 影相檢查
合成資料行真嘅 `generate_html`、精選三關同過關計法，闊 375 同 1280、2 倍像素，港澳精選、試驗、賽事、首頁，同 NBA 兩個分頁。
另有一套「缺試驗資料、NBA 停更新、舊過關格式」。用 `ui_snapshot.py` 嗰套量度：冇左右碌、冇切字、最細 12px、冇 JS 錯。
量到對比低嘅，係藍底白字掣（漸變底量唔準）同本來就淡化嘅作廢／已開跑卡，main 一樣。

## 未驗到、返網後要做
- 用真資料砌一次，逐場對精選三關、試驗頁合併獨贏、退款首選同 NBA 盈虧。
- 真綵衣圖、真 Sportsbet 連結、真退出名單（馬場名對唔對得上）。
- 確認發佈後第一次香港重跑會出位置 Q 過關；重跑之前只會見到提示句。
- 香港賽事頁逐匹機率：有馬退出但未重評，仍然顯示舊名單機率（main 本身都係咁），今次冇改。
- 獨立覆核 `ticket_preview.qp_parlay` 同 `featured_picks.judge`。
- 之後先行 `./保存.sh`。

## 要 Kelvin 決定
- 澳洲精選三個數並排得唔得？另一個做法係淨係寫合併獨贏，唔寫入位，等有合併入位率先加返。未答之前照三個數。
- 馬會收唔收位置 Q 過關未核實，頁面已經寫明。
