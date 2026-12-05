"""Collect historical preliminary earnings filing dates from public DART search."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import time

from bs4 import BeautifulSoup
import pandas as pd


PUBLIC_SEARCH = "https://dart.fss.or.kr/dsab007/main.do"
RESULTS_URL = "https://dart.fss.or.kr/dsab007/detailSearch.ax"
PAGE_INFO = re.compile(r"\[(\d+)/([\d,]+)\]\s*\[총\s*([\d,]+)건\]")
MARKETS = {"tagCom_kospi": "KOSPI", "tagCom_kosdaq": "KOSDAQ"}
PRELIMINARY = re.compile(r"영업\(잠정\)실적|영업실적\(잠정\)")


def query(quarter, page, cache):
    path = cache / f"{quarter}_{page}.html"
    if not path.exists():
        start = quarter.start_time.strftime("%Y%m%d")
        end = quarter.end_time.strftime("%Y%m%d")
        fields = (
            f"currentPage={page}&maxResults=100&maxResultsCb=100&sort=date&series=desc"
            f"&startDate={start}&endDate={end}&corporationType=all"
            "&publicType=I002&searchGubun=SEARCH&option=corp&closingAccountsMonth=12"
        )
        html = subprocess.check_output([
            "curl", "-fsSL", "--max-time", "25", "--retry", "2", "--retry-delay", "3",
            "-H", "X-Requested-With: XMLHttpRequest", "-e", PUBLIC_SEARCH,
            "--data", fields, RESULTS_URL,
        ])
        time.sleep(0.3)
    else:
        html = path.read_bytes()

    page_info = PAGE_INFO.search(html.decode("utf-8"))
    if page_info is None or int(page_info[1]) != page:
        raise ValueError(f"Unexpected DART result for {quarter} page {page}")
    pages, total = (int(page_info[i].replace(",", "")) for i in (2, 3))
    data = BeautifulSoup(html, "html.parser").select("tbody#tbody tr")
    if not data:
        raise ValueError(f"Missing DART rows for {quarter} page {page}")
    if not path.exists():
        path.write_bytes(html)
    return data, pages, total


def read_quarter(quarter, cache):
    rows, pages, total = query(quarter, 1, cache)
    for page in range(2, pages + 1):
        next_rows, page_count, next_total = query(quarter, page, cache)
        if (page_count, next_total) != (pages, total):
            raise ValueError(f"DART results changed while paging {quarter}")
        rows.extend(next_rows)
    if len(rows) != total:
        raise ValueError(f"Expected {total} DART rows for {quarter}, found {len(rows)}")
    records = []
    for row in rows:
        filing = row.select_one('a[href*="rcpNo="]')
        if filing is None:
            raise ValueError(f"Missing receipt link for {quarter}")
        title = filing.get_text(" ", strip=True)
        normalized = re.sub(r"\s+", "", title)
        if "정정" in normalized or not PRELIMINARY.search(normalized):
            continue
        issuer = row.select_one('a[href*="openCorpInfoNew"]')
        badge = row.select_one(".innerWrap span, .innerWrapTag span")
        if issuer is None or badge is None:
            raise ValueError(f"Missing issuer or market in {quarter}")
        market = next((MARKETS[tag] for tag in badge["class"] if tag in MARKETS), None)
        if market is None:
            continue
        issuer_id = re.search(r"openCorpInfoNew\('(\d+)'", issuer["href"])[1]
        receipt_no = re.search(r"rcpNo=(\d{14})", filing["href"])[1]
        date_text = row.find_all("td", recursive=False)[4].get_text(strip=True)
        date = pd.to_datetime(date_text, format="%Y.%m.%d")
        if date.to_period("Q") != quarter:
            raise ValueError(f"DART receipt date falls outside {quarter}")
        records.append({
            "issuer_id": issuer_id, "receipt_no": receipt_no, "accepted_date": date,
            "market": market, "title": title,
        })
    print(f"{quarter}: {total} fair disclosures, {len(records)} qualifying preliminary filings", flush=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    cache = args.directory / "dart_pages"
    cache.mkdir(parents=True, exist_ok=True)
    quarters = pd.period_range("2008Q1", "2012Q4", freq="Q")
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(read_quarter, quarter, cache) for quarter in quarters]
        filings = pd.DataFrame(record for job in jobs for record in job.result())
    if filings["receipt_no"].duplicated().any():
        raise ValueError("Duplicate DART receipt number")
    filings.sort_values(["accepted_date", "receipt_no"]).to_csv(
        args.directory / "dart_preliminary_2008_2012.csv", index=False
    )
    quarter = filings["accepted_date"].dt.to_period("Q")
    if not pd.PeriodIndex(quarter.unique()).sort_values().equals(quarters):
        raise ValueError("Incomplete quarterly filing coverage")
    first = filings.sort_values(["accepted_date", "receipt_no"]).assign(quarter=quarter)
    first = first.drop_duplicates(["issuer_id", "quarter"])
    dates = first["accepted_date"].dt
    counts = pd.crosstab(dates.year, dates.month).reindex(columns=range(1, 13), fill_value=0)
    counts.rename_axis("year").to_csv(args.directory / "dart_preliminary_monthly_counts.csv")


if __name__ == "__main__":
    main()
