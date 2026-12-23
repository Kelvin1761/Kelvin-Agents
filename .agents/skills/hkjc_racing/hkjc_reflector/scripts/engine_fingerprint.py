"""HKJC 引擎指紋（I59）：回放每行寫低用緊邊版引擎，比較時對返正式版（origin/main）。

EXP-20261223-10：試閘同 F50 用咗 12-22 朝早嘅基準，漏咗當日重開嘅入分組件，逐匹對數先發現。
指紋 = 下面 SCORING 所有檔嘅 git blob 雜湊；唔使有 git 都計到（Colab 冇 .git）。SCORING 係
`colab_replay.HKJC_REPO_BUNDLE` 減走純評估工具，由測試鎖住。環境變數開關唔入指紋。
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
_HK = '.agents/skills/hkjc_racing/'
SCORING = (
    '.agents/scripts/build_comprehensive_stats.py',
    '.agents/scripts/hkjc_formline_dedupe.py',
    '.agents/scripts/hkjc_frozen_enrichment.py',
    '.agents/scripts/hkjc_enrichment_cache.py',
    '.agents/scripts/scrape_hkjc_horse_profile.py',
    '.agents/scripts/hkjc_standard_times.json',
    '.agents/scripts/hkjc_reference_sectionals.json',
    _HK + 'hkjc_race_extractor/scripts/extract_trackwork.py',
    _HK + 'hkjc_reflector/scripts/hkjc_eval_harness.py',   # 賽績線截數政策喺度
    _HK + 'hkjc_reflector/scripts/hkjc_history_foreign_identity.py',
    _HK + 'hkjc_reflector/scripts/hkjc_history_replay_eval.py',
    _HK + 'hkjc_reflector/scripts/hkjc_history_replay_pit.py',
    _HK + 'hkjc_reflector/scripts/hkjc_history_replay_profile.py',
    _HK + 'hkjc_reflector/scripts/pit_backtest.py',
    _HK + 'hkjc_reflector/scripts/pit_sources.py',
    _HK + 'hkjc_reflector/scripts/rescore_backtest.py',
    _HK + 'hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py',
    _HK + 'hkjc_wong_choi_auto/scripts/hkjc_official_injury.py',
    _HK + 'hkjc_wong_choi_auto/scripts/hkjc_same_course_times.py',
    _HK + 'hkjc_wong_choi_auto/scripts/hkjc_racing_engine',
    _HK + 'hkjc_wong_choi_auto/resources',
)


def _keep(rel: str) -> bool:
    return rel.endswith(('.py', '.json')) and '__pycache__' not in rel


def _digest(blobs: dict) -> str:
    return hashlib.sha256('\n'.join(f'{p} {s}' for p, s in sorted(blobs.items())).encode()).hexdigest()[:12]


def local(repo: Path = REPO) -> str:
    repo, blobs = Path(repo), {}
    for item in SCORING:
        root = repo / item
        for path in root.rglob('*') if root.is_dir() else [root]:
            rel = path.relative_to(repo).as_posix()
            if path.is_file() and _keep(rel):
                data = path.read_bytes()
                blobs[rel] = hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()
    return _digest(blobs)


def production(repo: Path = REPO, ref: str = 'origin/main') -> str | None:
    """正式版指紋；冇 git 或者冇呢個 ref → None。"""
    try:
        out = subprocess.run(['git', '-C', str(repo), 'ls-tree', '-r', '-z', ref, '--', *SCORING],
                             capture_output=True, text=True, check=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    rows = (r.split('\t', 1) for r in out.split('\0') if r)
    return _digest({rel: meta.split()[2] for meta, rel in rows if _keep(rel)})


def warnings(rows, prod: str | None) -> list:
    """基準檔對正式版；只提示，唔改判決。"""
    seen = {r.get('engine') for r in rows}
    if not seen:
        return []
    if prod is None:
        return ['⚠️ 攞唔到正式版引擎指紋，未能核對基準係咪最新。']
    if None in seen:
        return ['⚠️ 基準冇引擎指紋（舊回放），未能證明同正式版一致：判決前先用現行引擎重跑一個賽日逐匹對數。']
    if seen != {prod}:
        return [f"⚠️ 基準引擎（{'、'.join(sorted(seen))}）同正式版（{prod}）唔同：先查中間有冇改過入分，有就要重跑基準先判。"]
    return []
