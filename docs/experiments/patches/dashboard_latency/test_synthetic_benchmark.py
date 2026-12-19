from synthetic_benchmark import run


def test_synthetic_pipelines_preserve_guard_and_show_feed_failure_counterexample():
    result = run()
    assert result['synthetic_only'] is True
    for platform, before in (('au', 3), ('hkjc', 2)):
        item = result['result'][platform]
        assert item['equivalent'] and item['embedded_payload_equal'] and item['html_shell_equal']
        assert item['baseline']['renders'] == before and item['candidate']['renders'] == 1
        assert item['guard_accepts_intended'] and item['guard_blocks_removed_hk']
        error = result['final_feed_failure'][platform]
        assert not error['equal'] and error['baseline_preserved_tennis'] and not error['candidate_preserved_tennis']
