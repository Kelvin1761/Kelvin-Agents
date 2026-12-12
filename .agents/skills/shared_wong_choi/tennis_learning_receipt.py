"""Validate the separately sealed completion receipt for tennis schema 3."""
import hashlib
import json
import re
from datetime import datetime, timezone


def _time(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('invalid_receipt')
    return parsed.astimezone(timezone.utc)


def validate_receipt(seal, manifest_bytes, event_id, receipt_bytes, receipt_manifest_bytes, seal_dir=None):
    if seal.get('schema_version', 1) != 3:
        return None
    if receipt_bytes is None or receipt_manifest_bytes is None:
        raise ValueError('missing_receipt')
    try:
        receipt = json.loads(receipt_bytes)
        manifest = json.loads(receipt_manifest_bytes)
        files = manifest['files']
        matches = [f for f in files if f.get('name') == 'learning_seal_receipt.json']
        if (manifest.get('domain') != 'tennis' or manifest.get('append_only') is not True
                or manifest.get('event_id') != seal['match_date'] or len(matches) != 1
                or matches[0].get('sha256') != hashlib.sha256(receipt_bytes).hexdigest()
                or receipt['seal_manifest_sha256'] != hashlib.sha256(manifest_bytes).hexdigest()
                or receipt['run_id'] != seal['run_id'] or receipt['match_date'] != seal['match_date']
                or (seal_dir is not None and receipt['seal_dir'] != seal_dir)):
            raise ValueError('invalid_receipt')
        published = _time(receipt['published_at'])
        if published != _time(manifest['created_at']) or published < _time(seal['sealed_at']):
            raise ValueError('invalid_receipt')
        event = receipt['events'][str(event_id)]
        earliest = _time(event['earliest_start_utc'])
        if published >= earliest:
            raise ValueError('late_receipt')
        if event['status'] != 'ok' or event.get('reason') is not None:
            raise ValueError('invalid_receipt')
        return published
    except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('invalid_receipt') from exc


def receipt_for_path(seal_path, seal):
    root = seal_path.parents[3] / 'Learning_Seal_Receipt' / str(seal.get('run_id', ''))
    paths = [p for p in root.glob('*/learning_seal_receipt.json')
             if re.fullmatch(r'\d{8}T\d{6}\.\d{6}[+-]\d{4}-[0-9a-f]{12}', p.parent.name)]
    if len(paths) != 1:
        return None, None
    try:
        return paths[0].read_bytes(), (paths[0].parent / 'manifest.json').read_bytes()
    except OSError:
        return None, None
