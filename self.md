btst scan and btst accuracy gives differnt confidence output
in market time , btst scan takes more time 
always store sim data 
update memory 
make a list of fav stocks

---
  Part 1 — Fix hanging man bug (immediate, correctness)
  
  We removed cl0 >= o0 from hammer. Now a candle with long lower wick + bearish close at the TOP of a trend
  (hanging man) fires as bullish. Needs context:

  # Hammer: long lower wick at support (bullish)
  # Hanging man: same shape after uptrend (bearish)
  # Distinguish by: prior trend direction
  prior_uptrend = cl1 > df.iloc[-3]['Close']  # price rising into today
  if lower_wick/range > 0.6 and body/range < 0.3:
      if prior_uptrend:
          # hanging man — move to bearish penalties, -2pts
      else:
          # hammer — keep as bullish, +2pts

  ---
  Part 2 — New bearish patterns (penalties)

  Add to _detect_bearish_pattern in scoring.py:

  ┌───────────────┬────────────────────────────────────────────┬─────────────────────────────────┬─────────┐
  │    Pattern    │                  Formula                   │         Indian context          │ Penalty │
  ├───────────────┼────────────────────────────────────────────┼─────────────────────────────────┼─────────┤
  │ Hanging man   │ hammer shape + prior uptrend (see above)   │ FII exit signal at tops         │ −2pts   │
  ├───────────────┼────────────────────────────────────────────┼─────────────────────────────────┼─────────┤
  │ Doji at       │ body < 10% range + near resistance (<3%) + │ Indecision = institutional      │ −3pts   │
  │ resistance    │  prior uptrend                             │ selling pressure                │         │
  ├───────────────┼────────────────────────────────────────────┼─────────────────────────────────┼─────────┤
  │ Evening star  │ c2 bullish, c1 small body (< 30% range),   │ Strong 3-candle reversal, works │ −5pts   │
  │               │ c0 bearish closing below midpoint of c2    │  well in Nifty stocks           │         │
  ├───────────────┼────────────────────────────────────────────┼─────────────────────────────────┼─────────┤
  │ Dark cloud    │ c1 bullish, c0 gaps up + closes below      │ Common after RBI/FII news       │ −3pts   │
  │ cover         │ midpoint of c1, bearish body               │ gap-ups that fail               │         │
  └───────────────┴────────────────────────────────────────────┴─────────────────────────────────┴─────────┘

  ---
  Part 3 — New bullish patterns

  Add to _detect_swing_candlestick:

  ┌─────────────┬─────────────────────────────────────┬────────────────────────────────────────────┬───────┐
  │   Pattern   │               Formula               │               Indian context               │ Bonus │
  ├─────────────┼─────────────────────────────────────┼────────────────────────────────────────────┼───────┤
  │ Morning     │ c2 bearish, c1 small body, c0       │ Mirror of evening star, strong reversal    │       │
  │ star        │ bullish closing above midpoint of   │ signal                                     │ +3pts │
  │             │ c2                                  │                                            │       │
  ├─────────────┼─────────────────────────────────────┼────────────────────────────────────────────┼───────┤
  │ Bullish     │ body > 80% of range, close near     │ FII bulk buying day — decisive directional │ +3pts │
  │ marubozu    │ high, bullish                       │  move, common on index heavyweights        │       │
  └─────────────┴─────────────────────────────────────┴────────────────────────────────────────────┴───────┘

  Skip: Three white soldiers (overlaps momentum), Piercing line (marginal), Gravestone doji (very rare in
  liquid stocks).

  ---
  Part 4 — Indian market guards to add on ALL patterns
  
  1. Circuit filter: If (h0 - l0) / o0 < 0.001 (< 0.1% range) → skip detection (circuit-locked candle)
  2. Minimum range: If day range < 0.3% of price → skip (holiday/illiquid day)
  3. Gap-aware engulfing: Already fixed for bullish; dark cloud cover needs gap-up variant

  ---
  Implementation order

  1. Hanging man fix (correctness bug)
  2. Doji at resistance (simple, mirrors BTST)
  3. Morning star (symmetric with evening star already in BTST)
  4. Bullish marubozu (Indian-specific)
  5. Evening star (3-candle, more complex)
  6. Dark cloud cover (last, most complex)
  7. Circuit/range guards across all
  Pending tasks (priority order)                                                                             
                                                                                                               
    2. ⏳ Bearish pattern hard gates — in progress (planned, not coded yet)                                    
      - Hanging man fix (hammer fires at tops incorrectly)                                                     
      - Doji at resistance → force HOLD                                                                        
      - Evening star → force HOLD                                                                              
      - All regimes, swing only                                                                                
    3. ⏳ Universe expansion — add niftymidcap150 (~250 stocks → 150+ trades)                                                                                                                   
    5. ⏳ Scoring version filter in btst outcomes 