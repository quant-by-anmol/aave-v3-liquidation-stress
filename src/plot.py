"""
Chart the two stress curves side by side.

    python src/plot.py     (reads data/positions.csv from a previous scan)

The point of putting them on one figure: the left panel is the risk everyone
models, the right panel is the risk that actually moves this book.
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from health_factor import health_factor

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
DOCS = os.path.join(os.path.dirname(__file__), "..", "docs")


def main():
    df = pd.read_csv(os.path.join(DATA, "positions.csv"))
    total = df["debt_usd"].sum()

    drops = np.arange(0, 0.61, 0.01)
    eth_curve = [df.loc[df.apply(lambda r: health_factor(r.A, r.B, r.C, r.D, d), axis=1) < 1,
                        "debt_usd"].sum() / total * 100 for d in drops]

    depegs = np.arange(0, 0.101, 0.0025)
    depeg_curve = [df.loc[(df.A * (1 - p) + df.B) / (df.C + df.D) < 1,
                          "debt_usd"].sum() / total * 100 for p in depegs]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))
    fig.suptitle(f"Aave V3 Ethereum — ${total/1e9:.2f}B of debt across "
                 f"{len(df):,} positions", fontsize=13, fontweight="bold")

    ax1.plot(drops * 100, eth_curve, lw=2.2, color="#2b6cb0")
    ax1.fill_between(drops * 100, eth_curve, alpha=0.15, color="#2b6cb0")
    for d, (dx, dy) in ((0.20, (-15, 14)), (0.30, (-9, 30))):
        y = eth_curve[int(round(d * 100))]
        ax1.annotate(f"−{d*100:.0f}% → {y:.1f}%", xy=(d * 100, y),
                     xytext=(d * 100 + dx, y + dy), fontsize=9,
                     arrowprops=dict(arrowstyle="->", lw=1, color="#444"))
    ax1.set_title("ETH price falls\n(all other prices held flat)", fontsize=10)
    ax1.set_xlabel("ETH drawdown (%)")
    ax1.set_ylabel("% of debt below health factor 1")

    ax2.plot(depegs * 100, depeg_curve, lw=2.2, color="#c53030")
    ax2.fill_between(depegs * 100, depeg_curve, alpha=0.15, color="#c53030")
    y5 = depeg_curve[int(round(0.05 / 0.0025))]
    ax2.annotate(f"−5% → {y5:.0f}%", xy=(5, y5), xytext=(1.2, y5 + 8), fontsize=9,
                 arrowprops=dict(arrowstyle="->", lw=1, color="#444"))
    ax2.set_title("Collateral redemption rate drifts vs ETH\n"
                  "(ETH flat; NOT a market depeg — see README)", fontsize=10)
    ax2.set_xlabel("collateral discount to ETH (%)")

    for ax in (ax1, ax2):
        ax.grid(alpha=0.25, ls="--")
        ax.set_ylim(0, 100)
        ax.spines[["top", "right"]].set_visible(False)

    os.makedirs(DOCS, exist_ok=True)
    out = os.path.join(DOCS, "shock_curves.png")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    print(f"saved -> docs/shock_curves.png")


if __name__ == "__main__":
    main()
