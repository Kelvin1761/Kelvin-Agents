import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT.parents[2] / 'scripts'))
import engine_fingerprint as fp  # noqa: E402


def _repo(tmp_path):
    e = tmp_path / fp.ENGINE
    for rel in ('scripts/hkjc_racing_engine/scoring.py', 'resources/w.json', 'scripts/hkjc_auto_orchestrator.py',
                'scripts/hkjc_shadow_monitor.py', 'tests/test_x.py'):
        (e / rel).parent.mkdir(parents=True, exist_ok=True)
        (e / rel).write_text('a = 1\n', encoding='utf-8')
    git = lambda *a: subprocess.run(['git', '-C', str(tmp_path), *a], check=True, capture_output=True)  # noqa: E731
    git('init', '-q')
    git('add', '-A')
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
    return e


def test_files_and_git_give_the_same_fingerprint(tmp_path):
    e = _repo(tmp_path)
    assert fp.local(tmp_path) == fp.production(tmp_path, 'HEAD')
    (e / 'scripts/hkjc_shadow_monitor.py').write_text('a = 2\n')       # 唔入分、唔上雲端
    (e / 'scripts/hkjc_racing_engine/__pycache__').mkdir()
    (e / 'scripts/hkjc_racing_engine/__pycache__/x.pyc').write_text('z')
    assert fp.local(tmp_path) == fp.production(tmp_path, 'HEAD')
    (e / 'resources/w.json').write_text('a = 9\n')                     # 位元組數一樣都要捉到
    assert fp.local(tmp_path) != fp.production(tmp_path, 'HEAD')
    assert fp.production(tmp_path, 'nope') is None


def test_warnings_only_when_baseline_is_stale_or_unknown():
    assert fp.warnings([{'engine': 'a'}], 'a') == []
    assert '唔同' in fp.warnings([{'engine': 'a'}, {'engine': 'b'}], 'a')[0]
    assert '冇引擎指紋' in fp.warnings([{}], 'a')[0]
    assert '攞唔到' in fp.warnings([{'engine': 'a'}], None)[0]


def test_cloud_bundle_gives_the_same_fingerprint(tmp_path):
    import colab_replay
    repo = ROOT.parents[3]
    for rel in colab_replay.HKJC_REPO_BUNDLE:
        if not rel.startswith(fp.ENGINE):
            continue
        src, dst = repo / rel, tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst) if src.is_dir() else shutil.copy(src, dst)
    assert fp.local(tmp_path) == fp.local(repo)
    assert any(rel.endswith('/engine_fingerprint.py') for rel in colab_replay.HKJC_REPO_BUNDLE)
