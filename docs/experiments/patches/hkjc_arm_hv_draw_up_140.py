"""EXP-20261223-03：跑馬地非初出馬「檔位與走位」入面，檔位偏離 60 嘅份量乘 k（主 1.8；保守 1.4）。

現行 leaf = 檔位 ＋ 0.45 ×（谷草表現 − 60）；arm：leaf = 60 ＋ k ×（檔位 − 60）＋ 0.45 ×（谷草表現 − 60）。
沙田、泥地、初出馬唔郁。k 由 EXP-20261223-01 同一批 dev 揀出，唔係樣本外。
"""
from pathlib import Path

K = 1.4 if Path(__file__).stem.endswith('_140') else 1.8
ARM_NAME = f"hv_draw_up_k{K}"


def apply():
    from hkjc_racing_engine.engine_core import RacingEngine
    from hkjc_racing_engine.scoring import clip_score

    original = RacingEngine._race_shape_context_score

    def patched(self, features):
        score, note, src = original(self, features)
        if self._is_happy_valley_context() and not self._is_debut():
            score = clip_score(score + (K - 1.0) * (float(features.get("draw_score", 60)) - 60.0))
        return score, note, src

    RacingEngine._race_shape_context_score = patched
