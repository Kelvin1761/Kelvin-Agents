#!/usr/bin/env python3
"""一次性 Colab 研究任務；完成或失敗都停機。"""
from __future__ import annotations

import argparse
import csv
from datetime import date
import os
import tarfile
import tempfile
import hashlib
import io
import re
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import codex_delegate as delegate

BLOCKED = ('holdout', '_prediction_snapshots', 'prediction_snapshots', '.wongchoi_', '.env', '.key', 'credentials', 'token', 'secret', 'betfair', '.ssh', 'wongchoidata', 'wongchoicontrol')
MAX_BYTES = 2 * 1024 ** 3
BUNDLE_MAX = 200 * 1024 ** 2
DATE_FIELDS = ("date", "meeting_date", "race_date", "Date")
DATE_KEYS = frozenset(k.lower() for k in DATE_FIELDS)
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
_DATE_COMPACT_RE = re.compile(r'^(\d{4})(\d{2})(\d{2})$')
_UNPARSED_TOKENS = frozenset({'', 'n/a', 'na', 'null', 'none', '-'})
_KEY_TOKEN_RE = re.compile(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+')


def is_date_key(key) -> bool:
    """按詞認日期欄：`Race Date`、`raceDate`、`meeting_date`、`日期` 都算；`updated` 唔算。"""
    text = str(key).strip()
    if text.lower() in DATE_KEYS or '日期' in text:
        return True
    return any(tok.lower() in ('date', 'dt') for tok in _KEY_TOKEN_RE.findall(text))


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


def _parse_date(value) -> date | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if text.lower() in _UNPARSED_TOKENS:
        return None
    try:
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


def check_dates(path, cutoff, allow_unscanned=False, content=None, allow_post_holdout=False):
    """Scan structured data recursively; unsupported formats require explicit override."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in STRUCTURED_SUFFIXES:
        if suffix in SAFE_TEXT_SUFFIXES:
            return {'path': str(path), 'has_date_field': False, 'parsed': 0, 'unparsed': 0, 'unscanned': False}
        if suffix in UNSCANNED_TEXT_SUFFIXES:
            return {'path': str(path), 'has_date_field': False, 'parsed': 0, 'unparsed': 0, 'unscanned': True}
        if not allow_unscanned:
            raise ValueError(f'未支援掃描格式：{path}；需要 --allow-unscanned 同 --title 解釋')
        return {'path': str(path), 'has_date_field': False, 'parsed': 0, 'unparsed': 0, 'unscanned': True}

    has_date_field = False
    parsed = 0
    unparsed = 0

    def record_date(key, item):
        nonlocal has_date_field, parsed, unparsed
        has_date_field = True
        day = _parse_date(item)
        if day is None:
            unparsed += 1
            return
        parsed += 1
        if not allow_post_holdout and cutoff is not None and day > cutoff:
            raise ValueError(f'超出日期限制：{path} {key}={item}')

    def scan(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if is_date_key(key):
                    if isinstance(item, dict):
                        scan(item)
                    elif isinstance(item, list):
                        for elem in item:
                            if isinstance(elem, (dict, list)):
                                scan(elem)
                            else:
                                record_date(key, elem)
                    else:
                        record_date(key, item)
                else:
                    scan(item)
        elif isinstance(value, list):
            for item in value:
                scan(item)

    stream, close_stream = _open_text_stream(path, content)
    try:
        if suffix == '.csv':
            reader = csv.DictReader(stream)
            date_cols = [col for col in (reader.fieldnames or []) if col is not None and is_date_key(col)]
            if date_cols:
                has_date_field = True
                for row in reader:
                    for col in date_cols:
                        record_date(col, row.get(col))
        elif suffix == '.jsonl':
            for line in stream:
                if line.strip():
                    scan(json.loads(line))
        else:
            scan(json.load(stream))
    finally:
        if close_stream:
            stream.close()
        elif isinstance(stream, io.TextIOWrapper):
            stream.detach()

    if has_date_field and parsed == 0:
        if not allow_post_holdout:
            raise ValueError(f'日期欄未掃描（解析 0 筆，未解析 {unparsed} 筆）：{path}；需要 --allow-post-holdout 同 --title 解釋')
        return {'path': str(path), 'has_date_field': True, 'parsed': 0, 'unparsed': unparsed, 'unscanned': True}
    return {'path': str(path), 'has_date_field': has_date_field, 'parsed': parsed, 'unparsed': unparsed, 'unscanned': not has_date_field}


def check_tar(path, limit, cutoff=None, allow_unscanned=False, allow_post_holdout=False):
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
            if cutoff is not None and member.isfile():
                if Path(member.name).suffix.lower() in STRUCTURED_SUFFIXES:
                    extracted = archive.extractfile(member)
                    try:
                        res = check_dates(member.name, cutoff, allow_unscanned, extracted, allow_post_holdout=allow_post_holdout)
                    finally:
                        if extracted is not None:
                            extracted.close()
                else:
                    res = check_dates(member.name, cutoff, allow_unscanned, allow_post_holdout=allow_post_holdout)
                if res.get('unscanned'):
                    unscanned.append(member.name)
    if Path(path).stat().st_size > limit:
        raise ValueError('封包超過大小上限')
    return unscanned


def git(repo, *args):
    proc = subprocess.run(['git', '--literal-pathspecs', '-C', str(repo), *args], capture_output=True, timeout=120)
    if proc.returncode:
        raise ValueError(f"git {' '.join(args)} 失敗：{proc.stderr.decode(errors='replace')[-500:]}")
    return proc.stdout


def build_bundle(repo, paths, dest, allow_dirty):
    repo = Path(repo).resolve()
    for item in paths:
        p = Path(item)
        if p.is_absolute() or '..' in p.parts or str(p) in ('', '.'):
            raise ValueError(f'只接受 repo 相對路徑：{item}')
        if any(term in str(p).lower() for term in BLOCKED):
            raise ValueError(f'禁止上傳敏感路徑：{item}')
    sha = git(repo, 'rev-parse', 'HEAD').decode().strip()
    dirty = bool(git(repo, 'status', '--porcelain', '--untracked-files=normal'))
    if dirty:
        print('⚠️ worktree 有未提交改動', file=sys.stderr)
        if not allow_dirty:
            raise ValueError('需要 --allow-dirty 才可打包 working tree')
        names = git(repo, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *paths).split(b'\0')
        files = []
        total = 0
        for raw in sorted(set(filter(None, names))):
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
        proc = subprocess.run(['git', '--literal-pathspecs', '-C', str(repo), 'archive', '--format=tar.gz', f'--output={dest}', 'HEAD', '--', *paths], capture_output=True, timeout=120)
        if proc.returncode:
            raise ValueError(f'git archive 失敗：{proc.stderr.decode(errors="replace")[-500:]}')
    check_tar(dest, BUNDLE_MAX)
    return sha, dirty


def run_job(args, runner=None):
    with tempfile.TemporaryDirectory(prefix='wc-colab-') as temp:
        return _run_job(args, Path(temp), runner)


def _run_job(args, temp, runner):
    try:
        cutoff = date.fromisoformat(args.holdout_after)
        allow_unscanned = getattr(args, 'allow_unscanned', False)
        if allow_unscanned and not args.title.strip():
            raise ValueError('--allow-unscanned 需要 --title 寫明原因')
        if args.allow_post_holdout and not args.title.strip():
            raise ValueError('--allow-post-holdout 需要 --title 寫明原因')
        script = inspect_file(args.script)
        inputs = []
        direct_inputs = []
        unscanned_files = []
        for i, original in enumerate(args.input):
            source, _, _ = validate_file(original)
            snapshot_dir = temp / f'input-{i}'
            snapshot_dir.mkdir()
            snapshot = snapshot_dir / source.name
            item = copy_and_hash(source, snapshot)
            scan_res = check_dates(snapshot, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout)
            if scan_res.get('unscanned'):
                unscanned_files.append(str(source))
            inputs.append({**item, 'path': str(source)})
            direct_inputs.append(item)
        archives = []
        for index, directory in enumerate(args.input_dir):
            root = Path(directory).expanduser()
            if root.is_symlink() or not root.is_dir():
                raise ValueError(f'只接受存在嘅非連結資料夾：{root}')
            if any(term in str(root).lower() or term in str(root.resolve()).lower() for term in BLOCKED):
                raise ValueError(f'禁止上傳敏感路徑：{root}')
            dest = temp / f'wc-input-{index}.tar.gz'
            total = 0
            with tarfile.open(dest, 'w:gz') as archive:
                for p in sorted(root.rglob('*')):
                    if p.is_symlink():
                        raise ValueError(f'不接受連結：{p}')
                    if p.is_dir():
                        continue
                    item = inspect_file(p)
                    total += item['bytes']
                    if total > MAX_BYTES:
                        raise ValueError(f'資料夾超過 2GB：{root}')
                    check_dates(p, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout)
                    inputs.append(item)
                    archive.add(p, arcname=str(Path(root.name) / p.relative_to(root)), recursive=False)
            unscanned_files.extend(check_tar(dest, MAX_BYTES, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout))
            archives.append((inspect_file(dest), '/content', 'input'))
        git_sha, dirty = None, False
        if args.repo_bundle:
            repo = Path(git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
            dest = temp / 'wc-repo.tar.gz'
            git_sha, dirty = build_bundle(repo, args.repo_bundle, dest, args.allow_dirty)
            unscanned_files.extend(check_tar(dest, BUNDLE_MAX, cutoff, allow_unscanned, allow_post_holdout=args.allow_post_holdout))
            archives.append((inspect_file(dest), '/content/repo', 'repo'))
        outputs = []
        for item in args.output:
            remote, sep, local = item.partition(':')
            if not sep or not remote.startswith('/content/') or not local:
                raise ValueError(f'輸出格式要係 /content/遠端檔:本機檔：{item}')
            outputs.append((remote, local))
        direct = [script] + direct_inputs
        names = [Path(x['path']).name for x in direct] + [Path(x[0]['path']).name for x in archives]
        if len(names) != len(set(names)):
            raise ValueError('上傳檔案名稱重複')
        if not args.workdir.startswith('/content/') or '..' in Path(args.workdir).parts:
            raise ValueError('workdir 必須位於 /content/ 內')
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print(f'⛔ {exc}', file=sys.stderr)
        return 2
    session = 'wc-' + uuid.uuid4().hex
    gpu_requested = args.gpu
    gpu_list = list(dict.fromkeys([args.gpu] + list(getattr(args, 'gpu_fallbacks', None) or [])))
    if args.gpu != 'none' and not getattr(args, 'no_t4_fallback', False) and 'T4' not in gpu_list:
        gpu_list.append('T4')
    commands = [['colab', 'new', '-s', session] + ([] if args.gpu == 'none' else ['--gpu', args.gpu])]
    uploads = direct + [x[0] for x in archives]
    for item in uploads:
        commands.append(['colab', 'upload', '-s', session, item['path'], '/content/' + Path(item['path']).name])
    if args.pip:
        commands.append(['colab', 'install', '-s', session] + args.pip)
    wrapper = temp / 'wc-run.py'
    pythonpaths = ['/content/repo'] + ['/content/repo/' + p for p in args.repo_bundle]
    wrapper.write_text('import os, runpy, sys, tarfile\n' +
        '\n'.join(f"os.makedirs({dest!r}, exist_ok=True)\nwith tarfile.open({('/content/' + Path(item['path']).name)!r}, 'r:gz') as t: t.extractall({dest!r}, filter='data')" for item, dest, _ in archives) +
        f"\nos.makedirs({args.workdir!r}, exist_ok=True)\nos.chdir({args.workdir!r})\n" +
        f"sys.path[:0] = {pythonpaths!r}\nos.environ['PYTHONPATH'] = os.pathsep.join({pythonpaths!r} + [os.environ.get('PYTHONPATH', '')])\n" +
        f"runpy.run_path({('/content/' + Path(script['path']).name)!r}, run_name='__main__')\n")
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
    try:
        for cmd in commands:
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
            else:
                proc = call(cmd, capture_output=True, text=True, timeout=args.timeout + (60 if cmd[1] == 'exec' else 0))
            if proc.returncode:
                raise RuntimeError(f"{cmd[1]} 失敗：{(proc.stderr or proc.stdout or '')[-500:]}")
        for _, local in outputs:
            results.append(inspect_file(local))
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        error = str(exc)
    finally:
        try:
            proc = call(stop, capture_output=True, text=True, timeout=60)
            if proc.returncode:
                error = (error + '；' if error else '') + '停機失敗（詳情已隱藏）'
        except (OSError, subprocess.SubprocessError) as exc:
            error = (error + '；' if error else '') + f'停機失敗：{type(exc).__name__}'
    after = delegate.read_colab_usage(runner=runner)
    record = {'ts': started, 'title': args.title, 'script': script, 'git_sha': git_sha, 'dirty': dirty,
              'repo_bundle': args.repo_bundle, 'inputs': inputs, 'archives': [x[0] for x in archives],
              'holdout_after': args.holdout_after, 'allow_post_holdout': args.allow_post_holdout, 'allow_unscanned': allow_unscanned,
              'gpu_requested': gpu_requested, 'gpu': selected_gpu, 'gpu_503': gpu_503,
              'seconds': round(time.time() - started, 1), 'cu_before': before,
              'cu_after': after, 'ok': error is None, 'error': error, 'outputs': results}
    try:
        ledger = delegate.control_root() / 'colab_jobs.jsonl'
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
    except OSError as exc:
        print(f'⛔ 記帳失敗：{exc}', file=sys.stderr)
        return 1
    print('完成' if error is None else f'⛔ {error}')
    return 0 if error is None else 1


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
    sub = parser.add_subparsers(dest='command', required=True)
    run = sub.add_parser('run')
    run.add_argument('--script', required=True)
    run.add_argument('--input', action='append', default=[])
    run.add_argument('--input-dir', action='append', default=[])
    run.add_argument('--repo-bundle', action='append', default=[])
    run.add_argument('--allow-dirty', action='store_true')
    run.add_argument('--allow-unscanned', action='store_true')
    run.add_argument('--workdir', default='/content/repo')
    run.add_argument('--holdout-after', default='2024-07-31')
    run.add_argument('--allow-post-holdout', action='store_true')
    run.add_argument('--output', action='append', default=[])
    run.add_argument('--gpu', choices=['none', 'T4', 'L4', 'A100', 'G4'], default='none')
    run.add_argument('--gpu-fallback', dest='gpu_fallbacks', action='append', choices=['T4', 'L4', 'A100', 'G4'])
    run.add_argument('--no-t4-fallback', action='store_true')
    run.add_argument('--timeout', type=int, default=3600)
    run.add_argument('--title', default='')
    run.add_argument('--pip', action='append', default=[])
    run.add_argument('--dry-run', action='store_true')
    sub.add_parser('status')
    args = parser.parse_args(argv)
    return run_job(args) if args.command == 'run' else status()


if __name__ == '__main__':
    sys.exit(main())
