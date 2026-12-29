#!/usr/bin/env python3
"""Bounded, file-backed Colab queue; all execution goes through colab_job."""
import argparse
import ast
import gzip
import csv
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import tempfile
import time
from types import SimpleNamespace
import uuid
from zoneinfo import ZoneInfo

# shared_wong_choi 都有一個 colab_job.py；一定要用同目錄呢份（有上傳閘嗰份）。
if str(Path(__file__).resolve().parent) != sys.path[0]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import colab_job
import codex_delegate
import weekly_scorecard

# L4 and CPU measured 2026-12-22; remaining rates are conservative estimates.
RATES = {'none': .08, 'T4': 1.5, 'L4': 2.8, 'G4': 5., 'A100': 8.}
STATES = ('pending', 'running', 'done', 'failed')
DIRECTORY_MAX_BYTES = 1200 * 1024 * 1024
DIRECTORY_MAX_FILES = 20000
MACHINE_CAP = 2
MIN_BALANCE = 20             # 冇每日上限，用到淨返呢個數先停，留畀正式評分（Kelvin 2026-12-24）
RESERVED_OVERHEAD_SECONDS = 1200
# 正式評分用緊 Colab 嘅時段（悉尼時間）：(開始), (隔幾多日, 完)。完嗰刻用 03:00：轉鐘日 02:xx 會重複或者消失。夜晚＝HKJC 21:30/23:30/00:30＋AU 22:30 封存；朝早＝HKJC 08:00/11:00
RESERVED_WINDOWS = (((21, 15), (1, 3, 0)), ((7, 45), (0, 11, 45)))
CAPACITY_POLL = 120          # 正式單等機位，最耐幾多秒試一次
PRERACE_CATEGORIES = (colab_job.TABICL_CATEGORY, colab_job.AU_TABICL_CATEGORY)
DEFAULTS = dict(input=[], input_dir=[], split_input_dirs=False, repo_bundle=[], allow_dirty=False,
                allow_unscanned=False, workdir='/content/repo', holdout_after=colab_job.DEFAULT_HOLDOUT_AFTER.isoformat(),
                holdout_dates=[], allow_post_holdout=False, hkjc_static_metadata=False,
                output=[], gpu='none', gpu_fallbacks=[], no_t4_fallback=False, timeout=3600,
                pip=[], dry_run=False, job_category='', first_race_start='', prepare_manifest='', domain='', input_sha256='', manifest_sha256='', repo_commit='')


def today():
    return datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()


def split_charge(start, end, cu, gpu):
    zone = ZoneInfo('Australia/Sydney')
    if end <= start:
        end = start + 0.000001
    parts = []
    current = start
    while current < end:
        day = datetime.fromtimestamp(current, zone).date()
        midnight = datetime.combine(day + timedelta(days=1), datetime.min.time(), zone).timestamp()
        finish = min(end, midnight)
        parts.append({'day': day.isoformat(), 'seconds': finish - current, 'gpu': gpu,
                      'cu': cu * (finish - current) / (end - start)})
        current = finish
    return parts


def process_start(pid):
    try:
        p = subprocess.run(['ps', '-p', str(pid), '-o', 'lstart='], capture_output=True, text=True, timeout=5)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
        if p.returncode == 1 and not p.stderr.strip():
            return None
        raise RuntimeError('cannot inspect process start time')
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('cannot inspect process start time') from exc


def redact_errors(value):
    if isinstance(value, dict):
        return {k: colab_job.redact(v) if isinstance(v, str) and (k == 'error' or k.endswith('_error')) else redact_errors(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_errors(v) for v in value]
    return value


def atomic(path, obj):
    obj = redact_errors(obj)
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    try:
        with tmp.open('x', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def hashes(args):
    paths = [Path(args['script']), *(Path(p) for p in args.get('input', []))]
    result = [colab_job.inspect_file(p) for p in paths]
    for item in args.get('input_dir', []):
        root = Path(item).expanduser()
        if root.is_symlink() or not root.is_dir():
            raise ValueError('input directory missing or symlink')
        for p in sorted(root.rglob('*')):
            if p.is_symlink():
                raise ValueError('symlink in input directory')
            if p.is_file():
                result.append({**colab_job.inspect_file(p), 'relative_path': p.relative_to(root).as_posix(), 'input_dir': str(root)})
    return result


def validate_directories(args, *, scan=True):
    count = total = 0
    cutoff = date.fromisoformat(args['holdout_after'])
    forbidden = frozenset(date.fromisoformat(x) for item in args['holdout_dates'] for x in item.split(','))
    for directory in args['input_dir']:
        root = Path(directory).expanduser()
        if root.is_symlink() or not root.is_dir() or any(term in str(root).lower() or term in str(root.resolve()).lower() for term in colab_job.BLOCKED):
            raise ValueError('invalid or blocked input directory')
        for p in sorted(root.rglob('*')):
            if p.is_symlink():
                raise ValueError('symlink in input directory')
            if p.is_dir():
                continue
            _, _, size = colab_job.validate_file(p)
            count += 1
            total += size
            if count > DIRECTORY_MAX_FILES or total > DIRECTORY_MAX_BYTES:
                raise ValueError('input directories exceed queue limits')
            if scan:
                colab_job.validate_queue_member(p, cutoff, scan_all_values=args['hkjc_static_metadata'], forbidden_dates=forbidden, directory=True)


TICK_SECONDS = 3 * 3600      # 一輪最多接單 3 個鐘：每日維度單（dimension_daily）喺每輪開工前先派


def code_version():
    here = Path(__file__).resolve()
    try:
        return tuple(hashlib.sha256((here.parent / n).read_bytes()).hexdigest() for n in ('colab_queue.py', 'colab_job.py', 'colab_followup.py', 'weekly_scorecard.py'))
    except OSError:                    # 更新緊讀唔到：當已經變咗，收手
        return time.monotonic_ns()


def touches_reserved(now, timeout):
    """研究單連埋啟動時間會唔會撞到正式評分時段（夜晚同朝早）。"""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('clock must return timezone-aware datetime')
    zone = ZoneInfo('Australia/Sydney')
    now = now.astimezone(zone)
    start = now.timestamp()
    duration = timeout + RESERVED_OVERHEAD_SECONDS
    end = start + duration
    for offset in range(-1, int(duration // 86400) + 3):
        midnight = datetime.combine(now.date() + timedelta(days=offset), datetime.min.time(), zone)
        for (h1, m1), (days, h2, m2) in RESERVED_WINDOWS:
            begin = midnight.replace(hour=h1, minute=m1).timestamp()
            finish = (midnight + timedelta(days=days)).replace(hour=h2, minute=m2).timestamp()
            if start < finish and end >= begin:
                return True
    return False


def longest_gpu_window():
    """兩段正式時段之間最長嘅空檔（秒）。保留時段一改，呢個數自己跟。"""
    spans = []
    for day in range(3):
        for (h1, m1), (days, h2, m2) in RESERVED_WINDOWS:
            spans.append((day * 86400 + h1 * 3600 + m1 * 60, (day + days) * 86400 + h2 * 3600 + m2 * 60))
    spans.sort()
    longest, busy_until = 0, spans[0][1]
    for start, finish in spans[1:]:
        longest = max(longest, start - busy_until)
        busy_until = max(busy_until, finish)
    return longest


def gpu_limit_problem(args):
    """GPU 研究單連開機收機長過最長空檔，就永遠排唔到；回原因，冇問題回空字串。"""
    if not uses_gpu({'args': args}) or args.get('job_category') in PRERACE_CATEGORIES:
        return ''
    timeout = args.get('timeout', DEFAULTS['timeout'])
    longest = longest_gpu_window() - RESERVED_OVERHEAD_SECONDS       # 撞正邊界都算撞，所以要細過
    if timeout < longest:
        return ''
    return (f'GPU 研究單時限 {timeout} 秒太長，會永遠排唔到：正式評分時段之間最長空檔 {longest_gpu_window() / 3600:g} 個鐘，'
            f'扣開機收機 {RESERVED_OVERHEAD_SECONDS // 60} 分鐘，時限最多 {longest - 1} 秒。請拆細張單再入隊')


DISCONNECT_RETRIES = 3
# Colab 工具自己嘅錯誤框之後先有呢句；研究 code 自己拋嘅錯唔會跟住個框尾。
DISCONNECTED = re.compile(r'╯\s*\nRuntimeError: Connection was lost\.')


def disconnected(record):
    return record.get('error_stage') in ('install', 'exec') and bool(DISCONNECTED.search(record.get('error') or ''))


def forgive_disconnect(job):
    """斷線唔係研究 code 錯：唔計嘗試次數，但有上限同退避（每次都會用點數）。夠數就照計。"""
    if job.get('disconnect_retries', 0) >= DISCONNECT_RETRIES:
        return False
    job['disconnect_retries'] = job.get('disconnect_retries', 0) + 1
    job['attempts'] = max(0, job['attempts'] - 1)
    job['next_try_at'] = time.time() + 300 * 2 ** (job['disconnect_retries'] - 1)
    return True


CAPACITY_ERROR = re.compile(r'too many active sessions|\b503\b|allocation refused|precondition failed', re.I)


def capacity_failure(record, error=None):
    """開機冇機位（run_once 同 recover 共用同一個判斷）。"""
    text = error if error is not None else record.get('error')
    return record.get('error_stage') == 'new' and bool(CAPACITY_ERROR.search(text or ''))


def refund_capacity(job, longest=7200):
    """容量失敗唔計嘗試次數，改計容量重試同退避。呼叫方要確保每次失敗只退一次。"""
    job['attempts'] -= 1
    job['capacity_retries'] += 1
    job['next_try_at'] = time.time() + min(longest, 60 * 2 ** min(job['capacity_retries'] - 1, 7))


def research_target(job, ok, infra, capacity):
    """研究單去向（run_once 同 recover 共用）：基建錯只經 forgive_disconnect 豁免，其餘照原有次數規則。"""
    forgiven = not ok and infra and not job.get('disconnect_retries', 0) and forgive_disconnect(job)
    pending = forgiven or (capacity and job['capacity_retries'] < 20) or (not capacity and job['attempts'] < job['max_attempts'])
    return ('done' if ok else 'pending' if pending else 'failed'), forgiven


def uses_gpu(job):
    return job['args'].get('gpu', 'none') != 'none' or bool(job['args'].get('gpu_fallbacks'))


def gpu_reserved(now, job):
    timeout = job['args'].get('timeout', DEFAULTS['timeout'])
    if type(timeout) is not int:               # 壞單：放行畀 validate_job 移去 failed，唔好阻住成條隊
        return False
    try:
        # 永遠排唔到嘅單唔好靜靜等：放行畀 validate_job 連原因移去 failed
        return not gpu_limit_problem(job['args']) and touches_reserved(now, timeout)
    except (TypeError, OverflowError):         # 壞單：validate_job 一樣會拒，唔好阻住成條隊
        return False


def run_job(queue, ident, wait_seconds, sleep=time.sleep):
    """正式單專用：淨係跑 ident 呢張；暫時開唔到機就等位再試，最多等 wait_seconds。"""
    limit = time.monotonic() + wait_seconds
    while time.monotonic() < limit:            # 過咗時限就一次都唔准再開機
        rc = queue.run_once(1, only=ident, deadline=limit)
        job = next((j for _, j in queue.items('pending') if j['id'] == ident), None)
        if job is None and not rc and any(j['id'] == ident for _, j in queue.items('running')):
            sleep(min(1, max(0, limit - time.monotonic())))
            continue
        if job is None or (rc and not getattr(queue, 'usage_unavailable', False)):
            return rc
        pause = min(CAPACITY_POLL, max(1, job.get('next_try_at', 0) - time.time()) if job.get('next_try_at') else CAPACITY_POLL)
        if time.monotonic() + pause >= limit:
            break
        sleep(pause)
    return 1 if getattr(queue, 'usage_unavailable', False) else 0


# 每個旺財只准呢啲欄；唔喺名單 = 唔收，所以賠率欄改咩名都入唔到。實驗欄一律 `z_<因素組>_<名>`，
# 新因素組要喺呢度登記（即係要經覆核），唔好開返任意 z_。
DOMAIN_COLUMNS = {
    'au': ('race_id', r'race_id|date|horse_no|finish_pos|ability|barrier|weight_kg|distance_m|field_size'
                      r'|m_(?:stability|pace_perf|race_shape|jockey_trainer|class_weight|track|form_line|preparation)'
                      r'|f_(?:class|confidence|consistency|distance|form|form_quality|formline|health|jockey|jockey_horse_fit|'
                      r'pace_figure|pace_map|performance_quality|preparation|rating|sectional|track|trainer|trial|'
                      r'trial_speed|weight)_score'
                      r'|z_(?:home|trial|away|claim|synth|wet|straight|debut|spell|intent|cmove|wt)_[a-z0-9_]+'),
    'nba': ('game_id', r'game_id|date|player_id|team_id|stat|y|z_(?:rate|minutes|rest|usage|opp|pace)_[a-z0-9_]+'),
    'tennis': ('match_id', r'match_id|date|tour|player_id|surface|tier|y|z_(?:serve_(?:edge|first|second|return|ace)|rating_(?:model|overall|surface|rank_gap|has_rank|n)|form_(?:edge|n90|win10|opponent)'
                      r'|rank_(?:edge|top_n)|level_(?:edge|n|surface_n)|round_edge|h2h_(?:edge|n)|pressure_(?:edge|big|tiebreak|saved)'
                      r'|switch_(?:diff|surface_streak|n30_surface)|fatigue_(?:days_gap|m30|svg30|deciding30)'
                      r'|extra_(?:df_rate|hold_rate|break_rate|bp_conv|deciding|comeback|rank_pts))'),
}
PRICE_PARTS = re.compile(r'odds|price|market|money_?line|implied|overround|dividend|payout|book|sportsbet|ladbrokes|betfair|b365|pinnacle|bsp|bfsp|fluc|spread|handicap|over_?under|threshold')
PRICE_TOKENS = frozenset(('sp', 'mkt', 'fair', 'vig', 'devig', 'novig', 'tab', 'ml'))
OTHER_SPORT = re.compile(r'hkjc|sha ?tin|happy ?valley|沙田|跑馬地', re.I)
CELL_DATE = re.compile(r'(?<!\d)(20\d\d)[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)|(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](20\d\d)(?!\d)|(?<!\d)(20\d\d)([01]\d)([0-3]\d)(?!\d)')


def domain_dev_end(domain):
    if domain not in DOMAIN_COLUMNS:
        raise ValueError('unknown queue domain')
    shared = str(Path(__file__).resolve().parents[1] / 'skills/shared_wong_choi')
    if shared not in sys.path:
        sys.path.append(shared)
    import dev_inventory
    return dev_inventory.AU_REPLAY_END if domain == 'au' else dev_inventory.CUTOFF - timedelta(days=1)


def with_defaults(args):
    """冇寫截止日先用該旺財 dev 截止日；自己寫明嘅照跟，唔放寬。"""
    if args.get('domain') and 'holdout_after' not in args:
        args = {**args, 'holdout_after': domain_dev_end(args['domain']).isoformat()}
    return {**DEFAULTS, **args}


def apply_domain(args):
    """AU／NBA／網球研究單（Kelvin 2026-12-23 批「happy to make it automatic」）：每個旺財用自己嘅 dev 截止日。

    日期只喺 `dev_inventory` 定義，唔另寫。只收 CSV：欄名要喺 `DOMAIN_COLUMNS`、每行要有合法日期同該旺財嘅賽事編號，
    全部格仔掃日期。留白 = 照舊用 HKJC 截止日。
    """
    domain = args['domain']
    if not domain:
        if date.fromisoformat(args['holdout_after']) > colab_job.DEFAULT_HOLDOUT_AFTER:
            raise ValueError('queue cutoff cannot be later than default')
        return args
    last = domain_dev_end(domain)
    if args['input_dir'] or args['repo_bundle'] or args['job_category'] or args['hkjc_static_metadata'] or not args['input']:
        raise ValueError('domain job accepts CSV input files only')
    cutoff = date.fromisoformat(args['holdout_after'])
    if cutoff > last:
        raise ValueError('queue cutoff cannot be later than domain dev end')
    blocked = {x for item in args['holdout_dates'] for x in item.split(',')}
    if domain == 'nba':
        import dev_inventory
        blocked |= dev_inventory.NBA_HOLDOUT_DAYS
        args = {**args, 'holdout_dates': sorted(blocked)}
    for path in args['input']:
        validate_domain_csv(path, domain, cutoff, {date.fromisoformat(x) for x in blocked})
    return args


def validate_domain_csv(path, domain, cutoff, blocked):
    name = str(path).lower()
    if not name.endswith(('.csv', '.csv.gz')):
        raise ValueError('domain job accepts CSV input files only')
    identity, allowed = DOMAIN_COLUMNS[domain]
    with (gzip.open if name.endswith('.gz') else open)(Path(path).expanduser(), 'rt', encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, None) or []
        if len(header) != len(set(header)) or not {identity, 'date'} <= set(header) or (domain == 'tennis' and 'tour' not in header):
            raise ValueError('domain CSV needs unique headers with date and event identity')
        for column in header:
            if (not re.fullmatch(allowed, column) or PRICE_PARTS.search(column) or PRICE_TOKENS.intersection(column.split('_'))
                    or (domain != 'au' and 'line' in column.split('_'))):   # AU 嘅 form_line 係賽績線，唔係盤口
                raise ValueError('column not allowed: ' + column)
        at, who, rows = header.index('date'), header.index(identity), 0
        for row in reader:
            if len(row) != len(header) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', row[at]):
                raise ValueError('domain CSV row needs an ISO date')
            if domain == 'au':
                if not re.fullmatch(re.escape(row[at]) + r'\|[^|]*[A-Za-z]{3}[^|]*\|\d+', row[who]) or row[at] < '2026-08-05':
                    raise ValueError('AU race_id must be date|meeting|race')
            elif not re.fullmatch(r'\d+', row[who]):
                raise ValueError('event identity must be numeric')
            if domain == 'tennis' and not row[header.index('tour')].strip():
                raise ValueError('tennis row needs a tour')
            for column, cell in zip(header, row):
                if OTHER_SPORT.search(cell):
                    raise ValueError('row belongs to another sport')
                if column in ('player_id', 'team_id') and not re.fullmatch(r'\d*', cell):
                    raise ValueError('identity must be numeric')
                for m in CELL_DATE.finditer(cell):
                    g = m.groups()
                    y, mo, d = (g[0:3] if g[0] else (g[5], g[4], g[3]) if g[3] else g[6:9])
                    try:
                        day = date(int(y), int(mo), int(d))
                    except ValueError:
                        if g[6]:
                            continue   # 純數字，唔係日期
                        raise ValueError('invalid date in domain CSV') from None
                    if day > cutoff or day in blocked:
                        raise ValueError('domain CSV contains a non-dev date')
            rows += 1
        if not rows:
            raise ValueError('domain CSV is empty')


def check_declared_outputs(script, outputs):
    """Reject extra outputs only for a script consisting entirely of literal writes."""
    if not outputs:
        return
    written = set()
    pathlib_imported = False
    tree = None
    try:
        tree = ast.parse(Path(script).expanduser().read_text(encoding='utf-8'))
        for node in tree.body:
            if (isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == 'pathlib'
                    and [(a.name, a.asname) for a in node.names] == [('Path', None)]):
                pathlib_imported = True
                continue
            call = node.value
            target = call.func.value
            if not (isinstance(node, ast.Expr) and isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute) and isinstance(target, ast.Call)
                    and isinstance(target.func, ast.Name) and not target.keywords and not call.keywords
                    and len(call.args) == 1 and isinstance(call.args[0], ast.Constant)
                    and all(isinstance(a, ast.Constant) for a in target.args)):
                raise ValueError
            args = [a.value for a in target.args]
            if target.func.id == 'open' and call.func.attr == 'write' and len(args) == 2 and args[1] in ('w', 'wt', 'wb'):
                pass
            elif pathlib_imported and target.func.id == 'Path' and len(args) == 1 and call.func.attr in ('write_text', 'write_bytes'):
                pass
            else:
                raise ValueError
            if not isinstance(args[0], str) or not args[0].startswith('/content/') or '..' in Path(args[0]).parts:
                raise ValueError
            written.add(Path(args[0]))
        if not written:
            raise ValueError
    except (OSError, UnicodeError, SyntaxError, ValueError, AttributeError, TypeError):
        pending = [name for name in outputs if Path(name) not in written]
        if pending:
            literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)} if tree else set()
            absent = [name for name in pending if name not in literals and Path(name).name not in literals]
            print('提示：未能靜態核實以下 output，請核對：' + '、'.join(pending)
                  + ('；程式冇直接列出檔名：' + '、'.join(absent) if absent else ''), file=sys.stderr)
        return
    extra = [name for name in outputs if Path(name) not in written]
    if extra:
        raise ValueError('output includes a file the script does not write: ' + ', '.join(extra))


def check_admission(args, clock):
    script = Path(args['script']).expanduser()
    # Notebook argv, no input files or Colab client. The probe interprets only
    # side-effect-free startup operations, never imports the submitted program.
    with script.open('rb') as source:
        try:
            result = subprocess.run([sys.executable, '-I', '-S', str(Path(__file__).with_name('colab_startup.py')),
                                     '/content/' + script.name, '-f', '/tmp/kernel.json'],
                                    stdin=source, env={}, capture_output=True, timeout=10)
        except subprocess.TimeoutExpired as exc:
            raise ValueError('啟動預檢超過 10 秒（-f）') from exc
    note = result.stderr.decode(errors='replace').strip()
    if result.returncode:
        raise ValueError('Colab 啟動參數 -f 預檢失敗：' + colab_job.redact(note[-500:]))
    if note:
        print(note, file=sys.stderr)
    now = (clock or (lambda: datetime.now(ZoneInfo('Australia/Sydney'))))()
    if args.get('job_category') not in PRERACE_CATEGORIES and touches_reserved(now, args['timeout']):
        effect = 'GPU 要等空檔' if uses_gpu({'args': args}) else '研究最多用一個機位'
        print(f"提示：而家開，時限 {args['timeout']} 秒連開收機會掂到正式評分保留時段，{effect}", file=sys.stderr)


def validate_job(args, title, priority, est_cu, max_attempts, *, clock=None, scan_directories=True):
    if (not isinstance(args, dict) or not isinstance(title, str) or not title.strip()
            or type(priority) is not int or type(max_attempts) is not int or max_attempts < 1
            or type(est_cu) not in (int, float) or not math.isfinite(est_cu) or est_cu <= 0):
        raise ValueError('invalid title, estimate or attempts')
    unknown = set(args) - (set(DEFAULTS) | {'script', 'upload_chunk_bytes', 'title'})
    if unknown or not args.get('script'):
        raise ValueError('invalid or missing job arguments')
    args = {**with_defaults(args), 'title': title}
    for key, default in DEFAULTS.items():
        value = args[key]
        if type(value) is not type(default):
            raise ValueError('invalid type: ' + key)
        if isinstance(value, list) and any(type(v) is not str for v in value):
            raise ValueError('invalid list: ' + key)
    if type(args['script']) is not str or not args['script']:
        raise ValueError('invalid script')
    if Path(args['script']).suffix.lower() != '.py' or len(args['input_dir']) > 5 or args['split_input_dirs'] or args['allow_dirty'] or len(args['input']) > 20:
        raise ValueError('queue accepts only Python script, up to 20 files, and clean repo paths')
    for path in [args['script'], *args['input']]:
        p = Path(path).expanduser()
        if p.is_symlink() or not p.is_file():
            raise ValueError('input must be a regular non-symlink file')
    args = apply_domain(args)
    if any(colab_job.input_kind(p) == 'unknown' for p in args['input']):
        raise ValueError('unsupported queue input format')
    names = []
    for remote in args['output']:
        p = Path(remote)
        if not remote.startswith('/content/') or ':' in remote or '..' in p.parts or p.name in ('', '.', '..') or remote.endswith('/'):
            raise ValueError('output must be a remote file under /content')
        names.append(colab_job.output_key(p.name))
    if len(names) != len(set(names)):
        raise ValueError('duplicate output filename')
    check_declared_outputs(args['script'], args['output'])
    if args['repo_commit'] and not re.fullmatch(r'[0-9a-f]{40}', args['repo_commit']):
        raise ValueError('repo_commit must be a full lowercase SHA-1')
    if args['repo_bundle']:
        repo = Path(colab_job.git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
        commit = args['repo_commit']
        if commit:
            if colab_job.git(repo, 'rev-parse', '--verify', commit + '^{commit}').decode().strip() != commit:
                raise ValueError('repo_commit is not a commit')
        for item in args['repo_bundle']:
            p = Path(item)
            if p.is_absolute() or '..' in p.parts or str(p) in ('', '.') or any(x in item.lower() for x in colab_job.BLOCKED):
                raise ValueError('invalid repo path')
            if commit:
                colab_job.git(repo, 'cat-file', '-e', commit + ':' + item)
            elif not colab_job.git(repo, 'ls-files', '-z', '--', item) or colab_job.git(repo, 'status', '--porcelain', '--untracked-files=normal', '--', item):
                raise ValueError('repo path must be tracked and clean')
    if 'upload_chunk_bytes' in args and (type(args['upload_chunk_bytes']) is not int or args['upload_chunk_bytes'] <= 0):
        raise ValueError('invalid chunk size')
    if args['allow_unscanned'] or args['allow_post_holdout'] or args['timeout'] <= 0:
        raise ValueError('unsafe override or timeout')
    if problem := gpu_limit_problem(args):
        raise ValueError(problem)
    validate_directories(args, scan=scan_directories)
    if args['gpu'] not in colab_job.GPU_CHOICES or any(g not in colab_job.GPU_FALLBACK_CHOICES for g in args['gpu_fallbacks']) or args['dry_run']:

        raise ValueError('invalid GPU or dry run')
    prerace_cat = colab_job.prerace_category(SimpleNamespace(**args))
    if prerace_cat:
        forbidden = frozenset(date.fromisoformat(x) for item in args['holdout_dates'] for x in item.split(','))
        if prerace_cat == colab_job.TABICL_CATEGORY:
            colab_job.validate_tabicl(args['script'], args['input'], args['first_race_start'], manifest_path=args['prepare_manifest'], clock=clock, forbidden_dates=forbidden)
        else:
            colab_job.validate_au_tabicl(args['script'], args['input'], args['first_race_start'], manifest_path=args['prepare_manifest'], clock=clock, forbidden_dates=forbidden)
        if args['manifest_sha256']:
            try:
                manifest_hash = colab_job.inspect_file(Path(args['prepare_manifest']))['sha256']
            except OSError as exc:
                raise ValueError(f'TabICL manifest unavailable: {exc}') from exc
            if manifest_hash != args['manifest_sha256']:
                raise ValueError('TabICL manifest hash mismatch')
    else:
        for path in args['input']:
            forbidden = frozenset(date.fromisoformat(x) for item in args['holdout_dates'] for x in item.split(','))
            colab_job.validate_queue_member(path, date.fromisoformat(args['holdout_after']), scan_all_values=args['hkjc_static_metadata'], forbidden_dates=forbidden)
    est_cu = max(est_cu, (args['timeout'] + 600) / 3600 * max(RATES[g] for g in [args['gpu'], *args['gpu_fallbacks'], *(['T4'] if args['gpu'] != 'none' and not args['no_t4_fallback'] else [])]))
    return args, est_cu


def finite(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except OverflowError:                      # 幾百位嘅整數
        return False


def job_problem(path, item=None):
    """pending 單有冇壞到隊列排唔到位；None = 冇問題。內容合唔合規矩照由 validate_job 判。"""
    try:
        j = json.loads(path.read_text(encoding='utf-8')) if item is None else item
        json.dumps(j, ensure_ascii=False).encode('utf-8')      # 寫唔返落盤嘅字元，之後搬單會爆
    except (ValueError, RecursionError) as exc:
        return f'讀唔到內容（{type(exc).__name__}）'
    if not isinstance(j, dict):
        return '內容唔係一張單'
    if not weekly_scorecard.shallow(j):
        return '內容疊得太深'
    ok = {'id': j.get('id') == path.stem, 'title': isinstance(j.get('title'), str), 'args': isinstance(j.get('args'), dict),
          'priority': type(j.get('priority')) is int, 'est_cu': finite(j.get('est_cu')),
          'next_try_at': finite(j.get('next_try_at', 0)),
          'charges': isinstance(j.get('charges'), list) and all(isinstance(c, dict) and finite(c.get('cu')) and 'day' in c for c in j['charges']),
          **{k: type(j.get(k)) is int for k in ('attempts', 'max_attempts', 'capacity_retries')},
          **{k: type(j.get(k, 0)) is int for k in ('attempt_serial', 'disconnect_retries')}}
    bad = [k for k, good in ok.items() if not good]
    return '欄位壞咗：' + '、'.join(bad) if bad else None


def input_signature(args):
    """輸入檔冇郁過就唔使同一轉重新掃（70MB 要幾分鐘）；資料夾輸入照舊每次掃；正式單有開跑前時限，每次都要重新驗。"""
    if args.get('input_dir') or args.get('job_category'):
        return None
    try:
        stats = [os.stat(Path(p).expanduser()) for p in [args['script'], *args['input']]]
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        return None
    return tuple((x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns) for x in stats)


class Queue:
    def __init__(self, root=None, runner=None, job_runner=None, clock=None):
        self.root = (Path(root) if root else codex_delegate.control_root() / 'colab_queue').resolve()
        self.clock = clock
        self.runner = runner or subprocess.run
        self.job_runner = job_runner or colab_job.run_job
        self.after_job = None
        self.root.mkdir(parents=True, exist_ok=True)
        for state in (*STATES, 'manifests'):
            (self.root / state).mkdir(exist_ok=True)

    @contextmanager
    def lock(self, *, wait=False, name='.lock'):
        with (self.root / name).open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    @contextmanager
    def add_lock(self):
        with (self.root / '.add.lock').open('a') as f:
            deadline = time.monotonic() + 60
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('queue add lock timed out after 60 seconds')
                    time.sleep(0.1)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    @contextmanager
    def account_capacity(self):
        """Serialize usage → claim across the account, including private scoring queues.
        running and blocked remain authoritative. Keep only roots that still own a slot.
        """
        control = codex_delegate.control_root().resolve()
        control.mkdir(parents=True, exist_ok=True)
        registry = control / 'colab_capacity_roots.json'
        with self.lock(wait=True, name=control / '.colab_capacity.lock'):
            active = {}
            try:
                prior = json.loads(registry.read_text()) if registry.exists() else []
                if not isinstance(prior, list) or not all(isinstance(x, str) and x for x in prior):
                    raise ValueError
            except (OSError, ValueError):     # 壞咗：今次當佔一個位（保守），之後照標準位置重寫，唔好拖冧隊列
                print(f'⚠️ {registry} 讀唔到，今次當佔一個機位', flush=True)
                active[f'unreadable:{registry}'] = {'args': {'gpu': 'T4'}, 'session_name': f'unreadable:{registry}'}
                prior = None
            # 隊列唔喺呢個 control root 之下（例如測試用 tmp 隊列配真 control）：照數，但唔准寫入登記檔
            registrable = self.root.is_relative_to(control)
            # Discover pre-upgrade claims in the standard production queue locations too.
            roots = {self.root, control / 'colab_queue', *control.glob('*/queue'), *map(Path, prior or [])}
            keep = {str(self.root)} if registrable else set()
            for root in roots:
                for path in (root / 'running').glob('*.json'):
                    try:
                        row = json.loads(path.read_text())
                        if not isinstance(row.get('args'), dict) or not isinstance(row['session_name'], str):
                            raise ValueError
                    except FileNotFoundError:  # another queue has just verified stop and moved it
                        continue
                    except (ValueError, KeyError, TypeError, AttributeError):  # 讀唔到當佔住一個位，唔好拖冧其他隊列
                        row = {'args': {'gpu': 'T4'}, 'session_name': f'unreadable:{path}'}
                    active[row['session_name']] = row
                    keep.add(str(root))
                blocked = root / 'blocked.json'
                try:
                    incidents = json.loads(blocked.read_text())['incidents']
                    if not all(isinstance(x, dict) and isinstance(x.get('session_name'), str) for x in incidents):
                        raise ValueError
                except FileNotFoundError:
                    incidents = []
                except (ValueError, KeyError, TypeError):
                    incidents = [{'session_name': f'unreadable:{blocked}'}]
                for incident in incidents:
                    # 事故只靠雲端列表數：部機真係仲喺度，sessions() 已經數咗（run_once）。
                    # 研究單封住時 running/<id>.json 仲喺度：同一部機一樣要標做事故，唔可以當認領霸位
                    name = incident['session_name']
                    active[name] = {'args': {'gpu': 'T4'}, **active.get(name, {}), **incident, 'incident': True}
                    keep.add(str(root))
            if registrable and sorted(keep) != prior:
                try:
                    atomic(registry, sorted(keep))
                except OSError as exc:        # 登記檔寫唔到唔阻開工：今次照已讀到嘅數
                    print(f'⚠️ {registry} 寫唔到：{exc}', flush=True)
            yield list(active.values())

    def items(self, state):
        result = []
        for p in sorted((self.root / state).glob('*.json')):
            try:
                item = json.loads(p.read_text(encoding='utf-8'))
                if state == 'pending' and job_problem(p, item):
                    continue
                result.append((p, item))
            except FileNotFoundError:
                continue
            except (ValueError, RecursionError) as exc:        # 其他狀態壞咗照停隊列（可能仲有機開緊），但要講明邊個檔
                if state == 'pending':
                    continue
                raise ValueError(f'{state}/{p.name} 讀唔到（{type(exc).__name__}）') from exc
        return result

    def quarantine(self):
        """壞單原檔搬去 quarantine/，failed 留一張寫明原因嘅記錄（會通知）；其他單照跑。回搬走咗嘅編號。"""
        moved = []
        for p in sorted((self.root / 'pending').glob('*.json')):
            with self.add_lock():
                try:
                    problem = job_problem(p)
                    if not problem:
                        continue
                    old = json.loads(p.read_text(encoding='utf-8'))
                except FileNotFoundError:
                    continue
                except (ValueError, RecursionError):
                    old = {}
                old = old if isinstance(old, dict) else {}
                charges = old.get('charges') if isinstance(old.get('charges'), list) else []
                name, prior = p.stem, self.root / 'failed' / p.name
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
                previous = next((x for x in (self.root / 'failed').glob(p.stem + '-bad-*.json')
                                 if (weekly_scorecard.read(x) or {}).get('quarantine_hash') == digest
                                 and (weekly_scorecard.read(x) or {}).get('original_id') == p.stem
                                 and not (self.root / 'quarantine' / x.name).exists()), None)
                # 上次寫完記錄未搬檔就死機：沿用嗰張記錄，唔好通知同計數兩次
                record = weekly_scorecard.read(prior) or {}
                halfway = (record.get('quarantined') is True and record.get('original_id') == p.stem
                           and record.get('quarantine_hash') == digest and not (self.root / 'quarantine' / p.name).exists())
                if previous:
                    name = previous.stem
                elif prior.exists() and not halfway:
                    name = f'{p.stem}-bad-{uuid.uuid4().hex[:8]}'
                atomic(self.root / 'failed' / f'{name}.json', {
                    'id': name, 'original_id': p.stem, 'quarantine_hash': digest, 'finished_at': ((weekly_scorecard.read(self.root / 'failed' / f'{name}.json') or {}).get('finished_at') or time.time()), 'title': str(old.get('title') or p.stem).encode('utf-8', 'replace').decode(), 'args': {}, 'quarantined': True,
                    'error': f'壞單，已隔離：{problem}',
                    'charges': [{'day': c['day'], 'cu': c['cu']} for c in charges if isinstance(c, dict) and finite(c.get('cu')) and isinstance(c.get('day'), str) and re.fullmatch(r'\d{4}-\d\d-\d\d', c['day'])]})
                (self.root / 'quarantine').mkdir(exist_ok=True)
                os.replace(p, self.root / 'quarantine' / f'{name}.json')
                moved.append(name)
        return moved

    def move(self, path, state, item, expected=None, allowed=None):
        with self.add_lock():
            if allowed is not None and not allowed():
                return False
            if expected is not None:
                try:
                    if json.dumps(json.loads(path.read_text()), sort_keys=True) != expected:
                        return False
                except (OSError, ValueError):
                    return False
            atomic(path, {**item, **({'finished_at': item.get('finished_at') or time.time()} if state in ('done', 'failed') else {}), 'move_to': state})     # 寫完未搬就死機：recover 照搬，唔再計一次數
            os.replace(path, self.root / state / path.name)
            return True

    def add(self, args, title, priority, est_cu, max_attempts, ident=None, expected_members=None, *, _add_locked=False, _prepared=None):
        if _prepared is not None:
            args, est_cu, before = _prepared
        else:
            args = with_defaults(args)
        if _prepared is None:
            pin_head = ''
            if args['repo_bundle'] and not args['repo_commit']:
                pin_head = colab_job.git(Path.cwd(), 'rev-parse', 'HEAD').decode().strip()
            before = hashes(args)
            if expected_members is not None and [x for x in before if 'input_dir' in x] != expected_members:
                raise ValueError('corpus changed since replay validation')
            args, est_cu = validate_job(args, title, priority, est_cu, max_attempts, clock=self.clock)
            check_admission(args, self.clock)
            if before != hashes(args):
                raise ValueError('input changed during validation')
            if args['repo_bundle'] and not args['repo_commit']:
                repo = Path(colab_job.git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
                if colab_job.git(repo, 'rev-parse', 'HEAD').decode().strip() != pin_head:
                    raise ValueError('HEAD changed during validation')
                args['repo_commit'] = pin_head
                # Check paths again after resolving HEAD, so a concurrent checkout fails closed.
                validate_job(args, title, priority, est_cu, max_attempts, clock=self.clock, scan_directories=False)
            if args['repo_bundle']:
                repo = Path(colab_job.git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
                with tempfile.TemporaryDirectory(prefix='wc-bundle-preflight-') as tmp:
                    archive = Path(tmp) / 'repo.tar.gz'
                    colab_job.build_bundle(repo, args['repo_bundle'], archive, False, args['repo_commit'],
                                           hkjc_static_metadata=args['hkjc_static_metadata'])
                    forbidden = frozenset(date.fromisoformat(x) for item in args['holdout_dates'] for x in item.split(','))
                    colab_job.check_tar(archive, colab_job.BUNDLE_MAX, date.fromisoformat(args['holdout_after']),
                                        hkjc_static_metadata=args['hkjc_static_metadata'],
                                        scan_all_values=args['hkjc_static_metadata'], forbidden_dates=forbidden,
                                        strict_formats=True)
        ident = ident or uuid.uuid4().hex
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident):
            raise ValueError('invalid id')
        members = [x for x in before if 'input_dir' in x]
        raw = json.dumps(members, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        digest = hashlib.sha256(raw).hexdigest()
        manifest = self.root / 'manifests' / (digest + '.json')
        if manifest.exists():
            if hashlib.sha256(manifest.read_bytes()).hexdigest() != digest:
                raise ValueError('existing directory manifest hash mismatch')
        else:
            tmp = manifest.with_name('.' + uuid.uuid4().hex)
            try:
                with tmp.open('xb') as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, manifest)
            finally:
                tmp.unlink(missing_ok=True)
        item = dict(id=ident, args=args, title=title, priority=priority, est_cu=est_cu,
                    max_attempts=max_attempts, attempts=0, capacity_retries=0,
                    hashes=[x for x in before if 'input_dir' not in x],
                    dir_manifest=dict(sha256=digest, count=len(members), bytes=sum(x['bytes'] for x in members)), charges=[],
                    attempt_outputs=[remote + ':' + str(self.root / 'results' / ident / 'attempt-1' / Path(remote).name)
                                     for remote in args['output']])
        with nullcontext() if _add_locked else self.add_lock():
            if any((self.root / state / (ident + '.json')).exists() for state in STATES):
                raise ValueError('duplicate id')
            atomic(self.root / 'pending' / (ident + '.json'), item)
        return ident

    def expected_hashes(self, item):
        if 'dir_manifest' not in item:
            return item['hashes']
        meta = item['dir_manifest']
        digest = meta['sha256']
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('invalid directory manifest sha256')
        raw = (self.root / 'manifests' / (digest + '.json')).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('directory manifest sha256 mismatch')
        members = json.loads(raw)
        if not isinstance(members, list) or len(members) != meta['count'] or sum(x['bytes'] for x in members) != meta['bytes']:
            raise ValueError('directory manifest metadata mismatch')
        return item['hashes'] + members

    def usage(self):
        # Require an explicit active count; the shared helper defaults missing counts to zero.
        try:
            p = self.runner(['colab', 'usage'], capture_output=True, text=True, timeout=15)
            out = (p.stdout or '') + '\n' + (p.stderr or '')
            bal = re.search(r'Current balance:\s*([\d.]+)\s*compute units', out, re.I)
            active = re.search(r'Active assignments:\s*(\d+)', out, re.I)
            if p.returncode or not bal or not active:
                return None
            return {'balance': float(bal.group(1)), 'active': int(active.group(1))}
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def sessions(self):
        try:
            p = self.runner(['colab', 'sessions'], capture_output=True, text=True, timeout=30)
            if p.returncode:
                return None
            lines = (p.stdout or '').strip().splitlines()
            names = []
            for line in lines:
                m = re.match(r'^\[([^]]+)\]\s+.+\s\|\sHardware:', line)
                if m:
                    names.append(m.group(1))
                elif line.strip() and line.strip() != '[colab] No active sessions found on server.':
                    return None
            return names
        except (OSError, subprocess.SubprocessError):
            return None

    def verify(self, name, other_running, owned=False):
        names = self.sessions()
        usage = self.usage()
        if names is None or usage is None:
            return 'unverified'
        if name in names:
            if not owned:
                return 'unverified'
            try:
                self.runner(['colab', 'stop', '-s', name], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass
            names = self.sessions()
            usage = self.usage()
            if names is None or usage is None:
                return 'unverified'
            if name in names:
                return 'leaked'
        if usage['active'] > len(names):
            return 'unverified'
        return 'stopped'

    def block(self, reason, name, owned=False):
        path = self.root / 'blocked.json'
        existing = json.loads(path.read_text()).get('incidents', []) if path.exists() else []
        existing = [x for x in existing if x['session_name'] != name]
        existing.append({'reason': reason, 'session_name': name, 'owned': owned, 'time': time.time()})
        atomic(path, {'incidents': existing})

    def total(self, day=None, snapshot=None):
        day = day or today()
        total = 0.
        for state in STATES:
            for item in (snapshot[state] if snapshot is not None else [j for _, j in self.items(state)]):
                total += sum(c['cu'] for c in item.get('charges', []) if c['day'] == day)
                if state == 'running' and 'exit_code' not in item and item.get('move_to', 'running') == 'running' and day in {x['day'] for x in split_charge(item['started'], item['started'] + item['args']['timeout'] + 600, item['est_cu'], item['args']['gpu'])}:
                    total += item['est_cu']
        return total

    def execute(self, item):
        args = SimpleNamespace(**{**item['args'], 'output': item['attempt_outputs']}, session_name=item['session_name'], queue_strict=True,
                               result_dir=self.root / 'results' / item['id'] / f"attempt-{item['attempt_serial']}")
        def persist_ownership(name, ts):
            if name != item['session_name']:
                raise ValueError('ownership session mismatch')
            item['ownership'] = {'session_name': name, 'time': ts}
            atomic(self.root / 'running' / (item['id'] + '.json'), item)
        args.clock = self.clock
        args.ownership_callback = persist_ownership
        if not item['args'].get('job_category'):
            def persist_result(record):
                item.update(outcome=record['outcome'], outputs=record['outputs'], error=record['error'])
                atomic(self.root / 'running' / (item['id'] + '.json'), item)
            args.result_callback = persist_result
        start = time.monotonic()
        try:
            args.expected_hashes = self.expected_hashes(item)
            code = self.job_runner(args)
            error = getattr(args, 'result_record', {}).get('error') or ''
        except Exception as exc:
            code, error = 1, colab_job.redact(f'{type(exc).__name__}: {exc}')
        return code, error, time.monotonic() - start, args.gpu, getattr(args, 'result_record', {})

    def run_once(self, limit=2, only=None, deadline=None, *, detached=False):
        if not 1 <= limit <= 2:
            raise ValueError('limit must be 1 or 2')
        self.usage_unavailable = False
        self.renew = False
        futures = {}
        attempted = set()
        waiting_gpu = set()
        version = code_version()
        if isinstance(version, int):  # 讀唔到版本：同舊版一樣今轉唔接單，唔報錯亦唔觸發換版重啟
            print('隊列程式版本讀唔到，今轉唔接新單', flush=True)
            return 0
        stop_taking = min(time.monotonic() + TICK_SECONDS, deadline if deadline is not None else float('inf'))
        result = 0
        checked = {}
        with ThreadPoolExecutor(max_workers=limit) as pool:
            while True:
                # 跑緊期間 code 更新咗：唔好用舊規則驗新單，做完手上嘅就收手，下一轉用新版
                with self.lock(wait=True):
                    if (self.root / 'blocked.json').exists():
                        result = 3
                    while len(futures) < limit and not (self.root / 'blocked.json').exists() and code_version() == version and time.monotonic() < stop_taking:
                        running = [j for _, j in self.items('running')]
                        if any(process_start(j['pid']) != j['process_start'] for j in running):
                            result = 3
                            break  # recover verifies shutdown before admitting further work
                        moved = self.quarantine()
                        # 指定淨跑一張（正式單）：隔籬張單壞咗照記錄，但唔可以令呢張當失敗
                        if any(only is None or (weekly_scorecard.read(self.root / 'failed' / f'{n}.json') or {}).get('original_id') == only for n in moved):
                            result = 1
                        # 先計機位（包括其他程序嘅 detached worker）：本地認領已滿就唔使逐張驗 pending
                        with self.account_capacity() as account:
                            if sum(1 for j in account if not j.get('incident')) >= MACHINE_CAP:
                                break
                        day = (self.clock or (lambda: datetime.now(ZoneInfo('Australia/Sydney'))))().date()
                        pending = sorted(self.items('pending'), key=lambda x: (
                            x[1]['args'].get('job_category') not in PRERACE_CATEGORIES, weekly_scorecard.queue_order(x[1], day)))
                        pending = [(p, j) for p, j in pending if j['id'] not in attempted and only in (None, j['id']) and j.get('next_try_at', 0) <= time.time()]
                        if not pending:
                            break
                        path, job = pending[0]
                        attempted.add(job['id'])
                        now = (self.clock or (lambda: datetime.now(ZoneInfo('Australia/Sydney'))))()
                        # Google 實際上只畀我哋同時開一部 T4（2026-12-24 四次拒開）：研究單唔准喺正式時段佔住，亦唔好自己撞自己
                        if uses_gpu(job) and job['args'].get('job_category') not in PRERACE_CATEGORIES and (
                                any(uses_gpu(j) for j in running) or gpu_reserved(now, job)):
                            waiting_gpu.add(job['id'])
                            continue
                        if (job['args'].get('job_category') == colab_job.AU_TABICL_CATEGORY
                                and (self.root.parent / 'verdict.json').exists()):
                            job['status'] = 'cancelled'
                            job['cancelled'] = True
                            job['error'] = 'cancelled: verdict_frozen'
                            self.move(path, 'failed', job)
                            continue
                        if job['args'].get('repo_bundle') and not job['args'].get('repo_commit'):
                            job['error'] = '舊單冇固定 code 版本，請重新入隊'
                            self.move(path, 'failed', job)
                            result = 1
                            continue
                        signature = input_signature(job['args'])
                        seen = checked.get(job['id'])
                        fresh = not (signature and seen and seen[:2] == (signature, json.dumps(job, sort_keys=True)))
                        before = json.dumps(job, sort_keys=True)
                        try:
                            if fresh and any(not Path(p).exists() for p in [job['args'].get('script', ''), *job['args'].get('input', [])]):
                                import research_supply
                                research_supply.restore_for_job(self.root, job['id'])
                            job['args'], job['est_cu'] = seen[2:] if not fresh else validate_job(job['args'], job['title'], job['priority'], job['est_cu'], job['max_attempts'], clock=self.clock, scan_directories=False)
                        except Exception as exc:
                            if code_version() != version:      # 可能只係舊規則唔識新單，留返下一轉
                                break
                            job['error'] = f'invalid job: {type(exc).__name__}: {exc}'
                            if self.move(path, 'failed', job, expected=before):
                                result = 1
                            continue
                        try:
                            valid = not fresh or hashes(job['args']) == self.expected_hashes(job)
                            reason = 'input sha256 changed or unavailable'
                        except Exception as exc:
                            valid = False
                            reason = f'input or directory manifest unavailable: {exc}'
                        if not valid:
                            job['error'] = reason
                            if self.move(path, 'failed', job, expected=before):
                                result = 1
                            continue
                        checked[job['id']] = (signature, before, job['args'], job['est_cu'])
                        with self.account_capacity() as account:
                            if (job['args'].get('job_category') not in PRERACE_CATEGORIES
                                    and uses_gpu(job) and any(uses_gpu(j) for j in account)):
                                waiting_gpu.add(job['id'])
                                continue
                            names = self.sessions() if account else []
                            formal = job['args'].get('job_category') in PRERACE_CATEGORIES
                            if names is None and not formal:
                                attempted.discard(job['id'])       # 有工跑緊先會問；讀唔到就等一陣再試
                                break
                            usage = self.usage()
                            if usage is None and not futures:
                                for _ in range(2):
                                    if time.monotonic() + 1 >= stop_taking:
                                        break
                                    time.sleep(1)
                                    if time.monotonic() >= stop_taking:
                                        break
                                    usage = self.usage()
                                    if usage is not None:
                                        break
                                if usage is None:
                                    self.usage_unavailable = True
                                    result = 1
                            now = (self.clock or (lambda: datetime.now(ZoneInfo('Australia/Sydney'))))()
                            if uses_gpu(job) and job['args'].get('job_category') not in PRERACE_CATEGORIES and gpu_reserved(now, job):
                                waiting_gpu.add(job['id'])
                                continue
                            claimed = [j for j in account if not j.get('incident')]
                            if names is None:              # 正式單：列表讀唔到唔阻開工；未見開機證據嘅認領一律當佔位
                                occupied = (usage['active'] if usage else 0) + sum(1 for j in claimed if not j.get('ownership'))
                            else:                          # 已認領未喺雲端出現嘅先另計；事故部機仲喺度就已經喺列表
                                occupied = (max(usage['active'] if usage else 0, len(names))
                                            + sum(1 for j in claimed if j['session_name'] not in names))
                            cap = MACHINE_CAP
                            if job['args'].get('job_category') not in PRERACE_CATEGORIES:
                                cap -= touches_reserved(now, job['args']['timeout'])
                            why = ('讀唔到 Colab 用量' if not usage else f"餘額 {usage['balance']:.0f} 點，少過 {MIN_BALANCE}" if usage['balance'] < MIN_BALANCE
                                   else f'冇機位（用緊 {occupied}，上限 {cap}）' if occupied >= cap else None)
                            if why:
                                print(f"⏳ {job['id']} 未開：{why}", flush=True)
                                low = usage and usage['balance'] < MIN_BALANCE
                                if usage and not low and occupied < MACHINE_CAP:
                                    # 只係呢張掂到保留時段先得一部：後面短啲嘅單仲開得；有機位釋放咗同一轉再試呢張
                                    waiting_gpu.add(job['id'])
                                    continue
                                if not low:
                                    attempted.discard(job['id'])   # 只係暫時：等手上嗰部完再試，唔好成批留到下一轉
                                break                              # 機位滿／讀唔到用量／點數唔夠：逐張驗都一樣，停內圈
                            if code_version() != version or time.monotonic() >= stop_taking:
                                break
                            start = process_start(os.getpid())
                            if not start:
                                result = 1
                                break
                            try:                                   # 掃檔要幾分鐘：期間取消咗或者改咗就唔好照舊開
                                if json.loads(path.read_text()) != json.loads(before):
                                    attempted.discard(job['id'])
                                    continue
                            except FileNotFoundError:              # 期間取消咗
                                continue
                            except (OSError, ValueError):          # 讀唔到唔等於取消：今轉報失敗，下轉再試
                                result = 1
                                continue
                            # 上次寫完 pending 未搬去 running 就死機：嗰次未開工但已扣咗一次，唔再扣。
                            counted = job.get('move_to') == 'running'
                            for key in ('exit_code', 'error', 'shutdown', 'next_try_at', 'ownership', 'move_to', 'disconnected', 'outcome'):
                                job.pop(key, None)
                            job.update(pid=os.getpid(), process_start=start, started=time.time(), reserved_day=today(),
                                       session_name='wcq-' + job['id'] + '-' + uuid.uuid4().hex[:8],
                                       session_reserved=True, attempts=job['attempts'] + (not counted))
                            serial = job.get('attempt_serial', 0) + 1
                            job['attempt_serial'] = serial
                            dest = self.root / 'results' / job['id'] / f'attempt-{serial}'
                            job['session_reserved'] = False
                            job['attempt_outputs'] = [remote + ':' + str(dest / Path(remote).name) for remote in job['args']['output']]
                            if time.monotonic() >= stop_taking:
                                break
                            def allowed():
                                current = (self.clock or (lambda: datetime.now(ZoneInfo('Australia/Sydney'))))()
                                research = job['args'].get('job_category') not in PRERACE_CATEGORIES
                                return (code_version() == version and time.monotonic() < stop_taking
                                        and (not research or (not (uses_gpu(job) and gpu_reserved(current, job))
                                             and occupied < MACHINE_CAP - touches_reserved(current, job['args']['timeout']))))
                            if not self.move(path, 'running', job, expected=before, allowed=allowed):
                                waiting_gpu.add(job['id'])         # 可能只係啱啱撞到時段／機位：釋放咗同一轉再試
                                continue
                            try:
                                if dest.resolve() != dest:
                                    raise ValueError('result directory contains a symlink')
                                dest.mkdir(parents=True, exist_ok=False)
                            except (OSError, ValueError) as exc:
                                job['error'] = f'attempt directory: {exc}'
                                self.move(self.root / 'running' / (job['id'] + '.json'), 'failed' if job['attempts'] >= job['max_attempts'] else 'pending', job)
                                result = 1
                                continue
                            if detached:
                                try:
                                    child = self.start_worker(job)
                                except Exception:
                                    # A child still waiting for the handoff reads EOF. Recovery checks its PID.
                                    if job['pid'] == os.getpid():
                                        job['process_start'] = 'ended'
                                        atomic(self.root / 'running' / path.name, job)
                                    raise
                                futures[child] = job
                                continue
                            job['session_reserved'] = True
                            atomic(self.root / 'running' / (job['id'] + '.json'), job)
                            futures[pool.submit(self.execute, job)] = job
                if not futures:
                    self.renew = detached and (time.monotonic() >= stop_taking or code_version() != version)
                    break
                if detached:
                    # Workers own execution, result collection and verified shutdown. A new
                    # dispatcher can take the other slot while these processes drain.
                    end = time.monotonic() + 60
                    while not (completed := [child for child in futures if child.poll() is not None]):
                        if time.monotonic() >= stop_taking or code_version() != version:
                            self.renew = True
                            return result
                        if time.monotonic() >= end:
                            break
                        time.sleep(1)
                else:
                    completed, _ = wait(futures, timeout=60, return_when=FIRST_COMPLETED)
                attempted -= waiting_gpu           # 機位或者時段可能啱啱吉返，下一圈再睇
                waiting_gpu.clear()
                for future in completed:
                    job = futures.pop(future)
                    if detached:
                        result = max(result, future.returncode if future.returncode in (0, 1, 3) else 1)
                    else:
                        with self.lock(wait=True):
                            result = max(result, self.finish_attempt(job, future.result()))
                if completed and self.after_job:
                    try:
                        self.after_job()
                    except Exception as exc:  # noqa: BLE001 - 判結果壞咗唔可以停隊列
                        print(f'after_job failed: {type(exc).__name__}: {exc}')
        return result

    def finish_attempt(self, job, execution):
        """Caller holds the admission lock through stop verification and the terminal move."""
        result = 0
        code, error, seconds, gpu, record = execution
        job['charges'].extend(split_charge(job['started'], job['started'] + seconds, seconds / 3600 * RATES[gpu], gpu))
        job.update(error=error, exit_code=code, outputs=record.get('outputs', []))
        if disconnected(record):
            job['disconnected'] = True      # 核實停機期間死機，帳簿又寫唔到，recover 都知係斷線
        capacity = capacity_failure(record, error or '')
        if not job['args'].get('job_category'):
            job['outcome'] = record.get('outcome')     # 研究單：分類先落盤，核實停機期間死機 recover 都用得
            if capacity:
                refund_capacity(job)
                job['outcome'] = 'capacity'
        path = self.root / 'running' / (job['id'] + '.json')
        atomic(path, job)  # Save charge before checking shutdown.
        status = ('unverified' if record.get('unverified') else
                  self.verify(job['session_name'], len(self.items('running')) - 1, owned=record.get('owned', False)))
        job['shutdown'] = status
        if status != 'stopped':
            self.block(status, job['session_name'], record.get('owned', False))
            result = 3
        if capacity and job['args'].get('job_category'):
            refund_capacity(job, CAPACITY_POLL if job['args'].get('job_category') in PRERACE_CATEGORIES else 7200)
        if not job['args'].get('job_category'):
            # 研究單：只信 colab_job 分好嘅三類，唔睇錯誤文字；冇分類（例如未開工已拋錯）就照退出碼
            outcome = record.get('outcome')
            ok = (outcome == 'ok' if outcome else record.get('execution_ok', code == 0)) and self.outputs_ok(job, record)
            job.pop('disconnected', None)
            if status != 'stopped':
                # 停機未核實：留喺 running，recover 核實部機停咗先用已存結果判
                job.update(process_start='ended', outcome='capacity' if capacity else outcome)
                atomic(path, job)
                return result
            target, forgiven = research_target(job, ok, outcome == 'infra' and not capacity, capacity)
            self.move(path, target, job)
            if code and target != 'done' and not forgiven and not (capacity and target == 'pending') and result != 3:
                result = 1
            return result
        outputs_ok = self.outputs_ok(job, record)
        execution_ok = record.get('execution_ok', code == 0) and outputs_ok
        lost = not execution_ok and disconnected(record)
        if lost and status == 'stopped':
            lost = forgive_disconnect(job)
        if status == 'stopped':
            job.pop('disconnected', None)
        if execution_ok and status == 'stopped':
            target = 'done'
        elif status != 'stopped':
            target = 'failed'
        elif (capacity and job['capacity_retries'] < 20) or (not capacity and job['attempts'] < job['max_attempts']):
            target = 'pending'
        else:
            target = 'failed'
        if lost and status != 'stopped':
            # 停機未核實就留喺 running：recover 確認部機停咗先排返隊。放入 failed 會俾下游當真失敗。
            job.update(process_start='ended', disconnected=True)     # 工作已完，下一轉 recover 先會處理；唔靠帳簿一定寫到
            atomic(path, job)
            return result
        self.move(path, target, job)
        if code and not execution_ok and not lost and (not capacity or job['capacity_retries'] >= 20) and result != 3:
            result = 1
        return result

    def start_worker(self, job):
        """The child cannot open a session until its PID and attempt are durable."""
        # 記錄唔放 results/：嗰度有檔 colab_followup.register 會當結果已出、拒收判官
        folder = self.root / 'workers'
        folder.mkdir(exist_ok=True)
        with (folder / f"{job['id']}-attempt-{job['attempt_serial']}.log").open('xb') as log:
            child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'work',
                                      str(self.root), job['id'], job['session_name']],
                                     stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        with child.stdin:
            start = process_start(child.pid)
            if not start:
                raise RuntimeError('worker exited before handoff')
            # worker 收到 go 先標 session_reserved：未接手就死＝未開過機，recover 唔扣預算
            ownership = dict(pid=child.pid, process_start=start, session_reserved=False)
            atomic(self.root / 'running' / (job['id'] + '.json'), {**job, **ownership})
            job.update(ownership)
            child.stdin.write(b'go\n')
        return child

    def work(self, ident, session):
        if sys.stdin.buffer.readline() != b'go\n' or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident):
            return 1
        job = json.loads((self.root / 'running' / (ident + '.json')).read_text())
        if (job['id'], job['session_name'], job['pid'], job['process_start']) != (
                ident, session, os.getpid(), process_start(os.getpid())):
            return 1
        job['session_reserved'] = True
        atomic(self.root / 'running' / (ident + '.json'), job)
        execution = self.execute(job)
        with self.lock(wait=True):
            return self.finish_attempt(job, execution)

    def outputs_ok(self, job, record):
        try:
            expected = [x.partition(':')[2] for x in job.get('attempt_outputs', job['args']['output'])]
            outputs = record.get('outputs', [])
            result_root = self.root / 'results' / job['id']
            for p in expected:
                path = Path(p)
                if not path.is_absolute() or path.resolve() != path or path.parent.parent != result_root or not re.fullmatch(r'attempt-[1-9][0-9]*', path.parent.name):
                    return False
            return (len(outputs) == len(expected) and all(
                colab_job.normalize_output_path(o['path']) == colab_job.normalize_output_path(p)
                and colab_job.inspect_result(p, path.parent)['sha256'] == o['sha256']
                for o, p in zip(outputs, expected)))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def recover(self, unblock=False, *, wait=False):
        with self.lock(wait=wait):
            blocked = self.root / 'blocked.json'
            manually_cleared = set()
            if unblock and blocked.exists():
                b = json.loads(blocked.read_text())
                reserved_sessions, live_sessions = set(), set()
                for state in ('running', 'failed'):
                    for _, j in self.items(state):
                        if state == 'running' and j.get('pid') and process_start(j['pid']) == j.get('process_start'):
                            live_sessions.add(j.get('session_name'))
                            continue
                        if not (j.get('session_reserved') and j.get('session_name')):
                            continue
                        if state == 'failed' and j.get('shutdown') == 'stopped':
                            continue
                        reserved_sessions.add(j['session_name'])
                for incident in b['incidents']:
                    if incident['session_name'] in live_sessions:
                        return 3  # contradictory incident: the live owner must finish its own session
                    inc_owned = bool(incident.get('owned', False)) or incident['session_name'] in reserved_sessions
                    status = self.verify(incident['session_name'], len(self.items('running')), owned=inc_owned)
                    if status != 'stopped':
                        self.block(status, incident['session_name'], inc_owned)
                        return 3
                    manually_cleared.add(incident['session_name'])
                blocked.unlink()
            for path, job in self.items('running'):
                if job.get('move_to', 'running') != 'running':
                    self.move(path, job['move_to'], job)
                    continue
                if process_start(job['pid']) == job['process_start']:
                    continue
                if job.get('session_reserved') is False and not job.get('ownership'):
                    job['error'] = 'worker died before session reservation'
                    self.move(path, 'failed' if job['attempts'] >= job['max_attempts'] else 'pending', job)
                    continue
                record = None
                ledger = codex_delegate.control_root() / 'colab_jobs.jsonl'
                if ledger.exists():
                    with ledger.open() as stream:
                        for line in stream:
                            try:
                                candidate = json.loads(line)
                                if candidate.get('session_name') == job['session_name']:
                                    record = candidate
                            except (ValueError, AttributeError):
                                continue
                evidence = job.get('ownership', {})
                reserved = bool(job.get('session_reserved') and job.get('session_name'))
                owned = bool((record and record.get('owned')) or
                             (evidence.get('session_name') == job['session_name'] and isinstance(evidence.get('time'), (int, float))) or
                             reserved)
                status = ('unverified' if not owned and job['session_name'] not in manually_cleared else
                          self.verify(job['session_name'], len(self.items('running')) - 1, owned=owned))
                if status != 'stopped':
                    self.block(status, job['session_name'], owned)
                # If no result was saved, conservatively retain its full reservation.
                if 'exit_code' not in job:
                    job['charges'].extend(split_charge(job['started'], max(time.time(), job['started'] + 1), job['est_cu'], job['args']['gpu']))
                outputs_ok = bool(record and (record.get('execution_ok') is True or record.get('ok') is True)
                                  and self.outputs_ok(job, record))
                if status != 'stopped':
                    return 3
                if not job['args'].get('job_category'):
                    # 研究單：用 run_once 已存（冇就帳簿）嘅分類判；兩邊都冇而又未存退出碼＝做緊就死＝基建錯；
                    # 有退出碼但冇分類＝未開工已拋錯（守門），同 run_once 一樣照計次數
                    src = record if job.get('outcome') != 'capacity' and record and record.get('outcome') else job
                    outcome = src.get('outcome')
                    if src is record:
                        job.update(outcome=outcome, error=record.get('error'))
                        if capacity_failure(record):
                            # 結果寫咗但主程序未來得及退次數就中斷：補退一次（job.outcome 已係 capacity 就唔會行到呢度）
                            refund_capacity(job)
                            outcome = job['outcome'] = 'capacity'
                    ok = (outcome == 'ok' and self.outputs_ok(job, src)) if outcome else outputs_ok
                    legacy_disconnect = job.pop('disconnected', False) if outcome is None else False
                    legacy_exec_error = bool(record and record.get('error_stage') == 'exec'
                                             and record.get('execution_ok') is False
                                             and not disconnected(record))
                    job.pop('disconnected', None)
                    if ok:
                        job['outputs'] = src.get('outputs', [])
                    else:
                        job['error'] = job.get('error') or 'worker died; reservation retained'
                    job['shutdown'] = status
                    self.move(path, research_target(job, ok, outcome == 'infra' or (outcome is None and (legacy_disconnect or ('exit_code' not in job and not legacy_exec_error))), outcome == 'capacity')[0], job)
                    continue
                if outputs_ok:
                    job['outputs'] = record.get('outputs', [])
                    target = 'done'
                else:
                    job['error'] = job.get('error') or 'worker died; reservation retained'
                    if job.pop('disconnected', False) or (record and disconnected(record)):
                        forgive_disconnect(job)
                    target = 'failed' if job['attempts'] >= job['max_attempts'] else 'pending'
                job['shutdown'] = status
                self.move(path, target, job)
            return 3 if blocked.exists() else 0


def notify(text):
    # 停用旗開咗，racing_telegram 一樣唔會發（回 disabled＝False）；喺度先截，測試開嘅子程序連 sender 都唔掂
    if os.environ.get('WC_TELEGRAM_DISABLE', '').strip().lower() in {'1', 'true', 'yes'}:
        return False
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'shared_racing' / 'scripts'))
        import racing_telegram
        result = racing_telegram.send_message(text, audience='primary')
        return bool(result.get('ok')) and result.get('status') == 'sent'      # 停用通知都會回 ok=True
    except Exception as exc:  # noqa: BLE001 - 通知失敗唔可以整停隊列
        print(f'notify failed: {type(exc).__name__}: {exc}')
        return False


HEARTBEAT = 600
TICK_LOCK_GRACE = 15         # 秒：撞到 worker 收尾短暫揸鎖就等一陣，唔好即刻休眠成 30 分鐘


def followup_if_orphaned(root, parent, send=notify):
    """派單程序已經換版離開：冇人會即刻判呢張，worker 自己判（colab_followup 有自己嘅鎖）。
    派單程序仲喺度就留畀佢 after_job，免得 worker 判緊時仲霸住佢嘅機位計數。"""
    if parent > 1 and os.getppid() == parent:      # 開工時已經係孤兒（parent 係 init／launchd）都要自己判
        return False
    try:
        import colab_followup
        if Path(root).resolve() != colab_followup.queue_root():
            return False                   # 私人正式隊列冇判官
        colab_followup.run(Path(root).resolve(), send)
        return True
    except Exception as exc:  # noqa: BLE001 - 判結果壞咗唔影響隊列
        print(f'followup failed: {type(exc).__name__}: {exc}', flush=True)
        return False


def tick(q, send=notify, *, detached=None):
    # In-process runners are injectable (e.g. offline replay) and cannot be
    # serialized into a worker. The standard dispatcher always hands jobs off.
    if detached is None:
        detached = q.runner is subprocess.run and q.job_runner is colab_job.run_job
    try:
        with q.lock(name='.tick.lock'):
            return _tick(q, send, detached)
    except BlockingIOError:
        return 0  # another tick owns latest.json and notification delivery


def _tick(q, send, detached):
    """排程入口：有工就自動跑，冇工即走。

    latest.json 嘅 state 用健康檢查識嘅字：ok／running／dormant（等緊）／blocked／failed。
    `reported` = 已經成功通知過嘅完成／失敗單，所以斷線或者中途死咗，下一轉會補發。
    """
    latest = q.root / 'latest.json'
    try:
        old = json.loads(latest.read_text())
    except (OSError, ValueError):
        old = {}
    old = old if isinstance(old, dict) else {}
    warned = old.get('warned')
    doc = {'started': time.time(), 'day': today(), 'state': 'running', 'warned': warned if isinstance(warned, dict) else {}}
    if isinstance(old.get('reported'), list):
        doc['reported'] = old['reported']

    def finish(state, rc, problem=None):
        if problem:
            code, text = problem
            if doc['warned'].get(code) != today() and send('⚠️ Colab 自動隊列\n' + text):
                doc['warned'][code] = today()
            doc['problem'] = text
        doc.update(state=state, rc=rc, finished=time.time())
        atomic(latest, doc)
        return rc

    broken = []

    def snapshot(wait=False):
        with q.lock(wait=wait):
            broken.extend(q.quarantine())
            return {**{s: {j['id']: j for _, j in q.items(s)} for s in STATES}, 'cu': q.total()}

    stop = threading.Event()

    def beat():                                    # 長工都要有心跳，唔好等健康檢查當過期
        while not stop.wait(HEARTBEAT):
            atomic(latest, {**doc, 'heartbeat': time.time()})

    try:
        # worker 收尾（核實停機＋搬檔）只會揸鎖一陣：等幾秒再試；手動 run 長時間揸住就照舊讓路（dormant）
        grace = time.monotonic() + TICK_LOCK_GRACE
        while True:
            try:
                before = snapshot()
                break
            except BlockingIOError:
                if time.monotonic() >= grace:
                    raise
                time.sleep(.5)
        doc.setdefault('reported', [i for i in (*before['done'], *before['failed']) if i not in broken])     # 第一次：舊單唔補發
        rc, after = 0, before
        if before['pending'] or before['running'] or (q.root / 'blocked.json').exists():
            atomic(latest, doc)
            thread = threading.Thread(target=beat, daemon=True)
            thread.start()
            try:                                   # unblock 會先核實機已停；核實唔到就照舊封住
                rc = q.recover(unblock=True, wait=True) or (q.run_once(detached=True) if detached else q.run_once())
            finally:
                stop.set()
                thread.join()
            after = snapshot(wait=True)
        doc['work_started'] = max((j['started'] for state in ('running', 'done') for j in after[state].values()
                                   if type(j.get('started')) in (int, float) and j['started'] >= doc['started']), default=None)
        lines = [f"✅ {j['title']}" for i, j in after['done'].items() if i not in doc['reported']]
        failed = [j for i, j in after['failed'].items() if i not in doc['reported']]
        lines += [f"❌ {j['title']}：{str(j.get('error') or '輸出未齊')[:160]}" for j in failed]
        if lines and send('🖥️ Colab 自動隊列\n' + '\n'.join(lines) + f"\n今日用咗約 {after['cu']:.1f} 點；仲有 {len(after['pending'])} 單排隊。"):
            doc['reported'] = [*after['done'], *after['failed']]
        doc['pending'] = len(after['pending'])
        if (q.root / 'blocked.json').exists():
            return finish('blocked', 3, ('blocked', '隊列停咗：核實唔到上一部 Colab 機已經停。下次會自動再核實；未核實之前唔會開新工。'))
        new_failed = [j for i, j in after['failed'].items() if i not in before['failed']]
        retried = [j for i, j in after['pending'].items()
                   if j.get('attempts', 0) > before['pending'].get(i, {}).get('attempts', 0) and j.get('error')]
        # I248：失敗原因寫入 latest.json（只計今轉新失敗／新重試，唔混舊單）
        reasons = '; '.join(f"{j.get('title') or j.get('id')}: {str(j.get('error') or '輸出未齊')}" for j in new_failed + retried)
        if broken or new_failed:
            doc['error'] = reasons or '壞單已隔離'
            return finish('failed', rc or 1)
        if rc:
            doc['error'] = reasons or f'隊列執行失敗（退出碼 {rc}），未有更詳細原因'
        if after['pending']:
            if getattr(q, 'usage_unavailable', False):
                return finish('failed', 1, ('usage', '有工排隊，但重試後仍讀唔到 Colab 用量，可能要重新登入；下一轉會再試。'))
            usage = q.usage()
            if usage is None:
                return finish('failed', 1, ('usage', '有工排隊，但讀唔到 Colab 額度，可能要重新登入。'))
            if usage['balance'] < MIN_BALANCE:
                return finish('dormant', 0, ('balance', f"有工排隊，但 Colab 只剩 {usage['balance']:.0f} 點（少過 {MIN_BALANCE} 唔開工）。"))
        if after['running'] and not rc:
            doc['running'] = len(after['running'])
            return finish('running', 0)
        return finish('ok' if not rc else 'failed', rc)
    except BlockingIOError:                        # 有人手 run 揸住鎖
        return finish('dormant', 0)
    except Exception as exc:  # noqa: BLE001 - 要寫低同通知，唔可以靜靜死
        return finish('failed', 1, ('exception', f'隊列出錯：{type(exc).__name__}: {str(exc)[:200]}'))


def refresh_reports(q, send=None):
    """人話解讀＋建議下一步，同 Colab 資料庫；壞咗唔影響隊列。"""
    send = send or notify
    try:
        import colab_next_steps
        colab_next_steps.run(q.root, codex_delegate.control_root() / 'learning', send)
    except Exception as exc:  # noqa: BLE001
        print(f'next steps failed: {type(exc).__name__}: {exc}')
    try:
        import colab_db
        colab_db.update(codex_delegate.control_root())
    except Exception as exc:  # noqa: BLE001
        print(f'colab database update failed: {type(exc).__name__}: {exc}')
        try:
            latest = q.root / 'latest.json'
            doc = json.loads(latest.read_text())
            doc['colab_db_error'] = f'{type(exc).__name__}: {exc}'
            atomic(latest, doc)
        except (OSError, ValueError, TypeError) as latest_exc:
            print(f'colab database error reporting failed: {latest_exc}')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    add = sub.add_parser('add')
    add.add_argument('--job-json', required=True, help='JSON file containing colab_job arguments')
    add.add_argument('--title', required=True)
    add.add_argument('--priority', type=int, default=0)
    add.add_argument('--est-cu', type=float, required=True)
    add.add_argument('--max-attempts', type=int, default=2)
    add.add_argument('--id')
    run = sub.add_parser('run-once')
    run.add_argument('--limit', type=int, default=2)
    recover = sub.add_parser('recover')
    recover.add_argument('--unblock', action='store_true')
    work = sub.add_parser('work', help=argparse.SUPPRESS)
    for key in ('root', 'id', 'session'):
        work.add_argument(key)
    sub.add_parser('tick')
    sub.add_parser('list')
    sub.add_parser('stats')
    a = p.parse_args(argv)
    q = Queue(a.root if a.command == 'work' else None)
    try:
        if a.command == 'work':
            parent = os.getppid()
            rc = q.work(a.id, a.session)
            followup_if_orphaned(q.root, parent)
            return rc
        if a.command == 'add':
            print(q.add(json.loads(Path(a.job_json).read_text()), a.title, a.priority, a.est_cu, a.max_attempts, a.id))
        elif a.command == 'tick':
            try:
                import colab_followup
                colab_followup.baseline(q.root)
                q.after_job = lambda: colab_followup.run(q.root, notify)      # 每完一張即刻判，唔等成轉完
            except Exception as exc:  # noqa: BLE001
                print(f'followup baseline failed: {type(exc).__name__}: {exc}')
            try:
                import colab_next_steps
                colab_next_steps.baseline(q.root, codex_delegate.control_root() / 'learning')
            except Exception as exc:  # noqa: BLE001
                print(f'next steps baseline failed: {type(exc).__name__}: {exc}')
            rc = tick(q)
            if not rc and getattr(q, 'renew', False):
                # 長單期間每次交棒都會行呢度：資料庫同下一步要喺交棒前更新，唔可以一路跳過
                refresh_reports(q)
                return 75  # fresh wrapper handles daily dispatch and the usual follow-up
            try:                                       # 跑完自動判結果；判決壞咗唔影響隊列
                import colab_followup
                colab_followup.run(q.root, notify)
            except Exception as exc:  # noqa: BLE001
                print(f'followup failed: {type(exc).__name__}: {exc}')
            refresh_reports(q)
            return rc
        elif a.command == 'run-once':
            return q.run_once(a.limit)
        elif a.command == 'recover':
            return q.recover(a.unblock)
        else:
            with q.add_lock():
                data = {s: [j for _, j in q.items(s)] for s in STATES}
            print(json.dumps(redact_errors(data) if a.command == 'list' else {'day': today(), 'cu': q.total(snapshot=data), 'counts': {k: len(v) for k, v in data.items()}}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f'queue error: {colab_job.redact(str(exc))}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
