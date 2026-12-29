#!/usr/bin/env python3
"""唯讀：將一個場次嘅賽果檔，同之後場次 Formguide 往績對返（I403，Kerang／Seymour 往績差）。

點解：賽果檔（`Race_Results_Reflector.md`）由賽事頁每匹馬往績第一行砌出嚟（`sb_results.py`），
抓得太早就會半份。之後場次嘅 Formguide 往績會再列返呢場（`<馬場> R<n> <日期> … starters:N`
＋頭三名），所以用嚟核賽果漏馬、頭三名唔同、出賽數唔同。

三類差異（每項一行）：
  runner_missing   之後往績見到呢匹馬跑過呢場，但賽果檔冇佢
  top3_mismatch    往績列嘅頭三名同賽果檔第 1–3 名唔同
  starters_mismatch 往績 `starters:N` 同賽果檔列咗幾多匹唔同

全程只讀；唔寫任何資料檔，結果印 stdout（`--json` 印 JSON）。

用法：
    python3 au_formline_results_diff.py --meeting Kerang --meeting Seymour
    python3 au_formline_results_diff.py --meeting "2026-12-01|Kerang" --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
AU_SKILL = HERE.parent
PROJECT_ROOT = HERE.parents[3]
for _p in (str(PROJECT_ROOT), str(AU_SKILL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sb_results_csv import same_venue  # noqa: E402

RE_FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2}) (.+?) Race \d+-\d+$")
RE_BLOCK = re.compile(r"^\[(\d+)\]\s+(.+?)(?:\s+\(\d+\))?\s*$", re.M)
RE_FORM = re.compile(r"^(?P<track>.+?) R(?P<race>\d+) (?P<day>\d{4}-\d{2}-\d{2}) \d+m\b(?P<rest>.*)$")
RE_STARTERS = re.compile(r"\bstarters:(\d+)")
RE_TOP = re.compile(r"(?:^|,\s*)([123])-([^,]+?)\s+\([\d.]+kg\)")
RE_RESULT = re.compile(r"^[^:\n]+:\s*#(?:\d+|\?)\s+(.+?)(?:\s+\([\d.]+L\))?(?:\s+SP\$\S+)?\s*$")
RE_POS = re.compile(r"^(\d+)(?:st|nd|rd|th):")


def key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def meeting_dirs(root: Path) -> list[Path]:
    out = []
    for base in (root, root / "Archive"):
        try:
            out.extend(d for d in base.iterdir() if d.is_dir() and RE_FOLDER.match(d.name))
        except OSError:
            continue
    return sorted(out, key=lambda d: d.name)


def parse_results(text: str) -> dict[int, dict]:
    """→ {場: {"runners": {名key: 名}, "top3": {名次: 名key}}}。"""
    races: dict[int, dict] = {}
    current = None
    for line in text.splitlines():
        m = re.match(r"^## Race (\d+)\s*$", line)
        if m:
            current = races.setdefault(int(m.group(1)), {"runners": {}, "top3": {}})
            continue
        if current is None:
            continue
        row = RE_RESULT.match(line.strip())
        if not row:
            continue
        name = row.group(1).strip()
        current["runners"][key(name)] = name
        pos = RE_POS.match(line.strip())
        if pos and int(pos.group(1)) <= 3:
            current["top3"].setdefault(int(pos.group(1)), key(name))
    return races


def scan_formlines(folders: list[Path], venue: str, day: str) -> dict[int, dict]:
    """之後場次 Formguide 入面講緊 `venue` `day` 嗰啲往績。→ {場: {"runners", "starters", "top3"}}。"""
    seen: dict[int, dict] = defaultdict(lambda: {"runners": {}, "starters": Counter(), "top3": Counter(),
                                                 "sources": set()})
    for folder in folders:
        for fg in sorted(folder.glob("* Race * Formguide.md")):
            try:
                body = fg.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if day not in body:
                continue
            lines = body.splitlines()
            horse = None
            for i, line in enumerate(lines):
                block = RE_BLOCK.match(line)
                if block:
                    horse = block.group(2).strip()
                    continue
                form = RE_FORM.match(line)
                if not form or form.group("day") != day or not same_venue(form.group("track"), venue):
                    continue
                race = seen[int(form.group("race"))]
                race["sources"].add(fg.name)
                if horse:
                    race["runners"][key(horse)] = horse
                starters = RE_STARTERS.search(form.group("rest"))
                if starters:
                    race["starters"][int(starters.group(1))] += 1
                nxt = lines[i + 1] if i + 1 < len(lines) else ""
                top = {int(p): key(n) for p, n in RE_TOP.findall(nxt)}
                if top:
                    race["top3"][tuple(sorted(top.items()))] += 1
    return seen


def diff_meeting(folder: Path, later: list[Path]) -> dict:
    day, venue = RE_FOLDER.match(folder.name).groups()
    results_path = folder / "Race_Results_Reflector.md"
    try:
        results = parse_results(results_path.read_text(encoding="utf-8"))
    except OSError:
        results = {}
    form = scan_formlines(later, venue, day)
    items = []
    for race in sorted(set(form) | set(results)):
        got = results.get(race, {"runners": {}, "top3": {}})
        seen = form.get(race)
        if not seen:
            continue
        for k, name in sorted(seen["runners"].items()):
            if k not in got["runners"]:
                items.append({"race": race, "kind": "runner_missing", "horse": name})
        if seen["top3"]:
            top = dict(seen["top3"].most_common(1)[0][0])
            for pos in (1, 2, 3):
                if pos in top and got["top3"].get(pos) != top[pos]:
                    items.append({"race": race, "kind": "top3_mismatch", "pos": pos,
                                  "formline": top[pos], "results": got["top3"].get(pos)})
        if seen["starters"]:
            starters = seen["starters"].most_common(1)[0][0]
            if starters != len(got["runners"]):
                items.append({"race": race, "kind": "starters_mismatch",
                              "formline": starters, "results": len(got["runners"])})
    return {"meeting": folder.name, "results_file": results_path.exists(),
            "races_in_results": sorted(results), "races_in_formlines": sorted(form),
            "counts": dict(Counter(item["kind"] for item in items)), "total": len(items),
            "items": items}


def select(folders: list[Path], spec: str) -> list[Path]:
    day, sep, venue = spec.partition("|")
    if not sep:
        day, venue = "", spec
    out = []
    for folder in folders:
        m = RE_FOLDER.match(folder.name)
        if m and same_venue(m.group(2), venue) and (not day or m.group(1) == day):
            out.append(folder)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="唯讀：賽果檔 vs 之後 Formguide 往績")
    ap.add_argument("--meeting", action="append", required=True,
                    help="「馬場」或者「YYYY-MM-DD|馬場」，可重覆；只畀馬場 = 嗰個馬場全部場次")
    ap.add_argument("--root", help="AU 資料根（預設 wongchoi_paths.AU_RACING）")
    ap.add_argument("--days", type=int, default=180, help="往後掃幾多日嘅場次（預設 180）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.root:
        root = Path(args.root).expanduser()
    else:
        from wongchoi_paths import AU_RACING
        root = Path(AU_RACING)
    folders = meeting_dirs(root)
    reports = []
    for spec in args.meeting:
        targets = select(folders, spec)
        if not targets:
            reports.append({"meeting": spec, "error": "搵唔到場次資料夾"})
        for folder in targets:
            start = date.fromisoformat(folder.name[:10])
            later = [d for d in folders
                     if start < date.fromisoformat(d.name[:10]) <= start + timedelta(days=args.days)]
            reports.append(diff_meeting(folder, later))
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=1))
    else:
        for rep in reports:
            if "error" in rep:
                print(f"❌ {rep['meeting']}：{rep['error']}")
                continue
            print(f"{rep['meeting']}：共 {rep['total']} 項 {rep['counts']}"
                  + ("" if rep["results_file"] else "（冇賽果檔）"))
            for item in rep["items"]:
                print("   " + json.dumps(item, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
