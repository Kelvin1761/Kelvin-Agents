# Colab 斷線續跑（2026-12-25）

狀態：code 同假 Colab 測試做完。**未喺真 Colab 行過**，未接入隊列，預設關。

## 即係點

以前本機要一直連住 Colab 等程式做完，屋企一斷網，成張單就廢。加咗 `--detached` 之後，程式喺 Colab 部機背景自己行；
本機隔一排連返去睇，斷網就繼續等，返網先收結果，逐個檔對啱先停機。唔加呢個字，行為同以前一樣。

```bash
python3 .agents/scripts/colab_job.py run --detached --script run.py --input a.csv --output /content/pred.csv:/本機/pred.csv --timeout 7200 --title "研究名"
python3 .agents/scripts/colab_job.py resume              # 睇一次所有未收尾嘅單；做完就收結果、停機
python3 .agents/scripts/colab_job.py resume --job <單號> --wait-seconds 3600
python3 .agents/scripts/colab_job.py detached            # 列單
python3 .agents/scripts/colab_job.py abandon --job <單號>  # 唔要結果，即刻停機
```

回傳：0 成功；1 失敗（部機已停）；2 拒收；3 未完，之後 `resume`；4 之前已經做完；**5 部機可能仲開緊**。

## 改咗乜

| 檔 | 內容 |
|---|---|
| `.agents/scripts/colab_job.py` | 加 `--detached` 同 `resume`／`detached`／`abandon`；開機降級、上載重試、記帳抽做共用 function，兩條路行同一份 |
| `.agents/scripts/colab_detached.py` | 本機嗰邊：狀態檔、鎖、跟進、收貨、停機 |
| `.agents/scripts/colab_remote_supervisor.py` | 部機嗰邊：看守程式（心跳、計時、結束碼、清單）同保險絲（冇人理就收機） |
| `.agents/scripts/tests/test_colab_detached.py` | 假 colab CLI，真係開程序、真係 SIGKILL |

狀態檔：`<WongChoiControl>/colab_detached/<單號>/state.json`。單號由程式、輸入、封包內容、pip、工作目錄同遠端結果檔計出嚟，同一單一定撞返同一個號。

## 每個可以出事嘅位點處理

| 出事 | 做法 |
|---|---|
| 開咗機、未記低就死 | 部機個名喺開機**之前**已經寫低。`resume` 會守到開機時限完，搵到就停機 |
| 開機回覆唔見咗，連名都未登記 | 對比開機前後嘅機單；多咗部認唔到嘅就大聲報編號同停機指令，**唔自動停**（可能係其他人部機），張單唔收 |
| 送咗開工指令、未記低就死 | 再送一次都得：部機用 `mkdir` 做鎖，程式只會行一次 |
| 兩個本機程序同時跟 | 檔案鎖；第二個即走，一句 Colab 指令都唔會送 |
| 斷網 | 讀唔到一律當斷網，唔重跑、唔停機、唔記失敗 |
| 部機俾 Colab 收返 | 機單冇、額度嗰邊機數又對得上、隔一分鐘連續兩次，先算冇咗。記失敗，唔自動重跑 |
| 登入失效 | CLI 0.8.1 呢個時候會話「冇機」兼 rc 0，所以唔可以淨係信機單 |
| 程式死咗冇結束碼 | 心跳**計數** 5 分鐘冇郁，再入部機驗看守程序仲喺唔喺度；唔喺先算死。唔比較兩邊時鐘 |
| 結果寫一半／傳一半 | 結束碼同每個檔嘅大細、sha256 係最後一次過寫。下載去暫存檔，對啱先換上去。失敗嘅單唔會放半份結果去目的地 |
| 逾時（連斷網期間） | 部機自己計時停程式同子程序；看守死咗仲有系統 `timeout` 兜底 |
| 本機永遠唔返嚟 | 保險絲叫官方 `google.colab.runtime.unassign()`：開機 3 個鐘未開工、完咗冇人收（CPU 12 個鐘、GPU 2 個鐘，`--hold-seconds` 可改），或者開工後過咗 timeout＋15 分鐘＋等收時間 |
| 停唔到機 | 試 3 次再核實；唔得就 🚨、rc 5、張單留住，下次 `resume` 再停 |

守門：上傳名單、holdout、賠率、大細上限全部喺同一段 code，未過關一句 Colab 指令都唔會送。正式賽前評分唔准用 `--detached`。
GPU 單會用 `colab_queue.touches_reserved` 計，由開工到最遲收機成段都唔准撞正式評分時段。

## 同以前唔同嘅地方

- `--timeout` 係**總時間**；以前 `colab exec --timeout` 係「幾耐冇輸出」。
- 程式喺獨立程序行，唔喺 notebook kernel。要用 `get_ipython()`、`!指令`、Colab 登入或者掛 Drive 嘅程式唔啱用。
- 結果資料夾要預先存在，免得跑完幾個鐘先發現寫唔到。
- 失敗或者逾時嘅單淨係攞輸出記錄（`<單號>/stdout.log`，最尾 5 MB），唔攞半份結果。

## 未知同未驗

1. **冇人連住嗰陣，Colab 會唔會留住部機：唔知。** 背景程式行緊時 notebook kernel 係閒置，Colab 可能當冇人用而提早收機。
   CLI 說明寫「kernel 有活動就會留住」，字面上對呢個做法**不利**。收咗嘅話，單會照實記失敗，結果冇咗。
2. 真機未行過：背景程序過唔過到 `exec` 完結、保險絲喺 notebook 以外叫唔叫得郁 `unassign()`（睇官方 code 係向部機本地服務送一個請求，應該得，未試過）、大檔下載。
3. 如果看守同保險絲兩個一齊死（例如記憶體爆），而本機又唔返嚟，就淨係靠 Colab 自己收機。
4. CLI 行為由 google-colab-cli 0.8.1 原始碼睇返嚟；本機版本唔同就要對一對。

## 本機要跟進

1. 用 CPU、合成數據試一次細單：`--detached --timeout 1800 --wait-seconds 0`，拔網 20 分鐘，返嚟 `resume`，睇部機仲喺唔喺度、程式有冇行齊。再試 90 分鐘以上。
2. 用 `--hold-seconds 60` 試保險絲：唔好 `resume`，等幾分鐘後 `colab sessions` 應該冇晒機。
3. 第 1 步如果證實閒置會收機，後備做法係由 kernel 行一句等到程式完嘅 code，令 kernel 一直忙；跟進用嘅係下載檔案，唔會俾佢塞住。未證實之前唔好加。
4. 有人要定時行 `resume`（launchd），rc 5 要 Telegram（primary）。今次冇掂 launchd 同 Telegram。

## 隊列接駁建議（今次冇改 `colab_queue.py`）

1. `DEFAULTS` 加 `detached=False`、`hold_seconds=None`；`code_version()` 加 `colab_detached.py`、`colab_remote_supervisor.py`。
2. **最重要**：`recover()` 見到 worker 死咗會即刻停機，咁會殺咗背景行緊嘅單。detached 單要改行 `colab_detached` 嘅 `resume`，唔准行 `verify(..., owned=True)`。
3. rc 3 = 仲行緊，張單留喺 `running`，唔計失敗、唔計次數；rc 5 = 照 `block()`；rc 1 = 部機已停，照計一次。
4. 認返舊單時部機用**舊名**，隊列嘅 `session_name` 要跟 `state.json`，唔可以每次改新名。
5. 每次 `tick` 先 `resume` 舊單再接新單。額度同機位計算已經會數到呢部機；GPU 時段要用 timeout＋hold 計。
6. 做完嗰刻先寫 `charges`，按 `record.seconds` 計。

## 測試結果

雲端 Linux，2026-12-25；全部係假 CLI，冇掂過真 Colab。

```text
$ python3 -m pytest .agents/scripts/tests/test_colab_detached.py
37 passed in 44.39s
$ python3 -m pytest <原有 test_colab_*.py，一個字都冇改> .agents/scripts/tests/test_agent_docs.py
........................................................................ [ 89%]
.........................................                                [100%]
401 passed in 17.82s
$ python3 -m ruff check --select F821,F811,F823,F701,F702,F706,F707,E9 <改咗嘅檔>
All checks passed!
$ ./檢查.sh --quick
全部過 ✅（數據合約 AU／HKJC 因為雲端冇資料根而跳過）
```

另外逐樣拆走保護再跑測試（開工鎖、本機鎖、開機前記名、對指紋、額度對機數、停機核實、守開機時限、死咗先驗），每樣都有測試變紅。
`test_codex_delegate.py` 有 3 條 `GeminiRunTest` 喺雲端紅，原版 main 一樣紅，同今次改動無關。
