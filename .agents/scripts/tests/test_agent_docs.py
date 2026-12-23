"""守住俾 agent 讀嘅文件：規則唔准被 Codex 靜靜截走，skill 唔准叫人行已刪嘅腳本。

2026-12-23：AGENTS.md 68 KB，Codex 預設只讀頭 32 KiB，成節「改模型嘅規矩」冇人收到；
兩個 skill 叫人行 12-11 已刪嘅 au_source_coverage_audit.py。兩樣都冇任何測試紅燈。
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".agents" / "scripts"))
import codex_delegate as cd  # noqa: E402

SKILLS = sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md"))
REPO_SCRIPT = re.compile(
    r"(?<![\w/.~-])(?:\./)?((?:\.agents|\.claude|docs|tennis-wong-choi|Horse_Racing_Dashboard)/[\w./-]+\.(?:py|sh))\b")
ROOT_SHELL = re.compile(r"(?<![\w/.~-])\./([\w-]+\.sh)\b")      # ./檢查.sh、./健康.sh
SHORT_NAME = re.compile(r"`(\w+\.py)\b")                          # `au_logloss_ruler.py BASE.json`
TRACKED = {Path(p).name for p in subprocess.run(
    ["git", "-C", str(ROOT), "ls-files", "-z", "*.py"], capture_output=True, encoding="utf-8", check=True,
).stdout.split("\0") if p}


def missing_scripts(text: str) -> list:
    paths = set(REPO_SCRIPT.findall(text)) | set(ROOT_SHELL.findall(text))
    return sorted({p for p in paths if not (ROOT / p).is_file()} | (set(SHORT_NAME.findall(text)) - TRACKED))


def top_level_toml(text: str) -> str:
    return re.split(r"(?m)^[ \t]*\[", text)[0]


def test_agents_md_fits_codex_limit():
    size = (ROOT / "AGENTS.md").stat().st_size
    assert size <= cd.PROJECT_DOC_MAX_BYTES, (
        f"AGENTS.md {size} bytes 大過 Codex 上限 {cd.PROJECT_DOC_MAX_BYTES}，後半會靜靜截走；縮短佢，唔好只加上限")


def test_every_codex_run_and_repo_config_raise_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "archive_write_dir", lambda: None)
    setting = f"project_doc_max_bytes={cd.PROJECT_DOC_MAX_BYTES}"
    for role in cd.ROLES:
        command = cd.build_command(role, tmp_path, tmp_path / "out.md", model="m", effort="low")
        assert command[command.index(setting) - 1] == "-c"
    # 直接開 Codex（唔經派工腳本）靠 repo 設定；要喺第一個 [table] 之前先係頂層 key
    top_level = top_level_toml((ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert re.search(rf"(?m)^project_doc_max_bytes = {cd.PROJECT_DOC_MAX_BYTES}$", top_level)


def test_skills_only_name_scripts_that_exist():
    assert SKILLS
    broken = {p.parent.name: missing for p in SKILLS if (missing := missing_scripts(p.read_text(encoding="utf-8")))}
    assert not broken, f"skill 引用咗唔存在嘅腳本：{broken}"


def test_missing_script_detector_catches_a_deleted_script():
    assert missing_scripts("python3 .agents/scripts/no_such_script.py") == [".agents/scripts/no_such_script.py"]
    assert missing_scripts("python3 ./.agents/scripts/gone.py") == [".agents/scripts/gone.py"]
    assert missing_scripts("./冇呢個.sh") == ["冇呢個.sh"]
    assert missing_scripts("`no_such_ruler.py BASE.json`") == ["no_such_ruler.py"]
    assert missing_scripts("python3 .agents/scripts/codex_delegate.py `au_logloss_ruler.py A` ./健康.sh") == []


def test_indented_table_is_not_top_level():
    assert "project_doc_max_bytes" not in top_level_toml("  [features]\nproject_doc_max_bytes = 131072\n")


def test_agents_md_stays_slim_and_its_guides_exist():
    """2026-12-23 由 69 KB 瘦身：細節放 docs/agent-guide，主檔只留規則。加長之前先諗可唔可以放 guide。"""
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert len(text.encode("utf-8")) <= 48 * 1024
    linked = set(re.findall(r"\]\((docs/agent-guide/[\w.-]+\.md)\)", text))
    on_disk = {str(p.relative_to(ROOT)) for p in (ROOT / "docs" / "agent-guide").glob("*.md")}
    assert linked == on_disk
