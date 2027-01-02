#!/usr/bin/env python3
"""一次性 Colab 研究任務；完成或失敗都停機。"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo
import os
import tarfile
import tempfile
import hashlib
import gzip
import stat
import unicodedata
import io
import math
import re
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import codex_delegate as delegate
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import wongchoi_paths
from colab_diagnostics import redact, redact_errors

BLOCKED = ('holdout', '_prediction_snapshots', 'prediction_snapshots', '.wongchoi_', '.env', '.key', 'credentials', 'token', 'secret', 'betfair', '.ssh', 'wongchoidata', 'wongchoicontrol')
DEFAULT_HOLDOUT_AFTER = date(2024, 7, 31)
TEXT_SUFFIXES = frozenset({'.json', '.jsonl', '.csv', '.yaml', '.yml', '.txt', '.md', '.py', '.toml', '.ini', '.sh', '.js', '.ts', '.css', '.html'})
BINARY_SUFFIXES = frozenset({'.npz', '.parquet'})
MAX_BYTES = 2 * 1024 ** 3
BUNDLE_MAX = 200 * 1024 ** 2
UPLOAD_CHUNK_MAX = 64 * 1024 ** 2
# colab CLI 每個上載請求寫入死線 30 秒：1 MiB（base64 後約 1.4 MB）只需要約 0.4 Mbps；以前成個 6 MB 檔一次過傳，線一慢就死
UPLOAD_CHUNK_DEFAULT = 1024 ** 2
UPLOAD_ATTEMPTS = 6
DATE_FIELDS = ("date", "meeting_date", "race_date", "Date")
DATE_KEYS = frozenset(k.lower() for k in DATE_FIELDS)
REPLAY_DATE_KEYS = frozenset({'first_seen', 'as_of', 'target_date', 'run_date', 'racedate'})
STRUCTURED_SUFFIXES = frozenset({'.csv', '.jsonl', '.json'})
SAFE_TEXT_SUFFIXES = frozenset({'.py', '.md', '.sh', '.js', '.ts', '.css', '.html'})
UNSCANNED_TEXT_SUFFIXES = frozenset({'.txt', '.yaml', '.yml', '.toml'})
NEW_PER_GPU_ATTEMPTS = 1
NEW_T4_ATTEMPTS = 2
NEW_MAX_ATTEMPTS = 6
NEW_TIMEOUT_MAX = 600
_DATE_ISO_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s].*)')
_DATE_YMD_SLASH_RE = re.compile(r'^(\d{4})/(\d{1,2})/(\d{1,2})(?:$|[T\s].*)')
_DATE_DMY_SLASH_RE = re.compile(r'^(\d{1,2})/(\d{1,2})/(\d{4})(?:$|[T\s].*)')
_CLOCK_RE = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?')
_DATE_COMPACT_RE = re.compile(r'^(\d{4})(\d{2})(\d{2})$')
_UNPARSED_TOKENS = frozenset({'', 'n/a', 'na', 'null', 'none', '-'})
_METADATA_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$')
_EMBEDDED_DATE_RE = re.compile(r'(?<!\d)(?:\d{4}-\d{2}-\d{2}|\d{4}/\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|\d{8})(?!\d)')
_KEY_TOKEN_RE = re.compile(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+')


# Exact archive-relative paths and JSON field paths; never apply to input archives.
HKJC_STATIC_METADATA = {
    '.agents/scripts/hkjc_standard_times.json': {('meta', 'update_date'), ('meta', 'scraped_at')},
    '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/resources/hkjc_draw_style.json': {('last_date',)},
}
# These repo tables have no race date. Bind the existing sanitized bytes as well as the
# archive path; a different version must establish its date provenance again.
_HKJC_RESOURCES = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/resources/'
HKJC_UNDATED_RESOURCES = {
    '.agents/scripts/hkjc_reference_sectionals.json': 'd5a070e452e4e6f79aea93d5b4f2aba71b272cc888e8876309b15df3fa16420c',
    '.agents/scripts/hkjc_standard_times.json': '1298d1b70a4431da55b2cd0e9ec1439f49face24494337f62fef7d910c5d40af',
    _HKJC_RESOURCES + '05_jockey_trainer_tiers.json': 'cbc454c4751ab9e73010f2d3d50fe6d911f8e7a7872d6eaa0bb43b9c6cd0945a',
    _HKJC_RESOURCES + 'hkjc_draw_style.json': '63ee7edd59bc22f4851aee4b160afb486ca877b73176e065ade990d6ef01aa34',
    _HKJC_RESOURCES + 'hkjc_model_blend.json': 'a282d5558fc8d6548f88605e96bacc030deb1f6bc2bd6099fc3f645c125e413d',
    _HKJC_RESOURCES + 'hkjc_trainer_patterns.json': 'a8760ec3273ae6eb6099c7b814be8ac4130bc0d9f91a91a499a5a68970567b59',
}
# EXP-20261229-08 dev corpus. These race files contain no calendar fields; the
# original and nonce-stripped copies both belong to the sealed meeting below.
HKJC_UNDATED_REPLAY = {
    'replay/2021-04-11_ShaTin/Race_1_Logic.json': {
        '2aad493fff6a25ec91d076e4b7111d5c046cb6a09d12066c0e1354e99b1eaf7c',
        '0ce2d068bdfe218c5a3868e033af9ffbb8f789828094be4e3fef3052394cdc94',
    },
    'replay/2022-05-01_ShaTin/Race_1_Logic.json': {
        'e90d0485035c18724c127b4b7ab7ea96cb71f34b0beb6da63f92f6e5d6c3812a',
        'a8501bcb0c31ebb789dd71b4aba3407078e8f38d12aceb3d7367047198a0842c',
    },
    'replay/2023-04-09_ShaTin/Race_1_Logic.json': {
        '729cb84830292b9cce2db5055b5b9d2ea8bd49ce7642503c963b2e82503a0ece',
    },
    'replay/2024-04-14_ShaTin/Race_1_Logic.json': {
        '24cb67c75f2cd5834a9f55ab8ccd7a0fb84b7d3d1be51d061b0d0ab0b429d964',
    },
}
_SECRET_RE = re.compile(
    r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|ghp|gho|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{12,}|\bAKIA[A-Z0-9]{16}\b|\bBearer\s+[A-Za-z0-9._~+/-]+|\b(?:[A-Z0-9]+(?:_[A-Z0-9]+)*_)?(?:PASSWORD|TOKEN|SECRET|KEY)['\"]?\s*[=:]\s*(?:['\"][^'\"\r\n]+['\"]|[^\s,}\]#]+)|(?:/Users/[^/\s'\"]+/WongChoiData|~/WongChoiData|WongChoiControl))"
)

# 封包、主 script 同一般文字檔用：只認真正帳密。`_SECRET_RE` 會將 `key=lambda`、`"key": "x"` 當帳密，
# 44% repo Python 檔會中，用佢掃封包等於停晒所有 Colab replay；直接上傳嘅 .py 照舊用 `_SECRET_RE`。
_CREDENTIAL_NAME = r"(?:[A-Za-z0-9]+[_-])*[a-z0-9]*(?:PASSWORD|PASSWD|SECRET|TOKEN|(?:API|APP|ACCESS|PRIVATE|SECRET)[_-]?KEY)"
_CREDENTIAL_RE = re.compile(
    r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|ghp|gho|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{12,}|\bAKIA[A-Z0-9]{16}\b"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{16,}|\b" + _CREDENTIAL_NAME + r"['\"]?\s*[=:]\s*(?:'[^'\r\n]{4,}'|\"[^\"\r\n]{4,}\"))"
)
_ENV_CREDENTIAL_RE = re.compile(r"(?im)^\s*(?:-\s+)?(?:export\s+)?" + _CREDENTIAL_NAME + r"\s*[=:][ \t]*[^\s'\"#][^\r\n]{3,}")
_CREDENTIAL_COLUMN = re.compile(r'(?i)(password|passwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|credential|token$|(?:^|_)token_)')


TABICL_CATEGORY = 'hkjc_tabicl_prerace'
TABICL_RESOURCE = Path(__file__).resolve().parents[1] / 'skills/hkjc_racing/hkjc_daily_auto/resources/hkjc_tabicl_frozen.json'
TABICL_RESOURCE_SHA256 = '2b71ffecb7e357afd484f66906d3135d3b118209d26ab1fb32dee629db4d45f9'

AU_TABICL_CATEGORY = 'au_tabicl_prerace'
AU_TABICL_RESOURCE = Path(__file__).resolve().parents[1] / 'skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json'
# Fail-closed placeholder until `au_tabicl_freeze.py` runs on the real v3 dev files.
AU_TABICL_RESOURCE_SHA256 = '652d56f03e578896631d94556c3dfea35f79d93112f29224e5621099e3a8ce1d'
_AU_DEV_START = date(2026, 8, 5)
_AU_DEV_END = date(2026, 11, 23)
_AU_ID_COLS = frozenset({'race_id', 'date', 'horse_no', 'horse'})
_AU_FORBIDDEN_COL_RE = re.compile(
    r'(^|_)(odds|market|price|sp|bsp|result|results|finish|pos|actual|'
    r'dividend|dividends|margin|profit|roi|pnl|verdict|flucs|opening|closing|'
    r'starting)(_|$)'
)


def _unique_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate manifest key')
        result[key] = value
    return result


def validate_tabicl(script, inputs, first_start, *, manifest_path=None, clock=None, forbidden_dates=frozenset()):
    try:
        return _validate_tabicl(script, inputs, first_start, manifest_path=manifest_path, clock=clock, forbidden_dates=forbidden_dates)
    except OSError as exc:
        raise ValueError(f'TabICL validation source unavailable: {exc}') from exc


def _validate_tabicl(script, inputs, first_start, *, manifest_path=None, clock=None, forbidden_dates=frozenset()):
    """Validate the exact staged bytes; first_start is supplied by the caller."""
    data = TABICL_RESOURCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != TABICL_RESOURCE_SHA256:
        raise ValueError('TabICL frozen resource hash mismatch')
    frozen = json.loads(data)
    if inspect_file(script)['sha256'] != frozen['cloud_sha256']:
        raise ValueError('TabICL script hash mismatch')
    expected = frozen['training_sha256']
    paths = [Path(p) for p in inputs]
    names = [p.name for p in paths]
    if len(paths) != 4 or len(set(names)) != 4 or set(names) != set(expected) | {'prerace.csv'}:
        raise ValueError('TabICL requires three frozen training files and one prerace.csv')
    for p in paths:
        if p.name in expected and inspect_file(p)['sha256'] != expected[p.name]:
            raise ValueError('TabICL training hash mismatch')
    now = (clock or (lambda: datetime.now(ZoneInfo('Asia/Hong_Kong'))))()
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('clock must return timezone-aware datetime')
    now = now.astimezone(ZoneInfo('Asia/Hong_Kong'))
    try:
        start = datetime.fromisoformat(first_start)
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError('timezone required')
        start = start.astimezone(ZoneInfo('Asia/Hong_Kong'))
    except (TypeError, ValueError) as exc:
        raise ValueError('first race start must be timezone-aware ISO datetime') from exc
    if not manifest_path:
        raise ValueError('TabICL prepare manifest required')
    manifest_path = Path(manifest_path)
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'), object_pairs_hook=_unique_json_keys)
        manifest_hash = manifest['prerace_sha256']
        meeting = manifest['meeting']
        first = manifest['races']['1']['start_utc']
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError('invalid TabICL prepare manifest') from exc
    meeting_path = Path(meeting).resolve()
    if meeting_path.parent != wongchoi_paths.HK_RACING.resolve():
        raise ValueError('TabICL meeting outside trusted HKJC data root')
    current = next(p for p in paths if p.name == 'prerace.csv')
    if inspect_file(current)['sha256'] != manifest_hash:
        raise ValueError('TabICL prepare CSV hash mismatch')
    paper_dir = Path(__file__).resolve().parents[1] / 'skills/hkjc_racing/hkjc_daily_auto'
    sys.path.insert(0, str(paper_dir))
    import hkjc_tabicl_paper as paper
    with tempfile.TemporaryDirectory(prefix='tabicl-verify-') as verify_dir:
        fresh = paper.prepare(meeting_path, Path(verify_dir) / 'prepared')
    if fresh != manifest:
        raise ValueError('TabICL prepare manifest does not match source')
    if start != datetime.fromisoformat(first):
        raise ValueError('TabICL first race start mismatch')
    with current.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f, strict=True)
        header = next(reader, None)
        if header != frozen['input_columns'] or len(set(header)) != len(header):
            raise ValueError('TabICL prerace columns mismatch')
        count = 0
        for row in reader:
            if len(row) != len(header):
                raise ValueError('TabICL malformed row')
            try:
                day = date.fromisoformat(row[header.index('date')])
            except ValueError as exc:
                raise ValueError('invalid prerace date') from exc
            for value in row[1:]:
                if value.strip():
                    try:
                        number = float(value)
                    except ValueError as exc:
                        raise ValueError('non-numeric TabICL feature') from exc
                    if not math.isfinite(number):
                        raise ValueError('non-finite TabICL feature')
            if day in forbidden_dates or day != start.date() or not now.date() <= day <= now.date() + timedelta(days=3):
                raise ValueError('TabICL date outside allowed meeting window')
            count += 1
        if not count or now >= start:
            raise ValueError('empty meeting or first race already started')


def validate_au_tabicl(script, inputs, first_start, *, manifest_path=None, clock=None, forbidden_dates=frozenset()):
    try:
        return _validate_au_tabicl(script, inputs, first_start, manifest_path=manifest_path, clock=clock, forbidden_dates=forbidden_dates)
    except OSError as exc:
        raise ValueError(f'AU TabICL validation source unavailable: {exc}') from exc


def _validate_au_tabicl(script, inputs, first_start, *, manifest_path=None, clock=None, forbidden_dates=frozenset()):
    """Validate staged AU TabICL bytes, schema, hashes, Sydney window, and re-prepare parity."""
    data = AU_TABICL_RESOURCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != AU_TABICL_RESOURCE_SHA256:
        raise ValueError('AU TabICL frozen resource hash mismatch')
    frozen = json.loads(data, object_pairs_hook=_unique_json_keys)
    if not frozen.get('frozen'):
        raise ValueError('AU TabICL resource is not frozen')
    if inspect_file(script)['sha256'] != frozen['cloud_sha256']:
        raise ValueError('AU TabICL script hash mismatch')
    expected = frozen['training_sha256']
    feature_names = sorted(n for n in expected if re.fullmatch(r'features_part_\d{3}\.csv\.gz', n))
    if not feature_names or set(expected) != set(feature_names) | {'train_labels.csv.gz'}:
        raise ValueError('AU TabICL frozen training file list mismatch')
    input_cols = frozen.get('input_columns') or []
    if not input_cols or len(input_cols) != len(set(input_cols)):
        raise ValueError('AU TabICL frozen input_columns invalid')
    if any(_AU_FORBIDDEN_COL_RE.search(str(c).lower()) for c in input_cols):
        raise ValueError('AU TabICL frozen input_columns contain forbidden market/result column')

    paths = [Path(p) for p in inputs]
    names = [p.name for p in paths]
    if len(set(names)) != len(paths) or set(names) != set(expected) | {'prerace.csv'}:
        raise ValueError('AU TabICL training or prerace input list mismatch')
    by_name = {p.name: p for p in paths}
    for name, digest in expected.items():
        if inspect_file(by_name[name])['sha256'] != digest:
            raise ValueError(f'AU TabICL training hash mismatch: {name}')

    # Ensure uploaded training labels carry NO SP/odds columns.
    with gzip.open(by_name['train_labels.csv.gz'], 'rt', encoding='utf-8-sig', newline='') as f:
        lbl_header = next(csv.reader(f, strict=True), None)
        if lbl_header != ['race_id', 'horse_no', 'finish_pos']:
            raise ValueError('AU TabICL train_labels.csv.gz must contain only race_id,horse_no,finish_pos')

    # Ensure training features contain only frozen non-market columns within dev window.
    for feature_name in feature_names:
        with gzip.open(by_name[feature_name], 'rb') as raw:
            if len(raw.read(9_000_000)) >= 9_000_000:
                raise ValueError('AU TabICL training part must be smaller than 9 MB')
        with gzip.open(by_name[feature_name], 'rt', encoding='utf-8-sig', newline='') as f:
            feat_reader = csv.reader(f, strict=True)
            feat_header = next(feat_reader, None)
            if feat_header != input_cols:
                raise ValueError('AU TabICL training features columns mismatch')
            date_idx = feat_header.index('date')
            for row in feat_reader:
                if len(row) != len(feat_header):
                    raise ValueError('AU TabICL malformed training feature row')
                try:
                    tday = date.fromisoformat(row[date_idx])
                except ValueError as exc:
                    raise ValueError('AU TabICL invalid training date') from exc
                if tday < _AU_DEV_START or tday > _AU_DEV_END or tday in forbidden_dates:
                    raise ValueError('AU TabICL training date outside dev window')

    syd = ZoneInfo('Australia/Sydney')
    now = (clock or (lambda: datetime.now(syd)))()
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('clock must return timezone-aware datetime')
    now = now.astimezone(syd)
    try:
        start = datetime.fromisoformat(str(first_start).replace('Z', '+00:00'))
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError('timezone required')
        start = start.astimezone(syd)
    except (TypeError, ValueError) as exc:
        raise ValueError('first race start must be timezone-aware ISO datetime') from exc

    if not manifest_path:
        raise ValueError('AU TabICL prepare manifest required')
    manifest_path = Path(manifest_path)
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'), object_pairs_hook=_unique_json_keys)
        manifest_hash = manifest['prerace_sha256']
        meetings = manifest['meetings']
        races = manifest['races']
        if not isinstance(meetings, list) or not meetings or not isinstance(races, dict) or not races:
            raise ValueError('empty meetings or races')
        race_starts = [datetime.fromisoformat(str(r['start_utc']).replace('Z', '+00:00')) for r in races.values()]
        if any(dt_v.tzinfo is None or dt_v.utcoffset() is None for dt_v in race_starts):
            raise ValueError('race start missing timezone')
        earliest = min(race_starts).astimezone(syd)
        only = manifest.get('only_races')      # 混合排名只交幾場；冇呢欄 = 全場，同以前一樣
        if 'only_races' in manifest and (not isinstance(only, list) or not only or any(type(n) is not int or n < 1 for n in only)):
            raise ValueError('invalid only_races')
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError('invalid AU TabICL prepare manifest') from exc

    trusted_root = wongchoi_paths.AU_RACING.resolve()
    meeting_paths = [Path(m).resolve() for m in meetings]
    if any(mp.parent != trusted_root for mp in meeting_paths):
        raise ValueError('AU TabICL meeting outside trusted AU data root')

    current = by_name['prerace.csv']
    if inspect_file(current)['sha256'] != manifest_hash:
        raise ValueError('AU TabICL prepare CSV hash mismatch')

    paper_dir = Path(__file__).resolve().parents[1] / 'skills/au_racing/au_daily_auto'
    if str(paper_dir) not in sys.path:
        sys.path.insert(0, str(paper_dir))
    import au_tabicl_paper as au_paper
    with tempfile.TemporaryDirectory(prefix='au-tabicl-verify-') as verify_dir:
        fresh = au_paper.prepare(meeting_paths, Path(verify_dir) / 'prepared', clock=lambda: now, races=set(only) if only else None)
    if fresh != manifest:
        raise ValueError('AU TabICL prepare manifest does not match source')
    if start != earliest:
        raise ValueError('AU TabICL first race start mismatch')
    if any(now >= dt_v for dt_v in race_starts):
        raise ValueError('AU TabICL race already started')

    with current.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f, strict=True)
        header = next(reader, None)
        if header != input_cols or len(set(header)) != len(header):
            raise ValueError('AU TabICL prerace columns mismatch')
        if any(_AU_FORBIDDEN_COL_RE.search(c.lower()) for c in header):
            raise ValueError('AU TabICL prerace contains forbidden column')
        date_idx = header.index('date')
        hnum_idx = header.index('horse_no')
        race_idx = header.index('race_id')
        horse_idx = header.index('horse')
        num_indices = [i for i, c in enumerate(header) if c not in _AU_ID_COLS]
        count = 0
        for row in reader:
            if len(row) != len(header):
                raise ValueError('AU TabICL malformed row')
            try:
                day = date.fromisoformat(row[date_idx])
            except ValueError as exc:
                raise ValueError('invalid AU prerace date') from exc
            if not row[hnum_idx].isdigit() or int(row[hnum_idx]) < 1:
                raise ValueError('invalid AU horse_no')
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}\|[a-z0-9]+\|[1-9]\d*', row[race_idx]) or row[race_idx].split('|')[0] != row[date_idx]:
                raise ValueError('invalid AU race_id')
            if row[horse_idx] != 'h' + row[hnum_idx]:
                raise ValueError('invalid AU horse identifier')
            for i in num_indices:
                value = row[i]
                if value.strip():
                    try:
                        number = float(value)
                    except ValueError as exc:
                        raise ValueError('non-numeric AU TabICL feature') from exc
                    if not math.isfinite(number):
                        raise ValueError('non-finite AU TabICL feature')
            if day in forbidden_dates or day != start.date() or not now.date() <= day <= now.date() + timedelta(days=3):
                raise ValueError('AU TabICL date outside allowed Sydney meeting window')
            count += 1
        if not count or now >= start:
            raise ValueError('empty meeting or first race already started')


# D37（Kelvin 2027-01-02）：EXP-20270102-24 用現役 TabICL 補計 2026-10-14～12-20 香港場次機率。
# 窄例外（照 D27／D36）：標題以呢個編號開頭；script、三份凍結訓練表、凍結雲端檔、一份包，全部要對指紋；
# 包欄名要同現役輸入逐欄一樣而且全部喺 D37_COLUMNS，每行日期喺範圍內（包頭尾）。其他單一律照舊。
D37_EXPERIMENT = 'EXP-20270102-24'
D37_START, D37_END = date(2026, 10, 14), date(2026, 12, 20)
D37_PACK_NAME = 'd37_features.csv'
D37_CLOUD_NAME = 'hkjc_tabicl_cloud.py'
D37_PACK_SHA256 = frozenset({'89db2813dac54da5ec30ca3661a0e4b8581424194edd2745910861890011357a'})      # build.py 印出、覆核後先填；空 = 全部拒
D37_SCRIPT_SHA256 = frozenset({'b332dbb37c0e92bad99107978a08354ec0924f31794f0fa8f6f31fa4db5b90c4'})    # colab.py；同上
# 現役輸入有上仗官方獨贏賠率，`raw` 亦含 market_history_delta（上仗 log 賠率）；D37 字面「唔包賠率」。
# Kelvin 2027-01-02 D40 批准一齊上傳（只限以前賽事官方賠率；今場賠率、賽果照拒）。
D37_NEEDS_KELVIN = frozenset((*(f'x_l{i}_odds' for i in range(1, 7)), 'raw'))
D37_PRICE_APPROVED = D37_NEEDS_KELVIN
D37_COLUMNS = frozenset((
    'date', 'n', 'race', 'debut',
    *(f'f_{k}_score' for k in ('class', 'confidence', 'consistency', 'distance', 'draw', 'form', 'formline_strength',
                               'jockey', 'margin_trend', 'race_shape_context', 'risk', 'same_distance_signal', 'speed',
                               'track_going', 'trackwork_trend', 'trainer', 'weight')),
    *(f'm_{k}' for k in ('class_advantage', 'distance_fit', 'form_line', 'horse_health', 'race_shape', 'sectional',
                         'stability', 'trackwork', 'trainer_signal')),
    'x_awt', 'x_cls', 'x_days', 'x_dist', 'x_draw', 'x_field', 'x_hv',
    *(f'x_l{i}_{s}' for i in range(1, 7) for s in ('cls', 'ddist', 'draw', 'lbw', 'pos', 'rating', 'same_surf', 'wt')),
    'x_n_past', 'x_oth_n', 'x_oth_pos', 'x_rating', 'x_same_n', 'x_same_pos', 'x_wt',
))
D37_SKIP_SCAN = frozenset(('features_0.csv', 'features_1.csv', 'features_2.csv', D37_CLOUD_NAME, D37_PACK_NAME))


def _d37_frozen():
    data = TABICL_RESOURCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != TABICL_RESOURCE_SHA256:
        raise ValueError('D37：凍結模型資源雜湊唔對')
    return json.loads(data)


def is_d37(title):
    """標題以 EXP-20270102-24 開頭而且後面唔係數字（-240 唔算）。"""
    return re.match(re.escape(D37_EXPERIMENT) + r'(?!\d)', str(title or '')) is not None


def d37_job(script, inputs, title, *, extras=False, forbidden_dates=frozenset()):
    """唔係 D37 單 → None；係而且全部合格 → 免掃日期嘅檔名；係但唔合格 → 拋（唔會退返一般單）。"""
    if not is_d37(title):
        return None
    if extras:
        raise ValueError('D37：唔准夾資料夾、封包、domain 或者其他類別')
    frozen = _d37_frozen()
    if not D37_PRICE_APPROVED <= D37_NEEDS_KELVIN:
        raise ValueError('D37：批准名單只可以係上仗賠率欄同 raw')
    if inspect_file(script)['sha256'] not in D37_SCRIPT_SHA256:
        raise ValueError('D37：script 指紋未登記')
    paths = {Path(p).name: Path(p) for p in inputs}
    training = frozen['training_sha256']
    if len(paths) != len(inputs) or set(paths) != {*training, D37_CLOUD_NAME, D37_PACK_NAME}:
        raise ValueError('D37：輸入要係三份凍結訓練表、凍結雲端檔同一份包')
    if any(inspect_file(paths[n])['sha256'] != sha for n, sha in training.items()):
        raise ValueError('D37：訓練表雜湊唔對')
    if inspect_file(paths[D37_CLOUD_NAME])['sha256'] != frozen['cloud_sha256']:
        raise ValueError('D37：雲端檔唔係現役版本')
    if inspect_file(paths[D37_PACK_NAME])['sha256'] not in D37_PACK_SHA256:
        raise ValueError('D37：包指紋未登記')
    if forbidden_dates:                          # 訓練表免一般掃描，但明確禁用日期照查
        for name in training:
            with paths[name].open(encoding='utf-8', newline='') as f:
                if any(date.fromisoformat(r['date'][:10]) in forbidden_dates for r in csv.DictReader(f)):
                    raise ValueError('D37：日期喺 --holdout-dates 入面（訓練表）')
    columns = frozen['input_columns']
    missing = [c for c in columns if c not in D37_COLUMNS and c not in D37_PRICE_APPROVED]
    if missing:
        raise ValueError('D37：現役輸入有未批欄：' + ','.join(missing))
    with paths[D37_PACK_NAME].open(encoding='utf-8', newline='') as f:
        reader = csv.reader(f, strict=True)
        header = next(reader, None)
        if header != columns:
            raise ValueError('D37：包欄名同現役輸入唔一樣')
        at, rows = header.index('date'), 0
        for row in reader:
            if len(row) != len(header) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', row[at]):
                raise ValueError('D37：壞行或者冇 ISO 日期')
            if not D37_START <= date.fromisoformat(row[at]) <= D37_END:
                raise ValueError('D37：日期超出 2026-10-14～12-20')
            if date.fromisoformat(row[at]) in forbidden_dates:
                raise ValueError('D37：日期喺 --holdout-dates 入面')
            if not all(re.fullmatch(r'[1-9]\d*', row[header.index(k)]) for k in ('race', 'n')):
                raise ValueError('D37：場次／馬號要係數字')
            for i, cell in enumerate(row):
                if i != at and cell and not math.isfinite(float(cell)):   # float() 拋 ValueError = 唔係數字
                    raise ValueError('D37：特徵要係有限數字或者留空')
            rows += 1
        if not rows:
            raise ValueError('D37：包係空嘅')
    return D37_SKIP_SCAN


def prerace_category(args):
    category = getattr(args, 'job_category', '')
    if category not in ('', TABICL_CATEGORY, AU_TABICL_CATEGORY):
        raise ValueError('unknown job category')
    if category in (TABICL_CATEGORY, AU_TABICL_CATEGORY):
        if (args.input_dir or args.repo_bundle or args.split_input_dirs or args.allow_dirty
                or args.allow_unscanned or args.allow_post_holdout):
            raise ValueError('TabICL disallows extra uploads and overrides')
    elif getattr(args, 'first_race_start', ''):
        raise ValueError('first race start only applies to TabICL')
    return category


def tabicl_options(args):
    return prerace_category(args) == TABICL_CATEGORY


def scan_sensitive_text(text, *, name=None):
    """Reject credentials and private data-root references, without logging values.

    冇 `name` = 直接上傳嘅 .py（最嚴）；有 `name` = 封包成員／主 script／文字檔，用精準樣式。
    """
    if name is None:
        found = _SECRET_RE.search(text)
    else:
        found = _CREDENTIAL_RE.search(text) or (Path(name).suffix.lower() not in ('.py', '.json', '.jsonl') and _ENV_CREDENTIAL_RE.search(text))
    if found:
        raise ValueError('禁止上傳包含敏感資料嘅內容')
    repo = Path(__file__).resolve().parents[2]
    for key, marker in (
        ('WONGCHOI_DATA_ROOT', '.wongchoi_data_root'),
        ('WONGCHOI_AU_DATA_ROOT', '.wongchoi_au_data_root'),
        ('WONGCHOI_HK_DATA_ROOT', '.wongchoi_hk_data_root'),
        ('WONGCHOI_CONTROL_STATE_ROOT', '.wongchoi_control_state_root'),
    ):
        roots = [os.environ.get(key, '')]
        marker_path = repo / marker
        if marker_path.is_file():
            roots.append(marker_path.read_text(encoding='utf-8').strip())
        for root in roots:
            if root and len(root) > 1:
                expanded = str(Path(root).expanduser())
                if root in text or expanded in text:
                    raise ValueError('禁止上傳包含敏感資料根路徑嘅內容')


def scan_sensitive_file(path, *, name=None):
    _, resolved, size = validate_file(path)
    if size > 10 * 1024 * 1024:
        raise ValueError('Python 上傳檔超過敏感掃描上限')
    try:
        text = resolved.read_text(encoding='utf-8')
    except UnicodeError as exc:
        raise ValueError('Python 上傳檔必須係 UTF-8') from exc
    scan_sensitive_text(text, name=name)


def input_kind(path):
    name = str(path).lower()
    if name.endswith('.tar.gz'):
        return 'tar'
    if name.endswith('.gz'):
        return 'text' if Path(name[:-3]).suffix in TEXT_SUFFIXES else 'unknown'
    suffix = Path(name).suffix
    return 'text' if suffix in TEXT_SUFFIXES else 'binary' if suffix in BINARY_SUFFIXES else 'unknown'


def scan_sensitive_content(path, stream):
    try:
        if str(path).lower().endswith('.gz'):
            stream = gzip.GzipFile(fileobj=stream)
        data = stream.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise ValueError('文字上傳檔超過敏感掃描上限')
        logical = str(path)[:-3] if str(path).lower().endswith('.gz') else str(path)
        scan_sensitive_text(data.decode('utf-8-sig'), name=logical)
    except (UnicodeError, gzip.BadGzipFile, EOFError) as exc:
        raise ValueError('文字上傳檔必須係有效 UTF-8') from exc


def reject_queue_unscanned(path, result):
    name = Path(path).name.lower()
    suffix = Path(name.removesuffix('.gz')).suffix
    if suffix in STRUCTURED_SUFFIXES and (result.get('unscanned') or result.get('unparsed')):
        raise ValueError(f'隊列不接受未完整掃描日期嘅資料：{path}')
    if (result.get('unscanned') and Path(name).suffix in UNSCANNED_TEXT_SUFFIXES
            and not re.fullmatch(r'requirements[^/]*\.txt', name)):
        raise ValueError(f'隊列不接受未掃日期格式：{path}')


def validate_queue_member(path, cutoff, *, scan_all_values=False, forbidden_dates=frozenset(), directory=False):
    kind = input_kind(path)
    if kind == 'unknown' or (directory and kind == 'tar'):
        raise ValueError('隊列不接受此輸入格式')
    path, _, _ = validate_file(path)   # 之後一律用展開咗 ~ 嘅路徑
    if kind == 'tar':
        check_tar(path, MAX_BYTES, cutoff, False, scan_all_values=scan_all_values,
                  forbidden_dates=forbidden_dates, strict_formats=True)
        return
    if kind == 'text':
        if not directory and Path(path).suffix.lower() == '.py':
            scan_sensitive_file(path)
        else:
            with Path(path).open('rb') as stream:
                scan_sensitive_content(path, stream)
    result = check_dates(path, cutoff, False, scan_all_values=scan_all_values, forbidden_dates=forbidden_dates, strict_dates=True)
    reject_queue_unscanned(path, result)


def output_key(path):
    return unicodedata.normalize('NFC', str(path)).casefold()


def inspect_result(path, attempt_dir=None):
    p = Path(path).expanduser().absolute()
    if attempt_dir is not None:
        root = Path(attempt_dir).absolute()
        if p.parent != root or root.resolve() != root:
            raise ValueError('結果不在指定 attempt 目錄')
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('結果必須係普通檔案')
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return {'path': str(p), 'bytes': info.st_size, 'sha256': digest.hexdigest()}


def is_date_key(key, *, timestamps=False) -> bool:
    """按詞認日期欄：`Race Date`、`raceDate`、`meeting_date`、`日期` 都算；`updated` 唔算。"""
    text = str(key).strip()
    if text.lower() in DATE_KEYS or '日期' in text:
        return True
    tokens = tuple(tok.lower() for tok in _KEY_TOKEN_RE.findall(text))
    if 'date' in tokens or 'dt' in tokens:
        return True
    if not timestamps:
        return False
    return (any(tok in ('dates', 'datetime', 'timestamp', 'utc') for tok in tokens)
            or tokens[-2:] in (('start', 'time'), ('commence', 'time'))
            or '_'.join(tokens) in REPLAY_DATE_KEYS
            or tokens in (('time',), ('dev', 'start'), ('dev', 'end'), ('since',), ('until',)))


def validate_file(path):
    p = Path(path).expanduser()
    resolved = p.resolve()
    if any(term in str(p).lower() or term in str(resolved).lower() for term in BLOCKED):
        raise ValueError(f'禁止上傳敏感路徑：{p}')
    if not resolved.is_file():
        raise ValueError(f'只接受存在嘅檔案：{p}')
    size = resolved.stat().st_size
    if size > MAX_BYTES:
        raise ValueError(f'檔案超過 2GB：{p}')
    return p, resolved, size


def normalize_output_path(path):
    return str(Path(path).expanduser().resolve())


def member_digest(members):
    """Portable receipt for a collection of (member name, content hash) pairs."""
    raw = json.dumps(sorted(members), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def inspect_file(path):
    p, resolved, size = validate_file(path)
    digest = hashlib.sha256()
    with resolved.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return {'path': str(p), 'bytes': size, 'sha256': digest.hexdigest()}


def copy_and_hash(src, dest):
    _, resolved, _ = validate_file(src)
    digest = hashlib.sha256()
    total = 0
    with resolved.open('rb') as fin, Path(dest).open('wb') as fout:
        for chunk in iter(lambda: fin.read(1024 * 1024), b''):
            total += len(chunk)
            if total > MAX_BYTES:
                raise ValueError(f'檔案超過 2GB：{src}')
            fout.write(chunk)
            digest.update(chunk)
    return {'path': str(dest), 'bytes': total, 'sha256': digest.hexdigest()}


def split_upload(item, temp, chunk_size, index):
    """Split only large uploads, streaming to uniquely named temporary files."""
    if item['bytes'] <= chunk_size:
        return [Path(item['path'])]
    parts = []
    with Path(item['path']).open('rb') as source:
        remaining = item['bytes']
        while remaining:
            part = temp / f'wc-upload-{index:04d}-{len(parts):06d}.part'
            with part.open('wb') as output:
                size = min(chunk_size, remaining)
                while size:
                    data = source.read(min(size, 1024 * 1024))
                    if not data:
                        raise ValueError(f'上傳檔案在分塊期間改變：{item["path"]}')
                    output.write(data)
                    size -= len(data)
                    remaining -= len(data)
            parts.append(part)
        if source.read(1):
            raise ValueError(f'上傳檔案在分塊期間改變：{item["path"]}')
    return parts


def _parse_date(value, *, full=False) -> date | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if text.lower() in _UNPARSED_TOKENS:
        return None
    try:
        if full:
            parts = re.split(r'[T\s]', text, maxsplit=1)
            if len(parts) == 2 and not _CLOCK_RE.fullmatch(parts[1]):
                return None
        if m := _DATE_ISO_RE.match(text):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if m := _DATE_YMD_SLASH_RE.match(text):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if m := _DATE_DMY_SLASH_RE.match(text):
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if m := _DATE_COMPACT_RE.match(text):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return None


def _open_text_stream(path: Path, content=None):
    if content is None:
        return path.open(encoding='utf-8-sig', newline=''), True
    if isinstance(content, (bytes, bytearray)):
        return io.TextIOWrapper(io.BytesIO(content), encoding='utf-8-sig', newline=''), True
    if isinstance(content, str):
        return io.StringIO(content), True
    return io.TextIOWrapper(content, encoding='utf-8-sig', newline=''), False


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('重複 JSON key')
        result[key] = value
    return result


def check_dates(path, cutoff, allow_unscanned=False, content=None, allow_post_holdout=False,
                metadata_fields=frozenset(), scan_all_values=False, forbidden_dates=frozenset(), *, strict_dates=False):
    """Run the existing format/cutoff checks, additionally requiring dated queue records in strict mode."""
    path = Path(path)
    compressed = path.suffix.lower() == '.gz' and not str(path).lower().endswith('.tar.gz')
    suffix = Path(path.stem).suffix.lower() if compressed else path.suffix.lower()
    if suffix not in STRUCTURED_SUFFIXES:
        if suffix in SAFE_TEXT_SUFFIXES and not compressed:   # 非結構化 .gz 照舊要 --allow-unscanned
            return {'path': str(path), 'has_date_field': False, 'parsed': 0, 'unparsed': 0, 'unscanned': False}
        if suffix in UNSCANNED_TEXT_SUFFIXES and not compressed:
            return {'path': str(path), 'has_date_field': False, 'parsed': 0, 'unparsed': 0, 'unscanned': True}
        if not allow_unscanned:
            raise ValueError(f'未支援掃描格式：{path}；需要 --allow-unscanned 同 --title 解釋')
        return {'path': str(path), 'has_date_field': False, 'parsed': 0, 'unparsed': 0, 'unscanned': True}

    # Reuse field classifications across rows without retaining uploaded keys across files.
    date_key = lru_cache(maxsize=512)(is_date_key)
    has_date_field = False
    parsed = unparsed = confirmed = 0
    header_only = False
    meeting_day = None
    if strict_dates and scan_all_values:
        hashes = HKJC_UNDATED_REPLAY.get('/'.join(path.parts[-3:]))
        if hashes:
            if content is None:
                content = path.read_bytes()
            elif hasattr(content, 'read'):
                content = content.read()
            if isinstance(content, (bytes, bytearray)) and hashlib.sha256(content).hexdigest() in hashes:
                meeting_day = path.parent.name[:10]

    def check_day(key, day):
        if day in forbidden_dates:
            raise ValueError(f'禁止日期：{path} {key}={day}')
        if not allow_post_holdout and cutoff is not None and day > cutoff:
            raise ValueError(f'超出日期限制：{path} {key}={day}')

    def record_date(key, item):
        nonlocal has_date_field, parsed, unparsed
        has_date_field = True
        day = _parse_date(item)
        if day is None:
            unparsed += 1
        else:
            parsed += 1
            check_day(key, day)

    def confirm_date(value, field_path, required=False, positional=False):
        """Only a dated field, positional day or calendar key can establish a record's date."""
        nonlocal confirmed
        if isinstance(value, str):
            value = value.strip()
        if not required and not (isinstance(value, str) and value[:1].isdigit()
                                 and (positional or '-' in value or '/' in value)):
            return
        day = _parse_date(value, full=True)
        if (day is None and required and scan_all_values and len(field_path) >= 3
                and field_path[-3] == 'formline_table' and field_path[-1] == 'date'):
            # HKJC formline_table uses DD/MM/YY. Use its own parser only for this field.
            from hkjc_formline_dedupe import _date as formline_date
            parsed_form = formline_date(value)
            if parsed_form != datetime.min:
                day = parsed_form.date()
        if day is None:
            if required:
                raise ValueError(f'日期欄無法解析：{path} {".".join(field_path)}')
            return
        check_day('.'.join(field_path), day)
        if required or positional:
            confirmed += 1

    def scan(value, field_path=(), date_context=False, required=False, positional=False, record_rows=False):
        if isinstance(value, dict):
            dated_keys = 0
            for key, item in value.items():
                current = field_path + (str(key),)
                # Only a scalar metadata value is exempt; arrays and nested data are scanned.
                if current in metadata_fields and isinstance(item, str) and _METADATA_DATE_RE.fullmatch(item) and _parse_date(item):
                    if _parse_date(item) in forbidden_dates:
                        record_date(key, item)
                    continue
                if scan_all_values:
                    for match in _EMBEDDED_DATE_RE.findall(str(key)):
                        record_date('key', match)
                elif _parse_date(key) is not None:
                    record_date('key', key)
                is_field = date_key(key)
                needs_day = False
                if strict_dates:
                    # Replay variant keys are YYYY-MM-DD|venue.
                    key_day = str(key).partition('|')[0]
                    if key_day[:1].isdigit() and _parse_date(key_day, full=True) is not None:
                        confirm_date(key_day, current, required=True)
                        dated_keys += 1
                    needs_day = is_field or date_key(key, timestamps=True)
                    if key == 'race_date_mismatch' and isinstance(item, bool):
                        needs_day = False  # HKJC replay diagnostic
                # In a table envelope each row supplies its date. Subrows of a dated
                # event can inherit the event day (e.g. one race with several runners).
                table = (strict_dates and isinstance(item, list) and key in ('rows', 'records', 'events', 'races')
                         and not any(date_key(k, timestamps=True) and _parse_date(v, full=True) is not None
                                     for k, v in value.items() if isinstance(v, (str, int))))
                scan(item, current, is_field, needs_day, record_rows=table)
            if strict_dates and (required or dated_keys) and (not value or dated_keys != len(value)):
                raise ValueError(f'記錄嘅日期鍵無法解析：{path} {".".join(field_path)}')
        elif isinstance(value, list):
            if required and not value:
                raise ValueError(f'日期欄係空：{path} {".".join(field_path)}')
            dated_rows = missing = False
            for index, item in enumerate(value):
                before = confirmed
                # A positional table row is nested in an array of rows.
                position = isinstance(item, list) or (positional and index == 0)
                scan(item, field_path + (str(index),), date_context, required, positional=position)
                if confirmed == before:
                    missing = True
                elif isinstance(item, (dict, list)):
                    dated_rows = True
            if strict_dates and missing and (dated_rows or record_rows):
                raise ValueError(f'部分記錄缺少日期：{path} {".".join(field_path)}')
        else:
            if strict_dates:
                confirm_date(value, field_path, required, positional)
            if scan_all_values and isinstance(value, str):
                matches = _EMBEDDED_DATE_RE.findall(value)
                for match in matches:
                    record_date('.'.join(field_path), match)
                if not matches and (date_context or _parse_date(value) is not None):
                    record_date('.'.join(field_path), value)
            elif date_context:
                record_date('.'.join(field_path), value)

    def scan_document(value):
        if strict_dates and isinstance(value, list):
            if not value:
                raise ValueError(f'空記錄缺少日期：{path}')
            records = enumerate(value)
        else:
            records = [(None, value)]
        for index, record in records:
            before = confirmed
            location = () if index is None else (str(index),)
            # Scalar rows are used by the frozen dev-day list.
            scan(record, location, required=strict_dates and not isinstance(record, (dict, list)),
                 positional=isinstance(record, list))
            if meeting_day is not None:
                confirm_date(meeting_day, ('meeting',), required=True)
            if strict_dates and confirmed == before:
                raise ValueError(f'記錄缺少可識別日期：{path}')

    if compressed:
        content = gzip.open(path, 'rb') if content is None else gzip.GzipFile(fileobj=content)
    stream, close_stream = _open_text_stream(path, content)
    try:
        if suffix == '.csv':
            reader = csv.DictReader(stream, strict=strict_dates)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)):
                raise ValueError('重複 CSV 欄名')
            if any(_CREDENTIAL_COLUMN.search(col or '') for col in fields):
                raise ValueError('CSV 含帳密欄名，拒絕上傳')
            date_cols = [col for col in fields if date_key(col)]
            required_cols = {col for col in fields if date_key(col, timestamps=True)} if strict_dates else set()
            if strict_dates and not required_cols:
                raise ValueError(f'缺少可識別日期欄：{path}')
            if not scan_all_values:
                has_date_field = bool(date_cols)
            header_only = scan_all_values and bool(required_cols)
            rows = reader if (strict_dates or scan_all_values or date_cols) else ()
            for row in rows:
                header_only = False
                if strict_dates and None in row:
                    raise ValueError(f'第 {reader.line_num} 行有無欄名資料，無法核實日期：{path}')
                if scan_all_values:
                    scan(row)
                else:
                    for col in date_cols:
                        record_date(col, row.get(col))
                    if strict_dates:
                        for col, item in row.items():
                            confirm_date(item, (col,), required=col in required_cols)
        elif suffix == '.jsonl':
            for line in stream:
                if line.strip():
                    scan_document(json.loads(line, object_pairs_hook=unique_pairs))
        else:
            scan_document(json.load(stream, object_pairs_hook=unique_pairs))
    except csv.Error as exc:
        raise ValueError(f'CSV 無法逐行核實日期：{path} ({exc})') from exc
    finally:
        if close_stream:
            stream.close()
        elif isinstance(stream, io.TextIOWrapper):
            stream.detach()

    if has_date_field and parsed == 0:
        if not allow_post_holdout:
            raise ValueError(f'日期欄未掃描（解析 0 筆，未解析 {unparsed} 筆）：{path}；需要 --allow-post-holdout 同 --title 解釋')
        return {'path': str(path), 'has_date_field': True, 'parsed': 0, 'unparsed': unparsed, 'unscanned': True}
    if strict_dates:
        if not confirmed and not header_only:
            raise ValueError(f'缺少可識別日期：{path}')
        return {'path': str(path), 'has_date_field': True, 'parsed': confirmed, 'unparsed': 0, 'unscanned': False}
    return {'path': str(path), 'has_date_field': has_date_field, 'parsed': parsed, 'unparsed': unparsed, 'unscanned': not has_date_field}


def check_tar(path, limit, cutoff=None, allow_unscanned=False, allow_post_holdout=False, hkjc_static_metadata=False, scan_all_values=False, forbidden_dates=frozenset(), strict_formats=False):
    unscanned = []
    with tarfile.open(path, 'r:gz') as archive:
        total = 0
        for member in archive:
            name = Path(member.name)
            if name.is_absolute() or '..' in name.parts or any(x in member.name.lower() for x in BLOCKED):
                raise ValueError(f'禁止上傳封包路徑：{member.name}')
            if not (member.isfile() or member.isdir()):
                raise ValueError(f'封包不接受連結或特殊檔：{member.name}')
            total += member.size
            if total > limit:
                raise ValueError('封包解壓後超過大小上限')
            kind = input_kind(name)
            if member.isfile() and strict_formats and kind in ('unknown', 'tar'):
                raise ValueError('隊列不接受此封包成員格式')
            # r:gz 唔可以倒帶：同一個成員讀第二次會由封包頭重新解壓（一萬四千個檔 = 幾個鐘），所以讀一次、兩項檢查共用
            data = None
            if member.isfile() and kind == 'text' and member.size <= 10 * 1024 ** 2:
                once = archive.extractfile(member)
                try:
                    data = once.read(member.size + 1)
                finally:
                    once.close()
            if member.isfile() and kind == 'text':
                source = archive.extractfile(member) if data is None else io.BytesIO(data)
                try:
                    scan_sensitive_content(name, source)
                finally:
                    source.close()
            if cutoff is not None and member.isfile():
                static_resource = False
                if (Path(member.name).suffix.lower() in STRUCTURED_SUFFIXES or (str(name).lower().endswith('.gz') and Path(name.stem).suffix.lower() in STRUCTURED_SUFFIXES)):
                    static_resource = (hkjc_static_metadata and data is not None and member.name in HKJC_UNDATED_RESOURCES
                                       and hashlib.sha256(data).hexdigest() == HKJC_UNDATED_RESOURCES[member.name])
                    extracted = archive.extractfile(member) if data is None else io.BytesIO(data)
                    try:
                        res = check_dates(member.name, cutoff, allow_unscanned, extracted, allow_post_holdout=allow_post_holdout,
                                          metadata_fields=HKJC_STATIC_METADATA.get(member.name, frozenset()) if hkjc_static_metadata else frozenset(), scan_all_values=scan_all_values, forbidden_dates=forbidden_dates,
                                          strict_dates=strict_formats and not static_resource)
                    finally:
                        if extracted is not None:
                            extracted.close()
                else:
                    res = check_dates(member.name, cutoff, allow_unscanned, allow_post_holdout=allow_post_holdout, forbidden_dates=forbidden_dates)
                if res.get('unscanned'):
                    if strict_formats and not static_resource:
                        reject_queue_unscanned(member.name, res)
                    unscanned.append(member.name)
    if Path(path).stat().st_size > limit:
        raise ValueError('封包超過大小上限')
    return unscanned


def git(repo, *args):
    proc = subprocess.run(['git', '--literal-pathspecs', '-C', str(repo), *args], capture_output=True, timeout=120)
    if proc.returncode:
        raise ValueError(f"git {' '.join(args)} 失敗：{redact(proc.stderr.decode(errors='replace'))[-500:]}")
    return proc.stdout


# 純註解欄（實驗編號會被當成日期）。只清理上載副本，日期檢查本身唔變；'*' = list 每一格。
SANITIZE_FIELDS = {
    _HKJC_RESOURCES + 'hkjc_draw_style.json': (('experiment',),),
    _HKJC_RESOURCES + 'hkjc_model_blend.json': (('fit',),),
    _HKJC_RESOURCES + 'hkjc_trainer_patterns.json': (('source',), ('cells', '*', 'source')),
}


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate JSON key')
    return result


def _drop_field(value, field):
    """Return (copy without field, removed count); every other value is kept as is."""
    head, rest = field[0], field[1:]
    if head == '*':
        if not isinstance(value, list):
            return value, 0
        pairs = [_drop_field(item, rest) for item in value]
        return [x for x, _ in pairs], sum(n for _, n in pairs)
    if not isinstance(value, dict) or head not in value:
        return value, 0
    if not rest:
        return {k: v for k, v in value.items() if k != head}, 1
    child, removed = _drop_field(value[head], rest)
    return {k: child if k == head else v for k, v in value.items()}, removed


def sanitize_bundle(path):
    """Remove only the listed comment fields from the upload copy; the date guard still scans the result."""
    changes = []
    temporary = Path(str(path) + '.sanitized')
    try:
        with tarfile.open(path, 'r:gz') as src, tarfile.open(temporary, 'w:gz') as out:
            for member in src:
                fields = SANITIZE_FIELDS.get(member.name)
                if fields and not member.isfile():
                    raise ValueError('sanitized JSON must be a regular file: ' + member.name)
                stream = src.extractfile(member) if member.isfile() else None
                if fields:
                    raw = stream.read()
                    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
                    if not isinstance(obj, dict):
                        raise ValueError('sanitized JSON must be an object: ' + member.name)
                    removed = {}
                    for field in fields:
                        obj, count = _drop_field(obj, field)
                        if count:
                            removed['.'.join(field)] = count
                    if removed:
                        new_raw = json.dumps(obj, ensure_ascii=False, indent=1).encode('utf-8')
                        if json.loads(new_raw.decode('utf-8')) != obj:
                            raise ValueError('sanitized JSON changed other values: ' + member.name)
                        changes.append(dict(path=member.name, fields=removed,
                                            before_sha256=hashlib.sha256(raw).hexdigest(),
                                            after_sha256=hashlib.sha256(new_raw).hexdigest()))
                        raw = new_raw
                    member.size = len(raw)
                    stream = io.BytesIO(raw)
                out.addfile(member, stream)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return changes


def build_bundle(repo, paths, dest, allow_dirty, repo_commit=None, *, hkjc_static_metadata=False, sanitized=None):
    repo = Path(repo).resolve()
    for item in paths:
        p = Path(item)
        if p.is_absolute() or '..' in p.parts or str(p) in ('', '.'):
            raise ValueError(f'只接受 repo 相對路徑：{item}')
        if any(term in str(p).lower() for term in BLOCKED):
            raise ValueError(f'禁止上傳敏感路徑：{item}')
    if repo_commit and not re.fullmatch(r'[0-9a-f]{40}', repo_commit):
        raise ValueError('invalid repo commit')
    sha = git(repo, 'rev-parse', '--verify', (repo_commit or 'HEAD') + '^{commit}').decode().strip()
    if repo_commit and sha != repo_commit:
        raise ValueError('invalid repo commit')
    dirty = False if repo_commit else bool(git(repo, 'status', '--porcelain', '--untracked-files=normal', '--', *paths))
    if dirty:
        print('⚠️ worktree 有未提交改動', file=sys.stderr)
        if not allow_dirty:
            raise ValueError('需要 --allow-dirty 才可打包 working tree')
        names = git(repo, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *paths).split(b'\0')
        # 同乾淨打包（git archive）一樣跟 .gitattributes 嘅 export-ignore
        marks = subprocess.run(['git', '-C', str(repo), 'check-attr', '-z', '--stdin', 'export-ignore'],
                               input=b'\0'.join(filter(None, names)), capture_output=True, check=True).stdout.split(b'\0')
        ignored = {path for path, value in zip(marks[::3], marks[2::3]) if value == b'set'}
        files = []
        total = 0
        for raw in sorted(set(filter(None, names)) - ignored):
            rel = os.fsdecode(raw)
            p = repo / rel
            if p.is_symlink():
                raise ValueError(f'不接受連結：{rel}')
            if p.is_file():
                total += validate_file(p)[2]
                if total > BUNDLE_MAX:
                    raise ValueError('封包解壓後超過大小上限')
                files.append((p, rel))
        if not files:
            raise ValueError('repo bundle 冇檔案')
        with tarfile.open(dest, 'w:gz') as archive:
            for p, rel in files:
                archive.add(p, arcname=rel, recursive=False)
    else:
        proc = subprocess.run(['git', '--literal-pathspecs', '-C', str(repo), 'archive', '--format=tar.gz', f'--output={dest}', sha, '--', *paths], capture_output=True, timeout=120)
        if proc.returncode:
            raise ValueError(f'git archive 失敗：{redact(proc.stderr.decode(errors="replace"))[-500:]}')
    if hkjc_static_metadata:
        changes = sanitize_bundle(dest)
        if sanitized is not None:
            sanitized.extend(changes)
    check_tar(dest, BUNDLE_MAX)
    return sha, dirty


GPU_CHOICES = ('none', 'T4', 'L4', 'A100', 'G4')
GPU_FALLBACK_CHOICES = GPU_CHOICES[1:]


def done_wrapper(script, nonce, result_path):
    """研究單包裝：腳本成功、拋錯、SystemExit 都一定印 `WC_DONE <nonce> <退出碼>`，再寫遠端結果檔。"""
    # notebook 核心自己嘅 argv 帶 `-f <kernel.json>`，腳本用 parse_args() 會即刻死；隊列唔傳參數，所以只留腳本名（I481）。
    return (f"import json, sys\nsys.argv = [{script!r}]\n_wc_code = 1\ntry:\n"
            f"    _ = runpy.run_path({script!r}, run_name='__main__')\n"
            "    _wc_code = 0\n"
            "except SystemExit as _wc_exit:\n"
            "    _wc_code = 0 if _wc_exit.code is None else int(_wc_exit.code) if isinstance(_wc_exit.code, int) else 1\n"
            "    raise\n"
            "finally:\n"
            f"    try:\n        with open({result_path!r}, 'w') as _wc_file:\n"
            f"            json.dump({{'nonce': {nonce!r}, 'exit_code': _wc_code}}, _wc_file)\n"
            f"    finally:\n        if _wc_code: print('\\nWC_DONE {nonce}', _wc_code, flush=True)\n"
            f"    if not _wc_code: print('\\nWC_DONE {nonce}', _wc_code, flush=True)\n")


def research_outcome(error, done, infra):
    """研究單只有三類：ok／research（見標記而退出碼非零；認證、守門、用量不足都歸呢類，照計次數）／infra（冇標記或者 colab 指令失敗）。"""
    if error is None:
        return 'ok'
    return 'infra' if infra and not done else 'research'


def run_job(args, runner=None):
    with tempfile.TemporaryDirectory(prefix='wc-colab-') as temp:
        return _run_job(args, Path(temp), runner)


def _run_job(args, temp, runner):
    try:
        cutoff = date.fromisoformat(args.holdout_after)
        forbidden_dates = frozenset(date.fromisoformat(x) for item in getattr(args, "holdout_dates", []) for x in item.split(","))
        scan_all_values = getattr(args, 'hkjc_static_metadata', False)
        allow_unscanned = getattr(args, 'allow_unscanned', False)
        if allow_unscanned and not args.title.strip():
            raise ValueError('--allow-unscanned 需要 --title 寫明原因')
        if args.allow_post_holdout and not args.title.strip():
            raise ValueError('--allow-post-holdout 需要 --title 寫明原因')
        cat = prerace_category(args)
        tabicl = cat == TABICL_CATEGORY
        au_tabicl = cat == AU_TABICL_CATEGORY
        source = Path(args.script)
        if source.suffix.lower() != '.py':
            raise ValueError('script 必須係 .py 檔案')
        validate_file(source)
        script_snapshot = temp / 'main-script' / source.name   # 獨立資料夾，免得同 wrapper `wc-run.py` 撞名
        script_snapshot.parent.mkdir()
        script = copy_and_hash(source, script_snapshot)
        scan_sensitive_file(script_snapshot, name=source.name)
        inputs = []
        direct_inputs = []
        unscanned_files = []
        d37 = is_d37(getattr(args, 'title', ''))   # 下面用暫存副本再驗一次
        for i, original in enumerate(args.input):
            source, _, _ = validate_file(original)
            snapshot_dir = temp / f'input-{i}'
            snapshot_dir.mkdir()
            snapshot = snapshot_dir / source.name
            item = copy_and_hash(source, snapshot)
            kind = input_kind(snapshot)
            strict = getattr(args, 'queue_strict', False)
            if strict and kind == 'unknown':
                raise ValueError('隊列不接受此輸入格式')
            if snapshot.suffix.lower() == '.py':
                scan_sensitive_file(snapshot)
            elif kind == 'text':
                with snapshot.open('rb') as source_stream:
                    scan_sensitive_content(snapshot, source_stream)
            if tabicl and source.name == 'prerace.csv':
                scan_res = {'unscanned': False}
            elif au_tabicl and (source.name in ('prerace.csv', 'train_labels.csv.gz') or re.fullmatch(r'features_part_\d{3}\.csv\.gz', source.name)):
                scan_res = {'unscanned': False}
            elif d37 and source.name in D37_SKIP_SCAN:
                scan_res = {'unscanned': False}
            elif kind == 'tar':
                unscanned_files.extend(check_tar(snapshot, MAX_BYTES, cutoff, allow_unscanned, args.allow_post_holdout, scan_all_values=scan_all_values, forbidden_dates=forbidden_dates, strict_formats=strict))
                scan_res = {'unscanned': False}
            else:
                # The staged bytes must also match any path-bound replay receipt.
                with snapshot.open('rb') as staged:
                    scan_res = check_dates(source, cutoff, allow_unscanned, staged, allow_post_holdout=args.allow_post_holdout,
                                           scan_all_values=scan_all_values, forbidden_dates=forbidden_dates, strict_dates=strict)
            if scan_res.get('unscanned'):
                if strict:
                    reject_queue_unscanned(source, scan_res)
                unscanned_files.append(str(source))
            inputs.append({**item, 'path': str(source)})
            direct_inputs.append(item)
        if d37:
            d37_job(script_snapshot, [x['path'] for x in direct_inputs], args.title,
                    extras=bool(args.input_dir or getattr(args, 'repo_bundle', None) or cat or getattr(args, 'domain', '')
                                or scan_all_values),
                    forbidden_dates=forbidden_dates)
        if tabicl or au_tabicl:
            if tabicl:
                validate_tabicl(script_snapshot, [x['path'] for x in direct_inputs], getattr(args, 'first_race_start', ''), manifest_path=getattr(args, 'prepare_manifest', ''), clock=getattr(args, 'clock', None), forbidden_dates=forbidden_dates)
            else:
                validate_au_tabicl(script_snapshot, [x['path'] for x in direct_inputs], getattr(args, 'first_race_start', ''), manifest_path=getattr(args, 'prepare_manifest', ''), clock=getattr(args, 'clock', None), forbidden_dates=forbidden_dates)
        archives = []
        actual_members = []
        input_dirs = []
        for index, directory in enumerate(args.input_dir):
            root = Path(directory).expanduser()
            if root.is_symlink() or not root.is_dir():
                raise ValueError(f'只接受存在嘅非連結資料夾：{root}')
            if any(term in str(root).lower() or term in str(root.resolve()).lower() for term in BLOCKED):
                raise ValueError(f'禁止上傳敏感路徑：{root}')
            files = []
            total = 0
            groups = []
            dir_members = []
            for p in sorted(root.rglob('*')):
                if p.is_symlink():
                    raise ValueError(f'不接受連結：{p}')
                if p.is_dir():
                    continue
                item = inspect_file(p)
                if total + item['bytes'] > MAX_BYTES:
                    if not getattr(args, 'split_input_dirs', False):
                        raise ValueError(f'資料夾超過 2GB：{root}')
                    groups.append(files)
                    files, total = [], 0
                if getattr(args, 'queue_strict', False) and getattr(args, 'expected_hashes', None) is None:
                    validate_queue_member(p, cutoff, scan_all_values=scan_all_values, forbidden_dates=forbidden_dates, directory=True)
                elif not getattr(args, 'queue_strict', False):
                    check_dates(p, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout, scan_all_values=scan_all_values, forbidden_dates=forbidden_dates)
                dir_members.append((p.relative_to(root).as_posix(), item['sha256']))
                files.append(p)
                total += item['bytes']
            groups.append(files)
            digest = member_digest(dir_members)
            input_dirs.append({'path': str(root), 'count': len(dir_members), 'bytes': sum(p.stat().st_size for group in groups for p in group), 'sha256': digest})
            for part, group in enumerate(groups):
                suffix = f'-part-{part}' if part else ''
                dest = temp / f'wc-input-{index}{suffix}.tar.gz'
                with tarfile.open(dest, 'w:gz') as archive:
                    for p in group:
                        archive.add(p, arcname=str(Path(root.name) / p.relative_to(root)), recursive=False)
                strict = getattr(args, 'queue_strict', False)
                unscanned_files.extend(check_tar(dest, MAX_BYTES, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout, scan_all_values=scan_all_values, forbidden_dates=forbidden_dates, strict_formats=strict))
                if getattr(args, 'expected_hashes', None) is not None:
                    with tarfile.open(dest, 'r:gz') as packed:
                        for member in packed:
                            if not member.isfile():
                                raise ValueError('queued input contains non-file member')
                            rel = Path(member.name).relative_to(root.name).as_posix()
                            digest = hashlib.sha256()
                            with packed.extractfile(member) as stream:
                                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                                    digest.update(chunk)
                            actual_members.append((str(root), rel, digest.hexdigest()))
                archives.append((inspect_file(dest), '/content', 'input'))
        expected = getattr(args, 'expected_hashes', None)
        if expected is not None:
            expected_files = [x['sha256'] for x in expected if 'input_dir' not in x]
            actual_files = [script['sha256']] + [x['sha256'] for x in direct_inputs]
            expected_members = [(x['input_dir'], x['relative_path'], x['sha256']) for x in expected if 'input_dir' in x]
            if actual_files != expected_files or sorted(actual_members) != sorted(expected_members):
                raise ValueError('queued input sha256 changed')
        git_sha, dirty = None, False
        bundle_sanitized = []
        if args.repo_bundle:
            repo = Path(git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
            dest = temp / 'wc-repo.tar.gz'
            git_sha, dirty = build_bundle(repo, args.repo_bundle, dest, args.allow_dirty, getattr(args, 'repo_commit', '') or None, hkjc_static_metadata=scan_all_values, sanitized=bundle_sanitized)
            unscanned_files.extend(check_tar(dest, BUNDLE_MAX, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout, hkjc_static_metadata=scan_all_values, scan_all_values=scan_all_values, forbidden_dates=forbidden_dates, strict_formats=getattr(args, 'queue_strict', False)))
            archives.append((inspect_file(dest), '/content/repo', 'repo'))
        outputs = []
        for item in args.output:
            remote, sep, local = item.partition(':')
            if not sep or not remote.startswith('/content/') or not local:
                raise ValueError(f'輸出格式要係 /content/遠端檔:本機檔：{item}')
            outputs.append((remote, os.path.abspath(os.path.expanduser(local))))
        if len({output_key(local) for _, local in outputs}) != len(outputs):
            raise ValueError('輸出目的地重複')
        direct = [script] + direct_inputs
        names = [Path(x['path']).name for x in direct] + [Path(x[0]['path']).name for x in archives]
        if len(names) != len(set(names)):
            raise ValueError('上傳檔案名稱重複')
        if not args.workdir.startswith('/content/') or '..' in Path(args.workdir).parts:
            raise ValueError('workdir 必須位於 /content/ 內')
        chunk_size = getattr(args, 'upload_chunk_bytes', None)
        if chunk_size is None:
            chunk_size = os.environ.get('WC_COLAB_UPLOAD_CHUNK_BYTES', UPLOAD_CHUNK_DEFAULT)
        chunk_size = int(chunk_size)
        if not 0 < chunk_size <= UPLOAD_CHUNK_MAX:
            raise ValueError('上傳分塊大小必須介乎 1 至 67108864 bytes')
        uploads = direct + [x[0] for x in archives]
        upload_parts = [split_upload(item, temp, chunk_size, i) for i, item in enumerate(uploads)]
        remote_names = [part.name for parts in upload_parts for part in parts]
        if len(remote_names) != len(set(remote_names)):
            raise ValueError('上傳分塊名稱重複')
        if any(part.name in names for parts in upload_parts if len(parts) > 1 for part in parts):
            raise ValueError('上傳分塊名稱同原檔重複')
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        args.result_record = {'error_stage': 'preflight', 'error': redact(f'{type(exc).__name__}: {exc}')}
        print(f'⛔ {redact(str(exc))}', file=sys.stderr)
        return 2
    session = getattr(args, 'session_name', None) or 'wc-' + uuid.uuid4().hex
    gpu_requested = args.gpu
    gpu_list = list(dict.fromkeys([args.gpu] + list(getattr(args, 'gpu_fallbacks', None) or [])))
    if args.gpu != 'none' and not getattr(args, 'no_t4_fallback', False) and 'T4' not in gpu_list:
        gpu_list.append('T4')
    commands = [['colab', 'new', '-s', session] + ([] if args.gpu == 'none' else ['--gpu', args.gpu])]
    for parts in upload_parts:
        for part in parts:
            commands.append(['colab', 'upload', '-s', session, str(part), '/content/' + part.name])
    if args.pip:
        commands.append(['colab', 'install', '-s', session] + args.pip)
    wrapper = temp / 'wc-run.py'
    research = not cat                   # 正式 TabICL 單照行原有包裝同判法
    nonce = uuid.uuid4().hex
    pythonpaths = ['/content/repo'] + ['/content/repo/' + p for p in args.repo_bundle]
    upload_manifest = [(('/content/' + Path(item['path']).name),
                        ['/content/' + p.name for p in parts], item['sha256'])
                       for item, parts in zip(uploads, upload_parts)]
    wrapper.write_text('import hashlib, os, runpy, shutil, sys, tarfile\n' +
        f'manifest = {upload_manifest!r}\n' +
        "for target, parts, expected in manifest:\n"
        "    if len(parts) > 1:\n"
        "        with open(target, 'wb') as out:\n"
        "            for part in parts:\n"
        "                with open(part, 'rb') as source:\n"
        "                    shutil.copyfileobj(source, out, 1024 * 1024)\n"
        "    digest = hashlib.sha256()\n"
        "    with open(target, 'rb') as source:\n"
        "        for block in iter(lambda: source.read(1024 * 1024), b''):\n"
        "            digest.update(block)\n"
        "    if digest.hexdigest() != expected:\n"
        "        raise RuntimeError('SHA-256 mismatch: ' + target)\n"
        "    if len(parts) > 1:\n"
        "        for part in parts: os.remove(part)\n" +
        '\n'.join(f"os.makedirs({dest!r}, exist_ok=True)\nwith tarfile.open({('/content/' + Path(item['path']).name)!r}, 'r:gz') as t: t.extractall({dest!r}, filter='data')" for item, dest, _ in archives) +
        f"\nos.makedirs({args.workdir!r}, exist_ok=True)\nos.chdir({args.workdir!r})\n" +
        f"sys.path[:0] = {pythonpaths!r}\nos.environ['PYTHONPATH'] = os.pathsep.join({pythonpaths!r} + [os.environ.get('PYTHONPATH', '')])\n" +
        # 一定要接住回傳值：否則 notebook 會印晒腳本 globals，撞到 regex 之類會炸，計成功都當失敗。
        (done_wrapper('/content/' + Path(script['path']).name, nonce, f'/content/wc_done-{nonce}.json') if research else
         f"_ = runpy.run_path({('/content/' + Path(script['path']).name)!r}, run_name='__main__')\n"))
    commands.append(['colab', 'exec', '-s', session, '-f', str(wrapper), '--timeout', str(args.timeout)])
    commands.extend([['colab', 'download', '-s', session, remote, local] for remote, local in outputs])
    stop = ['colab', 'stop', '-s', session]
    if args.dry_run:
        for item in uploads:
            print(f"上傳 {item['path']} ({item['bytes']} bytes)")
        for name in dict.fromkeys(unscanned_files):
            print(f"⚠️ 未做日期掃描：{name}")
        for cmd in commands + [stop]:
            print(' '.join(cmd))
        return 0
    call = runner or subprocess.run
    before = delegate.read_colab_usage(runner=runner)
    started = time.time()
    error = None
    results = []
    selected_gpu = gpu_requested
    gpu_503 = []
    owned = False
    unverified = False
    stage = 'new'
    done, infra, finished = None, False, False
    quota_ok = bool(before) and before.get('balance', 0) > 0      # 讀唔到用量（未登入）或者冇點數：開機失敗唔當基建錯
    try:
        for cmd in commands:
            stage = cmd[1]
            if (tabicl or au_tabicl) and stage == 'upload':
                if tabicl:
                    validate_tabicl(script_snapshot, [x['path'] for x in direct_inputs], getattr(args, 'first_race_start', ''), manifest_path=getattr(args, 'prepare_manifest', ''), clock=getattr(args, 'clock', None), forbidden_dates=forbidden_dates)
                else:
                    validate_au_tabicl(script_snapshot, [x['path'] for x in direct_inputs], getattr(args, 'first_race_start', ''), manifest_path=getattr(args, 'prepare_manifest', ''), clock=getattr(args, 'clock', None), forbidden_dates=forbidden_dates)
                if [inspect_file(x['path'])['sha256'] for x in direct] != [x['sha256'] for x in direct]:
                    raise ValueError('staged input sha256 changed')
                for item, parts in zip(uploads, upload_parts):
                    digest = hashlib.sha256()
                    for part in parts:
                        with part.open('rb') as stream:
                            for block in iter(lambda: stream.read(1024 * 1024), b''):
                                digest.update(block)
                    if digest.hexdigest() != item['sha256']:
                        raise ValueError('upload parts sha256 changed')
            if cmd[1] == 'new':
                high_attempts = 0
                new_timeout = min(args.timeout, NEW_TIMEOUT_MAX)
                proc = None
                for gpu in gpu_list:
                    if gpu != 'T4' and high_attempts >= NEW_MAX_ATTEMPTS:
                        continue
                    selected_gpu = gpu
                    args.gpu = selected_gpu
                    new_cmd = ['colab', 'new', '-s', session] + ([] if gpu == 'none' else ['--gpu', gpu])
                    max_tries = NEW_T4_ATTEMPTS if gpu == 'T4' else NEW_PER_GPU_ATTEMPTS
                    is_503 = False
                    for attempt in range(max_tries):
                        if gpu != 'T4':
                            high_attempts += 1
                        proc = call(new_cmd, capture_output=True, text=True, timeout=new_timeout)
                        is_503 = bool(proc.returncode and '503' in ((proc.stderr or '') + (proc.stdout or '')))
                        if not is_503:
                            break
                        if attempt < max_tries - 1 and runner is None:
                            time.sleep(120)
                    if is_503 and gpu != 'none' and gpu not in gpu_503:
                        gpu_503.append(gpu)
                    if not is_503:
                        break
            elif research and cmd[1] == 'exec':
                try:
                    proc = call(cmd, capture_output=True, text=True, timeout=args.timeout + 60)
                    out = (proc.stdout or '') + (proc.stderr or '')
                except subprocess.TimeoutExpired as exc:      # CLI 卡死：已收到嘅輸出（可能係 bytes）照搵標記
                    out = ''.join(x.decode(errors='replace') if isinstance(x, bytes) else x or '' for x in (exc.output, exc.stderr))
                found = re.search(rf'WC_DONE {nonce} (-?\d+)\b', out)
                done = int(found.group(1)) if found else None     # 只信標記，唔睇退出碼同錯誤文字
                if done != 0:
                    raise RuntimeError(('exec 冇完成標記' if done is None else f'研究腳本退出碼 {done}') + '：' + redact(out)[-500:])
                continue
            else:
                # 上載係覆寫同一個遠端檔，重試安全；全部傳完仲會對 SHA-256
                for attempt in range(UPLOAD_ATTEMPTS if cmd[1] == 'upload' else 1):
                    if attempt and runner is None:
                        time.sleep(10 * attempt)
                    proc = call(cmd, capture_output=True, text=True, timeout=args.timeout + (60 if cmd[1] == 'exec' else 0))
                    if not proc.returncode:
                        break
            if cmd[1] == 'new' and proc.returncode == 0:
                owned = True
                callback = getattr(args, 'ownership_callback', None)
                if callback:
                    callback(session, time.time())
            if proc.returncode:
                raise RuntimeError(f"{cmd[1]} 失敗：{redact(proc.stderr or proc.stdout or '')[-500:]}")
        for _, local in outputs:
            results.append(inspect_result(local, getattr(args, 'result_dir', None)))
        finished = True
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        error = redact(str(exc))
        if stage == 'new' and not owned and isinstance(exc, (OSError, subprocess.SubprocessError)):
            unverified = True
        # colab 指令失敗或者冇標記＝基建錯；ValueError 係我哋自己守門，唔算
        infra = research and not isinstance(exc, ValueError) and (stage != 'new' or quota_ok)
    finally:
        if research and error is None and not finished:   # 未捕捉例外照樣會停機：提早交出嘅結果唔准寫成功
            error = '執行中斷（未捕捉例外）'
        execution_ok = error is None
        if research:                     # 執行結果一有就先交出去，之後先停機同查用量
            args.result_record = {'session_name': session, 'owned': owned, 'unverified': unverified, 'error_stage': stage if error else None,
                                  'execution_ok': execution_ok, 'error': error, 'outputs': results, 'outcome': research_outcome(error, done, infra)}
            callback = getattr(args, 'result_callback', None)
            if callback:
                try:
                    callback(args.result_record)
                except OSError as exc:
                    error = (error + '；' if error else '') + f'保存結果失敗：{type(exc).__name__}'
                    infra = True
            executed_error = error
        try:
            proc = call(stop, capture_output=True, text=True, timeout=60) if owned else None
            if proc is not None and proc.returncode:
                error = (error + '；' if error else '') + '停機失敗（詳情已隱藏）'
        except (OSError, subprocess.SubprocessError) as exc:
            error = (error + '；' if error else '') + f'停機失敗：{type(exc).__name__}'
    infra = infra or (research and error != executed_error)      # 停機失敗＝基建錯
    after = delegate.read_colab_usage(runner=runner)
    record = {'session_name': session, 'owned': owned, 'unverified': unverified, 'error_stage': stage if error else None, 'ts': started, 'title': args.title, 'script': script, 'git_sha': git_sha, 'dirty': dirty,
              'repo_bundle': args.repo_bundle, 'bundle_sanitized': bundle_sanitized, 'inputs': inputs, 'input_dirs': input_dirs, 'archives': [x[0] for x in archives],
              'holdout_after': args.holdout_after, 'holdout_dates': sorted(map(str, forbidden_dates)), 'allow_post_holdout': args.allow_post_holdout, 'allow_unscanned': allow_unscanned,
              'gpu_requested': gpu_requested, 'gpu': selected_gpu, 'gpu_503': gpu_503,
              'seconds': round(time.time() - started, 1), 'execution_ok': execution_ok, 'cu_before': before,
              'cu_after': after, 'ok': error is None, 'error': error, 'outputs': results}
    if research:
        record['outcome'] = research_outcome(error, done, infra)
    args.result_record = record
    try:
        ledger = delegate.control_root() / 'colab_jobs.jsonl'
        ledger.parent.mkdir(parents=True, exist_ok=True)
        record = {**record, **store_inputs(ledger.parent, session, inputs)}
        with ledger.open('a', encoding='utf-8') as f:
            f.write(json.dumps(redact_errors(record), ensure_ascii=False) + '\n')
    except OSError as exc:
        print(f'⛔ 記帳失敗：{redact(str(exc))}', file=sys.stderr)
        return 1
    print('完成' if error is None else f'⛔ {error}')
    return 0 if error is None else 1


def store_inputs(control, session, inputs):
    """逐檔清單另存壓縮檔，帳簿只記數量同指紋（2026-12-23：105 行食咗 160 MB，每次開工都成份讀）。"""
    raw = json.dumps(inputs, ensure_ascii=False).encode('utf-8')
    if len(raw) <= 4096:
        return {}
    digest = hashlib.sha256(raw).hexdigest()
    path = Path(control) / 'colab_inputs' / f'{session}-{digest[:12]}.json.gz'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(gzip.compress(raw, mtime=0))
    os.replace(tmp, path)
    return {'inputs': [], 'inputs_count': len(inputs), 'inputs_sha256': digest,
            'inputs_file': str(path.relative_to(control))}


def status():
    usage = delegate.read_colab_usage()
    print(f"Colab 剩餘：{usage['balance']:.1f} CU" if usage else 'Colab 額度讀唔到')
    jobs = []
    try:
        for line in (delegate.control_root() / 'colab_jobs.jsonl').read_text().splitlines():
            try:
                item = json.loads(line)
                if item.get('ts', 0) >= time.time() - 30 * 86400:
                    jobs.append(item)
            except (ValueError, TypeError):
                continue
    except OSError:
        pass
    measured = [max(0, x['cu_before']['balance'] - x['cu_after']['balance']) for x in jobs
                if x.get('cu_before') and x.get('cu_after')]
    print(f'近 30 日：{len(jobs)} 個任務，{sum(measured):.1f} CU（{len(measured)} 個有前後讀數）')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--redact-existing', action='store_true', help='只讀統計本機帳簿需要遮密嘅舊行')
    parser.add_argument('--dry-run', action='store_true', help='只讀統計')
    sub = parser.add_subparsers(dest='command')
    run = sub.add_parser('run')
    run.add_argument('--script', required=True)
    run.add_argument('--job-category', default='')
    run.add_argument('--first-race-start', default='')
    run.add_argument('--prepare-manifest', default='')
    run.add_argument('--input', action='append', default=[])
    run.add_argument('--input-dir', action='append', default=[])
    run.add_argument('--split-input-dirs', action='store_true', help='分拆超過 2GB 的資料夾；每個封包維持 2GB 上限')
    run.add_argument('--upload-chunk-bytes', type=int, help='每塊上傳大小（預設 1 MiB，最多 64 MiB；亦可設定 WC_COLAB_UPLOAD_CHUNK_BYTES）')
    run.add_argument('--repo-bundle', action='append', default=[])
    run.add_argument('--allow-dirty', action='store_true')
    run.add_argument('--allow-unscanned', action='store_true')
    run.add_argument('--workdir', default='/content/repo')
    run.add_argument('--holdout-after', default=DEFAULT_HOLDOUT_AFTER.isoformat())
    run.add_argument('--holdout-dates', action='append', default=[], help='逗號分隔禁止日期，可重複；同時保留截止日期守門')
    run.add_argument('--allow-post-holdout', action='store_true')
    run.add_argument('--hkjc-static-metadata', action='store_true', help='Allow only designated HKJC repo metadata dates')
    run.add_argument('--output', action='append', default=[])
    run.add_argument('--gpu', choices=GPU_CHOICES, default='none')
    run.add_argument('--gpu-fallback', dest='gpu_fallbacks', action='append', choices=GPU_FALLBACK_CHOICES)
    run.add_argument('--no-t4-fallback', action='store_true')
    run.add_argument('--timeout', type=int, default=3600)
    run.add_argument('--title', default='')
    run.add_argument('--pip', action='append', default=[])
    run.add_argument('--dry-run', action='store_true', default=argparse.SUPPRESS)
    sub.add_parser('status')
    audit = sub.add_parser('redact-existing', help='只統計本機帳簿需要遮密嘅舊行')
    audit.add_argument('--dry-run', action='store_true', default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.redact_existing or args.command == 'redact-existing':
        count = 0
        try:
            with (delegate.control_root() / 'colab_jobs.jsonl').open(encoding='utf-8') as stream:
                for line in stream:
                    row = json.loads(line)
                    error = row.get('error')
                    if isinstance(error, str) and redact(error) != error:
                        count += 1
        except (OSError, ValueError, AttributeError):
            print('帳簿讀取失敗', file=sys.stderr)
            return 1
        print(f'需要遮密的行數：{count}（只讀）')
        return 0
    if not args.command:
        parser.error('請指定命令或 --redact-existing')
    return run_job(args) if args.command == 'run' else status()


if __name__ == '__main__':
    sys.exit(main())
