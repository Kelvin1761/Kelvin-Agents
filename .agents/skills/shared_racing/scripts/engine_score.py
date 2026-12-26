"""純引擎分嘅唯一定義，畀紙上／前向測試同訓練表用。

AU 混合排名（D11）改用收據式設計（`blend_receipt.py`）：引擎檔（Logic、Analysis、逐場／總表 CSV）
永遠係純引擎，所以呢度係恆等函數，只做一件事：**見到任何混合欄位就拋錯**。
混合欄位只會喺 `blend_receipt.overlay` 嘅記憶體結果出現；佢一入到紙上測試，就係讀錯咗正式排名，要即刻停。
介面（`is_blended`、`require_complete_delta`、`engine_races`、`engine_ranks`）保留，D10 有 import。
"""
from __future__ import annotations

DELTA_KEY = "model_blend_delta"
_BLEND_MARKS = ("model_blend_", "engine_ability_score")


def _blend_fields(row) -> list[str]:
    return [k for k in row if isinstance(k, str) and k.startswith(_BLEND_MARKS) and row[k] not in (None, "")]


def _require_pure(row) -> None:
    found = _blend_fields(row)
    if found:
        raise ValueError(f"純引擎讀者收到混合欄位 {sorted(found)}：引擎檔唔應該有，係咪讀咗 official 排名？")


def engine_score(row, key: str = "ability_score") -> float:
    """`row` = Logic 嘅 `python_auto`、評分 CSV 一行，或者 `load_prediction_rows` 一匹。原數照回。"""
    _require_pure(row)
    return float(row[key])


def is_blended(rows) -> bool:
    """引擎檔永遠唔係混合；有混合欄位 = 讀錯來源，拋錯。"""
    for row in rows:
        _require_pure(row)
    return False


def engine_ranks(rows: dict, key: str = "ability_score") -> dict:
    """{馬號: 純引擎排名}；同引擎 `ensure_verdict` 一樣，同分細馬號行先。"""
    return {n: i for i, n in enumerate(sorted(rows, key=lambda n: (-engine_score(rows[n], key), int(n))), 1)}


def require_complete_delta(rows, *, applied=False) -> None:
    """舊介面：而家只確認冇混合欄位。`applied` 保留畀舊呼叫，唔再有作用。"""
    for row in rows:
        _require_pure(row)


def engine_races(races: list[dict]) -> list[dict]:
    """`model_probability.collect*` 嘅場次原封不動（確認冇混合欄位）。"""
    for race in races:
        require_complete_delta(race.get("rows") or ())
    return races
