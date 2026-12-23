import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT.parents[2] / 'scripts'))
import engine_fingerprint as fp  # noqa: E402


ENGINE = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/'


def _repo(tmp_path):
    for rel in (ENGINE + 'scripts/hkjc_racing_engine/scoring.py', ENGINE + 'resources/w.json',
                ENGINE + 'scripts/hkjc_shadow_monitor.py', '.agents/scripts/hkjc_standard_times.json'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text('a = 1\n', encoding='utf-8')
    git = lambda *a: subprocess.run(['git', '-C', str(tmp_path), *a], check=True, capture_output=True)  # noqa: E731
    git('init', '-q')
    git('add', '-A')
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
    return tmp_path


def test_files_and_git_give_the_same_fingerprint(tmp_path):
    repo = _repo(tmp_path)
    same = lambda: fp.local(repo) == fp.production(repo, 'HEAD')  # noqa: E731
    assert same()
    (repo / ENGINE / 'scripts/hkjc_shadow_monitor.py').write_text('a = 2\n')       # 唔入分
    (repo / ENGINE / 'scripts/hkjc_racing_engine/__pycache__').mkdir()
    (repo / ENGINE / 'scripts/hkjc_racing_engine/__pycache__/x.py').write_text('z')
    assert same()
    for rel in (ENGINE + 'resources/w.json', '.agents/scripts/hkjc_standard_times.json'):
        (repo / rel).write_text('a = 9\n')                     # 位元組數一樣都要捉到
        assert not same()
        (repo / rel).write_text('a = 1\n')
        assert same()
    assert fp.production(repo, 'nope') is None


def test_warnings_only_when_baseline_is_stale_or_unknown():
    assert fp.warnings([{'engine': 'a'}], 'a') == []
    assert '唔同' in fp.warnings([{'engine': 'a'}, {'engine': 'b'}], 'a')[0]
    assert '冇引擎指紋' in fp.warnings([{}], 'a')[0]
    assert '攞唔到' in fp.warnings([{'engine': 'a'}], None)[0]


def test_every_cloud_file_is_fingerprinted_or_known_not_to_score(tmp_path):
    import colab_replay
    not_scoring = {
        'wongchoi_paths.py', '.agents/skills/shared_racing/scripts/corpus_exclusions.py',
        '.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_result_position.py',
        '.agents/skills/shared_racing/eval_metrics.py', '.agents/skills/shared_racing/model_evaluation_decision.py',
        '.agents/skills/shared_racing/scripts/corpus_paths.py',
        '.agents/skills/hkjc_racing/hkjc_reflector/scripts/engine_fingerprint.py',
        '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_eval_harness.py',
    }
    bundle = set(colab_replay.HKJC_REPO_BUNDLE)
    assert bundle - not_scoring == set(fp.SCORING)     # 新增打包檔要揀邊：入指紋定寫明唔入分
    repo = ROOT.parents[3]
    for rel in bundle:
        src, dst = repo / rel, tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst) if src.is_dir() else shutil.copy(src, dst)
    assert fp.local(tmp_path) == fp.local(repo)


def test_cloud_parity_ignores_the_stamp(tmp_path):
    import colab_replay
    row = '{"date": "2021-01-01", "meeting": "m", "race": 1, "horses": [{"n": 1, "raw": 60.0}]%s}\n'
    (tmp_path / 'a.jsonl').write_text(row % '')
    (tmp_path / 'b.jsonl').write_text(row % ', "engine": "x"')
    assert colab_replay.compare(tmp_path / 'a.jsonl', tmp_path / 'b.jsonl', {'2021-01-01'}, platform='hkjc')['races'] == 1
