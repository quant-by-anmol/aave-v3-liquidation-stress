"""
Health factor maths and the ETH-shock model.

Aave liquidates a position when its health factor falls below 1:

    HF = sum_i(collateral_i * price_i * liqThreshold_i) / sum_j(debt_j * price_j)

We shock the price of ETH-correlated assets by a fraction `d` and hold every
other price constant. Both sides move: a user who *borrowed* WETH sees their
debt shrink when ETH falls, which is why we can't just haircut collateral.

Splitting the position into four scalars makes HF linear in the shock:

    A = ETH collateral, threshold-weighted     C = ETH-denominated debt
    B = non-ETH collateral, threshold-weighted D = non-ETH debt

    HF(d) = (A*(1-d) + B) / (C*(1-d) + D)

Solving HF(d) = 1 gives the exact drop that puts a position underwater,
in closed form -- no search loop needed.
"""
from __future__ import annotations

EPS = 1e-9


def split_position(positions: list[dict]) -> tuple[float, float, float, float]:
    """-> (A, B, C, D) as defined in the module docstring."""
    A = B = C = D = 0.0
    for p in positions:
        w = p["collateral_usd"] * p["liq_threshold"]
        if p["is_eth"]:
            A += w
            C += p["debt_usd"]
        else:
            B += w
            D += p["debt_usd"]
    return A, B, C, D


def build_position(positions: list[dict], hf_protocol: float,
                   blended_lt: float) -> tuple[float, float, float, float, str]:
    """
    Build (A, B, C, D) anchored to the protocol's own health factor.

    Reading per-reserve liquidation thresholds is right for most users, but it
    breaks under eMode: an asset like syrupUSDT carries a *base* threshold of
    10bps and only becomes real collateral (92%) inside its eMode category.
    Trusting the base config there understates HF by ~1000x.

    So we reconcile. If our per-asset HF agrees with the protocol's, we keep
    per-asset thresholds (they capture real differences between, say, ETH at
    83% and gold at 75%) and apply a small correction. If it disagrees, we fall
    back to the protocol's blended, eMode-aware threshold applied uniformly.

    Either way HF(0) equals the protocol's reported HF exactly; the two branches
    differ only in how finely the collateral basket is weighted.
    """
    A, B, C, D = split_position(positions)
    debt = C + D
    if debt <= EPS or hf_protocol is None or hf_protocol == float("inf"):
        return A, B, C, D, "per-asset"

    hf_ours = (A + B) / debt
    if hf_ours > EPS and abs(hf_ours / hf_protocol - 1.0) <= 0.02:
        k = hf_protocol / hf_ours
        return A * k, B * k, C, D, "per-asset"

    eth_c = sum(p["collateral_usd"] for p in positions if p["is_eth"])
    non_c = sum(p["collateral_usd"] for p in positions if not p["is_eth"])
    return eth_c * blended_lt, non_c * blended_lt, C, D, "blended"


def health_factor(A: float, B: float, C: float, D: float, d: float) -> float:
    """Health factor after an ETH price drop of fraction d (0.2 = -20%)."""
    x = 1.0 - d
    debt = C * x + D
    if debt <= EPS:
        return float("inf")
    return (A * x + B) / debt


def drop_to_liquidation(A: float, B: float, C: float, D: float) -> float | None:
    """
    Smallest ETH drop d in [0, 1] that pushes HF to 1.

    Returns 0.0 if already liquidatable, None if no ETH drop can do it.

    HF crosses 1 where (A - C)(1 - d) + (B - D) = 0. The slope in d is -(A - C),
    so only a position whose ETH collateral outweighs its ETH debt (A > C) gets
    *more* fragile as ETH falls. If A <= C the position is flat or improving --
    someone who borrowed ETH against stables is helped by a crash, not hurt --
    and no drop liquidates them.
    """
    if health_factor(A, B, C, D, 0.0) < 1.0:
        return 0.0

    slope = A - C
    if slope <= EPS:
        return None            # an ETH drop cannot push this position under

    d = 1.0 - (D - B) / slope
    if d >= 1.0:
        return None            # survives even ETH -> 0
    return max(d, 0.0)


def close_factor(hf: float) -> float:
    """
    Fraction of debt a liquidator may seize in one go.

    Aave V3 allows 50%, rising to 100% once HF drops below 0.95
    (HEALTH_FACTOR_LIQUIDATION_THRESHOLD / CLOSE_FACTOR_HF_THRESHOLD).
    """
    if hf >= 1.0:
        return 0.0
    return 1.0 if hf < 0.95 else 0.5
