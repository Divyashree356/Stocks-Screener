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
