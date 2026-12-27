#!/usr/bin/env python3
"""研究供應（K220）：Colab 隊列空咗，就將 colab_backlog.json 已登記、未開嘅確認題目一次過開一輪。
run_colab_queue.sh 每次 tick 之後叫一次；冇嘢好開就印一行原因返回。`--dry-run` 只印會開咩，零寫入。
登記表只處理已登記確認題；輪次凍結檔案、封印指紋，崩潰後從 round.json 續派。
判官在派單前登記，依賴全批結果；歷史身份只讀種子同 round.json。
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import colab_followup as followup  # noqa: E402
import colab_queue as queue  # noqa: E402
SEED = SCRIPTS.parent / 'skills/shared_wong_choi/resources/research_supply_opened_seed.json'
FIELDS = ('id', 'domain', 'dimension', 'question', 'script', 'input', 'judge', 'registered')
OUTPUT, TIMEOUT, PRIORITY, MAX_ATTEMPTS = '/content/confirm.json', 14000, 5, 2
EST_CU = (TIMEOUT + 600) / 3600 * queue.RATES['none']
def fingerprint(shas):
    """輸入資料指紋：只睇 CSV 內容（sha256 排序），同種子帳一樣。"""
    return hashlib.sha256(json.dumps(sorted(shas)).encode()).hexdigest()
def rounds(home):
    return [(p, json.loads(p.read_text(encoding='utf-8'))) for p in sorted(home.glob('*/round.json'))]
def opened_keys(home):
    seed = json.loads(SEED.read_text(encoding='utf-8'))
    keys = {(b['domain'], d, q, fingerprint(b['input_sha256'])) for b in seed['batches'] for d, q in b['clues']}
    return keys | {tuple(t['key']) for _, r in rounds(home) for t in r['topics']}
def job_state(qroot, ident):
    return next((s for s in queue.STATES if (qroot / s / f'{ident}.json').exists()), None)
def unfinished(qroot, r):
    if not r.get('opened'):
        return True
    if any(job_state(qroot, t['job']) == 'failed' for t in r['topics']):
        return False                         # 已由 tick／followup 通知，唔另外對帳
    path = qroot / 'judges' / r['judge']['id'] / 'state.json'
    return not path.exists() or json.loads(path.read_text(encoding='utf-8')).get('status') not in ('judged', 'error')
def candidates(control, home, reasons):
    """未開嘅已登記題目：[(item, {CSV: sha256}, key)]，同一 key 只取第一個。"""
    path = control / 'learning/colab_backlog.json'
    items = json.loads(path.read_text(encoding='utf-8')).get('items', []) if path.exists() else []
    done, out = opened_keys(home), []
    for item in items:
        if not isinstance(item, dict) or item.get('kind') != 'confirm' or item.get('state') != 'registered':
            continue
        if any(f not in item for f in FIELDS) or not isinstance(item['input'], list) or not item['input'] or item['domain'] not in ('au', 'nba', 'tennis', 'hkjc'):
            reasons.append(f"{item.get('id')}：登記欄位唔齊（要 {'、'.join(FIELDS)}）")
            continue
        try:
            shas = {p: followup.digest(Path(p)) for p in item['input']}
        except OSError as exc:
            reasons.append(f"{item['id']}：輸入讀唔到（{exc}）")
            continue
        key = (item['domain'], item['dimension'], item['question'], fingerprint(shas.values()))
        if key not in done:
            done.add(key)
            out.append((item, shas, key))
    return out
def job_args(topic, domain):
    return dict(script=topic['script'], input=topic['input'], output=[OUTPUT], pip=['lightgbm'], timeout=TIMEOUT, domain=domain)
def copy_verified(src, dest, sha):
    """抄一份凍結副本（同名同內容就唔再抄），抄完核 sha256；原檔中途變咗就報錯。"""
    if not (dest.exists() and followup.digest(dest) == sha):
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f'.{dest.name}.{os.getpid()}.tmp')
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    if followup.digest(dest) != sha:
        raise ValueError(f'{Path(src).name} 抄嘅時候變咗，今輪唔開')
    return str(dest)
def freeze_copy(src, folder, sha):
    return copy_verified(src, folder / sha[:16] / Path(src).name, sha)


def valid(item, domain):
    args = job_args(item, domain)
    before = queue.hashes(args)
    queue.validate_job(args, item['id'], PRIORITY, EST_CU, MAX_ATTEMPTS)
    if before != queue.hashes(args):
        raise ValueError('input changed during validation')


def freeze(control, picks, now, reasons):
    """抄齊凍結副本、正式守門驗、寫 round.json；回 round.json 路徑，冇題目過到守門就 None。"""
    domain = picks[0][0]['domain']
    judge_src = Path(picks[0][0]['judge'])
    judge_sha = followup.digest(judge_src)
    scripts = {item['id']: followup.digest(Path(item['script'])) for item, _, _ in picks}
    digest = hashlib.sha256(json.dumps([[list(k) for _, _, k in picks], scripts, judge_sha]).encode()).hexdigest()
    rid = f'{domain}-{digest[:12]}'
    upload = Path(picks[0][0]['input'][0]).parent / 'research_supply' / rid
    topics = []
    for item, shas, key in picks:
        try:
            valid(item, domain)
        except (OSError, ValueError) as exc:
            reasons.append(f"{item['id']}：正式守門唔收（{exc}）")
            continue
        files = {freeze_copy(p, upload, s): s for p, s in shas.items()}
        script = freeze_copy(item['script'], upload, scripts[item['id']])
        topic = dict(item=item['id'], registered=item['registered'], key=list(key), script=script, input=list(files),
                     sha256={script: scripts[item['id']], **files}, title=f"維度線索確認 {domain} {item['dimension']} {item['question']}")
        try:
            valid({**topic, 'id': item['id']}, domain)
        except (OSError, ValueError) as exc:
            reasons.append(f"{item['id']}：正式守門唔收（{exc}）")
            continue
        topics.append(topic)
    if not topics:
        return None
    for n, topic in enumerate(topics, 1):
        topic['job'] = f'{rid}-{n}'
        topic['title'] += f'（{rid}）'
    home = control / 'learning/research_supply' / rid
    home.mkdir(parents=True, exist_ok=True)
    judge = copy_verified(judge_src, home / 'judge.py', judge_sha)
    doc = dict(id=rid, domain=domain, created=now.isoformat(timespec='seconds'), holm=len(topics), upload_dir=str(upload),
               judge=dict(id=topics[-1]['job'], path=judge, sha256=judge_sha), topics=topics, dropped=list(reasons), opened=None)
    queue.atomic(home / 'round.json', doc)
    return home / 'round.json'


def open_round(q, path, now, send):
    """由 round.json（凍結副本）開齊：判官 → 逐張入隊 → 標 opened。每步重行都安全。"""
    r = json.loads(path.read_text(encoding='utf-8'))
    for topic in r['topics']:
        for p, sha in topic['sha256'].items():
            if followup.digest(Path(p)) != sha:
                raise ValueError(f"{r['id']} 凍結副本 {Path(p).name} 指紋唔符，唔開")
    judge = r['judge']
    args = [f"--holm={r['holm']}", *(f"{{result:{t['job']}}}" for t in r['topics'])]
    folder = q.root / 'judges' / judge['id']
    if folder.exists():
        state = json.loads((folder / 'state.json').read_text(encoding='utf-8'))
        if (state.get('args') != args or followup.digest(folder / 'judge.py') != judge['sha256']
                or state.get('sha256') != followup.seal(folder / 'judge.py', args, [])):
            raise ValueError(f"{judge['id']} 已登記嘅判官唔係呢輪嗰個")
    else:
        if followup.digest(Path(judge['path'])) != judge['sha256']:
            raise ValueError(f"{r['id']} 凍結判官指紋唔符，唔開")
        followup.register(q.root, judge['id'], judge['path'], args, f"維度線索確認 {r['id']}（{r['domain']} {r['holm']} 題）")
    for topic in r['topics']:
        if job_state(q.root, topic['job']) is None:
            q.add(job_args(topic, r['domain']), topic['title'], PRIORITY, EST_CU, MAX_ATTEMPTS, topic['job'])
    r['opened'] = now.isoformat(timespec='seconds')
    r['notified'] = False
    queue.atomic(path, r)
    notify_round(path, r, send)
    return f"開咗 {r['id']}：{r['holm']} 題"


def notify_round(path, r, send):
    names = '、'.join(f"{t['key'][1]} {t['key'][2]}" for t in r['topics'])
    if send(f"🧪 研究供應開咗確認輪 {r['id']}：{r['holm']} 題（{names}），判官已登記。"
         + (f"\n今輪唔開：{'；'.join(r['dropped'])}" if r['dropped'] else '') + '\n評分冇改；過咗都只係候選。'):
        queue.atomic(path, {**r, 'notified': True})


def busy(qroot):
    return any(any((qroot / s).glob('*.json')) for s in ('pending', 'running'))


def groups(control, home, qroot, reasons):
    live = {r['domain'] for _, r in rounds(home) if unfinished(qroot, r)}
    groups = {}
    for candidate in candidates(control, home, reasons):
        item = candidate[0]
        if item['domain'] in live:
            continue
        try:
            judge = followup.digest(Path(item['judge']))
            valid(item, item['domain'])
        except (OSError, ValueError) as exc:
            reasons.append(f"{item['id']}：正式守門唔收（{exc}）")
            continue
        groups.setdefault((item['domain'], judge), []).append(candidate)
    return list(groups.values())


def run(control, now, send=queue.notify):
    home, reasons = control / 'learning/research_supply', []
    q = queue.Queue(control / 'colab_queue')
    try:
        with q.lock():
            for path, r in rounds(home):
                if r.get('opened') and r.get('notified') is False:
                    notify_round(path, r, send)
                if not r.get('opened'):
                    return '（接返）' + open_round(q, path, now, send)
            if busy(q.root):
                return '隊列未空，唔開'
            path = None
            for picks in groups(control, home, q.root, reasons):
                try:
                    path = freeze(control, picks, now, reasons)
                    if path:
                        break
                except (OSError, ValueError) as exc:
                    reasons.append(f"{picks[0][0]['id']}：開輪失敗（{exc}）")
            if path is None:
                if reasons:
                    raise ValueError('有題目開唔到：' + '；'.join(reasons))
                return '冇未開嘅已登記題目（或者同旺財上一輪未判完）'
            return open_round(q, path, now, send)
    except BlockingIOError:
        return '隊列行緊（鎖住），下一轉再試'


def preview(control):
    """--dry-run：只讀。"""
    home, qroot, reasons = control / 'learning/research_supply', control / 'colab_queue', []
    lines = [f"會接返 {r['id']}（{r['holm']} 題）" for _, r in rounds(home) if not r.get('opened')]
    if not lines and busy(qroot):
        lines.append('隊列未空，唔開')
    elif not lines:
        batches = groups(control, home, qroot, reasons)
        picks = batches[0] if batches else []
        lines.append(f"會開 {picks[0][0]['domain']} 一輪 {len(picks)} 題：" + '、'.join(i['id'] for i, _, _ in picks)
                     if picks else '冇未開嘅已登記題目（或者同旺財上一輪未判完）')
    return '；'.join(lines + reasons)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    control = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')
    if args.dry_run:
        print('研究供應（預覽）', preview(control))
        return 0
    mark = control / 'learning/research_supply/last_error.txt'
    try:
        print('研究供應', run(control, datetime.now(ZoneInfo('Australia/Sydney'))))
        mark.unlink(missing_ok=True)
        return 0
    except Exception as exc:  # noqa: BLE001 - 唔可以阻隊列，但同一個錯要出聲一次
        text = f'⚠️ 研究供應出錯：{type(exc).__name__}: {str(exc)[:400]}'
        print(text, file=sys.stderr)
        if (mark.read_text(encoding='utf-8') if mark.exists() else '') != text and queue.notify(text):
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(text, encoding='utf-8')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
