"""Convert the DataGuide daily index workbook to trailing month-end price returns."""
import argparse
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook


def read_daily_closes(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook.active.iter_rows(min_row=15, max_col=8, values_only=True)
        daily = pd.DataFrame(
            ((row[0], row[1], row[7]) for row in rows if row[0] is not None),
            columns=["trade_date", "KOSPI", "KOSDAQ"],
        ).set_index("trade_date")
    finally:
        workbook.close()
    if not daily.index.is_monotonic_increasing or not daily.index.is_unique:
        raise ValueError("Price index dates must be unique and sorted")
    return daily


def read_market_returns(path):
    daily = read_daily_closes(path)
    daily["trade_date"] = daily.index
    closes = daily.groupby(daily.index.to_period("M")).last()
    output = closes[["KOSPI", "KOSDAQ"]].pct_change(fill_method=None).loc["1998-01":"2025-12"]
    expected = pd.period_range("1998-01", "2025-12", freq="M")
    if not output.index.equals(expected) or output.isna().any().any():
        raise ValueError("Monthly price returns are missing")
    output.index.name = "month"
    return output.join(closes["trade_date"].rename("month_end_trade_date"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    read_market_returns(args.workbook).to_csv(args.output)


if __name__ == "__main__":
    main()
