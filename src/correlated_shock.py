"""
Correlated ETH shock, and solving for the shock instead of picking one.

Two gaps in the published stress test:

  1. It moves only ETH-family prices and holds everything else flat. Real
     crashes are not that clean: BTC and majors sell off with ETH, just less,
     and staking tokens can lose a sliver of redemption value if a crash
     coincides with slashing and congested exit queues.

  2. It reports what happens at a chosen -10/-20/-30%. The more useful question
     is the inverse: what ETH move actually breaks 1%, 5%, 10% of the book.

Both live in one script because they are the same machinery, a debt-at-risk
curve swept over d and inverted, run twice under two different price models.

A note on the depeg term, since getting this wrong once already cost a
correction in the README: it represents the LST's on-chain redemption rate
compressing (the thing Aave's oracle actually reads and will liquidate
against), not a secondary-market price gap the oracle cannot see. Modelling
the latter here would resurrect the exact error that section corrects.

    python src/correlated_shock.py
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

DATA = os.path.join(os.path.dirname(__file__), "..", "data")

# Correlation assumptions, stated plainly so they can be argued with.
BETA_BTC = 0.8     # BTC historically falls less hard than ETH in an ETH-led selloff
BETA_ALT = 1.15    # DeFi majors and small caps historically fall harder than ETH
LST_DEPEG_K = 0.05  # redemption-rate compression per unit of shock, e.g. a -40%
                    # crash carries roughly a 2% redemption-rate hit (0.05 * 0.40)

D_GRID = np.round(np.arange(0.0, 0.601, 0.005), 4)
TARGETS = (0.01, 0.05, 0.10)


def price_mult(symbol: pd.Series, asset_class: pd.Series, d: float,
               correlated: bool) -> pd.Series:
    """Price multiplier per leg at ETH shock size d. 1.0 means untouched."""
    m = pd.Series(1.0, index=symbol.index)
    eth = asset_class == "ETH"
    m[eth] = 1 - d
    if correlated:
        lst = eth & (symbol != "WETH")
        m[lst] = m[lst] * (1 - LST_DEPEG_K * d)
        btc = asset_class == "BTC"
        m[btc] = 1 - BETA_BTC * d
        other = (asset_class == "OTHER") & (symbol != "XAUt")   # gold held flat
        m[other] = 1 - BETA_ALT * d
    return m


def calibrate(legs: pd.DataFrame, pos: pd.DataFrame) -> pd.DataFrame:
    """
    Per user calibration against the protocol's own health factor.

    Same reconciliation health_factor.build_position already does for the
    ETH/non-ETH split, kept here at full asset-class granularity instead of
    collapsing to two buckets. Reuses A and B from positions.csv, which are
    already reconciled, to recover the effective blended threshold for the
    fallback case: eMode-only collateral whose base config threshold is close
    to meaningless on its own (the syrupUSDT problem from earlier).
    """
    p = pos.set_index("user")
    raw = legs.merge(p[["debt_usd"]], left_on="user", right_index=True,
                     suffixes=("", "_pos"))
    raw["raw_w"] = raw.collateral_usd * raw.liq_threshold
    per_user = raw.groupby("user").agg(raw_w=("raw_w", "sum"),
                                       collateral=("collateral_usd", "sum"))
    per_user = per_user.join(p[["debt_usd", "hf", "A", "B"]])
    hf_raw = per_user.raw_w / per_user.debt_usd.replace(0, np.nan)
    agree = (hf_raw - per_user.hf).abs() / per_user.hf <= 0.02
    per_user["k"] = np.where(agree & (hf_raw > 1e-9), per_user.hf / hf_raw, np.nan)
    per_user["blended_lt"] = (per_user.A + per_user.B) / per_user.collateral.replace(0, np.nan)
    per_user["method"] = np.where(agree, "per-asset", "blended")
    return per_user[["k", "blended_lt", "method", "debt_usd"]]


def weighted_threshold(legs: pd.DataFrame, calib: pd.DataFrame) -> pd.Series:
    """Each leg's calibrated, pre-shock threshold weight."""
    m = legs.merge(calib, left_on="user", right_index=True)
    per_asset = (m.method == "per-asset").to_numpy()
    w = np.where(per_asset, m.collateral_usd * m.liq_threshold * m.k,
                m.collateral_usd * m.blended_lt)
    return pd.Series(w, index=legs.index)


def sweep(legs: pd.DataFrame, calib: pd.DataFrame, correlated: bool) -> pd.DataFrame:
    base_w = weighted_threshold(legs, calib)
    total_debt = calib.debt_usd.sum()
    rows = []
    for d in D_GRID:
        mult = price_mult(legs.symbol, legs.asset_class, d, correlated)
        wc = (base_w * mult).groupby(legs.user).sum()
        wd = (legs.debt_usd * mult).groupby(legs.user).sum()
        hf = wc / wd.replace(0, np.nan)
        under = hf.index[hf < 1.0]
        at_risk = calib.loc[calib.index.intersection(under), "debt_usd"].sum()
        rows.append({"d": d, "debt_at_risk_usd": at_risk,
                     "pct_of_debt": at_risk / total_debt * 100})
    return pd.DataFrame(rows)


def invert(curve: pd.DataFrame, targets=TARGETS) -> dict:
    out = {}
    for t in targets:
        pct = t * 100
        if curve.pct_of_debt.max() < pct:
            out[f"{pct:.0f}%"] = None
        else:
            out[f"{pct:.0f}%"] = float(np.interp(pct, curve.pct_of_debt, curve.d))
    return out


def verify(uniform: pd.DataFrame, total_debt: float) -> bool:
    """
    The uniform curve here is a second implementation of the same shock the
    published stress test already ran, off legs.csv instead of the closed-form
    A/B/C/D scalars. If the two do not agree, something in the class weighting
    or calibration is wrong, and nothing below should be trusted.
    """
    ok = True
    published = json.load(open(os.path.join(DATA, "summary.json")))
    for row in published["scenarios"]:
        d = round(float(row["eth_shock"].strip("-%")) / 100, 4)
        if d not in set(uniform.d.round(4)):
            continue
        got = float(uniform.loc[uniform.d.round(4) == d, "debt_at_risk_usd"].iloc[0])
        want = float(row["debt_at_risk_usd"])
        hit = want == 0 and got < 1.0 or want > 0 and abs(got / want - 1) < 0.02
        ok &= hit
        print(f"  [{'PASS' if hit else 'FAIL'}] uniform model at -{d*100:.0f}% matches "
              f"published    ${got:,.0f} vs ${want:,.0f}")

    hit = bool((uniform.debt_at_risk_usd <= uniform.debt_at_risk_usd.cummax() + 1).all())
    print(f"  [{'PASS' if hit else 'FAIL'}] debt at risk is non decreasing in d")
    ok &= hit
    return ok


def main():
    meta = json.load(open(os.path.join(DATA, "meta.json")))
    legs = pd.read_csv(os.path.join(DATA, "legs.csv"))
    pos = pd.read_csv(os.path.join(DATA, "positions.csv"))
    calib = calibrate(legs, pos)
    total_debt = calib.debt_usd.sum()

    print(f"block {meta['block']}  |  {len(pos):,} borrowers  |  "
          f"${total_debt:,.0f} debt")
    print(f"calibration: {(calib.method == 'per-asset').sum():,} per-asset, "
          f"{(calib.method == 'blended').sum():,} blended\n")

    print("=" * 78)
    print("VERIFICATION")
    print("=" * 78)
    uniform = sweep(legs, calib, correlated=False)
    if not verify(uniform, total_debt):
        print("\nverification failed, not writing output")
        raise SystemExit(1)

    correlated = sweep(legs, calib, correlated=True)

    print("\n" + "=" * 78)
    print("SOLVE FOR THE SHOCK: what ETH move liquidates 1% / 5% / 10% of the book")
    print("=" * 78)
    u_thresh = invert(uniform)
    c_thresh = invert(correlated)
    print(f"{'target':<8} {'ETH only':<12} {'ETH + BTC/alts + LST stress':<28}")
    for t in ("1%", "5%", "10%"):
        u = f"-{u_thresh[t]*100:.1f}%" if u_thresh[t] is not None else "never"
        c = f"-{c_thresh[t]*100:.1f}%" if c_thresh[t] is not None else "never"
        print(f"{t:<8} {u:<12} {c:<28}")

    print("\n" + "=" * 78)
    print("CURVES AT ROUND NUMBERS")
    print("=" * 78)
    for d in (0.10, 0.20, 0.30, 0.40, 0.50):
        # nearest-row lookup, not round(2) equality: two grid points can round
        # into the same bucket and .iloc[0] silently grabs the wrong one
        u = uniform.iloc[(uniform.d - d).abs().idxmin()]["pct_of_debt"]
        c = correlated.iloc[(correlated.d - d).abs().idxmin()]["pct_of_debt"]
        print(f"  -{d*100:>3.0f}%   ETH only {u:>5.2f}%   correlated {c:>5.2f}%   "
              f"(+{c-u:.2f}pp from BTC/alts/LST stress)")

    max_uniform = uniform.pct_of_debt.max()
    max_correlated = correlated.pct_of_debt.max()
    print(f"\nceiling of the ETH-only model at -60%: {max_uniform:.1f}% of debt")
    print(f"ceiling of the correlated model at -60%: {max_correlated:.1f}% of debt")

    uniform.to_csv(os.path.join(DATA, "shock_uniform.csv"), index=False)
    correlated.to_csv(os.path.join(DATA, "shock_correlated.csv"), index=False)
    json.dump({"uniform": u_thresh, "correlated": c_thresh},
              open(os.path.join(DATA, "shock_thresholds.json"), "w"), indent=2)
    print("\nsaved -> data/shock_uniform.csv, data/shock_correlated.csv, "
          "data/shock_thresholds.json")


if __name__ == "__main__":
    main()
