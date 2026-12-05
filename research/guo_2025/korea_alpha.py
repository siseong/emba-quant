"""Estimate preliminary Table A3-style alphas with KIMCHI Korean factors."""
import argparse
import hashlib
from pathlib import Path

import pandas as pd

from replicate import robust_ols
from replicate_korea import ROOT


FACTORS = ("RM", "RMRF", "SMB", "HML", "MOM", "RMW", "CMA")
MODELS = {
    "Mean": [],
    "CAPM": ["RMRF"],
    "3-factor": ["RMRF", "SMB", "HML"],
    "3-factor + MOM": ["RMRF", "SMB", "HML", "MOM"],
    "5-factor": ["RMRF", "SMB", "HML", "RMW", "CMA"],
}


def load_factors(directory):
    series, manifest = {}, []
    for factor in FACTORS:
        path = directory / f"{factor}.csv"
        frame = pd.read_csv(path)
        series_frame = frame.loc[
            frame["section"].eq("returns") & frame["factor"].eq(factor)
            & frame["frequency"].eq("monthly") & frame["weight"].eq("vw")
        ].copy()
        series_frame.index = pd.PeriodIndex(pd.to_datetime(series_frame["date"]), freq="M")
        values = series_frame["ret"].dropna().sort_index()
        if values.empty or not values.index.is_unique or (values.abs() > 1).any():
            raise ValueError(f"Unexpected KIMCHI monthly returns for {factor}")
        series[factor] = values
        with path.open("rb") as source:
            checksum = hashlib.file_digest(source, "sha256").hexdigest()
        manifest.append({
            "factor": factor, "first_month": str(values.index[0]), "last_month": str(values.index[-1]),
            "n": len(values), "sha256": checksum,
        })
    return pd.DataFrame(series), pd.DataFrame(manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--factor-dir", type=Path, default=ROOT / "generated/kimchi")
    parser.add_argument("--monthly", type=Path, default=ROOT / "generated/korea/market_timing_monthly.csv")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "generated/alpha")
    args = parser.parse_args()
    factors, manifest = load_factors(args.factor_dir)
    portfolio = pd.read_csv(args.monthly)
    expected = pd.period_range("2013-01", "2025-12", freq="M")
    records = []
    for market, group in portfolio.groupby("market"):
        dated = group.set_index(pd.PeriodIndex(group["holding_month"], freq="M"))
        joined = dated[["strategy_gross_return"]].join(factors).loc["2013-01":"2025-12"].dropna()
        if not joined.index.equals(expected):
            raise ValueError(f"Missing holding months when matching {market} with KIMCHI factors")
        for name, columns in MODELS.items():
            model = robust_ols(joined["strategy_gross_return"], joined[columns])
            records.append({
                "market": market, "model": name, "n": int(model.nobs),
                "alpha_monthly": model.params["const"], "hc1_t": model.tvalues["const"],
                "regression_r2": model.rsquared,
            })
    results = pd.DataFrame(records)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.output_dir / "korea_alpha_preliminary.csv", index=False)
    manifest.to_csv(args.output_dir / "kimchi_source_manifest.csv", index=False)
    print(results.round(6).to_string(index=False))


if __name__ == "__main__":
    main()
