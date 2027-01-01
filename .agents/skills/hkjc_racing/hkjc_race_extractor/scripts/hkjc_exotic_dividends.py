#!/usr/bin/env python3
"""Offline HKJC dividend extraction for settlement only; never model input."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import stat
import zlib
from collections import Counter, defaultdict
from pathlib import Path

from bs4 import BeautifulSoup

POOLS = {'獨贏': 'WIN', '位置': 'PLA', '連贏': 'QIN', '位置Q': 'QPL',
         '單T': 'TRI', '三重彩': 'TCE', '三T': 'TT', '三T(安慰獎)': 'TT_CONSOLATION',
         '三T（安慰獎）': 'TT_CONSOLATION'}


def read_retained_html(meeting, digest):
    """Read the bounded official page named by the result record and verify its digest."""
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("missing official result page digest")
    directory = Path(meeting) / "_official_results"
    source = directory / (digest + ".html.gz")
    if directory.is_symlink() or not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("official result page unavailable")
    try:
        with gzip.open(source, "rb") as handle:
            raw = handle.read(6 * 1024 * 1024 + 1)
    except FileNotFoundError:
        raise
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError("official result page unreadable") from exc
    if len(raw) > 6 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("official result page invalid")
    return raw.decode("utf-8")


def parse_html(html: str) -> dict:
    start = re.search(r'<div\b[^>]*class=["\'][^"\']*\bdividend_tab\b', html)
    if not start:
        raise ValueError('dividend table missing')
    end = html.find('</table>', start.start())
    if end < 0:
        raise ValueError('dividend table incomplete')
    soup = BeautifulSoup(html[start.start():end + len('</table>')], 'html.parser')
    table = soup.find('table')
    if table is None or '勝出組合' not in table.get_text():
        raise ValueError('dividend table header missing')
    pools = defaultdict(list)
    current = None
    for row in table.select('tbody tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) == 3:
            current = POOLS.get(cells[0].get_text(' ', strip=True))
            cells = cells[1:]
        if current is None or len(cells) != 2:
            continue
        combination, raw = (cell.get_text(' ', strip=True) for cell in cells)
        if not combination or not raw:
            continue
        value = float(raw.replace(',', '')) if re.fullmatch(r'[\d,]+(?:\.\d+)?', raw) else None
        pools[current].append({'combination': combination, 'dividend_hkd_per_10': value, 'raw_dividend': raw})
    return dict(pools)


def season(date: str) -> str:
    year, month = int(date[:4]), int(date[5:7])
    start = year if month >= 8 else year - 1
    return f'{start}-{start + 1}'


def build(manifest: Path, source: Path) -> tuple[dict, dict]:
    keys = set()
    for line in manifest.read_text(encoding='utf-8').splitlines():
        item = json.loads(line)
        date, race = item['date'], int(item['race'])
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date) or race < 1:
            raise ValueError('invalid race identity')
        keys.add((date, race))
    results, missing, errors = {}, [], {}
    totals, counts = Counter(), defaultdict(Counter)
    for date, race in sorted(keys):
        key = f'{date}_{race}'
        totals[season(date)] += 1
        path = source / f'{key}.html.gz'
        if not path.is_file():
            missing.append(key)
            continue
        try:
            with gzip.open(path, 'rt', encoding='utf-8') as f:
                pools = parse_html(f.read())
            if not pools:
                raise ValueError('no recognized pools')
        except (OSError, UnicodeError, ValueError) as exc:
            errors[key] = str(exc)
            continue
        results[key] = pools
        counts[season(date)]['HTML'] += 1
        for pool in pools:
            counts[season(date)][pool] += 1
    report = {'expected': len(keys), 'parsed': len(results), 'missing_html': missing,
              'parse_errors': errors, 'seasons': {s: {'expected': n, **counts[s]} for s, n in sorted(totals.items())}}
    return {'purpose': 'settlement and evaluation only; never model input', 'currency': 'HKD',
            'unit_stake': 10, 'races': results}, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path, help='JSONL with preselected dev date and race fields')
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    if args.output.resolve() == args.report.resolve():
        parser.error('output and report must be different files')
    dividends, report = build(args.manifest, args.source)
    for path, value in ((args.output, dividends), (args.report, report)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('missing_html', 'parse_errors')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
