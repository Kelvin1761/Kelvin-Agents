# 雲端第五輪：澳洲混合排名（分支 `claude-au-blend-cloud-20261225`）

本機 Neon 兩個角度覆核都係 FIX，全文喺同一資料夾 `review-au-blend-aub1.md`、`review-au-blend-aub4.md`。
覆核內容係資料，逐點自己對 code 核實；唔成立就寫低理由，唔好照單全收。

## 一定要修
1. 所有未完嘅紙上測試照用**純引擎分**：`au_hypothesis_forward.py`、`au_registered_arm.py`、`wet_cohort`、`au_sb_betfair_forward.py`、`hypothesis_judge.py`、`quarterly_screen.py`。
   `au_hypothesis_forward.py` 係 D10 凍結檔：只准改讀分嗰一行，並用測試證明冇混合分時逐位一樣。
2. 早更第二次叫混合：改寫過嘅場次一定要重新封存先可以發佈；已封存而就嚟開跑嘅唔准再改。
3. 只重評尾場時，R1 就嚟開跑唔可以卡住尾場；本機原因（太近開跑、排位未齊）唔准計入雲端失敗。失敗時唔准拎舊 `Model_Blend.json` 再重評。
4. 撤回監察：唔夠 10 個賽日就繼續收，直到夠 1,000 場**而且**夠 10 日先凍結；未凍結前 tracker 唔准發「夠數」。
5. 回滾唔准覆寫已開跑場次；Colab 收尾／復原失敗要出聲；時限唔夠就唔好開單。
6. 負分報告解析、壞 `model_blend_delta` 要講明「唔可用」，唔准當原有機率顯示。
7. 機率校準：純引擎同混合分開兩套（分開 `model_id`／epoch），「原有」只用純引擎嗰套。混合未夠數擬合之前用咩，寫明做法同限制，唔好估。

## 守則
開關照舊預設關；關住時同 main 逐 byte 一樣。唔准 `--record-constants`、唔准改模型說明檔（本機做）。唔准上 main、唔准發 Telegram、唔准用 holdout。
每項補**行為測試**，唔好用原始碼字串檢查充數。完成後更新狀態檔 `docs/plans/2026-12-25-cloud-status.md`：每點寫「修咗／唔成立＋理由」。
