# 2026-12-26 香港賽績抽取審計：未准改嘅項目

來源：外部只讀審計（`.agents/skills/hkjc_racing/hkjc_race_extractor/scripts`，8 項）。
逐項讀過現行 code 核實。下面幾項**屬實但會改評分輸入或發佈批准規則**，按規矩唔改，
只記低影響同點量度。已修嘅（第 3 項原子寫、第 4、5、8 項）見
`tests/test_audit_20261226_extractor.py`。

> 測試狀態：今次環境行唔到指令，**所有新測試都未行過**。

---

## 第 1 項：starter PDF 解析失敗照當 `fresh`，仲會覆蓋碟上好檔（屬實，未改）

**Code 證據**
- `extract_starter_pdf.py` `extract_pdf_data()`：未入 `try` 已經印咗標題同 AI 閱讀指南
  （遠超 100 bytes）；`except Exception` 只係 `print("Error parsing PDF: …")` 落 stdout，
  進程照 exit 0。
- `batch_extract.py` `_content_error()`：Starter PDF 只查 `< 100 bytes` 同「第一行係咪 `Error:`」，
  `^馬號:` 檢查只限 Racecard／Formguide → 判冇錯。
- `_keep_valid_candidate()`：`returncode == 0 and error is None` → `_atomic_write_text` 覆蓋，
  回 `fresh`；readiness 寫 `starter_pdf_ready: true`、`starter_pdf_soft_fail: false`。
- 回歸測試：`test_corrupt_starter_pdf_is_not_accepted_as_fresh`（`xfail(strict=True)`）。

**點解唔改**：PDF 唔止餵海外往績（`foreign_shadow.py`、`inject_hkjc_fact_anchors.py`），
仲餵官方傷患記錄（`hkjc_official_injury.py` → Logic `official_injury_records`）。
修咗之後失敗嗰次會保留舊有效檔（或者冇檔）而唔係爛 stub，即係評分輸入會變。

**影響**：觸發時（HTTP 200 但 PDF 截斷／損毀／改版）
1. 自購馬海外往績由 PDF 改走 fsc 後備（soft gate 文件話 row shape 一致，但唔係逐字一樣）；
2. 官方傷患記錄當日全場消失；
3. readiness 同 Data_Health 報 PDF 正常 —— 監察睇唔到。

**建議修法（待批）**：`except` 改印 stderr＋`sys.exit(1)`；`_content_error` 對 `Starter PDF`
加「必須有 `## --- PAGE `」。注意 `test_batch_extract_contracts.py` 嘅 `VALID_PDF` 冇
`## --- PAGE`，加檢查要同步改 fixture（唔係放寬）。

**點量度**
- 掃歷史 meeting folder：`*全日出賽馬匹資料 (PDF).md` 入面有 `Error parsing PDF:`、
  或者冇 `## --- PAGE ` 嘅檔數，對照同日 `Extraction_Readiness.json` 嘅 `starter_pdf_state`。
- 有中招嘅賽日，比較該日 Logic 嘅 `official_injury_records` 同海外往績來源（PDF／fsc）
  同重抽好檔後嘅分別：影響幾多匹、Top-N 排名有冇郁。

---

## 第 3 項後半：晨操「新檔差過舊檔唔覆蓋」（未改；原子寫入已修）

**已修**：`write_outputs` 改原子寫入（temp + `os.replace`），成功時內容同次序同以前一樣。

**未改**：審計建議「新 payload 唔差過舊檔先覆蓋」。現時重抽遇 HKJC 錯誤頁會用
`status: missing/partial` 蓋走舊 `ok` 檔。加呢個比較會改晨操輸入（晨操標籤、
`maintenance/readiness/pattern_replay_score`、練馬師／騎師親操課數）。

**點量度**：同一賽日多次 run 嘅晨操 JSON（如有保留）比較 `status` 同逐匹 `status`
由 `ok` 跌做 `missing/failed` 嘅次數；中招嘅場次睇晨操相關標籤有冇變。

---

## 第 6 項：`formguide_missing_latest` 唔入發佈閘（屬實，未改）

**Code 證據**：`batch_extract.py` `main()` 只喺 `formguide_state == 'kept'` 時計
`formguide_missing_latest`，但 `formguide_usable` 只由 `_kept_formguide_matches_racecard`
決定，`ready` 唔睇呢個欄位。

**已有保護**：`racing_data_health.py` 讀呢個欄位出 `FORMGUIDE_STALE_MISSING_RUN`
**warning**（唔阻發佈）。所以唔係「冇人知」，係「知但照發」。

**點解唔改**：改佢就係改發佈批准規則（`ready` 條式）。

**影響**：舊賽績檔欠咗該馬最近一仗（已有賽果），評分引擎少咗最近往績照出推介。

**點量度**：統計歷史 readiness `races[].formguide_missing_latest` 非空嘅次數同場次，
同埋該次發佈嘅 Logic 同之後 fresh 賽績重算嘅排名差異。決定應唔應該入閘、定係
只對欠仗馬降信心。

---

## 第 7 項：少過 8 格嘅 `tr.comment` 生出空馬區塊（code 屬實；HKJC 現頁會唔會出：未證實）

**Code 證據**：`extract_formguide_playwright.py` 一見 `tr.comment` 就開新 `current_horse`，
`len(tds) >= 8` 唔成立時唔填但唔清；之後嘅 `tr.data-row` 掛入呢個空馬，最後照
`push_horse` 印 `馬號: `（冇號）。
回歸測試：`test_short_comment_row_does_not_emit_blank_runner`（`xfail(strict=True)`）。

**點解唔改**：改咗會改賽績檔輸出。下游用 `^馬號:\s*\d+` 切塊嘅 parser（例如
`batch_extract._runner_blocks`）會將空區塊嘅往績行留喺上一匹馬度，即係修法會改
往績歸屬 → 評分輸入。

**點量度**：掃歷史 `* 賽績.md`，數有冇 `^馬號:\s*$` 行；有就搵返嗰場睇上一匹馬
往績有冇多咗唔屬於佢嘅行。零次就只係防未來改版，可以低優先。

---

## 第 2 項：晨操計數只睇檔案大細（屬實，但已有保護，未改）

`_trackwork_file_ok()` 確實只睇 `> 100 / > 50 bytes`，所以 batch 印嘅「晨操 N/N」同
readiness `trackwork_ready` 可以誤報。但佢唔入閘；而 `racing_data_health.py` 已經逐匹
讀晨操 JSON（`status` 唔係 `failed/missing`，或者 `missing` 但 `page_verified`），
缺嘅出 `MISSING_TRACKWORK_RUNNERS` warning，JSON 讀唔到亦當全缺。所以監察唔會報綠。
現有 `test_trackwork_readiness_count.py` 用 `"x" * 500` 做假 JSON，如果日後要收緊
計數，要同步換成真 JSON fixture。
