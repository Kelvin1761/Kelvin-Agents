"""自學 v2 自動判決 orchestrator（PR1：判決同帳本）。

做嘅嘢：工廠草稿（learning/hypothesis_queue.jsonl）→ 分流 → 不可變預登記 → 資料驗證
→ 封存排序 → AU→HKJC→NBA→tennis 輪轉 → dev_judge.judge_score() → 全域 LORD++ 帳。

PR1 刻意唔做：Telegram／通知、排程／launchd、dashboard、改入分或引擎、讀 holdout。
入唔入模型永遠係 Kelvin 決定；dev_supported 只會開一個 ``awaiting_opus_holdout`` 候選。

要點（設計：自學 v2 orchestrator 設計第 1–4、7 節）：
- ``dev_judge.judge_score()`` 已經內置 ``lord.advance()``，呢度**唔會再 advance**，
  只核對判官交返嚟嘅新帳係咪啱啱推進咗一步。
- 唯一交易真源係 ``state.sqlite3``（BEGIN IMMEDIATE、synchronous=FULL、UNIQUE(t)、
  UNIQUE(fingerprint)）；``run.lock``（flock）保護讀帳、揀假設、判決同提交。JSON 檔全部係
  可由 ``recover`` 重建嘅投影。
- ``replay_dev_pack`` 明寫場次完整性同賽前來源未核實：冇獨立驗證證明
  （``packs/<domain>.verification.json``）嘅 domain 一律記 ``blocked_unverified_pack``，
  唔開正式判決，run 照樣正常結束並寫低阻塞原因。PR1 冇任何程式會產生呢份證明。
- P2／P2.5／p25c 探索性試判（包括 ``HQ-0b38133c847f52e22a82``）以原 ID 同跨 rule 語義
  指紋封鎖，永遠唔入正式帳、候選或通知。

PR2c 加固：
- ``verify_pack()`` 已改用 ``dir_fd``＋``O_NOFOLLOW`` 逐層讀取 attestation、
  ``pack_path``、``allowed_dates_path`` 同 ``census_path``，杜絕驗證同讀取之間嘅 TOCTOU。
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import dev_inventory  # noqa: E402
import dev_judge  # noqa: E402
import dev_pack_census  # noqa: E402
import dev_pack_pit  # noqa: E402
import dev_pack_verifier  # noqa: E402
import dev_paired  # noqa: E402
import hypothesis_factory  # noqa: E402
import learning_prioritiser  # noqa: E402
import learning_specificity  # noqa: E402
import lord  # noqa: E402
from learning_chain import atomic_replace, canonical, fsync_dir  # noqa: E402

SCHEMA_VERSION = 1
DOMAINS = lord.LEDGER_DOMAINS
RACING = ('au', 'hkjc')
SPORTS = ('nba', 'tennis')
# 正式新預登記用 v1（第 26 次測試起 compute_budget 運算限制仍然存在）。v2 只供研究：
# 固定 seed MC 有反保守反例，未經獨立覆核，草稿指定 v2 會記 unmapped，正式判決亦會跳過 v2。
# 注意：同一 ID 一經分流（包括 unmapped）就唔會重新分類，改 rule 要用新草稿 ID。
RULE = dev_judge.SCORE_RULE
SEED = 20261215
COMPARATOR = {'op': 'gt', 'value': '同場賽前中位數'}
DIRECTIONS = ('model_under', 'model_over')
DECISIONS = ('dev_supported', 'dev_rejected')
DRAFT_STATES = ('pending_review', 'pending_pack')
DEFAULT_MAX_DECISIONS = 4
DEFAULT_MAX_SECONDS = 25 * 60
DEFAULT_LOCK_TIMEOUT = 600

EXTERNAL_VOLUME = Path('/Volumes/Kelvin Hardisk 1')
DEFAULT_EXPLORATORY_SOURCES = tuple(
    EXTERNAL_VOLUME / 'WongChoi-Archive' / 'scratch' / name
    for name in ('learning-v2-p2-dryrun', 'learning-v2-p25b', 'learning-v2-p25c'))
# 碟冇插都要封鎖嘅已知探索性結果（p25c/judgements-v3.json：曾經睇過 p=0.0035）。
BUILTIN_EXPLORATORY = (
    {'original_id': 'HQ-0b38133c847f52e22a82', 'domain': 'au', 'field': 'days_since_last_run',
     'condition': {}, 'direction': 'model_over', 'seen': True,
     'source': 'builtin:learning-v2-p25c/judgements-v3.json（探索性 dev_supported，p=0.0035）'},
)
MAX_SCAN_BYTES = 64 * 1024 * 1024
# 必查探索來源嘅最低要求（Astra PR1 覆核）：目錄空、少檔或者唔見已知 ID = 阻塞，唔係當冇試判。
EXPLORATORY_REQUIREMENTS = {
    # p2-dryrun 嗰六個原檔 blocked、冇計 p、冇語義：只准呢六個、而且 seen=False 先可以 id_only 豁免（Astra 第三輪）
    'learning-v2-p2-dryrun': {'min_judgement_files': 3, 'id_only_allowed_unseen': True, 'ids': (
        'HQ-124f3b96d203e2223170', 'HQ-154b0fd1422d0261c11a', 'HQ-3ed8697ed8371c1c96ec',
        'HQ-0a94b10022ce8ce96093', 'HQ-16fe73ac68d7e6e0b60b', 'HQ-1964882a2c1313b7a2b7')},
    'learning-v2-p25b': {'min_jsonl_records': 1, 'ids': ()},
    'learning-v2-p25c': {'min_judgement_files': 3, 'require_semantics': True, 'ids': (
        'HQ-0b38133c847f52e22a82', 'HQ-36e1ce591466f95f279d', 'HQ-70e2d37d976258375853',
        'HQ-b66c34071f268e32962b', 'HQ-2b3de8056962d1d56d14', 'HQ-530f533ab1a01733f447')},
}
# 未列明嘅來源：最少要有一個 judgements*.json 或 *.jsonl，空目錄唔算匯入過。
DEFAULT_REQUIREMENT = {'min_any_files': 1, 'ids': ()}

PACK_SCHEMA = 'learning-v2-pack-verification/v1'
DEV_BOUNDS = {'au': ('2026-08-05', dev_inventory.AU_REPLAY_END.isoformat()),
              'hkjc': ('2020-09-01', '2024-07-31')}
# 正式判決要嘅最少 dev 賽日（防單日／細樣本假證明；實際 AU replay ~110 日、HKJC 四季 ~350 日）
MIN_DEV_DAYS = {'au': 80, 'hkjc': 300}
UNVERIFIED_DETAIL = ('replay_dev_pack 明寫場次完整性同歷史賽前來源未核實；'
                     '未有獨立驗證證明，唔准開正式判決')
CODE_FILES = ('learning_v2_run.py', 'dev_judge.py', 'lord.py', 'learning_prioritiser.py',
              'hypothesis_factory.py', 'dev_paired.py', 'learning_specificity.py')

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ledger (id INTEGER PRIMARY KEY CHECK (id = 1), state_json TEXT NOT NULL,
    origin_json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS queue (hq_id TEXT PRIMARY KEY, domain TEXT NOT NULL, status TEXT NOT NULL,
    reason TEXT, fingerprint TEXT, semantic_key TEXT, draft_json TEXT NOT NULL, frozen_json TEXT,
    hv2_id TEXT, batch_sha TEXT, priority_score REAL, diversity_excess INTEGER, priority_json TEXT,
    priority_data_version TEXT, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS queue_registered_fingerprint ON queue (fingerprint)
    WHERE hv2_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS queue_registered_semantic ON queue (semantic_key)
    WHERE hv2_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS prereg_batches (batch_sha TEXT PRIMARY KEY, path TEXT NOT NULL,
    manifest_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgements (t INTEGER NOT NULL UNIQUE, fingerprint TEXT NOT NULL UNIQUE,
    hq_id TEXT NOT NULL, hv2_id TEXT NOT NULL, domain TEXT NOT NULL, status TEXT NOT NULL,
    alpha REAL NOT NULL, p REAL NOT NULL, power REAL NOT NULL, proposal_json TEXT NOT NULL,
    result_json TEXT NOT NULL, ledger_before_json TEXT NOT NULL, ledger_after_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL, run_id TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checks (hq_id TEXT NOT NULL, alpha_key TEXT NOT NULL,
    data_version TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, result_json TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY (hq_id, alpha_key, data_version));
CREATE TABLE IF NOT EXISTS candidates (fingerprint TEXT PRIMARY KEY, t INTEGER NOT NULL UNIQUE,
    hq_id TEXT NOT NULL, status TEXT NOT NULL, record_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exploratory (original_id TEXT NOT NULL, semantic_key TEXT NOT NULL,
    seen INTEGER NOT NULL, record_json TEXT NOT NULL, PRIMARY KEY (original_id, semantic_key));
CREATE TABLE IF NOT EXISTS exploratory_imports (source TEXT PRIMARY KEY, files_json TEXT NOT NULL,
    imported_at TEXT NOT NULL);
"""


class IntegrityError(RuntimeError):
    """帳本、預登記或證據核對失敗：run 報 failed，唔准繼續判。"""


class LockBusy(RuntimeError):
    pass


def _crash_point(name):
    """測試用注入點（模擬提交前後崩潰）；正式運行乜都唔做。"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _sha_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _json_bytes(value):
    return (canonical(value) + '\n').encode()


class Paths:
    def __init__(self, control_root):
        self.control = Path(control_root)
        self.root = self.control / 'learning' / 'v2'
        self.db = self.root / 'state.sqlite3'
        self.lock = self.root / 'run.lock'
        self.queue = self.root / 'queue.jsonl'
        self.ledger = self.root / 'lord_ledger.json'
        self.prereg = self.root / 'prereg'
        self.manifests = self.root / 'manifests'
        self.judgements = self.root / 'judgements'
        self.candidates = self.root / 'candidates'
        self.exploratory = self.root / 'exploratory.jsonl'
        self.runs = self.root / 'runs'
        self.latest = self.root / 'latest.json'
        self.packs = self.root / 'packs'
        self.quarantine = self.root / 'quarantine'
        self.projection = self.root / 'projection.json'
        self.factory_queue = self.control / 'learning' / 'hypothesis_queue.jsonl'
        self.factory_lock = self.control / 'learning' / 'hypothesis_queue.lock'


def default_control_root():
    sys.path.insert(0, str(HERE.parents[2]))
    from wongchoi_paths import control_state_root
    return control_state_root()


# ---------------------------------------------------------------- 鎖同資料庫

@contextlib.contextmanager
def run_lock(paths, timeout=DEFAULT_LOCK_TIMEOUT):
    paths.root.mkdir(parents=True, exist_ok=True)
    with paths.lock.open('a') as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockBusy('run.lock 被另一個程序揸住')
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def connect(paths, *, create=True):
    if not create and not paths.db.exists():
        return None
    paths.root.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(paths.db), isolation_level=None, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA synchronous=FULL')
    if create:
        con.executescript(SCHEMA)
        row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            con.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        elif row['value'] != str(SCHEMA_VERSION):
            raise IntegrityError('未知 state.sqlite3 schema 版本：' + row['value'])
    return con


@contextlib.contextmanager
def transaction(con, crash_name=None):
    con.execute('BEGIN IMMEDIATE')
    try:
        yield
        if crash_name:
            _crash_point(crash_name)
        con.execute('COMMIT')
    except BaseException:
        con.execute('ROLLBACK')
        raise


# ---------------------------------------------------------------- 帳本

def load_ledger(con):
    row = con.execute('SELECT state_json FROM ledger WHERE id=1').fetchone()
    if row is None:
        return None
    state = json.loads(row['state_json'])
    try:
        lord._validate(state)
    except ValueError as exc:
        raise IntegrityError('LORD 帳損毀或未知版本：' + str(exc)) from exc
    return state


def history_exists(paths, con):
    if con is not None and con.execute('SELECT COUNT(*) FROM judgements').fetchone()[0]:
        return True
    if paths.ledger.exists():
        return True
    return paths.judgements.is_dir() and any(paths.judgements.glob('*.json'))


def init_ledger(paths, con):
    """明確初始化新帳；帳本失蹤但有歷史證據就停，唔准靜靜開新帳。"""
    with transaction(con):
        if con.execute('SELECT 1 FROM ledger WHERE id=1').fetchone():
            return False
        if history_exists(paths, con):
            raise IntegrityError('帳本失蹤但已有歷史判決證據；唔准開新帳，請人手核查')
        state = lord.initial_state()
        con.execute('INSERT INTO ledger VALUES (1, ?, ?, ?)', (canonical(state), canonical(state), _now()))
    return True


def judged_fingerprints(con, state):
    fps = set(state['fingerprints']) if state else set()
    fps |= {r[0] for r in con.execute('SELECT fingerprint FROM judgements')}
    return fps


# ---------------------------------------------------------------- 探索性隔離

def _norm_value(value):
    """bool／int／float／數字字串一律變數字（True≡1≡1.0≡"1"），令改型別唔可以換新指紋重判。"""
    import math
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lower() in ('true', 'false'):
            return int(text.lower() == 'true')
        try:
            number = float(text)
        except ValueError:
            return value
        if not math.isfinite(number):
            return value
        value = number
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else float(value)
    if isinstance(value, dict):
        return {k: _norm_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_norm_value(v) for v in value]
    return value


def semantic_key(domain, field, condition, direction):
    """跨 rule 嘅語義指紋：domain＋field＋condition＋direction（唔理 comparator／rule），型別正規化。"""
    try:
        condition = _norm_value(condition)
        return lord.fingerprint({'domain': domain, 'field': field, 'condition': condition,
                                 'comparator': None, 'direction': direction,
                                 'rule': 'exploratory-semantic-v1'})
    except ValueError:
        return ''


def _source_unavailable(path):
    path = Path(path)
    if str(path).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        return 'external_volume_not_mounted'
    if not path.is_dir():
        return 'missing'
    return None


def scan_exploratory_source(path):
    """唯讀掃一個試判資料夾：judgements*.json 嘅每個結果 + *.jsonl 入面嘅草稿語義。"""
    path = Path(path)
    lookup, valid_records = {}, 0
    for jsonl in sorted(path.rglob('*.jsonl')):
        if jsonl.stat().st_size > MAX_SCAN_BYTES:
            continue
        for line in jsonl.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            # 有效記錄：id 非空，而且有齊語義四欄（Astra 第三輪：{"id": ""} 唔算）
            if (isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'].strip()
                    and all(row.get(k) not in (None, '') for k in ('domain', 'field', 'condition', 'direction'))):
                lookup.setdefault(row['id'], row)
                valid_records += 1
    entries, files = [], []
    jsonl_count = sum(1 for _ in path.rglob('*.jsonl'))
    for jfile in sorted(path.rglob('judgements*.json')):
        raw = jfile.read_bytes()
        files.append({'path': str(jfile), 'sha256': _sha(raw)})
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue
        results = data.get('results') if isinstance(data.get('results'), list) else data.get('judgements')
        for item in results if isinstance(results, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                continue
            base = lookup.get(item['id'], {})
            pick = lambda key: item[key] if key in item else base.get(key)  # noqa: E731
            domain, field, condition, direction = pick('domain'), pick('field'), pick('condition'), pick('direction')
            status = (item.get('lord') or {}).get('status') if isinstance(item.get('lord'), dict) else item.get('lord_decision')
            seen = item.get('p') is not None or status in DECISIONS
            key = semantic_key(domain, field, condition, direction) if None not in (domain, field, condition, direction) else ''
            entries.append({'original_id': item['id'], 'domain': domain, 'field': field, 'condition': condition,
                            'direction': direction, 'seen': bool(seen), 'semantic_key': key,
                            'id_only': not key,
                            'source': str(jfile), 'source_sha256': files[-1]['sha256'],
                            'status_in_source': status})
    return entries, files, valid_records


def requirement_problem(source, entries, files, jsonl_count):
    """必查來源唔夠齊就回傳原因（None = 齊）。"""
    need = EXPLORATORY_REQUIREMENTS.get(Path(source).name, DEFAULT_REQUIREMENT)
    if len(files) < need.get('min_judgement_files', 0):
        return f"judgements*.json 只得 {len(files)} 個（要 ≥{need['min_judgement_files']}）"
    if jsonl_count < need.get('min_jsonl_records', 0):
        return f"*.jsonl 有效記錄只得 {jsonl_count} 條（要 ≥{need['min_jsonl_records']}）"
    if len(files) + jsonl_count < need.get('min_any_files', 0):
        return '目錄冇任何試判或草稿檔'
    missing = sorted(set(need.get('ids', ())) - {e['original_id'] for e in entries})
    if missing:
        return '唔見已知試判 ID：' + ', '.join(missing)
    id_only = [e for e in entries if e.get('id_only')]
    if need.get('require_semantics') and id_only:
        return '缺語義（只可按 ID 封鎖、改名會漏封）：' + ', '.join(sorted({e['original_id'] for e in id_only}))
    # 冇語義而曾睇過結果（有 p 或正式判決）= 改名可漏封已睇過嘅假設 → 阻塞；未睇過嘅只按 ID 封鎖。
    # p2-dryrun 另外收窄到指定六個 ID（Astra 第三輪）。
    allowed = set(need.get('ids', ())) if need.get('id_only_allowed_unseen') else None
    bad = sorted({e['original_id'] for e in id_only
                  if e.get('seen') or (allowed is not None and e['original_id'] not in allowed)})
    if bad:
        return '缺語義而唔喺豁免名單（或者曾睇過結果）：' + ', '.join(bad)
    return None


def _insert_exploratory(con, entry):
    key = entry.get('semantic_key')
    if key is None:
        key = semantic_key(entry['domain'], entry['field'], entry['condition'], entry['direction'])
    record = dict(entry, semantic_key=key, status='exploratory_seen' if entry.get('seen') else 'exploratory_quarantine')
    con.execute('INSERT OR IGNORE INTO exploratory VALUES (?, ?, ?, ?)',
                (entry['original_id'], key, int(bool(entry.get('seen'))), canonical(record)))


def import_exploratory(con, sources, *, dry_run=False):
    """匯入探索性試判清單（冪等）。碟冇插就跳過並寫明；正式判決要等全部來源匯入過。"""
    report, memory = [], []
    for source in sources:
        reason = _source_unavailable(source)
        if reason:
            report.append({'source': str(source), 'status': 'skipped', 'reason': reason})
            continue
        entries, files, jsonl_count = scan_exploratory_source(source)
        problem = requirement_problem(source, entries, files, jsonl_count)
        memory.extend(entries)
        report.append({'source': str(source), 'status': 'incomplete' if problem else 'imported',
                       'entries': len(entries), 'judgement_files': len(files), 'jsonl_records': jsonl_count,
                       'id_only': sorted({e['original_id'] for e in entries if e.get('id_only')}),
                       **({'reason': problem} if problem else {})})
        if not dry_run:
            with transaction(con):
                for entry in entries:
                    _insert_exploratory(con, entry)  # 唔齊都照封鎖見到嘅 ID，但唔記「已匯入」
                if not problem:
                    con.execute('INSERT OR REPLACE INTO exploratory_imports VALUES (?, ?, ?)',
                                (str(source), canonical(files), _now()))
    if not dry_run:
        with transaction(con):
            for entry in BUILTIN_EXPLORATORY:
                _insert_exploratory(con, entry)
    return report, memory


def exploratory_sets(con, extra=()):
    ids, keys = set(), set()
    rows = [json.loads(r['record_json']) for r in con.execute('SELECT record_json FROM exploratory')] if con else []
    for entry in [*rows, *BUILTIN_EXPLORATORY, *extra]:
        ids.add(entry['original_id'])
        key = entry.get('semantic_key')
        if key is None:
            key = semantic_key(entry['domain'], entry['field'], entry['condition'], entry['direction'])
        if key:
            keys.add(key)
    return ids, keys


def missing_exploratory_imports(con, sources):
    done = {r[0] for r in con.execute('SELECT source FROM exploratory_imports')}
    return [str(s) for s in sources if str(s) not in done]


# ---------------------------------------------------------------- 資料驗證

def _hkjc_season(day):
    """HKJC 馬季：9 月至翌年 7 月；8 月休季 → None。"""
    try:
        year, month = int(day[:4]), int(day[5:7])
    except (TypeError, ValueError):
        return None
    if month >= 9:
        return f'{year}-{str(year + 1)[2:]}'
    if month <= 7:
        return f'{year - 1}-{str(year)[2:]}'
    return None


def verify_pack(paths, domain):
    """檢查 packs/<domain>.verification.json 獨立驗證證明；缺證據或舊格式就 blocked_unverified_pack。"""
    base = {'domain': domain, 'verified': False}
    if domain in SPORTS:
        return dict(base, reason='pending_pack',
                    detail='full historical dev pack builder unavailable（球類唔套賽馬三元組）')
    if domain not in RACING:
        return dict(base, reason='unknown_domain')
    att_path = paths.packs / (domain + '.verification.json')
    try:
        att_fd = dev_pack_verifier._open_regular_nofollow(att_path)
    except FileNotFoundError:
        return dict(base, reason='no_verification_evidence', detail=UNVERIFIED_DETAIL)
    except (OSError, ValueError) as exc:
        return dict(base, reason='invalid_verification_evidence', detail=f'attestation rejected: {exc}')
    att_raw = dev_pack_verifier._read_fd_bytes(att_fd)
    try:
        att = json.loads(att_raw)
    except json.JSONDecodeError:
        return dict(base, reason='invalid_verification_evidence')
    if (not isinstance(att, dict) or att.get('schema') != PACK_SCHEMA or att.get('domain') != domain
            or att.get('race_completeness') != 'verified' or att.get('pit_provenance') != 'verified'):
        return dict(base, reason='verification_incomplete',
                    detail='要 race_completeness＝verified 同 pit_provenance＝verified')
    if att.get('attestation_version') != dev_pack_verifier.ATTESTATION_VERSION:
        return dict(base, reason='legacy_attestation_unverified',
                    detail='舊證明格式缺少 PR2a verifier 版本、政策 SHA、來源清單或簽署，一律當未驗證')
    if att.get('verifier_version') != dev_pack_verifier.VERIFIER_VERSION:
        return dict(base, reason='verifier_version_mismatch',
                    detail=f"期望 {dev_pack_verifier.VERIFIER_VERSION}，見到 {att.get('verifier_version')!r}")
    policy_sha = att.get('policy_sha256')
    if not isinstance(policy_sha, str) or len(policy_sha) != 64 or any(c not in '0123456789abcdef' for c in policy_sha):
        return dict(base, reason='attestation_metadata_invalid', detail='policy_sha256 invalid')
    if policy_sha != dev_pack_verifier.policy_sha256():
        return dict(base, reason='policy_sha256_mismatch')
    sources = att.get('sources')
    if not dev_pack_verifier._has_usable_sources(sources):
        return dict(base, reason='attestation_metadata_invalid', detail='sources missing')
    ind_ok, ind_reason = dev_pack_verifier.check_independence(att.get('producer'), att.get('verifier'))
    if not ind_ok:
        return dict(base, reason=ind_reason)
    evidence = att.get('evidence')
    if not isinstance(evidence, list) or not evidence:
        return dict(base, reason='verification_evidence_missing')
    for item in evidence:
        ev_ok, ev_reason, ev_detail = dev_pack_verifier.validate_evidence_entry(item)
        if not ev_ok:
            return dict(base, reason=ev_reason, **{k: v for k, v in ev_detail.items() if k in ('path', 'type')})
    matched_roots = {}
    for path_key in ('pack_path', 'allowed_dates_path', 'census_path'):
        path_ok, path_reason, matched_root = dev_pack_verifier._match_allowed_root(att.get(path_key))
        if not path_ok or matched_root is None:
            return dict(base, reason=path_reason or 'evidence_path_not_allowed', path=str(att.get(path_key)))
        matched_roots[path_key] = matched_root
    raw_by_key = {}
    for path_key, missing_reason in (
        ('pack_path', 'pack_missing'),
        ('allowed_dates_path', 'pack_missing'),
        ('census_path', 'census_missing'),
    ):
        try:
            fd = dev_pack_verifier._open_regular_nofollow(Path(att[path_key]), root=matched_roots[path_key])
            raw_by_key[path_key] = dev_pack_verifier._read_fd_bytes(fd)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                return dict(base, reason='evidence_symlink_rejected', path=str(att.get(path_key)))
            return dict(base, reason=missing_reason)
        except (ValueError, KeyError, TypeError):
            return dict(base, reason='evidence_not_regular_file', path=str(att.get(path_key)))
    pack_raw = raw_by_key['pack_path']
    dates_raw = raw_by_key['allowed_dates_path']
    if _sha(pack_raw) != att.get('pack_sha256'):
        return dict(base, reason='pack_sha_mismatch')
    if _sha(dates_raw) != att.get('allowed_dates_sha256'):
        return dict(base, reason='allowed_dates_sha_mismatch')
    pack, allowed = json.loads(pack_raw), json.loads(dates_raw)
    low, high = DEV_BOUNDS[domain]
    if (not isinstance(allowed, list) or not allowed or len(set(allowed)) != len(allowed)
            or any(not isinstance(d, str) or not low <= d <= high for d in allowed)):
        return dict(base, reason='allowed_dates_outside_dev')
    if len(allowed) < MIN_DEV_DAYS[domain]:
        return dict(base, reason='too_few_dev_days', detail=f'{len(allowed)} 日 < {MIN_DEV_DAYS[domain]}')
    # 證明一定要綁 dev_inventory 凍結帳（write-once chain）：census SHA ＝ 凍結 inventory 嘅 source_sha256
    try:
        from learning_chain import verify_chain
        frozen = [r['inventory'] for r in verify_chain(paths.control, 'dev_inventories') if r.get('domain') == domain]
    except (OSError, ValueError, KeyError) as exc:
        return dict(base, reason='inventory_chain_invalid', detail=str(exc))
    if len(frozen) != 1:
        return dict(base, reason='no_frozen_inventory', detail='dev_inventory 未凍結呢個 domain')
    inventory = frozen[0]
    if inventory.get('sha256') != att.get('inventory_sha256'):
        return dict(base, reason='inventory_sha_mismatch')
    census_raw = raw_by_key['census_path']
    census_sha = _sha(census_raw)
    if census_sha != att.get('census_sha256') or census_sha != inventory.get('source_sha256'):
        return dict(base, reason='census_not_bound_to_inventory')
    inv_ids = [e.get('id') for e in inventory.get('entries', [])]
    expected_ids = sorted(allowed) if domain == 'au' else dev_inventory.hkjc_seasons()
    if inv_ids != expected_ids:
        return dict(base, reason='inventory_ids_mismatch', detail='凍結 inventory 嘅日子／季度同 allowed dates 唔一致')
    census = json.loads(census_raw)
    races = census.get('races') if isinstance(census, dict) and census.get('domain') == domain else None
    if not isinstance(races, list) or not races:
        return dict(base, reason='census_invalid')
    census_ids = [(str(r[0]), str(r[1]), str(r[2])) for r in races if isinstance(r, list) and len(r) == 3]
    if len(census_ids) != len(races) or len(set(census_ids)) != len(census_ids):
        return dict(base, reason='census_invalid', detail='census 有壞行或重複場次')
    if {d for d, _, _ in census_ids} != set(allowed):
        return dict(base, reason='census_dates_mismatch')
    if domain == 'hkjc':
        seasons = {_hkjc_season(d) for d, _, _ in census_ids}
        if None in seasons or seasons != set(dev_inventory.hkjc_seasons()):
            return dict(base, reason='hkjc_seasons_incomplete',
                        detail='census 要四個 dev 季逐季都有場次（八月休季唔算）：見到 ' + str(sorted(s for s in seasons if s)))
    records = pack.get('records') if isinstance(pack, dict) else None
    if pack.get('domain') != domain or not isinstance(records, list):
        return dict(base, reason='pack_domain_mismatch')
    if {r.get('date') for r in records} != set(allowed):
        return dict(base, reason='pack_dates_mismatch', detail='pack 冇齊每個 dev 日或者有範圍外日子')
    ids = [(str(r.get('date')), str(r.get('meeting')), str(r.get('race'))) for r in records]
    if len(ids) != len(set(ids)):
        return dict(base, reason='duplicate_race')
    if set(ids) != set(census_ids):
        return dict(base, reason='pack_races_mismatch_census', detail='pack 場次同凍結 census 唔一致（缺場或多場）')
    if att.get('status') != 'verified' or att.get('blockers') != []:
        return dict(base, reason='verification_incomplete',
                    detail='attestation 狀態唔係 verified 或仍有 blockers')
    if not isinstance(att.get('audit_result'), dict) or not isinstance(att.get('audit_result_sha256'), str):
        return dict(base, reason='audit_result_missing',
                    detail='attestation 缺少 audit_result 同 audit_result_sha256')
    ar_ok, ar_reason = dev_pack_verifier._audit_result_consistent(att, allow_signoff_blockers=False)
    if not ar_ok:
        return dict(base, reason=ar_reason, detail='audit_result 內容或 SHA 唔一致')
    for field_name, ev_type in (('census_result', 'census'), ('pit_result', 'pit_lineage')):
        res_ok, res_reason, res_detail = dev_pack_verifier.verify_result_artifact(
            att, field_name, ev_type, domain=domain, require_file=True,
        )
        if not res_ok:
            return dict(base, reason=res_reason, detail=str(res_detail))
    if domain not in dev_pack_census.SUPPORTED_DOMAINS:
        return dict(base, reason=f'{domain}_census_builder_unsupported',
                    detail=f'PR2a 未實作 {domain} 正式獨立 census builder；一律阻塞')
    if domain not in dev_pack_pit.SUPPORTED_PIT_DOMAINS:
        return dict(base, reason=f'{domain}_pit_lineage_unsupported',
                    detail=f'PR2a 未實作 {domain} 正式 PIT adapter；一律阻塞')
    sig_ok, sig_reason, sig_detail = dev_pack_verifier.verify_signoff(
        paths.control, att, allow_signoff_blockers=False,
    )
    if not sig_ok:
        return dict(base, reason=sig_reason, detail=sig_detail.get('error') or sig_detail.get('limitation'))
    version = _sha(canonical([att.get('pack_sha256'), att.get('allowed_dates_sha256'), _sha(att_raw),
                              inventory['sha256'], census_sha, att['audit_result_sha256'],
                              att['census_result']['sha256'], att['pit_result']['sha256']]).encode())
    return {'domain': domain, 'verified': True, 'data_version': version, 'pack_sha256': att['pack_sha256'],
            'attestation_sha256': _sha(att_raw), 'verifier_version': att['verifier_version'],
            'records': records, 'allowed': set(allowed)}


def _pack_public(pack):
    return {k: v for k, v in pack.items() if k not in ('records', 'allowed')}


@contextlib.contextmanager
def cached_walk_forward():
    """同一 pack 只做一次 walk-forward（judge_score 每條假設都會叫）；離開即還原。"""
    original = dev_judge.walk_forward_probabilities
    cache = {}

    def cached(records, *, allowed_dates):
        key = (id(records), frozenset(allowed_dates))
        hit = cache.get(key)
        if hit is None or hit[0] is not records:
            hit = (records, original(records, allowed_dates=allowed_dates))
            cache[key] = hit
        return hit[1]

    dev_judge.walk_forward_probabilities = cached
    try:
        yield
    finally:
        dev_judge.walk_forward_probabilities = original


# ---------------------------------------------------------------- prepare

def read_factory_queue(paths):
    if not paths.factory_queue.exists():
        return [], None
    paths.factory_lock.parent.mkdir(parents=True, exist_ok=True)
    with paths.factory_lock.open('a') as lock:  # 同工廠共用一把鎖，攞一致快照
        fcntl.flock(lock, fcntl.LOCK_EX)
        raw = paths.factory_queue.read_bytes()
    rows = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    return rows, _sha(raw)


def _as_of(row):
    try:
        stamp = datetime.fromisoformat(str(row['as_of']).replace('Z', '+00:00'))
    except (KeyError, TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def frozen_identity(row):
    return {'domain': row['domain'], 'field': row['field'], 'condition': row['condition'],
            'comparator': row['comparator'], 'direction': row['direction'], 'rule': RULE}


def classify(row, *, judged, registered, expl_ids, expl_keys):
    """回傳 (status, reason, fingerprint, semantic_key)。只有 to_register 會預登記。"""
    domain = row.get('domain')
    skey = semantic_key(domain, row.get('field'), row.get('condition'), row.get('direction')) \
        if isinstance(row.get('condition'), dict) else ''
    if row.get('id') in expl_ids or (skey and skey in expl_keys):
        return 'exploratory_blocked', '探索性試判見過（原 ID 或語義指紋），唔可以當新證據', None, skey
    if domain in SPORTS:
        return 'pending_pack', 'full historical dev pack builder unavailable', None, skey
    if row.get('state') not in DRAFT_STATES:
        return 'not_draft', 'factory state ' + str(row.get('state')), None, skey
    reason = learning_specificity.validate(row, domain)
    if reason:
        return 'pending_review', 'specificity: ' + reason, None, skey
    source = row.get('source')
    if not isinstance(source, dict) or not source.get('kind') or _as_of(row) is None \
            or _as_of(row) > datetime.now(timezone.utc):
        return 'pending_review', 'source_unknown：草稿冇來源標籤或 as-of', None, skey
    if row.get('rule') not in (None, RULE):
        return 'unmapped', 'rule 唔係核准嘅 ' + RULE, None, skey
    if row.get('comparator') != COMPARATOR:
        return 'unmapped', 'comparator 唔係同場賽前中位數 gt', None, skey
    if row.get('direction') not in DIRECTIONS:
        return 'unmapped', 'direction 唔係 model_under／model_over', None, skey
    try:
        dev_paired.validate_selection(row)
    except ValueError as exc:
        return 'unmapped', str(exc), None, skey
    fp = lord.fingerprint(frozen_identity(row))
    if fp in judged or (skey and skey in judged):
        return 'already_judged', '同語義嘅假設已正式判過（改名／改日期唔會有第二次機會）', fp, skey
    if fp in registered or (skey and skey in registered):
        return 'duplicate_fingerprint', '同語義嘅假設已預登記', fp, skey
    return 'to_register', None, fp, skey


def prereg_proposal(row):
    fields = row.get('fields')
    if not (isinstance(fields, list) and fields and all(isinstance(x, str) and x.strip() for x in fields)):
        fields = [row['field'], canonical(row['condition']), canonical(row['comparator'])]
    domain = row['domain']
    return {**frozen_identity(row), 'mechanism': row['mechanism'], 'pit_safe': True,
            'title': row.get('hypothesis') or f"{row['field']} {canonical(row['condition'])} {row['direction']}",
            'cohort': list(fields),
            'baseline': 'walk-forward 純模型 softmax(b·z)（market_ruler._win_nll，只用之前賽日）',
            'metric': RULE + ('：子組頭馬 score 統計，按賽日 sign-flip 單側 MC p' if RULE == dev_judge.SCORE_RULE
                              else '：子組頭馬 score 統計，MC 或次高斯尾界'),
            'power': ('NormalDist 近似，臨界值 z_{1−α}；' if RULE == dev_judge.SCORE_RULE
                      else 'NormalDist 近似，臨界值按 MC 或尾界；') +
                     '最少 20 賽日／100 子組馬次；power ≥0.5（當前 LORD α）',
            'fold': 'walk-forward（WARMUP_DAYS／REFIT_EVERY 沿 market_ruler）；全 dev，唔用 holdout',
            'seed': SEED, 'stopping': '單次判決，四域共用 LORD++ 帳',
            'family': f'learning-v2-{domain}-{RULE}'}


def source_envelope(row):
    domain = row['domain']
    data = {'draft': row, 'catalogue_sha256': _sha(canonical(learning_specificity.catalogue(domain)).encode())}
    return {'kind': hypothesis_factory.FACTORY_SOURCE_KIND, 'domain': domain, 'as_of': row['as_of'],
            'data': data, 'sha256': _sha(canonical(data).encode())}


def code_digest():
    return {name: _sha_file(HERE / name) for name in CODE_FILES}


def _queue_rows(con, where='1=1', params=()):
    return [dict(r) for r in con.execute(f'SELECT * FROM queue WHERE {where} ORDER BY hq_id', params)]


def quarantine_orphan_prereg(paths, con):
    """清走未提交嘅 staging；已封存但未入帳嘅批次（提交前崩潰）搬去隔離，唔刪。"""
    if not paths.prereg.is_dir():
        return []
    for stale in paths.prereg.glob('.staging-*'):
        stale.unlink()
    known = {r[0] for r in con.execute('SELECT path FROM prereg_batches')}
    moved = []
    for path in paths.prereg.glob('*.jsonl'):
        if str(path) not in known:
            target = paths.quarantine / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') / 'prereg'
            target.mkdir(parents=True, exist_ok=True)
            os.replace(path, target / path.name)
            moved.append(path.name)
    return moved


def seal_batch(paths, staging, entries, factory_sha):
    raw = staging.read_bytes()
    batch = _sha(raw)
    final = paths.prereg / (batch + '.jsonl')
    if final.exists():
        if final.read_bytes() != raw:
            raise IntegrityError('預登記批次 SHA 撞名但內容唔同：' + final.name)
        staging.unlink()
    else:
        os.replace(staging, final)
        os.chmod(final, 0o444)
        fsync_dir(paths.prereg)
    Path(str(staging) + '.lock').unlink(missing_ok=True)
    manifest = {'batch_sha': batch, 'prereg_path': str(final), 'created_at': _now(),
                'method': {'rule': RULE, 'seed': SEED, 'alpha': lord.ALPHA, 'initial_wealth': lord.INITIAL_WEALTH,
                           'gamma_version': lord.GAMMA_VERSION, 'min_sample': dev_judge.MIN_SAMPLE,
                           'min_power': lord.MIN_POWER, 'comparator': COMPARATOR,
                           **({'score_method': dev_judge.SCORE_V2_METHOD} if RULE == dev_judge.SCORE_RULE_V2 else {})},
                'factory_queue_sha256': factory_sha, 'code_sha256': code_digest(),
                'entries': entries}
    paths.manifests.mkdir(parents=True, exist_ok=True)
    atomic_replace(paths.manifests / (batch + '.json'), _json_bytes(manifest))
    return batch, final, manifest


def prepare(paths, con, *, sources, dry_run=False, run_id='dry-run'):
    report = {'domains': {}}
    if not dry_run:
        paths.prereg.mkdir(parents=True, exist_ok=True)
        report['quarantined_prereg'] = quarantine_orphan_prereg(paths, con)  # 未提交嘅預登記從未入帳
    report['exploratory'], scanned = import_exploratory(con, sources, dry_run=dry_run)
    expl_ids, expl_keys = exploratory_sets(None if dry_run and con is None else con, scanned if dry_run else ())
    rows, factory_sha = read_factory_queue(paths)
    report['factory_queue_sha256'] = factory_sha
    try:
        dev_judge.triage([dict(r) for r in rows])
    except ValueError as exc:
        raise IntegrityError('工廠草稿 ID／domain 唔合法：' + str(exc)) from exc
    existing = {r['hq_id']: r for r in _queue_rows(con)} if con else {}
    state = load_ledger(con) if con else None
    judged = judged_fingerprints(con, state) if con else set()
    # 同時用正式指紋同正規化語義指紋去重（1／true／"1" 唔可以換個型別再判一次）
    registered = {r['fingerprint'] for r in existing.values() if r['hv2_id']}
    registered |= {r['semantic_key'] for r in existing.values() if r['hv2_id'] and r['semantic_key']}
    judged |= {r['semantic_key'] for r in existing.values() if r['status'] in DECISIONS and r['semantic_key']}
    plan, to_register = [], []
    for row in rows:
        if row['id'] in existing:
            continue
        status, reason, fp, skey = classify(row, judged=judged, registered=registered,
                                            expl_ids=expl_ids, expl_keys=expl_keys)
        if status == 'to_register':
            registered.add(fp)
            registered.add(skey)  # 同批 1／true／"1" 只准登記一次
            to_register.append((row, fp, skey))
        else:
            plan.append((row, status, reason, fp, skey, None, None, None))
    reblock = [r for r in existing.values() if r['status'] in ('registered', 'ready')
               and (r['hq_id'] in expl_ids or (r['semantic_key'] and r['semantic_key'] in expl_keys))]
    batch = None
    if to_register and not dry_run:
        staging = paths.prereg / f'.staging-{run_id}.jsonl'
        now = datetime.now(timezone.utc)
        entries = []
        for row, fp, skey in to_register:
            proposal = prereg_proposal(row)
            try:
                record, created = hypothesis_factory.preregister(
                    paths.control, row['domain'], proposal, [source_envelope(row)], as_of=now, ledger_path=staging)
            except ValueError as exc:
                plan.append((row, 'pending_review', 'preregistration: ' + str(exc), fp, skey, None, None, None))
                continue
            if not created or record.get('frozen_fingerprint') != fp:
                plan.append((row, 'duplicate_fingerprint', '預登記撞機制鍵', fp, skey, None, None, None))
                continue
            entries.append({'hq_id': row['id'], 'hv2_id': record['id'], 'fingerprint': fp})
            plan.append((row, 'registered', None, fp, skey, record['id'], record['frozen_proposal'], None))
        if entries:
            batch, final, manifest = seal_batch(paths, staging, entries, factory_sha)
        else:
            staging.unlink(missing_ok=True)
    elif to_register:
        plan.extend((row, 'would_register', 'dry-run：唔寫預登記', fp, skey, None, None, None)
                    for row, fp, skey in to_register)
    if not dry_run:
        with transaction(con, crash_name='prepare_before_commit'):
            if batch:
                con.execute('INSERT OR IGNORE INTO prereg_batches VALUES (?, ?, ?, ?)',
                            (batch, str(final), canonical(manifest), _now()))
            for row, status, reason, fp, skey, hv2, frozen, _ in plan:
                con.execute('INSERT INTO queue (hq_id, domain, status, reason, fingerprint, semantic_key, draft_json,'
                            ' frozen_json, hv2_id, batch_sha, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                            (row['id'], row['domain'], status, reason, fp, skey, canonical(row),
                             canonical(frozen) if frozen else None, hv2, batch if hv2 else None, _now()))
            for r in reblock:
                con.execute("UPDATE queue SET status='exploratory_blocked', reason=?, updated_at=? WHERE hq_id=?",
                            ('探索性清單後來加入；判決前封鎖', _now(), r['hq_id']))
    # 資料驗證 + 封存排序
    packs = {domain: verify_pack(paths, domain) for domain in RACING}
    report['packs'] = {d: _pack_public(p) for d, p in packs.items()}
    if not dry_run:
        seal_priorities(paths, con, packs, state)
    report['plan'] = [{'hq_id': p[0]['id'], 'domain': p[0]['domain'], 'status': p[1], 'reason': p[2]} for p in plan]
    report['packs_loaded'] = packs
    return report


def seal_priorities(paths, con, packs, state):
    """只為未有排序值嘅預登記假設計 priority；已封存嘅排序永遠唔按觀察結果重排。"""
    for domain in RACING:
        pack = packs[domain]
        if not pack['verified']:
            continue
        rows = _queue_rows(con, "domain=? AND status IN ('registered','ready')", (domain,))
        if not any(r['status'] == 'registered' for r in rows):
            continue
        inputs = []
        for r in rows:
            draft = json.loads(r['draft_json'])
            frozen = json.loads(r['frozen_json'])
            item = {**draft, 'id': r['hq_id'], 'rule': frozen.get('rule', lord.DEFAULT_RULE)}
            if r['status'] == 'ready':
                item['priority_score'] = r['priority_score']
                item['diversity_excess'] = bool(r['diversity_excess'])
            else:
                item.pop('priority_score', None)
                item.pop('diversity_excess', None)
            inputs.append(item)
        with cached_walk_forward():
            fitted = dev_judge.walk_forward_probabilities(pack['records'], allowed_dates=pack['allowed'])
            output, distribution = learning_prioritiser.prioritise(
                inputs, {domain: fitted}, rule=RULE, state=state or lord.initial_state())
        new = [o for o in output if o['id'] in {r['hq_id'] for r in rows if r['status'] == 'registered'}]
        record = {'domain': domain, 'data_version': pack['data_version'], 'pack_sha256': pack['pack_sha256'],
                  'sealed_at': _now(), 'code_sha256': code_digest(), 'distribution': distribution,
                  'entries': [{'hq_id': o['id'], 'priority_score': o['priority_score'],
                               'diversity_excess': o['diversity_excess']} for o in new]}
        digest = _sha(canonical(record).encode())
        paths.manifests.mkdir(parents=True, exist_ok=True)
        atomic_replace(paths.manifests / f'priority-{digest}.json', _json_bytes(record))
        with transaction(con):
            for o in new:
                con.execute("UPDATE queue SET status='ready', reason=NULL, priority_score=?, diversity_excess=?,"
                            " priority_json=?, priority_data_version=?, updated_at=? WHERE hq_id=? AND status='registered'",
                            (o['priority_score'], int(o['diversity_excess']), canonical(o['power_preflight']),
                             pack['data_version'], _now(), o['id']))


# ---------------------------------------------------------------- judge

def check_prereg_integrity(con):
    for r in con.execute('SELECT batch_sha, path FROM prereg_batches'):
        try:
            actual = _sha_file(r['path'])
        except OSError as exc:
            raise IntegrityError('預登記檔失蹤：' + r['path']) from exc
        if actual != r['batch_sha']:
            raise IntegrityError('預登記檔 SHA 唔對（疑似被改）：' + r['path'])


def _batch_path(con, batch):
    row = con.execute('SELECT path FROM prereg_batches WHERE batch_sha=?', (batch,)).fetchone()
    if row is None:
        raise IntegrityError('搵唔到預登記批次 ' + str(batch))
    return row['path']


def commit_decision(con, *, outcome, before, after, row, pack, ineligible, run_id):
    result = outcome['result']
    proposal = json.loads(row['frozen_json'])
    if proposal.get('rule') == dev_judge.SCORE_RULE_V2:
        raise IntegrityError('score v2 未驗證，禁止正式判決')
    fp = lord.fingerprint(proposal)
    if fp != row['fingerprint']:
        raise IntegrityError('凍結假設指紋唔對：' + row['hq_id'])
    if (after['tested'] != before['tested'] + 1 or after['fingerprints'] != before['fingerprints'] + [fp]
            or after.get('last_domain') != row['domain']):
        raise IntegrityError('判官回傳嘅帳唔係啱啱推進一步')
    t = after['tested']
    evidence = {'pack_sha256': pack['pack_sha256'], 'data_version': pack['data_version'],
                'attestation_sha256': pack['attestation_sha256'], 'prereg_path': _batch_path(con, row['batch_sha']),
                'prereg_sha256': row['batch_sha'], 'hv2_id': row['hv2_id'], 'seed': SEED,
                'code_sha256': code_digest(), 'wealth_before': before['wealth'], 'wealth_after': after['wealth']}
    with transaction(con, crash_name='judge_before_commit'):
        current = load_ledger(con)
        if current != before:
            raise IntegrityError('LORD 帳喺判決期間被改（違反 run.lock）')
        con.execute('INSERT INTO judgements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (t, fp, row['hq_id'], row['hv2_id'], row['domain'], outcome['status'],
                     result['lord']['alpha'], result['p'], result['power'], canonical(proposal), canonical(result),
                     canonical(before), canonical(after), canonical(evidence), run_id, _now()))
        con.execute('UPDATE ledger SET state_json=?, updated_at=? WHERE id=1', (canonical(after), _now()))
        con.execute('UPDATE queue SET status=?, reason=?, updated_at=? WHERE hq_id=?',
                    (outcome['status'], f't={t}', _now(), row['hq_id']))
        _record_checks(con, ineligible, before)
        if outcome['status'] == 'dev_supported':
            draft = json.loads(row['draft_json'])
            candidate = {'fingerprint': fp, 't': t, 'hq_id': row['hq_id'], 'hv2_id': row['hv2_id'],
                         'domain': row['domain'], 'status': 'awaiting_opus_holdout',
                         'stage': '待 Opus 單次確認・未入分', 'hypothesis': draft.get('hypothesis'),
                         'proposal': proposal, 'direction_hint': {
                             'model_under': '子組可能被模型低估（候選方向：加分）',
                             'model_over': '子組可能被模型高估（候選方向：減分）'}[proposal['direction']],
                         'evidence': {'p': result['p'], 'alpha': result['lord']['alpha'], 'power': result['power'],
                                      'n_days': result.get('n_days'), 'n_races': result.get('n_races'),
                                      'n_subgroup_runners': result.get('n_subgroup_runners'),
                                      'excluded': result.get('excluded'), **evidence},
                         'limitations': ['LORD++ 喺共用歷史資料同相依 p 值下只係近似 FDR 控制',
                                         'dev 初篩唔等於改善；要 Opus holdout 單次確認＋forward，入模由 Kelvin 決定',
                                         '唔直接推算正式權重'],
                         'ruler': hypothesis_factory.ruler(row['domain']),
                         'next_step': 'Opus 本機 holdout 單次確認（PR2 交接）',
                         'notification': 'pending_pr2'}
            con.execute('INSERT INTO candidates VALUES (?,?,?,?,?,?)',
                        (fp, t, row['hq_id'], 'awaiting_opus_holdout', canonical(candidate), _now()))
    _crash_point('judge_after_commit')
    return t


def _record_checks(con, ineligible, state):
    alpha_key = repr(lord.next_alpha(state))
    for row, pack, result in ineligible:
        status = result['lord']['status']
        con.execute('INSERT OR REPLACE INTO checks VALUES (?,?,?,?,?,?,?)',
                    (row['hq_id'], alpha_key, pack['data_version'], status, result['lord'].get('reason'),
                     canonical({k: v for k, v in result.items() if k != 'p'} | {'p': None}), _now()))


def judge(paths, con, *, packs, sources, max_decisions, deadline, init=False, dry_run=False, run_id='dry-run'):
    report = {'decisions': [], 'blocked': []}
    state = load_ledger(con) if con else None
    if state is None:
        if init and not dry_run:
            init_ledger(paths, con)
            state = load_ledger(con)
        else:
            report['blocked'].append({'reason': 'ledger_uninitialized',
                                      'detail': '新帳要明確 --init-ledger（piecewise_v1，α=0.05，W₀=0.025）'})
            state = lord.initial_state() if dry_run else None
    if con is not None and not dry_run:
        missing = missing_exploratory_imports(con, sources)
        if missing:
            report['blocked'].append({'reason': 'exploratory_import_incomplete', 'sources': missing,
                                      'detail': '探索性試判清單未匯入齊（外置碟冇插？）；唔准開正式判決'})
        check_prereg_integrity(con)
    for domain, pack in packs.items():
        if not pack['verified']:
            count = len(_queue_rows(con, "domain=? AND status IN ('registered','ready')", (domain,))) if con else 0
            report['blocked'].append({'reason': 'blocked_unverified_pack', 'domain': domain,
                                      'cause': pack['reason'], 'hypotheses_waiting': count,
                                      'detail': pack.get('detail', UNVERIFIED_DETAIL)})
    if dry_run:
        report['preflight'] = dry_run_preflight(con, packs, state)
        return report, state
    if state is None or any(b['reason'] in ('ledger_uninitialized', 'exploratory_import_incomplete')
                            for b in report['blocked']):
        return report, state
    with cached_walk_forward():
        while len(report['decisions']) < max_decisions:
            if time.monotonic() > deadline:
                report['blocked'].append({'reason': 'budget_exhausted', 'detail': '時間預算用晒，下次續跑'})
                break
            state = load_ledger(con)
            alpha_key = repr(lord.next_alpha(state))
            judged = judged_fingerprints(con, state)
            judged_semantic = {r[0] for r in con.execute(
                "SELECT semantic_key FROM queue WHERE status IN ('dev_supported','dev_rejected') AND semantic_key != ''")}
            expl_ids, expl_keys = exploratory_sets(con)
            cached = {(r['hq_id'], r['data_version']) for r in
                      con.execute('SELECT hq_id, data_version FROM checks WHERE alpha_key=?', (alpha_key,))}
            rows, skipped_v2 = [], []
            for r in _queue_rows(con, "status='ready'"):
                if json.loads(r['frozen_json']).get('rule') == dev_judge.SCORE_RULE_V2:
                    skipped_v2.append(r['hq_id'])  # v2 只供研究，正式判決攔截；喺報告交代原因
                    continue
                pack = packs.get(r['domain'])
                if not pack or not pack['verified'] or r['fingerprint'] in judged \
                        or (r['semantic_key'] and r['semantic_key'] in judged_semantic):
                    continue
                if r['hq_id'] in expl_ids or (r['semantic_key'] and r['semantic_key'] in expl_keys):
                    continue
                if (r['hq_id'], pack['data_version']) in cached:
                    continue  # 同一 α、同一資料版本已經確認唔合資格，唔重算
                rows.append({**r, 'id': r['hq_id']})
            if skipped_v2:
                report['skipped_unvalidated_rule'] = sorted(set(report.get('skipped_unvalidated_rule', [])) | set(skipped_v2))
            ineligible = []

            def evaluate(row, st):
                pack = packs[row['domain']]
                frozen = json.loads(row['frozen_json'])
                try:
                    # 封印嘅 rule 揀判官：舊 v1 登記永遠用 v1，唔會換 v2 再試
                    judge_fn = dev_judge.judge_for_rule(frozen.get('rule'))
                    result, new = judge_fn(
                        pack['records'], frozen, allowed_dates=pack['allowed'],
                        state=st, seed=SEED, preregistration=(_batch_path(con, row['batch_sha']), row['hv2_id']))
                except ValueError as exc:
                    raise IntegrityError(f"判官拒絕 {row['hq_id']}：{exc}") from exc
                if result['lord']['status'] not in DECISIONS:
                    if result.get('p') is not None:
                        raise IntegrityError('唔合資格嘅結果唔應該有 p')
                    ineligible.append((row, pack, result))
                return result, new

            if not rows:
                outcome, after = {'status': 'blocked_no_eligible'}, state
            else:
                outcome, after = learning_prioritiser.judge_first_eligible(rows, state, evaluate)
            if outcome['status'] == 'blocked_no_eligible':
                if ineligible:
                    with transaction(con):
                        _record_checks(con, ineligible, state)
                entry = {'reason': 'blocked_no_eligible',
                         'detail': '掃完成條隊都冇合資格（功效／樣本不足或冇假設）；唔扣 alpha',
                         'checked_now': len(ineligible)}
                if skipped_v2:
                    entry['detail'] += f'；另有 {len(skipped_v2)} 條 {dev_judge.SCORE_RULE_V2} 只供研究，未經驗證，正式判決跳過'
                    entry['skipped_unvalidated_rule'] = skipped_v2
                report['blocked'].append(entry)
                break
            row = next(r for r in rows if r['hq_id'] == outcome['id'])
            t = commit_decision(con, outcome=outcome, before=state, after=after, row=row,
                                pack=packs[row['domain']], ineligible=ineligible, run_id=run_id)
            report['decisions'].append({'t': t, 'hq_id': row['hq_id'], 'domain': row['domain'],
                                        'status': outcome['status'], 'p': outcome['result']['p'],
                                        'alpha': outcome['result']['lord']['alpha']})
            write_projections(paths, con)
    return report, load_ledger(con)


def dry_run_preflight(con, packs, state):
    """--dry-run：只做功效預檢（唔計觀察 p、唔寫帳）。"""
    alpha = lord.next_alpha(state)
    out = []
    rows = _queue_rows(con, "status IN ('ready','registered')") if con else []
    with cached_walk_forward():
        for r in rows:
            pack = packs.get(r['domain'])
            if not pack or not pack['verified']:
                continue
            fitted = dev_judge.walk_forward_probabilities(pack['records'], allowed_dates=pack['allowed'])
            frozen = json.loads(r['frozen_json'])
            try:
                _, pre = dev_judge.preflight_for_rule(frozen.get('rule'))(fitted, frozen, alpha)
            except ValueError as exc:
                out.append({'hq_id': r['hq_id'], 'error': str(exc)})
                continue
            out.append({'hq_id': r['hq_id'], 'domain': r['domain'], 'rule': frozen.get('rule'),
                        'p_method': pre.get('p_method'), 'power': pre['power'],
                        'n_days': pre['n_days'], 'n_subgroup_runners': pre['n_subgroup_runners'],
                        'min_sample': pre['min_sample'], 'alpha_assumption': alpha})
    return out


# ---------------------------------------------------------------- 投影

def expected_projections(con):
    files = {}
    state = load_ledger(con)
    if state is not None:
        files['lord_ledger.json'] = _json_bytes(state)
    for r in con.execute('SELECT * FROM judgements ORDER BY t'):
        record = {'t': r['t'], 'fingerprint': r['fingerprint'], 'hq_id': r['hq_id'], 'hv2_id': r['hv2_id'],
                  'domain': r['domain'], 'status': r['status'], 'alpha': r['alpha'], 'p': r['p'],
                  'power': r['power'], 'proposal': json.loads(r['proposal_json']),
                  'result': json.loads(r['result_json']), 'ledger_before': json.loads(r['ledger_before_json']),
                  'ledger_after': json.loads(r['ledger_after_json']), 'evidence': json.loads(r['evidence_json']),
                  'run_id': r['run_id'], 'created_at': r['created_at']}
        files[f"judgements/{r['t']:06d}-{r['fingerprint']}.json"] = _json_bytes(record)
    for r in con.execute('SELECT * FROM candidates ORDER BY t'):
        files[f"candidates/{r['fingerprint']}.json"] = _json_bytes(json.loads(r['record_json']))
    queue = []
    for r in con.execute('SELECT * FROM queue ORDER BY domain, -COALESCE(priority_score, -1e9), hq_id'):
        queue.append({'hq_id': r['hq_id'], 'hv2_id': r['hv2_id'], 'domain': r['domain'], 'status': r['status'],
                      'reason': r['reason'], 'fingerprint': r['fingerprint'], 'priority_score': r['priority_score'],
                      'diversity_excess': None if r['diversity_excess'] is None else bool(r['diversity_excess']),
                      'batch_sha': r['batch_sha'], 'priority_data_version': r['priority_data_version']})
    files['queue.jsonl'] = ''.join(canonical(q) + '\n' for q in queue).encode()
    expl = [json.loads(r['record_json']) for r in con.execute('SELECT record_json FROM exploratory ORDER BY original_id, semantic_key')]
    files['exploratory.jsonl'] = ''.join(canonical(e) + '\n' for e in expl).encode()
    return files


def _quarantine(paths, path, name, reason):
    """來源不明嘅輸出搬去隔離（唔刪）並記錄 quarantine/log.jsonl。"""
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    target = paths.quarantine / stamp / name
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = _sha_file(path)
    os.replace(path, target)
    with (paths.quarantine / 'log.jsonl').open('a', encoding='utf-8') as log:
        log.write(canonical({'at': _now(), 'name': name, 'sha256': digest, 'moved_to': str(target),
                             'reason': reason}) + '\n')
        log.flush()
        os.fsync(log.fileno())
    return str(target)


def write_projections(paths, con):
    files = expected_projections(con)
    try:
        published = json.loads(paths.projection.read_text())['files']
    except (OSError, ValueError, KeyError, TypeError):
        published = {}
    for sub in ('judgements', 'candidates'):
        directory = paths.root / sub
        directory.mkdir(parents=True, exist_ok=True)
        for existing in directory.glob('*.json'):
            if f'{sub}/{existing.name}' not in files:
                _quarantine(paths, existing, f'{sub}/{existing.name}', 'orphan：帳內冇對應記錄')
    for name in sorted(files):
        path = paths.root / name
        if path.exists():
            current = _sha_file(path)
            if current != _sha(files[name]):
                # 判決／候選檔一經發布就唔應該變；其他投影只可以係上一代發布過嘅內容
                immutable = name.startswith(('judgements/', 'candidates/'))
                if immutable or published.get(name) != current:
                    _quarantine(paths, path, name, '同名唔同內容（唔係上一代發布嘅版本）')
        if not path.exists() or path.read_bytes() != files[name]:
            atomic_replace(path, files[name])
        _crash_point('projection:' + name)
    generation = _sha(canonical({k: _sha(v) for k, v in sorted(files.items())}).encode())
    atomic_replace(paths.projection, _json_bytes({'generation': generation, 'written_at': _now(),
                                                  'files': {k: _sha(v) for k, v in sorted(files.items())}}))
    return generation


# ---------------------------------------------------------------- verify / recover / status

def verify(paths, con):
    problems, drift = [], []
    try:
        state = load_ledger(con)
    except IntegrityError as exc:
        return {'status': 'failed', 'problems': [str(exc)]}
    rows = list(con.execute('SELECT * FROM judgements ORDER BY t'))
    if state is None:
        if rows or history_exists(paths, con):
            problems.append('帳本失蹤但已有歷史判決')
        return {'status': 'failed' if problems else 'ok', 'problems': problems, 'tested': 0}
    origin = json.loads(con.execute('SELECT origin_json FROM ledger WHERE id=1').fetchone()['origin_json'])
    replay = origin
    for index, r in enumerate(rows, 1):
        if r['t'] != index:
            problems.append(f't 唔連續：期望 {index}，見到 {r["t"]}')
            break
        if json.loads(r['ledger_before_json']) != replay:
            problems.append(f't={index} 判決前帳唔對')
        proposal = json.loads(r['proposal_json'])
        if lord.fingerprint(proposal) != r['fingerprint']:
            problems.append(f't={index} 指紋唔對')
        try:
            replay, decision = lord.advance(replay, p_value=r['p'], power_at_dev=r['power'], proposal=proposal)
        except ValueError as exc:
            problems.append(f't={index} 重播失敗：{exc}')
            break
        if decision['status'] != r['status'] or not abs(decision['alpha'] - r['alpha']) <= 1e-15:
            problems.append(f't={index} 門檻或判決唔對')
        if json.loads(r['ledger_after_json']) != replay:
            problems.append(f't={index} 判決後帳唔對')
        evidence = json.loads(r['evidence_json'])
        try:
            if _sha_file(evidence['prereg_path']) != evidence['prereg_sha256']:
                problems.append(f't={index} 預登記檔被改')
        except OSError:
            problems.append(f't={index} 預登記檔失蹤')
    if not problems and replay != state:
        problems.append('重播結果同現帳唔一致（wealth／last_domain／fingerprints）')
    try:
        check_prereg_integrity(con)
    except IntegrityError as exc:
        problems.append(str(exc))
    for name, raw in expected_projections(con).items():
        path = paths.root / name
        if not path.exists() or path.read_bytes() != raw:
            drift.append(name)
    status = 'failed' if problems else ('needs_recover' if drift else 'ok')
    return {'status': status, 'problems': problems, 'projection_drift': drift, 'tested': state['tested'],
            'last_domain': state.get('last_domain'), 'wealth': state['wealth']}


def summarise(con):
    if con is None:
        return {'initialised': False}
    counts = {}
    for r in con.execute('SELECT domain, status, COUNT(*) AS n FROM queue GROUP BY domain, status'):
        counts.setdefault(r['domain'], {})[r['status']] = r['n']
    state = load_ledger(con)
    pending = {}
    for r in con.execute("SELECT domain, draft_json FROM queue WHERE status='pending_pack'"):
        draft = json.loads(r['draft_json'])
        info = pending.setdefault(r['domain'], {'count': 0, 'oldest_as_of': None,
                                                'missing': 'full historical dev pack builder unavailable'})
        info['count'] += 1
        stamp = draft.get('as_of')
        if stamp and (info['oldest_as_of'] is None or stamp < info['oldest_as_of']):
            info['oldest_as_of'] = stamp
    return {'initialised': True, 'queue': counts, 'pending_pack': pending,
            'ledger': None if state is None else {'tested': state['tested'], 'rejected': state['rejected'],
                                                  'wealth': state['wealth'], 'last_domain': state.get('last_domain'),
                                                  'next_alpha': lord.next_alpha(state),
                                                  'gamma_version': state.get('gamma_version')},
            'last_t': con.execute('SELECT MAX(t) FROM judgements').fetchone()[0],
            'candidates': con.execute('SELECT COUNT(*) FROM candidates').fetchone()[0],
            'notification_backlog': con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0],
            'notification_note': 'PR1 唔通知；候選全部等 PR2 補發'}


def write_run(paths, record, *, latest=True):
    paths.runs.mkdir(parents=True, exist_ok=True)
    raw = _json_bytes(record)
    atomic_replace(paths.runs / (record['run_id'] + '.json'), raw)
    if latest:
        atomic_replace(paths.latest, raw)


# ---------------------------------------------------------------- CLI

def _clean(report):
    report.pop('packs_loaded', None)
    return report


def execute(args):
    paths = Paths(args.control_root or default_control_root())
    # 必查來源永遠包括預設三個；--exploratory-source 只可以加，唔可以取代
    sources = list(dict.fromkeys([*DEFAULT_EXPLORATORY_SOURCES, *(Path(s) for s in args.exploratory_source)]))
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    started = _now()
    record = {'run_id': run_id, 'command': args.command, 'started_at': started, 'dry_run': bool(getattr(args, 'dry_run', False))}
    if args.command == 'status':
        con = connect(paths, create=False)
        latest = json.loads(paths.latest.read_text()) if paths.latest.exists() else None
        return {'status': 'ok', 'summary': summarise(con), 'latest': latest}, 0
    if args.command == 'verify':
        con = connect(paths, create=False)
        if con is None:
            return {'status': 'ok' if not paths.ledger.exists() else 'failed', 'detail': '未有 state.sqlite3'}, 0
        result = verify(paths, con)
        return result, {'ok': 0, 'needs_recover': 1}.get(result['status'], 2)
    dry = getattr(args, 'dry_run', False)
    t0 = time.monotonic()
    deadline = t0 + getattr(args, 'max_seconds', DEFAULT_MAX_SECONDS)
    try:
        lock = contextlib.nullcontext() if dry else run_lock(paths, args.lock_timeout)
        with lock:
            if not dry and not paths.db.exists() and history_exists(paths, None):
                raise IntegrityError('帳本失蹤（冇 state.sqlite3）但已有歷史判決證據；唔准靜靜開新帳')
            con = connect(paths, create=not dry) if not dry else connect(paths, create=False)
            if args.command == 'recover':
                result = verify(paths, con) if con else {'status': 'ok', 'problems': []}
                if result['status'] == 'failed':
                    record.update(status='failed', reason='integrity', detail=result)
                else:
                    record['quarantined_prereg'] = quarantine_orphan_prereg(paths, con) if con else []
                    record.update(status='ok', generation=write_projections(paths, con) if con else None)
            else:
                blocked, notes = [], []
                if args.command in ('prepare', 'run'):
                    prep = prepare(paths, con, sources=sources, dry_run=dry, run_id=run_id)
                    packs = prep['packs_loaded']
                    record['prepare'] = _clean(prep)
                else:
                    packs = {d: verify_pack(paths, d) for d in RACING}
                if args.command in ('judge', 'run'):
                    rep, _ = judge(paths, con, packs=packs, sources=sources, max_decisions=args.max_decisions,
                                   deadline=deadline, init=args.init_ledger, dry_run=dry, run_id=run_id)
                    record['judge'] = rep
                    blocked = rep['blocked']
                else:
                    blocked = [{'reason': 'blocked_unverified_pack', 'domain': d, 'cause': p['reason']}
                               for d, p in packs.items() if not p['verified']]
                if con is not None and not dry:
                    write_projections(paths, con)
                    record['summary'] = summarise(con)
                    if record['summary']['pending_pack']:
                        notes.append({'reason': 'pending_pack', 'domains': record['summary']['pending_pack']})
                decided = bool(record.get('judge', {}).get('decisions'))
                record.update(status='ok' if decided or not blocked else 'blocked',
                              reasons=sorted({b['reason'] for b in blocked}), blocked=blocked, notes=notes)
    except LockBusy as exc:
        record.update(status='skipped_locked', reason=str(exc), finished_at=_now())
        if not dry:
            write_run(paths, record, latest=False)
        return record, 0
    except (IntegrityError, sqlite3.DatabaseError) as exc:
        record.update(status='failed', reason=str(exc))
    record['finished_at'] = _now()
    if not dry:
        write_run(paths, record)
    return record, (2 if record['status'] == 'failed' else 0)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--control-root', type=Path, help='WongChoiControl（預設 wongchoi_paths.control_state_root()）')
    parser.add_argument('--exploratory-source', action='append', default=[],
                        help='額外探索性試判資料夾（可重覆；預設外置碟 P2／P2.5／p25c 永遠必查）')
    parser.add_argument('--lock-timeout', type=float, default=DEFAULT_LOCK_TIMEOUT)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'judge', 'run'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--dry-run', action='store_true', help='只驗證同功效預檢；唔計觀察 p、唔寫任何嘢')
        if name != 'prepare':
            cmd.add_argument('--max-decisions', type=int, default=DEFAULT_MAX_DECISIONS)
            cmd.add_argument('--max-seconds', type=float, default=DEFAULT_MAX_SECONDS)
            cmd.add_argument('--init-ledger', action='store_true', help='明確初始化新 LORD++ 帳（只限未有帳兼冇歷史）')
    for name in ('status', 'verify', 'recover'):
        sub.add_parser(name)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if getattr(args, 'max_decisions', 1) < 1:
        raise SystemExit('--max-decisions 要 ≥1')
    record, code = execute(args)
    print(json.dumps(record, ensure_ascii=False, indent=2, default=str))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
