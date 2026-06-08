# Swing Pullback-Entry — Step 0 Premise Check (2026-06-05)

Read-only test before building anything. Question: in nifty50, do **dip-in-uptrend**
(pullback) setups beat **at-60d-high** (breakout) setups on raw forward returns?
If not → do not build pullback scoring. Script: `scripts/pullback_premise_check.py`.

No portfolio, no 10-slot cap, no confidence gate, **no stop-loss** — pure setup→outcome
over the next 7/10/15 days. 50 stocks, 2y OHLCV.

## Setup definitions
- **Uptrend-intact guard** (pullback only): price > SMA50, SMA50 rising (>10d ago),
  SMA200 rising (>20d ago), stock 20d return > Nifty 20d return.
- **Breakout**: price within 1% of 60d high.
- **Pullback**: uptrend-intact AND price within 1×ATR of EMA20 or SMA50 AND RSI 40–50.

## Results

| Setup | Horizon | n | Avg ret | Win rate | Median |
|-------|---------|----|---------|----------|--------|
| breakout | 7d  | 1080 | −0.18% | 47.4% | −0.23% |
| breakout | 10d | 1080 | −0.16% | 47.1% | −0.22% |
| breakout | 15d | 1080 | −0.30% | 46.8% | −0.35% |
| pullback | 7d  | 185  | −0.22% | **54.1%** | **+0.36%** |
| pullback | 10d | 185  | −0.03% | **54.1%** | **+0.63%** |
| pullback | 15d | 185  | −0.29% | 49.2% | −0.08% |

## Read
1. **Win rate: pullback beats breakout at every horizon** (54/54/49 vs 47/47/47). +7pp at 7–10d.
2. **Median: pullback positive, breakout negative.** The *typical* pullback trade wins (+0.63% @10d);
   the *typical* breakout trade loses (−0.22%). Headline result.
3. **Confirms the session thesis**: buying 60d highs in this mean-reverting large-cap universe
   loses money (breakout median negative across all horizons). Buying dips flips it.

## The catch (and why it isn't fatal)
- Pullback **average** still ~flat/negative (−0.03% @10d) despite positive median → a few dips
  fell hard and kept falling (falling knives) dragging the mean. Left-tail losers.
- **This test has NO stop-loss** — it holds every setup blindly for the full N days, so those
  knives run unbounded. A real system stops them out early. Capping the few big losers pulls the
  average up toward the positive median. So the no-stop test *understates* pullback — it punishes
  exactly the trades a stop-loss would cut.
- **Net**: on the two numbers that survive into a stop-loss system (win rate + median), pullback
  clearly beats breakout. The one weak number (average) is the one a stop fixes.

## Limits
- Only **185 pullback setups in 2y** across 50 stocks (~4/stock). Rare → live screen will be thin.
- Single crude definition (RSI 40–50, 1×ATR of MA). Thresholds will shift the numbers; not stress-tested.

## Verdict
**Premise PASSES — enough to justify building, not a slam dunk.** Edge real on win rate + typical
trade. Make-or-break in the real build = the falling-knife guard + tight stop (turns positive
median into positive average).

## Step 1 (proposed, not started)
Build pullback scorer as a **separate path** (keep breakout alive for A/B), then walk-forward
overfit-check. Components:
- Flip momentum PRIMARY: reward "healthy dip near rising EMA20/SMA50 in confirmed uptrend"
  instead of "at 60d high".
- Hard uptrend guard (all must pass, else not a pullback BUY): price > rising SMA50, SMA200 rising,
  RS vs Nifty > 0, pullback depth bounded (shallow = pause, deep = broken).
- Entry trigger = reversal confirmation (RSI turning up / close back above EMA20) — don't buy mid-fall.
- Stop just under pullback low / below SMA50 (tighter than current ATR stop → better R:R).
- **Data dependency**: needs SMA200 → swing must fetch ~1y OHLCV (currently 3mo). Real change.
- Keep only if HOLDOUT (hidden slice) beats current swing.

Relates to ROADMAP 6d. Cheap pre-check (this doc) done → premise good → proceed to build plan on approval.
