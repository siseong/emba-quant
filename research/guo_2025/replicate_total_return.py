"""Compare price and dividend-reinvested returns on matched Korean samples."""
import argparse
from pathlib import Path

import pandas as pd

import replicate as guo
from korea_alpha import MODELS, load_factors
from replicate_korea import DATA, ROOT, TABLE4_WINDOWS, compare_table4, read_monthly


EVALUATION = "2019-01", "2025-12"
WINDOWS = {**TABLE4_WINDOWS, "2019–2025": EVALUATION}
CALIBRATION = slice("2015-01", "2018-12")
MARKETS = ("KOSPI", "KOSDAQ")


def calibrated_weights(component, returns, target_volatility):
    calibration = (component * returns).loc[CALIBRATION].dropna()
    if len(calibration) != 48 or calibration.std() <= 0 or not target_volatility > 0:
        raise ValueError("Incomplete or degenerate position calibration")
    scale = target_volatility / calibration.std()
    return component * scale, scale


def compare_alpha(market, pair, factors):
    calibrated_target = pair["price"].loc[CALIBRATION].std()
    expected = pd.period_range(*EVALUATION, freq="M")
    records, portfolio_results = [], []
    for kind, returns in pair.items():
        forecast = guo.forecasts(returns)
        forecast.index += 1
        component = forecast["pooled_component"]
        weights, scale = calibrated_weights(component, forecast["next_return"], calibrated_target)
        position_rules = {"uncapped": weights, "limit_1x": weights.clip(-1, 1)}
        for rule, weight in position_rules.items():
            portfolio = (weight * forecast["next_return"]).rename("gross_return")
            joined = portfolio.to_frame().join(factors).loc[EVALUATION[0]:EVALUATION[1]].dropna()
            if not joined.index.equals(expected):
                raise ValueError(f"Incomplete factor match for {market}, {kind}, {rule}")
            held_weight = weight.loc[joined.index]
            portfolio_results.append(joined[["gross_return"]].assign(
                market=market, return_kind=kind, position_rule=rule, weight=held_weight,
            ))
            for label, columns in MODELS.items():
                model = guo.robust_ols(joined["gross_return"], joined[columns])
                low, high = model.conf_int().loc["const"]
                records.append({
                    "market": market, "return_kind": kind, "position_rule": rule,
                    "model": label, "n": int(model.nobs),
                    "alpha_monthly": model.params["const"], "hc1_t": model.tvalues["const"],
                    "alpha_ci95_low": low, "alpha_ci95_high": high, "calibration_n": 48,
                    "calibration_scale": scale, "max_abs_weight": held_weight.abs().max(),
                })
    return records, portfolio_results


def portfolio_risk(returns, weights):
    wealth = (1 + returns).cumprod()
    drawdown = (wealth / wealth.cummax().clip(lower=1) - 1).min()
    # Enter from cash at the start of the evaluation window.
    turnover = weights.diff().abs()
    turnover.iloc[0] = abs(weights.iloc[0])
    return {
        "n": len(returns), "mean_monthly": returns.mean(), "max_drawdown": drawdown,
        "mean_monthly_turnover": turnover.mean(), "max_abs_weight": weights.abs().max(),
    }


def summarize_risk(monthly):
    records = []
    dimensions = ["market", "return_kind", "position_rule"]
    for keys, sample in monthly.groupby(dimensions, sort=False):
        records.append({
            **dict(zip(dimensions, keys)), "n": len(sample),
            **portfolio_risk(sample["gross_return"], sample["weight"]),
        })
    return pd.DataFrame(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--krx-levels", type=Path, default=ROOT / "generated/sources/krx_total_return_month_end.csv")
    parser.add_argument("--factor-dir", type=Path, default=ROOT / "generated/kimchi")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "generated/total_return")
    args = parser.parse_args()
    price = read_monthly(DATA / "monthly_price_returns.csv")
    levels = read_monthly(args.krx_levels)
    if not price["month_end_trade_date"].loc[levels.index].eq(levels["month_end_trade_date"]).all():
        raise ValueError("Price and total-return month-end dates differ")
    total = levels[list(MARKETS)].pct_change(fill_method=None).iloc[1:]
    expected = pd.period_range("2011-02", "2025-12", freq="M")
    if not total.index.equals(expected) or total.isna().any().any():
        raise ValueError("Invalid KRX total-return sample")
    factors, _ = load_factors(args.factor_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    predictions, alphas, portfolio_results = [], [], []
    for market in MARKETS:
        ratios = read_monthly(DATA / f"kosis_{market.lower()}_valuation.csv")
        pair = pd.DataFrame({"price": price.loc[total.index, market], "total_return": total[market]})
        if pair.isna().any().any():
            raise ValueError(f"Price history incomplete for {market}")
        for label, returns in pair.items():
            rows, _ = compare_table4(market, returns, ratios, windows=WINDOWS)
            for row in rows:
                if row["sample"] == "all_available_months":
                    if row["n"] != len(pd.period_range(*WINDOWS[row["window"]], freq="M")):
                        raise ValueError(f"Incomplete price/TR comparison for {market}, {label}")
                    predictions.append({**row, "return_kind": label})
        rows, portfolios = compare_alpha(market, pair, factors)
        alphas.extend(rows)
        portfolio_results.extend(portfolios)

    results = pd.DataFrame(predictions)
    results.to_csv(args.output_dir / "table4_price_vs_total.csv", index=False)
    alpha_results = pd.DataFrame(alphas)
    alpha_results.to_csv(args.output_dir / "korea_alpha_price_vs_total.csv", index=False)
    monthly = pd.concat(portfolio_results).rename_axis("holding_month")
    monthly.to_csv(args.output_dir / "market_timing_price_vs_total_monthly.csv")
    summarize_risk(monthly).to_csv(args.output_dir / "korea_total_return_risk.csv", index=False)
    print(results[results["window"].eq("2013–2025")].pivot(
        index="method", columns=["market", "return_kind"], values="oos_r2"
    ).mul(100).round(3))
    print(alpha_results.round(6).to_string(index=False))


if __name__ == "__main__":
    main()
