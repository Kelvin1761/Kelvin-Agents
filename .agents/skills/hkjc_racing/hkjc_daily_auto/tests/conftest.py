"""排程測試嘅預設防線。

`run_prerace` / `run_lineup` 會 best-effort 去 HKJC 抓 SpeedPro 快照，同埋影賽前
WIN/PLA 賠率快照。測試入面好多個 case 直接行呢兩個 function，冇呢道防線就會真係
打 HKJC、真係寫入資料根（Tennis 試過測試寫咗真注單 —— opt-in 隔離一定要有預設），
網絡失敗仲會多出 Telegram 通知，令「notify 次數」類測試忽紅忽綠。

要測 SpeedPro wiring 嘅 test 自己 `monkeypatch.delenv` 再 mock subprocess；
要測賠率快照嘅 test 自己注入 `capture=`，或者 patch `capture_prerace_odds`。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


def pytest_configure(config):
    """喺呢個資料夾入面直接跑 pytest，根目錄 conftest 唔會載入 —— 冇咗資料隔離，
    `HK_RACING` 會指住真資料根（2026-12-17 一個測試因此覆寫咗真 Forward_Checks）。
    呢度補載同一個 plugin；由 repo 根跑就已經載咗，唔會重複。

    Telegram 亦成個 session 關掉（寫 os.environ，唔用 monkeypatch）：12-17 嗰次
    worker thread 喺 monkeypatch 還原後先行到 `notify`，真係發咗一個每週 review
    俾 Kelvin。要測發送嘅 test 自己 `monkeypatch.delenv("WC_TELEGRAM_DISABLE")`。"""
    os.environ["WC_TELEGRAM_DISABLE"] = "1"
    if config.pluginmanager.hasplugin("wongchoi_test_isolation"):
        return
    root = Path(__file__).resolve().parents[5]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import wongchoi_test_isolation

    config.pluginmanager.register(wongchoi_test_isolation, "wongchoi_test_isolation")


@pytest.fixture(autouse=True)
def _no_live_hkjc_fetches(monkeypatch):
    monkeypatch.setenv("WC_HKJC_SPEEDPRO_DISABLE", "1")
    monkeypatch.setenv("WC_HKJC_ODDS_CAPTURE", "0")


@pytest.fixture(autouse=True)
def _isolated_dashboard_publication_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "forward-board"))
    monkeypatch.setenv("WC_DASHBOARD_PUBLICATION_LOCK_PATH", str(tmp_path / "dashboard.lock"))
    monkeypatch.delenv("_WC_DASHBOARD_PUBLICATION_LOCK_HELD", raising=False)
