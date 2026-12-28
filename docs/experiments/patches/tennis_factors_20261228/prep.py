"""砌 Colab 單（網球單獨用 A 逐組因素 ＋ 未用賽前公開因素）：
    prep.py <輸出資料夾> <tennis2 表資料夾> [--rounds=N] [--phase=1|2] [--extra-dir=<dir>] [--extra-groups=switch,fatigue,extra] [--arms-per-job=N]
程式 = 共用計法 ＋ 網球輸入 ＋ -11 remote.py ＋ EXP-20261227-02 remote.py ＋ 呢度 remote.py（全部原封不動接續）。
唔自動入隊、唔上傳；出完請總指揮用 vq.py 驗守門，再用 colab_followup.py register 登記判決。"""
import argparse
import hashlib
import json
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'dim_confirm_20261226'))
import compose as C  # noqa: E402

GRID = (150, 300, 600, 1200)
PHASE1_ARMS = ('drop_serve', 'drop_rating', 'drop_form', 'drop_rank', 'drop_level', 'drop_round', 'add_h2h', 'add_pressure')
VALID_EXTRA = ('switch', 'fatigue', 'extra')
SAFE_SECONDS = 12000                  # timeout 14,000s，留 ~2,000s 緩衝
TIMEOUT_SECONDS = 14000
EST_CU = 0.33                         # (14000+600)/3600 * 0.08 ≈ 0.33 CU


def est_arm_seconds(rounds):
    """照 EXP-20261227-02 第 9 節：28 欄雙向 LightGBM 每棵約 20ms × 302 次重訓。"""
    return max(300, int((rounds or 1200) * 0.020 * 302))


def plan_jobs(arms, rounds, *, arms_per_job=None, include_base_a=True):
    """按 rounds 估計時長自動切單，確保每張單預計 <= SAFE_SECONDS。"""
    per_arm = est_arm_seconds(rounds)
    max_per_job = max(1, (SAFE_SECONDS - 60) // per_arm)
    step = min(arms_per_job, max_per_job) if arms_per_job else max_per_job
    jobs = []
    if include_base_a:
        # 總係喺第一張單重跑 A 做對數；若剩餘空間唔夠塞多一個因素臂，A 自己一張
        room = max_per_job - 1
        first_chunk = list(arms[:min(step, room)]) if room >= 1 else []
        jobs.append(dict(arms=['V', 'A', *first_chunk]))
        rest = list(arms[len(first_chunk):])
    else:
        rest = list(arms)
    for i in range(0, len(rest), step):
        jobs.append(dict(arms=['V', *rest[i:i + step]]))
    return jobs


def script(job):
    parts = (
        C.SHARED / 'dimension_deep_remote.py',
        C.SHARED / 'dimension_deep_tennis.py',
        HERE.parent / 'tennis_tree_20261226/remote.py',
        HERE.parent / 'tennis_mlalone_20261227/remote.py',
    )
    body = '\n\n'.join(C.body(p) for p in parts)
    return f'{body}\n\nJOB_FACTOR = json.loads({json.dumps(json.dumps(job))})\n{(HERE / "remote.py").read_text(encoding="utf-8")}'


def verify_tennis2(table):
    sums = {p: h for h, p in (line.split('  ') for line in (HERE.parent / 'dim_confirm_20261226/SHA256SUMS').read_text().splitlines())}
    inputs = sorted(table.glob('tennis.*.csv'))
    assert 0 < len(inputs) <= 20 and all(p.stat().st_size <= 10_000_000 for p in inputs), '每單最多 20 檔、每檔 10MB'
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs} == {k.split('/')[1]: v for k, v in sums.items() if k.startswith('tennis2/')}, '輸入表同 EXP-20261226-10／-11／EXP-20261227-02 唔一樣'
    return inputs


def build(out, table, *, rounds, phase=1, extra_dir=None, extra_groups=(), arms_per_job=None, title_prefix='網球A逐組因素'):
    if rounds is not None and rounds not in GRID:
        raise ValueError(f'rounds 一定要喺 {GRID}')
    if phase == 1 and extra_groups:
        raise ValueError('phase 1 唔收 extra_groups；先跑 audit_tennis_db.py 同更新 DOMAIN_COLUMNS 再開 phase 2')
    if phase == 2 and not extra_groups:
        raise ValueError('phase 2 一定要指定 --extra-groups')
    if any(g not in VALID_EXTRA for g in extra_groups):
        raise ValueError(f'extra_groups 只接受 {VALID_EXTRA}')
    base_inputs = verify_tennis2(table)
    ext_inputs = []
    if phase == 2:
        if not extra_dir:
            raise ValueError('phase 2 一定要指定 --extra-dir')
        ext_inputs = sorted(Path(extra_dir).glob('tennis_ext.*.csv'))
        assert 0 < len(ext_inputs) and all(p.stat().st_size <= 10_000_000 for p in ext_inputs), 'tennis_ext 唔存在或者超過 10MB'
    inputs = [*base_inputs, *ext_inputs]
    assert len(inputs) <= 20, f'總輸入檔 {len(inputs)} 超過 20 檔上限'

    arms = list(PHASE1_ARMS) + [f'add_{g}' for g in extra_groups]
    jobs = plan_jobs(arms, rounds, arms_per_job=arms_per_job, include_base_a=True)
    if rounds is None and len(jobs) > 1:
        raise ValueError('冇固定 --rounds 而要切多張單：請先由 EXP-20261227-02 讀出 rounds["A"] 用 --rounds= 傳入')

    out.mkdir(parents=True, exist_ok=True)
    commands = []
    for idx, spec in enumerate(jobs):
        name = f'f{idx:02d}'
        job = dict(arms=spec['arms'], rounds=rounds, phase=phase, extra_groups=list(extra_groups))
        path = out / f'{name}.py'
        path.write_text(script(job), encoding='utf-8')
        title = f'{title_prefix} {name}'
        (out / f'{name}.json').write_text(json.dumps(dict(
            domain='tennis', gpu='none', script=str(path), input=[str(p) for p in inputs], output=['/content/factors.json'],
            pip=['lightgbm==4.6.0'], timeout=TIMEOUT_SECONDS, title=title, workdir='/content/repo',
            holdout_after='2026-11-30', holdout_dates=[],
        ), ensure_ascii=False), encoding='utf-8')
        commands.append(f'python3 .agents/scripts/colab_queue.py add --job-json {shlex.quote(str(out / name) + ".json")} --title "{title}" --est-cu {EST_CU}')
    return commands


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('output')
    ap.add_argument('table')
    ap.add_argument('--rounds', type=int, default=None)
    ap.add_argument('--phase', type=int, choices=(1, 2), default=1)
    ap.add_argument('--extra-dir', default=None)
    ap.add_argument('--extra-groups', default='')
    ap.add_argument('--arms-per-job', type=int, default=None)
    args = ap.parse_args(argv)
    groups = tuple(x.strip() for x in args.extra_groups.split(',') if x.strip())
    for cmd in build(Path(args.output), Path(args.table), rounds=args.rounds, phase=args.phase,
                     extra_dir=args.extra_dir, extra_groups=groups, arms_per_job=args.arms_per_job):
        print(cmd)


if __name__ == '__main__':
    main(sys.argv[1:])
