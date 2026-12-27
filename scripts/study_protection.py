"""Option protection vs observed volatility, returns and 20-session risk."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.behavior_inputs import START, daily, prices, sessions
from scripts.behavior_release import STUDY, load_study
from scripts.behavior_results import assess
from scripts.protection_risk import (CONTRASTS, DRAWS, FAMILY, INPUTS, SEED, budget,
                                     calibration, evaluate, forecast, variance_panel)
from scripts.study_behavior import build, lagged, walk
from scripts.study_investors import ETF, ROOT
from scripts.study_news import TEST, digest
from scripts.study_signals import BLOCKS, TARGETS
from scripts.study_stress import text_digest

PROTOCOL = "a30eda76d06940d533ce148adbae3f5b8b02ae565e5793f194be564a6fb4798b"
IV = {"iv-us.csv": "82bc531b381a14f5f8b505f8efe8a4fc5a45cc6a68b381301d0e3b92f814fa59",
      "iv-taiwan.csv": "a9311e30cd3d7103a3bb40d3958e2861037c0b03e7b5064e2e4920dc06ecff22"}
CASES = ("tw", "tw-early", "tw-local", "us", "us-early")


def protection(features, source, *, external_delay=False, price_delay=False):
    if list(source.columns) != ["vix"] or (source.vix.dropna() <= 0).any():
        raise ValueError("invalid implied volatility")
    f = features.join(lagged(features.index, source, external_delay))
    if price_delay:
        f[INPUTS] = f[INPUTS].shift()
    f["gap"] = np.log(f.vix/100) - f.log_rv20 / 2
    return f


def load_case(case, inputs, trades, folder):
    if case not in CASES:
        raise ValueError("unknown protection panel")
    market = case[:2]
    early, local = case.endswith("-early"), case.endswith("-local")
    config = ROOT/"data/calibration_params.json"
    heat = json.loads((ROOT/"reports/heat-scenarios.json").read_bytes())["markets"][market]
    if digest(config) != heat["calibration"] or text_digest(ROOT/"reports/protection-protocol.md") != PROTOCOL:
        raise ValueError("study design drift")
    archive = load_study()
    pins = {**archive["inputs"], **IV}
    etf = trades/f"trade-{ETF[market]}.csv"
    options = folder/("iv-taiwan.csv" if local else "iv-us.csv")
    files = [options, folder/f"early-{market}.csv" if early else inputs/f"{market}-study.csv"]
    if not early:
        files.append(etf)
        if market == "tw":
            files.append(folder/"0050.csv")
    hashes = {p.name: digest(p) for p in files}
    if any(pins[name] != value for name, value in hashes.items()):
        raise ValueError("protection input drift")
    grid = sessions("tw", pd.Timestamp("2021-01-01")) if local else sessions("us", pd.Timestamp("2003-01-01"))
    readings = daily(options, grid)
    prices_frame = prices(market, inputs, folder, early)
    readings = readings.loc[:START-pd.Timedelta(days=1)] if early else readings.loc[START:]
    panel = build(market, prices_frame, etf, json.loads(config.read_bytes())[market], early)
    panel = panel.join(variance_panel(prices_frame.close))
    if (panel.maturity.dropna() > prices_frame.index[-1]).any():
        raise ValueError("future labels outside panel")
    funds = {}
    if not early:
        fund = "0050" if market == "tw" else "SPY"
        funds[fund] = daily(folder/"0050.csv" if market == "tw" else etf, panel.index).close
    first_test = pd.Timestamp("2023-01-01") if local else pd.Timestamp("2008-01-01") if early else TEST
    return panel, readings, funds, first_test, hashes


def run_case(case, inputs, trades, folder, audit):
    panel, readings, funds, start, hashes = load_case(case, inputs, trades, folder)
    main = protection(panel, readings)
    delayed = protection(panel, readings, external_delay=True)
    price_late = protection(panel, readings, price_delay=True)
    case_dir = audit/case
    case_dir.mkdir(exist_ok=True, parents=True)

    def save(name, result):
        rows, folds = result
        if rows.empty:
            raise ValueError("no folds for "+name)
        rows.to_csv(case_dir/(name+".csv"), index_label="signal", lineterminator="\n")
        (case_dir/(name+".json")).write_text(json.dumps(folds, indent=2), encoding="utf-8")
        return rows

    targets = {}
    for target in TARGETS:
        pairs = [save(target+"-"+tag, walk(frame, "gap", target, not funds, first_test=start))
                 for tag, frame in (("main", main), ("late", delayed))]
        targets[target] = assess(*pairs, "gap", target, funds, seed=SEED, family=FAMILY)
    vol = save("variance", forecast(main, start))
    late = save("variance-late", forecast(delayed, start))
    price = save("variance-price-late", forecast(price_late, start))
    contrasts = {k: evaluate(vol, price if k == "price" else late, k) for k in CONTRASTS}
    costs = {symbol: {str(bp): budget(vol, series, bp)
                      for bp in ((10, 30, 60) if symbol == "0050" else (10, 30))}
             for symbol, series in funds.items()}
    print(case, [(k, round(v["gain"], 6), v["research_pass"])
                 for k, v in {**targets, **contrasts}.items()], flush=True)
    return dict(inputs=hashes, source_sessions=len(readings), available=int(readings.vix.count()),
                targets=targets, variance=contrasts, bands=calibration(vol), risk_budget=costs)


def freeze_price(panel):
    """Export a single price-only fit. No option quote is required at prediction time."""
    rows = panel.dropna(subset=[*INPUTS, "period", "gap", "future", "maturity"])
    if (len(rows) < 756 or rows.maturity.max() >= pd.Timestamp("2026-09-11")
            or (rows.maturity <= rows.index).any() or (rows.future <= 0).any()):
        raise ValueError("unverified risk training set")
    x, y = rows[INPUTS].to_numpy(), rows.future.to_numpy()
    mu, sd = x.mean(axis=0), x.std(axis=0)
    if not np.isfinite(x).all() or not np.isfinite(y).all() or min(sd) < 1e-10:
        raise ValueError("incomplete training series")
    z = ((x-mu)/sd).clip(-4, 4)
    centered = z-z.mean(axis=0)
    target = np.log(y)
    coef = np.linalg.solve(centered.T @ centered + len(rows)*np.eye(len(INPUTS))/4,
                           centered.T @ (target-target.mean()))
    # Correct for log transformation. This also absorbs the regression intercept.
    intercept = np.log((y/np.exp(z @ coef)).mean())
    from scripts.protection_risk import variance_forecast
    expected = variance_forecast(z, z[:0], y)
    if not np.allclose(np.exp(intercept + z @ coef), expected, atol=1e-13, rtol=1e-12):
        raise ValueError("exported price fit and study predictions disagree")
    return dict(symbol="SPY", inputs=INPUTS, n=len(rows), last_signal=str(rows.index[-1].date()),
                last_label=str(rows.maturity.max().date()), mean=mu.tolist(), scale=sd.tolist(),
                beta=coef.tolist(), intercept=float(intercept), historical=float(y.mean()))


def export_model(inputs, trades, folder, output):
    path = ROOT/"reports/protection-study.json"
    report = json.loads(path.read_bytes())
    if report["protocol"] != PROTOCOL or not all(
            report["panels"][case]["variance"]["price"]["research_pass"] for case in ("us", "us-early")):
        raise ValueError("missing evidence for US model")
    panel, readings, _, _, hashes = load_case("us", inputs, trades, folder)
    fitted = freeze_price(protection(panel, readings))
    if hashes != report["panels"]["us"]["inputs"]:
        raise ValueError("risk training set changed")
    result = dict(study=text_digest(path), prices=hashes["us-study.csv"], **fitted)
    output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
    print(fitted["n"], fitted["last_label"], text_digest(output))


def study(inputs, trades, folder, output, audit):
    panels = {}
    for case in CASES:
        panels[case] = run_case(case, inputs, trades, folder, audit)
    comparisons = sum(len(p["targets"])+len(p["variance"]) for p in panels.values())
    if comparisons + load_study()["family"] != FAMILY:
        raise ValueError("unregistered protection test")
    report = dict(protocol=PROTOCOL, prior=STUDY, comparisons=comparisons, seed=SEED,
                  family=FAMILY, blocks=BLOCKS, draws=DRAWS, thresholds=TARGETS, panels=panels)
    output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
    print(comparisons, text_digest(output), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("inputs", "trades", "folder", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("audit", type=Path, nargs="?")
    parser.add_argument("--freeze-us", action="store_true")
    args = parser.parse_args()
    if args.freeze_us and args.audit is None:
        export_model(args.inputs, args.trades, args.folder, args.output)
    elif not args.freeze_us and args.audit:
        study(args.inputs, args.trades, args.folder, args.output, args.audit)
    else:
        parser.error("specify either the audit directory or --freeze-us")
