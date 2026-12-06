"""Compare entry delays on KOSPI and transfer its 19-day rule to KOSDAQ."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import replicate as guo
from evaluate_korea_improvements import HOLDING_MONTHS, alpha_stats
from korea_alpha import MODELS, load_factors
from replicate_korea import DATA, ROOT, US_MONTHS, read_monthly
from replicate_total_return import CALIBRATION, calibrated_weights, portfolio_risk


TRAINING_MONTHS = pd.period_range(CALIBRATION.start, CALIBRATION.stop, freq="M")
MONTHS = TRAINING_MONTHS.append(HOLDING_MONTHS)
EVALUATION_WINDOW = "2019–2025 evaluation"


def holding_returns(daily_path, monthly_path, market="KOSPI"):
    daily = pd.read_csv(daily_path, parse_dates=["trade_date"]).set_index("trade_date")[market]
    if (not daily.index.is_monotonic_increasing or not daily.index.is_unique
            or not np.isfinite(daily).all() or (daily <= 0).any()):
        raise ValueError(f"Invalid daily {market} total-return index history")
    monthly = read_monthly(monthly_path)
    frame = daily.rename("close").to_frame()
    frame["trade_date"] = frame.index
    frame["month"] = frame.index.to_period("M")
    grouped = frame.groupby("month")
    month_ends = grouped[["close", "trade_date"]].last()
    if not month_ends.index.equals(monthly.index) or not month_ends["trade_date"].eq(
        pd.to_datetime(monthly["month_end_trade_date"])
    ).all():
        raise ValueError("Daily and monthly KRX trading dates differ")
    np.testing.assert_allclose(month_ends["close"], monthly[market], rtol=0, atol=1e-10)

    frame["days_waited"] = grouped.cumcount() + 1
    entry = frame.pivot(index="month", columns="days_waited", values="close")
    after_entry = entry.rdiv(month_ends["close"], axis=0).sub(1)
    return month_ends["close"].pct_change(fill_method=None).iloc[1:], after_entry


def entry_candidates(market_returns, after_entry):
    affected = MONTHS.month.isin(US_MONTHS)
    relevant_closes = after_entry.loc[MONTHS[affected]]
    last_day = int(relevant_closes.notna().sum(axis=1).max())
    candidates = {0: market_returns.reindex(MONTHS)}
    for delay in range(1, last_day):
        after_wait = after_entry[delay].reindex(MONTHS).fillna(0)
        candidates[delay] = candidates[0].where(~affected, after_wait)
    # A wait at least as long as the longest month produces this same policy.
    candidates[last_day] = candidates[0].where(~affected, 0.0)
    return candidates, last_day


def compare(candidates, weights, factors, last_day, samples):
    baseline = candidates[0] * weights
    rows = []
    for window, dates in samples.items():
        controls = factors.loc[dates]
        for delay, market_return in candidates.items():
            result = market_return.loc[dates] * weights.loc[dates]
            rows.append({
                "window": window, "delay_trading_days": delay,
                "rule": "skip_quarter_openers" if delay == last_day else "enter_after_delay",
                "n": len(result),
                "mean_monthly": result.mean(),
                "max_drawdown_month_end": portfolio_risk(result, weights.loc[dates])["max_drawdown"],
                **alpha_stats(result, controls),
                **alpha_stats(result - baseline.loc[dates], controls, "delta_"),
            })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", choices=["KOSPI", "KOSDAQ"], default="KOSPI")
    parser.add_argument("--daily-levels", type=Path)
    parser.add_argument("--monthly-levels", type=Path, default=ROOT / "generated/sources/krx_total_return_month_end.csv")
    parser.add_argument("--factor-dir", type=Path, default=ROOT / "generated/kimchi")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "generated/entry_delay")
    args = parser.parse_args()

    market = args.market
    default_filename = "krx_kospi_total_return_daily.csv" if market == "KOSPI" else "krx_total_return_daily.csv"
    daily_path = args.daily_levels or ROOT / "generated/sources" / default_filename
    market_returns, after_entry = holding_returns(daily_path, args.monthly_levels, market)
    forecast = guo.forecasts(market_returns)
    forecast.index += 1
    price_returns = read_monthly(DATA / "monthly_price_returns.csv")[market]
    weights, _ = calibrated_weights(
        forecast["pooled_component"], forecast["next_return"], price_returns.loc[CALIBRATION].std()
    )
    weights = weights.clip(-1, 1).reindex(MONTHS)
    factors, _ = load_factors(args.factor_dir)
    factors = factors.reindex(MONTHS)[MODELS["5-factor"]]
    if weights.isna().any() or factors.isna().any().any():
        raise ValueError("Missing calibration or evaluation weights or factors")

    candidates, last_day = entry_candidates(market_returns, after_entry)
    samples = {EVALUATION_WINDOW: HOLDING_MONTHS}
    if market == "KOSPI":
        samples = {"2015–2018 selection": TRAINING_MONTHS, **samples}
    else:
        # Transfer the KOSPI choice intact and evaluate it against the KOSDAQ baseline.
        candidates = {delay: candidates[delay] for delay in (0, 19)}
    grid = compare(candidates, weights, factors, last_day, samples)
    original = pd.read_csv(ROOT / "results/korea_alpha_price_vs_total.csv").query(
        "market == @market and return_kind == 'total_return' and position_rule == 'limit_1x' and model == '5-factor'"
    ).iloc[0]
    fields = ["alpha_monthly", "alpha_ci95_low", "alpha_ci95_high"]
    evaluation = grid[grid["window"].eq(EVALUATION_WINDOW)]
    baseline = evaluation[evaluation["delay_trading_days"].eq(0)].iloc[0]
    np.testing.assert_allclose(baseline[fields].astype(float), original[fields].astype(float), atol=1e-12)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    if market == "KOSDAQ":
        grid.to_csv(args.output_dir / "korea_entry_delay_kosdaq.csv", index=False)
        print(grid.round(6).to_string(index=False))
    else:
        training = grid[grid["window"].eq("2015–2018 selection")]
        training_pick = int(training.loc[training["alpha_monthly"].idxmax(), "delay_trading_days"])
        evaluation_pick = int(evaluation.loc[evaluation["alpha_monthly"].idxmax(), "delay_trading_days"])
        grid["chosen_on_2015_2018"] = grid["delay_trading_days"].eq(training_pick)
        grid["highest_in_2019_2025"] = grid["delay_trading_days"].eq(evaluation_pick)
        grid.to_csv(args.output_dir / "korea_entry_delay_grid.csv", index=False)
        print("Largest quarter-opening month:", last_day, "trading days")
        print("Training selection:", training_pick, "| Retrospective evaluation selection:", evaluation_pick)
        print(grid[grid["delay_trading_days"].isin([0, 5, last_day, training_pick, evaluation_pick])]
              .round(6).to_string(index=False))


if __name__ == "__main__":
    main()
