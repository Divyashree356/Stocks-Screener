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
    """5-point year-over-year quality trend score (latest year vs prior year):
    revenue growth, profit growth, margin improvement, leverage improvement (falling
    borrowings/equity ratio), no share dilution. Deliberately scoped to only the metrics
    Task 2 actually archives — not a claim of full academic-Piotroski fidelity (that
    needs cash-flow-statement + current-ratio inputs this archive doesn't collect)."""
    if len(annual_history) < 2:
        return 0, ["insufficient_history"]

    prior, latest = annual_history[-2], annual_history[-1]
    reasons = []
    score = 0

    if latest.revenue is not None and prior.revenue is not None and latest.revenue > prior.revenue:
        score += 1
        reasons.append("revenue_growth")
    if latest.net_profit is not None and prior.net_profit is not None and latest.net_profit > prior.net_profit:
        score += 1
        reasons.append("profit_growth")
    if latest.opm_pct is not None and prior.opm_pct is not None and latest.opm_pct > prior.opm_pct:
        score += 1
        reasons.append("margin_improving")

    def _leverage(f: AnnualFinancials) -> Optional[float]:
        if f.borrowings is None or f.equity_capital is None or f.reserves is None:
            return None
        net_worth = f.equity_capital + f.reserves
        return (f.borrowings / net_worth) if net_worth > 0 else None

    prior_lev, latest_lev = _leverage(prior), _leverage(latest)
    if prior_lev is not None and latest_lev is not None and latest_lev < prior_lev:
        score += 1
        reasons.append("leverage_improving")

    if latest.equity_capital is not None and prior.equity_capital is not None and latest.equity_capital <= prior.equity_capital * 1.01:
        score += 1
        reasons.append("no_dilution")

    return score, reasons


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
    AND the valuation check to be eligible for Stage 2 scoring."""
    score, quality_reasons = compute_quality_trend_score(inputs.annual_history)
    valuation_ok, valuation_reason = passes_valuation_check(
        inputs.current_pe, inputs.sector_pe_avg, inputs.own_pe_history
    )

    quality_ok = score >= cfg.INVESTMENT_QUALITY_MIN_SCORE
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
    Returns: {symbol: int} 0-100 confidence.
    """
    if not raw_scores:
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
