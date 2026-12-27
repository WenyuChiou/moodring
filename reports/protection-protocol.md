# Does option protection add information about the next 20 sessions?

Design frozen on 27 December 2026 after the [behavior study](behavior-protocol.md)
and before scoring these models. The return and loss outcomes on these samples
have already been studied. Treat findings as exploratory and keep the forward
reserve starting on 11 September 2026 untouched.

## Five panels

* Taiwan first, then the US. In each market use Cboe VIX once as a global
  proxy on 2016–10 September 2026 data (test from April 2022) and separately
  on 2003–2015 data (test from January 2008). Fit each panel from scratch.
  For Taiwan this reading describes US options. In the US the underlying
  of VIX is the S&P 500 and MoodRing tracks SPY.
* Also test Taiwan VIX on the TAIEX from 2021, the first calendar year
  in which a secondary archive exactly matches every local session without
  any off-calendar dates through the sample end. Begin testing in January 2023.
  Do not use this source for a live signal. A date match cannot verify the
  quote or the hour at which it was known.
* Require positive finite readings, preserve gaps on the source's own calendar,
  and use the last scheduled source session strictly before signal date t.
  Expire at more than seven calendar days. Separately delay the source by
  one more local session with the same expiry. Never backfill stale values.
  Revisions and unknown first publication times limit historical inference.

## Matched forecasts

Enter at the local close on t+1 and exit at the close on t+21. Use the
[behavior study](behavior-protocol.md) calendars, quarterly expanding fits,
minimum sample sizes, label maturity before the quarter, training-only
standardization, clipping and model penalties. Compare on identical rows.
Define the protection gap as log of the implied volatility in decimal units
minus log of annualized trailing 20-session volatility. The latter uses the
square root of 252 times the mean of squared local daily log returns through t.
The gap reflects expected volatility, risk pricing and, for the cross-market
test, differences between exchanges. It does not identify put buying.

1. **Primary**. Add this gap to the eight price controls in the previous
   study. Test terminal return MAE in percentage points.
2. Test 5% and 10% declines during the same window with Brier loss and
   retain the same alert levels, discrimination and reliability checks.
3. Separately forecast annualized variance over the next 20 close-to-close
   returns, starting with t+1 to t+2. This is a risk measure independent
   of direction. For realized variance y and positive forecast f, score
   y/f − log(y/f) − 1 (QLIKE). Also report mean absolute error of annualized
   volatility in percentage points. Do not report volatility as a loss bound.

For variance, a price model regresses log future variance on logs of annualized
trailing 5-, 20- and 60-session mean squared log returns, using the same ridge
penalty. A second model adds the protection gap. Convert log predictions back
to variance by exponentiating and multiplying by the training mean of
exponentiated residuals. Test exactly three QLIKE contrasts per panel

* price model against average historical variance in the training set
* augmented model against the price model
* augmented model against unadjusted trailing 20-session variance

Show the extra model's lowest and highest fifths of forecast risk beside the
subsequent root mean variance. Use training prediction quintile boundaries
within each fold. This is a calibration diagnostic only. No cut point search.

## Inference and use

Reserve 5 × 6 = 30 tests on top of the previous 312, including unavailable
cases. Use paired circular calendar blocks of 42 and 84 weekdays, 100,000
draws each with seed 20261228, two-sided 95% intervals and Bonferroni divisor
342. Positive gain means lower loss. Carry forward the previous sample,
event, temporal half, offset, delayed-fit and unconditional benchmark
requirements. For the price-only variance comparison, delay all trailing
variance measures by one session in its timing check. For other variance
comparisons only the external input is delayed. Require lower volatility MAE
than the corresponding benchmark as well as lower QLIKE. Require consistent
passes in the earlier and modern periods to describe an effect as replicated.
Never attribute price-only gains to options. No new trading recommendation.

In the modern samples audit unleveraged 0050 in Taiwan and SPY in the US.
Apply the existing entry, threshold, cost, continuous holding and 21-offset
rules to terminal and decline forecasts. Also test a fixed risk budget with
weight min(1, 0.12 / predicted annualized volatility), cash earning zero,
round-trip costs on the invested share every window and no trading on missing
endpoints. Compare the price and option models, full exposure and an ex-post
constant weight matching the option model's average exposure in each offset.
The latter separates timing from simply holding less and is not a tradable
strategy. Show mean net return and root mean squared negative net return
per window. Count offsets with lower downside and at least as high a mean
net return as both price and matched exposure. Do not annualize overlapping
observations, treat offsets as independent, or equate risk reduction with alpha.
