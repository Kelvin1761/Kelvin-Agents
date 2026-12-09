"""Closed AU cohort definitions, derived only from a selected pre-race Logic snapshot."""
import math
import re

ATOMS = ('career:初出', 'career:一至兩仗', 'source:騎師 fallback',
         'source:段速缺失', 'pace:官方同自家走位相差≥4')


def atom_value(horse, race, atom):
    if atom not in ATOMS:
        raise ValueError('unknown atom')
    if atom.startswith('career:'):
        # The engine defaults unparseable career records to zero; require the
        # original record as corroboration, so missing data cannot mean debut.
        record = (horse.get('_data') or {}).get('career_record_line')
        match = re.match(r'^\s*(\d+)\s*(?::|$)', record) if isinstance(record, str) else None
        count = horse.get('career_race_starts')
        if not match or type(count) is not int or count < 0 or int(match.group(1)) != count:
            return None
        return count == 0 if atom == 'career:初出' else 1 <= count <= 2
    if atom.startswith('source:'):
        auto = horse.get('python_auto') or {}
        sources = auto.get('score_provenance') or {}
        states = auto.get('feature_evidence_state') or {}
        if atom == 'source:騎師 fallback':
            source = sources.get('jockey_score')
            state = states.get('jockey_score')
            if not isinstance(source, str) or not source or state not in ('observed', 'fallback', 'missing'):
                return None
            return 'fallback' in source or source == 'missing_neutral' or state in ('fallback', 'missing')
        # Evidence states are observed/fallback/missing/derived, not "ok".
        keys = ('sectional_score', 'pace_figure_score')
        if any(not isinstance(sources.get(k), str) or not sources[k] or
               states.get(k) not in ('observed', 'fallback', 'missing', 'derived') for k in keys):
            return None
        return any('fallback' in sources[k] or sources[k] == 'missing_neutral' or
                   states[k] in ('fallback', 'missing') for k in keys)
    speed = race.get('speed_map') or {}
    number = horse.get('horse_number')
    if type(number) not in (int, str) or not str(number).isdigit():
        return None
    maps = [speed.get(k) for k in ('official_settle', 'our_settle')]
    if not all(isinstance(m, dict) for m in maps):
        return None
    values = [m.get(str(number)) for m in maps]
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in values):
        return None
    return abs(values[0] - values[1]) >= 4
