# MoodRing price heat

The score measures the position and momentum of recent closes on a scale from 0 to 100. It does not estimate the probability of a gain. Each verified record carries its own calibration parameters, formula digest, source, trade date and availability timestamp. For an old record, use that record's parameters.

## Inputs and calculation

- R is the simple rolling-mean RSI over 14 close-to-close changes, rounded to one decimal. A flat series has undefined RSI and cannot be scored.
- V is 100 times the close divided by the highest close in the applicable window, rounded to one decimal. For the US and Taiwan this is a 90-calendar-day window with at least 60 and 50 observations respectively. For Japan, Korea and Europe the maximum uses up to 252 observations from the longer window. The column name mentioning a 52-week high is historical.
- P is 100 times the close divided by the close 20 trading sessions earlier, minus 100, rounded to two decimals.

All three inputs must be finite. The verified source window must cover the expected local sessions. No missing value is replaced with a neutral estimate.

For parameters `(f, H, M)` and raw inputs `(R, V, P)`, set `h = max(H, 1)`
and `m = max(M, 1)` before applying the maps:

```text
rsi     = clamp(R, 0, 100)
high    = clamp((V - f) * (100 / h), 0, 100)
momentum= clamp((P + m/2) * (100 / m), 0, 100)
score   = round((wR*rsi + wH*high + wM*momentum) / (wR+wH+wM), 1)
```

## Published parameters at launch

| Market | Source | RSI / high / momentum weights | High floor f | High range H | Momentum range M |
| --- | --- | --- | ---: | ---: | ---: |
| US | SPY, adjusted, Yahoo Finance | .20 / .60 / .20 | 85 | 15 | 30 |
| TW | TAIEX, TWSE | .20 / .20 / .60 | 70 | 15 | 10 |
| JP | Nikkei 225, Yahoo Finance | .20 / .20 / .60 | 70 | 15 | 15 |
| KR | KOSPI, Yahoo Finance | .33 / .34 / .33 | 80 | 15 | 30 |
| EU | EURO STOXX 50, STOXX | .20 / .60 / .20 | 85 | 15 | 30 |

## Evidence and timing

The predictive test uses the close one trading session after the signal as the entry and the close 20 more local sessions later as the endpoint. A record enters the prospective sample only if frozen after the signal close and before the next open. Overlapping outcomes are dependent. See `v1.json` for separate historical estimates and prospective records.

The `observations.csv` fields `original_published_close_score` and `recomputed_close_score` have different meanings. The latter can use prices received later. Its evidence timestamp is not a contemporaneous availability timestamp. Missing original scores remain missing.
