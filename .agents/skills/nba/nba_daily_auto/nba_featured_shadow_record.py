"""Immutable pregame shadow decisions and separate postgame settlement."""
from __future__ import annotations

import hashlib
import fcntl
import json
import os
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from wongchoi_paths import prediction_snapshot_dir
from nba_engine.featured import daily_top
from nba_engine.featured_strategy_shadow import select_balanced, select_buffer

START = '2026-12-15'
# EXP-20261223-06：緩衝／平衡兩個 arm 由呢日起停選。baseline 同 v1_shadow 要照記（v2 回退監察逐日讀）。
STOPPED_FROM = '2026-12-24'
# v2_card／v3_card（EXP-20261223-14）：正選＋補位嘅整張卡；v3 上卡後 baseline 照舊係 v2 正選，等 v2 監察唔會混入 v3。
ARMS = ('buffer_ge_0_5', 'ou_balanced', 'v1_shadow', 'v2_card', 'v3_card')


def availability_file(arm):
    if arm not in ARMS:
        raise ValueError('unknown shadow arm')
    return f'Featured_Shadow_Availability_{arm}.json'


def check_availability(day, root, folder, tags, now):
    """Track each shadow card's withdrawals without sending any notice."""
    import nba_featured_availability as availability
    path = Path(root) / 'research' / 'featured_shadow' / f'{day}.json'
    if not path.exists():
        return 0
    payload = json.loads(path.read_text())
    errors = []
    for arm in payload['arms']:
        try:
            availability.check(folder, payload['arms'][arm], tags, now=now, filename=availability_file(arm))
        except OSError as exc:
            errors.append(f'{arm}: {type(exc).__name__}: {exc}')
    if errors:
        raise OSError('; '.join(errors))
    return sum(len(picks) for picks in payload['arms'].values())


def record(day, folder, snapshot, root, firewall, *, now=None):
    path = Path(root) / 'research' / 'featured_shadow' / f'{day}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / f'.{day}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _record_locked(day, folder, snapshot, root, firewall, now=now)


def _record_locked(day, folder, snapshot, root, firewall, *, now=None):
    from services.nba_published_analysis import verified_published_reports
    from services.nba_tracking import _valid_pick, export_tracking
    now = now or datetime.now(timezone.utc)
    path = Path(root) / 'research' / 'featured_shadow' / f'{day}.json'
    previous = json.loads(path.read_text()) if path.exists() else None
    if previous and not previous.get('missing'):
        return 'already_recorded'
    if previous and (path.with_name(day + '.results.json').exists()
                     or now >= datetime.fromisoformat(previous['cutoff_at'])):
        return 'already_recorded'
    if day < START:
        return 'before_start'
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('non-production snapshot')
    if previous and (manifest.get('completeness') == 'partial' or manifest.get('blocked_game_tags')):
        return 'already_recorded'
    tags = set(manifest.get('game_tags') or [])
    if not tags:
        raise ValueError('snapshot has no games')
    publications = verified_published_reports(folder, day, firewall, all_publications=True)
    verified = [(t, report, odds, at) for t, report, odds, at in publications
                if report.parent == snapshot]
    if {v[0] for v in verified} != tags:
        raise ValueError('snapshot not fully verified')
    for t, report, _, at in publications:
        if t in tags and report.parent != snapshot and at < next(v[3] for v in verified if v[0] == t):
            earlier = json.loads((report.parent / 'manifest.json').read_text())
            if earlier.get('completeness') != 'partial':
                raise ValueError('earlier featured publication exists')
    seal_name = 'Tip_Off_Times.sealed.json'
    seal_raw = (snapshot / seal_name).read_bytes()
    seal_entry = next((entry for entry in manifest.get('files', []) if entry.get('name') == seal_name), None)
    if not seal_entry or seal_entry.get('sha256') != hashlib.sha256(seal_raw).hexdigest() or seal_entry.get('bytes') != len(seal_raw):
        raise ValueError('unverified sealed tip times')
    seal = json.loads(seal_raw)
    sidecars, picks, baseline, cutoffs, late = {}, [], [], [], []
    has_v1_shadow = has_v2_shadow = True
    any_v2_shadow = False
    v2_picks, v2_card, v3_card = [], [], []
    for tag, report, odds, captured in verified:
        tip = datetime.fromisoformat(json.loads(odds.read_text())['event_start_time'].replace('Z', '+00:00'))
        official = datetime.fromisoformat(seal['games'][tag]['start_utc'].replace('Z', '+00:00'))
        if tip.utcoffset() is None or official.utcoffset() is None:
            raise ValueError('tip time must include timezone')
        tip = min(tip, official)
        data = json.loads(Path(str(report) + '.market_legs.json').read_text())
        if not isinstance(data.get('two_way_legs'), list) or not isinstance(data.get('legs'), list):
            raise ValueError('missing sidecar fields')
        picks.extend({**p, 'game_tag': tag} for p in data.get('featured', []) if _valid_pick(p))
        has_v1_shadow &= 'featured_v1_shadow' in data
        v3_keys = [k in data for k in ('featured_v2_shadow', 'featured_v2_backfill_shadow', 'featured_v3_exclusions')]
        if any(v3_keys) and not all(v3_keys):
            raise ValueError('incomplete v2 shadow fields')
        has_v2_shadow &= all(v3_keys)
        any_v2_shadow |= all(v3_keys)
        def rows(*keys):
            return [{**p, 'game_tag': tag} for key in keys for p in data.get(key) or [] if _valid_pick(p)]
        # 舊版 sidecar（生效前，或者轉版當晚有場未轉）嘅正式卡本身就係 v2
        v2_picks += rows('featured_v2_shadow' if all(v3_keys) else 'featured')
        v2_card += rows(*(('featured_v2_shadow', 'featured_v2_backfill_shadow') if all(v3_keys) else ('featured', 'featured_backfill')))
        v3_card += rows('featured', 'featured_backfill')
        baseline.extend({**p, 'game_tag': tag} for p in data.get('featured_v1_shadow', data.get('featured', [])) if _valid_pick(p))
        if now >= tip:
            late.append(tag)
        else:
            cutoffs.append(tip)
            sidecars[tag] = data
    if previous and late:
        return 'already_recorded'
    if not sidecars:
        return 'after_tip'
    baseline = [p for p in daily_top(baseline) if p['game_tag'] in sidecars]
    allowed = {p['game_tag'] for p in baseline}
    picks, v2_picks, v2_card, v3_card = (daily_top([p for p in rows if p['game_tag'] in allowed])
                                        for rows in (picks, v2_picks, v2_card, v3_card))
    tracking = export_tracking(Path(__file__).resolve().parents[4], cards_only=True, target_date=day)
    if tracking.get('status') not in ('valid', 'stale'):
        raise ValueError('featured tracking unavailable')
    def identity(p):
        return (p.get('game_tag'), p.get('player'), p.get('market'), p.get('ou_line'), p.get('side'), p.get('price'))
    published = []
    for row in tracking.get('featured_records') or []:
        if (row.get('day') == day and row.get('game_tag') in sidecars
                and row.get('tracking_kind') in (('featured', 'featured_backfill') if any_v2_shadow else ('featured',))):
            if len(row.get('legs') or []) != 1:
                raise ValueError('invalid featured record')
            published.append(identity({**row['legs'][0], 'game_tag': row.get('game_tag'), 'price': row.get('odds')}))
    # 轉 v3 之後連補位一齊核對：重跑換咗補位就唔可以靜靜記錯注
    if Counter(published) != Counter(map(identity, v3_card if any_v2_shadow else picks)):
        raise ValueError('snapshot does not match published featured card')
    missing = ([{'game_tag': tag, 'reason': 'missing_partial_snapshot'}
                for tag in sorted(set(manifest.get('blocked_game_tags') or []))]
               + [{'game_tag': tag, 'reason': 'after_tip'} for tag in sorted(late)])
    if manifest.get('completeness') == 'partial' and not manifest.get('blocked_game_tags'):
        raise ValueError('partial snapshot lacks missing game details')
    if previous and not set(item['game_tag'] for item in previous['missing']).issubset(tags):
        raise ValueError('replacement does not include all missing games')
    strategy_arms, unknown = {}, []
    if day < STOPPED_FROM:
        retained, unknown = select_buffer(baseline, sidecars)
        strategy_arms = {'buffer_ge_0_5': retained, 'ou_balanced': select_balanced(sidecars, len(baseline))}
    payload = {'missing': missing, 'cutoff_at': min(cutoffs).isoformat(), 'date': day, 'created_at': now.isoformat(), 'snapshot': str(snapshot),
               'manifest_sha256': hashlib.sha256((snapshot / 'manifest.json').read_bytes()).hexdigest(),
               'baseline': v2_picks, 'unknown_buffer': unknown,
               'v1_no_pick_games': sorted(set(sidecars) - {p['game_tag'] for p in baseline}) if has_v1_shadow else [],
               'arms': {**strategy_arms, **({'v1_shadow': baseline} if has_v1_shadow else {}),
                        **({'v2_card': v2_card} if any_v2_shadow else {}),
                        **({'v3_card': v3_card} if has_v2_shadow else {})}}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f'.{day}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        if previous:
            os.replace(temporary, path)
            temporary = None
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                return 'already_recorded'
    finally:
        if temporary is not None:
            os.unlink(temporary)
    return 'recorded'


def settle(day, root, ledger, sources):
    """Use dashboard's exact featured settlement, keeping the decision file unchanged."""
    base = Path(root) / 'research' / 'featured_shadow'
    if not (base / f'{day}.json').exists():
        return 'not_recorded'
    with (base / f'.{day}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _settle_locked(day, root, ledger, sources)


def _settle_locked(day, root, ledger, sources):
    from services.nba_tracking import _featured_records, _key, _verified_settlement
    import nba_featured_availability as availability
    base = Path(root) / 'research' / 'featured_shadow'
    path = base / f'{day}.json'
    payload = json.loads(path.read_text())
    saved_snapshot = Path(payload['snapshot'])
    snapshot = prediction_snapshot_dir(saved_snapshot.parent.parent) / saved_snapshot.name
    if not snapshot.exists():
        candidates = [prediction_snapshot_dir(Path(source)) / snapshot.name for source in sources]
        candidates = [p for p in candidates if p.is_dir()]
        if len(candidates) != 1:
            raise ValueError('archived snapshot unavailable or ambiguous')
        snapshot = candidates[0]
    if hashlib.sha256((snapshot / 'manifest.json').read_bytes()).hexdigest() != payload['manifest_sha256']:
        raise ValueError('snapshot manifest changed')
    actuals = {}
    ledger_file = Path(ledger) / f'{day}.jsonl'
    if ledger_file.exists():
        for line in ledger_file.read_text().splitlines():
            row = json.loads(line)
            if (row.get('target_date') == day and row.get('row_type') == 'settlement'
                    and row.get('outcome') in {'hit', 'miss', 'void'} and _verified_settlement(row)):
                actuals.setdefault(_key(row.get('game_tag'), row)[:3], row)
    decision_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    out = base / f'{day}.results.json'
    previous = json.loads(out.read_text()) if out.exists() else None
    if previous and (previous.get('date') != day or previous.get('decision_sha256') != decision_hash):
        raise ValueError('shadow result does not match decision')
    if previous and not set(previous.get('arms', {})).issubset({'baseline', *payload['arms']}):
        raise ValueError('unexpected previous shadow arm')
    result = {'date': day, 'decision_sha256': decision_hash, 'arms': {}}
    def identity(tag, pick):
        return (tag, *(pick.get(k) for k in ('player', 'market', 'ou_line', 'side', 'price')))
    for arm, picks in {'baseline': payload['baseline'], **payload['arms']}.items():
        rows = []
        source = 'v2_card' if arm == 'baseline' and 'v2_card' in payload['arms'] else arm
        filename = availability_file(source) if source in ARMS else availability.FILE
        availability.withdrawn(sources, filename=filename, strict=True)
        old_rows = (previous or {}).get('arms', {}).get(arm, [])
        old = {}
        for row in old_rows:
            legs = row.get('legs') or []
            if len(legs) != 1:
                raise ValueError('invalid previous shadow result')
            key = identity(row.get('game_tag'), legs[0])
            if key in old:
                raise ValueError('duplicate previous shadow result')
            old[key] = row
        if not set(old).issubset({identity(p['game_tag'], p) for p in picks}):
            raise ValueError('previous shadow result does not match picks')
        for pick in picks:
            tag = pick['game_tag']
            saved = old.get(identity(tag, pick))
            if saved and saved.get('state') in ('won', 'lost', 'void'):
                rows.append(saved)
                continue
            if saved and saved.get('state') != 'pending':
                raise ValueError('invalid previous shadow state')
            report = snapshot / f'Game_{tag}_Full_Analysis.md'
            odds = json.loads((snapshot / f'Sportsbet_Odds_{tag}.json').read_text())
            # v3 上卡後 baseline（v2 正選）唔再係發佈注，收盤要跟 v2_card 自己嗰份紀錄
            rows.extend(_featured_records(day, [(pick, tag, report, odds, payload['created_at'])], actuals, sources,
                                          availability_filename=filename, strict_availability=True))
        result['arms'][arm] = rows
    if result == previous:
        return 'settled'
    temp = out.with_suffix('.tmp')
    temp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(out)
    return 'settled'
