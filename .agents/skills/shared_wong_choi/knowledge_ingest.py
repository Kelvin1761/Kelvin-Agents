"""Collect public research as inert, content-addressed data; never execute it."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import warnings
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler
import xml.etree.ElementTree as ET

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
VOLUME = Path('/Volumes/Kelvin Hardisk 1')
ARCHIVE = VOLUME / 'WongChoi-Archive/research/knowledge'
FALLBACK = Path.home() / 'WongChoiData/WongChoiControl/learning/knowledge'
RESOURCES = Path(__file__).parent / 'resources/knowledge_sources.json'
MAX_BYTES = 2_000_000


def storage_root():
    if os.path.ismount(VOLUME):
        return ARCHIVE
    warnings.warn('Knowledge archive offline; using local fallback', RuntimeWarning)
    return FALLBACK


def _timestamp(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        dt = parsedate_to_datetime(value)
    if dt.tzinfo is None:
        raise ValueError('publication time must include timezone')
    return dt.astimezone(timezone.utc).isoformat()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('redirects are not followed')


def fetch(url):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('source must be an HTTPS URL')
    with build_opener(_NoRedirect).open(Request(url, headers={'User-Agent': 'WongChoiResearch/1.0'}), timeout=20) as resp:
        raw = resp.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('source too large')
        return raw


def parse_feed(raw, source):
    # Reject DTD/entity declarations; content is never interpreted as instructions.
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('XML declarations are not accepted')
    root = ET.fromstring(raw)
    entries = [node for node in root.iter() if node.tag.rsplit('}', 1)[-1] in ('item', 'entry')]
    out = []
    for item in entries:
        def value(*names):
            for name in names:
                node = item.find(name)
                if node is not None:
                    return ''.join(node.itertext()).strip() or node.get('href')
            return None
        ns = '{http://www.w3.org/2005/Atom}'
        url = value('link', '{http://purl.org/rss/1.0/}link', ns + 'link')
        if not url or urlparse(url).scheme not in ('http', 'https'):
            continue
        published = _timestamp(value('pubDate', '{http://purl.org/dc/elements/1.1/}date', ns + 'published', ns + 'updated'))
        # Preserve the entry itself, not active HTML or scripts.
        out.append((url, published, ET.tostring(item, encoding='utf-8')))
    return out


def save_item(root, domain, url, published, license_name, raw, *, observed_at=None):
    if domain not in DOMAINS or not isinstance(raw, bytes) or not license_name:
        raise ValueError('invalid item')
    stamp = _timestamp(published)
    now = observed_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('observation time must be timezone-aware')
    if stamp and datetime.fromisoformat(stamp) > now:
        raise ValueError('future publication')
    digest = hashlib.sha256(raw).hexdigest()
    identity = hashlib.sha256(json.dumps([domain, url, stamp, license_name, digest], ensure_ascii=False).encode()).hexdigest()
    root = Path(root)
    (root / 'content').mkdir(parents=True, exist_ok=True)
    (root / 'records' / domain).mkdir(parents=True, exist_ok=True)
    content = root / 'content' / digest
    try:
        with content.open('xb') as f:
            f.write(raw)
    except FileExistsError:
        if hashlib.sha256(content.read_bytes()).hexdigest() != digest:
            raise ValueError('content hash mismatch')
    record = {'domain': domain, 'url': url, 'published_at': stamp, 'license': license_name,
              'content_sha256': digest, 'observed_at': now.astimezone(timezone.utc).isoformat(),
              'content_is_untrusted': True}
    path = root / 'records' / domain / (identity + '.json')
    try:
        with path.open('x', encoding='utf-8') as f:
            json.dump(record, f, ensure_ascii=False, sort_keys=True)
    except FileExistsError:
        existing = json.loads(path.read_text(encoding='utf-8'))
        if any(existing.get(k) != record[k] for k in ('domain', 'url', 'published_at', 'license', 'content_sha256')):
            raise ValueError('record mismatch')
        return existing
    return record


def collect(domain, *, root=None, sources_path=RESOURCES, now=None, fetcher=fetch, dry_run=False):
    if domain not in DOMAINS:
        raise ValueError('invalid domain')
    sources = json.loads(Path(sources_path).read_text(encoding='utf-8'))[domain]
    result, errors = [], []
    for source in sources:
        try:
            raw = fetcher(source['url'])
            items = parse_feed(raw, source) if source['kind'] == 'feed' else [(source['url'], None, raw)]
            for url, published, body in items:
                result.append({'domain': domain, 'url': url, 'published_at': published, 'content_sha256': hashlib.sha256(body).hexdigest()} if dry_run else save_item(root or storage_root(), domain, url, published, source['license'], body, observed_at=now))
        except (ValueError, OSError, ET.ParseError) as exc:
            errors.append({'url': source['url'], 'error': str(exc)})
    return {'items': result, 'errors': errors}


def main():
    import argparse
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from wongchoi_paths import control_state_root
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    cmd = sub.add_parser('run')
    cmd.add_argument('--domain', choices=('all', *DOMAINS), default='all')
    cmd.add_argument('--out-root', type=Path, default=control_state_root() / 'learning')
    cmd.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    results = {d: collect(d, root=args.out_root / 'knowledge', dry_run=args.dry_run)
               for d in (DOMAINS if args.domain == 'all' else (args.domain,))}
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(any(v['errors'] for v in results.values()))


if __name__ == '__main__':
    raise SystemExit(main())
