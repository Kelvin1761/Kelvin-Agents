"""每個 `_keep_valid_candidate` 嘅 caller 都要跟得住佢個 signature。

2026-09-05 嘅故障：`_keep_valid_candidate` 由回兩個值改成回三個值，但三個
call site 只改咗兩個。漏咗嗰個係 `extract_starter_pdf`，於是：

    ok, error = _keep_valid_candidate(...)   → ValueError

而個 `except Exception` 將呢個 **code bug** 當成 **來源失敗** 報出去。
因為 `starter_pdf_ready` 係發佈閘 `ready = pdf and 排位表 and 賽績` 嘅硬條件，
2026-09-06 沙田 22 次 run **0 次過閘**（PDF 佔 20 次），而抽取器本身
11.2 秒、exit 0、輸出 252 KB 完全正常。

點解走漏：舊測試只直接測 `_keep_valid_candidate`，而整批測試將
`extract_single_race` mock 咗 —— 冇一個測試 call 過 `extract_starter_pdf`。
下面補返呢個缺口，並加一個結構閘防止第四個 caller 再走漏。
"""
from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path
from unittest import mock

import json

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "batch_extract.py"
_SPEC = importlib.util.spec_from_file_location("batch_extract_contracts", SCRIPT)
batch = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(batch)

VALID_PDF = "=== HKJC 全日出賽馬匹資料 (20260906) ===\n## --- PAGE 1 ---\n" + ("馬匹資料 " * 40)


def _completed(stdout, returncode=0):
    return subprocess.CompletedProcess(args=["x"], returncode=returncode,
                                       stdout=stdout, stderr="")


# ─────────────────────────── 結構閘 ───────────────────────────

def test_every_keep_valid_candidate_caller_unpacks_three():
    """呢個先係真正防再犯嘅閘：漏改一個 caller 即刻紅。"""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        func = node.value.func
        if getattr(func, "id", None) != "_keep_valid_candidate":
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Tuple) or len(target.elts) != 3:
            bad.append(node.lineno)
    assert not bad, f"呢啲行冇解包三個值：{bad}"


def test_there_are_still_three_callers():
    """如果加咗第四個 caller，上面個閘要照睇到 —— 呢個係提醒改測試。"""
    src = SCRIPT.read_text(encoding="utf-8")
    assert src.count("_keep_valid_candidate(") == 4  # 1 個定義 + 3 個 caller


# ─────────────────────── extract_starter_pdf ───────────────────────

def test_starter_pdf_success_returns_three_values(tmp_path):
    with mock.patch.object(batch.subprocess, "run", return_value=_completed(VALID_PDF)):
        ok, error, state = batch.extract_starter_pdf("20260906", str(tmp_path), "09-06")
    assert ok is True
    assert error == ""
    assert state == "fresh"
    assert (tmp_path / "09-06 全日出賽馬匹資料 (PDF).md").exists()


def test_starter_pdf_timeout_keeps_the_valid_file_on_disk(tmp_path):
    """抽取器 timeout ≠ 冇數據。碟上有效嘅 PDF 要報 `kept`。"""
    path = tmp_path / "09-06 全日出賽馬匹資料 (PDF).md"
    path.write_text(VALID_PDF, encoding="utf-8")
    with mock.patch.object(batch.subprocess, "run",
                           side_effect=subprocess.TimeoutExpired("x", 90)):
        ok, error, state = batch.extract_starter_pdf("20260906", str(tmp_path), "09-06")
    assert ok is False           # 閘冇放寬：只有 fresh 先算過
    assert state == "kept"       # 但警報要講得出「其實有檔」
    assert "TimeoutExpired" in error
    assert path.read_text(encoding="utf-8") == VALID_PDF


def test_starter_pdf_timeout_with_nothing_on_disk_is_missing(tmp_path):
    with mock.patch.object(batch.subprocess, "run",
                           side_effect=subprocess.TimeoutExpired("x", 90)):
        ok, _error, state = batch.extract_starter_pdf("20260906", str(tmp_path), "09-06")
    assert ok is False
    assert state == "missing"


def test_a_bug_in_our_own_code_is_not_swallowed_as_a_source_failure(tmp_path):
    """呢個就係 2026-09-05 嗰個故障嘅形狀。

    一個 `TypeError`（我哋自己嘅 bug）唔可以再變成 `(False, "...")` 靜靜報
    「HKJC 未 ready」—— 佢要炸出嚟，等人一眼睇到係 code 壞咗。
    """
    with mock.patch.object(batch.subprocess, "run", side_effect=TypeError("boom")):
        with pytest.raises(TypeError):
            batch.extract_starter_pdf("20260906", str(tmp_path), "09-06")


# ────────────────────── extract_trackwork_meeting ──────────────────────

def _write_trackwork(tmp_path, races):
    for r in races:
        (tmp_path / f"2026-09-06 Race {r} 晨操.json").write_text("x" * 500, encoding="utf-8")
        (tmp_path / f"2026-09-06 Race {r} 晨操.md").write_text("y" * 200, encoding="utf-8")


def test_trackwork_timeout_still_counts_the_files_already_written(tmp_path):
    """`extract_trackwork.py` 逐場寫檔，所以 timeout 殺咗佢之後，
    已經寫好嗰批仍然完整 —— 個檢查唔可以連帶被跳過。"""
    _write_trackwork(tmp_path, range(1, 11))
    with mock.patch.object(batch.subprocess, "run",
                           side_effect=subprocess.TimeoutExpired("x", 300)):
        out = batch.extract_trackwork_meeting("http://x", list(range(1, 11)),
                                              str(tmp_path), "09-06")
    assert out["ok"] is True
    assert sum(1 for v in out["races"].values() if v["json_ok"] and v["md_ok"]) == 10
    assert "TimeoutExpired" in out["error"]


def test_trackwork_timeout_with_no_files_reports_zero(tmp_path):
    with mock.patch.object(batch.subprocess, "run",
                           side_effect=subprocess.TimeoutExpired("x", 300)):
        out = batch.extract_trackwork_meeting("http://x", [1, 2], str(tmp_path), "09-06")
    assert out["ok"] is False
    assert sum(1 for v in out["races"].values() if v["json_ok"] and v["md_ok"]) == 0


def test_trackwork_partial_write_is_counted_partially(tmp_path):
    _write_trackwork(tmp_path, [1, 2, 3])
    with mock.patch.object(batch.subprocess, "run",
                           side_effect=subprocess.TimeoutExpired("x", 300)):
        out = batch.extract_trackwork_meeting("http://x", list(range(1, 11)),
                                              str(tmp_path), "09-06")
    assert sum(1 for v in out["races"].values() if v["json_ok"] and v["md_ok"]) == 3


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))


# ───────────────────── 發佈閘：starter PDF 係軟閘 ─────────────────────
#
# 2026-11-03 起 starter PDF 唔再入 `ready`。佢喺評分入面嘅唯一用途係自購馬海外
# 往績，而 `inject_hkjc_fact_anchors` 喺 PDF 冇海外節時會逐匹改用 fsc 來港前賽績。
# 以前 PDF 一斷就卡死成個場次（2026-09-06 沙田 22 次 run 有 20 次卡喺 PDF）。
# 排位表同賽績照樣要 fresh —— 佢哋決定名單，鬆咗退出馬就會返晒嚟。

def _gate_source():
    return SCRIPT.read_text(encoding="utf-8")


def test_ready_no_longer_depends_on_the_pdf():
    src = _gate_source()
    ready = src[src.index("    ready = total_rc"):].splitlines()[0]
    # 2026-11-22（Kelvin）：賽績 fresh，或者舊檔逐匹對得上 fresh 排位表（`usable_fg`）。
    assert ready.strip() == "ready = total_rc == len(races) and usable_fg == len(races)"
    assert "pdf_gate =" not in src


def test_racecards_and_formguides_still_require_fresh():
    """`total_rc` / `total_fg` 數嘅係 `*_ok`（今次刷新成功），唔係 `*_valid`。"""
    src = _gate_source()
    assert "total_rc = sum(1 for r in all_results if r['racecard_ok'])" in src
    assert "total_fg = sum(1 for r in all_results if r['formguide_ok'])" in src
    # 舊賽績檔要排位表今次 fresh 先有資格頂上，而且要過逐匹對照。
    assert "and result.get('racecard_ok')" in src
    assert "_kept_formguide_matches_racecard(" in src
    assert "usable_fg = sum(1 for r in all_results if r.get('formguide_usable'))" in src


def test_an_unknown_gate_mode_falls_back_to_strict():
    """打錯字唔可以靜靜變成另一個模式 —— 一定要 fail closed 兼記低 strict。"""
    src = _gate_source()
    idx = src.index("gate_mode = os.environ.get")
    block = src[idx:src.index("    ready = total_rc")]
    assert 'gate_mode not in ("strict", "field_change")' in block
    assert "當 strict 處理" in block


def test_the_default_is_strict():
    assert 'os.environ.get("WC_HKJC_GATE", "strict")' in _gate_source()


def test_the_gate_mode_and_pdf_soft_fail_are_recorded_in_the_manifest():
    """事後要查得返「呢次係用邊個閘過嘅」同「PDF 有冇出事」。"""
    src = _gate_source()
    assert '"gate_mode": gate_mode,' in src
    assert '"starter_pdf_gate": "soft",' in src
    assert '"starter_pdf_soft_fail": starter_pdf_soft_fail,' in src


def _run_main(tmp_path, monkeypatch, pdf_result, formguide_ok=True, race_result=None):
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), "--base_url",
        "https://racing.hkjc.com/zh-hk/local/information/racecard"
        "?racedate=2026/11/04&Racecourse=HV&RaceNo=1",
        "--races", "1", "--output_dir", str(tmp_path), "--max_workers", "1",
    ])
    race = {"race": 1, "racecard_ok": True, "formguide_ok": formguide_ok,
            "racecard_state": "fresh",
            "formguide_state": "fresh" if formguide_ok else "missing", "errors": []}
    with (
        mock.patch.object(batch, "extract_starter_pdf", return_value=pdf_result),
        mock.patch.object(batch, "extract_trackwork_meeting",
                          return_value={"ok": True, "races": {1: {"json_ok": True, "md_ok": True}},
                                        "error": ""}),
        mock.patch.object(batch, "extract_single_race", return_value=race_result or race),
    ):
        try:
            batch.main()
            code = 0
        except SystemExit as exc:
            code = exc.code
    return code, json.loads((tmp_path / "Extraction_Readiness.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("gate", ["strict", "field_change"])
def test_missing_pdf_alone_does_not_block_the_meeting(tmp_path, monkeypatch, gate):
    monkeypatch.setenv("WC_HKJC_GATE", gate)
    code, readiness = _run_main(tmp_path, monkeypatch, (False, "HTTP 404", "missing"))
    assert code == 0
    assert readiness["status"] == "ready"
    assert readiness["starter_pdf_ready"] is False
    assert readiness["starter_pdf_soft_fail"] is True
    assert readiness["starter_pdf_error"] == "HTTP 404"


def test_missing_formguide_still_blocks_even_with_a_good_pdf(tmp_path, monkeypatch):
    code, readiness = _run_main(tmp_path, monkeypatch, (True, "", "fresh"), formguide_ok=False)
    assert code == 75
    assert readiness["status"] == "waiting_source"
    assert readiness["starter_pdf_soft_fail"] is False


def test_batch_nonzero_formguide_exit_is_extract_failed(tmp_path, monkeypatch):
    valid = '馬號: 1\n馬名: 測試\n' + '內容' * 60
    responses = iter([_completed(valid), _completed('')])
    def run(*args, **kwargs):
        result = next(responses)
        if 'formguide' in args[0][1].lower():
            result.returncode, result.stderr = 7, 'tool broke'
        return result
    monkeypatch.setattr(batch.subprocess, 'run', run)
    race = batch.extract_single_race(1, 'https://x/?racedate=2026/11/04&Racecourse=HV', str(tmp_path), '11-04')
    code, readiness = _run_main(tmp_path, monkeypatch, (True, '', 'fresh'), race_result=race)
    assert code == 1
    assert readiness['status'] == 'extract_failed'
    assert 'tool broke' in readiness['races'][0]['errors'][-1]


@pytest.mark.parametrize('failed_tool', ['racecard', 'formguide'])
@pytest.mark.parametrize('failure', [subprocess.TimeoutExpired('x', 60), OSError('cannot start')])
def test_batch_tool_exception_is_extract_failed(tmp_path, monkeypatch, failed_tool, failure):
    valid = '馬號: 1\n馬名: 測試\n' + '內容' * 60

    def run(args, **kwargs):
        if failed_tool in args[1].lower():
            raise failure
        return _completed(valid)

    monkeypatch.setattr(batch.subprocess, 'run', run)
    race = batch.extract_single_race(1, 'https://x/?racedate=2026/11/04&Racecourse=HV', str(tmp_path), '11-04')
    code, readiness = _run_main(tmp_path, monkeypatch, (True, '', 'fresh'), race_result=race)
    assert race[f'{failed_tool}_extract_failed'] is True
    assert code == 1
    assert readiness['status'] == 'extract_failed'


def test_batch_racecard_error_output_is_extract_failed(tmp_path, monkeypatch):
    valid = '馬號: 1\n馬名: 測試\n' + '內容' * 60
    responses = iter([_completed('Error: network broke\n'), _completed(valid)])
    monkeypatch.setattr(batch.subprocess, 'run', lambda *args, **kwargs: next(responses))
    race = batch.extract_single_race(1, 'https://x/?racedate=2026/11/04&Racecourse=HV', str(tmp_path), '11-04')
    code, readiness = _run_main(tmp_path, monkeypatch, (True, '', 'fresh'), race_result=race)
    assert code == 1
    assert readiness['status'] == 'extract_failed'
    assert 'network broke' in readiness['races'][0]['errors'][0]


@pytest.mark.parametrize("race_count, expected_timeout", [(2, 300), (11, 660)])
def test_trackwork_budget_scales_with_meeting_size(tmp_path, race_count, expected_timeout):
    with mock.patch.object(batch.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
        batch.extract_trackwork_meeting("http://x", list(range(1, race_count + 1)),
                                       str(tmp_path), "10-19")
    assert run.call_args.kwargs["timeout"] == expected_timeout


def test_formguide_retries_empty_then_succeeds(tmp_path, monkeypatch):
    # 表頭要係今場（審計 #1）：fresh 賽績檔同樣要過日期／場次／場地核對。
    valid = '- 賽事日期 / 場次 / 跑道及場地狀況: 07/12/2026 / 第1場 / 沙田 草地\n馬號: 1\n馬名: 測試\n' + '內容' * 60
    responses = iter([_completed(valid), _completed(''), _completed('沒有賽績紀錄'), _completed(valid)])
    monkeypatch.setattr(batch.subprocess, 'run', lambda *a, **kw: next(responses))
    monkeypatch.setattr(batch.time, 'sleep', lambda seconds: None)
    result = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07')
    assert result['formguide_state'] == 'fresh'
    assert (tmp_path / '12-07 Race 1 賽績.md').read_text() == valid


def test_latest_run_check_skips_ambiguous_names_and_future(tmp_path):
    def write(day, runners):
        path = tmp_path / 'hkjc results 2026 27' / day / 'full_day_results.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'1': {'results': runners}}, ensure_ascii=False))
    write('2026-12-01', [{'horse_name': '甲(J123)', 'pos': '1'}, {'horse_name': '乙(J456)', 'pos': '2'}])
    write('2026-12-02', [{'horse_name': '乙(K456)', 'pos': '1'}])
    write('2026-12-08', [{'horse_name': '甲(J123)', 'pos': '1'}])
    from datetime import date
    latest = batch._latest_known_runs(tmp_path, date(2026, 12, 7))
    assert latest == {'甲': date(2026, 12, 1)}
    assert batch._missing_latest_runs('馬號: 3\n馬名: 甲\n  [1] 01/11/2026 | x\n馬號: 4\n馬名: 乙\n', latest) == [3]
    assert batch._missing_latest_runs('馬號: 3\n馬名: 甲\n  [1] 01/12/2026 | x\n', latest) == []


def test_formguide_retries_exhausted_preserves_old_file(tmp_path, monkeypatch):
    valid = '馬號: 1\n馬名: 測試\n' + '內容' * 60
    path = tmp_path / '12-07 Race 1 賽績.md'
    path.write_text(valid, encoding='utf-8')
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs['timeout'])
        return _completed(valid if len(calls) == 1 else '')
    monkeypatch.setattr(batch.subprocess, 'run', run)
    monkeypatch.setattr(batch.time, 'sleep', lambda seconds: None)
    result = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07', retry_deadline=float('inf'))
    assert calls == [90, 90, 90, 90]
    assert result['formguide_state'] == 'kept'
    assert path.read_text() == valid


def test_formguide_retry_deadline_prevents_retry(tmp_path, monkeypatch):
    calls = []
    def run(*args, **kwargs):
        calls.append(1)
        return _completed('')
    monkeypatch.setattr(batch.subprocess, 'run', run)
    result = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07', retry_deadline=0)
    assert len(calls) == 1
    assert result['formguide_state'] == 'missing'


def test_each_race_gets_initial_fetch_and_own_retry_window(tmp_path, monkeypatch):
    clock = [0]
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs['timeout'])
        if kwargs['timeout'] == 120:
            clock[0] += 150  # A slow first fetch must not consume its retry window.
        return _completed('')
    monkeypatch.setattr(batch.subprocess, 'run', run)
    monkeypatch.setattr(batch.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(batch.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    for race in (1, 2):
        batch.extract_single_race(race, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07')
    assert calls == [90, 90, 87, 84] * 2


def test_formguide_nonzero_preserves_error_without_retry(tmp_path, monkeypatch):
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs["timeout"])
        result = _completed("")
        if len(calls) == 2:
            result.returncode = 7
            result.stderr = "network broke"
        return result
    monkeypatch.setattr(batch.subprocess, "run", run)
    result = batch.extract_single_race(1, "https://x/?racedate=2026/12/07&Racecourse=ST", str(tmp_path), "12-07")
    assert len(calls) == 2
    assert calls[1] == pytest.approx(90, abs=0.1)
    assert "exit=7" in result["errors"][-1] and "network broke" in result["errors"][-1]



def test_first_formguide_attempt_obeys_deadline(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(batch.time, 'monotonic', lambda: 100)
    monkeypatch.setattr(batch.subprocess, 'run', lambda *a, **k: calls.append(k['timeout']) or _completed(''))
    batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07', retry_deadline=140)
    assert calls == [90, 40]  # 後續輪剩 <70s 唔開（內層最壞 63s 會被截斷）


def test_later_formguide_timeout_keeps_previous_result(tmp_path, monkeypatch):
    # Sol r4：後續輪 subprocess 逾時要保留前一輪暫缺結果，唔可以拋出變硬失敗。
    clock = [100.0]
    monkeypatch.setattr(batch.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(batch.time, 'sleep', lambda s: None)
    calls = []
    def fake_run(*a, **k):
        calls.append(k['timeout'])
        if len(calls) == 3:
            raise batch.subprocess.TimeoutExpired(a[0], k['timeout'])
        return _completed('')
    monkeypatch.setattr(batch.subprocess, 'run', fake_run)
    batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07', retry_deadline=1000)
    assert len(calls) == 3


@pytest.mark.parametrize('reason', [
    'TimeoutError: Page.goto: Timeout 60000ms exceeded.',
    'Error: Page.goto: net::ERR_CONNECTION_RESET at https://invalid.example/?token=no',
])
def test_formguide_navigation_retries_within_original_budget(tmp_path, monkeypatch, reason):
    valid = '- 賽事日期 / 場次 / 跑道及場地狀況: 07/12/2026 / 第1場 / 沙田 草地\n馬號: 1\n馬名: 測試\n' + '內容' * 60
    failure = _completed('partial')
    failure.returncode = 1
    failure.stderr = ('Traceback (most recent call last):\n' + '  File "/private/test"\n' * 20
                      + 'playwright._impl._errors.' + reason + '\nCall log:\n  - navigating to https://invalid.example/\n')
    answers = iter([_completed(valid), failure, _completed(valid)])
    monkeypatch.setattr(batch.subprocess, 'run', lambda *a, **kw: next(answers))
    monkeypatch.setattr(batch.time, 'sleep', lambda s: None)
    row = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07')
    assert row['formguide_ok'] and row['formguide_attempts'] == 2 and row['formguide_state'] == 'fresh'
    assert 'Page.goto' in row['formguide_last_navigation_failure']
    assert 'invalid.example' not in row['formguide_last_navigation_failure']
    assert (tmp_path / '12-07 Race 1 賽績.md').read_text() == valid


def test_formguide_parser_error_preserves_file_and_reports_exception(tmp_path, monkeypatch):
    original = '馬號: 1\n馬名: 測試\n' + '原來內容' * 60
    path = tmp_path / '12-07 Race 1 賽績.md'
    path.write_text(original)
    failure = _completed('broken')
    failure.returncode = 1
    failure.stderr = ('Traceback (most recent call last):\n' + '  File "/private/test"\n' * 20
                      + 'ValueError: bad table token=private-value\n')
    answers = iter([_completed(original), failure])
    monkeypatch.setattr(batch.subprocess, 'run', lambda *a, **kw: next(answers))
    row = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07')
    assert not row['formguide_ok'] and row['formguide_state'] == 'kept' and row['formguide_attempts'] == 1
    assert 'ValueError: bad table' in row['errors'][-1] and 'private-value' not in row['errors'][-1]
    assert path.read_text() == original


def test_navigation_deadline_and_non_navigation_exceptions(tmp_path, monkeypatch):
    error = 'playwright._impl._errors.TimeoutError: Page.goto: Timeout 60000ms exceeded.'
    assert not batch._formguide_failure(error.replace('Page.goto', 'Locator.wait_for'))[1]
    assert not batch._formguide_failure(error.replace('TimeoutError', 'ValueError'))[1]
    clock = [100.]
    monkeypatch.setattr(batch.time, 'monotonic', lambda: clock[0])
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs['timeout'])
        if len(calls) == 1:
            return _completed('')
        clock[0] += 61.
        reply = _completed('')
        reply.stderr = error
        reply.returncode = 1
        return reply
    monkeypatch.setattr(batch.subprocess, 'run', run)
    row = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path),
                                    '12-07', retry_deadline=190.)
    assert len(calls) == 2 and row['formguide_attempts'] == 1 and 'Page.goto' in row['errors'][-1]


def test_first_navigation_timeout_consumes_default_retry_budget(tmp_path, monkeypatch):
    clock = [0.0]
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs['timeout'])
        if len(calls) == 1:
            return _completed('')
        clock[0] += 60
        result = _completed('', returncode=1)
        result.stderr = 'playwright._impl._errors.TimeoutError: Page.goto: Timeout 60000ms exceeded'
        return result
    monkeypatch.setattr(batch.subprocess, 'run', run)
    monkeypatch.setattr(batch.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(batch.time, 'sleep', lambda _: pytest.fail('retry after timeout'))
    result = batch.extract_single_race(1, 'https://x/?racedate=2026/12/07&Racecourse=ST', str(tmp_path), '12-07')
    assert len(calls) == 2 and result['formguide_attempts'] == 1
    assert 'Page.goto' in result['errors'][-1]


def test_formguide_duplicate_runner_rejected_for_fresh_and_kept():
    text = ('賽事日期 / 場次 / 跑道及場地狀況: 26/12/2026 / 第2場 / 沙田\n'
            '#### 全場馬匹分析\n馬號: 1\n馬名: 家傳之寶\n'
            '馬號: 1\n馬名: 家傳之寶\n無往績紀錄\n')
    assert '重複' in batch._formguide_identity_error(text, '2026/12/26', 2, 'ST')
