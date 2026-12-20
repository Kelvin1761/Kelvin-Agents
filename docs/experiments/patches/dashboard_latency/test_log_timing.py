from log_timing import parse


def test_buffered_command_and_privacy():
    lines = ['[2026-12-20T02:01:39+11:00] $ python generate_static.py --secret PRIVATE\n',
             '[2026-12-20T02:02:42+11:00]    | output with PRIVATE\n',
             '[2026-12-20T02:02:42+11:00]    | next\n']
    out = parse(lines)
    assert out['intervals'][0]['observed_seconds'] == 63
    assert out['intervals'][0]['stage'] == 'generate'
    assert 'PRIVATE' not in str(out)


def test_missing_or_nonmonotonic_output_is_not_a_duration():
    lines = ['[2026-12-20T02:01:39+11:00] $ generate_static.py\n',
             '[2026-12-20T02:01:38+11:00] | output\n',
             '[2026-12-20T02:02:00+11:00] $ deploy.sh\n']
    out = parse(lines)['intervals']
    assert [x['state'] for x in out] == ['nonmonotonic', 'no_timestamped_output']
    assert all(x['observed_seconds'] is None for x in out)


def test_next_command_marks_interrupted_and_timezone_correct():
    lines = ['[2026-12-20T02:01:00+11:00] $ generate_static.py\n',
             '[2026-12-20T02:01:01+11:00] $ fetch_live_snapshot.py\n',
             '[2026-12-19T15:01:03+00:00] | complete\n']
    out = parse(lines)['intervals']
    assert out[0]['state'] == 'no_timestamped_output'
    assert out[1]['observed_seconds'] == 2
