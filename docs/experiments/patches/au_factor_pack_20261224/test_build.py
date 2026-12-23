import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import build as B
CARD = """[1] Test Horse (3)
6yoG | Sire: A | Dam: B
Flucs:$- $3.80
Career:    2: 1-0-0       Last 10:   1x

Randwick R4 2026-08-03 1000m cond:Good $38500 Stan Tsaikos (1) 55.5kg Flucs:$- $4.80 . margin:1.00L starters:7 finish:2/7 RaceClass:[HCP]
Randwick **(TRIAL)** R5 2026-07-20 800m cond:Good $0 Lauren S (None) Nonekg . margin:0L starters:4 finish:1/4 RaceClass:[Trial]
Hawkesbury R1 2026-07-01 1400m cond:Soft $30000 Jean Van O (4) 60.5kg Flucs:$- $10.00 4th@400m. margin:3.79L starters:9 WinningTime:1:37.260
"""


def test_parse_and_fill(tmp_path):
    f = tmp_path / "x.md"; f.write_text(CARD); body, runs = B.horses(f)[1]
    assert [(q["d"], q["m"], q["w"], q["p"]) for q in runs] == [("2026-08-03", "1000", "55.5", "38500"), ("2026-07-20", "800", "None", "0"), ("2026-07-01", "1400", "60.5", "30000")]
    facts = "| 2 | Maiden/SW | 2026-07-01 | Hawkesbury R1 | 1400m | Soft | 4 | - (-3.79L) | = |"
    assert [q["f"] for q in B.fill(runs, facts)] == [2, 1, 99]          # 8 月：有輸距冇名次 = 頭三以外
    assert B.STAT("Career", body) == (2, 1)


def test_missing_place_stays_missing(tmp_path):
    f = tmp_path / "x.md"; f.write_text(CARD); runs = B.horses(f)[1][1]
    assert B.fill(runs, "")[-1]["f"] is None and B.rate(0, 0) == 0 and B.rate(float("nan"), 0) != B.rate(float("nan"), 0)
