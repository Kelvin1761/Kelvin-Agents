#!/usr/bin/env python3
"""Report experiment filenames in locally known remote refs missing from origin/main.

No fetch: results reflect the most recent fetch performed separately.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def git(repo: Path, *args: str, input_text: str | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], input=input_text, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    ).stdout


def missing_experiments(repo: Path) -> dict[str, list[str]]:
    refs = dict(line.split(" ", 1) for line in git(
        repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes/origin/"
    ).splitlines())
    main = "refs/remotes/origin/main"
    if main not in refs:
        raise RuntimeError("找不到 origin/main；未能比較")
    # Resolve all subtrees in one process, then scan identical trees only once.
    lines = git(repo, "cat-file", "--batch-check=%(objectname) %(objecttype)",
                input_text="".join(f"{sha}:docs/experiments\n" for sha in refs.values())).splitlines()
    trees: dict[str, list[str]] = {}
    main_tree = None
    for ref, line in zip(refs, lines):
        parts = line.split()
        if len(parts) != 2 or parts[1] != "tree":
            if ref == main:
                raise RuntimeError("origin/main 找不到 docs/experiments")
            continue
        trees.setdefault(parts[0], []).append(ref)
        if ref == main:
            main_tree = parts[0]
    def names(tree: str) -> set[str]:
        return {name for name in git(repo, "ls-tree", "-z", "--name-only", tree).split("\0")
                if name.startswith("EXP-") and name.endswith(".md")}
    baseline = names(main_tree)
    missing: dict[str, list[str]] = {}
    for tree, branches in trees.items():
        if tree == main_tree:
            continue
        for name in names(tree) - baseline:
            missing.setdefault(name, []).extend(ref.removeprefix("refs/remotes/") for ref in branches)
    return missing


def main() -> int:
    try:
        missing = missing_experiments(REPO)
    except (subprocess.CalledProcessError, OSError, RuntimeError) as exc:
        print(f"實驗記錄分支檢查失敗：{exc}")
        return 2
    if not missing:
        print("已知遠端分支冇 main 缺少嘅實驗記錄（未 fetch）")
        return 0
    print(f"{len(missing)} 份實驗記錄喺已知遠端分支但唔喺 origin/main（未 fetch）：")
    for name, branches in sorted(missing.items()):
        print(f"  docs/experiments/{name}：{', '.join(sorted(branches))}")
    return 10


if __name__ == "__main__":
    raise SystemExit(main())
