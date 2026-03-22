# BTST Stock Screener

A Python CLI tool for **B**uy **T**oday **S**ell **T**omorrow stock screening and algorithm-based trading suggestions. The tool analyzes Indian stock market data (NSE/BSE) using technical indicators to generate BUY/HOLD signals with confidence scores.

![Python](https://img.shields.io/badge/python-3.8+-blue.svg)
![License](https://img.shields.io/badge/license-MIT-green.svg)

## Features

- 🔍 **BTST Signal Detection** - Identifies stocks with high BTST potential
- 📊 **Technical Analysis** - RSI, MACD, Volume Spike, Support/Resistance
- 🎯 **Confidence Scoring** - 0-100 score based on multiple factors
- 💼 **Watchlist Management** - Track your favorite stocks
- 📈 **Portfolio Tracking** - Paper trade and track P&L
- 📤 **Export Results** - CSV and JSON export support
- 🎨 **Beautiful CLI** - Rich terminal output with tables

## Quick Start

### 1. Installation

```bash
# Clone the repository
git clone <repository-url>
cd Indian-Stock-Market-API

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Configuration (Optional)

```bash
# Copy environment template
cp .env.example .env

# Edit .env to customize settings
nano .env
```

### 3. Run the Screener

```bash
# Scan default watchlist
python main.py scan

# Scan specific stocks
python main.py scan --symbols RELIANCE.NS,TCS.NS,INFY.NS

# Scan with custom confidence threshold
python main.py scan --min-confidence 70

# Export results
python main.py scan --export signals.csv
```

## Usage Examples

### Watchlist Management

```bash
# Add stocks to watchlist
python main.py add RELIANCE.NS,TCS.NS,HDFCBANK.NS

# View watchlist
python main.py watchlist

# Remove stocks
python main.py remove INFY.NS
```

### Stock Analysis

```bash
# Deep analysis of a single stock
python main.py analyze RELIANCE.NS
```

### Daily Workflow

```bash
# 1. Update watchlist (one-time setup)
python main.py add RELIANCE.NS,TCS.NS,INFY.NS,HDFCBANK.NS,ICICIBANK.NS

# 2. Run screener at 2:30-3:15 PM
python main.py scan

# 3. Export for further analysis
python main.py scan --export today_signals.csv
```

## BTST Signal Algorithm

The screener generates signals based on 4 key components:

| Component | Weight | Factors |
|-----------|--------|---------|
| **Volume Analysis** | 25% | Volume spike vs 20-day average |
| **Price Momentum** | 25% | Intraday change %, position in day's range |
| **Technical Indicators** | 25% | RSI, MACD, Support/Resistance proximity |
| **Pattern/Setup** | 25% | Trend alignment, volatility, price action |

### Signal Thresholds

- **BUY**: Confidence ≥ 60 (configurable)
- **HOLD**: Confidence 40-59
- **AVOID**: Negative momentum or overbought conditions

## Data Provider

**Primary**: [Yahoo Finance](https://finance.yahoo.com/) via `yfinance`

- ✅ Free, no API key required
- ✅ 15-20 minute delayed data (sufficient for BTST)
- ✅ Historical data for backtesting
- ✅ Covers all NSE/BSE stocks

## Project Structure

```
btst-screener/
├── src/
│   ├── __init__.py
│   ├── client.py          # Yahoo Finance API client
│   ├── models.py          # Data models (Stock, BTSTSignal)
│   ├── indicators.py      # Technical indicators (RSI, MACD, etc.)
│   ├── screener.py        # BTST signal generation engine
│   ├── utils.py           # Utility functions
│   └── cli.py             # Command-line interface
├── data/
│   ├── watchlist.txt      # Your stock watchlist
│   └── cache/             # Cached API responses
├── config.py              # Configuration settings
├── requirements.txt       # Python dependencies
├── main.py                # Entry point
├── PROJECT_KT.md          # Detailed project documentation
└── README.md              # This file
```

## Configuration

Edit `.env` file to customize:

```env
# BTST Screener Settings
MIN_CONFIDENCE_THRESHOLD=60      # Minimum confidence for BUY signal
VOLUME_SPIKE_THRESHOLD=2.0       # 2x average volume for volume spike
STOP_LOSS_PERCENT=2.0            # Default stop loss %
TARGET_PERCENT=4.0               # Default target %

# RSI Settings
RSI_PERIOD=14
RSI_OVERBOUGHT=70
RSI_OVERSOLD=30
```

## CLI Commands

| Command | Description |
|---------|-------------|
| `scan` | Scan stocks and generate BTST signals |
| `analyze SYMBOL` | Deep analysis of a single stock |
| `watchlist` | View current watchlist |
| `add SYMBOLS` | Add stocks to watchlist |
| `remove SYMBOLS` | Remove stocks from watchlist |

### Scan Options

```bash
python main.py scan [OPTIONS]

Options:
  -s, --symbols TEXT       Comma-separated stock symbols
  -f, --file PATH          File with stock symbols
  -c, --min-confidence INT Minimum confidence threshold (default: 60)
  -e, --export PATH        Export results to file
  --format [csv|json]      Export format (default: csv)
```

## Sample Output

```
╔═══════════════════════════════════════════════════════════╗
║           BTST STOCK SCREENER v0.1.0                      ║
║                                                           ║
║   Buy Today Sell Tomorrow - Signal Generation Tool        ║
║   Data: Yahoo Finance (15-20 min delayed)                 ║
╚═══════════════════════════════════════════════════════════╝

Scanning 18 stocks...

Found 3 BUY signals (min confidence: 60)

                         BTST Signals                          
┌─────────────┬────────┬──────┬──────────┬─────────┬──────────┬─────────────────────┐
│ Symbol      │ Signal │ Conf │ Price    │ Change  │ Volume   │ Entry → Target      │
├─────────────┼────────┼──────┼──────────┼──────────┼──────────┼─────────────────────┤
│ RELIANCE.NS │ 🟢 BUY │ 75   │ ₹2456.75 │ +2.45%  │ 3.2x     │ ₹2457 → ₹2555       │
│ TCS.NS      │ 🟢 BUY │ 68   │ ₹3456.20 │ +1.85%  │ 2.5x     │ ₹3456 → ₹3594       │
│ INFY.NS     │ 🟢 BUY │ 62   │ ₹1567.80 │ +1.20%  │ 2.1x     │ ₹1568 → ₹1631       │
└─────────────┴────────┴──────┴──────────┴──────────┴──────────┴─────────────────────┘
```

## Risk Disclaimer

⚠️ **IMPORTANT**: This tool is for educational and informational purposes only.

- Not financial advice
- Past performance doesn't guarantee future results
- Always do your own research
- Test strategies with paper trading first
- Never risk more than you can afford to lose

## Roadmap

- [x] Core BTST screener
- [x] Technical indicators (RSI, MACD, Volume)
- [x] CLI interface
- [x] Watchlist management
- [ ] Backtesting module
- [ ] Portfolio tracking with P&L
- [ ] Historical performance analysis
- [ ] Web dashboard
- [ ] Telegram/Email alerts
- [ ] Integration with broker APIs (SmartAPI, etc.)

## License

MIT License - Free for personal and commercial use.

## Contributing

Contributions welcome! Please feel free to submit a Pull Request.

---

**Made with ❤️ for Indian stock traders**