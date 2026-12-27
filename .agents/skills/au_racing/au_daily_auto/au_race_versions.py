"""Local candidate index and conditional race pointers; not a publication authority.

Callers must supply an authoritative start time and expected previous ID. The
future remote publisher must enforce the same conditions using its own clock.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wongchoi_paths import prediction_snapshot_dir

INDEX_PATH = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or
                  Path.home() / "WongChoiData" / "WongChoiControl") / "au_race_versions.sqlite"


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    return value.astimezone(timezone.utc)


def _now_utc():
    return datetime.now(timezone.utc)


def resolve_snapshot(meeting_dir: Path, snapshot_name: str, manifest_sha: str) -> Path:
    if not snapshot_name or Path(snapshot_name).name != snapshot_name:
        raise ValueError("invalid snapshot name")
    snapshot = prediction_snapshot_dir(Path(meeting_dir), "_prediction_snapshots") / snapshot_name
    actual = hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest()
    if actual != manifest_sha:
        raise ValueError("manifest SHA mismatch")
    return snapshot


def check_carried_race(index, folder, race, entry, *, evidence_dir=None):
    """Reconcile an unchanged race against its prior published pointer, read only.

    No fallback to candidate/latest snapshots, no resealing and no publish calls.
    The caller has already checked the digest of the uploaded dashboard.
    """
    folder = Path(folder)
    current = index.get_published(folder.name, race)
    _check_projection(current, folder, race, entry, evidence_dir=evidence_dir)
    if index.get_published(folder.name, race) != current:
        raise ValueError('published pointer changed during comparison')


def check_candidate_race(index, folder, item, entry, *, evidence_dir=None):
    """Bind the pending pointer to the deployed row, not just local file names."""
    folder = Path(folder)
    race = item['race']
    current = index.get_candidate(folder.name, race, item['prediction_id'])
    if (not current or current['manifest_sha'] != item['manifest_sha256']
            or current['prediction_id'] != item['prediction_id']):
        raise ValueError('candidate receipt mismatch')
    start = _check_projection(current, folder, race, entry, evidence_dir=evidence_dir)
    if _utc(datetime.fromisoformat(item['start_at'])) != start:
        raise ValueError('candidate receipt start changed')


def _check_projection(current, folder, race, entry, *, evidence_dir=None):
    from au_daily_schedule import archive_dashboard_key
    from au_board_coverage import _number, _one_per, _runner_name
    from au_research_evidence import validate_snapshot_projection
    from shared_wong_choi.learning_racing_time import sealed_race_times

    meta = entry['meeting']
    if (meta.get('region') != 'au' or not isinstance(meta.get('venue'), str)
            or not isinstance(meta.get('date'), str)
            or archive_dashboard_key(folder.name) != meta['date'] + '|' + meta['venue']):
        raise ValueError('incorrect dashboard meeting')
    if (type(race) is not int or race < 1 or not current or type(current.get('race')) is not int
            or current.get('meeting') != folder.name or current.get('race') != race
            or not current.get('prediction_id') or current['snapshot_name'] in ('.', '..')):
        raise ValueError('prior published race missing')
    evidence = Path(evidence_dir) if evidence_dir is not None else folder
    if evidence.name != folder.name:
        raise ValueError('evidence meeting mismatch')
    snapshot = resolve_snapshot(evidence, current['snapshot_name'], current['manifest_sha'])
    path = snapshot / 'manifest.json'
    if snapshot.is_symlink() or path.is_symlink():
        raise ValueError('unexpected snapshot link')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != current['manifest_sha']:
        raise ValueError('published manifest changed')
    doc = json.loads(raw)
    captured = _utc(datetime.fromisoformat(doc['created_at']))
    if (doc.get('append_only') is not True or doc.get('event_id') != folder.name or doc.get('domain') != 'au'
            or captured != _utc(datetime.fromisoformat(current['captured_at']))):
        raise ValueError('prior race identity changed')
    files = {}
    for item in doc['files']:
        name = item['name']
        if (name in files or Path(name).name != name or name in ('', '.', '..')
                or (snapshot / name).is_symlink() or not (snapshot / name).is_file()):
            raise ValueError('invalid published manifest entry')
        files[name] = item['sha256']
    if validate_snapshot_projection(snapshot, doc['recommendations']).count(race) != 1:
        raise ValueError('missing published race')
    for suffix in ('Logic.json', 'Auto_Analysis.md', 'Auto_Scoring.csv'):
        name = f'Race_{race}_{suffix}'
        if (folder / name).is_symlink() or hashlib.sha256((folder / name).read_bytes()).hexdigest() != files[name]:
            raise ValueError('current race differs from prior published snapshot')
    # 混合排名收據（K187）：有就要同快照逐位元組一樣；冇就兩邊都冇
    receipt_name = f'Race_{race}_Blend_Receipt.json'
    live_receipt = folder / receipt_name
    if live_receipt.is_symlink() or (
            hashlib.sha256(live_receipt.read_bytes()).hexdigest() if live_receipt.exists() else None) != files.get(receipt_name):
        raise ValueError('current blend receipt differs from prior published snapshot')
    board = None
    if receipt_name in files:
        shared = str(Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts')
        if shared not in sys.path:
            sys.path.insert(0, shared)
        import blend_receipt
        board = blend_receipt.board(snapshot, race)     # 快照收據有效 → 已發佈名次同分數跟 official
    times = 'Race_Start_Times.sealed.json'
    clock = (snapshot / times).read_bytes()
    pair = sealed_race_times(clock, captured, race)
    if hashlib.sha256(clock).hexdigest() != files[times] or not pair or captured >= pair[0]:
        raise ValueError('invalid published cutoff')
    local = json.loads((folder / 'Race_Start_Times.json').read_bytes())['races'][str(race)]
    logic_name = f'Race_{race}_Logic.json'
    logic = (snapshot / logic_name).read_bytes()
    if hashlib.sha256(logic).hexdigest() != files[logic_name] or _number(local) != pair[0].timestamp():
        raise ValueError('changed local start or logic')
    roster = json.loads(logic)['horses']
    analysts = entry['races_by_analyst']
    if (not roster or len(analysts) != 1 or next(iter(analysts)) not in ('auto', 'Kelvin')
            or meta.get('analysts') != list(analysts)):
        raise ValueError('ambiguous published entry')
    row = _one_per(next(iter(analysts.values())), 'race_number')[race]
    shown = _one_per(row['horses'], 'horse_number')
    if (_number(row['start_time']) != local or set(map(str, shown)) != set(roster)
            or _number(row['horses_count']) != len(shown)):
        raise ValueError('published start or runners changed')
    for number, runner in shown.items():
        horse = roster[str(number)]
        auto = horse['python_auto']
        score = auto['ability_score']
        rank = auto['rank']
        if board is not None and str(number) in board:
            score, rank = board[str(number)]['score'], board[str(number)]['rank']
        if (_runner_name(horse['horse_name']) != _runner_name(runner['horse_name'])
                or _number(rank) != _number(runner['rank'])
                or type(score) not in (float, int) or not math.isfinite(score)
                or type(runner['ability_score']) not in (float, int)
                or round(score, 1) != runner['ability_score']):
            raise ValueError('prior published ranking changed')
    if path.read_bytes() != raw:
        raise ValueError('snapshot changed during comparison')
    return pair[0]


class RaceVersions:
    def __init__(self, path: Path, *, timeout: float = 30, readonly: bool = False):
        self.path = str(path)
        self.timeout = timeout
        self.readonly = readonly
        if readonly:
            return
        with self._connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS candidates (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    snapshot_name TEXT NOT NULL, manifest_sha TEXT NOT NULL, captured_at TEXT NOT NULL,
                    PRIMARY KEY (meeting, race, prediction_id));
                CREATE TABLE IF NOT EXISTS race_start_times (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    start_at TEXT NOT NULL, PRIMARY KEY (meeting, race, prediction_id));
                CREATE TABLE IF NOT EXISTS deadline_rejections (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    attempted_at TEXT NOT NULL, start_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS published (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    PRIMARY KEY (meeting, race));
            ''')

    def _connect(self):
        db = sqlite3.connect(Path(self.path).resolve().as_uri() + "?mode=ro", timeout=self.timeout, uri=True) if self.readonly else sqlite3.connect(self.path, timeout=self.timeout)
        db.row_factory = sqlite3.Row
        return db

    def write_candidate(self, meeting_dir: Path, race: int, prediction_id: str,
                        snapshot_name: str, manifest_sha: str, captured_at: datetime, *,
                        start_at: datetime | None = None):
        meeting_dir = Path(meeting_dir)
        if not prediction_id or not isinstance(race, int) or isinstance(race, bool) or race < 1:
            raise ValueError("race and prediction ID required")
        snapshot = resolve_snapshot(meeting_dir, snapshot_name, manifest_sha)
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("domain") != "au" or manifest.get("event_id") != meeting_dir.name:
            raise ValueError("manifest meeting mismatch")
        if f"Race_{race}_Logic.json" not in {item['name'] for item in manifest['files']}:
            raise ValueError("race absent from manifest")
        clock = _utc(captured_at).isoformat()
        if _utc(datetime.fromisoformat(manifest['created_at'])).isoformat() != clock:
            raise ValueError("candidate clock differs from manifest")
        values = (meeting_dir.name, race, prediction_id, snapshot_name, manifest_sha, clock)
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO candidates VALUES (?, ?, ?, ?, ?, ?)", values)
            row = db.execute("SELECT * FROM candidates WHERE meeting=? AND race=? AND prediction_id=?", values[:3]).fetchone()
            if tuple(row) != values:
                raise ValueError("prediction ID already identifies different evidence")
            if start_at is not None:
                start = _utc(start_at).isoformat()
                db.execute("INSERT OR IGNORE INTO race_start_times VALUES (?, ?, ?, ?)", (*values[:3], start))
                existing = db.execute("SELECT start_at FROM race_start_times WHERE meeting=? AND race=? AND prediction_id=?", values[:3]).fetchone()
                if existing[0] != start:
                    raise ValueError("prediction ID already identifies different start time")
        return dict(row)

    def get_candidate(self, meeting: str, race: int, prediction_id: str):
        with self._connect() as db:
            row = db.execute("SELECT * FROM candidates WHERE meeting=? AND race=? AND prediction_id=?",
                             (meeting, race, prediction_id)).fetchone()
            return dict(row) if row else None

    def get_published(self, meeting: str, race: int):
        with self._connect() as db:
            row = db.execute('''SELECT c.* FROM published p JOIN candidates c
                ON c.meeting=p.meeting AND c.race=p.race AND c.prediction_id=p.prediction_id
                WHERE p.meeting=? AND p.race=?''', (meeting, race)).fetchone()
            if row is None and db.execute("SELECT 1 FROM published WHERE meeting=? AND race=?", (meeting, race)).fetchone():
                raise ValueError("published pointer has no candidate")
            return dict(row) if row else None

    def publish(self, meeting: str, race: int, prediction_id: str, *, expected_id: str | None,
                start_at: datetime):
        start = _utc(start_at)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate = db.execute("SELECT * FROM candidates WHERE meeting=? AND race=? AND prediction_id=?",
                                   (meeting, race, prediction_id)).fetchone()
            if candidate is None:
                raise ValueError("candidate missing")
            recorded = db.execute("SELECT start_at FROM race_start_times WHERE meeting=? AND race=? AND prediction_id=?",
                                  (meeting, race, prediction_id)).fetchone()
            if not recorded or _utc(datetime.fromisoformat(recorded[0])) != start:
                raise ValueError("missing or inconsistent candidate start time")
            current = db.execute('''SELECT c.* FROM published p JOIN candidates c
                ON c.meeting=p.meeting AND c.race=p.race AND c.prediction_id=p.prediction_id
                WHERE p.meeting=? AND p.race=?''', (meeting, race)).fetchone()
            if current and current['prediction_id'] == prediction_id:
                return dict(current)
            now = _utc(_now_utc())
            if now >= start - timedelta(seconds=120):
                db.execute("INSERT INTO deadline_rejections VALUES (?, ?, ?, ?, ?)",
                           (meeting, race, prediction_id, now.isoformat(), start.isoformat()))
                db.commit()
                raise ValueError("race publication deadline passed")
            if (current['prediction_id'] if current else None) != expected_id:
                raise ValueError("stale previous version")
            if current and candidate['captured_at'] <= current['captured_at']:
                raise ValueError("candidate is not newer")
            db.execute("INSERT OR REPLACE INTO published VALUES (?, ?, ?)", (meeting, race, prediction_id))
            return dict(candidate)


def report(path: Path, day: str):
    # Read-only: a diagnostic must neither create nor migrate an index.
    date = datetime.strptime(day, "%Y-%m-%d").date()
    if date.isoformat() != day:
        raise ValueError("date must be YYYY-MM-DD")
    with sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT c.meeting, c.race, COUNT(*) AS candidates,
            p.prediction_id AS published,
            (SELECT COUNT(*) FROM deadline_rejections d WHERE d.meeting=c.meeting
             AND d.race=c.race AND d.attempted_at >= d.start_at) AS rejected_after_start,
            (SELECT COUNT(*) FROM deadline_rejections d WHERE d.meeting=c.meeting
             AND d.race=c.race) AS rejected_deadline
            FROM candidates c LEFT JOIN published p ON p.meeting=c.meeting AND p.race=c.race
            WHERE substr(c.meeting, 1, 10)=? GROUP BY c.meeting, c.race
            ORDER BY c.meeting, c.race""", (day,)).fetchall()
        return [dict(row) for row in rows]


def main():
    parser = argparse.ArgumentParser(description="Read-only AU shadow version report")
    parser.add_argument("command", choices=["report"])
    parser.add_argument("--date", required=True)
    args = parser.parse_args()
    print(json.dumps(report(INDEX_PATH, args.date), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
