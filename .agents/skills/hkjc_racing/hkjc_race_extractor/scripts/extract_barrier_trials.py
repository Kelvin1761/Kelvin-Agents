"""Incrementally collect HKJC trial results; archive import is explicitly opt-in."""
import argparse
import datetime as dt
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

AUTO = Path(__file__).resolve().parents[2] / 'hkjc_wong_choi_auto' / 'scripts'
if str(AUTO) not in sys.path:
    sys.path.insert(0, str(AUTO))
from hkjc_racing_engine import barrier_trial, live_priors
from extract_trackwork import fetch_url

RECHECK_DAYS = 7
URL = 'https://racing.hkjc.com/zh-hk/local/information/btresult?Date={}'


def add_day(table, day, html, live=True):
    table['schema'] = 3
    groups = barrier_trial.parse_trial_page(html) if barrier_trial.page_date(html) == day else []   # 揀錯日會出第二日嘅頁
    now = dt.datetime.now(ZoneInfo('Asia/Hong_Kong')).isoformat(timespec='seconds') if live else None
    if not any(__import__('re').search(r'第\s*1\s*組', g['group']) for g in groups):
        # Error pages must never replace a previously acquired trial.
        if not any(e and e[0] == day for entries in table['trials'].values() for e in entries):
            if day not in table['empty']:
                table['empty'].append(day)
    else:
        if day in table['empty']:
            table['empty'].remove(day)
        counts = {}
        for group in groups:
            for row in group['rows']:
                counts[row['code']] = counts.get(row['code'], 0) + 1
        for group in groups:
            stored = max((e[7] for entries in table['trials'].values() for e in entries
                          if len(e) >= 11 and e[0] == day and e[10] == group['group']), default=0)
            if len(group['rows']) < stored:      # 殘頁：少咗馬嘅組唔准覆蓋完整紀錄
                continue
            for row in group['rows']:
                margin = row['margin']
                entries = table['trials'].setdefault(row['code'], [])
                # Group label disambiguates two otherwise identical groups.
                same = [e for e in entries if len(e) >= 11 and e[0] == day and e[10] == group['group']]
                if not same:
                    same = [e for e in entries if len(e) >= 6 and len(e) < 11 and
                            (e[0], e[2], e[3], e[5]) == (day, group['track'], group['dist'], row['time'])]
                if not same and counts[row['code']] == 1:
                    old = [e for e in entries if len(e) < 6 and e and e[0] == day]
                    if len(old) == 1:
                        same = old
                old = same[0] if same and len(same[0]) >= 11 else [None] * 12
                comment = row['comment'] if row['comment'].strip() else (old[8] or '')      # 空白評語唔准抹走舊評語
                comment_seen = (old[11] if (old[8] or '').strip() and len(old) > 11 else now) if comment.strip() else None
                record = [day, min(margin, 15) if margin is not None else None, group['track'], group['dist'],
                          group['going'], row['time'], row['order'], row['field'], comment,
                          old[9] if same and len(same[0]) >= 11 else now, group['group'], comment_seen]
                if same:
                    previous = same[0]
                    history = list(previous[12]) if len(previous) > 12 else []
                    if 6 <= len(previous) < 11:
                        history.append(previous[:])  # 舊紀錄無觀測時間，沿用原有歷史語義
                    if len(previous) >= 11 and previous[:8] != record[:8]:
                        if not live:  # 匯入封存頁不覆蓋已觀察版本
                            continue
                        history.append(previous[:12])
                        record[9] = now
                    if history:
                        record.append(history)
                    entries[entries.index(previous)] = record
                else:
                    entries.append(record)
    if day not in table['scraped']:
        table['scraped'].append(day)


def atomic_write(path, table):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
            name = f.name
            json.dump(table, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def update(path, archive=None, today=None):
    path = Path(path)
    table = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'trials': {}, 'scraped': [], 'empty': []}
    if archive:
        archive = Path(archive)
        for file in sorted(archive.glob('*.html.gz')):
            with gzip.open(file, 'rt', encoding='utf-8') as f:
                add_day(table, file.name[:10], f.read(), live=False)
        empty = archive / 'empty.txt'
        if empty.exists():
            for day in empty.read_text().splitlines():
                day = day.strip()
                if day:
                    if day not in table['empty']:
                        table['empty'].append(day)
                    if day not in table['scraped']:
                        table['scraped'].append(day)
        atomic_write(path, table)
        return
    if not table['scraped'] and not table['empty']:
        print('⚠️ 試閘表未初始化；請先匯入 archive')
        return
    today = today or live_priors.hk_today()
    # 試閘頁當日稍後先出、或者一時出錯頁 —— 最近 RECHECK_DAYS 日每次都重抓，唔會因為一次「冇第 1 組」永久當冇試閘。
    latest = dt.date.fromisoformat(max(table['scraped'] + table['empty'])) + dt.timedelta(days=1)
    day = min(latest, today - dt.timedelta(days=RECHECK_DAYS))
    recent_start = today - dt.timedelta(days=50)
    legacy_days = set()
    for entries in table['trials'].values():
        for entry in entries:
            try:
                d = dt.date.fromisoformat(entry[0])
                if len(entry) < 10 and recent_start <= d <= today:
                    legacy_days.add(d)
            except (TypeError, ValueError, IndexError):
                continue
    window = [day + dt.timedelta(days=i) for i in range(max(0, (today - day).days + 1))]
    days = window + sorted(legacy_days - set(window), reverse=True)   # 新日子先，舊格式升級後
    for count, day in enumerate(days[:45]):
        if count:
            time.sleep(1.5)
        html = fetch_url(URL.format(day.strftime('%Y/%m/%d')), timeout=30, retries=2)
        add_day(table, day.isoformat(), html)
        atomic_write(path, table)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--import-archive')
    args = parser.parse_args()
    try:
        import wongchoi_paths
        update(Path(wongchoi_paths.HK_RACING) / 'HKJC_Sections' / 'barrier_trials.json', args.import_archive)
    except Exception as exc:
        print(f'⚠️ 試閘抓取失敗：{exc}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
