"""2026-12-26 香港賽績抽取審計嘅回歸測試。

已修（未修前呢幾條會紅）：
  第 3 項 晨操非原子寫檔 —— 寫到一半出錯會截斷碟上好檔
  撞鎖跳過更新 —— 撤回上輪鎖改動，保留原抓取行為
  第 5 項 starter PDF 固定暫存檔名 —— 同日並發會互踩
  第 8 項 排位表例外 exit 0 —— scan_lineup 只睇 returncode，會當半截名單係完整
  第 1 項 starter PDF 解析失敗仍當 fresh —— 而家非零退出＋要有 `## --- PAGE`

未准修（會改評分輸入），用 `xfail(strict=True)` 記低：今日會失敗＝條件屬實；
有人修好之後會變 XPASS → 紅，提醒拎走個 marker。詳情見
docs/plans/2026-12-26-audit-hhkengine.md。
  第 7 項 少過 8 格嘅 `tr.comment` 生出空馬區塊
"""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _load(name, alias):
    spec = importlib.util.spec_from_file_location(alias, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── 第 3 項 ────────────────────────────────────────────────────────────────
def test_trackwork_write_failure_keeps_previous_files(tmp_path):
    tw = _load("extract_trackwork", "extract_trackwork_audit")
    json_path = tmp_path / "2026-12-27 Race 1 晨操.json"
    md_path = tmp_path / "2026-12-27 Race 1 晨操.md"
    json_path.write_text('{"status": "ok", "horses": {"1": {}}}', encoding="utf-8")
    md_path.write_text("# 舊晨操\n", encoding="utf-8")
    # 孤立 surrogate 喺 utf-8 編碼時拋錯：模擬「寫到一半出事」。
    payload = {"race_no": 1, "extracted_at": "x", "window_days": 21,
               "status": "ok", "horses": {}, "source": "\ud800"}
    with pytest.raises(UnicodeEncodeError):
        tw.write_outputs(tmp_path, "2026-12-27", 1, payload)
    assert json_path.read_text(encoding="utf-8") == '{"status": "ok", "horses": {"1": {}}}'
    assert md_path.read_text(encoding="utf-8") == "# 舊晨操\n"
    assert not list(tmp_path.glob(".*.tmp")), "暫存檔要清走"


def test_trackwork_successful_write_unchanged(tmp_path):
    """修補唔可以改到成功寫出嚟嘅內容。"""
    tw = _load("extract_trackwork", "extract_trackwork_audit_ok")
    payload = {"race_no": 2, "extracted_at": "t", "window_days": 21,
               "status": "missing", "horses": {}}
    tw.write_outputs(tmp_path, "2026-12-27", 2, payload)
    assert (tmp_path / "2026-12-27 Race 2 晨操.json").read_text(encoding="utf-8") == \
        json.dumps(payload, ensure_ascii=False, indent=2)
    assert (tmp_path / "2026-12-27 Race 2 晨操.md").read_text(encoding="utf-8") == \
        tw.render_markdown(payload)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "2026-12-27 Race 2 晨操.json", "2026-12-27 Race 2 晨操.md"]


# ── 第 4 項 ────────────────────────────────────────────────────────────────
def test_barrier_trials_update_does_not_skip_when_lock_is_held(tmp_path, monkeypatch):
    fcntl = pytest.importorskip("fcntl")
    bt = _load("extract_barrier_trials", "barrier_lock_regression")
    path = tmp_path / "trials.json"
    path.write_text(json.dumps({"trials": {}, "scraped": ["2026-01-01"], "empty": []}))
    calls = []
    monkeypatch.setattr(bt, "fetch_url", lambda url, **kw: calls.append(url) or "<html></html>")
    monkeypatch.setattr(bt.time, "sleep", lambda _: None)
    with open(path.with_name(path.name + ".lock"), "a") as other:
        fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        bt.update(path, today=dt.date(2026, 1, 3))
    assert calls, "撞鎖唔可以靜靜跳過抓取"




# ── 第 5 項 ────────────────────────────────────────────────────────────────
def test_starter_pdf_downloads_use_distinct_temp_files(monkeypatch):
    pytest.importorskip("requests")
    pytest.importorskip("pdfplumber")
    sp = _load("extract_starter_pdf", "extract_starter_pdf_audit")
    monkeypatch.setattr(sp.requests, "get",
                        lambda *a, **k: SimpleNamespace(status_code=200, content=b"%PDF-x"))
    first = sp.download_pdf("20261227")
    second = sp.download_pdf("20261227")
    try:
        assert first != second, "同日兩個進程唔可以共用同一個暫存 PDF"
        assert Path(first).read_bytes() == b"%PDF-x"
    finally:
        for p in (first, second):
            Path(p).unlink(missing_ok=True)


# ── 第 8 項 ────────────────────────────────────────────────────────────────
def test_racecard_exception_returns_nonzero_and_keeps_stdout_error(monkeypatch, capsys):
    rc = _load("extract_racecard", "extract_racecard_audit")

    def boom(*a, **k):
        raise OSError("network broke")

    monkeypatch.setattr(rc.urllib.request, "urlopen", boom)
    code = rc.extract_racecard(
        "https://racing.hkjc.com/zh-hk/local/information/racecard?racedate=2026/12/27&Racecourse=ST&RaceNo=1")
    out = capsys.readouterr()
    assert code == 1
    # batch_extract 仍然靠 stdout 嗰行 `Error:` 出診斷；scan_lineup 靠 stderr。
    assert any(line.startswith("Error:") for line in out.out.splitlines())
    assert "network broke" in out.err


class KnownExtractorBug(AssertionError):
    """只標記已核實嘅指定缺陷；其他錯誤必須令測試失敗。"""


# ── 第 1 項 ────────────────────────────────────────────────────────────────
_GOOD_PDF_MD = "=== HKJC 全日出賽馬匹資料 (20261227) ===\n## --- PAGE 1 ---\n" + "舊好檔 " * 40
_HEADER_ONLY = "=== HKJC 全日出賽馬匹資料 (20261227) ===\n【AI 閱讀指南】" + "x" * 200 + "\n"


def _run_starter(batch, tmp_path, monkeypatch, stdout, returncode, stderr=""):
    monkeypatch.setattr(batch.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=returncode, stdout=stdout, stderr=stderr))
    return batch.extract_starter_pdf("20261227", str(tmp_path), "12-27")


def test_corrupt_starter_pdf_exits_nonzero(tmp_path, capsys):
    pytest.importorskip("pdfplumber")
    sp = _load("extract_starter_pdf", "extract_starter_pdf_audit_bad")
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf at all")
    with pytest.raises(SystemExit) as exc:
        sp.extract_pdf_data(str(bad), "20261227")
    assert exc.value.code != 0
    assert "Error parsing PDF" in capsys.readouterr().err
    assert not bad.exists(), "暫存 PDF 照樣要刪"


def test_normal_starter_pdf_has_pages_and_is_fresh(tmp_path, monkeypatch, capsys):
    pytest.importorskip("pdfplumber")
    sp = _load("extract_starter_pdf", "extract_starter_pdf_audit_ok")
    batch = _load("batch_extract", "batch_extract_audit_ok")
    pages = [SimpleNamespace(extract_text=lambda: "1 甲馬  騎師甲  練甲\n" * 20)]
    monkeypatch.setattr(sp.pdfplumber, "open", lambda p: contextlib.nullcontext(SimpleNamespace(pages=pages)))
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF")
    sp.extract_pdf_data(str(pdf), "20261227")  # 唔應該 SystemExit
    out = capsys.readouterr().out
    assert "## --- PAGE 1 ---" in out
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ok, error, state = _run_starter(batch, out_dir, monkeypatch, out, 0)
    assert (ok, error, state) == (True, "", "fresh")
    assert (out_dir / "12-27 全日出賽馬匹資料 (PDF).md").read_text(encoding="utf-8") == out


@pytest.mark.parametrize("returncode,stderr", [(1, "Error parsing PDF: truncated"), (0, "")])
def test_truncated_starter_pdf_keeps_old_good_file(tmp_path, monkeypatch, returncode, stderr):
    """截斷：得表頭冇 PAGE。唔理 exit code，都唔可以蓋舊好檔，仲要報錯。"""
    batch = _load("batch_extract", "batch_extract_audit_trunc")
    path = tmp_path / "12-27 全日出賽馬匹資料 (PDF).md"
    path.write_text(_GOOD_PDF_MD, encoding="utf-8")
    ok, error, state = _run_starter(batch, tmp_path, monkeypatch, _HEADER_ONLY, returncode, stderr)
    assert (ok, state) == (False, "kept")
    assert path.read_text(encoding="utf-8") == _GOOD_PDF_MD
    assert ("truncated" if returncode else "PAGE") in error


def test_unpublished_starter_pdf_is_soft_warning(tmp_path, monkeypatch, capsys):
    """404 未公布：PDF 報 missing 兼照報原因，但成個抽取照 ready、exit 0（排程唔紅）。"""
    batch = _load("batch_extract", "batch_extract_audit_404")
    msg = "Failed to download PDF from https://x/20261227_starter_all_chi.pdf. Status code: 404\n"
    ok, error, state = _run_starter(batch, tmp_path, monkeypatch, msg, 1)
    assert (ok, state) == (False, "missing")
    assert "404" in error
    monkeypatch.setattr(sys, "argv", ["batch", "--base_url", "https://example.test/?racedate=2026/12/27",
                                      "--races", "1", "--output_dir", str(tmp_path)])
    monkeypatch.setattr(batch, "extract_single_race", lambda r, *a: {"race": r, "racecard_ok": True, "formguide_ok": True, "racecard_state": "fresh", "formguide_state": "fresh", "errors": []})
    monkeypatch.setattr(batch, "_latest_known_runs", lambda *a: {})
    monkeypatch.setattr(batch, "extract_trackwork_meeting", lambda *a: {"ok": True, "races": {1: {"json_ok": True, "md_ok": True}}, "error": ""})
    monkeypatch.setattr(batch, "update_barrier_trials", lambda: None)
    batch.main()  # 冇 SystemExit ＝ exit 0
    readiness = json.loads((tmp_path / "Extraction_Readiness.json").read_text(encoding="utf-8"))
    assert readiness["status"] == "ready"
    assert readiness["starter_pdf_soft_fail"] and "404" in readiness["starter_pdf_error"]


# ── 第 7 項（未准修）────────────────────────────────────────────────────────
_FG_HTML = """<table>
<tr class="comment"><td>1 甲馬</td><td>(3)</td><td>1100</td><td>126</td><td>騎師甲</td><td>練甲</td><td>x</td><td>x</td></tr>
<tr class="data-row"><td>01/12/2026</td><td>14</td><td>沙田</td><td>3</td><td>1100</td><td>126</td><td>騎師甲</td><td>2/12</td><td>80</td><td></td></tr>
<tr class="comment"><td>提示列</td></tr>
<tr class="data-row"><td>02/11/2026</td><td>30</td><td>沙田</td><td>5</td><td>1100</td><td>126</td><td>騎師甲</td><td>9/12</td><td>70</td><td></td></tr>
</table>"""


@pytest.mark.xfail(strict=True, raises=KnownExtractorBug, reason="審計第 7 項：會改賽績輸出（評分輸入），未批；見 docs/plans/2026-12-26-audit-hhkengine.md")
def test_short_comment_row_does_not_emit_blank_runner(monkeypatch):
    pytest.importorskip("bs4")
    pytest.importorskip("playwright.sync_api")
    fg = _load("extract_formguide_playwright", "extract_formguide_audit")

    page = SimpleNamespace(goto=lambda *a, **k: None, wait_for_timeout=lambda ms: None,
                           content=lambda: _FG_HTML)
    browser = SimpleNamespace(new_page=lambda: page, close=lambda: None)

    @contextlib.contextmanager
    def fake_playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch=lambda **k: browser))

    monkeypatch.setattr(fg, "sync_playwright", fake_playwright)
    out = fg.extract_formguide(
        "https://racing.hkjc.com/zh-hk/local/info/speedpro/formguide?racedate=2026/12/27&Racecourse=ST&RaceNo=1")
    number_lines = [l for l in out.splitlines() if l.startswith("馬號:")]
    assert "馬號: 1" in number_lines, "缺少正常馬匹，唔能夠確認缺陷"
    nonempty = [line for line in number_lines if line.strip() != "馬號:"]
    assert all(re.fullmatch(r"馬號: \d+", line) for line in nonempty), number_lines
    if len(nonempty) != len(number_lines):
        raise KnownExtractorBug(f"空馬號: {number_lines}")


def test_trackwork_fail_soft_reports_write_failure(tmp_path, monkeypatch, capsys):
    tw = _load("extract_trackwork", "trackwork_write_failure_cli")
    monkeypatch.setattr(sys, "argv", ["trackwork", "--output_dir", str(tmp_path), "--fail-soft"])
    def fail(args):
        raise OSError("disk write failed")
    monkeypatch.setattr(tw, "run", fail)
    with pytest.raises(SystemExit) as exc:
        tw.main()
    assert exc.value.code != 0
    assert "disk write failed" in capsys.readouterr().err


def test_trackwork_batch_reports_failure_with_old_files(tmp_path, monkeypatch):
    batch = _load("batch_extract", "trackwork_batch_failure")
    for suffix in ("json", "md"):
        (tmp_path / f"2026-12-27 Race 1 晨操.{suffix}").write_text("x" * 150)
    monkeypatch.setattr(batch.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stderr="disk write failed"))
    result = batch.extract_trackwork_meeting("url", [1], str(tmp_path), "12-27")
    assert result["races"][1]["json_ok"] and result["races"][1]["md_ok"]
    assert result["error"] == "disk write failed"
    assert result["ok"]  # 現有檔案仍可用；error 另外記錄刷新失敗


def test_starter_pdf_write_error_cleans_temp(monkeypatch, tmp_path):
    import tempfile
    sp = _load("extract_starter_pdf", "starter_write_failure")
    monkeypatch.setattr(sp.requests, "get", lambda *a, **k: SimpleNamespace(status_code=200, content=b"pdf"))
    real_temp = tempfile.NamedTemporaryFile
    def failing_temp(*args, **kwargs):
        f = real_temp(*args, dir=tmp_path, **kwargs)
        class Wrapper:
            name = f.name
            def __enter__(self): return self
            def __exit__(self, *args): f.close()
            def write(self, content): raise OSError("disk write failed")
        return Wrapper()
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", failing_temp)
    with pytest.raises(OSError, match="disk write failed"):
        sp.download_pdf("20261227")
    assert list(tmp_path.iterdir()) == []


def test_trackwork_final_summary_warns_on_refresh_failure(tmp_path, monkeypatch, capsys):
    batch = _load("batch_extract", "batch_summary_regression")
    monkeypatch.setattr(sys, "argv", ["batch", "--base_url", "https://example.test/?racedate=2026/12/27", "--races", "1", "--output_dir", str(tmp_path)])
    monkeypatch.setattr(batch, "extract_starter_pdf", lambda *a: (True, "", "fresh"))
    monkeypatch.setattr(batch, "extract_single_race", lambda r, *a: {"race": r, "racecard_ok": True, "formguide_ok": True, "racecard_state": "fresh", "formguide_state": "fresh", "errors": []})
    monkeypatch.setattr(batch, "_latest_known_runs", lambda *a: {})
    monkeypatch.setattr(batch, "extract_trackwork_meeting", lambda *a: {"ok": True, "races": {1: {"json_ok": True, "md_ok": True}}, "error": "disk write failed"})
    monkeypatch.setattr(batch, "update_barrier_trials", lambda: None)
    batch.main()
    summary = capsys.readouterr().out.split("📊 Summary:", 1)[1]
    assert "晨操 Trackwork: 1/1" in summary
    assert "刷新失敗" in summary
    assert "✅ 晨操 Trackwork" not in summary


@pytest.mark.parametrize('timeout', [False, True])
def test_legacy_starter_survives_failed_refresh(tmp_path, monkeypatch, timeout):
    batch = _load('batch_extract', 'batch_legacy_refresh')
    path = tmp_path / '12-27 全日出賽馬匹資料 (PDF).md'
    legacy = '=== HKJC 全日出賽馬匹資料 (20261227) ===\n## 騎師榜及出賽場次分佈表\n' + '傷患記錄 馬匹資料\n' * 30
    path.write_text(legacy, encoding='utf-8')
    if timeout:
        def fail(*args, **kwargs):
            raise batch.subprocess.TimeoutExpired('extract', 180)
        monkeypatch.setattr(batch.subprocess, 'run', fail)
    else:
        monkeypatch.setattr(batch.subprocess, 'run', lambda *a, **k: SimpleNamespace(
            returncode=1, stdout='Failed to download PDF from https://example.test/file. Status code: 404', stderr=''))
    for _ in range(2):
        ok, error, state = batch.extract_starter_pdf('20261227', str(tmp_path), '12-27')
        assert not ok and error and state == 'kept'
        assert path.read_text(encoding='utf-8') == legacy


def test_starter_404_status_survives_warning_and_long_url(tmp_path, monkeypatch):
    batch = _load('batch_extract', 'batch_warning_404')
    msg = 'Failed to download PDF from https://example.test/' + 'x' * 200 + '. Status code: 404\n'
    ok, error, state = _run_starter(batch, tmp_path, monkeypatch, msg, 1, 'warnings.warn(\n')
    assert not ok and state == 'missing'
    assert '404' in error[:120]
