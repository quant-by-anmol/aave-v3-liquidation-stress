"""
Aggregate ETH stress test: how much Aave V3 debt becomes liquidatable
if ETH falls 10% / 20% / 30%, holding every other price constant.

    python src/stress_test.py --users 100

Reports two numbers per scenario, because they answer different questions:

  debt at risk      total debt sitting in positions with HF < 1 -- the size
                    of the book that becomes eligible for liquidation.
  seizable now      what liquidators could actually close in one pass, after
                    Aave's close factor (50%, or 100% once HF < 0.95).
"""
from __future__ import annotations

import argparse
import json
import os

import pandas as pd

import numpy as np

from health_factor import close_factor, health_factor
from scan import build

SCENARIOS = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]
HEADLINE_SHOCK = 0.20
DEPEGS = [0.01, 0.02, 0.03, 0.05]

DATA = os.path.join(os.path.dirname(__file__), "..", "data")


def cohorts(df: pd.DataFrame) -> pd.DataFrame:
    """
    Split the book by where ETH sits in each position.

    This is the whole point of doing it per-asset. A position with weETH
    collateral and WETH debt is *invariant* to the ETH price -- both legs move
    together and the price cancels out of the health factor. Only positions
    with ETH on one side and something else on the other are actually exposed.
    """
    eth_col = df.A / (df.A + df.B).replace(0, np.nan) > 0.5
    eth_debt = df.C / (df.C + df.D).replace(0, np.nan) > 0.5
    return np.select(
        [eth_col & eth_debt, eth_col & ~eth_debt, ~eth_col & eth_debt],
        ["ETH loop (ETH collateral + ETH debt)",
         "ETH-backed borrow (ETH collateral, non-ETH debt)",
         "Short ETH (non-ETH collateral, ETH debt)"],
        default="No ETH on either side")


def depeg_scan(df: pd.DataFrame) -> pd.DataFrame:
    """
    Shock the collateral's value *relative to ETH*, holding ETH itself flat.

    ETH loops are immune to the ETH price but not to their collateral drifting
    against ETH -- an LST trading below its redemption value, say. This is the
    risk an ETH-price stress test structurally cannot see.
    """
    rows = []
    total = df["debt_usd"].sum()
    for dp in DEPEGS:
        hf = (df.A * (1 - dp) + df.B) / (df.C + df.D)
        under = hf < 1.0
        at = df.loc[under, "debt_usd"].sum()
        rows.append({"collateral_vs_eth": f"-{dp*100:.0f}%",
                     "positions": int(under.sum()),
                     "debt_at_risk_usd": at,
                     "pct_of_sample_debt": at / total * 100})
    return pd.DataFrame(rows)


def run(df: pd.DataFrame, meta: dict) -> pd.DataFrame:
    total_debt = df["debt_usd"].sum()
    rows = []
    for d in SCENARIOS:
        hf = df.apply(lambda r: health_factor(r.A, r.B, r.C, r.D, d), axis=1)
        under = hf < 1.0
        at_risk = df.loc[under, "debt_usd"].sum()
        seizable = (df.loc[under, "debt_usd"]
                    * hf[under].map(close_factor)).sum()
        rows.append({
            "eth_shock": f"-{d*100:.0f}%",
            "positions_liquidatable": int(under.sum()),
            "debt_at_risk_usd": at_risk,
            "pct_of_sample_debt": at_risk / total_debt * 100,
            "seizable_now_usd": seizable,
            "pct_seizable": seizable / total_debt * 100,
        })
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", action="store_true",
                    help="reuse data/positions.csv instead of re-scanning the chain")
    ap.add_argument("--users", type=int, default=100,
                    help="0 = every borrower found in the lookback window")
    ap.add_argument("--blocks", type=int, default=40_000,
                    help="how many blocks of Borrow history to scan")
    args = ap.parse_args()

    if args.cache:
        df = pd.read_csv(os.path.join(DATA, "positions.csv"))
        meta = json.load(open(os.path.join(DATA, "meta.json")))
        print(f"[cache] {len(df):,} positions from data/positions.csv")
    else:
        df, meta = build(args.users or None, args.blocks)
    res = run(df, meta)

    total_debt = df["debt_usd"].sum()
    already = (df["hf"] < 1.0).sum()

    print("\n" + "=" * 78)
    print("AAVE V3 ETHEREUM -- ETH PRICE SHOCK STRESS TEST")
    print("=" * 78)
    print(f"block                  {meta['block']}")
    print(f"sample                 {len(df):,} borrowers with open debt")
    print(f"sample debt            ${total_debt:,.0f}")
    print(f"protocol debt          ${meta['total_protocol_debt_usd']:,.0f} "
          f"({total_debt/meta['total_protocol_debt_usd']*100:.2f}% covered)")
    print(f"already liquidatable   {already} positions (HF < 1 at current prices)")
    print(f"eMode fallback used    {(df['method'] == 'blended').sum()} positions")

    print("\n--- scenarios (all non-ETH prices held constant) ---")
    out = res.copy()
    out["debt_at_risk_usd"] = out["debt_at_risk_usd"].map("${:,.0f}".format)
    out["seizable_now_usd"] = out["seizable_now_usd"].map("${:,.0f}".format)
    out["pct_of_sample_debt"] = out["pct_of_sample_debt"].map("{:.1f}%".format)
    out["pct_seizable"] = out["pct_seizable"].map("{:.1f}%".format)
    print(out.to_string(index=False))

    df = df.copy()
    df["cohort"] = cohorts(df)
    total = df["debt_usd"].sum()
    print("\n--- where the debt actually sits ---")
    g = (df.groupby("cohort")
           .agg(positions=("user", "size"), debt_usd=("debt_usd", "sum"))
           .sort_values("debt_usd", ascending=False))
    g["pct_of_debt"] = (g.debt_usd / total * 100).map("{:.1f}%".format)
    g["debt_usd"] = g.debt_usd.map("${:,.0f}".format)
    print(g.to_string())

    print("\n--- collateral depeg vs ETH (ETH price held flat) ---")
    dp = depeg_scan(df)
    out2 = dp.copy()
    out2["debt_at_risk_usd"] = out2["debt_at_risk_usd"].map("${:,.0f}".format)
    out2["pct_of_sample_debt"] = out2["pct_of_sample_debt"].map("{:.1f}%".format)
    print(out2.to_string(index=False))

    hl = res[res.eth_shock == f"-{HEADLINE_SHOCK*100:.0f}%"].iloc[0]
    immune = df.loc[df.drop_to_liquidation.isna(), "debt_usd"].sum()
    print(f"\nHEADLINE: a {HEADLINE_SHOCK*100:.0f}% ETH drop puts "
          f"{hl['pct_of_sample_debt']:.2f}% of sampled Aave V3 debt "
          f"(${hl['debt_at_risk_usd']:,.0f}) below HF 1.")
    print(f"          {immune/total*100:.0f}% of sampled debt "
          f"(${immune/1e9:.2f}B) cannot be liquidated by any ETH drop at all.")
    dp.to_csv(os.path.join(DATA, "depeg_results.csv"), index=False)

    os.makedirs(os.path.join(os.path.dirname(__file__), "..", "data"), exist_ok=True)
    res.to_csv(os.path.join(os.path.dirname(__file__), "..", "data", "stress_results.csv"),
               index=False)
    with open(os.path.join(os.path.dirname(__file__), "..", "data", "summary.json"), "w") as f:
        json.dump({"meta": meta, "scenarios": res.to_dict("records")},
                  f, indent=2, default=str)
    print("\nsaved -> data/stress_results.csv, data/summary.json")


if __name__ == "__main__":
    main()
