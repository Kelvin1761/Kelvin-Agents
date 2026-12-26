"""砌單檔 Colab 程式：compose.py <旺財> <輸出.py> '<JOB_CONFIRM json>'"""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
SHARED = HERE.parents[3] / '.agents/skills/shared_wong_choi'


def body(path):
    return path.read_text(encoding='utf-8').split("\nif __name__ == '__main__'")[0]


def compose(domain, job):
    parts = [body(SHARED / 'dimension_deep_remote.py')]
    if domain != 'hkjc':
        parts.append(body(SHARED / f'dimension_deep_{domain}.py'))
    return '\n\n'.join([*parts, f'JOB_CONFIRM = json.loads({json.dumps(json.dumps(job))})', (HERE / 'remote.py').read_text(encoding='utf-8')])


if __name__ == '__main__':
    Path(sys.argv[2]).write_text(compose(sys.argv[1], json.loads(sys.argv[3])), encoding='utf-8')
