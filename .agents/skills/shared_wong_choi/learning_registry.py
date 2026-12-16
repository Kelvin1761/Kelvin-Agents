"""Explicit, immutable L4 arm registration; no tracker or ledger mutation."""
from __future__ import annotations
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import hypothesis_judge
import learning_arm_dsl as dsl
import learning_quota
import learning_proposer
import learning_split
import learning_power
import learning_signoff
import quarterly_screen as screen
from learning_chain import Chain, canonical, fsync_dir

SHA = re.compile(r'^[0-9a-f]{64}$')
SAFE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')


def registration_day(domain, instant):
    return instant.astimezone(screen.domain_zone(domain)).date()

def validate_proposal_split(candidate, root, domain, proposal_sha=None, *, obj=None):
    if domain in ('hkjc', 'nba') and (obj or {}).get('version') == 2:
        return None
    split_ref = candidate.get('split')
    try:
        split = learning_split.optional_split(root, domain)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError('proposal split unavailable or invalid') from exc
    if split_ref is None:
        if split is not None and proposal_sha in split.get('exempt_proposals', []):
            return None
        raise ValueError('proposal split required')
    if not isinstance(split_ref, dict) or split_ref.get('domain') != domain:
        raise ValueError('invalid proposal split')
    fields = set(split_ref)
    if fields == {'domain', 'keys_sha256', 'version', 'manifest_sha256'}:
        if type(split_ref['version']) is not int or split_ref['version'] < 1:
            raise ValueError('invalid proposal split')
        try:
            split = learning_split.read_split(root, domain, version=split_ref['version'])
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise ValueError('proposal split unavailable or invalid') from exc
        if split['manifest_sha256'] != split_ref['manifest_sha256']:
            raise ValueError('proposal split mismatch')
    elif fields == {'domain', 'keys_sha256'}:
        # Legacy references bind to the sole supported v1 split.
        if split is None:
            raise ValueError('proposal split mismatch')
    else:
        raise ValueError('invalid proposal split')
    if split['keys_sha256'] != split_ref['keys_sha256']:
        raise ValueError('proposal split mismatch')
    return split


def formal_proposal_path(proposal, root):
    proposal_path = Path(proposal).absolute()
    proposal_root = (root / 'learning' / 'proposals').absolute()
    try:
        relative = proposal_path.relative_to(proposal_root)
    except ValueError as exc:
        raise ValueError('proposal outside formal directory') from exc
    if any(part in ('.', '..') for part in relative.parts) or len(relative.parts) != 3:
        raise ValueError('invalid formal proposal path')
    for path in (proposal_root, proposal_root / relative.parts[0], proposal_root / relative.parts[0] / relative.parts[1], proposal_path, proposal_path.with_suffix('.sha256')):
        if path.is_symlink(): raise ValueError('proposal symlink rejected')
    if not proposal_path.resolve().is_relative_to(proposal_root.resolve()): raise ValueError('proposal outside formal directory')
    return proposal_path, relative


def verify_au_frozen(root, arm_id, obj, power, signoff, metadata, hypothesis_born):
    """AU arms must carry write-once frozen weights fitted on this proposal's dev copy,
    for exactly the compiled term, before the fit cutoff, signed by Sol (SL-PR3c-1)."""
    frozen = power.get('frozen')
    if not isinstance(frozen, dict) or frozen.get('status') != 'sealed' or not isinstance(frozen.get('sha256'), str) or not SHA.fullmatch(frozen['sha256']):
        raise ValueError('AU frozen weights missing')
    if signoff.get('frozen_sha256') != frozen['sha256']:
        raise ValueError('signoff not bound to frozen weights')
    module = learning_proposer._au_registered_arm()
    try:
        doc = module.load_frozen(root, arm_id, frozen['sha256'])
        compiled = module.compile_au_arm({'arm_id': arm_id, 'dsl': obj})
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError('AU frozen weights invalid: ' + str(exc)) from exc
    import math
    weights = doc.get('weights') if isinstance(doc, dict) else None
    fit = doc.get('fit') if isinstance(doc, dict) else None
    key = compiled.term.key
    if (doc.get('arm_id') != arm_id or doc.get('terms') != [compiled.term.__dict__] or not isinstance(weights, dict)
            or set(weights) != {key} or type(weights[key]) is not float or not math.isfinite(weights[key])
            or weights != frozen.get('weights') or not isinstance(fit, dict)
            or fit.get('devdata_sha256') != power.get('dev_corpus', {}).get('sha256')
            or fit.get('fit_cutoff') != metadata.get('fit_cutoff')
            or weights[key] * {'model_over': -1, 'model_under': 1}.get(obj['direction'], 0) <= 0):
        raise ValueError('AU frozen weights not bound to proposal')
    # Hypothesis born caps every fitted date (Sol r1): the hypothesis can only be
    # tested on data it has not seen, so no fitted race may be on/after its birth.
    try:
        limit = date.fromisoformat(fit['limit_exclusive'])
        fit_max = date.fromisoformat(fit['max_date'])
        dev_max = date.fromisoformat(power['dev_corpus']['max_date'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('AU frozen fit window incomplete') from exc
    try:
        cutoff = date.fromisoformat(metadata['fit_cutoff'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('AU frozen fit window incomplete') from exc
    program = doc.get('program_sha256')
    # Do not trust the self-reported limit alone: the verified fit_cutoff, the dev
    # copy and the hypothesis birth all cap the fitted dates (Sol r2).
    if (fit_max >= limit or fit_max >= cutoff or fit_max > dev_max or fit_max >= hypothesis_born
            or dev_max >= hypothesis_born or limit > cutoff
            or fit.get('source') != 'prerace_snapshot'
            or not isinstance(fit.get('snapshot_sources_sha256'), str) or not SHA.fullmatch(fit['snapshot_sources_sha256'])
            or type(fit.get('snapshot_meetings')) is not int or fit['snapshot_meetings'] < 1
            or not isinstance(program, str) or not SHA.fullmatch(program) or program != frozen.get('program_sha256')):
        raise ValueError('AU frozen fit window or provenance invalid')


def verify_registered_frozen(root, manifest):
    """Re-check a registered AU manifest's frozen file on verify/retry/lookup."""
    obj = manifest.get('dsl') or {}
    if obj.get('domain') in ('hkjc', 'nba') and obj.get('version') == 2:
        if obj['domain'] == 'hkjc':
            import hkjc_registered_arm as hkarm
        else:
            import nba_registered_arm as hkarm
        learning_quota.validate_manifest_unit(manifest)
        power = manifest.get('power_report') or {}
        frozen = power.get('frozen') or {}
        if power.get('status') != 'dev_unavailable' or power.get('mode') != 'forward_blind' or frozen.get('status') != 'sealed' or (manifest.get('signoff') or {}).get('frozen_sha256') != frozen.get('sha256'):
            raise ValueError('registered HKJC treatment not sealed')
        treatment = hkarm.load_fixed(root, manifest['arm_id'], frozen.get('sha256'), obj['template_id'], frozen.get('delta_logit'))
        if obj['domain'] == 'nba' and (obj.get('cohort') != [treatment['atom']] or obj.get('direction') != treatment['direction'] or obj.get('ruler') != 'paired_log_loss' or obj.get('N') != 3205 or obj.get('min_days') != 30):
            raise ValueError('NBA manifest treatment mismatch')
        return
    if obj.get('domain') != 'au':
        return
    frozen = (manifest.get('power_report') or {}).get('frozen') or {}
    sha = frozen.get('sha256')
    if not isinstance(sha, str) or not SHA.fullmatch(sha) or (manifest.get('signoff') or {}).get('frozen_sha256') != sha:
        raise ValueError('registered AU arm lacks bound frozen weights')
    learning_proposer._au_registered_arm().load_frozen(root, manifest['arm_id'], sha)


def register(obj, hypothesis_id, package, *, proposal, root=None, now=None):
    if obj.get('domain') == 'au' and (not isinstance(package, dict) or
            not isinstance(package.get('metadata'), dict) or
            package['metadata'].get('sample_unit') != learning_proposer.RULES['au']['sample_unit']):
        raise ValueError('AU sample unit must be race; re-sign the proposal')
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    proposal_path, relative = formal_proposal_path(proposal, root)
    chain = Chain(root, 'registrations')
    with chain.locked():
        learning_signoff.verify_bundle(root, proposal_path, package.get('signoff', {}), package.get('bundle_sha256'))
        rows = chain.verify(repair_head=True)
        arm_id = package.get('metadata', {}).get('arm_id') if isinstance(package, dict) and isinstance(package.get('metadata'), dict) else None
        registered = [r for r in rows if r.get('arm_id') == arm_id]
        if registered:
            if len(registered) != 1 or not isinstance(arm_id, str) or not SAFE.fullmatch(arm_id):
                raise ValueError('duplicate or invalid arm ID')
            sha = registered[0].get('manifest_sha256')
            if not isinstance(sha, str) or not SHA.fullmatch(sha): raise ValueError('invalid manifest hash')
            folder = root / 'learning' / 'arms' / arm_id
            files = list(folder.glob('*.json'))
            if len(files) != 1 or files[0].name != sha + '.json' or hashlib.sha256(files[0].read_bytes()).hexdigest() != sha:
                raise ValueError('registered manifest missing or hash mismatch')
            prior = dsl.load_dsl_json(files[0].read_text())
            verify_registered_frozen(root, prior)
            learning_quota.validate_manifest_unit(prior)
            if relative.parts != (prior['quarter'], prior['dsl']['domain'], arm_id + '.json'): raise ValueError('invalid formal proposal path')
            meta = package.get('metadata', {})
            if (prior.get('dsl') != obj or prior.get('hypothesis_id') != hypothesis_id or
                prior.get('signoff') != package.get('signoff') or
                prior.get('signoff_bundle_sha256') != package.get('bundle_sha256') or
                any(prior.get(k) != v for k, v in meta.items()) or
                set(meta) != {'arm_id', 'baseline', 'source_atomic_sha256', 'fit_cutoff', 'sample_unit', 'ordering', 'cutoff_rule'} or
                prior.get('proposal_sha256') != learning_proposer.proposal_digest(proposal)):
                raise ValueError('arm ID conflict')
            validate_proposal_split(dsl.load_dsl_json(proposal_path.read_text(encoding='utf-8')), root, obj['domain'], learning_proposer.proposal_digest(proposal_path), obj=obj)
            # A retry must not report success while the quota ledger is inconsistent (Sol r6).
            learning_quota.reconcile(root, rows)
            return sha
        return _register_locked(obj, hypothesis_id, package, proposal=proposal, root=root, now=now, chain=chain, rows=rows)

def family_closed_path(root, family_id):
    if not isinstance(family_id, str) or not dsl.FAMILY_PATTERN.fullmatch(family_id):
        raise ValueError('invalid family id')
    return Path(root) / 'learning' / 'family_closed' / (family_id + '.json')


def read_family_closure(root, family_id):
    path = family_closed_path(root, family_id)
    if path.is_symlink():
        raise ValueError('family closure symlink rejected')
    return json.loads(path.read_text()) if path.exists() else None


def registration_seq(root):
    """登記鏈而家幾長（鎖內驗過）；截冊前後用嚟核對有冇新登記插隊。"""
    chain = Chain(Path(root), 'registrations')
    with chain.locked():
        return len(chain.verify())


def _row_family(root, row):
    """登記紀錄屬邊個家族：新紀錄寫喺鏈；舊紀錄冇就讀 manifest，而且要核 SHA。讀唔到 = 拋錯（唔估）。"""
    if isinstance(row.get('family_id'), str):
        return row['family_id']
    arm_id, sha = row.get('arm_id'), row.get('manifest_sha256')
    if not isinstance(arm_id, str) or not SAFE.fullmatch(arm_id) or not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError('invalid registration row')
    path = Path(root) / 'learning' / 'arms' / arm_id / (sha + '.json')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError('manifest hash mismatch: ' + arm_id)
    fam = json.loads(raw).get('family_id')
    if not isinstance(fam, str):
        raise ValueError('manifest family missing: ' + arm_id)
    return fam


def _family_member_ids(root, rows, family_id):
    return sorted(row['arm_id'] for row in rows
                  if row.get('event') == 'register' and _row_family(root, row) == family_id)


def family_members(root, family_id):
    """鏈上本家族全體登記 arm（包括之後被隔離嘅）；同 close_family 鎖內比對用同一個定義（Sol r12）。"""
    root = Path(root)
    chain = Chain(root, 'registrations')
    with chain.locked():
        return _family_member_ids(root, chain.verify(), family_id)


def run_if_family_unchanged(root, family_id, expect_members, fn):
    """喺登記鏈鎖入面核對本家族全體 == expect_members，一樣先行 fn()（例如盲封到期），回 True；
    唔一樣就乜都唔做、回 False，叫 caller 重讀重驗（Sol r14：封嘢之前唔准漏咗未檢查嘅新成員）。"""
    root = Path(root)
    chain = Chain(root, 'registrations')
    with chain.locked():
        if _family_member_ids(root, chain.verify(), family_id) != sorted(expect_members):
            return False
        fn()
        return True


def close_family(root, family_id, now=None, *, expect_seq=None, expect_members=None):
    """截冊（SL-PR3c-2）：喺登記鏈同一把鎖入面封存一次「呢個家族唔再收新登記」，連埋截冊嗰刻
    已登記嘅成員清單（家族由鏈紀錄讀，舊紀錄核 manifest SHA；任何一筆讀唔到就唔截，拋錯）。
    expect_seq：調用者睇過嘅鏈長度；鎖內發現有新登記插隊就唔截、回 None，等下次重查（Sol r2）。
    expect_members：調用者睇過嘅本家族全體登記（`family_members()`，包括被隔離）；鎖內本家族成員唔同就唔截、回 None（無關家族登記唔影響；Sol r11）。
    判決只用呢份清單；之後 register() 一律拒收同家族新 arm。已封就原樣回。"""
    root = Path(root)
    path = family_closed_path(root, family_id)
    chain = Chain(root, 'registrations')
    with chain.locked():
        rows = chain.verify()
        existing = read_family_closure(root, family_id)
        if existing is not None:
            return existing
        if expect_seq is not None and len(rows) != expect_seq:
            return None
        members = _family_member_ids(root, rows, family_id)
        if expect_members is not None and members != sorted(expect_members):
            return None
        doc = {'family_id': family_id, 'closed_at': (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
               'chain_seq': len(rows), 'members': members}
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.closure-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as handle:
                handle.write(canonical(doc) + '\n')
                handle.flush()
                os.fsync(handle.fileno())
            os.link(tmp, path)
        finally:
            os.unlink(tmp)
        fsync_dir(path.parent)
        return doc


def superseded_registrations(root, rows, obj, hypothesis_id, quarter):
    """Only a final, family-bound verdict permits a later registration."""
    previous = []
    identity = dsl.mechanism_key(obj['domain'], obj['cohort'], obj['direction'])
    for row in rows:
        arm, sha = row.get('arm_id'), row.get('manifest_sha256')
        if not isinstance(arm, str) or not SAFE.fullmatch(arm) or not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise ValueError('invalid registration row')
        path = root / 'learning' / 'arms' / arm / (sha + '.json')
        if path.is_symlink(): raise ValueError('manifest symlink rejected')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha: raise ValueError('manifest hash mismatch')
        prior = dsl.load_dsl_json(raw.decode())
        learning_quota.validate_manifest_unit(prior)
        old = prior['dsl']
        same = prior.get('hypothesis_id') == hypothesis_id or dsl.mechanism_key(old['domain'], old['cohort'], old['direction']) == identity
        if not same: continue
        old_quarter = prior.get('quarter')
        if not isinstance(old_quarter, str) or not re.fullmatch(r'\d{4}Q[1-4]', old_quarter):
            raise ValueError('invalid prior quarter')
        if old_quarter >= quarter: raise ValueError('canonical identity already registered or quarter not later')
        family = prior['family_id']
        if not dsl.FAMILY_PATTERN.fullmatch(family): raise ValueError('invalid family id')
        verdict_path = root / 'forward_verdicts' / ('learning-' + family + '.json')
        if verdict_path.is_symlink() or not verdict_path.is_file():
            raise ValueError('previous registration has no frozen verdict')
        verdict = dsl.load_dsl_json(verdict_path.read_text())
        entry = verdict.get('arms', {}).get(arm, {})
        if (verdict.get('family') != family or verdict.get('family_sha256') != prior.get('family_digest')
                or entry.get('frozen_sha256') != (prior.get('power_report', {}).get('frozen') or {}).get('sha256')
                or not entry.get('frozen_sha256')
                or (entry.get('evaluation') or {}).get('verdict') not in ('PASS', 'FAIL', 'UNDETERMINED')):
            raise ValueError('previous frozen verdict invalid')
        previous.append({'arm_id': arm, 'manifest_sha256': sha})
    return previous


def _register_locked(obj, hypothesis_id, package, *, proposal, root, now, chain, rows):
    if read_family_closure(root, obj.get('family')) is not None:
        raise ValueError('family closed: registration window ended')
    now = now or datetime.now(timezone.utc)
    today = registration_day(obj['domain'], now)
    # read_family and validate_dsl currently obtain the root through this function.
    old = dsl.control_root
    try:
        dsl.control_root = lambda: root
        ok, errors = dsl.validate_dsl(obj, registered_on=today, families=None)
        if not ok: raise ValueError('invalid DSL: ' + ', '.join(errors))
        family = dsl.read_family(obj['family'], obj['domain'], today)
    finally:
        dsl.control_root = old
    entries = [dsl.load_dsl_json(line) for line in (root / 'learning' / 'hypotheses.jsonl').read_text().splitlines() if line.strip()]
    matches = [h for h in entries if h.get('id') == hypothesis_id]
    if len(matches) != 1: raise ValueError('hypothesis missing or duplicated')
    h = matches[0]
    if h.get('state') in ('pending_review', 'pending_pack'):
        raise ValueError('hypothesis pending review')
    if any(h.get(k) != obj[k] for k in ('domain', 'cohort', 'direction')): raise ValueError('hypothesis mechanism mismatch')
    born = date.fromisoformat(h['born'])
    if born > today: raise ValueError('hypothesis born in future')
    if not isinstance(package, dict): raise ValueError('invalid registration package')
    signoff = package.get('signoff')
    signoff_keys = {'provenance', 'reviewer_model', 'review_sha256', 'verdict', 'signed_at', 'proposal_sha256', 'power_result_sha256'}
    if obj.get('domain') == 'au' or (obj.get('domain') in ('hkjc', 'nba') and obj.get('version') == 2): signoff_keys = signoff_keys | {'frozen_sha256'}   # SL-PR3c-1: Sol signs the frozen weights too
    if not isinstance(signoff, dict) or set(signoff) != signoff_keys or signoff['verdict'] != 'SHIP' or not isinstance(signoff['reviewer_model'], str) or not re.search(r'(?i)(?:^|[-_ ])sol(?:$|[-_ ])', signoff['reviewer_model']) or not isinstance(signoff['review_sha256'], str) or not SHA.fullmatch(signoff['review_sha256']):
        raise ValueError('invalid SHIP signoff')
    signed = dsl._utc(signoff['signed_at'])
    if signed > now.astimezone(timezone.utc): raise ValueError('future signoff')
    metadata = package.get('metadata')
    required = {'arm_id', 'baseline', 'source_atomic_sha256', 'fit_cutoff', 'sample_unit', 'ordering', 'cutoff_rule'}
    if not isinstance(metadata, dict) or set(metadata) != required or any(not isinstance(metadata[k], str) or not metadata[k].strip() for k in required): raise ValueError('missing registration metadata')
    arm_id = metadata['arm_id']
    if not SAFE.fullmatch(arm_id) or not SHA.fullmatch(metadata['source_atomic_sha256']): raise ValueError('invalid arm ID or source hash')
    if metadata['source_atomic_sha256'] != hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(): raise ValueError('atomic catalogue hash mismatch')
    proposal_path, relative = formal_proposal_path(proposal, root)
    raw_proposal = proposal_path.read_bytes()
    proposal_sha = learning_proposer.proposal_digest(proposal)
    if hashlib.sha256(raw_proposal).hexdigest() != proposal_sha: raise ValueError('proposal changed while reading')
    candidate = dsl.load_dsl_json(raw_proposal.decode('utf-8'))
    if candidate.get('proposal_sha256') != learning_proposer.content_digest(candidate): raise ValueError('proposal content digest mismatch')
    proposal_time = dsl._utc(candidate['born'])
    if signed < proposal_time: raise ValueError('signoff before proposal born')
    proposal_born = registration_day(obj['domain'], proposal_time)
    if proposal_born > today or date.fromisoformat(metadata['fit_cutoff']) != proposal_born - timedelta(days=1): raise ValueError('invalid proposal fit cutoff')
    quarter = candidate.get('quarter')
    start, end = screen.quarter_bounds(quarter)
    if relative.parts != (quarter, obj['domain'], arm_id + '.json'): raise ValueError('invalid formal proposal path')
    required_candidate = {'arm_id', 'domain', 'quarter', 'born', 'dsl', 'metadata', 'status', 'power', 'screen_sha256', 'proposal_sha256'}
    hk_blind = obj['domain'] == 'hkjc' and obj.get('version') == 2
    blind = obj['domain'] in ('hkjc', 'nba') and obj.get('version') == 2
    allowed = required_candidate | ({'prob_mapping'} if hk_blind else set())
    if set(candidate) not in (allowed, allowed | {'split'}): raise ValueError('invalid proposer schema; needs_resign' if hk_blind else 'invalid proposer schema')
    if hk_blind:
        learning_proposer.validate_hkjc_prob_mapping(candidate['prob_mapping'], candidate['born'])
    split = validate_proposal_split(candidate, root, obj['domain'], proposal_sha, obj=obj)
    if today < end + timedelta(days=7): raise ValueError('screen not yet due')
    screen_path = root / 'learning' / 'screens' / quarter / (obj['domain'] + '.json')
    screen_raw = screen_path.read_bytes()
    screened = dsl.load_dsl_json(screen_raw.decode('utf-8'))
    if (hashlib.sha256(screen_raw).hexdigest() != candidate.get('screen_sha256') or
        screened.get('exploratory') is not False or screened.get('presealed') is not True or
        screened.get('domain') != obj['domain'] or screened.get('quarter') != quarter or screened.get('family') != family):
        raise ValueError('screen digest or identity mismatch')
    if not dsl._utc(screened['generated_at']) <= proposal_time <= now.astimezone(timezone.utc): raise ValueError('invalid proposal chronology')
    member = json.loads(json.dumps(dsl.mechanism_key(obj['domain'], obj['cohort'], obj['direction'])))
    if not any(n.get('member') == member and n.get('nomination') == 'candidate' for n in screened.get('nominations', [])):
        raise ValueError('screen candidate missing')
    if (candidate.get('dsl') != obj or candidate.get('domain') != obj['domain'] or
        candidate.get('arm_id') != arm_id or candidate.get('metadata') != metadata or
        candidate.get('status') != ('dev_unavailable' if blind else 'power_ok') or not isinstance(candidate.get('power'), dict) or candidate['power'].get('status') != ('dev_unavailable' if blind else 'power_ok')):
        raise ValueError('proposal mismatch or power not ok')
    power = candidate['power']
    if blind:
        if hk_blind:
            import hkjc_registered_arm as hkarm
        else:
            import nba_registered_arm as hkarm
        if obj.get('sample_unit') != learning_proposer.RULES[obj['domain']]['sample_unit'] or metadata['sample_unit'] != obj['sample_unit']:
            raise ValueError('invalid HKJC sample unit')
        frozen = power.get('frozen') or {}
        if set(power) != {'status', 'mode', 'result_sha256', 'frozen'} or power['mode'] != 'forward_blind' or set(frozen) != {'status', 'sha256', 'delta_logit'} or frozen['status'] != 'sealed':
            raise ValueError('invalid HKJC blind power or frozen treatment')
        result_path = root / 'learning' / 'power' / arm_id / 'result.json'
        if any(p.is_symlink() for p in (result_path, result_path.parent, result_path.parent.parent)):
            raise ValueError('power result symlink rejected')
        raw = result_path.read_bytes()
        if (dsl.load_dsl_json(raw.decode()) != {'status': 'dev_unavailable', 'mode': 'forward_blind'}
                or hashlib.sha256(raw).hexdigest() != power['result_sha256']
                or signoff['power_result_sha256'] != power['result_sha256']
                or signoff['proposal_sha256'] != proposal_sha or signoff['frozen_sha256'] != frozen['sha256']):
            raise ValueError('HKJC signoff or power mismatch')
        hkarm.load_fixed(root, arm_id, frozen['sha256'], obj['template_id'], frozen['delta_logit'])
    else:
        # Hashes and independent recomputation guard accidents and AI errors; a malicious
        # actor with write access can forge all artifacts and is outside this threat model.
        result_path = root / 'learning' / 'power' / arm_id / 'result.json'
        try:
            if any(p.is_symlink() for p in (result_path, result_path.parent, result_path.parent.parent)):
                raise ValueError('power result symlink rejected')
            result_raw = result_path.read_bytes()
            result_sha = hashlib.sha256(result_raw).hexdigest()
            result_doc = dsl.load_dsl_json(result_raw.decode('utf-8'))
            if not isinstance(result_doc, dict) or set(result_doc) != {'arm_id', 'domain', 'gap_pp', 'coverage', 'dev_corpus_sha256', 'runs'}:
                raise ValueError('invalid power result')
            count, rate = learning_power.summarize_runs(result_doc['runs'])
        except (OSError, KeyError, TypeError) as exc:
            raise ValueError('missing or invalid power result') from exc
        if (power.get('result_sha256') != result_sha or signoff.get('power_result_sha256') != result_sha
                or signoff.get('proposal_sha256') != proposal_sha):
            raise ValueError('signoff or power result digest mismatch')
        if count != power.get('seeds') or rate != power.get('pass_rate') or rate < .8:
            raise ValueError('power result mismatch')
        if (result_doc['arm_id'] != arm_id or result_doc['domain'] != obj['domain'] or
                result_doc['gap_pp'] != power.get('gap_pp') or result_doc['coverage'] != power.get('coverage') or
                not isinstance(power.get('dev_corpus'), dict) or result_doc['dev_corpus_sha256'] != power['dev_corpus'].get('sha256')):
            raise ValueError('power result not bound to proposal inputs')
        if obj['domain'] == 'au':
            verify_au_frozen(root, arm_id, obj, power, signoff, metadata, born)
        baseline = power.get('baseline')
        import math
        if (type(power.get('pass_rate')) not in (int, float) or not math.isfinite(power['pass_rate']) or not .8 <= power['pass_rate'] <= 1 or
            type(power.get('coverage')) not in (int, float) or not math.isfinite(power['coverage']) or not 0 < power['coverage'] < .5 or
            type(power.get('gap_pp')) not in (int, float) or not math.isfinite(power['gap_pp']) or not 0 < power['gap_pp'] < 50 or
            type(power.get('seeds')) is not int or power['seeds'] < 100 or power.get('window') != 'dev' or not isinstance(baseline, dict) or
            not isinstance(baseline.get('sha256'), str) or not SHA.fullmatch(baseline['sha256'])):
            raise ValueError('incomplete power evidence')
        try:
            if date.fromisoformat(baseline['window_end']) >= start: raise ValueError('baseline window not prequarter')
        except (KeyError, TypeError) as exc: raise ValueError('incomplete power baseline') from exc
        try:
            config = dsl.load_dsl_json((root / 'learning' / 'power_config.json').read_text())[obj['domain']]
            base_path = Path(baseline['path'])
            if split is not None:
                version = learning_split.split_version(root, obj['domain'], split)
                records, actual_sha = learning_split.read_dev(root, obj['domain'], with_digest=True, version=version)
                raw_base = learning_split.dev_baseline(records, obj['domain'])
                if base_path.resolve() != learning_split.dev_path(root, obj['domain'], version).resolve():
                    raise ValueError('baseline must be the sealed dev file')
            else:
                raw_base = base_path.read_bytes()
                actual_sha = hashlib.sha256(raw_base).hexdigest()
            if (metadata['baseline'] != baseline['path'] or actual_sha != baseline['sha256'] or
                (split is None and (str(base_path.resolve()) != str(Path(config['base']).resolve()) or baseline['sha256'] != config['sha256']))):
                raise ValueError('baseline artifact mismatch')
            expected_window = learning_proposer.window_details(raw_base, obj['domain'], baseline['window_end'] if split is not None else config.get('window_end'), split=split)
            if any(k not in baseline or baseline[k] != v for k, v in expected_window.items()):
                raise ValueError('baseline window mismatch')
            dev = power['dev_corpus']
            dev_path = proposal_path.with_suffix('.devdata')
            if dev_path.is_symlink() or Path(dev['path']).resolve() != dev_path.resolve(): raise ValueError('dev corpus path mismatch')
            raw_dev = dev_path.read_bytes()
            expected, info = learning_proposer.dev_snapshot(raw_base, obj['domain'], baseline['window_end'], split=split)
            if (raw_dev != expected or hashlib.sha256(raw_dev).hexdigest() != dev['sha256'] or
                any(dev.get(k) != v for k, v in info.items())): raise ValueError('dev corpus mismatch')
        except (KeyError, TypeError, OSError) as exc:
            raise ValueError('incomplete power evidence') from exc
    content = {'proposal_sha256': proposal_sha, 'quarter': quarter, 'dsl': obj, 'hypothesis_id': hypothesis_id, 'born': born.isoformat(), 'family_id': obj['family'], 'family_digest': family['sha256'], 'baseline': metadata['baseline'], 'template': obj['template_id'], 'ruler': obj['ruler'], 'params': obj['params'], 'source_atomic_sha256': metadata['source_atomic_sha256'], 'fit_cutoff': metadata['fit_cutoff'], 'sample_unit': metadata['sample_unit'], 'ordering': metadata['ordering'], 'cutoff_rule': metadata['cutoff_rule'], 'power_report': candidate['power'], 'signoff': signoff, 'signoff_bundle_sha256': package.get('bundle_sha256'), 'arm_id': arm_id}
    previous = superseded_registrations(root, rows, obj, hypothesis_id, quarter)
    if previous:
        content['supersedes'] = previous
    learning_quota.reconcile(root, rows)
    registered = [r for r in rows if r.get('arm_id') == arm_id]
    if len(registered) > 1: raise ValueError('duplicate arm ID')
    folder = root / 'learning' / 'arms' / arm_id
    existing = list(folder.glob('*.json')) if folder.exists() else []
    if hk_blind:
        content['prob_mapping'] = candidate['prob_mapping']
    if registered and not existing: raise ValueError('registered manifest missing')
    if existing:
        if len(existing) != 1: raise ValueError('conflicting arm manifests')
        raw = existing[0].read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if sha != existing[0].stem: raise ValueError('manifest hash mismatch')
        prior = dsl.load_dsl_json(raw.decode())
        learning_quota.validate_manifest_unit(prior)
        registered_at = prior.pop('registered_at', None)
        if prior != content or not registered_at: raise ValueError('arm ID conflict')
        if registered:
            if registered[0].get('manifest_sha256') != sha: raise ValueError('arm ID conflict')
            return sha
    else:
        registered_at = now.astimezone(timezone.utc).isoformat()
        content['registered_at'] = registered_at
        raw = canonical(content).encode()
        sha = hashlib.sha256(raw).hexdigest()
        content.pop('registered_at')
    # Recheck the L3 ceiling at the point of granting a new registration.
    current_entries = [dsl.load_dsl_json(line) for line in (root / 'learning' / 'hypotheses.jsonl').read_text().splitlines() if line.strip()]
    watching = sum(1 for row in current_entries if row.get('domain') == obj['domain'] and hypothesis_judge._effective_state(row) == 'watching')
    if watching >= 10: raise ValueError('l3_full')
    folder.mkdir(parents=True, exist_ok=True)
    month = learning_quota.registration_month(obj['domain'], dsl._utc(registered_at))
    learning_quota.reserve(root, month, obj['domain'], arm_id, sha, registered_at)
    try:
        if existing:
            for directory in (folder, folder.parent, folder.parent.parent, root): fsync_dir(directory)
            chain.append(rows, {'event': 'register', 'arm_id': arm_id, 'manifest_sha256': sha, 'at': registered_at, 'family_id': obj['family']})
        else:
            content['registered_at'] = registered_at
            _write_registration(folder, root, chain, rows, content, sha, raw)
        learning_quota.commit(root, month, obj['domain'], arm_id, sha)
        return sha
    except BaseException:
        # Release only when verified chain evidence proves no registration.
        # If verification/repair fails, retain pending for manual recovery.
        try:
            recovered = chain.verify(repair_head=True)
        except Exception:
            raise
        learning_quota.reconcile(root, recovered)
        raise

def _write_registration(folder, root, chain, rows, content, sha, raw):
        arm_id = content['arm_id']
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.manifest-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw); f.flush(); os.fsync(f.fileno())
            os.link(tmp, folder / (sha + '.json'))
            for directory in (folder, folder.parent, folder.parent.parent, root): fsync_dir(directory)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        chain.append(rows, {'event': 'register', 'arm_id': arm_id, 'manifest_sha256': sha, 'at': content['registered_at'], 'family_id': content['family_id']})
        return sha

def verify(root=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    chain = Chain(root, 'registrations')
    with chain.locked():
        rows = chain.verify(repair_head=True)
        learning_quota.reconcile(root, rows)
        seen = set()
        for row in rows:
            arm, sha = row.get('arm_id'), row.get('manifest_sha256')
            if not isinstance(arm, str) or not SAFE.fullmatch(arm) or not isinstance(sha, str) or not SHA.fullmatch(sha) or arm in seen or row.get('event') != 'register': raise ValueError('invalid registration event')
            seen.add(arm)
            folder = root / 'learning' / 'arms' / arm
            files = list(folder.glob('*.json'))
            if len(files) != 1 or files[0].name != sha + '.json' or hashlib.sha256(files[0].read_bytes()).hexdigest() != sha: raise ValueError('manifest hash mismatch or conflict')
            manifest = dsl.load_dsl_json(files[0].read_text())
            learning_quota.validate_manifest_unit(manifest)
            verify_registered_frozen(root, manifest)
        return rows

def lookup(arm_id, root=None):
    """Find a sealed registration without writing or repairing state."""
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    if not isinstance(arm_id, str) or not SAFE.fullmatch(arm_id): raise ValueError('invalid arm ID')
    rows = Chain(root, 'registrations').verify()
    matches = [row for row in rows if row.get('arm_id') == arm_id]
    if not matches: return None
    if len(matches) != 1: raise ValueError('duplicate arm ID')
    sha = matches[0].get('manifest_sha256')
    if not isinstance(sha, str) or not SHA.fullmatch(sha): raise ValueError('invalid manifest hash')
    folder = root / 'learning' / 'arms' / arm_id
    files = list(folder.glob('*.json'))
    if len(files) != 1 or files[0].name != sha + '.json' or hashlib.sha256(files[0].read_bytes()).hexdigest() != sha:
        raise ValueError('manifest hash mismatch or conflict')
    manifest = dsl.load_dsl_json(files[0].read_text())
    learning_quota.validate_manifest_unit(manifest)
    verify_registered_frozen(root, manifest)
    return sha

def orphan_reservations(root=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    registered = set()
    for row in verify(root):
        manifest = dsl.load_dsl_json((root / 'learning' / 'arms' / row['arm_id'] / (row['manifest_sha256'] + '.json')).read_text())
        month = learning_quota.registration_month(manifest['dsl']['domain'], dsl._utc(manifest['registered_at']))
        registered.add((manifest['dsl']['domain'], month, row['arm_id'], row['manifest_sha256']))
    return [s for s in learning_quota.slots(root) if (s['domain'], s['month'], s['arm_id'], s['manifest_sha256']) not in registered]

def main():
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest='command', required=True)
    reg = sub.add_parser('register'); reg.add_argument('--dsl', required=True); reg.add_argument('--hypothesis', required=True); reg.add_argument('--signoff', required=True); reg.add_argument('--proposal', required=True)
    sub.add_parser('verify'); sub.add_parser('list')
    a = p.parse_args()
    if a.command == 'register': print(register(dsl.load_dsl_json(Path(a.dsl).read_text()), a.hypothesis, dsl.load_dsl_json(Path(a.signoff).read_text()), proposal=a.proposal))
    else: print(json.dumps({'registrations': verify(), 'orphan_reservations': orphan_reservations()}, ensure_ascii=False, indent=2))
if __name__ == '__main__': main()
