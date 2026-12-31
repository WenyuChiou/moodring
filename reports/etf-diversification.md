# ETF 分散試算

同樣是五檔 ETF，如果漲跌經常同步，分散後的波動會比按檔數推算的更高。[試算](https://wenyuchiou.github.io/moodring/tw.html?market=tw#mix)把每一檔的年化波動率都設為 20%，讓你單獨看相關性改變的影響。每次只改一個條件，就能比較換檔數和換相關性的差別。

|假設 ETF 兩兩相關程度相同|2 檔|5 檔|9 檔|
|---|---:|---:|---:|
|0|14.14%|8.94%|6.67%|
|0.5|17.32%|15.49%|14.91%|
|1|20.00%|20.00%|20.00%|

各檔等額投入，年化波動率為 20% × √((1 + (N − 1)ρ) / N)。N 是檔數，ρ 是兩兩相關係數。這裡用 0 至 1 做情境比較，也有資產會呈負相關。試算不讀取個人持股，不代表未來實際波動或最大損失。[CFA Institute 的組合變異數說明](https://blogs.cfainstitute.org/blog/2014/04/11/diversification/)介紹了權重、個別波動與相關性如何共同影響風險。[美國投資人教育網站](https://www.investor.gov/introduction-investing/getting-started/asset-allocation?view=full)也建議核對各基金主要持股的重疊程度。

## 歷史上有幾次低估？

歷史檢查改用各檔當時最近 60 個交易日的簡單總報酬標準差。假設相關為零，組合估計值為各檔標準差平方和的平方根除以檔數。交易日 t 收盤後估值，t+1 收盤按相同金額起步，之後持有至 t+21，配息再投入同一檔。以 20 個單日報酬的母體標準差檢查實際波動。兩邊都乘 √252 年化，並逐日計算估計值嚴格小於實際波動的次數。此處檢查風險估算，不判斷報酬方向。

|組合及幣別|起算日|低估次數|低估率|估計平均|實際平均|
|---|---|---:|---:|---:|---:|
|五國 ETF，美元|2008-01-02 至 2026-08-11|4,439 / 4,681|94.83%|9.52%|18.05%|
|0050 與 00646，台幣|2020-01-02 至 2026-08-12|951 / 1,518|62.65%|13.19%|16.49%|

- 五國為 [澳洲 EWA](https://www.ishares.com/us/products/239607/ishares-msci-australia-etf)、[加拿大 EWC](https://www.ishares.com/us/products/239615/EWC)、[瑞典 EWD](https://www.ishares.com/us/products/239684/ishares-msci-sweden-etf-ewd)、[瑞士 EWL](https://www.ishares.com/us/products/239685/ishares-msci-switzerland-capped-etf)和[英國 EWU](https://www.ishares.com/us/products/239690/EWU)。使用美國交易日曆及美元收盤，包含匯率和不同市場收盤時間的影響。和儀表板上五個市場的標的不相同。台幣組合使用台灣掛牌的兩檔 ETF。
- 所有結果截至 2026-09-10。五國行情由 Yahoo Finance 取得，依發行商分配調整，核對 [EWU 反分割](https://www.sec.gov/Archives/edgar/data/1100663/000119312516737785/d231942d497.htm)。無成交量或分配日期矛盾時排除。台幣資料依證交所交易日、價格與配息紀錄核對，缺價與停牌的區間不跨日補值。起算日有重疊，不能當成獨立交易。
- 先在另一組看見低估現象，再固定上述五國做檢查。換了基金，時間仍有重疊。美國上市的五國基金以收盤和官方分配為主，換成基金淨值估算低估率為 94.55%。[市價與淨值可能不同](https://www.ishares.com/us/investor-education/etf-education/etf-premiums-and-discounts)。台幣兩檔只有 1,518 個完整起點，低於預設的 2,520，不能把五國結論套到每一組持股。
- 五國事先要求低估率超過 75%。另檢查延遲一天、每日調回等權、前後半段、刪除單一年份、排除 2008 和 2020 起算年、完整五年窗口與 20 種不重疊起點。以 42、84、252 個交易日作循環區塊，每組重抽六百萬次。研究至此追蹤 11,414 次比較，保守採用 0.025 / 11,414 的尾端機率，再計入抽樣誤差取第三小值。四種時點與持有方式搭配三個區塊長度，校正下界最小為 85.41%。各項結果見[彙總表](etf-diversification.csv)。
- 改用一年的相關性有時更接近實際波動，但在延遲一天的 2016–2020 起算樣本改善未達事前設定的 1%。這次沒有新增即時估計器、調整市場分數，或產生交易建議。

## English

[Open the ETF example](https://wenyuchiou.github.io/moodring/index.html?market=us#mix). Equal amounts, 20% annual volatility per fund and equal pairwise correlation are hypothetical inputs. Moving the slider changes only the example. With five funds, a correlation of 0.50 implies 15.49% annual volatility. At zero correlation the same calculation gives 8.94%.

The separate historical check uses each ETF’s own trailing 60-session volatility, assumes zero correlation and compares the estimate with the following 20 sessions of realized volatility, starting at the next close. In the five-country USD portfolio, 4,439 of 4,681 overlapping starts underestimated volatility. The Taiwan-listed pair had 951 of 1,518. The periods end on September 10, 2026. These proportions say how often the estimate was too low. They cannot identify profitable trades or predict direction. [See the aggregate checks](etf-diversification.csv).
