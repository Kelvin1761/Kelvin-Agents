# 自動維修後備：覆核修正（2026-12-25）

分支 `claude-fix-srbackup-cloud-20261225`，由 `claude-wip-srbackup-20261225` 出。雲端做，只用假模型測試；
**未用真 Codex／Gemini 跑過**，未上線，唔關入分。

## 而家點運作

1. 寫手：Gemini `work` → Terra `grunt` → Luna `chore`（實際次序跟派工表額度）。
2. 第一線覆核：Astra → Sol → Neon，**一定唔可以同任何掂過呢份 diff 嘅寫手同一家族**，兩輪一齊計。
3. 開工之前要夾到「寫手＋另一家族覆核」先扣每日名額同開 worktree；夾唔到就寫 `dormant`（`waiting_quota` 記低幾多單等緊）等下一轉。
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
3. 上線後睇一轉 `worker-latest.json`：有冇 `writer_families`、`reviewer`，冇額度時係咪 `dormant` 而 `waiting_quota` 大過 0。
4. 睇 `self_repair/ready/` 有冇舊候選會被轉去 `needs_opus`。

合併留意：`claude-cloud-rota-20261225` 都有改 `notice_intake.py`；呢邊只改咗 `waiting_quota()` 一個函數。

## 要 Kelvin 決定

冇急嘢。如果之後覺得等額度等得太耐，先再傾要唔要試 macOS 沙盒版 Sonnet。

## 第二輪（2026-12-26 獨立覆核之後）

同上面有出入嘅以呢節為準。測試新加一組行真 `codex_delegate` 子程序（淨係 `codex`／`agy` 指令係假）；**仍然未用真模型跑過**。

| # | 判斷 | 做法 |
|---|---|---|
| 1 寫手逾時防唔到換人 | 成立 | `codex_delegate run` 逾時改用專屬退出碼 124（包括 agy 自己到 `--print-timeout` 收工）；維修員見到 124 就當逾時，唔換人，計一次中斷 |
| 2 真崩潰變「冇額度」 | 成立 | 記住第一個真崩潰，唔再重問派工表；有崩潰就一定報崩潰，其他單照做，計入中斷上限。模型標咗壞（唔係冇額度）→ 該單 `error`、成個 run `failed`；派工表多咗 `unhealthy` 一欄分得出 |
| 3 冇 `agy` 扮等額度 | 成立 | 維修員開工前一定要有 `agy`；派工表壞咗報 `error`，通知單留低唔會當做完 |
| 4 監察唔識 `waiting_quota` | 成立 | 唔加新狀態，改寫兩邊都識嘅 `dormant`。單數照記喺 `waiting_quota` |
| 5 Neon 中途 429 回 1 | 成立 | 有 `--no-fallback` 就回 3；測試改行真 `cmd_run_gemini` |
| 6 `independent()` 太鬆 | 成立 | 家族一定要係 list 而且全部識得。冇加「核對 `writer`」：兩欄由同一段 code 一齊寫，再對一次捉唔到新嘢 |
| 7a 時間注入 | 唔改 | 生產行為冇錯，淨係測試注入唔一致；`role_gemini_model`／`model_is_bad` 喺 main 本身都係咁 |
| 7b 後備寫手冚咗記錄 | 成立 | 檔名加寫手角色 |
| 7c Neon 讀唔讀得晒大 diff | 未能喺雲端證實 | 照「本機要跟進」第 2 項實測；讀唔晒會冇暗號，當冇覆核過 |

退出碼 124 查過全部叫方：`review_ai`、`review_investigator`、`health_sweep`、`learning_signoff`、`self_repair_triage`、
`astra_weekly_audit` 淨係分「0／非 0」同「3」，冇人專登認 1，所以唔受影響。

刻意保留嘅行為：

- 舊警報喺 `dormant` 期間唔會解除，要等到真係成功跑過一次。冇額度唔算證明修好咗。
- Codex 跑到一半先用爆額度仍然係退出碼 1，當中斷（隔日再試、有上限），唔會停晒其他單。
- 額度記錄檔寫唔到時，Neon 429 仍報額度不足，另保留寫入失敗警告；停派狀態未能保存。
- （第三輪已改）同一模型連續兩次 429 以前會標做壞；而家撞額度唔計。

## 第三輪（第三份獨立覆核之後）

同上面有出入嘅以呢節為準。照舊只用假 `codex`／`agy`，**未用真模型跑過**。已合併最新 main，冇衝突。

| # | 判斷 | 做法 |
|---|---|---|
| 1【中】429 令模型標壞，之後冇得恢復 | 成立，已修 | 撞額度（Gemini 429、Codex usage limit）同權限被拒一樣唔計入健康，真崩潰照記；探測撞額度當「跳過」。探測成功時，同一系列同版本嘅其他 effort 一齊恢復。`PROBES` 加 Neon，用最低 effort |
| 2【低】一單冇額度就停晒 | 成立，已修 | 只有派工表話冇任何組合開到工（`no_quota`）先停；單單中途冇額度就繼續下一單，嗰單照樣唔寫 done、有額度再試 |
| 2 附帶：`repair()` 途中模型被標壞會報冇額度 | 成立但唔改 | 要兩個排程啱啱撞正；嗰單會留低再試，下次開工前檢查就會照報「模型壞」 |
| 3【低】逾時用牆鐘、逾時夾 429 仲起 Hydrogen | 成立，已修 | 改用 `time.monotonic()`；冇答覆而到時就算逾時（包括扮成功但空白）；逾時之後唔再起 Hydrogen，亦唔轉 Codex |
| 4【低】測試行咗真工具唔會行嘅路 | 成立，已修 | 拆走假 429 嗰格，改行真 `codex_delegate`：Helium 同 Hydrogen 都 429 就等額度；真崩潰先由 Terra 接手、Neon 覆核 |
| 4 附帶：雙 429 連 Neon 一齊停 | 唔改 | Google 三個系列係咪共用額度未知，停多咗只係等耐啲，唔會錯放行 |
| 5a【低】冇替身嘅角色中途 429 回 1 | 成立，已修 | 拆走提早返回嗰兩行，而家一律回 3 |
| 5b【低】`reviewer` 唔係文字會拋錯 | 成立，已修 | 唔係文字就當唔獨立 |

留意：

- 每朝探測會多一次 Neon 最低 effort 嘅細問題，用少少額度。
- 低 effort 探測成功就會清走高 effort 嘅「壞」標記；如果真係淨係高 effort 壞，下次連續失敗兩次會再標返。
- 有單中途冇額度嗰轉，成個 run 照寫 `dormant`，亦唔會執舊單；下一轉先執。
- 本機要多驗一樣：跑一次 `codex_delegate.py health --probe`，確認 Neon 嗰行係 `ok`。
