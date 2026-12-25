# 第二輪：Neon 覆核後修正（2026-12-26）

規矩同第一輪一樣：唔郁 main、唔發佈、唔發 Telegram、唔放寬檢查；每份做完 commit＋push 去原本分支，更新狀態檔。
逐項核實先改：意見唔啱就寫明點解唔改。修法揀最少 code 嗰個；能夠用減 code 解決就唔好加狀態。

## 已經過關，唔使再改
- 鎖檔撞車、NBA 盤口帳：Neon PASS，本機用真資料對過，準備發佈。

## 要修（原分支繼續）
1. `review-selfupd.md` → `claude-cloud-selfupd-20261225`。澳洲 wrapper 成段 fetch → 比較 → 延後判斷 → merge 應該喺一次揸鎖內做晒，由 Python 做，shell 唔好拆三段。成功追上或者強追之後都要清舊延後記錄。
2. `review-srbackup.md` → `claude-fix-srbackup-cloud-20261225`。重點：第 1 至 5 項。真崩潰一定要講崩潰，唔可以變「冇額度」；一單失敗唔可以停晒當日其他單。
3. `review-small.md` → `claude-small-fixes-cloud-20261225`。
   - 本機已對真 log：NBA 退款班 12-24 晚五次失敗，係因為當晚 20:10 同 21:00 賽前班都寫 `dormant`（翌日冇賽事），**唔係 21:45 未開盤**。所以請縮細：只處理「正式班寫 dormant＝冇賽事 → 退款班亦 dormant、退出碼 0」。「等開盤」嗰套 waiting 狀態冇真實證據支持，拆走，其他情況照舊報失敗。
   - 網球狀態檔、`raw_golden.py` 空日期、`wongchoi_paths.py` 例外類型照意見修。
4. `claude-nba-sgm-eval-cloud-20261225` 用咗 `EXP-20261225-01`，呢個編號本機已經用咗做「NBA 逐球特徵」。請改做 `EXP-20261226-01`（檔名、INDEX、code 內文都要改）。

其餘分支（dash-merge、colab-detached、i207、au-blend、nba-sgm-eval）Neon 覆核緊，出到會加入呢個資料夾。
