#!/usr/bin/env python3
"""Wong Choi × NotebookLM 知識庫打包器。

將 `docs/experiments/`（788+ 份實驗記錄）、`Wong Choi 模型說明/`、`AGENTS.md`、
`hypotheses.jsonl`、`gap_report.json` 及 `deep_research/` 打包成乾淨嘅 Markdown 來源檔，
控制每個檔低於 NotebookLM 單檔字數上限，並輸出 `manifest.json` 追蹤邊份有變動。

永遠唔會包含帳密、`.env`、或 raw holdout 數據。

用法：
  python3 wongchoi_notebook_pack.py
  python3 wongchoi_notebook_pack.py --out-dir /path/to/bundle
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import codex_delegate as delegate  # noqa: E402

MAX_CHARS_PER_BUNDLE = 1_200_000
EXP_DOMAINS = ("au", "hkjc", "nba", "tennis")


def default_out_dir() -> Path:
    return delegate.control_root() / "notebooklm_bundle"


def detect_experiment_domain(path: Path, text: str) -> str:
    """從檔名同首幾行判斷實驗所屬 domain。"""
    name = path.name.lower()
    for dom in EXP_DOMAINS:
        if f"-{dom}-" in name or name.startswith(f"{dom}-"):
            return dom
    head = text[:500].lower()
    if "hkjc" in head or "香港" in head or "沙田" in head or "跑馬地" in head:
        return "hkjc"
    if "tennis" in head or "網球" in head or "atp" in head or "wta" in head:
        return "tennis"
    if "nba" in head or "sgm" in head:
        return "nba"
    if "au " in head or "sportsbet" in head or "澳洲" in head:
        return "au"
    return "shared"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_chunked(
    out_dir: Path,
    stem: str,
    header: str,
    sections: list[tuple[str, str]],
    max_chars: int = MAX_CHARS_PER_BUNDLE,
) -> dict[str, str]:
    """將 sections 分組寫成 ≤max_chars 嘅一個或多個檔案，回傳 {filename: content}。"""
    chunks: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    cur_len = len(header)
    for title, body in sections:
        block = f"\n---\n\n## {title}\n\n{body.strip()}\n"
        if cur and cur_len + len(block) > max_chars:
            chunks.append(cur)
            cur = [(title, block)]
            cur_len = len(header) + len(block)
        else:
            cur.append((title, block))
            cur_len += len(block)
    if cur:
        chunks.append(cur)

    written: dict[str, str] = {}
    multi = len(chunks) > 1
    for idx, grp in enumerate(chunks, 1):
        fname = f"{stem}_part{idx}.md" if multi else f"{stem}.md"
        content = header + "".join(block for _, block in grp)
        (out_dir / fname).write_text(content, encoding="utf-8")
        written[fname] = content
    return written


def _read_safe(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _hypotheses_summary(ledger: Path) -> str:
    if not ledger.is_file():
        return "（暫無 hypotheses.jsonl）"
    lines = []
    for raw in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw.strip():
            continue
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        lines.append(
            f"- **{r.get('id')}** [{r.get('domain')}] state=`{r.get('state')}` "
            f"born={r.get('born')} | {r.get('title')} | cohort={r.get('cohort')} dir={r.get('direction')}"
        )
    return "\n".join(lines) if lines else "（暫無記錄）"


def pack_notebook_bundles(
    repo_root: Path | None = None,
    control_root: Path | None = None,
    out_dir: Path | None = None,
    max_chars: int = MAX_CHARS_PER_BUNDLE,
) -> dict:
    repo = Path(repo_root) if repo_root else REPO
    ctrl = Path(control_root) if control_root else delegate.control_root()
    dest = Path(out_dir) if out_dir else (ctrl / "notebooklm_bundle")
    dest.mkdir(parents=True, exist_ok=True)

    manifest_path = dest / "manifest.json"
    old_hashes: dict[str, str] = {}
    if manifest_path.is_file():
        try:
            prev = json.loads(manifest_path.read_text(encoding="utf-8"))
            old_hashes = {k: v.get("sha256", "") for k, v in (prev.get("files") or {}).items() if isinstance(v, dict)}
        except (OSError, ValueError):
            old_hashes = {}

    generated: dict[str, str] = {}

    # 1. Core rules & model docs
    core_sections: list[tuple[str, str]] = []
    for rel in ("AGENTS.md", "docs/model-evaluation-contract.md"):
        p = repo / rel
        if p.is_file():
            core_sections.append((rel, _read_safe(p)))
    model_doc_dir = repo / "Wong Choi 模型說明"
    if model_doc_dir.is_dir():
        for p in sorted(model_doc_dir.glob("*.md")):
            core_sections.append((f"Wong Choi 模型說明/{p.name}", _read_safe(p)))
    if core_sections:
        generated.update(_write_chunked(
            dest, "00_core_rules_and_models",
            "# Wong Choi 核心規則與模型說明\n", core_sections, max_chars=max_chars,
        ))

    # 2. Experiment INDEX
    index_path = repo / "docs" / "experiments" / "INDEX.md"
    if index_path.is_file():
        generated.update(_write_chunked(
            dest, "01_experiment_index",
            "# Wong Choi 實驗索引（INDEX.md）\n", [("docs/experiments/INDEX.md", _read_safe(index_path))],
            max_chars=max_chars,
        ))

    # 3. Learning state + deep research reports
    learn_sections: list[tuple[str, str]] = []
    hyp_text = _hypotheses_summary(ctrl / "learning" / "hypotheses.jsonl")
    learn_sections.append(("假設帳摘要（hypotheses.jsonl）", hyp_text))
    gap_file = ctrl / "learning" / "gap_report.json"
    if gap_file.is_file():
        learn_sections.append(("改善空間清單（gap_report.json）", f"```json\n{_read_safe(gap_file)[:120000]}\n```"))
    dr_dir = ctrl / "learning" / "deep_research"
    if dr_dir.is_dir():
        for p in sorted(dr_dir.glob("*.md")):
            learn_sections.append((f"Deep Research: {p.name}", _read_safe(p)))
    generated.update(_write_chunked(
        dest, "02_learning_state",
        "# Wong Choi 自學狀態、改善空間與 Deep Research\n", learn_sections, max_chars=max_chars,
    ))

    # 4. Experiments grouped by domain
    exp_dir = repo / "docs" / "experiments"
    by_domain: dict[str, list[tuple[str, str]]] = {}
    if exp_dir.is_dir():
        for p in sorted(exp_dir.glob("*.md")):
            if p.name in ("INDEX.md", "README.md"):
                continue
            txt = _read_safe(p)
            dom = detect_experiment_domain(p, txt)
            by_domain.setdefault(dom, []).append((p.name, txt))
    for dom, sections in sorted(by_domain.items()):
        generated.update(_write_chunked(
            dest, f"10_experiments_{dom}",
            f"# Wong Choi 實驗記錄 — {dom.upper()}\n", sections, max_chars=max_chars,
        ))

    # 清除今次唔再產生嘅舊 bundle .md 檔
    for existing in dest.glob("*.md"):
        if existing.name not in generated:
            existing.unlink(missing_ok=True)

    status_summary = {"new": [], "changed": [], "unchanged": []}
    files_meta: dict[str, dict] = {}
    for fname, content in sorted(generated.items()):
        h = _sha256(content)
        words = len(re.findall(r"\S+", content))
        files_meta[fname] = {"sha256": h, "chars": len(content), "approx_words": words}
        if fname not in old_hashes:
            status_summary["new"].append(fname)
        elif old_hashes[fname] != h:
            status_summary["changed"].append(fname)
        else:
            status_summary["unchanged"].append(fname)

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "out_dir": str(dest),
        "bundle_count": len(generated),
        "changes": status_summary,
        "files": files_meta,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", help="輸出資料夾（預設 <WongChoiControl>/notebooklm_bundle）")
    ap.add_argument("--max-chars", type=int, default=MAX_CHARS_PER_BUNDLE)
    args = ap.parse_args(argv)

    m = pack_notebook_bundles(out_dir=Path(args.out_dir) if args.out_dir else None, max_chars=args.max_chars)
    ch = m["changes"]
    print(f"✅ NotebookLM 知識包已更新：{m['out_dir']}（共 {m['bundle_count']} 份，<= {args.max_chars:,} 字元/份）")
    print(f"  新增：{len(ch['new'])}｜更新：{len(ch['changed'])}｜不變：{len(ch['unchanged'])}")
    for fname in ch["new"] + ch["changed"]:
        meta = m["files"][fname]
        print(f"  • {fname} ({meta['chars']:,} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
