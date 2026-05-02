#!/bin/bash
source .venv/bin/activate
# Weights: default 20/25/40/15 (Vol/Mom/Tech/Pat) — rebalance to 50/15/20/15 tested 2026-05-01, hurt win rate 55.2%→45.2%, reverted
MAX_CAPITAL_PER_TRADE_PCT=8 MIN_CONFIDENCE_SWING=80 btst simulate \
  --indices nifty50,niftybank,niftyit,niftynext50,niftymidcap150 \
  --period 1y \
  --capital 500000 \
  --max-positions 15 \
  --mode swing \
  --holding-days 15 \
  --min-confidence 65 \
  --sideways-adj 10 \
  --bear-adj 12 \
  --sl-grace-days 7 \
  --skip-bootstrap
