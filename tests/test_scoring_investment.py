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


# Total sub-checks compute_quality_trend_score can register. Kept explicit here (rather
# than derived from the function under test) so the assertions stay real; bump it when a
# sub-check is added. The production code derives its own total, so nothing needs
# threshold recalibration when this changes.
_TOTAL_SUBCHECKS = 7


def _improving_history():
    # eps tracks net_profit on a flat 365 equity_capital: 80000/90000/100000 -> ~21.8/24.5/27.2
    return [
        AnnualFinancials(date(2022, 3, 31), revenue=400000, net_profit=80000, opm_pct=22.0,
                          eps=21.8, borrowings=18000, equity_capital=365, reserves=70000),
        AnnualFinancials(date(2023, 3, 31), revenue=450000, net_profit=90000, opm_pct=24.0,
                          eps=24.5, borrowings=15000, equity_capital=365, reserves=80000),
        AnnualFinancials(date(2024, 3, 31), revenue=500000, net_profit=100000, opm_pct=25.0,
                          eps=27.2, borrowings=12000, equity_capital=365, reserves=90000),
    ]


def _deteriorating_history():
    # eps falls with net_profit (100000 -> 85000) and on a diluted share count -> 27.2 -> 21.3
    return [
        AnnualFinancials(date(2023, 3, 31), revenue=500000, net_profit=100000, opm_pct=25.0,
                          eps=27.2, borrowings=12000, equity_capital=365, reserves=90000),
        AnnualFinancials(date(2024, 3, 31), revenue=480000, net_profit=85000, opm_pct=22.0,
                          eps=21.3, borrowings=20000, equity_capital=400, reserves=88000),
    ]


def test_compute_quality_trend_score_all_checks_pass():
    score, available, reasons = compute_quality_trend_score(_improving_history())

    # fully-populated fixture -> every sub-check measurable and passing
    assert available == _TOTAL_SUBCHECKS
    assert score == _TOTAL_SUBCHECKS
    assert len(reasons) == _TOTAL_SUBCHECKS
    assert not any(r.startswith("checks_available:") for r in reasons)


def test_compute_quality_trend_score_penalises_deterioration():
    score, available, reasons = compute_quality_trend_score(_deteriorating_history())

    # revenue down, profit down, margin down, leverage worse, equity diluted -> 0
    assert score == 0
    assert available == _TOTAL_SUBCHECKS  # measurable, just failing — not missing data


def test_compute_quality_trend_score_requires_at_least_two_years():
    score, available, reasons = compute_quality_trend_score(_improving_history()[:1])

    assert score == 0
    assert available == 0
    assert "insufficient_history" in reasons


def _partial_history(improving: bool):
    """A realistic partial Screener.in scrape: net_profit, opm_pct, eps and borrowings
    all failed to parse, leaving fewer measurable sub-checks than INVESTMENT_QUALITY_MIN_SCORE
    (3). What IS present either improves (improving=True) or deteriorates
    (improving=False)."""
    if improving:
        return [
            AnnualFinancials(date(2023, 3, 31), revenue=450000, net_profit=None, opm_pct=None,
                             eps=None, borrowings=None, equity_capital=365, reserves=80000),
            AnnualFinancials(date(2024, 3, 31), revenue=500000, net_profit=None, opm_pct=None,
                             eps=None, borrowings=None, equity_capital=365, reserves=90000),
        ]
    return [
        AnnualFinancials(date(2023, 3, 31), revenue=500000, net_profit=None, opm_pct=None,
                         eps=None, borrowings=None, equity_capital=365, reserves=90000),
        AnnualFinancials(date(2024, 3, 31), revenue=480000, net_profit=None, opm_pct=None,
                         eps=None, borrowings=None, equity_capital=400, reserves=88000),
    ]


def test_compute_quality_trend_score_reports_available_count_when_data_is_partial():
    score, available, reasons = compute_quality_trend_score(_partial_history(improving=True))

    assert available < cfg.INVESTMENT_QUALITY_MIN_SCORE  # fewer measurable than the bar
    assert score == available  # every measurable check passed
    assert f"checks_available:{available}/{_TOTAL_SUBCHECKS}" in reasons


def test_quality_gate_passes_improving_stock_despite_missing_metrics():
    """Finding 4: with a fixed denominator, a stock missing 2-3 metrics looked identical
    to one that genuinely deteriorated on those same dimensions — a partial scrape could
    silently disqualify an excellent business. The gate now asks for
    min(MIN_SCORE, available)."""
    inputs = QualityInputs(
        annual_history=_partial_history(improving=True),
        current_pe=22.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is True


def test_quality_gate_still_fails_deteriorating_stock_with_the_same_missing_metrics():
    """Guard on the fix above — loosening the denominator must not let genuine
    deterioration through. Same metrics missing, but the measurable ones all fail."""
    inputs = QualityInputs(
        annual_history=_partial_history(improving=False),
        current_pe=22.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is False


# --- Finding 6: the two design-spec Stage 1 checks that were never implemented ---
# (3) debt trend: borrowings flat/down over the archive's multi-year window — distinct
# from the existing `leverage_improving` ratio check, which only looks at latest-vs-prior.
# (4) earnings consistency: multi-year EPS trend positive, not wildly volatile.


def _year(period_end, *, eps=25.0, borrowings=10000):
    """Neutral-but-measurable annual row; only eps/borrowings vary per test."""
    return AnnualFinancials(period_end, revenue=100000, net_profit=10000, opm_pct=20.0,
                            eps=eps, borrowings=borrowings, equity_capital=365, reserves=50000)


def test_debt_trend_passes_when_borrowings_never_increase_across_full_history():
    history = [
        _year(date(2022, 3, 31), borrowings=30000),
        _year(date(2023, 3, 31), borrowings=30000),  # flat is acceptable
        _year(date(2024, 3, 31), borrowings=25000),
    ]
    _, _, reasons = compute_quality_trend_score(history)

    assert "debt_trend_flat_or_down" in reasons


def test_debt_trend_fails_on_a_mid_history_spike_the_latest_vs_prior_check_would_miss():
    # borrowings 20000 -> 40000 -> 30000: the latest year IS lower than the prior one, so
    # a two-year-only view looks fine. The multi-year window catches the spike.
    history = [
        _year(date(2022, 3, 31), borrowings=20000),
        _year(date(2023, 3, 31), borrowings=40000),
        _year(date(2024, 3, 31), borrowings=30000),
    ]
    _, _, reasons = compute_quality_trend_score(history)

    assert "debt_trend_flat_or_down" not in reasons


def test_debt_trend_is_unmeasurable_when_borrowings_are_missing():
    history = [
        _year(date(2023, 3, 31), borrowings=None),
        _year(date(2024, 3, 31), borrowings=None),
    ]
    score, available, reasons = compute_quality_trend_score(history)

    assert "debt_trend_flat_or_down" not in reasons
    assert available == _TOTAL_SUBCHECKS - 2  # debt trend + leverage both unmeasurable


def test_earnings_consistency_passes_on_steady_multi_year_eps_growth():
    history = [
        _year(date(2022, 3, 31), eps=20.0),
        _year(date(2023, 3, 31), eps=24.0),
        _year(date(2024, 3, 31), eps=27.0),
    ]
    _, _, reasons = compute_quality_trend_score(history)

    assert "earnings_consistency" in reasons


def test_earnings_consistency_fails_when_eps_trend_is_negative():
    history = [
        _year(date(2022, 3, 31), eps=30.0),
        _year(date(2023, 3, 31), eps=28.0),
        _year(date(2024, 3, 31), eps=25.0),
    ]
    _, _, reasons = compute_quality_trend_score(history)

    assert "earnings_consistency" not in reasons


def test_earnings_consistency_fails_on_a_violently_volatile_year_despite_positive_trend():
    # 20 -> 8 (a 60% collapse) -> 30: latest > earliest, so the trend alone says "pass",
    # but the more-than-halving year means these earnings are not dependable.
    history = [
        _year(date(2022, 3, 31), eps=20.0),
        _year(date(2023, 3, 31), eps=8.0),
        _year(date(2024, 3, 31), eps=30.0),
    ]
    _, _, reasons = compute_quality_trend_score(history)

    assert "earnings_consistency" not in reasons


def test_earnings_consistency_tolerates_a_moderate_dip_within_the_volatility_guard():
    # 20 -> 12 is a 40% dip, under the 50% guard -> still consistent enough
    history = [
        _year(date(2022, 3, 31), eps=20.0),
        _year(date(2023, 3, 31), eps=12.0),
        _year(date(2024, 3, 31), eps=30.0),
    ]
    _, _, reasons = compute_quality_trend_score(history)

    assert "earnings_consistency" in reasons


def test_earnings_consistency_is_unmeasurable_with_fewer_than_two_eps_points():
    history = [
        _year(date(2023, 3, 31), eps=None),
        _year(date(2024, 3, 31), eps=27.0),
    ]
    score, available, reasons = compute_quality_trend_score(history)

    assert "earnings_consistency" not in reasons
    assert available == _TOTAL_SUBCHECKS - 1
    assert f"checks_available:{_TOTAL_SUBCHECKS - 1}/{_TOTAL_SUBCHECKS}" in reasons


def test_quality_gate_fails_when_nothing_is_measurable():
    """min(MIN_SCORE, available) would be vacuously satisfiable at available=0 —
    zero evidence must not count as a pass."""
    inputs = QualityInputs(
        annual_history=_improving_history()[:1],  # < 2 years -> nothing measurable
        current_pe=22.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is False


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
    assert result.quality_trend_score == _TOTAL_SUBCHECKS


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


from src.core.scoring_investment import (
    compute_technical_timing_raw,
    compute_ownership_flow_raw,
    compute_sector_tailwind_raw,
    rank_universe,
)


def test_compute_technical_timing_raw_rewards_pullback_to_rising_sma50():
    # at/near SMA50, both SMAs rising relative to each other (sma50 > sma200), RSI cooled
    at_support = compute_technical_timing_raw(close=100.0, sma50=99.0, sma200=90.0, rsi=48.0)
    extended = compute_technical_timing_raw(close=130.0, sma50=99.0, sma200=90.0, rsi=78.0)

    assert at_support > extended


def test_compute_technical_timing_raw_fails_open_on_missing_indicators():
    result = compute_technical_timing_raw(close=100.0, sma50=None, sma200=None, rsi=None)
    assert result == 0.0


def test_compute_ownership_flow_raw_rewards_rising_promoter_and_fii():
    rising = compute_ownership_flow_raw(
        promoter_pct_history=[54.0, 54.5, 55.0],
        fii_pct_history=[15.0, 16.0, 17.0],
        dii_pct_history=[10.0, 10.0, 10.0],
    )
    falling = compute_ownership_flow_raw(
        promoter_pct_history=[55.0, 54.5, 54.0],
        fii_pct_history=[17.0, 16.0, 15.0],
        dii_pct_history=[10.0, 10.0, 10.0],
    )

    assert rising > falling


def test_compute_ownership_flow_raw_fails_open_with_thin_history():
    assert compute_ownership_flow_raw([], [], []) == 0.0


def test_compute_sector_tailwind_raw_rewards_sector_beating_nifty():
    strong = compute_sector_tailwind_raw(sector_return_pct=12.0, nifty_return_pct=6.0)
    weak = compute_sector_tailwind_raw(sector_return_pct=2.0, nifty_return_pct=6.0)

    assert strong > weak


def test_rank_universe_converts_raw_scores_to_percentile_and_weights():
    raw_scores = {
        "AAA": {"technical": 90.0, "ownership": 10.0, "sector": 50.0},
        "BBB": {"technical": 50.0, "ownership": 50.0, "sector": 50.0},
        "CCC": {"technical": 10.0, "ownership": 90.0, "sector": 50.0},
        # padding so the universe clears INVESTMENT_MIN_UNIVERSE_SIZE (Finding 5) --
        # not otherwise exercised by this test's assertions.
        "DDD": {"technical": 60.0, "ownership": 40.0, "sector": 50.0},
        "EEE": {"technical": 40.0, "ownership": 60.0, "sector": 50.0},
    }
    assert len(raw_scores) >= cfg.INVESTMENT_MIN_UNIVERSE_SIZE

    confidences = rank_universe(raw_scores)

    assert set(confidences.keys()) == set(raw_scores.keys())
    assert all(0 <= v <= 100 for v in confidences.values())
    # BBB is exactly the median on every factor -> lands in the middle
    assert confidences["BBB"] < max(confidences["AAA"], confidences["CCC"]) or confidences["BBB"] == confidences["AAA"] == confidences["CCC"]


def test_rank_universe_never_saturates_even_when_all_raw_values_are_bunched():
    # ceiling-effect regression check: even if every stock scores ~95 on raw technical,
    # percentile rank must still spread confidences across the 0-100 range, not clump.
    raw_scores = {
        f"SYM{i}": {"technical": 95.0 + i * 0.01, "ownership": 50.0, "sector": 50.0}
        for i in range(10)
    }

    confidences = rank_universe(raw_scores)

    assert len(set(confidences.values())) > 1  # must discriminate, not all-identical
    assert max(confidences.values()) - min(confidences.values()) > 10


def test_rank_universe_empty_input_returns_empty_dict():
    assert rank_universe({}) == {}


def test_rank_universe_tied_fail_open_zeros_sink_to_bottom_not_inflated():
    # Reviewer finding worked example: 10 symbols, 8 tie at technical=0.0 (the exact
    # value every raw-score function returns on fail-open — missing SMA/RSI, thin
    # ownership history, etc). ownership/sector are held identical across ALL 10
    # symbols so they can't explain any confidence gap -- only the technical-factor
    # percentile can. Old inclusive count(x<=v) formula gave the tied zero-group
    # percentile=100*8/10=80 (the 80th percentile!) purely from clustering, i.e. a
    # technical contribution of 80 * 0.40 = 32 combined-confidence points despite
    # having literally the worst possible technical score. The fix must route ties
    # at exactly 0.0 to percentile 0.0 (zero technical contribution) instead.
    raw_scores = {}
    for i in range(8):
        raw_scores[f"ZERO{i}"] = {"technical": 0.0, "ownership": 50.0, "sector": 50.0}
    raw_scores["MID"] = {"technical": 50.0, "ownership": 50.0, "sector": 50.0}
    raw_scores["TOP"] = {"technical": 100.0, "ownership": 50.0, "sector": 50.0}

    confidences = rank_universe(raw_scores)

    zero_confidences = {confidences[f"ZERO{i}"] for i in range(8)}
    assert len(zero_confidences) == 1, "all tied-zero symbols must land on the same confidence"
    zero_confidence = zero_confidences.pop()

    # ownership/sector are identical (50.0) across all 10 symbols, so their percentile
    # is 100 for everyone on both factors regardless of the tie-handling fix -- that's
    # the fixed baseline every symbol gets. The zero-technical group's confidence must
    # equal that baseline exactly, i.e. the technical factor contributes NOTHING.
    baseline = round(
        100.0 * cfg.INVESTMENT_OWNERSHIP_WEIGHT / 100.0
        + 100.0 * cfg.INVESTMENT_SECTOR_WEIGHT / 100.0
    )
    assert zero_confidence == baseline, (
        f"tied-zero symbols should get exactly the ownership+sector baseline "
        f"({baseline}) with zero technical contribution, got {zero_confidence} "
        f"(old buggy formula would inflate this toward ~{baseline + round(0.8 * cfg.INVESTMENT_TECHNICAL_WEIGHT)})"
    )

    # the zero group must genuinely be the bottom -- strictly below both real scorers.
    assert zero_confidence < confidences["MID"] < confidences["TOP"]


def test_rank_universe_below_min_universe_size_returns_empty_dict():
    # Finding 5: percentile-only ranking lets the best of a tiny eligible universe
    # score ~100 regardless of how bad its absolute raw scores are. Below
    # cfg.INVESTMENT_MIN_UNIVERSE_SIZE (default 5), rank_universe should refuse to
    # rank at all rather than emit an unreliable signal.
    assert cfg.INVESTMENT_MIN_UNIVERSE_SIZE == 5  # documents the default this test relies on
    raw_scores = {
        "AAA": {"technical": 90.0, "ownership": 90.0, "sector": 90.0},
        "BBB": {"technical": 50.0, "ownership": 50.0, "sector": 50.0},
        "CCC": {"technical": 10.0, "ownership": 10.0, "sector": 10.0},
    }

    assert len(raw_scores) < cfg.INVESTMENT_MIN_UNIVERSE_SIZE
    assert rank_universe(raw_scores) == {}


from datetime import date

from src.data import fundamentals_archive as fa
from src.core.scoring_investment import (
    AnnualFinancials,
    QualityInputs,
    evaluate_quality_gate,
    compute_technical_timing_raw,
    compute_ownership_flow_raw,
    compute_sector_tailwind_raw,
    rank_universe,
)


def test_archive_to_stage1_to_stage2_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(fa, "_DB_PATH", str(tmp_path / "e2e.db"))

    # Seed two years of improving annual financials + shareholding for one "good" stock.
    for period_end, rev, np_, opm, eps, borrow, eq, res in [
        (date(2023, 3, 31), 450000, 90000, 24.0, 24.5, 15000, 365, 80000),
        (date(2024, 3, 31), 500000, 100000, 25.0, 27.2, 12000, 365, 90000),
    ]:
        fa.store_metric("GOODCO", "revenue", "annual", period_end, rev)
        fa.store_metric("GOODCO", "net_profit", "annual", period_end, np_)
        fa.store_metric("GOODCO", "opm_pct", "annual", period_end, opm)
        fa.store_metric("GOODCO", "eps", "annual", period_end, eps)
        fa.store_metric("GOODCO", "borrowings", "annual", period_end, borrow)
        fa.store_metric("GOODCO", "equity_capital", "annual", period_end, eq)
        fa.store_metric("GOODCO", "reserves", "annual", period_end, res)

    for period_end, promoter, fii, dii in [
        (date(2023, 9, 30), 54.0, 15.0, 10.0),
        (date(2023, 12, 31), 54.5, 16.0, 10.0),
        (date(2024, 3, 31), 55.0, 17.0, 10.0),
    ]:
        fa.store_metric("GOODCO", "promoter_pct", "quarterly", period_end, promoter)
        fa.store_metric("GOODCO", "fii_pct", "quarterly", period_end, fii)
        fa.store_metric("GOODCO", "dii_pct", "quarterly", period_end, dii)

    # A few days of PE history so the adapter has a real current_pe to surface.
    for day, pe in [(date(2024, 5, 29), 21.4), (date(2024, 5, 30), 21.7), (date(2024, 5, 31), 22.0)]:
        fa.store_metric("GOODCO", "pe", "daily", day, pe, disclosed_date=day)

    as_of = date(2024, 6, 1)  # after all disclosure lags have passed

    # --- Stage 1: build QualityInputs from the archive, evaluate the gate ---
    # The archive->scorer pivot lives in fundamentals_archive.build_quality_inputs so
    # Phase 2's orchestrator and any backtester share one implementation (Finding 7).
    quality_inputs = fa.build_quality_inputs("GOODCO", as_of_date=as_of, sector_pe_avg=25.0)

    assert [f.period_end for f in quality_inputs.annual_history] == [
        date(2023, 3, 31), date(2024, 3, 31)
    ]
    assert quality_inputs.annual_history[-1].eps == 27.2
    assert quality_inputs.current_pe == 22.0
    assert quality_inputs.own_pe_history == [21.4, 21.7, 22.0]

    gate_result = evaluate_quality_gate(quality_inputs)

    assert gate_result.passed is True

    # --- Stage 2: only run if Stage 1 passed (mirrors how the real orchestrator will gate) ---
    promoter_hist = [v for _, v in fa.get_metric_history("GOODCO", "promoter_pct", "quarterly", as_of_date=as_of)]
    fii_hist = [v for _, v in fa.get_metric_history("GOODCO", "fii_pct", "quarterly", as_of_date=as_of)]
    dii_hist = [v for _, v in fa.get_metric_history("GOODCO", "dii_pct", "quarterly", as_of_date=as_of)]

    raw_scores = {
        "GOODCO": {
            "technical": compute_technical_timing_raw(close=100.0, sma50=99.0, sma200=90.0, rsi=48.0),
            "ownership": compute_ownership_flow_raw(promoter_hist, fii_hist, dii_hist),
            "sector": compute_sector_tailwind_raw(sector_return_pct=10.0, nifty_return_pct=5.0),
        },
        "PEER": {  # a mediocre comparison stock so rank_universe has something to rank against
            "technical": 30.0,
            "ownership": 10.0,
            "sector": 40.0,
        },
        # padding so the universe clears INVESTMENT_MIN_UNIVERSE_SIZE (Finding 5) --
        # this end-to-end test is about the archive->scorer pivot, not universe sizing.
        "PEER2": {"technical": 20.0, "ownership": 15.0, "sector": 35.0},
        "PEER3": {"technical": 25.0, "ownership": 20.0, "sector": 30.0},
        "PEER4": {"technical": 15.0, "ownership": 25.0, "sector": 45.0},
    }
    assert len(raw_scores) >= cfg.INVESTMENT_MIN_UNIVERSE_SIZE

    confidences = rank_universe(raw_scores)

    assert confidences["GOODCO"] > confidences["PEER"]
    assert 0 <= confidences["GOODCO"] <= 100
