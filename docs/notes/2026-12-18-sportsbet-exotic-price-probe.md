# Sportsbet 定額組合探查（Opus，2026-12-18 09:50，只讀，冇登入、冇落注）
- 公開 GET `/apigw/sportsbook-racing/Sportsbook/Racing/Events/<eventId>/RacecardWithContext`（AU extractor 已用緊同一個 base）
  - `racecardEvent.srmExoticsConfig = {enabled, guaranteedPrice:true, availableExotics:{quinella,exacta,trifecta,firstFour}}`
  - `racecardEvent.srmExoticsMarketList`：4 個 market「Win」「Top 2」「Top 3」「Top 4」，每隻馬 selection 有 `prices[].winPrice`（固定價，L code）同 `powerPlayPricing`；`srmExoticsFixedOddsAvailable:true`。
    例：Canterbury R1 Sierra Echo Top2 1.20、Top3 1.05、Top4 1.02。
- 組合（Q／Exacta／Trifecta／F4）嘅固定價唔喺 racecard；前端揀咗組合後經 `handleSRMExoticsPrice(eventId, parts)` 叫報價 API（「Fixed Odds Exotics Guarantee」：中咗而 tote 派彩高就派高者）。endpoint 未確認，要喺 JS bundle 搵（字串 handleSRMExoticsPrice／isMultiPricerAPILoading／single-srme-price）。
- 建議 PR2b：(1) 封印時一齊記 Top2/Top3/Top4 固定價（每場一次、最早快照），用嚟同模型入位率／Q 機率比 EV；(2) 組合價：先由 bundle 搵 endpoint，只喺我哋 shadow 揀中嘅少數組合問價（每場 ≤3 次，節流），唔准落注、唔准登入。

## 組合報價 endpoint 已確認（Opus 12-18 15:05，只讀，唔登入、冇落注）
POST https://www.sportsbet.com.au/apigw/multi-pricer-racing/combinations/price/racing （冇 cookie 都 200）
body: {"classId":1,"legSort":<見下>,"priceType":"FixedOdds","eventExternalId":racecardEvent.externalId,
       "outcomesExternalIds":[{"marketExternalId":<srmExoticsMarketList 某 market 嘅 externalId>,"outcomeExternalId":<該 market selection externalId>}...]}
- Quinella legSort "QN"：兩條腿都用「Top 2」market（例 14/11 → 8.25，同網頁一致）
- Exacta legSort "SF"：第 1 名用「Win」、第 2 名用「Top 2」（例 14→11 = 14.75）
- Trifecta legSort "TC"：「Win」、「Top 2」、「Top 3」（例 14→11→2 = 55.0）
- （前端：Exacta boxed=CF、standout=OF；Quinella standout=OQ、boxed=CQ；Trifecta standout=OT、boxed=CT；First Four 未試）
回應：{"price":{"quotationId","minimumPrice":{numerator,denominator},"averagePrice","maximumPrice","expiresOnUtc"}} → 十進制＝1+num/den。
選項冇 runnerNumber → 用馬名對主盤馬號（同 Top N 一樣）。錯誤：ERR-MP-MAP-001 non-combinable（market 配錯）、ERR-VE。
