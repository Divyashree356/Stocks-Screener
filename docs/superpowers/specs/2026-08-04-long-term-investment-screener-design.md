# Long-Term Investment Screener — Design

**Date:** 2026-08-04
**Status:** Draft — pending user review

## Problem

Today's "long mode" (`src/core/scoring_long.py`) is a 20-30 day positional-hold mode using
the same technical/momentum architecture as BTST (1-5d) and swing (7-15d), just with a
longer lookback. Per `CLAUDE.md` it's "frozen at v14, not actively tuned" with a known,
unsolved **ceiling effect**: the index universe is too clean, so momentum scores saturate
near 95%+ for nearly every qualifying stock, leaving gates to do all the discrimination
and the score itself carrying almost no signal.

The user wants this replaced — not run alongside — with a genuine long-term investing
screener:
- 6-month+ holding horizon (not 20-30 days)
- Market-cap-based, fundamentals-driven stock selection
- Daily cron automation pushing buy opportunities via Telegram
- Fundamentals-aware averaging-down guidance for existing long-term holdings

## Scope decisions (from brainstorming)

| Decision | Choice | Why |
|---|---|---|
| Selection basis | Blended — fundamentals gate + technical/ownership/sector timing | Matches how real long-term investors screen: quality business first, then time the entry |
| Factor categories | Business quality, valuation, technical entry timing, smart money/ownership flow, sector/macro tailwind, dividend consistency, earnings consistency, debt reduction trend | All 8 explicitly requested by user across two brainstorming rounds |
| Market-cap scope | Large + Mid cap only (≥₹20B) | Matches existing `classify_market_cap()` tiers; small-caps have noisier fundamentals data on Screener.in |
| Valuation data | Build our own point-in-time PE history (no historical PE band available from Screener.in scrape) | Computed from existing OHLCV price history × archived TTM EPS, not a new external source |
| Validation approach | Build a point-in-time fundamentals archive first, full backtest support from day one | Feasible without a paid vendor — Screener.in's own company page already publishes 12yr annual, 13-quarter, and 12yr shareholding history, dated |
| Averaging-down logic | New fundamentals-aware gate (not the existing technical-bounce gate in `avg_candidates.py`) | A 6mo+ thesis should avg down because the business is still sound, not because of a short-term technical bounce signal |
| Cron delivery channel | Telegram bot | Matches ROADMAP item 7 (already the suggested channel), push notification to phone |
| Old long-mode code | Delete entirely (`scoring_long.py`, its config keys, screener.py/paper_trader.py integration, its tests) once the new engine is proven | User's explicit "replace, don't run alongside"; CLAUDE.md already calls the old code frozen/unsolved, nothing worth preserving as-is |
| Scoring architecture | Two-stage: Stage 1 hard fundamentals gate (pass/fail eligibility), Stage 2 percentile-rank confidence (0-100) within the eligible universe | Directly targets the documented ceiling-effect bug — percentile rank always spreads 0-100 regardless of how bunched raw factor values are, unlike the old absolute-point model |

## Architecture

Four independently shippable phases. Each phase supersedes/removes the old long mode at
the point it's no longer needed as a fallback — not built alongside it indefinitely.

```
Phase 1: Data & Scoring Engine   → point-in-time fundamentals archive + 2-stage scorer
Phase 2: Selection Engine + CLI  → new `btst invest` command, replaces `--mode long`,
                                    deletes scoring_long.py + old config/tests
Phase 3: Cron + Telegram         → daily automated scan → push notification
Phase 4: Averaging-down redesign → fundamentals-aware gate for existing long-term holdings
```

New module layout (new files; does not touch existing BTST/swing scoring):

```
src/data/fundamentals_archive.py       — point-in-time fundamentals DB (Screener.in full-table
                                          scrape + backfill + PE history computation)
src/core/scoring_investment.py         — stateless 2-stage scorer (Stage 1 gate, Stage 2 rank)
src/core/investment_screener.py        — orchestrator, mirrors screener.py's role for this mode
src/analysis/investment_backtester.py  — historical sim using the point-in-time archive
src/notify/telegram.py                 — Phase 3
src/analysis/avg_long_term.py          — Phase 4, fundamentals-aware averaging gate
```

## Phase 1 detail: Point-in-time fundamentals archive

**What it stores** — one row per (symbol, disclosure_date, metric), not just "latest":
- Annual/quarterly P&L: revenue, profit, EPS, OPM% — from Screener's 12yr annual /
  13-quarter tables
- Balance sheet: Borrowings, Equity Capital, Reserves — from the 12yr table (enables debt
  *trend*, not just a current-snapshot D/E)
- Shareholding pattern: Promoter/FII/DII/Public %, promoter pledge — from the 12-quarter
  table (back to 2017 yearly)
- Dividend payout % — from the ratios block already scraped today

**Disclosure-date handling (avoids look-ahead bias):** Screener's tables are labeled by
period-end (e.g. "Jun 2024"), not disclosure date. SEBI mandates filing within 45 days of
quarter-end, so we store `disclosed_date = period_end + 45d` as a conservative proxy. The
backtester only reads rows where `disclosed_date <= simulated_trade_date`.

**Backfill mechanism:**
1. One-time backfill per symbol (large+mid cap universe, ~250-300 stocks): scrape full
   historical tables, store all periods.
2. Daily incremental update (piggybacks on the Phase 3 cron run): re-scrape, insert only
   new periods since last backfill.
3. PE history: **computed**, not scraped — `PE(date) = OHLCV_close(date) / TTM_EPS(as-of
   date)`, using the existing OHLCV store + the EPS archive above. This is why "build our
   own PE history" and "build a point-in-time archive" converge into one mechanism.

**Storage:** new SQLite table `fundamentals_history` in the existing `data/btst.db`, same
migration pattern as other tables (`database.py`), long retention (this is backtest fuel,
similar rationale to `delivery_history`'s 730-day retention).

## Phase 1 detail: Two-stage scoring engine

**Stage 1 — Quality gate (pass/fail, not blended into confidence):**
- Piotroski-style financial-strength check (profitability trend, leverage trend, no
  dilution), adapted from the 9-point framework, computed from the archive's dated
  multi-year P&L/balance-sheet rows
- Valuation: sector-relative PE (available immediately) **and** own-PE-band once ≥6mo of
  accumulated history exists — fail-open on the own-band check if history is thin
  (matches the codebase's existing fail-open convention); sector-relative always applies
- Debt trend: Borrowings trending flat/down over the archive's multi-year window
- Earnings consistency: multi-year EPS CAGR positive, not wildly volatile
- Market-cap filter (<₹20B excluded) applied before this stage runs

A stock that fails Stage 1 is not scored — it's excluded from that day's eligible
universe. No partial credit, no confidence number.

**Stage 2 — Entry-timing confidence (0-100, percentile-rank based):**
Within the Stage-1-qualified universe only, three factors, each converted to a
**percentile rank across that day's eligible universe** before combining — this is the
ceiling-effect fix, since rank always spreads 0-100 regardless of how bunched raw values
are:
- Technical entry timing — pullback to rising SMA50/SMA200, not extended above base, RSI
  not overbought
- Smart money/ownership flow — FII/DII net buying trend, promoter holding/pledge trend
  (from the same archive)
- Sector/macro tailwind — sector vs Nifty, longer lookback (~6mo) than the existing 30d
  `sector_strength.py` window

Weighted combination of the three percentiles → final 0-100 confidence, gated by a new
`MIN_CONFIDENCE_INVESTMENT` threshold (config-driven, set via backtest evidence, not
guessed).

**Risk / stop-loss (two-layer):**
- **Price stop** at entry: structural, not tight-ATR — below the nearest major support /
  rising SMA200, sized for position-sizing/R:R gate consistency with other modes (roughly
  analogous to today's `get_dynamic_target()`, widened for a 6mo+ hold).
- **Thesis stop** (the real long-term stop): if Stage 1's quality gate flips to fail on a
  later daily re-check (earnings deteriorate, debt spikes, promoter starts
  selling/pledging), that's what should end a position — not a price wiggle. Phase 4's
  averaging-down gate uses this same mechanism in reverse (thesis-intact → average;
  thesis-broken → exit).

## Phases 2-4 (summary — detailed design deferred to their own spec/plan cycle)

- **Phase 2 — Selection engine + CLI:** new `btst invest` command wired to
  `investment_screener.py`, mirroring how `scan`/`analyze` dispatch today. Deletes
  `scoring_long.py`, its config weights (`LONG_TECHNICAL_WEIGHT` etc.), its
  screener.py/paper_trader.py integration points, and its tests
  (`test_scoring_long.py`) once the new engine passes validation.
- **Phase 3 — Cron + Telegram:** daily scheduled run of the Phase 2 command, results
  pushed via a Telegram bot (per ROADMAP item 7). Needs bot token + chat ID
  configuration. Also piggybacks the archive's daily incremental update (Phase 1).
- **Phase 4 — Averaging-down redesign:** new `avg_long_term.py` gate, fundamentals-aware
  (checks Stage 1's quality gate is still intact) rather than reusing
  `avg_candidates.py`'s technical-bounce-oriented 6-signal gate.

## Testing & validation

- Point-in-time archive enables full historical backtesting via
  `investment_backtester.py`, using the existing `--overfit-check` train/holdout
  methodology already proven in swing mode.
- New scoring is stateless/pure per project convention — no side effects, no external
  calls in `scoring_investment.py` (the archive fetch/backfill lives in the data layer,
  same separation as `scoring.py`/`scoring_swing.py` today).
- `SCORING_VERSION` bump on ship, `pytest` + `btst simulate`-equivalent before any
  threshold tuning, per project workflow.

## Resolved: price-stop simplicity

Keeping the structural support/SMA200-anchored stop as designed above, not a plain
ATR-multiple like the other modes. It's already a single stop (no tiered market-cap caps
like `get_dynamic_target()`'s short/mid/long variants) — added complexity would be the
thesis stop, which is separately justified (it's the one that actually matters for a 6mo+
hold). Revisit only if backtesting shows the structural stop performs worse than a plain
ATR stop.
