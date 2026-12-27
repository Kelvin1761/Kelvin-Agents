import sys
import os
import json
import re
import time
import hashlib
import math
import gzip
import zlib
import tempfile
from itertools import combinations
from datetime import date as _date
from pathlib import Path

from hkjc_exotic_dividends import parse_html

from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup

# Ensure UTF-8 output
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

def race_conditions(page_text):
    """場地狀況同賽道（例：「好地」、「草地 - "C+3" 賽道」）。賽道偏差 ledger 用（EXP-20261010-14）；
    搵唔到就 None，唔會令抽取失敗。"""
    going = re.search(r'場地狀況\s*[:：]\s*(\S+)', page_text)
    course = re.search(r'賽道\s*[:：]\s*(.+?賽道|全天候跑道)', page_text)
    return (going.group(1) if going else None,
            re.sub(r'\s+', ' ', course.group(1)).strip() if course else None)


def _page_identity(soup, racedate, race_no, venue):
    """Use the heading, not dates/venues in the menu or echoed URL parameters."""
    meeting = soup.select_one('.raceMeeting_select')
    card = soup.select_one('.race_tab')
    if not meeting or not card:
        return None
    header = re.search(r"賽事日期\s*[:：]\s*(\d{2}/\d{2}/\d{4})\s*(沙田|跑馬地)",
                       meeting.get_text(' ', strip=True))
    number = re.search(r"第\s*(\d+)\s*場", card.get_text(' ', strip=True))
    if not header or not number or int(number[1]) != int(race_no):
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'hkjc_reflector' / 'scripts'))
    from pit_sources import strict_venue_key
    alias = strict_venue_key(venue) if venue != 'Unknown' else venue
    if alias not in ('Unknown', header[2]) or header[1] != _date.fromisoformat(racedate).strftime('%d/%m/%Y'):
        return None
    return header[2]


def _verified_dividends(html, results):
    """Read only the official dividend table. Performance-table odds are not payouts."""
    daily = Path(__file__).resolve().parents[2] / "hkjc_daily_auto"
    if str(daily) not in sys.path:
        sys.path.insert(0, str(daily))
    from hkjc_result_position import result_position
    try:
        pools = parse_html(html)
        winners = [int(row['horse_no']) for row in results if result_position(row['pos']) == 1]
        rows = pools.get('WIN', [])
        paid = [int(row['combination']) for row in rows]
        if (not winners or min(winners) < 1 or len(set(winners)) != len(winners)
                or sorted(paid) != sorted(winners) or any(
                    not math.isfinite(row['dividend_hkd_per_10']) or row['dividend_hkd_per_10'] <= 0
                    for row in rows)):
            return {}
        proven = {"WIN": rows}
        # Independently check every other single-race pool. Unknown or dead
        # heat placings must not imply a missing dividend was a loss.
        podium = {}
        for row in results:
            pos = result_position(row.get("pos"))
            if pos in (1, 2, 3):
                if pos in podium:
                    return proven
                try:
                    number = int(row["horse_no"])
                except (ValueError, KeyError, TypeError, OverflowError):
                    return proven
                if number < 1:
                    return proven
                podium[pos] = number
        if set(podium) == {1, 2, 3} and len(set(podium.values())) == 3:
            trio = tuple(podium[i] for i in (1, 2, 3))
            expected = {"QIN": [tuple(sorted(trio[:2]))],
                        "QPL": list(combinations(sorted(trio), 2)), "TCE": [trio]}
            for pool, combos in expected.items():
                entries = pools.get(pool) or []
                try:
                    observed = [tuple(map(int, e["combination"].split(","))) for e in entries]
                    if pool != "TCE":
                        observed = [tuple(sorted(pair)) for pair in observed]
                    if sorted(observed) == sorted(combos) and all(
                            math.isfinite(e["dividend_hkd_per_10"]) and e["dividend_hkd_per_10"] > 0
                            for e in entries):
                        proven[pool] = entries
                except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
                    continue
        return proven
    except (ValueError, KeyError, TypeError, OverflowError):
        return {}


def _retain_result_page(folder, raw, digest):
    """Keep the verified official bytes local so a paper settlement can recheck them."""
    if len(raw) > 6 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("result page size or digest")
    directory = Path(folder) / "_official_results"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{digest}.html.gz"
    if target.exists():
        with gzip.open(target, "rb") as prior:
            if prior.read(len(raw) + 1) != raw:
                raise ValueError("stored result page mismatch")
        return
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(gzip.compress(raw, compresslevel=5, mtime=0))
            temp.flush()
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)


def extract_race_data(racedate, race_no, venue, *, evidence_dir=None):
    # Construct URL for individual race
    # Format: https://racing.hkjc.com/racing/information/Chinese/Racing/LocalResults.aspx?RaceDate=2024/09/01&RaceNo=1
    racedate = racedate.replace('/', '-')
    formatted_date = racedate.replace('-', '/')
    url = f"https://racing.hkjc.com/racing/information/Chinese/Racing/LocalResults.aspx?RaceDate={formatted_date}&RaceNo={race_no}"

    try:
        resp = cffi_requests.get(url, impersonate="chrome120", timeout=30)
        if resp.status_code != 200: return None
        soup = BeautifulSoup(resp.text, 'html.parser')

        observed = _page_identity(soup, racedate, race_no, venue)
        if not observed:
            return None
        if venue == "Unknown":
            venue = observed

        # 1. Basic Race Info (Check if race exists)
        perf_table = soup.find('table', class_='f_tac')
        if not perf_table: return None

        # 2. Extract Results Table
        results = []
        rows = perf_table.find_all('tr')[1:] # Skip header
        for row in rows:
            cells = row.find_all('td')
            if len(cells) < 12:
                # Preserve a short withdrawal row for the identity check, but
                # never make a missing placing look like a valid finisher.
                pos = cells[0].get_text(strip=True) if cells else ""
                if (len(cells) >= 3 and cells[1].get_text(strip=True).isdigit()
                        and (pos.upper().startswith("W") or pos in {"退出", "VOID"})):
                    results.append({"pos": pos, "horse_no": cells[1].get_text(strip=True),
                                    "horse_name": cells[2].get_text(strip=True),
                                    "jockey": "", "trainer": "", "actual_wt": "", "horse_wt": "",
                                    "draw": "", "lbw": "", "running_positions": "",
                                    "finish_time": "", "win_odds": ""})
                continue

            # Running Positions (走位) - Use separator to preserve logic
            run_pos = cells[9].get_text(separator=" ", strip=True)

            res = {
                'pos': cells[0].get_text(strip=True),
                'horse_no': cells[1].get_text(strip=True),
                'horse_name': cells[2].get_text(strip=True),
                'jockey': cells[3].get_text(strip=True),
                'trainer': cells[4].get_text(strip=True),
                'actual_wt': cells[5].get_text(strip=True),
                'horse_wt': cells[6].get_text(strip=True),
                'draw': cells[7].get_text(strip=True),
                'lbw': cells[8].get_text(strip=True),
                'running_positions': run_pos,
                'finish_time': cells[10].get_text(strip=True),
                'win_odds': cells[11].get_text(strip=True)
            }
            results.append(res)

        # 3. Extract Sectional Times (分段時間)
        sectional_times = []
        cumulative_times = []

        # Try to find the section by searching for header text first
        sec_header = soup.find(string=re.compile('分段時間|總時間'))
        sectional_table = None
        if sec_header:
            sectional_table = sec_header.find_parent('table')

        if not sectional_table:
            # Fallback to summary attribute for older pages
            sectional_table = soup.find('table', summary=re.compile('分段時間|總時間'))

        if sectional_table:
            rows = sectional_table.find_all('tr')
            for row in rows:
                cells = [td.get_text(separator=' ', strip=True) for td in row.find_all(['td', 'th'])]
                if cells:
                    sectional_times.append(cells)
                    # Check if this is a cumulative time row (usually contains brackets or text like '總時間')
                    if any('總時間' in c or '(' in c for c in cells):
                        cumulative_times.append(cells)

        # 4. Extract Incident Report (賽後報告)
        incident_report = ""
        # Search for the header row of the incident table
        report_header_row = soup.find(string=re.compile('名次 馬號 馬名 競賽事件'))
        if report_header_row:
            report_table = report_header_row.find_parent('table')
            if report_table:
                incident_report = report_table.get_text(separator=' ', strip=True)

        # Fallback 1: Search for '競賽事件報告' but ensure it's the one in the main content
        if not incident_report:
            headers = soup.find_all(string=re.compile('競賽事件報告|賽後報告'))
            for h in headers:
                if h.parent.name != 'a': # Skip menu links
                    # The report is usually in the next table
                    next_table = h.find_next('table')
                    if next_table:
                        text = next_table.get_text(separator=' ', strip=True)
                        if len(text) > 50: # Ensure it's not an empty table
                            incident_report = text
                            break

        # Fallback 2: Content div slicing
        if not incident_report:
            content_div = soup.find('div', class_='content')
            if content_div:
                text = content_div.get_text(separator=' ', strip=True)
                start_match = re.search(r'競賽事件報告|賽事報告', text)
                end_match = re.search(r'勝出馬匹血統|備註', text)
                if start_match:
                    start_idx = start_match.end()
                    end_idx = end_match.start() if end_match and end_match.start() > start_idx else len(text)
                    incident_report = text[start_idx:end_idx].strip()

        # Cleanup
        if incident_report:
            # Remove redundant labels
            incident_report = re.sub(r'名次 馬號 馬名 競賽事件', '', incident_report).strip()
            incident_report = re.sub(r'\s+', ' ', incident_report)

        going, course = race_conditions(soup.get_text(separator=' ', strip=True))

        dividends = _verified_dividends(resp.text, results)
        raw = resp.text.encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        if dividends and evidence_dir is not None:
            try:
                _retain_result_page(evidence_dir, raw, digest)
            except (OSError, EOFError, ValueError, zlib.error) as exc:
                # Collection and official results remain available. Paper settlement
                # independently requires a matching re-readable original before paying.
                print(f"⚠️ R{race_no} 未能保存派彩原頁，精選暫緩結算 ({type(exc).__name__})", file=sys.stderr)
        return {
            'dividends': dividends,
            'dividends_verified': bool(dividends),
            'result_page_sha256': digest,
            'going': going,
            'course': course,
            'racedate': racedate,
            'race_no': race_no,
            'venue': venue,
            'results': results,
            'sectional_times': sectional_times,
            'cumulative_times': cumulative_times,
            'incident_report': incident_report
        }
    except Exception as e:
        print(f"Error extracting Race {race_no}: {e}", flush=True)
        return None

def extract_meeting(date, venue, fetch=None, max_races=12, pause=0.5):
    """逐場抓至上限；空結果或抓取失敗都不能證明後面沒有賽事。"""
    fetch = fetch or extract_race_data
    all_races = {}
    missing = []
    unresolved = []
    for i in range(1, max_races + 1):
        print(f"Extracting Race {i}...", flush=True)
        data = fetch(date, i, venue)
        if data is None:
            missing.append(i)
        elif missing:
            unresolved.extend(missing)
            missing.clear()
        if data and data.get('results'):
            all_races[str(i)] = data
        else:
            print(f"⚠️ Race {i} 冇賽果（取消？），跳過繼續抓下一場", flush=True)
        if pause:
            time.sleep(pause)
    if unresolved:
        raise ValueError(f"未確認賽果：{', '.join(f'R{n}' for n in unresolved)}；稍後重試")
    return all_races


if __name__ == '__main__':
    # Handle both 2 and 3 argument calls for backward compatibility during batch
    if len(sys.argv) < 3:
        print("Usage: python fast_extract_results.py <racedate> <output_path> [optional: venue]")
        sys.exit(1)

    date = sys.argv[1]
    out = sys.argv[2]
    ven = sys.argv[3] if len(sys.argv) > 3 else "Unknown"

    from functools import partial
    all_races = extract_meeting(date, ven, fetch=partial(extract_race_data, evidence_dir=Path(out).parent))

    # 唯一正式檔：補抓更齊先原子取代，舊檔入 `_superseded/`；唔齊過原件就原件照留
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'hkjc_reflector' / 'scripts'))
    from hkjc_results_db import install_results, results_output_path
    meeting_day = date.replace("/", "-")
    meeting_venue = ven if ven != "Unknown" else next(iter(all_races.values()), {}).get("venue")
    if all_races:
        out = results_output_path(Path(out), meeting_day, meeting_venue)
    if install_results(Path(out), all_races, day=meeting_day, venue=meeting_venue):
        print(f"✅ Extracted {len(all_races)} races to {out}")
    elif all_races:
        print(f"ℹ️ 冇新增有效場次，保留原有賽果檔：{out}")
