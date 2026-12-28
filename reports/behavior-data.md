# 部位、選擇權與收盤行為能幫助交易嗎？

**台股、美股這批情緒訊號都沒有通過交易檢驗。** 90 項比較有 35 項的平均誤差變小，沒有一項的改善同時通過兩種區塊長度的多重比較校正。扣除交易成本後也沒有策略通過全部基準。網站把近期讀數和歷史檢驗分開，價格熱度的計算維持原樣。

[試用台股](https://wenyuchiou.github.io/moodring/tw.html?market=tw#news-study) · [試用美股](https://wenyuchiou.github.io/moodring/tw.html?market=us#news-study) · [另看未來波動](protection-data.md) · [預先寫下的規則](behavior-protocol.md) · [完整結果](behavior-study.json)

## 先看三組實際比較

報酬指下一個交易日收盤到 20 個交易日後的報酬。平均絕對誤差（MAE）的單位是百分點，愈低愈準。每一列的模型用同一批日期比較。歷史中位數只使用訓練期內已到期的報酬。

| 市場和新增資料 | 重疊區間 | 歷史中位數 MAE | 對照 MAE | 加入後 MAE | 誤差改善 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 台股小台淨部位 | 1,056 | 4.781 | 4.858 | 4.865 | −0.007 |
| 台股賣權成交與未平倉占比差 | 1,056 | 4.788 | 4.860 | 4.851 | +0.008 |
| 美股等權重相對強弱 | 1,086 | 3.232 | 3.340 | 3.317 | +0.023 |

小數取位前計算差值。台股賣權的對照已含賣權成交占比，其他兩列的對照是[八項價格條件](stress-protocol.md)。台股賣權差在 2022、2023 年增加誤差。美股等權重在 2022 至 2024 年增加誤差，到 2025、2026 年才有改善。取 84 個平日為一個區塊，兩者校正後的 95% 改善區間分別為 −0.089 至 +0.097 和 −0.086 至 +0.142 個百分點。

**風險警示容易誤判。** 以小台部位估計台股未來 20 個交易日內任一收盤比進場低至少 5% 的機率。Brier 誤差從 0.1714 降至 0.1701，校正後改善區間為 −0.0044 至 +0.0065。以 25% 為警示門檻，192 次警示只命中 39 次，誤報 153 次，另漏報 185 次。224 個下跌區間去除重疊後只剩 18 個。跌幅達 10% 的非重疊區間在台股只有 6 個，美股只有 4 個。

## 扣除成本後

以下使用 0.30% 的單次來回成本。每個區間按預測期末報酬是否超過成本決定持有 ETF 或現金。表內是各起點下的平均每期淨報酬，再對 21 個起點等權平均，包含未進場的零報酬。最後一欄比較期末複利財富。

| ETF 與訊號 | 加入後 | 對照 | 每期都進場 | 勝過持續持有的起點 |
| --- | ---: | ---: | ---: | ---: |
| 0050 小台淨部位 | 1.78% | 2.02% | 2.41% | 0 / 21 |
| 0050 賣權落差 | 2.21% | 2.25% | 2.41% | 0 / 21 |
| SPY 等權重相對強弱 | 0.90% | 0.82% | 0.98% | 0 / 21 |

每期進出會反覆支付成本。持續持有從各起點第一次進場到最後一次到期，只付一次來回成本。21 個起點共用行情，並非 21 筆獨立交易。費率是假設值，試算未另計匯率、稅負或現金利息。

### 0050 的除息與停牌怎麼算？

網站和上表預設使用[複核後的結果](behavior-0050.json)。[原研究](behavior-study.json)每組略過 12 期。2024 年 1 月 15 日行情檔的成交量為零，[證交所成交紀錄](https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date=20240101&stockNo=0050&response=json)顯示當天有成交，因而找回一個進場和一個出場區間。另依證交所與 FinMind 的資料，修正 [2022 年 8 月 22 日](https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date=20220801&stockNo=0050&response=json)與 [2024 年 3 月 29 日](https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date=20240301&stockNo=0050&response=json)的收盤價。

**2022 年 8 月 2 日沒有再除息。** [證交所收盤紀錄](https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date=20220801&stockNo=0050&response=json)顯示 0050 從 117.65 元跌至 115.55 元，跌幅 1.785%。行情商的還原價另計了每單位 0.23 元，跌幅只剩 1.593%。[元大公告](https://www.yuanta.com/TW/News-and-Media/Press-Releases/Detail?id=97c25a08-7569-4dda-90f6-5328ac803131)和[證交所配息表](https://www.twse.com.tw/zh/ETFortune/dividendList?stkNo=0050&startDate=2016&endDate=2026)記載的除息日為 7 月 18 日，每單位 1.80 元。

本次以原始收盤和 [21 筆配息](0050-distributions.json)重算。和[上次複核](https://github.com/WenyuChiou/moodring/blob/f4912bf31f11edc38613e8214ff2dff0130952c9/reports/behavior-0050.json)相比，144 組費率與停牌情境中有 133 組的模型平均淨報酬在小數第六位以上有差異，最大相差 0.003991 個百分點。每一組勝過持續持有的起點數都沒變。

[分割停牌](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf)發生在 2025 年 6 月 11 日至 17 日。5 個交易日沒有成交價，影響 5 個進場和 5 個出場區間。以小台部位、0.30% 成本為例，兩種假設都沒改變結論。

| 停牌處理 | 期數 | 加入後 | 對照 | 每期都進場 |
| --- | ---: | ---: | ---: | ---: |
| 略過停牌 | 1,046 | 1.780% | 2.023% | 2.406% |
| 復牌再賣 | 1,056 | 1.783% | 2.026% | 2.404% |
| 原始資料 | 1,044 | 1.788% | 2.032% | 2.407% |

略過停牌方便在相同天數下比較。若當時已持有部位，不能預先跳過該期。選「復牌再賣」時，無法進場就保留現金，原訂賣出日遇停牌則改用 6 月 18 日收盤價，實際持有可能超過 20 個交易日。這三種試算共用同一組預測。24 組台股檢驗各測 3 種費率，修正前後勝過持續持有的起點數皆相同。

網站可切換來回成本 0.10% 和 0.30%，0050 另有 0.60%。台股可切換 0050 和美國掛牌 EWT。其餘市場採 SPY、EWJ、EWY、EZU。美國上市 ETF 取當地端點當天或之後的第一個美國收盤，報酬以美元計。標的、幣別和交易時段的差異都會影響結果。反向與槓桿 ETF 在本研究只提供成交資訊。

## 哪些資料值得看？

儀表板上的 0 至 99 是近期讀數超過幾個歷史百分位切點。每條序列固定使用下表的有效資料，最晚到 2026 年 9 月 10 日。數字代表相對位置，不能當作上漲機率。近期讀數不會隨走勢圖的游標日期改變。

| 資料 | 可用觀測 | 如何解讀 |
| --- | ---: | --- |
| 小台 MTX | 2,605 日 | 三大法人以外的淨多單占未平倉比。這群交易人還包括非個人帳戶。 |
| 台指 TXO | 2,605 日 | 賣權成交占比減去賣權未平倉占比，衡量當日交易與留倉的落差。 |
| 00632R 與 00631L | 2,584 日 | 反向 ETF 占兩檔五日成交金額的比例。成交金額無法辨認資金淨流向。 |
| 融資償還 | 2,601 日 | 融資賣出與現金償還占五日融資活動金額的比率。無法辨認追繳。 |
| VIX9D / VIX3M、VVIX | 各 2,687 日 | 比較短長天期隱含波動，或衡量 VIX 本身的波動。兩組對照均含 VIX。 |
| RSP 相對 SPY | 2,667 日 | 等權重減市值加權的 20 日對數報酬差。產業和規模也會影響差值。 |
| E-mini S&P 500 | 527 期 | 未達 CFTC 申報門檻的淨多單占比。不能據此辨認純散戶。 |
| 五檔美國 ETF | 各 2,683 日 | 收盤在當日高低之間的位置，按五日成交金額加權。屬美國時段的觀察。 |
| HYG 相對 IEF | 2,667 日 | 美國高收益債減中期國債的 20 日對數報酬差，混合信用和利率風險。 |

**小台多了 590 天，預測有變準嗎？** 原本一次查詢回傳的法人部位只從 2018 年 6 月 5 日開始。分四段重新取得，日期回到 2016 年 1 月 4 日。每段逐日核對三大法人多空口數，重疊期間必須完全相符。共核對 7,815 組，[新版百分位](mini-reference.json)涵蓋 2,605 日。同一筆 2026 年 12 月 28 日讀數，在舊表排 85，新表排 87。

原研究表格保留當時的 2,015 日資料。補齊後，首季可訓練筆數從 908 增至 1,226。在相同 1,056 個測試區間，小台模型的報酬 MAE 從 4.8651 變成 4.8657 個百分點，高於同批價格模型的 4.8556。這次修正改善歷史覆蓋，沒有提升報酬預測力。

**反向 ETF 為什麼少了 21 天？** 起初 4 日還算不出五日比例。[00632R 暫停交易](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d69236c2e30193006d701d0397.pdf)影響 2024 年 12 月 4 日至 16 日的 9 個視窗，[00631L 暫停交易](https://wwwc.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d69c37647f019c994d0e2700d1.pdf)影響 2026 年 3 月 25 日至 4 月 7 日的 8 個視窗。這些日期全留空。

另測了當地股市上漲、ETF 收弱且信用轉弱同時發生的情境。有正值的訊號日，台股 69 日、美股 29 日。兩地對報酬誤差的改善均不到 0.0001 個百分點。日、韓、歐股的收盤強度對報酬 MAE 分別改善 −0.008、+0.009、+0.007 個百分點，沒有一項通過檢驗。這些海外 ETF 無法代表當地所有投資人。

用價格波動縮放歷史報酬路徑，台股和美股的報酬 MAE 相對價格對照分別改善 0.169、0.146 個百分點。較早的 2008–15 年測試也有改善，但近期校正區間仍跨零，0.30% 成本下兩地各有 0 / 21 個起點勝過持續持有。這組比較只用了價格。

## 資料時點和缺口

* 台股使用[期交所未平倉統計規則](https://www.taifex.com.tw/chinese/3/7_12_help.htm)、[交割月份調整公告](https://www.taifex.com.tw/cht/6/inforDetail?idx=1884&thetype=1)和[選擇權成交與未平倉量](https://www.taifex.com.tw/cht/3/pcRatioExcel)。結算當天保留已到期契約的成交量，但從盤後未平倉量剔除。修正影響 428 日，三項小台檢驗已重算。按契約彙整 19 日共 119,820 筆選擇權紀錄，均能與期交所當日總量對上。
* 兩項台指選擇權讀數都以最近已完成的交易日為準。期交所買賣權比尚未更新時，先核對 FinMind 的日夜盤契約與買賣權配對。若[期交所契約日報](https://openapi.taifex.com.tw/v1/DailyMarketReportOpt)已到當日，逐筆核對日期、到期別、履約價、時段、權別、成交量與未平倉量。若日報只慢一個交易日，改用當日的期交所買賣權比報表，分別核對買權和賣權的成交量與未平倉量。四個總數須完全相同。這個方法能驗證兩個讀數所需的總量，無法證明每一個履約價都齊全。同日日報有衝突、日期混雜或無法核對時，停用當次備援。
* [證交所融資資料](https://www.twse.com.tw/exchangeReport/MI_MARGN?response=html&selectType=MS)、[槓桿及反向 ETF](https://www.twse.com.tw/zh/products/securities/etf/products/li.html)與 [FinMind](https://finmind.github.io/tutor/TaiwanMarket/Derivative/) 互補。四項台股近期指標另以對應的第二來源核對。缺少預定交易日或滾動視窗不完整時保留空值。補入有交易紀錄的 8 個台股週六，早期另有 15 個。日本 2018 年 7 月 16 日為海之日，移除無成交的重複價。
* 美股資料取自 [Cboe](https://www.cboe.com/tradable_products/vix/term_structure)、[等權重 ETF](https://www.invesco.com/us/en/financial-products/etfs/invesco-sp-500-equal-weight-etf.html)、Yahoo Finance 和 [CFTC TFF 期貨報告](https://publicreporting.cftc.gov/Commitments-of-Traders/TFF-Futures-Only/gpe5-46if)。依[2019 年補發時程](https://www.cftc.gov/PressRoom/PressReleases/7864-19)及[歷年延遲公告](https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalSpecialAnnouncements/index.htm)排除 31 期。歷史週報延後 7 個日曆日使用，額外延遲 5 個交易日後只剩 118 個可比日期。現行收集器按實際報告日期讀取，可接受[每週兩次的更新](https://www.cftc.gov/PressRoom/PressReleases/9336-26)。
* 當 [Cboe 日檔](https://www.cboe.com/tradable-products/vix/vix-historical-data)慢一個交易日，VIX9D／VIX3M 和 VVIX 可暫列 Yahoo Finance 的當日收盤百分位。僅限正常收盤 45 分鐘後至紐約當日結束。前 252 個交易日須逐日吻合，當日已有官方值的指數也須吻合。兩個天期一起查，缺值或衝突便隱藏。核對歷史檔時，前一年吻合仍曾出現隔天差異。後續取得官方值另存確認或更正。暫列讀數只供觀察，從不進入熱度、模型、回測或交易決策。一般 VIX 繼續只採 Cboe 日檔。
* 五市場每日檢查 57 條序列，包括先前的[投資人資料](investor-data.md)與[新聞](signals-data.md)。每條按自身頻率判斷時效，月報、季報和美國時段資料各有日期。首筆實收和修訂保存在不同紀錄。新增 14 項只公開日期、檢查時間、相對位置與必要的暫列標記。檢查超過 36 小時或資料期距今超過 7 日便隱藏，CFTC 的期距上限為 10 日。失效資料不當作中性。
* 從 2022 年 4 月起每季重新估計，只看季初前已到期的結果。外部資料至少延後至下一日，再測額外一個當地交易日的延遲。這是歷史可用日期假設，無法還原所有首發版本。共同測試期曾用於其他研究。2026 年 9 月 11 日以後的價格保留給前瞻檢驗。
* 改善量是對照誤差減去候選誤差。保留日曆缺口，配對循環區塊取 42 和 84 個平日，各抽 100,000 次。以先前 222 項加本輪 90 項校正。新一輪[波動檢驗](protection-data.md)另把分母提高到 342。極端分位數有模擬誤差。

## 重現

保留合規取得的原始資料及檔案雜湊。價格目錄使用 `tw-study.csv` 等五個既有指數檔，成交目錄使用 `trade-SPY.csv` 等五個 ETF 檔。輸入目錄的日期欄為 `date`，包含 `tw.csv`、`us.csv`、`small.csv`、五份 `市場代碼-etf.csv`、`0050.csv` 和兩份 `early-市場代碼.csv`。欄位、日曆和檢查見 [behavior_inputs.py](../scripts/behavior_inputs.py)。原始價格、逐日持倉及受限新聞不隨網站散布。

驗證小台百分位時，將 [FinMind MTX 查詢](https://api.finmindtrade.com/api/v4/data?dataset=TaiwanFuturesInstitutionalInvestors&data_id=MTX&start_date=2016-01-01&end_date=2018-12-31)的原始回應依 `資料集-起日-迄日.json` 存在 `SOURCES`。兩個資料集各四段，檔名和 SHA-256 見[新版百分位](mini-reference.json)。執行 `python -m scripts.replay_mini SOURCES` 核對原始檔與新舊兩組切點。[舊版輸入程式](https://github.com/WenyuChiou/moodring/blob/3857772d779555f1648921f2f5f22e1f9ff57a50/scripts/behavior_inputs.py)配合原快照可重現原研究。重算新版時，另存一份輸入目錄，只替換 `tw.csv` 的 `mini` 欄位，沿用下方台股命令及獨立輸出目錄。

```bash
# 分別執行 tw、us、jp、kr、eu
python -m scripts.study_behavior tw PRICES TRADES INPUTS OUT/tw.json AUDIT
# 分別執行 tw、us
python -m scripts.study_behavior tw PRICES TRADES INPUTS OUT/tw-early.json AUDIT --early
python -m scripts.assemble_behavior OUT INPUTS OUT/behavior-study.json
```

亂數種子 20261227。五市場及兩段早期資料合計核對 200,856 筆含延遲的配對預測。所有成本情境合計核對 255,489 筆可用 ETF 區間，含重複日期。下載檔 `v1.json` 的 `public_validation.behavior` 是固定研究摘要，`behavior_observations` 保存當期相對位置。

0050 的複核另存。2,605 個交易日中保留 2,587 日原價、補回 11 日、修正 2 日，另外 5 日停牌維持空白。逐月核對 2016 年 1 月至 2026 年 9 月 10 日的 129 份[證交所成交紀錄](https://www.twse.com.tw/zh/trading/historical/stock-day.html)。2,600 個成交日的成交量、金額與開高低收都和 FinMind 相符。2025 年 6 月 18 日分割復牌前的價格與每單位配息同除以四，之後沿用原單位。以 100 為起點，每個有成交的交易日乘以當天收盤除以前一成交日收盤扣掉當天配息的比值。這是還原價試算，未模擬稅負及現金入帳時間。

持有原始稽核檔與核價檔時，以 `python -m scripts.replay_0050 VERIFIED.csv AUDIT` 驗證[三種試算](../scripts/replay_0050.py)。核價檔按交易日排序，`date` 為日期，`close` 為分割前後各自的原始收盤，`initial_adjusted` 為補入 11 日後的還原收盤，`adjusted` 再修正兩個收盤，`source` 標記原價、補價、修正或停牌。這兩個還原價欄位保留原版與第一次校價的驗證依據，本次還原價僅取 `close` 和獨立配息表。精確比對需要同一批輸入檔，雜湊以 LF 計算。下載檔中 `etf` 保留原試算，台股的 `replay.rates` 列出 `skip` 與 `resume` 的複核數字。
