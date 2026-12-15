# 自學 v2 P3 設計建議 — 單邊殘差 Score Test

**建議採用二元子組 score test，取代固定傾側作為 dev 初篩。** 保留原有假設語義、baseline、賽日分組及 LORD++ 帳目。預期明顯改善廣泛假設嘅功效，但兩鍵稀疏假設仍會受樣本量限制。

## 1. 預登記統計量

每場 \(r\)、每匹馬 \(i\)：

- \(p_{ri}=\mathrm{softmax}(b_tz_{ri})\)，沿用現有 baseline。
- \(x_{ri}=1[\text{condition 成立且 field 嚴格大於同場中位數}]\)。
- \(s=+1\) 對應 `model_under`，\(s=-1\) 對應 `model_over`。
- \(w_r\) 為實際頭馬，\(m_r=\sum_i p_{ri}x_{ri}\) 為模型預測子組勝率。

考慮單參數校準模型：

\[
q_{ri}(\gamma)=
\frac{p_{ri}\exp(s\gamma x_{ri})}
{\sum_jp_{rj}\exp(s\gamma x_{rj})}
\]

檢驗 \(H_0:\gamma\le0\)，對 \(H_1:\gamma>0\)。

直接取 \(\gamma=0\) 嘅 log-likelihood 導數：

\[
U_r=s(x_{rw_r}-m_r),\qquad
I_r=m_r(1-m_r)
\]

按賽日合併 \(U_d=\sum_{r\in d}U_r\)，統計量：

\[
T=\frac{\sum_d U_d}{\sqrt{\sum_d U_d^2}}
\]

**完全唔需要估 γ、揀倍數或者試多個門檻。** 檢驗量度模型有冇持續低估／高估指定子組。

暫時唔採用連續 field 版本，因為會改變原假設語義，亦引入尺度、極端值處理及非線性假設。

## 2. 點解功效會提高

設真實方向效應為 \(\gamma_*\)，舊固定傾側絕對 log 倍數為 \(c=|\log(1.10)|\) 或 \(|\log(0.90)|\)。

二階展開後，舊候選相對 baseline 嘅 log-likelihood 增益約為：

\[
cU-\tfrac12c^2I
\]

其中 \(U=\sum U_r,\ I=\sum I_r\)。

舊方法要先抵銷固定改動本身嘅損失。當真實效應接近固定倍數，舊方法嘅有效訊號約只剩一半。Score test 直接檢驗零點斜率，局部替代假設下可相當於約四倍樣本效率。

代價係正斜率未必足以令任何指定改動改善 log-loss，所以必須保留正式 A/B。

## 3. 現有 dev pack 功效估算

已唯讀重算 P2.5c 草稿及對應 `.p2g.dev.json`。經原有 walk-forward 後，AU 剩 3,488 場／90 日，HKJC 剩 3,133 場／332 日。

以實際子組預測機率計算 \(I\)。假設 \(\gamma_*=0.10\)，即子組相對勝算約增加 10.5%，與現有 leaf 同一數量級。騎師 leaf 按現行文件權重及場內分散度粗略換算，高低組 logit 差距中位數約 AU 0.20、HKJC 0.28。呢個係尺度參考，未證實剩餘校準誤差有咁大。

首個 LORD 門檻 \(\alpha=0.0125\)，獨立場次近似：

\[
Power_{new}\approx\Phi(\gamma_*\sqrt I-z_{1-\alpha})
\]

\[
Power_{old}\approx\Phi((\gamma_*-c/2)\sqrt I-z_{1-\alpha})
\]

以下係通過最低樣本規則嘅可估草稿中位數。

| 平台 | 條件鍵 | 草稿數 | I | 舊功效 | 新功效 |
|---|---:|---:|---:|---:|---:|
| AU | 0 | 2 | 743 | 18.9% | **68.6%** |
| AU | 1 | 8 | 63 | 3.2% | 7.4% |
| AU | 2 | 6 | 14 | 2.0% | 3.1% |
| HKJC | 0 | 7 | 661 | 17.0% | **63.0%** |
| HKJC | 1 | 21 | 321 | 9.0% | **32.7%** |
| HKJC | 2 | 18 | 41 | 2.7% | 5.5% |

若真實效應達 0.20，兩平台零鍵均約 99.8% 以上，HKJC 一鍵約 91%，AU 一鍵約 26%。

**以上係理論估算，未跑新檢驗 Monte Carlo。** 若賽日相關令方差增至 1.5 倍，零鍵功效會跌至 AU 49%、HKJC 44%。

## 4. Walk-forward 及 p 值

- 全部 frozen dev 按日期排序，沿用 `market_ruler` 首 20 日 warm-up、每 7 個賽日 refit，訓練只用嚴格較早日期。
- 同日所有場共用事前凍結嘅 \(b_t\)。缺失欄位、無變異子組唔貢獻資訊，分別記錄原因。
- 按賽日做 wild score bootstrap。每次為每個賽日獨立抽 Rademacher 符號 \(\epsilon_d=\pm1\)，計 \(T^*=\sum\epsilon_dU_d/\sqrt{\sum U_d^2}\)。
- 單邊 \(p=(1+\#\{T^*\ge T\})/(B+1)\)。固定 seed，建議 \(B=\max(9999,\lceil10/\alpha_t\rceil)\)，分批運算。資源不足記 `alpha_below_resolution`，唔作判決。

日分數獨立且對稱時有有限樣本依據，其他情況依賴漸近近似。Walk-forward 估計誤差、日間相關、稀疏偏態都要用模擬驗證。[Score sign-flipping 方法](https://academic.oup.com/jrsssb/article/82/3/841/7056031)

共用 dev、重疊子組、依資料產生假設，均未保證條件 super-uniformity。沿用現有方法文件限制，**LORD++ 只屬近似 FDR 控制，唔宣稱保證 5%。** [LORD++ 理論條件](https://bioconductor.posit.co/packages/devel/bioc/vignettes/onlineFDR/inst/doc/theory.html)

## 5. 判決偽代碼

```python
alpha = lord.next_alpha(state)
p0 = walk_forward_probabilities(all_dev)
design = frozen_subgroups(p0, proposal)

if design.days < 20 or design.runners < 100:
    return underpowered_without_advance()

I = sum(m * (1 - m) for m in design.mass)
power = normal_cdf(0.10 * sqrt(I) - z(1 - alpha))

if power < 0.50:
    return underpowered_without_advance()

U_day = signed_daily_score(design, winners)
p = wild_score_pvalue(U_day, alpha, frozen_seed)
return lord.advance(state, proposal=proposal,
                    power_at_dev=power, p_value=p)
```

保留原有 50% 功效門檻。0.10 只用於事前功效規劃，唔參與觀察統計量。功效假設、排序及 eligibility 必須預先凍結。

## 6. 遷移及驗證

新 RULE 建議 `racing_dev_score_v1`。舊固定傾側預登記照原規則完成及記帳，唔重判、唔重置 wealth、唔利用版本號繞過 fingerprint。新規則只接受新預登記。

實作前測試：

1. 合成資料驗證零效應、正反方向、日期穿越、同日結果隔離及重複指紋。
2. 按真實 pack 結構模擬 \(\gamma=0,\pm0.05,\pm0.10,\pm0.20\)，每次重新 walk-forward，加入日內相關及跨日漂移，核對實際 Type I error 同功效。
3. 驗證 19／20 日、99／100 馬次邊界，以及 P2.5c 三場三馬次卻出現 0.755 功效嘅案例必須被截停。

**總指揮要留意 LORD 衰減。** 無發現時第三條 \(\alpha\) 已跌至 0.00208，0.10 效應要 \(I\approx821\) 先達 50% 功效，超出現有零鍵草稿。建議另行審議 alpha 分配設計，今次唔同步改門檻。

`dev_supported` 只排隊做 AU log-loss v2／HKJC replay v5.2＋市場尺正式 A/B。全程未接觸 holdout、未改檔、未作 KEEP／REJECT。

## Opus 拍板（2026-12-15）

接受 `racing_dev_score_v1`：二元子組單邊 score test、賽日 wild sign-flip bootstrap、功效規劃 γ*=0.10、保留 50%／最低樣本門檻。舊固定傾側照原規則記帳唔重判。LORD α 衰減問題另案審議，今次唔改。

## Monte Carlo 驗證（Opus 2026-12-15，Colab，只用 HKJC dev pack）

結構：真 HKJC dev pack（352 日、3,323 場）；每日共同衝擊 sd 0.12 ＋ AR(1) 漂移（0.8，創新 sd 0.04）；
傾斜加喺同 fitted ability 獨立嘅 `raw` 欄位（第一版加喺 ability>中位數，會被 walk-forward 斜率食咗，量唔到 power，已棄）。
α = 0.0125，平均 information ≈ 764。

| γ | 中／次數 | 實測 | 理論（獨立） |
|---|---|---|---|
| 0 | 5/300 | 1.67% ± 0.74% | 1.25% |
| +0.05 | 15/100 | 15% | 19.5% |
| +0.10 | 67/100 | 67% | 69.9% |
| +0.20 | 100/100 | 100% | 99.95% |
| −0.05／−0.10／−0.20 | 0/100 | 0% | ≈0 |

判斷：錯判率喺 MC 誤差內（二項 P(X≥5 | n=300, p=0.0125) ≈ 0.32），日內相關＋序列相關下冇膨脹；
power 貼近理論公式 Φ(γ√I − z)，所以 preflight power 可以照用。結果檔：外置碟
`scratch/learning-v2-p25c/mc-hkjc/results-{A,B}.json`。
