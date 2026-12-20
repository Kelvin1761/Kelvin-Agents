"""Collect public research as inert, content-addressed data; never execute it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
import warnings
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler
import xml.etree.ElementTree as ET

from learning_chain import fsync_dir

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
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid timestamp")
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


def parse_feed(raw, source, *, rejected=None):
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
        try:
            link = urlparse(url or '')
            if link.scheme not in ('http', 'https') or not link.hostname or link.username or link.password:
                raise ValueError('invalid article URL')
            published = _timestamp(value('pubDate', '{http://purl.org/dc/elements/1.1/}date', ns + 'published', ns + 'updated'))
        except (ValueError, OverflowError, TypeError, IndexError):
            if rejected is not None:
                rejected.append('invalid_link_or_date')
            continue
        # Preserve the entry itself, not active HTML or scripts.
        out.append((url, published, ET.tostring(item, encoding='utf-8')))
    return out


def _utcnow():
    return datetime.now(timezone.utc)


def _identity(domain, url, stamp, license_name, digest):
    return hashlib.sha256(json.dumps([domain, url, stamp, license_name, digest], ensure_ascii=False).encode()).hexdigest()


def _publish_once(path, raw):
    """Publish complete files only. Concurrent writers must verify the first one."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ingest-') as tmp:
        tmp.write(raw)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            return False
        fsync_dir(path.parent)
    return True


def _read_regular(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('invalid knowledge file')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('invalid knowledge file size')
    return raw


def _folders(root, domain, *, create=False):
    if domain not in DOMAINS:
        raise ValueError('unknown domain')
    root = Path(root)
    content, records = root / 'content', root / 'records'
    for folder in (root, content, records, records / domain):
        if folder.is_symlink():
            raise ValueError('linked knowledge directory')
        if create:
            folder.mkdir(exist_ok=True, parents=True)
    return content, records / domain


def verified_content(root, domain, record, *, as_of):
    """Bind source, domain and content to the retained receipt before proposing.

    The local observation is a research lead, not an independently attested
    timestamp or proof against someone able to rewrite the receipt.
    """
    if (not isinstance(record, dict) or record.get('content_is_untrusted') is not True
            or record.get('domain') != domain):
        raise ValueError('invalid knowledge domain or trust flag')
    content, records = _folders(root, domain)
    digest = record['content_sha256']
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('invalid content hash')
    stamp = _timestamp(record['published_at'])
    observed = datetime.fromisoformat(_timestamp(record['observed_at']))
    if observed > as_of or (stamp and observed < datetime.fromisoformat(stamp)):
        raise ValueError('inconsistent knowledge observation')
    identity = _identity(domain, record['url'], stamp, record['license'], digest)
    if json.loads(_read_regular(records / (identity + '.json'))) != record:
        raise ValueError('knowledge identity mismatch')
    raw = _read_regular(content / digest)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('content hash mismatch')
    return raw


def save_item(root, domain, url, published, license_name, raw, *, observed_at=None):
    if (domain not in DOMAINS or not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES
            or not isinstance(license_name, str) or not license_name.strip()
            or not isinstance(url, str) or not url.strip()):
        raise ValueError('invalid item')
    stamp = _timestamp(published)
    now = observed_at if observed_at is not None else _utcnow()
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('observation time must be timezone-aware')
    if stamp and datetime.fromisoformat(stamp) > now:
        raise ValueError('future publication')
    digest = hashlib.sha256(raw).hexdigest()
    identity = _identity(domain, url, stamp, license_name, digest)
    content_dir, record_dir = _folders(root, domain, create=True)
    content = content_dir / digest
    if not _publish_once(content, raw) and hashlib.sha256(_read_regular(content)).hexdigest() != digest:
        raise ValueError('content hash mismatch')
    record = {'domain': domain, 'url': url, 'published_at': stamp, 'license': license_name,
              'content_sha256': digest, 'observed_at': now.astimezone(timezone.utc).isoformat(),
              'content_is_untrusted': True}
    path = record_dir / (identity + '.json')
    if not _publish_once(path, json.dumps(record, ensure_ascii=False, sort_keys=True).encode()):
        existing = json.loads(_read_regular(path))
        if (not isinstance(existing, dict) or existing.get('content_is_untrusted') is not True
                or any(existing.get(k) != record[k] for k in ('domain', 'url', 'published_at', 'license', 'content_sha256'))):
            raise ValueError('record mismatch')
        if not isinstance(existing.get('observed_at'), str):
            raise ValueError('invalid first observation time')
        seen = datetime.fromisoformat(existing['observed_at'].replace('Z', '+00:00'))
        if seen.utcoffset() is None or seen > now or (stamp and seen < datetime.fromisoformat(stamp)):
            raise ValueError('inconsistent first observation time')
        return existing
    return record


def _paper(raw, source, observed):
    """Keep just an attributed, allowlisted abstract and its source identity."""
    result = json.loads(raw)
    rows = result['resultList']['result']
    if result.get('hitCount') != 1 or len(rows) != 1:
        raise ValueError('ambiguous article')
    row = rows[0]
    doi = source['doi']
    if row.get('doi') != doi or row.get('license') != 'cc by':
        raise ValueError('article identity or licence mismatch')
    first = date.fromisoformat(row['firstPublicationDate'])
    if first >= observed.astimezone(timezone.utc).date():
        raise ValueError('publication day not complete')
    # Europe PMC supplies a calendar date, not an instant. Preserve that
    # precision inside the inert XML, never make up an availability timestamp.
    doc = ET.Element('item')
    for field, tag in [('title', 'title'), ('authorString', 'author'), ('doi', 'doi'),
                       ('firstPublicationDate', 'publication_day'), ('abstractText', 'description')]:
        text = row[field]
        if not isinstance(text, str) or not text.strip():
            raise ValueError('missing paper metadata')
        ET.SubElement(doc, tag).text = text
    return [('https://doi.org/' + doi, None, ET.tostring(doc, encoding='utf-8'))]


def collect(domain, *, root=None, now=None, fetcher=fetch, dry_run=False):
    if domain not in DOMAINS:
        raise ValueError('invalid domain')
    if now is not None and now.utcoffset() is None:
        raise ValueError('missing observation timezone')
    sources = json.loads(RESOURCES.read_text(encoding='utf-8'))[domain]
    result, errors, coverage = [], [], []
    for source in sources:
        rejected = []
        row = {'url': source['url'], 'accepted': 0, 'future': 0, 'invalid': 0}
        coverage.append(row)
        try:
            raw = fetcher(source['url'])
            # A supplied cutoff can only disqualify a response. Even a wrapped
            # transport must use the actual read completion time.
            observed = _utcnow()
            if now is not None and observed > now:
                raise ValueError('live response after requested cutoff')
            if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
                raise ValueError('empty or oversized source')
            if source['kind'] == 'feed':
                items = parse_feed(raw, source, rejected=rejected)
            elif source['kind'] == 'europepmc':
                items = _paper(raw, source, observed)
            elif source['kind'] == 'document':
                items = [(source['url'], None, raw)]
            else:
                raise ValueError('unknown source kind')
        except (ValueError, OSError, ET.ParseError, KeyError, TypeError, IndexError, OverflowError, RecursionError) as exc:
            errors.append({'url': source['url'], 'error': str(exc)})
            row['failed'] = True
            continue
        row['invalid'] = len(rejected)
        for url, published, body in items:
            if published and datetime.fromisoformat(published) > observed:
                row['future'] += 1
                continue
            try:
                if dry_run:
                    saved = {'domain': domain, 'url': url, 'published_at': published,
                             'content_sha256': hashlib.sha256(body).hexdigest()}
                else:
                    saved = save_item(root or storage_root(), domain, url, published,
                                      source['license'], body, observed_at=observed)
                result.append(saved)
                row['accepted'] += 1
            except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError) as exc:
                row['invalid'] += 1
                errors.append({'url': source['url'], 'error': type(exc).__name__})
        if rejected:
            errors.append({'url': source['url'], 'error': f'invalid feed entries: {len(rejected)}'})
    return {'items': result, 'errors': errors, 'coverage': coverage}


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
