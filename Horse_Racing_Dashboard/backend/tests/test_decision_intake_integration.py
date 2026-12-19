"""Ensure the actual draft reader and public counters agree."""
import json

from .test_decision_center import NOW, center, write


def test_research_progress_distinguishes_drafts_and_real_evaluations(tmp_path):
    from copy import deepcopy
    import research_screen
    from datetime import timedelta
    queue = tmp_path / 'input.jsonl'
    queue.write_text(json.dumps({'domain': 'nba', 'id': 'private-draft', 'field': 'internal',
                                  'state': 'pending_pack', 'as_of': NOW.isoformat()}))
    stage = research_screen.screen(tmp_path, queue, as_of=NOW)

    def render(stage, at=NOW):
        write(tmp_path / 'learning/research_loop.json', {
            'research_only': True, 'approval_check': 'ok', 'as_of': NOW.isoformat(), 'dev_screen': stage})
        return center._research(tmp_path, at)

    report = render(stage)
    assert report['intake']['drafts'] == 1
    assert report['intake']['domains']['nba']['history'] == 1
    assert report['intake']['evaluated'] == 0 and report['status'] == 'blocked'
    assert 'private-draft' not in json.dumps(report) and 'internal' not in json.dumps(report)
    assert 'intake' not in render(stage, NOW + timedelta(hours=37))
    for field, bad in [('total', True), ('statuses', {'secret': 1}), ('duplicate_rows', 1),
                       ('fingerprint_unavailable', -1), ('recorded_underpowered', 2)]:
        mutated = deepcopy(stage)
        mutated['worklist']['nba'][field] = bad
        bad_report = render(mutated)
        assert bad_report['status'] == 'error' and 'intake' not in bad_report
    for incorrect in ({**stage, 'evaluated': False}, {**stage, 'status': 'empty'},
                      {**stage, 'worklist': {}}, {**stage, 'counts': {'blocked_no_dev_adapter': True}}):
        assert render(incorrect)['status'] == 'error'
