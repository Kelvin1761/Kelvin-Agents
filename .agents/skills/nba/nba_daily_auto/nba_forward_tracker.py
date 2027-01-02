"""NBA forward-test tracker：進行中嘅 forward 測試一張表，夠數即刻 Telegram 一次。

AGENTS.md「Forward 測試一律登記入追蹤表」：每個 forward／shadow 測試第一次夠數就要推 Telegram。
NBA 嘅舊 `nba_experiment_readiness.py` 隨 EXP-20261103-16 刪咗，呢個係替代品。

規矩：每個測試嘅評估規則喺開測試前已經凍結（協議 + 凍結腳本）。夠數之後呢度會自動跑**一次**
凍結腳本、將結果寫入 reports/ 並推 Telegram；**永遠唔會改模型或者落注規則** —— 上唔上線係
Kelvin 決定。
"""
from __future__ import annotations

import functools
import gc
import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[4]


@dataclass(frozen=True)
class ForwardTest:
    key: str
    label: str
    experiment: str
    script: str          # repo-relative frozen evaluation script
    test: str            # test name inside that script
    action: str          # 夠數之後要做乜
    cohort: tuple[str, ...] = ()
    direction: str = ""
    stopped: bool = False
    stop_note: str = "REJECT，Kelvin 2026-12-08"   # 停咗先用：判決同邊日決定


# Checkpoint units are fixed by the individual experiment, not by its first letter.
# 大細三腳 SGM 紙上 arm（同一個評估器）：逐張計普通 ROI。
_OU_SGM_TESTS = frozenset(("OU_SGM_BUFFER", "OU_SGM_VALUE", "OU_SGM_LADBROKES", "OU_SGM_OVER"))
_FEATURED_BET_TESTS = frozenset(("F250", "F1000", "FU_AVG", "FU_EDGE", "V2_250", "V2_600", "FEATURED_V2_ROLLBACK", "FEATURED_V3_POINTS", "FEATURED_BACKFILL"))


_NEW_BASE_TEST = "NEW_BASE_60"
_ABSENCE_TEST = "ABSENCE_BASE_60"
FORWARD_TESTS: tuple[ForwardTest, ...] = (
    ForwardTest("ast_residual", "助攻大細盤校準殘差", "EXP-20261201-02", "docs/experiments/patches/nba_market_residual/evaluate.py", "AST", "紙上訊號，由 Kelvin 決定下一步"),
    ForwardTest("fg3_residual", "三分大細盤校準殘差", "EXP-20261201-03", "docs/experiments/patches/nba_market_residual/evaluate.py", "FG3", "紙上訊號，由 Kelvin 決定下一步"),
    ForwardTest("sgm_buffer", "高緩衝 SGM 紙上", "EXP-20261221-01",
                "docs/experiments/patches/nba_sgm_buffer/forward_eval.py", "SGM_BUFFER",
                "100 張只報 ROI 同同期差值；由 Kelvin 決定"),
    ForwardTest("ou_sgm_buffer", "大細高緩衝 SGM 紙上（普通 ROI）", "EXP-20261222-07",
                "docs/experiments/patches/nba_ou_sgm/forward_eval.py", "OU_SGM_BUFFER",
                "100 張只報 ROI 同同期差值；唔提早停；由 Kelvin 決定"),
    ForwardTest("ou_sgm_over", "大細高緩衝 SGM 只揀「大」紙上（普通 ROI）", "EXP-20261222-22",
                "docs/experiments/patches/nba_ou_sgm/forward_eval.py", "OU_SGM_OVER",
                "200 張先報 ROI；唔提早停；由 Kelvin 決定"),
    ForwardTest("ou_sgm_ladbrokes", "大細高緩衝 SGM Ladbrokes 紙上（普通 ROI）", "EXP-20261222-08",
                "docs/experiments/patches/nba_ou_sgm/forward_eval.py", "OU_SGM_LADBROKES",
                "100 張只報 ROI 同同期差值；唔提早停；由 Kelvin 決定"),
    ForwardTest("featured_backfill", "大細盤精選補位撤回監察", "EXP-20261222-42",
                "docs/experiments/patches/nba_featured_backfill/evaluate.py", "FEATURED_BACKFILL",
                "2026-12-29 起：100 注後 ROI 95% 上界低於 −5% 兼歷史重跑同向 建議撤走補位；由 Kelvin 決定"),
    ForwardTest("featured_v3_points", "精選 v3（得分緩衝 1.5）對 v2（0.5）整張卡", "EXP-20261223-14",
                "docs/experiments/patches/nba_featured_v3/forward_eval.py", "FEATURED_V3_POINTS",
                "2026-12-29 起：150 注後 v3 減 v2 ROI 差 95% 上界低於 0 兼歷史重跑同向就建議退回 0.5；由 Kelvin 決定"),
    ForwardTest("featured_v2_rollback", "精選 v2 撤回監察", "EXP-20261220-01",
                "docs/experiments/patches/nba_featured_v2/forward_eval.py", "FEATURED_V2_ROLLBACK",
                "2026-12-29 起：150 注後 ROI 差 95% 下界低於 −5pp、上界低於 0 兼歷史重跑同向 建議撤回；由 Kelvin 決定"),
    ForwardTest("sgm_edge", "SGM edge 紙上 ROI", "EXP-20261218-09",
                "docs/experiments/patches/nba_sgm_edge_forward/evaluate.py", "SGM_EDGE",
                "600 張未必足夠功效；結果交 Kelvin 決定"),
    # Kelvin 12-16 破例批准；只監察假設，唔改模型。
    ForwardTest("hyp_midband", "40–60% 模型機率殘差（紙上、未入分）", "EXP-20261216-04",
                "docs/experiments/patches/nba_hyp_midband_forward/evaluate.py", "H_MIDBAND",
                "紙上假設驗證，由 Kelvin 決定下一步", cohort=("40–60%",), direction="model_under"),
    ForwardTest("3pm_bb", "三分 beta-binomial shadow", "EXP-20261212-02", "docs/experiments/patches/nba_3pm_bb/evaluate.py", "3PM_BB", "建議上線或交 Kelvin 決定時，另開 2,000 腿撤回 forward；CI 下界 > 0 即撤回",
                stopped=True, stop_note="REJECT，Kelvin 2026-12-26"),
    ForwardTest("hyp_gap", "模型低過市場隱含 ≥5pp 嘅腿（紙上、未入分）", "EXP-20261208-01", "docs/experiments/patches/nba_hyp_gap_forward/evaluate.py", "H_GAP", "紙上假設驗證；由 Kelvin 決定下一步", cohort=("gap:模型低過模型時隱含 ≥5pp",), direction="model_under"),
    ForwardTest("minutes_risk", "上場時間風險（大比數／上場時間波動／傷患標籤／背靠背）有冇令 p_final 高估",
                "EXP-20261109-04 M", "docs/experiments/patches/nba_forward_mt/evaluate.py", "M",
                "結果已凍結；pass 只證明模型高估呢類腿，改揀腿規則要另外預先登記同過 model-regression-gate", stopped=True),
    ForwardTest("late_receivers", "21:00 後主力臨場缺陣，接手出手／助攻嘅隊友係咪被低估",
                "EXP-20261109-04 T", "docs/experiments/patches/nba_forward_mt/evaluate.py", "T",
                "結果已凍結；pass 都只係研究訊號，唔會自動落注；點估 ≥+5pp 但 CI 跨零就按協議延長一次", stopped=True),
    ForwardTest("featured_250", "大細盤精選紙上盤：中期檢查（250 注）",
                "EXP-20261110-01 F250", "docs/experiments/patches/nba_featured/evaluate.py", "F250",
                "中期唔會判 PASS；STOP（CI 上限 < 0）就建議停 card，否則繼續到 1,000 注"),
    ForwardTest("featured_1000", "大細盤精選紙上盤：終判（1,000 注）",
                "EXP-20261110-01 F1000", "docs/experiments/patches/nba_featured/evaluate.py", "F1000",
                "PASS（ROI CI 下限 > 0）先考慮落真錢，細注開始、由你決定；未過就停或者重新設計"),
    ForwardTest("under_avg", "大細盤 under：線高過近 10 場平均 5% 以上（紙上，1,200 注）",
                "EXP-20261110-03 FU_AVG", "docs/experiments/patches/nba_under/evaluate.py", "FU_AVG",
                "PASS（97.5% CI 下限 > 0）先考慮加入精選揀注規則（要新 RULE 同新協議）；未過就記低、唔再用呢批數據重試"),
    ForwardTest("under_edge", "大細盤 under：模型同去水價分歧 ≥8pp（紙上，300 注）",
                "EXP-20261110-03 FU_EDGE", "docs/experiments/patches/nba_under/evaluate.py", "FU_EDGE",
                "PASS（97.5% CI 下限 > 0）先考慮將精選門檻由 5pp 改 8pp（要新 RULE）；未過就記低"),
    # EXP-20261111-01 P closed 2026-11-20 without a verdict (Kelvin): the banker is paused and SGM is
    # track-only, so its legs arrive ~10 a day and a pass could no longer change anything.
    ForwardTest("featured_v2_250", "大細盤精選 v2 紙上（修正模型低估「大」、剔 ≤1.5 線）：中期檢查（250 注）",
                "EXP-20261120-60 V2_250", "docs/experiments/patches/nba_featured_v2/evaluate.py", "V2_250",
                "中期唔會判 PASS；STOP（CI 上限 < 0）就停呢個紙上 arm，否則繼續到 600 注"),
    ForwardTest("featured_v2_600", "大細盤精選 v2 紙上：終判（600 注）",
                "EXP-20261120-60 V2_600", "docs/experiments/patches/nba_featured_v2/evaluate.py", "V2_600",
                "PASS（ROI CI 下限 > 0）先考慮用 v2 取代現行精選（要 Kelvin 決定）；未過就記低、v1 照舊"),
    ForwardTest("s2_blend", "自己模型佔更大份額：市場＋S2（新上場時間預測）對現行發佈機率",
                "EXP-20261111-05 S2", "docs/experiments/patches/nba_s2_forward/evaluate.py", "S2",
                "PASS（log-loss 差 95% CI 上限 < 0）先可以申請將發佈機率換做 MS2，要過 model-regression-gate；未過就維持現行"),
    ForwardTest("recal_weekly", "發佈機率每週重校準（修正中段低估、頂段高估）對現行 p_final",
                "EXP-20261124-61 RC", "docs/experiments/patches/nba_recal_forward/evaluate.py", "RC",
                "PASS（log-loss 差 95% CI 上限 < 0）先可以申請接入發佈機率，要過 model-regression-gate；同時睇 RW − 純市場：跨零 = 模型冇 edge，精選 edge 要當去水誤差"),
    ForwardTest("sgm_c", "SGM C 對 B2：真報價 ROI 差",
                "EXP-20261129-10 SC", "docs/experiments/patches/nba_sgm_c/evaluate.py", "SC",
                "CI 下限 > 0 = C 較好；上限 < 0 = 建議退返 B2（Kelvin 決定）；跨零 = C 照留"),
    ForwardTest("minutes_m3", "M3 上場時間 rollback 監察：M3 對 M2",
                "EXP-20261203-01 M3F", "docs/experiments/patches/nba_minutes_m3_forward/evaluate.py", "M3F",
                "M2 log-loss 顯著較好建議回退 m2；門檻沿用 M2，待 Opus 確認"),
    ForwardTest("minutes_m2", "M2 上場時間（持續傷缺）上線後 rollback 監察：新 p_final 對舊 MS2",
                "EXP-20261202-06 M2F", "docs/experiments/patches/nba_minutes_m2_forward/evaluate.py", "M2F",
                "舊 MS2 log-loss 顯著較好（Δ CI 下限 > 0）= 建議退回（WC_NBA_MINUTES_MODEL=v2，Kelvin 決定）；否則維持 M2"),
    ForwardTest("sgm_return", "SGM 穩膽（C 公式）復出：絕對 ROI",
                "EXP-20261202-01 SR", "docs/experiments/patches/nba_sgm_return/evaluate.py", "SR",
                "CI 下限 > 0 = 建議復出（入 ROI 板＋恢復 SGM Telegram，Kelvin 決定）；上限 < 0 = 維持只追蹤；跨零 = 繼續追蹤"),
    # EXP-20261223-06（Kelvin 2026-12-23）：AV_H1／AV_H3／AV_H4 同 EXP-20261214-05 緩衝／平衡 shadow 停止，冇 forward 判決。
    # DS 終判嘅 Holm 仍然當四個 arm（未凍結嗰三個 p = 1），唔會因為停咗而放寬。
    ForwardTest("disagree_ds", "大細盤精選避開：模型市場分歧 ≥15pp（被剔走注，150 注終判）",
                "EXP-20261202-03 DS", "docs/experiments/patches/nba_featured_disagree/evaluate.py", "DS",
                "上限 < 0 且過 Holm = 建議上線剔走（新 RULE＋Kelvin 決定）；下限 > 0 = REJECT；跨零 = 照記"),
    ForwardTest("disagree_ds_i", "大細盤精選避開 DS：中期（60 注，只報）",
                "EXP-20261202-03 DS_I", "docs/experiments/patches/nba_featured_disagree/evaluate.py", "DS_I",
                "中期只報、唔判決；繼續到 150 注"),
    ForwardTest("sgm_av", "SGM 次要：含避開腿 對 乾淨 注單 ROI（同 SGM 復出一齊夠數）",
                "EXP-20261202-03 SGM_AV", "docs/experiments/patches/nba_featured_disagree/evaluate.py", "SGM_AV",
                "只報；含避開腿組 CI 上限 < 0 而且差過乾淨組 = 建議 SGM 揀腿加避開規則（另開 RULE＋forward，Kelvin 決定）"),
    ForwardTest("ms2_profit", "MS2 上線後盈利：live MS2 對 shadow 舊 MS（大細盤 edge≥5pp ROI 差）",
                "EXP-20261127-41 MP", "docs/experiments/patches/nba_ms2_profit/evaluate.py", "MP",
                "CI 下限 > 0 = 盈利改善；CI 上限 < 0 = 建議退返舊 MS（Kelvin 決定）；跨零 = MS2 照留"),
    # EXP-20261203-41 Ladbrokes 對 Sportsbet（Kelvin 2026-12-03）：全部紙上，永遠唔會自動落注或改模型。
    ForwardTest("ladbrokes_sgm", "Ladbrokes SGM 穩膽（C 公式、Ladbrokes 腿價＋報價）：絕對 ROI",
                "EXP-20261203-41 LS", "docs/experiments/patches/nba_ladbrokes/evaluate.py", "LS",
                "CI 下限 > 0 = 可以考慮入 ROI 板／細注（Kelvin 決定）；上限 < 0 = 維持只追蹤或者停；跨零 = 繼續追蹤"),
    ForwardTest("ladbrokes_best_price", "大細盤精選揀 Sportsbet／Ladbrokes 較高價：ROI 提升",
                "EXP-20261203-41 BP", "docs/experiments/patches/nba_ladbrokes/evaluate.py", "BP",
                "worth（98.3% CI 下限 > +1pp）= 建議精選卡加埋兩邊比價（Kelvin 決定）；否則唔加"),
    ForwardTest("ladbrokes_gap", "兩間莊家價差係咪訊號（價差 ≥10% 嘅腿，實際−模型差距）",
                "EXP-20261203-41 GAP", "docs/experiments/patches/nba_ladbrokes/evaluate.py", "GAP",
                "signal = 只係研究訊號，要用落揀注要另開實驗預先登記＋model-regression-gate；no_signal = 記低"),
    ForwardTest("ladbrokes_edge", "模型喺 Ladbrokes 有冇 edge（模型 EV ≥5% 嘅 milestone 腿，平注）",
                "EXP-20261203-41 LBE", "docs/experiments/patches/nba_ladbrokes/evaluate.py", "LBE",
                "supported = 只係紙上證據，要真錢要 Kelvin 決定兼另開 forward；rejected／undecided = 記低"),
    ForwardTest("sportsbet_edge", "模型喺 Sportsbet 有冇 edge（同 LBE 一樣規則，用 Sportsbet 價；Kelvin 12-04 加）",
                "EXP-20261203-41 SBE", "docs/experiments/patches/nba_ladbrokes/evaluate.py", "SBE",
                "supported = 只係紙上證據，要真錢要 Kelvin 決定兼另開 forward；rejected／undecided = 記低"),
    ForwardTest("bet_return_sgm_v1_lb4", "Bet Return Ladbrokes 4 腿紙上", "bet_return_sgm_v1", "docs/experiments/patches/nba_bet_return_sgm/evaluate.py", "BR4", "200 張；按比賽日 bootstrap ROI（bonus 折算 0.70）95% CI 下限 > 0 才算通過，由 Kelvin 決定"),
    ForwardTest("bet_return_sgm_v1_sb3", "Bet Return Sportsbet 3 腿紙上", "bet_return_sgm_v1", "docs/experiments/patches/nba_bet_return_sgm/evaluate.py", "BR3", "200 張；按比賽日 bootstrap ROI（bonus 折算 0.70）95% CI 下限 > 0 才算通過，由 Kelvin 決定"),
    ForwardTest("new_base_rollback", "大細盤新底撤回監察", "EXP-20261224-47",
                "docs/experiments/patches/nba_new_base_live_20261228/forward_eval.py", _NEW_BASE_TEST,
                "首 60 個賽日，log-loss 差 95% 下界 > 0 建議撤回（Kelvin 決定）"),
    # EXP-20261231-01：只計 WC_NBA_ABSENCE_BASE=1 之後嘅日子；開關關住時唔顯示、唔評估。
    ForwardTest("absence_base_rollback", "大細盤新底（傷停份額）撤回監察", "EXP-20261231-01",
                "docs/experiments/patches/nba_absence_share_20261231/forward_eval.py", _ABSENCE_TEST,
                "開關打開後首 60 個賽日，對現行新底 log-loss 差 95% 下界 > 0 先建議撤回（Kelvin 決定）；跨零 = 維持；唔會自動改模型"),
)

REGISTERED_TIMEOUT_SECONDS = 600
_REGISTERED_CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import nba_registered_forward as runner
arms, rejected, error = runner.registered()
if error:
    raise SystemExit(error)
out = {"arms": {}, "rejected": rejected, "statuses": {}, "judgments": {}}
from pathlib import Path
from hypothesis_judge import control_root
for aid, arm in arms.items():
    dsl = arm["manifest"]["dsl"]
    out["arms"][aid] = {"sha": arm["manifest_sha256"], "N": dsl["N"], "min_days": dsl["min_days"]}
    # A frozen verdict is shown on its own, whatever the blind status (e.g. witness paused).
    family = arm["manifest"].get("family_id")
    try:
        verdict = Path(control_root()) / "learning" / "forward" / "nba" / (str(family) + ".verdict.json")
        if family and verdict.is_file() and not verdict.is_symlink():
            frozen = json.loads(verdict.read_text())
            if not isinstance(frozen, dict) or not isinstance(frozen.get("state"), str):
                raise ValueError("frozen verdict is not a verdict object")
            evs = frozen.get("evaluations", {})
            if not isinstance(evs, dict):
                raise ValueError("frozen verdict evaluations malformed")
            out["judgments"][aid] = frozen
    except Exception as exc:
        out["judgments"][aid] = {"state": "error", "detail": "frozen verdict unreadable: " + type(exc).__name__ + ": " + str(exc)}
    try:
        out["statuses"][aid] = runner.main(["status", "--arm", aid])
        if aid not in out["judgments"] and out["statuses"][aid].get("state") in ("ready", "expired"):
            try:
                out["judgments"][aid] = runner.main(["judge", "--arm", aid])
            except Exception as exc:
                out["judgments"][aid] = {"state": "error", "detail": type(exc).__name__ + ": " + str(exc)}
    except Exception as exc:
        out["statuses"][aid] = {"error": type(exc).__name__ + ": " + str(exc)}
print(json.dumps(out, ensure_ascii=True))  # ASCII only: no U+2028 can split the single output line
'''


def _registered_child(timeout=REGISTERED_TIMEOUT_SECONDS):
    shared = str(Path(__file__).resolve().parents[2] / 'shared_wong_choi')
    proc = subprocess.run([sys.executable, '-c', _REGISTERED_CHILD, shared], capture_output=True,
                          text=True, encoding='utf-8', errors='replace', timeout=timeout)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-500:] or f'exit {proc.returncode}')
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _registered_progress(notify):
    try:
        data = _registered_child()
        entries = []
        for aid, arm in data['arms'].items():
            state = data['statuses'].get(aid, {})
            frozen = data.get('judgments', {}).get(aid)
            keep = {'judgment': frozen} if isinstance(frozen, dict) else {}  # verdict survives a bad blind status
            if (state.get('arm_id') != aid or state.get('manifest_sha256') != arm['sha']
                    or state.get('outcomes_visible') is not False
                    or state.get('state') not in ('ready', 'collecting', 'paused', 'expired')):
                entries.append((aid, arm, {'error': state.get('error', 'invalid blind status'), **keep}))
                continue
            counts = state.get('counts', {})
            if any(type(counts.get(k)) is not int or counts[k] < 0 for k in ('legs', 'games', 'days')):
                entries.append((aid, arm, {'error': 'invalid counts', **keep}))
                continue
            if aid in data.get('judgments', {}):
                state = {**state, 'judgment': data['judgments'][aid]}
            entries.append((aid, arm, state))
            if state['state'] == 'ready':
                try:
                    notify(f"forward-ready:learn_{aid}_{arm['sha'][:12]}",
                           f"🧪 NBA 自學 arm 盲期夠數：{aid}\n{counts['legs']} 腿、{counts['games']} 場、{counts['days']} 悉尼日；等待預先登記判決，不會自動改模型。")
                except Exception as exc:
                    print(f'NBA registered arm notification failed: {exc}')
        for rejected in data.get('rejected', []):
            print(f'NBA registered arm rejected: {rejected}')
        return entries
    except Exception as exc:
        print(f'NBA registered arms unavailable: {type(exc).__name__}: {exc}')
        return [('registry', {'sha': '0' * 64, 'N': 3205, 'min_days': 30},
                 {'error': f'{type(exc).__name__}: {exc}'})]


_CACHE_MAX_AGE_HOURS = 36
_REGISTRY_ROW = {'sha': '0' * 64, 'N': 3205, 'min_days': 30}


def _tracker_folder():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'shared_wong_choi'))
    from hypothesis_judge import control_root
    return Path(control_root()) / 'learning' / 'forward' / 'nba'


def _scan_error(aid, state, message, cache_at):
    """Keep a prior observation for reference without returning it as this scan's judgment."""
    row = {'state': 'error', 'error': message}
    judgment = state.get('judgment')
    if isinstance(judgment, dict):
        previous = {'at': cache_at, 'judgment': judgment}
    else:
        previous = state.get('previous_judgment')
    if previous:
        row['previous_judgment'] = previous
        if _good_verdict(previous, aid):
            verdict = previous['judgment']['evaluations'][aid]['verdict']
            when = previous.get('at') or '時間不詳'
            row['error'] += f"；舊判決 {verdict}（上次快取：{when}），今次未核實"
    return row


def _as_error(entries, message, cache_at):
    return [[aid, arm, _scan_error(aid, state, message, cache_at)]
            for aid, arm, state in entries if aid != 'registry']


def _write_json_atomic(path, payload):
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tracker-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _write_cache(folder, payload):
    _write_json_atomic(folder / 'tracker-cache.json', payload)  # one atomic file: status and entries together


def _read_cache(folder):
    try:
        data = json.loads((folder / 'tracker-cache.json').read_text())
        if not isinstance(data, dict) or not isinstance(data.get('entries'), list):
            raise ValueError('invalid cache')
        rows = []
        for row in data['entries']:
            if (isinstance(row, list) and len(row) == 3 and isinstance(row[0], str) and isinstance(row[1], dict)
                    and isinstance(row[1].get('sha'), str) and re.fullmatch(r'[0-9a-f]{64}', row[1]['sha'])
                    and type(row[1].get('N')) is int and type(row[1].get('min_days')) is int):
                aid = _clean_text(row[0])
                state = _checked_state(row[2])
                # Older failed scans stored the previous verdict as current and lost its timestamp.
                legacy_error = 'version' not in data and state.get('state') == 'error'
                if (data.get('ok') is False or legacy_error) and isinstance(state.get('judgment'), dict):
                    state = _scan_error(aid, state, state.get('error') or data.get('error') or '背景掃描失敗', None)
                rows.append([aid, row[1], state])
            else:  # isolate one bad row; the other arms stay on the board
                name = _clean_text(row[0]) if isinstance(row, list) and row else '?'
                rows.append(['registry', _REGISTRY_ROW, {'state': 'error', 'error': f'arm 快取資料格式唔啱：{name}'}])
        data['entries'] = rows
        return data
    except (OSError, ValueError):
        return None


def _clean_text(value):
    """Board text must always encode as UTF-8 (lone surrogates would break the whole publish)."""
    return str(value).encode('utf-8', 'replace').decode('utf-8')


def _deep_clean(value):
    """Replace un-encodable text everywhere, so one bad string can never poison a verdict or the cache."""
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, dict):
        return {_clean_text(k) if isinstance(k, str) else k: _deep_clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_clean(v) for v in value]
    return value


def _checked_judgment(judgment):
    """Validate a verdict on its own; a malformed one becomes an explicit error verdict (never dropped)."""
    if judgment is None:
        return None
    try:
        if not isinstance(judgment, dict) or not isinstance(judgment.get('state'), str):
            raise ValueError('not a verdict object')
        judgment = _deep_clean(judgment)
        evaluations = judgment.get('evaluations', {})
        if not isinstance(evaluations, dict):
            raise ValueError('evaluations malformed')
        # One arm's malformed evaluation must not hide the others: mark only that entry.
        judgment = {**judgment, 'evaluations': {k: (v if isinstance(v, dict) else
                                                    {'verdict': None, 'reason': '判決資料格式唔啱'})
                                                for k, v in evaluations.items()}}
        json.dumps(judgment, ensure_ascii=False).encode('utf-8')
        return judgment
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        return {'state': 'error', 'detail': _clean_text(f'判決資料格式唔啱：{exc}')}


def _checked_state(state):
    """Progress and verdict are validated separately: bad progress must never hide a frozen verdict."""
    if not isinstance(state, dict):
        return {'state': 'error', 'error': '快取狀態格式唔啱'}
    judgment = _checked_judgment(state.get('judgment'))
    keep = {'judgment': judgment} if judgment is not None else {}
    if 'error' in state and state.get('state', 'error') == 'error':
        if isinstance(state.get('previous_judgment'), dict):
            keep['previous_judgment'] = _deep_clean(state['previous_judgment'])
        return {'state': 'error', 'error': _clean_text(state['error']), **keep}
    counts = state.get('counts')
    if (state.get('state') not in ('ready', 'collecting', 'paused', 'expired') or not isinstance(counts, dict)
            or any(type(counts.get(k)) is not int or counts[k] < 0 for k in ('legs', 'games', 'days'))
            or not isinstance(counts.get('excluded', {}), dict) or not isinstance(state.get('sources', {}), dict)):
        return {'state': 'error', 'error': '快取進度格式唔啱', **keep}
    progress = {k: v for k, v in state.items() if k != 'judgment'}
    try:
        json.dumps(progress, ensure_ascii=False).encode('utf-8')
    except (TypeError, ValueError, UnicodeEncodeError):
        return {'state': 'error', 'error': '快取進度有唔可以編碼嘅文字', **keep}
    return {**progress, **keep}


def _registered_background():
    """Run in a separate process so the postgame job never waits for the scan."""
    import fcntl
    import os
    from datetime import datetime, timezone
    if os.environ.get('PYTEST_CURRENT_TEST'):
        return
    import nba_daily_schedule
    folder = _tracker_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.tracker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        _scan_and_cache(folder, lambda key, message: nba_daily_schedule.notify_once(key, message, audience='primary'),
                        datetime.now(timezone.utc).isoformat())
        _refresh_registered_board(folder)



def _refresh_registered_board(folder):
    # Refresh the board after the asynchronous scan, without rerunning evaluations.
    try:
        fb = _forward_board()
        data = _read_cache(folder)
        if data is None:
            raise ValueError('scan cache unavailable')
        rows = []
        _append_registered_rows(fb, rows, data['entries'])
        fb.replace_rows('nba', 'learn_', rows, rows_updated_at=data.get('at'))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'NBA forward board refresh failed: {exc}', file=sys.stderr)


def _good_verdict(state, aid=None):
    """A verdict usable for this arm: family state not error and, once evaluated, a dict evaluation for the arm."""
    j = state.get('judgment') if isinstance(state, dict) else None
    if not isinstance(j, dict) or j.get('state') != 'evaluated':
        return None  # only a finished verdict replaces a cached one (pending/waiting/error never do)
    ev = j.get('evaluations')
    if not isinstance(ev, dict) or not isinstance(ev.get(aid), dict) or ev[aid].get('verdict') not in _VERDICTS:
        return None
    return j


_VERDICTS = ('PASS', 'NO_PASS', 'UNDETERMINED')


def _scan_and_cache(folder, notify, at):
    cache = _read_cache(folder) or {}
    previous = cache.get('entries', [])
    try:
        entries = [_deep_clean(list(e)) for e in _registered_progress(notify)]
        last = {(aid, arm['sha']): state for aid, arm, state in previous}
        for aid, arm, state in entries:
            old = last.get((aid, arm['sha']))
            if (old and (_good_verdict(old, aid) or _good_verdict(old.get('previous_judgment'), aid))
                    and not _good_verdict(state, aid)):
                failed = _checked_judgment(state.get('judgment')) or {}
                reason = state.get('error') or failed.get('detail') or failed.get('reason') or failed.get('state')
                state.update(_scan_error(aid, old, f"今次未能核實判決：{reason or '冇判決資料'}", cache.get('at')))
                state.pop('judgment', None)
        error = next((e[2]['error'] for e in entries if e[0] == 'registry' and 'error' in e[2]), None)
    except Exception as exc:
        entries, error = [], f'{type(exc).__name__}: {exc}'
    if error is not None:
        # Whole scan failed (timeout, registry): keep the known arms visible as errors.
        entries = _as_error(previous, f'背景掃描失敗 {at}：{error}', cache.get('at')) + [['registry', _REGISTRY_ROW, {'error': error}]]
    else:
        # An arm with a verdict that is missing from this scan (e.g. manifest briefly rejected) stays visible.
        present = {e[0] for e in entries}
        vanished = [e for e in previous if e[0] not in present and e[0] != 'registry'
                    and (isinstance(e[2].get('judgment'), dict) or e[2].get('previous_judgment'))]
        entries += _as_error(vanished, f'今次掃描冇呢個 arm（{at}）', cache.get('at'))
    _write_cache(folder, {'version': 2, 'at': at, 'ok': error is None, 'error': error, 'entries': entries})


_SCAN_GRACE_HOURS = 2


def _utc_or_none(value):
    from datetime import datetime
    try:
        at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return None
    return at if at.utcoffset() is not None else None


class _CachedEntries(list):
    observed_at = None


def _registered_cached_and_start(now=None, *, start=True):
    from datetime import datetime, timezone, timedelta
    folder = _tracker_folder()
    data = _read_cache(folder)
    now = now or datetime.now(timezone.utc)
    cache_at = data.get('at') if data else None
    at = launched = None
    if data is None:
        entries = [['registry', _REGISTRY_ROW, {'error': '未有背景掃描結果（首次或快取損壞）'}]]
    else:
        entries = data['entries']
        at = _utc_or_none(cache_at)
        try:
            launched = _utc_or_none(json.loads((folder / 'tracker-launch.json').read_text()).get('at'))
        except (OSError, ValueError, AttributeError):
            launched = None
        problem = None
        if at is None or now - at > timedelta(hours=_CACHE_MAX_AGE_HOURS):
            problem = f"背景掃描過期（上次 {data.get('at')}）"
        elif launched is not None and launched > at and now - launched > timedelta(hours=_SCAN_GRACE_HOURS):
            # A scan was started after this cache but never replaced it: write failed or worker died.
            problem = f"上次背景掃描（{launched.isoformat()} 開始）冇寫到結果"
        if problem:
            entries = _as_error(entries, problem, cache_at) + [['registry', _REGISTRY_ROW, {'error': problem}]]
    if not start:
        result = _CachedEntries(entries)
        result.observed_at = cache_at
        return result
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # Keep the FIRST launch that has not produced a newer cache: retries must not reset the clock.
        if data is None or launched is None or (at is not None and launched <= at):
            _write_json_atomic(folder / 'tracker-launch.json', {'at': now.isoformat()})
        subprocess.Popen([sys.executable, '-c', 'import nba_forward_tracker as t; t._registered_background()'],
                         cwd=str(Path(__file__).parent), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        problem = f'背景 worker 起唔到：{exc}'
        entries = (_as_error(entries, problem, cache_at) + [e for e in entries if e[0] == 'registry']
                   + [['registry', _REGISTRY_ROW, {'error': problem}]])
    result = _CachedEntries(entries)
    result.observed_at = cache_at
    return result


def _load(script: str):
    path = REPO / script
    spec = importlib.util.spec_from_file_location(f"nba_forward_{path.parent.name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _verdict(result: dict) -> str:
    if result.get("rollback_decision") and result.get("frozen_spec", "").endswith("-v2"):
        return result["rollback_decision"]["note"]
    if result.get("test") == _NEW_BASE_TEST:
        return "⚠️ 建議撤回新底（Kelvin 決定）" if result.get("verdict") == "recommend_rollback" else "撤回門檻未達（Kelvin 決定）"
    if result.get("test") == _ABSENCE_TEST:
        return ("⚠️ 建議撤回傷停份額新底（WC_NBA_ABSENCE_BASE=0，Kelvin 決定）" if result.get("verdict") == "recommend_rollback"
                else "維持（撤回門檻未達，Kelvin 決定）")
    if result.get("test") == "OU_SGM_OVER" and result.get("frozen"):   # EXP-20261222-22 預先登記三段
        low, high = result.get("ci95") or [None, None]
        if low is not None and low > 0:
            return "✅ 普通 ROI 下界 > 0（下一步由 Kelvin 決定）"
        if high is not None and high < 0:
            return "⛔ STOP 建議停（Kelvin 決定）"
        return "未分到好壞（Kelvin 決定）"
    if result.get("test") == "SGM_BUFFER" or result.get("test") in _OU_SGM_TESTS:
        return "只報結果，由 Kelvin 決定"
    if result.get("test") == "FEATURED_V2_ROLLBACK":
        return "⚠️ 建議撤回（Kelvin 決定）" if result.get("verdict") == "recommend_rollback" else "繼續監察（Kelvin 決定）"
    if result.get("test") == "FEATURED_V3_POINTS":
        low, high = result.get("ci95") or [None, None]
        note = "；區間跨零，未分到高低" if low is not None and high is not None and low <= 0 <= high else ""
        return ("⚠️ 建議得分緩衝退回 0.5" if result.get("verdict") == "recommend_rollback" else "維持 1.5") + f"（Kelvin 決定{note}）"
    if result.get("test") == "FEATURED_BACKFILL":
        return "⚠️ 建議撤走補位（Kelvin 決定）" if result.get("withdraw") else "維持補位（Kelvin 決定）"
    if result.get("test") in ("BUF500", "BAL500"):
        return "⛔ STOP 建議（Kelvin 決定）" if result.get("stop") else "➡️ 中期只報（唔判 PASS）"
    if result.get("test") == "3PM_BB":
        return str(result.get("verdict", "未有判決"))
    if result.get("status") == "not_ready":
        return "未夠數"
    if result.get("test") in ("AST", "FG3", "H_GAP", "H_MIDBAND"):
        return {"supported": "SUPPORTED", "rejected": "REJECT", "undecided": "UNDECIDED"}.get(result.get("verdict"), "未有判決")
    if result.get("test") in ("MP", "SC"):
        return {"improved": "盈利改善", "worse": "建議退返 B2" if result.get("test") == "SC" else "建議退返舊 MS", "no_difference": "盈利冇分別",
                "insufficient": "樣本不足，未能判決"}.get(result.get("verdict"), "未有判決")
    if result.get("test") in ("F250", "V2_250"):
        return "⛔ STOP（明顯蝕緊）" if result.get("stop") else "➡️ 繼續（中期唔判 PASS）"
    if result.get("test") in ("DS", "AV_H1", "AV_H3", "AV_H4"):   # EXP-20261202-03 精選避開 arm
        return {"recommend": "✅ 建議上線剔走（Kelvin 決定）", "reject": "REJECT（剔走咗會賺嘅注）",
                "undecided": "未有證據（照記）", "holm_pending": "原始 p 已凍結，Holm 待定"}.get(result.get("verdict"), "未有判決")
    if str(result.get("test", "")).endswith("_I") and result.get("interim"):
        return "➡️ 中期只報（唔判決）"
    if result.get("test") == "SGM_AV":
        return {"recommend_avoid_rule": "建議 SGM 揀腿加避開規則（Kelvin 決定）", "no_rule_change": "SGM 揀腿唔改"}.get(result.get("verdict"), "未有判決")
    if result.get("test") == "SR":          # EXP-20261202-01 SGM 復出
        return {"bring_back": "✅ 建議復出（Kelvin 決定）", "stay_track_only": "維持只追蹤",
                "undecided": "未有證據（繼續追蹤）"}.get(result.get("verdict"), "未有判決")
    if result.get("test") in ("LS", "BP", "GAP", "LBE", "SBE"):   # EXP-20261203-41 Ladbrokes
        return {"profitable": "✅ 有利潤（Kelvin 決定）", "losing": "蝕緊", "undecided": "未有證據（繼續追蹤）",
                "worth": "✅ 值得兩邊比價", "not_worth": "唔值得", "signal": "✅ 價差係訊號（研究）", "no_signal": "價差唔係訊號",
                "supported": "✅ 有 edge（紙上）", "rejected": "❌ 冇 edge"}.get(result.get("verdict"), "未有判決")
    if result.get("test") == "M3F":
        return {"recommend_rollback": "⚠️ 建議退回 M2（Kelvin 決定）", "keep": "維持 M3"}.get(result.get("verdict"), "未有判決")
    if result.get("test") == "M2F":         # EXP-20261202-06 M2 rollback 監察
        return {"recommend_rollback": "⚠️ 建議退回舊 MS2（Kelvin 決定）", "keep": "維持 M2"}.get(result.get("verdict"), "未有判決")
    return "✅ PASS（訊號成立）" if result.get("pass") else "❌ 未過（冇證據）"


def _numbers(test: ForwardTest, result: dict) -> str:
    ci = result.get("ci95") or [None, None]
    if test.test == _NEW_BASE_TEST:
        from nba_engine.featured import NEW_BASE_TOOLTIP
        return (f"{result['days']} 日、{result['n_legs']} 線，log-loss 差 {result['delta_new_minus_old']:+.5f} "
                f"[{ci[0]:+.5f}, {ci[1]:+.5f}]\n11 月開發段：{NEW_BASE_TOOLTIP}")
    if test.test == _ABSENCE_TEST:
        from nba_engine.featured import ABSENCE_LABEL, ABSENCE_TOOLTIP
        return (f"{result['days']} 日、{result['n_legs']} 線，對現行新底 log-loss 差 {result['delta_new_minus_old']:+.5f} "
                f"[{ci[0]:+.5f}, {ci[1]:+.5f}]\n{ABSENCE_LABEL}：{ABSENCE_TOOLTIP}")
    fmt = lambda v: "N/A" if v is None else f"{v * 100:+.1f}pp"  # noqa: E731
    if test.test in _OU_SGM_TESTS:   # EXP-20261221-08/09：對照只係參考，唔凍結
        head = (f"{result.get('progress', {}).get('bets')} 張；ROI {fmt(result.get('roi'))} "
                f"[{fmt(ci[0])}, {fmt(ci[1])}]")
        leg = result.get('leg_roi')
        if isinstance(leg, dict):
            leg_ci = leg.get('ci95') or [None, None]
            head += f"；單腳 {leg.get('legs')} 隻 ROI {fmt(leg.get('roi'))} [{fmt(leg_ci[0])}, {fmt(leg_ci[1])}]"
        ref = result.get('baseline_reference')
        if not isinstance(ref, dict):
            return head + "；同期參考暫缺"
        diff = ref.get('difference_ci95') or [None, None]
        return (head + f"；{ref.get('label') or '參考・唔凍結'}：同期 {ref.get('baseline_bets')} 張 "
                f"ROI {fmt(ref.get('baseline_roi'))}；差 {fmt(ref.get('roi_difference'))} "
                f"[{fmt(diff[0])}, {fmt(diff[1])}]")
    if test.test == "SGM_BUFFER":
        diff = result.get('difference_ci95') or [None, None]
        return (f"{result.get('progress', {}).get('bets')} 張；ROI {fmt(result.get('roi'))} "
                f"[{fmt(ci[0])}, {fmt(ci[1])}]；同期 {result.get('baseline_bets')} 張 "
                f"ROI {fmt(result.get('baseline_roi'))}；差 {fmt(result.get('roi_difference'))} "
                f"[{fmt(diff[0])}, {fmt(diff[1])}]")
    if test.test in ("BUF500", "BUF2500", "BAL500", "BAL2500", "FEATURED_V2_ROLLBACK", "FEATURED_V3_POINTS"):
        extra = "".join(f"；{name} {part.get('bets')} 注 ROI {fmt(part.get('roi'))}"
                        for name, part in (("被剔走", result.get("dropped")), ("換入", result.get("added"))) if part)
        return (f"{result.get('n_bets')} 注、同期基線 {result.get('baseline_bets')} 注、{result.get('days')} 日；"
                f"ROI 差 {fmt(result.get('primary_delta'))} [{fmt(ci[0])}, {fmt(ci[1])}]" + extra)
    if test.test == "SGM_AV":
        pct = lambda v: "N/A" if v is None else f"{v * 100:+.1f}%"  # noqa: E731
        a, c = result.get("avoid") or {}, result.get("clean") or {}
        return (f"含避開腿 {a.get('n_bets')} 注 ROI {pct(a.get('roi'))} [{pct((a.get('ci95') or [None])[0])}, {pct((a.get('ci95') or [None, None])[1])}]；"
                f"乾淨 {c.get('n_bets')} 注 ROI {pct(c.get('roi'))}；未能標記 {result.get('unknown_slips')} 張")
    if test.test in ("DS", "AV_H1", "AV_H3", "AV_H4", "DS_I", "AV_H1_I", "AV_H3_I", "AV_H4_I"):
        pct = lambda v: "N/A" if v is None else f"{v * 100:+.1f}%"  # noqa: E731
        holm = result.get("holm_p")
        return (f"被剔走 {result.get('n_bets')} 注、{result.get('days')} 日；平注 ROI {pct(result.get('roi'))} "
                f"[{pct(ci[0])}, {pct(ci[1])}]；保留注 ROI {pct(result.get('kept_roi'))}；未能標記 {result.get('unknown')} 注"
                + (f"；原始 p {result['p_one_sided']:.3f}；Holm 待定" if holm is None and result.get("p_one_sided") is not None else ("" if holm is None else f"；Holm p {holm:.3f}")))
    if test.test in ("SR", "BR3", "BR4", "SGM_EDGE"):
        line = (f"{result.get('n_bets')} 注、{result.get('days')} 日；ROI {fmt(result.get('roi'))} "
                f"[{fmt(ci[0])}, {fmt(ci[1])}]")
        return line + (f"；命中 {fmt(result.get('hit_rate'))}" if test.test == "SR" else (f"；{result.get('power_limit')}" if test.test == "SGM_EDGE" else ""))
    if test.test in ("LS", "BP", "GAP", "LBE", "SBE"):
        ci = result.get("ci") or [None, None]
        unit = {"LS": "注", "BP": "注", "GAP": "腿", "LBE": "腿", "SBE": "腿"}[test.test]
        what = {"LS": "ROI", "BP": "ROI 提升", "GAP": "實際−模型（G+ 減 G−）", "LBE": "ROI", "SBE": "ROI"}[test.test]
        level = f"{(result.get('ci_level') or 0.95) * 100:.1f}%"
        return (f"{result.get('n_rows')} {unit}、{result.get('days')} 日；{what} {fmt(result.get('value'))} "
                f"{level} CI [{fmt(ci[0])}, {fmt(ci[1])}]")
    if test.test in ("M2F", "M3F"):
        ll = lambda v: "N/A" if v is None else f"{v:+.4f}"  # noqa: E731
        sub = result.get("persist_subset") or {}
        sci = sub.get("ci95") or [None, None]
        return (f"{result.get('n_legs')} 腿；log-loss 新−舊 {ll(result.get('delta_new_minus_old'))} [{ll(ci[0])}, {ll(ci[1])}]；"
                f"受影響子集 {ll(sub.get('delta'))} [{ll(sci[0])}, {ll(sci[1])}]")
    if test.test == "3PM_BB":
        return f"{result.get('n_legs')} 腿、{result.get('days')} 日；log-loss 差 {result['primary_delta']:+.4f} [{ci[0]:+.4f}, {ci[1]:+.4f}]"
    if test.test in ("H_GAP", "H_MIDBAND"):
        return f"{result.get('n_legs')} 腿、{result.get('days')} 日；殘差 {fmt(result.get('primary_delta'))} [{fmt(ci[0])}, {fmt(ci[1])}]"
    if test.test in ("AST", "FG3"):
        sides = result.get("sides", {})
        return (f"{result.get('n_legs')} 腿、{result.get('days')} 日；殘差 {fmt(result.get('primary_delta'))} "
                f"[{fmt(ci[0])}, {fmt(ci[1])}]；" + "；".join(
                    f"{side} {sides.get(side, {}).get('n', 0)} 腿 {fmt(sides.get(side, {}).get('residual'))}"
                    for side in ('over', 'under')))
    if test.test in _FEATURED_BET_TESTS:
        pct = lambda v: "N/A" if v is None else f"{v * 100:+.1f}%"  # noqa: E731
        hit = result.get("hit_rate")
        return (f"{result.get('n_bets')} 注、{result.get('days')} 日；命中 {'N/A' if hit is None else f'{hit * 100:.1f}%'}；"
                f"平注 ROI {pct(result.get('roi'))} [{pct(ci[0])}, {pct(ci[1])}]")
    if test.test in ("MP", "SC"):
        model = result.get("probability_model_id")
        return (f"{result.get('days')} 日、{result.get('n_bets')} 注；ROI 差 {fmt(result.get('primary_delta'))} [{fmt(ci[0])}, {fmt(ci[1])}]；"
                + (f"模型 {_short_version(model)}" if model else "⚠️ 舊凍結檔冇分模型版本"))
    if test.test == "RC":
        loss = result.get("logloss") or {}
        num = lambda v: "N/A" if v is None else f"{v:+.4f}"  # noqa: E731
        text = (f"{result.get('n_legs')} 腿、{result.get('days')} 日；log-loss 發佈 {num(loss.get('pub'))}、"
                f"RW {num(loss.get('rw'))}；差 {num(result.get('primary_delta'))} [{num(ci[0])}, {num(ci[1])}]；"
                f"RW − 純市場 {num(((result.get('secondary') or {}).get('rw_minus_mkt') or {}).get('delta'))}")
        if result.get("interrupted"):
            text += f"；⚠️ p_final 喺 {result['interrupted']} 換咗模型，母體截止"
        return text
    if test.test == "S2":
        loss = result.get("logloss") or {}
        num = lambda v: "N/A" if v is None else f"{v:+.4f}"  # noqa: E731
        return (f"{result.get('n_legs')} 腿、{result.get('days')} 日；log-loss 發佈 {loss.get('pub', float('nan')):.4f}、"
                f"MS2 {loss.get('ms2', float('nan')):.4f}；差 {num(result.get('primary_delta'))} [{num(ci[0])}, {num(ci[1])}]；"
                f"其中換新時間預測佔 {num((result.get('ms2_vs_msr') or {}).get('delta'))}")
    if test.test == "P":
        picked, control = result.get("picked") or {}, result.get("control") or {}
        rate = lambda side, key: "N/A" if side.get(key) is None else f"{side[key] * 100:.1f}%"  # noqa: E731
        return (f"揀中 {result.get('n_flagged')} 腿（中 {rate(picked, 'hit_rate')}、模型 {rate(picked, 'model')}、差一 {rate(picked, 'near_miss_rate')}）；"
                f"對照 {control.get('n')} 腿（中 {rate(control, 'hit_rate')}、模型 {rate(control, 'model')}）；"
                f"殘差差距 {fmt(result.get('primary_delta_resid'))} [{fmt(ci[0])}, {fmt(ci[1])}]")
    if test.test == "M":
        return (f"有旗標 {result.get('n_flagged')}／{result.get('n_legs')} 腿；"
                f"（實際−模型）差 {fmt(result.get('primary_delta_resid'))} [{fmt(ci[0])}, {fmt(ci[1])}]")
    roi = result.get("event_roi")
    return (f"{result.get('events')} 宗缺陣、{result.get('event_legs')} 腿；"
            f"校準差 {fmt(result.get('primary_delta_cal'))} [{fmt(ci[0])}, {fmt(ci[1])}]；"
            f"單注 ROI {'N/A' if roi is None else f'{roi * 100:+.1f}%'}")


def _append_registered_rows(fb, rows, registered):
    for aid, arm, state in registered:
        try:
            counts = state.get('counts') or {}
            name = state.get('state', 'error')
            note = (f"{counts.get('games', '—')} 場；悉尼日 {counts.get('days', '—')}/{arm['min_days']}；"
                    f"排除 {counts.get('excluded', {})}；上次掃描 {state.get('generated_at', '時間不詳')}") if name != 'error' else state.get('error', '')
            if name in ('paused', 'expired'):
                note += f"；{name} {state.get('sources', {}).get('offline', '')}"
            verdict = None
            judgment = state.get('judgment')
            if isinstance(judgment, dict):
                jstate = judgment.get('state', 'invalid')
                evaluation = (judgment.get('evaluations') or {}).get(aid, {})
                if jstate == 'evaluated' and isinstance(evaluation, dict) and evaluation.get('verdict'):
                    verdict = evaluation['verdict']
                    stats, holm, market = (evaluation.get(k) if isinstance(evaluation.get(k), dict) else {}
                                           for k in ('statistics', 'holm', 'market'))
                    note += (f"；判決 {verdict}（PASS 為紙上改善，交 Kelvin 決定）；原因 {evaluation.get('reason')}"
                             f"；Δ {stats.get('delta_logloss')}；CI {stats.get('ci_95')}；Holm p {holm.get('p_holm')}"
                             f"；市場 A−市場 {market.get('a_minus_market_logloss')}、B−市場 {market.get('b_minus_market_logloss')}"
                             f"，{market.get('legs')} 腿，覆蓋率 {market.get('coverage')}")
                    name = 'decided'
                else:
                    note += f"；判決狀態 {jstate}：{judgment.get('detail', judgment.get('reason', judgment.get('waiting_for', '')))}"
                    if jstate in ('error', 'pending', 'registry_error', 'paused', 'invalid'):
                        name = 'error'
            rows.append(fb.row(f"learn_{aid}_{arm['sha'][:12]}", 'NBA 自學登記 arm', aid,
                               count=counts.get('legs') if state.get('counts_known', True) else None,
                               minimum=arm['N'], unit='腿',
                               status={'paused': 'error', 'expired': 'error'}.get(name, name), note=note, verdict=verdict))
        except Exception as exc:  # noqa: BLE001 — one bad arm row must not block the rest of the board
            print(f"NBA 自學 arm 總板列出錯 {aid}: {type(exc).__name__}: {exc}")
            try:  # keep the arm visible as an error row (never silently dropped)
                judged = state.get('judgment') if isinstance(state, dict) else None
                ev = ((judged or {}).get('evaluations') or {}).get(aid) if isinstance(judged, dict) else None
                kept = _clean_text(ev.get('verdict')) if isinstance(ev, dict) and ev.get('verdict') else None
                rows.append(fb.row(f"learn_{_clean_text(aid)}_{str(arm.get('sha', '0' * 64))[:12]}", 'NBA 自學登記 arm',
                                   _clean_text(aid), count=None, minimum=arm.get('N'), unit='腿', status='error',
                                   note=_clean_text(f'總板顯示出錯：{type(exc).__name__}: {exc}'
                                                    + (f'；凍結判決 {kept}（交 Kelvin 決定）' if kept else '')),
                                   verdict=kept))
            except Exception as inner:  # noqa: BLE001
                print(f"NBA 自學 arm 錯誤列都寫唔到 {aid}: {inner}")


def _tracking_receipt(tests, report, registered, rows, board_published, *, asynchronous):
    """Aggregate evidence only; no runner data, arm names or verdicts.

    Registered-arm scans are asynchronous and cached. This receipt never
    claims that the newly launched background scan or a notification finished.
    """
    result = {'version': 1, 'active_total': 0, 'active_checked': 0, 'active_deferred': 0,
              'active_failed': 0, 'active_unknown': 0, 'stopped_total': 0,
              'stopped_verified': 0, 'stopped_unverified': 0,
              'registered_total': len(registered), 'registered_errors': 0,
              'registered_mode': 'deferred' if asynchronous else 'not_applicable',
              'board_published': bool(board_published), 'board_error_rows': 0,
              'notifications': 'unverified'}
    for test in tests:
        item = report.get(test.key)
        if test.stopped:
            result['stopped_total'] += 1
            if (isinstance(item, dict) and item.get('stopped') is True and isinstance(item.get('frozen_result'), dict)
                    and isinstance(item['frozen_result'].get('progress'), dict) and item['frozen_result']['progress']
                    and isinstance(item['frozen_result']['progress'].get('checkpoint'), dict)
                    and item['frozen_result']['progress']['checkpoint'] and not item.get('frozen_error')):
                result['stopped_verified'] += 1
            else:
                result['stopped_unverified'] += 1
            continue
        result['active_total'] += 1
        if not isinstance(item, dict):
            result['active_unknown'] += 1
        elif item.get('error') or (item.get('holm_pending') and item.get('latest_error')):
            result['active_failed'] += 1
        elif type(item.get('ready')) is not bool or not isinstance(item.get('checkpoint'), dict) or not item['checkpoint']:
            result['active_unknown'] += 1
        elif item.get('blocked_reason') or (isinstance(item.get('evaluation'), dict) and item['evaluation'].get('status') == 'not_ready'):
            result['active_deferred'] += 1
        else:
            result['active_checked'] += 1
    for _, _, state in registered:
        judgment = state.get('judgment') if isinstance(state, dict) else None
        if (not isinstance(state, dict) or state.get('error') or state.get('state') in ('error', 'invalid')
                or (isinstance(judgment, dict) and judgment.get('state') in ('error', 'invalid', 'registry_error'))):
            result['registered_errors'] += 1
    result['board_error_rows'] = sum(1 for row in rows if isinstance(row, dict) and row.get('status') == 'error')
    return result


_SEGMENTED = ("MP", "SC")   # EXP-20261202-06：呢兩個 forward 要按 probability_model_id 分開計同判
_VERSIONED = (*_SEGMENTED, "M3F")   # 主列只計現役版本；其他版本／舊凍結檔各自一行，唔准混


def _fv():
    """共用凍結判決核心同已登記 spec（shared_wong_choi）。"""
    shared = str(Path(__file__).resolve().parents[2] / "shared_wong_choi")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import frozen_specs
    import frozen_verdict
    return frozen_verdict, frozen_specs


def _frozen_file(test, reports, version=None):
    """所有凍結腳本共用嘅檔名；分版本嘅加版本 hash（同 M3F 一樣）。"""
    suffix = f"-{hashlib.sha256(version.encode()).hexdigest()[:12]}" if version else ""
    return Path(reports) / f"{test.experiment.split()[0]}-{test.test}{suffix}-result.json"


def _frozen_reading(test, reports, version=None, path=None):
    """經共用核心讀凍結檔 → 未判／有效／殘缺／版本唔同。未登記 spec 有檔都只係殘缺。唔拋錯。"""
    fv, specs = _fv()
    path = Path(path or _frozen_file(test, reports, version))
    spec = specs.NBA.get(test.test)
    if spec is None:
        return fv.Reading(fv.UNJUDGED)
    return _consistent(test, reports, path, _with_holm(test, reports, fv.read(path, spec, version)))


def _checked_result(test, result, version=None):
    """評估腳本冇寫檔（只回傳）時直接驗回傳內容；同讀檔一樣嚴。"""
    fv, specs = _fv()
    spec = specs.NBA.get(test.test)
    if spec is None:
        return fv.Reading(fv.BROKEN, None, "未登記判決 spec，未能重驗")
    if spec.previous and result.get(fv.STAMP) != spec.version:
        return fv.Reading(fv.BROKEN, result, "新判決缺少現役規則版本，舊判決要讀凍結檔")
    return _consistent(test, None, None, _with_holm(test, None, fv.check(result, spec, version)))


def _consistent(test, reports, path, reading):
    fv, _ = _fv()
    if not reading.valid:
        return reading
    model = reading.result.get("probability_model_id")
    progress = reading.result.get("progress", {})
    checkpoint = progress.get("checkpoint", {}) if isinstance(progress, dict) else None
    if checkpoint is not None and (not isinstance(checkpoint, dict) or any(type(v) is not int or v < 0 for v in checkpoint.values())):
        return fv.Reading(fv.BROKEN, reading.result, "checkpoint 欄位類型唔啱")
    if isinstance(progress, dict) and any(k in progress and (type(progress[k]) is not int or progress[k] < 0)
                                          for k in ("bets", "days", "events", "flagged_legs", "persist_player_games")):
        return fv.Reading(fv.BROKEN, reading.result, "progress 計數類型唔啱")
    if "test" not in reading.result:
        return fv.Reading(fv.BROKEN, reading.result, "缺少測試名")
    if reading.result.get("test", test.test) != test.test:
        return fv.Reading(fv.BROKEN, reading.result, "測試名唔一致")
    if path is not None and test.test in _VERSIONED and path not in (_frozen_file(test, reports, model), _frozen_file(test, reports)):
        return fv.Reading(fv.BROKEN, reading.result, "檔名同模型版本唔一致")
    return reading


def _with_holm(test, reports, reading):
    """DS 終判要配 Holm family 凍結檔（獨立讀，唔靠今次讀帳）；未有 family 就照 holm_pending。"""
    fv, specs = _fv()
    if test.test != "DS" or reports is None or not reading.valid or reading.result.get("holm_p") is not None:
        return reading
    path = Path(reports) / f"{test.experiment.split()[0]}-holm-result.json"
    if not path.is_file():
        return reading
    try:
        family = json.loads(path.read_text(encoding="utf-8"))
        if "DS" not in family["eligible"]:
            return reading
        _verify_holm(test, reports, reading.result, family)
        merged = {**reading.result, "holm_p": family["adjusted"]["DS"]}
        merged["verdict"] = specs.NBA["DS"].recompute(merged)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        why = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else type(exc).__name__
        return fv.Reading(fv.BROKEN, reading.result, f"Holm family 檔未能核實 {why}")
    return fv.check(merged, specs.NBA["DS"])


def _verify_holm(test, reports, ds, family):
    """family 檔入面嘅 adjusted.DS 一定要同 DS 原始 p（同其他 eligible arm 嘅原始 p）經正式 holm() 重算吻合；
    唔吻合（例如配咗另一批結果嘅 family 檔）就 raise ValueError，唔准當有效。唔改任何檔。"""
    stats = _load("docs/experiments/patches/nba_featured_disagree/statistics.py")
    experiment, eligible = test.experiment.split()[0], family["eligible"]
    pvalues = {}
    for arm in stats.ARMS:
        if arm not in eligible:
            pvalues[arm] = None   # 停咗／冇原始結果：登記規則照當 p = 1
            continue
        raw = (ds if arm == "DS" else json.loads((Path(reports) / f"{experiment}-{arm}-result.json").read_text(encoding="utf-8")))
        p = raw.get("p_one_sided") if isinstance(raw, dict) else None
        if type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError(f"{arm} 原始 p 唔係有效數字")
        pvalues[arm] = p
    claimed, expected = family["adjusted"]["DS"], stats.holm(pvalues)["DS"]
    if type(claimed) not in (int, float) or not math.isfinite(claimed) or not math.isclose(claimed, expected, rel_tol=0, abs_tol=1e-12):
        raise ValueError(f"DS Holm p {claimed} 同原始 p 重算 {expected:.6g} 唔吻合")


def _frozen_paths(test, reports):
    """分版本測試全部凍結檔（連舊嘅唔分版本檔）；讀唔到都照列，唔准無聲消失。"""
    base = Path(reports) / f"{test.experiment.split()[0]}-{test.test}"
    legacy = Path(f"{base}-result.json")
    return sorted(Path(reports).glob(f"{base.name}-*-result.json")) + ([legacy] if legacy.exists() else [])


_COUNT_FIELDS = (("days", "days"), ("bets", "n_bets"), ("flagged_legs", "n_legs"))


def _frozen_item(test, reading):
    """凍結咗之後只用凍結檔內容（唔讀最新帳）。殘缺／版本唔同成行顯示錯誤，唔重判、唔改檔。"""
    if not reading.valid:
        return {"error": reading.note(), "frozen_state": reading.state}
    _, specs = _fv()
    result = reading.result
    progress = result.get("progress") if isinstance(result.get("progress"), dict) else {}
    # 只帶顯示需要嘅計數；其他進度欄唔可以控制凍結後總板。
    done = {k: v for k, v in progress.items() if k in ("bets", "days", "events", "flagged_legs", "persist_player_games", "checkpoint")}
    counts = {field: result[key] for field, key in _COUNT_FIELDS if type(result.get(key)) is int}
    if test.test == "3PM_BB" and type(result.get("n_legs")) is int:
        counts["bets"] = result["n_legs"]
    registered = {field: n for field, key in _COUNT_FIELDS for f, n in specs.NBA[test.test].minimum if f == key}
    keep = {k: result[k] for k in ("probability_model_id", "coefficient_version", "skipped_days") if k in result}
    if result.get("rollback_decision") and reading.valid and result.get("frozen_spec", "").endswith("-v2"):
        keep["rollback_decision"] = result["rollback_decision"]
    return {**done, **counts, **keep, "holm_pending": test.test == "DS" and result.get("holm_p") is None,
            "checkpoint": done.get("checkpoint") or registered or _SHOWN_CHECKPOINT.get(test.test, {}),
            "ready": True, "verdict": _verdict(result), "frozen_state": reading.state}


# 只供顯示：RC 換模型截止可以短過 14 日，所以最少值唔入 spec（spec 重算入面分開驗）
_SHOWN_CHECKPOINT = {"RC": {"days": 14, "flagged_legs": 10000}}


def _notify_frozen(notify, test, result):
    """只有有效凍結判決先發；notify_once 保證同一個 key 只發一次，失敗下次再試。"""
    version = result.get("probability_model_id") if test.test in _VERSIONED else None
    try:
        numbers = _numbers(test, result)
    except Exception as exc:  # noqa: BLE001 — 顯示出錯唔可以食咗判決通知
        numbers = f"數字顯示出錯：{type(exc).__name__}"
    try:
        notify(f"forward-ready:{test.key}" + (":holm" if result.get("holm_p") is not None else "") + (f":{version}" if version else ""),
               f"🧪 NBA forward 測試夠數：{test.label}（{test.experiment}）\n"
               f"判決：{_verdict(result)}\n{numbers}\n"
               f"下一步：{test.action}\n（live 唔會自動改，上唔上線係你決定）")
    except Exception as exc:  # noqa: BLE001 — 一個測試通知失敗唔可以拖垮其他
        print(f"NBA forward 通知失敗 {test.key}: {type(exc).__name__}: {exc}")


def _notify_unverified(notify, key, test, reading):
    """夠數但凍結判決唔有效：照通知夠數，但唔講判決。"""
    try:
        notify(f"forward-ready:{key}:unverified", f"🧪 NBA forward 測試夠數：{test.label}（{test.experiment}）\n"
               f"{reading.note()}；請人手核對凍結檔。\n（live 唔會自動改，上唔上線係你決定）")
    except Exception as exc:  # noqa: BLE001
        print(f"NBA forward 通知失敗 {key}: {type(exc).__name__}: {exc}")


def _blocked(item):
    """停喺一個過咗去嘅賽日 = 阻塞（之後嘅日子全部唔會計）；今日或者之後嘅只係等賽果。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    missing = item.get("missing") if isinstance(item.get("missing"), dict) else {}
    day, reason = missing.get("date") or item.get("blocked_day"), missing.get("reason") or item.get("reason")
    if not day or str(day) >= datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat():
        return None
    if missing.get("has_decision") is False:
        reason = "冇賽前決定檔，唔准事後補"
    elif missing.get("has_result") is False or reason == "pending_settlement":
        reason = "欠賽果結算"
    return f"阻塞：{day}（{reason}），未能凍結判決"


def _short_version(version):
    return ":".join(str(version).split(":")[1:2]) or str(version)


def _annotate(row, item):
    """總板列另外講：阻塞、最新收集數、證據異常、其他模型版本。唔改判決。"""
    notes = [row["note"]] if row.get("note") else []
    if item.get("spec_note"):
        notes.append(item["spec_note"])
    if item.get("blocked_reason"):
        notes.append(item["blocked_reason"])
        if row.get("status") == "collecting":
            row["status"] = "stalled"
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()
    days = item.get("skipped_days")
    skipped = [d for d in days if str(d) < today] if isinstance(days, list) else []   # 今日之後仲可以補跑，未算缺日
    if skipped:
        notes.append(f"賽前資料唔齊，冇計 {len(skipped)} 日：" + "、".join(map(str, skipped)))
    if item.get("latest_error"):
        notes.append(f"⚠️ 最新證據讀唔到，判決照舊保留：{item['latest_error']}")
    for field, now in (item.get("latest") or {}).items():
        judged = item.get(field)
        if type(judged) is int and field in (item.get("checkpoint") or {}):
            if now < judged:
                notes.append(f"⚠️ 最新證據得 {now}，少過判決時 {judged}，要核對")
            elif now > judged:
                notes.append(f"判決樣本 {judged}，最新收集 {now}")
    others = [f"{_short_version(v)} {s.get('bets')} 注／{s.get('days')} 日" for v, s in (item.get("versions") or {}).items()
              if v != item.get("probability_model_id")]
    if others:
        notes.append("其他模型版本分開計：" + "、".join(others))
    if item.get("anomalies"):
        notes.append(f"⚠️ {len(item['anomalies'])} 項模型版本異常，冇計入任何版本")
    if notes:
        row["note"] = "；".join(notes)
    return row


def _less_gc(fn):
    """盤口帳逐行 json.loads 出成千萬個細 dict，預設每 700 個就掃一次垃圾，用咗一半時間（I208）。

    只係掃疏啲（唔係停），計出嚟嘅嘢一樣；做完還原。
    """
    @functools.wraps(fn)
    def run(*args, **kwargs):
        before = gc.get_threshold()
        gc.set_threshold(200_000, 20, 50)
        try:
            return fn(*args, **kwargs)
        finally:
            gc.set_threshold(*before)
    return run


def _validate_stopped_result(test, result):
    """Validate the existing frozen evidence before displaying its numbers."""
    if not isinstance(result, dict) or result.get("experiment") != test.experiment.split()[0] or result.get("test") != test.test:
        raise ValueError("frozen result identity mismatch")
    if (test.test == "3PM_BB" and result.get("verdict") != "REJECT") or (test.test in ("M", "T") and result.get("pass") is not False):
        raise ValueError("frozen result verdict mismatch")
    progress = result.get("progress")
    if not isinstance(progress, dict) or not isinstance(progress.get("checkpoint"), dict) or progress.get("ready") is not True:
        raise ValueError("invalid frozen progress")
    expected = {"M": {"days": 21, "flagged_legs": 800}, "T": {"events": 60, "event_legs": 200}, "3PM_BB": {"bets": 2000}}.get(test.test)
    if not expected or any(type(progress["checkpoint"].get(k)) is not int or progress["checkpoint"][k] != v
                           or type(progress.get(k)) is not int or progress[k] < v for k, v in expected.items()):
        raise ValueError("invalid frozen checkpoint or count")
    return progress


def _enabled_tests(tests):
    if any(t.test in (_NEW_BASE_TEST, _ABSENCE_TEST) for t in tests):
        nba = str(Path(__file__).resolve().parents[1])
        if nba not in sys.path:
            sys.path.insert(0, nba)
        from nba_engine.new_base import absence_enabled, enabled
        off = set() if enabled() else {_NEW_BASE_TEST}
        if not absence_enabled():
            off.add(_ABSENCE_TEST)
        if off:
            return tuple(t for t in tests if t.test not in off)
    return tests


@_less_gc
def check(*, ledger: Path, analysis: Path, reports: Path,
          notify: Callable[[str, str], object],
          tests: tuple[ForwardTest, ...] = FORWARD_TESTS,
          loader: Callable = _load, receipt: dict | None = None) -> dict:
    """→ {key: progress}。夠數就凍結評估一次並 notify（notify_once 保證唔會重覆推）。"""
    report: dict = {}
    # A frozen evaluator's status() describes all its checkpoints. Avoid reading
    # the entire ledger for each checkpoint. Never cache an evaluation or failure,
    # and never reuse a status across runs.
    status_for_script = {}
    grouped = None
    group_error = None
    disagree_script = "docs/experiments/patches/nba_featured_disagree/evaluate.py"
    fv, _ = _fv()
    def notification_result(test, reading, evaluated=None):
        result = reading.result
        cutoff = result.get('cutoff')
        if test.test not in _OU_SGM_TESTS or not cutoff:
            return result
        if evaluated is None and _frozen_file(test, reports).exists():
            try:
                evaluated = loader(test.script).evaluate(ledger, analysis, reports, only=test.test)[test.test]
            except Exception:  # 參考資料讀唔到唔影響已驗證判決
                return result
        ref = evaluated.get('baseline_reference') if isinstance(evaluated, dict) and evaluated.get('cutoff') == cutoff else None
        return {**result, 'baseline_reference': ref if isinstance(ref, dict) and ref.get('cutoff') == cutoff else None}

    production_registry = tests is FORWARD_TESTS and loader is _load
    tests = _enabled_tests(tests)
    queue = [(test, None) for test in tests]
    extra = []   # 分版本測試另外加嘅行：(test, key, 標籤)
    for test, pinned in queue:   # pinned：其他模型版本 ID，或者已有凍結檔路徑
        key = test.key + (f"@{pinned}" if isinstance(pinned, str) else "")
        if test.stopped:
            # 唯讀既有凍結結果；缺檔都唔重新評估或者推送。
            path = reports / f"{test.experiment.split()[0]}-{test.test}-result.json"
            try:
                result = json.loads(path.read_text())
                progress = _validate_stopped_result(test, result)
                report[test.key] = {**progress, "frozen_result": result, "stopped": True}
            except (OSError, ValueError) as exc:
                report[test.key] = {"stopped": True, "frozen_error": str(exc)}
            continue
        if isinstance(pinned, Path):   # 已凍結嘅其他版本／舊檔：只讀凍結檔，唔讀最新帳
            reading = _frozen_reading(test, reports, path=pinned)
            model = (reading.result or {}).get("probability_model_id")
            key = f"{test.key}@{model}" if isinstance(model, str) and model else f"{test.key}@{pinned.name}"
            extra.append((test, key, f"模型 {_short_version(model)}" if isinstance(model, str) and model else f"舊凍結檔 {pinned.name}"))
            report[key] = _frozen_item(test, reading)
            (_notify_frozen(notify, test, reading.result) if reading.valid else _notify_unverified(notify, key, test, reading))
            continue
        if isinstance(pinned, str):
            extra.append((test, key, f"模型 {_short_version(pinned)}"))
        reading = _frozen_reading(test, reports, pinned) if test.test not in _VERSIONED or pinned else fv.Reading(fv.UNJUDGED)
        family_missing = (test.test == "DS" and reading.valid and reading.result.get("holm_p") is None
                          and not (reports / f"{test.experiment.split()[0]}-holm-result.json").exists())
        if reading.state != fv.UNJUDGED and not family_missing:   # 凍結後只讀原判；缺 family 要續跑
            report[key] = _frozen_item(test, reading)
            (_notify_frozen(notify, test, notification_result(test, reading)) if reading.valid else _notify_unverified(notify, key, test, reading))
            continue
        version, latest_error = pinned, None
        try:
            if test.script == disagree_script and loader is _load:
                if grouped is None and group_error is None:
                    try:
                        module = loader(test.script)
                        module._cache().clear()
                        data = module.load_ledger(ledger)
                        rows = module.build_rows(data, module.featured_records())
                        try:
                            days = module._sgm_days(ledger, analysis)
                            sgm_error = None
                        except Exception as exc:  # secondary SGM must not block featured arms
                            days = []
                            sgm_error = f"{type(exc).__name__}: {exc}"
                        states = module.status(ledger, analysis, rows=rows, sgm_days=days)
                        if sgm_error:
                            states["SGM_AV"] = {"error": sgm_error, "ready": False}
                        results = module.evaluate(ledger, analysis, reports, rows=rows, sgm_days=days, data=data,
                                                  stopped=getattr(module, "STOPPED", ()))
                        grouped = (states, results)
                    except TimeoutError:
                        group_error = {"status": "skipped: timeout", "error": "export_tracking timeout"}
                        print("WARNING: NBA disagree tracker skipped: export_tracking timeout")
                    except Exception as exc:
                        group_error = {"error": f"{type(exc).__name__}: {exc}"}
                if group_error is not None:
                    report[key] = ({**_frozen_item(test, reading), "latest_error": group_error.get("error", "讀帳失敗")}
                                   if family_missing else dict(group_error))
                    continue
                progress = grouped[0][test.test]
                if family_missing:
                    refreshed = _frozen_reading(test, reports)
                    if refreshed.valid and refreshed.result.get("holm_p") is not None:
                        report[key] = _frozen_item(test, refreshed)
                        _notify_frozen(notify, test, refreshed.result)
                        continue
            else:
                if test.script not in status_for_script:
                    module = loader(test.script)
                    statuses = module.status(ledger, analysis)
                    if not isinstance(statuses, dict) or test.test not in statuses:
                        raise ValueError("missing checkpoint status")
                    status_for_script[test.script] = (module, statuses)
                module, statuses = status_for_script[test.script]
                progress = dict(statuses[test.test])
        except Exception as exc:  # noqa: BLE001 — a tracker failure must never block postgame
            progress, latest_error = {}, f"{type(exc).__name__}: {exc}"
        if test.test in _VERSIONED and pinned is None:
            # 主列 = 現役版本；其他已凍結檔（連讀唔到嘅）同其他已夠數版本各自一行
            version = progress.get("coefficient_version" if test.test == "M3F" else "probability_model_id") or None
            own = _frozen_file(test, reports, version) if version else None
            queue.extend((test, path) for path in _frozen_paths(test, reports) if path != own)
            queue.extend((test, v) for v, s in (progress.get("versions") or {}).items()
                         if s.get("ready") and v != version and not _frozen_file(test, reports, v).exists())
            reading = _frozen_reading(test, reports, version) if version else fv.Reading(fv.UNJUDGED)
            if reading.state != fv.UNJUDGED:
                report[key] = _frozen_item(test, reading)
                (_notify_frozen(notify, test, reading.result) if reading.valid else _notify_unverified(notify, key, test, reading))
                continue
        elif pinned:
            progress = dict((progress.get("versions") or {}).get(pinned) or {}, probability_model_id=pinned)
        if latest_error:
            report[key] = ({**_frozen_item(test, reading), "latest_error": latest_error}
                           if family_missing else {"error": latest_error})
            continue
        if test.test not in _fv()[1].NBA:
            progress["spec_note"] = "未登記規格"
        report[key] = progress
        if not progress.get("ready"):
            if family_missing:
                report[key] = _frozen_item(test, reading)
                continue
            if test.test in _fv()[1].NBA and (blocked := _blocked(progress)):
                progress["blocked_reason"] = blocked
            continue
        try:
            result = (grouped[1][test.test] if test.script == disagree_script and loader is _load
                      else module.evaluate(ledger, analysis, reports, only=test.test,
                                           **({"version": version} if version and test.test in _SEGMENTED else {}))[test.test])
        except Exception as exc:  # noqa: BLE001 — isolate one failed evaluation
            report[key] = {**progress, "error": f"{type(exc).__name__}: {exc}"}
            continue
        if result.get("error"):
            report[key] = {**progress, "error": result["error"]}
            continue
        if result.get("status") == "not_ready":
            report[key] = {**progress, "ready": False, "evaluation": result}
            continue
        if test.test not in _fv()[1].NBA:
            # 未登記判決 spec：評估器回傳嘅判決未能重驗，唔顯示判決（唔好 PASS），只報夠數；補齊 spec 先顯示。
            report[key] = {**progress, "spec_note": "未登記規格，未能驗證判決，只報夠數"}
            _notify_unverified(notify, key, test, fv.Reading(fv.BROKEN, result, "未登記判決 spec，未能重驗"))
            continue
        # 啱啱凍結：經核心讀返個檔（腳本冇寫檔先驗回傳），唔直接信評估回傳
        reading = _frozen_reading(test, reports, version)
        if reading.state == fv.UNJUDGED:
            reading = _checked_result(test, result, version)
        report[key] = _frozen_item(test, reading)
        (_notify_frozen(notify, test, notification_result(test, reading, result)) if reading.valid else _notify_unverified(notify, key, test, reading))
    registered = _registered_cached_and_start() if production_registry else []
    for aid, arm, state in registered:
        report[f"learn_{aid}_{arm['sha'][:12]}"] = state
    board_published, rows = False, []
    try:   # 共用總板（系統升級第 5 項）；壞咗都唔阻判決同推送
        fb = _forward_board()
        rows = [_annotate(_board_row(fb, t, report.get(t.key) or {}), report.get(t.key) or {}) for t in tests]
        for t, key, label in extra:
            item = report.get(key) or {}
            rows.append(_annotate(_board_row(fb, replace(t, key=key, label=f"{t.label}（{label}）"), item), item))
        _append_registered_rows(fb, rows, registered)
        start_error = next((state.get('error') for _, _, state in registered
                            if str(state.get('error', '')).startswith('背景 worker 起唔到：')), None)
        if start_error:
            rows.append(fb.row('worker_start_error', 'NBA 背景掃描', '自學登記', status='error', note=start_error))
        fb.publish("nba", rows, preserve_prefix='learn_', observed_at=getattr(registered, 'observed_at', None))
        board_published = True
    except Exception as exc:  # noqa: BLE001
        print(f"forward 總板寫唔到：{type(exc).__name__}: {exc}")
    if receipt is not None:
        try:
            receipt.update(_tracking_receipt(tests, report, registered, rows, board_published,
                                              asynchronous=production_registry))
        except Exception:  # Observational metadata must never alter tracker outcomes.
            receipt.clear()
            receipt.update({'version': 1, 'status': 'unavailable'})
    return report


def _board_verdict(text):
    """`_verdict()` 嘅文字 → 總板判決代碼（只認 STOP／REJECT；其他唔觸發 ⛔）。"""
    if not text:
        return None
    upper = str(text).upper()
    if "STOP" in upper:
        return "STOP"
    if "REJECT" in upper:
        return "REJECT"
    if "未過" in str(text):           # 終判未過 = 預先登記嘅「停或者重新設計」
        return "REJECT"
    return str(text)


def _waiting_days(field, item, cp) -> str:
    """注數夠但賽日未夠時講明等緊咩（只係顯示）。"""
    days, target = item.get("days"), cp.get("days")
    if field == "days" or type(days) is not int or type(target) is not int or days >= target:
        return ""
    return f"仲要等賽日：{days}/{target}"


def _board_row(fb, test: ForwardTest, item: dict) -> dict:
    """NBA 進度嘅計數欄唔一樣（注／日／宗）：揀第一個有 checkpoint 嘅欄。"""
    if test.stopped:
        progress = item.get("frozen_result", {}).get("progress", {})
        cp = progress.get("checkpoint", {})
        field, unit = {"M": ("days", "日"), "3PM_BB": ("bets", "腿")}.get(test.test, ("events", "宗"))
        note = test.stop_note
        if item.get("frozen_error"):
            note += "；凍結結果讀取失敗"
        return fb.row(test.key, test.label, test.experiment, count=progress.get(field),
                      minimum=cp.get(field), unit=unit, status="stop", note=note)
    if item.get("error"):
        return fb.row(test.key, test.label, test.experiment, status="error", note=item["error"])
    if decision := item.get("rollback_decision"):
        return fb.row(test.key, test.label, test.experiment, count=item.get("bets"),
                      minimum=(item.get("checkpoint") or {}).get("bets"), unit="注", status="decided",
                      verdict=decision["state"], note=decision["note"])
    verdict = _board_verdict(item.get("verdict"))
    has_verdict = bool(verdict and verdict not in ("未夠數", "未有判決", "樣本不足，未能判決") and not str(verdict).startswith("➡️"))  # 中期「繼續」唔係終判
    status = "decided" if has_verdict else ("ready" if item.get("ready") else "collecting")
    if item.get("holm_pending"):
        status = "error" if item.get("latest_error") else "ready"
    cp = item.get("checkpoint") or {}
    if test.test == "M3F":
        return fb.row(test.key, test.label, test.experiment, count=item.get("persist_player_games"),
                      minimum=cp.get("persist_player_games"), unit="場次", status=status,
                      note=f"{item.get('days', 0)}／{cp.get('days', 0)} 日；係數 {item.get('coefficient_version', '未知')}", verdict=verdict)
    if test.test in ("AST", "FG3", "H_GAP", "H_MIDBAND"):
        return fb.row(test.key, test.label, test.experiment, count=item.get("days"), minimum=cp.get("days"),
                      unit="日", status=status,
                      note=f"{item.get('flagged_legs', 0)}／{cp.get('flagged_legs', 3000)} 腿",
                      verdict=_board_verdict(item.get("verdict")))
    if test.test == "3PM_BB":
        return fb.row(test.key, test.label, test.experiment, count=item.get("bets"), minimum=cp.get("bets"),
                      unit="腿", status=status, note=test.action if item.get("ready") else "", verdict=verdict)
    fields = (("days", "日"), ("bets", "注"), ("events", "宗")) if test.test in ("MP", "SC") else (("bets", "場"), ("days", "日")) if test.test == "GAP" else (("bets", "腿"), ("days", "日")) if test.test in ("LBE", "SBE") else (("bets", "注"), ("days", "日"), ("events", "宗"))
    for field, unit in fields:
        if field in cp:
            return fb.row(test.key, test.label, test.experiment, count=item.get(field), minimum=cp[field],
                          unit=unit, status=status,
                          note=(f"注數 {item.get('bets', 0)}／{cp.get('bets', 150 if test.test == 'SC' else 600)}" if test.test in ("MP", "SC") else (test.action if item.get("ready") or has_verdict else _waiting_days(field, item, cp))),
                          verdict=verdict)
    return fb.row(test.key, test.label, test.experiment, status=status, verdict=verdict)


class _Shown(dict):
    def __missing__(self, key):
        return "?"


def summary_line(report: dict) -> str:
    parts = []
    errors = dict.fromkeys(str(item['error']) for key, item in report.items()
                           if key.startswith('learn_') and item.get('error'))
    parts.extend(f'NBA 自學登記 ⚠️ {error}' for error in errors)
    parts.extend(f"{key} {item.get('blocked_reason') or '⚠️ 最新證據：' + item['latest_error']}" for key, item in report.items()
                 if item.get("latest_error") or str(item.get("blocked_reason") or "").startswith("阻塞："))
    for test in _enabled_tests(FORWARD_TESTS):
        item = report.get(test.key) or {}
        if isinstance(item.get("checkpoint"), dict):   # 凍結檔冇某個門檻欄：顯示「?」，唔好成句 KeyError
            item = {**item, "checkpoint": _Shown(item["checkpoint"])}
        if test.stopped:
            parts.append(f"{test.experiment} 已停（{test.stop_note}）")
        elif item.get("error") or not item.get("checkpoint"):
            parts.append(f"{test.experiment} ⚠️")
        elif test.test in (_NEW_BASE_TEST, _ABSENCE_TEST):
            parts.append(f"{test.label} {item.get('days')}/{item['checkpoint']['days']} 日" + (" ✅" if item.get("ready") else ""))
        elif test.test in ("BUF500", "BUF2500", "BAL500", "BAL2500"):
            parts.append(f"{test.label} {item.get('bets')}/{item['checkpoint']['bets']} 注"
                         + (f"（{item['blocked_reason']}）" if item.get('blocked_reason') else "")
                         + (" ✅" if item.get("ready") else ""))
        elif test.test in _FEATURED_BET_TESTS:
            parts.append(f"{test.experiment} {item.get('bets')}/{item['checkpoint']['bets']} 注"
                         + (" ✅" if item.get("ready") else ""))
        elif test.test in ("DS", "AV_H1", "AV_H3", "AV_H4", "DS_I", "AV_H1_I", "AV_H3_I", "AV_H4_I"):
            parts.append(f"{test.experiment} 剔走 {item.get('bets')}/{item['checkpoint']['bets']} 注（未能標記 {item.get('unknown')}）"
                         + (" ✅" if item.get("ready") else ""))
        elif test.test == "3PM_BB":
            parts.append(f"{test.experiment} {item.get('bets')}/{item['checkpoint']['bets']} 腿" + (" ✅" if item.get("ready") else ""))
        elif test.test in ("BR3", "BR4", "SGM_EDGE", "SGM_BUFFER") or test.test in _OU_SGM_TESTS:
            parts.append(f"{test.label} {item.get('bets')}/{item['checkpoint']['bets']} 注" + (" ✅" if item.get("ready") else ""))
        elif test.test == "SGM_AV":
            parts.append(f"{test.experiment} {item.get('days')}/{item['checkpoint']['days']} 日、{item.get('bets')}/{item['checkpoint']['bets']} 注" + (" ✅" if item.get("ready") else ""))
        elif test.test in ("SR", "LS", "BP", "GAP", "LBE", "SBE"):
            parts.append(f"{test.experiment} {item.get('days')}/{item['checkpoint']['days']} 日、{item.get('bets')}/{item['checkpoint']['bets']} "
                         + {"GAP": "場", "LBE": "腿", "SBE": "腿"}.get(test.test, "注") + (" ✅" if item.get("ready") else ""))
        elif test.test in ("M2F", "M3F"):
            parts.append(f"{test.experiment} {item.get('days')}/{item['checkpoint']['days']} 日、"
                         f"持續傷缺 {item.get('persist_player_games')}/{item['checkpoint']['persist_player_games']} 場次"
                         + (" ✅" if item.get("ready") else ""))
        elif test.test in ("MP", "SC"):
            parts.append(f"{test.experiment} {item.get('days')}/{item['checkpoint']['days']} 日、{item.get('bets')}/{item['checkpoint']['bets']} 注" + (" ✅" if item.get("ready") else ""))
        elif test.test in ("M", "S2", "RC", "AST", "FG3", "H_GAP", "H_MIDBAND"):
            parts.append(f"{test.experiment} {item.get('days')}/{item['checkpoint']['days']} 日、"
                         f"{item.get('flagged_legs')}/{item['checkpoint']['flagged_legs']} 腿"
                         + (" ✅" if item.get("ready") else ""))
        else:
            parts.append(f"{test.experiment} {item.get('events')}/{item['checkpoint']['events']} 宗、"
                         f"{item.get('event_legs')}/{item['checkpoint']['event_legs']} 腿"
                         + (" ✅" if item.get("ready") else ""))
    return "；".join(parts)


def _forward_board():
    """共用 forward 總板（shared_wong_choi/forward_board.py）；用檔案路徑載入，唔拉成個 package。"""
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "shared_wong_choi" / "forward_board.py"
    spec = importlib.util.spec_from_file_location("wc_forward_board", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
