# News shocks, divergence and downside risk · 26 December 2026

Fixed before computing this extension. The former investor (30 comparisons)
and news (60) screens informed the questions. This is a new analysis of
previously studied dates. Leave the reserved segment starting 2026-09-11
sealed. No score, trading or forward-ledger change from this screen alone.

## Targets and inputs

Use the five study calendars, 2016 onward, with the exact price, calibration,
ETF and dated news histories of the [news study](semantic-protocol.md). Test
signals from 2022-04-01 with fully observed outcomes before the boundary.
At close t, forecast the percentage return from close t+1 through t+21
(primary, mean absolute error in percentage points), and the probability of
any close t+2 through t+21 at least 5% below t+1 (Brier score). Both losses
are minimized. Keep the simple training median and event rate as benchmarks.
Do not use today’s revised file as if it were a contemporary receipt.

## Models in fixed order

1. P uses the original heat, 20-session return and log volatility.
2. R adds the market state. Use the log ratio of 5- to 60-session volatility,
   share of 20-session squared log returns below zero, log distance below the
   63-session high, and flags for a negative 20-session return and volatility
   above its prior 252-session median. Daily standard deviations use ddof=0.
3. S adds a news surprise. For each of the four aligned news series subtract
   its previous 63-session mean and divide by its previous 252-session standard
   deviation. Require 42 and 168 valid observations respectively. Clip to ±3.
   Higher US news sentiment has opposite polarity. Average the four signed
   values only if all four exist. Positive is unusually adverse. These are
   standardized departures from recent conditions, not econometric forecast
   errors. Repeated monthly values reflect time exposed, not independent news.
4. D adds divergence. Divide 20-session percentage change by daily volatility
   in percent times sqrt(20), then clip to ±3. When that move and adverse
   surprise have the same sign, use the smaller absolute magnitude with the
   surprise sign. Otherwise use zero. A positive value describes resilient
   prices amid negative news. The negative case describes falling prices amid
   positive news. Missing components never become zero.
5. X adds the surprise interacted separately with the high volatility and
   negative return flags. All main effects remain in the model.

Primary news contrast R → X. Also evaluate P → R, R → S, S → D, D → X and
P → X. Keep one common complete-case panel for all fits in each market.
Expanding quarterly fits require at least 252 rows, 12 events and 12
non-events, with all training outcomes matured before the quarter. Reuse the
previous training-only standardization, ±4 clipping, ridge and logistic
penalties. No tuning on the test period. Repeat the entire calculation
delaying events one extra local session and the three indices five, retaining
original expiry. Compare delayed and original gains on common dates.

## Evidence threshold

Positive gain means benchmark loss minus augmented loss. Use 50,000 circular
paired block resamples of 42 weekdays, repeat with 84, seed 20261226. Include
gaps on the common weekday grid from the first to the last test signal. For
each draw use the same blocks across countries and recompute the mean within
each market before equal weighting the five means. This preserves contemporaneous
dependence and local closures. Report ordinary 95% and approximate simultaneous
95% percentile intervals, Bonferroni over 162 comparisons (90 earlier plus six
contrasts × two targets × five markets and one equal-weight summary).

Require both simultaneous lower bounds above zero, an improvement over the
simple benchmark, positive gain in both chronological halves, at least 11
positive local start offsets out of 21, at least 756 scored dates, and at
least 252 common delayed dates with positive original and delayed gains.
For the equal-weight summary require all five coverage minima, average the
per-market diagnostics, require at least three markets with positive gain
and majority-positive offsets, and positive gain leaving out each market.
No independent confirmation can be inferred from historical significance.

## Descriptive diagnostics

Report date coverage, regime splits, year splits, risk AUC, calibration in
the large, and alerts at a fixed 25% predicted risk. Count false alarms,
missed 5% events and missed 10% events as windows. These can overlap.
For the terminal signal simulate the previous ETF rule at 10 and 30 bp per
round trip. Also compare a risk filter that holds the ETF only below the
25% threshold. Use 21 offsets, skip overlapping ETF positions, and compare
with the corresponding benchmark rule and investing every window. These
are hypothetical USD returns with zero cash yield, no individual stocks.
No secondary diagnostic promotes a model.
