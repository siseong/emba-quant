"""Aggregate pre-filing KOSPI capitalizations for the 2008–2012 KIND calendar."""
import argparse
from datetime import date, timedelta
from pathlib import Path
import re
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile

import pandas as pd


XML = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CAP_ITEM = "S410001250"
MARKET_ITEM = "CP10000300"
START, END = date(2007, 12, 1), date(2012, 11, 30)


def shared_strings(workbook):
    strings = []
    with workbook.open("xl/sharedStrings.xml") as stream:
        for _, item in iterparse(stream, events=("end",)):
            if item.tag == XML + "si":
                strings.append("".join(t.text or "" for t in item.iter(XML + "t")))
                item.clear()
    return strings


def cell_value(cell, strings):
    raw = cell.findtext(XML + "v")
    if cell.get("t") == "s" and raw is not None:
        return strings[int(raw)]
    if cell.get("t") == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(XML + "t"))
    return raw


def read_caps(path):
    # Only retain month, ticker and the KOSPI capitalization field.
    with ZipFile(path) as workbook:
        strings = shared_strings(workbook)
        header = {}
        with workbook.open("xl/worksheets/sheet1.xml") as sheet:
            for _, row in iterparse(sheet, events=("end",)):
                if row.tag != XML + "row":
                    continue
                n = int(row.attrib["r"])
                if n in {9, 12}:
                    header[n] = {
                        cell.attrib["r"].rstrip("0123456789"): cell_value(cell, strings)
                        for cell in row
                    }
                if n == 13:
                    cap, market = {}, {}
                    for col, item in header[12].items():
                        if item == CAP_ITEM and re.fullmatch(r"A[0-9A-Z]{5}0", header[9][col] or ""):
                            cap[col] = header[9][col]
                        if item == MARKET_ITEM:
                            market[col] = header[9][col]
                    if not cap or not market:
                        raise ValueError(f"Missing capitalization or exchange classification in {path}")
                if n >= 15:
                    first = row.find(XML + "c")
                    if first is None or first.attrib["r"] != f"A{n}":
                        raise ValueError(f"Missing month in {path} row {n}")
                    raw_date = cell_value(first, strings)
                    if raw_date is None:
                        break
                    day = date(1899, 12, 30) + timedelta(days=int(float(raw_date)))
                    if day > END:
                        break
                    if day >= START:
                        eligible, cap_values = set(), {}
                        for cell in row:
                            column = cell.attrib["r"].rstrip("0123456789")
                            if column in market and cell_value(cell, strings) == "KS":
                                eligible.add(market[column])
                            if column in cap and cell.get("t", "n") == "n":
                                val = cell.findtext(XML + "v")
                                if val is not None:
                                    cap_values[cap[column]] = float(val)
                        for ticker in eligible & cap_values.keys():
                            value = cap_values[ticker]
                            if value > 0:
                                yield day.strftime("%Y-%m"), ticker, value * 1_000_000
                row.clear()


def aggregate(filings, caps):
    filings = filings.sort_values(["accepted_date", "receipt_no"])
    filings["quarter"] = filings["accepted_date"].dt.to_period("Q")
    quarters = pd.PeriodIndex(filings["quarter"].unique()).sort_values()
    filings = filings.drop_duplicates(["issuer_id", "quarter"])
    filings = filings[filings["market"].eq("KOSPI")].copy()
    filings["month"] = filings["accepted_date"].dt.month
    filings["prior_month"] = (filings["accepted_date"].dt.to_period("M") - 1).astype(str)
    # KIND's issuer code is the five-character prefix of the ordinary
    # share ticker; DataGuide marks those tickers with A and a final 0.
    if not filings["issuer_id"].str.fullmatch(r"[0-9A-Z]{5}").all():
        raise ValueError("Unexpected KIND issuer code")
    filings["ticker"] = "A" + filings["issuer_id"] + "0"
    counts = filings.groupby("month").size().reindex(range(1, 13), fill_value=0).rename("filings")

    caps = caps.drop_duplicates()
    if caps.duplicated(["prior_month", "ticker"]).any():
        raise ValueError("Conflicting capitalization for the same ticker and month")
    joined = filings.merge(caps, on=["prior_month", "ticker"], how="left", validate="m:1")
    matched = joined.groupby("month")["matched_cap_krw"].agg(["count", "sum"])
    result = counts.to_frame().join(matched.rename(columns={"count": "matched", "sum": "matched_cap_krw"}))
    result = result.fillna({"matched": 0, "matched_cap_krw": 0})
    result["matched"] = result["matched"].astype(int)
    result["match_rate"] = result["matched"] / result["filings"].where(result["filings"] > 0)
    complete = quarters.equals(pd.period_range("2008Q1", "2012Q4", freq="Q"))
    return result.assign(training_quarters=len(quarters), full_training_window=complete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filings", type=Path, required=True)
    parser.add_argument("--stock-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    caps = []
    for path in sorted(args.stock_dir.glob("stocks_monthly*.xlsx")):
        block = list(read_caps(path))
        print(f"{path.name}: {len(block)} KOSPI stock-month rows", flush=True)
        caps.extend(block)
    if not caps:
        raise ValueError("No relevant DataGuide capitalization history found")
    frame = pd.DataFrame(caps, columns=["prior_month", "ticker", "matched_cap_krw"])
    filings = pd.read_csv(args.filings, dtype={"issuer_id": str, "receipt_no": str}, parse_dates=["accepted_date"])
    result = aggregate(filings, frame)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output)
    print(result.to_string(), flush=True)


if __name__ == "__main__":
    main()
