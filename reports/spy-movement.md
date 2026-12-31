# SPY 高波動後，20 個交易日的漲跌有多大？

[操作圖表](https://wenyuchiou.github.io/moodring/tw.html?market=us#risk-moves) · [English dashboard](https://wenyuchiou.github.io/moodring/index.html?market=us#risk-moves) · [24 列統計](spy-movement.csv)

**過去波動大，接下來大漲或大跌都較常見。這個差距沒有穩定地指出方向。** SPY 在高波動組有 785 次期末漲跌至少 5%，其中上漲 516 次，下跌 269 次。只盯著高波動組，還會錯過另外 874 次大幅漲跌。

|從次一收盤起算 20 個交易日|過去 20 日年化波動率 >20%|過去 20 日年化波動率 ≤20%|
|---|---:|---:|
|期末漲跌至少 5%|785 / 1,860（42.2%）|874 / 5,588（15.6%）|
|期間年化波動率 >20%|1,108 / 1,860（59.6%）|752 / 5,588（13.5%）|

不論漲跌，期末絕對變動達到 5% 才計一次。途中曾經大幅下跌、最後又回到起點附近，這種情形可能只落在第二列。年化 20% 不表示一個月會虧 20%。

- **漏掉多少**　所有大幅漲跌中，874 / (785 + 874) 在另一組，占 52.7%。
- **有多少沒發生**　高波動組有 1,075 / 1,860 次期末漲跌不到 5%，占 57.8%。
- **有多少次獨立交易**　表裡的 7,448 個觀察日有重疊。相鄰兩個持有期共享 19 個交易日的變化，不能當作獨立試驗。

## 哪些時候不成立

剔除觀察日或結束日在 2008 或 2020 年的期間，第一列是 41.2% 和 15.0%。晚一個交易日拿到行情，全期間是 42.6% 和 15.5%。不同起始日、不同年代的結果仍會改變。

1997 至 2025 年有 20 個完整年度符合比較條件。每年只看當年觀察、當年結束的樣本，兩組和事件發生、未發生四項各至少 5 筆。第一列有 16 年是高波動組較常見，例外是 1999、2001、2022、2024 年。第二列有 15 年同方向，例外是 1997、1999、2019、2022、2024 年。

依 252 個交易日為一段的循環區塊重抽 20,000 次，兩組差距的一般 95% 分位區間，第一列為 20.3 至 32.6 個百分點，第二列為 33.1 至 57.2 個百分點。這兩個區間沒有針對多次比較調整。研究比較過多個標的與規則，初次保守計算未能確認所有必要條件，之後用同批歷史資料補做數值檢查。這張圖只列能回頭核對的歷史比率。未觀察到一個能穩定判斷下跌、跌幅達 5% 或改善所有決策對照的規則。沒有更動熱度分數、報酬預測或前瞻紀錄。

## 如何重算

1. 使用 SPY 美元調整收盤價，含配息調整。歷史行情取自 Yahoo Finance，按紐約交易日排列，兩段舊資料交界核對了 82 個原始收盤。以 1997-01-02 至 2026-08-11 各交易日為觀察日 t，最晚結果為 2026-09-10。這是固定版本，後續價格修訂可能影響重算。
2. 日對數報酬為相鄰兩個調整收盤價比值的自然對數。回看截至 t 的 20 個日對數報酬，平方取平均、乘 252 後開根號。嚴格大於 0.20 才列入高波動組。圖用當天的資料（lag 0）。延遲檢查改用截至 t−1 的資料（lag 1），進場日維持原定日期。
3. 起點是第 t+1 日收盤，終點是第 t+21 日收盤。第一列（movement）以終點除起點減一，取絕對值，等於 5% 也算。第二列（stress）只用這 20 個日對數報酬重算年化波動率。按期間篩選時，觀察日和結束日都須落在選定範圍內。
4. CSV 每列的 high 和 other 分別為兩組。n 是觀察數，events 是符合條件的次數，nonevents 是未達條件的次數。up 和 down 僅分解第一列，第二列留白。分期有重疊，不能加總。舊版[離中位數的距離](protection-data.md)使用另一種分組方式。

## Reading the chart

SPY moved at least 5% in either direction in 42.2% of high-volatility windows and 15.6% of the remaining windows. More than half of all such moves began in the second group. The groups use annualized root mean square log returns over the prior 20 sessions, with a 20% cutoff. Each outcome runs from the next close to the close 20 sessions later. The second row measures realized volatility over that interval. The windows overlap, and the last one ends on September 10, 2026. These historical frequencies do not predict the direction of the next move.
