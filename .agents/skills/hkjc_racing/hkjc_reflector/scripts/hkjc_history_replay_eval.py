"""HKJC 歷史引擎回放：喺回放語料行 hkjc_eval_harness，騎練 PIT 評分用 2019 起嘅舊季。

同 `hkjc_eval_harness.py` 參數一樣（run／compare），只係 run 之前將 `pit_backtest.load_all_rows`
換成 `hkjc_history_replay_pit.load_all_rows_extended`，馬匹頁往績改讀存檔（`hkjc_history_replay_profile`）。
as-of 仍然由 harness 逐賽日做。
例：python3 hkjc_history_replay_eval.py run --meeting-root <replay root> --dump-matrix --out base.jsonl
"""
from __future__ import annotations

import sys
import os
from copy import deepcopy
from pathlib import Path

_HERE = Path(__file__).resolve()
sys.path.insert(0, str(_HERE.parent))

import hkjc_eval_harness  # noqa: E402
import hkjc_history_replay_pit  # noqa: E402
import pit_backtest  # noqa: E402

pit_backtest.load_all_rows = hkjc_history_replay_pit.load_all_rows_extended

# 馬匹頁往績（轉場 K2、大幅增程 D1 用）改讀存檔，同 live 行同一段 enrich code（EXP-20261118-03）。
# 以前回放冇 horseid → 兩個組件喺回放完全冇郁。
import hkjc_history_replay_profile  # noqa: E402

hkjc_history_replay_profile.install()

# B7 量度：WC_HKJC_FORMLINE_TRUST_LEGACY=1 令回放沿用冇截點證明嘅舊 Facts 賽績線（同 baseline 一樣），
# A/B 先係單純量「同對手去重」。只喺呢個回放入口讀；正式 score_race 唔理呢個 env。

if os.environ.get("WC_HKJC_FORMLINE_TRUST_LEGACY") == "1":
    import hkjc_auto_orchestrator  # noqa: E402

    hkjc_auto_orchestrator.TRUST_LEGACY_FORMLINE_FACTS = True

if os.environ.get('WC_HKJC_FOREIGN_SCORED') == '1':
    import hkjc_auto_orchestrator
    import hkjc_history_foreign_identity
    _score_logic_data = hkjc_auto_orchestrator.HKJCAutoOrchestrator.score_logic_data

    def _replay_score(self, race_file, logic_data, **kwargs):
        from hkjc_racing_engine import foreign_scored
        live = foreign_scored.FOREIGN_SCORE_LIVE
        try:
            foreign_scored.FOREIGN_SCORE_LIVE = False
            scored = _score_logic_data(self, race_file, logic_data, **kwargs)
        finally:
            foreign_scored.FOREIGN_SCORE_LIVE = live
        if scored is None:
            return None
        try:  # 紙上步驟失敗唔可以丟咗已評好嘅正式結果（Sol r2）
            paper = deepcopy(scored)
            hkjc_history_foreign_identity.attach(paper, race_file.parent)
            from hkjc_racing_engine import foreign_shadow, foreign_scored
            foreign_shadow.apply(paper.get('horses', {}),
                                 paper.get('race_analysis', {}).get('race_date'),
                                 meeting_dir=race_file.parent)
            scored['foreign_scored'] = foreign_scored.build(paper)
        except Exception as exc:
            print(f"⚠️ 外隊試計分紙上步驟跳過 {race_file.name}：{exc}")
        return scored

    hkjc_auto_orchestrator.HKJCAutoOrchestrator.score_logic_data = _replay_score

if __name__ == "__main__":
    raise SystemExit(hkjc_eval_harness.main())
