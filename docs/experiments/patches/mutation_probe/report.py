"""Summarize completed runs; equivalent mutants require manual judgment."""
import argparse
from collections import defaultdict
import json
from pathlib import Path


def report(directory):
    manifest = json.loads((directory / 'manifest.json').read_text())
    counts = defaultdict(lambda: defaultdict(int))
    survivors = []
    for mutant in manifest['mutants']:
        path = directory / (mutant['id'] + '.json')
        result = json.loads(path.read_text()) if path.exists() else {'status': 'pending'}
        status = result['status']
        counts[mutant['file']][status] += 1
        if status == 'survived':
            survivors.append(mutant)
    print('存活變異（是否等價須人手判斷）：')
    for m in survivors:
        print(f"{m['id']} {m['file']}:{m['line']} [{m['kind']}] {m['original']!r} → {m['replacement']!r}")
    print('\n按檔案捕捉率（分母只計 killed + survived；逾時、錯誤、未跑分開列）：')
    for file, c in sorted(counts.items()):
        denominator = c['killed'] + c['survived']
        rate = f"{c['killed']/denominator:.1%}" if denominator else '未能計算'
        print(f"{file}: {c['killed']}/{denominator} = {rate}; timeout={c['timeout']}, error={c['error']}, pending={c['pending']}")


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('output', type=Path)
    report(p.parse_args().output)
