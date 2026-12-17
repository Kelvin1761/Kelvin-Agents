"""Pure AU trial ranking arithmetic; not connected to production rendering.

Frozen coefficients: EXP-20261217-02-au-benter-combined-ranking.
The caller must supply a validated, time-eligible and field-matched quote.
"""
from __future__ import annotations

import math

import au_benter_stage2 as stage2
import model_probability

ALPHA = -0.0041170480646040035
BETA = 1.0460254864245733
CALIBRATION_BETA_WIN = 0.08086792221762636


def calculate(abilities: dict[str, float], quote: dict) -> dict:
    """Calculate f, power-devigged π and p, preserving input order for ties."""
    names = list(abilities)
    if len(names) < 2 or any(not isinstance(n, str) or not n for n in names):
        raise ValueError('invalid runners')
    values = [float(abilities[n]) for n in names]
    if not all(math.isfinite(v) for v in values):
        raise ValueError('invalid ability')
    market = stage2.market_probs(quote, names)
    f = dict(zip(names, map(float, model_probability.win_probs(values, CALIBRATION_BETA_WIN))))
    combined = stage2.combine(f, market, ALPHA, BETA)
    return {'f': f, 'pi': market, 'p': combined,
            'ranking': sorted(names, key=lambda n: -combined[n])}


def enabled():
    import json
    from pathlib import Path
    try:
        config = json.loads((Path(__file__).resolve().parent.parent / 'resources' / 'au_benter_ranking.json').read_text())
        return config.get('enabled') is True
    except (OSError, ValueError, AttributeError):
        return False


def resolve(meeting, race, original, now, *, log_root=None):
    """Seal one immutable decision per race; existing entries are never changed."""
    import fcntl
    import json
    import os
    import re
    import tempfile
    from pathlib import Path
    from au_bsp import LOG_ROOT

    meeting = Path(meeting)
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-\d+', meeting.name)
    if not match or now.tzinfo is None:
        return None
    day, venue = match.groups()
    if now.astimezone(stage2.SYD).date().isoformat() != day:
        return None
    path = meeting / 'Benter_Ranking_Lock.json'
    # A separate stable inode serialises read/append/replace across concurrent runs.
    with (meeting / '.Benter_Ranking_Lock.guard').open('a') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, list):
                raise ValueError('invalid Benter ranking lock')
        else:
            data = []
        existing = [r for r in data if str(r['race']) == str(race)]
        if len(existing) > 1:
            raise ValueError('duplicate Benter race lock')
        if existing:
            return existing[0]
        record = {'race': str(race), 'status': 'no_quote', 'decided_at': now.isoformat(),
                  'original_ranking': [str(x['horse_number']) for x in original]}
        try:
            cats = stage2._read_rows(Path(log_root or LOG_ROOT) / day / 'catalogue.jsonl')
            start = stage2.sb_race_start(cats, day, venue, race)
            evidence = stage2.load_sb_evidence(meeting / 'Odds.json')
            doc = evidence['document']
            if doc.get('date') != day or stage2.normalise_name(str(doc.get('venue') or '')) != stage2.normalise_name(venue):
                raise ValueError('odds meeting mismatch')
            quote = stage2.select_sb_quote(evidence, race_start=start, meeting_day=day, now=now)
            if quote is None:
                raise ValueError('no eligible quote')
            runners = quote['races'][str(race)]
            abilities = {str(x['horse_number']): float(x['ability_score']) for x in original}
            result = calculate(abilities, runners)
            record.update(status='locked', captured_at=quote['captured_at'].isoformat(),
                          odds_sha256=evidence['sha256'], snapshot_sha256=quote['sb_snapshot_sha256'],
                          alpha=ALPHA, beta=BETA, calibration_beta_win=CALIBRATION_BETA_WIN,
                          **result)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass
        data.append(record)
        fd, name = tempfile.mkstemp(prefix='.benter-', dir=meeting)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
                out.write('\n')
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return record
