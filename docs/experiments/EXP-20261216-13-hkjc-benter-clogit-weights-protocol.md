# EXP-20261216-13：HKJC Benter offset 條件 logit（預先登記）

研究用途；不改引擎、不碰 holdout、不作 KEEP 決定。使用指定 2020/21–2023/24 dev 回放，SHA256 `2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc`，3,323 場；回放賽績線與 live 不同。回放來源 commit `5a8c77ab52d54921db7b2eee02b9e5c5e066b59c`，本 worktree `0770ef5790a081bd7b0f0f9fc6d7da5c6b138868`。

## 預定方法

- 現行 `MATRIX_WEIGHTS`：stability .2451、trainer_signal .3296、sectional .1285、race_shape .1925、horse_health .0344、trackwork 0、form_line .0699、class_advantage 0；distance_fit 是 centred dimension，不在 MATRIX_WEIGHTS，權重 0.02，不能誤當 budget 內權重。初出權重 stability .135、trainer_signal .30、race_shape .20、horse_health .1833、trackwork .015、class_advantage .1667。
- 主臂每匹 offset = raw − Σ現行矩陣權重×m；初出用初出權重並保持原始 raw；其他馬以候選權重加同一 offset。零改動逐匹重現 raw，最大絕對誤差須小於 1e-6，否則停止。賽績線、晨操保持原值，總權重固定等於現行 MATRIX_WEIGHTS 總和，權重非負；九維中 centred 欄原本不在該權重表，採零基準並納入候選 budget。
- 探索臂每個訓練窗以 f 最小二乘擬合 raw，offset_f = raw − 該窗預測；以訓練窗基準權重收縮，只改非初出馬；常數葉固定。若約束無可行解則明報，不能假裝成功。
- 同場 softmax 頭馬負對數似然＋λ‖w−w₀‖²，非負、固定總和，溫度為正；平頭冠軍從擬合剔除並報數。每季擴窗、季內每 20 賽日重擬，訓練只用嚴格較早賽日；首季只訓練。λ = 0、.01、.1、1，訓練窗內兩折時間前推選擇，同分取較大 λ。
- 沿用 harness 排名及 `race_metrics` 重算 picks 與指標；用原有 v5.2 全閘及 `market_ruler.py --platform hkjc --window dev` 報完整結果、CI、時間塊和權重。市場資料只准讀 dev。兩臂都是研究；探索臂的多重比較及非獨立性須揭示。

探索臂 f：Opus 12-16 延後，未睇任何結果；原因是共線，須另設計。
