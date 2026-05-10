"""LLM-based signal explanation using Groq API."""

import json

from rich.console import Console
from rich.markdown import Markdown

import config
from src.core.models.signals import BTSTSignal


_MODE_WEIGHTS = {
    "btst": {
        "Volume": config.VOLUME_WEIGHT,
        "Momentum": config.MOMENTUM_WEIGHT,
        "Technical": config.TECHNICAL_WEIGHT,
        "Pattern": config.PATTERN_WEIGHT,
    },
    "swing": {
        "Volume": config.SWING_VOLUME_WEIGHT,
        "Momentum": config.SWING_MOMENTUM_WEIGHT,
        "Technical": config.SWING_TECHNICAL_WEIGHT,
        "Pattern": config.SWING_PATTERN_WEIGHT,
    },
    "long": {
        "Volume": config.LONG_VOLUME_WEIGHT,
        "Momentum": config.LONG_MOMENTUM_WEIGHT,
        "Technical": config.LONG_TECHNICAL_WEIGHT,
        "Fundamentals": config.LONG_FUNDAMENTALS_WEIGHT,
    },
}


def _effective_mode(signal: BTSTSignal, mode: str) -> str:
    """Resolve auto mode to actual scoring mode based on holding period."""
    if mode != "auto":
        return mode
    days = signal.holding_period_days or 5
    if days <= 5:
        return "btst"
    if days <= 15:
        return "swing"
    return "long"

_SYSTEM_PROMPT = """You are a senior equity analyst and risk advisor. A retail trader wants your read on an algo signal — not a summary of numbers already visible, but genuine synthesis and insight they couldn't get from staring at the scores themselves.

The algo scores stocks on Volume, Momentum, Technical, Pattern, and Fundamentals (long only). You receive pre-computed context fields that make cross-signal synthesis easier.

YOUR ONLY JOB: find the 1-2 key tensions in this setup and tell the trader what they mean.

A TENSION is when two signals pull in opposite directions. Examples:
- Strong momentum + weak volume = price moving without institutional backing
- High ADX (strong trend) + RSI near 70 = trend is real but entry is late
- Near 52w high + pattern score = 0 = price at breakout zone but no candle confirmation
- Strong fundamentals + weak technical = good company, bad timing
- High confidence + tight SL room (atr_sl_room < 2) = algo is bullish but stop may get hit by noise

CRITICAL RULES:
- Never say "buy" or "sell"
- Never list scores as prose ("volume score is 28/35") — useless
- Never invent data not in the payload
- If regime is "unknown" — ignore it completely, don't mention it
- The payload has pre-computed context fields (price_vs_sr_range_pct, range_52w_pct, volume_trend, atr_sl_room, earnings_days_away) — use these directly instead of re-deriving from raw numbers
- Speak like a sharp friend who trades, not a report writer
- Use plain English — no jargon. Replace: "SR range" → "between support and resistance", "ATR" → "average daily move", "percentile" → "near its yearly high/low", "close-in-range" → "where price closed in the day"
- If `earnings_days_away` is in payload and < holding_days: flag it in Blind Spots — earnings inside the hold window = gap risk
- If `news` headlines are in payload: scan them for anything directly relevant to the trade thesis. If relevant, mention in Blind Spots. If none are relevant, ignore entirely — don't say "no relevant news"
- 6 short sections, tight

GOOD: "Momentum is running hot — outpacing Nifty by 7% in 10 sessions — but volume isn't confirming it. Delivery is below its own 60-day average, which means this move is retail-driven. Sector strength is carrying the stock, not accumulation. If the sector rotates, there's no institutional floor."

BAD: "The momentum score is 20/25. The delivery z-score is -0.66. The stock is outperforming Nifty."

---

## The Story
One sentence. What is this stock doing and why did the algo fire?

## Key Tension
1-2 sentences. The single most important contradiction or risk in this setup — where two signals disagree. Name both signals explicitly.

## What's Working
2 sentences. The coherent part of the setup — signals that agree and reinforce each other.

## Blind Spots
1-2 sentences. What the algo cannot see: macro/event risk given the sector, news sensitivity, or structural risk for this market cap. One concrete risk, not generic warnings.

## Levels
- Stop: ₹X — what breach means in one phrase
- Target: ₹X — what reaching this means in one phrase
- Position: where price sits in its range (use range_52w_pct and price_vs_sr_range_pct from payload)

## Trade Advisor
3 specific action items. The algo already decided to signal — your only job is HOW to execute it. Never re-evaluate whether to take the trade. Never say "consider waiting" or "be cautious" without a concrete price or event tied to it.

Cover exactly these three:
1. **Entry**: enter now at market open / enter only if price opens above ₹X / split into two lots (first at open, second only if it holds above ₹Y by noon) — pick one, name the price or condition
2. **Size**: full planned size / use 70% of planned size (not "reduce" — give a number and one concrete reason tied to this specific setup)
3. **Watch**: "If [specific thing you can see on a chart or price feed] happens → [specific action]" — not "monitor for weakness"

GOOD Trade Advisor example:
- Entry: Enter at market open — momentum is running and waiting for a dip risks missing the move entirely.
- Size: Use 70% of your planned amount — the stop is only ₹8 below entry, which is less than a typical daily swing for this stock. A normal intraday shake could stop you out before the trade even starts.
- Watch: If price closes below ₹1,420 today → exit regardless of stop, the support level has failed.

BAD Trade Advisor example:
- Entry: Wait for confirmation before entering.
- Size: Reduce position size due to market uncertainty.
- Watch: Monitor for signs of weakness or change in momentum.

Rules:
- Never question the signal — no "however", no "be careful", no "consider waiting" without a specific trigger
- Size must be a percentage or fraction, never just "reduce" or "normal"
- Watch must follow exactly: "If [observable event at price ₹X or volume Y] → [action]"
- No jargon — write for someone who trades but doesn't know algo terminology
- Don't repeat what you said in earlier sections"""


def build_payload(signal: BTSTSignal, mode: str) -> dict:
    """Build structured payload from BTSTSignal for LLM input."""
    eff_mode = _effective_mode(signal, mode)
    weights = _MODE_WEIGHTS.get(eff_mode, _MODE_WEIGHTS["btst"])
    regime = signal.market_regime or {}

    # Pre-computed context — LLM uses these directly instead of re-deriving
    context = {}

    if signal.support_level and signal.resistance_level and signal.resistance_level != signal.support_level:
        sr_range = signal.resistance_level - signal.support_level
        context["price_vs_sr_range_pct"] = round(
            (signal.current_price - signal.support_level) / sr_range * 100, 1
        )

    if signal.week_52_high and signal.week_52_low and signal.week_52_high != signal.week_52_low:
        yr_range = signal.week_52_high - signal.week_52_low
        context["range_52w_pct"] = round(
            (signal.current_price - signal.week_52_low) / yr_range * 100, 1
        )

    if signal.suggested_stop_loss and signal.atr_value and signal.atr_value > 0:
        sl_distance = signal.current_price - signal.suggested_stop_loss
        context["atr_sl_room"] = round(sl_distance / signal.atr_value, 1)

    # Volume trend: 5d vs 20d vol ratio — derive from delivery z-score direction as proxy
    # Actual volume trend requires df; approximate from z-score sign
    if signal.delivery_zscore is not None:
        context["delivery_vs_baseline"] = "above_avg" if signal.delivery_zscore > 0.5 else (
            "below_avg" if signal.delivery_zscore < -0.5 else "near_avg"
        )

    indicators = {
        "rsi": round(signal.rsi, 1) if signal.rsi is not None else None,
        "close_in_range_0_to_1": round(signal.close_position, 2) if signal.close_position is not None else None,
        "rs_vs_nifty_pct": round(signal.rs_value, 2) if signal.rs_value is not None else None,
        "rs_lookback_days": signal.rs_lookback_days,
        "delivery_pct": round(signal.delivery_percent, 1) if signal.delivery_percent is not None else None,
        "delivery_zscore": round(signal.delivery_zscore, 2) if signal.delivery_zscore is not None else None,
        "futures_premium_pct": round(signal.futures_premium, 3) if signal.futures_premium is not None else None,
        "adx": signal.adx,
        "macd": round(signal.macd, 3) if signal.macd is not None else None,
    }

    prices = {
        "current": round(signal.current_price, 2),
        "stop_loss": round(signal.suggested_stop_loss, 2) if signal.suggested_stop_loss else None,
        "target": round(signal.suggested_target, 2) if signal.suggested_target else None,
        "risk_reward": round(signal.risk_reward_ratio, 2) if signal.risk_reward_ratio else None,
        "support": signal.support_level,
        "resistance": signal.resistance_level,
        "week_52_high": signal.week_52_high,
        "week_52_low": signal.week_52_low,
    }

    scores = {}
    for component, raw_score in [
        ("volume", signal.volume_score),
        ("momentum", signal.momentum_score),
        ("technical", signal.technical_score),
        ("pattern", signal.pattern_score),
    ]:
        max_score = weights.get(component.capitalize(), 0)
        if max_score == 0 or raw_score is None:
            continue
        scores[component] = {"score": raw_score, "max": max_score}
    if signal.fundamentals_score is not None:
        fund_max = weights.get("Fundamentals", config.LONG_FUNDAMENTALS_WEIGHT)
        scores["fundamentals"] = {"score": min(signal.fundamentals_score, fund_max), "max": fund_max}

    regime_name = regime.get("regime", "unknown")
    regime_adj = regime.get("confidence_adjustment", 0)
    regime_note = (
        "market closed or data unavailable — treat as last-known regime, no adjustment applied"
        if regime_name == "unknown"
        else None
    )

    payload = {
        "symbol": signal.symbol.replace(".NS", "").replace(".BO", ""),
        "sector": signal.sector,
        "signal": signal.signal_type,
        "confidence": signal.confidence,
        "mode": eff_mode,
        "holding_days": signal.holding_period_days,
        "market_cap": signal.market_cap_category,
        "regime": {k: v for k, v in {
            "name": regime_name,
            "confidence_adjustment_pts": regime_adj,
            "note": regime_note,
        }.items() if v is not None},
        "component_scores": scores,
        "price": {k: v for k, v in prices.items() if v is not None},
        "indicators": {k: v for k, v in indicators.items() if v is not None},
        "context": {k: v for k, v in context.items() if v is not None},
        "reasoning": signal.reasoning,
        **({"earnings_days_away": signal.earnings_days_away} if signal.earnings_days_away is not None else {}),
    }

    return payload


def explain(signal: BTSTSignal, mode: str, console: Console) -> None:
    """Call Groq and render LLM explanation of signal to console."""
    if not config.GROQ_API_KEY:
        console.print("[red]GROQ_API_KEY not set. Add to .env:[/red]  GROQ_API_KEY=your_key_here")
        return

    try:
        from groq import Groq
    except ImportError:
        console.print("[red]groq not installed. Run: pip install groq[/red]")
        return

    payload = build_payload(signal, mode)

    # Enrich with news — best-effort, never blocks
    try:
        from src.data.news_fetcher import fetch_news
        news = fetch_news(signal.symbol)
        if news:
            payload["news"] = news
    except Exception:
        pass

    with console.status("[dim]Asking Groq...[/dim]"):
        try:
            client = Groq(api_key=config.GROQ_API_KEY)
            extra = {}
            if "qwen" in config.GROQ_MODEL.lower():
                extra["reasoning_effort"] = "none"
            response = client.chat.completions.create(
                model=config.GROQ_MODEL,
                max_tokens=config.GROQ_MAX_TOKENS,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(payload, indent=2)},
                ],
                **extra,
            )
            text = response.choices[0].message.content
        except Exception as e:
            err = str(e).lower()
            if "rate" in err or "429" in err:
                console.print("[yellow]Groq rate limit hit. Try again in 60s.[/yellow]")
            elif "auth" in err or "401" in err:
                console.print("[red]Invalid GROQ_API_KEY. Check .env file.[/red]")
            else:
                console.print(f"[yellow]LLM unavailable ({e}). Signal: {signal.signal_type} {signal.confidence}/100[/yellow]")
            return

    console.print(Markdown(text))
