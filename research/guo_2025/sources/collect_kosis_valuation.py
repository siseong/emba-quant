"""Download the published KRX index valuation series from KOSIS statistical tables."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
import pandas as pd
import requests


ROOT = "https://kosis.kr/statHtml"
TABLES = {"KOSPI": {"dy_pct": 32, "per": 33, "pbr": 34}, "KOSDAQ": {"dy_pct": 72, "per": 73, "pbr": 74}}


def get_series(market, number):
    table = f"DT_343_2010_S00{number}"
    options = {
        "orgId": "343", "tblId": table, "language": "ko", "view": "table", "dbUser": "NSI.",
        "obj_var_id": "A", "vw_cd": "MT_ZTITLE", "conn_path": "I2", "pub": "2",
        "dataOpt": "ko", "isFirst": "Y", "serverType": "service",
    }
    response = requests.post(f"{ROOT}/statHtmlContent.do", data=options, timeout=20)
    response.raise_for_status()
    html = response.text
    metadata = re.search(r"var g_jsonStatInfo\s*=\s*'(.*)';", html)
    metric_code = re.search(r'defaultTempItem.push\("([^"]+)', html)[1]
    class_info, = json.loads(metadata[1])["classInfoList"]
    category = class_info["classId"]
    index_code, = [
        row["itmId"] for row in class_info["itmList"]
        if market in (row.get("scrKor"), row.get("scrEng"))
    ]
    form = BeautifulSoup(html, "html.parser").select_one("form#ParamInfo")
    payload = {field["name"]: field.get("value", "") for field in form.select("input[name]")}
    months = pd.period_range("2004-01", "2025-12", freq="M", name="month")
    fields = [
        {"targetId": "PRD", "targetValue": "", "prdValue": "M," + ",".join(months.strftime("%Y%m")) + ",@"},
        {"targetId": "ITM_ID", "targetValue": metric_code, "prdValue": ""},
        {"targetId": "OV_L1_ID", "targetValue": index_code, "prdValue": ""},
    ]
    payload.update(
        fieldList=json.dumps(fields), rowAxis=category, colAxis="TIME",
        classAllArr=json.dumps([{"objVarId": category, "ovlSn": "1"}]), viewKind="1",
        reqCellCnt=str(len(months)), startNum="1", endNum=str(len(months)),
        diviSearchYn="N", prdSe="M", tableType="default",
    )
    response = requests.post(f"{ROOT}/html.do", data=payload, timeout=30, headers={
        "Referer": f"{ROOT}/statHtmlContent.do", "X-Requested-With": "XMLHttpRequest"
    })
    response.raise_for_status()
    result = BeautifulSoup(response.json()["result"][0], "html.parser")
    dates = pd.PeriodIndex(
        [cell["name"][1:] for cell in result.select('th[code="TIME"]')], freq="M", name="month"
    )
    data_rows = [row for row in result.select("tr") if row.select_one("td.value")]
    labels = [row.find(["th", "td"]).get_text(" ", strip=True) for row in data_rows]
    accepted_labels = (market, "코스피" if market == "KOSPI" else "코스닥")
    candidates = [row for row, label in zip(data_rows, labels) if label in accepted_labels]
    if len(candidates) != 1 or not dates.is_unique or not dates.isin(months).all():
        raise ValueError(f"Unexpected index or dates for {table}, {market}: {labels[:8]!r}")
    row, = candidates
    cells = row.select("td.value")
    per_month, remainder = divmod(len(cells), len(dates))
    if remainder or per_month not in (1, 2):
        raise ValueError(f"Unexpected series shape for {table}")
    values = [cell.select_one(".val").get_text(strip=True).replace(",", "") for cell in cells[::per_month]]
    numeric = pd.to_numeric(values, errors="coerce")
    for value, number in zip(values, numeric):
        if pd.isna(number) and value not in ("", "-", "…", "..."):
            raise ValueError(f"Unexpected KOSIS cell {value!r} in {table}")
    return pd.Series(numeric, index=dates).reindex(months)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {
            market: {column: pool.submit(get_series, market, table) for column, table in tables.items()}
            for market, tables in TABLES.items()
        }
        for market, tasks in jobs.items():
            frame = pd.DataFrame({column: task.result() for column, task in tasks.items()})
            frame.to_csv(args.output_dir / f"kosis_{market.lower()}_valuation.csv")
            for col in frame:
                valid = frame[col].dropna()
                print(market, col, valid.index[0], valid.index[-1], len(valid),
                      "missing 2012–25:", frame.loc["2012":"2025", col].isna().sum())


if __name__ == "__main__":
    main()
