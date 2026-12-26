# 新聞能改善預測嗎？

**這輪結果不足以用新聞改變持倉。** 加入四個新聞變數後，報酬預測只在日本略有改善，五地的下跌風險預測誤差都增加。60 項比較沒有一項通過預先設定的門檻。公開頁只顯示歷史誤差，價格熱度、類似行情和前瞻帳都維持原樣。

[開啟儀表板](https://wenyuchiou.github.io/moodring/tw.html?market=tw) · [檢驗規則](semantic-protocol.md) · [全部 60 項結果](semantic-study.json) · [補充檢查](semantic-checks.json) · [資料狀態](https://github.com/WenyuChiou/moodring/actions/workflows/investor-data.yml)

## 同一批日期，加新聞前後差多少？

收盤後做判斷，下一個交易日收盤進場，持有 20 個交易日。報酬看期末，風險看期間有沒有一天收盤比進場價低至少 5%。若中途跌 6% 最後回升 2%，報酬是正 2%，風險仍記一次。價格模型使用熱度、20 日漲跌與波動。下表兩邊共用訓練和檢驗日期，箭頭左側只看價格，右側加入四項新聞。**兩種誤差越小越好**。

|市場|配對區間|報酬平均絕對誤差（百分點）|下跌機率的 Brier 誤差|曾跌至少 5% 的區間|
|---|---:|---:|---:|---:|
|美國|1,084|3.301 → 3.512|0.1361 → 0.1441|180（16.6%）|
|台灣|1,058|4.788 → 5.030|0.1701 → 0.1760|225（21.3%）|
|日本|1,065|4.360 → 4.292|0.1699 → 0.1704|231（21.7%）|
|韓國|1,065|5.739 → 5.753|0.2090 → 0.2113|303（28.5%）|
|歐元區|1,117|3.306 → 3.359|0.1163 → 0.1188|154（13.8%）|

Brier 誤差是預測機率和實際結果（發生為 1，沒發生為 0）之差的平方平均。0.1760 是誤差，不能讀成 17.6% 的下跌機率。相鄰區間重疊，一次市場衝擊可能出現在多個區間。表中的歷史比例也不能直接套到今天。

日本的報酬誤差平均減少 0.068 個百分點，校正後的 95% 區間為 −0.354 至 +0.460。前半段增加 0.135，後半段減少 0.272。模擬資料晚到後，誤差反而增加 0.053 個百分點。日本與韓國再納入四類投資人資料時，各只剩 83 和 90 個可評估區間。韓國的報酬改善看似達 1.323 個百分點，但校正區間含零，也遠未達最低樣本數。

## 文字如何變成數字？

* **全球事件壓力**取自 [Wikipedia 英文時事彙整](https://en.wikipedia.org/wiki/Portal:Current_events)，由 Wikipedia contributors 編輯，文字適用 [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/)。2016 年 1 月至 2026 年 9 月 10 日共 3,906 天、59,557 則附來源的末層事件。同一天文字相同只計一次。戰爭、破產、災害等壓力詞給 +1，停火、復甦等緩解詞給 −1，兩者同時出現或都未命中給 0，前兩詞有否定詞則略過該詞。每則只投一票。七天淨票除以事件數再乘 100，至少需五天與 20 則。缺資料不補零。21,025 則偏壓力，1,529 則偏緩解，顯示詞典及題材偏向負面。這項指標沒有衡量在地散戶的看法。
* **美國經濟新聞情緒**沿用[舊金山聯準銀行指數](https://www.frbsf.org/research-and-insights/data-and-indicators/daily-news-sentiment-index/)，來自 24 家美國報紙。五地共用同一序列。
* **全球地緣風險**與**區域地緣風險**取自 [Caldara 與 Iacoviello（2022）](https://www.matteoiacoviello.com/gpr.htm)，2026 年 12 月 26 日 UTC 下載。全球使用連續七天的日指數平均。區域使用月指數，美、台、日、韓分開，歐元區用德、法、義、西、荷等權代理。兩者取 log(1+x)。區域指標反映報紙對該地的報導，無法代表五地各自的母語新聞。

**文字跟同月的風險指數是否同步？** 補充檢查使用 2016 年 1 月至 2026 年 8 月的 128 個完整月份。事件壓力和全球地緣風險的月度水準 Spearman 相關為 0.627，改看逐月變化後降到 −0.051，與美國情緒變化的相關為 −0.023。按六個月一組重抽 20,000 次，校正兩項變化檢查後的區間分別為 [−0.187, 0.099] 和 [−0.237, 0.194]。長期水準同向不代表能抓到情緒轉折。這項檢查使用修訂資料，只用於解釋測量限制。

## 怎麼避免看到未來？

研究沿用已分析過的五市場價格，保留 2026 年 9 月 11 日起的價格不做估計或驗證。從 2016 年建立特徵，2022 年 4 月至 2026 年 8 月逐季往前驗證，只用每季開始前已到期的結果。價格採當地市場與幣別。分別測四項單獨加入、四項合用，以及在[投資人資料](investor-data.md)上再加四項。五市場各六組，報酬與風險各一次。另列歷史中位數和風險發生率作簡單基準。

使用 [GPR 發布存檔](https://github.com/iacoviel/iacoviel.github.io/tree/master/gpr_archive_files)中的 287 個日版與 58 個月版，最早一版僅用於補足初始訓練歷史。日版只用檔案日期前的完整觀測，另外延遲兩天。月版等到檔名標示月份結束，才使用該版已完整結束的月份。把同期資料改成最新修訂版本重算後，五地的改善方向都沒變。英文事件和美國新聞是事後下載的版本，各假設延遲兩天和十天，仍可能有修訂偏差。沒有以推估時間冒充真實收件時間。

報酬使用嶺迴歸，風險使用正則化邏輯迴歸。以連續 42 個交易日為一組，成對重抽 20,000 次，保留日曆缺口，對 60 次比較做 Bonferroni 校正。再看前後半段、年度、21 組錯開起點及延遲。事件額外延後一個交易日，其餘新聞延後五個交易日。若事件晚五個交易日，已超出四天有效期限，直接視為缺值。區塊區間屬近似值，尤其短樣本與極端分位數應審慎解讀。本輪沒有獨立的實盤預測證據。

## 能不能拿來交易？

用 SPY、EWT、EWJ、EWY、EZU 做美元 ETF 試算。預測報酬高於來回成本才投入，否則留零息現金。每個起點用不重疊視窗，基準為相同門檻的價格模型與每個視窗都買 ETF 並每次扣費。10 個基點成本時，含新聞模型在 21 組起點中同時贏過兩者的組數依序為 **0、0、7、8、2**。30 個基點時為 **1、0、8、9、2**。沒有市場過半。當地指數和美元 ETF 有匯率、時區及追蹤差異。這些是假設成交的研究結果。

## 更新與重現

每日 UTC 22 時 47 分檢查 20 條投資人序列與 8 條新聞序列，後者包括三條共用與五條區域資料。以來源頻率判斷時效，最新一期和其修訂分開保存。來源失敗、倒退或逾期會警示，其他成功項目仍保存。台指選擇權優先讀取[期交所 OpenAPI](https://openapi.taifex.com.tw/) 的 PutCallRatio，成交量占比仍為賣權口數除以買賣權合計。儀表板的檢驗數字鎖定這輪樣本，新增資料留待後續驗證。每日檢查不能證明每日都有新版，漏收不回填到前瞻帳。

使用專案套件和 `xlrd==2.0.2`。RAW 依[下載清單](semantic-sources.json)存放來源檔與同名附加 `.meta` 的 JSON 紀錄，包含 HTTP 狀態、原始 URL、下載時間及 SHA-256。內容日後可能已修訂。PRICES、FACTORS、TRADES 依[前次研究的檔案格式與版本](investor-data.md)準備。原文、授權價格和逐筆收件不公開散布。以下命令產出彙總以及保留於本機的逐日檢查資料。

```sh
python -m scripts.build_news_history RAW NEWS
python -m scripts.study_news PRICES FACTORS TRADES NEWS RESULT.json AUDIT
python -m scripts.check_news_study PRICES FACTORS TRADES NEWS RAW AUDIT CHECKS.json
```

比對檔案雜湊時請留意換行格式。這次保存的 `protocol` 對應 LF 的 `semantic-protocol.md`，`controls` 對應 CRLF 的 `investor-study.json`。NEWS 內的 CSV 與下載紀錄以 CRLF 寫入。公開版核對 `semantic-study.json` 前會把 CRLF 統一轉為 LF。

### English summary

Across five markets, none of 60 comparisons passed the research screen. Adding all four signals reduced terminal return error only in Japan. That gain reversed when news arrived later. The Brier error for a close at least 5% below entry during the next 20 sessions increased in all five markets. The dashboard shows overlapping historical windows. No live signal or trading rule changed.
