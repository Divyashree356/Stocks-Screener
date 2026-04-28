#!/bin/bash
source .venv/bin/activate
MAX_CAPITAL_PER_TRADE_PCT=8 MIN_CONFIDENCE_SWING=80 MAX_TARGET_LARGE_CAP=7.0 MAX_TARGET_MIDSMALL_CAP=10.0 btst simulate \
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
