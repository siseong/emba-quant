"""Run the Korean Guo (2025) market-timing experiments."""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

import replicate as guo


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PRICE_METHODS = {1: "raw_split", 2: "split_ols", 3: "split_mean", 5: "pooled_ols", 6: "pooled_mean"}
US_MONTHS = (1, 4, 7, 10)
WINDOWS = {"2013–2021": ("2013-01", "2021-12"), "2022–2025": ("2022-01", "2025-12")}
US_SIGNAL_WINDOW = {"2013–2021-06": ("2013-01", "2021-06")}
TABLE4_WINDOWS = {**WINDOWS, "2013–2025": ("2013-01", "2025-12")}


def read_monthly(path):
    frame = pd.read_csv(path, index_col="month")
    frame.index = pd.PeriodIndex(frame.index, freq="M")
    expected = pd.period_range(frame.index[0], frame.index[-1], freq="M")
    if not frame.index.equals(expected):
        raise ValueError(f"Missing, duplicate or unsorted months in {path}")
    return frame


def compare_pattern(returns):
    lags = guo.newsy_lags(returns)
    target = returns.shift(-1)
    newsy = guo.is_next_month_newsy(returns.index)
    interaction = lags.mul(newsy, axis=0).add_suffix("_x_am")
    models = {
        "all": guo.robust_ols(target, lags),
        "newsy": guo.robust_ols(target[newsy], lags[newsy]),
        "other": guo.robust_ols(target[~newsy], lags[~newsy]),
        "difference": guo.robust_ols(target, lags.join(interaction).join(newsy.astype(float))),
    }
    return [
        {"group": group, "term": term, "coefficient": model.params[term],
         "hc1_t": model.tvalues[term], "n": int(model.nobs)}
        for group, model in models.items()
        for term in (interaction.columns if group == "difference" else lags.columns)
    ]


def oos_score(actual, baseline, forecast):
    return 1 - (actual - forecast).pow(2).sum() / (actual - baseline).pow(2).sum()


def add_us_forecast(forecast, us_signal):
    # At Korea's last close of month t, use the US signal already available
    # at its previous month-end. This avoids time-zone and holiday overlap.
    x = forecast[["signal"]].join(us_signal.shift(1).rename("us_signal"))
    x["const"] = 1.0
    y = forecast["next_return"]
    available = x.notna().all(axis=1) & y.notna()
    prediction = pd.Series(np.nan, index=x.index)
    for month in x.index[x.notna().all(axis=1)]:
        train = (x.index < month) & available
        if train.sum() < 24:
            continue
        coefficients = np.linalg.lstsq(x.loc[train], y.loc[train], rcond=None)[0]
        prediction.loc[month] = x.loc[month, ["signal", "us_signal"]] @ coefficients[:2]
    return forecast["historical_mean"] + prediction


def evaluate(market, forecast, method_columns, windows):
    outputs = []
    holding_month = forecast.index + 1
    for label, (start, end) in windows.items():
        rows = (holding_month >= start) & (holding_month <= end)
        sample = forecast.loc[rows, ["next_return", "historical_mean", *method_columns.values()]].dropna()
        for method, column in method_columns.items():
            outputs.append({
                "market": market, "window": label, "method": method, "n": len(sample),
                "oos_r2": oos_score(sample["next_return"], sample["historical_mean"], sample[column]),
            })
    return outputs


def simulate(market, forecast, windows):
    raw = forecast["pooled_component"] * forecast["next_return"]
    holding_month = forecast.index + 1
    # Require five years of prior realized strategy months before using a
    # return to size the position. Early expanding fits can be unstable.
    prior_months = raw.notna().cumsum().shift(1, fill_value=0)
    calibration = (holding_month <= "2012-12") & raw.notna() & (prior_months >= 60)
    multiplier = forecast.loc[calibration, "next_return"].std() / raw[calibration].std()
    forecast["strategy_weight"] = forecast["pooled_component"] * multiplier
    forecast["strategy_gross_return"] = raw * multiplier
    outputs = []
    for label, (start, end) in windows.items():
        rows = (holding_month >= start) & (holding_month <= end)
        sample = forecast.loc[rows, ["strategy_gross_return", "next_return", "strategy_weight"]].dropna()
        strategy = sample["strategy_gross_return"]
        outputs.append({
            "market": market, "window": label, "n": len(sample),
            "strategy_mean_monthly": strategy.mean(), "strategy_sd_monthly": strategy.std(),
            "market_mean_monthly": sample["next_return"].mean(),
            "short_months": int((sample["strategy_weight"] < 0).sum()),
            "max_abs_weight": sample["strategy_weight"].abs().max(),
            "calibration_scale": multiplier, "calibration_n": int(calibration.sum()),
        })
    return outputs


def valuation_forecast(ratios, forecast_index):
    if not ratios.index.is_unique:
        raise ValueError("Duplicate valuation months")
    ratios = ratios.reindex(forecast_index).shift(1)
    # These are proxies calculated from index-level published ratios.
    # Lag one month because historical release timestamps were unavailable.
    dp = ratios["dy_pct"] / 100
    ep = 1 / ratios["per"].where(ratios["per"] > 0)
    bm = 1 / ratios["pbr"].where(ratios["pbr"] > 0)
    payout = (dp / ep).expanding().mean()
    roe = (ep / bm).expanding().mean()
    growth = (1 - payout) * roe
    return ((dp + growth) + (ep * payout + growth) + roe * (1 + payout * (bm - 1))) / 36


def compare_table4(market, returns, ratios, windows=TABLE4_WINDOWS):
    forecast = guo.forecasts(returns)
    methods = pd.DataFrame({method: forecast[column] for method, column in PRICE_METHODS.items()})
    methods[0] = valuation_forecast(ratios, forecast.index)
    methods[4] = forecast["split_component"] + methods[0]
    methods[7] = forecast["pooled_component"] + methods[0]
    methods = methods.reindex(columns=range(8))
    available = list(methods.columns)
    actual = forecast["next_return"]
    baseline = forecast["historical_mean"]
    comparison = methods.assign(actual=actual, baseline=baseline)
    comparison.index = comparison.index + 1
    comparison.index.name = "holding_month"
    rows = []
    for label, (start, end) in windows.items():
        expected = pd.period_range(start, end, freq="M")
        for panel, columns in (("all_available_months", available), ("price_methods_full", list(PRICE_METHODS))):
            sample = comparison.loc[start:end, [*columns, "actual", "baseline"]].dropna()
            if sample.empty or (panel == "price_methods_full" and not sample.index.equals(expected)):
                raise ValueError(f"Incomplete evaluation sample for {market}, {label}, {panel}")
            actual = sample["actual"]
            tss = (actual - sample["baseline"]).pow(2).sum()
            scores = 1 - sample[columns].sub(actual, axis=0).pow(2).sum() / tss
            rows.extend(
                {"market": market, "window": label, "sample": panel, "n": len(sample),
                 "method": method, "oos_r2": scores.get(method, None)}
                for method in range(8)
            )
    return rows, comparison.assign(market=market)


def forecasts_for_calendar(returns, months):
    # Use only completed news-month returns within the trailing 12 months.
    # With four US months this equals the original strategy's four lags.
    marked = returns.where(returns.index.month.isin(months))
    sum_returns = marked.rolling(12, min_periods=len(months)).sum()
    target = returns.shift(-1)
    newsy = pd.Series((returns.index + 1).month.isin(months), index=returns.index)
    direction = 1 - 2 * newsy
    signal = (sum_returns - sum_returns.expanding().mean().shift(1)) * direction
    slope, _ = guo.expanding_ols(signal, target, pd.Series(True, index=returns.index))
    first_fit = (sum_returns.notna() & target.notna()).idxmax() + 6
    component = (slope * signal).where(returns.index >= first_fit)
    baseline = returns.expanding().mean()
    return pd.DataFrame({
        "next_return": target, "historical_mean": baseline, "pooled_component": component,
        "pooled_mean": baseline + component, "news_month": newsy,
    })


def read_calendars():
    counts = pd.read_csv(DATA / "dart_preliminary_monthly_counts.csv", index_col="year")
    counts.columns = counts.columns.astype(int)
    if (list(counts.index) != list(range(2008, 2013))
            or list(counts.columns) != list(range(1, 13))
            or counts.isna().any().any() or (counts < 0).any().any()):
        raise ValueError("Unexpected DART monthly counts")
    totals = counts.sum()
    korea = tuple(int(totals.loc[start:start + 2].idxmax()) for start in US_MONTHS)
    runner_up = int(totals.loc[10:12].drop(korea[-1]).idxmax())
    alternative = (*korea[:3], runner_up)
    calendars = {"US": US_MONTHS, "KR": korea, "Union": tuple(sorted(set(US_MONTHS) | set(korea)))}
    sensitivity = {"KR Q4 runner-up": alternative, "Union Q4 runner-up": tuple(sorted(set(US_MONTHS) | set(alternative)))}
    return calendars, sensitivity


def compare_calendars(market, returns, published, calendars, sensitivity):
    models = {
        label: forecasts_for_calendar(returns, months)
        for label, months in (calendars | sensitivity).items()
    }
    np.testing.assert_allclose(
        models["US"]["pooled_mean"], published["pooled_mean"], rtol=1e-9, atol=1e-12,
        equal_nan=True,
    )
    baseline = published[["next_return", "historical_mean"]].join(
        pd.DataFrame({name: value["pooled_mean"] for name, value in models.items()})
    )
    baseline.index += 1
    rows = []
    for name, frame in models.items():
        months = (calendars | sensitivity)[name]
        for record in simulate(market, frame, WINDOWS):
            label = record["window"]
            start, end = WINDOWS[label]
            sample = baseline.loc[start:end].dropna()
            if len(sample) != len(pd.period_range(start, end, freq="M")):
                raise ValueError(f"Incomplete calendar sample for {market}, {label}")
            rows.append({
                **record, "calendar": name, "months": " ".join(map(str, months)),
                "oos_r2": oos_score(sample["next_return"], sample["historical_mean"], sample[name]),
            })
    monthly = []
    for name, frame in models.items():
        monthly.append(frame.assign(market=market, calendar=name, holding_month=frame.index + 1))
    return rows, monthly


def read_us_signal(path):
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != guo.FILES["strategy.tab"][1]:
            raise ValueError("US input differs from the Dataverse replication file")
    us = pd.read_csv(path, sep="\t").dropna(how="all")
    dates = pd.to_datetime(us.pop("date").astype(int), format="%Y%m")
    us = guo.monthly(us, dates)
    return guo.forecasts(us["vwretd"].fillna(us["ret_gfd"]).loc["1998-01":"2021-06"])["signal"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "generated/korea")
    parser.add_argument("--us-input", type=Path, help="Local copy of Dataverse strategy.tab")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    us_path = args.us_input
    if us_path is None:
        us_path = args.output_dir / "input/strategy.tab"
        guo.prepare_inputs(us_path.parent, ("strategy.tab",))
    us_signal = read_us_signal(us_path)

    prices = read_monthly(DATA / "monthly_price_returns.csv")
    if (prices.index[0] != pd.Period("1998-01", freq="M")
            or prices.index[-1] != pd.Period("2025-12", freq="M")
            or prices[["KOSPI", "KOSDAQ"]].isna().any().any()):
        raise ValueError("Expected complete KOSPI and KOSDAQ monthly returns for 1998–2025")
    calendars, sensitivity = read_calendars()
    table2, table4, gross, joint, calendar = [], [], [], [], []
    forecast_details, table4_details, calendar_details = [], [], []
    for market in ("KOSPI", "KOSDAQ"):
        returns = prices[market]
        ratios = read_monthly(DATA / f"kosis_{market.lower()}_valuation.csv")
        forecast = guo.forecasts(returns)
        table2.extend({"market": market, **row} for row in compare_pattern(returns))
        rows, table4_frame = compare_table4(market, returns, ratios)
        table4.extend(rows)
        table4_details.append(table4_frame)
        gross.extend(simulate(market, forecast, WINDOWS))

        forecast["korea_and_us"] = add_us_forecast(forecast, us_signal)
        signals = {"KR only": "pooled_mean", "KR + US": "korea_and_us"}
        joint.extend(evaluate(market, forecast, signals, US_SIGNAL_WINDOW))
        forecast_details.append(forecast.assign(market=market, holding_month=forecast.index + 1))

        rows, details = compare_calendars(market, returns, forecast, calendars, sensitivity)
        calendar.extend(rows)
        calendar_details.extend(details)

    summaries = {
        "table2_pattern": table2, "table4_korea": table4, "market_timing_gross": gross,
        "us_signal_comparison": joint, "calendar_comparison": calendar,
    }
    for file, rows in summaries.items():
        pd.DataFrame(rows).to_csv(args.output_dir / f"{file}.csv", index=False)
    for file, frames in (
        ("market_timing_monthly", forecast_details), ("table4_monthly_forecasts", table4_details),
        ("calendar_monthly_forecasts", calendar_details),
    ):
        pd.concat(frames).to_csv(args.output_dir / f"{file}.csv")
    if len(joint) != 4 or any(record["n"] != 102 for record in joint):
        raise ValueError("Unexpected US signal comparison sample")
    results = pd.DataFrame(table4)
    results = results[results["sample"].eq("all_available_months")]
    print(results.pivot(index="method", columns=["market", "window"], values="oos_r2").mul(100).round(3))
    print(f"Results written to {args.output_dir}")


if __name__ == "__main__":
    main()
