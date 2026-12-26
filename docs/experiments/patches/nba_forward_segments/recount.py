"""只讀重算：NBA SC／SR／MP forward 每個模型版本有幾多注、幾多日（EXP-20261202-06 分段）。

唔判決、唔寫檔、唔睇 ROI；只數樣本同列異常。
用法：python3 docs/experiments/patches/nba_forward_segments/recount.py [--ledger 目錄] [--analysis 目錄]
"""
import argparse
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4]))  # wongchoi_paths


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HERE.parents[1] / name / 'evaluate.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def recount(ledger=None, analysis=None):
    out = {}
    for name, test in (('nba_sgm_c', 'SC'), ('nba_sgm_return', 'SR'), ('nba_ms2_profit', 'MP')):
        module, details = _load(name), {}
        days = module._days(ledger, analysis, details) if test == 'SR' else module.load(ledger, analysis, diagnostics=details)
        split = module.base.split if test == 'SR' else module.split
        out[test] = {'pooled': {k: module.progress(days)[k] for k in ('days', 'bets')},
                     'versions': {v: {'days': len(part), 'bets': sum(len(d['live']) for d in part), 'from': part[0]['day'], 'to': part[-1]['day']}
                                  for v, part in split(days) if part},
                     'checkpoint': module.CHECKPOINT, 'anomalies': details['anomalies'], 'pending': details['pending'], 'skipped': details['skipped']}
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', type=Path)
    parser.add_argument('--analysis', type=Path)
    args = parser.parse_args(argv)
    for test, r in recount(args.ledger, args.analysis).items():
        print(f"{test}（門檻 {r['checkpoint']}）：舊計法湊埋 {r['pooled']['bets']} 注／{r['pooled']['days']} 日")
        for version, s in r['versions'].items():
            print(f"  {version}：{s['bets']} 注／{s['days']} 日（{s['from']} 至 {s['to']}）")
        for name, label in (('anomalies', '版本異常'), ('pending', '等結算'), ('skipped', '跳過')):
            print(f"  {label} {len(r[name])}：{r[name]}" if r[name] else f"  {label} 0")


if __name__ == '__main__':
    sys.exit(main())
