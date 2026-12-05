"""Collect KRX KOSPI and KOSDAQ total-return month-end levels."""
import argparse
from pathlib import Path

import pandas as pd
import requests


BASE = "https://index.krx.co.kr"
PAGE = "/contents/MKD/03/0304/03040101/MKD03040101T2.jsp"
REQUEST = "/IDX/03/0304/03040101/mkd03040101T2_02"
INDICES = {"KOSPI": ("1", "195", "KGG01T"), "KOSDAQ": ("2", "196", "QGG01T")}


def index_closes(market, codes):
    series, index, index_id = codes
    page = f"{BASE}{PAGE}?upmidCd=0306&idxCd={series}{index}&idxId={index_id}"
    with requests.Session() as session:
        session.headers.update({"User-Agent": "Mozilla/5.0", "Referer": page, "X-Requested-With": "XMLHttpRequest"})
        session.get(page, timeout=20).raise_for_status()
        response = session.get(
            f"{BASE}/contents/COM/GenerateOTP.jspx",
            params={"bld": REQUEST, "name": "form"},
            timeout=20,
        )
        response.raise_for_status()
        response = session.post(f"{BASE}/contents/IDX/99/IDX99000001.jspx", data={
            "code": response.text.strip(), "idx_cd": series + index, "ind_tp_cd": series,
            "idx_ind_cd": index, "fromdate": "20110101", "todate": "20251231",
            "bz_dd": "20251230", "pagePath": PAGE, "add_data_yn": "",
        }, timeout=30)
        response.raise_for_status()
        rows = pd.DataFrame(response.json()["output"])
    result = pd.Series(
        pd.to_numeric(rows["clsprc_idx"].str.replace(",", "", regex=False)).to_numpy(),
        index=pd.DatetimeIndex(pd.to_datetime(rows["trd_dd"], format="%Y/%m/%d"), name="trade_date"),
        name=market,
    ).sort_index()
    if (not result.index.is_unique or result.isna().any() or (result <= 0).any()
            or result.index[0] != pd.Timestamp("2011-01-03")
            or result.index[-1] != pd.Timestamp("2025-12-30")):
        raise ValueError(f"Invalid or incomplete index history for {market}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--daily-output", type=Path, help="Optional trading-day close history")
    args = parser.parse_args()
    daily = pd.DataFrame({market: index_closes(market, codes) for market, codes in INDICES.items()})
    if daily.isna().any().any():
        raise ValueError("Inconsistent KRX trading dates")
    daily["month_end_trade_date"] = daily.index
    months = daily.index.to_period("M")
    monthly = daily.groupby(months).last().rename_axis("month")
    if not monthly.index.equals(pd.period_range("2011-01", "2025-12", freq="M")):
        raise ValueError("Incomplete monthly KRX history")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    monthly.to_csv(args.output)
    if args.daily_output:
        args.daily_output.parent.mkdir(parents=True, exist_ok=True)
        daily.drop(columns="month_end_trade_date").to_csv(args.daily_output)
    print(f"{len(daily)} trading dates, {len(monthly)} month-end index levels")


if __name__ == "__main__":
    main()
