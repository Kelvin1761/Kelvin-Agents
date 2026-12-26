#!/usr/bin/env python3
"""每日研究供應（模板 A）：由每日維度輪次揀出未開過嘅合資格線索，自動開確認實驗入 Colab 隊列。

掛喺 run_colab_queue.sh 開工之前（每 30 分鐘一轉），失敗唔阻隊列。每轉：
1. 時間閘最先：悉尼 10:00 前乜都唔讀，只記 before_time。
2. 接返未完成嘅預先登記（任何一步死機，下轉由預先登記檔續），再對帳：預先登記入面有單最終 failed → 標「未能判」並出聲。
3. 逐旺財獨立（一個壞唔影響其他；當日已 opened／no_clue／needs_input 嘅唔再做，failed 下轉再試）：
   讀完成輪次（輸入表同實際程式指紋都要對）→ 全族 Holm → 剔走已開線索 → 有合資格就讀現行底輸入表
   → 寫預先登記（O_EXCL）→ 封存並登記判官 → 逐張 colab_queue.add（前一張 done 先派下一張）
   → 最後先標 opened。

線索身份 = 旺財＋維度＋問題＋輸入資料指紋（該輪輸入表 sha256 排序後再 sha256）；唔用輪名、唔用輸出指紋。
已開帳 = resources/research_supply_opened_seed.json（EXP-20261226-10 嗰 17 條）＋全部預先登記檔。

現行底輸入表唔由呢度砌，每個旺財一份 `<control>/learning/confirm_inputs/<旺財>.json`（見 load_inputs）：
  domain、round（對應維度輪次）、files（{CSV 絕對路徑: sha256}）、alt（第二個底名稱，冇就 ""；澳洲一定要 aumix）、
  cutoff（截止日）、built_commit（由邊個 commit 砌）、columns（全部允許欄名）、scoring（{"paths": [repo 相對路徑…], "sha256": 有效至}）。
  scoring.sha256 用 `research_supply.py scoring-sha <路徑>…` 計；正式評分檔一改就失效。
冇／失效／指紋唔啱 → 該旺財 needs_input：寫入待辦（colab_backlog.json）並出聲一次，其他旺財照做。

狀態：opened／waiting／no_clue／needs_input／failed／before_time。
永遠唔改評分；過確認只寫「要正式引擎重跑再問 Kelvin」。入隊一律經 colab_queue.add（上傳守門照行）。
"""
import argparse
import csv
import fcntl
import gzip
import hashlib
import inspect
import json
import math
import os
import re
import sys
import tempfile
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
SHARED = SCRIPTS.parent / 'skills' / 'shared_wong_choi'
sys.path.insert(0, str(SHARED))
import dimension_daily as daily  # noqa: E402  （會將 SCRIPTS 放返最前，colab_job 用隊列嗰份）
import dimension_confirm as confirm  # noqa: E402
import colab_queue as queue  # noqa: E402
import colab_followup as followup  # noqa: E402

SYD = ZoneInfo('Australia/Sydney')
START_HOUR = 10
SEED = SHARED / 'resources' / 'research_supply_opened_seed.json'
JUDGE_SOURCE = Path(confirm.__file__).resolve()
CLUES_PER_JOB = 2
TIMEOUT = 14000
PRIORITY, MAX_ATTEMPTS = 5, 2
OUTPUT = '/content/confirm.json'
DONE_FOR_TODAY = ('opened', 'no_clue', 'needs_input')
SPEC_KEYS = frozenset(('domain', 'round', 'files', 'alt', 'cutoff', 'built_commit', 'scoring', 'columns'))
HEX64 = re.compile(r'[0-9a-f]{64}')
NOTE = '評分冇改；過確認都只係要正式引擎重跑再問 Kelvin。'


class NeedsInput(Exception):
    """現行底輸入表冇、失效或者指紋唔啱：要人手補，唔係程式壞。"""


class Incomplete(Exception):
    """維度輪次未行完：唔通知，等下一日。"""


def checkpoint(step):
    """測試用嚟模擬喺某一步之後死機；正式運行乜都唔做。"""


# ---------- 細工具 ----------

def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def input_fingerprint(shas):
    """輸入資料指紋：只睇內容（sha256 排序），檔名、資料夾、輪名都唔計。"""
    return sha_bytes(json.dumps(sorted(shas)).encode())


def scoring_sha(paths, repo=REPO):
    """正式評分版本指紋：列明嘅 repo 相對檔案／資料夾全部內容（唔計 __pycache__）。"""
    if not isinstance(paths, list) or not paths or any(type(p) is not str for p in paths):
        raise ValueError('scoring.paths 要係非空字串清單')
    digest = hashlib.sha256()
    for rel in sorted(paths):
        if Path(rel).is_absolute() or '..' in Path(rel).parts or rel in ('', '.'):
            raise ValueError(f'scoring 路徑要係 repo 相對路徑：{rel}')
        root = Path(repo) / rel
        if not root.exists():
            raise FileNotFoundError(rel)
        files = sorted(p for p in (root.rglob('*') if root.is_dir() else [root])
                       if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
        for f in files:
            digest.update(f.relative_to(repo).as_posix().encode() + b'\0' + sha_file(f).encode() + b'\n')
    return digest.hexdigest()


def exclusive_write(path, data, step=None):
    """O_EXCL 建立：寫齊、fsync 先 link 出嚟；已存在就 FileExistsError，半途死機唔會留低半份。"""
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with tmp.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if step:
            checkpoint(step)
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def replace_write(path, data):
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with tmp.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path, notes):
    """讀自己嘅紀錄檔：冇就 None；讀壞就改名保留舊檔、記低要出聲，回 None。之後唔會再讀嗰份壞檔。"""
    path = Path(path)
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(doc, dict):
            raise ValueError('唔係 JSON object')
        return doc
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeDecodeError, OSError) as exc:
        keep = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}")
        try:
            os.replace(path, keep)
            where = f'已改名保留做 {keep.name}'
        except OSError as move_exc:
            where = f'改名保留失敗（{move_exc}）'
        notes.append(f'{path.name} 讀壞咗（{type(exc).__name__}: {str(exc)[:80]}），{where}，今轉用新檔')
        return None


class Alerts:
    """同一個問題只出聲一次：記住每個 key 最後通知咗嘅訊息。"""

    def __init__(self, path, notes):
        self.path = path
        self.doc = read_json(path, notes) or {}

    def say(self, key, message, send):
        if self.doc.get(key) == message:
            return False
        if send('⚠️ ' + message):
            self.doc[key] = message
            queue.atomic(self.path, self.doc)
            return True
        return False

    def clear(self, *keys):
        if any(k in self.doc for k in keys):
            for k in keys:
                self.doc.pop(k, None)
            queue.atomic(self.path, self.doc)


class Ctx:
    def __init__(self, control, q, send, now, rounds=None, repo=REPO):
        self.control = Path(control)
        self.q = q
        self.send = send
        self.now = now
        self.rounds = tuple(daily.ROUNDS if rounds is None else rounds)
        self.repo = Path(repo)
        self.home = self.control / 'learning' / 'research_supply'
        self.batches = self.home / 'batches'
        self.inputs = self.control / 'learning' / 'confirm_inputs'
        self.backlog = self.control / 'learning' / 'colab_backlog.json'
        self.notes = []


# ---------- 讀完成輪次 ----------

def verify_job(cfg, dim, job):
    """完成單嘅輸入表同實際跑嘅程式（JOB_DIMENSION ＋ program(cfg)，即 dimension_daily.enqueue 砌嗰份）都要對。"""
    expected = {str(Path(cfg['table']) / name): sha for name, sha in cfg['files'].items()}
    args = job.get('args') or {}
    if sorted(args.get('input') or []) != sorted(expected):
        raise ValueError(f'{dim} 完成單輸入清單同輪次封印不符')
    got = {item.get('path'): item.get('sha256') for item in job.get('hashes') or []}
    if any(got.get(path) != sha for path, sha in expected.items()):
        raise ValueError(f'{dim} 完成單輸入指紋同輪次封印不符')
    script = sha_bytes((f'JOB_DIMENSION = {dim!r}\n' + daily.program(cfg)).encode())
    if not args.get('script') or got.get(args['script']) != script:
        raise ValueError(f'{dim} 完成單實際跑嘅程式同輪次程式不符')
    if set(got) != {*expected, args['script']}:
        raise ValueError(f'{dim} 完成單有輪次以外嘅檔')


def read_round(control, cfg, q):
    """回 ({(維度, 問題): checks 或 None}, 輸入資料指紋)。未行完 → Incomplete；指紋唔啱 → ValueError。
    跑唔到（failed）嘅維度五條問題照計入 Holm 分母，當 p = 1。"""
    home = daily.folder(control, cfg)
    rows = {dim: daily.read(home / f'{dim}.json') for dim in cfg['order']}
    if any(row is None for row in rows.values()):
        done = sum(row is not None for row in rows.values())
        raise Incomplete(f"輪次 {cfg['round']} 未行完（{done}/{len(rows)}）")
    expected = dict(cfg=json.dumps(cfg, ensure_ascii=False),
                    remote_sha256=sha_bytes(daily.program(cfg).encode()),
                    judge_sha256=sha_bytes((inspect.getsource(daily.judge) + inspect.getsource(daily.valid)
                                            + f'{daily.MIN_ROWS} {daily.NULLS}').encode()))
    if daily.read(home / '_round.json') != expected:
        raise ValueError('輪次封印缺失或同現有設定／程式不符')
    checks = {}
    for dim, row in rows.items():
        if row.get('status') == 'failed':
            checks.update({(dim, key): None for key in daily.LABELS})
            continue
        if row.get('status') not in ('candidate', 'no_signal'):
            raise ValueError(f'{dim} 狀態唔明：{row.get("status")}')
        ident = row.get('job')
        if not isinstance(ident, str) or not re.fullmatch(rf"dim-{re.escape(cfg['round'])}-{re.escape(dim)}(?:\d+)?", ident):
            raise ValueError(f'{dim} 完成單號不屬於此輪次')
        job = daily.read(q.root / 'done' / f'{ident}.json')
        if not job or row.get('job') != ident or len(job.get('outputs') or []) != 1 or not q.outputs_ok(job, job):
            raise ValueError(f'{dim} 原始結果指紋不符')
        verify_job(cfg, dim, job)
        valid = daily.valid(daily.read(job['outputs'][0]['path']), dim)
        stored = row.get('checks') or {}
        for key, value in valid.items():
            mine = stored.get(key) or {}
            if set(mine) - {'passes'} != set(value) or any(mine[k] != v for k, v in value.items()):
                raise ValueError(f'{dim} 結果同封存原始輸出不符')
            checks[(dim, key)] = value
    return checks, input_fingerprint(cfg['files'].values())


def candidates(checks):
    """同一旺財全部問題一齊 Holm；要改善方向、打亂對照合理。None = 跑唔到，p 當 1。"""
    adjusted = confirm.holm({key: 1. if value is None else value['p'] for key, value in checks.items()})
    return [key for key, value in checks.items()
            if value is not None and adjusted[key] < .05 and value['delta'] < 0 and 0 < value['fake_better'] < .05]


# ---------- 已開帳 ----------

def opened_set(ctx, readonly=False):
    seed = json.loads(SEED.read_text(encoding='utf-8'))
    out = {(b['domain'], d, q, input_fingerprint(b['input_sha256'])) for b in seed['batches'] for d, q in b['clues']}
    for path in sorted(ctx.batches.glob('*.prereg.json')):
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
            state_path = ctx.batches / f"{doc['batch']}.state.json"
            if readonly:
                try:
                    state = json.loads(state_path.read_text(encoding='utf-8'))
                    if not isinstance(state, dict):
                        raise ValueError('狀態唔係 object')
                except FileNotFoundError:
                    state = {}
            else:
                state = read_json(state_path, ctx.notes) or {}
            if state.get('closed') == 'superseded_unqueued':
                continue
            out |= {(doc['domain'], d, q, fp) for d, q, fp in doc['clue_ids']}
        except (OSError, ValueError, KeyError, TypeError):
            if readonly:
                raise
            continue          # 讀唔到嘅預先登記：接返嗰步會將該旺財標 failed，唔會照開
    return out


# ---------- 現行底輸入表 ----------

def load_inputs(ctx, domain, cfg):
    path = ctx.inputs / f'{domain}.json'
    try:
        table_bytes = path.read_bytes()
        spec = json.loads(table_bytes)
    except FileNotFoundError:
        raise NeedsInput(f'冇現行底輸入表（{path}）') from None
    except (OSError, ValueError) as exc:
        raise NeedsInput(f'現行底輸入表讀唔到：{type(exc).__name__}: {str(exc)[:80]}') from None
    if not isinstance(spec, dict) or not SPEC_KEYS <= set(spec) or set(spec) - SPEC_KEYS - {'note'}:
        raise NeedsInput('現行底輸入表欄位唔啱（要 ' + '、'.join(sorted(SPEC_KEYS)) + '）')
    if spec['domain'] != domain:
        raise NeedsInput(f"現行底輸入表寫住 {spec['domain']}，唔係 {domain}")
    columns = spec['columns']
    if not isinstance(columns, list) or not columns or any(type(c) is not str or not c for c in columns) or len(columns) != len(set(columns)):
        raise NeedsInput('欄位白名單須為非空且不重複嘅欄名清單')
    if spec['round'] != cfg['round']:
        raise NeedsInput(f"現行底輸入表對應輪次 {spec['round']}，而家完成嘅係 {cfg['round']}，要重砌")
    if type(spec['cutoff']) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', spec['cutoff']) or spec['cutoff'] > cfg['last_day']:
        raise NeedsInput(f"截止日唔啱（要 YYYY-MM-DD 而且唔遲過輪次 {cfg['last_day']}）")
    try:
        date.fromisoformat(spec['cutoff'])
    except ValueError:
        raise NeedsInput('截止日唔係有效日期') from None
    if type(spec['built_commit']) is not str or not re.fullmatch(r'[0-9a-f]{40}', spec['built_commit']):
        raise NeedsInput('built_commit 要係完整 40 位 commit')
    alt = spec['alt']
    if type(alt) is not str or (alt and not re.fullmatch(r'[a-z][a-z0-9_]{0,40}', alt)):
        raise NeedsInput('第二個底名稱唔啱')
    if domain == 'au' and alt != 'aumix':
        raise NeedsInput('澳洲判法有「混合底」一關，第二個底一定要係 aumix')
    if alt not in ({'aumix'} if domain == 'au' else {'', 'z_rate_alt'} if domain == 'nba' else {''}):
        raise NeedsInput('第二個底唔係此旺財已確認嘅欄位')
    files = spec['files']
    if not isinstance(files, dict) or not 0 < len(files) <= 20:
        raise NeedsInput('files 要係 1–20 個 {路徑: sha256}')
    files = {str(Path(p)): sha for p, sha in files.items()}           # 同隊列記 hashes 嘅寫法一樣
    if len(files) != len(spec['files']):
        raise NeedsInput('files 有重複路徑')
    names = [Path(p).name for p in files]
    stems = (domain, 'aumix') if alt == 'aumix' else (domain,)
    pattern = re.compile(rf"(?:{'|'.join(map(re.escape, stems))})\.\d+\.csv(?:\.gz)?")
    if (len(set(names)) != len(names) or not all(pattern.fullmatch(n) for n in names)
            or any(not any(n.startswith(s + '.') for n in names) for s in stems)
            or not all(Path(p).is_absolute() and type(s) is str and HEX64.fullmatch(s) for p, s in files.items())):
        raise NeedsInput(f"輸入檔要係絕對路徑、名做 {'／'.join(s + '.NN.csv' for s in stems)}、唔撞名，sha256 要 64 位")
    scoring = spec['scoring']
    if not isinstance(scoring, dict) or set(scoring) != {'paths', 'sha256'} or type(scoring['sha256']) is not str:
        raise NeedsInput('scoring 要係 {"paths": […], "sha256": …}')
    try:
        current = scoring_sha(scoring['paths'], ctx.repo)
    except (OSError, ValueError) as exc:
        raise NeedsInput(f'正式評分檔讀唔到：{exc}') from None
    if current != scoring['sha256']:
        raise NeedsInput('正式評分版本改咗（輸入表已過有效期），要用新版重砌現行底')
    unit_days = {}
    for p, sha in sorted(files.items()):
        try:
            if sha_file(p) != sha:
                raise ValueError(f'輸入檔指紋唔啱：{Path(p).name}')
            with (gzip.open if p.endswith('.gz') else open)(p, 'rt', encoding='utf-8-sig', newline='') as stream:
                reader = csv.DictReader(stream, strict=True)
                header = reader.fieldnames or []
                if len(header) != len(set(header)) or set(header) != set(columns):
                    raise ValueError('輸入欄位同登記嘅欄位白名單不符')
                unit_column = {'hkjc': 'unit', 'au': 'race_id', 'nba': 'game_id', 'tennis': 'match_id'}[domain]
                if unit_column not in header or 'date' not in header:
                    raise ValueError('欠場次編號或日期')
                for row in reader:
                    unit, day = row[unit_column], row['date']
                    if None in row or any(value is None for value in row.values()):
                        raise ValueError('輸入行欄數同欄頭不符')
                    try:
                        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or date.fromisoformat(day).isoformat() != day:
                            raise ValueError
                    except (TypeError, ValueError):
                        raise ValueError('日期必須係有效 YYYY-MM-DD') from None
                    try:
                        unit = float(unit)
                    except (ValueError, TypeError):
                        pass
                    if unit is None or unit == '' or (isinstance(unit, float) and not math.isfinite(unit)):
                        raise ValueError('場次編號缺失或無效')
                    if unit in unit_days and unit_days[unit] != day:
                        raise ValueError('場次編號跨日重用')
                    unit_days[unit] = day
            if alt and alt != 'aumix' and alt not in header:
                raise ValueError('輸入表欠第二個底欄位')
        except (OSError, UnicodeError, csv.Error, ValueError) as exc:
            raise NeedsInput(f'輸入表讀唔到：{exc}') from None
    try:
        validate_pandas_event_days([Path(p) for p in files], domain, alt)
    except (OSError, ValueError) as exc:
        raise NeedsInput(f'輸入表讀唔到：{exc}') from None
    return {**spec, 'files': files, 'table_sha256': sha_bytes(table_bytes)}


# ---------- 預先登記同派單 ----------

def write_prereg(ctx, domain, cfg, clues, fp, spec, family=None):
    alt = spec['alt']
    family = sorted(family if family is not None else clues)
    jobs = []
    for i in range(0, len(clues), CLUES_PER_JOB):
        conf = dict(domain=domain, clues=[list(c) for c in clues[i:i + CLUES_PER_JOB]], alt=alt, nulls=confirm.NULLS)
        job_text = json.dumps(conf, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        jobs.append(dict(clues=conf['clues'], job_text=job_text, script_sha256=sha_bytes(confirm.compose(domain, json.loads(job_text)).encode())))
    jobs.sort(key=lambda job: len(job['clues']))
    clues = [tuple(clue) for job in jobs for clue in job['clues']]
    core = dict(
        version=1, domain=domain, round=cfg['round'], round_input_fingerprint=fp,
        clue_ids=[[d, q, fp] for d, q in clues],
        inputs=dict(files=dict(sorted(spec['files'].items())), alt=alt, cutoff=spec['cutoff'], built_commit=spec['built_commit'],
                    scoring=spec['scoring'], table_sha256=spec['table_sha256']),
        method=dict(rules='EXP-20261226-10 判法；批內 Holm，過關只係候選，要總指揮判；家族 = 每旺財每轉維度體檢全部問題；未確認 p=1',
                    family=[list(k) for k in family],
                    judge_sha256=sha_file(JUDGE_SOURCE), remote_sha256=sha_file(confirm.REMOTE),
                    nulls=confirm.NULLS, alt_bases={domain: alt} if alt else {}),
        jobs=jobs)
    digest = sha_bytes(json.dumps(core, ensure_ascii=False, sort_keys=True).encode())
    batch = f'{domain}-{digest[:12]}'
    for n, job in enumerate(jobs, 1):
        job['id'] = f'dim-confirm-{batch}-{n}'
    judge_args = [f"--clues={json.dumps([[domain, d, q] for d, q in family], ensure_ascii=False)}",
                  f"--alt={json.dumps(core['method']['alt_bases'], ensure_ascii=False)}",
                  *(f'--missing={domain}:{d}:{q}' for d, q in family if (d, q) not in clues),
                  *(f"{{result:{job['id']}}}/{Path(OUTPUT).name}" for job in jobs)]
    doc = dict(core, batch=batch, digest=digest, created=ctx.now.isoformat(timespec='seconds'),
               judge=dict(id=jobs[-1]['id'], args=judge_args, title=f'維度線索確認 {batch}（{domain} {len(clues)} 條）'),
               note=NOTE)
    ctx.batches.mkdir(parents=True, exist_ok=True)
    path = ctx.batches / f'{batch}.prereg.json'
    try:
        exclusive_write(path, json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True).encode(), step='prereg_tmp')
    except FileExistsError:
        old = json.loads(path.read_text(encoding='utf-8'))
        verify_prereg(old)
        state_path = ctx.batches / f'{batch}.state.json'
        state = read_json(state_path, ctx.notes) or {}
        if old['digest'] != digest or state.get('closed') != 'superseded_unqueued' or any(find_job(ctx.q, j['id'])[1] for j in old['jobs']):
            raise
        queue.atomic(state_path, {'batch': batch})
    return path


def script_path(pre, job):
    return Path(sorted(pre['inputs']['files'])[0]).parent / 'confirm_jobs' / f"{job['id']}.py"


def queue_args(pre, job):
    domain = pre['domain']
    return dict(script=str(script_path(pre, job)), input=sorted(pre['inputs']['files']), output=[OUTPUT], pip=['lightgbm'],
                timeout=TIMEOUT, gpu='none', workdir='/content/repo', holdout_after=pre['inputs']['cutoff'],
                domain='' if domain == 'hkjc' else domain)


def validate_pandas_event_days(folder, domain, alt):
    """用遠端相同 read_csv／concat 推斷身份，避免浮點解析後跨日合併。"""
    import pandas as pd
    column = {'hkjc': 'unit', 'au': 'race_id', 'nba': 'game_id', 'tennis': 'match_id'}[domain]
    for name in (domain, *(['aumix'] if alt == 'aumix' else [])):
        files = sorted(Path(folder).glob(f'{name}.*.csv*')) if isinstance(folder, (str, Path)) else sorted(p for p in folder if p.name.startswith(name + '.'))
        table = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
        if column not in table or table[column].isna().any():
            raise ValueError('場次編號缺失')
        if (table.groupby(column, dropna=False)['date'].nunique(dropna=False) > 1).any():
            raise ValueError('pandas 解析後場次編號跨日重用')


def preflight(domain, clues, spec):
    """只預驗正式隊列守門；唔執行遠端統計程式。"""
    conf = dict(domain=domain, clues=[list(c) for c in clues], alt=spec['alt'], nulls=confirm.NULLS)
    try:
        with tempfile.TemporaryDirectory(prefix='research-confirm-') as tmp:
            script = Path(tmp) / 'confirm.py'
            script.write_text(confirm.compose(domain, conf), encoding='utf-8')
            args = dict(script=str(script), input=sorted(spec['files']), output=[OUTPUT], pip=['lightgbm'],
                        timeout=TIMEOUT, gpu='none', workdir='/content/repo', holdout_after=spec['cutoff'],
                        domain='' if domain == 'hkjc' else domain)
            queue.validate_job(args, '維度確認預驗', PRIORITY, (TIMEOUT + 600) / 3600 * queue.RATES['none'], MAX_ATTEMPTS)
    except (OSError, ValueError) as exc:
        raise NeedsInput(f'正式隊列預驗失敗：{exc}') from exc


def find_job(q, ident):
    for _ in range(3):                       # 隊列可能啱啱搬緊（pending → running）
        for state in queue.STATES:
            try:
                return state, json.loads((q.root / state / f'{ident}.json').read_text(encoding='utf-8'))
            except FileNotFoundError:
                continue
    return None, None


def add_job(ctx, pre, job):
    state, item = find_job(ctx.q, job['id'])
    script = script_path(pre, job)
    if item is None:
        program = confirm.compose(pre['domain'], json.loads(job['job_text'])).encode()
        if sha_bytes(program) != job['script_sha256']:
            raise ValueError('確認程式喺預先登記之後改咗，唔入隊，要總指揮睇')
        for p, sha in pre['inputs']['files'].items():
            try:
                actual = sha_file(p)
            except OSError as exc:
                raise NeedsInput(f'輸入檔讀唔到：{Path(p).name}（{type(exc).__name__}）') from None
            if actual != sha:
                raise NeedsInput(f'輸入檔喺預先登記之後變咗：{Path(p).name}')
        script.parent.mkdir(parents=True, exist_ok=True)
        if not script.exists():
            replace_write(script, program)
        if sha_file(script) != job['script_sha256']:
            raise ValueError(f'已寫嘅確認程式同預先登記唔同：{script.name}')
        title = f"維度線索確認 {pre['batch']}：" + '、'.join(f'{d} {q}' for d, q in job['clues'])
        ctx.q.add(queue_args(pre, job), title, PRIORITY, (TIMEOUT + 600) / 3600 * queue.RATES['none'], MAX_ATTEMPTS, job['id'],
                  expected_hashes={str(script): job['script_sha256'], **pre['inputs']['files']})
        state, item = find_job(ctx.q, job['id'])
        if item is None:
            raise ValueError(f"入咗隊但搵唔返 {job['id']}")
    got = {h.get('path'): h.get('sha256') for h in item.get('hashes') or []}
    want = {str(script): job['script_sha256'], **pre['inputs']['files']}
    expected_args = queue.with_defaults(queue_args(pre, job))
    if pre['domain'] == 'nba':
        import dev_inventory
        expected_args['holdout_dates'] = sorted(dev_inventory.NBA_HOLDOUT_DAYS)
    if any(item.get('args', {}).get(k) != v for k, v in expected_args.items()) or got != want:
        raise ValueError(f"隊列入面嘅 {job['id']}（{state}）同預先登記指紋唔符")


def register_judge(ctx, pre, sealed):
    judge = pre['judge']
    folder = ctx.q.root / 'judges' / judge['id']
    if folder.exists():
        doc = json.loads((folder / 'state.json').read_text(encoding='utf-8'))
        if (type(doc.get('tries')) is not int or doc['tries'] < 0 or type(doc.get('sent')) is not bool
                or doc.get('title') != judge['title']
                or doc.get('id') != judge['id'] or doc.get('status') not in ('waiting', 'judged', 'error')
                or doc.get('args') != judge['args'] or doc.get('deps') != [] or sha_file(folder / 'judge.py') != pre['method']['judge_sha256']
                or doc.get('sha256') != followup.seal(folder / 'judge.py', judge['args'], [])):
            raise ValueError('已登記嘅判決同預先登記唔符')
        return
    if any(find_job(ctx.q, job['id'])[1] is not None for job in pre['jobs']):
        raise ValueError('已派單但判官登記不見了，唔可以重新登記')
    followup.register(ctx.q.root, judge['id'], str(sealed), judge['args'], judge['title'])


def verify_prereg(pre):
    """重建封存核心及所有衍生欄位，拒絕被改過嘅判官參數或單號。"""
    core = {k: pre[k] for k in ('version', 'domain', 'round', 'round_input_fingerprint', 'clue_ids', 'inputs', 'method')}
    core['jobs'] = [{k: job[k] for k in ('clues', 'job_text', 'script_sha256')} for job in pre['jobs']]
    digest = sha_bytes(json.dumps(core, ensure_ascii=False, sort_keys=True).encode())
    batch = f"{pre['domain']}-{digest[:12]}"
    if pre['digest'] != digest or pre['batch'] != batch or not pre['jobs']:
        raise ValueError('預先登記核心指紋不符')
    for n, job in enumerate(pre['jobs'], 1):
        if job['id'] != f'dim-confirm-{batch}-{n}':
            raise ValueError('預先登記單號不符')
        conf = json.loads(job['job_text'])
        if conf != dict(domain=pre['domain'], clues=job['clues'], alt=pre['inputs']['alt'], nulls=pre['method']['nulls']):
            raise ValueError('預先登記單內容不符')
    family = pre['method']['family']
    clues = [item[:2] for item in pre['clue_ids']]
    if [c for job in pre['jobs'] for c in job['clues']] != clues:
        raise ValueError('預先登記線索不符')
    domain = pre['domain']
    args = [f"--clues={json.dumps([[domain, d, q] for d, q in family], ensure_ascii=False)}",
            f"--alt={json.dumps(pre['method']['alt_bases'], ensure_ascii=False)}",
            *(f'--missing={domain}:{d}:{q}' for d, q in family if [d, q] not in clues),
            *(f"{{result:{job['id']}}}/{Path(OUTPUT).name}" for job in pre['jobs'])]
    expected = dict(id=pre['jobs'][-1]['id'], args=args, title=f'維度線索確認 {batch}（{domain} {len(clues)} 條）')
    if pre['judge'] != expected:
        raise ValueError('預先登記判官參數不符')


def advance(ctx, path, preflight_done=False):
    """由預先登記檔一步步做落去；每步都可以重行（已做就驗返再跳過）。回 (預先登記, 今次先標 opened)。"""
    pre = json.loads(path.read_text(encoding='utf-8'))
    verify_prereg(pre)
    batch = pre['batch']
    if path.name != f'{batch}.prereg.json':
        raise ValueError('預先登記檔名同內容唔符')
    state_path = ctx.batches / f'{batch}.state.json'
    state = read_json(state_path, ctx.notes) or {}
    if state.get('opened') or state.get('closed') or state.get('unjudgeable'):                  # 已開，或者對帳已標未能判
        return pre, False
    def verify_current():
        scoring = pre['inputs']['scoring']
        try:
            table_hash = sha_file(ctx.inputs / f"{pre['domain']}.json")
        except OSError as exc:
            raise NeedsInput(f'現行底輸入表讀唔到：{exc}') from None
        if table_hash != pre['inputs']['table_sha256']:
            raise NeedsInput('現行底輸入表喺預先登記之後改咗')
        try:
            current = scoring_sha(scoring['paths'], ctx.repo)
        except (OSError, ValueError) as exc:
            raise NeedsInput(f'正式評分檔讀唔到：{exc}') from None
        if current != scoring['sha256']:
            raise NeedsInput('正式評分版本改咗，預先登記嘅輸入表已過有效期')
    if any(find_job(ctx.q, job['id'])[1] is None for job in pre['jobs']):
        verify_current()
        if not preflight_done and not any(find_job(ctx.q, job['id'])[1] is not None for job in pre['jobs']):
            for job in pre['jobs']:
                if find_job(ctx.q, job['id'])[1] is None:
                    preflight(pre['domain'], job['clues'], pre['inputs'])
    sealed =ctx.batches / f'{batch}.judge.py'
    if not sealed.exists():
        if sha_file(JUDGE_SOURCE) != pre['method']['judge_sha256']:
            raise ValueError('判官程式喺預先登記之後改咗，唔封存，要總指揮睇')
        exclusive_write(sealed, JUDGE_SOURCE.read_bytes())
    if sha_file(sealed) != pre['method']['judge_sha256']:
        raise ValueError('封存判官指紋同預先登記唔符')
    checkpoint('judge_sealed')
    register_judge(ctx, pre, sealed)
    checkpoint('registered')
    for i, job in enumerate(pre['jobs']):
        if i and find_job(ctx.q, pre['jobs'][i - 1]['id'])[0] != 'done':
            return pre, False
        add_job(ctx, pre, job)
        checkpoint('job_added')
    queue.atomic(state_path, {**state, 'batch': batch, 'opened': ctx.now.isoformat(timespec='seconds')})
    checkpoint('opened')
    return pre, True


def opened_message(pre):
    ids = '、'.join(j['id'] for j in pre['jobs'])
    clues = '、'.join(f'{d} {q}' for d, q, _ in pre['clue_ids'])
    return (f"{pre['domain']}：開咗確認 {pre['batch']}：{len(pre['clue_ids'])} 條線索（{clues}），"
            f"{len(pre['jobs'])} 張單（{ids}），判官已封存登記。{NOTE}")


def announce(ctx):
    """已標 opened 但未通知嘅批次：通知一次（跟批次狀態，唔跟日誌；標 opened 之後死機都唔會漏）。回已通知批次。"""
    done = set()
    for state_path in sorted(ctx.batches.glob('*.state.json')):
        try:
            state = read_json(state_path, ctx.notes)
            if not state or not state.get('opened') or state.get('unjudgeable') or state.get('closed') == 'unjudgeable':
                continue
            if not state.get('announced'):
                pre = json.loads((ctx.batches / f"{state['batch']}.prereg.json").read_text(encoding='utf-8'))
                if not ctx.send('🧪 研究供應 ' + opened_message(pre)):
                    continue
                queue.atomic(state_path, {**state, 'announced': ctx.now.isoformat(timespec='seconds')})
            done.add(state['batch'])
        except Exception as exc:  # noqa: BLE001
            ctx.notes.append(f'開單通知 {state_path.name} 出錯：{type(exc).__name__}: {str(exc)[:120]}')
    return done


def reconcile(ctx):
    """判官只處理 done：預先登記入面任何單去到 failed，就由呢度標「未能判」並出聲（每批一次）。"""
    for path in sorted(ctx.batches.glob('*.prereg.json')):
        try:
            pre = json.loads(path.read_text(encoding='utf-8'))
            verify_prereg(pre)
            batch = pre['batch']
            if path.name != f'{batch}.prereg.json':
                raise ValueError('預先登記檔名同內容唔符')
            state_path = ctx.batches / f'{batch}.state.json'
            state = read_json(state_path, ctx.notes) or {}
            if state.get('closed'):
                continue
            failed = [j['id'] for j in pre['jobs'] if (ctx.q.root / 'failed' / f"{j['id']}.json").exists()]
            if failed:
                if not state.get('unjudgeable'):
                    state = {**state, 'batch': batch, 'unjudgeable': failed, 'unjudgeable_at': ctx.now.isoformat(timespec='seconds')}
                    queue.atomic(state_path, state)
                details = [str(find_job(ctx.q, ident)[1].get('error') or '冇錯誤詳情')[-300:] for ident in failed]
                backlog_upsert(ctx, pre['domain'] + '-batch-' + batch, 'needs_input', f"{batch} 未能判：{'；'.join(details)}")
                text = (f"⚠️ 維度線索確認 {batch}（{pre['domain']} {len(pre['clue_ids'])} 條）有單最終失敗：{'、'.join(failed)}；錯誤：{'；'.join(details)}。"
                        f"呢批標「未能判」，唔會自動判；要總指揮決定重開定放低。評分冇改。")
                if ctx.send(text):
                    queue.atomic(state_path, {**state, 'closed': 'unjudgeable'})
                continue
            judge_dir = ctx.q.root / 'judges' / pre['judge']['id']
            if state.get('opened') or judge_dir.exists() or any(find_job(ctx.q, j['id'])[1] is not None for j in pre['jobs']):
                if not judge_dir.exists():
                    raise ValueError('判官登記不見了')
                register_judge(ctx, pre, ctx.batches / f'{batch}.judge.py')
            verdict = followup_state(ctx, pre['judge']['id'])
            if state.get('opened') and verdict in ('judged', 'error'):
                queue.atomic(state_path, {**state, 'closed': verdict})
        except Exception as exc:  # noqa: BLE001 - 一批壞唔可以拖冧其他
            note = f'對帳 {path.name} 出錯：{type(exc).__name__}: {str(exc)[:120]}'
            if note not in ctx.notes:
                ctx.notes.append(note)


def followup_state(ctx, ident):
    try:
        return json.loads((ctx.q.root / 'judges' / ident / 'state.json').read_text(encoding='utf-8')).get('status')
    except FileNotFoundError:
        return None


def supersede_unqueued(ctx, path, domain):
    """新版有效輸入可取代未派出任何單嘅舊登記；部分派出必須人手處理。"""
    pre = json.loads(path.read_text(encoding='utf-8'))
    verify_prereg(pre)
    if path.name != f"{pre['batch']}.prereg.json" or pre['domain'] != domain:
        raise ValueError('預先登記檔名或旺財不符')
    if any(find_job(ctx.q, job['id'])[1] is not None for job in pre['jobs']):
        return False
    for round_path in ctx.rounds:
        try:
            cfg = json.loads(Path(round_path).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(cfg, dict):
            continue
        if cfg.get('platform', 'hkjc') == domain:
            spec = load_inputs(ctx, domain, cfg)
            if spec['table_sha256'] == pre['inputs']['table_sha256']:
                return False
            state_path = ctx.batches / f"{pre['batch']}.state.json"
            state = read_json(state_path, ctx.notes) or {}
            queue.atomic(state_path, {**state, 'batch': pre['batch'], 'closed': 'superseded_unqueued',
                                      'superseded_at': ctx.now.isoformat(timespec='seconds')})
            return True
    return False


# ---------- 每旺財 ----------

def scan_domain(ctx, cfg, domain, opened):
    try:
        checks, fp = read_round(ctx.control, cfg, ctx.q)
    except Incomplete as exc:
        return 'no_clue', f'{domain}：{exc}', None
    selected = candidates(checks)
    new = sorted((d, q) for d, q in selected if (domain, d, q, fp) not in opened)
    unsupported = [(d, q) for d, q in new if q not in ('weight', 'shape', 'unused')]
    for dim, question in unsupported:
        ident = sha_bytes(json.dumps([domain, dim, question, fp], ensure_ascii=False).encode())
        backlog_upsert(ctx, domain + '-design-' + ident, 'needs_input',
                       f'{domain}：{dim} {question}（輸入指紋 {fp}）要總指揮設計')
    new = [(d, q) for d, q in new if q in ('weight', 'shape', 'unused')]
    if not new:
        if unsupported:
            return 'no_clue', f'{domain}：{len(unsupported)} 條線索要總指揮設計，已列待辦', None
        return 'no_clue', f'{domain}：{len(checks)} 題，{len(selected)} 條合資格，冇未開嘅', None
    spec = load_inputs(ctx, domain, cfg)
    for i in range(0, len(new), CLUES_PER_JOB):
        preflight(domain, new[i:i + CLUES_PER_JOB], spec)
    path = write_prereg(ctx, domain, cfg, new, fp, spec, family=checks)
    checkpoint('prereg')
    pre, opened_now = advance(ctx, path, preflight_done=True)
    if not opened_now:
        return 'waiting', f'{domain}：確認單已入隊，等完成先派其餘', pre['batch']
    return 'opened', opened_message(pre), pre['batch']


def backlog_upsert(ctx, domain, state, note):
    """待辦清單：鎖住、寫前重讀、原子替換；唔會蓋走其他寫手啱啱寫嘅項目。"""
    ctx.backlog.parent.mkdir(parents=True, exist_ok=True)
    with ctx.backlog.with_name('.' + ctx.backlog.name + '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = read_json(ctx.backlog, ctx.notes) or {'version': 1, 'items': []}
        ident = f'research-supply-inputs-{domain}'
        item = next((x for x in doc.setdefault('items', []) if x.get('id') == ident), None)
        if item is None:
            if state == 'done':
                return
            title = '線索要總指揮設計' if '-design-' in domain else '現行底輸入表'
            doc['items'].append(dict(id=ident, title=f'{domain} 維度線索確認：{title}', state=state, note=note))
        elif item.get('state') == state and item.get('note') == note:
            return
        else:
            item.update(state=state, note=note)
        queue.atomic(ctx.backlog, doc)


def run(ctx):
    """回 (總狀態, 訊息)。"""
    if ctx.now.hour < START_HOUR:
        ctx.home.mkdir(parents=True, exist_ok=True)
        queue.atomic(ctx.home / 'last_run.json', dict(status='before_time', time=ctx.now.isoformat(timespec='seconds')))
        return 'before_time', '悉尼未到 10:00'
    ctx.batches.mkdir(parents=True, exist_ok=True)
    with (ctx.home / '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'busy', '另一轉研究供應行緊'
        try:
            return _run(ctx)
        finally:
            flush_notes(ctx)                       # 中途死機，壞檔改名嘅事都照樣出聲


def flush_notes(ctx):
    pending_path = ctx.home / 'pending_notes.json'
    saved = read_json(pending_path, ctx.notes) or {}
    pending = saved.get('notes', [])
    if not isinstance(pending, list) or any(not isinstance(note, str) for note in pending):
        pending = []
        ctx.notes.append('待發通知紀錄結構損壞，要人手檢查')
    pending.extend(ctx.notes)
    ctx.notes.clear()
    if pending:
        queue.atomic(pending_path, {'notes': pending})
    while pending:
        try:
            if not ctx.send('⚠️ 研究供應：' + pending[0]):
                break
        except Exception as exc:  # noqa: BLE001
            print(f'通知失敗：{exc}', file=sys.stderr)
            break
        pending.pop(0)
        queue.atomic(pending_path, {'notes': pending})


def _run(ctx):
    day = ctx.now.date().isoformat()
    log_path = ctx.home / f'{day}.json'
    log = read_json(log_path, ctx.notes) or {}
    if not isinstance(log.get('domains', {}), dict) or any(
        not isinstance(v, dict) or v.get('status') not in DONE_FOR_TODAY + ('failed', 'waiting')
        or not isinstance(v.get('message'), str) for v in log.get('domains', {}).values()
    ):
        keep = log_path.with_name(f'{log_path.name}.corrupt-{uuid.uuid4().hex[:6]}')
        os.replace(log_path, keep)
        ctx.notes.append(f'{log_path.name} 結構損壞，已保留做 {keep.name}')
        log = {}
    log = {'day': day, 'domains': {}, **log}
    alerts = Alerts(ctx.home / 'alerts.json', ctx.notes)
    results, busy = {}, set()

    # 先停止已有最終失敗單嘅批次，唔好補派。
    reconcile(ctx)

    # 1. 接返未完成嘅預先登記
    for path in sorted(ctx.batches.glob('*.prereg.json')):
        domain = path.name.split('-')[0]
        try:
            pre, now_opened = advance(ctx, path)
            state = read_json(ctx.batches / f"{pre['batch']}.state.json", ctx.notes) or {}
            if now_opened:
                results[domain] = ('opened', '（接返）' + opened_message(pre), pre['batch'])
            elif state.get('unjudgeable') and state.get('unjudgeable_at', '')[:10] == day:
                results[domain] = ('needs_input', f"{domain}：確認批次 {pre['batch']} 未能判，請查看失敗通知", pre['batch'])
            elif state.get('unjudgeable'):
                continue
            elif not state.get('opened') and not state.get('closed') and any(find_job(ctx.q, j['id'])[1] for j in pre['jobs']):
                results[domain] = ('waiting', f"{domain}：確認批次 {pre['batch']} 等候單完成", pre['batch'])
            elif log['domains'].get(domain, {}).get('status') != 'opened' and (ctx.batches / f"{pre['batch']}.state.json").exists():
                if state.get('opened') and not state.get('unjudgeable') and state['opened'][:10] == day:
                    results[domain] = ('opened', '（恢復紀錄）' + opened_message(pre), pre['batch'])
        except NeedsInput as exc:
            try:
                if supersede_unqueued(ctx, path, domain):
                    log['domains'].pop(domain, None)
                    continue
            except (NeedsInput, OSError, ValueError, KeyError, TypeError):
                pass
            busy.add(domain)
            results[domain] = ('needs_input', f'{domain}：確認批次未開完：{exc}', None)
        except Exception as exc:  # noqa: BLE001 - 一個旺財壞唔影響其他
            try:
                if supersede_unqueued(ctx, path, domain):
                    log['domains'].pop(domain, None)
                    continue
            except (NeedsInput, OSError, ValueError, KeyError, TypeError):
                pass
            busy.add(domain)
            results[domain] = ('failed', f'{domain}：確認批次 {path.name} 未開完：{type(exc).__name__}: {str(exc)[:200]}', None)

    # 2. 對帳 failed 單
    reconcile(ctx)

    # 3. 逐旺財掃新線索
    opened = opened_set(ctx)
    for path in ctx.rounds:
        domain = Path(path).stem
        try:
            cfg = json.loads(Path(path).read_text(encoding='utf-8'))
            platform = cfg.get('platform', 'hkjc')
            if platform not in ('au', 'hkjc', 'nba', 'tennis'):
                raise ValueError('旺財名稱唔正確')
            domain = platform
            if Path(path).stem != domain:
                log['domains'].pop(Path(path).stem, None)
        except Exception as exc:  # noqa: BLE001
            results[domain] = ('failed', f'{domain}：輪次設定 {Path(path).name} 讀唔到：{type(exc).__name__}: {exc}', None)
            continue
        if domain in busy or domain in results:
            continue
        previous = log['domains'].get(domain, {})
        if previous.get('status') == 'needs_input' and not previous.get('notified'):
            results[domain] = ('needs_input', previous['message'], previous.get('batch'))
            continue
        if previous.get('status') in DONE_FOR_TODAY:
            continue                                                   # 今日第一轉已經做咗
        try:
            results[domain] = scan_domain(ctx, cfg, domain, opened)
        except NeedsInput as exc:
            results[domain] = ('needs_input', f'{domain}：有未開嘅合資格線索，但{exc}', None)
        except Exception as exc:  # noqa: BLE001
            results[domain] = ('failed', f'{domain}：{type(exc).__name__}: {str(exc)[:200]}', None)

    # 4. 待辦、通知、日誌
    announced = announce(ctx)
    for domain, (status, message, batch) in results.items():
        entry = dict(status=status, message=message, time=ctx.now.isoformat(timespec='seconds'), notified=False,
                     **({'batch': batch} if batch else {}))
        try:
            if status == 'needs_input':
                if batch and (read_json(ctx.batches / f'{batch}.state.json', ctx.notes) or {}).get('unjudgeable'):
                    entry['notified'] = (read_json(ctx.batches / f'{batch}.state.json', ctx.notes) or {}).get('closed') == 'unjudgeable'
                    log['domains'][domain] = entry
                    continue
                try:
                    backlog_upsert(ctx, domain, 'needs_input', message)
                    text = '研究供應 ' + message + '；已列待辦，補好先開單。'
                except Exception as exc:  # noqa: BLE001
                    entry['report_error'] = f'{type(exc).__name__}: {exc}'
                    text = '研究供應 ' + message + '；待辦寫入失敗，請人手跟進。'
                alerts.say(f'needs_input:{domain}', text, ctx.send)
                entry['notified'] = alerts.doc.get(f'needs_input:{domain}') == text
            elif status == 'failed':
                text = '研究供應失敗 ' + message
                alerts.say(f'failed:{domain}', text, ctx.send)
                entry['notified'] = alerts.doc.get(f'failed:{domain}') == text
            elif status == 'opened':
                backlog_upsert(ctx, domain, 'done', message)
                alerts.clear(f'needs_input:{domain}', f'failed:{domain}')
                entry['notified'] = batch in announced
            else:
                alerts.clear(f'failed:{domain}')
        except Exception as exc:  # noqa: BLE001 - 待辦／通知失敗都要記低
            entry['report_error'] = f'{type(exc).__name__}: {exc}'
        log['domains'][domain] = entry
    flush_notes(ctx)
    statuses = [e['status'] for e in log['domains'].values()]
    overall = next((s for s in ('failed', 'needs_input', 'opened', 'waiting', 'no_clue') if s in statuses), 'no_clue')
    log.update(status=overall, time=ctx.now.isoformat(timespec='seconds'))
    queue.atomic(log_path, log)
    queue.atomic(ctx.home / 'last_run.json', dict(status=overall, time=log['time']))
    return overall, '；'.join(e['message'] for e in log['domains'].values())


def preview(ctx):
    """--dry-run：只讀，唔寫檔、唔入隊、唔通知。"""
    try:
        opened = opened_set(ctx, readonly=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return f'失敗：已開帳讀唔到（{type(exc).__name__}: {exc}）'
    lines = []
    for path in ctx.rounds:
        try:
            cfg = json.loads(Path(path).read_text(encoding='utf-8'))
            domain = cfg.get('platform', 'hkjc')
            checks, fp = read_round(ctx.control, cfg, ctx.q)
            new = sorted((d, q) for d, q in candidates(checks) if (domain, d, q, fp) not in opened)
            unsupported = [(d, q) for d, q in new if q not in ('weight', 'shape', 'unused')]
            supported = [(d, q) for d, q in new if q in ('weight', 'shape', 'unused')]
            if supported:
                load_inputs(ctx, domain, cfg)
            lines.append(f'{domain}：{len(new)} 條未開'
                         + (f"（{'、'.join(f'{d} {q}' for d, q in supported)}），只核對現行底輸入表，未做正式隊列預驗" if supported else '')
                         + (f"；{'、'.join(f'{d} {q}' for d, q in unsupported)} 要總指揮設計" if unsupported else ''))
        except (Incomplete, NeedsInput) as exc:
            lines.append(f'{Path(path).stem}：{exc}')
        except Exception as exc:  # noqa: BLE001
            lines.append(f'{Path(path).stem}：失敗 {type(exc).__name__}: {exc}')
    return '；'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('command', nargs='?', choices=['scoring-sha'])
    parser.add_argument('paths', nargs='*')
    args = parser.parse_args(argv)
    if args.command == 'scoring-sha':
        print(scoring_sha(args.paths))
        return 0
    now = datetime.now(SYD)
    control = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')
    home = control / 'learning' / 'research_supply'
    try:
        if args.dry_run:
            q = object.__new__(queue.Queue)             # Queue() 會 mkdir；dry-run 唔准改任何嘢
            q.root = (control / 'colab_queue').resolve()
            result = preview(Ctx(control, q, lambda _: False, now))
            print(result)
            return 1 if '失敗' in result else 0
        if now.hour < START_HOUR:                       # 時間閘最先：未夠鐘連隊列都唔開
            status, message = run(Ctx(control, None, queue.notify, now))
        else:
            status, message = run(Ctx(control, queue.Queue(control / 'colab_queue'), queue.notify, now))
        print(status, message)
        return 1 if status == 'failed' else 0
    except Exception as exc:  # noqa: BLE001 - 唔可以阻隊列，但一定要有人知；呢度唔再讀任何紀錄檔
        message = f'研究供應失敗：{type(exc).__name__}: {str(exc)[:300]}'
        print(message, file=sys.stderr)
        if args.dry_run:
            return 1
        try:
            home.mkdir(parents=True, exist_ok=True)
            mark = home / f"crash-{now.date().isoformat()}-{sha_bytes(message.encode())[:10]}.json"
            if not mark.exists():                       # 同日同一個錯只出聲一次（只睇有冇檔，唔讀內容）
                notified = bool(queue.notify('⚠️ ' + message))
                if notified:
                    queue.atomic(mark, dict(status='failed', message=message, time=now.isoformat(timespec='seconds')))
        except Exception as report_exc:  # noqa: BLE001
            print(f'失敗紀錄或通知亦失敗：{report_exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
