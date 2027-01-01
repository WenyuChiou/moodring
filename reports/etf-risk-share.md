# 五檔 ETF 各投 20%，風險也平分嗎？

[分散試算](https://wenyuchiou.github.io/moodring/tw.html?market=tw#mix-weights) · [English dashboard](https://wenyuchiou.github.io/moodring/index.html?market=us#mix-weights) · [84 組配置](etf-risk-share.csv) · [48 組換手與費用](etf-rebalance.csv)

**等額投入時，每期影響最大的那一檔，平均占組合風險的 28.0%。** 波動越大、投入越少，這個占比降至 25.7%。代價是資金更集中，而且沒多賺。買賣各收 0.15% 後，按波動配置每 20 個交易日平均賺 0.680%，比等額的 0.691% 少約 0.011 個百分點。

|五地美元 ETF，每期平均|等額 E|固定 F|按波動 G|
|---|---:|---:|---:|
|最高風險占比|28.0%|29.1%|25.7%|
|最高投入占比|20.0%|30.7%|26.0%|
|各檔風險偏離均分，百分點|11.58|12.76|8.10|
|年化波動|18.16%|17.52%|17.49%|
|期內最大回撤|4.68%|4.49%|4.50%|
|期末虧損至少 5% 的比例|11.58%|10.87%|11.00%|
|20 日費後報酬|0.691%|0.712%|0.680%|

資料涵蓋 2008–2025 年。4,508 個起點的持有期彼此重疊。先在每一期找風險占比最高的一檔，再把 4,508 個最大值取平均。最高投入占比也各期分開找，兩者可以是不同基金。下表改為逐檔取平均，所以最高的單檔平均低於上表的平均最高值。

|美國掛牌 ETF|等額投入|等額時風險占比|按波動投入|調整後風險占比|
|---|---:|---:|---:|---:|
|台灣 EWT|20.0%|21.5%|18.3%|20.1%|
|美國 IVV|20.0%|15.4%|25.0%|20.1%|
|日本 EWJ|20.0%|16.8%|22.2%|19.5%|
|韓國 EWY|20.0%|25.3%|15.8%|20.1%|
|歐元區 EZU|20.0%|21.0%|18.8%|20.2%|

這些是歷史平均值，沒有使用今天的持倉。境外曝險受匯率、交易時差與折溢價影響。EWT 與台幣 0050 的報酬會不同。

## 少換手能省多少？

**每 1 萬美元持倉，每期約省 0.63 美元手續費。** 每 20 個交易日檢查一次，仍用 G 的目標。如果沒有一檔偏離超過 2 個百分點，就保留原持股。否則只調整一部分，讓最大偏差縮至 1.75 個百分點。下表以 Z 表示這種做法。

|五地美元 ETF，每期平均|每次調回 G|部分調整 Z|
|---|---:|---:|
|雙邊換手率，單邊費率 0.15%|7.91%|3.70%|
|最高風險占比|25.7%|25.8%|
|最高投入占比|26.0%|25.9%|
|年化波動|17.49%|17.51%|
|期內最大回撤|4.50%|4.51%|
|20 日報酬，零費用|0.692%|0.691%|
|20 日報酬，單邊 0.15%|0.680%|0.686%|
|20 日報酬，單邊 0.30%|0.668%|0.680%|

扣除首次建倉後，4,488 次檢查中有 1,429 次不用下單。平均買賣金額比 G 少 53.2%，仍高於等額及固定比重。以單邊費率 0.15% 計，Z 每期比 G 多賺 0.0061 個百分點，普通配對 95% 區間為 −0.0014 至 +0.0133。比等額少賺 0.0053 個百分點，區間為 −0.0464 至 +0.0308。省下費用，報酬差異仍不確定。

五地 ETF 在風險分配、波動和回撤三項都保留 G 相對等額至少八成的改善。單看部分調整，2018 年 11 月 23 日決定的那一期回撤 10.67%，比等額的 10.15% 更深。換成另外五國，回撤只通過 12 項中的 8 項。換成美國九個產業，風險分配的兩種算法在原門檻下各通過 4 項。

**2027 年 1 月 1 日複核**　五地 ETF 的結果不變。和每期調回目標相比，部分調整的雙邊換手率較低，20 日報酬則沒有明確改善。這次沿用原資料，累計比較增至 237,982 項，機率上界須小於 1 / 9,519,280。

美國九個產業的結果較不穩。檢查能否保留八成分散效果時，未扣均值的算法從 4 項降至 2 項，另有 2 項未定。扣均值後仍通過 4 項。部分調整與等額配置相比，換手率降低的檢查通過 10 項，未達 12 項全過的要求。

## 分散風險的效果有多穩？

- 按波動配置比等額更接近均分風險，4,508 期有 3,598 期如此，18 年中有 17 年的平均偏離較小。平均少 3.48 個百分點，普通 95% 區間為 2.59 至 4.39。改用扣去均值的共變異數計算仍然成立。
- 相較等額，波動較低有 4,283 期，回撤較小有 3,680 期。2020 年 2 月 12 日形成的那一期卻回撤 25.51%，比等額的 24.93% 更深。改跟固定比重比，風險分配較平均，波動與回撤未見穩定改善。
- 每 20 日費後報酬差的普通 95% 區間，相對等額為 −0.052 至 +0.024 個百分點，相對固定為 −0.067 至 +0.002。兩者都跨零。按波動配置在 20 個錯開的起點只有 5 個終值高於等額。虧損率與跌幅達 5% 的比例均未通過穩定檢查。
- 各自算完整持有路徑後取中位數。等額、固定、按波動的費後年化複利依序為 7.06%、7.49%、7.01%，最大回撤為 56.88%、55.68%、55.88%。長期回撤可能遠大於表中的單期回撤。每期雙邊換手中位數為 3.01%、2.88%、7.91%。
- 另以 [Kenneth French 的歷史研究組合](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)檢查 1931–1992 年。產業、規模、帳面市值比、動能各有市值與等額兩種組內權重。8 組中有 7 組比等額更接近均分風險，波動 6 組、回撤 4 組、期末毛報酬 0 組通過。規模等額組在 1951–55 年偏離反而較大。這些早期組合無法當作可成交 ETF，也不列入美元 ETF 報酬。

## 如何重算

1. 看[五地基金的價格與配息來源](protection-data.md)。訊號日 t 收盤後，以各檔含息日對數報酬計算最近 20、60、252 日的年化均方根，取三者幾何平均。G 以其倒數分配，全部比重加總為一。F 固定使用 2004–2007 年估得的波動倒數。E 每檔一樣多。三者都在 t+1 收盤換倉，持有至 t+21 收盤。中間隨價格漂移，配息再投入，不借款、不放空。缺少必要報價或有效波動便不估。最後 21 個尚無結果的起點不列入計分。
2. 每檔每日的貢獻 x 等於前一收盤後的比重乘當日簡單總報酬，所有 x 之和為組合報酬 r。風險占比是這 20 日的 Σ(xr) / Σ(r²)。各檔合計為 100%，抵銷波動的檔別可能為負。風險偏離是各檔占比與均分目標的絕對差加總除以二。另將 x 和 r 減去各自均值重算，參見[風險貢獻分解](https://bookdown.org/compfinezbook/introFinRbook/Risk-Budgeting.html)。年化波動為 √(252 × 平均 r²)。回撤從進場收盤起按每個高點到其後低點的最大跌幅計算。上述風險與虧損次數均按未扣費結果。
3. 20 個起點各跑一條路徑，每隔 20 日回到目標持倉。首次買入、換倉和最後出清都計費。費用按每次實際買入與賣出的金額分別收取，無額外現金補貼。允許零股，假設按收盤價成交，未計稅、最低費用、額外滑價和匯兌成本。費後報酬取全部期別的平均。每條路徑以 252 日為一年算複利，連續回撤計入費用。
4. Z 的門檻取自 [Vanguard 的示例](https://corporate.vanguard.com/content/dam/corp/research/pdf/the_rebalancing_edge_optimizing_target_date_fund_rebalancing_through_threshold_based_strategies.pdf#page=2)，這裡改為每 20 日檢查股票 ETF。第一次按 G 投入。其後在 t 收盤求最大絕對偏差 d，超過 0.02 才下單。每檔新比重為目標加上「目前比重減目標」乘 0.0175 / d。例如偏離 4 個百分點，就縮小每檔偏差的 56.25%。到 t+1 成交前，價格仍可能改變。實際交易還受[買賣價差](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-24)影響。
5. 逐日配對，同時移動整組 ETF，以 42、84、252 日循環區塊重抽。上述普通區間用 252 日、20,000 次，隨機來源 PCG64，種子 20261231。另檢查前後半段、逐年剔除、排除 2008 與 2020、連續五年、各起點與逐一刪除 ETF。兩個配息版本、兩個截止日和三種區塊共 12 項，全部通過才採用。相對等額，風險偏離的兩種算法都須至少改善 10% 且差 1 個百分點，再以連續區塊加總的離散機率界檢查未改善 5% 的機率。計入本次研究累計 188,460 項比較，上界須小於 1 / 7,538,400。未決不算通過。普通區間只用於描述。
6. 檢查能否保留八成改善時，先要求 G 和 Z 都優於 E，再檢查 0.2 × E + 0.8 × G − Z 是否穩定為正。評估換手率時，要求 Z 比 G 低至少四分之一，且相差至少 1 個百分點，再檢查減幅能否穩定超過一成。20 日期末報酬要至少增加 0.05 個百分點，並在 20 個起點的費後終值都領先。

## 讀取資料表

[CSV](etf-risk-share.csv) 的主畫面選 W、X、0。W 是上表五地。C 為 EWA、EWC、EWD、EWL、EWU。S 為 XLB、XLE、XLF、XLI、XLK、XLP、XLU、XLV、XLY。與[相關係數滑桿](etf-diversification.md)的假想情境分開計算。三組使用同一段行情，基金依歷史長度選取，可能有倖存偏誤。

- payouts 為發行商 X 或行情商 Y 的配息版本，lag 為計算資料截止於 t 或 t−1。T、L、Q 只用 20、60、252 日之一，K 還納入近 60 日的共同變動。G 未能全面勝過 L 或 Q。
- pct 為百分比，pp 為百分點。loss5 和 loss 為期末跌幅達 5% 及期末虧損的比例。return 為每期費後平均，0、15、30 bp 分別代表每邊 0%、0.15%、0.30%。最後三欄為同一費率下，20 條路徑各自的年化複利、全期回撤及每期平均雙邊換手再取中位數。
- 三組相較等額均通過風險偏離、波動與回撤檢查。風險偏離相對固定只在 W 和 S 通過。相同的歷史資料曾用於其他研究，這項比較不能預測獲利，也不改變每日情緒分數。
- [換手表](etf-rebalance.csv) 裡的 adjust 和 hold 是首次投入後的調整及保留次數。mean_turnover 把 20 條路徑按持有期數加權平均，含首次買入和最後出清。例中的節省金額為 10,000 × (7.91% − 3.70%) × 0.15%。各費率的交易金額分開計算，風險指標維持扣費前的數值。

## English summary

Putting 20% in each fund left an average of **28.0% of risk in the largest contributor**. Allocating less to more volatile ETFs reduced that figure to 25.7%, while the largest cash allocation rose to 26.0%. These are averages of the largest shares in each holding period.

The dashboard compares five US-listed ETFs in USD from 2008 through 2025. The adjusted weights use the inverse geometric mean of 20-, 60- and 252-session volatility. Fixed weights use volatility from 2004–07. Each path trades at the next close and every 20 sessions thereafter. The 4,508 periods overlap.

Fees of 0.15% per side left mean 20-session returns of 0.691% for equal weights, 0.712% for fixed weights and 0.680% for adjusted weights. The adjusted mix spread risk more evenly than either alternative. It did not reliably improve returns or reduce drawdowns relative to fixed weights. The [data table](etf-risk-share.csv) contains historical aggregates only.

The [partial adjustment](etf-rebalance.csv) keeps the same targets. If the largest gap exceeds 2 percentage points, reduce all gaps proportionally until the largest is 1.75 points. Otherwise keep the shares. Average purchases plus sales fell from 7.91% to 3.70% of the portfolio. At 0.15% per side, that saved about $0.63 per $10,000 per period. The mean net return was 0.686%. The paired 95% interval for the change ranged from −0.0014 to +0.0133 percentage points. The evidence supports lower trading costs. A return advantage remains uncertain.

**1 January 2027 update.** We applied a stricter threshold to the same data after the total rose to 237,982 comparisons. The five regional ETFs still showed lower turnover with partial adjustment than with full rebalancing. We found no reliable gain in 20-session returns.

For the nine US sectors, only 2 of 12 checks supported retaining 80% of the improvement in risk sharing, down from 4. Two more were inconclusive. Subtracting the mean before measuring risk contributions left the count at 4 of 12. Against equal weights, the sector funds passed 10 of 12 checks for lower turnover. Our rule requires all 12.
