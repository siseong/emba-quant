"""Compare two pre-specified KOSPI forecasting signals and a fixed entry delay."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import replicate as guo
from evaluate_entry_delay import entry_candidates, holding_returns
from evaluate_korea_improvements import (
    HOLDING_MONTHS, PREDICTION_MONTHS, alpha_stats, read_hml_portfolios,
)
from korea_alpha import MODELS, load_factors
from replicate_korea import DATA, ROOT, read_monthly
from replicate_total_return import CALIBRATION, calibrated_weights, portfolio_risk


ENTRY_DELAYS = (0, 19)


def signals(returns, portfolios, forecast):
    quarter_returns = {
        bucket: guo.newsy_lags(portfolios[bucket]).sum(axis=1, min_count=4)
        for bucket in portfolios
    }
    group_sums = pd.DataFrame(quarter_returns)
    group_history = group_sums.expanding()
    group_std = group_history.std(ddof=0).shift(1)
    standardized = (group_sums - group_history.mean().shift(1)) / group_std.where(group_std > 0)
    group_signal = standardized.mean(axis=1, skipna=False)

    lags = guo.newsy_lags(returns)
    weighted_sum = lags.mul(pd.Series([4, 3, 2, 1], index=lags.columns)).sum(axis=1, min_count=4)
    recent_signal = weighted_sum - weighted_sum.expanding().mean().shift(1)

    direction = 1 - 2 * guo.is_next_month_newsy(returns.index)
    scores = {"six_portfolio_signal": group_signal, "recency_4_3_2_1": recent_signal}
    components = {"baseline": forecast["pooled_component"]}
    for name, score in scores.items():
        predictor = score * direction
        slope, _ = guo.expanding_ols(
            predictor, forecast["next_return"], pd.Series(True, index=returns.index)
        )
        components[name] = (slope * predictor).where(forecast["pooled_component"].notna())
    return pd.DataFrame(components)


def compare(components, forecast, candidates, factors, target_volatility):
    historical_mean = forecast["historical_mean"].reindex(PREDICTION_MONTHS)
    actual = forecast["next_return"].reindex(PREDICTION_MONTHS)
    predictions = components.reindex(PREDICTION_MONTHS).add(historical_mean, axis=0)
    if predictions.isna().any().any() or actual.isna().any() or historical_mean.isna().any():
        raise ValueError("The signals must share all prediction months")
    baseline_error = (actual - historical_mean).pow(2).sum()
    r2 = 1 - predictions.sub(actual, axis=0).pow(2).sum() / baseline_error

    returns_by_delay = {delay: candidates[delay].loc[HOLDING_MONTHS] for delay in ENTRY_DELAYS}
    rows, baseline = [], {}
    for name, component in components.items():
        weights, _ = calibrated_weights(component, forecast["next_return"], target_volatility)
        held_weights = weights.clip(-1, 1).loc[HOLDING_MONTHS]
        for delay, returns in returns_by_delay.items():
            gross = held_weights * returns
            if name == "baseline":
                baseline[delay] = gross
            rows.append({
                "signal": name,
                "delay_trading_days": delay,
                "prediction_n": len(predictions),
                "oos_r2_2013_2025": r2[name],
                "n": len(gross),
                "mean_monthly": gross.mean(),
                "max_drawdown_month_end": portfolio_risk(gross, held_weights)["max_drawdown"],
                **alpha_stats(gross, factors),
                **alpha_stats(gross - baseline[delay], factors, "delta_"),
            })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daily-levels", type=Path, default=ROOT / "generated/sources/krx_kospi_total_return_daily.csv")
    parser.add_argument("--monthly-levels", type=Path, default=ROOT / "generated/sources/krx_total_return_month_end.csv")
    parser.add_argument("--factor-dir", type=Path, default=ROOT / "generated/kimchi")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "generated/signal_improvements")
    args = parser.parse_args()

    returns, after_entry = holding_returns(args.daily_levels, args.monthly_levels)
    candidates, _ = entry_candidates(returns, after_entry)
    portfolios = read_hml_portfolios(args.factor_dir / "HML.csv", returns.index)
    forecast = guo.forecasts(returns)
    components = signals(returns, portfolios, forecast)
    components.index += 1
    forecast.index += 1

    price = read_monthly(DATA / "monthly_price_returns.csv")["KOSPI"]
    factors, _ = load_factors(args.factor_dir)
    factors = factors.loc[HOLDING_MONTHS, MODELS["5-factor"]]
    result = compare(components, forecast, candidates, factors, price.loc[CALIBRATION].std())

    reference = pd.read_csv(ROOT / "results/korea_entry_delay_grid.csv").query(
        "window == '2019–2025 evaluation' and delay_trading_days in @ENTRY_DELAYS"
    )
    fields = ["alpha_monthly", "alpha_ci95_low", "alpha_ci95_high", "max_drawdown_month_end"]
    baseline = result[result["signal"].eq("baseline")]
    np.testing.assert_allclose(baseline[fields], reference[fields], rtol=0, atol=1e-12)
    fit = pd.read_csv(ROOT / "results/table4_price_vs_total.csv").query(
        "market == 'KOSPI' and window == '2013–2025' and method == 6 and return_kind == 'total_return'"
    )
    np.testing.assert_allclose(baseline["oos_r2_2013_2025"], fit["oos_r2"].iloc[0], rtol=0, atol=1e-12)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output_dir / "korea_signal_improvements.csv", index=False)
    print(result.round(6).to_string(index=False))


if __name__ == "__main__":
    main()
