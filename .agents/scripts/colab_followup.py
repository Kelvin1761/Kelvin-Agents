#!/usr/bin/env python3
"""Colab 單跑完之後自動判結果（K142，Kelvin 2026-12-23「who will follow up after running on colab?」）。

入隊時登記判決程式：
  colab_followup.py register --id <單號> --judge <judge.py> [--arg ...] [--dep <判決要讀嘅檔>] [--title T]
判決程式同參數即刻抄入 `colab_queue/judges/<單號>/` 封存；程式、參數同 `--dep` 一齊記雜湊，之後任何一樣變咗就唔判。
`--dep repo:<相對路徑>` ＝ repo 入面嘅檔（例如比較器），用生產 checkout 嗰份對。
參數可以用 `{result}`（結果資料夾）、`{out}`（輸出資料夾）同 `{result:<另一張單號>}`（嗰張單最新 attempt 資料夾，
兩張單都完成先判；唔好人手打 attempt-N，打漏就判唔到，I262）。隊列每次 tick 之後會行 `run`：
完成 → 本機判 → 寫 verdict.json → Telegram（送唔到下次補）。冇登記判決嘅單會列出嚟提醒一次。
只出研究結果，**永遠唔改入分、唔發佈**。一張單判決出錯唔影響其他單，亦唔會停隊列。
"""
import argparse, fcntl, hashlib, json, os, re, shutil, signal, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_delegate
from colab_diagnostics import redact, redact_errors

REPO = Path(__file__).resolve().parents[2]
OWN_JUDGE = re.compile(r'^dim-')      # 每日維度單有自己嘅判決（dimension_daily.py）
TIMEOUT = 900           # 單張上限
BUDGET = 900            # 一次 tick 用咗咁耐就唔再開下一張，留返下一轉
MAX_TRIES = 3
# 判官終止狀態：followup 唔會再處理。superseded＝已被取代，唔會再判，亦唔通知（通知只發 judged／error）。
JUDGE_FINISHED = ('judged', 'error', 'superseded')


def queue_root():
    return (codex_delegate.control_root() / 'colab_queue').resolve()


def write(path, doc):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dep_path(dep):
    return REPO / dep[5:] if dep.startswith('repo:') else Path(dep)


def seal(sealed, args, deps):
    parts = [digest(sealed), *args, *(f'{d}={digest(dep_path(d))}' for d in deps)]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def register(root, ident, judge, args=(), title='', deps=()):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident) or Path(judge).suffix != '.py':
        raise ValueError('invalid id or judge')
    if any(f.is_file() for f in (root / 'results' / ident).rglob('*')):
        raise ValueError('結果已經出咗先登記判決 = 事後揀尺，唔准')
    folder = root / 'judges' / ident
    if folder.exists():                   # 已登記過就報錯，唔准換尺
        raise FileExistsError(ident)
    draft = root / 'judges' / f'.{ident}.{os.getpid()}'
    draft.mkdir(parents=True)
    sealed = draft / 'judge.py'
    shutil.copyfile(judge, sealed)
    doc = {'id': ident, 'title': title or ident, 'args': list(args), 'deps': list(deps), 'sha256': seal(sealed, list(args), list(deps)), 'source': str(Path(judge).resolve()),
           'registered': time.time(), 'status': 'waiting', 'tries': 0, 'sent': False}
    write(draft / 'state.json', doc)
    os.rename(draft, folder)              # 寫齊先出現；半途死咗唔會變成「已登記」
    return doc


REF = re.compile(r'\{result:([A-Za-z0-9_-]{1,80})\}')


def result_dir(root, ident):
    """單號 → 最新 attempt 資料夾；嗰張單未完成就 None。"""
    path = root / 'done' / f'{ident}.json'
    return root / 'results' / ident / f"attempt-{json.loads(path.read_text(encoding='utf-8'))['attempt_serial']}" if path.is_file() else None


def refs_ready(root, doc):
    """`{result:<單號>}` 指住嘅單全部完成先判（唔使人手打 attempt 資料夾）。"""
    return all(result_dir(root, i) for a in doc['args'] for i in REF.findall(a))


def judge_one(root, folder, doc, timed_out):
    ident, sealed = doc['id'], folder / 'judge.py'
    job = json.loads((root / 'done' / f'{ident}.json').read_text(encoding='utf-8'))
    try:
        same = seal(sealed, doc['args'], doc['deps']) == doc['sha256']
    except OSError as exc:                 # 外置碟未插＝暫時讀唔到，唔當改咗
        return {**doc, 'tries': doc['tries'] + 1, 'status': 'error' if doc['tries'] + 1 >= MAX_TRIES else 'waiting', 'text': f'讀唔到判決要用嘅檔：{redact(str(exc))}'[:300]}
    if not same:
        return {**doc, 'status': 'error', 'tries': MAX_TRIES, 'text': '判決程式、參數或者佢用嘅檔登記之後變咗，唔自動判，要總指揮睇'}
    refs = {i for a in doc['args'] for i in REF.findall(a)}
    failed = sorted(i for i in refs if not result_dir(root, i) and (root / 'failed' / f'{i}.json').is_file())
    if failed:
        return {**doc, 'status': 'error', 'text': '依賴單最終失敗，判唔到：' + '、'.join(failed)}
    if not refs_ready(root, doc):
        return doc                         # 依賴未完成唔消耗判決次數
    result = root / 'results' / ident / f"attempt-{job['attempt_serial']}"
    out = folder / 'out'
    out.mkdir(exist_ok=True)
    argv = [REF.sub(lambda m: str(result_dir(root, m[1])), a).replace('{result}', str(result)).replace('{out}', str(out)) for a in doc['args']]
    env = {**os.environ, 'WC_REPO_ROOT': str(REPO), 'PYTHONDONTWRITEBYTECODE': '1'}
    proc = subprocess.Popen([sys.executable, '-W', 'ignore', str(sealed), *argv], cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    try:
        text, err = proc.communicate(timeout=TIMEOUT)
        code, text = proc.returncode, text.strip()
    except subprocess.TimeoutExpired:
        timed_out.add(ident)
        os.killpg(proc.pid, signal.SIGKILL)    # 連比較器子程序一齊停
        proc.communicate()
        code, text, err = -1, '', f'判決超過 {TIMEOUT} 秒'
    err = redact(err)
    if code:
        text = redact(text)
    (folder / 'output.txt').write_text(text + '\n--- stderr\n' + err, encoding='utf-8')
    doc = {**doc, 'tries': doc['tries'] + 1, 'judged': time.time()}
    if code == 0 and text:
        return {**doc, 'status': 'judged', 'text': text}
    return {**doc, 'status': 'error' if doc['tries'] >= MAX_TRIES else 'waiting', 'text': (err.strip().splitlines() or ['冇輸出'])[-1][:300]}


# 原始 JSON 碎片：括號／引號開頭、分行印法剩低嘅淨數字／true／false／null，或者行中有 `"key":`／`{"`（12-30 漏咗 `0.011253,` 呢類行）
RAW_JSON = re.compile(r'\s*(?:[\[{\]}"]|(?:-?\d[\d.eE+-]*|true|false|null)\s*[,\]}]*\s*$)|.*(?:"\s*:|\{\s*")')
VERDICT_LINE = re.compile(r'\s*(?:v5\.2 )?判決[：:]\s*(.+)')


def last_verdict(text):
    """判官原文最後一行「判決：…」（未過濾）。通知同下一步分類都用呢個，唔會兩邊講法相反。"""
    return next((m for m in map(VERDICT_LINE.match, reversed(text.splitlines())) if m), None)


def readable(text, *, error=False):
    """通知只留人睇得明嘅行：判官印嘅 JSON、超長數字行全部留喺 output.txt，唔發 Telegram。
    判好嘅單＝判官自己印嘅人話行（冇就寫「詳細數字喺判決檔」）＋最後一行「判決：…」，判決行一定留。"""
    lines = [v for v in text.splitlines() if v.strip() and len(v) <= 300]
    if error:
        words = [v for v in lines if not RAW_JSON.match(v) or re.match(r'\s*\[Errno\s+\d+\]', v)]
        ruling = []
    else:
        found = last_verdict(text)      # 先由原文認，再清理；清唔到就叫人睇檔，唔准退返上一個判決
        ruling = found and [found[0] if len(found[0]) <= 300 and not RAW_JSON.match(found[0]) else '判決：原文太長或者夾住數據，要睇判決檔'] or []
        words = [v for v in lines if not RAW_JSON.match(v) and not VERDICT_LINE.match(v)] or ['詳細數字喺判決檔']
    while len('\n'.join(words + ruling)) > 1500 and len(words) > 1:      # 由頭逐行減，唔好切開一行，判決行唔減
        words = words[1:]
    return '\n'.join(words + ruling) or '錯誤詳情已記低，等總指揮跟進。'


ORPHAN_WAIT = 12 * 3600            # 先登記後入隊係正常次序，留半日先當打錯


def orphan(root, doc):
    """登記單號打錯：隊列冇呢張單，而佢要用嘅結果全部已經完成（12-28 網球簡化版就係咁等咗成晚）。"""
    refs = REF.findall(' '.join(doc['args']))
    return (doc['status'] == 'waiting' and bool(refs) and time.time() - doc.get('registered', 0) > ORPHAN_WAIT
            and not any((root / s / f"{doc['id']}.json").exists() for s in ('pending', 'running', 'done', 'failed'))
            and all((root / 'done' / f'{r}.json').is_file() for r in refs))


def run(root, send, *, timed_out=None):
    """回傳今次處理咗幾多張。同一 tick 嘅掃描共用 timed_out，下轉先重試超時判官。"""
    if timed_out is None:
        timed_out = set()
    judges = root / 'judges'
    judges.mkdir(parents=True, exist_ok=True)
    with (judges / '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        count, start = 0, time.monotonic()
        for state in sorted(judges.glob('*/state.json')):
            try:
                doc = redact_errors(json.loads(state.read_text(encoding='utf-8')))
                if doc['status'] == 'waiting' and doc['id'] in timed_out:
                    continue
                if doc['status'] == 'waiting' and (root / 'done' / f"{doc['id']}.json").is_file() and time.monotonic() - start < BUDGET:
                    updated = judge_one(root, state.parent, doc, timed_out)
                    if updated != doc:
                        doc = updated
                        write(state, doc)         # 先寫低，再通知
                        count += 1
                elif orphan(root, doc):
                    doc = {**doc, 'status': 'error', 'text': f"登記單號 {doc['id']} 喺隊列搵唔到，但要用嘅結果全部出齊：永遠等唔到，要總指揮跟進"}
                    write(state, doc)
                    count += 1
                if doc['status'] in ('judged', 'error') and not doc['sent']:
                    head = '🔬 Colab 實驗有結果（只係研究，評分冇改）' if doc['status'] == 'judged' else '⚠️ Colab 實驗跑完但判唔到'
                    body = readable(doc['text'], error=doc['status'] == 'error')
                    if send(f"{head}\n{doc['title']}\n\n{body}"):
                        write(state, {**doc, 'sent': True})
            except Exception as exc:  # noqa: BLE001 - 一張單壞唔可以拖冧其他
                print(f'followup {state.parent.name}: {type(exc).__name__}: {redact(str(exc))}')
        remind(root, judges, send)
        return count


def baseline(root):
    """開跑之前叫：第一次記低舊單，之後完成嘅先算漏判。"""
    (root / 'judges').mkdir(parents=True, exist_ok=True)
    if not (root / 'judges/unjudged-seen.json').exists():
        remind(root, root / 'judges', lambda text: False)


def remind(root, judges, send):
    """完成但冇登記判決嘅研究單：提一次。第一次行只記低舊單，唔補發。"""
    seen_file = judges / 'unjudged-seen.json'
    covered = set()                       # 一組單只喺主單登記判決：其他俾 {result:單號} 指住嘅單唔算漏
    for state in judges.glob('*/state.json'):
        if state.parent.name.startswith('.'):
            continue
        try:
            covered.update(REF.findall(' '.join(json.loads(state.read_text(encoding='utf-8'))['args'])))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f'followup {state.parent.name}: 讀唔到登記：{type(exc).__name__}')
    done = {}
    for path in (root / 'done').glob('*.json'):
        job = json.loads(path.read_text(encoding='utf-8'))
        if path.stem not in covered and not (judges / path.stem).exists() and not OWN_JUDGE.match(path.stem) and not job.get('args', {}).get('job_category'):
            done[path.stem] = job.get('title', path.stem)
    if not seen_file.exists():
        write(seen_file, sorted(done))
        return
    seen = json.loads(seen_file.read_text(encoding='utf-8'))
    new = {k: v for k, v in done.items() if k not in seen}
    if new and send('📌 Colab 跑完但冇人登記判決，要總指揮跟進：\n' + '\n'.join(f'• {v}' for v in new.values())):
        write(seen_file, sorted({*seen, *new}))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)
    r = sub.add_parser('register')
    r.add_argument('--id', required=True)
    r.add_argument('--judge', required=True)
    r.add_argument('--arg', action='append', default=[])
    r.add_argument('--dep', action='append', default=[])
    r.add_argument('--title', default='')
    sub.add_parser('run')
    sub.add_parser('list')
    a = p.parse_args(argv)
    root = queue_root()
    if a.command == 'register':
        print(json.dumps(register(root, a.id, a.judge, a.arg, a.title, a.dep), ensure_ascii=False))
    elif a.command == 'run':
        from colab_queue import notify
        print('judged', run(root, notify))
    else:
        for state in sorted((root / 'judges').glob('*/state.json')):
            doc = json.loads(state.read_text(encoding='utf-8'))
            print(doc['status'], '已通知' if doc['sent'] else '未通知', doc['id'], doc['title'])


if __name__ == '__main__':
    main()
