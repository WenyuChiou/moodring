# News and risk study · fixed design, 25 December 2026

Recorded before scoring. Use the five existing study calendars and calibration,
with no price or label on or after 11 September 2026. This is a further analysis
of a previously studied period. The reserved period remains sealed.

* Signal at close t, enter at close t+1. Predict the terminal percentage return
  at t+21 (primary, absolute error in percentage points). Separately predict any
  close from t+2 through t+21 at or below 95% of entry (Brier score).
* Four additions tested individually and together against heat, 20-session
  momentum and log volatility. A sixth comparison adds the four together on
  top of price plus the previous position, options, flow and survey proxies.
  Compare identical training and scoring dates within each pair. Also report
  expanding training median return and event frequency as simple forecasts.
* English Wikipedia Current events, linked leaf events only. One net adverse
  vs relief vote per unique item, balanced or unmatched = 0. Mean vote times
  100 over seven calendar days, at least five observed days and 20 events.
  Admit after two days, expire after four. US SF Fed news sentiment level
  admitted after ten days, expires after 21. Both are reconstructed and revised.
* Global daily GPR, log one plus mean of seven complete days before vintage,
  admit two calendar days after dated archive, expiry 17 days from measurement.
  Country GPR (EU proxy is equal DE/FR/IT/ES/NL), log one plus monthly value.
  Admit only completed months starting the month after the release file month,
  expire after 100 days. Earliest archive may seed prior training history only.
  Never extend expiry for delayed inputs. No interpolation or zero filling.
* Use data from 2016. Expanding quarterly fits from April 2022, only labels
  matured before each quarter, minimum 252 matched training dates and 12
  occurrences of each risk class. Standardize within training, clip to ±4.
  Ridge slope penalty n/4, logistic slope penalty n/10. No test tuning.
* Positive gain means lower loss. Circular paired block bootstrap of the
  calendar of signals including gaps, 42 sessions, 20,000 draws, seed 20261225.
  Approximate two-sided 95% simultaneous intervals via Bonferroni over all 60
  comparisons (five markets × six additions × two outcomes). Report ordinary
  intervals too. No pooling as independent markets.
* Require lower simultaneous bound above zero, lower loss than the simple
  forecast, positive gains in each half, at least 11 of 21 start offsets and
  positive gain with extra news delay on common dates. Use five sessions for
  the published indices and one for the event feed. The latter expires four
  calendar days after the period and is already two days old on admission,
  so a five-session interruption always means unavailable. This feasibility
  correction was made before fitting. Joint comparisons delay each accordingly.
  Require 756 test dates across at least three years and 252 common delayed
  dates. Passing is a research screen only. No live recommendation without
  independent forward evidence. Annual splits, event discrimination,
  calibration and ETF diagnostics at 10/30 bp round trip are descriptive.
  ETF rule uses return forecast above cost, else cash. No risk rule tuning.
