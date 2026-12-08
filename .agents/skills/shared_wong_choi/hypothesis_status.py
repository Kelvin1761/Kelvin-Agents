"""Read-only, deterministic context for the hypothesis ledger."""
from __future__ import annotations

import re
from pathlib import Path

from . import review_ai

EXP_ID = re.compile(r'EXP-\d{8}-\d+')
DEFAULT_EXPERIMENTS = Path(__file__).resolve().parents[3] / 'docs' / 'experiments'


def experiment_index(directory: Path = DEFAULT_EXPERIMENTS) -> list[dict]:
    try:
        lines = (Path(directory) / 'INDEX.md').read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeError):
        return []
    records = []
    for line in lines:
        cells = [x.strip() for x in line.strip().strip('|').split('|')]
        if len(cells) < 5 or not (ident := EXP_ID.search(cells[0])):
            continue
        verdict = re.search(r'\*\*(.+?)\*\*', cells[4])
        records.append({'id': ident.group(), 'domain': cells[2].casefold(),
                        'title': cells[3].casefold(), 'verdict': verdict.group(1) if verdict else cells[4].split('：')[0][:80]})
    return records


def hypothesis_status(h: dict, experiments: list[dict]) -> dict:
    explicit = set(EXP_ID.findall(str(h.get('done_before') or '')))
    domain, cohort, _ = review_ai.mechanism_key(h.get('domain') or '', h.get('cohort') or [], h.get('direction'))
    title = str(h.get('title') or '').strip().casefold()
    terms = [c.split(':', 1)[-1] for c in cohort if len(c.split(':', 1)[-1]) >= 4]
    prior = []
    for exp in experiments:
        same_domain = bool(domain) and domain.casefold() in exp['domain']
        match = same_domain and ((len(title) >= 6 and title in exp['title']) or any(t in exp['title'] for t in terms))
        if exp['id'] in explicit or match:
            prior.append({'id': exp['id'], 'verdict': exp['verdict']})
    for ident in sorted(explicit - {x['id'] for x in prior}):
        prior.append({'id': ident, 'verdict': '索引未有判決'})
    raw = h.get('progress')
    progress = {k: raw.get(k) for k in ('days', 'need_days', 'n', 'need_n')} if isinstance(raw, dict) else None
    reason = None if progress and all(isinstance(progress[k], int) and not isinstance(progress[k], bool) for k in progress) else 'L3 未有完整進度；所需樣本由 judge 計算'
    state = h.get('state')
    if state in ('merged', 'void') or h.get('merged_into'):
        gate = '完'
    elif h.get('arm'):
        gate = 'forward 累積'
    elif state == 'watching':
        gate = 'L3 夠數判'
    elif state == 'supported':
        gate = 'L4 功效預估（power_precheck）'
    else:
        gate = '已判／待人工處理'
    blocked = []
    if gate == 'L3 夠數判' and not reason and (progress['days'] < progress['need_days'] or progress['n'] < progress['need_n']):
        blocked.append('等數據')
    rejects = [x['id'] for x in prior if 'REJECT' in x['verdict'].upper()]
    if rejects and gate != '完':
        blocked.append('相關舊 REJECT：' + '、'.join(rejects))
    if gate != '完' and not h.get('arm'):
        blocked.append('未有已登記 arm／模板（未核實可用模板）')
    if gate == 'L4 功效預估（power_precheck）' and domain in ('nba', 'tennis'):
        blocked.append('domain 功效 profile 待核實')
    return {'prior_experiments': prior, 'progress': progress, 'progress_reason': reason,
            'next_gate': gate, 'blocked_reason': blocked}
