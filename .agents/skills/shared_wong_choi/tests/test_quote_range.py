import pytest

import kelvin_decisions as k


@pytest.mark.parametrize('quote,n,ok', [
    ('D21 to D23 ok', 21, True), ('D21 to D23 ok', 22, True), ('D21 to D23 ok', 23, True),
    ('D21-D23 得', 22, True), ('D21 至 D23', 22, True), ('d21 TO d23', 23, True),
    ('D21 to D23 ok', 24, False), ('D21 to D23 ok', 20, False),
    ('D23 to D21', 22, False),                       # 倒轉
    ('D21 或者 D23', 22, False), ('D21 同 D23', 22, False),
    ('D21 同 D23', 21, True), ('D21 to 23', 22, False),   # 一邊冇 D 編號
    ('D1 to D20', 10, True), ('D1 to D21', 10, False),    # 20 個上限
    ('ok', 22, False),
])
def test_quote_names(quote, n, ok):
    assert k.quote_names(quote, n) is ok
