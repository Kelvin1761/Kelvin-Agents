# Stage 0b：賽前／賽果資料差異及 AU dev 鍵（未完成）

本目錄為診斷，**不是可訓練資料、不是模型評估或模型效果結論**。輸出只包含 AU dev 鍵、dev 原文 token 的統計，以及 HKJC terminal 原始資料差異。未計 terminal 模型表現；沒有輸出 holdout 鍵、特徵、人口統計或指標。未執行 holdout 評估。

## HKJC 資料差異

讀 HK_Racing 已完賽、2026-09-06 至 2026-12-06 的 26 個賽日；`unified_reflector_core.select_prerace_snapshot` 經 `wongchoi_paths.prediction_snapshot_dir` 選第一場開跑前最新封存，檢查卡及 Logic 均列於 manifest 並核對 SHA-256，然後以馬號及馬名、如雙方有烙號則連烙號配對當日賽果。第一場時間由當前排位表讀，不能獨立證明歷史時間未改。明細及時間戳在 `hk_coverage.csv`；`hk_summary.json` 為分佈。沒有遇到無結果、快照離線、無合資格快照、雜湊不符或身份衝突的賽日／場次。

256 場；3,194 條卡上馬匹、3,167 條實際結果匹配；23/256 場（8.98%）名單不同，27/3,194 卡上馬（0.85%）不在實際出賽名單，賽果馬不在卡為 0。這是名單差異，退出原因或時間尚未核對公告，不能斷言全為臨場退出。

實際負磅減卡上負磅（磅）：−10:29、−7:223、−6:1、−3:87、−2:315、−1:8、0:2435、+1:43、+2:26；非零 732/3167（23.11%）。可能涉及見習減磅、換騎或超磅等，未逐項核因。賽果記載檔號減原卡檔：−1:14、0:3153。若假設退出後實際閘位緊密排列，以「原檔減較內側卡上未出賽馬數」估算相對位置：−2:10、−1:108、0:3049；此為**推算**，不是實測實際閘位。賽果檔位多數保留原編號，不能把它直接當緊密重排後的閘位。

**判斷**：以賽後實際出賽名單與負磅代替賽前資料，不足以視為已驗證可接受的無差近似；差異頻率只是資料量度，不能據此判模型效果或通過門檻。後續應先定固定截點、查官方退出／換騎／減磅公告、分離原編號及有效閘位；在合約 dev 上預先註冊比較同一馬群的原卡、退出剔除、原卡負磅／實磅與原檔／緊密排位情境，按賽日分組並分別檢查受影響場次；terminal 不能用來挑選情境、調參或計模型表現。實際閘位還要先確認閘機及補位規則。

## AU 固定 BASE 的純鍵 dev 白名單

來源 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-debut-trainer-20261124/BASE.json`，SHA-256 `86c01ecbe46172ccbf295f8cca11b80b26399752a17073821722f2818c5b7179`。`au_eval.date_partitions` 對這份 BASE 所有唯一日期按時間排序，最後 ceil(15%) 日期整日留出；本次 dev 150 日、3,818 場，最後日期含 2026-10-27。`au_base_dev_keys.csv` 只有日期、場地、場次及原 meeting 名稱；碰到其他 BASE 必須重新切分，不能沿用。

`au_clean_eligible_base_dev_keys.csv` 是同一 BASE dev **交集** `au_logloss_ruler.eligible`：日期 ≥ 2026-08-05、賽果有頭馬及至少三匹前三，3,015 場；未動用 dev 以外的結果。這是保守交集，**不是聲稱 clean-only 語料獨立切 15% 後的完整 dev**：後者在此不以 holdout 賽果推算。BASE 另有 2025-08 起較舊資料，舊資料可作對照診斷，但不能作合約要求的乾淨 fit。合約指出 AU 舊時賽前輸入難重建，且 2026-08-05 前檔位偏差矩陣由完整賽果重建、含未來資訊；乾淨窗亦不自動證明每欄 PIT、身份或授權。不要用舊 raw 對模型 fit 作白名單擴張。

## AU 填充率：部分完成，非完整 v2 §3 審計

白名單 3,818/3,818 場找到 Racecard 及 Formguide。正則量 48,544 個卡上條目（包括退出及沒有詳細 Formguide 的馬），`au_field_coverage.csv` 逐項列 all_base_dev、clean_eligible_dev 和 older_or_ineligible_dev；`au_race_coverage.csv` 場級。`present` 為上一輪 stage0 原型 regex 擷取到非空 token，並非已驗值、身份一致、模型讀到、截點可用、授權或五層 PIT 覆蓋；`0` 仗／0% 並非缺值。舊格式與 regex 不合會變假缺漏，尤其舊式歷史行，不能將其 0% 解釋為來源沒有數據。分母不等於實際出賽馬，不能解讀為合資格訓練列。

全 dev 例如：卡中檔位 38,842/48,544（80.01%）、評分 27,224/48,544（56.08%）；Formguide 父系 36,738/48,544（75.68%）、出生 27,759/48,544（57.18%）；正則找到日期早於賽日且含數字名次的非試閘舊仗 21,611/48,544（44.52%，舊格式未適配）；場級 track 3,765/3,818（98.61%）、weather 756/3,818（19.80%）、rail 802/3,818（21.01%）。場地資料只量卡上字串，不代表其他來源沒有。

**尚欠**：未找到完整 v2 §3 原始清單，只依 stage0 README 來源家族及其既有 regex 量 Sportsbet 卡／Formguide。未量獨立 Racing Australia、Racenet、Punters、TAB、州分段、董事／獸醫／晨操、BOM／幾何、早價／Betfair 等，也未對每欄逐項完成「來源→parser→Facts→現役入分／shadow／展示」及權重核對，更未量身份、截點、授權、可入模。不能說「全 v2 欄位填充率已量」或宣稱未量欄為 0。需要總指揮提供／定位 v2 原文、確認白名單用途及乾淨窗切分後續邊界，完成 source-by-source 映射、舊格式修正、PIT／身份核對及獨立覆核。沒有修改引擎、config、排程或評估合約。

## 重跑

從 repo 根目錄、資料根及外置碟可讀時：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/racing_full/stage0b/hk.py > /private/tmp/racing-stage0b/hk_summary.json
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/racing_full/stage0b/au.py > /private/tmp/racing-stage0b/au_summary.json
```

先建立 `/private/tmp/racing-stage0b`。腳本輸出到該目錄，不改資料根；AU 腳本載入 stage0 原型的解析函式但不執行其主程式。目錄內 CSV 是本次固定結果；重跑覆寫 tmp，不會自動覆寫此目錄。以上為受限診斷，未跑 `./檢查.sh`（用戶明確禁止）。

核對：兩份 AU 純鍵的 `(date, venue, race)` 均無重複；AU 腳本重跑後兩份白名單、兩份 coverage 與缺卡清單 SHA-256 均與本目錄相同。兩個腳本均經 Python AST 語法解析；這些核對不等於 PIT、身份或入分覆核。
