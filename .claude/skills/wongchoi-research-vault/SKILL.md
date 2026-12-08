---
name: wongchoi-research-vault
description: Connect Wong Choi's improvement loop and experiment history to Gemini Deep Research (web & Interactions API) and NotebookLM (long-term 300-source experiment memory + optional MCP bridge). Use when hunting for free new pre-event data sources, reviewing past REJECTs across 788+ experiments, or syncing the knowledge bundle.
---

# Wong Choi Research Vault: Gemini Deep Research ＋ NotebookLM

整合你嘅 **Google AI Pro** 兩項免費擴充研究權益，幫 Wong Choi 搵新免費數據源同管理跨百份實驗記憶。永遠遵守 `AGENTS.md`：**只搵免費來源、零賽後洩漏、AI 永遠唔自動改模型**。

---

## 1. Gemini Deep Research（`.agents/scripts/wongchoi_deep_research.py`）

將 `gap_report.json` 嘅數據缺口或研究題目自動轉成結構化 Deep Research 提示詞。

### 模式 A：$0 免費網頁版（日常推薦）
```bash
# 讀本週 gap_report.json，生成可直接貼去 gemini.google.com Deep Research 嘅提示詞
python3 .agents/scripts/wongchoi_deep_research.py --from-gap-report --domain tennis --prompt-only

# 自訂題目（例如搵 NBA 免費傷兵／球證／賽程來源）
python3 .agents/scripts/wongchoi_deep_research.py --domain nba --topic "Free public NBA injury reports & referee stats with pre-game timestamps" --prompt-only
```
把輸出貼上 `gemini.google.com` 揀 **Deep Research** 即可使用你 Pro 計劃自帶嘅網頁額度（零 API 扣數）。

### 模式 B：程式自動化（Interactions API）
```bash
python3 .agents/scripts/wongchoi_deep_research.py --from-gap-report --domain hkjc --run-api
```
- 透過 official Gemini Interactions API（`/v1beta/interactions`）背景執行，結果自動儲存去 `<WongChoiControl>/learning/deep_research/<YYYY-MM-DD>-<slug>.md`。
- 同 `colab_llm.py` 共用 **`AUD $12.00/月`＋`20 次/日` 本機硬上限**，達上限會自動拒發並提醒轉用 `--prompt-only`。

---

## 2. NotebookLM 長期實驗記憶庫（`.agents/scripts/wongchoi_notebook_pack.py`）

`docs/experiments/` 已有 780+ 份實驗報告，超出單一對話視窗。打包器將核心規則、模型說明、`INDEX.md`、假設帳、`gap_report.json`、Deep Research 報告及各 domain 實驗按字數上限拆成乾淨 Markdown 束：

```bash
python3 .agents/scripts/wongchoi_notebook_pack.py
```
- 預設輸出到 `~/WongChoiData/WongChoiControl/notebooklm_bundle/`，並以 `manifest.json`（SHA256）標記邊幾個檔有 `new`／`changed`，每次只需要重新上傳有改動嗰幾份上 https://notebooklm.google.com/（Pro 版每個 Notebook 可放 **300 個來源**，仲可以生成 Audio Overview 搭車聽）。
- 絕不包含任何 `.env` 帳密或 raw holdout 檔案。

### （可選）將 NotebookLM 經 MCP 接駁入 Claude Code
如果想喺 Claude Code 終端機直接查詢你嘅 NotebookLM 知識庫，可於本機執行一次：
```bash
uv tool install notebooklm-mcp-cli
nlm login    # 瀏覽器登入 kelvin1761@gmail.com
nlm setup    # 自動登記 MCP 至 Claude Code
```
之後重開 Claude Code 即可用 `notebook_list` / query 工具直接查你嘅 NotebookLM 筆記（注意：`nlm` 係本機互動登入，唔好放落 launchd 自動排程）。
