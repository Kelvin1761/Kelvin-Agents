"""HKJC 引擎指紋（I59）：回放每行寫低用緊邊版引擎，比較時對返正式版（origin/main）。

EXP-20261223-10：試閘同 F50 用咗 12-22 朝早嘅基準，漏咗當日重開嘅入分組件，逐匹對數先發現。
指紋 = 引擎 package、resources 嘅 JSON 同評分入口嘅 git blob 雜湊；唔使有 git 都計到（Colab 冇 .git），
範圍只收 `colab_replay.HKJC_REPO_BUNDLE` 都會帶上去嘅檔。環境變數開關唔入指紋。
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

ENGINE = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto'
REPO = Path(__file__).resolve().parents[5]


def _keep(rel: str) -> bool:
    if rel in ('scripts/hkjc_auto_orchestrator.py', 'scripts/hkjc_same_course_times.py'):
        return True
    return (rel.startswith('scripts/hkjc_racing_engine/') and rel.endswith('.py')
            or rel.startswith('resources/') and rel.endswith('.json'))


def _digest(blobs: dict) -> str:
    return hashlib.sha256('\n'.join(f'{p} {s}' for p, s in sorted(blobs.items())).encode()).hexdigest()[:12]


def local(repo: Path = REPO) -> str:
    root = Path(repo) / ENGINE
    blobs = {}
    for path in root.rglob('*'):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and _keep(rel):
            data = path.read_bytes()
            blobs[rel] = hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()
    return _digest(blobs)


def production(repo: Path = REPO, ref: str = 'origin/main') -> str | None:
    """正式版指紋；冇 git 或者冇呢個 ref → None。"""
    try:
        out = subprocess.run(['git', '-C', str(repo), 'ls-tree', '-r', '-z', f'{ref}:{ENGINE}'],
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
