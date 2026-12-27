# Positioning, closing pressure and 20-session loss paths

Frozen 27 December 2026 before computing any new candidate's performance.
This is exploratory work. The modern sample has been used for earlier questions.
Indicator selection depends on economic reasoning and data availability. No search
over fitting rules, windows, costs or alert thresholds is planned.

## Calendar and targets

Run Taiwan, then the US, then Japan, Korea and the euro area. Keep the original
2016–2026 price inputs and all observed sessions. For Taiwan include eight
additional traded Saturdays in 2016–18 verified with TWSE index reports. Leave
previous studies immutable. Reserve September 11, 2026 and everything later.
Do not train, tune or evaluate on those prices. The only long-history check
uses 2003–2015 Taiwan and US data, with testing from January 2008, and no
observations from the later study. Report unavailable cases.

* At local close t, forecast from close t+1 to close t+21. The primary target is
  terminal percentage return, evaluated by mean absolute error in percentage
  points. Separately evaluate whether any of t+2 through t+21 closes at least
  5% or 10% below entry using Brier loss. No intraday low or best exit.
* From April 2022, refit each quarter on the expanding history of labels whose
  final close precedes that quarter. Require 252 training rows, 12 observations
  of either class for binary outcomes and the same dates on both sides.
  Use the [eight price controls R](stress-protocol.md), training-only scaling,
  ±4 clipping, ridge and penalized logistic estimators from the preceding study.
  Always show the training median or unconditional event frequency too.
* For observations from market sessions, use the last **scheduled** source
  session strictly before the signal date, at most seven calendar days old.
  A missing expected observation stays missing. Delay each external reading
  one further local session in sensitivity fits, retaining its original expiry.
  In both fits require complete rolling windows. Daily data can be revised.
  These are availability assumptions, not timestamped first receipts.
* Credit and closing pressure use US hours even for overseas ETFs. US futures
  disclosures use report date plus seven calendar days with expiry after 14.
  Mask exceptional publication delays until their releases are verified. Also
  test an extra five US sessions of delay for this weekly series.

## Fixed additions

Each line is one contrast per applicable market.

1. **close** — five-session dollar-turnover weighted mean of
   (2 × close − high − low) / (high − low) for EWT, SPY, EWJ, EWY or EZU.
   A flat range is undefined. This is where the US-listed ETF closed within
   its range. It cannot identify order direction or local investors.
2. **credit** — 20-session log total return of HYG minus that of IEF, in
   percentage points. This global proxy mixes credit and interest rate risk.
3. **tension** — test whether weakness in both of the above while the local
   market rises adds information beyond R and both readings. Take the minimum
   of the positive parts of standardized local 20-day appreciation, reversed
   close and reversed credit. Also require positive actual appreciation and
   both readings below zero. No trigger and missing data are distinct.

Additional Taiwan comparisons

* **mini** — net long MTX contracts outside the three institutional categories
  divided by total open interest. Reverse the sum of institutional net long
  positions. Include regular-session outrights across months and weeks exactly
  once. This residual includes traders other than individuals.
* **puts** — TXO put share of volume less put share of open interest, in
  percentage points. Include volume share as an additional control.
* **inverse** — share of 00632R in combined 00631L and 00632R trading value
  over five sessions. Use actual amounts. Neither signed flows nor leverage-
  adjusted exposures can be inferred from gross turnover.
* **repay** — margin sales plus cash repayments divided by the sum of purchases,
  sales and cash repayments in TWD, aggregated over five sessions. Control for
  five-session growth in outstanding borrowing. It does not identify margin calls.

Additional US comparisons

* **term** — log of Cboe VIX9D / VIX3M, with log VIX controlled.
* **convexity** — log of Cboe VVIX, also controlling for log VIX. It measures
  volatility-of-volatility, not the probability of a crash.
* **breadth** — 20-session relative log total return of RSP versus SPY, in
  percentage points. Equal weights also change sector and size exposure.
* **small** — CFTC Traders in Financial Futures, futures only, E-mini S&P 500.
  Non-reportable long less short, divided by open interest. Reportable status
  depends on reporting thresholds. It does not identify retail accounts.

One distributional comparison in each market and on both earlier samples

* **paths** — filtered historical simulation versus R. For every matured training
  observation take log returns from entry to terminal and to the lowest of the
  20 closes. Divide by the square root of the equally weighted mean of 20- and
  60-session daily log return variances at signal time, floored at 0.0025
  (decimal units). Multiply each standardized path by the analogous volatility
  on the new date. Use median terminal return and empirical tail frequencies.
  This generates nested loss probabilities without separate threshold fits.
  In sensitivity fits delay volatility one session on training and scoring
  dates. Compare on complete common information sets. It measures price risk,
  separately from any incremental positioning evidence.

## Robustness and investment tests

Reserve 90 comparisons, including unavailable ones. Twenty-three behavioral
additions plus seven path comparisons, each on three targets. Include 222 earlier
comparisons in a Bonferroni divisor of 312. Use paired circular weekday blocks
of lengths 42 and 84 including calendar gaps, 100,000 draws per length with seed
20261227. Report ordinary and multiplicity-adjusted two-sided 95% percentile
intervals. A gain is control loss minus augmented loss. No interval below
252 dates or if any draw has no observations. These finite-sample intervals
are approximate. Neither overlapping paths nor the 21 offsets are independent.

A research pass requires positive adjusted lower bounds under both lengths,
positive gains in both chronological halves and at least 11 of 21 local
session offsets, a win against the unconditional forecast, at least 756 test
dates, and both ordinary and delayed gains positive on at least 252 shared
dates. Require at least 20 active tension dates, 52 distinct weekly disclosures
for small and 12 disjoint event windows per risk target. Show annual and
trend/volatility splits, calibration, discrimination, and false and missed
alerts at 25% for the 5% event or 10% for the 10% event. Record fold dates,
maturity, sample counts and paired predictions. No pooling across countries.

Use the same unleveraged ETF execution proxies as the previous study. Also
check 0050 in Taiwan when actual adjusted prices on both endpoints exist.
Trade from the first US close on or after each local endpoint for US-listed
funds. Simulate cash at zero or one unit long only if terminal forecast
exceeds round-trip cost or event risk is below its threshold. Use 10 and
30 bp round trip and add 60 bp on 0050. Apply the same charges to control
and always investing each window. Use 21 non-overlapping start offsets and
report net return, number of trades and how many beat both controls. Also
compare compounded wealth to continuous buy-and-hold, paying once across
the same first and last close. No leverage, dividends counted through adjusted
quotes, no taxes beyond the stated scenarios, no FX conversion. An ETF can
differ from its local index. Coverage gaps stay visible. Earlier path checks
are about model transfer only.

Eligibility for forward trading research additionally requires beating both
window benchmarks and continuous holding in at least 11 offsets at both main
costs and clearing the local high-cost test when applicable. Historical
results cannot authorize public trading recommendations. Track live source
receipts and revisions independently of the existing forward price ledger.
