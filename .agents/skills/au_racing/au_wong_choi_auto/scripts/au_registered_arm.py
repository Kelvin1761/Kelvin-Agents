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
    return ('days_ind',)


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
    if cohort != ['days:隔 36–89 日']:
        raise ValueError('unsupported days_ind cohort')
    if obj.get('direction') != 'model_over' or obj.get('params') != {}:
        raise ValueError('days_ind requires model_over and empty params')
    arm_id = manifest.get('arm_id')
    if not isinstance(arm_id, str) or not arm_id or arm_id == 'EXP-20261201-07':
        raise ValueError('new arm ID required; old arm and verdict cannot be reused')
    return CompiledArm(arm_id, Term('days36_89', 'ind', 'days_since_last', bin='隔 36–89 日'),
                       'EXP-20261201-07')


# ---------------------------------------------------------------- frozen weights (SL-PR3c-1)
# Same shape as docs/experiments/patches/au_hyp_forward/fit_frozen.py, but pure:
# the sealed dev-only corpus in, one weight dict out. Fit once, seal write-once,
# never refit. Threat model: accidents and AI errors, not a writer forging files.
import hashlib
import json
import math
import os
from datetime import date
from pathlib import Path

import numpy as np

import au_hypothesis_forward as F
import au_logloss_ruler as L

FIT_PROGRAM_FILES = (Path(__file__).resolve(), Path(F.__file__).resolve(), Path(L.__file__).resolve())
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


def snapshot_rows(race: dict, arm: F.Arm):
    """Production row provider: the prerace snapshot fields, exactly as fit_frozen
    does for EXP-20261201+ arms. None = no valid snapshot, race not used."""
    import importlib.util
    path = F.REPO / "docs/experiments/patches/au_hyp_forward/fit_frozen.py"
    spec = importlib.util.spec_from_file_location("au_hyp_fit_frozen", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    logic = module._snapshot_logic(race, arm)
    if logic is None:
        return None
    return [dict(row["features"], **logic.get(row["n"], {f: None for f in arm.logic_fields})) for row in race["rows"]]


def fit_weights(compiled: CompiledArm, devdata_raw: bytes, *, fit_cutoff: str, born: str,
                direction: str, field_rows=snapshot_rows) -> dict:
    """Fit w = β/α once on the sealed dev-only corpus. Fail closed on any date at or
    after the earlier of fit_cutoff and born (Sydney date), non-finite fits, or a
    weight whose sign contradicts the registered direction."""
    from zoneinfo import ZoneInfo
    from datetime import datetime
    born_day = datetime.fromisoformat(born.replace("Z", "+00:00")).astimezone(ZoneInfo("Australia/Sydney")).date()
    limit = min(date.fromisoformat(fit_cutoff), born_day)
    corpus = json.loads(devdata_raw)
    all_races = corpus["races"]
    late = [r["date"] for r in all_races if date.fromisoformat(r["date"]) >= limit]
    if late:
        raise ValueError(f"fit corpus has dates on/after {limit.isoformat()}: {min(late)}")
    arm = as_arm(compiled)
    races, rows_by_race = [], []
    for race in L.eligible(all_races):
        rows = field_rows(race, arm)
        if rows is None:
            continue
        races.append(race)
        rows_by_race.append(rows)
    if not races:
        raise ValueError("no eligible races with prerace fields")
    key = compiled.term.key
    Xs, Ys, cover = [], [], 0.0
    for race, rows in zip(races, rows_by_race):
        x, y = L._xy(race, version="v2")
        vals = F.term_values(arm, rows)[key]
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
        "fit": {"shape": FIT_SHAPE, "fit_cutoff": fit_cutoff, "born": born, "limit_exclusive": limit.isoformat(),
                "devdata_sha256": hashlib.sha256(devdata_raw).hexdigest(),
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
    others = [p for p in folder.glob("*.json") if p.name != sha + ".json"]
    if others:
        raise ValueError("arm already has different frozen weights; refit is not allowed")
    path = folder / (sha + ".json")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        if path.is_symlink() or path.read_bytes() != raw:
            raise ValueError("frozen weights conflict")
        return sha
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    fd_dir = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd_dir)
    finally:
        os.close(fd_dir)
    return sha


def load_frozen(root, arm_id: str, sha: str) -> dict:
    path = Path(root) / "learning" / "frozen" / arm_id / (sha + ".json")
    if any(p.is_symlink() for p in (path, path.parent)):
        raise ValueError("frozen symlink rejected")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("frozen weights hash mismatch")
    return json.loads(raw)
