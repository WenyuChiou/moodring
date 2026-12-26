# Local news, investor disagreement and tail risk • 26 December 2026

Fixed before fitting these candidates. This is another retrospective screen on
previously studied markets. The September 11, 2026 boundary stays sealed. Use
session-close signals from April 1, 2022, entry at the following local close and
exit 20 sessions later. All outcomes must mature before the boundary. Score
terminal return with MAE in percentage points. Separately score any intervening
close at least 5% or 10% below entry with Brier loss. The final close counts.
The two event models are distinct. Their fitted probabilities are for evaluation
only, not a joint probability distribution.

## Four paired questions per market

Use the eight state controls R from [the previous study](stress-protocol.md).
Use identical train and test rows on each side of each comparison. Never rank
two candidates by raw error on different calendars.

* **crowd**. Add a co-occurrence term to R plus position changes, signed net
  flow and confidence. Compute the minimum of the positive parts of standardized
  rising price, position growth and reversed flow. Also require actual positive
  returns, positive position growth and net selling. This measures chasing in
  the presence of outflows. US fund issuance and euro area household flows have
  no institutional identity. Only proxy labels are justified.
* **hedge**. Repeat on dates with options, controlling for their level and adding
  above-normal option stress as a fourth requirement inside the minimum. Use
  standardized negative options from the previous factor alignment with its
  sign reversed for pressure. JP and KR use US ETF contracts. Distinguish
  absence of the pattern from missing inputs.
* **local**. Add one regional monthly feature to R plus the previous four-series
  news surprise. Use the natural log of the US, Japanese and Korean newspaper
  EPU indices and the equal mean of log France, Germany, Italy and Spain EPU
  for the euro area, from All Country Data. Use 60 calendar days after month
  end and expire after 100. In Taiwan use the first 30 Chinese headlines on
  the CNYes Taiwan stock monthly result page (latest first), unique by ID
  and normalized title, at least 20. Use (negative only minus positive only)
  divided by all titles, require directional matches, lag 2 days, expire after
  40. Skip unavailable months. This is a month-end sample. Native-language
  daily RSS counts collected now are a separate prospective series.
* **tail**. Add the largest negative log move over five sessions divided by
  60-session volatility, a US ETF price-impact proxy and their interaction
  to R. Price impact is log of the 5-to-60-day ratio of means of absolute
  adjusted return divided by unadjusted dollar turnover. Require every quote,
  no zero denominator. Use only US ETF dates strictly before the signal date,
  maximum age six calendar days. This measures an ETF proxy, not local book depth.

Use the previous frozen price, factor, execution and news files. Preserve factor
publication delays, signs and expiry. In sensitivity fits delay investor factors
one more local session, regional monthly news five sessions and ETF liquidity
one local session. Delay the common international news control as in the preceding
study. Keep original expiry dates. Align before filtering labels. No interpolation.

## Inference and investment diagnostics

Refit separately for every market, candidate, target and quarter. Only labels
matured before quarter start may train. Require 252 complete training dates,
including 12 events and 12 non-events for classification. Standardize on training
data only, clip to ±4. Use the previous ridge and penalized logistic estimators.
Keep feature scales and coefficients for replication through the inputs and code,
save quarterly counts, last training maturity and paired daily predictions.

Reserve all 60 tests (four additions × three targets × five markets), including
ineligible cases. Account for 162 preceding tests. Use 50,000 circular paired
block draws on a weekday grid with calendar gaps, lengths 42 and 84, seed
20261226. Use a two-sided Bonferroni divisor of 222. No interval for fewer than
252 observations or a draw without observations. No pooled significance claim.
Accept for further research only if both adjusted lower bounds exceed zero,
the augmented model beats the training median or base rate, both chronological
halves improve, at least 11 of 21 offsets improve, at least 756 test dates and
252 shared delay dates exist, and original and delayed gains there are positive.
Require at least 20 distinct active dates for disagreement, 24 different monthly
releases for local media, and at least 12 non-overlapping positive event windows
for risk. Report annual splits, AUC and confusion counts at 25% for a 5% drop
and 10% for a 10% drop. No post-hoc threshold search.

Simulate the same five ETFs at 10 and 30 bp round trip across 21 nonoverlapping
start offsets. Use the return-above-cost rule or stay invested below the target's
alert threshold. Cash earns zero. Compare to the paired control and investing
every window. Neither in-sample fit nor a historical pass activates a live alert.
Real-time revisions and prospective validation remain separate.
