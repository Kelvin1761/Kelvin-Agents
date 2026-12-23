"""練馬師動作 flag（EXP-20261222-33 嘅 features.py）加三項修正，用法同原檔一樣：
退出（WV／WX）唔算一仗；只計沙田、跑馬地；配備「--」係「冇配備」，唔係「除去配備」。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hkjc_trainer_intent_20261222'))
import features as F
started = lambda r: not str(r.get('pos') or '').strip().upper().startswith(('WV', 'WX')) and (r.get('venue_track') or '')[:2] in ('沙田', '跑馬')
_runs, _card = F.load_runs, F.parse_card


def load_runs(path):
    return {k: [dict(r, **{'class': str(r.get('class') or '').strip().rstrip('R')}) for r in v if started(r)] for k, v in _runs(path).items()}


def parse_card(path):
    info, horses = _card(path)
    for h in horses.values():
        if '配備' in h:
            h['配備'] = '/'.join(c for c in h['配備'].split('/') if c.strip(' -')) or '無'
    return info, horses


F.load_runs, F.parse_card = load_runs, parse_card
if __name__ == '__main__':
    F.main(*sys.argv[1:])
