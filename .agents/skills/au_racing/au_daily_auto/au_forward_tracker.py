"""AU forward-test tracker：所有進行中嘅 forward／shadow 測試一張表，夠數即刻 Telegram 一次。

點解有呢個：每個 AU forward 測試以前各自喺 scheduler 寫 `runlog.warn`，而 `au_notify.send`
唔推 warning —— 即係夠數都冇人知。S2 forward（EXP-20261016-03）甚至冇 scheduler step。
2026-11-01 Kelvin：「all the forward test when they are ready to be experimented they should
send me a telegram message」。HKJC 同類機制：`hkjc_forward_tracker.py`。

規矩（AGENTS.md「Forward 測試一律登記入追蹤表」）：每個 AU forward／shadow 測試都要加入
`FORWARD_TESTS`。呢度**永遠唔會改模型、唔會自動評估要人手開嘅 family** —— 只係話你知夠數。
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / ".agents/skills"))
from shared_wong_choi.forward_notice import quiet_verdict, short_message

REPO = Path(__file__).resolve().parents[4]
STATE_FILE = "au-forward-tracker-state.json"


@dataclass(frozen=True)
class ForwardTest:
    key: str
    label: str
    experiment: str
    kind: str            # status_file | s2_status
    minimum: int
    unit: str            # 場 | 賽日
    action: str          # 夠數之後要做乜
    status_file: str = ""
    ready_from_status: bool = False   # True = 跟狀態檔自己嘅 boolean `ready`（只限要同時夠賽日＋場數嘅測試）


FORWARD_TESTS: tuple[ForwardTest, ...] = (
    ForwardTest("au_tabicl_paper", "AU TabICL 賽前封存紙上 forward", "EXP-20261222-43",
                "au_tabicl_paper", 2000, "場",
                "2026-12-29 起：撤回要主尺 CI 全負兼歷史重跑確認；至少 40 個賽日而且 2,000 場；夠數自動判一次並凍結（主尺頭馬 Δll bootstrap 10,000 次、AUC／Gold／Good 護欄）；PASS 交 Kelvin 決定，唔自動上線",
                status_file="au-tabicl-paper-status.json", ready_from_status=True),
    ForwardTest("refund_fav_v1", "退款優惠：市場第 1 熱門 <4 倍（紙上）", "EXP-20261222-23",
                "status_file", 1000, "注", "至少 30 個賽日；按連實際退款 ROI 的信賴區間凍結判決",
                status_file="au-refund-pick-status.json", ready_from_status=True),
    ForwardTest("exotic_shadow", "AU 組合定額紙上盤", "EXP-20261218-11",
                "status_file", 300, "注", "合計 ROI 按賽日 bootstrap 95% 下界 > 0 為 PASS；上線由 Kelvin 決定",
                status_file="au-exotic-shadow-forward-status.json", ready_from_status=True),
    ForwardTest("benter_stage2", "Benter 第二階段 Betfair shadow", "EXP-20261216-14",
                "benter_stage2", 60, "賽日", "主指標同截點市場 log-loss 差，賽日 bootstrap 2,000 次 95% 下界 > 0；查看凍結結果，上線由 Kelvin 決定"),
    ForwardTest("benter_stage2_sb_early_v2", "Benter 第二階段 Sportsbet early shadow v2", "EXP-20261216-14",
                "benter_stage2_sb_early", 60, "賽日", "同早段市場比較，查看獨立凍結結果；上線由 Kelvin 決定"),
    ForwardTest("benter_place_bf_t10", "Benter 入位 Betfair T−10 shadow", "EXP-20261216-19",
                "benter_place_bf_t10", 60, "賽日", "場均二元 log-loss 差，按日 bootstrap 2,000 次，95% 下界 > 1e−9；上線由 Kelvin 決定"),
    ForwardTest("benter_place_sb_early_v2", "Benter 入位 Sportsbet early shadow v2", "EXP-20261216-19",
                "benter_place_sb_early", 60, "賽日", "場均二元 log-loss 差，按日 bootstrap 2,000 次，95% 下界 > 1e−9；上線由 Kelvin 決定"),
    ForwardTest("wet_cohort", "濕地好手模型殘差 forward", "EXP-20261216-03",
                "wet_cohort", 4107, "匹", "已凍結判決；查看狀態，不自動改模型",
                status_file="au-wet-cohort-forward-status.json"),
    ForwardTest("fit_calibration", "人馬合拍純校準 forward", "EXP-20261208-02",
                "fit_calibration", 2100, "匹", "已凍結判決，查看狀態及結果；不自動改模型",
                status_file="au-fit-calibration-forward-status.json", ready_from_status=True),
    ForwardTest("winning_time_blind", "WinningTime 速度盲測（global_add＋近期加權兩組，共用 terminal）",
                "EXP-20260927-02 / EXP-20261009-05", "status_file", 2000, "場",
                "scheduler 夠數會自動揭盲同判 Stage 4；睇 AU_Speed_Candidate_Gate.json，上線要 /approve SHA",
                status_file="au-speed-shadow-status.json"),
    ForwardTest("s2_forward", "S2 forward（L600＋全程速度一半一半，refit 權重）",
                "EXP-20261016-03", "s2_status", 41, "賽日",
                "checkout 凍結 commit 之後跑 `python3 scratch/au_s2_forward_shadow_20261016.py evaluate`"
                "（一個 family 只開一次）"),
    ForwardTest("l600_recency", "L600 近期加權（已上線）forward 確認",
                "EXP-20261101-30", "status_file", 600, "場",
                "scheduler 夠數會自動判一次並凍結；Gold／Good 有一項點估計負就交你決定係咪還原",
                status_file="au-l600-recency-forward-status.json"),
    ForwardTest("draw_big_field", "大場次檔位分（≥8 匹，β 1.4274，用戶接受嘅實驗性上線）",
                "EXP-20261102-08", "status_file", 1000, "場",
                "scheduler 夠數會自動判一次（v3 fixed_rule：有檔位 vs 冇檔位）並凍結；睇 au-draw-forward-status.json，"
                "keep=false 就建議 WC_AU_DRAW_LIVE=0 回退",
                status_file="au-draw-forward-status.json"),
    ForwardTest("overseas_rating_proxy", "英愛法往績馬近績質素分由官方讓磅分推算（×0.43，用戶接受嘅實驗性上線）",
                "EXP-20261102-12", "status_file", 100, "場",
                "2026-12-29 起：同一退步指標兩段 CI 確認先建議撤回；夠數判一次（v3 fixed_rule：有代理 vs 冇代理）並凍結；睇 au-overseas-proxy-forward-status.json，"
                "keep=false 就建議 WC_AU_OVERSEAS_RATING_PROXY=0 回退",
                status_file="au-overseas-proxy-forward-status.json"),
    ForwardTest("heavy_h2", "大爛地近績質素分用返舊公式（H2；live 照用 C2，只做反事實）",
                "EXP-20261105-06", "status_file", 200, "場",
                "scheduler 夠數會自動判一次（v3 fixed_rule：live C2 vs H2，只計大爛地）並凍結；睇 au-heavy-h2-forward-status.json，"
                "adopt_h2=true 就由你決定係咪上線 H2",
                status_file="au-heavy-h2-forward-status.json"),
    ForwardTest("debut_neutral", "初出馬冇證據穩定性分 52.4 → 60（D1，用戶接受嘅實驗性上線）",
                "EXP-20261105-09", "status_file", 700, "場",
                "2026-12-29 起：同一退步指標兩段 CI 確認先建議撤回；夠數判一次（v3 fixed_rule：上線版 vs 舊 52.4）並凍結；睇 au-debut-neutral-forward-status.json，"
                "keep=false 就建議 WC_AU_DEBUT_NEUTRAL=0 回退",
                status_file="au-debut-neutral-forward-status.json"),
    ForwardTest("betfair_market_log", "Betfair 市場走勢記錄（API 自己記，T−60／T−15／T−5 最佳買賣價＋BSP）",
                "EXP-20261106-02", "status_file", 2000, "場",
                "夠數就跑修訂協議嘅 Q1（走勢喺 BSP 以外有冇資訊）同 Q2（四條 BSP 規則，Holm）；只係研究，唔會自動落注",
                status_file="au-betfair-log-status.json"),
    # lpos_backfill（EXP-20261120-87）已停：AllRacing 只回溯約 11 日，見 EXP-20261124-21。
    ForwardTest("lpos_forward", "末段扣位置 Lpos（手機逐駒分段，β 0.10 固定，只追蹤唔郁排名）",
                "EXP-20261116-20", "status_file", 2500, "場",
                "scheduler 夠數會自動判一次（v3 fixed_rule：live vs live＋0.10×Lpos）並凍結；睇 au-lpos-forward-status.json，"
                "win=true 先由你決定係咪上線（要另一個改動）",
                status_file="au-lpos-forward-status.json"),
    ForwardTest("lpos_live_forward", "Lpos 試上線撤回監察", "EXP-20261216-08",
                "lpos_live", 2500, "場", "2026-12-29 起：v3 fixed_rule 判一次並凍結；同一退步指標兩段 CI 確認先建議撤回，由 Kelvin 決定",
                status_file="au-lpos-live-forward-status.json"),
    ForwardTest("model_blend_live", "新模型混合排名試上線撤回監察", "EXP-20261224-61",
                "model_blend", 1000, "場", "2026-12-29 起：要同時夠 1,000 場同 10 個賽日；頭馬 log-loss 差（混合 vs 純引擎）判一次並凍結：95% 上界 < 0 兼歷史重跑同向先建議撤回、下界 > 0 留低、"
                "跨零維持現狀；撤唔撤由 Kelvin 決定", status_file="au-model-blend-forward-status.json", ready_from_status=True),
    ForwardTest("sb_over_betfair", "頭兩選 Sportsbet 位賠明顯高過 Betfair（≥1.10 倍）紙上位注（盲測，只計數量）",
                "EXP-20261121-31", "status_file", 1000, "注",
                "scheduler 夠數會自動判一次（高價組 ROI CI 下限 >0 同高過其餘）並凍結；睇 au-sb-betfair-forward-status.json，"
                "PASS 先由你決定點用（唔會自動落注）",
                status_file="au-sb-betfair-forward-status.json"),
    ForwardTest("age_upnil", "老馬（−3.46）＋練馬師剩餘表現（β 40）＋騎練總獎金實驗性上線退回監察；休後第二仗 0 上名（−1.93）shadow",
                "EXP-20261121-37", "status_file", 1000, "場",
                "scheduler 夠數會用 log-loss 尺判一次並凍結；睇 au-age-upnil-forward-status.json："
                "OLD／TRES／PRIZE rollback_recommended=true 就建議 WC_AU_OLD_HORSE_LIVE=0／WC_AU_TRAINER_RESIDUAL_LIVE=0／WC_AU_PEOPLE_PRIZE_LIVE=0；SUNIL PASS 先由你決定上唔上",
                status_file="au-age-upnil-forward-status.json"),
    ForwardTest("pr1_shadow", "表現評分 PR1（輸距＋負磅）疊 live shadow（唔郁排名）",
                "EXP-20261122-05", "status_file", 1000, "場",
                "scheduler 夠數會判一次並凍結：Good 同頭二選有中 CI 下界都 > 0 = PASS（Kelvin：咁先考慮犧牲 Gold）；"
                "睇 au-pr1-shadow-forward-status.json，上唔上線由你決定",
                status_file="au-pr1-shadow-forward-status.json"),
    ForwardTest("fq_floor", "近績質素分場內 SD 下限 0.3065（F1）退回監察（1,000 場 PASS，Kelvin 2026-12-22 確認保留）",
                "EXP-20261124-20", "status_file", 1000, "場",
                "scheduler 夠數會用 log-loss 尺 v2 判一次並凍結；睇 au-fq-floor-forward-status.json："
                "F1 rollback_recommended=true 就建議 WC_AU_FQ_SD_FLOOR_LIVE=0（要你決定）",
                status_file="au-fq-floor-forward-status.json"),
    ForwardTest("speed_live", "WinningTime 速度分（0.5 × 場內 z）上線退回監察：上線版 vs 冇速度分",
                "EXP-20261124-42", "status_file", 1000, "場",
                "scheduler 夠數會用 log-loss 尺 v2 判一次並凍結；睇 au-speed-forward-status.json："
                "SPEED rollback_recommended=true（機率變差、AUC 護欄唔過、或者 Gold／Good 都跌）就建議 WC_AU_SPEED_LIVE=0（要你決定）",
                status_file="au-speed-forward-status.json"),
    ForwardTest("speed_live_2000", "WinningTime 速度分延長判決（2,000 場）：上線版 vs 冇速度分",
                "EXP-20261124-42", "status_file", 2000, "場",
                "Kelvin 2026-12-22：1,000 場 REJECT 未觸發撤回，繼續上住延到 2,000 場；2026-12-29 起用原尺判一次，Δlog-loss 下界 > 0 兼歷史重跑同向先建議撤回；"
                "睇 au-speed-forward-2000-status.json，rollback_recommended=true 就建議 WC_AU_SPEED_LIVE=0（要你決定）",
                status_file="au-speed-forward-2000-status.json"),
    ForwardTest("s2_live", "S2（pace_figure 混 Sportsbet 全程速度＋pace_perf 權重 ×1.64）上線退回監察：上線版 vs 冇 S2",
                "EXP-20261127-03", "status_file", 1000, "場",
                "scheduler 夠數會用 log-loss 尺 v2 判一次並凍結；睇 au-s2-forward-status.json："
                "S2 rollback_recommended=true 就建議 WC_AU_S2_LIVE=0（要你決定）",
                status_file="au-s2-forward-status.json"),
    ForwardTest("trainer_residual_autorollback", "練馬師剩餘表現表版本 shadow＋自動回退（只比改寫咗舊歷史嘅重建）",
                "EXP-20261125-08", "status_file", 7, "賽日",
                "2026-12-29 起：每個改寫版本 3 個 7 賽日窗口；CI 下界 >0 兼同版本歷史重跑同向先自動退回；連續 3 個點估計 >0 只通知（另推 Telegram）；"
                "睇 au-trainer-residual-shadow-status.json，鎖咗要你查成因後 `au_residual_versions.py unpin`",
                status_file="au-trainer-residual-shadow-status.json"),
    ForwardTest("h1_trial_prep", "H1 試閘＋備戰分加重（w 凍結 0.79／1.35 分每 SD，shadow 唔郁排名）",
                "EXP-20261125-11", "status_file", 1000, "場",
                "要同時夠 30 個賽日同 1,000 場；scheduler 夠數會自動判一次（m3 追市場軌：log-loss 尺 v2 PASS＋"
                "市場尺 gap_change ≤ 0）並凍結；睇 au-h1-forward-status.json，PASS 先由你決定上唔上線（要另一個改動）",
                status_file="au-h1-forward-status.json", ready_from_status=True),
    # 通用假設 forward（au_hypothesis_forward.ARMS）：每個 arm 一行，status 檔 = au-hyp-forward-<id>.json。
    # test_au_hypothesis_forward 會核對 ARMS 同呢度一一對應。
    ForwardTest("h2_jockey_trainer", "H2 騎師＋練馬師分加重（w 凍結 0.99／0.85 分每 SD，shadow 唔郁排名）",
                "EXP-20261126-01", "status_file", 2000, "場",
                "要同時夠 60 個賽日同 2,000 場；夠數自動判一次（m3 追市場軌）並凍結；PASS 先由你決定上唔上線",
                status_file="au-hyp-forward-EXP-20261126-01.json", ready_from_status=True),
    ForwardTest("h3_spell_backup", "H3 休後狀態曲線（休 ≥90 日 −1.72、隔 ≤14 日 +1.15 分，shadow 唔郁排名）",
                "EXP-20261126-02", "status_file", 2000, "場",
                "要同時夠 60 個賽日同 2,000 場；夠數自動判一次（m3 追市場軌）並凍結；PASS 先由你決定上唔上線",
                status_file="au-hyp-forward-EXP-20261126-02.json", ready_from_status=True),
    ForwardTest("c_venue_poor", "同場未上過名 修正（venue_poor，模型高估，shadow 唔郁排名）",
                "EXP-20261201-05", "status_file", 2000, "場",
                "要同時夠 60 個賽日同 2,000 場；四個修正 arm 全部夠數先一次過判（家族 Holm＋m3 追市場軌）並凍結；PASS 先由你決定上唔上線",
                status_file="au-hyp-forward-EXP-20261201-05.json", ready_from_status=True),
    ForwardTest("c_third_up", "休後第三仗 修正（模型低估，shadow 唔郁排名）",
                "EXP-20261201-06", "status_file", 2000, "場",
                "要同時夠 60 個賽日同 2,000 場；四個修正 arm 全部夠數先一次過判（家族 Holm＋m3 追市場軌）並凍結；PASS 先由你決定上唔上線",
                status_file="au-hyp-forward-EXP-20261201-06.json", ready_from_status=True),
    ForwardTest("c_days36_89", "隔 36–89 日 修正（模型高估，shadow 唔郁排名）",
                "EXP-20261201-07", "status_file", 2000, "場",
                "要同時夠 60 個賽日同 2,000 場；四個修正 arm 全部夠數先一次過判（家族 Holm＋m3 追市場軌）並凍結；PASS 先由你決定上唔上線",
                status_file="au-hyp-forward-EXP-20261201-07.json", ready_from_status=True),
    ForwardTest("c_trip_cut", "大幅縮程 修正（模型高估，shadow 唔郁排名）",
                "EXP-20261201-08", "status_file", 2000, "場",
                "要同時夠 60 個賽日同 2,000 場；四個修正 arm 全部夠數先一次過判（家族 Holm＋m3 追市場軌）並凍結；PASS 先由你決定上唔上線",
                status_file="au-hyp-forward-EXP-20261201-08.json", ready_from_status=True),
    ForwardTest("trial_1_frac", "今輪試閘名次（最近一課、對同場有試閘嘅馬；w 凍結 −21.17 分／單位，shadow 唔郁排名）",
                "EXP-20261224-46", "status_file", 2500, "場",
                "要同時夠 80 個賽日同 2,500 場；夠數自動判一次（m3 追市場軌）並凍結；PASS 都要再問你先入分",
                status_file="au-hyp-forward-EXP-20261224-46.json", ready_from_status=True),
)

REGISTERED_LIST_FILE = "au-hyp-registered.json"   # = au_hypothesis_forward.REGISTERED_LIST_FILE（runner 寫）


def registered_tests(work_dir: Path) -> tuple[tuple[ForwardTest, ...], str]:
    """自學登記 arm（SL-PR3c-2）：讀 runner 今晚寫低嘅同一份清單，每個 frozen SHA 一行。→ (tests, 問題)。
    清單讀唔到 = 冇登記 arm（靜態照跑），問題字串會喺總板出一行 error。"""
    path = work_dir / REGISTERED_LIST_FILE
    if not path.exists():
        return (), ""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        _validate_registered_list(doc)
        tests = tuple(ForwardTest(
            f"learn_{a['id']}_{a['frozen_sha256'][:12]}", a["title"], a["id"], "status_file", int(a["target_races"]), "場",
            f"要同時夠 {int(a['target_days'])} 個賽日同 {int(a['target_races'])} 場（{a['end_date']} 到期，缺數封「未定」）；"
            f"家族 {a['family_id']} 季尾後全部夠數／到期先一次過判（Holm＋m3 追市場軌）；PASS 先由你決定上唔上線",
            status_file=a["status_file"], ready_from_status=True) for a in doc.get("arms") or [])
        error = doc.get("registry_error") or ""
        return tests, (f"登記鏈：{error}" if error else "")
    except Exception as exc:  # noqa: BLE001 — 壞清單只停登記 arm，靜態 forward 照跑（Sol r1）
        return (), f"{path.name}: {type(exc).__name__}: {exc}"


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


def _validate_registered_list(doc) -> None:
    if not isinstance(doc, dict) or not isinstance(doc.get("arms"), list):
        raise ValueError("清單唔係 {arms: [...]}")
    if doc.get("registry_error") is not None and not isinstance(doc["registry_error"], str):
        raise ValueError("registry_error 唔係字串")
    seen = set()
    for a in doc["arms"]:
        if not isinstance(a, dict):
            raise ValueError("arm 唔係 object")
        aid, sha = a.get("id"), a.get("frozen_sha256")
        if not (isinstance(aid, str) and _SAFE_ID.fullmatch(aid)) or not (isinstance(sha, str) and _SHA.fullmatch(sha)):
            raise ValueError(f"arm id／sha 唔啱：{aid!r}")
        if aid in seen or any(t.experiment == aid for t in FORWARD_TESTS):
            raise ValueError(f"arm id 重複或者撞靜態：{aid}")
        seen.add(aid)
        if a.get("status_file") != f"au-hyp-forward-{aid}.json":
            raise ValueError(f"status_file 唔啱：{a.get('status_file')!r}")
        for k in ("target_races", "target_days"):
            if type(a.get(k)) is not int or a[k] <= 0:
                raise ValueError(f"{k} 唔係正整數")
        for k in ("title", "end_date", "family_id"):
            if not isinstance(a.get(k), str) or not a[k]:
                raise ValueError(f"{k} 唔係字串")


_S2_DAYS = re.compile(r"forward days with snapshot \+ results:\s*(\d+)\s*/\s*(\d+)")
_S2_DONE = re.compile(r"already evaluated:\s*(True|False)")


def _default_run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=1800)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def progress(test: ForwardTest, *, work_dir: Path, run: Callable = _default_run) -> dict:
    """→ {count, minimum, ready, done, error}。讀唔到就 error，唔當 ready。"""
    out = {"count": None, "minimum": test.minimum, "ready": False, "done": False, "error": ""}
    if test.kind in ("benter_stage2", "benter_stage2_sb_early"):
        return _benter_progress(work_dir, test.minimum, "sb_early" if test.kind.endswith("sb_early") else "bf_t10")
    if test.kind in ("benter_place_bf_t10", "benter_place_sb_early"):
        return _benter_place_progress(work_dir, test.minimum, "sb_place_early" if test.kind.endswith("sb_early") else "bf_place_t10")
    if test.kind == "au_tabicl_paper":
        import au_tabicl_paper
        import codex_delegate
        root = codex_delegate.control_root() if Path(work_dir).resolve() == (Path(__file__).resolve().parent / "work").resolve() else Path(work_dir)
        paper_root = root / "au_tabicl_paper"
        status_path = root / test.status_file
        try:
            status = au_tabicl_paper.settle(paper_root, status_out=status_path)
        except Exception as exc:  # noqa: BLE001 — isolate this arm
            out["error"] = f"au_tabicl_paper {type(exc).__name__}"
            return out
        count = int(status.get("races_collected") or 0)
        minimum = int(status.get("target_races") or test.minimum)
        days = int(status.get("days_collected") or 0)
        target_days = int(status.get("target_days") or 40)
        missed = int(status.get("missed_races") or 0)
        missed_meetings = int(status.get("missed_meetings") or 0)
        evaluation = status.get("evaluation")
        ready = bool(status.get("ready"))
        done = isinstance(evaluation, dict) and evaluation.get("verdict") in ("PASS", "撤回", "未證實")
        missed_parts = []
        if missed:
            missed_parts.append(f"漏 {missed} 場")
        if missed_meetings:
            missed_parts.append(f"場次級 {missed_meetings} 個")
        day_note = f"賽日 {days}/{target_days}" + (f"・{'・'.join(missed_parts)}" if missed_parts else "")
        decision = (evaluation or {}).get("rollback_decision") if done else None
        return {"rollback_note": decision["note"] if decision else "",
                "count": count, "minimum": minimum, "ready": ready, "done": done,
                "verdict": evaluation.get("verdict") if done else None,
                "day_note": day_note, "excluded": status.get("excluded"), "error": ""}
    if test.kind == "wet_cohort":
        import au_cohort_residual_forward as wet
        root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or Path.home() / "WongChoiData" / "WongChoiControl")
        wet.update(root / "reviews" / "au", work_dir / test.status_file)
    if test.kind in ("lpos_live", "model_blend"):
        name, script = {
            "lpos_live": ("lpos live", REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_lpos_live_forward.py"),
            "model_blend": ("model blend", Path(__file__).with_name("au_model_blend_forward.py")),
        }[test.kind]
        try:
            rc, output = run([sys.executable, str(script), "--output", str(work_dir / test.status_file)])
        except (subprocess.TimeoutExpired, OSError) as exc:
            out["error"] = f"{name} {type(exc).__name__}"
            return out
        if rc:
            out["error"] = f"{name} rc={rc}: {output[-300:]}"
            return out
    if test.kind == "fit_calibration":
        script = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_fit_calibration_forward.py"
        try:
            rc, output = run([sys.executable, str(script), "--work-dir", str(work_dir)])
        except (subprocess.TimeoutExpired, OSError) as exc:
            # Isolate this arm: the other forward tests must still update and notify.
            out["error"] = f"fit calibration {type(exc).__name__}"
            return out
        if rc:
            out["error"] = f"fit calibration rc={rc}: {output[-300:]}"
            return out
    if test.kind in ("status_file", "fit_calibration", "lpos_live", "model_blend", "wet_cohort"):
        path = work_dir / test.status_file
        try:
            status = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            out["evidence_broken"] = not isinstance(exc, FileNotFoundError)
            out["error"] = f"{path.name}: {type(exc).__name__}"
            return out
        if not isinstance(status, dict):
            out["evidence_broken"] = True
            out["error"] = f"{path.name}: 唔係 object"
            return out
        if isinstance(status.get("excluded"), dict):
            out["excluded"] = status["excluded"]
        out["count"] = int(status.get("races_collected") or 0)
        out["minimum"] = int((status.get("config") or {}).get("target_races")
                             or status.get("target_races") or test.minimum)
        evaluation = status.get("evaluation")
        if test.key == "exotic_shadow" and status.get("errors"):
            # 已凍結之後，新賽日結算失敗同 995 注無關（照喺排程 runlog 記 failed）；只有未判或者
            # 錯誤落喺凍結日子先當證據壞。錯誤字串以 "<賽日資料夾>: …" 開頭。
            frozen_days = (set(map(str, evaluation["days"])) if isinstance(evaluation, dict)
                           and isinstance(evaluation.get("days"), list) and evaluation["days"] else None)
            errors = status["errors"] if isinstance(status["errors"], list) else [str(status["errors"])]
            if frozen_days is None or any(str(e)[:10] in frozen_days for e in errors):
                out.update(error=f"{path.name}: 結算證據有誤", evidence_broken=True)
                return out
        if test.key == "exotic_shadow" and evaluation is not None:
            if (not isinstance(evaluation, dict)
                    or evaluation.get("verdict") not in ("PASS", "FAIL")
                    or type(evaluation.get("bets")) is not int or evaluation["bets"] <= 0
                    or type(evaluation.get("lower_95")) not in (int, float) or not math.isfinite(evaluation["lower_95"])
                    or (evaluation["verdict"] == "PASS") != (evaluation["lower_95"] > 0)):
                out.update(error=f"{path.name}: 結算或凍結判決資料有誤", evidence_broken=True)
                return out
            total = (status.get("report") or {}).get("total", {}).get("all", {})
            frozen = status.get("frozen_report") if isinstance(status.get("frozen_report"), dict) else {}
            # total 會繼續變：優先用凍結日子重計嘅 ROI；只有同一批注數先可以報成凍結 ROI。
            roi = (frozen.get("roi") if frozen.get("bets") == evaluation["bets"]
                   else total.get("roi") if total.get("bets") == evaluation["bets"] else None)
            roi_text = f"{roi:+.1%}" if type(roi) in (float, int) and math.isfinite(roi) else "未封存"
            out["exotic_sample"] = {k: evaluation.get(k) for k in ("bets", "days", "lower_95", "verdict")}
            out["numbers"] = f"{evaluation['bets']} 注，ROI {roi_text}，95% 下界 {evaluation['lower_95']:+.1%}"
        if test.key == "refund_fav_v1":
            if status.get("errors"):
                out["evidence_broken"] = True
                out["error"] = f"{path.name}: 結算有錯，暫停顯示判決"
                return out
            if evaluation is not None and (not isinstance(evaluation, dict) or
                    evaluation.get("verdict") not in ("PASS", "STOP", "未分到")):
                out["evidence_broken"] = True
                out["error"] = f"{path.name}: evaluation 格式唔啱"
                return out
        if test.key in {"exotic_shadow", "refund_fav_v1"} and isinstance(evaluation, dict) and evaluation.get("bets"):
            out["count"] = int(evaluation["bets"])  # report the frozen judgment sample, not the running total
        if test.key in {"exotic_shadow", "refund_fav_v1"}:
            target = status.get("min_days")
            current = status.get("eligible_days")
            chosen = evaluation.get("days") if isinstance(evaluation, dict) else None
            if type(target) is int and target > 0:
                if isinstance(chosen, list) and chosen:
                    out["day_note"] = f"判決樣本 {len(chosen)}/{target} 個賽日"
                elif not evaluation and type(current) is int and current >= 0:
                    out["day_note"] = f"合資格賽日 {current}/{target}"
                elif not evaluation:
                    out["day_note"] = f"另需至少 {target} 個合資格賽日"
        if test.key == "betfair_market_log":
            # EXP-20261221-04：2,140 場時按協議做咗資料檢查，買賣差同 BSP 偏差唔過 → 停，Q1／Q2 冇跑。
            out["day_note"] = "已停：免費報價質素唔過（EXP-20261221-04），冇研究結論；記錄器照行，畀第二階段紙上盤用"
        elif test.key == "model_blend_live" and isinstance(evaluation, dict) and evaluation.get("ci95"):
            # 夠數通知一定要並列歷史判決同今次 CI（細樣本唔准推翻大樣本）
            low, high = evaluation["ci95"]
            out["day_note"] = (f"實戰 {evaluation['races']} 場／{evaluation['days']} 日：每場準咗 {evaluation['win_ll_gain']:+.4f}，"
                               f"95% CI [{low:+.4f}, {high:+.4f}]；歷史 1,600 場 +0.0193 [+0.0091, +0.0291]（EXP-20261224-61）")
        elif test.key == "trainer_residual_autorollback" and status.get("state") == "pending" and status.get("pinned") is False:
            out["day_note"] = "仍在監察，未觸發回退"
        decision = None
        if isinstance(evaluation, dict):
            result = evaluation.get("SPEED", evaluation) if test.key == "speed_live_2000" else evaluation
            decision = result.get("rollback_decision")
            if decision:
                out["rollback_note"] = decision["note"]
        if test.key == "refund_fav_v1" and evaluation and evaluation.get("ci95"):
            low, high = evaluation["ci95"]
            out["numbers"] = f"退款 ROI 95% CI [{low:+.1%}, {high:+.1%}]"
        if test.key == "trainer_residual_autorollback":
            out["window_warnings"] = status.get("window_warnings", {})
            if out["window_warnings"]:
                out["day_note"] = "；".join(out["window_warnings"].values())
        if test.key.startswith("learn_"):
            # 自學 arm：壞 evaluation 唔准當已判、唔准用掉通知（Sol r3）。靜態測試格式各異（例如
            # au-speed-shadow 冇 verdict），保持舊行為。
            valid = isinstance(evaluation, dict) and evaluation.get("verdict") in ("PASS", "FAIL", "UNDETERMINED")
            if (evaluation is not None or status.get("outcomes_visible")) and not valid:
                out["evidence_broken"] = True
                out["error"] = f"{path.name}: evaluation 格式唔啱"
                return out
            out["done"] = bool(valid)          # 只憑有效判決標記已判（Sol r4）
        else:
            out["done"] = bool(status.get("outcomes_visible") or evaluation)
        out["verdict"] = evaluation.get("verdict") if isinstance(evaluation, dict) else None
        if decision and test.key != "model_blend_live":
            out["verdict"] = decision["state"]
        if test.key == "betfair_market_log":
            out["done"], out["verdict"] = True, "STOP"
        elif test.ready_from_status and not evaluation and not out.get("day_note"):
            days, target = status.get("race_days"), status.get("target_days")
            if type(days) is int and type(target) is int and days < target:
                out["day_note"] = f"仲要等賽日：{days}/{target}"
        enough = out["count"] >= out["minimum"]
        if test.ready_from_status:
            # 只限明確標咗嘅測試（EXP-20261125-11：要同時夠賽日同場數），而且一定要係真 boolean
            flag = status.get("ready")
            if not isinstance(flag, bool):
                out["error"] = f"{path.name}: ready 唔係 boolean（{flag!r}）"
                out["ready"] = False
                return out
            enough = flag
        out["ready"] = out["done"] or enough
        return out
    if test.kind == "s2_status":
        rc, text = run([sys.executable, str(REPO / "scratch" / "au_s2_forward_shadow_20261016.py"), "status"])
        days, done = _S2_DAYS.search(text or ""), _S2_DONE.search(text or "")
        if rc != 0 or not days:
            out["error"] = f"s2 status rc={rc}"
            return out
        out["count"], out["minimum"] = int(days.group(1)), int(days.group(2))
        out["done"] = bool(done and done.group(1) == "True")
        out["ready"] = out["done"] or out["count"] >= out["minimum"]
        return out
    out["error"] = f"unknown kind {test.kind}"
    return out


def _verify_sb_v2(row, snapshot, day, race, arm):
    """Reconstruct the sealed quote from the exact source and scoring files."""
    import hashlib
    import math
    import au_benter_stage2 as stage2

    source = row["source"]
    raw = Path(source["odds_path"]).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if (digest != source["odds_sha256"] or digest != source["odds_file_sha256"]
            or digest != row["odds_file_sha256"] or len(raw) != source["odds_file_bytes"]):
        raise ValueError("odds file changed")
    document = json.loads(raw)
    if 'manifest.json' not in row['snapshot_sha256']:
        raise ValueError('unsealed manifest')
    manifest = json.loads((snapshot / 'manifest.json').read_bytes())
    created = stage2._time(manifest['created_at'])
    if created != stage2._time(row['snapshot_created_at']) or created > stage2._time(source['captured_at']):
        raise ValueError('scoring chronology mismatch')
    cat_path = Path(source['catalogue_path'])
    size = source['catalogue_bytes']
    if type(size) is not int or size < 0:
        raise ValueError('invalid catalogue length')
    with cat_path.open('rb') as fh:
        cat_raw = fh.read(size)
    if len(cat_raw) != size or hashlib.sha256(cat_raw).hexdigest() != source['catalogue_sha256']:
        raise ValueError('catalogue changed')
    catalogues = [json.loads(line) for line in cat_raw.splitlines() if line.strip()]
    start = stage2.sb_race_start(catalogues, day, document['venue'], race)
    if document['date'] != day or start is None or start != stage2._time(source['race_start']):
        raise ValueError('race start mismatch')
    evidence = {"document": document}
    quote = stage2.select_sb_quote(evidence, race_start=stage2._time(source["race_start"]), meeting_day=day)
    if (quote is None or quote["captured_at"] != stage2._time(source["captured_at"])
            or quote["sb_snapshot_sha256"] != source["sb_snapshot_sha256"]
            or quote["sb_snapshot_sha256"] != row["sb_snapshot_sha256"]):
        raise ValueError("quote changed")
    meeting_csv = snapshot / "Meeting_Auto_Scoring.csv"
    scoring = [meeting_csv] if meeting_csv.exists() else sorted(snapshot.glob("Race_*_Auto_Scoring.csv"))
    if not scoring or any(p.name not in row["snapshot_sha256"] for p in scoring):
        raise ValueError("unsealed scoring file")
    rows = stage2.model_probability._core().load_prediction_rows(snapshot, "au")[int(race)]
    if not stage2.valid_scoring_rows(rows):
        raise ValueError('duplicate scoring runners')
    runners = quote["races"][str(race)]
    if set(runners) != {str(x["horse_no"]) for x in rows}:
        raise ValueError("runner mismatch")
    field = "Sportsbet-FixedPlace" if arm == "sb_place_early" else "Sportsbet-FixedWin"
    prices = {x["horse_name"]: float(runners[str(x["horse_no"])][field]) for x in rows}
    if (len(prices) != len(rows) or prices != source["prices"]
            or any(not math.isfinite(x) or x <= 1 for x in prices.values())):
        raise ValueError("price mismatch")
    if arm == "sb_place_early":
        pi = stage2.place_market_probs(prices, row["k"])
    else:
        pi = dict(zip(prices, stage2.devig.power(list(prices.values())).probabilities))
    if set(pi) != set(row["pi"]) or any(abs(pi[n] - float(row["pi"][n])) > 1e-9 for n in pi):
        raise ValueError("market probability mismatch")


def _freeze(fv, path, spec, evaluation):
    """第一次凍結（先驗後寫、唔覆寫）→ (reading, 判決或者 None, 錯誤碼)。
    另一個 run 先寫咗 = verdict_conflict：今次唔當判決，下次先核對嗰份嘅證據；寫唔到 = frozen_invalid。"""
    reading = fv.write(path, spec, evaluation)
    if reading.raced:
        return reading, None, "verdict_conflict"
    return (reading, reading.result, "") if reading.valid else (reading, None, "frozen_invalid")


def _benter_progress(work_dir: Path, minimum: int, arm: str = "bf_t10") -> dict:
    """Count complete settled bf_t10 days; freeze the first 60-day verdict."""
    import hashlib
    import os
    import math
    import random
    import statistics
    from datetime import date, datetime, timedelta
    scripts = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import au_early_prices
    shared = REPO / ".agents/skills/shared_racing/scripts"
    if str(shared) not in sys.path:
        sys.path.insert(0, str(shared))
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from wongchoi_paths import AU_RACING, SnapshotArchiveOffline, prediction_snapshot_dir
    bad_lines = []
    def rows(path):
        # 壞行（例如截斷）當拒絕證據：擋住首次凍結，但唔會令已凍結判決喺讀檔前消失
        if not path.exists():
            return []
        out = []
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in filter(str.strip, f):
                try:
                    row = json.loads(line)
                except ValueError:
                    row = None
                (out if isinstance(row, dict) else bad_lines).append(row)
        return out
    predictions = rows(AU_RACING / "AU_Benter_Stage2.jsonl")
    results = rows(AU_RACING / "AU_Benter_Stage2_Results.jsonl")
    settled = {}
    for r in results:
        # Historical WIN settlements are shared by both WIN arms and have no arm.
        if r.get("arm") not in (None, arm):
            continue
        key = (r.get("day"), r.get("meeting"), str(r.get("race")))
        if key in settled:
            settled[key] = None
        else:
            settled[key] = r
    days = {}
    evidence = {}
    seen = set()
    rejected_evidence = len(bad_lines)
    settle_errors = 0
    unverifiable_days = set()
    def verify(path, expected, size=None):
        path = Path(path)
        if len(path.parts) > 2 and path.parts[1] == "Volumes" and not os.path.ismount(Path(*path.parts[:3])):
            raise SnapshotArchiveOffline(str(path))
        if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
            raise ValueError("invalid prefix length")
        with path.open("rb") as f:
            data = f.read() if size is None else f.read(size)
        if (size is not None and len(data) != size) or hashlib.sha256(data).hexdigest() != expected.lower():
            raise ValueError("evidence hash mismatch")
    for r in predictions:
        key = (r.get("day"), r.get("meeting"), str(r.get("race")))
        result = settled.get(key)
        if (r.get("arm") != arm or not result or result.get("status") != "matched" or key in seen
                or (arm == "sb_early" and (r.get("code_version") != "au-sb-win-code-v2" or key[0] < "2026-12-18"))):
            continue
        source = r.get("source") or {}
        try:
            if not isinstance(source, dict):
                raise ValueError("invalid source")
            hashes = r.get("snapshot_sha256")
            if not isinstance(hashes, dict) or not hashes or any(
                not isinstance(v, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", v)
                for v in hashes.values()
            ):
                raise ValueError("missing prediction hashes")
            snap = Path(r["snapshot"])
            if not snap.is_dir():
                meeting = next((p for p in (AU_RACING / key[1], AU_RACING / "Archive" / key[1]) if p.is_dir()), None)
                if meeting is not None:
                    snap = prediction_snapshot_dir(meeting) / snap.name
            for name, digest in hashes.items():
                if Path(name).name != name:
                    raise ValueError("invalid snapshot filename")
                verify(snap / name, digest)
            def timestamp(value):
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.utcoffset() is None:
                    raise ValueError("timezone missing")
                return parsed
            created = timestamp(r["snapshot_created_at"])
            day = date.fromisoformat(key[0])
            sha = source.get("snapshots_sha256" if arm == "bf_t10" else "odds_sha256")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
                raise ValueError("missing source hash")
            if arm == "bf_t10":
                verify(source["snapshots_path"], sha, source["snapshots_bytes"])
                verify(source["catalogue_path"], source["catalogue_sha256"], source["catalogue_bytes"])
                ts = source["ts"]
                if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
                    raise ValueError("invalid quote timestamp")
                quote = datetime.fromtimestamp(ts / 1000, au_early_prices.SYD)
                start = timestamp(source["start"])
                if start.astimezone(au_early_prices.SYD).date() != day or not start - timedelta(hours=6) < quote <= start - timedelta(minutes=10):
                    raise ValueError("quote outside cutoff")
            else:
                verify(source["odds_path"], sha)
                quote = timestamp(source["captured_at"]).astimezone(au_early_prices.SYD)
                if not au_early_prices.before_cutoff(quote, key[0]):
                    raise ValueError("quote outside cutoff")
                _verify_sb_v2(r, snap, key[0], key[2], arm)
            if quote.astimezone(au_early_prices.SYD).date() != day or created > quote:
                raise ValueError("invalid evidence chronology")
        except SnapshotArchiveOffline:
            unverifiable_days.add(key[0])
            continue
        except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
            rejected_evidence += 1
            if arm == "sb_early":
                settle_errors += 1
            continue
        f, pi, p, coef = (r.get(k) for k in ("f", "pi", "p", "coefficients"))
        if not all(isinstance(x, dict) and x for x in (f, pi, p, coef)) or set(f) != set(pi) or set(p) != set(pi):
            if arm == 'sb_early':
                settle_errors += 1
            continue
        try:
            from datetime import date
            date.fromisoformat(key[0])
            if any(not math.isfinite(float(coef[k])) for k in ("alpha", "beta")):
                if arm == 'sb_early':
                    settle_errors += 1
                continue
            if any(not math.isfinite(float(v)) or not 0 < float(v) <= 1 for obj in (f, pi, p) for v in obj.values()):
                if arm == 'sb_early':
                    settle_errors += 1
                continue
            if any(abs(sum(map(float, obj.values())) - 1) > 1e-6 for obj in (f, pi, p)):
                if arm == 'sb_early':
                    settle_errors += 1
                continue
            if arm == 'sb_early':
                import au_benter_stage2 as stage2
                if (not r.get('params', {}).get('fit_until') or date.fromisoformat(r['params']['fit_until']) >= day
                        or (coef.get('version') != 'warmup' and not coef.get('fit_until'))
                        or (coef.get('fit_until') and date.fromisoformat(coef['fit_until']) >= day)
                        or not coef.get('version')):
                    settle_errors += 1
                    continue
                if coef['version'] == 'warmup' and (float(coef['alpha']) != 0 or float(coef['beta']) != 1):
                    settle_errors += 1
                    continue
                expected = pi if coef['version'] == 'warmup' else stage2.combine(f, pi, float(coef['alpha']), float(coef['beta']))
                if expected is None or any(abs(expected[n] - float(p[n])) > 1e-9 for n in p):
                    settle_errors += 1
                    continue
                p = expected
            winner = result["winner"]
            float(pi[winner])  # Require a settled winner present in the market, including warmup.
            delta = 0.0 if arm == 'sb_early' and coef['version'] == 'warmup' else math.log(float(p[winner])) - math.log(float(pi[winner]))
        except (KeyError, TypeError, ValueError, OverflowError):
            if arm == 'sb_early':
                settle_errors += 1
            continue
        try:
            digest = hashlib.sha256(json.dumps([r, result], sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                                               allow_nan=False).encode()).hexdigest()
        except ValueError:   # NaN／Infinity：當壞證據，擋住首次凍結，但唔拖冧已凍結判決
            rejected_evidence += 1
            if arm == "sb_early":
                settle_errors += 1
            continue
        seen.add(key)
        days.setdefault(key[0], []).append(delta)
        evidence.setdefault(key[0], []).append(["/".join(map(str, key)), digest])
    for day in unverifiable_days:
        days.pop(day, None)
        evidence.pop(day, None)
    count = len(days)
    path = work_dir / f"au-benter-stage2-{arm}{'-v2' if arm == 'sb_early' else ''}-verdict.json"
    fv, specs = _frozen_core()
    reading = fv.read(path, specs.au(arm, minimum))   # 未判／有效／殘缺／版本唔同；舊格式缺摘要 = 殘缺，唔改檔、唔重判
    evaluation, frozen_verdict, broken, offline, late_issues, write_error = None, None, False, False, 0, ""
    late_evidence = 0
    if reading.valid:
        # 只核對當日入選嗰批；截點之後嘅壞資料另外報，唔會推翻已凍結判決。
        saved = reading.result["evidence"]
        offline = any(day in unverifiable_days for day in saved)
        broken = any(day not in unverifiable_days and any(row not in evidence.get(day, []) for row in kept)
                     for day, kept in saved.items())
        if offline or broken:
            frozen_verdict = reading.result["verdict"]   # 留低供追查，唔當判決
        else:
            evaluation, count = reading.result, len(reading.result["days"])
            late_issues, settle_errors = max(rejected_evidence, settle_errors), 0
            late_evidence = sum(row not in kept for day, kept in saved.items() for row in evidence.get(day, []))
    elif reading.state == fv.UNJUDGED and count >= minimum and not rejected_evidence and not unverifiable_days and not settle_errors:
        chosen = sorted(days)[:minimum]
        groups = [days[d] for d in chosen]
        rng = random.Random(20261216)
        samples = []
        for _ in range(2000):
            sample = [groups[rng.randrange(len(groups))] for _ in groups]
            samples.append(sum(map(sum, sample)) / sum(map(len, sample)))
        samples.sort()
        lower = samples[49]
        evaluation = {"verdict": "PASS" if lower > 0 else "FAIL", "lower_95": lower,
                      "mean": statistics.mean(x for group in groups for x in group),
                      "days": chosen, "bootstrap": 2000, "seed": 20261216,
                      "evidence": {d: sorted(evidence[d]) for d in chosen}}
        reading, evaluation, write_error = _freeze(fv, path, specs.au(arm, minimum), evaluation)
    error = (write_error if write_error else "settle_error" if settle_errors else "evidence_missing" if broken else "evidence_offline" if offline
             else "frozen_invalid" if reading.state not in (fv.UNJUDGED, fv.VALID) else "")
    ready = evaluation is not None or (reading.state == fv.UNJUDGED and count >= minimum
                                       and not (rejected_evidence or unverifiable_days or error))
    return {"count": count, "minimum": minimum, "ready": ready,
            "done": evaluation is not None, "verdict": evaluation.get("verdict") if evaluation else None,
            "numbers": f"平均 {evaluation['mean']:+.6f}，95% 下界 {evaluation['lower_95']:+.6f}" if evaluation else "",
            "rejected_evidence": rejected_evidence, "unverifiable": sorted(unverifiable_days), "error": error,
            "frozen_verdict": frozen_verdict, "frozen_note": reading.note(), "evidence_broken": broken,
            "late_issues": late_issues, "late_evidence": late_evidence}


def _benter_place_progress(work_dir: Path, minimum: int, arm: str) -> dict:
    """Validate and freeze the independent place-market forward verdict."""
    import hashlib
    import os
    import math
    import random
    import statistics
    from datetime import date, datetime, timedelta
    scripts = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import au_early_prices
    shared = REPO / ".agents/skills/shared_racing/scripts"
    if str(shared) not in sys.path:
        sys.path.insert(0, str(shared))
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from wongchoi_paths import AU_RACING, SnapshotArchiveOffline, prediction_snapshot_dir
    def rows(path):
        if not path.exists():
            return []
        with path.open(encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    predictions = rows(AU_RACING / "AU_Benter_Stage2.jsonl")
    results = rows(AU_RACING / "AU_Benter_Stage2_Results.jsonl")
    settled = {}
    for r in results:
        if r.get("arm") != arm:
            continue
        key = (r.get("day"), r.get("meeting"), str(r.get("race")), r.get("arm"))
        if key in settled:
            settled[key] = None
        else:
            settled[key] = r
    days = {}
    evidence = {}
    versions = set()
    seen = set()
    rejected_evidence = 0
    settle_errors = 0
    unverifiable_days = set()
    def verify(path, expected, size=None):
        path = Path(path)
        if len(path.parts) > 2 and path.parts[1] == "Volumes" and not os.path.ismount(Path(*path.parts[:3])):
            raise SnapshotArchiveOffline(str(path))
        if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
            raise ValueError("invalid prefix length")
        with path.open("rb") as f:
            data = f.read() if size is None else f.read(size)
        if (size is not None and len(data) != size) or hashlib.sha256(data).hexdigest() != expected.lower():
            raise ValueError("evidence hash mismatch")
    for r in predictions:
        key = (r.get("day"), r.get("meeting"), str(r.get("race")), r.get("arm"))
        result = settled.get(key)
        if (r.get("arm") != arm or not result or result.get("status") != "matched" or key in seen
                or (arm == "sb_place_early" and (r.get("code_version") != "place-code-v2" or key[0] < "2026-12-18"))):
            continue
        source = r.get("source") or {}
        try:
            if not isinstance(source, dict):
                raise ValueError("invalid source")
            hashes = r.get("snapshot_sha256")
            if not isinstance(hashes, dict) or not hashes or any(
                not isinstance(v, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", v)
                for v in hashes.values()
            ):
                raise ValueError("missing prediction hashes")
            snap = Path(r["snapshot"])
            if not snap.is_dir():
                meeting = next((p for p in (AU_RACING / key[1], AU_RACING / "Archive" / key[1]) if p.is_dir()), None)
                if meeting is not None:
                    snap = prediction_snapshot_dir(meeting) / snap.name
            for name, digest in hashes.items():
                if Path(name).name != name:
                    raise ValueError("invalid snapshot filename")
                verify(snap / name, digest)
            def timestamp(value):
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.utcoffset() is None:
                    raise ValueError("timezone missing")
                return parsed
            created = timestamp(r["snapshot_created_at"])
            day = date.fromisoformat(key[0])
            sha = source.get("snapshots_sha256" if arm == "bf_place_t10" else "odds_sha256")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
                raise ValueError("missing source hash")
            if arm == "bf_place_t10":
                verify(source["snapshots_path"], sha, source["snapshots_bytes"])
                verify(source["catalogue_path"], source["catalogue_sha256"], source["catalogue_bytes"])
                ts = source["ts"]
                if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
                    raise ValueError("invalid quote timestamp")
                quote = datetime.fromtimestamp(ts / 1000, au_early_prices.SYD)
                start = timestamp(source["start"])
                if start.astimezone(au_early_prices.SYD).date() != day or not start - timedelta(hours=6) < quote <= start - timedelta(minutes=10):
                    raise ValueError("quote outside cutoff")
            else:
                verify(source["odds_path"], sha)
                quote = timestamp(source["captured_at"]).astimezone(au_early_prices.SYD)
                if not au_early_prices.before_cutoff(quote, key[0]):
                    raise ValueError("quote outside cutoff")
                _verify_sb_v2(r, snap, key[0], key[2], arm)
            if quote.astimezone(au_early_prices.SYD).date() != day or created > quote:
                raise ValueError("invalid evidence chronology")
        except SnapshotArchiveOffline:
            unverifiable_days.add(key[0])
            continue
        except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
            rejected_evidence += 1
            if arm == "sb_place_early":
                settle_errors += 1
            continue
        f, pi, p, coef = (r.get(k) for k in ("f", "pi", "p", "coefficients"))
        try:
            import au_benter_stage2 as stage2
            k = r["k"]
            if type(k) is not int or k not in (2, 3) or type(result.get("k")) is not int or result["k"] != k:
                continue
            if arm == "bf_place_t10" and source.get("k") != k:
                continue
            if not all(isinstance(x, dict) and x for x in (f, pi, p, coef)) or set(f) != set(pi) or set(p) != set(pi):
                continue
            if any(not math.isfinite(float(v)) or not 0 < float(v) < 1 for obj in (f, pi) for v in obj.values()):
                continue
            if abs(sum(map(float, pi.values())) - k) > 1e-6:
                continue
            params = r["params"]
            if not isinstance(params, dict) or not params.get("fit_until") or date.fromisoformat(params["fit_until"]) >= day:
                continue
            fit_until = coef.get("fit_until")
            if not fit_until or date.fromisoformat(fit_until) >= day:
                continue
            version = coef.get("version")
            if not isinstance(version, str) or not version:
                continue
            if coef.get("version") == "warmup" and (float(coef["alpha"]) != 0 or float(coef["beta"]) != 1):
                continue
            expected = stage2.place_combine(f, pi, float(coef["alpha"]), float(coef["beta"]), k)
            if any(not math.isfinite(float(p[n])) or abs(expected[n] - float(p[n])) > 1e-9 for n in p):
                settle_errors += 1
                continue
            protocol = r.get("protocol")  # 冇預設：缺版本唔計（Astra r3）
            code_version = r.get("code_version")
            if not all(isinstance(v, str) and v for v in (protocol, code_version)):
                continue
            placed = result["placed"]
            if not isinstance(placed, list) or len(placed) < k or len(set(placed)) != len(placed) or not set(placed).issubset(p):
                continue
            delta = sum((math.log(expected[n]) - math.log(float(pi[n]))) if n in placed else
                        (math.log1p(-expected[n]) - math.log1p(-float(pi[n]))) for n in expected) / len(expected)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        seen.add(key)
        days.setdefault(key[0], []).append(delta)
        versions.add((code_version, protocol))
        evidence.setdefault(key[0], []).append(hashlib.sha256(json.dumps(
            [r, result], sort_keys=True, ensure_ascii=False, separators=(",", ":"),
            allow_nan=False).encode()).hexdigest())
    for day in unverifiable_days:
        days.pop(day, None)
        evidence.pop(day, None)
    count = len(days)
    path = work_dir / f"au-benter-place-{arm}{'-v2' if arm == 'sb_place_early' else ''}-verdict.json"
    evaluation = None
    error = "settle_error" if settle_errors else "mixed_versions" if len(versions) > 1 else ""
    PASS_MARGIN = 1e-9
    fv, specs = _frozen_core()
    reading = fv.read(path, specs.au(arm, minimum))   # 殘缺／版本唔同：唔當判決、唔重判、唔改檔
    late_issues = late_evidence = 0
    if reading.state != fv.UNJUDGED:
        evaluation = reading.result if reading.valid else None
        if not reading.valid:
            error = "frozen_invalid"
        else:
            # 同獨贏一樣：只核對原本入選嗰批仲喺度；凍結後遲到嘅資料另外報，唔推翻已凍結判決。
            saved = evaluation["evidence"]
            error = "evidence_missing" if any(h not in evidence.get(day, []) for day, hashes in saved.items()
                                              for h in hashes) else ""
            late_issues = max(rejected_evidence, settle_errors)
            late_evidence = sum(h not in hashes for day, hashes in saved.items() for h in evidence.get(day, []))
        if error:
            evaluation = None
    elif count >= minimum and not rejected_evidence and not unverifiable_days and not error:
        chosen = sorted(days)[:minimum]
        groups = [days[d] for d in chosen]
        rng = random.Random(20261216)
        samples = []
        for _ in range(2000):
            sample = [groups[rng.randrange(len(groups))] for _ in groups]
            samples.append(sum(map(sum, sample)) / sum(map(len, sample)))
        samples.sort()
        lower = samples[49]
        evaluation = {"verdict": "PASS" if lower > PASS_MARGIN else "FAIL", "lower_95": lower,
                      "mean": statistics.mean(x for group in groups for x in group),
                      "days": chosen, "bootstrap": 2000, "seed": 20261216,
                      "evidence": {d: sorted(evidence[d]) for d in chosen}}
        reading, evaluation, error = _freeze(fv, path, specs.au(arm, minimum), evaluation)
    return {"count": count, "minimum": minimum,
            "ready": evaluation is not None or (count >= minimum and not rejected_evidence and not unverifiable_days and not error),
            "done": evaluation is not None, "verdict": evaluation.get("verdict") if evaluation else None,
            "numbers": f"平均 {evaluation['mean']:+.6f}，95% 下界 {evaluation['lower_95']:+.6f}" if evaluation else "",
            "rejected_evidence": rejected_evidence, "unverifiable": sorted(unverifiable_days), "error": error,
            "frozen_note": reading.note(), "late_issues": late_issues, "late_evidence": late_evidence}


def _board_note(test, item):
    if item.get("frozen_verdict"):
        return "，".join(filter(None, [item["error"], f"凍結檔原判決 {item['frozen_verdict']}，證據而家不可核實，唔當判決"]))
    if item.get("frozen_note"):
        return "，".join(filter(None, [item["error"], item["frozen_note"]]))
    if item["error"]:
        return item["error"]
    if item.get("late_issues"):
        return f"判決後新資料異常 {item['late_issues']} 行，唔影響已凍結判決"
    if item.get("rejected_evidence"):
        return f"拒絕來源證據 {item['rejected_evidence']} 行"
    verdict = f"判決：{item['verdict']}" if item.get("verdict") else ""
    late = f"判決後入選日新增有效資料 {item['late_evidence']} 行，唔計入已凍結判決" if item.get("late_evidence") else ""
    parts = [item.get("numbers"), item.get("day_note"), item.get("rollback_note"), verdict, late,
             test.action if item["ready"] and not item.get("verdict") else ""]
    return "，".join(filter(None, parts))


def check(*, work_dir: Path, push: Callable[[str], bool], run: Callable = _default_run,
          tests: tuple[ForwardTest, ...] | None = None) -> dict:
    """更新進度；每個測試第一次 ready 就 push 一次（記喺 state，唔會重覆）。→ {key: progress}。
    預設 = 靜態 FORWARD_TESTS ＋ 自學登記 arm（runner 寫嘅同一份清單）。"""
    registry_problem = ""
    if tests is None:
        extra, registry_problem = registered_tests(work_dir)
        tests = FORWARD_TESTS + extra
    state_path = work_dir / STATE_FILE
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    notified = state.setdefault("notified", {})
    report = {}
    learned = {t.key for t in tests if t.key.startswith("learn_")}
    for test in tests:
        try:
            item = progress(test, work_dir=work_dir, run=run)
        except Exception as exc:  # noqa: BLE001 — 一個壞狀態檔只隔離嗰行（Sol r2）
            item = {"count": None, "minimum": test.minimum, "ready": False, "done": False,
                    "error": f"{test.status_file or test.kind}: {type(exc).__name__}"}
        previous = (state.get("last") or {}).get(test.key, {})
        if (item.get("exotic_sample") and item["exotic_sample"] == previous.get("exotic_sample")
                and "ROI 未封存" in item.get("numbers", "") and previous.get("numbers")):
            item["numbers"] = previous["numbers"]
        report[test.key] = item
        alerts = state.setdefault("evidence_alerts", {})
        receipt = notified.get(test.key)
        had_verdict = previous.get("done") or (isinstance(receipt, dict) and receipt.get("verdict"))
        if item.get("error") and (item["error"] in ("evidence_missing", "evidence_offline", "frozen_invalid")
                or item.get("evidence_broken") or had_verdict or test.key in alerts):
            reason = {"evidence_offline": "證據喺外置碟而家核對唔到", "frozen_invalid": item.get("frozen_note") or "凍結檔殘缺"}.get(item["error"], "證據缺失")
            sent_code = "evidence_missing" if alerts.get(test.key) is True else alerts.get(test.key)   # 舊 state 記 True
            if sent_code != item["error"] and push(f"⚠️ Forward {reason}：{test.label}（{test.experiment}），凍結判決暫停顯示，請核對證據。") is True:
                alerts[test.key] = item["error"]
        else:
            alerts.pop(test.key, None)
        if item.get("window_warnings"):
            sent = state.setdefault("trainer_window_notified", {})
            for window, warning in item["window_warnings"].items():
                if window not in sent and push(warning) is True:
                    sent[window] = True
        new_judgment = item.get("rollback_note") and not (isinstance(receipt, dict) and receipt.get("rollback_decision"))
        new_verdict = (isinstance(receipt, dict) and ("verdict" in receipt or item.get("exotic_sample"))
                       and receipt.get("verdict") != item.get("verdict"))
        if item["ready"] and not item["error"] and (test.key not in notified or new_judgment or new_verdict):
            # 靜態測試文案不變；只有自學登記 arm 分「夠數／已判／到期未定」
            head = ("🧪 Forward 測試夠數" if test.key not in learned
                    else "🧪 自學 forward 到期未夠數，封「未定」（唔係夠數）" if item.get("verdict") == "UNDETERMINED"
                    else "🧪 自學 forward 已判" if item["done"] else "🧪 自學 forward 夠數")
            verdict = item.get("verdict")
            quiet = item["done"] and quiet_verdict(verdict, item.get("rollback_note", ""))
            detail = "；".join(filter(None, (item.get("numbers"), item.get("day_note"), item.get("rollback_note"))))
            if verdict:
                action = ("請決定是否停止呢個測試" if verdict == "STOP" else
                          "請決定是否採納上述判決")
            else:
                action = test.action
            message = short_message(f"{head}：{test.label}（{test.experiment}）\n"
                                    f"{item['count']}/{item['minimum']} {test.unit}\n"
                                    f"判決：{verdict or '待人手核對'}\n{detail}\n{action}")
            if quiet or push(message) is True:
                notified[test.key] = {"count": item["count"], "minimum": item["minimum"], "verdict": verdict}
                if item.get("rollback_note"):
                    notified[test.key]["rollback_decision"] = True
    state["last"] = report
    try:   # 共用總板（系統升級第 5 項）；壞咗都唔阻判決同推送
        fb = _forward_board()
        fb.publish("au", [fb.row(t.key, t.label, t.experiment, count=report[t.key]["count"],
                                 minimum=report[t.key]["minimum"], unit=t.unit,
                                 status=("error" if report[t.key]["error"]
                                         else "stop" if report[t.key].get("verdict") == "STOP" else "decided" if report[t.key]["done"]
                                         else "ready" if report[t.key]["ready"] else "collecting"),
                                 note=_board_note(t, report[t.key]), verdict=report[t.key].get("verdict") if not report[t.key]["error"] else None)
                          for t in tests]
                         + ([fb.row("learning_registry", "自學登記 arm 來源", "SL-PR3c-2", count=None, minimum=None,
                                    unit="場", status="error", note=registry_problem)] if registry_problem else []),
                   **({} if Path(work_dir).resolve() == (Path(__file__).resolve().parent / "work").resolve()
                      else {"root": Path(work_dir) / "forward_tests"}))
    except Exception as exc:  # noqa: BLE001
        print(f"forward 總板寫唔到：{type(exc).__name__}: {exc}", file=sys.stderr)
    work_dir.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def summary_line(report: dict) -> str:
    parts = []
    for test in FORWARD_TESTS:
        item = report.get(test.key) or {}
        if item.get("error"):
            parts.append(f"{test.experiment.split(' / ')[0]} ⚠️{item['error']}")
        else:
            parts.append(f"{test.experiment.split(' / ')[0]} {item.get('count')}/{item.get('minimum')}"
                         + (f"（{item['day_note']}）" if item.get("day_note") else "")
                         + (" ✅" if item.get("ready") else "")
                         + (f"（拒絕來源證據 {item['rejected_evidence']} 行）" if item.get("rejected_evidence") else ""))
    return "；".join(parts)


def _frozen_core():
    """共用凍結判決核心同已登記 spec（shared_wong_choi）。"""
    shared = str(Path(__file__).resolve().parents[2] / "shared_wong_choi")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import frozen_specs
    import frozen_verdict
    return frozen_verdict, frozen_specs


def _forward_board():
    """共用 forward 總板（shared_wong_choi/forward_board.py）；用檔案路徑載入，唔拉成個 package。"""
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "shared_wong_choi" / "forward_board.py"
    spec = importlib.util.spec_from_file_location("wc_forward_board", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
