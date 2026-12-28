"""Colab entry point for separately preregistered and validated dev pairs only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, '/content/repo/.agents/skills/shared_wong_choi')
from day_bootstrap import paired_bootstrap


def main():
    pairs = json.loads(Path('/content/pairs.json').read_text(encoding='utf-8'))
    result = paired_bootstrap(pairs, seed=20261215)
    result['warning'] = 'Exploratory calculation only; provenance and preregistration not verified; no LORD decision.'
    Path('/content/paired-results.json').write_text(json.dumps(result, ensure_ascii=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
