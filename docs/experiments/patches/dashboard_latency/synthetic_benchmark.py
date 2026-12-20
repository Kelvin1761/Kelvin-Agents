"""Synthetic in-process differential of generator interfaces; never publishes.

No real meeting folder, network, sports database, user snapshot or deployment is
used. Internal projections/meeting parsing are deterministic mocks. This tests
one narrow hypothesis, not production equivalence or production timing.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import types
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
DASH = ROOT / 'Horse_Racing_Dashboard'
sys.path.insert(0, str(DASH))
sys.path.insert(0, str(DASH / 'scripts'))


def _blocked(*args, **kwargs):
    raise RuntimeError('network forbidden')


def _meeting(venue, region):
    day = '2026-12-20'
    m = {'date': day, 'venue': venue, 'region': region}
    key = day + '|' + venue
    return key, m, {'meeting': m, 'races_by_analyst': {'K': [
        {'race_number': 1, 'horses': [{'horse_number': 1, 'horse_name': 'Synthetic',
                                      'model_probability': {'win': .25}, 'raw_text': 'synthetic analysis'}]}]}}


def _base():
    pairs = [_meeting('OldAU', 'au'), _meeting('KeepHK', 'hkjc')]
    return {'meetings': [m for _, m, _ in pairs], 'races': {k: r for k, _, r in pairs},
            'consensus': {k + '|1': {'value': 1} for k, _, _ in pairs}, 'roi': {},
            'sports_feed': {'schema_version': 2, 'validation_status': 'valid', 'sports': {}},
            'sports_history': {'schema_version': 1, 'nba': [{'fake': 'history'}], 'tennis': []}}


def run():
    with patch.object(socket.socket, 'connect', _blocked), patch.object(socket.socket, 'connect_ex', _blocked):
        import generate_static as g
        from guard_live_meetings import missing_meetings
        leader = types.ModuleType('services.leader_board_export')
        leader.build = lambda _: {'au': {'synthetic': True}}
        synthetic_feed = {'schema_version': 2, 'validation_status': 'valid',
                          'sports': {'tennis': {'validation_status': 'valid', 'analysis_run_id': 'synthetic', 'recommendations': []}}}
        synthetic_board = {'status': 'valid', 'synthetic': True}
        no_op = lambda *_a, **_kw: None
        phase = {'final': False, 'fail_last': False}
        def fake_feed(*args, **kwargs):
            if phase['final'] and phase['fail_last']:
                raise ValueError('synthetic feed failure')
            return copy.deepcopy(synthetic_feed)
        class SyntheticClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 20, 2, 0, tzinfo=tz)
        patches = {'datetime': SyntheticClock, '_resolve_tennis_db_path': lambda: None,
                   'build_multisport_feed': fake_feed,
                   'export_hkjc_insights': lambda *_: copy.deepcopy(synthetic_board),
                   'export_roi_board': lambda: copy.deepcopy(synthetic_board),
                   'export_calibration_board': lambda: copy.deepcopy(synthetic_board),
                   'export_learning_board': lambda: copy.deepcopy(synthetic_board),
                   'export_forward_board': lambda: copy.deepcopy(synthetic_board),
                   'apply_au_display_policy': no_op}
        def merge(data, meeting_dir):
            region = 'hkjc' if str(meeting_dir) == 'NewHK' else 'au'
            key, meeting, race = _meeting(str(meeting_dir), region)
            data['meetings'] = [m for m in data['meetings'] if m['venue'] != meeting['venue']] + [meeting]
            data['races'][key] = race
            data['consensus'][key + '|1'] = {'value': 2}
            data['meta'] = g._build_snapshot_meta(data)
        patches['_merge_incremental_meeting'] = merge
        with patch.multiple(g, **patches), patch.dict(sys.modules, {'services.leader_board_export': leader}):
            def pipeline(kind, intermediate_render, fail_last=False):
                phase.update(final=False, fail_last=fail_last)
                calls, started = 0, time.perf_counter()
                with tempfile.TemporaryDirectory(prefix='synthetic-dashboard-') as temp:
                    base = Path(temp) / 'base.json'
                    base.write_text(json.dumps(_base()))
                    data = _base()
                    def materialize(data):
                        nonlocal calls
                        copy_data = copy.deepcopy(data)
                        copy_data, bundles = g.extract_analysis_bundles(copy_data)
                        html = g.generate_html(copy_data)
                        calls += 1
                        for key in ('sports_feed', 'sports_history', 'meta', 'roi_board', 'calibration_board',
                                    'learning_board', 'forward_board', 'leader_paper'):
                            if key in copy_data:
                                data[key] = copy_data[key]
                        return html, bundles
                    if kind == 'au':
                        data = g.drop_au_meetings(base, ['2026-12-20|OldAU'])
                        if intermediate_render: materialize(data)
                        base.write_text(json.dumps(data))
                        data = g.collect_incremental_meetings(base, ['NewAU'])
                    else:
                        data = g.collect_incremental_meetings(base, ['NewHK'])
                    if intermediate_render: materialize(data)
                    phase['final'] = True
                    html, bundles = materialize(data)
                    manifest = g._build_snapshot_meta(data)
                    # generated_at is wall clock, irrelevant to semantic comparison.
                    manifest.pop('generated_at', None)
                    # AU archive is explicitly authorized, no other disappearing
                    # meeting may pass. The two modes use the actual guard.
                    archived = [('AU', '2026-12-20', 'OldAU')] if kind == 'au' else []
                    now = datetime(2026, 12, 20, 0, tzinfo=timezone.utc)
                    guard = missing_meetings(_base(), data, now=now, archived=archived)
                    broken = copy.deepcopy(data)
                    broken['meetings'] = [m for m in broken['meetings'] if m['venue'] != 'KeepHK']
                    blocked = missing_meetings(_base(), broken, now=now, archived=archived)
                    semantic = {'snapshot': data, 'manifest': manifest, 'bundles': bundles,
                                'guard': guard, 'guard_blocks_missing_hk': bool(blocked), 'html': html}
                    # Timestamps may differ by seconds; retain meta shape and all
                    # fields except its clock-dependent value.
                    if isinstance(semantic['snapshot'].get('meta'), dict):
                        semantic['snapshot']['meta'].pop('generated_at', None)
                    return semantic, {'renders': calls, 'elapsed_seconds': time.perf_counter() - started}
            def html_parts(html):
                prefix = 'const DASHBOARD_DATA = '
                before, rest = html.split(prefix, 1)
                packed, after = rest.split(';', 1)
                parsed = json.loads(packed)
                if isinstance(parsed.get('meta'), dict):
                    parsed['meta'].pop('generated_at', None)
                return parsed, before + prefix + '__PAYLOAD__;' + after
            result = {}
            for kind in ('au', 'hkjc'):
                baseline, old = pipeline(kind, True)
                candidate, new = pipeline(kind, False)
                old_html, old_shell = html_parts(baseline.pop('html'))
                new_html, new_shell = html_parts(candidate.pop('html'))
                result[kind] = {'equivalent': baseline == candidate and old_html == new_html and old_shell == new_shell,
                                'different_sections': [key for key in baseline if baseline[key] != candidate[key]],
                                'embedded_payload_equal': old_html == new_html,
                                'html_shell_equal': old_shell == new_shell,
                                'baseline': old, 'candidate': new,
                                'guard_accepts_intended': not baseline['guard'] and not candidate['guard'],
                                'guard_blocks_removed_hk': baseline['guard_blocks_missing_hk'] and candidate['guard_blocks_missing_hk']}
            counterexamples = {}
            for kind in ('au', 'hkjc'):
                old_failure, _ = pipeline(kind, True, fail_last=True)
                new_failure, _ = pipeline(kind, False, fail_last=True)
                counterexamples[kind] = {
                    'equal': old_failure['snapshot']['sports_feed'] == new_failure['snapshot']['sports_feed'],
                    'baseline_preserved_tennis': 'tennis' in old_failure['snapshot']['sports_feed']['sports'],
                    'candidate_preserved_tennis': 'tennis' in new_failure['snapshot']['sports_feed']['sports']}
            return {'synthetic_only': True, 'result': result, 'final_feed_failure': counterexamples,
                    'limits': 'mock meeting parser and stable mocked feed/projections; not production equivalence or performance'}


if __name__ == '__main__':
    print(json.dumps(run(), indent=2))
