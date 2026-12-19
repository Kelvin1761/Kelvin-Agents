"""Synthetic test: atomic AU producers use the existing backup temp rule."""
import csv
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sys

import pytest

REPO=Path(__file__).resolve().parents[5]
SCRIPTS=Path(__file__).resolve().parents[1]/'scripts'
DAILY=REPO/'.agents/skills/au_racing/au_daily_auto'
sys.path.insert(0,str(SCRIPTS));sys.path.insert(0,str(DAILY))
import au_time_sources as time_sources
import au_result_times as result_times
import au_exotic_settlement as settlement

spec=importlib.util.spec_from_file_location('offsite_backup_temp_rule',REPO/'.agents/scripts/offsite_backup.py')
backup=importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def invoke(kind, root, monkeypatch):
    if kind=='time':
        final=root/'latest.json';final.write_text('{}')
        def go():
            time_sources.publish_bundle([],[],final,valid_from='2026-11-02',
                                        now=datetime(2026,11,1,tzinfo=timezone.utc))
        return time_sources,final,'.time-',go
    if kind=='result':
        final=root/'results.csv'
        final.write_text('Date,Track,Race,Horse,Pos,Margin,Distance,Time\n2026-11-01,Test,1,Test,1,0,1200,\n')
        monkeypatch.setattr(result_times,'resolve_time',lambda *args:('01:10.000','official'))
        def go():result_times._fill_locked(final,{}, {}, {},True,None)
        return result_times,final,'tmp',go
    final=root/'settlement.json';final.write_text('{"old":true}')
    def go():settlement.atomic_json(final,{'synthetic':1})
    return settlement,final,'.settlement.json',go


@pytest.mark.parametrize('kind',['time','result','settlement'])
def test_atomic_temp_not_walked_but_final_is(kind,tmp_path,monkeypatch):
    module,final,prefix,run=invoke(kind,tmp_path,monkeypatch)
    real_replace=os.replace; captures=[]
    def checked(source,dest):
        source,dest=Path(source),Path(dest)
        if source.name.startswith(prefix):
            assert source.name.endswith('.tmp')
            assert source.is_file()
            assert source not in set(backup._walk(tmp_path))
            captures.append((dest,source.read_bytes()))
        return real_replace(source,dest)
    monkeypatch.setattr(module.os,'replace',checked)
    run()
    assert len(captures)==1
    destination,payload=captures[0]
    assert destination in set(backup._walk(tmp_path))
    assert destination.read_bytes()==payload
    assert final in set(backup._walk(tmp_path))
    assert not list(tmp_path.glob('*.tmp'))


@pytest.mark.parametrize('kind',['time','result','settlement'])
def test_failure_cleans_temp_without_replacing_original(kind,tmp_path,monkeypatch):
    module,final,prefix,run=invoke(kind,tmp_path,monkeypatch)
    original=final.read_bytes();real_replace=os.replace;attempts=[]
    def failing(source,dest):
        source=Path(source)
        if source.name.startswith(prefix):
            attempts.append(source)
            assert source.name.endswith('.tmp') and source not in set(backup._walk(tmp_path))
            raise OSError('synthetic replace failure')
        return real_replace(source,dest)
    monkeypatch.setattr(module.os,'replace',failing)
    with pytest.raises(OSError,match='synthetic replace failure'):run()
    assert len(attempts)==1 and not attempts[0].exists()
    assert final.read_bytes()==original
