# 覆盤寫手盲測包

只用 Kelvin 2026-12-22 批准的近期覆盤；不擬合、不揀參數、不碰 holdout。將此資料視為敏感資料；正則遮罩不能保證捉到所有身份、帳號或秘密，上傳前必須逐項檢查遮罩效果，並確認無 holdout 和不允許資料。不能把 pack 或結果加入 Git。未做任何雲端測試。

本機（源資料只讀）：

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 docs/experiments/patches/colab_review_bench/build_pack.py --output /private/tmp/pack.jsonl
python3 docs/experiments/patches/colab_review_bench/score.py --pack /private/tmp/pack.jsonl
```

每個 domain 由新到舊最多 7 個合資格日。`review` 是遮罩後 JSON 文字，截首 55,000 **字元**（不是 bytes），跟 `_run_colab_writer` 字元上限相同；重新序列化、遮罩令內容與原檔不完全相同，截斷後未必是合法 JSON。`reduction` 記字符數和遮罩數。超大檔或截斷令寫手得不到完整內容，結果應另列分析。

模型選擇：自行修改本目錄 `bench_config.json` 的公開 GGUF repo 和精確檔名。以下是供總指揮日後使用的命令，先審核 pack，並自行確認守門掃描及這個特定資料包符合近期覆盤授權；`--allow-post-holdout` 只容許本次近期覆盤，不代表批准上傳 holdout 或其他資料。

```sh
python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/colab_review_bench/run_bench.py \
  --input /private/tmp/pack.jsonl \
  --input docs/experiments/patches/colab_review_bench/bench_config.json \
  --allow-post-holdout --title 'Kelvin 2026-12-22 approved recent review benchmark' \
  --output /content/results.jsonl:/private/tmp/review_bench_results.jsonl \
  --gpu L4 --timeout 3600
python3 docs/experiments/patches/colab_review_bench/score.py --pack /private/tmp/pack.jsonl --results /private/tmp/review_bench_results.jsonl
```

逐包 flush + fsync；內部 3000 秒期限包括模型載入，回傳後每包持久化。**限制**：原生推理可能延遲處理 SIGALRM；若外層 `colab_job` timeout 或執行失敗，它不會下載部分結果並會停機，因此未能保證硬超時仍交到結果。必須先用合成資料測試中斷回收，解決後才可視為符合超時交付要求。

評分：本機讀同日完整覆盤，用 `review_ai` 的嚴格 JSON parser、`fact_check`、`check_hypotheses`。原寫手 JSON 只留了後處理檔；其原始 JSON 合法率無法還原。已刪句加回分母，另以現行數字比對規則統計錯數句；fact_check 同時會因網址或不認識名字刪句。原寫手的拒絕假設與保留假設合計；已儲存結果經審核，不一定完整反映原始回應。`model:` 計已知賽後 SP 洩漏；`unsafe` 額外記所有非賽前白名單，不能推斷全部都已證實洩漏。現行檢查最多審三個且忽略非 dict，超出或未審項另記，不能當過關。句數、假設數為總數；`chars` 為解讀字元（包括原寫手已刪句）。

預設逐 domain：候選嚴格 JSON 100%、錯數句比例不高於配對現有寫手、無非賽前組別；缺候選、句子或假設、未評估項等皆不確定。此為程式篩選線，與計劃所需並行七日、漏報比較不同，亦不構成上線判決。
