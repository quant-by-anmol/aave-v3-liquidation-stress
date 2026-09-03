"""
Split the book by what each borrower posted against what they borrowed.

The ETH shock answered "does an ETH crash break this?". It did not answer
"what is this book actually made of?", which is the question that decides
whether the first answer generalises.

Four buckets:

  A  stablecoin debt against ETH or BTC collateral   the classic directional borrow
  B  ETH debt against ETH collateral                 leveraged staking, price cancels
  C  stable debt against stable or PT collateral     yield carry, no directional risk
  D  everything else, including every mixed position

D is a result, not a leftover. If it is large the four bucket story is too tidy
for the book, and that is worth saying rather than tidying away.

    python src/split.py
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
STABLE_FAMILY = {"STABLE", "PT"}


def weighted_quantile(values: pd.Series, weights: pd.Series, q: float) -> float:
    """
    Quantile weighted by dollars of debt, not by wallet count.

    Unweighted, 6,000 dust wallets drown out a $884M position. The tail worth
    seeing is the one the money is sitting in.
    """
    if len(values) == 0 or weights.sum() <= 0:
        return float("nan")
    order = np.argsort(values.values)
    v, w = values.values[order], weights.values[order]
    cum = np.cumsum(w) - 0.5 * w
    cum /= w.sum()
    return float(np.interp(q, cum, v))


def bucket_of(col: dict, debt: dict) -> str:
    """Dominant class on each side, where dominant means more than half the value."""
    def dominant(d):
        tot = sum(d.values())
        if tot <= 0:
            return None
        cls, val = max(d.items(), key=lambda kv: kv[1])
        return cls if val / tot > 0.5 else None

    c, b = dominant(col), dominant(debt)
    if c in ("ETH", "BTC") and b == "STABLE":
        return "A"
    if c == "ETH" and b == "ETH":
        return "B"
    if c in STABLE_FAMILY and b == "STABLE":
        return "C"
    return "D"


def build() -> tuple[pd.DataFrame, pd.DataFrame]:
    legs = pd.read_csv(os.path.join(DATA, "legs.csv"))
    pos = pd.read_csv(os.path.join(DATA, "positions.csv"))

    col = (legs.pivot_table(index="user", columns="asset_class",
                            values="collateral_usd", aggfunc="sum")
               .fillna(0.0))
    debt = (legs.pivot_table(index="user", columns="asset_class",
                             values="debt_usd", aggfunc="sum")
                .fillna(0.0))
    for frame in (col, debt):
        for cls in ("ETH", "BTC", "STABLE", "PT", "OTHER"):
            if cls not in frame:
                frame[cls] = 0.0

    buckets = {u: bucket_of(col.loc[u].to_dict(), debt.loc[u].to_dict()) for u in col.index}

    # Max LTV the collateral basket allows.
    #
    # Two versions on purpose. The per reserve one is what the base config says
    # and is meaningless under eMode (an eMode only asset carries a base LTV of
    # zero). The protocol one comes from getUserAccountData and is blended and
    # eMode aware, so it is the honest ceiling.
    lv = legs[legs.collateral_usd > 0].copy()
    lv["w"] = lv.collateral_usd * lv.ltv
    maxltv_base = lv.groupby("user").w.sum() / lv.groupby("user").collateral_usd.sum()
    maxltv = legs.groupby("user").max_ltv_protocol.first()

    df = pos.set_index("user").copy()
    df["bucket"] = pd.Series(buckets)
    df["max_ltv"] = maxltv
    df["max_ltv_base"] = maxltv_base
    df["ltv"] = df.debt_usd / df.collateral_usd.replace(0, np.nan)
    df["eth_col"] = col.ETH
    df["btc_col"] = col.BTC
    df["stable_col"] = col.STABLE + col.PT
    return df.reset_index(), legs


def report(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for b in ("A", "B", "C", "D"):
        g = df[df.bucket == b]
        if g.empty:
            continue
        liq20 = g[g.hf_minus20 < 1.0]
        rows.append({
            "bucket": b,
            "positions": len(g),
            "debt_usd": g.debt_usd.sum(),
            "pct_of_book": g.debt_usd.sum() / df.debt_usd.sum() * 100,
            "hf_p10": weighted_quantile(g.hf, g.debt_usd, 0.10),
            "hf_p25": weighted_quantile(g.hf, g.debt_usd, 0.25),
            "hf_median": weighted_quantile(g.hf, g.debt_usd, 0.50),
            "ltv": g.debt_usd.sum() / g.collateral_usd.sum(),
            "max_ltv": (g.collateral_usd * g.max_ltv).sum() / g.collateral_usd.sum(),
            "headroom": ((g.collateral_usd * g.max_ltv).sum() / g.collateral_usd.sum()
                         - g.debt_usd.sum() / g.collateral_usd.sum()),
            "n_liq_20pct": len(liq20),
            "debt_liq_20pct": liq20.debt_usd.sum(),
            "n_emode": int((g.emode != 0).sum()),
        })
    return pd.DataFrame(rows)


def verify(df: pd.DataFrame, legs: pd.DataFrame) -> bool:
    """Three checks. If any fails the table is wrong and should not be sent."""
    ok = True
    meta = json.load(open(os.path.join(DATA, "meta.json")))

    tot = df.debt_usd.sum()
    expect = meta["sample_debt_usd"]
    hit = abs(tot - expect) < 1.0
    ok &= hit
    print(f"  [{'PASS' if hit else 'FAIL'}] bucket debt sums to sample debt   "
          f"${tot:,.0f} vs ${expect:,.0f}")

    hit = len(df) == meta["n_users"] and df.bucket.notna().all()
    ok &= hit
    print(f"  [{'PASS' if hit else 'FAIL'}] every user bucketed               "
          f"{len(df):,} of {meta['n_users']:,}")

    lc = legs.groupby("user").collateral_usd.sum()
    ld = legs.groupby("user").debt_usd.sum()
    m = df.set_index("user")
    dc = (lc - m.collateral_usd).abs().max()
    dd = (ld - m.debt_usd).abs().max()
    hit = dc < 1.0 and dd < 1.0
    ok &= hit
    print(f"  [{'PASS' if hit else 'FAIL'}] legs reconcile per user           "
          f"max drift ${max(dc, dd):,.2f}")

    # NOT a check on solvency. Max LTV caps *new* borrowing; liquidation happens
    # at the higher liquidation threshold. Interest and price drift routinely
    # carry a healthy position above its own ceiling, and governance sets LTV to
    # 0 to stop fresh borrowing while leaving collateral usable. So the real
    # invariant is only that the ceiling is a sane fraction.
    hit = bool(df.max_ltv.between(0, 1).all())
    ok &= hit
    print(f"  [{'PASS' if hit else 'FAIL'}] max LTV within [0, 1]              "
          f"{'all' if hit else 'out of range values present'}")

    # Bucket B is the ETH-loop cohort computed a completely different way.
    b = df[df.bucket == "B"].debt_usd.sum()
    hit = 3.2e9 < b < 4.0e9
    ok &= hit
    print(f"  [{'PASS' if hit else 'FAIL'}] bucket B near the $3.60B cohort   "
          f"${b/1e9:.2f}B")
    return ok


def main():
    df, legs = build()
    print("=" * 78)
    print("VERIFICATION")
    print("=" * 78)
    if not verify(df, legs):
        print("\nverification failed, not writing output")
        raise SystemExit(1)

    r = report(df)
    tot = df.debt_usd.sum()
    print("\n" + "=" * 78)
    print(f"THE SPLIT  |  ${tot/1e9:.2f}B across {len(df):,} borrowers")
    print("=" * 78)
    out = r.copy()
    out["debt_usd"] = out.debt_usd.map(lambda v: f"${v/1e9:.2f}B")
    out["pct_of_book"] = out.pct_of_book.map("{:.1f}%".format)
    for c in ("hf_p10", "hf_p25", "hf_median"):
        out[c] = out[c].map("{:.2f}".format)
    out["ltv"] = out.ltv.map("{:.1%}".format)
    out["max_ltv"] = out.max_ltv.map("{:.1%}".format)
    out["headroom"] = out.headroom.map("{:.1%}".format)
    out["debt_liq_20pct"] = out.debt_liq_20pct.map(lambda v: f"${v/1e6:,.0f}M")
    print(out.to_string(index=False))

    print("\nbucket key")
    for k, v in (("A", "stable debt vs ETH/BTC collateral"),
                 ("B", "ETH debt vs ETH collateral"),
                 ("C", "stable debt vs stable/PT collateral"),
                 ("D", "mixed or everything else")):
        print(f"  {k}  {v}")

    print("\n" + "=" * 78)
    print("CONCENTRATION: top 20 positions by debt")
    print("=" * 78)
    t = df.nlargest(20, "debt_usd")[
        ["user", "bucket", "collateral_usd", "debt_usd", "hf", "ltv", "max_ltv",
         "emode", "drop_to_liquidation"]].copy()
    t["user"] = t.user.str[:10] + ".."
    t["collateral_usd"] = t.collateral_usd.map(lambda v: f"${v/1e6:,.0f}M")
    t["debt_usd"] = t.debt_usd.map(lambda v: f"${v/1e6:,.0f}M")
    t["hf"] = t.hf.map("{:.3f}".format)
    t["ltv"] = t.ltv.map("{:.0%}".format)
    t["max_ltv"] = t.max_ltv.map("{:.0%}".format)
    t["drop_to_liquidation"] = t.drop_to_liquidation.map(
        lambda v: "never" if pd.isna(v) else f"-{v*100:.0f}%")
    print(t.to_string(index=False))

    capped = df[(df.ltv > df.max_ltv + 0.01) & df.max_ltv.notna()]
    frozen = df[(df.max_ltv < 0.01) & (df.debt_usd > 0)]
    print(f"\nborrowing capacity")
    print(f"  at or beyond their ceiling : {len(capped):,} positions, "
          f"${capped.debt_usd.sum()/1e9:.2f}B "
          f"({capped.debt_usd.sum()/tot*100:.1f}% of book). Solvent, but cannot borrow more.")
    print(f"  max LTV set to zero        : {len(frozen):,} positions, "
          f"${frozen.debt_usd.sum()/1e9:.2f}B. Governance has frozen new borrowing "
          f"against this collateral.")

    top20 = df.nlargest(20, "debt_usd").debt_usd.sum()
    top10 = df.nlargest(10, "debt_usd").debt_usd.sum()
    print(f"\ntop 10 = {top10/tot*100:.1f}% of the book, "
          f"top 20 = {top20/tot*100:.1f}%")

    df.to_csv(os.path.join(DATA, "split.csv"), index=False)
    r.to_csv(os.path.join(DATA, "split_summary.csv"), index=False)
    print("\nsaved -> data/split.csv, data/split_summary.csv")


if __name__ == "__main__":
    main()
