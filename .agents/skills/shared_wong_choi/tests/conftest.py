"""研究測試固定時鐘（2026-11-29，Sol 兩輪覆核：唔准掂生產 code）。

fixture 嘅尺發佈日 = spec.created_at（2026-08-26…08-30），守衛喺發佈後 90 日凍結研究（research_guard.py）。
runtime 預設用真實時鐘，所以 2026-11-28 起全部研究測試紅、擋住全 repo release。

做法全部喺測試入面：
- 主測試進程：`research_runner.datetime` 換成固定時間版本（runtime／queue 預設時鐘喺 call time 先讀 module 全域）。
- 研究子進程（`python -m shared_wong_choi.research_*`）會自己重建 runtime，測試傳入嘅 clock 去唔到；
  所以攔截 `SubprocessResearchExecutor._spawn`，喺子進程開頭先執行同一段換時鐘 code 再 runpy 原 module。
  子進程再開研究子進程都會照樣攔截（code 經環境變數傳落去）。只改寫 python 執行檔（`git -c` 等唔郁）；
  `_InheritedGroupExecutor`（research_supervision.py，直接 Popen）只跑評分指令、唔係研究 module，所以唔使攔截。
時間要 ≥ fixture 審查進度（2026-09-04）。明確傳 clock 嘅測試唔受影響。生產 code 完全冇改。
"""
import pytest


@pytest.fixture(autouse=True)
def _isolate_release_gate_slots(tmp_path, monkeypatch):
    """Release tests and their children never compete with the production gate."""
    from shared_wong_choi import release_gate
    directory = tmp_path / "release-gate-slots"
    monkeypatch.setenv("WC_TEST_RELEASE_GATE_SLOT_DIRECTORY", str(directory))
    monkeypatch.setattr(release_gate, "GATE_SLOT_DIRECTORY", directory)

FIXED_RESEARCH_TIME = "2026-09-05T00:00:00+00:00"

# 子進程開頭執行；主進程用同一段定義（經 monkeypatch 安裝，測試完還原）。
CLOCK_PATCH = r'''
import dataclasses as _dc, datetime as _d, os as _os, sys as _sys
import shared_wong_choi.research_runner as _rr
_FIXED = _d.datetime.fromisoformat(_os.environ["WC_TEST_RESEARCH_TIME"])


class _FixedDateTime(_d.datetime):
    @classmethod
    def now(cls, tz=None):
        return _FIXED if tz is not None else _FIXED.replace(tzinfo=None)


def _wrap_spawn(original):
    if getattr(original, "_wc_fixed_clock", False):
        return original

    def _spawn(self, invocation):
        argv = list(invocation.argv)
        if len(argv) >= 3 and argv[0] == _sys.executable and argv[1] == "-m" and argv[2].startswith("shared_wong_choi."):
            module = argv[2]
            boot = ("import os, sys, runpy; exec(os.environ['WC_TEST_RESEARCH_CLOCK_PATCH']); _install(); "
                    f"sys.argv = [{module!r}] + sys.argv[1:]; runpy.run_module({module!r}, run_name='__main__', alter_sys=True)")
            invocation = _dc.replace(invocation, argv=(argv[0], "-c", boot, *argv[3:]))
        elif (len(argv) >= 3 and argv[0] == _sys.executable and argv[1] == "-c" and "shared_wong_choi" in argv[2]
              and "WC_TEST_RESEARCH_CLOCK_PATCH" not in argv[2]):
            # 測試自己用 `python -c` 開研究 worker（例如阻塞 IO／崩潰測試）：開頭先換時鐘
            lines = argv[2].split("\n")
            head = 0
            while head < len(lines) and lines[head].lstrip().startswith("from __future__"):
                head += 1   # `from __future__` 一定要喺最前，換時鐘 code 放佢後面
            boot = "\n".join(lines[:head] + ["import os; exec(os.environ['WC_TEST_RESEARCH_CLOCK_PATCH']); _install()"] + lines[head:])
            invocation = _dc.replace(invocation, argv=(argv[0], "-c", boot, *argv[3:]))
        return original(self, invocation)

    _spawn._wc_fixed_clock = True
    return _spawn


def _install():
    _rr.datetime = _FixedDateTime
    _rr.SubprocessResearchExecutor._spawn = _wrap_spawn(_rr.SubprocessResearchExecutor._spawn)
'''


@pytest.fixture(autouse=True)
def _fixed_research_clock(monkeypatch):
    monkeypatch.setenv("WC_TEST_RESEARCH_TIME", FIXED_RESEARCH_TIME)
    monkeypatch.setenv("WC_TEST_RESEARCH_CLOCK_PATCH", CLOCK_PATCH)
    import shared_wong_choi.research_runner as rr
    namespace: dict = {}
    exec(CLOCK_PATCH, namespace)
    monkeypatch.setattr(rr, "datetime", namespace["_FixedDateTime"])
    monkeypatch.setattr(rr.SubprocessResearchExecutor, "_spawn", namespace["_wrap_spawn"](rr.SubprocessResearchExecutor._spawn))
