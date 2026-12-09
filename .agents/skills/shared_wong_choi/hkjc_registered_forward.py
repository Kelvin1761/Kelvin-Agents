"""Building blocks for HKJC registered forward sampling.

Incomplete: this module does not yet collect or seal samples and must not be
connected to a scheduler or used as a forward runner.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from datetime import date
from zoneinfo import ZoneInfo

_RACING = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
if str(_RACING) not in sys.path:
    sys.path.insert(0, str(_RACING))

from model_probability import win_probs


def paired_probabilities(rows, beta_win, delta_logit):
    """Compute paired A/B win probabilities for an already verified full field.

    The caller must validate registration, witness, atom and field completeness.
    """
    if (type(beta_win) not in (int, float) or not math.isfinite(beta_win) or beta_win <= 0
            or type(delta_logit) not in (int, float) or not math.isfinite(delta_logit)
            or delta_logit >= 0 or not isinstance(rows, list) or len(rows) < 2):
        raise ValueError('invalid treatment or field')
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid runner')
        number, raw, group = row.get('horse_no'), row.get('raw'), row.get('group')
        if (type(number) is not int or number < 1 or number in seen
                or type(raw) not in (int, float) or not math.isfinite(raw)
                or type(group) is not bool):
            raise ValueError('invalid or unpaired runner')
        seen.add(number)
    raw = [row['raw'] for row in rows]
    # Reuse the sole win-probability mapping. Adding delta/beta to raw is
    # algebraically identical to adding delta to the group's win logit.
    treated = [row['raw'] + (delta_logit / beta_win if row['group'] else 0)
               for row in rows]
    if any(not math.isfinite(value) for value in treated):
        raise ValueError('nonfinite treated score')
    a, b = win_probs(raw, beta_win), win_probs(treated, beta_win)
    if not all(math.isfinite(float(x)) for x in (*a, *b)):
        raise ValueError('nonfinite probability')
    return [{'horse_no': row['horse_no'], 'group': row['group'],
             'a': float(pa), 'b': float(pb)} for row, pa, pb in zip(rows, a, b)]


def registered(root=None):
    """Read verified HKJC v2 registrations; isolate invalid individual arms.

    A broken chain stops the entire source. Nothing in this function reads races.
    """
    import learning_arm_dsl as dsl
    import learning_proposer
    import learning_quota
    import learning_registry as registry
    from learning_chain import Chain
    from hypothesis_judge import control_root

    try:
        root = Path(root) if root is not None else Path(control_root())
        chain = Chain(root, 'registrations')
        arms, rejected = {}, []
        with chain.locked():
            rows = chain.verify()
            counts = {}
            for row in rows:
                aid = row.get('arm_id')
                if isinstance(aid, str):
                    counts[aid] = counts.get(aid, 0) + 1
            for row in rows:
                aid, sha = row.get('arm_id'), row.get('manifest_sha256')
                try:
                    if (row.get('event') != 'register' or not isinstance(aid, str)
                            or not registry.SAFE.fullmatch(aid) or counts[aid] != 1
                            or not isinstance(sha, str) or not registry.SHA.fullmatch(sha)):
                        raise ValueError('invalid or duplicate registration')
                    folder = root / 'learning' / 'arms' / aid
                    path = folder / (sha + '.json')
                    if any(p.is_symlink() for p in (folder.parent.parent, folder.parent, folder, path)):
                        raise ValueError('manifest symlink rejected')
                    if list(folder.glob('*.json')) != [path]:
                        raise ValueError('manifest missing or conflict')
                    raw = path.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != sha:
                        raise ValueError('manifest hash mismatch')
                    manifest = dsl.load_dsl_json(raw.decode('utf-8'))
                    if manifest.get('arm_id') != aid or manifest.get('registered_at') != row.get('at'):
                        raise ValueError('manifest registration mismatch')
                    if 'family_id' in row and row['family_id'] != manifest.get('family_id'):
                        raise ValueError('chain family differs from manifest')
                    obj = manifest.get('dsl') or {}
                    if obj.get('domain') != 'hkjc' or obj.get('version') != 2:
                        continue
                    learning_proposer.validate_hkjc_prob_mapping(manifest.get('prob_mapping'), manifest['born'])
                    learning_quota.validate_manifest_unit(manifest)
                    at = dsl._utc(manifest['registered_at'])
                    family = dsl.read_family(manifest.get('family_id'), 'hkjc', at.date(), root=root)
                    member = json.loads(json.dumps(dsl.mechanism_key('hkjc', obj['cohort'], obj['direction'])))
                    template = dsl.TEMPLATES.get(obj.get('template_id'), {})
                    if (not family or family['sha256'] != manifest.get('family_digest')
                            or obj.get('family') != manifest.get('family_id') or member not in family['members']
                            or obj.get('cohort') != [template.get('atom')]
                            or any(obj.get(k) != template.get(k) for k in ('domain', 'direction', 'ruler', 'N', 'min_days', 'params'))):
                        raise ValueError('invalid or changed family or template')
                    hk_day = at.astimezone(ZoneInfo('Asia/Hong_Kong')).date()
                    if (set(obj) != set(dsl.V2_FIELDS) or type(obj['version']) is not int
                            or date.fromisoformat(obj['end_date']) <= hk_day
                            or (template.get('min_quarter') and manifest['family_id'][-6:] < template['min_quarter'])):
                        raise ValueError('invalid HKJC v2 registration')
                    registry.verify_registered_frozen(root, manifest)
                    arms[aid] = {'manifest': manifest, 'manifest_sha256': sha, 'family': family}
                except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
                    rejected.append({'arm_id': aid, 'reason': str(exc)})
        return arms, rejected, None
    except Exception as exc:  # fail closed if chain or lock is unavailable
        return {}, [], f'{type(exc).__name__}: {exc}'
