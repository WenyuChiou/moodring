# Does price heat improve a 20-session forecast?

Protocol set on 2026-12-19 before fitting this comparison. This is exploratory historical research. Prior work has used the same dates. September 11, 2026 and later prices are reserved. The current formula is replayed retrospectively, including weights set after some test dates. Only the separate live ledger can establish contemporaneous availability.

## Fixed comparisons

Use the five archived, hash-checked price files and the calibration in the public score study. No volume, surveys or future data enter the features. Align to each local trading calendar. Reject a missing close inside the required input or outcome window. The signal at close t targets 100 × (close[t+21] / close[t+1] − 1). This is a price comparison, before trading costs, taxes and currency conversion. No positions are simulated.

Starting January 2022, refit once per quarter with only outcomes that matured strictly before its first day. Compare three medians on identical test dates.

1. Full training history.
2. Price conditions. Partition by the sign of the preceding 20-session return and by training median volatility. Volatility is the population standard deviation of 20 daily log returns, expressed in percent.
3. Same conditions plus heat. Split each price group at its own training median of production heat. Keep the price group if either side has fewer than 60 observations. No parameter search. Report the group size and the narrower group's historical median, 10th and 90th percentiles, fraction positive and fraction losing at least 5%.

The primary endpoint is paired reduction in mean absolute error (MAE) relative to price conditions. Also compare the full-history median. Positive means improvement. Use a circular moving-block bootstrap on ordered test dates with 42 sessions per block, 10,000 draws and seed 20261219. Report marginal 95% and Bonferroni 99.5% intervals across ten comparisons. Check 21 and 63-session blocks, all 21 non-overlapping starting offsets, trailing direction, volatility and calendar year. Report the Brier score for losses of at least 5% and central 80% interval coverage as secondary diagnostics. All rates use overlapping observations unless explicitly stated.

No upgrade to a trading signal from these replay results. A market qualifies for further research only if both adjusted lower bounds exceed zero and the median gain is positive across offsets. Display descriptive scenarios only. Freeze the final partition using all mature pre-reserve samples. Archive the three estimates before the next open and score them after the term ends. No enrollment of missed, late or recalculated signals. The blind exercise takes every 21st eligible test date in order, with no selection by outcome.
