# 雲端第四輪工作單（2026-12-26）

共通規矩同第三輪 README 一樣：每份獨立分支、由 origin/main 開、寫測試、唔准 `./保存.sh`、唔准改 main、唔准發 Telegram、唔准判 KEEP／REJECT。做完更新狀態檔。次序照下面，做得幾多做幾多。

## A. 發佈生效同步要攞更新鎖（分支 `claude-cloud-activation-lock-20261226`，由 `claude-cloud-selfupd-20261225` 開）
`release_activation._sync_checkout` 同步 checkout 時冇攞自動更新鎖，同排程自更新撞時機會互相覆寫。用 selfupd 分支已有嗰把鎖同同一個攞鎖函式，唔准另寫一套。要處理：發佈已經揸住鎖時唔可以自己等自己；攞唔到鎖要出聲、唔可以當成功。
同一批加：偵測殘留 `.git/index.lock`。只准報告（年齡、冇 git 進程揸住），**唔准自動刪**。

## B. Colab GPU 單時限過長要即刻拒絕（分支 `claude-cloud-gpu-limit-20261226`）
`colab_queue.py add`：GPU 研究單嘅「時限＋開機收機」長過最長可用窗，會永遠排隊而冇人知。入隊時計最長窗，超過就報錯講清上限；已經喺隊入面嘅照樣標明原因，唔好靜靜跳過。唔准改保留時段同上限數值。

## C. NBA 帳本半截行（分支 `claude-cloud-append-rows-20261226`）
`append_rows`：上次寫到一半死機，尾行冇換行，下一行會黏住，兩行都讀唔到。追加前檢查尾字元，唔係換行就先補返，等壞行自成一行、照原有規則報壞行。唔准改讀取閘或者刪任何舊行。測試：半截行＋新行，新行一定讀得返。

## D. 澳洲混合排名：讀分位改用純引擎分（分支 `claude-au-blend-cloud-20261225` 繼續）
開關仍然預設關。關住時所有輸出要逐位不變，用測試證明。
1. `featured_picks.judge`：封存時嘅純引擎首選，要同扣返 `model_blend_delta` 後嘅首選比，唔准同混合後首選比。
2. 精選卡「原有獨贏」用 `ability_score − model_blend_delta`。如果段 code 喺 dash-merge 分支先有，喺文件寫清要改邊行，唔好抄過嚟。
3. `au_hypothesis_forward.py` **唔准改**（進行中嘅預先登記測試）。只寫建議 diff 入 `docs/plans/2026-12-25-au-blend-live.md`，並證明開關關住時嗰個 diff 輸出逐位一樣。
4. 全 repo 搜一次所有讀 `ability_score`／首選／名次嘅位，列表：檔案:行、而家讀咩、開咗之後應該讀混合定純引擎、有冇處理。
