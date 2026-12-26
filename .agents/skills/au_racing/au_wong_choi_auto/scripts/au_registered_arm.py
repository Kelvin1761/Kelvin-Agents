"""Strict mapping of supported learning manifests to AU shadow terms.

This module does not add arms to the runner or alter the static registry.
"""
from dataclasses import dataclass

from au_hypothesis_forward import Term


@dataclass(frozen=True)
class CompiledArm:
    arm_id: str
    term: Term
    same_mechanism_as: str


def mappable_templates():
    return ('days_ind', 'venue_poor', 'third_up', 'trip_cut')


def compile_au_arm(manifest):
    if not isinstance(manifest, dict):
        raise ValueError('manifest must be an object')
    obj = manifest.get('dsl')
    if not isinstance(obj, dict):
        raise ValueError('manifest DSL missing')
    if obj.get('domain') != 'au':
        raise ValueError('cross-domain template is not an AU arm')
    if obj.get('template_id') not in mappable_templates():
        raise ValueError('unsupported AU template: ' + str(obj.get('template_id')))
    cohort = obj.get('cohort')
    if not isinstance(cohort, list) or len(cohort) != 1:
        raise ValueError('exactly one cohort is required')
    mapping = {
        'days_ind': ('days:隔 36–89 日', 'model_over', Term('days36_89', 'ind', 'days_since_last', bin='隔 36–89 日'), 'EXP-20261201-07'),
        'venue_poor': ('venue:同場未上過名', 'model_over', Term('venue_poor', 'ind', 'venue_poor', '>=', 1.0), 'EXP-20261201-05'),
        'third_up': ('prep:休後第三仗', 'model_under', Term('third_up', 'ind', 'prep_runs', '==', 2.0), 'EXP-20261201-06'),
        'trip_cut': ('trip:大幅縮程', 'model_over', Term('trip_cut', 'ind', 'trip_cut', '>=', 1.0), 'EXP-20261201-08'),
    }
    atom, direction, term, shadow = mapping[obj['template_id']]
    if cohort != [atom] or obj.get('direction') != direction or obj.get('params') != {}:
        raise ValueError('invalid cohort, direction or params')
    arm_id = manifest.get('arm_id')
    from au_hypothesis_forward import ARMS
    if not isinstance(arm_id, str) or not arm_id or arm_id in ARMS:
        raise ValueError('new arm ID required; existing arms and verdicts cannot be reused')
    return CompiledArm(arm_id, term, shadow)



# ---------------------------------------------------------------- frozen weights (SL-PR3c-1)
# Fit once on prerace data only, seal write-once, never refit.
# The sealed dev-only corpus (.devdata) is used only as the meeting whitelist and
# date window; every fitted row (ability, term field, result) comes from the same
# prerace-snapshot path the shadow forward uses (F.collect_meeting), so fit and
# forward share one definition and no post-race rescoring enters the fit (Sol r1).
# Threat model: accidents and AI errors, not a writer forging files.
import hashlib
import json
import math
import os
import stat
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

import au_hypothesis_forward as F
import au_logloss_ruler as L

FIT_PROGRAM_FILES = (F.SKILLS / "shared_racing" / "scripts" / "engine_score.py", Path(__file__).resolve(), Path(F.__file__).resolve(), Path(L.__file__).resolve(),
                     Path(F.H1.__file__).resolve(),
                     # the reflector core H1._core() loads (snapshot selection, CSV/Logic readers)
                     F.SKILLS / "shared_racing" / "race_reflector" / "scripts" / "unified_reflector_core.py",
                     F.SKILLS / "shared_racing" / "scripts" / "sealed_snapshot.py")
FIT_SHAPE = "logit P(top3) = a + α·(ability−場均) + γ·log(3/max(N−3,1e-9)) + Σ β_k·term_k"


def program_sha256() -> str:
    digest = hashlib.sha256()
    for path in FIT_PROGRAM_FILES:
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def as_arm(compiled: CompiledArm) -> F.Arm:
    """A transient Arm so fit and forward share F.term_values (one definition)."""
    return F.Arm(compiled.arm_id, compiled.arm_id, "learning-registry", "", "", "9999-12-31", 60, 2000,
                 (compiled.term,))


def verify_snapshot_dir(folder: Path) -> str:
    """Every file in an immutable prediction snapshot must be listed in its
    manifest with a matching sha256 (and nothing unlisted may sit beside it).
    Returns the manifest's own sha256 for the fit's source record (Sol r2)."""
    folder = Path(folder)
    manifest_path = folder / "manifest.json"
    if folder.is_symlink() or manifest_path.is_symlink():
        raise ValueError("snapshot or manifest symlink rejected")
    if not manifest_path.resolve().is_relative_to(folder.resolve()):
        raise ValueError("manifest outside snapshot")
    raw = manifest_path.read_bytes()
    manifest = json.loads(raw)
    listed = {}
    for item in manifest.get("files") or []:
        name, sha = item.get("name"), item.get("sha256")
        if not isinstance(name, str) or "/" in name or not isinstance(sha, str) or name in listed:
            raise ValueError(f"invalid snapshot manifest entry in {folder.name}")
        listed[name] = sha
    present = {p.name for p in folder.iterdir() if p.name != "manifest.json"}
    if not listed or present != set(listed):
        raise ValueError(f"snapshot files differ from manifest in {folder.name}")
    for name, sha in listed.items():
        path = folder / name
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(f"snapshot file hash mismatch: {folder.name}/{name}")
    return hashlib.sha256(raw).hexdigest()


class PinnedSnapshotCore:
    """Delegates to the reflector core, but select_prerace_snapshot always returns
    the one snapshot already verified against its manifest."""

    def __init__(self, core, pinned, results=None, manifest_sha=None):
        self._core = core
        self._pinned = pinned
        self._results = results
        self._snapshot = Path(pinned[0])
        raw = (self._snapshot / "manifest.json").read_bytes()
        if manifest_sha is not None and hashlib.sha256(raw).hexdigest() != manifest_sha:
            raise ValueError("snapshot manifest changed")
        manifest = json.loads(raw)
        self._hashes = {item["name"]: item["sha256"] for item in manifest["files"]}

    def read_verified(self, snapshot, name):
        if Path(snapshot) != self._snapshot or name not in self._hashes or Path(name).name != name:
            return None
        path = self._snapshot / name
        if path.is_symlink():
            raise ValueError("snapshot file symlink rejected")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != self._hashes[name]:
            raise ValueError("snapshot file hash mismatch: " + name)
        return raw

    def find_existing_results_file(self, *_args, **_kwargs):
        return self._results

    def select_prerace_snapshot(self, *_args, **_kwargs):
        return self._pinned

    def __getattr__(self, name):
        return getattr(self._core, name)


def _safe_path(path, trusted_root):
    """Reject links in every component before resolving or reading a path."""
    path, trusted_root = Path(path), Path(trusted_root)
    if '..' in path.parts or '..' in trusted_root.parts:
        raise ValueError('parent traversal rejected')
    path, trusted_root = path.absolute(), trusted_root.absolute()
    for part in (path, *path.parents):
        try:
            mode = part.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise ValueError(f"symlink rejected: {part}")
    if not path.resolve().is_relative_to(trusted_root.resolve()):
        raise ValueError(f"path outside trusted root: {path}")
    return path


def snapshot_races(arm: F.Arm, meeting_names: list, sources=None) -> list:
    """Production collector: whitelisted meetings only, located by exact name under
    the AU corpus roots (no catalog scan, so nothing outside the dev window is read),
    each through F.collect_meeting (prerace snapshot created before cutoff)."""
    import sys
    sys.path.insert(0, str(F.SKILLS / "shared_racing" / "scripts"))
    from corpus_paths import corpus_roots
    import wongchoi_paths as paths
    au_root = _safe_path(paths.AU_RACING, paths.AU_RACING)
    # corpus_roots probes Archive, so check it before that probe can follow a link.
    for dirname in ("Archive",):
        _safe_path(au_root / dirname, au_root)
    roots = corpus_roots(au_root)
    roots = [_safe_path(base, au_root) for base in roots]
    core = F.H1._core()
    zero = {t.key: 0.0 for t in arm.terms}
    races = []
    def collect_one(folder, name):
        # The reflector reads manifests during selection, so validate all roots
        # and markers before giving it the meeting, not after it selects a file.
        allowed_roots = []
        for snap_name in core.SNAPSHOT_DIRS:
            _safe_path(folder / snap_name, au_root)
            _safe_path(paths.snapshot_offload_marker(folder, snap_name), au_root)
            local = folder / snap_name
            marker = paths.snapshot_offload_marker(folder, snap_name)
            if local.is_symlink() or marker.is_symlink():
                raise ValueError(f"snapshot path symlink rejected: {name}")
            target = local
            if not local.is_dir() and marker.is_file():
                try:
                    rel = paths.read_snapshot_offload_marker(marker)['archive_relpath']
                    if rel != (Path('au') / name / snap_name).as_posix():
                        raise ValueError('offload target does not match meeting')
                    archive_root = Path(paths.SNAPSHOT_ARCHIVE_ROOT)
                    target = _safe_path(archive_root / rel, archive_root)
                    resolved_target = _safe_path(paths.prediction_snapshot_dir(folder, snap_name), archive_root)
                    if resolved_target != target:
                        raise ValueError('offload target differs from verified path')
                except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
                    raise ValueError(f"invalid offload marker: {name}") from exc
            if target.is_dir():
                root = target.resolve()
                allowed_roots.append(root)
                for child in target.iterdir():
                    if child.is_symlink():
                        raise ValueError(f"snapshot directory symlink rejected: {name}")
                    if child.is_dir():
                        if not child.resolve().is_relative_to(root):
                            raise ValueError("snapshot outside root")
                        manifest = child / 'manifest.json'
                        if manifest.is_symlink() or not manifest.resolve().is_relative_to(root):
                            raise ValueError("snapshot manifest symlink or outside root")
        snapshot, created, cutoff = core.select_prerace_snapshot(folder, "au")
        if snapshot is None or created is None or cutoff is None or created >= cutoff:
            return [], []
        if Path(snapshot).is_symlink() or not any(Path(snapshot).resolve().is_relative_to(root) for root in allowed_roots):
            raise ValueError("selected snapshot outside meeting roots")
        manifest_sha = verify_snapshot_dir(Path(snapshot))
        results = core.find_existing_results_file("au", folder)
        if results is not None:
            results = Path(results)
            if results.is_symlink() or not results.resolve().is_relative_to(folder.resolve()):
                raise ValueError("results symlink or outside meeting")
        # Hand the verified snapshot itself to the collector: no second selection
        # that could resolve a different folder with the same name (Sol r3).
        got, _info = F.collect_meeting(arm, folder, PinnedSnapshotCore(core, (snapshot, created, cutoff), results, manifest_sha), zero)
        if any(r.get("snapshot") != Path(snapshot).name for r in got):
            raise ValueError(f"collected rows not from the verified snapshot: {name}")
        return got, ([[name, Path(snapshot).name, manifest_sha]] if got else [])

    for name in meeting_names:
        for base in roots:
            _safe_path(base / name, au_root)
        folder = next((base / name for base in roots if (base / name).is_symlink() or (base / name).is_dir()), None)
        if folder is None:
            continue
        if folder.is_symlink():
            raise ValueError(f"meeting symlink rejected: {name}")
        def location_state():
            state = []
            for n in core.SNAPSHOT_DIRS:
                local = folder / n
                marker = paths.snapshot_offload_marker(folder, n)
                _safe_path(local, au_root)
                _safe_path(marker, au_root)
                local_exists, marker_exists = local.is_dir(), marker.is_file()
                remote_available = None
                if not local_exists and marker_exists:
                    try:
                        rel = paths.read_snapshot_offload_marker(marker)["archive_relpath"]
                        if rel == (Path("au") / name / n).as_posix():
                            archive_root = Path(paths.SNAPSHOT_ARCHIVE_ROOT)
                            remote_available = _safe_path(archive_root / rel, archive_root).is_dir()
                    except OSError:
                        remote_available = False
                    except (KeyError, TypeError, json.JSONDecodeError):
                        pass  # collect_one rejects malformed markers
                state.append((local_exists, marker_exists, remote_available))
            return tuple(state)

        for attempt in range(3):
            before = location_state()
            if any(remote is False for _, _, remote in before):
                if attempt == 2:
                    raise RuntimeError(f"snapshot relocation did not settle: {name}")
                continue
            try:
                got, meeting_sources = collect_one(folder, name)
            except (ValueError, OSError) as exc:
                # A disappearing local tree or a changed marker can be a normal
                # offload/restore. Never turn an unresolved race into a verdict.
                if before != location_state() or isinstance(exc, FileNotFoundError):
                    if attempt == 2:
                        raise RuntimeError(f"snapshot relocation did not settle: {name}") from exc
                    continue
                raise
            if before != location_state():
                if attempt == 2:
                    raise RuntimeError(f"snapshot relocation did not settle: {name}")
                continue
            races.extend(got)
            if sources is not None:
                sources.extend(meeting_sources)
            break
    return races


def _born_day(born: str) -> date:
    return datetime.fromisoformat(born.replace("Z", "+00:00")).astimezone(ZoneInfo("Australia/Sydney")).date()


def fit_weights(compiled: CompiledArm, devdata_raw: bytes, *, fit_cutoff: str, born: str,
                direction: str, collect_races=snapshot_races) -> dict:
    """Fit w = β/α once. Fail closed on any whitelisted date at or after the earlier
    of fit_cutoff and born (Sydney date), non-finite fits, an empty cohort, or a
    weight whose sign contradicts the registered direction."""
    limit = min(date.fromisoformat(fit_cutoff), _born_day(born))
    corpus = json.loads(devdata_raw)
    dev = corpus["races"]
    late = [r["date"] for r in dev if date.fromisoformat(r["date"]) >= limit]
    if late:
        raise ValueError(f"fit corpus has dates on/after {limit.isoformat()}: {min(late)}")
    import sys
    sys.path.insert(0, str(F.SKILLS / "shared_wong_choi"))
    import learning_split
    if any(not learning_split.valid_au_meeting(r.get("meeting"), r.get("date")) for r in dev):
        raise ValueError("invalid AU dev meeting name")
    allowed = {(r["meeting"], int(r["race"]), r["date"]) for r in dev}
    meetings = sorted({r["meeting"] for r in dev})
    arm = as_arm(compiled)
    sources: list = []
    raw_collected = (collect_races(arm, meetings, sources) if collect_races is snapshot_races
                     else collect_races(arm, meetings))
    collected = [r for r in raw_collected
                 if (r["meeting"], int(r["race"]), r["date"]) in allowed and date.fromisoformat(r["date"]) < limit]
    # A missing atom cannot be treated as an unexposed runner; preserve whole fields.
    collected = [r for r in collected if all(row.get(compiled.term.name) is not None for row in r["rows"])]
    races = L.eligible(collected)
    if not races:
        raise ValueError("no eligible prerace-snapshot races in the dev whitelist")
    key = compiled.term.key
    Xs, Ys, cover = [], [], 0.0
    for race in races:
        x, y = L._xy(race, version="v2")
        vals = F.term_values(arm, race["rows"])[key]
        cover += float(np.abs(vals).sum())
        Xs.append(np.column_stack([x, vals - vals.mean()]))
        Ys.append(y)
    X, Y = np.concatenate(Xs), np.concatenate(Ys)
    beta = L._fit(X, Y)
    a0, alpha, gamma, b = (float(v) for v in beta[:4])
    if not all(math.isfinite(v) for v in (a0, alpha, gamma, b)) or alpha <= 0:
        raise ValueError("non-finite or non-positive-ability fit")
    weight = b / alpha
    if not math.isfinite(weight) or cover == 0:
        raise ValueError("non-finite weight or empty cohort")
    expected = {"model_over": -1, "model_under": 1}.get(direction)
    if expected is None or weight * expected <= 0:
        raise ValueError(f"fitted weight {weight:+.4f} contradicts direction {direction}")
    return {
        "arm_id": compiled.arm_id,
        "same_mechanism_as": compiled.same_mechanism_as,
        "terms": [compiled.term.__dict__],
        "weights": {key: weight},
        "fit": {"shape": FIT_SHAPE, "source": "prerace_snapshot", "fit_cutoff": fit_cutoff, "born": born,
                "limit_exclusive": limit.isoformat(),
                "devdata_sha256": hashlib.sha256(devdata_raw).hexdigest(),
                "max_date": max(r["date"] for r in races),
                "snapshot_sources_sha256": hashlib.sha256(_canonical(sorted(sources))).hexdigest(),
                "snapshot_meetings": len(sources),
                "races": len(races), "runners": int(len(Y)), "days": len({r["date"] for r in races}),
                "a": a0, "alpha": alpha, "gamma": gamma, "beta": {key: b},
                "indicator_coverage": cover / len(Y)},
        "program_sha256": program_sha256(),
        "unit": "ability 分 / term 單位（ind = 0／1）",
    }


def seal_frozen(root, doc: dict) -> str:
    """Write-once learning/frozen/<arm_id>/<sha>.json; an existing file must match."""
    raw = _canonical(doc)
    sha = hashlib.sha256(raw).hexdigest()
    folder = Path(root) / "learning" / "frozen" / doc["arm_id"]
    for p in (folder.parent, folder):
        if p.is_symlink():
            raise ValueError("frozen symlink rejected")
    folder.mkdir(parents=True, exist_ok=True)
    others = [p for p in folder.glob("*.json") if p.name != sha + ".json" and not p.name.startswith(".")]
    if others:
        raise ValueError("arm already has different frozen weights; refit is not allowed")
    path = folder / (sha + ".json")
    if path.exists() or path.is_symlink():
        if path.is_symlink() or path.read_bytes() != raw:
            raise ValueError("frozen weights conflict")
        return sha
    # Write a same-directory temp file, fsync, then publish with an atomic
    # no-overwrite link, so an interrupted write never leaves a partial .json (Sol r2).
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix=".frozen-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != raw:
                raise ValueError("frozen weights conflict")
    finally:
        os.unlink(tmp)
    fd_dir = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd_dir)
    finally:
        os.close(fd_dir)
    return sha


def existing_frozen(root, arm_id: str):
    folder = Path(root) / "learning" / "frozen" / arm_id
    files = sorted(p for p in folder.glob("*.json") if not p.name.startswith(".")) if folder.is_dir() else []
    if len(files) > 1:
        raise ValueError("arm has more than one frozen weights file")
    return files[0].stem if files else None


def freeze_once(root, compiled: CompiledArm, fit):
    """Per-arm exclusive lock around look-up, fit and publish (Sol r1): two
    concurrent proposers can never seal two different weight files for one arm.
    An already sealed file is returned as is, never refit."""
    import fcntl
    lock_dir = Path(root) / "learning" / "frozen"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / (compiled.arm_id + ".lock")
    if lock_path.is_symlink():
        raise ValueError("frozen lock symlink rejected")
    with open(lock_path, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            sha = existing_frozen(root, compiled.arm_id)
            if sha is not None:
                return sha, load_frozen(root, compiled.arm_id, sha)
            doc = fit()
            return seal_frozen(root, doc), doc
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def load_frozen(root, arm_id: str, sha: str) -> dict:
    path = Path(root) / "learning" / "frozen" / arm_id / (sha + ".json")
    if any(p.is_symlink() for p in (path, path.parent)):
        raise ValueError("frozen symlink rejected")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("frozen weights hash mismatch")
    return json.loads(raw)


def registered_arms(root):
    """Read the verified registry under its writer lock; isolate bad individual entries.

    Chain errors propagate to the caller: no registration is safe to consume when
    the chain or either head is damaged. This function does not run any arms.
    """
    import sys
    sys.path.insert(0, str(F.SKILLS / 'shared_wong_choi'))
    import learning_arm_dsl as dsl
    import learning_quota
    import learning_registry as registry
    from learning_chain import Chain

    root = Path(root)
    good, rejected = [], []
    chain = Chain(root, 'registrations')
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
                if folder.is_symlink() or path.is_symlink():
                    raise ValueError('manifest symlink rejected')
                files = list(folder.glob('*.json'))
                if len(files) != 1 or files[0] != path:
                    raise ValueError('manifest missing or conflict')
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != sha:
                    raise ValueError('manifest hash mismatch')
                manifest = dsl.load_dsl_json(raw.decode('utf-8'))
                if manifest.get('arm_id') != aid or manifest.get('registered_at') != row.get('at'):
                    raise ValueError('manifest registration mismatch')
                if 'family_id' in row and row['family_id'] != manifest.get('family_id'):
                    raise ValueError('chain family differs from manifest')
                if (manifest.get('dsl') or {}).get('domain') != 'au':
                    continue
                learning_quota.validate_manifest_unit(manifest)
                compiled = compile_au_arm(manifest)
                registered_at = dsl._utc(manifest['registered_at'])
                family = dsl.read_family(manifest.get('family_id'), 'au', registered_at.date(), root=root)
                template = dsl.TEMPLATES.get(manifest['dsl'].get('template_id'), {})
                if template.get('min_quarter') and (not isinstance(manifest.get('family_id'), str) or manifest['family_id'][-6:] < template['min_quarter']):
                    raise ValueError('template unavailable before next quarter')
                member = json.loads(json.dumps(dsl.mechanism_key('au', manifest['dsl']['cohort'],
                                                                 manifest['dsl']['direction'])))
                if (not family or family['sha256'] != manifest.get('family_digest')
                        or manifest['dsl'].get('family') != manifest['family_id'] or member not in family['members']):
                    raise ValueError('invalid or changed family')
                registry.verify_registered_frozen(root, manifest)
                good.append({'manifest': manifest, 'manifest_sha256': sha, 'family': family,
                             'compiled': compiled})
            except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
                rejected.append({'arm_id': aid, 'reason': str(exc)})
    return good, rejected
