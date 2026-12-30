#!/usr/bin/env python3
"""HKJC 賽前：攞新模型（TabICL）預測，寫入場次 `Model_Blend.json`（EXP-20261222-38）。

排程喺第一次評分之後、快照之前叫呢個檔；成功就用 WC_HKJC_MODEL_BLEND=1 重新評分一次先發佈。
用自己一條獨立隊列（唔會排喺長工作後面），上傳仍然經 colab_job 嘅賽前專用閘。
同一份特徵（CSV 雜湊一樣）唔會再計，舊檔原封不動 —— 冇變嘅重跑先可以沿用舊快照。
任何失敗 = 非零退出碼，舊檔留低；過期與否由引擎逐場核對指紋。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
for item in (ROOT / '.agents/scripts', HERE, HERE.parent / 'hkjc_wong_choi_auto/scripts'):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))

import hkjc_tabicl_paper as paper  # noqa: E402
from hkjc_racing_engine import model_blend  # noqa: E402

LEAD_MINUTES = 75   # 第一場開跑前少過呢個時間就唔再開 Colab（外層最多 40 分鐘＋重評 10 分鐘）
JOB_TIMEOUT = 300   # 正常 ~95 秒
ATTEMPTS = 2
CAPACITY_WAIT = 600  # 雲端暫時冇機位最多等 10 分鐘，再唔得就照舊沿用上一份／現有模型


def build(manifest: dict, predictions: dict, logic: dict, now: dt.datetime) -> dict:
    """齊場齊馬先寫得出；`logic` = {場次: Logic horses}。"""
    if set(predictions) != set(manifest['races']):
        raise ValueError('prediction races mismatch')
    if manifest.get('feature_version') and not manifest.get('context_sha256'):
        raise ValueError('research inputs have no frozen training context')
    races = {}
    for race, info in manifest['races'].items():
        horses = logic[race]
        if set(predictions[race]) != set(horses) or set(info['engine_raw']) != set(horses):
            raise ValueError(f'R{race}: prediction horses mismatch')
        if now >= paper.start_time(info['start_utc']):
            raise ValueError(f'R{race}: already started')
        races[race] = {'start_utc': info['start_utc'],
                       'horses': {n: {'p': predictions[race][n], 'fingerprint': model_blend.fingerprint(h)} for n, h in horses.items()}}
        if manifest.get('feature_version'):
            races[race]['context_sha256'] = manifest['context_sha256']
            races[race]['feature_version'] = manifest['feature_version']
    return {'schema': 1, 'date': manifest['date'], 'generated_at': now.isoformat(), 'input_sha256': manifest['prerace_sha256'],
            'races': races, 'seal': model_blend.seal(races)}


def write_atomic(path: Path, data: dict) -> None:
    temp = path.with_name('.' + path.name + f'.{os.getpid()}.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_logic(meeting: Path, manifest: dict) -> dict:
    return {r: json.loads((meeting / f'Race_{r}_Logic.json').read_text(encoding='utf-8'))['horses'] for r in manifest['races']}


def refresh(meeting: Path, root: Path, *, queue=None, clock=paper.now_utc, train_dir=paper.DEFAULT_TRAIN) -> str:
    import colab_queue
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.blend-', dir=root) as temp:
        manifest = paper.prepare(meeting, Path(temp) / 'x', allow_paper_root=True)
    target = meeting / model_blend.FILE_NAME
    if manifest.get('feature_version'):
        # A research fit cannot be consumed by the active scorer or its 300/700-race cohort.
        if manifest['feature_version'] != paper.CLEAN_VERSION:
            raise ValueError('unrecognized model context')
        target = meeting / f'Model_Blend.{paper.CLEAN_VERSION}.json'
    first = min(paper.start_time(r['start_utc']) for r in manifest['races'].values())
    if clock() >= first - dt.timedelta(minutes=LEAD_MINUTES):
        raise ValueError('too close to the first race')
    try:
        old = json.loads(target.read_text(encoding='utf-8'))
        version_matches = all(r.get('context_sha256') == manifest.get('context_sha256')
                              and r.get('feature_version') == manifest.get('feature_version')
                              for r in old['races'].values())
        if version_matches and old['input_sha256'] == manifest['prerace_sha256'] and old['date'] == manifest['date'] and old['seal'] == model_blend.seal(old['races']) and all(
                old['races'][r]['horses'][n]['fingerprint'] == model_blend.fingerprint(h)
                for r, hs in read_logic(meeting, manifest).items() for n, h in hs.items()):
            return 'unchanged'
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    queue = queue or colab_queue.Queue(root / 'queue')
    if (queue.root / 'blocked.json').exists() or queue.items('running'):
        queue.recover(unblock=True)   # 上次中途斷咗：核實機已停先開新工
    job, error = None, ''
    for _ in range(ATTEMPTS):   # Colab 間中斷線；同一張卡重交一次，仍然受開跑前時限約束
        if clock() >= first - dt.timedelta(minutes=LEAD_MINUTES):
            break
        ident = paper.submit(meeting, root, train_dir=train_dir, queue=queue, clock=clock, timeout=JOB_TIMEOUT)
        colab_queue.run_job(queue, ident, min(CAPACITY_WAIT, (first - dt.timedelta(minutes=LEAD_MINUTES) - clock()).total_seconds()))
        job = next((j for _, j in queue.items('done') if j['id'] == ident), None)
        if job is not None:
            break
        failed = next((j for _, j in queue.items('failed') if j['id'] == ident), None)
        error = str((failed or {}).get('error') or '雲端額度或同時上限未許可')[:300]
        if failed is None or (queue.root / 'blocked.json').exists():
            break
    if job is None:
        raise RuntimeError(f'cloud prediction not available: {error}')
    result = sorted((queue.root / 'results' / ident).glob('attempt-*/pred.csv'))[-1]
    meta = json.loads(result.with_name('pred_meta.json').read_text(encoding='utf-8'))
    if meta['input_sha256'] != job['args']['input_sha256'] or meta['input_sha256'] != manifest['prerace_sha256'] or meta['output_sha256'] != paper.digest(result):
        raise ValueError('prediction does not belong to this card')
    if manifest.get('feature_version'):
        frozen = json.loads(paper.FROZEN.read_text())
        expected = [sha for _, sha in sorted(frozen['training_sha256'].items())]
        if (meta.get('training_sha256') != expected or meta.get('script_sha256') != frozen['cloud_sha256']
                or frozen.get('feature_version') != manifest['feature_version']):
            raise ValueError('prediction training context differs from candidate')
    with tempfile.TemporaryDirectory(prefix='.blend-', dir=root) as temp:   # 雲端計緊嗰陣排位有變（換騎師等）= 呢份預測作廢
        latest = paper.prepare(meeting, Path(temp) / 'x', allow_paper_root=True)
        if any(latest.get(key) != manifest.get(key) for key in ('prerace_sha256', 'feature_version', 'context_sha256')):
            raise ValueError('card changed while the cloud job was running')
    write_atomic(target, build(manifest, paper.read_predictions(result), read_logic(meeting, manifest), clock()))
    return 'updated'


def main(argv=None) -> int:
    import codex_delegate
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('meeting', type=Path)
    parser.add_argument('--root', type=Path, default=codex_delegate.control_root() / 'hkjc_model_blend')
    parser.add_argument('--recover', action='store_true', help='只核實上次中斷嘅雲端機已停')
    a = parser.parse_args(argv)
    try:
        if a.recover:
            import colab_queue
            return colab_queue.Queue(a.root / 'queue').recover(unblock=True) or 0
        print('model blend:', refresh(a.meeting, a.root))
        return 0
    except Exception as exc:  # noqa: BLE001 — 排程要一行講得清嘅原因
        print(f'model blend failed: {type(exc).__name__}: {exc}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
