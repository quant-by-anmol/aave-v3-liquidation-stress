# Aave V3 ETH Liquidation Stress Test

How much Aave V3 debt would actually become liquidatable if ETH crashed?

This reads every borrower's position directly from Ethereum mainnet, computes each
one's health factor and the exact ETH drop that would put it underwater, and
aggregates the result across the protocol.

No API key, no wallet, no subgraph. Just a public RPC endpoint.

![shock curves](docs/shock_curves.png)

## What I found

Measured at block **25,817,676** (2026-08-23 11:51 UTC, ETH = $2,428), across
**11,103 borrowers holding $8.35B of debt — 85% of all debt in the market**:

| ETH drawdown | positions liquidatable | debt at risk | % of sampled debt |
|---|---|---|---|
| −10% | 11 | $0.3M | 0.00% |
| −20% | 69 | $18.2M | **0.22%** |
| −30% | 189 | $140.0M | 1.68% |
| −40% | 485 | $358.0M | 4.29% |
| −50% | 1,180 | $1.25B | 14.99% |

**A 20% ETH crash would make 0.22% of Aave V3 debt liquidatable.** Not 20%,
not 5%. About one part in 450.

That surprised me, so I went looking for why. The answer is that **73% of the
debt ($6.10B) cannot be liquidated by an ETH drop of any size** — not at −50%,
not at −99%. It isn't that these borrowers are cautious. It's that ETH price
risk was never in their position to begin with.

### Where the $8.35B actually sits

| cohort | positions | debt | share |
|---|---|---|---|
| ETH loop — ETH collateral **and** ETH debt | 435 | $3.60B | 43.1% |
| No ETH on either side | 5,761 | $2.64B | 31.6% |
| ETH-backed borrow — ETH collateral, non-ETH debt | 4,603 | $2.07B | 24.8% |
| Short ETH — non-ETH collateral, ETH debt | 304 | $0.04B | 0.5% |

The largest single cohort is leveraged staking: post weETH or wstETH, borrow
WETH, repeat. The biggest such position is $884M of WETH debt against $969M of
weETH.

For those positions the ETH price **cancels out of the health factor entirely**:

```
HF(d) = A·(1−d) / C·(1−d) = A / C        ← d disappears
```

Both legs are denominated in ETH, so both move together. ETH can halve and their
health factor does not move a basis point. Only the 24.8% cohort with ETH on one
side and dollars on the other is genuinely exposed — and it runs a median health
factor of 2.41, needing a **61% median drawdown** to liquidate.

### The risk that an ETH stress test cannot see

Those 435 ETH loops are immune to the ETH price, but they run *hot* — the large
ones sit at health factors of 1.03–1.05. They are not betting on ETH going up.
They are betting that their collateral holds its value **relative to** ETH.

Shock that ratio instead, holding ETH itself perfectly flat:

| collateral vs ETH | positions | debt at risk | % of sampled debt |
|---|---|---|---|
| −1% | 7 | $31.6M | 0.4% |
| −2% | 31 | $164.5M | 2.0% |
| −3% | 107 | $510.7M | 6.1% |
| −5% | 165 | $3.33B | **39.9%** |

A 5% drift between staked ETH and ETH does roughly **180× more damage than a 20%
ETH crash**. For scale, stETH traded about 6% below ETH during June 2022.

The headline risk in this book isn't the price of ETH. It's the price of
ETH-flavoured things *measured in* ETH.

**Caveat that matters:** Aave prices several LSTs with capped exchange-rate
oracles rather than market feeds. Where that's true, a secondary-market discount
would not register on-chain and would not trigger these liquidations. The right
reading of the right-hand panel is *"this is the exposure sitting behind the
oracle design"*, not a prediction. Verifying feed-by-feed which assets use market
vs. exchange-rate pricing is the obvious next step and is not done here.

## How it works

**Health factor.** Aave liquidates a position when

```
HF = Σ(collateral_i × price_i × liquidationThreshold_i) / Σ(debt_j × price_j)
```

falls below 1.

**The shock.** Multiply every ETH-correlated price by `(1−d)` and hold everything
else flat. Debt is shocked too, not just collateral — someone who *borrowed* WETH
sees their debt shrink when ETH falls, and ignoring that would overstate risk.

Splitting each position into four scalars makes HF linear in the shock:

```
A = ETH collateral, threshold-weighted      C = ETH-denominated debt
B = non-ETH collateral, threshold-weighted  D = non-ETH debt

HF(d) = (A(1−d) + B) / (C(1−d) + D)
```

Setting `HF(d) = 1` and solving gives the drop-to-liquidation in closed form, so
there's no search loop:

```
d* = 1 − (D − B) / (A − C)
```

The sign of `A − C` carries the intuition. Only a position whose ETH collateral
outweighs its ETH debt gets more fragile as ETH falls. If `A ≤ C`, no drop
liquidates it — someone who borrowed ETH against stablecoins is *helped* by a
crash.

**Getting the data efficiently.** The market has 67 reserves, so checking every
asset for every user would be 67 calls per borrower. Instead each user's
`getUserConfiguration` bitmap says which reserves they actually touch (2 bits
per reserve: borrowing, collateral), cutting it to ~4 calls each. Everything is
batched through Multicall3 and pinned to a single block, so the whole scan is
one consistent snapshot.

**eMode.** Aave's efficiency mode gives correlated assets higher liquidation
thresholds than their base config. `syrupUSDT`, for example, carries a base
threshold of 10bps and only becomes real collateral (92%) inside its eMode
category — trusting the base config understates that position's health factor by
roughly 1000×. So every position is reconciled against the protocol's own
reported health factor: 10,628 agree within 2% and keep their per-asset
thresholds; the 475 that don't fall back to the protocol's blended, eMode-aware
threshold. Both paths reproduce the on-chain health factor exactly at `d = 0`.

## Assumptions and limits

Worth reading before quoting any number here.

- **Liquid staking tokens are assumed to move 1:1 with ETH.** This is the
  assumption that makes the ETH loops look immune, which is precisely why the
  depeg panel exists — to relax it.
- **Static, single-shock model.** No cascades, no second-round price impact from
  liquidation selling, no liquidator capacity or gas constraints, no slippage.
  Real crashes are reflexive; this is a first-order estimate.
- **Sample, not census.** Borrowers were found from ~1.5M blocks (~6 months) of
  `Borrow` events. Someone who borrowed earlier and never touched the position
  since is invisible here. That's why coverage is 85% of protocol debt rather
  than 100%. One 10k-block range failed on the public RPC and was skipped.
- **Point-in-time.** Everything is one block. Re-running gives different numbers.
- **Ethereum mainnet only** — not Arbitrum, Base, or any other Aave market.
- **Stablecoins are assumed to hold their peg.**
- Not investment advice; a personal side project, not a research product.

## Running it

```bash
pip install -r requirements.txt
```

```bash
python src/explore_single_user.py
```

Start here. Pulls one real borrower and prints the raw position — the fastest way
to see the data's shape before trusting any of the maths.

```bash
python src/scan.py --users 100
```

Scan 100 recent borrowers, ranked most-fragile first.

```bash
python src/stress_test.py --users 0 --blocks 1500000
```

The full run that produced the numbers above: every borrower in ~6 months of
history. Takes roughly 10 minutes on a free public RPC.

```bash
python src/stress_test.py --cache
```

Re-run the analysis on the last scan without touching the network.

```bash
python src/plot.py && python tests/test_health_factor.py
```

Regenerate the chart, and run the maths tests.

Set `AAVE_RPC_URL` to use your own endpoint; it defaults to public ones.

## Layout

```
src/aave.py                  on-chain data layer — address resolution, Multicall3 batching
src/health_factor.py         the maths — HF, closed-form drop-to-liquidation, eMode reconciliation
src/explore_single_user.py   step 1: one user, raw output
src/scan.py                  scan N borrowers into a ranked dataframe
src/stress_test.py           aggregate scenarios, cohorts, depeg sensitivity
src/plot.py                  the chart
tests/test_health_factor.py  maths tests, including regressions for two real bugs
```

`data/` is generated and gitignored.

## Two bugs worth mentioning

Both produced plausible-looking output, which is the dangerous kind.

**The sign error.** Positions with ETH debt and no ETH collateral were reported
as *already liquidatable* when they were perfectly healthy. The crossing-point
formula was solved without checking the sign of `A − C`, so a position that gets
*safer* as ETH falls was read as one that had already failed. Caught because the
output claimed a position with HF 1.13 was underwater.

**The eMode threshold.** One user showed a health factor of 0.001 against the
protocol's reported 1.08 — exactly 1000× off. That was `syrupUSDT`'s 10bps base
threshold, described above. Caught by reconciling every computed health factor
against the protocol's own.

Both now have regression tests.
