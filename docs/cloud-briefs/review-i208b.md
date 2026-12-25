### 覆核範圍與方法
只讀靜態覆核未 commit 改動（未改動任何檔案，亦未執行指令／測試），核對咗 [nba_tracking.py](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/backend/services/nba_tracking.py#L733-L755)、[test_nba_tracking.py](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/tests/test_nba_tracking.py#L1031-L1049)，以及帳本寫入端 [nba_market_ledger.py](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L160-L220) 同下游消費端 [nba_combo_roi.py](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_combo_roi.py#L229-L236)。

### 發現問題

#### 1. 寫入進程被殺後再追加行（黏行），連 `settlement`／`no_prediction` 損壞都會被靜靜吞走
- **檔案:行**：[Horse_Racing_Dashboard/backend/services/nba_tracking.py:737-739](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/backend/services/nba_tracking.py#L737-L739)
- **具體情境**：
  - [nba_market_ledger.py:217](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L217) 嘅 `append_rows` 用 `sort_keys=True` 序列化。按字母排序，`settlement` 行（[nba_market_ledger.py:912-921](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L912-L921)）嘅 `"row_type": "settlement"` 排喺 `actual`、`game_tag`、`line`、`market`、`minutes`、`outcome`、`player`、`results_path`、`results_sha256` 之後；`no_prediction` 行（[nba_market_ledger.py:830-835](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L830-L835)）嘅 `"row_type": "no_prediction"` 排喺 `game_tag`、`marked_at`、`marked_by`、`reason`、`recorded_at` 之後。
  - 若寫入進程喺寫到 `"row_type"` 同 `\n` 之前被殺／斷電，磁碟會留低冇換行符嘅半截行（如 `{"actual": 25, "game_tag": "BOS_NYK", ...` 或 `{"game_tag": "BOS_NYK", "marked_at": "...", ...`）。
  - 之後再有 `append_rows` 追加 `price_obs`／`model_obs` 等普通行時，佢先以 `_iter_rows(strict=False)` 靜靜略過半截行（[nba_market_ledger.py:174-182](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L174-L182)），唔會補 `\n`，再以 `"a"` 直接接寫喺同一行尾，形成 `{半截行}{新普通行}\n`。
- **會出咩錯結果**：
  - 黏埋一齊嘅壞行同時滿足 `'settlement' not in line`、`'no_prediction' not in line`、`'\\u' not in line`、`line.startswith('{')` 同 `line.rstrip().endswith('}')`（就算改成查 `endswith('}\n')` 亦照中），被 `continue` 靜靜跳過。
  - 原版 `json.loads` 會因 `Extra data` 報 `settlement_unavailable:{day}` 並清空當日結算；改動後既唔警告、又無聲遺失該條 `no_prediction` 核銷或 `settlement`，仲會繞過 [nba_combo_roi.py:229-236](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_combo_roi.py#L229-L236) 嘅 `require_board_coverage` 防線，令不完整或應被排除嘅賽日資料覆寫 ROI 板。
- **嚴重程度**：高

#### 2. 巢狀物件半截行停喺內層 `}`（併發讀或寫入中斷），會被誤判為「完整行」而靜靜跳過
- **檔案:行**：[Horse_Racing_Dashboard/backend/services/nba_tracking.py:737-739](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/backend/services/nba_tracking.py#L737-L739)
- **具體情境**：
  - 帳本內多類非 settlement 行喺 `"row_type"` 之前都含有巢狀 dict：`model_obs`／`ou_model_obs` 嘅 `"prop_training": {...}`（[nba_market_ledger.py:508](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L508)）、`sgm_obs` 嘅 `"legs": [{...}]`／`"sgm_quote": {...}`（[nba_market_ledger.py:513-520](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L513-L520)）、`selection_obs` 嘅 `"diagnostics": {...}`（[nba_market_ledger.py:459](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L459)）、`banker_shadow_obs`、`sgm_value_obs`。
  - `append_rows` 只鎖 `<day>.lock` 並用 Python 預設 8KB buffered text stream 寫 `<day>.jsonl`（[nba_market_ledger.py:206-219](file:///Users/imac/wt/wc-i208/.agents/skills/nba/nba_daily_auto/nba_market_ledger.py#L206-L219)），而 `build_tracking` 讀檔唔攞鎖。若併發讀到 8KB flush 邊界，或寫入被殺／磁碟滿剛好停喺內層 `}` 之後（連 `\n` 都未寫），`line.rstrip().endswith('}')` 依然係 `True`（因為未要求結尾必須有 `\n`，亦無法分辨內層定外層 `}`）。
- **會出咩錯結果**：半截 JSON 行被靜靜跳過，唔再觸發 `settlement_unavailable:{day}`，同註釋「半截行照解讀，壞帳照警告」及原版行為不符。
- **嚴重程度**：高

#### 3. 放寬原有全帳本 JSON 校驗，任何頭尾係 `{...}` 嘅壞行及非法尾端空白都會靜靜吞錯
- **檔案:行**：[Horse_Racing_Dashboard/backend/services/nba_tracking.py:737-739](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/backend/services/nba_tracking.py#L737-L739)
- **具體情境**：
  - 帳本內任何唔含 `settlement`／`no_prediction`／`\u`、UTF-8 合法、以 `{` 開頭並以 `}` 結尾但 JSON 無效嘅行（例如 `{corrupt}`、未轉義控制字元 `\x00`、非法跳脫 `\U...`、多餘逗號 `{"a":1,}`、兩個完整物件黏行 `{"a":1}{"b":2}\n`）。
  - 或者行尾含 `str.rstrip()` 會清走但 `json.loads()` 拒絕嘅空白（例如 `\x0c`、`\x0b`、`\xa0`、`\u2028`）。
- **會出咩錯結果**：原版會拋 `JSONDecodeError`（`ValueError`）並發出 `settlement_unavailable:{day}`；改動後全部被吞走，實際上放寬咗原有完整性檢查（注：非法 UTF-8 位元組喺 `for line in stream:` 已拋 `UnicodeDecodeError`，仍會被捉到）。
- **嚴重程度**：中

#### 4. 新測試單獨跑會 `ModuleNotFoundError`，且斷言脆弱、未覆蓋關鍵路徑
- **檔案:行**：[Horse_Racing_Dashboard/tests/test_nba_tracking.py:1031-1049](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/tests/test_nba_tracking.py#L1031-L1049)
- **具體情境**：
  1. [test_nba_tracking.py:9-10](file:///Users/imac/wt/wc-i208/Horse_Racing_Dashboard/tests/test_nba_tracking.py#L9-L10) 只係將 `Horse_Racing_Dashboard/backend` 加落 `sys.path` 並用 `services.nba_tracking`；`Horse_Racing_Dashboard/` 同 `tests/` 並無 `__init__.py`／`conftest.py`，`pytest.ini` 喺 repo 根目錄。第 1039 行寫 `import backend.services.nba_tracking as nt`，單獨跑呢個測試會 `ModuleNotFoundError: No module named 'backend'`；跑全檔之所以過，純粹係靠前序測試（例如第 94 行）污染咗 `sys.path`。同時佢載入咗同 `build()` 所用 `services.nba_tracking` 唔同嘅第二份模組實例，只係碰巧改到共用標準庫 `json.loads` 先攔到。
  2. 第 1043-1044 行唔檢查 `build(tmp_path)` 嘅回傳值，亦冇正向斷言 `parsed` 真係解析咗 `settlement` 行；而且 `assert quote not in parsed` 依賴 `quote` 結尾帶 `\n` 精確相等，一旦內部改成 `json.loads(line.strip())` 就算冇跳過都會假陽性通過。
  3. 用虛構 `'row_type': 'prediction'` 扁平行，未測真實含巢狀 dict 嘅帳本行（`model_obs`／`sgm_obs`），未測 `no_prediction`（單場同全日）同 `\u` 跳脫（如 `"\u0073ettlement"`），亦未測上述黏行／巢狀 `}` 截斷／`{corrupt}` 壞行。
- **會出咩錯結果**：單獨執行測試失敗；且測試未能捉出問題 1–3，亦容易出現假陽性。
- **嚴重程度**：中

### 已核實冇問題嘅部分
- **有效 JSON 字典行嘅邏輯等價性**：對格式正確嘅單行 JSON 物件而言，JSON 字串內唯一可以隱藏 `settlement` 或 `no_prediction` 任何字元嘅合法轉義只有 `\uXXXX`（單字元轉義 `\" \\ \/ \b \f \n \r \t` 均唔涵蓋相關字元），因此合法嘅 `settlement` 同 `no_prediction` 行唔會被誤跳；空行、非 dict JSON（`[]`/`null`/數字）同前導空白亦因唔滿足 `startswith('{')` 而照入 `json.loads`。
- **狀態檔讀寫**：今次改動冇新增或修改任何狀態檔／快取檔讀寫。

### 改咗邊啲檔
冇改任何檔（只讀覆核）。

### 要總指揮判斷嘅嘢
- 純靠行級字串啟發式喺原理上無可能既唔解 JSON 又保證「任何壞行仍要被發現」（尤其無法分辨 `{...}` 內損壞、巢狀 `}` 截斷同 `{半截}{新行}\n` 黏行）。
- 如要維持同原版一樣嘅壞行檢測兼降耗，建議改為增量驗證／快取（例如按 `(st_ino, st_size, st_mtime_ns)` 同前綴驗證偏移量，只對新追加位元組做一次真正 `json.loads` 並快取當日 `settlements/actuals/excluded`，類似 `nba_featured_clv.py` 做法）；如改為刻意放寬非 settlement 行校驗，則屬放寬安全檢查需明確拍板，且仍須先封堵 `append_rows` 半截行後接寫黏行嘅風險。

VERDICT: FIX
