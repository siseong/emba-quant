"""Download monthly value-weighted factor CSVs from the public KIMCHI Data Library."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from urllib.parse import urljoin, urlparse

import websocket


BASE_URL = "https://henryquant.shinyapps.io/kimchi/"
FACTORS = ("RM", "RMRF", "SMB", "HML", "MOM", "RMW", "CMA")


def download(factor, output):
    inputs = {
        "ff_factor": factor, "ff_frequency": "monthly", "ff_weight": "vw",
        "ff_start_date:shiny.date": "1980-01-01", "ff_end_date:shiny.date": "2025-12-31",
        ".clientdata_output_download_ff_csv_hidden": False, ".clientdata_url_search": "",
        "period_all:shiny.action": 0,
    }
    connection = websocket.create_connection(BASE_URL.replace("https:", "wss:", 1) + "websocket/", timeout=20)
    try:
        connection.send(json.dumps({"method": "init", "data": inputs}))
        for _ in range(30):
            values = json.loads(connection.recv()).get("values", {})
            if "download_ff_csv" in values:
                url = urljoin(BASE_URL, values["download_ff_csv"])
                parsed = urlparse(url)
                if parsed.scheme != "https" or parsed.hostname != urlparse(BASE_URL).hostname:
                    raise ValueError("Unexpected factor download host")
                target = output / f"{factor}.csv"
                payload = subprocess.check_output([
                    "curl", "-fLsS", "--max-time", "25", "-e", BASE_URL, url,
                ])
                if not payload.startswith(b"section,date,"):
                    raise ValueError(f"Unexpected KIMCHI response for {factor}")
                target.write_bytes(payload)
                print(target)
                return
        raise RuntimeError(f"Download link unavailable for {factor}")
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for future in [pool.submit(download, factor, args.output_dir) for factor in FACTORS]:
            future.result()


if __name__ == "__main__":
    main()
