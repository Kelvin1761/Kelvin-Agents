"""HKJC forward-test tracker: one table of every pending forward test.

Before this existed, each forward test lived in its own experiment record and
only two of them were ever reported.  The prospective shadow ledger had two
profiles past their minimum (`pre_race_draw_context_v1_generic` 53/20,
`race_shape_v2_legacy_hv` 27/20) and three that had never been active — and
nobody was told (found 2026-10-27).

What it does (never changes a model setting):

* ``section()``   weekly review: progress of every test, one line each.
* ``remind()``    after each post-race run: one Telegram message the first
                  time a test reaches its minimum (remembered in state).
* auto-judge      tests whose rule is fully pre-registered and needs no human
                  reading (``harness_ab``) are judged once when ready, the
                  verdict is frozen in state and reported; applying it is
                  still Kelvin's call.

Tests already judged by their own weekly section (first-section speed,
official injury) are listed with their frozen verdict only.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import math
import os
import shutil
import subprocess
import tempfile
import time
import hashlib
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

STATE_KEY = "forward_tracker"


@dataclass(frozen=True)
class ForwardTest:
    key: str
    label: str
    experiment: str
    kind: str                     # shadow_profile | harness_ab | awt_races | trackwork_meetings | rail_ledger | live_nights | speedpro_races | purton_rival | state_judge
    minimum: int
    since: str = ""
    profile: str = ""
    arm: str = ""
    state_key: str = ""
    action: str = "夠數之後要人手做 Stage 4 review"
    decided: str = ""             # 人手判完寫低結論；之後只顯示，唔再提醒
    extra: dict = field(default_factory=dict)
    cohort: tuple[str, ...] = ()
    direction: str = ""
    history: str = ""


FORWARD_TESTS: tuple[ForwardTest, ...] = (
    ForwardTest("crosspool_qin", "連贏跨池資訊紙上測試", "EXP-20270101-06", "crosspool", 150, since="2027-01-02", extra={"activation_date_required": True}, action="150／1,200 場分別凍結四個單尾 t 下界；紙上 ROI 只報"),
    ForwardTest("model_blend_live", "混合試上線撤回監察", "EXP-20261222-38", "model_blend", 300, since="2026-12-23", action="2026-12-29 起：300 場 CI 全負即發安全警報；700 場 CI 全負兼歷史重跑確認先建議撤回，下界 > 0 留低"),
    ForwardTest("surface_move_reopen_v2", "跑馬地↔沙田草地轉場重開撤回監察", "EXP-20261222-31", "harness_ab", 300,
                since="2026-12-25", arm="docs/experiments/patches/hkjc_arm_surface_move_revert.py", direction="OFF − ON",
                history="四季 dev：Δlog-loss −0.00057 [−0.00109,−0.00006]，單尾 p 0.0139 過唔到 Holm 0.0125，首季無修正；Kelvin 12-23 知情批准破例試上線（D2）；量純引擎分，正式混合分影響約 15%",
                action="退回版三項點估計非負，Good 或 NDCG CI 下界大於零先建議退回；否則維持現狀", extra={"pass_verdict": "建議退回（等你決定）"}),
    ForwardTest("draw_style_reopen_v2", "檔位×跑法重開撤回監察", "EXP-20261222-32", "harness_ab", 300,
                since="2026-12-23", arm="docs/experiments/patches/hkjc_arm_draw_style_revert.py", direction="OFF − ON",
                history="四季 dev PASS：Δlog-loss −0.00076 [−0.00127,−0.00026]；首季無修正",
                action="退回版三項點估計非負，Good 或 NDCG CI 下界大於零先建議退回；否則維持現狀", extra={"pass_verdict": "建議退回（等你決定）"}),
    # Kelvin 2026-12-23「上」：dev 四季 PASS（未確認），試上線；由下一個賽日開始。
    ForwardTest("trial_score_post_live", "試閘名次＋時間撤回監察", "EXP-20261223-10", "sealed_delta", 200,
                since="2026-12-24", direction="OFF − ON",
                history="dev Δlog-loss −0.00181、未見過兩季 −0.00308 PASS；第五班頭二入位 −8 要分開睇",
                action="退回版三項點估計非負，Good 或 NDCG CI 下界大於零先建議退回；否則維持現狀", extra={"pass_verdict": "建議退回（等你決定）", "delta_key": "trial_score_delta", "info_key": "trial_score"}),
    ForwardTest("benter_place", "Benter HKJC 入位 shadow", "EXP-20261217-01", "benter_place", 60, since="2026-12-26", action="v2（收 1.0 賠率）由 12-26 起計；賽日 bootstrap 2,000 次，95% 下界 > 1e-9；上線由 Kelvin 決定"),
    ForwardTest("benter_stage2_v2", "Benter 第二階段 HKJC WIN v2 shadow", "EXP-20261216-17", "benter_stage2", 60, since="2026-12-20", action="賽日 bootstrap 2,000 次，95% 下界 > 0；上線由 Kelvin 決定"),
    ForwardTest("scratched_starts_fix", "出賽數退出修正撤回監察", "EXP-20261216-18", "scratched_starts", 30,
                since="2026-12-17", action="勝出馬 Δlog-loss 95% 下界大於零建議撤回；由 Kelvin 決定"),
    ForwardTest("fix1213_s", "12-13 同程修正撤回監察", "EXP-20261216-11", "fix1213", 40,
                since="2026-12-17", extra={"fix": "samedist"}, action="CI 上界 < 0 撤回同拆標籤；否則保留，交 Kelvin 決定"),
    ForwardTest("fix1213_f", "12-13 外隊港績修正撤回監察", "EXP-20261216-11", "fix1213", 60,
                since="2026-12-17", extra={"fix": "foreign"}, action="60 匹或 2027-07-31 先到判；CI 上界 < 0 撤回同拆標籤"),
    ForwardTest("l200c_shadow", "上仗末段 200 米 C 臂（shadow）", "EXP-20261216-10", "l200c", 1000,
                since="2026-12-16",
                decided="2026-12-23 Kelvin 停 forward：歷史 dev 已 REJECT（EXP-20261214-02）（EXP-20261223-06）", action="配對 Δlog-loss 同場內 AUC；結果由 Kelvin 決定"),
    # 2026-12-12（Kelvin）：改為「海外往績逐維度入分、唔當初出馬」；12-11 嘅舊版（一個評估分填中性格）唔再混埋計。
    ForwardTest("foreign_scored", "外隊馬海外往績逐維度入分 vs 中性做法", "foreign_scored", "foreign_starts", 40,
                since="2026-12-13", action="夠 40 匹次後人手評估（逐維度 vs 中性名次對實際名次）；唔自動改模型",
                decided="2026-12-27 Kelvin 批准退返中性（D20，EXP-20261227-06）：52 匹，照正式流程重計名次平均差多 0.81 位 [+0.13, +1.75]；正式分停用，紙上續記"),
    ForwardTest("foreign_hk_standard", "外隊馬香港標準計法（紙上）vs 舊換算 vs 全中性", "EXP-20261214-04", "foreign_hk_standard", 60,
                since="2026-12-15", action="新減舊 Spearman 跌逾 0.05 或 Gold／Good 跌，兼且該項賽日聚類 95% CI 上界 < 0 先建議撤回（等 Kelvin 決定）；否則保留紙上記錄（12-27 D20 起正式分用中性；判決字眼「保留試上線」即係保留紙上）"),
    # 同程全場 300 場；分級賽約 6%、泥地約 10%，各用 1000 場累積足夠目標場次。
    ForwardTest("samedist_figure_shadow", "同程表現數字（shadow）", "EXP-20261124-05", "harness_ab", 300,
                since="2026-11-26", arm="docs/experiments/patches/hkjc_arm_samedist_figure_shadow.py",
                decided="2026-12-29 Kelvin 停 forward（D24）：四季回放 Δlog-loss −0.00006 跨零，分唔到改善",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議上線（等你決定）"}),
    ForwardTest("group_rating_shadow", "分級賽評分負磅（shadow）", "EXP-20261124-10", "harness_ab", 1000,
                since="2026-11-26",
                decided="2026-12-23 Kelvin 停 forward：四季回放未見改善（EXP-20261223-06）", arm="docs/experiments/patches/hkjc_arm_group_rating_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議上線（等你決定）"}),
    ForwardTest("awt_figure_shadow", "泥地表現數字（shadow）", "EXP-20261123-18", "harness_ab", 1000,
                since="2026-11-26",
                decided="2026-12-23 Kelvin 停 forward：四季回放未過 log-loss 同 Holm（EXP-20261223-06）", arm="docs/experiments/patches/hkjc_arm_awt_figure_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議上線（等你決定）"}),
    ForwardTest("gear_removed", "配備「除去」−3 剷走", "EXP-20261010-05", "harness_ab", 60,
                since="2026-10-11", arm="docs/experiments/patches/hkjc_arm_no_gear_removed.py",
                action="自動判：Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議剷走 −3；否則維持",
                decided="2026-10-29 forward 59 場過關（Gold／Good Δ 0、NDCG@5 +0.0004），Kelvin 批准，ffdc47d0 已剷走"),
    # EXP-20261029-30 B：回放 345 場 Gold +1.16pp [+0.29, +2.30] 但 Good −0.58pp，按 v3 REJECT。
    # Kelvin 交我決定；呢個係 harness_ab 嘅加入類（唔係剷走類），所以過咗係「建議上線」。
    ForwardTest("weight_rating_gap", "負磅分改用官方評分差距", "EXP-20261029-30", "harness_ab", 60,
                since="2026-10-30", arm="docs/experiments/patches/hkjc_arm_weight_rating_gap.py",
                action="自動判：forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議上線；否則維持現行（宣佈負磅）",
                extra={"pass_verdict": "建議上線（等你決定）"},
                decided="2026-11-11 forward 30/60 打和（Gold 2→2、Good 4→4、NDCG −0.0083）；380 場重跑 Gold +1.05 "
                        "[+0.26,+2.12]、Good −0.53 跨零；Kelvin 決定上線（EXP-20261111-10）"),
    # EXP-20261111-10 上線後（35050d70）：Kelvin 要「上線後 60 場同上線前比較 Gold 同 Good」。
    # 同一批場次用 arm 退返舊版（宣佈負磅）重評，Δ = 舊版 − live。全部 ≥ 0 = 舊版唔輸 → 問 Kelvin 退唔退。
    ForwardTest("rating_gap_post_live", "評分差距上線後 vs 舊版負磅", "EXP-20261111-10", "harness_ab", 60,
                since="2026-11-12", arm="docs/experiments/patches/hkjc_arm_revert_rating_gap.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="380 場 fixed_rule REJECT：Gold +1.05pp、Good −0.53pp",
                extra={"pass_verdict": "舊版唔輸（等你決定退唔退）"}),
    # EXP-20261105-03 B1 回放（≤ 2026-10-10，286 場）Gold +1.40 [+0.34,+2.78]、Good −0.35 → REJECT；
    # 協議已將 2026-10-11 起留做 forward holdout。Kelvin 2026-11-11 要求登記（EXP-20261111-11），arm 原封唔改。
    ForwardTest("l400_standardised", "L400 按上仗場地路程標準化", "EXP-20261111-11", "harness_ab", 60,
                since="2026-10-11", arm="docs/experiments/patches/hkjc_arm_l400_standardised.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="286 場 fixed_rule REJECT：Gold +1.40pp、Good −0.35pp",
                extra={"pass_verdict": "建議上線（等你決定）"}),
    # EXP-20261112-13（Kelvin 2026-11-12 決定上線，§7）：段速分 L400 按今仗負磅換算（按上仗路程 0.007／0.016／0.021 秒／磅）。
    # 回放 389 場 Gold 0、Good +0.51pp、冇分層為負，未證實改善。同一批 live 場次用 arm 退返舊版，Δ = 舊版 − live。
    ForwardTest("l400_weight_post_live", "L400 負磅換算上線後 vs 舊版", "EXP-20261112-13", "harness_ab", 60,
                since="2026-11-13", arm="docs/experiments/patches/hkjc_arm_revert_l400_weight.py",
                action="自動判：同一批 live 場次，舊版 − live 嘅 Gold／Good／NDCG@5 全部 ≥ 0 → 問你退唔退；否則保留負磅換算",
                decided="2026-12-18 Kelvin 打和結案＝維持現狀（保留負磅換算）：被表現數字（EXP-20261123-10）中和，排名影響近零；負磅另開盤點",
                extra={"pass_verdict": "舊版唔輸（等你決定退唔退）"}),
    # EXP-20261114-03（Kelvin 2026-11-14 決定 1A 上線）：外層權重改 S 版（6,047 場歷史回放 dev fit、段速固定）。
    # 回放 holdout 1,710 場 Gold +1.93、Good +2.16（四指標 CI 全正）；live 389 場 fixed_rule REJECT（嗰批係舊權重調參場次）。
    # 同一批 live 新場次用 arm 退返舊權重，Δ = 舊版 − live。
    ForwardTest("s_weights_post_live", "外層權重 S 版上線後 vs 舊權重", "EXP-20261114-03", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_revert_s_weights.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="S 版回放 dev／holdout PASS；live 389 場 fixed_rule REJECT",
                extra={"pass_verdict": "舊權重唔輸（等你決定退唔退）"}),
    # EXP-20261114-04（Kelvin 2026-11-14 決定上線）：段速 FT 組件（前段＋全程對 as-of 標準、扣當日快慢，b = 0.5）。
    # 回放 holdout 1,710 場 Gold +0.18、Good +0.18、capture@5 +0.23、頭二 +0.23（方向全正、CI 跨零）。
    # 同一批 live 新場次用 arm 關掉組件，Δ = 舊版 − live。
    ForwardTest("sectional_ft_post_live", "段速 FT 組件上線後 vs 冇組件", "EXP-20261114-04", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_revert_sectional_ft.py",
                action="自動判：同一批 live 場次，舊版 − live 嘅 Gold／Good／NDCG@5 全部 ≥ 0 → 問你退唔退；否則保留組件",
                decided="2026-12-18 Kelvin 打和結案＝維持現狀（保留組件）：被表現數字（EXP-20261123-10）中和，排名影響近零",
                extra={"pass_verdict": "冇組件唔輸（等你決定退唔退）"}),
    # EXP-20261114-06（Kelvin 2026-11-14 決定 3：顯示層＋forward）：初出馬「練馬師初出上名率」只顯示（標籤），
    # shadow arm = 初出馬 raw + 0.75 × z（as-of）。回放 holdout Gold +0.12、Good −0.06（~1 場）、頭二 +0.23 [+0.06,+0.47]。
    ForwardTest("debut_trainer_shadow", "初出馬練馬師初出紀錄入分（shadow）", "EXP-20261114-06", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_debut_trainer_shadow.py",
                action="自動判：forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議入分（等你決定）；否則維持只顯示",
                extra={"pass_verdict": "建議入分（等你決定）"},
                decided="2026-11-23 被 EXP-20261123-13 取代：回放 v5.2 dev／holdout／六季初出馬場全 PASS，Kelvin 批准入分（β 1.88）；"
                        "新 forward = debut_trainer_post_live（退回監察）"),
    # EXP-20261124-08（Kelvin 2026-11-24「去返首本路程唔應該扣，打和或者更好就拎走」）：大幅增程返首本豁免；回放打和 → 退回式 forward。
    # 豁免馬佔大約 1.6% 匹次 → 400 場（≈ 有豁免馬嘅場 ~80 場）。
    ForwardTest("distance_home_post_live", "大幅增程返首本唔扣上線後 vs 照扣", "EXP-20261124-08", "harness_ab", 400,
                since="2026-11-26", arm="docs/experiments/patches/hkjc_arm_distance_home_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="E5 回放 dev／holdout 未見顯著變差；holdout Gold 0、Good +0.06pp",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261123-18（Kelvin 2026-11-24「實驗性上線」）：直路表現數字入分；回放 206 場方向正但 CI 跨零 → 退回式 forward。
    # tracker 數嘅係全部賽事；直路只佔 ~4%（六季 206／5,219）→ 1,000 場 ≈ 40 場直路賽（Sol 覆核 2026-11-24：40 場會太早判）。
    ForwardTest("straight_figure_post_live", "直路表現數字實驗性上線後 vs 冇", "EXP-20261123-18", "harness_ab", 1000,
                since="2026-11-26", arm="docs/experiments/patches/hkjc_arm_straight_figure_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="SF 六季直路 206 場 v5.2 REJECT：Gold +1.94pp、Good +2.91pp",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261123-13（Kelvin 2026-11-23「可以上線」）：初出馬練馬師初出上名率入分 → 退回式 forward 監察。
    ForwardTest("debut_trainer_post_live", "初出馬練馬師初出紀錄入分上線後 vs 冇", "EXP-20261123-13", "harness_ab", 60,
                since="2026-11-26", arm="docs/experiments/patches/hkjc_arm_debut_trainer_revert.py",
                action="自動判：退回版 forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議退回（等你決定）；否則保留",
                decided="70 場判過一次（Gold／Good 0、NDCG 退回 +0.0038），Kelvin 2026-12-22 睇過後延長到 200；原有凍結結果保留",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # 用新 key：舊 key 已凍結，直接改 minimum 會被 judged 擋住，永遠唔會再判。
    ForwardTest("debut_trainer_post_live_200", "初出馬練馬師初出紀錄退回監察（延長）", "EXP-20261123-13", "harness_ab", 200,
                since="2026-11-26", arm="docs/experiments/patches/hkjc_arm_debut_trainer_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="DT 回放 dev／holdout PASS；六季初出馬場 1,408 場 PASS",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # 試閘時間數字（EXP-20261124-17；Kelvin 2026-11-24「唔上，forward monitor 住」）。只喺有初出馬嘅場有分別（約三成場），所以 600 場。
    ForwardTest("trial_time_shadow", "初出馬試閘時間數字（shadow）", "EXP-20261124-17", "harness_ab", 600,
                since="2026-11-26",
                decided="2026-12-23 Kelvin 停 forward：四季回放過單項尺，但唔過四候選 Holm（EXP-20261223-06）；其後由 EXP-20261223-10 試閘名次＋時間入分取代", arm="docs/experiments/patches/hkjc_arm_trial_time_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議上線（等你決定）"}),
    # EXP-20261114-08（Kelvin 2026-11-15）：「換上頂級騎師」做 forward 收集數據，唔入分。
    # 回放：模型之上 dev／holdout 都真，但固定加分 holdout Gold −0.88。shadow arm = jockey_up 嘅非初出馬 raw + 1.0。
    ForwardTest("jockey_up_shadow", "換上頂級騎師入分（shadow）", "EXP-20261114-08", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_jockey_up_shadow.py",
                action="自動判：forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議入分（等你決定）；否則維持唔入分",
                decided="2026-12-17 Kelvin 唔入分：Gold／Good 打和、NDCG +0.0097 證據不足",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261115-04（Kelvin 2026-11-15「開 forward shadow」）：維度 × 情境（短途／長途／泥地／跑馬地）互動，唔入分。
    # 回放：dev PASS；holdout Δlog-loss −0.00069 同 dev 一致，但家族 5 個設定 Holm 99% 唔過。β 凍結喺 arm 入面。
    ForwardTest("interaction_shadow", "維度 × 情境互動入分（shadow）", "EXP-20261115-04", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_interaction_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="維度×情境 dev PASS；holdout Holm REJECT",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261115-07（Kelvin 2026-11-15 批准上線）：上仗賠率組件。退回 arm = 關掉組件；退回版贏晒 → 建議退回。
    ForwardTest("market_history_post_live", "上仗賠率上線後 vs 冇組件", "EXP-20261115-07", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_market_history_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="上仗賠率 holdout PASS：Gold +0.47pp、Good +1.11pp",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261115-15（Kelvin 2026-11-15「forward shadow 同顯示標籤兩樣都做」）：老馬贏後 −4.62、降班＋評分跌返贏馬分 +2.56。
    # 回放殘差兩段都持續（−11.2／−9.7pp、+5.2／+5.2pp）但罕見，排名 A/B 冇功效。罕見 → 用 150 場。
    ForwardTest("form_patterns_shadow", "老馬贏後／降班評分回落入分（shadow）", "EXP-20261115-15", "harness_ab", 150,
                since="2026-11-15",
                decided="2026-12-23 Kelvin 停 forward：歷史回放已 REJECT（EXP-20261115-15）（EXP-20261223-06）", arm="docs/experiments/patches/hkjc_arm_form_patterns_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="老馬贏後及評分跌返相關候選回放 REJECT",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261116-07 HR（Kelvin「負磅 dig deep」）：一二班評分項＋分級賽負磅／評分項，回放 dev CI 跨零，唔入分。
    # 只郁一二班同分級賽（約一成場次）→ 用 150 場。
    ForwardTest("weight_rating_shadow", "一二班評分／分級賽負磅入分（shadow）", "EXP-20261116-07", "harness_ab", 150,
                since="2026-11-17",
                decided="2026-12-23 Kelvin 停 forward：歷史 dev 已 REJECT（EXP-20261116-07）（EXP-20261223-06）", arm="docs/experiments/patches/hkjc_arm_weight_rating_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="HR 回放 dev REJECT：Gold +0.04pp、Good +0.16pp",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261116-13 G2a（Kelvin 2026-11-16「開分級賽 G2a forward shadow」）：分級賽專用模型，回放 dev PASS、
    # holdout CI 上界 +0.00001 擦邊 REJECT。只郁分級賽（一季約 40 場）→ 淨數分級賽，30 場判。
    ForwardTest("group_model_shadow", "分級賽專用模型 G2a（shadow）", "EXP-20261116-13", "harness_ab", 30,
                since="2026-11-17",
                decided="2026-12-23 Kelvin 停 forward：歷史 holdout 未過，30 場分級賽推翻唔到（EXP-20261223-06 第二批）", arm="docs/experiments/patches/hkjc_arm_group_model_shadow.py",
                action="夠數後由 Claude 人手評估分級賽",
                history="G2a dev PASS；holdout CI 跨零 REJECT",
                extra={"pass_verdict": "建議入分（等你決定）", "count_filter": "group"}),
    # Kelvin 2026-11-15「forward test 能量／段速細節」：回放 energy_trend 全部 N/A，能量（段速分 ±1.5–4）從來冇驗證。
    # 退回式：候選 = 拎走能量趨勢；候選贏晒 → 建議拎走。
    ForwardTest("energy_off", "段速分拎走能量趨勢（驗證能量）", "EXP-20261115-16", "harness_ab", 60,
                since="2026-11-15", arm="docs/experiments/patches/hkjc_arm_energy_off.py",
                action="自動判：拎走能量嘅版本 forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議拎走能量（等你決定）；否則保留",
                decided="2026-12-22 Kelvin 批准拎走（99 場三項全打和，回放驗證唔到）；能量改為只顯示",
                extra={"pass_verdict": "建議拎走能量（等你決定）"}),
    # EXP-20261116-01（Kelvin 2026-11-16「檔位 × 跑法」＋「證實改善就上線」）：檔位 × 跑法＋逐檔曲線上線（取代 11-15 開嘅
    # draw_curve_shadow —— 曲線已經包含喺組件入面）。退回 arm = 關掉組件；退回版贏晒 → 建議退回。
    ForwardTest("draw_style_post_live", "檔位×跑法上線後 vs 冇組件", "EXP-20261116-01", "harness_ab", 60,
                since="2026-11-16", arm="docs/experiments/patches/hkjc_arm_draw_style_revert.py",
                action="自動判：退回版 forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議退回（等你決定）；否則保留",
                decided="2026-12-17 Kelvin 照建議退回（60 場：Gold 0、Good 0、NDCG +0.0061）；ENABLED=False",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261116-06（Kelvin 2026-11-16 揀 B：全語料過閘就直接入分）：上仗事件報告（走外疊冇遮擋 +、醫療 −）。
    # EXP-20261117-03：大幅增程（≥400 米）入分；回放 dev／holdout Holm 2 PASS。退回式 forward 監察。
    ForwardTest("distance_move_post_live", "大幅增程上線後 vs 冇組件", "EXP-20261117-03", "harness_ab", 60,
                since="2026-11-18", arm="docs/experiments/patches/hkjc_arm_distance_move_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="D1 大幅增程 dev／holdout Holm PASS",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261117-04（Kelvin 2026-11-17）：「賽前已報 7 日內另一場」= 熱身？事後近似 −2.5～−2.8pp；乾淨版本要報名表快照 forward。
    ForwardTest("warmup_entry_shadow", "賽前已報 7 日內另一場（熱身）扣分（shadow）", "EXP-20261117-04", "harness_ab", 150,
                since="2026-11-18", arm="docs/experiments/patches/hkjc_arm_warmup_entry_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261117-02／04：上仗入位＋評分跌返贏馬分（唔降班）dev +4.3、holdout +1.8pp（未確認）。
    ForwardTest("rating_back_placed_shadow", "上仗入位＋評分跌返贏馬分入分（shadow）", "EXP-20261117-04", "harness_ab", 150,
                since="2026-11-18", arm="docs/experiments/patches/hkjc_arm_rating_back_placed_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261117-05 J1（Kelvin「refit，factor in all components that has signals」）：13 個特徵線性一齊加；
    # 回放 dev／holdout log-loss 都顯著改善，但 holdout Good 下界 −1.28 穿護欄 → REJECT，forward 判。
    ForwardTest("joint_signals_shadow", "13 個未入分訊號一齊 refit（shadow）", "EXP-20261117-05", "harness_ab", 150,
                since="2026-11-18",
                decided="2026-12-23 Kelvin 停 forward：歷史 holdout REJECT；後續 J1 方案 12-12 已決定唔開（EXP-20261223-06 第二批）", arm="docs/experiments/patches/hkjc_arm_joint_signals_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="J1 dev PASS；holdout Good 下界 −1.28pp，REJECT",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # Kelvin 12-12 決定唔開；唔會有啟用賽日（EXP-20261212-05）。
    ForwardTest("joint_lock2_post_live", "J1 lock2 試行後 vs 關閉", "EXP-20261212-04", "harness_ab", 156,
                arm="docs/experiments/patches/hkjc_arm_joint_lock2_revert.py",
                direction="OFF − ON",
                action="ON−OFF capture@5 CI 下界 ≤ 0 或 Gold Δ < 0 → 建議撤回（等 Kelvin）",
                decided="2026-12-12 Kelvin 決定唔開 J1 lock2：EXP-20261212-05 dev 回放 INCONCLUSIVE；試行及撤回監察不啟動",
                extra={"base_arm": "docs/experiments/patches/hkjc_arm_joint_lock2_on.py",
                       "activation_date_required": True, "decision_rule": "joint_lock2_rollback"}),
    # EXP-20261117-06 K2：轉場（谷草／田草／泥地）入分；回放 dev／holdout Holm 3 PASS。退回式 forward 監察。
    ForwardTest("surface_move_post_live", "轉場組件上線後 vs 冇組件", "EXP-20261117-06", "harness_ab", 60,
                since="2026-11-18", arm="docs/experiments/patches/hkjc_arm_surface_move_revert.py",
                action="自動判：退回版 forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議退回（等你決定）；否則保留",
                decided="2026-12-17 Kelvin 照建議退回（60 場：Gold +1.67pp、Good 0、NDCG +0.0077）；ENABLED=False",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261119-01（Kelvin「兩個都上線」）：同程上名要同場地（V2）＋馬齡（A2）入分；回放 dev／holdout Holm 2 PASS。退回式 forward 監察。
    ForwardTest("venue_age_post_live", "同程場地＋馬齡上線後 vs 冇組件", "EXP-20261119-01", "harness_ab", 60,
                since="2026-11-20", arm="docs/experiments/patches/hkjc_arm_venue_age_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="V2＋A2 合併回放 PASS；holdout Δlog-loss −0.00063",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261119-06（Kelvin「實驗性上線 X1」）：連續兩仗有藉口；dev／holdout 名義 PASS、Holm holdout 差少少 → 退回式 forward。
    ForwardTest("excuse_streak_post_live", "連續兩仗有藉口上線後 vs 冇組件", "EXP-20261119-06", "harness_ab", 60,
                since="2026-11-22", arm="docs/experiments/patches/hkjc_arm_excuse_streak_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="X1 名義 PASS，但 holdout Holm 唔過，NEEDS MORE TESTING",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261119-05（Kelvin「實驗性上線收窄，呢類情況寧願保守啲」）：薄證據長休馬收窄；回放 dev REJECT（冇功效）→ 退回式 forward。
    # 呢類馬每季只有 ~20 匹次，60 場 forward 大部分場次兩邊一樣 —— 判唔到唔代表冇效，判決要人手睇郁過嘅場次。
    ForwardTest("thin_shrink_post_live", "薄證據收窄上線後 vs 冇收窄", "EXP-20261119-05", "harness_ab", 60,
                since="2026-11-22", arm="docs/experiments/patches/hkjc_arm_thin_shrink_revert.py",
                action="自動判：退回版 forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議退回（等你決定）；否則保留",
                decided="2026-12-22 Kelvin 批准退回（90 場近零差別，原回放 REJECT）；ENABLED=False",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261123-10（Kelvin 2026-11-23「寫 live 版，上咗線先」）：表現數字取代段速；回放 dev／holdout v5.2 PASS → 退回式 forward 監察。
    ForwardTest("performance_figure_post_live", "表現數字取代段速上線後 vs 段速分", "EXP-20261123-10", "harness_ab", 60,
                since="2026-11-26", arm="docs/experiments/patches/hkjc_arm_performance_figure_revert.py",
                action="自動判：退回版 forward Gold、Good、NDCG@5 Δ 全部 ≥ 0 → 建議退回（等你決定）；否則保留",
                decided="2026-12-22 Kelvin 決定保留表現數字（70 場；回放 dev／holdout 都 PASS）",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261117-07：J1 精簡版（9 個特徵，逐個拎走揀；揀用咗 dev → 只由 forward 判）。
    ForwardTest("joint_signals_lean_shadow", "未入分訊號 refit 精簡版（9 個，shadow）", "EXP-20261117-07", "harness_ab", 150,
                since="2026-11-18",
                decided="2026-12-23 Kelvin 停 forward：J1 精簡版，150 場分唔到；底層排名 12-22 已改（EXP-20261223-06 第二批）", arm="docs/experiments/patches/hkjc_arm_joint_signals_lean_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="九特徵版用 dev 揀特徵，冇回放判決，只由 forward 判",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    # EXP-20261117-07 R1（Kelvin 2026-11-17「可以開 forward 觀察」）：9 個維度權重修正（穩定性、檔位走位減；評分與經驗變負）。
    ForwardTest("weight_refit_shadow", "現行權重 refit（shadow）", "EXP-20261117-07", "harness_ab", 150,
                since="2026-11-18", arm="docs/experiments/patches/hkjc_arm_weight_refit_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="權重 refit dev REJECT；AUC +0.0031、Gold +0.40pp、Good +0.76pp",
                extra={"pass_verdict": "建議改權重（等你決定）"}),
    ForwardTest("incident_history_post_live", "上仗事件報告上線後 vs 冇組件", "EXP-20261116-06", "harness_ab", 60,
                since="2026-11-17", arm="docs/experiments/patches/hkjc_arm_incident_history_revert.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                history="I1 dev／holdout Holm PASS；holdout Gold +0.18pp、Good +0.64pp",
                extra={"pass_verdict": "建議退回（等你決定）"}),
    # EXP-20261112-13：「對馬會標準」新數值（逐段對標準、扣步速、換算今仗負磅）只顯示唔入分；
    # 夠數用 arm 將佢代替「輸頭馬差距」入分，Δ = 新數值 − live。回放（EXP-09 P2）Gold −0.77／Good −0.51，
    # 同一批 389 場已經跑咗 30 幾個 arm，所以要新場次判；細樣本 Gold 好嘈，最少 150 場。
    ForwardTest("std_pace_shadow", "對馬會標準段速（新數值）入分", "EXP-20261112-13", "harness_ab", 150,
                since="2026-11-13", arm="docs/experiments/patches/hkjc_arm_std_pace_shadow.py",
                action="自動判：三項點估計非負，Good 或 NDCG CI 下界大於零先支持候選；任何 CI 上界小於零即候選較差，其餘未分到",
                extra={"pass_verdict": "建議入分（等你決定）"}),
    ForwardTest("first_section", "頭段速度（已退回）", "EXP-20261016-53", "state_judge", 150,
                since="2026-10-17", state_key="first_section_forward_final", action="每週自動判，見前速 forward 一段"),
    ForwardTest("official_injury", "官方傷患紀錄 B1", "EXP-20261020-02", "state_judge", 60,
                since="2026-10-21", state_key="official_injury_forward_final", decided="2026-12-17 Kelvin 唔轉 issue：73 場三項全 0，冇量度得到好處", action="每週自動判，見傷患記錄一段"),
    ForwardTest("awt_experience", "冇泥地經驗（AWT）", "EXP-20261027-03", "awt_races", 30,
                since="2026-10-28", action="夠數之後重跑分層加權差（預先登記），正數而且 CI 下界 > 0 先開排名候選"),
    # EXP-20261029-01 喺 36 個賽日再篩六個訊號（試閘、距最後一課、上仗後負荷、同日同場地快操速度、
    # 同平時習慣比、騎師真係有操），Holm 後全部 1.0 → UNRESOLVABLE；夠 60 個賽日用同一個腳本原封重跑。
    ForwardTest("trackwork_rescreen", "晨操細分訊號重新篩選", "EXP-20261029-01", "trackwork_meetings", 60,
                action="夠數之後原封重跑 docs/experiments/patches/hkjc_screen_trackwork_readiness.py"
                       "（六個訊號、Holm）；Holm 後 CI 下界 > 0 先做 arm"),
    ForwardTest("rail_bias", "賽道配置 → 當日內檔偏差", "EXP-20261010-14", "rail_ledger", 60,
                action="兩個場地都夠 60 個賽日：跑預先登記嘅 Kruskal–Wallis（配置 ≥ 5 日先比），p < 0.05 先設計賽前用法；"
                       "`hkjc_rail_bias_ledger.py report`"),
    # 即場形勢（hkjc_live_results.py）由 2026-11-04 起逐場記錄賽果同 captured_at。研究問題：
    # 當晚已完成場次嘅場地偏差（檔位、跑法）同騎師／練馬師／騎練合作嘅當晚手風，
    # 可唔可以幫後面場次排名。只數完整賽晚。
    ForwardTest("live_track_bias", "即場走勢＋騎練手風入評分（研究）", "EXP-20261104-11", "live_nights", 60,
                since="2026-11-04",
                action="夠數之後：用 captured_at 重建每場開跑前已知嘅當晚檔位／跑法偏差同騎師、練馬師、騎練合作戰績，"
                       "先做 leakage audit，再逐個訊號按 model-regression-gate 量（同 reverse-bias shadow 比較，Holm 校正）；"
                       "上唔上線由 Kelvin 決定"),
    # 前置習慣 ±4 加「當晚前置唔著數就熄」開關（Kelvin 2026-11-05：偏外檔守中嘅晚上點算）。
    # 同 live_track_bias 用同一批完整賽晚；門檻 0.0691 同期望上名率已凍結喺協議。
    ForwardTest("front_habit_night_gate", "前置習慣＋當晚偏差開關", "EXP-20261105-04", "live_nights", 60,
                since="2026-11-04",
                action="夠數之後：用 captured_at 重建開跑前已知嘅當晚前置超額，比較 C（開關）vs A_4（一律 ±4）vs base；"
                       "判決寫死：Gold／Good／NDCG@5 Δ 全部 ≥ 0 先可以提交，上唔上線由 Kelvin 決定"),
    # SpeedPro 能量差（HKJC 自己公布，賽前一日出，冇歷史檔）。2026-11-10 喺 10-14→11-08 八個賽日 79 場篩選：
    # 控制模型排名之後能量差頭三上名率 +15.3pp [+8.4, +23.7]，但 Good／Gold 冇郁。嗰 79 場用嚟揀欄位，
    # 所以判定只數 2026-11-11 起嘅場次；只數有賽前快照（賽日 03:00 UTC 前）而且有賽果嘅場次。
    ForwardTest("speedpro_energy_diff", "SpeedPro 能量差（研究）", "EXP-20261110-02", "speedpro_races", 150,
                since="2026-11-11",
                decided="2027-01-02 篩選過關（158 場，+11.2pp [+5.7, +16.9]）；加入引擎排名 PASS，但控制市場價後未見額外改善、"
                        "混合排名未夠場數，未上線（EXP-20270102-11）",
                action="夠數之後原封重跑 docs/experiments/patches/hkjc_screen_speedpro.py --since 2026-11-11"
                       "（只判 diff 一個欄位）；分層上名率差 CI 下界 > 0 先預先登記排名 arm 行 model-regression-gate，"
                       "否則記 REJECT；上唔上線由 Kelvin 決定"),
    ForwardTest("speedpro_blend_arm", "SpeedPro 能量差加入正式混合排名", "EXP-20270102-11", "speedpro_races", 250,
                since="2027-01-02",
                action="合資格（過正式混合守門）夠 250 場先判一次：docs/experiments/patches/hkjc_speedpro_arm.py --blend-forward"
                       "（幅度凍結 0.0558）；頭三 PL 差 CI 上界 < 0 先提議試上線，下界 > 0 記 REJECT，跨零維持現狀"),
    # 潘頓上仗騎、今仗同場揀咗另一匹（Kelvin 2026-11-11）。賽果庫 2024-09→2026-11 579 匹：控制賠率 −3.0pp
    # [−6.6, +1.0]、控制模型排名 −4.8pp [−11.4, +2.3]，未夠判；頭五騎師推廣係零 → 只限潘頓。
    # forward 只數 2026-11-11 起（之前嗰批用咗嚟揀呢個分法）；定義喺 hkjc_purton_rival.py。
    ForwardTest("purton_rival", "潘頓棄騎、同場揀咗另一匹", "EXP-20261111-21", "purton_rival", 400,
                since="2026-11-11",
                decided="2026-12-23 Kelvin 停 forward：四季回放模型確有高估（−3.1pp），但 −0.5 分候選唔過 Holm（EXP-20261223-06）",
                action="夠數之後原封重跑 docs/experiments/patches/hkjc_screen_purton_rival.py forward"
                       "（模型排名分層差；CI 上界 < 0 先開預先登記嘅 −0.5 分排名 arm，行 model-regression-gate）；"
                       "上唔上線由 Kelvin 決定"),
    ForwardTest("weight_refit_t02", "權重 refit t02", "EXP-20260928-10", "shadow_profile", 120,
                profile="weight_refit_t02",
                decided="2026-11-23 Stage 4 review（123 場、14 賽日）：Gold −1.52、Good −3.79、NDCG −1.18、capture −0.25 → REJECT，維持 live"),
    # race_shape_v3_hv 已經 experimental live（EXP-20260929-01），由 race_shape_v2_legacy_hv 做 rollback 對照。
    # race_shape_v3_hv_t02（A+B）2026-10-27 撤走：跑馬地 V3 已經 live，weight_refit_t02 喺跑馬地
    # 就等於 A+B，冇額外問題要答。佢亦唔喺 DEFAULT_SHADOW_PROFILES，由來冇記錄。
    ForwardTest("race_shape_v2_legacy_hv", "跑馬地 V3 rollback 對照", "EXP-20260929-01", "shadow_profile", 20,
                profile="race_shape_v2_legacy_hv", action="夠數之後睇 legacy 有冇好過 live V3（rollback 對照）",
                decided="2026-10-27 review：27 場舊版冇一項贏（Good −1、頭五捕捉／NDCG CI 全負）→ 維持 V3"),
    ForwardTest("race_shape_st_draw70", "沙田 draw70", "EXP-20260929-02", "shadow_profile", 80,
                profile="race_shape_st_draw70", decided="Kelvin 12-21 停：dev 四季 REJECT"),
    ForwardTest("race_shape_legacy_unbounded", "形勢 winsor10 rollback 對照", "EXP-20261008-03", "shadow_profile", 80,
                profile="race_shape_legacy_unbounded", action="ledger 已有 rollback gate；夠數睇 gate 狀態"),
    # 12-24 先補登記（I126）：兩個影子由 9／10 月起每場都計，但結算帳本唔認得個名，靜靜跳過，一直冇人判。
    ForwardTest("incident_reliability", "多仗能力＋異常仗可靠度（影子）", "EXP-20260910-02", "shadow_profile", 120,
                profile="incident_reliability",
                decided="2026-12-29 Kelvin 停 forward（D24）：3/120 場，已由 I126 後續做法取代",
                history="12-24 補對：51 場有郁，NDCG −0.006 [−0.027, +0.018]，分唔到"),
    ForwardTest("distance_suitability_v2", "路程適應 v2（同馬目標路程減全路程，影子）", "EXP-20261007-05", "shadow_profile", 300,
                profile="distance_suitability_v2",
                history="12-24 補對：179 場有郁，NDCG −0.009 [−0.017, −0.002]，暫時差過正式版"),
    ForwardTest("trainer_recency_st_early90", "沙田季初練馬師 90 日", "EXP-20261005-01", "shadow_profile", 80,
                profile="trainer_recency_st_early90", decided="Kelvin 12-21 停：dev 四季 REJECT"),
    # pre_race_draw_context_v2 已經上線（EXP-20261007-01），由 v1_generic 做 rollback 對照。
    ForwardTest("pre_race_draw_context_v1_generic", "賽前檔位 v1 rollback 對照", "EXP-20261007-01", "shadow_profile", 20,
                profile="pre_race_draw_context_v1_generic", action="夠數之後睇 v1 有冇好過 live（rollback 對照）",
                decided="2026-10-27 review：53 場舊版冇一項贏（Good −2、NDCG CI 全負）→ 維持 v2"),
)

STALLED_AFTER_ROWS = 20
READER_WINDOW_SECONDS = 7 * 86400  # 舊證據版本保留期（手動讀者拎咗舊路徑）


_READ_FAILURES: list[str] = []      # 今次 `remind` 讀唔到嘅檔；`remind` 開頭會清


def _note_read_failure(exc: Exception) -> None:
    """暫時讀唔到（碟離線、檔寫緊一半）照樣跳過，但今次唔可以當計齊。檔根本冇就係正常。"""
    offline = type(exc).__name__ == "SnapshotArchiveOffline"        # 外置碟未插
    if offline or (isinstance(exc, (OSError, json.JSONDecodeError, UnicodeDecodeError))
                   and not isinstance(exc, FileNotFoundError)):
        _READ_FAILURES.append(f"{type(exc).__name__}: {exc}")


def _results_races(meeting_dir: Path) -> dict:
    files = sorted(meeting_dir.glob("*全日賽果.json"))
    if not files:
        return {}
    try:
        payload = json.loads(files[0].read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _note_read_failure(exc)
        return {}
    return {k: v for k, v in payload.items() if isinstance(v, dict) and v.get("results")}


def _live_nights(root: Path, since: str = "") -> tuple[int, int]:
    """Race nights the live job captured completely (every race has `captured_at`), and partial ones."""
    from wongchoi_paths import SnapshotArchiveOffline
    from hkjc_meeting_inventory import InventoryReadFailure, expected_races
    complete = partial = 0
    for path in sorted((root / "HKJC_Race_Results_Database" / "_live").glob("????-??-??.state.json")):
        if path.name[:10] < since:
            continue
        try:
            races = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _note_read_failure(exc)
            continue
        records = [r for r in races.values() if isinstance(r, dict)] if isinstance(races, dict) else []
        if not records:
            continue
        try:
            meetings = [m for m in _meetings(root, strict=True) if m.name[:10] == path.name[:10]]
        except OSError as exc:
            _note_read_failure(exc)
            continue
        try:
            if len(meetings) != 1:
                raise ValueError("ambiguous meeting")
            expected = expected_races(meetings[0])
        except (OSError, ValueError, TypeError, KeyError, SnapshotArchiveOffline) as exc:
            _note_read_failure(exc)
            if not isinstance(exc, InventoryReadFailure):   # 讀唔到唔等於已確認唔完整
                partial += 1
            continue
        expected_keys = {str(n) for n in range(1, expected + 1)}
        if (set(races) == expected_keys and all(isinstance(races[n], dict) and races[n].get("captured_at")
                and not races[n].get("unparsed_start") for n in expected_keys)):
            complete += 1
        elif (set(races) != expected_keys or any(r.get("unparsed_start") for r in records)
              or all(r.get("captured_at") or r.get("gave_up") for r in records)):
            partial += 1
    return complete, partial


def _meetings(root: Path, since: str = "", *, strict: bool = False) -> list[Path]:
    out = []
    paths = (p for p in root.iterdir() if re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}_.*", p.name)) if strict else root.glob("20[0-9][0-9]-[0-9][0-9]-[0-9][0-9]_*")
    for path in sorted(paths):
        if path.is_dir() and path.name[:10] >= since and path.name.endswith(("_ShaTin", "_HappyValley")):
            out.append(path)
    return out


def _race_count(root: Path, since: str) -> int:
    return sum(len(_results_races(m)) for m in _meetings(root, since))


def _foreign_starts(root: Path, since: str) -> int:
    count = 0
    auto_scripts = Path(__file__).resolve().parents[1] / "hkjc_wong_choi_auto" / "scripts"
    if str(auto_scripts) not in sys.path:
        sys.path.insert(0, str(auto_scripts))
    from hkjc_shadow_monitor import _prerace_snapshot

    for meeting in _meetings(root, since):
        try:
            snapshot, _ = _prerace_snapshot(meeting)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            _note_read_failure(exc)
            continue
        for race_no, race in _results_races(meeting).items():
            try:
                logic = json.loads((snapshot / f"Race_{race_no}_Logic.json").read_text(encoding="utf-8"))
                foreign = (logic.get("foreign_scored") or {}).get("horses") or {}
                finished = {str(row.get("horse_no")) for row in race["results"]
                            if isinstance(row, dict) and _finished_pos(row.get("pos"))}
                count += len(set(foreign) & finished)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                _note_read_failure(exc)
                continue
    return count


def _foreign_standard_races(root: Path, since: str):
    """Yield only hash-verified prerace snapshots, paired with official results."""
    scripts = Path(__file__).resolve().parents[1] / "hkjc_wong_choi_auto" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_shadow_monitor import _prerace_snapshot
    from hkjc_result_position import is_confirmed_race, is_numbered_withdrawal, normalize_horse_name
    for meeting in _meetings(root, since):
        try:
            snapshot, _ = _prerace_snapshot(meeting)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            _note_read_failure(exc)
            continue
        for number, race in _results_races(meeting).items():
            try:
                logic = json.loads((snapshot / f"Race_{number}_Logic.json").read_text(encoding="utf-8"))
                positions = {str(r['horse_no']): int(re.match(r'\d+', str(r['pos']).strip()).group())
                             for r in race['results'] if isinstance(r, dict) and r.get('horse_no') is not None and _finished_pos(r.get('pos'))}
                horses = logic.get('horses') or {}
                results = {str(r['horse_no']): str(r.get('pos') or '').strip().upper()
                           for r in race['results'] if isinstance(r, dict) and r.get('horse_no') is not None}
                withdrawn = {n for n, pos in results.items() if pos in {'退出', 'W'}
                             or pos.startswith(('WV', 'WX'))}
                for row in race['results']:
                    if is_numbered_withdrawal(row):
                        n = str(row['horse_no']).strip()
                        if (not is_confirmed_race(race, meeting.name[:10], meeting.name[11:], number)
                                or normalize_horse_name(row['horse_name']) != normalize_horse_name(horses[n].get('horse_name'))
                                or sum(str(r.get('horse_no')).strip() == n for r in race['results']) != 1):
                            raise ValueError('unverified withdrawal')
                        withdrawn.add(n)
                # A missing result must not silently remove a pre-race runner.
                starters = (set(horses) | set(results)) - withdrawn
                scored = logic.get('foreign_scored') or {}
                paper = scored.get('horses') or {}   # D20 起旗喺紙上記錄；之前喺正式馬匹
                eligible = {str(n) for n, h in horses.items() if str(n) in positions and isinstance(h, dict)
                            and (((h.get('python_auto') or {}).get('foreign_live') or {}).get('hk_standard') is True
                                 or (paper.get(str(n)) or {}).get('hk_standard') is True)}
                arm_scores = scored.get('arm_scores')
                if scored.get('paper_only') and isinstance(arm_scores, dict):
                    arm_scores = {**arm_scores, 'paper_only': True}
                # Older snapshots without complete captured scores cannot be paired.
                if eligible and isinstance(arm_scores, dict) and all(
                    isinstance(arm_scores.get(arm), dict) and starters <= arm_scores[arm].keys()
                    for arm in ('new', 'old', 'neutral')
                ):
                    yield meeting.name, str(number), horses, positions, eligible, starters, arm_scores
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                _note_read_failure(exc)
                continue


def _foreign_standard_count(root: Path, since: str) -> int:
    return sum(len(eligible) for _, _, _, _, eligible, _, _ in _foreign_standard_races(root, since))


def _foreign_standard_evaluate(root: Path, since: str):
    """Compare paired complete races; undefined correlations never become a keep verdict."""
    shared = Path(__file__).resolve().parents[2] / 'shared_racing'
    for folder in (shared, shared / 'scripts'):
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    from eval_metrics import race_metrics
    from market_ruler import bootstrap_mean
    arms = ('new', 'old', 'neutral')
    scores = {a: {'gold': [], 'good': [], 'rho': []} for a in arms}
    race_days = []
    count = 0
    errors = []
    def ranks(values):
        return [sum(x < v for x in values) + (sum(x == v for x in values) - 1) / 2 for v in values]
    def rho(x, y):
        if len(x) < 2:
            return None
        a, b = ranks(x), ranks(y)
        ma, mb = sum(a)/len(a), sum(b)/len(b)
        den = math.sqrt(sum((v-ma)**2 for v in a) * sum((v-mb)**2 for v in b))
        return sum((u-ma)*(v-mb) for u,v in zip(a,b))/den if den else None
    for meeting, race, horses, positions, eligible, starters, arm_scores in _foreign_standard_races(root, since):
        count += len(eligible)
        try:
            # Include all starters, including non-finishers; only withdrawals are excluded.
            if not isinstance(arm_scores, dict) or not starters <= set(horses):
                raise ValueError('missing complete field arm scores')
            field = {}
            for n in starters:
                field[n] = {}
                for arm in arms:
                    raw = float(arm_scores[arm][n])
                    if not math.isfinite(raw):
                        raise ValueError('non-finite score')
                    field[n][arm] = raw
                # 三臂係混合前嘅引擎分；正式分要扣返新模型混合先可以對（各步四捨五入 4 位）
                auto = horses[n]['python_auto']
                live_raw = float(auto['ability_score_raw']) - float(auto.get('model_blend_delta') or 0)
                # 紙上版「新」臂本身就唔係正式分，冇得對；其他照對
                if not math.isfinite(live_raw) or (not arm_scores.get('paper_only') and abs(field[n]['new'] - live_raw) > 2e-4):
                    raise ValueError('live score changed after arm capture')
            top = [n for n, pos in positions.items() if pos <= 3]
            if len(top) < 3:
                raise ValueError('incomplete top three')
            tie_key = lambda n: (0, int(n)) if n.isdigit() else (1, n)
            for arm in arms:
                picks = sorted(field, key=lambda n: (-field[n][arm], tie_key(n)))
                m = race_metrics(picks, top, actual_pos=positions)
                scores[arm]['gold'].append(float(m['gold']))
                scores[arm]['good'].append(float(m['good_positional']))
                ordered = sorted(eligible, key=tie_key)
                corr = rho([field[n][arm] for n in ordered], [-positions[n] for n in ordered])
                scores[arm]['rho'].append(corr)
            race_days.append(meeting[:10])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            errors.append(f'{meeting} R{race}: {exc}')
    if errors:
        return {'count': count, 'error': '; '.join(errors)}
    # Same races for all arms; correlation is defined only when all three are defined.
    valid = [i for i, values in enumerate(zip(*(scores[a]['rho'] for a in arms))) if all(v is not None for v in values)]
    if not valid or not scores['new']['gold']:
        return {'count': count, 'error': '冇可比較的場內 Spearman；需繼續收集'}
    metrics = {a: {'gold': sum(scores[a]['gold']) / len(scores[a]['gold']),
                   'good': sum(scores[a]['good']) / len(scores[a]['good']),
                   'spearman': sum(scores[a]['rho'][i] for i in valid) / len(valid)} for a in arms}
    delta_ci = {}
    rollback = False
    for name, field, indices in (('spearman', 'rho', valid), ('gold', 'gold', range(len(race_days))),
                                 ('good', 'good', range(len(race_days)))):
        by_day = defaultdict(list)
        for i in indices:
            by_day[race_days[i]].append(scores['new'][field][i] - scores['old'][field][i])
        ci = bootstrap_mean(by_day, seed=0)[1] if len(by_day) >= 2 else None
        delta_ci[name] = ci
        margin = 0.05 if name == 'spearman' else 0
        if ci is not None and ci[1] < 0 and metrics['new'][name] < metrics['old'][name] - margin:
            rollback = True
    return {'count': count, 'metrics': metrics, 'rho_races': len(valid), 'races': len(race_days),
            'days': len(set(race_days)), 'delta_ci': delta_ci,
            'verdict': '建議撤回（等 Kelvin 決定）' if rollback else '保留試上線'}


def _finished_pos(pos) -> bool:
    """同 rescore_backtest 一樣口徑：「3」「3 平頭馬」算完成；「0」／退出代碼唔算（Sol r2）。"""
    from hkjc_result_position import result_position
    return result_position(pos) is not None


def _group_race_count(root: Path, since: str) -> int:
    """Races with results whose racecard 班次 is a Group race (一級賽／二級賽／三級賽)."""
    return len(_group_race_keys(root, since))


def _group_race_keys(root: Path, since: str) -> set:
    keys = set()
    for meeting in _meetings(root, since):
        for race_no in _results_races(meeting):
            cards = list(meeting.glob(f"* Race {race_no} 排位表.md"))
            if cards and re.search(r"^班次:.*級賽", cards[0].read_text(encoding="utf-8", errors="replace"), re.M):
                keys.add((meeting.name, int(race_no)))
    return keys


def _harness_count(test: "ForwardTest", root: Path) -> int:
    if test.extra.get("count_filter") == "group":
        return _group_race_count(root, test.since)
    return _race_count(root, test.since)


def _awt_race_count(root: Path, since: str) -> int:
    count = 0
    for meeting in _meetings(root, since):
        for race_no in _results_races(meeting):
            cards = list(meeting.glob(f"* Race {race_no} 排位表.md"))
            if cards and "場地: 全天候跑道" in cards[0].read_text(encoding="utf-8", errors="replace"):
                count += 1
    return count


SPEEDPRO_DIRNAME = "_speedpro_snapshots"  # collect_speedpro.SNAPSHOT_DIRNAME
_SPEEDPRO_COURSE = {"ShaTin": "ST", "HappyValley": "HV"}
SPEEDPRO_PRE_RACE_UTC = "T030000Z"        # 賽日 03:00 UTC（香港 11:00）之前抓嘅先算賽前


def speedpro_pre_race_snapshot(root: Path, meeting_name: str) -> Path | None:
    """Latest SpeedPro snapshot captured before race-day 03:00 UTC, or None."""
    day, _, course = meeting_name.partition("_")
    base = root / SPEEDPRO_DIRNAME / f"{day}_{_SPEEDPRO_COURSE.get(course, course)}"
    cutoff = day.replace("-", "") + SPEEDPRO_PRE_RACE_UTC
    try:
        snaps = sorted(p for p in base.iterdir()
                       if p.is_dir() and re.fullmatch(r"\d{8}T\d{6}Z", p.name) and p.name < cutoff)
    except OSError as exc:
        _note_read_failure(exc)
        return None
    return snaps[-1] if snaps else None


def _speedpro_race_count(root: Path, since: str) -> tuple[int, int]:
    """(races with results AND a pre-race SpeedPro file, races with results but no SpeedPro)."""
    have = missing = 0
    for meeting in _meetings(root, since):
        races = _results_races(meeting)
        snap = speedpro_pre_race_snapshot(root, meeting.name)
        for race_no in races:
            if snap is not None and (snap / f"sg_race_{race_no}.json").exists():
                have += 1
            else:
                missing += 1
    return have, missing


def _trackwork_meetings(root: Path) -> int:
    return sum(1 for m in _meetings(root) if _results_races(m) and any(m.glob("*晨操.json")))


RAIL_LEDGER_NAME = "HKJC_Rail_Bias_Ledger.jsonl"  # hkjc_rail_bias_ledger.LEDGER_NAME


def _rail_meetings(root: Path) -> dict[str, int] | None:
    """Meetings per venue in the rail-bias ledger (EXP-20261010-14); None = ledger missing."""
    path = root / RAIL_LEDGER_NAME
    if not path.exists():
        return None
    meetings: dict[str, set] = {"沙田": set(), "跑馬地": set()}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError as exc:
            _note_read_failure(exc)
            continue
        if row.get("venue") in meetings:
            meetings[row["venue"]].add(row.get("meeting"))
    return {venue: len(names) for venue, names in meetings.items()}


def _ledger_summary(ledger_path: Path | None) -> dict:
    if not ledger_path or not ledger_path.exists():
        return {}
    try:
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _note_read_failure(exc)
        return {}
    summary = payload.get("summary") or {}
    if payload.get("schema_version") in (1, 2):
        # Older summaries include incomplete shadow fields, even after a settlement rerun.
        scripts = Path(__file__).resolve().parents[1] / "hkjc_wong_choi_auto" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from hkjc_shadow_monitor import summarize
        summary = summarize(payload.get("rows") or [])
    total = len(payload.get("rows") or [])
    for item in summary.values():
        item["_ledger_rows"] = total
    return summary


ROUGH_NOTE = "粗計：有賽果場數，包括判定器可能剔除嘅場次"


def _frozen_races(frozen: dict) -> int | None:
    """凍結判決入面嘅樣本數：優先 `races` 欄，舊檔就由 line 入面「N 場」解返。"""
    if isinstance(frozen.get("races"), int):
        return frozen["races"]
    m = re.search(r"(\d+)\s*場", str(frozen.get("line", "")))
    return int(m.group(1)) if m else None


REGISTERED_TIMEOUT_SECONDS = 600

_REGISTERED_CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import hkjc_registered_forward as runner
arms, rejected, error = runner.registered()
if error:
    raise SystemExit("registry error: " + str(error))
out = {"arms": {}, "rejected": [str(r) for r in rejected], "statuses": {}}
for aid, arm in arms.items():
    dsl = arm["manifest"]["dsl"]
    out["arms"][aid] = {"manifest_sha256": arm["manifest_sha256"], "N": dsl["N"], "min_days": dsl["min_days"]}
    try:
        out["statuses"][aid] = runner.main(["status", "--arm", aid])
    except Exception as exc:
        out["statuses"][aid] = {"error": type(exc).__name__ + ": " + str(exc)}
print(json.dumps(out, ensure_ascii=False, default=str))
"""


def _registered_child(timeout: float):
    """Run discovery + blind status in a child with a hard timeout.

    The registration and witness chains take blocking flocks; a stuck lock
    must not hold up the postrace tracker or older tests' notifications.
    """
    shared = str(Path(__file__).resolve().parents[2] / "shared_wong_choi")
    proc = subprocess.run([sys.executable, "-c", _REGISTERED_CHILD, shared],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-500:] or f"exit {proc.returncode}")
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    return data["arms"], data["rejected"], data["statuses"]


def _registered_tests(state: dict, *, refresh: bool = False) -> tuple[ForwardTest, ...]:
    """Discover verified arms; isolate failures and retain only blind progress."""
    tracker = state.setdefault(STATE_KEY, {})
    cache = tracker.setdefault("registered_arms", {})
    if refresh:
        tracker.pop("registry_error", None)
        try:
            arms, rejected, statuses = _registered_child(REGISTERED_TIMEOUT_SECONDS)
            for bad in rejected:
                print(f"⚠️ HKJC registered arm rejected: {bad}")
            if rejected:        # 分唔到係暫時讀唔到定登記無效，一律下轉再試
                tracker["registry_error"] = f"{len(rejected)} 個登記讀唔到或者無效"
            fresh = {}
            for aid, arm in arms.items():
                sha = arm["manifest_sha256"]
                key = f"learn_{aid}_{sha[:12]}"
                entry = {"id": aid, "sha": sha, "minimum": arm["N"], "days_minimum": arm["min_days"]}
                try:
                    result = statuses.get(aid)
                    if isinstance(result, dict) and "error" in result:
                        raise RuntimeError(result["error"])
                    if not isinstance(result, dict):
                        raise ValueError("missing blind status")
                    if (result.get("arm_id") != aid or result.get("manifest_sha256") != sha
                            or result.get("outcomes_visible") is not False
                            or result.get("state") not in {"ready", "collecting", "paused", "expired"}):
                        raise ValueError("invalid blind status identity or state")
                    counts = result["counts"]
                    if any(type(counts.get(k)) is not int or counts[k] < 0 for k in ("races", "days")):
                        raise ValueError("invalid counts")
                    entry.update(status=result["state"], count=counts["races"] if result.get("counts_known", True) else None, days=counts["days"] if result.get("counts_known", True) else None,
                                 reason=str((result.get("sources") or {}).get("offline") or ""))
                except Exception as exc:  # one arm must not stop postrace or other arms
                    entry.update(status="unknown", count=None, days=None, reason=f"{type(exc).__name__}: {exc}")
                    print(f"⚠️ HKJC registered arm {aid}: {entry['reason']}")
                fresh[key] = entry
            cache.clear()
            cache.update(fresh)
        except Exception as exc:
            print(f"⚠️ HKJC registered arm registry: {type(exc).__name__}: {exc}")
            tracker["registry_error"] = f"{type(exc).__name__}: {exc}"   # cache 空都要睇得到
            # Never report stale data as current after discovery fails.
            for entry in cache.values():
                entry.update(status="unknown", count=None, days=None, reason=f"registry: {type(exc).__name__}: {exc}")
    return tuple(ForwardTest(key, "自學登記 arm", item["id"], "registered_arm", item["minimum"],
                             action="夠數，等待預先登記評估；唔會自動改模型")
                 for key, item in cache.items())


def progress(test: ForwardTest, *, root: Path, ledger: dict, state: dict) -> dict:
    """{count, minimum, status, note} — status: collecting | ready | stalled | decided | unknown."""
    if test.kind == "registered_arm":
        item = state.get(STATE_KEY, {}).get("registered_arms", {}).get(test.key, {})
        status = item.get("status", "unknown")
        note = f"港日 {item.get('days') if item.get('days') is not None else '—'}/{item.get('days_minimum', 30)}"
        if item.get("reason"):
            note += f"；暫停／錯誤：{item['reason']}"
        if status == "ready":  # 舊快取都要對數，週報未必有重新掃描。
            shared = str(Path(__file__).resolve().parents[2] / "shared_wong_choi")
            if shared not in sys.path:
                sys.path.insert(0, shared)
            from hkjc_registered_forward import sample_ready
            if not sample_ready(item.get("count"), item.get("days"), test.minimum, item.get("days_minimum")):
                status = "error"
                note += "；登記狀態同樣本數對唔上"
        if status == "paused":
            note += "；暫停"
        if status == "expired":
            note += "；到期、樣本未夠"
        return {"count": item.get("count"), "minimum": test.minimum,
                "status": {"paused": "unknown", "expired": "unknown"}.get(status, status), "note": note}
    if test.decided:
        return {"count": None, "minimum": test.minimum, "status": "decided", "note": test.decided}
    tracker = state.get(STATE_KEY) or {}
    if test.extra.get("activation_date_required") and not _activation_date(test, tracker):
        return {"count": None, "minimum": test.minimum, "status": "collecting" if test.kind == "crosspool" else "unknown",
                "note": "等待確認首個實際啟用賽日；不計舊場"}
    judged = (tracker.get("judged") or {}).get(test.key)
    if judged and test.kind == "benter_place":
        try:
            fv, specs = _frozen_core()
            note = fv.check(judged, specs.hkjc(test.kind, test.minimum)).note()   # 殘缺／版本唔同：成行錯誤，唔顯示判決、唔改 state
        except Exception as exc:  # noqa: BLE001
            note = f"凍結判決核心載入失敗：{type(exc).__name__}"
        if note:
            return {"count": None, "minimum": test.minimum, "status": "error", "note": note}
    if judged:
        note = judged.get("line", "")
        if test.kind == "shadow_profile" and judged.get("verdict") == "retain_experimental_live":
            note = "維持試上線（gate 判定）"
        elif test.kind == "shadow_profile" and judged.get("verdict") == "recommend_rollback":
            note = "建議退回（等你拍板）"
        late = (tracker.get("benter_progress") or {}).get(test.key, {}).get("late_issue")
        if late:
            note += f"；{late}"
        return {"count": judged.get("count"), "minimum": test.minimum, "status": "decided",
                "note": note, "verdict": judged.get("verdict"),
                "needs_decision": judged.get("needs_decision", any(x in judged.get("line", "") for x in ("建議", "等 Kelvin", "等你"))),
                "first_enough_notify": judged.get("first_enough_notify", False)}
    if test.kind == "crosspool":
        saved = tracker.get("crosspool_judgments", {})
        item = tracker.get("crosspool_progress", {})
        minimum = 1200 if "150" in saved else test.minimum
        if item.get("error"):
            return {"count": None, "minimum": minimum, "status": "error", "note": item["error"]}
        latest = saved.get("1200") or saved.get("150") or {}
        return {"count": item.get("count"), "minimum": minimum, "status": "decided" if "1200" in saved else "collecting",
                "note": latest.get("line", "只收合格場次"), "verdict": latest.get("verdict"),
                "interim": "150" in saved and "1200" not in saved}
    if test.kind == "model_blend":
        item = (tracker.get("model_blend_progress") or {})
        if item.get("error"):
            return {"count": None, "minimum": test.minimum, "status": "unknown", "note": item["error"]}
        frozen = tracker.get("model_blend_judgments", {})
        minimum = 700 if "300" in frozen else 300
        latest = frozen.get("700") or frozen.get("300")
        note = latest.get("line", "") if latest else "已核實賽前快照及賽果配對"
        if item.get("unavailable"):
            note += "；連續兩日用唔到"
        return {"count": item.get("count", 0), "minimum": minimum, "status": "decided" if "700" in frozen else "collecting", "note": note, "verdict": latest.get("verdict") if latest else None, "needs_decision": bool(latest and ("建議撤回" in latest["verdict"] or "建議先停" in latest["verdict"]))}
    if test.kind == "state_judge":
        frozen = state.get(test.state_key)
        if isinstance(frozen, dict) and frozen.get("line"):
            # 定案：用凍結嗰刻判定器真係用咗幾多場，唔再跟住賽果場數增長（Sol 2026-11-30）
            return {"count": _frozen_races(frozen), "minimum": test.minimum, "status": "decided",
                    "note": frozen["line"], "needs_decision": any(x in frozen["line"] for x in ("建議", "等 Kelvin", "等你", "可以考慮重新上線"))}
        count = _race_count(root, test.since) if test.since else None
        return {"count": count, "minimum": test.minimum, "status": "collecting",
                "note": f"{ROUGH_NOTE}｜{test.action}" if count is not None else test.action, "rough": count is not None}
    if test.kind == "shadow_profile":
        item = ledger.get(test.profile)
        if not item:
            return {"count": None, "minimum": test.minimum, "status": "error", "note": f"資料錯誤：ledger 冇 profile {test.profile}；ledger：{ledger.get('_path', '未提供')}"}
        count = int(item.get("active_races") or 0)
        note = ""
        gate = item.get("rollback_gate") or {}
        gate_status = gate.get("status") or gate.get("verdict")
        if gate_status:
            note = f"rollback gate：{gate_status}"
        if gate_status == "retain_experimental_live":
            note = "維持試上線（gate 判定）"
        elif gate_status == "recommend_rollback":
            note = "建議退回（等你拍板）"
        recorded = int(item.get("races") or 0)
        if count == 0 and recorded >= STALLED_AFTER_ROWS:
            return {"count": 0, "minimum": test.minimum, "status": "stalled",
                    "note": f"{recorded} 場有記錄但 0 場 active —— 可能冇接通或者已經同 live 一樣，要人手查"}
        if recorded == 0 and int(item.get("_ledger_rows") or 0) >= STALLED_AFTER_ROWS:
            return {"count": 0, "minimum": test.minimum, "status": "stalled",
                    "note": "ledger 有其他 profile 嘅記錄，呢個一場都冇 —— 唔喺預設 shadow 清單？要決定撤定駁返"}
        if count >= test.minimum and gate_status in {"retain_experimental_live", "recommend_rollback"}:
            return {"count": count, "minimum": test.minimum, "status": "decided",
                    "note": note, "verdict": str(gate_status), "first_enough_notify": True,
                    "needs_decision": str(gate_status).startswith("recommend_")}
    elif test.kind in {"benter_stage2", "benter_place"}:
        item = (tracker.get("benter_progress") or {}).get(test.key, {})
        if item.get("error"):
            return {"count": None, "minimum": test.minimum, "status": "unknown", "note": item["error"]}
        count = item.get("count", 0)
        note = f"已核實賽日前證據；拒絕 {len(item.get('rejected_evidence', []))} 場"
    elif test.kind in {"l200c", "fix1213", "scratched_starts"}:
        field = {"fix1213": "fix1213_progress", "l200c": "l200c_progress", "scratched_starts": "scratched_starts_progress"}[test.kind]
        item = (tracker.get(field) or {}).get(test.key, {})
        if item.get("error"):
            return {"count": None, "minimum": test.minimum, "status": "unknown", "note": item["error"]}
        count = item.get("count", 0)
        note = "已核實賽前快照及賽果配對" if test.kind == "fix1213" else "已核實賽前快照、shadow 及賽果配對"
        if test.kind == "scratched_starts" and item.get("excluded"):
            note += f"；排除 {len(item['excluded'])} 賽日（詳見 tracker excluded）"
    elif test.kind == "sealed_delta":
        from hkjc_sealed_delta_forward import collect
        rows, inactive, rejected = collect(root, test.since, test.extra["delta_key"], test.extra["info_key"])
        count = len(rows)
        note = f"已核實封存快照；無試閘 {inactive} 場；拒絕 {len(rejected)} 場"
    elif test.kind == "harness_ab":
        paired = (tracker.get("paired") or {}).get(test.key)
        if test.extra.get("count_filter") == "group":
            folder = root / "Forward_Checks" / test.experiment / test.key
            pointer = folder / ".current"
            if pointer.exists():
                paired = None
                try:
                    version = pointer.read_text(encoding="utf-8").strip()
                    if (version.startswith(".evidence-") and Path(version).name == version
                            and (folder / version / ".complete").is_file()):
                        value = json.loads((folder / version / "meta.json").read_text(encoding="utf-8"))["paired"]
                        if type(value) is int and value >= 0:
                            paired = value
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    _note_read_failure(exc)  # A broken version must never fall back to a stale state cache.
        issue = (tracker.get("comparison_issues") or {}).get(test.key)
        if issue and type(paired) is not int:
            return {"count": None, "minimum": test.minimum, "status": "error",
                    "note": f"上次評估未完成，會重試。{issue}"}
        if type(paired) is not int:
            rough = (_group_race_count(root, test.since) if test.extra.get("count_filter") == "group"
                     else _race_count(root, test.since))
            return {"count": None, "rough_count": rough, "minimum": test.minimum,
                    "status": "stalled" if rough >= test.minimum else "collecting",
                    "note": (f"夠場數（粗數 {rough}）但未評估；未核實配對" if rough >= test.minimum
                             else f"約 {rough} 場已完賽（未核實配對）")}
        count = paired
        if issue:
            return {"count": paired, "minimum": test.minimum, "status": "ready" if paired >= test.minimum else "error",
                    "review_stage": "retry", "note": f"已有配對，未有判決。{issue}"}
        note = "已核實兩臂配對（上次評估）"
        if test.extra.get("count_filter") == "group":
            note += "；夠數後需要 Claude 手動評估分級賽"
    elif test.kind == "foreign_hk_standard":
        count = _foreign_standard_count(root, test.since)
        note = "賽前快照中香港標準及已完成名次的匹次"
    elif test.kind == "foreign_starts":
        count = _foreign_starts(root, test.since)
        note = "已完賽外隊馬匹次；紙上記錄"
    elif test.kind == "awt_races":
        count = _awt_race_count(root, test.since)
        note = ""
    elif test.kind == "trackwork_meetings":
        count = _trackwork_meetings(root)
        note = ""
    elif test.kind == "speedpro_races":
        count, missing = _speedpro_race_count(root, test.since)
        note = f"另有 {missing} 場有賽果但冇賽前 SpeedPro 快照" if missing else ""
        # 收集器係 best-effort、冇歷史檔可以補：一場都收唔到就要報，唔可以靜靜停喺 0。
        if count == 0 and missing >= STALLED_AFTER_ROWS:
            return {"count": 0, "minimum": test.minimum, "status": "stalled",
                    "note": f"{missing} 場有賽果但一份賽前 SpeedPro 快照都冇 —— 收集器可能斷咗（collect_speedpro.py）"}
    elif test.kind == "purton_rival":
        from hkjc_purton_rival import rival_cases
        count = len(rival_cases(root, test.since))
        note = ""
    elif test.kind == "live_nights":
        failures_before = len(_READ_FAILURES)
        count, partial = _live_nights(root, test.since)
        if len(_READ_FAILURES) > failures_before:   # 例如外置碟離線：唔可以將讀唔到當成漏場上板
            return {"count": _last_board_count(test.key), "minimum": test.minimum, "status": "unknown",
                    "note": "讀取失敗、進度沿用上次總板"}
        note = f"另有 {partial} 晚唔完整（賽果或場次資料未齊）" if partial else ""
    elif test.kind == "rail_ledger":
        per_venue = _rail_meetings(root)
        if per_venue is None:
            return {"count": None, "minimum": test.minimum, "status": "unknown",
                    "note": f"搵唔到 {RAIL_LEDGER_NAME}"}
        count = min(per_venue.values())  # 兩個場地都要夠數
        note = "、".join(f"{venue} {n}" for venue, n in per_venue.items())
    else:
        return {"count": None, "minimum": test.minimum, "status": "unknown", "note": f"未知 kind {test.kind}"}
    status = "ready" if count >= test.minimum else "collecting"
    out = {"count": count, "minimum": test.minimum, "status": status, "note": note}
    if status == "ready" and test.kind in {"harness_ab", "sealed_delta"}:
        out["review_stage"] = "verification"
    return out


ICON = {"error": "⚠️", "collecting": "⏳", "ready": "⏰", "stalled": "⚠️", "decided": "✅", "unknown": "❔"}


def _verdict_version(test: ForwardTest, item: dict, state: dict) -> str:
    tracker = state.get(STATE_KEY) or {}
    frozen = (tracker.get("judged") or {}).get(test.key) or (state.get(test.state_key) if test.state_key else None) or {}
    identity = {"key": test.key, "decided_at": frozen.get("decided_at"),
                "count": frozen.get("count", frozen.get("races", item.get("count"))),
                "evidence": frozen.get("evidence"), "line": frozen.get("line", item.get("note"))}
    if frozen and test.decided:
        identity["decided"] = test.decided  # 判決報過之後 Kelvin 先拍板：要再顯示一次
    return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _line(test: ForwardTest, item: dict) -> str:
    count = f"約{item['rough_count']}" if "rough_count" in item else "—" if item["count"] is None else (f"約{item['count']}" if item.get("rough") else str(item["count"]))
    minimum = "—" if item["minimum"] is None or (item["status"] == "unknown" and not item["minimum"]) else str(item["minimum"])
    display = "—" if count == "—" and minimum == "—" else f"{count}/{minimum}"
    text = f"{ICON[item['status']]} {test.label}（{test.experiment}）：{display}"
    if item["status"] == "ready":
        text += f" —— 夠數：{test.action}"
        if (test.kind == "registered_arm" or item.get("review_stage") == "retry") and item["note"]:
            text += f"｜{item['note']}"
    elif item["note"] and item["status"] in {"stalled", "decided", "unknown", "error"}:
        text += f" —— {item['note']}"
    elif item["note"]:
        text += f"｜{item['note']}"
    return text


def section(state: dict, *, root: Path, ledger_path: Path | None, shown_versions: dict | None = None) -> str:
    ledger = _ledger_summary(ledger_path)
    ledger["_path"] = str(ledger_path) if ledger_path else "未提供"
    lines = ["🧪 Forward 測試進度（夠數會另外 Telegram 提你；永遠唔會自動改模型）"]
    order = {"ready": 0, "stalled": 1, "collecting": 2, "unknown": 3, "error": 1, "decided": 4}
    items = [(t, progress(t, root=root, ledger=ledger, state=state)) for t in tuple(FORWARD_TESTS) + _registered_tests(state)]
    reported = (state.get(STATE_KEY) or {}).get("weekly_reported", {})
    closed = 0
    pending = []
    investigate = []
    for test, item in sorted(items, key=lambda pair: order[pair[1]["status"]]):
        if item.get("needs_decision") and not test.decided:
            pending.append(_line(test, item))
        elif item["status"] == "decided" and reported.get(test.key) == _verdict_version(test, item, state):
            closed += 1
        else:
            lines.append(_line(test, item))
            if shown_versions is not None and item["status"] == "decided":
                shown_versions[test.key] = _verdict_version(test, item, state)
        if "兩臂排名完全一樣" in item.get("note", ""):
            investigate.append(f"⚠️ {test.label}：兩臂排名完全一樣，可能 arm 冇生效")
    if pending:
        lines.extend(["📌 等你拍板", *pending])
    if investigate:
        lines.extend(["🔎 要查", *investigate])
    if closed:
        lines.append(f"已結案 {closed} 個（dashboard 有齊）")
    return "\n\n" + "\n".join(lines)


def mark_weekly_reported(state: dict, *, root: Path, ledger_path: Path | None,
                         reported_state: dict | None = None, shown_versions: dict | None = None) -> None:
    if shown_versions is None:
        shown_versions = {}
        section(reported_state if reported_state is not None else state, root=root,
                ledger_path=ledger_path, shown_versions=shown_versions)
    ledger = _ledger_summary(ledger_path)
    reported = state.setdefault(STATE_KEY, {}).setdefault("weekly_reported", {})
    for test in tuple(FORWARD_TESTS) + _registered_tests(state):
        item = progress(test, root=root, ledger=ledger, state=state)
        if (item["status"] == "decided" and test.key in shown_versions
                and shown_versions[test.key] == _verdict_version(test, item, state)):
            reported[test.key] = shown_versions[test.key]



def remind(state: dict, *, root: Path, ledger_path: Path | None,
           notify: Callable[[str], bool], persist: Callable[[], None] | None = None) -> list[str]:
    """Mark notifications only after the sender reports delivery."""
    _READ_FAILURES.clear()
    ledger = _ledger_summary(ledger_path)
    tracker = state.setdefault(STATE_KEY, {})
    ledger["_path"] = str(ledger_path) if ledger_path else "未提供"
    tracker["refresh_errors"] = ["未計完"]      # 中途拋錯都唔會當完整
    registered = _registered_tests(state, refresh=True)
    evaluation_errors = []
    for test in FORWARD_TESTS:
        if test.kind == "shadow_profile" and not test.decided and test.key not in tracker.setdefault("judged", {}):
            item = progress(test, root=root, ledger=ledger, state=state)
            if item["status"] == "decided":
                tracker["judged"][test.key] = {"line": item["note"], "count": item["count"],
                    "verdict": item["verdict"], "needs_decision": item.get("needs_decision", False),
                    "first_enough_notify": True, "decided_at": datetime.now(timezone.utc).isoformat()}
        if test.kind == "crosspool" and test.since:
            if not _refresh_crosspool(test, tracker, root, notify, persist):
                evaluation_errors.append(test.key)
        if test.kind == "model_blend":
            _judge_model_blend(test, tracker, root, lambda: datetime.now(timezone.utc).isoformat(), notify, persist)
        if test.kind == "benter_stage2":
            _judge_benter(test, tracker, root, lambda: datetime.now(timezone.utc).isoformat())
        if test.kind == "benter_place":
            _judge_benter_place(test, tracker, root, lambda: datetime.now(timezone.utc).isoformat(), notify, persist)
        if test.kind == "foreign_hk_standard":
            line = _judge_foreign(test, tracker.setdefault("judged", {}), root,
                                  lambda: datetime.now(timezone.utc).isoformat())
            if line and test.key not in tracker["judged"]:
                evaluation_errors.append(test.key)
        elif test.kind == "scratched_starts":
            _judge_scratched_starts(test, tracker, root, lambda: datetime.now(timezone.utc).isoformat())
    # 測試移除或者改名之後，舊隊列冇人再判；照樣補發完就清，唔會令重算永遠停唔到。
    placed = {test.key for test in FORWARD_TESTS if test.kind == "benter_place"}
    for key in [k for k in tracker.get("benter_place_pending", {}) if k not in placed]:
        _alert_once(tracker, key, None, "", notify, persist)
    sent = tracker.setdefault("notified", {})
    messages = []
    rows = []
    for test in tuple(FORWARD_TESTS) + registered:
        item = progress(test, root=root, ledger=ledger, state=state)
        rows.append((test, item))
        paired_sent = tracker.setdefault("paired_ready_notified", {})
        pending = tracker.setdefault("paired_pending", {})
        if "rough_count" in item and item["status"] == "stalled":
            continue  # 粗數未核實，只喺週報顯示。
        first_decided = item["status"] == "decided" and item.get("first_enough_notify")
        if item["status"] not in {"ready", "stalled"} and not first_decided:
            continue
        marker = "decided" if first_decided else item["status"]
        paired_notification = test.kind in {"harness_ab", "sealed_delta", "foreign_hk_standard", "l200c", "fix1213", "benter_stage2", "scratched_starts", "benter_place"} and (first_decided or marker == "ready")
        already = {marker, "ready"} if first_decided else {marker}
        # Earlier releases used a single receipt for paired and frozen notices.
        # Opt in on new decisions only. A legacy success must not be broadcast again.
        version = None
        if (first_decided and test.kind == "harness_ab"
                and (tracker.get("judged", {}).get(test.key) or {}).get("notice_version") == 2):
            version = _verdict_version(test, item, state)
        if paired_notification:
            if version is not None:
                if tracker.get("verdict_notified", {}).get(test.key) == version:
                    continue
            elif paired_sent.get(test.key) or (test.kind == "foreign_hk_standard" and sent.get(test.key) == "ready"):
                continue
        elif sent.get(test.key) in already:
            continue
        if first_decided and test.kind in {"harness_ab", "sealed_delta", "foreign_hk_standard", "l200c", "fix1213", "benter_stage2", "scratched_starts", "benter_place"}:
            message = (f"⏰ Forward 測試夠數喇：{test.label}（{test.experiment}）{item['count']}/{item['minimum']}\n"
                       f"{item['note']}\n要做：{test.action}")
        elif first_decided:
            decision = ("建議退回，等 Kelvin 拍板" if item.get("needs_decision")
                        else "維持試上線（gate 判定）")
            message = (f"⏰ Forward 測試夠數兼 rollback gate 有判決：{test.label}（{test.experiment}）"
                       f"{item['count']}/{item['minimum']}｜{item.get('verdict')}\n"
                       f"{decision}（永遠唔會自動改模型）\n記錄：docs/experiments/{test.experiment}*.md")
        elif item["status"] == "ready":
            message = (f"⏰ Forward 測試夠數喇：{test.label}（{test.experiment}）{item['count']}/{item['minimum']}\n"
                       f"要做：{test.action}")
            if test.kind == "registered_arm" or item.get("review_stage") == "retry":
                message += f"；{item['note']}"
            else:
                message += (f"{'；需要 Claude 手動評估分級賽' if test.extra.get('count_filter') == 'group' else ''}\n"
                            f"記錄：docs/experiments/{test.experiment}*.md")
        else:
            message = (f"⚠️ Forward 測試冇累積：{test.label}（{test.experiment}）\n{item['note']}")
        # Legacy pending records are consumed once using their original message.
        if paired_notification and version is None:
            message = pending.get(test.key, {}).get("message", message)
        try:
            if notify(message):
                if paired_notification:
                    pending.pop(test.key, None)
                    paired_sent[test.key] = True
                    if version is not None:
                        tracker.setdefault("verdict_notified", {})[test.key] = version
                else:
                    sent[test.key] = marker
                if persist:
                    persist()
                messages.append(message)
            else:
                print(f"forward 通知失敗：{test.key}")
        except Exception as exc:
            print(f"forward 通知失敗：{test.key}: {type(exc).__name__}: {exc}")
    tracker["refresh_errors"] = (
        # harness_ab 嘅 error 係上次週檢留低，只有週檢先修到；今次讀檔失敗另外記。
        # 已撤回嘅判決（evidence_missing）等緊人手，重計都唔會變；真係評估失敗先再試。
        [t.key for t, i in rows if not t.decided and t.kind != "harness_ab"
         and i["status"] in {"unknown", "error"}
         and not (t.key in tracker.get("benter_place_revoked", {})
                  and tracker.get("benter_progress", {}).get(t.key, {}).get("error") == "evidence_missing"
                  # 通知未送達就要再試，唔可以當已經交咗俾人手（I179）
                  and tracker.get("benter_place_alerts", {}).get(t.key) == "evidence_missing")
         and tracker.get("registered_arms", {}).get(t.key, {}).get("status") != "expired"]   # 到期係正常終態
        + evaluation_errors + _READ_FAILURES[:5]
        + (["registry"] if tracker.get("registry_error") else [])
        + (["model_blend"] if tracker.get("model_blend_progress", {}).get("error") else []))
    # 有通知未送達就一定要再試
    tracker["refresh_errors"] = list(dict.fromkeys([*tracker["refresh_errors"], *tracker.get("benter_place_pending", {})]))
    try:   # 共用總板（系統升級第 5 項）；壞咗都唔阻判決同推送
        fb = _forward_board()
        fb.publish("hkjc", [fb.row(t.key, t.label, t.experiment, count=i["count"], minimum=i["minimum"], unit="匹次" if t.kind in {"foreign_hk_standard", "foreign_starts"} or t.key == "fix1213_f" else "賽日" if t.key in {"fix1213_s", "benter_stage2_v2", "benter_place"} else "場",
                                   status="ready" if i.get("needs_decision") else {"unknown": "error"}.get(i["status"], i["status"]),
                                   note=((i["note"] or (t.action if i["status"] == "ready" else ""))
                                         + ("；" + _history(t) if t.kind == "harness_ab" and not t.decided
                                            and t.key not in (state.get(STATE_KEY, {}).get("judged") or {}) else "")),
                                   verdict=i.get("verdict"), interim=i.get("interim", False))
                            for t, i in rows])
    except Exception as exc:  # noqa: BLE001
        print(f"forward 總板寫唔到：{type(exc).__name__}: {exc}")
    return messages


def _activation_date(test: ForwardTest, tracker: dict) -> str:
    """Only a confirmed live date starts a prospective rollback test."""
    value = test.since if test.kind == "crosspool" else (tracker.get("activation_dates") or {}).get(test.key, "")
    if not value and test.key == "joint_lock2_post_live":
        marker = Path(__file__).resolve().parent / "state/joint_lock2_activation.json"
        try:
            value = json.loads(marker.read_text(encoding="utf-8")).get(test.key, "")
        except (OSError, ValueError, AttributeError):
            value = ""
        if isinstance(value, str):
            try:
                from datetime import date
                date.fromisoformat(value)
            except ValueError:
                value = ""
            if value:
                tracker.setdefault("activation_dates", {}).setdefault(test.key, value)
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return ""
    try:
        from datetime import date
        date.fromisoformat(value)
    except ValueError:
        return ""
    return value


def _compare_deltas(report: dict) -> dict:
    detail = (report.get("verdict") or {}).get("detail") or {}
    primary, ranking = detail.get("primary") or {}, detail.get("ranking") or {}
    return {
        "gold": (primary.get("gold") or {}).get("delta"),
        "good": (primary.get("good_positional") or {}).get("delta"),
        "ndcg": (ranking.get("ndcg_at5") or {}).get("delta"),
        "capture_ci_high": (ranking.get("top3_capture_at5") or {}).get("ci_high"),
        "races": report.get("races"),
    }


def _eligible_keys(path: Path) -> set:
    # Match hkjc_eval_harness._read: last eligible row per meeting/race; error rows ignored.
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if "error" not in row:
            rows[(row["meeting"], row["race"])] = row
    # compare defaults to --exclude-dead speed_score.
    return {key for key, row in rows.items() if "speed_score" not in (row.get("meeting_dead_fields") or [])}


def _key_list(keys: set) -> list:
    return [{"meeting": meeting, "race": race} for meeting, race in sorted(keys)]


def evidence_paths(out_dir: Path, test: ForwardTest) -> tuple[Path, Path, Path]:
    """Read-only lookup for existing evidence, including the legacy shared directory."""
    folder = out_dir / test.experiment / test.key
    pointer = folder / ".current"
    if pointer.is_file():
        version = pointer.read_text(encoding="utf-8").strip()
        if version.startswith(".evidence-") and Path(version).name == version and (folder / version / ".complete").is_file():
            folder = folder / version
    if not (folder / ".complete").is_file():
        folder = out_dir / test.experiment
    return tuple(folder / name for name in ("fwd_base.jsonl", "fwd_candidate.jsonl", "compare.json"))


def _alert_once(tracker, key, code, message, notify, persist):
    """同一個錯誤只通知一次，但送達先當通知咗；發唔出就排隊留低，下次再試（I179）。

    `code=None` = 今次冇錯，只補發之前未送達嘅通知。呢度任何失敗都唔可以當評估失敗。
    """
    alerts = tracker.setdefault("benter_place_alerts", {})
    pending = tracker.setdefault("benter_place_pending", {})   # key → [[錯誤碼, 訊息], …]
    queue = pending.get(key, [])
    if code is None:
        alerts.pop(key, None)
    elif alerts.get(key) != code and [code, message] not in queue:
        # 連訊息一齊比：「未有判決」同之後「判決已撤回」可以係同一個錯誤碼，但要各自通知
        queue = pending[key] = [*queue, [code, message]]
    if not queue:
        return

    def save():
        try:
            if persist:
                persist()
        except Exception as exc:  # noqa: BLE001 - 存唔到最多下次重發；狀態仲喺記憶體，收尾會再存
            print(f"forward 通知狀態存唔到：{key}: {type(exc).__name__}: {exc}")

    save()   # 通知之前先存好撤回狀態
    while queue:
        try:
            sent = notify(queue[0][1])
        except Exception as exc:  # noqa: BLE001
            print(f"forward 通知失敗：{key}: {type(exc).__name__}: {exc}")
            return
        if not sent:
            print(f"forward 通知失敗：{key}")
            return
        delivered, _ = queue.pop(0)
        if code is not None:
            alerts[key] = delivered
        if not queue:
            pending.pop(key, None)
            if code is not None:
                alerts[key] = code   # 今次嘅錯誤要麼啱啱送達，要麼之前已送達
        save()


def _judge_benter_place(test, tracker, root, stamp, notify, persist):
    judged = tracker.setdefault("judged", {})
    progress = tracker.setdefault("benter_progress", {})
    revoked = tracker.setdefault("benter_place_revoked", {})
    try:
        fv, specs = _frozen_core()
        spec = specs.hkjc(test.kind, test.minimum)
    except Exception as exc:  # noqa: BLE001 — 核心載入唔到唔可以撤回已凍結判決
        progress[test.key] = {"error": f"凍結判決核心載入失敗：{type(exc).__name__}"}
        return
    try:
        from hkjc_benter_place_forward import evaluate
        previous = judged.get(test.key)
        offline = late = ""
        stored = fv.check(previous, spec) if previous else None
        if stored and not stored.valid:
            # 凍結判決殘缺（例如舊格式、空摘要）：唔重核、唔撤回、唔重判，淨係報警
            progress[test.key] = {"error": "frozen_invalid"}
            _alert_once(tracker, test.key, "frozen_invalid", f"⚠️ {test.label}：{stored.note()}，請檢查。", notify, persist)
            return
        if previous:
            # 只核對當時入選嘅證據；截點後嘅異常另外報，唔撤回判決。
            from hkjc_benter_place_forward import recheck
            result, offline, late = recheck(root, previous.get("evidence", {}), test.since, test.minimum)
            if result.get("error"):
                revoked[test.key] = previous
                judged.pop(test.key, None)
                result.pop("verdict", None)
        else:
            result = evaluate(root, test.since, test.minimum)
        if test.key in revoked:
            result["error"] = result.get("error") or "evidence_missing"
            result.pop("verdict", None)
        progress[test.key] = result
        if offline or late:
            code, result["late_issue"] = (("evidence_offline", "原證據喺外置碟，而家核對唔到") if offline
                                          else ("late_evidence", f"判決後新資料異常：{late}"))
            _alert_once(tracker, test.key, code, f"⚠️ {test.label}：{result['late_issue']}；已凍結判決保留，請檢查。", notify, persist)
            return
        error = result.get("error")
        _alert_once(tracker, test.key, error or None, f"⚠️ {test.label} 證據異常：{error}；{'判決已撤回' if test.key in revoked else '暫時未有判決'}，請檢查。",
                    notify, persist)
        if not previous and not error and "verdict" in result:
            selected = result['days']
            result['evidence'] = {d: result['evidence'][d] for d in selected}
            line = (f"{test.label}：{result['count']} 賽日，Δlog-loss {result['mean']:+.6f}，"
                    f"95% 下界 {result['lower_95']:+.6f} → {result['verdict']}")
            record = {**result, "line": line, "decided_at": stamp(), "first_enough_notify": True}
            reading = fv.check({**record, fv.STAMP: spec.version}, spec)
            if not reading.valid:   # 先驗後存：殘缺判決唔入 judged
                progress[test.key] = {**result, "error": "frozen_invalid"}
                _alert_once(tracker, test.key, "frozen_invalid", f"⚠️ {test.label}：{reading.note()}，請檢查。", notify, persist)
                return
            judged[test.key] = reading.result
    except Exception as exc:
        previous = judged.pop(test.key, None)
        if previous:
            revoked[test.key] = previous
        progress[test.key] = {"error": f"評估失敗：{type(exc).__name__}: {exc}"}
        _alert_once(tracker, test.key, "evaluation_error", f"⚠️ {test.label} 評估失敗；{'判決已撤回' if test.key in revoked else '暫時未有判決'}，請檢查。", notify, persist)


def _judge_benter(test, tracker, root, stamp):
    judged = tracker.setdefault("judged", {})
    if test.key in judged:
        return
    progress = tracker.setdefault("benter_progress", {})
    try:
        from hkjc_benter_forward import evaluate
        result = evaluate(root, test.since, test.minimum)
        progress[test.key] = result
        if "verdict" in result:
            line = (f"{test.label}：{result['count']} 賽日，Δlog-loss {result['mean']:+.6f}，"
                    f"95% 下界 {result['lower_95']:+.6f} → {result['verdict']}")
            judged[test.key] = {**result, "line": line, "decided_at": stamp(), "first_enough_notify": True}
    except Exception as exc:
        progress[test.key] = {"error": f"評估失敗：{type(exc).__name__}: {exc}"}


def _refresh_crosspool(test, tracker, root, notify, persist):
    frozen = tracker.setdefault("crosspool_judgments", {})
    while "1200" not in frozen:
        try:
            from hkjc_crosspool_forward import evaluate
            progress = evaluate(root, test.since, frozen=frozen, first_new_look=True)
            decisions = progress.pop("decisions")
            tracker["crosspool_progress"] = progress
            if not decisions:
                break
            for key, result in decisions.items():
                frozen[key] = {**result, "decided_at": datetime.now(timezone.utc).isoformat()}
        except Exception as exc:
            tracker["crosspool_progress"] = {"error": f"跨池評估失敗：{type(exc).__name__}: {exc}"}
            break
        if persist:
            persist()
    # Persist the frozen message before sending; a failed delivery retries this exact look.
    for key, record in frozen.items():
        if not record.get("notified"):
            if persist:
                persist()
            try:
                if not notify(f"⏰ {test.label}（{test.experiment}） {record['line']}"):
                    return False
            except Exception as exc:
                print(f"forward 通知失敗：{test.key}/{key}: {exc}")
                return False
            record["notified"] = True
            if persist:
                persist()
    return True


def _judge_model_blend(test, tracker, root, stamp, notify, persist):
    from hkjc_model_blend_forward import collect, evaluate
    frozen = tracker.setdefault("model_blend_judgments", {})
    try:
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Asia/Hong_Kong")).date().isoformat()
        days, usage, rejected = collect(root, test.since, today)
        dates = sorted(usage)
        unavailable = len(dates) >= 2 and all(usage[d] and all(x is False for x in usage[d]) for d in dates[-2:])
        item = {"count": sum(map(len, days.values())), "unavailable": unavailable, "rejected": rejected}
        tracker["model_blend_progress"] = item
        for milestone in (300, 700):
            key = str(milestone)
            if key in frozen:
                continue
            result = evaluate(days, milestone)
            if result.get("error"):
                item["error"] = result["error"]
                break
            if "verdict" not in result:
                break
            result["line"] = (f"{milestone} 場：Δnll {result['mean']:+.6f}，"
                              f"95% CI {result['ci']} → {result['verdict']}")
            if result.get("rollback_decision") and (milestone == 700 or result["rollback_decision"]["forward_harm"]):
                result["line"] += "；" + result["rollback_decision"]["note"]
            frozen[key] = {**result, "decided_at": stamp()}
            if persist:
                persist()
    except Exception as exc:
        tracker["model_blend_progress"] = {"error": f"評估失敗，未凍結：{type(exc).__name__}: {exc}"}
    notified = tracker.setdefault("model_blend_notified", {})
    for key in ("300", "700"):
        if key in frozen and not notified.get(key):
            try:
                if notify(f"⏰ {test.label}：{frozen[key]['line']}；不會自動改模型"):
                    notified[key] = True
                    if persist:
                        persist()
            except Exception as exc:
                print(f"forward 通知失敗：{test.key}: {exc}")
    item = tracker.get("model_blend_progress", {})
    if item.get("unavailable") and not notified.get("unavailable"):
        try:
            if notify(f"⚠️ {test.label}：連續兩日用唔到，請檢查"):
                notified["unavailable"] = True
                if persist:
                    persist()
        except Exception as exc:
            print(f"forward 通知失敗：{test.key}: {exc}")
    elif not item.get("unavailable") and not item.get("error"):
        notified.pop("unavailable", None)


def _judge_scratched_starts(test, tracker, root, stamp):
    judged = tracker.setdefault("judged", {})
    if test.key in judged:
        return
    progress = tracker.setdefault("scratched_starts_progress", {})
    try:
        from hkjc_scratched_starts_forward import collect, evaluate
        scripts = Path(__file__).resolve().parents[1] / "hkjc_wong_choi_auto" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from hkjc_racing_engine import live_priors
        today = live_priors.hk_today().isoformat()
        excluded = {}
        result = evaluate(collect(root, test.since, today, excluded=excluded), today)
        progress[test.key] = {"count": result["count"], "excluded": excluded}
        if "verdict" not in result:
            return
        decision = "建議撤回（等 Kelvin 決定）" if result["verdict"] == "withdraw" else "保留試上線"
        line = (f"{test.label}：{result['count']} 賽日、{result['races']} 場，"
                f"Δlog-loss {result['mean']:+.6f}，95% CI {result['ci']} → {decision}")
        judged[test.key] = {**result, "line": line, "decided_at": stamp(), "first_enough_notify": True}
    except Exception as exc:
        progress[test.key] = {"error": f"評估失敗，未凍結：{type(exc).__name__}: {exc}"}


def refresh_errors(state: dict) -> list[str]:
    """上次 `remind` 有邊啲測試計唔到（讀檔失敗、逾時…）；未夠數或者已判決唔算。"""
    return list(state.get(STATE_KEY, {}).get("refresh_errors") or [])


def _judge_fix1213(test, tracker, root, stamp):
    judged = tracker.setdefault("judged", {})
    if test.key in judged:
        return
    progress = tracker.setdefault("fix1213_progress", {})
    try:
        import hkjc_fix1213_forward as fix
        scripts = Path(__file__).resolve().parents[1] / "hkjc_wong_choi_auto" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from hkjc_racing_engine import live_priors
        today = live_priors.hk_today().isoformat()
        result = fix.evaluate(fix.collect(root, today), test.extra["fix"], today)
        progress[test.key] = {"count": result["count"]}
        if "verdict" not in result:
            return
        decision = "建議撤回修正及拆標籤（等 Kelvin 決定）" if result["verdict"] == "withdraw" else "保留試上線"
        line = (f"{test.label}：{result['days']} 賽日、{result['horses']} 匹次，"
                f"殘差 {result['mean']:+.4f}，95% CI {result['ci']} → {decision}")
        judged[test.key] = {**result, "line": line, "decided_at": stamp(), "first_enough_notify": True}
    except Exception as exc:
        progress[test.key] = {"error": f"評估失敗，未凍結：{type(exc).__name__}: {exc}"}


def _judge_l200c(test, tracker, root, stamp):
    judged = tracker.setdefault("judged", {})
    if test.key in judged:
        return
    progress = tracker.setdefault("l200c_progress", {})
    try:
        from hkjc_l200c_forward import paired, evaluate
        rows = paired(root, test.since)
        if len(rows) < test.minimum:
            progress[test.key] = {"count": len(rows)}
            return
        result = evaluate(rows)
        if result["verdict"] == "資料不足":
            progress[test.key] = {"count": len(rows), "error": "資料不足：評估結果非有限數值"}
            return
        line = (f"{test.label} {result['count']} 場：Δlog-loss {result['delta_log_loss']:+.6f} "
                f"95% CI {result['log_loss_ci']}；ΔAUC {result['delta_auc']:+.6f} "
                f"95% CI {result['auc_ci']} → {result['verdict']}")
        judged[test.key] = {**result, "line": line, "decided_at": stamp(), "first_enough_notify": True}
        progress[test.key] = {"count": len(rows)}
    except Exception as exc:
        progress[test.key] = {"error": f"評估失敗：{type(exc).__name__}: {exc}"}


def _judge_foreign(test, judged, root, stamp):
    # Recover records written by older versions which froze an error as a verdict.
    if isinstance(judged.get(test.key), dict) and judged[test.key].get('error'):
        del judged[test.key]
    if test.key in judged or _foreign_standard_count(root, test.since) < test.minimum:
        return None
    result = _foreign_standard_evaluate(root, test.since)
    if result.get('error'):
        return f"{test.label}（{test.experiment}）{result['count']} 匹次：未能判決：{result['error']}"
    intervals = "、".join(
        f"{name} [{ci[0]:+.4f}, {ci[1]:+.4f}]" if ci is not None else f"{name} 賽日不足"
        for name, ci in result['delta_ci'].items())
    line = (f"{test.label}（{test.experiment}）{result['count']} 匹次，{result['races']} 場／{result['days']} 個賽日；"
            f"三臂指標：{result['metrics']}；新減舊 95% CI：{intervals} → {result['verdict']}。歷史未做 dev 成效驗證；D20 起只作紙上對照。")
    judged[test.key] = {**result, 'line': line, 'decided_at': stamp(), 'first_enough_notify': True}
    return line


def _report_stamp(path: Path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size


def _metric(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))



def _history(test: ForwardTest) -> str:
    return "歷史回放：" + (test.history or "未登記")


def _small_sample_verdict(test: ForwardTest, report: dict) -> tuple[bool, str, str]:
    """Judge candidate minus live using the three paired confidence intervals."""
    try:
        detail = report["verdict"]["detail"]
        metrics = (detail["primary"]["gold"], detail["primary"]["good_positional"],
                   detail["ranking"]["ndcg_at5"])
        values = [tuple(metric[k] for k in ("delta", "ci_low", "ci_high")) for metric in metrics]
    except (KeyError, TypeError) as exc:
        raise ValueError("缺少指標或信賴區間") from exc
    if not all(_metric(v) for row in values for v in row):
        raise ValueError("指標或信賴區間無效")
    if any(low > high for _, low, high in values):
        raise ValueError("信賴區間上下界倒轉")
    worse = any(high < 0 for _, _, high in values)
    passed = (not worse and all(delta >= 0 for delta, _, _ in values)
              and (values[1][1] > 0 or values[2][1] > 0))
    verdict = ("維持現狀（候選較差）" if worse else
               test.extra.get("pass_verdict", "建議剷走（等你決定）") if passed else
               "未分到：唔可以推翻歷史回放判決，維持現狀")
    gold, good, ndcg = values
    detail_text = (f"Gold Δ {100*gold[0]:+.2f}pp CI [{100*gold[1]:+.2f}, {100*gold[2]:+.2f}]pp、"
                   f"Good Δ {100*good[0]:+.2f}pp CI [{100*good[1]:+.2f}, {100*good[2]:+.2f}]pp、"
                   f"NDCG Δ {ndcg[0]:+.4f} CI [{ndcg[1]:+.4f}, {ndcg[2]:+.4f}]")
    return passed, verdict, detail_text


def judge_ready(state: dict, *, root: Path, run_cmd: Callable, harness: Path, python: str,
                out_dir: Path, stamp: Callable[[], str]) -> list[str]:
    """Run each ready ``harness_ab`` test once (pre-registered commands), freeze the verdict."""
    tracker = state.setdefault(STATE_KEY, {})
    judged = tracker.setdefault("judged", {})
    lines = []
    for test in FORWARD_TESTS:
        # decided = 人手判完（例如 Kelvin 已決定上線）：唔再自動判，否則會對住已經改咗嘅 live
        # 再跑一次 arm，發出誤導嘅「建議上線／維持現狀」（2026-11-11，weight_rating_gap）。
        if test.kind == "foreign_hk_standard":
            line = _judge_foreign(test, judged, root, stamp)
            if line:
                lines.append('🧪 ' + line)
            continue
        if test.kind == "sealed_delta":
            if test.key in judged or test.decided:
                continue
            from hkjc_sealed_delta_forward import collect, compare
            rows, inactive, rejected = collect(root, test.since, test.extra["delta_key"], test.extra["info_key"])
            if len(rows) < test.minimum:
                continue
            try:
                folder = out_dir / test.experiment / test.key
                (folder / ".complete").unlink(missing_ok=True)
                report, paths = compare(rows, folder)
                passed, verdict, detail = _small_sample_verdict(test, report)
                if report['races'] != len(rows):
                    raise ValueError('配對場數不一致')
                group = report['class_5']
                difference = group['top2_any_hit_delta']
                group_text = f"第五班 {group['races']} 場，頭二入位差 " + (f"{difference * 100:+.2f}pp" if difference is not None else "未有資料")
                line = (f"{test.label}（{test.experiment}）forward 配對 {len(rows)} 場：{detail} → {verdict}；"
                        f"{group_text}；無試閘 {inactive} 場；拒絕 {len(rejected)} 場；{_history(test)}")
                verdict_record = {"line": line, "count": len(rows), "decided_at": stamp(), "passed": passed,
                                    "first_enough_notify": True, "notice_version": 2,
                                    "ranking_changed": report['races_with_ranking_change'], "class_5": group,
                                    "inactive_races": inactive, "rejected": rejected,
                                    "evidence": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}}
                (folder / ".complete").write_text("complete\n", encoding="utf-8")
                judged[test.key] = verdict_record      # 證據封好先凍結判決
                lines.append("🧪 " + line)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                lines.append(f"⚠️ {test.label} 自動判失敗：{exc}，唔判")
            continue
        if test.kind != "harness_ab" or test.key in judged or test.decided:
            continue
        if test.extra.get("activation_date_required"):
            since = _activation_date(test, tracker)
            if not since:
                continue
            test = replace(test, since=since)
        count = _harness_count(test, root)
        if count < test.minimum and (test.extra.get("count_filter") != "group" or count == 0):
            continue
        folder = out_dir / test.experiment / test.key
        folder.mkdir(parents=True, exist_ok=True)
        if test.extra.get("count_filter") == "group":
            paired_state = tracker.setdefault("paired", {})
            version = Path(tempfile.mkdtemp(prefix=".evidence-", dir=folder))
            pointer_tmp = None
            published = False
            try:
                base, cand = version / "fwd_base.jsonl", version / "fwd_candidate.jsonl"
                for cmd in (
                    [python, str(harness), "run", "--since", test.since, "--out", str(base)],
                    [python, str(harness), "run", "--since", test.since, "--arm", test.arm, "--out", str(cand)],
                ):
                    code, output = run_cmd(cmd, timeout=3600, env_overlay={"PYTHONDONTWRITEBYTECODE": "1"})
                    if code != 0:
                        raise RuntimeError(f"exit={code}｜{output[-200:]}")
                paired = len(_eligible_keys(base) & _eligible_keys(cand) & _group_race_keys(root, test.since))
                (version / "meta.json").write_text(json.dumps({"paired": paired}) + "\n", encoding="utf-8")
                (version / ".complete").write_text("complete\n", encoding="utf-8")
                previous = None
                try:
                    previous = (folder / ".current").read_text(encoding="utf-8").strip()
                except OSError:
                    pass
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, prefix=".current-", delete=False) as pointer:
                    pointer_tmp = Path(pointer.name)
                    pointer.write(version.name + "\n")
                os.replace(pointer_tmp, folder / ".current")
                published = True
                paired_state[test.key] = paired
                try:   # 只留新版本同上一個版本；清理失敗只警告，唔影響判決
                    keep = {version.name, previous}
                    cutoff = time.time() - READER_WINDOW_SECONDS   # 手動讀者攞咗舊路徑，7 日內唔刪
                    for stale in folder.glob(".evidence-*"):
                        if stale.name not in keep and stale.is_dir() and stale.stat().st_mtime < cutoff:
                            shutil.rmtree(stale)
                except Exception as exc:  # noqa: BLE001
                    lines.append(f"⚠️ {test.label} 舊證據版本清理失敗（唔影響判決）：{exc}")
                if paired >= test.minimum:
                    lines.append(f"ℹ️ {test.label} {paired} 場分級賽已配對，需 Claude 手動評估")
            except Exception as exc:  # A failed attempt must not invalidate verified evidence.
                lines.append(f"⚠️ {test.label} 自動判失敗（下星期再試）：{exc}")
            finally:
                if pointer_tmp is not None:
                    pointer_tmp.unlink(missing_ok=True)
                if not published:
                    shutil.rmtree(version, ignore_errors=True)
            continue
        base, cand, cmp_path = folder / "fwd_base.jsonl", folder / "fwd_candidate.jsonl", folder / "compare.json"
        env = {"PYTHONDONTWRITEBYTECODE": "1"}
        (folder / ".complete").unlink(missing_ok=True)
        tracker.setdefault("paired", {}).pop(test.key, None)
        issues = tracker.setdefault("comparison_issues", {})
        issues.pop(test.key, None)
        base_cmd = [python, str(harness), "run", "--since", test.since, "--out", str(base)]
        if test.extra.get("base_arm"):
            base_cmd += ["--arm", test.extra["base_arm"]]
        steps = (
            base_cmd,
            [python, str(harness), "run", "--since", test.since, "--arm", test.arm, "--out", str(cand)],
            [python, str(harness), "compare", str(base), str(cand), "--stage4", "fixed_rule",
             "--leakage-audit-passed", "--out", str(cmp_path)],
        )
        failed = None
        for cmd in steps[:2]:
            code, output = run_cmd(cmd, timeout=3600, env_overlay=env)
            if code != 0:
                failed = f"exit={code}｜{output[-200:]}"
                break
        if not failed:
            try:
                base_keys, cand_keys = _eligible_keys(base), _eligible_keys(cand)
                paired_keys = base_keys & cand_keys
                if test.extra.get("count_filter") == "group":
                    paired_keys &= _group_race_keys(root, test.since)
                paired = len(paired_keys)
                tracker["paired"][test.key] = paired
                if paired < test.minimum:
                    continue
                # The comparator cannot filter Group races; leave the decision to Claude.
                if test.extra.get("count_filter") == "group":
                    (folder / ".complete").write_text("complete\n", encoding="utf-8")
                    lines.append(f"ℹ️ {test.label} {paired} 場分級賽已配對，需 Claude 手動評估")
                    continue
                previous_report = _report_stamp(cmp_path)
                code, output = run_cmd(steps[2], timeout=3600, env_overlay=env)
                if code != 0:
                    failed = f"exit={code}｜{output[-200:]}"
                elif _report_stamp(cmp_path) == previous_report:
                    failed = "評估器無寫新比較結果"
            except (OSError, ValueError, KeyError, TypeError) as exc:
                failed = f"配對證據無效：{exc}"
        if failed:
            # The weekly report and public board only get a fixed reason, never subprocess output.
            issues[test.key] = ("比較程序未能完成，下次週檢重試" if test.key in tracker["paired"]
                                else "兩個版本未能配對，下次週檢重試")
            lines.append(f"⚠️ {test.label} 自動判失敗（下星期再試）：{failed}")
            continue
        try:
            report = json.loads(cmp_path.read_text(encoding="utf-8"))
            deltas = _compare_deltas(report)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            issues[test.key] = "比較結果格式有誤，下次週檢重試"
            lines.append(f"⚠️ {test.label} 比較結果無效，唔判")
            continue
        if type(deltas["races"]) is not int or deltas["races"] != paired:
            issues[test.key] = "比較結果同配對場數唔一致"
            lines.append(f"⚠️ {test.label} 配對數同評估器不一致，唔判")
            continue
        if test.extra.get("decision_rule") == "joint_lock2_rollback":
            gold, upper = deltas["gold"], deltas["capture_ci_high"]
            if not all(_metric(v) for v in (gold, upper)):
                issues[test.key] = "比較結果欠有效 Gold 或 capture@5 信賴區間"
                lines.append(f"⚠️ {test.label} 判定輸出缺 Gold 或 capture@5 CI，要人手睇 {cmp_path}")
                continue
            # Comparator is OFF−ON. Its CI upper, negated, is the ON−OFF CI lower.
            on_gold, on_capture_lower = -gold, -upper
            passed = on_capture_lower <= 0 or on_gold < 0
            verdict = "建議撤回（等 Kelvin）" if passed else "繼續試行（等 Kelvin）"
            line = (f"{test.label}（{test.experiment}）forward {paired} 場："
                    f"ON−OFF capture@5 CI 下界 {on_capture_lower:+.4f}、"
                    f"Gold Δ {100 * on_gold:+.2f}pp → {verdict}")
            (folder / ".complete").write_text("complete\n", encoding="utf-8")
            judged[test.key] = {"line": line, "count": paired, "decided_at": stamp(), "passed": passed,
                                "first_enough_notify": True, "notice_version": 2,
                                "missing_baseline": _key_list(cand_keys - base_keys),
                                "missing_candidate": _key_list(base_keys - cand_keys),
                                "evidence": {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                                             for p in (base, cand, cmp_path)}}
            lines.append("🧪 " + line)
            continue
        try:
            passed, verdict, detail_text = _small_sample_verdict(test, report)
            changed = report.get("races_with_ranking_change")
            if type(changed) is not int or not 0 <= changed <= paired:
                raise ValueError("欠有效排名變動場數")
            if changed == 0 and any(deltas[k] != 0 for k in ("gold", "good", "ndcg")):
                raise ValueError("排名零變動但指標有變，證據自相矛盾")
        except ValueError as exc:
            issues[test.key] = "比較結果欠有效指標或信賴區間"
            lines.append(f"⚠️ {test.label} 自動判失敗：{exc}，唔判")
            continue
        line = (f"{test.label}（{test.experiment}）forward 配對 {paired} 場："
                f"{detail_text} → {verdict}；{_history(test)}")
        if changed == 0:
            line += "；⚠️ 兩臂排名完全一樣，可能 arm 冇生效"
        evidence = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (base, cand, cmp_path)}
        (folder / ".complete").write_text("complete\n", encoding="utf-8")   # 證據雜湊計得到先標完成
        judged[test.key] = {"line": line, "count": paired, "decided_at": stamp(), "passed": passed,
                            "first_enough_notify": True, "notice_version": 2, "ranking_changed": changed,
                            "missing_baseline": _key_list(cand_keys - base_keys),
                            "missing_candidate": _key_list(base_keys - cand_keys),
                            "evidence": evidence}
        lines.append("🧪 " + line)
    return lines


_SAFE_KEY = re.compile(r"^[a-z0-9_]+$")
assert all(_SAFE_KEY.match(t.key) for t in FORWARD_TESTS)


def _frozen_core():
    """共用凍結判決核心同已登記 spec（shared_wong_choi）。"""
    shared = str(Path(__file__).resolve().parents[2] / "shared_wong_choi")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import frozen_specs
    import frozen_verdict
    return frozen_verdict, frozen_specs


def _last_board_count(key: str):
    """上次總板（hkjc）對應 forward 嘅數；讀唔到就 None。"""
    try:
        payload = json.loads((_forward_board().board_dir() / "hkjc.json").read_text(encoding="utf-8"))
        return next((r.get("count") for r in payload.get("tests", []) if r.get("key") == key), None)
    except Exception:  # noqa: BLE001 — 總板壞咗都唔阻計算
        return None


def _forward_board():
    """共用 forward 總板（shared_wong_choi/forward_board.py）；用檔案路徑載入，唔拉成個 package。"""
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "shared_wong_choi" / "forward_board.py"
    spec = importlib.util.spec_from_file_location("wc_forward_board", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
