#!/usr/bin/env python3
"""Claude 主導、Codex 分擔：Claude Code 用呢個腳本將子任務派畀 Codex CLI。

Kelvin 2026-11-24：佢自己唔再點用 Codex，全部交畀 Claude 決定幾時用、用邊個模型。
所以呢度負責三樣嘢：揀模型、睇住 Codex 額度、記帳。派唔派、派咩，係 Claude 按
`.claude/skills/codex-delegate/SKILL.md` 判斷。

角色（模型一律揀該系列最新一代，Codex 出新版自動跟）：
  grunt   Terra  —— 粗重、重複、攰人嘅工作：寫測試、批量改、資料審計腳本、搵 code
  review  Astra  —— 第二意見：同 Opus 獨立睇同一樣嘢（leakage、實驗結論、diff）
  quick   Luna   —— （Codex 版，Gemini 停派時嘅後備）唯讀：查詢、摘要、搵 code、睇 log
  chore   Luna   —— （Codex 版，Gemini 停派時嘅後備）寫入：簡單機械式改動；做唔掂先升 Terra
  review_sol Sol —— review 後備（唯讀）
  deep    Astra  —— 只喺獨立覆核同 Opus 意見唔同、又值得再判嗰陣先用
  design  Astra  —— 首席顧問：開工前睇架構／實驗設計夠唔夠穩、Hydrogen／Terra 做兩次都唔掂嘅難題
  scan    Gemini Hydrogen —— 唯讀，超大 context：一次過讀成堆 log／語料／實驗記錄再摘要
          （Kelvin 2026-11-25：唔用 Gemini Flash —— 就退役兼太弱，只揀非 flash／lite 系列）
  third   Gemini Hydrogen —— 唯讀，快速獨立檢查（唔係 Sol 級；真分歧交 deep）
  quick   Gemini Hydrogen —— 唯讀日常查詢（Kelvin 2026-11-25：取代 Luna；Gemini 停派就自動退返 Luna）
  chore   Gemini Hydrogen —— 寫入簡單改動（只改檔、行唔到 shell；Gemini 停派就退返 Luna）
  sprint  Gemini Hydrogen —— 寫入快手 feature／測試／批量改（Terra 級但快好多；Gemini 停派就退返 Terra）

分工（Kelvin 2026-11-25；12-01 改）：Opus 總指揮；Terra（＋Claude Sonnet／Haiku subagent）做日常；Astra 把關同做設計難題；Sol 後備。
Hydrogen 只留畀自動化（覆盤寫手、自動維修診斷），route 唔再派日常（Kelvin 2026-12-01）。
Codex 每週額度預算：Terra 45pp、Sol 10pp；Astra 冇每週上限（Kelvin 2026-12-27），只受停派線管。
每次 Codex run 記低前後 7 日窗讀數，重疊期間按時間分攤；超預算嗰個系列唔准派（`--force` 可越過，喺 `--title` 寫原因）。

Gemini 經 Antigravity CLI（`agy`，Kelvin 嘅 Google 訂閱；舊 Gemini CLI 2026-11-25 已唔再支援個人用戶）。
agy 讀 Gemini 同第三方模型兩個額度池；撞 429 會分池停派。

用法：
  python3 codex_delegate.py status                       # 兩個窗嘅用量、節奏、建議
  python3 codex_delegate.py run review  --prompt-file brief.md
  python3 codex_delegate.py run grunt   --cd <worktree> --prompt-file brief.md --out result.md
  python3 codex_delegate.py run chore   --cd <worktree> --prompt-file brief.md

額度：Codex `exec --json` 唔會報額度，但每個 session 檔（~/.codex/sessions/**.jsonl）
入面有 `rate_limits`（5 小時窗＋7 日窗 used_percent／resets_at）。讀最新嗰個。
所以唔可以用 `--ephemeral`，否則冇 session 檔，下一次就讀唔到最新用量。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import shlex
import json
import os
import re
import subprocess
import sys
import time
import hashlib
from dataclasses import dataclass
from pathlib import Path

CODEX_HOME = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
# Codex 預設只讀 AGENTS.md 頭 32 KiB，之後靜靜截走。2026-12-23 核實：全份 68 KB，最近 12 個 session
# 全部收唔到「五件唔可以做」「香港日期」「改模型嘅規矩」。test_agent_docs.py 守住檔案唔好大過呢個數。
PROJECT_DOC_MAX_BYTES = 131072
PRIMARY_REPO = Path(os.environ.get("WC_PRIMARY_REPO_ROOT", Path.home() / "Antigravity-repo"))
LEDGER_NAME = "codex_delegations.jsonl"

# role -> (model family, reasoning effort, sandbox)
ROLES: dict[str, tuple[str, str, str]] = {
    "grunt": ("terra", "medium", "workspace-write"),
    "analyze": ("terra", "medium", "read-only"),  # 唯讀 Terra：安全分析不可信覆盤／診斷封包
    "review": ("astra", "high", "read-only"),
    "review_sol": ("sol", "high", "read-only"),
    "quick": ("luna", "low", "read-only"),
    "chore": ("luna", "medium", "workspace-write"),
    "deep": ("astra", "xhigh", "read-only"),
    "design": ("astra", "high", "read-only"),
}
# Codex 每週額度預算（7 日窗 pp，按模型系列；Luna 唔計）
FAMILY_BUDGET_PP = {"terra": 45.0, "sol": 10.0}  # Astra 冇每週上限（Kelvin 2026-12-27）；95% 停派線照守
# 冇 models_cache.json 嗰陣嘅後備（2026-11-24 嘅最新）
FALLBACK_MODELS = {"terra": "gpt-6.1-terra", "sol": "gpt-6.2-sol",
                   "luna": "gpt-6-luna", "astra": "gpt-6.2-astra"}

# Gemini（Antigravity CLI）：role -> (effort, write?)。
# Kelvin 2026-12-04：訂咗 Gemini Pro 後按分級用 Neon（旗艦／B級覆核／sprint）同 Hydrogen（日常／自動化）；唔用 Flash/Lite。
GEMINI_TIER_ORDER = ("helium", "neon", "hydrogen", "carbon")
GEMINI_ROLES: dict[str, tuple[str, bool]] = {
    "work": ("high", True),
    "scan": ("medium", False),
    "third": ("high", False),
    "quick": ("low", False),
    "chore": ("medium", True),
    "sprint": ("high", True),
    "b_review": ("xhigh", False),  # Neon 獨立 B 級覆核（Astra／Sol 後備，唔准用 Hydrogen）
    "b_write": ("high", True),     # Neon B 級實作（寫完必經獨立 Sol／Opus 覆核）
}
GEMINI_ROLE_TIER: dict[str, str] = {
    "work": "helium",
    "scan": "helium",
    "third": "helium",
    "quick": "helium",
    "chore": "helium",
    "sprint": "helium",
    "b_review": "neon",
    "b_write": "helium",
}
# Gemini 用唔到嗰陣退返邊個 Codex 角色
GEMINI_FALLBACK_ROLE = {
    "work": "grunt",
    "scan": "quick",
    "quick": "quick",
    "chore": "chore",
    "sprint": "grunt",
    "b_review": "review",
    "b_write": "grunt",
}
WRITE_TEST_RULES = "\n\n唔准跑完整 ./檢查.sh（冇 --quick）、run_tests.sh 全套或 release 整合測試；只跑相關 pytest＋./檢查.sh --quick。\n"

GEMINI_WRITE_RULES = """- 改檔只可以用改檔工具；測試同 git commit 由 Claude 做。
"""
# Hydrogen 唯一准行嘅命令：純 Python 唯讀搜尋 wrapper（Kelvin 2026-11-26：冇得 grep 就搵唔到 code）。
# 唔直接批 rg／git（Sol 覆核：rg --pre 開子程序、git --output 寫檔、絕對路徑讀秘密檔）；wrapper 收固定子命令、
# 限死路徑喺 WC_HYDROGEN_ROOTS 入面。agy 按程式路徑批，串命令（&& | ;）會被佢嘅安全監察拒。
HYDROGEN_RO = Path(__file__).resolve().parent / "hydrogen_ro.py"
GEMINI_COMMAND_RULES = """- 搜尋 code 可以行（每次一個，唔好串 && | ; 或者 > 重定向）：
  `{tool} grep <regex> [路徑…]`、`{tool} ls [路徑]`、`{tool} wc <路徑…>`。其他命令（包括 rg、git、cat）會被拒絕。
- 只可以睇 workspace 入面嘅檔；讀檔用你自己嘅讀檔工具。
"""


def gemini_settings(tool: Path) -> str:
    return json.dumps({"permissions": {"allow": [f"command({tool})"]}})


def stage_hydrogen_ro(dest_dir: Path, ro_roots: list[Path]) -> Path:
    """將 wrapper 抄去 workspace 以外（寫入角色改唔到），允許路徑寫死入去（環境變數改唔到）。Sol 2026-11-26。"""
    src = HYDROGEN_RO.read_text(encoding="utf-8")
    marker = "EMBEDDED_ROOTS: list[str] = []"
    if marker not in src:
        raise RuntimeError("hydrogen_ro.py 冇 EMBEDDED_ROOTS 行")
    tool = dest_dir / "hydrogen_ro.py"
    tool.write_text(src.replace(marker, f"EMBEDDED_ROOTS: list[str] = {json.dumps([str(r) for r in ro_roots])}"),
                    encoding="utf-8")
    tool.chmod(0o555)
    return tool


GEMINI_FALLBACK = "gemini-4-hydrogen"  # 讀唔到 `agy models` 嘅後備（2026-11-25 最新）
GEMINI_EXCLUDED = frozenset({"flash", "lite"})
GEMINI_EFFORTS = ("low", "medium", "high", "xhigh")
GEMINI_COOLDOWN = 5 * 3600


def gemini_reset_seconds(text: str) -> float | None:
    """agy 429 訊息講幾耐後重置（例如「Resets in 68h55m35s」）。2026-11-30：個人額度要 ~69 個鐘，
    淨係停 5 個鐘會令佢重置前不停撞牆。讀唔到就 None（用 GEMINI_COOLDOWN）。"""
    m = re.search(r"Resets in\s+(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?", text or "")
    if not m or not any(m.groups()):
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return float(d * 86400 + h * 3600 + mi * 60 + se)


def gemini_cooldown(text: str) -> float:
    """停派幾耐：訊息有講幾時重置就信佢（最少一分鐘），冇講先停 5 個鐘。"""
    known = gemini_reset_seconds(text)
    return GEMINI_COOLDOWN if known is None else max(60.0, known)

_GEMINI_SLUG = re.compile(r"^gemini-(?:(\d+(?:\.\d+)*)-)?([a-z]+)-(low|medium|high|xhigh)$")
_GEMINI_CATALOG: list[str] | None = None

# 節流門檻（Kelvin 唔再自己用 Codex，所以唔使留額度畀佢）
STOP_WEEKLY = 95.0      # 7 日窗 ≥ 呢個 = 停派
STOP_FIVE_HOUR = 85.0   # 5 小時窗 ≥ 呢個 = 停派（等佢重置）
# 收緊：剩低嘅額度（距停派線）唔夠每日 TIGHT_PER_DAY 個百分點撐到重置。
# 唔用「用量 vs 時間進度」：Kelvin 以前自己用嘅額度已經用咗，再罰落去冇意思；
# 要問嘅係「剩低嗰份夠唔夠用到重置」。
TIGHT_PER_DAY = 4.0
# 收緊嗰陣仲准派嘅角色：review 最值錢；Luna（quick／chore）最平（Kelvin 2026-11-24：當免費勞工用）
TIGHT_ROLES = frozenset({"review", "review_sol", "quick", "chore"})

BRIEF_PREAMBLE = """\
你係被 {orchestrator} 委派嘅子任務（主導／分擔分工，見 AGENTS.md）。
硬性規則：
- 唔准 git commit／push／merge，唔准行 ./保存.sh、deploy、Telegram、launchd 或者任何排程。
- 唔准再委派畀其他 agent。
- 唔准郁 holdout、唔准改 docs/model-evaluation-contract.md。
- 唔肯定就照講唔肯定，唔好砌結論；冇跑過嘅嘢唔好講「通過」。
- 最後答覆用中文，最多 {limit} 字：做咗咩／發現咩、改咗邊啲檔（如有）、未確定或者要總指揮判斷嘅嘢。

任務：
"""


def control_root() -> Path:
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (
        Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(root)


# ── 模型 ────────────────────────────────────────────────────────────────

_SLUG = re.compile(r"^gpt-(\d+(?:\.\d+)*)-([a-z]+)$")


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in text.split("."))


_CATALOG: list[dict] | None = None


def model_catalog() -> list[dict]:
    """Codex 嘅模型目錄。先問 `codex debug models`（即時，~0.5s），失敗先用
    ~/.codex/models_cache.json（上一次 run 嗰陣抓嘅）。Kelvin 2026-11-24：一出新模型就要即刻用。"""
    global _CATALOG
    if _CATALOG is not None:
        return _CATALOG
    models: list[dict] = []
    try:
        proc = subprocess.run(["codex", "debug", "models"], capture_output=True, text=True, timeout=30)
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            models = data.get("models", []) if isinstance(data, dict) else list(data)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        models = []
    if not models:
        try:
            models = json.loads((CODEX_HOME / "models_cache.json").read_text()).get("models", [])
        except (OSError, ValueError):
            models = []
    _CATALOG = models
    return models


def latest_model(family: str, models: list[dict] | None = None) -> str:
    """該系列最新、公開（visibility=list）嘅模型 slug。"""
    if models is None:
        models = model_catalog()
    best: tuple[tuple[int, ...], str] | None = None
    for m in models:
        slug = str(m.get("slug") or "")
        match = _SLUG.match(slug)
        if not match or match.group(2) != family or m.get("visibility", "list") != "list":
            continue
        key = (_version(match.group(1)), slug)
        if best is None or key > best:
            best = key
    return best[1] if best else FALLBACK_MODELS[family]


def gemini_catalog() -> list[str]:
    """`agy models` 即時讀（每行「slug<TAB>名」）；讀唔到就空 list（用後備）。"""
    global _GEMINI_CATALOG
    if _GEMINI_CATALOG is None:
        try:
            out = _run_agy(["agy", "models"], capture_output=True, text=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        _GEMINI_CATALOG = [line.split("\t", 1)[0].strip() for line in out.splitlines()
                           if line.startswith(("gemini-", "claude-"))]
    return _GEMINI_CATALOG


def eligible_gemini(slugs: list[str]) -> list[str]:
    out = []
    for slug in slugs:
        m = _GEMINI_SLUG.match(slug)
        if m and (m.group(1) or m.group(2) == "helium") and m.group(2) not in GEMINI_EXCLUDED:
            out.append(slug)
    return out


def _gemini_tier_rank(name: str) -> int:
    """分級排位：未知新非 flash/lite 系列排最高（自動追新），其餘跟 GEMINI_TIER_ORDER。"""
    if name in GEMINI_TIER_ORDER:
        return len(GEMINI_TIER_ORDER) - GEMINI_TIER_ORDER.index(name)
    return len(GEMINI_TIER_ORDER) + 1


def latest_gemini(effort: str, slugs: list[str] | None = None, tier: str | None = None) -> str:
    """最新非 flash／lite 系列（Kelvin 2026-11-25：唔用 Flash）。

    tier 指定時（如 "hydrogen"／"neon"）優先揀嗰個系列最高版本；冇就跟 (版本, 分級) 排最高。
    effort 冇就揀最近嘅。"""
    slugs = gemini_catalog() if slugs is None else slugs
    by_base: dict[tuple, dict[str, str]] = {}
    for slug in slugs:
        m = _GEMINI_SLUG.match(slug)
        if not m or (not m.group(1) and m.group(2) != "helium"):
            continue
        name = m.group(2)
        if name in GEMINI_EXCLUDED:
            continue
        by_base.setdefault((_version(m.group(1)) if m.group(1) else (0,), _gemini_tier_rank(name), name), {})[m.group(3)] = slug
    if not by_base:
        base = ("gemini-helium" if tier == "helium" else f"gemini-4-{tier}") if tier else GEMINI_FALLBACK
        return f"{base}-{effort}"
    if tier:
        tier_keys = [k for k in by_base if k[2] == tier]
        if not tier_keys and tier == "helium":
            tier_keys = [k for k in by_base if k[2] == "hydrogen"]
        if not tier_keys and tier in ("neon", "hydrogen"):
            return f"gemini-4-{tier}-{effort}"  # 指定系列時唔好冒充另一系列
        efforts = by_base[max(tier_keys)] if tier_keys else by_base[max(by_base)]
    else:
        efforts = by_base[max(by_base)]
    if effort in efforts:
        return efforts[effort]
    want = GEMINI_EFFORTS.index(effort) if effort in GEMINI_EFFORTS else 1
    return min(efforts.items(), key=lambda kv: abs(GEMINI_EFFORTS.index(kv[0]) - want))[1]



def role_gemini_model(role: str, effort: str) -> str:
    tier = GEMINI_ROLE_TIER.get(role)
    if tier == "helium":
        # Helium 同 Hydrogen 配額是否共用未知；同一 quota 檔暫記 Helium 冷卻，容許試 Hydrogen。
        helium = latest_gemini(effort, tier="helium")
        if gemini_paused_until(tier="helium") or model_is_bad(helium):
            catalog = gemini_catalog()
            hydrogen = [slug for slug in eligible_gemini(catalog) if _GEMINI_SLUG.match(slug).group(2) == "hydrogen"]
            return latest_gemini(effort, slugs=hydrogen, tier="hydrogen")
        catalog = gemini_catalog()
        if role in ("sprint", "b_write") and catalog and not any(_GEMINI_SLUG.match(x).group(2) == "helium" for x in eligible_gemini(catalog)):
            return latest_gemini(effort, tier="neon")
    return latest_gemini(effort, tier=tier)

def gemini_quota_file(pool: str = "gemini") -> Path:
    return control_root() / ("gemini_quota.json" if pool == "gemini" else "agy3p_quota.json")


def gemini_paused_until(now: float | None = None, path: Path | None = None, pool: str = "gemini", tier: str | None = None) -> float | None:
    now = time.time() if now is None else now
    base = path or gemini_quota_file(pool)
    def read(target, requested):
        try:
            data = json.loads(target.read_text())
            if data.get("tier") and data["tier"] != requested:
                return None
            until = float(data["exhausted_until"])
            return until if until > now else None
        except (OSError, ValueError, KeyError, TypeError):
            return None
    legacy = read(base, tier)
    if legacy:
        return legacy
    if pool != "gemini":
        return None
    if tier:
        return read(base.with_name(f"{base.stem}_{tier}{base.suffix}"), tier)
    pauses = [read(base.with_name(f"{base.stem}_{t}{base.suffix}"), t) for t in ("helium", "hydrogen")]
    return min(pauses) if all(pauses) else None


def _gemini_quota_error(text: str) -> bool:
    t = text.lower()
    return bool(re.search(r"\b429\b", t)) or any(k in t for k in (
        "resource_exhausted", "resource has been exhausted", "quota exceeded", "exceeded your", "rate limit"))


def quota_failure(error: str | None) -> bool:
    """撞額度（Gemini 429、Codex usage limit）唔等於模型壞。"""
    return bool(error) and (_gemini_quota_error(error) or "usage limit" in error.lower())


# ── 額度 ────────────────────────────────────────────────────────────────

@dataclass
class Window:
    used: float
    window_minutes: int
    resets_at: float
    auto_reset: bool = True

    def effective_used(self, now: float) -> float:
        # resets_at 冇值（0）= 唔知幾時重置，當未重置（Sol 2026-11-26：唔好當用咗 0%）
        # agy3p 設 auto_reset=False：reset 時間已過都保留 used，直至有新嘅 /usage 讀數
        return 0.0 if self.auto_reset and 0 < self.resets_at <= now else self.used

    def elapsed_pct(self, now: float) -> float:
        span = self.window_minutes * 60
        if self.resets_at <= 0:
            return 0.0
        left = max(0.0, self.resets_at - now)
        return max(0.0, min(100.0, 100.0 * (1 - left / span))) if span else 0.0


@dataclass
class Limits:
    five_hour: Window | None
    weekly: Window | None
    observed_at: float  # 嗰個 session 檔嘅 mtime


AGY_ROLES = {"agy_opus": ("opus", "high"), "agy_sonnet": ("sonnet", "medium")}

def latest_agy_claude(role: str, slugs=None) -> str:
    family, effort = AGY_ROLES[role]
    pattern = re.compile(r"^claude-" + family + r"-(\d+(?:-\d+)*)-(low|medium|high)$")
    matches = [(tuple(map(int, m.group(1).split("-"))), slug) for slug in (gemini_catalog() if slugs is None else slugs)
               if (m := pattern.match(slug)) and m.group(2) == effort]
    return max(matches)[1] if matches else f"claude-{family}-5-5-{effort}"

def _run_agy(cmd, **kwargs):
    """行 agy 嘅唯一入口。冇網時 agy 續唔到 token 會當未登入，自動開瀏覽器彈 Google 登入頁（2026-12-27 重現）。

    所以：連唔到 Google 就即刻當 OSError；就算中途斷網，背景程式見到嘅 `open` 都係空殼，開唔到瀏覽器。
    真係要重新登入，由 Kelvin 自己喺 Terminal 行 `agy`。
    """
    import socket
    import tempfile
    try:
        socket.create_connection(("oauth2.googleapis.com", 443), 6).close()
    except OSError as exc:
        raise OSError(f"連唔到 Google，唔開 agy：{exc}") from exc
    with tempfile.TemporaryDirectory(prefix="agy_no_browser_") as tmp:
        stub = Path(tmp) / "open"
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ.get('PATH', os.defpath)}"}
        return subprocess.run(cmd, env=env, **kwargs)


def read_agy_usage(runner=None) -> dict | None:
    import tempfile
    if runner is None and "PYTEST_CURRENT_TEST" in os.environ:
        return None
    now = time.time()
    cache = control_root() / "agy_usage_cache.json"
    raw = None
    try:
        cached = json.loads(cache.read_text())
        if 0 <= now - cached["at"] < 600:
            raw = cached["data"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if raw is None:
        if runner is None and "PYTEST_CURRENT_TEST" in os.environ:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="agy_usage_") as tmp:
                proc = (runner or _run_agy)(["agy", "-p", "/usage", "--output-format", "json"], cwd=tmp, capture_output=True, text=True, timeout=60)
            if proc.returncode:
                return None
            raw = json.loads(proc.stdout)
            if raw.get("status") != "SUCCESS":
                return None
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps({"at": now, "data": raw}))
            except OSError:
                pass
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            return None
    pools = {}
    try:
        for group in raw["command"]["data"]["groups"]:
            for bucket in group["buckets"]:
                prefix = bucket["id"].split("-")[0]
                pool = {"gemini": "gemini", "3p": "agy3p"}.get(prefix)
                key = {"weekly": "weekly", "5h": "five_hour"}.get(bucket["window"])
                if not pool or not key:
                    continue
                fraction = float(bucket["remaining_fraction"])
                if not 0 <= fraction <= 1:
                    raise ValueError("額度比例無效")
                reset = _parse_ts(bucket["reset_time"])
                used = 100 * (1 - fraction)
                pools.setdefault(pool, {})[key] = Window(used, 10080 if key == "weekly" else 300, reset,
                                                         auto_reset=(pool != "agy3p"))
        return {k: Limits(v.get("five_hour"), v.get("weekly"), now) for k, v in pools.items()} or None
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None

def agy_unavailable(pool="gemini") -> str | None:
    if not shutil_which("agy"):
        return "agy 唔喺 PATH"
    paused = gemini_paused_until(pool=pool)
    if paused:
        return f"{pool} 額度暫停至 {_fmt_reset(paused)}"
    usage = read_agy_usage() or {}
    state, why = budget_state(usage.get(pool))
    if state == "stop":
        return f"{pool} 停派：{why}"
    return None

def _window(raw: dict | None) -> Window | None:
    if not raw or raw.get("used_percent") is None:
        return None
    return Window(float(raw["used_percent"]), int(raw.get("window_minutes") or 0),
                  float(raw.get("resets_at") or 0))


def read_limits(sessions_dir: Path | None = None, scan: int = 40) -> Limits | None:
    """由最新嘅 Codex session 檔讀最後一個 rate_limits。"""
    sessions_dir = sessions_dir or CODEX_HOME / "sessions"
    try:
        files = sorted(sessions_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for path in files[:scan]:
        last = None
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"rate_limits"' not in line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    found = _find_key(event, "rate_limits")
                    if (isinstance(found, dict) and found.get("primary") is not None
                            and found.get("limit_id") in (None, "codex")):
                        last = found
        except OSError:
            continue
        if last:
            windows = [w for w in (_window(last.get("primary")), _window(last.get("secondary"))) if w]
            five = next((w for w in windows if w.window_minutes <= 600), None)
            week = next((w for w in windows if w.window_minutes > 600), None)
            try:
                return Limits(five, week, path.stat().st_mtime)
            except OSError:
                continue
    return None


def _find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            hit = _find_key(v, key)
            if hit is not None:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _find_key(v, key)
            if hit is not None:
                return hit
    return None


def budget_state(limits: Limits | None, now: float | None = None) -> tuple[str, str]:
    """返回 (state, 原因)。state ∈ normal / tight / stop / unknown。"""
    now = time.time() if now is None else now
    if limits is None:
        return "unknown", "讀唔到 Codex 額度（未有 session 檔）；當 normal 但要細心"
    if limits.five_hour and limits.five_hour.effective_used(now) >= STOP_FIVE_HOUR:
        return "stop", f"5 小時窗 {limits.five_hour.effective_used(now):.0f}% ≥ {STOP_FIVE_HOUR:.0f}%"
    if limits.weekly:
        used = limits.weekly.effective_used(now)
        if used >= STOP_WEEKLY:
            return "stop", f"本週 {used:.0f}% ≥ {STOP_WEEKLY:.0f}%"
        days_left = max(0.0, limits.weekly.resets_at - now) / 86400
        headroom = STOP_WEEKLY - used
        if headroom < TIGHT_PER_DAY * days_left:
            return "tight", (f"本週 {used:.0f}%，剩 {headroom:.0f}pp 要撐 {days_left:.1f} 日"
                             f"（< 每日 {TIGHT_PER_DAY:.0f}pp）")
        return "normal", f"本週 {used:.0f}%，剩 {headroom:.0f}pp 撐 {days_left:.1f} 日"
    return "normal", "只有 5 小時窗資料"


STALE_REFRESH_AFTER = 20 * 60      # 讀數舊過 20 分鐘先考慮刷新
STALE_PROBE_COOLDOWN = 30 * 60     # 每 30 分鐘最多探測一次


def refresh_if_stale(limits: Limits | None, state: str, *, now: float | None = None,
                     runner=None) -> Limits | None:
    """停派中而讀數係舊 session 檔 → 行一次最平探測刷新再讀（Codex 會提早重置額度）。

    原因：2026-12-02 額度提早重置，status 照讀舊 session 檔報 stop，連 run／探測都攔住，
    要人手 `codex exec` 一句先解鎖。探測用 Luna read-only、喺空臨時目錄、冷卻 30 分鐘。
    """
    now = time.time() if now is None else now
    if state != "stop" or limits is None or now - limits.observed_at < STALE_REFRESH_AFTER:
        return limits
    stamp = control_root() / "codex_stale_probe.json"
    try:
        last = json.loads(stamp.read_text(encoding="utf-8")).get("at", 0)
    except (OSError, ValueError, AttributeError):
        last = 0
    if now - float(last or 0) < STALE_PROBE_COOLDOWN:
        return limits
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps({"at": now}), encoding="utf-8")
    except OSError:
        pass
    import tempfile
    try:
        model = latest_model(ROLES["quick"][0])
    except Exception:
        model = None
    cmd = ["codex", "exec", *NO_GUI_ARGS, *(["-m", model] if model else []), "-s", "read-only",
           "--skip-git-repo-check", "reply ok"]
    print("↻ Codex 讀數係舊 session 檔（停派中）—— 行一次最平探測刷新額度", file=sys.stderr)
    try:
        with tempfile.TemporaryDirectory(prefix="codex_refresh_") as tmp:
            (runner or subprocess.run)(cmd, cwd=tmp, capture_output=True, text=True, timeout=180)
    except Exception as exc:  # 探測失敗唔可以令 status／run 死
        print(f"  探測失敗：{exc}", file=sys.stderr)
        return limits
    return read_limits() or limits


def role_allowed(role: str, state: str) -> bool:
    if state == "stop":
        return False
    if state == "tight":
        return role in TIGHT_ROLES
    return True


# ── 分工模式（Kelvin 2026-11-24：按兩邊額度調整 offload 幾多）──────────────
# Claude 嘅額度 Codex 腳本讀唔到；Claude 開工前用 mcp__ccd_session_mgmt__get_usage 睇
# 「Weekly · all models」嘅 percentUsed 同 resetsAt，再傳 `status --claude-weekly --claude-resets`。
CLAUDE_5H_TIGHT = 50
CLAUDE_5H_STOP = 80
CLAUDE_WEEK_SECONDS = 7 * 86400
CLAUDE_AHEAD_PP = 10.0     # Claude 用得快過時間 ≥ 呢個 pp = 盡量 offload
CLAUDE_BEHIND_PP = -20.0   # Claude 慢過時間 ≥ 20pp 而 Codex 又緊 = Claude 自己做多啲
CLAUDE_CRITICAL = 85.0     # Claude 本週 ≥ 呢個 = 連 grunt 都可以 --force（Codex 未 stop 嘅話）
USE_IT_DAYS = 2.0          # Codex 就嚟重置（< 2 日）而剩好多 = 用盡佢
# Kelvin 2026-11-26：Codex 有額度就要多 offload，Opus 慳返做判斷（Codex 得返好少嗰幾日 Opus 燒得好快）。
# Codex 平均每日仲有 ≥ 呢個 pp 可用，而 Claude 唔係明顯有大把（慢過時間 < CLAUDE_SLACK_PP）= offload-max。
CODEX_AMPLE_PER_DAY = 8.0
CLAUDE_SLACK_PP = 15.0

MODES = {
    "offload-max": "Claude 額度緊，或者 Codex 有大把：查詢／掃描／A 級改檔先派 Gemini Pro（Hydrogen／Neon）；重活／shell 派 Terra、覆核派 Astra（Sol 後備，唔開 Opus subagent）；Gemini／Codex 用唔到先用 Sonnet／Haiku subagent；重算圖／回測派 Colab CLI",
    "offload-light": "Claude 緊但 Codex 都緊：日常盡量派 Gemini Pro（quick／chore／scan）或 Colab CLI；Codex 只派 review／quick／chore；Claude 本週 ≥85% 先可以 --force 派 grunt",
    "balanced": "四方均衡（Claude ＋ Codex ＋ Gemini Pro ＋ Colab CLI）：日常查詢／掃描／A 級改檔先派 Gemini Pro；重活／shell 測試派 Terra；B 級覆核派 Astra（Sol 後備，其次 Neon）；重計算／GPU 派 Colab CLI；Opus 做總指揮同判決",
    "keep-claude": "Codex 緊而 Claude 有大把：查詢／掃描先派 Gemini Pro、日常交 Sonnet／Haiku subagent，Opus 做判斷同難嘢，Codex 留畀 Astra review",
    "claude-only": "Codex 停派：查詢／掃描／A 級改檔先派 Gemini Pro（用唔到先交 Haiku／Sonnet），B 級覆核派 Gemini Neon 或 Opus 自己覆核",
    "use-codex": "Codex 用得慢、就嚟重置（唔用就嘥）：日常類 Codex 行先（排喺 Gemini 前）、系列預算放寬；可以加開 Astra 覆核／預審；Opus 照做總指揮",
    "use-claude": "Claude 用得慢、就嚟重置（唔用就嘥）：日常（查詢、改動、feature）交 Sonnet／Haiku subagent 或 Opus 自己做，覆核／設計照派 Sol／Astra 攞獨立意見",
}

COLAB_RESERVE_CU = 1.0  # 唔再留額（Kelvin 2027-01-02，K336）；淨返少過 1 點開唔到機先停
COLAB_MONTHLY_SURPLUS_BALANCE = 60.0
COLAB_MIDMONTH_SURPLUS_BALANCE = 180.0
for _mode in MODES:
    MODES[_mode] += "；回測、walk-forward、消融、大語料統計、ML 訓練同 Blender 預設用 colab_job.py，Colab 用唔到先本機跑"


def read_colab_usage(runner=None) -> dict | None:
    """讀 `colab usage` 剩餘 Compute Units（200 CU/月 Pro 配額）；pytest 下預設唔跑真實 CLI。"""
    if runner is None and "PYTEST_CURRENT_TEST" in os.environ:
        return None
    if runner is None and shutil_which("colab") is None:
        return None
    try:
        proc = (runner or subprocess.run)(["colab", "usage"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    bal = re.search(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)\s*compute units", out, re.I)
    rate = re.search(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)\s*/hr", out, re.I)
    active = re.search(r"Active assignments:\s*(\d+)", out, re.I)
    if not bal:
        return None
    return {
        "balance": float(bal.group(1)),
        "rate_per_hr": float(rate.group(1)) if rate else 0.0,
        "active": int(active.group(1)) if active else 0,
    }


def colab_surplus(usage: dict | None, today=None) -> str | None:
    """月底前仲剩大量 Colab CU → 主動建議 `use-colab` 卸載重計算／消融／Blender／Qwen LLM。"""
    if not usage:
        return None
    bal = float(usage.get("balance") or 0.0)
    if bal >= COLAB_RESERVE_CU:
        return f"Colab 優先（剩 {bal:.1f} CU）"
    return None

# ── 用得慢就多用（Kelvin 2026-11-26）：額度唔止「快用完要慳」，仲有「用得慢、就嚟重置 = 唔用就嘥」──
# 每個池（Codex 7 日窗、Claude 每週）：就嚟重置（≤ SURPLUS_WITHIN_DAYS 日）而剩低嘅夠多，
# 而且用得慢過時間（落後 ≥ SURPLUS_BEHIND_PP）或者已經 < USE_IT_DAYS 日，就當「有餘」。
# 有餘嘅池喺日常類工作排前（幾個池都有餘 = 每日要燒得最多嗰個先），Codex 有餘仲會放寬系列預算。
# Gemini 同 agy 第三方池都按額度速度排序。
SURPLUS_WITHIN_DAYS = 3.0
SURPLUS_BEHIND_PP = 15.0
SURPLUS_RESERVE_PP = 10.0  # 放寬系列預算時，距停派線至少留返呢啲畀 Sol 覆核


@dataclass
class Surplus:
    pool: str          # "codex" / "claude"
    used: float
    elapsed: float     # 窗已過 %
    headroom: float    # 距停派線仲剩幾多 pp
    days_left: float

    @property
    def per_day(self) -> float:
        """要喺重置前用晒，每日要燒幾多 pp —— 越大越急。"""
        return self.headroom / max(self.days_left, 0.25)

    def describe(self) -> str:
        name = "Codex" if self.pool == "codex" else "Claude"
        return (f"{name} {self.days_left:.1f} 日後重置仲剩 {self.headroom:.0f}pp"
                f"（時間過咗 {self.elapsed:.0f}%、只用咗 {self.used:.0f}%），唔用就嘥")


def pool_surplus(pool: str, used: float, resets_at: float, window_seconds: float,
                 now: float, cap: float = STOP_WEEKLY) -> Surplus | None:
    if pool == "agy3p":
        return None
    left = resets_at - now
    if left <= 0 or window_seconds <= 0:
        return None
    days_left = left / 86400
    elapsed = max(0.0, min(100.0, 100.0 * (1 - left / window_seconds)))
    headroom = cap - used
    if days_left > SURPLUS_WITHIN_DAYS or headroom <= 2 * TIGHT_PER_DAY * max(days_left, 0.5):
        return None
    if elapsed - used < SURPLUS_BEHIND_PP and days_left >= USE_IT_DAYS:
        return None
    return Surplus(pool, used, elapsed, headroom, days_left)


def codex_surplus(limits: Limits | None, now: float | None = None) -> Surplus | None:
    now = time.time() if now is None else now
    if not limits or not limits.weekly:
        return None
    if limits.five_hour and limits.five_hour.effective_used(now) >= STOP_FIVE_HOUR:
        return None
    w = limits.weekly
    return pool_surplus("codex", w.effective_used(now), w.resets_at, w.window_minutes * 60, now)


def claude_surplus(used: float | None, resets_at: float | None, now: float | None = None) -> Surplus | None:
    if used is None or not resets_at:
        return None
    now = time.time() if now is None else now
    return pool_surplus("claude", used, resets_at, CLAUDE_WEEK_SECONDS, now, cap=CLAUDE_EXHAUSTED)


SURPLUS_IDEAS = {
    "codex": "Astra 覆核今週入 main 但未經獨立覆核嘅改動；Astra 提早跑審計或者預審排緊嘅大工程；Terra 補測試、清技術債",
    "claude": "Opus 親自做排緊嘅 feature／研究、重新覆核 Hydrogen／Terra 收貨、清 backlog",
}


def claude_pace(used: float, resets_at: float, now: float) -> tuple[float, float]:
    """返回 (已過時間 %, 用量快過時間幾多 pp)。"""
    left = max(0.0, resets_at - now)
    elapsed = max(0.0, min(100.0, 100.0 * (1 - left / CLAUDE_WEEK_SECONDS)))
    return elapsed, used - elapsed


def offload_mode(codex_state: str, codex: Limits | None, claude_used: float,
                 claude_resets_at: float, now: float | None = None,
                 claude_5h: float | None = None, claude_5h_resets_at: float | None = None) -> tuple[str, str]:
    now = time.time() if now is None else now
    elapsed, ahead = claude_pace(claude_used, claude_resets_at, now)
    pace = f"Claude 本週 {claude_used:.0f}%（時間過咗 {elapsed:.0f}%，{ahead:+.0f}pp）"
    if claude_5h is not None:
        remaining = max(0, round((claude_5h_resets_at - now) / 60)) if claude_5h_resets_at else None
        pace += f"；Claude 5 小時窗 {claude_5h:g}%（{f'{remaining} 分鐘後重置' if remaining is not None else '重置時間未知'}）"
        elapsed_5h = max(0.0, min(100.0, 100 * (1 - (claude_5h_resets_at - now) / (5 * 3600)))) if claude_5h_resets_at and claude_5h_resets_at > now else None
        if claude_5h >= CLAUDE_5H_TIGHT or (elapsed_5h is not None and claude_5h - elapsed_5h >= CLAUDE_AHEAD_PP):
            return "offload-max", pace
    if codex_state == "stop":
        return "claude-only", pace
    codex_extra = codex_surplus(codex, now) if codex_state in ("normal", "unknown") else None
    claude_extra = claude_surplus(claude_used, claude_resets_at, now)
    if codex_extra:
        pace += "；" + codex_extra.describe()
    if claude_extra:
        pace += "；" + claude_extra.describe()
    claude_tight = ahead >= CLAUDE_AHEAD_PP or claude_used >= CLAUDE_CRITICAL
    if codex_state == "tight":
        if claude_tight:
            return "offload-light", pace
        if ahead <= CLAUDE_BEHIND_PP:
            return "keep-claude", pace
        return "balanced", pace
    if claude_tight:
        return "offload-max", pace
    if codex_extra and (not claude_extra or codex_extra.per_day >= claude_extra.per_day):
        return "use-codex", pace
    if claude_extra:
        return "use-claude", pace
    if (codex_state == "normal" and codex and codex.weekly and codex.weekly.resets_at > 0
            and -ahead < CLAUDE_SLACK_PP):  # resets_at 冇值 = 唔知，唔好估有大把（Sol 2026-11-26）
        if codex.weekly.resets_at <= now:
            per_day = STOP_WEEKLY / 7  # 讀到嘅窗已重置 = 新窗
        else:  # 下限 6 個鐘：就嚟重置嘅零頭唔當大把（嗰段由 use-codex 處理）
            days_left = max(0.25, (codex.weekly.resets_at - now) / 86400)
            per_day = (STOP_WEEKLY - codex.weekly.effective_used(now)) / days_left
        if per_day >= CODEX_AMPLE_PER_DAY:
            return "offload-max", pace + f"；Codex 平均每日仲有 {per_day:.0f}pp，Opus 慳返做判斷"
    return "balanced", pace


def _parse_ts(text: str) -> float:
    from datetime import datetime
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


# ── 帳 ────────────────────────────────────────────────────────────────

def append_ledger(entry: dict) -> Path | None:
    path = control_root() / LEDGER_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return path
    except OSError:
        return None


def ledger_summary(days: int = 7) -> dict:
    path = control_root() / LEDGER_NAME
    cutoff = time.time() - days * 86400
    out: dict[str, dict[str, int]] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("ts", 0) < cutoff or e.get("type") == "grade":
            continue
        row = out.setdefault(e.get("role", "?"), {"runs": 0, "ok": 0, "input": 0, "output": 0})
        row["runs"] += 1
        row["ok"] += int(e.get("ok", False))
        row["input"] += int(e.get("input_tokens") or 0)
        row["output"] += int(e.get("output_tokens") or 0)
    return out


def _ledger_entries() -> list[dict]:
    try:
        lines = (control_root() / LEDGER_NAME).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def _family_of(model: str | None) -> str | None:
    m = _SLUG.match(model or "")
    return m.group(2) if m else None


def family_spent(limits: Limits | None, entries: list[dict] | None = None) -> dict[str, float] | None:
    """今個 7 日窗按重疊時間分攤讀數增量；舊紀錄沿用原有差額。冇窗資料 = None。"""
    if not limits or not limits.weekly:
        return None
    if time.time() >= limits.weekly.resets_at:
        return {}  # 讀到嘅窗已經重置咗（session 檔舊）：當新窗，唔好用舊數鎖死預算
    start = limits.weekly.resets_at - limits.weekly.window_minutes * 60
    out: dict[str, float] = {}
    intervals = []
    samples = []
    for e in _ledger_entries() if entries is None else entries:
        if e.get("type") == "grade" or e.get("ts", 0) < start or e.get("weekly_pp") is None:
            continue
        fam = _family_of(e.get("model"))
        if not fam:
            continue
        observation = e.get("weekly_observation")
        if observation and abs(observation["resets_at"] - limits.weekly.resets_at) < 3600:
            begin, end = observation["start"], observation["end"]
            if end > begin:
                intervals.append((begin, end, fam))
                samples.extend(((begin, observation["before"]), (end, observation["after"])))
                continue
        # 舊紀錄冇讀數時間，無法可靠重算。
        out[fam] = out.get(fam, 0.0) + max(0.0, float(e["weekly_pp"]))
    # 同一時間可能有多個讀數；先合併，避免零長度段吞掉增量。
    readings = {}
    for timestamp, value in samples:
        readings[timestamp] = max(readings.get(timestamp, value), value)
    samples = sorted(readings.items())
    high_water = samples[0][1] if samples else 0.0
    for (left, _), (right, after) in zip(samples, samples[1:]):
        delta = max(0.0, after - high_water)
        high_water = max(high_water, after)
        overlaps = [(fam, max(0.0, min(end, right) - max(begin, left)))
                    for begin, end, fam in intervals]
        total = sum(duration for _, duration in overlaps)
        if total:
            for fam, duration in overlaps:
                if duration:
                    out[fam] = out.get(fam, 0.0) + delta * duration / total

    return out


def over_budget(family: str, limits: Limits | None, entries: list[dict] | None = None) -> str | None:
    cap = FAMILY_BUDGET_PP.get(family)
    extra = codex_surplus(limits) if cap is not None else None
    if extra and (family == "sol" or extra.headroom > SURPLUS_RESERVE_PP):
        return None  # 就嚟重置仲剩好多：系列預算放寬（窗重置就冇咗）；停派線照守，Sol 以外要留返 reserve
    spent = family_spent(limits, entries)
    if cap is None or spent is None:
        return None
    used = spent.get(family, 0.0)
    return f"{family.title()} 今週已用 {used:.1f}pp ≥ 預算 {cap:.0f}pp" if used >= cap else None


GRADES = ("accepted", "rework", "redo")


def grade_summary(days: int = 14, entries: list[dict] | None = None) -> dict[str, dict[str, int]]:
    """按模型計收貨評分：grade 記錄經 thread_id 或 run_ts 對返 run 嘅模型。"""
    entries = _ledger_entries() if entries is None else entries
    cutoff = time.time() - days * 86400
    runs_by_ts: dict = {}
    runs_by_thread: dict = {}
    for e in entries:
        if e.get("type") != "grade":
            runs_by_ts.setdefault(e.get("ts"), []).append(e)
            if e.get("thread_id"):
                runs_by_thread[e["thread_id"]] = e
    latest: dict = {}
    for e in entries:  # 同一次 run 評咗幾次，只計最後一次
        if e.get("type") == "grade" and e.get("ts", 0) >= cutoff:
            tid = e.get("thread_id")
            if tid:
                key: tuple = ("thread", tid)
            else:
                cands = runs_by_ts.get(e.get("run_ts")) or []
                if len(cands) == 1 and cands[0].get("thread_id"):
                    key = ("thread", cands[0]["thread_id"])
                elif len(cands) > 1 and e.get("title"):
                    key = ("ts_title", e.get("run_ts"), e.get("title"))
                else:
                    key = ("ts", e.get("run_ts"))
            latest[key] = e
    out: dict[str, dict[str, int]] = {}
    for e in latest.values():
        run = runs_by_thread.get(e["thread_id"]) if e.get("thread_id") else None
        if run is None:
            cands = runs_by_ts.get(e.get("run_ts")) or []
            run = cands[-1] if cands else None
        model = e.get("model") or (run or {}).get("model") or "?"
        row = out.setdefault(model, {})
        row[e["grade"]] = row.get(e["grade"], 0) + 1
    return out


def _format_grade_collision(ts_label, candidates: list[dict], *, reason: str) -> str:
    lines = [f"⛔ ts={ts_label} 有 {len(candidates)} 個 run {reason}，請貼完整 ts 或改用 --thread："]
    for c in candidates:
        tid = c.get("thread_id") or "(無)"
        title = c.get("title") or "(無)"
        lines.append(
            f"  - thread_id={tid} | title={title} | role={c.get('role') or '?'} "
            f"| model={c.get('model') or '?'} | ts={c.get('ts')}"
        )
    return "\n".join(lines)


def cmd_grade(args) -> int:
    run_arg = getattr(args, "run", None)
    thread_arg = getattr(args, "thread", None)
    title_arg = getattr(args, "title", None)
    selectors = [name for name, val in (("--run", run_arg), ("--thread", thread_arg), ("--title", title_arg))
                 if val is not None]
    if len(selectors) > 1:
        print(f"⛔ --run、--thread、--title 只准揀一個（畀咗：{'、'.join(selectors)}）", file=sys.stderr)
        return 2

    entries = _ledger_entries()
    all_runs = [e for e in entries if e.get("type") != "grade"]
    runs = [e for e in all_runs if e.get("ok")]
    if not runs:
        print("⛔ 記帳入面冇成功嘅 run 可以評", file=sys.stderr)
        return 2

    if thread_arg is not None:
        if not thread_arg.strip():
            print("⛔ --thread 唔可以係空", file=sys.stderr)
            return 2
        matches = [e for e in runs if e.get("thread_id") == thread_arg]
        if not matches:
            print(f"⛔ 搵唔到 thread_id={thread_arg} 嘅成功 run", file=sys.stderr)
            return 2
        if len(matches) > 1:
            print(f"⛔ thread_id={thread_arg} 有 {len(matches)} 個 run 重複", file=sys.stderr)
            return 2
        target = matches[0]
    elif title_arg is not None:
        if not title_arg.strip():
            print("⛔ --title 唔可以係空", file=sys.stderr)
            return 2
        matches = [e for e in runs if e.get("title") == title_arg]
        if not matches:
            print(f"⛔ 搵唔到 title=「{title_arg}」嘅成功 run", file=sys.stderr)
            return 2
        target = max(enumerate(matches), key=lambda p: (float(p[1].get("ts") or 0), p[0]))[1]
    else:
        if run_arg in (None, "last"):
            target = runs[-1]
        else:
            try:
                ts = float(run_arg)
            except ValueError:
                print("⛔ --run 要係 run 嘅 ts（status --json 或者記帳入面）或者 last", file=sys.stderr)
                return 2
            # 揀最接近嗰個：並行開嘅 run ts 可以只差 0.0002 秒（2026-11-30 評錯人）。
            near = sorted((abs(float(e.get("ts", 0)) - ts), i) for i, e in enumerate(runs))
            near = [(d, i) for d, i in near if d < 1e-3]
            target = runs[near[0][1]] if near else None
            exact = [i for d, i in near if d <= 1e-9]
            if len(exact) > 1 or (len(near) > 1 and near[0][0] > 1e-9):
                print(_format_grade_collision(run_arg, [runs[i] for _, i in near], reason="重複或太接近"),
                      file=sys.stderr)
                return 2
            if target is None:
                print(f"⛔ 搵唔到 ts={run_arg} 嘅 run", file=sys.stderr)
                return 2
        dups = [e for e in all_runs if e.get("ts") == target.get("ts")]
        if len(dups) > 1:
            print(_format_grade_collision(target.get("ts"), dups, reason="重複"), file=sys.stderr)
            return 2

    entry = {
        "type": "grade",
        "ts": time.time(),
        "run_ts": target["ts"],
        "grade": args.grade,
        "note": args.note or "",
        "model": target.get("model"),
        "role": target.get("role"),
    }
    if target.get("thread_id"):
        entry["thread_id"] = target["thread_id"]
    if target.get("title"):
        entry["title"] = target["title"]
    if append_ledger(entry) is None:
        print("⛔ 記帳寫唔到", file=sys.stderr)
        return 1
    print(f"已評：{target.get('role')}（{target.get('model')}）「{target.get('title') or ''}」→ {args.grade}")
    return 0


# ── 命令 ────────────────────────────────────────────────────────────────

def _fmt_reset(ts: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts > 0 else "未知"


def cmd_status(args) -> int:
    limits = read_limits()
    state, why = budget_state(limits)
    limits = refresh_if_stale(limits, state)
    state, why = budget_state(limits)
    print(f"Codex 狀態：{state} —— {why}")
    if limits:
        for name, w in (("5 小時窗", limits.five_hour), ("7 日窗", limits.weekly)):
            if w:
                print(f"  {name}：用咗 {w.effective_used(time.time()):.0f}%，{_fmt_reset(w.resets_at)} 重置")
        age_h = (time.time() - limits.observed_at) / 3600
        print(f"  （讀自 {age_h:.1f} 個鐘前嘅 session 檔）")
    agy_usage = read_agy_usage() or {}
    for pool in ("gemini", "agy3p"):
        lim = agy_usage.get(pool)
        if lim is None:
            print(f"{pool} 狀態：unknown —— 讀唔到額度")
            continue
        state_pool, reason = budget_state(lim)
        print(f"{pool} 狀態：{state_pool} —— {reason}")
        for name, w in (("週", lim.weekly), ("5 小時", lim.five_hour)):
            if w:
                elapsed = f"{w.elapsed_pct(time.time()):.1f}%" if w.resets_at > 0 else "未知"
                print(f"  {name}：用咗 {w.effective_used(time.time()):.1f}%，時間過咗 {elapsed}，{_fmt_reset(w.resets_at)} 重置")
    print("agy3p 細池：只做少於 50k token 嘅任務")
    print("Helium／Hydrogen 是否共用額度：未知；暫用 Gemini 共用 quota 記錄，Helium 429 先試 Hydrogen。")
    print("角色 → 模型：")
    for role, (family, effort, sandbox) in ROLES.items():
        mark = "✓" if role_allowed(role, state) else "✗"
        print(f"  {mark} {role:<6} {latest_model(family):<16} effort={effort:<6} {sandbox}")
    paused = gemini_paused_until()
    print("Gemini（agy）：" + (f"⛔ 額度用完，{_fmt_reset(paused)} 之後再試" if paused else "✓ 可派（撞 429 先按重置時間停派）"))
    for role, (effort, write) in GEMINI_ROLES.items():
        mark = "✗" if paused else "✓"
        fb_role = GEMINI_FALLBACK_ROLE.get(role)
        fb = f"（停派時退返 Codex {fb_role}＝{ROLES[fb_role][0].title()}）" if fb_role else ""
        print(f"  {mark} {role:<8} {role_gemini_model(role, effort):<26} {'寫入' if write else '唯讀'}{fb}")
    colab = read_colab_usage()
    if colab is not None:
        print(f"Colab CLI：✓ Colab 優先（剩 {colab['balance']:.1f} CU）（rate {colab['rate_per_hr']:.2f}/hr，active={colab['active']}）")
        if cs := colab_surplus(colab):
            print(f"  💡 {cs}")
    elif shutil_which("colab"):
        print("Colab CLI：✓ 已安裝（`colab usage` 暫讀唔到）")
    else:
        print("Colab CLI：✗ 未安裝")
    spent = family_spent(limits)
    if spent is not None:
        print("Codex 每週預算（pp，重疊時間分攤估算；舊紀錄沿用舊算法）：" + "，".join(
            f"{fam.title()} {spent.get(fam, 0.0):.1f}/{cap:.0f}" for fam, cap in FAMILY_BUDGET_PP.items()))
    grades = grade_summary()
    if grades:
        print("收貨率（近 14 日，Claude 收貨時評）：")
        for model, g in sorted(grades.items()):
            total = sum(g.values())
            print(f"  {model:<26} 收貨 {g.get('accepted', 0)}／要改 {g.get('rework', 0)}／重做 {g.get('redo', 0)}"
                  f"（收貨率 {100 * g.get('accepted', 0) / total:.0f}%）")
    summary = ledger_summary()
    if summary:
        print("近 7 日委派：")
        for role, row in sorted(summary.items()):
            print(f"  {role:<6} {row['runs']} 次（成功 {row['ok']}），"
                  f"input {row['input']:,} / output {row['output']:,} tokens")
    out = {"state": state, "reason": why, "colab": colab, "colab_surplus": colab_surplus(colab)}
    if args.claude_weekly is not None and args.claude_resets:
        mode, pace = offload_mode(state, limits, args.claude_weekly, _parse_ts(args.claude_resets),
                                  claude_5h=args.claude_5h, claude_5h_resets_at=_parse_ts(args.claude_5h_resets) if args.claude_5h_resets else None)
        print(f"分工模式：{mode} —— {pace}")
        print(f"  {MODES[mode]}")
        extras = [x for x in (codex_surplus(limits) if state in ("normal", "unknown") else None,
                              claude_surplus(args.claude_weekly, _parse_ts(args.claude_resets))) if x]
        for x in sorted(extras, key=lambda x: -x.per_day):
            print(f"  💡 {x.describe()}（每日要燒 {x.per_day:.0f}pp）—— 可以加做：{SURPLUS_IDEAS[x.pool]}")
        out.update(mode=mode, pace=pace, surplus=[x.pool for x in extras])
    else:
        print("分工模式：未計（加 --claude-weekly <%> --claude-resets <ISO> ，數字由 get_usage 嚟）")
        if state in ("normal", "unknown") and (x := codex_surplus(limits)):
            print(f"  💡 {x.describe()} —— 可以加做：{SURPLUS_IDEAS['codex']}")
    if getattr(args, "orchestrator", "claude") == "gemini":
        print("總指揮模式：Gemini Orchestrator / Neon（B 級獨立覆核先用 Codex Astra，次選 Sol，再選 Opus）")
        out["orchestrator"] = "gemini"
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    return 0


# Codex workspace-write 會將 writable root 入面嘅 `.agents`、`.claude`、`.git` 設成唯讀
# （2026-11-24 實測：Terra 寫唔到 .agents/scripts/tests）。我哋大部分 code 喺 `.agents`，
# 所以寫入角色要用 --add-dir 開返呢兩個；`.git` 保持唯讀 = Codex commit 唔到，正合規矩。
WRITABLE_DOT_DIRS = (".agents", ".claude")


# ── 模型健康（Kelvin 2026-11-25：模型唔正常要 Telegram；出新型號要講）──────────────
REPO_ROOT = Path(__file__).resolve().parents[2]
HEALTH_FAIL_STREAK = 2  # 同一個模型連續失敗幾多次先報


def health_file() -> Path:
    return control_root() / "model_health.json"


def _load_health() -> dict:
    try:
        d = json.loads(health_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def update_health(mutate) -> dict:
    """健康狀態唯一寫入口：攞鎖 → 重讀 → mutate 只改自己嘅鍵 → 原子寫（唯一 tmp＋fsync＋rename）。

    唔再「讀咗成份 → 等通知 → 寫返成份」：嗰樣會蓋走其他程序喺中間加嘅模型（K221 覆核甲 2）。
    寫唔到唔會令委派失敗，但會印警告，唔再靜靜吞。回傳寫入後嘅狀態。"""
    import fcntl
    import tempfile
    path = health_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_name(path.name + ".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                state = {}
            if not isinstance(state, dict):
                raise ValueError("健康帳格式錯誤")
            mutate(state)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(state, fh, ensure_ascii=False, indent=2)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return state
    except (OSError, ValueError) as exc:
        print(f"⚠️ 模型健康狀態寫唔到：{exc}", file=sys.stderr)
        return _load_health()


class BadModel(str):
    """用唔得嘅原因係模型壞咗，唔係冇額度。"""


def model_is_bad(model: str) -> str | None:
    v = _load_health().get("models", {}).get(model, {})
    return BadModel(f"{model} 標咗唔正常（{v.get('error', '')[:60]}）") if v.get("status") == "bad" else None


def _alerts_disabled() -> bool:
    return os.environ.get("WC_DELEGATE_ALERTS") == "0" or "PYTEST_CURRENT_TEST" in os.environ


def _telegram():
    path = str(REPO_ROOT / ".agents" / "skills" / "shared_racing" / "scripts")
    if path not in sys.path:
        sys.path.insert(0, path)
    import racing_telegram
    return racing_telegram


def alert(text: str) -> bool:
    """一次性 Telegram primary（只畀 Kelvin），冇防重。要防重嘅一律用 _notify(key, …)。
    測試同 WC_DELEGATE_ALERTS=0 唔發；發唔到唔會令委派失敗。"""
    if _alerts_disabled():
        print(f"[alert 未發] {text}", file=sys.stderr)
        return False
    try:
        T = _telegram()
        return T.confirmed_sent(T.send_message(text, audience="primary"))
    except Exception as exc:
        print(f"⚠️ Telegram 發唔到：{exc}", file=sys.stderr)
        return False


def _notify(key: str, text: str, *, legacy_sent: bool = False) -> str:
    """防重通知：經共用 notify_once，回傳 sent／pending／unsent。
    停用（測試、WC_DELEGATE_ALERTS=0）當 unsent：唔寫狀態，下次照補。"""
    if _alerts_disabled():
        print(f"[alert 未發] {text}", file=sys.stderr)
        return "unsent"
    try:
        return _telegram().notify_once(key, text, audience="primary", state_dir=control_root() / "notify_once",
                                       legacy_sent=legacy_sent)
    except Exception as exc:  # 狀態檔都寫唔到：唔知有冇發，當 pending 唔好即刻重試
        print(f"⚠️ Telegram 通知狀態出錯：{exc}", file=sys.stderr)
        return "pending"


def _incident_key(model: str, record: dict) -> str:
    """一次故障一個通知 key；舊紀錄冇 alert_key 就用 since 補返（同一次故障 key 唔變）。"""
    return record.get("alert_key") or f"delegate-model-bad:{model}:{int(float(record.get('since') or 0))}"


def _legacy_sent(record: dict) -> bool:
    """舊版 alerted 欄：True（已發）或者 "unconfirmed"（上一版待核對）一律當已發，避免重發。"""
    return record.get("alerted") is True or record.get("alerted") == "unconfirmed"


def _record_alert(model: str, key: str, status: str) -> None:
    """通知完先寫結果；只改返同一次故障（alert_key 對得上）嘅 alerted，其他鍵唔郁。"""
    def mutate(state):
        rec = state.get("models", {}).get(model)
        if isinstance(rec, dict) and rec.get("status") == "bad" and _incident_key(model, rec) == key:
            rec["alert_key"] = key
            # 舊版「已發」標記要等共用通知帳確認 sent 先換走；遷移時停用／寫帳失敗就保留，
            # 否則舊標記冇咗，下次會當未發再發一次
            if status == "sent" or not _legacy_sent(rec):
                rec["alerted"] = status
    update_health(mutate)


def _flush_recoveries() -> None:
    """補發／發送恢復通知：健康帳 ok 紀錄帶 recovery_key 就係未確認送達。
    只有 sent 先清標記；unsent 下次再試，pending 保留等人手核實（共用通知帳唔會重發）。"""
    pending: dict[str, str] = {}
    models = _load_health().get("models", {})
    for rec in models.values():
        if (isinstance(rec, dict) and rec.get("status") == "ok"
                and isinstance(rec.get("recovery_key"), str) and isinstance(rec.get("recovery_text"), str)):
            pending[rec["recovery_key"]] = rec["recovery_text"]
    for key, text in pending.items():
        models = _load_health().get("models", {})
        if not any(isinstance(rec, dict) and rec.get("status") == "ok"
                   and rec.get("recovery_key") == key and rec.get("recovery_text") == text
                   for rec in models.values()):
            continue
        # 舊版探測將多個故障合併；任何成員已再壞，舊訊息就不能發。
        if key.startswith("delegate-probe-ok:"):
            members = key[len("delegate-probe-ok:"):].split("|")
            if any(not any(part.startswith(m + ":")
                               and rec.get("status") == "ok" and rec.get("recovery_key") == key
                               for m, rec in models.items() if isinstance(rec, dict)) for part in members):
                continue
        if _notify(key, text) != "sent":
            continue

        def clear(state, key=key):
            for rec in state.get("models", {}).values():
                if isinstance(rec, dict) and rec.get("status") == "ok" and rec.get("recovery_key") == key:
                    rec.pop("recovery_key", None)
                    rec.pop("recovery_text", None)
        update_health(clear)


_CALLER_FAULT = ("headless mode cannot prompt", "被拒動作", "auto-denied")


def caller_fault(error: str | None) -> bool:
    """唔關模型事嘅失敗：brief 叫佢做冇權做嘅嘢（2026-11-26 誤報），或者撞額度。"""
    return quota_failure(error) or (bool(error) and any(k in error for k in _CALLER_FAULT))


def note_run_health(model: str, ok: bool, error: str | None, entries: list[dict] | None = None,
                    fault: bool | None = None, suppress_notification: bool = False) -> None:
    """每次委派之後：同一個模型連續 HEALTH_FAIL_STREAK 次失敗 → 報一次；之後成功 → 報恢復。
    權限被拒同撞額度（caller_fault）唔計：唔當失敗、亦唔打斷連續失敗。"""
    if os.environ.get("WC_SKIP_RUN_HEALTH") == "1":  # 健康探測自己處理結果
        return
    if not ok and (caller_fault(error) if fault is None else fault):
        return
    entries = _ledger_entries() if entries is None else entries
    runs = [e for e in entries if e.get("type") != "grade" and e.get("model") == model
            and not (not e.get("ok") and e.get("caller_fault", caller_fault(e.get("error"))))]
    recent = runs[-HEALTH_FAIL_STREAK:]
    if not ok and len(recent) >= HEALTH_FAIL_STREAK and not any(e.get("ok") for e in recent):
        incident: dict = {}

        def mark_bad(state):
            # 鎖內重讀：已經係 bad 就沿用同一次故障（同一個 key），唔會兩個程序各開一次
            models = state.setdefault("models", {})
            rec = models.get(model)
            if not (isinstance(rec, dict) and rec.get("status") == "bad"):
                now = time.time()
                import uuid
                rec = {"status": "bad", "since": now, "error": (error or "")[:300],
                       "alert_key": f"delegate-model-bad:{model}:{uuid.uuid4().hex}", "alerted": "unsent"}
                models[model] = rec
            incident.update(key=_incident_key(model, rec), alerted=rec.get("alerted"),
                            legacy=_legacy_sent(rec))
        saved = update_health(mark_bad).get("models", {}).get(model)
        written = (bool(incident) and isinstance(saved, dict) and saved.get("status") == "bad"
                   and _incident_key(model, saved) == incident["key"])
        if not written or suppress_notification or incident.get("alerted") == "sent":
            return   # 健康帳寫唔到（incident 冇落帳）就唔發：冇得記結果，下次新 key 會重發
        status = _notify(incident["key"],
                         f"⚠️ 委派模型唔正常：{model} 連續 {HEALTH_FAIL_STREAK} 次失敗\n最後錯誤：{(error or '冇輸出')[:300]}\n"
                         "Claude 派工會跳過佢、改派後備或者自己做；每朝探測會再試。",
                         legacy_sent=incident["legacy"])
        _record_alert(model, incident["key"], status)
    elif ok:
        recovered: dict = {}

        def mark_ok(state):
            models = state.setdefault("models", {})
            rec = models.get(model)
            if isinstance(rec, dict) and rec.get("status") == "bad":
                recovered["key"] = _incident_key(model, rec)
                # 恢復通知用返故障 key 做身份：同一次故障只報一次恢復；標記留低直至確認 sent
                models[model] = {"status": "ok", "since": time.time(),
                                 "recovery_key": f"delegate-model-ok:{model}:{recovered['key']}",
                                 "recovery_text": f"✅ 委派模型已恢復：{model}"}
        if _load_health().get("models", {}).get(model, {}).get("status") == "bad":
            update_health(mark_ok)
        _flush_recoveries()


VERSION_CHECK_EVERY = 6 * 3600


def check_model_versions(today: str | None = None, force: bool = False) -> list[str]:
    """揀到嘅最新型號同上次唔同 → 報「已自動轉用」；讀唔到目錄（用緊後備型號）→ 每日報一次。
    派工時最多每 6 個鐘查一次（讀目錄要幾秒）；探測子程序設 WC_SKIP_VERSION_CHECK=1。"""
    if os.environ.get("WC_SKIP_VERSION_CHECK") == "1":
        return []
    today = today or time.strftime("%Y-%m-%d")
    state = _load_health()
    if not force and time.time() - float(state.get("version_checked_at") or 0) < VERSION_CHECK_EVERY:
        return []
    current = {fam: latest_model(fam) for fam in FALLBACK_MODELS}
    if gemini_unavailable() is None or gemini_catalog():
        current["gemini"] = latest_gemini("high").rsplit("-", 1)[0]
    missing = []
    if not model_catalog():
        missing.append("Codex（`codex debug models` 同 cache 都讀唔到）")
    if shutil_which("agy"):
        cat = gemini_catalog()
        if not cat:
            missing.append("Gemini（`agy models` 讀唔到）")
        elif not eligible_gemini(cat):
            missing.append("Gemini（目錄得 Flash／Lite，冇合格型號）")
    msgs = []

    def record_versions(s):
        s["version_checked_at"] = time.time()
        # 實際型號、世代同待發通知一次寫入，斷電後仍沿用同一個 key。
        # 待發通知只記「由邊個型號轉走」同發現時間；「轉咗去邊個」發送時先由 latest 攞，
        # 補發舊通知都唔會報一個已經被取代嘅型號（覆核甲 2：6.3→6.2 補發時其實已經返 6.3）。
        latest = s.setdefault("latest", {})
        changed = {fam: (latest.get(fam), slug) for fam, slug in current.items()
                   if latest.get(fam) != slug}
        reported = {fam: pair for fam, pair in changed.items() if pair[0]}
        if reported:
            generation = int(s.get("version_generation", 0)) + 1
            key = f"delegate-version:{generation}:" + "|".join(
                f"{fam}:{old}>{slug}" for fam, (old, slug) in sorted(reported.items()))
            s.setdefault("version_notices", {})[key] = {
                "from": {fam: old for fam, (old, _slug) in reported.items()}, "at": time.time()}
            s["version_generation"] = generation
            msgs.extend(f"🔄 {fam.title()}：{old} → {slug}（已自動轉用）"
                        for fam, (old, slug) in sorted(reported.items()))
        latest.update({fam: slug for fam, (_old, slug) in changed.items()})

    saved = update_health(record_versions)
    if any(saved.get("latest", {}).get(fam) != slug for fam, slug in current.items()):
        return []  # 健康帳未記低目前型號，唔可以用舊帳補發
    for key, notice in list(saved.get("version_notices", {}).items()):
        text = _version_notice_text(notice, saved.get("latest", {}))
        if text is None or _notify(key, text) == "sent":
            # text 係 None＝轉咗返原本型號，冇嘢要報；直接清走
            def clear_notice(s, key=key):
                s.get("version_notices", {}).pop(key, None)
            update_health(clear_notice)
    # 讀唔到目錄：每日一個 key；已發／待核對先唔再出，確定未送出同日會再試
    if missing:
        key = f"delegate-catalog:{today}"
        text = "⚠️ 讀唔到型號目錄，用緊寫死嘅後備型號（可能過時）：" + "；".join(missing)
        status = _telegram_status(key)
        if status is None and state.get("catalog_alert_day") == today:
            _notify(key, "委派模型更新\n" + text, legacy_sent=True)   # 舊版防重日期＝當已發，只登記唔發
        elif status not in ("sent", "pending"):
            msgs.append(text)
            _notify(key, "委派模型更新\n" + text)
    return msgs


def _version_notice_text(notice, latest: dict) -> str | None:
    """待發型號通知嘅文字：舊型號 → 目前型號（latest）。全部已經轉返原本型號＝None（唔使報）。
    補發（發現時間同而家唔同日）會註明原本發現時間，免得當成新事。"""
    if isinstance(notice, list):   # 上一版未 commit 嘅格式：只有文字行，冇得重算，附上目前型號
        current = "、".join(f"{fam.title()} {slug}" for fam, slug in sorted(latest.items()))
        return "委派模型更新\n" + "\n".join(map(str, notice)) + (f"\n目前使用：{current}" if current else "")
    if not isinstance(notice, dict) or not isinstance(notice.get("from"), dict):
        return None
    lines = [f"🔄 {fam.title()}：{old} → {latest[fam]}（已自動轉用）"
             for fam, old in sorted(notice["from"].items()) if latest.get(fam) and latest[fam] != old]
    if not lines:
        return None
    try:
        found = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(notice.get("at"))))
    except (TypeError, ValueError):
        found = ""
    head = "委派模型更新" + (f"（{found} 發現）" if found and found[:10] != time.strftime("%Y-%m-%d") else "")
    return head + "\n" + "\n".join(lines)


def _telegram_status(key: str) -> str | None:
    try:
        return _telegram().notice_status(key, state_dir=control_root() / "notify_once")
    except Exception:
        return None


def shutil_which(name: str) -> str | None:
    import shutil
    return shutil.which(name)


PROBES = [  # (標籤, run 參數)：每日一次，最平設定
    ("Luna", ["quick", "--provider", "codex", "--effort", "low"]),
    ("Terra", ["grunt", "--effort", "low"]),
    ("Sol", ["review_sol", "--effort", "low"]),
    ("Astra", ["design", "--effort", "low"]),
    ("Hydrogen", ["quick", "--provider", "gemini", "--effort", "low"]),
    ("Helium", ["quick", "--provider", "gemini", "--effort", "low"]),
    ("Neon", ["quick", "--provider", "gemini", "--effort", "low"]),
    ("agy Opus", ["agy_opus", "--provider", "agy"]),
    ("agy Sonnet", ["agy_sonnet", "--provider", "agy"]),
]


def _model_base(model: str) -> str:
    """Gemini slug 去走 effort；探測只用最平 effort，恢復就要認返同一個模型嘅其他 effort。"""
    m = _GEMINI_SLUG.match(model)
    return model[:m.start(3)] if m else model


CLAUDE_LOGIN_WARN_DAYS = 7


def check_claude_login(now: float | None = None) -> str:
    """Claude 登出咗（或者 7 日內過期）就提 Kelvin；每日探測跑一次。回傳 ok／expiring／logged_out／unknown。

    Claude 登入淨係 Kelvin 自己做得到。斷咗嘅話 Telegram 對答、AI 覆盤後備、自動維修都會靜靜停。
    """
    import getpass
    from datetime import datetime
    now = time.time() if now is None else now
    exe = shutil_which("claude")
    if not exe:
        print("  Claude    搵唔到 claude CLI，驗唔到登入")
        return "unknown"
    env = {**os.environ, "USER": os.environ.get("USER") or getpass.getuser()}  # 冇 USER 會讀唔到鑰匙圈，誤報登出
    try:
        proc = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=60, env=env)
        data = json.loads(proc.stdout)
        logged_in = data["loggedIn"]
        if not isinstance(logged_in, bool):
            raise ValueError("loggedIn 唔係布林值")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        print(f"  Claude    讀唔到登入狀態：{type(exc).__name__}")
        return "unknown"
    if logged_in is False:
        alert("🔑 Claude 已經登出\nTelegram 對答、AI 覆盤後備同自動維修會停，要你本人登入一次："
              "\n喺部 Mac 開 Terminal 打 claude，跟畫面登入。")
        return "logged_out"
    try:
        days = (datetime.fromisoformat(str(data["loginExpiresAt"]).replace("Z", "+00:00")).timestamp() - now) / 86400
    except (KeyError, ValueError):
        days = None
    if days is not None and days <= CLAUDE_LOGIN_WARN_DAYS:
        alert(f"🔑 Claude 登入仲有約 {max(0, int(days))} 日過期\n過咗期 Telegram 對答同自動維修會停。"
              "\n得閒喺部 Mac 開 Terminal 打 claude，入去打 /login 重新登入一次。")
        return "expiring"
    print("  Claude    ok" + (f"（登入仲有 {int(days)} 日）" if days is not None else ""))
    return "ok"


def cmd_health(args) -> int:
    if not args.probe:
        state = _load_health()
        bad = {m: v for m, v in state.get("models", {}).items() if v.get("status") == "bad"}
        print("模型健康：" + ("全部正常" if not bad else "；".join(f"{m} ⚠️ {v.get('error', '')[:80]}" for m, v in bad.items())))
        for fam, slug in state.get("latest", {}).items():
            print(f"  {fam:<8} {slug}")
        return 0
    try:
        check_claude_login()
    except Exception as exc:  # 登入檢查出錯唔可以拖冧模型探測
        print(f"⚠️ Claude 登入檢查失敗：{type(exc).__name__}", file=sys.stderr)
    msgs = check_model_versions(force=True)
    results = _probe_once()
    failed = [r for r in results if r["status"] == "failed"]
    tried = [r for r in results if r["status"] != "skipped"]
    environment = bool(tried) and len(failed) == len(tried) and len(tried) > 1
    if environment:
        # 全部同時失敗 = 多數係部機閒置／休眠、網絡斷（2026-11-25 16:15 實測五個一齊逾時，之後即刻正常）
        print(f"  全部同時失敗，{PROBE_RETRY_WAIT // 60} 分鐘後重試一次…")
        time.sleep(PROBE_RETRY_WAIT)
        results = _probe_once()
        failed = [r for r in results if r["status"] == "failed"]
        tried = [r for r in results if r["status"] != "skipped"]
        environment = bool(tried) and len(failed) == len(tried) and len(tried) > 1
    out = control_root() / "model_probe"
    out.mkdir(parents=True, exist_ok=True)
    (out / "latest.json").write_text(json.dumps({"ts": time.time(), "results": results,
                                                 "status": "failed" if failed else "succeeded",
                                                 "environment_failure": environment},
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    if environment:
        alert("⚠️ 每日模型探測：所有模型同時失敗（重試咗一次都係咁）\n多數係部機休眠／網絡問題，唔係模型本身。"
              "\n如果持續，Claude 派工都會失敗 —— 請睇吓部 Mac 有冇瞓咗或者斷網。")
        return 1
    # 個別模型：探測自己標記壞／恢復（子程序唔經 note_run_health，免得探測＋重試當連續失敗洗版）
    today = time.strftime("%Y-%m-%d")
    probe_identity = {}

    def apply_probe(state):
        # 鎖內重讀，只改今次探測到嘅模型；已經 bad 嘅保留原本故障身份（alert_key／alerted）。
        # 探測通知 key＝今日＋每個故障模型嘅開始時間：同一班故障同日重跑 key 唔變（唔重發）；
        # 中間任何入口（探測或者一般委派）將模型標返 ok，再壞就係新 since＝新 key，會再報（覆核甲 4）。
        models = state.setdefault("models", {})
        now = time.time()
        new_bad = []
        for r in results:
            model = r.get("slug")
            if not model:
                continue
            rec = models.get(model)
            was_bad = isinstance(rec, dict) and rec.get("status") == "bad"
            if r["status"] == "failed":
                if was_bad:
                    rec["error"] = r["detail"][:300]
                else:
                    models[model] = {"status": "bad", "since": now, "error": r["detail"][:300], "alerted": "unsent"}
                    new_bad.append(model)
            elif r["status"] == "ok":
                # 探測只用最平 effort：同一個模型其他 effort 嘅故障一齊當恢復
                same = [m for m, v in models.items() if isinstance(v, dict) and v.get("status") == "bad"
                        and _model_base(m) == _model_base(model)]
                for m in same:
                    incident = _incident_key(m, models[m])
                    models[m] = {"status": "ok", "since": now,
                                 "recovery_key": f"delegate-model-ok:{m}:{incident}",
                                 "recovery_text": f"✅ 每日模型探測：{m} 已恢復"}
        parts = []
        for r in failed:
            rec = models.get(r.get("slug") or "", {})
            # since 用微秒：同一秒內恢復再壞都分得開
            parts.append(f"{r.get('slug') or r['model']}@{int(float(rec.get('since') or 0) * 1_000_000)}")
        probe_key = f"delegate-probe:{today}:" + ",".join(sorted(parts))
        import uuid
        for model in new_bad:
            models[model]["alert_key"] = f"delegate-model-bad:{model}:{uuid.uuid4().hex}"
        probe_identity.update(key=probe_key, new_bad={m: models[m]["alert_key"] for m in new_bad})
    saved_probe = update_health(apply_probe)
    probe_key = probe_identity.get("key")
    # 健康帳寫唔到（update_health 回返舊帳）就唔發：新 key 冇記低，下次會變，發咗會重發
    saved_models = saved_probe.get("models", {})
    written = all(saved_models.get(m, {}).get("alert_key") == key for m, key in probe_identity.get("new_bad", {}).items())
    if failed and probe_key and written:
        # 每個模型獨立身份，其他入口補發一個唔會令另一個假報已發。
        for r in failed:
            model = r.get("slug")
            rec = saved_models.get(model, {})
            if not model or rec.get("status") == "bad":
                incident = _incident_key(model, rec) if model else r['model']
                prefix = f"delegate-probe-daily:{incident}:"
                try:
                    pending = _telegram().pending_notices(state_dir=control_root() / "notify_once", prefix=prefix)
                    incident_status = _telegram_status(incident) if model else None
                except OSError:
                    continue
                if pending or incident_status == "pending":
                    continue
                # 首次事故仍共用一般委派 key；確認送達後，翌日用每日 key。
                daily_key = prefix + today
                key = (rec.get("probe_notice_key") if rec.get("probe_notice_day") == today else None)
                key = key or (incident if model and incident_status != "sent" else daily_key)
                if model:
                    def remember_probe(state):
                        current = state.get("models", {}).get(model, {})
                        if current.get("status") == "bad" and _incident_key(model, current) == incident:
                            current.update(probe_notice_day=today, probe_notice_key=key)
                    saved = update_health(remember_probe)
                    current = saved.get("models", {}).get(model, {})
                    if current.get("probe_notice_day") != today or current.get("probe_notice_key") != key:
                        continue
                status = _notify(key, f"⚠️ 每日模型探測：{r['model']} 唔正常\n• {r['model']}：{r['detail'][:150]}\nClaude 派工會自動跳過／改派後備。", legacy_sent=_legacy_sent(rec) and key == incident)
                if model:
                    _record_alert(model, incident, status)
    _flush_recoveries()
    try:
        nudge_codex_surplus()
    except Exception as exc:  # 提醒出錯唔可以令探測報失敗
        print(f"⚠️ 用得慢提醒失敗：{exc}", file=sys.stderr)
    return 1 if failed else 0


def nudge_codex_surplus(limits: Limits | None = None, now: float | None = None) -> bool:
    """Codex 用得慢、就嚟重置：每個 7 日窗 Telegram 提一次（Claude 嘅額度排程讀唔到，開工時 status 先計）。"""
    limits = read_limits() if limits is None else limits
    x = codex_surplus(limits, now)
    if not x or budget_state(limits, now)[0] not in ("normal", "unknown"):
        return False
    window = str(int(limits.weekly.resets_at))
    key = f"delegate-quota-nudge:codex:{window}"
    if _telegram_status(key) in ("sent", "pending"):
        return False
    # 舊版 quota_nudge.json 記住嘅窗＝當已發（只讀，唔再寫）
    try:
        legacy = json.loads((control_root() / "quota_nudge.json").read_text(encoding="utf-8")).get("codex") == window
    except (OSError, ValueError, AttributeError):
        legacy = False
    status = _notify(key, f"💡 {x.describe()}。\nClaude 開工時會自動將日常工作先派 Codex、放寬系列預算。"
                          f"\n有排緊嘅大工程，而家係好時機。可以加做：{SURPLUS_IDEAS['codex']}",
                     legacy_sent=legacy)
    return status == "sent" and not legacy


PROBE_RETRY_WAIT = 600


def _probe_slug(argv: list[str]) -> str | None:
    role = argv[0]
    if role in AGY_ROLES:
        return argv[argv.index("--model") + 1] if "--model" in argv else latest_agy_claude(role)
    if "gemini" in argv:
        return argv[argv.index("--model") + 1] if "--model" in argv else role_gemini_model(role, GEMINI_ROLES[role][0])
    return latest_model(ROLES[role][0]) if role in ROLES else None


def _probe_once() -> list[dict]:
    import tempfile
    results = []
    child_env = {**os.environ, "WC_SKIP_VERSION_CHECK": "1", "WC_SKIP_RUN_HEALTH": "1", "WC_MODEL_PROBE": "1"}
    with tempfile.TemporaryDirectory(prefix="model_probe_") as tmp:
        brief = Path(tmp) / "brief.md"
        brief.write_text("健康探測：唔使讀任何檔、唔使改任何嘢，只覆「OK」。\n", encoding="utf-8")
        repo = Path(tmp) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, capture_output=True)
        for label, argv in PROBES:
            if argv[0] in AGY_ROLES:
                argv = [*argv, "--model", latest_agy_claude(argv[0])]
            if "gemini" in argv:
                tier = label.lower()
                slugs = [s for s in eligible_gemini(gemini_catalog()) if _GEMINI_SLUG.match(s).group(2) == tier]
                argv = [*argv, "--model", latest_gemini("low", slugs=slugs, tier=tier)]
            cmd = [sys.executable, str(Path(__file__).resolve()), "run", *argv, "--cd", str(repo),
                   "--prompt-file", str(brief), "--reply-limit", "20", "--timeout", "300",
                   "--title", f"健康探測 {label}", "--out", str(Path(tmp) / f"{label}.md")]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=420, env=child_env)
                rc, full = proc.returncode, (proc.stderr or proc.stdout).strip()
            except subprocess.TimeoutExpired:
                rc, full = 1, "探測逾時"
            err = full[-200:]
            # rc 3 = 額度唔准派、或者跑到一半撞額度（跳過）；但 CLI 唔喺 PATH 係壞咗，唔係額度
            status = "ok" if rc == 0 else ("skipped" if (rc == 3 or quota_failure(full)) and "唔喺 PATH" not in err else "failed")
            try:
                slug = _probe_slug(argv)
            except Exception:
                slug = None
            results.append({"model": label, "slug": slug, "status": status, "detail": "" if rc == 0 else err})
            print(f"  {label:<9} {status}" + (f"：{err}" if rc else ""))
    return results


# ── 派工路由（Kelvin 2026-12-04）：四方均衡 ＋ 雙總指揮（Claude 預設 / Gemini 後備）──────────────
# 每類工作嘅優先次序：(角色, provider)；"opus" = Claude 自己做；"gemini_orch" = Gemini 自己做。
# B 級覆核必經跨家族獨立模型（Astra → Sol → Neon/Opus），絕不落到 Hydrogen／Sonnet 或自我覆核。
ROUTES: dict[str, tuple[str, list[tuple[str, str]], str]] = {
    "lookup": ("A", [("quick", "gemini"), ("haiku", "claude"), ("quick", "codex"), ("opus", "")], "查詢、搵 code、讀 log"),
    "big-read": ("A", [("scan", "gemini"), ("sonnet", "claude"), ("quick", "codex"), ("opus", "")], "一次過讀大批資料／語料／實驗記錄"),
    "edit": ("A", [("chore", "gemini"), ("chore", "codex"), ("grunt", "codex"), ("sonnet", "claude"), ("opus", "")], "簡單機械式改動"),
    "feature": ("A", [("sprint", "gemini"), ("grunt", "codex"), ("sonnet", "claude"), ("opus", "")], "A 級細 feature、測試、批量改（Helium sprint 優先）"),
    "heavy": ("A", [("work", "gemini"), ("grunt", "codex"), ("sonnet", "claude"), ("opus", "")], "大型實作、重構；Gemini 寫入唔准行 shell，測試由總指揮跑或直接揀 Terra"),
    "3d": ("C", [("grunt", "codex"), ("sprint", "gemini"), ("opus", "")], "3D／Blender（bpy）、Three.js（重算圖 offload 去 Colab）"),
    "review": ("B", [("review", "codex"), ("review_sol", "codex"), ("b_review", "gemini"), ("opus", "")], "B 級獨立覆核：Astra 優先、Sol 次選，其次 Gemini 4 Neon，唔落 Hydrogen／Sonnet"),
    "design": ("C", [("design", "codex"), ("review_sol", "codex"), ("b_review", "gemini"), ("opus", "")], "架構／實驗設計／難題"),
    "arbitrate": ("C", [("deep", "codex"), ("b_review", "gemini"), ("opus", "")], "分歧終審"),
    "batch-llm": ("A", [("colab", "colab"), ("scan", "gemini"), ("quick", "codex"), ("opus", "")], "批量抽取／分類，Python 核輸出"),
    "compute": ("A", [("colab", "colab"), ("grunt", "codex"), ("opus", "")], "重型回測／消融／ML／Blender 渲染（Colab CLI 優先卸載）"),
}
GEMINI_ORCH_ROUTES: dict[str, tuple[str, list[tuple[str, str]], str]] = {
    "lookup": ("A", [("gemini_orch", "gemini"), ("quick", "codex"), ("haiku", "claude")], "查詢、搵 code、讀 log"),
    "big-read": ("A", [("gemini_orch", "gemini"), ("quick", "codex"), ("sonnet", "claude")], "一次過讀大批資料／語料／實驗記錄"),
    "edit": ("A", [("gemini_orch", "gemini"), ("chore", "codex"), ("sonnet", "claude")], "簡單機械式改動"),
    "feature": ("A", [("gemini_orch", "gemini"), ("grunt", "codex"), ("sonnet", "claude")], "A 級細 feature、測試、批量改"),
    "heavy": ("A", [("grunt", "codex"), ("gemini_orch", "gemini"), ("sonnet", "claude")], "大型實作、要跑 shell 測試（Codex Terra 優先）"),
    "3d": ("C", [("grunt", "codex"), ("gemini_orch", "gemini")], "3D／Blender（bpy）、Three.js（重算圖 offload Colab）"),
    "review": ("B", [("review", "codex"), ("review_sol", "codex"), ("opus", "")], "B 級獨立覆核（Gemini 做總指揮時 Astra 優先、Sol 次選，再選 Opus；絕不自我覆核）"),
    "design": ("C", [("design", "codex"), ("review_sol", "codex"), ("opus", ""), ("gemini_orch", "gemini")], "架構／實驗設計／難題"),
    "arbitrate": ("C", [("deep", "codex"), ("opus", "")], "分歧終審（獨立於 Gemini）"),
    "batch-llm": ("A", [("colab", "colab"), ("scan", "gemini"), ("quick", "codex"), ("sonnet", "claude")], "批量抽取／分類，Python 核輸出"),
    "compute": ("A", [("colab", "colab"), ("grunt", "codex"), ("gemini_orch", "gemini")], "重型回測／消融／ML／Blender 渲染（Colab CLI 優先卸載）"),
}
# agy Claude 係獨立細池（<50k token）：覆核仍須避開寫手家族，且唔派大任務（big-read／batch-llm）。
_AGY_EXCLUDED_TASKS = frozenset({"big-read", "batch-llm", "edit", "feature", "heavy", "3d", "compute"})
for _table in (ROUTES, GEMINI_ORCH_ROUTES):
    for _task, (_risk, _chain, _desc) in list(_table.items()):
        _new = []
        for _role, _provider in _chain:
            if (_role, _provider) == ("sonnet", "claude") and _task not in _AGY_EXCLUDED_TASKS:
                _new.append(("agy_sonnet", "agy"))
            if (_role, _provider) == ("opus", "") and _task not in _AGY_EXCLUDED_TASKS:
                _new.append(("agy_opus", "agy"))
            _new.append((_role, _provider))
        if _task == "compute":
            _desc = "回測、walk-forward、消融、大語料統計、ML 訓練同 Blender 預設 colab_job.py；Colab 用唔到先本機跑"
        _table[_task] = (_risk, _new, _desc)

# 日常類：有餘嘅池可以排前；覆核／設計／終審要獨立意見，次序唔郁
CLAUDE_SUBAGENTS = {"sonnet": 'Sonnet subagent（Agent tool，model: "sonnet"）',
                    "haiku": 'Haiku subagent（Agent tool，model: "haiku"）'}
DAILY_TASKS = frozenset({"lookup", "big-read", "edit", "feature", "heavy"})
CLAUDE_EXHAUSTED = 95.0


def candidate_problem(role: str, provider: str, codex: Limits | None, codex_state: str,
                      gemini_problem: str | None, claude_used: float | None,
                      colab_available: bool | None = None) -> str | None:
    """呢個人選而家用唔用得？用得 = None；用唔得 = 原因。"""
    if provider == "agy":
        return agy_unavailable("agy3p") or model_is_bad(latest_agy_claude(role))
    if role == "gemini_orch":
        return gemini_problem
    if provider == "colab":
        avail = (shutil_which("colab") is not None) if colab_available is None else colab_available
        return None if avail else "colab CLI 唔喺 PATH"
    if role in CLAUDE_SUBAGENTS or role == "opus":
        if claude_used is not None and claude_used >= CLAUDE_EXHAUSTED:
            return f"Claude 本週 {claude_used:.0f}% ≥ {CLAUDE_EXHAUSTED:.0f}%"
        return None
    if provider == "gemini":
        if gemini_problem:
            return gemini_problem
        model = role_gemini_model(role, GEMINI_ROLES[role][0])
        tier = _GEMINI_SLUG.match(model)
        paused = gemini_paused_until(tier=tier.group(2)) if tier else None      # run 時一樣會拒，揀人嗰陣就要講
        return f"{tier.group(2)} 額度暫停至 {_fmt_reset(paused)}" if paused else model_is_bad(model)
    if codex_state == "stop":
        return "Codex 停派"
    if not role_allowed(role, codex_state):
        return f"Codex {codex_state}，{role} 唔准派"
    return over_budget(ROLES[role][0], codex) or model_is_bad(latest_model(ROLES[role][0]))


def _pool(role: str, provider: str) -> str:
    return "claude" if role == "opus" or provider == "claude" else "agy3p" if provider == "agy" else provider


def _pace_sort(items, pools, limits, claude_used, claude_resets_at, now, colab, opus_last=True, compute=False):
    now = time.time() if now is None else now
    scores = {}
    for pool, lim in limits.items():
        if not lim:
            continue
        if pool == "agy3p":
            lim = Limits(
                Window(lim.five_hour.used, lim.five_hour.window_minutes, lim.five_hour.resets_at, auto_reset=False) if lim.five_hour else None,
                Window(lim.weekly.used, lim.weekly.window_minutes, lim.weekly.resets_at, auto_reset=False) if lim.weekly else None,
                lim.observed_at,
            )
        state, _ = budget_state(lim, now)
        if state == "stop":
            scores[pool] = (3, 0)
        elif state == "tight":
            scores[pool] = (2, 0)
        elif pool == "gemini":
            scores[pool] = (1, 0)
        elif lim.weekly and lim.weekly.resets_at > now:
            w = lim.weekly
            used = w.effective_used(now)
            extra = None if pool == "agy3p" else pool_surplus(pool, used, w.resets_at, w.window_minutes * 60, now)
            scores[pool] = (0, -extra.per_day) if extra else (2, 0) if used - w.elapsed_pct(now) >= CLAUDE_AHEAD_PP else (1, 0)
    if claude_used is not None and claude_resets_at and claude_resets_at > now:
        extra = claude_surplus(claude_used, claude_resets_at, now)
        scores["claude"] = (3, 0) if claude_used >= CLAUDE_EXHAUSTED else (0, -extra.per_day) if extra else (2, 0) if claude_pace(claude_used, claude_resets_at, now)[1] >= CLAUDE_AHEAD_PP else (1, 0)
    for pool in ("gemini", "agy3p"):
        if gemini_paused_until(now=now, pool=pool):
            scores[pool] = (3, 0)
    if compute and colab and colab.get("balance", 0) >= COLAB_RESERVE_CU:
        import calendar
        from datetime import datetime
        date = datetime.fromtimestamp(now)
        days = max(1, calendar.monthrange(date.year, date.month)[1] - date.day)
        scores["colab"] = (0, -(colab["balance"] - COLAB_RESERVE_CU) / days)
    def key(item):
        pool = pools(item)
        if compute and pool == "colab":
            return (-1, 0)
        if pool == "python":
            return (6, 0)
        if pool == "colab" and not compute:
            return (5, 0)
        if pool == "claude" and scores.get(pool, (1, 0))[0] != 0:
            return (4, 0)
        if opus_last and (item == "opus" or isinstance(item, tuple) and item[0] == "opus"):
            return (4, 0)
        return scores.get(pool, (1, 0))
    return sorted(items, key=key)

def automation_order(candidates: list[str], *, claude_used=None, claude_resets_at=None, now=None) -> list[str]:
    labels = {"hydrogen": "gemini", "neon": "gemini", "gemini_api": "gemini", "terra": "codex", "luna": "codex", "sol": "codex", "sonnet": "claude", "haiku": "claude", "agy_sonnet": "agy3p", "agy_opus": "agy3p", "opus": "claude", "colab": "colab", "python": "python"}
    try:
        limits = dict(read_agy_usage() or {})
        limits["codex"] = read_limits()
        return _pace_sort(candidates, lambda x: labels.get(x, x), limits, claude_used, claude_resets_at, now, read_colab_usage(), opus_last=False)
    except Exception as exc:
        print(f"⚠️ automation_order 失敗（改用預設次序）：{type(exc).__name__}: {exc}", file=sys.stderr)
        return list(candidates)

# Kelvin 2026-12-08 批准：外置碟數據資料夾畀 Gemini／Codex 唯讀，Codex 寫入角色可寫 scratch。
# 私人／備份資料夾（Antigravity-Backup、Mac-*、Screen Recording、video、gdrive-export、backups、
# restore-drills、recovery、settlement-artifacts…）唔開。外置碟冇掛載就乜都唔加（唔好寫落內置碟）。
ARCHIVE_ROOT = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive")
ARCHIVE_READ_DIRS = ("hkjc-history", "au", "nba", "tennis", "betfair-market-log",
                     "prediction-snapshots", "research-phases", "scratch")
ARCHIVE_WRITE_DIR = "scratch"


def archive_read_dirs() -> list[Path]:
    if not ARCHIVE_ROOT.is_dir():
        return []
    return [ARCHIVE_ROOT / name for name in ARCHIVE_READ_DIRS if (ARCHIVE_ROOT / name).is_dir()]


def archive_write_dir() -> Path | None:
    path = ARCHIVE_ROOT / ARCHIVE_WRITE_DIR
    return path if path.is_dir() else None


def route(task: str, codex: Limits | None, codex_state: str, gemini_problem: str | None,
          claude_used: float | None = None, claude_resets_at: float | None = None, now: float | None = None,
          orchestrator: str = "claude", colab_available: bool | None = None, writer: str | None = None,
          claude_5h: float | None = None) -> dict:
    table = GEMINI_ORCH_ROUTES if orchestrator == "gemini" else ROUTES
    risk, chain, desc = table[task]
    extra = {}
    colab_usage = read_colab_usage() if task in ("compute", "batch-llm") else None
    if task in ("compute", "batch-llm") and colab_available is None:
        colab_available = bool(shutil_which("colab") and colab_usage and colab_usage.get("balance", 0) >= COLAB_RESERVE_CU)
    elif task in ("compute", "batch-llm") and colab_usage and colab_usage.get("balance", 0) < COLAB_RESERVE_CU:
        colab_available = False
    if codex_state in ("normal", "unknown") and (c := codex_surplus(codex, now)):
        extra["codex"] = c
    if c := claude_surplus(claude_used, claude_resets_at, now):
        extra["claude"] = c
    if task == "review":
        writer = "gemini" if orchestrator == "gemini" and writer in (None, "unknown") else (writer or "unknown")
        chain = list(table["review"][1])
        families = {"codex": "openai", "gemini": "google", "agy": "anthropic", "": "anthropic"}
        excluded = {"codex": "openai", "gemini": "google", "claude": "anthropic"}.get(writer)
        chain = [c for c in chain if families.get(c[1]) != excluded or excluded is None]
    if task in DAILY_TASKS or task in ("compute", "batch-llm") or task == "review" and writer != "unknown":
        limits = dict(read_agy_usage() or {})
        limits["codex"] = codex
        chain = _pace_sort(chain, lambda c: _pool(*c), limits, claude_used, claude_resets_at, now, colab_usage if task == "compute" else read_colab_usage(), compute=task == "compute")
    if task in DAILY_TASKS and "claude" not in extra:
        chain = sorted(chain, key=lambda c: _pool(*c) == "claude")
    tight_5h = claude_5h is not None and claude_5h >= CLAUDE_5H_TIGHT
    if tight_5h:
        chain = sorted(chain, key=lambda c: 2 if c == ("opus", "") else 1 if c[1] == "claude" and c[0] in CLAUDE_SUBAGENTS else 0)
    skipped = []
    usable = []      # 全部而家用得嘅人選，照次序；自動維修要自己夾「寫手＋另一家族覆核」
    unhealthy = []   # 有額度，淨係因為模型壞咗而用唔得
    stop_5h = claude_5h is not None and claude_5h >= CLAUDE_5H_STOP
    other_available = stop_5h and any(
        candidate_problem(role, provider, codex, codex_state, gemini_problem, claude_used,
                          colab_available=colab_available) is None
        for role, provider in chain if not (provider == "claude" and role in CLAUDE_SUBAGENTS))
    if stop_5h and other_available:
        skipped.extend(f"{role}（claude）：Claude 5 小時窗 {claude_5h:g}% ≥ {CLAUDE_5H_STOP}%，暫停派遣"
                       for role, provider in chain if provider == "claude" and role in CLAUDE_SUBAGENTS)
    for role, provider in chain:
        if stop_5h and other_available and provider == "claude" and role in CLAUDE_SUBAGENTS:
            continue
        problem = candidate_problem(role, provider, codex, codex_state, gemini_problem, claude_used,
                                    colab_available=colab_available)
        if problem is None:
            usable.append((role, provider))
            continue
        if isinstance(problem, BadModel):
            unhealthy.append([role, provider])
        if not usable:
            skipped.append(f"{role}（{provider or 'claude'}）：{problem}")
    available = [[role, provider or "claude"] for role, provider in usable]
    if usable:
        role, provider = usable[0]
        pool = _pool(role, provider)
        return {"task": task, "risk": risk, "role": role, "provider": provider or "claude",
                "orchestrator": orchestrator, "skipped": skipped, "available": available, "unhealthy": unhealthy,
                **({"notice": "Claude 5 小時窗緊，Sonnet／Haiku 押後"} if tight_5h else {}),
                "surplus": extra[pool].describe() if pool in extra and task in DAILY_TASKS else None}
    return {"task": task, "risk": risk, "role": None, "provider": None, "orchestrator": orchestrator,
            "skipped": skipped, "available": available, "unhealthy": unhealthy, "surplus": None}


def _route_label(r: dict) -> str:
    label = _route_who(r)
    return label + (f"  💡 {r['surplus']}" if r.get("surplus") else "")


def _route_who(r: dict) -> str:
    if r["role"] is None:
        return "⛔ 全部都緊：只做必要嘅嘢、拆細，或者等重置；同 Kelvin 講"
    if r["role"] == "opus":
        return "Opus 自己做"
    if r["role"] == "gemini_orch":
        return "Gemini Orchestrator（自己做）"
    if r["provider"] == "agy":
        return f"agy {r['role'].split('_')[1].title()}（Google 池，唔食 Claude Code）"
    if r["provider"] == "colab":
        return "Colab CLI（colab run 雲端卸載）"
    if r["role"] in CLAUDE_SUBAGENTS:
        return f"Claude {CLAUDE_SUBAGENTS[r['role']]}"
    if r["provider"] == "gemini":
        return f"Gemini {r['role']}（{role_gemini_model(r['role'], GEMINI_ROLES[r['role']][0])}）"
    return f"Codex {r['role']}（{latest_model(ROLES[r['role']][0])}）"


def cmd_route(args) -> int:
    limits = read_limits()
    state, _ = budget_state(limits)
    gem = gemini_unavailable()
    orch = getattr(args, "orchestrator", "claude")
    table = GEMINI_ORCH_ROUTES if orch == "gemini" else ROUTES
    tasks = [args.task] if args.task else list(table)
    out = []
    for task in tasks:
        r = route(task, limits, state, gem, args.claude_weekly,
                  _parse_ts(args.claude_resets) if args.claude_resets else None,
                  orchestrator=orch, writer=getattr(args, "writer", None), claude_5h=args.claude_5h)
        out.append(r)
        risk, _, desc = table[task]
        print(f"{task:<10}[{risk}] → {_route_label(r)}    ｜{desc}")
        if r.get("notice"):
            print(f"              {r['notice']}")
        for why in r["skipped"]:
            print(f"{'':<14}跳過 {why}")
    if args.json:
        print(json.dumps(out if not args.task else out[0], ensure_ascii=False))
    return 0


# 背景派工唔准控制 Kelvin 部機嘅畫面、滑鼠、瀏覽器或者已連結嘅帳戶工具。
# 2026-12-26：Gemini 冇額度轉派 Codex，brief 寫住唔准行指令，Codex 就改用電腦操作開 Finder。
# 單靠 --disable 停唔到 cua_repl（實測），要連 MCP 伺服器一齊閂。
NO_GUI_ARGS = [
    *(x for name in ("computer_use", "browser_use", "browser_use_external", "in_app_browser", "apps")
      for x in ("--disable", name)),
    *(x for name in ("cua_repl", "node_repl", "computer-use", "codex_app")
      for x in ("-c", f'mcp_servers.{name}={{command="/usr/bin/false",enabled=false}}')),
    "-c", 'plugins."unified-computer-use@openai-bundled".enabled=false',
]


def build_command(role: str, cwd: Path, out_file: Path,
                  model: str | None = None, effort: str | None = None, read_only: bool = False) -> list[str]:
    """prompt 經 stdin 傳（`-`），長 brief 唔會撞 argv 上限。"""
    family, default_effort, sandbox = ROLES[role]
    if read_only:
        sandbox = "read-only"
    cmd = [
        "codex", "exec", *NO_GUI_ARGS, "--json",
        "-m", model or latest_model(family),
        "-c", f'model_reasoning_effort="{effort or default_effort}"',
        "-c", 'approval_policy="never"',
        "-c", f"project_doc_max_bytes={PROJECT_DOC_MAX_BYTES}",
        "-s", sandbox,
        "-C", str(cwd),
        "--skip-git-repo-check",
        "-o", str(out_file),
    ]
    if sandbox == "workspace-write":
        for name in WRITABLE_DOT_DIRS:
            if (cwd / name).is_dir():
                cmd += ["--add-dir", str(cwd / name)]
        scratch = archive_write_dir()
        if scratch is not None:
            cmd += ["--add-dir", str(scratch)]
    return cmd + ["-"]


def _resolved(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:
        return p


def _git_out(cwd: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def write_target_problem(cwd: Path, primary: Path | None = None) -> str | None:
    """寫入角色只准喺主 checkout 以外嘅 git linked worktree 行。返回問題描述或者 None。"""
    primary = _resolved(primary or PRIMARY_REPO)
    cwd = _resolved(cwd)
    if cwd == primary or primary in cwd.parents:
        return "寫入角色唔准喺主 checkout（或者佢嘅子目錄）行；開一個 worktree 再用 --cd。"
    top = _git_out(cwd, "rev-parse", "--show-toplevel")
    if top is None:
        return "--cd 唔係 git worktree；寫入角色一定要喺一個獨立 worktree 行。"
    if _resolved(Path(top)) == primary:
        return "--cd 嘅 git toplevel 係主 checkout；開一個 worktree。"
    return None


def changed_files(cwd: Path) -> list[str]:
    out = _git_out(cwd, "status", "--porcelain", "--untracked-files=all")
    return [line[3:] for line in out.splitlines()] if out else []


# Brief paths are intentionally conservative: whitespace and shell punctuation delimit paths.
_AGY_REF_PATH = re.compile(r"(?P<quote>[\"'])(?P<quoted>(?:~/|/)[^\"'\n]+)(?P=quote)|(?<![\w~/])(?:~/|/)[^\s\"'`<>|,;()\[\]{}]+")
_AGY_SECRET = re.compile(r"(?:^|[._-])(?:key|keys|credential|credentials|secret|secrets|token|tokens|holdout)(?:$|[._-])", re.I)


def _agy_safe_ref(path: Path) -> bool:
    """Reject sensitive components and symlinks, including symlinked parent directories."""
    import stat
    parts = path.parts
    for part in parts:
        lower = part.lower()
        if (lower.startswith((".wongchoi_", ".env", "id_rsa", "id_ed25519"))
                or lower in (".ssh", ".aws", ".gnupg")
                or "credential" in lower or "holdout" in lower or "apikey" in lower
                or lower.endswith((".pem", ".key", ".p12", ".pfx"))
                or _AGY_SECRET.search(lower)):
            return False
    try:
        current = Path(path.anchor)
        for part in parts[1:]:
            current = current / part
            if current.is_symlink():
                return False
        info = path.stat()
        return stat.S_ISREG(info.st_mode) and info.st_size <= 200 * 1024
    except OSError:
        return False


def stage_agy_refs(task: str, cwd: Path) -> str:
    """Copy eligible external references into an ignored worktree directory."""
    import stat
    candidates = []
    for match in _AGY_REF_PATH.finditer(task):
        original = match.group("quoted") or match.group().rstrip(".:!?，。；：）")
        path = Path(os.path.abspath(os.path.expanduser(original)))
        if path == cwd or cwd in path.parents or not _agy_safe_ref(path):
            continue
        if (original, path) not in candidates:
            candidates.append((original, path))
    if not candidates:
        return task
    # Git's info/exclude is shared by linked worktrees; git resolves its actual location.
    exclude = _git_out(cwd, "rev-parse", "--git-path", "info/exclude")
    if not exclude:
        raise OSError("無法搵到 git info/exclude")
    exclude_path = Path(exclude)
    if not exclude_path.is_absolute():
        exclude_path = cwd / exclude_path
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    if "/.agy_refs/" not in existing.splitlines():
        with exclude_path.open("a", encoding="utf-8") as f:
            f.write(("\n" if existing and not existing.endswith("\n") else "") + "/.agy_refs/\n")
    ref_dir = cwd / ".agy_refs"
    if ref_dir.is_symlink():
        raise OSError(".agy_refs 係 symlink")
    ref_dir.mkdir(mode=0o700, exist_ok=True)
    copied = []
    for original, path in candidates:
        # Recheck immediately before opening; O_NOFOLLOW prevents a final-component swap.
        if not _agy_safe_ref(path):
            continue
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 200 * 1024:
                    continue
                content = source.read(200 * 1024 + 1)
            if len(content) > 200 * 1024:
                continue
            name = hashlib.sha256(os.fsencode(str(path))).hexdigest()[:8] + "-" + path.name
            dest = ref_dir / name
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            try:
                out_fd = os.open(dest, flags, 0o400)
            except FileExistsError:
                if dest.is_symlink() or not dest.is_file() or dest.read_bytes() != content:
                    raise OSError(f"參考檔目標已存在：{dest}")
            else:
                with os.fdopen(out_fd, "wb") as out:
                    out.write(content)
            copied.append(f"參考檔已抄入：{original} → .agy_refs/{name}")
        except OSError as exc:
            raise OSError(f"無法複製參考檔 {original}: {exc}") from exc
    return task + ("\n\n" + "\n".join(copied) if copied else "")


def _writer_tree_state(cwd: Path):
    """比較本輪寫手前後內容；無法核實就禁止轉派。"""
    try:
        def git(*args):
            return subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True).stdout
        head = git("status", "--porcelain=v1", "--branch")
        diff = (git("diff", "--binary"), git("diff", "--binary", "--cached"))
        names = git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
        files = []
        for name in filter(None, names):
            path = cwd / os.fsdecode(name)
            files.append((name, os.readlink(path) if path.is_symlink() else path.read_bytes()))
        return head, diff, files
    except (OSError, subprocess.SubprocessError):
        return None


def cmd_run_gemini(args) -> int:
    role = args.role
    pool = "agy3p" if role in AGY_ROLES else "gemini"
    paused = gemini_paused_until(pool=pool)
    if paused:
        if pool == "gemini" and gemini_paused_until(tier="helium") and gemini_paused_until(tier="hydrogen"):
            args._quota_tier = "hydrogen"
        print(f"⛔ 唔派：Gemini 額度用完，{_fmt_reset(paused)} 之後先再試。", file=sys.stderr)
        return 3
    try:
        task = getattr(args, "_gemini_task", None) or (Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else sys.stdin.read())
    except OSError as exc:
        print(f"⛔ 讀唔到 brief：{exc}", file=sys.stderr)
        return 2
    if not task.strip():
        print("⛔ 冇任務內容。", file=sys.stderr)
        return 2
    args._gemini_task = task
    args._quota_tier = None
    cwd = _resolved(Path(args.cd or os.getcwd()))
    if not cwd.is_dir():
        print(f"⛔ --cd 唔存在：{cwd}", file=sys.stderr)
        return 2
    default_effort, write = (AGY_ROLES[role][1], False) if role in AGY_ROLES else GEMINI_ROLES[role]
    extras = getattr(args, "add_dir", None) or []
    if extras and write:  # 寫入角色加額外資料夾 = 可以寫出 worktree 以外（Sol 2026-11-26）
        print("⛔ --add-dir 只限唯讀角色（scan／quick／third）", file=sys.stderr)
        return 2
    if write:
        problem = write_target_problem(cwd)
        if problem:
            print(f"⛔ {problem}", file=sys.stderr)
            return 2
    effort = "xhigh" if args.effort == "max" else (args.effort if args.effort in GEMINI_EFFORTS else default_effort)
    model = args.model or (latest_agy_claude(role) if role in AGY_ROLES else role_gemini_model(role, effort))
    if not (re.fullmatch(r"claude-(opus|sonnet)-\d+(?:-\d+)*-(low|medium|high)", model) and model.startswith("claude-" + AGY_ROLES[role][0] + "-") if role in AGY_ROLES else eligible_gemini([model])):
        print(f"⛔ 唔准用 {model}（Kelvin 2026-11-25：唔用 Gemini Flash／Lite；型號要似 gemini-4-hydrogen-high）",
              file=sys.stderr)
        return 2
    model_match = _GEMINI_SLUG.match(model)
    model_tier = model_match.group(2) if model_match else None
    if model_tier and gemini_paused_until(pool=pool, tier=model_tier):
        args._quota_tier = model_tier
        print(f"⛔ {model_tier} 額度暫停。", file=sys.stderr)
        return 3
    if role == "b_review" and _GEMINI_SLUG.match(model).group(2) != "neon":
        print("⛔ B 級 Gemini 覆核只准 Neon。", file=sys.stderr)
        return 2
    out_file = Path(args.out) if args.out else Path(
        os.environ.get("TMPDIR", "/tmp")) / f"gemini_{role}_{int(time.time())}.md"
    try:
        out_file.unlink()
    except FileNotFoundError:
        pass
    # agy -p 唔讀 stdin（2026-11-25 實測），長 brief 寫入檔再叫佢讀
    import shutil
    import tempfile
    brief_dir = Path(tempfile.mkdtemp(prefix="gemini_brief_"))
    brief = brief_dir / "brief.md"
    cmd = ["agy", "-p", f"讀 {brief}，嚴格照入面嘅規則同任務做，最後只輸出答覆。",
           "--model", model, "--mode", "accept-edits" if write else "plan", "--output-format", "json",
           "--disable-slash-commands", "--add-dir", str(brief_dir),
           "--print-timeout", f"{args.timeout}s"]
    if not write:  # Kelvin 2026-12-08：唯讀角色自動可讀外置碟數據資料夾
        extras = list(extras) + [str(p) for p in archive_read_dirs() if str(p) not in extras]
    for extra in extras:  # 要讀 --cd 以外嘅資料夾（log、資料根）就逐個加入 workspace
        cmd += ["--add-dir", str(_resolved(Path(extra)))]
    ro_roots = [cwd, brief_dir] + [_resolved(Path(x)) for x in extras]
    ro_dir = _resolved(Path(tempfile.mkdtemp(prefix="hydrogen_ro_")))
    if any(ro_dir == r or r in ro_dir.parents for r in ro_roots):  # TMPDIR 指咗入 workspace
        shutil.rmtree(ro_dir, ignore_errors=True)
        shutil.rmtree(brief_dir, ignore_errors=True)
        print(f"⛔ 暫存資料夾 {ro_dir} 喺 workspace 入面（TMPDIR？），唔派", file=sys.stderr)
        return 2
    tool = stage_hydrogen_ro(ro_dir, ro_roots)
    cmd += ["--settings", gemini_settings(tool)]
    before = _writer_tree_state(cwd) if write and getattr(args, "no_fallback", False) else None
    started, clock = time.time(), time.monotonic()
    data: dict = {}
    error = None
    raw_error = ""
    denied: list = []
    orch_label = "Gemini Orchestrator" if getattr(args, "orchestrator", "claude") == "gemini" else "Claude Code"
    try:
        preamble = BRIEF_PREAMBLE.format(orchestrator=orch_label, limit=args.reply_limit)
        rules = GEMINI_COMMAND_RULES.format(tool=tool)
        if write:
            rules += GEMINI_WRITE_RULES
        preamble = preamble.replace("任務：\n", rules + "\n任務：\n")
        if write and not getattr(args, "no_agy_refs", False):
            task = stage_agy_refs(task, cwd)
        brief.write_text(preamble + task.strip() + ("\n\n測試由總指揮跑，唔好執行測試。\n" if write else "\n"), encoding="utf-8")
        gate_warning = warn_release_gates()
        proc = _run_agy(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                        text=True, timeout=args.timeout + 60)
        for line in reversed(proc.stdout.strip().splitlines()):
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                data = parsed
                break
        denied = [d.get("display_name") or d.get("action") for d in (data.get("denied_actions") or [])
                  if isinstance(d, dict)]
        if data.get("status") == "SUCCESS" and not str(data.get("response") or "").strip() and denied:
            data["error"] = (f"冇輸出：被拒動作 {denied}（只准 hydrogen_ro.py grep／ls／wc，唔准串命令；"
                             "要讀 --cd 以外嘅檔就加 --add-dir；要行其他命令就 --provider codex）")
            data["status"] = "ERROR"
        if data.get("status") != "SUCCESS" or proc.returncode != 0:
            raw_error = " | ".join(x for x in (str(data.get("error") or ""), proc.stderr.strip()) if x)
            error = (raw_error or f"冇輸出（returncode {proc.returncode}）")[-300:]
    except subprocess.TimeoutExpired:
        args._timed_out = True
        error = f"timeout after {args.timeout}s"
    except FileNotFoundError:
        error = "agy 唔喺 PATH（brew install --cask antigravity-cli）"
    except OSError as exc:
        error = f"OSError：{exc}"
    finally:
        shutil.rmtree(brief_dir, ignore_errors=True)
        shutil.rmtree(ro_dir, ignore_errors=True)
    reply = str(data.get("response") or "").strip()
    ok = error is None and bool(reply)
    if not ok and time.monotonic() - clock >= args.timeout:      # agy 自己到 --print-timeout 收工，一樣係逾時
        args._timed_out = True
    changes = changed_files(cwd) if write else []
    if write and getattr(args, "no_fallback", False):
        after = _writer_tree_state(cwd)
        args._writer_changed = before is None or after is None or before != after
    if reply:
        try:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(reply + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"⚠️ 寫唔到輸出檔：{exc}", file=sys.stderr)
    if error and _gemini_quota_error(raw_error or error):
        until = time.time() + gemini_cooldown(raw_error or error)
        args._quota_tier = model_tier
        try:
            gemini_quota_file(pool).parent.mkdir(parents=True, exist_ok=True)
            quota_path = gemini_quota_file(pool)
            if pool == "gemini" and model_tier:
                quota_path = quota_path.with_name(f"{quota_path.stem}_{model_tier}{quota_path.suffix}")
            quota_path.write_text(json.dumps({"exhausted_until": until, "error": error, "tier": model_tier} if pool == "gemini" else {"exhausted_until": until, "error": error}, ensure_ascii=False))
            error += f"（已停派 Gemini 到 {_fmt_reset(until)}）"
            if pool == "gemini":
                alert(f"⚠️ Gemini {model} 撞到額度上限，到 {_fmt_reset(until)}；Helium 先試 Hydrogen，兩者是否共用額度未知。")
        except OSError:
            error += "（⚠️ 停派狀態寫唔到）"
    usage = data.get("usage") or {}
    entry = {
        "ts": started, "provider": "agy" if role in AGY_ROLES else "gemini", "role": role, "model": model, "effort": effort,
        "cwd": str(cwd), "ok": ok, "seconds": round(time.time() - started, 1),
        "thread_id": data.get("conversation_id"), "budget_state": "n/a", "forced": False,
        "input_tokens": usage.get("input_tokens"), "cached_input_tokens": usage.get("cache_read_tokens"),
        "output_tokens": usage.get("output_tokens"), "changed_files": len(changes),
        "title": args.title, "error": None if ok else (error or "冇輸出"),
        "release_gate_warning": locals().get("gate_warning"),
        "caller_fault": (not ok) and (bool(denied) or caller_fault(raw_error)),
    }
    if append_ledger(entry) is None:
        print("⚠️ 記帳失敗（codex_delegations.jsonl 寫唔到）", file=sys.stderr)
    note_run_health(model, ok, entry["error"], fault=entry["caller_fault"],
                    suppress_notification=getattr(args, "_timed_out", False))
    print(f"Gemini {role}（{model}）{'完成' if ok else '失敗'}，{entry['seconds']}s，"
          f"input {usage.get('input_tokens', '?')} / output {usage.get('output_tokens', '?')} tokens → {out_file}")
    if write:
        print(f"worktree 改動：{len(changes)} 個檔" + ("" if changes else " ⚠️ 冇改動 —— 睇佢答覆講咩"))
    if not ok:
        print(f"錯誤：{entry['error']}", file=sys.stderr)
    if reply:
        print("-----")
        print(reply)
    return 0 if ok else (3 if os.environ.get("WC_MODEL_PROBE") == "1" and _gemini_quota_error(raw_error or error or "") else 1)


def gemini_unavailable() -> str | None:
    problem = agy_unavailable("gemini")
    if problem:
        return problem
    paused = gemini_paused_until()
    if paused:
        return f"Gemini 額度用完（{_fmt_reset(paused)} 之後再試）"
    import shutil
    if shutil.which("agy") is None:
        return "agy 唔喺 PATH"
    return None


def _cmd_run(args) -> int:
    try:
        check_model_versions()
    except Exception as exc:  # 版本檢查出錯唔可以阻住派工
        print(f"⚠️ 型號檢查失敗：{exc}", file=sys.stderr)
    role = args.role
    args.provider = getattr(args, "provider", "auto")
    if args.provider == "agy" and role not in AGY_ROLES:
        print(f"⛔ {role} 冇 agy Claude 版本", file=sys.stderr)
        return 2
    if role in AGY_ROLES:
        if args.provider not in ("auto", "agy"):
            print(f"⛔ {role} 只支援 agy", file=sys.stderr)
            return 2
        problem = agy_unavailable("agy3p")
        if problem:
            print(f"⛔ 唔派：{problem}", file=sys.stderr)
            return 3
        return cmd_run_gemini(args)
    if args.provider == "gemini" and role not in GEMINI_ROLES:
        print(f"⛔ {role} 冇 Gemini 版本", file=sys.stderr)
        return 2
    if args.provider == "codex" and role not in ROLES:
        if role not in GEMINI_FALLBACK_ROLE:
            print(f"⛔ {role} 冇 Codex 版本", file=sys.stderr)
            return 2
        args.role = role = GEMINI_FALLBACK_ROLE[role]
        args.model = None if (args.model or "").startswith("gemini-") else args.model
    if role in GEMINI_ROLES and args.provider != "codex":
        why_not = gemini_unavailable()
        if why_not is None:
            result = cmd_run_gemini(args)
            if os.environ.get("WC_MODEL_PROBE") == "1":
                return result
            if getattr(args, "_quota_tier", None) and getattr(args, "_writer_changed", False):
                return 3
            if getattr(args, "_quota_tier", None) == "helium" and role != "b_review" and not getattr(args, "_timed_out", False):
                hydrogen = [s for s in eligible_gemini(gemini_catalog()) if _GEMINI_SLUG.match(s).group(2) == "hydrogen"]
                if hydrogen:
                    args.model = latest_gemini(GEMINI_ROLES[role][0] if args.effort not in GEMINI_EFFORTS else args.effort, slugs=hydrogen, tier="hydrogen")
                    result = cmd_run_gemini(args)
                else:
                    args._quota_tier = "hydrogen"
            if getattr(args, "_quota_tier", None) != "hydrogen" or getattr(args, "_timed_out", False):      # 逾時唔換人
                # Neon 跑到一半 429：--no-fallback 講明用唔到就係 3，同開工前冇額度一樣
                return 3 if getattr(args, "no_fallback", False) and getattr(args, "_quota_tier", None) else result
            why_not = "Hydrogen 額度暫停"
        fallback = GEMINI_FALLBACK_ROLE.get(role)
        if (fallback is None or getattr(args, "no_fallback", False)
                or (args.provider == "gemini" and not getattr(args, "_quota_tier", None))):
            print(f"⛔ 唔派：{why_not}。", file=sys.stderr)
            return 3
        print(f"↪ {why_not}，{role} 改派 Codex {fallback}", file=sys.stderr)
        args.role = role = fallback
        if (args.model or "").startswith("gemini-"):
            args.model = None  # Gemini 模型名唔可以帶去 Codex
    before = read_limits()
    state, why = budget_state(before)
    before = refresh_if_stale(before, state)
    before_at = time.time()
    state, why = budget_state(before)
    if state == "stop":
        # --force 都唔可以越過停派線（AGENTS.md）
        print(f"⛔ 唔派：Codex 停派中（{why}）。Claude 自己做。", file=sys.stderr)
        return 3
    forced = False
    if not role_allowed(role, state):
        if not args.force:
            print(f"⛔ 唔派：Codex 狀態 {state}（{why}）—— {role} 唔准派。Claude 自己做，"
                  "或者 Claude 嗰邊更緊就加 --force。", file=sys.stderr)
            return 3
        forced = True

    family, _, sandbox = ROLES[role]
    if getattr(args, "read_only", False):
        sandbox = "read-only"
    budget_problem = over_budget(_family_of(args.model) or family, before)
    if budget_problem:
        if not args.force:
            print(f"⛔ 唔派：{budget_problem}。改派其他角色、Claude 自己做，或者真係值得就加 --force。",
                  file=sys.stderr)
            return 3
        forced = True
    cwd = _resolved(Path(args.cd or os.getcwd()))
    if sandbox != "read-only":
        problem = write_target_problem(cwd)
        if problem:
            print(f"⛔ {problem}", file=sys.stderr)
            return 2

    try:
        task = getattr(args, "_gemini_task", None) or (Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else sys.stdin.read())
    except OSError as exc:
        print(f"⛔ 讀唔到 brief：{exc}", file=sys.stderr)
        return 2
    if not task.strip():
        print("⛔ 冇任務內容。", file=sys.stderr)
        return 2
    orch_label = "Gemini Orchestrator" if getattr(args, "orchestrator", "claude") == "gemini" else "Claude Code"
    prompt = BRIEF_PREAMBLE.format(orchestrator=orch_label, limit=args.reply_limit) + task.strip() + (WRITE_TEST_RULES if sandbox != "read-only" else "\n")

    out_file = Path(args.out) if args.out else Path(
        os.environ.get("TMPDIR", "/tmp")) / f"codex_{role}_{int(time.time())}.md"
    try:
        out_file.unlink()  # 舊輸出唔可以扮成今次嘅結果
    except FileNotFoundError:
        pass
    model = args.model or latest_model(family)
    cmd = build_command(role, cwd, out_file, model=model, effort=args.effort, read_only=getattr(args, "read_only", False))

    started = time.time()
    usage: dict = {}
    thread_id = None
    completed = False
    errors: list[str] = []
    quota_error = False
    returncode = None
    gate_warning = warn_release_gates()
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=args.timeout)
        returncode = proc.returncode
        for line in proc.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "thread.started":
                thread_id = event.get("thread_id")
            elif kind == "turn.completed":
                completed = True
                usage = event.get("usage") or {}
            elif kind in ("error", "turn.failed"):
                # 中途可重試嘅 error 唔等於失敗；最後有冇 turn.completed 先算
                quota_error = quota_error or quota_failure(json.dumps(event, ensure_ascii=False))
                errors.append(json.dumps(event, ensure_ascii=False)[:300])
        if returncode != 0 and proc.stderr:
            quota_error = quota_error or quota_failure(proc.stderr)
            errors.append(proc.stderr.strip()[-300:])
    except subprocess.TimeoutExpired:
        args._timed_out = True
        errors.append(f"timeout after {args.timeout}s")
    except FileNotFoundError:
        errors.append("codex CLI 唔喺 PATH（brew install --cask codex）")

    try:
        reply = out_file.read_text(encoding="utf-8").strip()
    except OSError:
        reply = ""
    ok = returncode == 0 and completed and bool(reply)
    changes = changed_files(cwd) if sandbox != "read-only" else []
    weekly_pp = None
    after = read_limits()
    after_at = time.time()
    observation = None
    if before and after and before.weekly and after.weekly \
            and abs(before.weekly.resets_at - after.weekly.resets_at) < 3600:
        weekly_pp = round(after.weekly.used - before.weekly.used, 2)
        observation = {"start": before_at, "end": after_at, "before": before.weekly.used,
                       "after": after.weekly.used, "resets_at": before.weekly.resets_at}

    entry = {
        "ts": started, "role": role, "model": model, "effort": args.effort or ROLES[role][1],
        "cwd": str(cwd), "ok": ok, "seconds": round(time.time() - started, 1),
        "thread_id": thread_id, "prompt_sha256": hashlib.sha256(task.encode()).hexdigest(), "output_sha256": hashlib.sha256(out_file.read_bytes()).hexdigest() if ok else None, "budget_state": state, "forced": forced,
        "input_tokens": usage.get("input_tokens"), "cached_input_tokens": usage.get("cached_input_tokens"),
        "output_tokens": usage.get("output_tokens"), "changed_files": len(changes),
        "weekly_pp": weekly_pp, "weekly_observation": observation,
        "title": args.title, "error": None if ok else (" | ".join(errors) or (f"returncode {returncode}" if returncode else "冇輸出")),
        "caller_fault": not ok and (quota_error or caller_fault(" | ".join(errors))),
        "release_gate_warning": gate_warning,
    }
    if append_ledger(entry) is None:
        print("⚠️ 記帳失敗（codex_delegations.jsonl 寫唔到）", file=sys.stderr)
    note_run_health(model, ok, entry["error"], fault=entry["caller_fault"], suppress_notification=getattr(args, "_timed_out", False))

    print(f"Codex {role}（{model}）{'完成' if ok else '失敗'}，{entry['seconds']}s，"
          f"output {usage.get('output_tokens', '?')} tokens → {out_file}")
    if sandbox != "read-only":
        print(f"worktree 改動：{len(changes)} 個檔" + ("" if changes else " ⚠️ 冇改動 —— 睇佢答覆講咩"))
    if not ok:
        print(f"錯誤：{entry['error']}", file=sys.stderr)
    if reply:
        print("-----")
        print(reply)
    return 0 if ok else 1


def warn_release_gates() -> str | None:
    """Count distinct matching process IDs; detection failure never blocks dispatch."""
    pids = set()
    for pattern in ("wc-release-gate", "保存.sh"):
        try:
            proc = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=5)
            if proc.returncode == 0:
                pids.update(x for x in proc.stdout.splitlines() if x.strip().isdigit())
        except (OSError, subprocess.SubprocessError):
            pass
    if len(pids) >= 2:
        warning = f"⚠️ 偵測到 {len(pids)} 個 release gate／保存.sh 程序，可能爭資源"
        print(warning, file=sys.stderr)
        return warning
    return None


EXIT_TIMEOUT = 124      # 同 `timeout` 指令一樣；叫方靠佢知道舊程序可能仲喺背景改檔


def cmd_run(args) -> int:
    started = time.time()
    original_role = args.role
    if args.timeout is None:
        write = (not getattr(args, "read_only", False) and
                 ((original_role in ROLES and ROLES[original_role][2] == "workspace-write") or
                  (original_role in GEMINI_ROLES and GEMINI_ROLES[original_role][1])))
        effort = args.effort or (ROLES[original_role][1] if original_role in ROLES else GEMINI_ROLES.get(original_role, ("", False))[0])
        args.timeout = 3600 if write and effort in ("xhigh", "max") else 1800
    class Tee:
        def __init__(self, target):
            self.target, self.buffer = target, io.StringIO()
        def write(self, value):
            self.buffer.write(value)
            return self.target.write(value)
        def flush(self):
            self.target.flush()
    err = Tee(sys.stderr)
    try:
        with contextlib.redirect_stderr(err):
            rc = _cmd_run(args)
    except Exception as exc:
        rc = 1
        print(f"⛔ 例外：{type(exc).__name__}: {exc}", file=err)
    if rc and getattr(args, "_timed_out", False) and not (rc == 3 and os.environ.get("WC_MODEL_PROBE") == "1"):
        rc = EXIT_TIMEOUT
    if rc:
        elapsed = time.time() - started
        cwd = _resolved(Path(args.cd or os.getcwd()))
        try:
            changes = changed_files(cwd) if args.out or getattr(args, "_timed_out", False) else []
            files = "\n".join(f"- {name}" for name in changes) or "- 冇改動"
        except Exception as exc:
            changes = []
            files = f"- 無法讀取改動：{exc}"
        reason = err.buffer.getvalue().strip() or f"退出碼 {rc}"
        retry = ["python3", str(Path(__file__)), "run", original_role]
        for name in ("provider", "orchestrator", "cd", "prompt_file", "out", "title", "model", "effort", "timeout", "reply_limit"):
            value = getattr(args, name, None)
            if value is not None:
                retry += ["--" + name.replace("_", "-"), str(value)]
        for value in getattr(args, "add_dir", None) or []:
            retry += ["--add-dir", value]
        if getattr(args, "no_agy_refs", False):
            retry += ["--no-agy-refs"]
        if getattr(args, "no_fallback", False):
            retry += ["--no-fallback"]
        for name in ("force", "read_only"):
            if getattr(args, name, False):
                retry.append("--" + name.replace("_", "-"))
        if not getattr(args, "prompt_file", None):
            retry += ["--prompt-file", "<brief檔案>"]
        summary = (f"## ❌ 派工失敗\n原因：{reason}\n用時：{elapsed:.1f}s\n"
                   f"worktree 改動檔（{len(changes)}）：\n{files}\n建議重派命令：\n`{shlex.join(retry)}`\n")
        if args.out:
            try:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(summary, encoding="utf-8")
            except OSError as exc:
                print(f"⚠️ 寫唔到失敗輸出檔：{exc}", file=sys.stderr)
        if getattr(args, "_timed_out", False):
            alert(f"⚠️ 派工逾時：{original_role}，用時 {elapsed:.1f}s；worktree 有半成品 {len(changes)} 個檔\n{cwd}")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    st = sub.add_parser("status")
    st.add_argument("--json", action="store_true")
    st.add_argument("--claude-weekly", type=float, help="Claude 每週已用 %%（get_usage 嘅 Weekly · all models）")
    st.add_argument("--claude-5h", type=float, help="Claude 5 小時窗已用 %%")
    st.add_argument("--claude-5h-resets", help="Claude 5 小時窗重置時間（ISO）")
    st.add_argument("--claude-resets", help="Claude 每週重置時間（ISO，例如 2026-11-30T07:59:59Z）")
    st.add_argument("--orchestrator", choices=["claude", "gemini"], default="claude",
                    help="總指揮模型（預設 claude；Claude 爆額時可用 gemini）")
    st.set_defaults(func=cmd_status)
    rn = sub.add_parser("run")
    rn.add_argument("role", choices=sorted(set(ROLES) | set(GEMINI_ROLES) | set(AGY_ROLES)))
    rn.add_argument("--provider", choices=["auto", "gemini", "codex", "agy"], default="auto",
                    help="scan／quick／chore／sprint／b_review 預設 Gemini（用唔到退返 Codex）；codex = 指定用 Codex 版")
    rn.add_argument("--orchestrator", choices=["claude", "gemini"], default="claude",
                    help="總指揮（寫入任務前言，預設 claude）")
    rn.add_argument("--prompt-file")
    rn.add_argument("--add-dir", action="append", help="Gemini 唯讀角色：額外可讀嘅資料夾（可重覆）；寫入角色唔准用")
    rn.add_argument("--cd")
    rn.add_argument("--out")
    rn.add_argument("--title", help="一句講呢個委派做咩（記帳用）")
    rn.add_argument("--model", help="覆蓋自動揀嘅模型")
    rn.add_argument("--read-only", action="store_true", help="強制 Codex 唯讀 sandbox")
    rn.add_argument("--no-agy-refs", action="store_true",
                    help="唔好將 brief 提到嘅外部檔抄入 worktree（brief 夾住 log 等不可信文字就要用）")
    rn.add_argument("--no-fallback", action="store_true",
                    help="唔准靜靜轉去另一間公司嘅模型（寫手／覆核要跨家族時用）；用唔到就退出碼 3")
    rn.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    rn.add_argument("--reply-limit", type=int, default=300)
    rn.add_argument("--timeout", type=int, default=None)
    rn.add_argument("--force", action="store_true", help="額度 tight 都照派（Claude 更緊先用）；越唔過 stop")
    rn.set_defaults(func=cmd_run)
    he = sub.add_parser("health", help="模型健康：睇狀態；--probe 每個模型試一句（排程每日跑）")
    he.add_argument("--probe", action="store_true")
    he.set_defaults(func=cmd_health)
    ro = sub.add_parser("route", help="按 Claude／Codex／Gemini／Colab 額度揀邊個做")
    ro.add_argument("task", nargs="?", choices=sorted(ROUTES), help="唔填 = 列晒所有工作類型")
    ro.add_argument("--claude-weekly", type=float, help="Claude 每週已用 %%（get_usage）")
    ro.add_argument("--claude-5h", type=float, help="Claude 5 小時窗已用 %%")
    ro.add_argument("--claude-5h-resets", help="Claude 5 小時窗重置時間（ISO）")
    ro.add_argument("--claude-resets", help="Claude 每週重置時間（ISO）；有先計到 Claude 用得慢")
    ro.add_argument("--orchestrator", choices=["claude", "gemini"], default="claude",
                    help="總指揮（claude 預設 / gemini 後備）")
    ro.add_argument("--writer", choices=["codex", "gemini", "claude", "unknown"], default=None)
    ro.add_argument("--json", action="store_true")
    ro.set_defaults(func=cmd_route)
    gr = sub.add_parser("grade", help="收貨評分：accepted（收貨）／rework（要改）／redo（重做）")
    gr.add_argument("grade", choices=GRADES)
    gr.add_argument("--run", help="run 嘅 ts；預設 last（最近一次成功 run）")
    gr.add_argument("--thread", help="run 嘅 thread_id（同秒並行撞 ts 時用）")
    gr.add_argument("--title", help="完整 title（揀最近一次同名成功 run）")
    gr.add_argument("--note")
    gr.set_defaults(func=cmd_grade)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
