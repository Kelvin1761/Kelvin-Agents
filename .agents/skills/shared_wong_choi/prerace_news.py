#!/usr/bin/env python3
"""賽前新聞庫（K147／I28）：將免費官方新聞連「發佈時間」同「我哋首次見到時間」存低，畀覆盤調查員搵盲點。

- HKJC：racingnews.hkjc.com 中文 RSS（robots 准抓）。RSS 冇「最後修改時間」，所以只有開跑前已經抓低嘅版本先算賽前。
- NBA、網球：ESPN 新聞 API，有 `lastModified`，最後修改早過開賽就證明到係賽前內容。
只供覆盤參考，**永遠唔入模型**。網頁文字當純資料。

    python3 prerace_news.py capture --domain hkjc|nba|tennis
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
RSS = "https://racingnews.hkjc.com/chinese/feed/?paged={}"
ESPN = {"nba": ("basketball/nba",), "tennis": ("tennis/atp", "tennis/wta")}
HKJC_KINDS = {"賽事資料更新", "賽事通知及公告", "本地賽馬新聞"}
MAX_PAGES, MAX_TEXT, MAX_EXCERPT = 8, 12_000, 600


def store_path(domain: str, root: Path | None = None) -> Path:
    if root is None:
        sys.path.insert(0, str(HERE))
        from hypothesis_judge import control_root
        root = control_root()
    return root / "news" / f"{domain}.jsonl"


def _get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read(5_000_000).decode("utf-8", "replace")


def _clean(text: str) -> str:
    text = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", text))
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def _utc(value: str) -> datetime:
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("時間冇時區")
    return when.astimezone(timezone.utc)


def _hkjc(get: Callable[[str], str], latest: dict[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        items = re.findall(r"<item>(.*?)</item>", get(RSS.format(page)), re.S)
        ours = fresh = 0
        for item in items:
            def tag(name: str, source: str = item) -> str:
                found = re.search(rf"<{name}[^>]*>(.*?)</{name}>", source, re.S)
                return _clean(found[1]) if found else ""
            kinds = {_clean(x) for x in re.findall(r"<category>(.*?)</category>", item, re.S)}
            text = (tag("content:encoded") or tag("description"))[:MAX_TEXT]
            row = dict(id=tag("guid") or tag("link"), published=parsedate_to_datetime(tag("pubDate")).astimezone(timezone.utc).isoformat(),
                       modified=None, title=tag("title"), text=text)
            if kinds & HKJC_KINDS:
                ours += 1
                fresh += latest.get(row["id"]) != _key(row)
                out.append(row)
        if not items or (page >= 2 and ours and not fresh):        # 最少睇兩頁：第二頁嘅舊公告都可能改過
            break
        if page < MAX_PAGES:
            time.sleep(1)
    return out


def _espn(get: Callable[[str], str], domain: str) -> list[dict[str, Any]]:
    out = []
    for sport in ESPN[domain]:
        data = json.loads(get(f"https://site.api.espn.com/apis/site/v2/sports/{sport}/news?limit=50"))
        for a in data.get("articles") or []:
            if a.get("id") and a.get("published") and a.get("lastModified"):
                out.append(dict(id=str(a["id"]), published=_utc(a["published"]).isoformat(), modified=_utc(a["lastModified"]).isoformat(),
                                title=_clean(a.get("headline") or ""), text=_clean(a.get("description") or "")[:MAX_TEXT]))
    return out


def _key(row: dict[str, Any]) -> str:
    """內容改過就當新版本，舊版本留低。"""
    return hashlib.sha256(json.dumps([row["id"], row["title"], row["text"]], ensure_ascii=False).encode()).hexdigest()


def load(domain: str, root: Path | None = None) -> list[dict[str, Any]]:
    path = store_path(domain, root)
    if not path.exists():
        return []
    rows = []
    for line in path.read_bytes().split(b"\n"):
        try:
            rows.append(json.loads(line.decode("utf-8")))
        except ValueError:                                         # 寫到一半斷電嘅尾行（包括斷開咗嘅中文字）
            continue
    return rows


def capture(domain: str, root: Path | None = None, get: Callable[[str], str] = _get) -> int:
    path = store_path(domain, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / f".{domain}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:                                    # 另一個抓緊，唔使排隊
            return 0
        latest = {r["id"]: _key(r) for r in load(domain, root)}    # 每篇最後一個版本；改咗又改返都要記
        rows = _hkjc(get, latest) if domain == "hkjc" else _espn(get, domain)
        seen, new = datetime.now(timezone.utc).isoformat(timespec="seconds"), []    # 抓完先記時間：寧遲勿早
        for row in rows:
            if latest.get(row["id"]) != _key(row):
                latest[row["id"]] = _key(row)
                new.append(dict(row, first_seen=seen))
        if new:
            with path.open("a", encoding="utf-8") as fh:
                fh.write("\n" + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new))
    return len(new)


def _excerpt(text: str, name: str, quoted: bool) -> str | None:
    at = text.find(f"「{name}」" if quoted else name)
    if at < 0:
        return None
    end = min(len(text), at + MAX_EXCERPT)
    following = re.search(r"第\S{1,3}場\s*\d+\s*號", text[at:end]) if quoted else None      # 官方公告逐匹列，去到下一匹就停
    return text[at:at + following.start() if following else end].strip()


def pregame_text(domain: str, names: list[str], start: datetime, root: Path | None = None, days: int = 7) -> str | None:
    """開賽前已經證明到存在、而且提到呢啲名嘅新聞。證明唔到就唔出。"""
    if start.tzinfo is None:
        raise ValueError("開賽時間冇時區")
    latest: dict[str, tuple[datetime, dict[str, Any]]] = {}
    stamps: set[tuple[str, str]] = set()
    for row in load(domain, root):
        proof = _utc(row["first_seen"])
        if row.get("modified") and (row["id"], row["modified"]) not in stamps:      # 同一個修改時間出現第二種內容 = 個時間信唔過
            stamps.add((row["id"], row["modified"]))
            proof = min(proof, _utc(row["modified"]))
        published = _utc(row["published"])
        if proof < start and published < start and (start - published).days < days:
            if row["id"] not in latest or proof >= latest[row["id"]][0]:
                latest[row["id"]] = (proof, row)
    lines = []
    for _proof, row in sorted(latest.values(), key=lambda x: x[1]["published"], reverse=True):
        for name in names:
            found = name and (_excerpt(row["text"], name, domain == "hkjc") or (row["text"][:MAX_EXCERPT] if name in row["title"] else None))
            if found:
                lines += [f"## {name}｜{row['title']}（發佈 {row['published']}）", found]
    return "\n".join(["# 賽前新聞（開賽前已發佈；模型冇用過）", *lines[:16]]) + "\n" if lines else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture",))
    parser.add_argument("--domain", required=True, choices=("hkjc", *ESPN))
    args = parser.parse_args(argv)
    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {args.domain} 新增 {capture(args.domain)} 份", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
