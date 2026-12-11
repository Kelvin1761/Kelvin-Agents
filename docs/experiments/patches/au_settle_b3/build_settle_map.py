#!/usr/bin/env python3
"""Read-only Speedmap cache inventory; mtime is a proxy, not proof of capture.

No post-race or uncertain page is included by default. Even the mtime-before-start
subset requires independent provenance review before being used for evaluation.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing'))
import claw_sportsbet_form as parser
parser.USE_OFFICIAL_SETTLE_FIX = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', required=True, type=Path)
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--limit', type=int, help='stop after this many Speedmap pages (smoke test only)')
    args = ap.parse_args()
    pages = []
    for path in args.cache.glob('*.html'):
        html = path.read_text(encoding='utf-8', errors='replace')
        if 'formSpeedMapStyles' not in html or '?view=Speedmap' not in html:
            continue
        title = re.search(r'<title>\s*(.*?)\s+Race\s+(\d+)\s*</title>', html, re.I)
        pdf = re.search(r'form-guides-sportsbet/(\d{8})_[^"\s]+\.pdf', html, re.I)
        start = re.search(r'<span class="race">Race\s+\d+\s*<abbr data-utime="(\d+)"', html)
        url = re.search(r'<meta property="og:url" content="([^"]+)', html)
        positions = parser.parse_speedmap(html)
        record = {'file': path.name, 'mtime_utc': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                  'start_utc': datetime.fromtimestamp(int(start.group(1)), timezone.utc).isoformat() if start else None,
                  'date': datetime.strptime(pdf.group(1), '%Y%m%d').date().isoformat() if pdf else None,
                  'venue': title.group(1) if title else None, 'race': int(title.group(2)) if title else None,
                  'url': url.group(1) if url else None, 'positions': positions}
        record['mtime_relation'] = ('before' if path.stat().st_mtime < int(start.group(1)) else 'after') if start else 'unknown'
        pages.append(record)
        if args.limit is not None and len(pages) >= args.limit:
            break
    # A candidate index only: never silently choose among duplicate race captures.
    from collections import Counter
    keys = Counter((p['date'], p['venue'], p['race']) for p in pages if p['date'] and p['venue'] and p['race'])
    candidate_map = {}
    for page in pages:
        key = (page['date'], page['venue'], page['race'])
        if not all(key) or keys[key] != 1 or page['mtime_relation'] != 'before':
            continue
        for horse, rank in page['positions'].items():
            candidate_map[f'{key[0]}|{key[1]}|{key[2]}|{horse}'] = rank
    out = {'provenance_warning': 'candidate only: mtime is not verified capture time; start is from same cached page, not independently confirmed; not cleared for A/B', 'candidate_map': candidate_map, 'pages': pages}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    from collections import Counter
    print('pages', len(pages), 'mtime_relation', dict(Counter(p['mtime_relation'] for p in pages)), 'parsed', sum(bool(p['positions']) for p in pages))
    print('identity_complete', sum(bool(p['date'] and p['venue'] and p['race']) for p in pages))
    keys = Counter((p['date'], p['venue'], p['race']) for p in pages if p['date'] and p['venue'] and p['race'])
    print('duplicate identities', sum(n > 1 for n in keys.values()))

if __name__ == '__main__':
    main()
