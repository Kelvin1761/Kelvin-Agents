# PR-B caller 舊→新馬位值

以下以 HEAD 相對 HEAD^ 的程式行為列代表性變化；`None` 代表未知，並非零。並非語料頻率統計。

| caller | 輸入 | 舊 | 新 |
|---|---|---:|---:|
| `_margin_to_float` | 短馬頭位 | 0.05 | 0.1 |
| `_margin_to_float` | 頭位 | 0.1 | 0.2 |
| `_margin_to_float` | 鼻／短頭／頭／半 | None | 0.05／0.1／0.2／0.5 |
| `_margin_to_float` | 1又1/4馬位 | None | 1.25 |
| `_margin_to_float` | 1-abc | 1.0 | None |
| `_parse_margin_length` | 頭位／短馬頭位／多個馬位 | None | 0.2／0.1／8.0 |
| `_parse_margin_length` | 1/3 | 0.0 | 0.333… |
| `margin_behind` 內 `tok` | 1/0 | 0.0 | None |
| `parse_margin_cn` | 頭位／鼻位 | None | 0.2／0.05 |
| `parse_margin_cn` | 2馬位、1又1/4馬位 | 2.0、1.25 | 2.0、1.25 |
| `parse_margin_cn` | 1又2馬位 | 3.0 | None |
| `parse_margin`（horse profile） | 頭位／多個馬位／1.25 | None | 0.2／8.0／1.25 |
| `_distance_v2_parse_margin` | 空值 | None | None |
| `_distance_v2_parse_margin` | 短馬頭位／多個馬位 | None | 0.1／8.0 |
| `compute_margin_trend` | `margin_numeric` 缺失、`margin_raw=頭位` | 不計該仗 | 以 0.2 計該仗 |

以上只列變動及例子；破損分母舊 caller 部分會拋錯，新解析器回 None。實際評分影響要靠 dev 回放，不可從表推斷。
