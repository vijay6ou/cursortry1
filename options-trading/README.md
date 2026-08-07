# Apex FO — Advanced Options Strategy Execution (Jainam LIVE + Simulator)

Multi-leg options trading for **NSE FO** and **BSE FO**.  
Supports **Jainam Symphony XTS (SMPC)** live trading and a local **Simulator**.

## Broker endpoints (Jainam)

| Purpose | URL |
|--------|-----|
| Base | `https://smpc.jainam.in:14543` |
| HostLookup | `https://smpc.jainam.in:14543/hostlookup` |
| Market Data | `https://smpc.jainam.in:14543/apibinarymarketdata` |
| Interactive | `https://smpc.jainam.in:14543/interactive/...` |

## Configure LIVE keys

```bash
cd options-trading/backend
cp .env.example .env
# edit .env — fill Interactive + Market appKey/secretKey (+ client ID if dealer)
```

Required env vars:

- `JAINAM_INTERACTIVE_APP_KEY` / `JAINAM_INTERACTIVE_SECRET_KEY`
- `JAINAM_MARKET_APP_KEY` / `JAINAM_MARKET_SECRET_KEY`
- `JAINAM_CLIENT_ID` (dealer only)
- `TRADING_MODE=LIVE`
- Optional: `JAINAM_HOSTLOOKUP_PASSWORD` (default `2021HostLookUpAccess`)

**Never commit `.env`.** LIVE mode places **real orders with real money**.

## Run

```bash
cd options-trading
./start.sh
# UI  http://127.0.0.1:5173
# API http://127.0.0.1:8000/docs
```

### LIVE flow in UI

1. Set keys in `.env` and restart backend
2. Click **Go LIVE + Login** (requires confirm phrase)
3. Build/save portfolio → **Execute LIVE**
4. Monitor Order Book / Positions from Jainam

Confirm phrase: `I_UNDERSTAND_LIVE_ORDERS`

### API

- `GET  /api/broker/status`
- `POST /api/broker/mode` `{ "mode":"LIVE", "confirm":"I_UNDERSTAND_LIVE_ORDERS" }`
- `POST /api/broker/login`
- `POST /api/portfolios/{id}/execute-live` `{ "confirm":"I_UNDERSTAND_LIVE_ORDERS" }`

## Features

Portfolio builder, predefined strategies, relative/premium/Greek strikes, Wait & Trade, leg & combined Tgt/SL, ReEntry/ReExecute, range breakout, dynamic hedges, strategy tags, part entry/exit, order slicing.

## Tests

```bash
cd options-trading/backend
export PYTHONPATH=. TRADING_MODE=SIM
pytest -q
```
