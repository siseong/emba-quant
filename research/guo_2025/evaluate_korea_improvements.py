"""Compare pre-specified Korean Guo strategy variants on matched holding months."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import replicate as guo
from korea_alpha import MODELS, load_factors
from replicate_korea import DATA, ROOT, US_MONTHS, forecasts_for_calendar, read_monthly, valuation_forecast
from replicate_total_return import CALIBRATION, EVALUATION, calibrated_weights, portfolio_risk


EVAL = slice(*EVALUATION)
HOLDING_MONTHS = pd.period_range(*EVALUATION, freq="M")
PREDICTION_MONTHS = pd.period_range("2013-01", "2025-12", freq="M")
BUCKETS = {
    "S1": ("small", "low"), "S2": ("small", "middle"), "S3": ("small", "high"),
    "B1": ("big", "low"), "B2": ("big", "middle"), "B3": ("big", "high"),
}


def alpha_stats(returns, factors, prefix=""):
    if not returns.index.equals(factors.index) or returns.isna().any():
        raise ValueError("Returns and five factors must cover the same holding months")
    model = guo.robust_ols(returns, factors)
    low, high = model.conf_int().loc["const"]
    return {
        f"{prefix}alpha_monthly": model.params["const"],
        f"{prefix}alpha_ci95_low": low,
        f"{prefix}alpha_ci95_high": high,
    }


def fx_volatility(path, month_end):
    daily = pd.read_csv(path, index_col="observation_date", parse_dates=True)["DEXKOUS"].dropna()
    if not daily.index.is_unique or not daily.index.is_monotonic_increasing or (daily <= 0).any():
        raise ValueError("Invalid FRED DEXKOUS series")
    # Use the previous available New York observation at each Korean close.
    # A same-date New York noon rate is after the Seoul market close.
    rolling = np.log(daily).diff().rolling(20).std().dropna()
    dates = pd.DatetimeIndex(pd.to_datetime(month_end))
    aligned = pd.merge_asof(
        pd.DataFrame({"observed_date": dates}),
        rolling.rename("volatility").rename_axis("observed_date").reset_index(),
        on="observed_date", allow_exact_matches=False,
    )
    result = pd.Series(aligned["volatility"].to_numpy(), index=month_end.index + 1)
    calibration = result.loc[CALIBRATION].dropna()
    if len(calibration) != 48 or result.loc[EVAL].isna().any():
        raise ValueError("FX history needs all calibration and evaluation months")
    return result, calibration.quantile(.75)


def read_hml_portfolios(path, months=HOLDING_MONTHS):
    columns = ["section", "date", "frequency", "weight", "bucket", "ret"]
    source = pd.read_csv(path, usecols=columns).query("frequency == 'monthly' and weight == 'vw'")
    portfolios = source[source["section"].eq("construction_bucket_returns")].pivot(
        index="date", columns="bucket", values="ret",
    )
    portfolios.index = pd.PeriodIndex(pd.to_datetime(portfolios.index), freq="M")
    portfolios = portfolios.reindex(index=months, columns=list(BUCKETS))
    if portfolios.isna().any().any():
        raise ValueError("Incomplete historical HML portfolio coverage")
    # Verify which B/M end of the sort each label represents.
    hml = source[source["section"].eq("returns")].set_index("date")["ret"]
    hml.index = pd.PeriodIndex(pd.to_datetime(hml.index), freq="M")
    constructed = (portfolios["S3"] + portfolios["B3"] - portfolios["S1"] - portfolios["B1"]) / 2
    np.testing.assert_allclose(constructed, hml.reindex(months), atol=1e-12)
    return portfolios


def index_strategies(forecast, ratios, target_volatility, fx, cutoff, cap_calendar_months, returns):
    actual = forecast["next_return"]
    baseline_score = forecast["pooled_component"]
    baseline, _ = calibrated_weights(baseline_score, actual, target_volatility)
    baseline = baseline.clip(-1, 1)

    lagged_pbr = ratios["pbr"].where(ratios["pbr"] > 0).shift(1)
    prior_median = lagged_pbr.expanding().median().shift(1)
    pbr_bias = np.sign(prior_median - lagged_pbr)
    pbr_bias.index += 1
    if pbr_bias.reindex(HOLDING_MONTHS).isna().any():
        raise ValueError("Incomplete lagged PBR")
    pbr_cut = baseline.mul(pbr_bias).lt(0)
    fx_cut = fx.gt(cutoff)
    strategies = {
        "baseline": (baseline, 0, forecast["pooled_mean"]),
        "pbr_filter": (baseline.where(~pbr_cut, baseline * .5), int(pbr_cut.loc[EVAL].sum()), None),
        "fx_volatility_filter": (
            baseline.where(~fx_cut, baseline * .5), int(fx_cut.loc[EVAL].sum()), None,
        ),
    }

    value = valuation_forecast(ratios, forecast.index - 1)
    value.index += 1
    candidates = {"valuation_combined": baseline_score + value, "valuation_only": value}
    if cap_calendar_months:
        calendar = forecasts_for_calendar(returns, cap_calendar_months)
        calendar.index += 1
        candidates["cap_weighted_calendar"] = calendar["pooled_mean"]
    for name, prediction in candidates.items():
        component = prediction - forecast["historical_mean"]
        weights, _ = calibrated_weights(component, actual, target_volatility)
        strategies[name] = (weights.clip(-1, 1), None, prediction)
    return strategies


def summarize_strategies(strategies, forecast, factors, cutoff, cap_calendar_months):
    actual = forecast["next_return"].loc[EVAL]
    baseline_returns = strategies["baseline"][0].loc[EVAL] * actual
    prediction_sample = forecast.loc[PREDICTION_MONTHS, ["next_return", "historical_mean"]]
    forecast_error = (prediction_sample["next_return"] - prediction_sample["historical_mean"]).pow(2).sum()
    rows, monthly = [], []
    for name, (weights, cut_months, prediction) in strategies.items():
        weights = weights.loc[EVAL]
        strategy_return = weights * actual
        r2 = None
        if prediction is not None:
            prediction = prediction.reindex(PREDICTION_MONTHS)
            if prediction.notna().all():
                r2 = 1 - (prediction - prediction_sample["next_return"]).pow(2).sum() / forecast_error
        rows.append({
            "strategy": name, **portfolio_risk(strategy_return, weights),
            "mean_abs_weight": weights.abs().mean(), "half_weight_months": cut_months,
            "oos_r2_2013_2025": r2,
            "fx_volatility_cutoff": cutoff if name == "fx_volatility_filter" else None,
            "calendar": " ".join(map(str, cap_calendar_months if name == "cap_weighted_calendar" else US_MONTHS)),
            **alpha_stats(strategy_return, factors),
            **alpha_stats(strategy_return - baseline_returns, factors, "delta_"),
        })
        monthly.append(pd.DataFrame({
            "strategy": name, "weight": weights, "gross_return": strategy_return,
        }).rename_axis("holding_month"))
    return pd.DataFrame(rows), pd.concat(monthly)


def summarize_buckets(portfolios, weights, factors):
    rows, monthly = [], []
    for bucket, (size, book_to_market) in BUCKETS.items():
        passive = portfolios[bucket]
        timed = passive * weights
        rows.append({
            "bucket": bucket, "size": size, "book_to_market": book_to_market,
            **portfolio_risk(timed, weights),
            **alpha_stats(timed, factors),
            **alpha_stats(passive, factors, "buy_hold_"),
            **alpha_stats(timed - passive, factors, "timing_minus_buy_hold_"),
        })
        monthly.append(pd.DataFrame({
            "bucket": bucket, "weight": weights, "gross_return": timed, "buy_hold_return": passive,
        }).rename_axis("holding_month"))
    return pd.DataFrame(rows), pd.concat(monthly)


def read_cap_calendar_months(path):
    calendar = pd.read_csv(path).set_index("month").reindex(range(1, 13))
    if not calendar["full_training_window"].eq(True).all():
        raise ValueError("Disclosure calendar needs all 20 training quarters from 2008 to 2012")
    with_filings = calendar.loc[calendar["filings"].gt(0), "match_rate"]
    if with_filings.isna().any() or (with_filings < .9).any():
        raise ValueError("Disclosure calendar needs ≥90% capitalization matches in every calendar month")
    caps = [calendar.loc[m:m + 2, "matched_cap_krw"] for m in US_MONTHS]
    if any(values.isna().any() or not values.max() > 0 for values in caps):
        raise ValueError("Disclosure calendar needs positive capitalization in every quarter")
    return tuple(int(values.idxmax()) for values in caps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--krx-levels", type=Path, default=ROOT / "generated/sources/krx_total_return_month_end.csv")
    parser.add_argument("--factor-dir", type=Path, default=ROOT / "generated/kimchi")
    parser.add_argument("--fx", type=Path, default=ROOT / "generated/improvements/fred_dexkous_daily.csv")
    parser.add_argument("--cap-calendar", type=Path)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "generated/improvements")
    args = parser.parse_args()

    levels = read_monthly(args.krx_levels)
    price = read_monthly(DATA / "monthly_price_returns.csv")
    if not levels["month_end_trade_date"].eq(price["month_end_trade_date"].reindex(levels.index)).all():
        raise ValueError("KOSPI price and total-return month-ends differ")
    returns = levels["KOSPI"].pct_change(fill_method=None).iloc[1:]
    if not returns.index.equals(pd.period_range("2011-02", "2025-12", freq="M")) or returns.isna().any():
        raise ValueError("Unexpected KOSPI total-return coverage")
    forecast = guo.forecasts(returns)
    forecast.index += 1
    factors, _ = load_factors(args.factor_dir)
    factors = factors.reindex(HOLDING_MONTHS)[MODELS["5-factor"]]
    if factors.isna().any().any():
        raise ValueError("Incomplete KIMCHI five-factor coverage")
    ratios = read_monthly(DATA / "kosis_kospi_valuation.csv")
    target_volatility = price["KOSPI"].loc[CALIBRATION].std()
    fx, cutoff = fx_volatility(args.fx, levels.loc["2014-12":"2025-11", "month_end_trade_date"])
    cap_calendar_months = read_cap_calendar_months(args.cap_calendar) if args.cap_calendar else None

    strategies = index_strategies(forecast, ratios, target_volatility, fx, cutoff, cap_calendar_months, returns)
    results, monthly = summarize_strategies(strategies, forecast, factors, cutoff, cap_calendar_months)
    buckets = read_hml_portfolios(args.factor_dir / "HML.csv")
    bucket_results, bucket_monthly = summarize_buckets(buckets, strategies["baseline"][0].loc[EVAL], factors)

    reference = pd.read_csv(ROOT / "results/korea_alpha_price_vs_total.csv").query(
        "market == 'KOSPI' and return_kind == 'total_return' and position_rule == 'limit_1x' and model == '5-factor'"
    ).iloc[0]
    fields = ["alpha_monthly", "alpha_ci95_low", "alpha_ci95_high"]
    np.testing.assert_allclose(results.loc[0, fields].astype(float), reference[fields].astype(float), atol=1e-12)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.output_dir / "korea_improvement_comparison.csv", index=False)
    bucket_results.to_csv(args.output_dir / "korea_size_value_timing.csv", index=False)
    monthly.to_csv(args.output_dir / "improvement_monthly.csv")
    bucket_monthly.to_csv(args.output_dir / "size_value_monthly.csv")
    print(results.round(6).to_string(index=False))
    print(bucket_results.round(6).to_string(index=False))


if __name__ == "__main__":
    main()
