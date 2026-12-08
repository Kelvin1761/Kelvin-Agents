#!/usr/bin/env python3
"""Wong Choi × Gemini Deep Research 整合工具。

將 `gap_report.json` 嘅數據缺口、未覆蓋假設或自訂研究題目，轉為符合 Wong Choi 規則嘅研究提示：
  1. 預設 `--prompt-only`（$0 API 成本）：印出可直接貼入 `gemini.google.com` Deep Research（Pro 擴充額度）嘅提示。
  2. 可選 `--run-api`（經 Interactions API 跑背景 Deep Research）：共用 `colab_llm` 嘅 AUD $12/月硬上限＋每日次數上限，
     完成後儲存去 `<WongChoiControl>/learning/deep_research/<YYYY-MM-DD>-<slug>.md`。

永遠唔改模型、唔動權重；嚴禁付費數據源同賽後洩漏。

用法：
  python3 wongchoi_deep_research.py --from-gap-report --domain tennis --prompt-only
  python3 wongchoi_deep_research.py --domain nba --topic "free pre-game NBA injury & referee data" --prompt-only
  python3 wongchoi_deep_research.py --domain au --topic "..." --run-api
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date as Date
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import codex_delegate as delegate  # noqa: E402
import colab_llm  # noqa: E402

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
DEFAULT_AGENT = "deep-research-preview-04-2026"
MAX_AGENT = "deep-research-max-preview-04-2026"
DEFAULT_TIMEOUT = 1200
DEFAULT_POLL_INTERVAL = 15
# Deep Research 多輪瀏覽與長報告保守估算（AUD）
EST_DEEP_RESEARCH_AUD = 0.80

DOMAIN_LABELS = {
    "au": "AU 賽馬（澳洲賽馬預測與 Value Betting）",
    "hkjc": "HKJC 香港賽馬（沙田／跑馬地預測與賽前情報）",
    "nba": "NBA 籃球（大細盤／讓分／Player Props SGM）",
    "tennis": "網球（ATP / WTA / Challenger 賽前勝率與讓局）",
    "all": "Wong Choi 全領域（AU / HKJC / NBA / Tennis）",
}


def deep_research_dir() -> Path:
    return delegate.control_root() / "learning" / "deep_research"


def default_gap_report_path() -> Path:
    return delegate.control_root() / "learning" / "gap_report.json"


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (s[:48] or "research")


def load_gap_context(domain: str, gap_path: Path | None = None, max_gaps: int = 8) -> dict:
    """讀 `gap_report.json` 抽出指定 domain 嘅欄位缺口、觀察中假設與舊 REJECT 摘要。"""
    path = gap_path or default_gap_report_path()
    if not path.is_file():
        return {"gaps": [], "watching": [], "old_rejects": [], "found": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"gaps": [], "watching": [], "old_rejects": [], "found": False}

    domains = data.get("domains") or {}
    targets = list(domains) if domain == "all" else ([domain] if domain in domains else [])
    gaps: list[str] = []
    old_rejects: list[str] = []
    for d in targets:
        block = domains.get(d) or {}
        for g in (block.get("gaps") or [])[:max_gaps]:
            if isinstance(g, dict):
                field = g.get("field") or g.get("name") or json.dumps(g, ensure_ascii=False)[:120]
                issue = g.get("issue") or g.get("reason") or g.get("fill_rate") or ""
                gaps.append(f"[{d}] {field} ({issue})".strip())
            else:
                gaps.append(f"[{d}] {g}")
        for r in (block.get("old_rejects") or [])[:5]:
            if isinstance(r, dict):
                old_rejects.append(f"[{d}] {r.get('id', '')}: {str(r.get('text') or '')[:140]}")
    watching = []
    for h in (data.get("watching_hypotheses") or []):
        if isinstance(h, dict) and (domain == "all" or h.get("domain") == domain):
            watching.append(f"[{h.get('domain')}] {h.get('title') or h.get('id')}")
    return {
        "found": True,
        "date": data.get("date"),
        "gaps": gaps[:max_gaps],
        "watching": watching[:6],
        "old_rejects": old_rejects[:6],
    }


def build_research_prompt(
    domain: str,
    topic: str | None = None,
    gap_ctx: dict | None = None,
) -> str:
    """建立符合 Wong Choi 守則嘅 Deep Research 提示詞（只限免費來源＋嚴禁賽後洩漏）。"""
    label = DOMAIN_LABELS.get(domain, domain)
    lines = [
        f"Research task for Wong Choi quantitative sports/racing prediction system — Domain: {label}.",
        "",
        "STRICT CONSTRAINTS (MUST FOLLOW):",
        "1. FREE DATA SOURCES ONLY: Do NOT recommend paid APIs or commercial subscriptions. Only list publicly accessible websites, official feeds, open JSON/HTML endpoints, free APIs, or open academic datasets.",
        "2. ZERO POST-EVENT LEAKAGE: Every feature, signal, or data point MUST be verifiably available BEFORE the race jump / match tip-off (specify exact publication timing relative to start time).",
        "3. ACTIONABLE ENGINEERING DETAIL: Provide exact URLs, endpoint formats, data fields, update cadence, rate limits/ToS caveats, and academic/statistical evidence where relevant.",
        "4. NO DIRECT MODEL TUNING: Frame suggestions as testable pre-decision hypotheses with clear falsifiable criteria.",
    ]
    if topic:
        lines += ["", f"PRIMARY TOPIC:\n{topic.strip()}"]
    if gap_ctx and (gap_ctx.get("gaps") or gap_ctx.get("watching") or gap_ctx.get("old_rejects")):
        lines += ["", f"CURRENT SYSTEM GAPS & CONTEXT (gap_report {gap_ctx.get('date') or ''}):"]
        if gap_ctx.get("gaps"):
            lines.append("Missing / degraded input fields to solve with FREE pre-event sources:")
            lines += [f"  - {g}" for g in gap_ctx["gaps"]]
        if gap_ctx.get("watching"):
            lines.append("Open watching hypotheses needing independent literature / data checks:")
            lines += [f"  - {w}" for w in gap_ctx["watching"]]
        if gap_ctx.get("old_rejects"):
            lines.append("Previously rejected approaches (avoid repeating unless new data/method resolves the failure):")
            lines += [f"  - {r}" for r in gap_ctx["old_rejects"]]
    elif not topic:
        lines += [
            "",
            "PRIMARY TOPIC:",
            f"Find the highest-signal FREE pre-event data sources, public APIs, and peer-reviewed / empirical modeling features for {label} that avoid closing-odds tautology.",
        ]

    lines += [
        "",
        "DELIVERABLE FORMAT (Markdown):",
        "1. Top Free Data Sources (URL, exact fields, pre-event availability timestamp, stability/scraping risk)",
        "2. Top Candidate Pre-Event Features / Signals (mechanism, why orthogonal to market odds, leakage check)",
        "3. Verification Plan (exact pre-registered test design without touching holdout).",
    ]
    return "\n".join(lines)


def _extract_interaction_text(payload: dict) -> str:
    outputs = payload.get("outputs") or []
    parts: list[str] = []
    for item in outputs:
        if isinstance(item, dict):
            if item.get("text"):
                parts.append(str(item["text"]))
            elif isinstance(item.get("content"), dict):
                for p in item["content"].get("parts") or []:
                    if isinstance(p, dict) and p.get("text"):
                        parts.append(str(p["text"]))
    if not parts and payload.get("text"):
        parts.append(str(payload["text"]))
    return "\n\n".join(p.strip() for p in parts if p.strip()).strip()


def run_deep_research_api(
    prompt: str,
    *,
    max_depth: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    env_path: Path | None = None,
    usage_path: Path | None = None,
    opener=None,
    sleeper=None,
) -> tuple[str, str]:
    """經 Gemini Interactions API 跑背景 Deep Research，並嚴格遵守本機 AUD 硬上限。"""
    if opener is None and os.environ.get("PYTEST_CURRENT_TEST"):
        raise RuntimeError("PYTEST_CURRENT_TEST 下禁止呼叫真實 Deep Research API，必須注入 opener")
    key = colab_llm._read_gemini_api_key(env_path)
    if not key:
        return "", "未設定 WONGCHOI_GEMINI_API_KEY / ~/.wongchoi_gemini_api.env"
    budget_aud, max_daily = colab_llm._budget_limits()
    spend = colab_llm.gemini_api_spend_summary(path=usage_path)
    if spend["month_aud"] + EST_DEEP_RESEARCH_AUD > budget_aud or spend["day_calls"] >= max_daily:
        return "", (
            f"已達本機安全預算上限（本月 {spend['month_aud']:.2f}/{budget_aud:.2f} AUD；"
            f"今日 {spend['day_calls']}/{max_daily} 次），請改用 `--prompt-only` 貼上 gemini.google.com 網頁版免費 Deep Research"
        )

    agent = MAX_AGENT if max_depth else DEFAULT_AGENT
    open_fn = opener or urllib.request.urlopen
    sleep_fn = sleeper or time.sleep

    def _call(method: str, url: str, body: bytes | None = None) -> dict:
        headers = {"x-goog-api-key": key}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        with open_fn(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        created = _call(
            "POST",
            INTERACTIONS_URL,
            json.dumps({"agent": agent, "input": prompt, "background": True}).encode("utf-8"),
        )
        iid = str(created.get("id") or "").strip()
        if not iid:
            return "", "Interactions API 冇回傳 interaction id"
        deadline = time.time() + max(1, timeout)
        payload = created
        while payload.get("status") not in ("completed", "failed", "cancelled"):
            if time.time() >= deadline:
                return "", f"Deep Research timeout after {timeout}s (id={iid})"
            sleep_fn(poll_interval)
            payload = _call("GET", f"{INTERACTIONS_URL}/{iid}")
        if payload.get("status") != "completed":
            return "", f"Deep Research {payload.get('status')}: {str(payload.get('error') or '')[:220]}"
        report = _extract_interaction_text(payload)
        if not report:
            return "", "Deep Research 完成但冇文字輸出"
        usage_meta = payload.get("usage") or payload.get("usageMetadata") or {
            "promptTokenCount": max(1000, len(prompt) // 4),
            "candidatesTokenCount": max(4000, len(report) // 4),
        }
        colab_llm._record_gemini_api_usage(agent, usage_meta, path=usage_path)
        return report, ""
    except urllib.error.HTTPError as exc:
        msg = str(exc.reason or "")
        try:
            err_body = json.loads(exc.read().decode("utf-8", "replace"))
            msg = str((err_body.get("error") or {}).get("message") or msg)
        except Exception:  # noqa: BLE001
            pass
        return "", f"HTTP {exc.code}: {msg.replace(key, '[REDACTED]')}"[:300]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        return "", f"{type(exc).__name__}: {str(exc).replace(key, '[REDACTED]')}"[:300]


def save_report(domain: str, topic: str, prompt: str, report: str, out_dir: Path | None = None,
                today: str | None = None) -> Path:
    day = today or Date.today().isoformat()
    target_dir = out_dir or deep_research_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    slug = _slugify(f"{domain}-{topic or 'gap'}")
    out_path = target_dir / f"{day}-{slug}.md"
    content = (
        f"# Wong Choi Deep Research：{domain.upper()} — {day}\n\n"
        f"> 只作研究與假設來源；嚴禁直接改模型權重或繞過 holdout。\n\n"
        f"## Research Prompt\n\n```\n{prompt}\n```\n\n"
        f"## Findings\n\n{report.strip()}\n"
    )
    out_path.write_text(content, encoding="utf-8")
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--domain", choices=sorted(DOMAIN_LABELS), default="all")
    ap.add_argument("--topic", help="研究題目（可配合 --from-gap-report）")
    ap.add_argument("--from-gap-report", action="store_true", help="自動讀取 learning/gap_report.json 嘅缺口與觀察假設")
    ap.add_argument("--gap-report-path", help="覆蓋 gap_report.json 路徑")
    ap.add_argument("--prompt-only", action="store_true", help="只印出提示詞（貼去 gemini.google.com 網頁版 $0 使用）")
    ap.add_argument("--run-api", action="store_true", help="用 Gemini Interactions API 背景執行並寫入 deep_research/")
    ap.add_argument("--max-depth", action="store_true", help="使用 deep-research-max-preview-04-2026（較慢及耗較多 credit）")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    args = ap.parse_args(argv)

    gap_ctx = load_gap_context(args.domain, Path(args.gap_report_path) if args.gap_report_path else None) if args.from_gap_report else None
    prompt = build_research_prompt(args.domain, args.topic, gap_ctx)
    if args.prompt_only or not args.run_api:
        print(prompt)
        return 0

    report, err = run_deep_research_api(prompt, max_depth=args.max_depth, timeout=args.timeout)
    if err or not report:
        print(f"⛔ Deep Research API 失敗：{err}", file=sys.stderr)
        return 1
    out = save_report(args.domain, args.topic or "gap", prompt, report)
    print(f"✅ Deep Research 報告已儲存：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
