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


def test_source_advisory_resolves_default_data_root(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "wongchoi_paths", SimpleNamespace(AU_RACING=tmp_path))
    seen = []
    def collect(root, day, now):
        seen.append((root, day, now))
        return dict(unverified=False, problems={}, unused=0, mismatch=0, sealed=0)
    monkeypatch.setattr(audit, "current_sources", collect)
    assert health.current_sectional_advisories(DAY, now=NOW) == []
    assert seen == [(tmp_path, DAY, NOW)]


def test_today_source_advisory_does_not_depend_on_weekly_share(monkeypatch, tmp_path):
    item = {"sealed":3,"expected":10,"problems":{"race_unknown":1},"unverified":False,
            "unused":0,"mismatch":0}
    monkeypatch.setattr(audit,"current_sources",lambda *args:item)
    notice, = health.current_sectional_advisories(DAY,root=tmp_path,now=NOW)
    assert "已封存 3 場" in notice and "1 場場次或時間未能核實" in notice
    assert health.current_sectional_advisories("2026-12-19",root=tmp_path,now=NOW) == []
    item["problems"] = {}
    assert health.current_sectional_advisories(DAY,root=tmp_path,now=NOW) == []
    item["unused"] = 2
    item["mismatch"] = 1
    text, = health.current_sectional_advisories(DAY,root=tmp_path,now=NOW)
    assert "2 場評分時全場未用到分段頁" in text and "1 匹評分時身份對唔上" in text
    item["unverified"] = True
    assert "未能核實" in health.current_sectional_advisories(DAY,root=tmp_path,now=NOW)[0]


def test_current_source_failure_is_anonymous_advisory(monkeypatch, tmp_path):
    def fail(*args):
        raise OSError("private file path")
    monkeypatch.setattr(audit,"current_sources",fail)
    text, = health.current_sectional_advisories(DAY,root=tmp_path,now=NOW)
    assert "未完成" in text and "private" not in text


def test_only_some_runners_miss_the_page_and_invalid_cells_are_visible(tmp_path, monkeypatch):
    item = dict(sealed=4, expected=5, problems={}, unverified=False, unused=0, mismatch=0,
                partial_races=2, partial_missing_horses=3, invalid_cells=1)
    monkeypatch.setattr(audit, "current_sources", lambda *args: item)
    text, = health.current_sectional_advisories(DAY, root=tmp_path, now=NOW)
    assert "2 場有部分馬匹欠分段頁，共 3 匹" in text and "全場未用" not in text
    assert "異常分段 1 格" in text
    monkeypatch.setattr(audit, "collect", lambda *_: ([race(NOW, "ok")], {"unverified_meeting": 1}))
    text = health._current_lpos_context(tmp_path, DAY, NOW)
    assert "核實 1 場" in text and "另有馬場未能核實" in text and "/0 場" not in text
