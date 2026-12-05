"""Reproduce Guo Tables 3, 5 and 6 and apply the regressions to Korean indices."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import replicate as guo
from replicate_korea import DATA, ROOT, WINDOWS, read_monthly
from sources.prepare_market_prices import read_daily_closes


EXTRA_FILES = {
    "daily.tab": (
        "10802961", "bda14171463763005e2486c3ccb5272f4cf5c62a2ba236cefa24714108a941cf"
    ),
    "table3.csv": (
        "10802942", "15fe3dc78eb786d483b9b1160e27901d84aa06e5a69095f38c40fffe0117e0ae"
    ),
    "table5.csv": (
        "10802960", "0efe6cbae3951286f3767828d09c943d7c19b9d7f07f37b8c1318d0d7ac0c858"
    ),
    "table6.csv": (
        "10802975", "cfc9639e34cb670f87901f13096fcb90a2e6cfca30ef006b4c8de6e3e066d95a"
    ),
}
NAME_MAP = {
    "vwretd_prevq1_t4q": "news_sum",
    "vwretd_prevq1_t4q_x_am1_flag": "news_sum_x_news",
    "vwretd_t0_11m": "all_months_sum",
    "vwretd_t0_11m_x_am1_flag": "all_months_sum_x_news",
    "am1_flag": "news_month",
    "vwretd_no1_t4q": "other_sum",
    "vwretd_no1_t4qxam": "other_sum_x_news",
    "_cons": "const",
}


def build_monthly_panel(returns):
    return pd.DataFrame({
        "target": returns.shift(-1),
        "news_sum": guo.newsy_lags(returns).sum(axis=1, min_count=4),
        "all_months_sum": returns.rolling(12).sum(),
        "news_month": guo.is_next_month_newsy(returns.index),
    })


def regress(target, predictors, mask=None):
    if mask is not None:
        target, predictors = target.loc[mask], predictors.loc[mask]
    return guo.robust_ols(target, predictors)


def table3(panel, subperiods):
    target = panel["target"]
    news_month = panel["news_month"]
    news = panel[["news_sum"]]
    yearly = panel[["all_months_sum"]]
    other = (yearly["all_months_sum"] - news["news_sum"]).rename("other_sum").to_frame()
    news_flag = news_month.astype(float).to_frame()

    def interactions(frame):
        return frame.join(frame.mul(news_month, axis=0).add_suffix("_x_news"))

    news_interacted = interactions(news).join(news_flag)
    return [
        ("all", regress(target, news)),
        ("news_month", regress(target, news, news_month)),
        ("other_month", regress(target, news, ~news_month)),
        ("interaction", regress(target, news_interacted)),
        *((label, regress(target, news_interacted, mask)) for label, mask in subperiods),
        ("12_month_all", regress(target, yearly)),
        ("12_month_news", regress(target, yearly, news_month)),
        ("12_month_other", regress(target, yearly, ~news_month)),
        ("12_month_interaction", regress(target, interactions(yearly).join(news_flag))),
        ("news_and_other_months", regress(target, news_interacted.join(interactions(other)))),
    ]


def first_five_returns(daily):
    # The source gives the return for each trading day, including the first
    # month's overnight move from the prior trading day's close.
    ordered = daily.dropna().sort_index()
    if not ordered.index.is_unique:
        raise ValueError("Duplicate dates in daily returns")
    months = ordered.index.to_period("M")
    first_five = ordered.groupby(months).head(5)
    return (1 + first_five).groupby(first_five.index.to_period("M")).prod(min_count=5) - 1


def table5(panel, daily):
    # Shift the realized first-five-day return onto the preceding formation month.
    first_five = first_five_returns(daily).reindex(panel.index + 1).set_axis(panel.index)
    target = panel["target"]
    after_five = (1 + target) / (1 + first_five) - 1
    eligible = panel["news_month"]
    signal = panel[["news_sum"]]
    return [
        ("full_month", regress(target, signal, eligible)),
        ("first_five_days", regress(first_five, signal, eligible & target.notna())),
        ("after_first_five_days", regress(after_five, signal, eligible)),
    ]


def table6(panel):
    holding_month = (panel.index + 1).month
    groups = [
        ("jan", holding_month == 1), ("feb", holding_month == 2), ("mar", holding_month == 3),
        ("apr_jul_oct", (holding_month % 3 == 1) & (holding_month != 1)),
        ("may_aug_nov", (holding_month % 3 == 2) & (holding_month != 2)),
        ("jun_sep_dec", (holding_month % 3 == 0) & (holding_month != 3)),
    ]
    return [(label, regress(panel["target"], panel[["news_sum"]], mask)) for label, mask in groups]


def build_tables(returns, daily, is_us):
    panel = build_monthly_panel(returns)
    if is_us:
        subperiods = [
            ("formation_1947_onward", panel.index >= "1947-01"),
            ("formation_before_1974", panel.index < "1974-01"),
            ("formation_1974_onward", panel.index >= "1974-01"),
        ]
    else:
        dates = panel.index + 1
        windows = {"1998–2012": ("1998-01", "2012-12"), **WINDOWS}
        subperiods = [(label, (dates >= start) & (dates <= end)) for label, (start, end) in windows.items()]
    return {"3": table3(panel, subperiods), "5": table5(panel, daily), "6": table6(panel)}


def flatten(market, tables):
    return [
        {"market": market, "table": table if table != "3" or column <= 7 else "OA.D1",
         "column": column if table != "3" or column <= 7 else column - 7, "model": label,
         "term": term, "coef": model.params[term], "hc1_t": model.tvalues[term],
         "n": int(model.nobs), "r2": model.rsquared}
        for table, fits in tables.items()
        for column, (label, model) in enumerate(fits, 1)
        for term in model.params.index
    ]


def compare_us(tables, path):
    rows = [
        {**row, "table": "OA.D1", "column": row["column"] - 7}
        if table == "3" and row["column"] > 7 else row
        for table, fits in tables.items()
        for row in guo.regression_comparison(table, [model for _, model in fits], path / f"table{table}.csv", NAME_MAP)
    ]
    comparison = pd.DataFrame(rows)
    if comparison.groupby("table").size().to_dict() != {"3": 58, "5": 18, "6": 36, "OA.D1": 42}:
        raise ValueError("Unexpected number of cells in the author's CSVs")
    return comparison


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=ROOT / "generated/robustness")
    parser.add_argument(
        "--korea-workbook", type=Path,
        default=ROOT.parents[1] / "data/original/dataguide/kospi_kosdaq_daily_price.xlsx",
    )
    args = parser.parse_args()
    inputs = args.work_dir / "input"
    output = args.work_dir / "output"
    guo.prepare_inputs(inputs, ("market.dta", *EXTRA_FILES), catalog=guo.FILES | EXTRA_FILES)
    output.mkdir(parents=True, exist_ok=True)

    market = pd.read_stata(inputs / "market.dta")
    us = guo.monthly(market, market["date"])["vwretd"]
    us_daily = pd.read_csv(inputs / "daily.tab", sep="\t", usecols=["date", "vwretd"], parse_dates=["date"])
    tables = build_tables(us, us_daily.set_index("date")["vwretd"], is_us=True)
    comparison = compare_us(tables, inputs)
    comparison.to_csv(output / "us_robustness_comparison.csv", index=False)
    print(comparison.groupby("table")["match"].agg(["sum", "size"]).to_string())
    if not comparison["match"].all():
        print(comparison.loc[~comparison["match"]].to_string(index=False))
        return 1

    korea = read_monthly(DATA / "monthly_price_returns.csv")
    closes = read_daily_closes(args.korea_workbook)
    monthly_closes = closes.groupby(closes.index.to_period("M")).last()
    daily = closes.pct_change(fill_method=None)
    sample = pd.period_range("1998-01", "2025-12", freq="M")
    records = flatten("US", tables)
    for market in ("KOSPI", "KOSDAQ"):
        np.testing.assert_allclose(
            monthly_closes[market].pct_change(fill_method=None).reindex(sample), korea[market],
            rtol=1e-10, atol=1e-12,
        )
        if first_five_returns(daily[market]).reindex(sample).isna().any():
            raise ValueError(f"Incomplete first-five-day returns for {market}")
        records.extend(flatten(market, build_tables(korea[market], daily[market], is_us=False)))
    pd.DataFrame(records).to_csv(output / "robustness_regressions.csv", index=False)
    print(f"Results written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
