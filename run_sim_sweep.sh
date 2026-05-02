#!/bin/bash
# Sideways-adj sweep — baseline weights only, fixed threshold=80.
# Tests sideways_adj 0/5/10/15 to find optimal sideways regime gate.
# Uses 6mo / nifty50 for speed (~1 min/run).

source .venv/bin/activate

BASE_CMD="btst simulate \
  --indices nifty50 \
  --period 6mo \
  --capital 500000 \
  --max-positions 15 \
  --mode swing \
  --holding-days 15 \
  --min-confidence 65 \
  --bear-adj 12 \
  --sl-grace-days 7 \
  --skip-bootstrap"

FIXED_ENV="MAX_CAPITAL_PER_TRADE_PCT=8 MIN_CONFIDENCE_SWING=80 MAX_TARGET_LARGE_CAP=7.0 MAX_TARGET_MIDSMALL_CAP=10.0"
BASELINE_WEIGHTS="SWING_VOLUME_WEIGHT=20 SWING_MOMENTUM_WEIGHT=25 SWING_TECHNICAL_WEIGHT=40 SWING_PATTERN_WEIGHT=15"

SIDEWAYS_ADJS=(0 5 10 15)

RESULTS_FILE="data/sim_results/sweep_sideways_$(date +%Y-%m-%d).tsv"
echo -e "sideways_adj\tsideways_threshold\twin_rate\ttrades\tnet_pnl\tavg_win\tavg_loss" > "$RESULTS_FILE"

echo ""
echo "========================================"
echo " Sideways Adj Sweep (baseline weights, threshold=80)"
echo " Sideways adj values: ${SIDEWAYS_ADJS[*]}"
echo " Effective sideways thresholds: 65/70/75/80"
echo " Total runs: ${#SIDEWAYS_ADJS[@]}"
echo "========================================"
echo ""

for adj in "${SIDEWAYS_ADJS[@]}"; do
    effective_threshold=$(( 65 + adj ))
    output=$(eval "$FIXED_ENV $BASELINE_WEIGHTS $BASE_CMD --sideways-adj $adj" 2>/dev/null)

    win_rate=$(echo "$output" | grep "Win Rate"     | awk '{print $NF}')
    trades=$(echo "$output"   | grep "Total Trades" | awk '{print $NF}')
    net_pnl=$(echo "$output"  | grep "Net P&L"      | awk '{print $NF}')
    avg_win=$(echo "$output"  | grep "Avg Win"      | awk '{print $NF}')
    avg_loss=$(echo "$output" | grep "Avg Loss"     | awk '{print $NF}')

    echo "  sideways_adj=$adj  (threshold=$effective_threshold)  win_rate=$win_rate  trades=$trades  net_pnl=$net_pnl"
    echo -e "$adj\t$effective_threshold\t$win_rate\t$trades\t$net_pnl\t$avg_win\t$avg_loss" >> "$RESULTS_FILE"
done

echo ""
echo "========================================"
echo "Results saved to: $RESULTS_FILE"
echo ""
echo "Summary (sorted by win rate):"
echo ""
( head -1 "$RESULTS_FILE"; tail -n +2 "$RESULTS_FILE" | sort -t$'\t' -k3 -rn ) | column -t -s $'\t'
