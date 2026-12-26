"""Per-meeting memo in sb_results_csv: reuse only when nothing that feeds the parse changed.

The memo exists to stop the nightly ingest re-parsing ~5,100 cached races (~15 CPU
minutes) to add zero rows. Its only acceptable behaviour is "same CSV bytes as no
memo"; these tests pin the invalidation rules that guarantee it.
"""
from pathlib import Path
import os
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import sb_results_csv


class DirFetcher:
    def __init__(self, root):
        self.root = root

    def _cache_path(self, url):
        return self.root / (url.strip('/').replace('/', '_') + '.html')


def _setup(tmp_path):
    cache = tmp_path / 'cache'
    cache.mkdir()
    ids = {'2026-08-07 Coffs': {'date': '2026-08-07', 'slug': 'coffs_harbour',
                                'meetingId': 'm1', 'races': ['r1', 'r2']}}
    fetcher = DirFetcher(cache)
    for rid in ('r1', 'r2'):
        p = fetcher._cache_path(f"{sb_results_csv_base()}/m1/{rid}/")
        p.write_text('page ' + rid)
    return ids, fetcher


def sb_results_csv_base():
    from claw_sportsbet_form import BASE
    return BASE


def _run(tmp_path, ids, fetcher, calls, memo=True):
    out = tmp_path / 'out.csv'

    def fake_rows(meta, _fetcher, warn=sb_results_csv._warn_stderr):
        calls.append(meta['meetingId'])
        warn('⚠️ result venue mismatch: example; row skipped')
        return [{'Date': meta['date'], 'Track': 'Coffs Harbour', 'Race': 6, 'Horse': 'Example',
                 'Pos': 1, 'Distance': '1200', 'Barrier': '3', 'Weight': '58.5', 'Jockey': 'D Rider',
                 'Trainer': '', 'Margin': '0', 'Time': '', 'SP': 2.4, 'Condition': 'Soft 5'}]

    argv = ['sb_results_csv.py', '--out', str(out), '--mapping', str(tmp_path / 'ids.json')]
    if memo:
        argv += ['--memo', str(tmp_path / 'memo.json')]
    with patch.object(sys, 'argv', argv), \
            patch('claw_sportsbet_form.SportsbetFormFetcher', return_value=fetcher), \
            patch('sb_backfill_archive.load_meeting_ids', return_value=ids), \
            patch.object(sb_results_csv, 'rows_for_meeting', side_effect=fake_rows):
        assert sb_results_csv.main() == 0
    return out.read_bytes()


def test_warm_memo_skips_parse_and_output_is_byte_identical(tmp_path, capsys):
    ids, fetcher = _setup(tmp_path)
    calls = []
    plain = _run(tmp_path, ids, fetcher, calls, memo=False)
    cold = _run(tmp_path, ids, fetcher, calls)
    warm = _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1', 'm1']          # no-memo + cold parsed; warm reused
    assert plain == cold == warm
    # warnings are replayed so the run log stays the same
    assert capsys.readouterr().err.count('venue mismatch') == 3


def test_changed_cache_file_forces_reparse(tmp_path):
    ids, fetcher = _setup(tmp_path)
    calls = []
    _run(tmp_path, ids, fetcher, calls)
    page = fetcher._cache_path(f"{sb_results_csv_base()}/m1/r2/")
    page.write_text('refetched page with more bytes')
    _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1', 'm1']


def test_touched_cache_file_same_size_forces_reparse(tmp_path):
    ids, fetcher = _setup(tmp_path)
    calls = []
    _run(tmp_path, ids, fetcher, calls)
    page = fetcher._cache_path(f"{sb_results_csv_base()}/m1/r1/")
    st = page.stat()
    os.utime(page, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1', 'm1']


def test_new_race_page_appearing_forces_reparse(tmp_path):
    ids, fetcher = _setup(tmp_path)
    ids['2026-08-07 Coffs']['races'].append('r3')   # r3 not cached yet
    calls = []
    _run(tmp_path, ids, fetcher, calls)
    fetcher._cache_path(f"{sb_results_csv_base()}/m1/r3/").write_text('late page')
    _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1', 'm1']


def test_code_change_invalidates_whole_memo(tmp_path):
    ids, fetcher = _setup(tmp_path)
    calls = []
    _run(tmp_path, ids, fetcher, calls)
    with patch.object(sb_results_csv, 'code_fingerprint', return_value='different-parser'):
        _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1', 'm1']


def test_corrupt_memo_is_ignored(tmp_path):
    ids, fetcher = _setup(tmp_path)
    calls = []
    (tmp_path / 'memo.json').write_text('{not json')
    _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1']


def test_fingerprint_covers_parser_module():
    here = Path(sb_results_csv.__file__).resolve().parent
    assert (here / 'claw_sportsbet_form.py').exists()
    with patch.object(Path, 'read_bytes', return_value=b'x'):
        a = sb_results_csv.code_fingerprint()
    assert a != sb_results_csv.code_fingerprint()


def test_checkpoint_survives_interrupted_run(tmp_path):
    """排程 1,800 秒截停冷 run 之後，下一晚要接住做，唔係由零開始（2026-11-22 起連續超時）。"""
    ids, fetcher = _setup(tmp_path)
    ids['2026-08-08 Coffs'] = {'date': '2026-08-08', 'slug': 'coffs_harbour',
                               'meetingId': 'm2', 'races': ['r1']}
    fetcher._cache_path(f"{sb_results_csv_base()}/m2/r1/").write_text('page m2')
    calls = []
    real_save = sb_results_csv.save_memo

    def save_then_die(*a, **k):
        real_save(*a, **k)
        raise KeyboardInterrupt  # 模擬 timeout 喺第一個 checkpoint 後殺咗個 process

    with patch.object(sb_results_csv, 'MEMO_CHECKPOINT_EVERY', 1), \
            patch.object(sb_results_csv, 'save_memo', side_effect=save_then_die):
        try:
            _run(tmp_path, ids, fetcher, calls)
        except KeyboardInterrupt:
            pass
    assert len(calls) == 1
    first = calls[0]
    calls.clear()
    plain = _run(tmp_path, ids, fetcher, [], memo=False)
    resumed = _run(tmp_path, ids, fetcher, calls)
    assert first not in calls and len(calls) == 1   # 已 checkpoint 嘅場次唔再 parse
    assert resumed == plain


def test_checkpoint_only_on_new_parse_not_each_subsequent_hit(tmp_path):
    ids, fetcher = _setup(tmp_path)
    ids['second'] = dict(next(iter(ids.values())), meetingId='m2')
    _run(tmp_path, ids, fetcher, [])
    fetcher._cache_path(f"{sb_results_csv_base()}/m1/r1/").write_text('changed')
    calls = []
    with patch.object(sb_results_csv, 'MEMO_CHECKPOINT_EVERY', 1), \
            patch.object(sb_results_csv, 'save_memo', wraps=sb_results_csv.save_memo) as save:
        _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1']
    assert save.call_count == 2  # one checkpoint plus final save


def test_header_only_and_runner_slices_preserve_dated_runs():
    import claw_sportsbet_form as form
    run = ('Coffs Harbour ( Soft 5 ) 07/08/2026 Race 6 1200m BM72 '
           'Finished 3/11 0.42L $11,700 (of $130,000), Jockey E Pozman, '
           'Barrier 6, Weight 57kg 4.50')
    page = 'Coffs Harbour Race 6\nTrack: Soft 5\nExample\n(3)\nT\n' + run + '\nEnd'
    full = form.parse_race(page)
    with patch.object(form, 'parse_overview', side_effect=AssertionError('unexpected overview')):
        header = form.parse_race(page, result_header_only=True)['meta']
        blocks = form.parse_runner_blocks(page)
    assert header['race_number'] == full['meta']['race_number'] == 6
    assert header['track_condition'] == full['meta']['track_condition'] == 'Soft 5'
    assert len(blocks) == 1 and blocks[0]['runs'] == full['runs']
    assert blocks[0]['runs'][0]['pos'] == '3'


def test_final_save_preserves_meetings_outside_date_window(tmp_path):
    ids, fetcher = _setup(tmp_path)
    calls = []
    _run(tmp_path, ids, fetcher, calls)
    old = sb_results_csv.load_memo(tmp_path / 'memo.json', sb_results_csv.code_fingerprint())
    assert old
    with patch.object(sb_results_csv, 'meeting_items', return_value=[]):
        with patch.object(sys, 'argv', ['sb_results_csv.py', '--out', str(tmp_path / 'out.csv'), '--memo', str(tmp_path / 'memo.json')]), \
             patch('claw_sportsbet_form.SportsbetFormFetcher', return_value=fetcher), \
             patch('sb_backfill_archive.load_meeting_ids', return_value=ids):
            assert sb_results_csv.main() == 1
    assert sb_results_csv.load_memo(tmp_path / 'memo.json', sb_results_csv.code_fingerprint()) == old
    _run(tmp_path, ids, fetcher, calls)
    assert calls == ['m1']


def test_concurrent_stale_memo_updates_preserve_both_meetings(tmp_path):
    path = tmp_path / 'memo.json'
    first = sb_results_csv.load_memo(path, 'fingerprint')
    second = sb_results_csv.load_memo(path, 'fingerprint')
    sb_results_csv.save_memo(path, 'fingerprint', {**first, 'A': {'sig': 'a'}})
    sb_results_csv.save_memo(path, 'fingerprint', {**second, 'B': {'sig': 'b'}})
    assert set(sb_results_csv.load_memo(path, 'fingerprint')) == {'A', 'B'}


def test_concurrent_stale_writer_does_not_replace_newer_entry(tmp_path):
    path = tmp_path / 'memo.json'
    old = {'sig': 'old', 'rows': []}
    newer = {'sig': 'new', 'rows': [1]}
    sb_results_csv.save_memo(path, 'fp', {'A': old})
    baseline = sb_results_csv.load_memo(path, 'fp')
    sb_results_csv.save_memo(path, 'fp', {'A': newer})
    sb_results_csv.save_memo(path, 'fp', {'A': old}, baseline=baseline)
    assert sb_results_csv.load_memo(path, 'fp')['A'] == newer
    sb_results_csv.save_memo(path, 'fp', {'A': old}, baseline=baseline)
    assert sb_results_csv.load_memo(path, 'fp')['A'] == newer
