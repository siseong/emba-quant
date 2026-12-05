"""Collect 2008–2012 KOSPI preliminary earnings filings from KRX KIND."""
import argparse
from pathlib import Path
import re
import time

from bs4 import BeautifulSoup
import pandas as pd
import requests


URL = "https://kind.krx.co.kr/disclosure/details.do"
SEARCH = URL + "?method=searchDetailsMain"
PAGING = re.compile(r"전체\s*([\d,]+)\s*건\s*:\s*(\d+)\s*/\s*(\d+)")
PRELIMINARY = re.compile(r"영업\(잠정\)실적|영업실적\(잠정\)")
PAGE_SIZE = 100
QUARTERS = pd.period_range("2008Q1", "2012Q4", freq="Q")


def request_page(session, form, quarter, page, cache):
    path = cache / f"{quarter}_{page}.html"
    if path.exists():
        html = path.read_bytes()
    else:
        params = {
            **form, "method": "searchDetailsSub", "forward": "details_sub", "pageIndex": page,
            "currentPageSize": PAGE_SIZE, "marketType": "1", "disclosureType03": "0204",
            "pDisclosureType03": "0204", "fromDate": quarter.start_time.strftime("%Y-%m-%d"),
            "toDate": quarter.end_time.strftime("%Y-%m-%d"),
        }
        response = session.post(URL, data=params, timeout=20)
        response.raise_for_status()
        html = response.content
        time.sleep(.3)
    soup = BeautifulSoup(html, "html.parser")
    page_status = soup.select_one(".paging-group")
    paging = PAGING.search(page_status.get_text(" ", strip=True)) if page_status else None
    if paging is None or int(paging[2]) != page:
        raise ValueError(f"Unexpected KIND page for {quarter} / {page}")
    total, pages = int(paging[1].replace(",", "")), int(paging[3])
    rows = soup.select("tbody tr")
    expected = min(PAGE_SIZE, total - (page - 1) * PAGE_SIZE)
    if len(rows) != expected:
        raise ValueError(f"Expected {expected} KIND rows for {quarter} / {page}, found {len(rows)}")
    if not path.exists():
        path.write_bytes(html)
    return rows, pages, total


def collect_quarter(session, form, quarter, cache):
    rows, pages, total = request_page(session, form, quarter, 1, cache)
    for page in range(2, pages + 1):
        more, more_pages, more_total = request_page(session, form, quarter, page, cache)
        if (more_pages, more_total) != (pages, total):
            raise ValueError(f"KIND pagination changed for {quarter}")
        rows.extend(more)
    numbers = [int(row.select_one("td.first").get_text(strip=True)) for row in rows]
    if len(rows) != total or sorted(numbers) != list(range(1, total + 1)):
        raise ValueError(f"KIND rows missing or duplicated for {quarter}")

    records = []
    for row in rows:
        filing = row.select_one('a[onclick^="openDisclsViewer"]')
        title = filing["title"]
        normalized = re.sub(r"\s+", "", title)
        if "정정" in normalized or not PRELIMINARY.search(normalized):
            continue
        company = row.select_one('a[id="companysum"]')
        date = pd.to_datetime(row.find_all("td", recursive=False)[1].get_text(strip=True))
        issuer = re.search(r"companysummary_open\('([0-9A-Z]{5})'\)", company["onclick"])
        receipt = re.search(r"openDisclsViewer\('(\d{14})'", filing["onclick"])
        if issuer is None or receipt is None or date.to_period("Q") != quarter:
            raise ValueError(f"Unexpected KIND filing or issuer for {quarter}")
        records.append({
            "issuer_id": issuer[1], "receipt_no": receipt[1], "accepted_date": date,
            "issuer_name": company.get_text(" ", strip=True), "market": "KOSPI", "title": title,
        })
    print(f"{quarter}: {total} KIND disclosures, {len(records)} eligible earnings filings", flush=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    cache = args.directory / "kind_pages"
    cache.mkdir(parents=True, exist_ok=True)

    with requests.Session() as session:
        session.headers.update({"User-Agent": "Mozilla/5.0", "Referer": SEARCH, "X-Requested-With": "XMLHttpRequest"})
        response = session.get(SEARCH, timeout=20)
        response.raise_for_status()
        form = BeautifulSoup(response.content, "html.parser").select_one("form#searchForm")
        if form is None:
            raise ValueError("KIND detailed search form is unavailable")
        fields = {
            element["name"]: element.get("value", "")
            for element in form.select("input[name]:not([type=checkbox]):not([type=radio])")
        }
        filings = pd.DataFrame([
            row for quarter in QUARTERS for row in collect_quarter(session, fields, quarter, cache)
        ])
    if filings["receipt_no"].duplicated().any():
        raise ValueError("Duplicate KIND receipt")
    if not pd.PeriodIndex(filings["accepted_date"].dt.to_period("Q").unique()).sort_values().equals(QUARTERS):
        raise ValueError("Incomplete KIND quarter coverage")
    filings.sort_values(["accepted_date", "receipt_no"]).to_csv(
        args.directory / "kind_preliminary_2008_2012.csv", index=False,
    )


if __name__ == "__main__":
    main()
