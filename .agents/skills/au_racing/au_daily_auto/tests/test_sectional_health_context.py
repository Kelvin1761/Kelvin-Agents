from datetime import datetime, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

folder = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(folder), str(folder.parent / "au_wong_choi_auto/scripts")]
import au_healthcheck as health
import au_lpos_live_forward as live
import au_sectional_audit as audit


DAY = '2026-12-20'
NOW = datetime.fromisoformat('2026-12-19T23:00:00+00:00')


def race(at, *states):
    return {'seal': SimpleNamespace(completed=at), 'scoped':True,
            'rows':[{'n':n, 'base':1, 'cand':1, 'status':state} for n,state in enumerate(states, 1)]}


def test_only_completed_seals_count_on_sydney_day(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, 'collect', lambda root, day: ([
        race(NOW, 'ok', 'ok', 'no_history'),
        race(NOW - timedelta(minutes=1), 'no_prerace_page','identity_mismatch'),
        race(None, 'ok','ok'),
        race(NOW + timedelta(seconds=1), 'ok','ok')], {'expected':4}))
    text = health._current_lpos_context(tmp_path, DAY, NOW)
    assert '2/4 場' in text and '2/5 匹' in text and '40.0%' in text
    assert all(label in text for label in ('欠合用往績','欠分段頁','身份未對上'))
    assert health._current_lpos_context(tmp_path, '2026-12-19', NOW) == ''
    assert health._current_lpos_context(tmp_path, DAY, NOW.replace(tzinfo=None)) == ''


def test_no_complete_seal_does_not_report_zero_percent(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, 'collect', lambda root, day: ([race(None, 'ok')], {'expected':1}))
    text = health._current_lpos_context(tmp_path, DAY, NOW)
    assert '未有可核實' in text and '%' not in text


@pytest.mark.parametrize('fails', [True, False])
def test_latest_health_cannot_hide_forward_gap(tmp_path, monkeypatch, fails):
    monkeypatch.setattr(live,'collect',lambda *a, **kw: [])
    monkeypatch.setattr(live,'coverage',lambda _: {'lpos_share':.4,'horses':10,'horses_with_lpos':4})
    def context(*args):
        if fails:
            raise RuntimeError("private path")
        return 'today 100%'
    monkeypatch.setattr(health, '_current_lpos_context', context)
    warning, = health.lpos_coverage_advisories(DAY, root=tmp_path)
    assert '40.0%' in warning and '4/10 匹' in warning and '低於 50%' in warning
    assert 'private path' not in warning and ('100%' in warning) == (not fails)


def test_normal_seven_day_coverage_does_not_trigger_another_read(tmp_path, monkeypatch):
    monkeypatch.setattr(live,'collect',lambda *a, **kw: [])
    monkeypatch.setattr(live,'coverage',lambda _: {'lpos_share':.5,'horses':10,'horses_with_lpos':5})
    monkeypatch.setattr(health,'_current_lpos_context',lambda *_:pytest.fail('unexpected scan'))
    assert health.lpos_coverage_advisories(DAY,root=tmp_path)==[]
