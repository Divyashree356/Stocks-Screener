"""Stateless two-stage scoring for the long-term investment screener.

Stage 1 (this file, quality gate): pass/fail eligibility — a stock must clear a quality
+ valuation bar before it's ever assigned a confidence number. Stage 2 (Task 11): within
the Stage-1-qualified universe, percentile-rank entry timing into a 0-100 confidence.

No external calls, no DB/network access — every input is a pre-fetched dataclass. All
I/O (Screener.in scraping, point-in-time queries) lives in src/data/fundamentals_archive.py.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import config as cfg


@dataclass
class AnnualFinancials:
    period_end: date
    revenue: Optional[float]
    net_profit: Optional[float]
    opm_pct: Optional[float]
    eps: Optional[float]
    borrowings: Optional[float]
    equity_capital: Optional[float]
    reserves: Optional[float]


@dataclass
class QualityInputs:
    annual_history: list  # list[AnnualFinancials], oldest -> newest
    current_pe: Optional[float]
    sector_pe_avg: Optional[float]
    own_pe_history: Optional[list]  # list[float], oldest -> newest, current excluded


@dataclass
class QualityGateResult:
    passed: bool
    quality_trend_score: int
    reasons: list = field(default_factory=list)


def compute_quality_trend_score(annual_history: list) -> tuple:
    """Quality trend score over the archived annual history.

    Five year-over-year sub-checks (latest year vs prior year): revenue growth, profit
    growth, margin improvement, leverage improvement (falling borrowings/equity ratio),
    no share dilution. Plus two multi-year sub-checks reading the FULL history: debt
    trend (borrowings flat/down) and earnings consistency (EPS trend up, not wildly
    volatile) — design spec Stage 1 checks 3 and 4. Deliberately scoped to only the
    metrics Task 2 actually archives — not a claim of full academic-Piotroski fidelity
    (that needs cash-flow-statement + current-ratio inputs this archive doesn't collect).

    Returns (score, available, reasons). `available` counts the sub-checks that were
    actually MEASURABLE (both required inputs present), separately from how many passed.
    This is the missing-data fix: with a fixed denominator, a stock missing N metrics
    scored identically to one that genuinely deteriorated on those same N dimensions, so
    a partial scrape could silently disqualify an excellent business. The caller
    (evaluate_quality_gate) gates on min(MIN_SCORE, available) instead — see there.

    The total sub-check count (`total`, used only for `available`'s denominator context)
    is derived from the checks actually registered below. cfg.INVESTMENT_QUALITY_MIN_SCORE
    does NOT auto-scale with it, though — it's an external, hand-set absolute pass count.
    Adding a sub-check changes what fraction of the gate that count represents (Finding 6
    raised the check count 5→7 without touching MIN_SCORE, an untuned change — see
    config.py's comment on INVESTMENT_QUALITY_MIN_SCORE).
    """
    if len(annual_history) < 2:
        return 0, 0, ["insufficient_history"]

    prior, latest = annual_history[-2], annual_history[-1]

    # (name, measurable, passed) — `passed` is only meaningful when measurable
    checks: list[tuple[str, bool, bool]] = []

    def _record(name: str, measurable: bool, passed: bool) -> None:
        checks.append((name, bool(measurable), bool(measurable) and bool(passed)))

    _record(
        "revenue_growth",
        latest.revenue is not None and prior.revenue is not None,
        latest.revenue is not None and prior.revenue is not None and latest.revenue > prior.revenue,
    )
    _record(
        "profit_growth",
        latest.net_profit is not None and prior.net_profit is not None,
        latest.net_profit is not None and prior.net_profit is not None and latest.net_profit > prior.net_profit,
    )
    _record(
        "margin_improving",
        latest.opm_pct is not None and prior.opm_pct is not None,
        latest.opm_pct is not None and prior.opm_pct is not None and latest.opm_pct > prior.opm_pct,
    )

    def _leverage(f: AnnualFinancials) -> Optional[float]:
        if f.borrowings is None or f.equity_capital is None or f.reserves is None:
            return None
        net_worth = f.equity_capital + f.reserves
        return (f.borrowings / net_worth) if net_worth > 0 else None

    prior_lev, latest_lev = _leverage(prior), _leverage(latest)
    _record(
        "leverage_improving",
        prior_lev is not None and latest_lev is not None,
        prior_lev is not None and latest_lev is not None and latest_lev < prior_lev,
    )

    _record(
        "no_dilution",
        latest.equity_capital is not None and prior.equity_capital is not None,
        latest.equity_capital is not None and prior.equity_capital is not None
        and latest.equity_capital <= prior.equity_capital * 1.01,
    )

    # --- multi-year sub-checks: these read the FULL history, not just latest-vs-prior ---

    # Debt trend (design spec Stage 1 check 3): borrowings trending flat/down across the
    # whole archived window. Distinct from `leverage_improving` above, which is a
    # borrowings-to-net-worth RATIO compared for one year only. With just 2 years of
    # history this reduces to a single comparison; the multi-year capability activates by
    # itself once more years are archived.
    debt_pairs = [
        (a.borrowings, b.borrowings)
        for a, b in zip(annual_history, annual_history[1:])
        if a.borrowings is not None and b.borrowings is not None
    ]
    _record(
        "debt_trend_flat_or_down",
        len(debt_pairs) > 0,
        all(later <= earlier for earlier, later in debt_pairs),
    )

    # Earnings consistency (design spec Stage 1 check 4): multi-year EPS trend positive
    # and not wildly volatile. Kept deliberately crude — new, untuned logic; a proper
    # CAGR-with-volatility-penalty formula would need backtest evidence first.
    eps_series = [f.eps for f in annual_history if f.eps is not None]
    eps_measurable = len(eps_series) >= 2
    eps_trend_up = eps_measurable and eps_series[-1] > eps_series[0]
    # "not wildly volatile": no year-over-year more-than-halving among the available
    # points. A non-positive prior year can't express a meaningful % drop, so it's skipped
    # rather than counted as a violation.
    eps_not_volatile = all(
        not (earlier > 0 and later < earlier * 0.5)
        for earlier, later in zip(eps_series, eps_series[1:])
    )
    _record(
        "earnings_consistency",
        eps_measurable,
        eps_trend_up and eps_not_volatile,
    )

    total = len(checks)
    available = sum(1 for _, measurable, _ in checks if measurable)
    score = sum(1 for _, _, passed in checks if passed)
    reasons = [name for name, _, passed in checks if passed]
    if available < total:
        reasons.append(f"checks_available:{available}/{total}")

    return score, available, reasons


def passes_valuation_check(
    current_pe: Optional[float],
    sector_pe_avg: Optional[float],
    own_pe_history: Optional[list],
) -> tuple:
    """Fails only when a valuation signal actually says "too expensive" — missing data
    fails open (per project convention). Two independent checks, either can veto:
    sector-relative PE (available immediately) and own-history percentile band
    (activates once >= INVESTMENT_OWN_PE_BAND_MIN_DAYS of accumulated history exists)."""
    if current_pe is None:
        return True, "no current PE — fail open"

    if sector_pe_avg is not None:
        ceiling = sector_pe_avg * (1 + cfg.INVESTMENT_SECTOR_PE_TOLERANCE_PCT / 100)
        if current_pe > ceiling:
            return False, f"PE {current_pe:.1f} exceeds sector ceiling {ceiling:.1f}"

    if own_pe_history is not None and len(own_pe_history) >= cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS:
        sorted_hist = sorted(own_pe_history)
        rank = sum(1 for v in sorted_hist if v <= current_pe)
        percentile = 100.0 * rank / len(sorted_hist)
        if percentile > cfg.INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE:
            return False, f"PE {current_pe:.1f} is at own history's {percentile:.0f}th percentile (cap {cfg.INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE:.0f}th)"

    if sector_pe_avg is None and (own_pe_history is None or len(own_pe_history) < cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS):
        return True, "no valuation data available — fail open"

    return True, "within valuation tolerance"


def evaluate_quality_gate(inputs: QualityInputs) -> QualityGateResult:
    """Stage 1 entry point: a stock must pass BOTH the quality-trend score threshold
    AND the valuation check to be eligible for Stage 2 scoring.

    The quality threshold is min(INVESTMENT_QUALITY_MIN_SCORE, available) rather than a
    flat absolute: a fully-measurable stock still needs the full MIN_SCORE (unchanged),
    but a stock whose scrape only yielded, say, 2 measurable checks must pass BOTH of
    them instead of being disqualified by a denominator padded with missing data. At
    least one check must be measurable — zero evidence is not a pass.
    """
    score, available, quality_reasons = compute_quality_trend_score(inputs.annual_history)
    valuation_ok, valuation_reason = passes_valuation_check(
        inputs.current_pe, inputs.sector_pe_avg, inputs.own_pe_history
    )

    quality_ok = available > 0 and score >= min(cfg.INVESTMENT_QUALITY_MIN_SCORE, available)
    reasons = list(quality_reasons) + [valuation_reason]

    return QualityGateResult(
        passed=quality_ok and valuation_ok,
        quality_trend_score=score,
        reasons=reasons,
    )


def compute_technical_timing_raw(
    close: float,
    sma50: Optional[float],
    sma200: Optional[float],
    rsi: Optional[float],
) -> float:
    """0-100 raw entry-timing score: rewards a pullback to a rising SMA50 that's still
    above a rising SMA200, with RSI cooled off (not overbought). Fails open (0.0) when
    indicators are missing — caller should treat 0.0 as 'no signal', and rank_universe's
    percentile step means a missing-data 0 never distorts the ranking of stocks that DO
    have data, it just sits at the bottom."""
    if sma50 is None or sma200 is None or close <= 0:
        return 0.0

    score = 0.0

    if sma50 > sma200:  # uptrend structure intact
        score += 40.0

        distance_from_sma50_pct = ((close - sma50) / sma50) * 100
        if -3.0 <= distance_from_sma50_pct <= 2.0:  # at/near support = the entry we want
            score += 40.0
        elif distance_from_sma50_pct > 2.0:  # extended above support = worse entry
            score += max(0.0, 40.0 - distance_from_sma50_pct * 2)

    if rsi is not None:
        if 40.0 <= rsi <= 55.0:  # cooled, not overbought
            score += 20.0
        elif rsi > 70.0:
            score += 0.0
        else:
            score += 10.0

    return max(0.0, min(100.0, score))


def compute_ownership_flow_raw(
    promoter_pct_history: list,
    fii_pct_history: list,
    dii_pct_history: list,
) -> float:
    """0-100 raw score: rewards rising promoter/FII/DII holding trend over the stored
    quarterly history (smart-money accumulation). Fails open (0.0) with < 2 data points
    in any series."""
    def _trend_pts(history: list, weight: float) -> float:
        if len(history) < 2:
            return 0.0
        delta = history[-1] - history[0]
        if delta > 0.5:
            return weight
        elif delta > 0:
            return weight * 0.5
        return 0.0

    score = 0.0
    score += _trend_pts(promoter_pct_history, 40.0)
    score += _trend_pts(fii_pct_history, 35.0)
    score += _trend_pts(dii_pct_history, 25.0)
    return max(0.0, min(100.0, score))


def compute_sector_tailwind_raw(sector_return_pct: float, nifty_return_pct: float) -> float:
    """0-100 raw score: how much the stock's sector is outperforming Nifty over the
    lookback window (multi-month, wider than the 30d used elsewhere in the codebase)."""
    relative_pct = sector_return_pct - nifty_return_pct
    score = 50.0 + relative_pct * 5.0
    return max(0.0, min(100.0, score))


def rank_universe(raw_scores: dict) -> dict:
    """Convert each factor's raw value into a percentile rank *within this call's
    universe* before combining by weight. This is the ceiling-effect fix: percentile
    rank always spreads 0-100 by construction, regardless of how tightly bunched the
    raw values are (unlike the old long mode's absolute-point scoring, which saturated
    when most stocks scored 95%+ on momentum).

    raw_scores: {symbol: {"technical": float, "ownership": float, "sector": float}}
    Returns: {symbol: int} 0-100 confidence. Below `cfg.INVESTMENT_MIN_UNIVERSE_SIZE`
    eligible candidates, percentile rank is unreliable (the best of 1-3 survivors would
    always score ~100 regardless of absolute quality), so no signal is emitted at all.
    """
    if not raw_scores:
        return {}

    if len(raw_scores) < cfg.INVESTMENT_MIN_UNIVERSE_SIZE:
        return {}

    symbols = list(raw_scores.keys())
    factors = ["technical", "ownership", "sector"]
    weights = {
        "technical": cfg.INVESTMENT_TECHNICAL_WEIGHT,
        "ownership": cfg.INVESTMENT_OWNERSHIP_WEIGHT,
        "sector": cfg.INVESTMENT_SECTOR_WEIGHT,
    }

    percentiles: dict = {s: {} for s in symbols}
    for factor in factors:
        # Raw scores are clamped to [0, 100] by construction (see compute_*_raw
        # above), so 0.0 is always the worst possible value on that factor --
        # whether it arrived via an explicit fail-open branch (missing SMA/RSI,
        # thin ownership history) or genuinely bad data. Rank those separately
        # from the real (>0) scorers so a cluster of tied zeros can't inflate
        # its own percentile via the inclusive count(x<=v) formula (a tied
        # group used to land at its own cumulative size, e.g. 8/10 zeros ->
        # the 80th percentile instead of the bottom).
        zero_symbols = [s for s in symbols if raw_scores[s][factor] <= 0.0]
        nonzero_symbols = [s for s in symbols if raw_scores[s][factor] > 0.0]

        for s in zero_symbols:
            percentiles[s][factor] = 0.0

        if nonzero_symbols:
            values = sorted(raw_scores[s][factor] for s in nonzero_symbols)
            m = len(nonzero_symbols)
            for s in nonzero_symbols:
                v = raw_scores[s][factor]
                rank = sum(1 for x in values if x <= v)
                percentiles[s][factor] = 100.0 * rank / m

    confidences: dict = {}
    for s in symbols:
        combined = sum(percentiles[s][f] * weights[f] / 100.0 for f in factors)
        confidences[s] = int(round(max(0.0, min(100.0, combined))))

    return confidences
