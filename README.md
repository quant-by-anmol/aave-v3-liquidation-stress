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

### The second risk — and why the obvious reading of it is wrong

Those 435 ETH loops are immune to the ETH price, but they run *hot* — the large
ones sit at health factors of 1.03–1.05, roughly 4% of headroom. They are not
betting on ETH going up. They are betting that their collateral holds its value
**relative to** ETH.

Shock that ratio mechanically, holding ETH itself perfectly flat:

| collateral vs ETH | positions | debt at risk | % of sampled debt |
|---|---|---|---|
| −1% | 7 | $31.6M | 0.4% |
| −2% | 31 | $164.5M | 2.0% |
| −3% | 107 | $510.7M | 6.1% |
| −5% | 165 | $3.33B | **39.9%** |

Read naively, that says a 5% drift does ~180× the damage of a 20% ETH crash, and
that a stETH-style dislocation (stETH traded ~6% below ETH in June 2022) would
take out a third of the book.

**That reading is wrong, and checking why was the most useful part of this
project.** Aave does not price these assets from the market. `src/check_oracles.py`
reads the feed behind every ETH-correlated reserve:

```
WETH     ETH / USD                            market feed
wstETH   Capped wstETH / stETH(ETH) / USD     exchange rate
weETH    Capped weETH / eETH(ETH) / USD       exchange rate
rETH     Capped rETH / ETH / USD              exchange rate
cbETH    Capped cbETH / ETH / USD             exchange rate
osETH    Capped osETH / ETH / USD             exchange rate
ETHx     Capped ethX / ETH / USD              exchange rate
rsETH    Capped rsETH / ETH / USD             exchange rate
ezETH    Capped ezETH / ezETH(ETH) / USD      exchange rate
```

Every LST is a **capped exchange-rate oracle**: price is the redemption rate read
straight off the token contract, multiplied by ETH/USD. The secondary market
price never enters the calculation. (The cap limits how fast the ratio may
*grow*, guarding against a manipulated rate — it is not a floor.)

So if weETH traded 5% below ETH on Curve tomorrow, this oracle would not register
it and none of those liquidations would fire. That design is a direct lesson from
June 2022.

For the table above to describe reality, the actual **staking redemption rate**
would have to fall — which requires mass validator slashing, not a market panic.
The table is the exposure sitting *behind* the oracle, not a forecast.

So the honest summary of that $3.60B is: ETH price risk cancelled by
construction, market depeg risk cancelled by oracle design. What remains is
failure of the staking token itself — a real risk, but a different and much
smaller one than the table suggests.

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

## Is any of this new?

No, and it would be misleading to imply otherwise.

E-Mode exists *precisely* so correlated pairs get high LTV, because the price
risk cancels — the behaviour measured here is the intended design, documented by
Aave. LST looping concentration is tracked continuously by Aave's risk providers
(Chaos Labs, Gauntlet) in public reports, and there are Dune dashboards for it.
The stETH depeg is among the most-analysed events in DeFi, and capped
exchange-rate oracles are the industry's answer to it.

This is a **replication, not a discovery**: a known structure measured
independently from raw chain data, with a current number attached and the
reasoning shown end to end. That was the point of building it.

## Assumptions and limits

Worth reading before quoting any number here.

- **Liquid staking tokens are assumed to move 1:1 with ETH** in the price shock.
  Given every LST here is priced off its redemption rate rather than the market
  (see above), this is closer to how Aave actually behaves than a market-price
  assumption would be — but it means the ETH-shock panel says nothing about
  market dislocation, by construction.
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
python src/check_oracles.py
```

Print the price feed behind every ETH-correlated reserve, and whether it derives
from a market or from the token's on-chain redemption rate. This is what
determines whether the depeg table above means anything.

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
src/check_oracles.py         which feeds are market-priced vs exchange-rate priced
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
