# tests/test_scoring_investment.py
from datetime import date

import config as cfg
from src.core.scoring_investment import (
    AnnualFinancials,
    QualityInputs,
    compute_quality_trend_score,
    passes_valuation_check,
    evaluate_quality_gate,
)


def _improving_history():
    return [
        AnnualFinancials(date(2022, 3, 31), revenue=400000, net_profit=80000, opm_pct=22.0,
                          borrowings=18000, equity_capital=365, reserves=70000),
        AnnualFinancials(date(2023, 3, 31), revenue=450000, net_profit=90000, opm_pct=24.0,
                          borrowings=15000, equity_capital=365, reserves=80000),
        AnnualFinancials(date(2024, 3, 31), revenue=500000, net_profit=100000, opm_pct=25.0,
                          borrowings=12000, equity_capital=365, reserves=90000),
    ]


def _deteriorating_history():
    return [
        AnnualFinancials(date(2023, 3, 31), revenue=500000, net_profit=100000, opm_pct=25.0,
                          borrowings=12000, equity_capital=365, reserves=90000),
        AnnualFinancials(date(2024, 3, 31), revenue=480000, net_profit=85000, opm_pct=22.0,
                          borrowings=20000, equity_capital=400, reserves=88000),
    ]


def test_compute_quality_trend_score_all_five_checks_pass():
    score, reasons = compute_quality_trend_score(_improving_history())

    assert score == 5
    assert len(reasons) == 5


def test_compute_quality_trend_score_penalises_deterioration():
    score, reasons = compute_quality_trend_score(_deteriorating_history())

    # revenue down, profit down, margin down, leverage worse, equity diluted -> 0/5
    assert score == 0


def test_compute_quality_trend_score_requires_at_least_two_years():
    score, reasons = compute_quality_trend_score(_improving_history()[:1])

    assert score == 0
    assert "insufficient_history" in reasons


def test_passes_valuation_check_sector_relative_within_tolerance():
    ok, reason = passes_valuation_check(current_pe=28.0, sector_pe_avg=25.0, own_pe_history=None)
    assert ok is True  # 28 is within 20% of 25 (25 * 1.2 = 30)


def test_passes_valuation_check_sector_relative_fails_when_too_expensive():
    ok, reason = passes_valuation_check(current_pe=40.0, sector_pe_avg=25.0, own_pe_history=None)
    assert ok is False
    assert "sector" in reason


def test_passes_valuation_check_fails_open_with_no_sector_or_history():
    ok, reason = passes_valuation_check(current_pe=40.0, sector_pe_avg=None, own_pe_history=None)
    assert ok is True
    assert "no valuation data" in reason


def test_passes_valuation_check_fails_open_when_own_history_too_thin():
    thin_history = [20.0] * (cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS - 1)
    ok, reason = passes_valuation_check(current_pe=100.0, sector_pe_avg=None, own_pe_history=thin_history)
    assert ok is True  # sector_pe_avg is None AND own history too thin -> fail open


def test_passes_valuation_check_own_band_rejects_top_percentile():
    history = [float(x) for x in range(1, cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS + 1)]  # 1..126
    ok, reason = passes_valuation_check(current_pe=126.0, sector_pe_avg=None, own_pe_history=history)
    assert ok is False
    assert "own history" in reason


def test_evaluate_quality_gate_passes_when_score_and_valuation_both_ok():
    inputs = QualityInputs(
        annual_history=_improving_history(),
        current_pe=28.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is True
    assert result.quality_trend_score == 5


def test_evaluate_quality_gate_fails_when_score_below_threshold_even_if_valuation_ok():
    inputs = QualityInputs(
        annual_history=_deteriorating_history(),
        current_pe=20.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is False


def test_evaluate_quality_gate_fails_when_valuation_bad_even_if_quality_high():
    inputs = QualityInputs(
        annual_history=_improving_history(),
        current_pe=100.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is False
