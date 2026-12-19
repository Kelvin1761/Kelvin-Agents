"""Read-only AU dev per-race clock/receipt diagnostics, never a PIT verdict.

Uses only identities from the pinned development replay. Results and scores are
not used as filters or read from race artifacts. Independent mixed-scope witness
chains are deliberately not opened.
"""
import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote

from inventory import load
from snapshot_inventory import seal_manifest, core, prediction_snapshot_dir, SnapshotArchiveOffline
from au_sectional_audit import _registered, _json, DATA_ROOT
from shared_wong_choi.evidence import EvidenceConflictError, RecordKind
from shared_wong_choi.immutable_snapshot import bounded_regular_read
sys.path.insert(0,str(Path(__file__).resolve().parents[4]/'.agents/skills/shared_wong_choi'))
from learning_sealed_extract import _verify_racing_timetable
from learning_racing_time import sealed_race_times

START, END = '2026-08-05','2026-11-23'
MAX_SNAPSHOTS_PER_ROOT=16


def mounted(path):
    parts=Path(os.path.abspath(path)).parts
    if len(parts)>=3 and parts[1]=='Volumes':
        return os.path.ismount(Path('/Volumes')/parts[2])
    return True


def identities(races, *, expected_races=4213, expected_days=110):
    """Read only date/meeting/race from the already pinned dev replay object."""
    result=[]; seen=set(); days=set()
    for race in races:
        day=race.get('date');meeting=race.get('meeting');number=race.get('race')
        if not isinstance(day,str) or not START<=day<=END or date.fromisoformat(day).isoformat()!=day:
            raise ValueError('invalid development date')
        if not isinstance(meeting,str):raise ValueError('invalid meeting')
        match=re.fullmatch(r'(\d{4}-\d\d-\d\d) ([^/]+) Race 1-([1-9]\d*)',meeting)
        if not match or match[1]!=day or type(number) is not int or not 1<=number<=int(match[3]):
            raise ValueError('invalid race identity')
        key=(day,meeting,number)
        if key in seen:raise ValueError('duplicate race identity')
        seen.add(key);days.add(day);result.append(key)
    if len(result)!=expected_races or len(days)!=expected_days:raise ValueError('unexpected dev coverage')
    return sorted(result)


def receipt_status(meeting, path, raw, created):
    expected='wc:au:prediction:'+hashlib.sha256(raw).hexdigest()[:24]
    try:
        control=Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or (DATA_ROOT/'WongChoiControl'))
        folder=control/'evidence'/'records'/'prediction'
        if folder.is_symlink() or not folder.is_dir():
            return 'unexamined_store_unavailable'
        filename=quote(expected,safe='._-')+'.json'
        candidates=[control/'evidence'/'records'/kind.value/filename for kind in RecordKind]
        if any(item.is_symlink() for item in candidates):return 'conflict'
        found=[item for item in candidates if item.exists()]
        if not found:return 'missing'
        if len(found)!=1 or found[0].parent!=folder:return 'conflict'
        _registered(meeting,path,raw,created)
        return 'matched'
    except FileNotFoundError:
        return 'unexamined_io'  # disappeared after inventory, not proven absent
    except EvidenceConflictError:
        return 'conflict'
    except (ValueError,KeyError,TypeError):
        return 'invalid_or_mismatch'
    except OSError:
        return 'unexamined_io'


def compare_clock(value, cutoff):
    if value is None:return 'missing'
    if cutoff is None:return 'unexamined'
    try:
        if value.utcoffset() is None or cutoff.utcoffset() is None:return 'unexamined'
        return 'before' if value < cutoff else 'late_or_equal'
    except (TypeError,ValueError,AttributeError,OverflowError):return 'unexamined'


def prepare_timetable(seal, manifest):
    """Read and validate each meeting timetable once; no mixed witness chain."""
    name='Race_Start_Times.sealed.json';source='Race_Start_Times.json'
    if name not in seal.files:return 'missing_sealed',None
    if source not in seal.files:return 'missing_source',None
    try:
        data={name:seal.verified(name),source:seal.verified(source)}
        files={key:item['sha256'] for key,item in seal.files.items()}
        complete=_verify_racing_timetable('au',manifest,data,files,allow_partial=True)
        if complete is None:return 'unavailable_timetable',None
        if complete is not True:return 'partial_unverified',None
        return 'validated_source_consistency',data[name]
    except FileNotFoundError:
        return 'unexamined_io',None
    except OSError:
        return 'unexamined_io',None
    except ValueError as exc:
        if str(exc) in ('snapshot source mismatch','source_hash_mismatch'):
            return 'source_hash_conflict',None
        return 'invalid_timetable',None
    except (KeyError,TypeError,AttributeError,OverflowError):
        return 'invalid_timetable',None


def timetable(prepared, manifest, race):
    status,raw=prepared
    if raw is None:return status,None,None
    times=sealed_race_times(raw,manifest['created_at'],race)
    if times is None:return 'invalid_or_missing_race',None,None
    return status,times[0],times[1]


def select_meeting(meeting):
    """Use original canonical meeting-wide selector; refuse unbounded inventories."""
    try:
        for name in core.SNAPSHOT_DIRS:
            root=prediction_snapshot_dir(meeting,name)
            if not mounted(root):return 'unexamined_archive_offline',None,None,None
            if root.is_symlink():return 'unexamined_symlink',None,None,None
            if root.is_dir():
                entries=list(islice(root.iterdir(),MAX_SNAPSHOTS_PER_ROOT+1))
                if len(entries)>MAX_SNAPSHOTS_PER_ROOT:
                    return 'unexamined_snapshot_limit',None,None,None
                if any(entry.is_symlink() for entry in entries):
                    return 'unexamined_symlink',None,None,None
        snap,created,cutoff=core.select_prerace_snapshot(meeting,'au')
        if snap is None:return 'no_canonical_before_cutoff',None,None,None
        return 'selected',snap,created,cutoff
    except SnapshotArchiveOffline:
        return 'unexamined_archive_offline',None,None,None
    except (OSError,ValueError,KeyError,TypeError):
        return 'unexamined_selection_error',None,None,None


def audit(keys, root, *, include_races=False):
    root=Path(root)
    grouped=defaultdict(list)
    for day,meeting,race in keys:grouped[(day,meeting)].append(race)
    counts=Counter();records=[]
    def add(day,meeting,no,**fields):
        for k,v in fields.items():counts[k+'__'+v]+=1
        if include_races:records.append({'date':day,'meeting':meeting,'race':no,**fields})
    def skip(day,meeting,races,reason):
        for no in races:add(day,meeting,no,selection=reason,receipt='unexamined',
                            timetable='unexamined',completion_vs_cutoff='unexamined',
                            creation_vs_start='unexamined',completion_vs_start='unexamined',
                            completion_vs_first_start='unexamined',score_manifest='unexamined')
    root_available=mounted(root) and root.is_dir() and not root.is_symlink()
    for (day,name),nums in sorted(grouped.items()):
        if not root_available:
            skip(day,name,nums,'unexamined_root_unavailable');continue
        try:
            found=[p for p in (root/'Archive'/name,root/name) if p.is_dir()]
        except OSError:
            skip(day,name,nums,'unexamined_meeting_io');continue
        if len(found)!=1:
            skip(day,name,nums,'meeting_missing' if not found else 'meeting_conflict');continue
        meeting=found[0]
        if meeting.is_symlink():
            skip(day,name,nums,'unexamined_symlink');continue
        selection,snapshot,created,cutoff=select_meeting(meeting)
        if selection!='selected':
            skip(day,name,nums,selection);continue
        try:
            before=bounded_regular_read(snapshot/'manifest.json')
            seal=seal_manifest(meeting,snapshot)
            if seal.created!=created:raise EvidenceConflictError('selection changed')
            raw=bounded_regular_read(snapshot/'manifest.json')
            if raw!=before:raise EvidenceConflictError('manifest changed during validation')
            manifest=_json(raw)
        except OSError:
            skip(day,name,nums,'unexamined_manifest_io');continue
        except EvidenceConflictError:
            skip(day,name,nums,'manifest_changed_conflict');continue
        except (ValueError,KeyError,TypeError):
            skip(day,name,nums,'manifest_invalid');continue
        receipt=receipt_status(meeting,snapshot/'manifest.json',raw,created)
        # Recheck the exact bytes after the independent receipt read.
        try:
            if bounded_regular_read(snapshot/'manifest.json')!=raw:raise EvidenceConflictError('changed')
        except OSError:
            skip(day,name,nums,'unexamined_manifest_io');continue
        except EvidenceConflictError:
            skip(day,name,nums,'manifest_changed_conflict');continue
        except ValueError:
            skip(day,name,nums,'manifest_invalid');continue
        prepared=prepare_timetable(seal,manifest)
        for no in sorted(nums):
            tstatus,start,first=timetable(prepared,manifest,no)
            add(day,name,no,selection='selected',receipt=receipt,timetable=tstatus,
                completion_vs_cutoff=compare_clock(seal.completed,cutoff),
                creation_vs_start=compare_clock(seal.created,start),
                completion_vs_start=compare_clock(seal.completed,start),
                completion_vs_first_start=compare_clock(seal.completed,first),
                score_manifest='declared_unread' if f'Race_{no}_Auto_Scoring.csv' in seal.files else 'missing')
    return {'schema':'au_dev_race_clock_receipts_v1','dev_races':len(keys),
            'dev_meetings':len(grouped),'counts':dict(sorted(counts.items())),
            'independent_witness':'unexamined_mixed_scope',
            'limits':['Only the canonical meeting-wide 11:30 snapshot is considered; per-race alternatives are unexamined.',
                      'A receipt matches the manifest, not an independent prior observation.',
                      'Manifest completion and advertised start are local claims, not proof of actual start or availability.',
                      'The score file is not opened, so a declared score is not verified.',
                      'No result fields are used for selection or classification.'],
            **({'races':records} if include_races else {})}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dev',required=True,help='pinned dev-only replay')
    parser.add_argument('--au-root',required=True,help='AU dev meeting root')
    parser.add_argument('--include-races',action='store_true',help='include dev meeting/race identities')
    args=parser.parse_args()
    keys=identities(load(Path(args.dev)))
    print(json.dumps(audit(keys,Path(args.au_root),include_races=args.include_races),sort_keys=True,ensure_ascii=False))

if __name__=='__main__':main()
