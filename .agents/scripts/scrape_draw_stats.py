#!/usr/bin/env python3
"""
scrape_draw_stats.py — Claw Code 檔位統計抓取器

Usage:
    python3 scrape_draw_stats.py [--output draw_stats.json]

Extracts draw statistics from:
    https://racing.hkjc.com/zh-hk/local/information/draw

Data is inline HTML tables (ASP.NET SSR). Each race has:
    檔位, 出賽次數, 冠, 亞, 季, 殿, 勝出率%, 入Q率%, 上名率%, 前4名率%
"""
import os
os.environ.setdefault('PYTHONUTF8', '1')
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import re
import json
import argparse
from pathlib import Path
from datetime import datetime
from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from wongchoi_paths import atomic_write_text, hkjc_draw_stats_cache_path  # noqa: E402


URL = "https://racing.hkjc.com/zh-hk/local/information/draw"


def default_output_path() -> Path:
    """預設寫去資料根 runtime cache，唔再改寫 git 追蹤嘅 repo 檔。"""
    return hkjc_draw_stats_cache_path()


def write_draw_stats(out_path: Path, result: dict) -> Path:
    """用 temp + rename 原子寫入檔位統計 JSON。"""
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    return atomic_write_text(out_path, payload, encoding="utf-8")


def fetch_html() -> str:
    """Fetch draw stats page via curl_cffi."""
    from curl_cffi import requests as cffi_requests
    print(f"[Claw Code] Fetching {URL} ...")
    resp = cffi_requests.get(URL, impersonate="chrome120", timeout=30)
    resp.raise_for_status()
    print(f"[OK] Got {len(resp.text)} bytes")
    return resp.text


def parse_race_header(header_text: str) -> dict:
    """Parse '第 1 場      1200米      草地      "B" 賽道' into structured info."""
    header_text = re.sub(r'\xa0+', ' ', header_text).strip()
    info = {}

    # Race number
    m = re.search(r'第\s*(\d+)\s*場', header_text)
    if m:
        info['race'] = int(m.group(1))

    # Distance
    m = re.search(r'(\d{3,4})\s*米', header_text)
    if m:
        info['distance'] = int(m.group(1))

    # Surface
    if '草地' in header_text:
        info['surface'] = '草地'
    elif '全天候' in header_text:
        info['surface'] = '全天候'

    # Course —— 一定要食埋 "+N"：舊 regex `"([A-Z]+)"` 遇到 "C+3" 對唔上，
    # 2026-09-27 沙田、2026-10-07 跑馬地成日 course 變 None，賽道守衛就靜靜失效。
    m = re.search(r'"\s*([A-Z](?:\s*\+\s*\d+)?)\s*"\s*賽道', header_text)
    if m:
        info['course'] = re.sub(r'\s+', '', m.group(1))

    return info


def parse_draw_tables(html: str) -> dict:
    """Parse all draw statistics tables from HTML."""
    soup = BeautifulSoup(html, 'html.parser')
    tables = soup.find_all('table')

    # Extract meeting info from page text
    meeting_info = ""
    page_text = soup.get_text(" ", strip=True)
    for pattern in (
        r'(\d{2}/\d{2}/\d{4})\s*(沙田|跑馬地)',
        r'(沙田|跑馬地)\s*(\d{2}/\d{2}/\d{4})',
    ):
        m = re.search(pattern, page_text)
        if not m:
            continue
        if pattern.startswith('('):
            meeting_info = f"{m.group(2)} {m.group(1)}"
        else:
            meeting_info = f"{m.group(1)} {m.group(2)}"
        break

    result = {
        "meta": {
            "source": URL,
            "scraped_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "meeting": meeting_info,
        },
        "races": []
    }

    for table in tables:
        rows = table.find_all('tr')
        if len(rows) < 3:
            continue

        # Check if first row is a race header
        first_row_text = rows[0].get_text(strip=True)
        if '場' not in first_row_text or '米' not in first_row_text:
            continue

        # Parse race header
        race_info = parse_race_header(first_row_text)
        if 'race' not in race_info:
            continue

        # Second row should be column headers
        header_cells = rows[1].find_all(['th', 'td'])
        headers = [c.get_text(strip=True) for c in header_cells]

        # Parse data rows (row 2 onwards)
        draws = []
        for row in rows[2:]:
            cells = row.find_all('td')
            if len(cells) < 7:
                continue
            vals = [c.get_text(strip=True) for c in cells]
            try:
                draw_entry = {
                    "draw": int(vals[0]),
                    "starts": int(vals[1]),
                    "wins": int(vals[2]),
                    "seconds": int(vals[3]),
                    "thirds": int(vals[4]),
                    "fourths": int(vals[5]),
                    "win_pct": float(vals[6]),
                }
                if len(vals) > 7:
                    draw_entry["quinella_pct"] = float(vals[7])
                if len(vals) > 8:
                    draw_entry["place_pct"] = float(vals[8])
                if len(vals) > 9:
                    draw_entry["top4_pct"] = float(vals[9])
                draws.append(draw_entry)
            except (ValueError, IndexError):
                continue

        if draws:
            # Calculate average place rate (上名率) for verdict — our goal is Top 3
            avg_place = sum(d.get("place_pct", 0) for d in draws) / len(draws) if draws else 0
            avg_win = sum(d["win_pct"] for d in draws) / len(draws) if draws else 0

            # Classify each draw by 上名率: ✅有利 / ⚠️中性 / ❌不利
            # Minimum 10 starts required for a reliable verdict
            MIN_STARTS = 10
            for d in draws:
                starts = d.get("starts", 0)
                place = d.get("place_pct", 0)
                if starts < MIN_STARTS:
                    d["verdict"] = "⚠️樣本不足"
                elif avg_place > 0:
                    ratio = place / avg_place
                    if ratio >= 1.3:
                        d["verdict"] = "✅有利"
                    elif ratio <= 0.7:
                        d["verdict"] = "❌不利"
                    else:
                        d["verdict"] = "⚠️中性"
                else:
                    d["verdict"] = "⚠️中性"

            race_info["avg_place_pct"] = round(avg_place, 1)
            race_info["avg_win_pct"] = round(avg_win, 1)
            race_info["draws"] = draws
            result["races"].append(race_info)

    return result


def main():
    parser = argparse.ArgumentParser(description="Scrape HKJC Draw Statistics")
    parser.add_argument("--output", "-o", default=None)
    args = parser.parse_args()

    html = fetch_html()
    result = parse_draw_tables(html)

    # Output：預設寫去資料根 runtime cache，避免令排程 checkout 變 dirty
    out_path = Path(args.output) if args.output else default_output_path()

    n_races = len(result["races"])
    meeting = result["meta"].get("meeting", "N/A")

    # 休季／未出檔嗰陣個頁面係空嘅。空 scrape 覆蓋一份好檔案 = 靜靜咁毀掉
    # 唯一一份數據，所以寧願保留舊檔，用 exit code 3 講清楚「今次冇數據，
    # 舊檔留返」。下游（run_prerace_pipeline）會逐個賽日再驗一次新舊。
    if n_races == 0 and out_path.exists():
        try:
            with open(out_path, 'r', encoding='utf-8') as f:
                kept = json.load(f)
        except (OSError, UnicodeError, ValueError):
            kept = {}
        if kept.get("races"):
            kept_meeting = kept.get("meta", {}).get("meeting", "N/A")
            print(f"[NO DATA] 檔位頁 0 場（休季／未出檔）— 保留舊檔 {kept_meeting}，唔覆蓋 {out_path.name}")
            return 3

    write_draw_stats(out_path, result)

    print(f"[DONE] {meeting} — {n_races} races extracted → {out_path}")
    for r in result["races"][:3]:
        best = max(r["draws"], key=lambda d: d["win_pct"])
        worst = min(r["draws"], key=lambda d: d["win_pct"])
        print(f"  Race {r['race']} ({r.get('distance','')}m): "
              f"Best=Draw {best['draw']} ({best['win_pct']}%), "
              f"Worst=Draw {worst['draw']} ({worst['win_pct']}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
