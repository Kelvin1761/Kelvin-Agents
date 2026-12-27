"""Read the meeting inventory without mistaking a partial extraction for a full day."""
import hashlib
import fnmatch
import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[4]
for _path in (_ROOT, _ROOT / ".agents/skills"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from wongchoi_paths import hkjc_prediction_snapshot_dir
from shared_wong_choi.immutable_snapshot import bounded_regular_read


class InventoryReadFailure(OSError):
    """讀唔到或格式壞（封存離線、manifest 壞、缺檔、meeting_date 唔係字串）：要重試，唔係已確認漏場。"""


def _inventory(data, meeting):
    count = data['expected_races']
    if type(count) is not int or not 0 < count <= 100:
        raise ValueError('invalid expected races')
    if 'meeting_date' in data and not isinstance(data['meeting_date'], str):
        raise InventoryReadFailure('readiness meeting_date is not a string')
    if 'meeting_date' in data and data['meeting_date'].replace('/', '-') != meeting.name[:10]:
        raise ValueError('readiness meeting date mismatch')
    if 'races' in data:
        numbers = [row['race'] for row in data['races']]
        if len(numbers) != count or any(type(n) is not int or n < 1 or n > 100 for n in numbers) or len(set(numbers)) != count:
            raise ValueError('invalid readiness race list')
        return count, set(numbers)
    return count, set(range(1, count + 1))


def _local_numbers(meeting: Path, pattern: str, regex: str) -> list[int]:
    return sorted(int(m.group(1)) for path in meeting.iterdir() if fnmatch.fnmatch(path.name, pattern) if (m := re.fullmatch(regex, path.name)))


def _local_full_day(data, count, numbers, meeting) -> bool:
    """本機 readiness 係完整全日：ready、場號連續，排位表同 Logic 逐場一份。"""
    full = list(range(1, count + 1))
    return (data.get('status') == 'ready' and 'races' in data and sorted(numbers) == full
            and _local_numbers(meeting, '* Race * 排位表.md', r'\d{2}-\d{2} Race ([1-9][0-9]?) 排位表\.md') == full
            and _local_numbers(meeting, 'Race_*_Logic.json', r'Race_([1-9][0-9]?)_Logic\.json') == full)


def expected_races(meeting: Path) -> int:
    current = json.loads(bounded_regular_read(meeting / 'Extraction_Readiness.json'))
    count, numbers = _inventory(current, meeting)
    try:
        if _local_full_day(current, count, numbers, meeting):
            return count    # 本機全日清單已交叉核實，唔使讀封存
        return _sealed_expected_races(meeting, current, count, numbers)
    except (OSError, RuntimeError, KeyError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        # SnapshotArchiveOffline 係 RuntimeError；InventoryReadFailure 本身係 OSError
        if isinstance(exc, InventoryReadFailure):
            raise
        raise InventoryReadFailure(f'{type(exc).__name__}: {exc}') from exc


def _sealed_expected_races(meeting: Path, current: dict, count: int, numbers: set) -> int:
    # 壞 manifest／缺檔由 expected_races 轉做 InventoryReadFailure，唔再靜靜跳過
    snapshots = hkjc_prediction_snapshot_dir(meeting)
    local = {int(m.group(1)) for path in meeting.iterdir()
             if (m := re.search(r'Race ([1-9][0-9]?) 排位表\.md$', path.name))}
    try:
        snapshot_dirs = sorted(snapshots.iterdir(), reverse=True)
    except FileNotFoundError:
        snapshot_dirs = []
    for folder in snapshot_dirs:
        if not folder.is_dir():
            continue
        manifest_path = folder / 'manifest.json'
        try:
            manifest_path.stat()
        except FileNotFoundError:
            continue
        try:
            manifest = json.loads(bounded_regular_read(manifest_path))
        except ValueError as exc:
            raise InventoryReadFailure(f'invalid manifest: {exc}') from exc
        entries = [row for row in manifest['files'] if row['name'] == 'Extraction_Readiness.json']
        if manifest.get('immutable_prediction_snapshot') is not True:
            continue
        if not entries:
            cards = {}
            for row in manifest['files']:
                match = re.fullmatch(r'\d{2}-\d{2} Race ([1-9][0-9]?) 排位表\.md', row['name'])
                if match:
                    cards[int(match.group(1))] = row
            if cards and set(cards) == local == set(range(1, len(cards) + 1)) and numbers <= local:
                try:
                    valid = all(hashlib.sha256(bounded_regular_read(manifest_path.parent / row['name'])).hexdigest() == row['sha256']
                                for row in cards.values())
                except ValueError as exc:
                    raise InventoryReadFailure(f'invalid sealed racecard: {exc}') from exc
                if not valid:
                    raise InventoryReadFailure('sealed racecard hash mismatch')
                return len(cards)
            continue
        if len(entries) != 1:
            continue
        try:
            raw = bounded_regular_read(manifest_path.parent / 'Extraction_Readiness.json')
        except ValueError as exc:
            raise InventoryReadFailure(f'invalid sealed readiness: {exc}') from exc
        if hashlib.sha256(raw).hexdigest() != entries[0]['sha256']:
            raise InventoryReadFailure('sealed readiness hash mismatch')
        sealed_count, sealed_numbers = _inventory(json.loads(raw), meeting)
        # 封存 readiness 本身可能係局部補抽（例如只有 R1）：本機排位表多過佢就唔係全日清單
        if sealed_numbers != set(range(1, sealed_count + 1)) or not local <= sealed_numbers:
            continue
        if not numbers <= sealed_numbers:
            raise ValueError('readiness contradicts sealed meeting inventory')
        return sealed_count
    if numbers != set(range(1, count + 1)):
        raise ValueError('partial extraction has no verified full meeting inventory')
    for path in meeting.iterdir():
        match = re.search(r'Race ([1-9][0-9]?) 排位表\.md$', path.name)
        if match and int(match.group(1)) > count:
            raise ValueError('readiness contradicts racecards')
    return count
