"""Freeze the published leg probability without changing its precision."""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Probability:
    player: str
    team: str
    opponent: str
    stat: str
    line: float
    value: float | None
    model_id: str | None
    source: str
    captured_at: object
    precision: str = 'binary64'


def freeze(leg, *, source, captured_at):
    # 直接讀 Leg 嘅唯一定義（p_final／probability_model_id 帶係數雜湊），唔再自己重寫一套（Astra PR2 r1）
    value = leg.p_final
    model_id = leg.probability_model_id if value is not None else None
    return Probability(leg.player, leg.team, leg.opponent, leg.stat, leg.line,
                       value, model_id, source, captured_at)


def milestone(line):
    return float(math.ceil(line))


def side_probability(over_probability, side):
    if side == 'over':
        return over_probability
    if side == 'under':
        return 1 - over_probability
    raise ValueError('unknown side')
