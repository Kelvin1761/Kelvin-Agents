# 自動維修後備：覆核修正（2026-12-25）

分支 `claude-fix-srbackup-cloud-20261225`，由 `claude-wip-srbackup-20261225` 出。雲端做，只用假模型測試；
**未用真 Codex／Gemini 跑過**，未上線，唔關入分。

## 而家點運作

1. 寫手：Gemini `work` → Terra `grunt` → Luna `chore`（實際次序跟派工表額度）。
2. 第一線覆核：Astra → Sol → Neon，**一定唔可以同任何掂過呢份 diff 嘅寫手同一家族**，兩輪一齊計。
3. 開工之前要夾到「寫手＋另一家族覆核」先扣每日名額同開 worktree；夾唔到就寫 `waiting_quota` 等下一轉。
4. 測試、`CONTENT_RULES`、入分名單、Opus 收貨全部照舊。

| 寫手 | 可以覆核 | 唔可以 |
|---|---|---|
| Gemini `work` | Astra、Sol | Neon |
| Codex Terra／Luna | Neon | Astra、Sol |
| 兩個家族都寫過 | 冇人 | 全部（所以第二輪唔准換家族） |
| Sonnet | 已停用 | — |

## 影響：會等多咗額度

以前 Terra 寫、Astra 審都放行；而家唔准。即係 Codex 或者 Gemini **任何一邊完全冇額度，自動維修就會停低等**，
唔會勉強用同一家族。單會留喺隊，額度返嚟自動再試。Kelvin 已定「嚴格優先」，呢個係接受咗嘅代價。

升級前已經喺 `ready` 而未保存嘅舊候選冇記低寫手家族，saver 會當唔獨立，轉去 `needs_opus`，唔會自動上線。

## Sonnet 寫手：停用

`claude -p --permission-mode acceptEdits` 冇作業系統級檔案邊界：`Read`／`Grep`／`Glob` 讀得到成部機
（包括密鑰、holdout），用戶層設定嘅 hook 同權限規則亦會載入。Codex 有 sandbox、Gemini 有路徑白名單。
macOS `sandbox-exec` 喺雲端試唔到，所以成條後備拆走，唔係收埋個開關。
要重開：先喺 Mac 證明「讀唔到 worktree 以外、寫唔到 `.git`」，再加返。

## 七項覆核意見

| # | 判斷 | 做法 |
|---|---|---|
| 1 冇預檢覆核額度 | 成立 | `route --json` 加 `available`（全部用得嘅人選）；`pick_writer` 要夾到跨家族覆核先揀 |
| 2 跨家族三個破口 | 成立 | 每次派工指明 `--provider` 加新 `--no-fallback`；累積記 `writer_families`；saver 再驗一次 `independent()` |
| 3 Sonnet 隔離 | 成立 | 停用（見上）。`USER`、argv 太長等子項隨之消失 |
| 4 `waiting_quota` 誤判 | 成立 | 只認 `no_quota`／`needs_opus`；覆核員壞咗照報原錯，唔再叫冇額度；冇額度就唔行 `rescue()`。第 4 小項（Sonnet 撞上限）隨停用消失 |
| 5 第二輪 Luna 失敗冇得換 | 成立 | 對比今輪開工前後嘅檔案內容，唔再睇「worktree 係咪乾淨」 |
| 6 清記錄會洗走 `sonnet` 標記 | 成立但已消失 | 標記同改寫 state 嘅 code 已拆。`main()` 補返 import。 |
| 7 測試驗唔到關鍵路徑 | 成立 | 新測試包各種寫手／覆核組合、兩輪換家族、真 `codex_delegate route` 輸出、真 `run_day()` |

冇一項係完全唔成立。同覆核建議唔同嘅地方：

- 冇用 `route review --writer`：佢只收一個家族，表達唔到兩輪兩個家族，而且會改用額度節奏排次序。改由維修員自己按家族篩。
- Astra 出咗答覆但結論唔清楚，以前派工表轉咗 Sol 就會再問 Sol；而家即停交人睇。咁先唔會問到有人肯為止。
- 冇將 Opus 加做第一線覆核：收貨嗰層已經係 Opus，加咗兩層就變同一個模型。

另外自己發現兩樣：

- 就算寫明 `--provider gemini`，Helium 同 Hydrogen 都撞 429 之後 `codex_delegate` 仍然會轉 Terra。所以要新旗，淨係指明公司唔夠。
- Neon 自己撞 429 之後，派工表仍然話佢用得，會白做一次寫手。派工表而家會睇埋該系列嘅暫停時間（只會收緊）。

## Neon 點樣證明睇晒 diff

Neon 行唔到指令，所以 prompt 貼齊成份 diff（連新檔內容）。超過 60,000 字就唔派佢，轉 `needs_opus`，唔會截短。
diff 最尾加一行隨機暗號，答覆冇抄返就當冇覆核過。暗號只證明讀到尾，唔證明中間每行都睇過。

## 本機要跟進

1. 跑完整 `./檢查.sh`。
2. 用真 Neon 覆核一份約 5 萬字嘅假 diff，確認佢讀得晒、會抄返暗號；唔得就調低 `GEMINI_DIFF_LIMIT`。
3. 上線後睇一轉 `worker-latest.json`：有冇 `writer_families`、`reviewer`，冇額度時係咪 `waiting_quota`。
4. 睇 `self_repair/ready/` 有冇舊候選會被轉去 `needs_opus`。

合併留意：`claude-cloud-rota-20261225` 都有改 `notice_intake.py`；呢邊只改咗 `waiting_quota()` 一個函數。

## 要 Kelvin 決定

冇急嘢。如果之後覺得等額度等得太耐，先再傾要唔要試 macOS 沙盒版 Sonnet。
