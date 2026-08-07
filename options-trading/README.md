# Apex FO — Advanced Options Strategy Execution

Multi-leg options trading module for **NSE FO** and **BSE FO**, inspired by Stoxxo Bridge Advanced Options Strategy Execution. Runs fully in **Simulator** mode with live synthetic option chains, Greeks, order book, and positions.

## Features (from the reference document)

- **Portfolio builder** with predefined strategies: Short/Long Straddle & Strangle, Iron Condor/Butterfly, spreads, covered call, protective put, custom legs
- **Strike selection**: Normal, Relative (ATM±N / ITM / OTM), Premium & Greeks (Delta, IV, Theta, Nearest Premium/Delta)
- **Underlying**: Spot or Future; optional Implied Future ATM
- **Price types**: LTP, BidAsk, BidAskAvg
- **Leg controls**: Idle legs, Wait & Trade, Targets/SL (Premium, AbsolutePremium, Underlying, Strike, Delta/Theta), profit lock & SL trailing, SL wait, OnTarget / OnSL actions (ReExecuteLeg, ReEntry, Pyramiding, SqOff portfolio/legs, etc.)
- **Execution modes**: Manual, StartTime, CombinedPremium, CombinedPremiumCrossover, UnderlyingLevel
- **Range breakout**, premium gap, qty-by-exposure, buy-first / sequential legs, order slicing
- **Combined portfolio** target / SL, profit protection, CE/PE max P&L, dynamic hedges
- **Strategy tags** & user square-off; part entry / exit
- **Exchanges**: NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, RELIANCE, TCS, INFY, HDFCBANK (**NSEFO**); SENSEX, BANKEX (**BSEFO**)

## Quick start

```bash
cd options-trading
chmod +x start.sh
./start.sh
```

Or separately:

```bash
# Backend
cd options-trading/backend
pip install -r requirements.txt
export PYTHONPATH=.
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Frontend
cd options-trading/frontend
npm install
npm run dev
```

- UI: http://127.0.0.1:5173  
- API / docs: http://127.0.0.1:8000/docs  

## Typical flow

1. Open **Portfolio Builder**, pick symbol (e.g. NIFTY / SENSEX) and a predefined strategy.
2. Set leg Target/SL (e.g. Premium `10%`) and combined SL if needed.
3. **Save Portfolio** → **Execute** (Manual mode).
4. Watch **Positions** / **Order Book**; use ±10 on the ticker to stress the underlying.
5. **SqOff**, Strategy SqOff, or User SqOff as needed.

## Tests

```bash
cd options-trading/backend
export PYTHONPATH=.
pytest -q
```

## Architecture

```
options-trading/
  backend/app/
    core/enums.py          # domain enums
    models/schemas.py      # portfolio / leg / order models
    market/                # instrument master, BS Greeks, simulator feed
    brokers/simulator.py   # paper broker
    engine/                # multi-leg execution & monitoring
    api/routes.py          # REST + WebSocket
  frontend/                # React (Vite) trading desk UI
```

> **Important (from the doc):** Re-executed portfolios are named `*_REX*`. Do not reuse those names for new strategies. Prefer Simulator while learning settings.
