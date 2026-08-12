# Apex FO — Advanced Options Strategy Execution (Jainam LIVE + Simulator)

Multi-leg options trading for **NSE FO** and **BSE FO**.  
Supports **Jainam Symphony XTS (SMPA)** live trading and a local **Simulator**.

## Broker endpoints (Jainam)

| Purpose | URL |
|--------|-----|
| Base | `https://smpa.jainam.in:6543` |
| HostLookup | `https://smpa.jainam.in:6543/hostlookup` |
| Interactive | `https://smpa.jainam.in:6543/interactive` |
| Market Data | `https://smpa.jainam.in:6543/apibinarymarketdata` |

(Jainam XTS SMPA gateway — HostLookup enabled before interactive login.)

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

## Run (Simulator by default)

```bash
# one-time deps
pip install -r options-trading/backend/requirements.txt
cd options-trading/frontend && npm install && cd ../..

cd options-trading
./start.sh
# UI  http://127.0.0.1:5173
# API http://127.0.0.1:8000/docs
```

Without Jainam keys (or when login fails with “Data Not found”), keep `TRADING_MODE=SIM`. The UI and strategy engine work fully on the simulator.

### LIVE flow in UI

1. Put **SMPA-activated** Interactive + Market keys in `.env`, set `TRADING_MODE=LIVE`, restart backend
2. Click **Go LIVE + Login**
3. Build/save portfolio → **Execute LIVE**
4. Monitor Order Book / Positions from Jainam

HostLookup returns a quirky `connectionString` (e.g. `.../Nhostlookup`); the client uses only the host root and keeps `uniqueKey` for interactive login. Market login does not send `uniqueKey`.

If Jainam rejects keys, the app stays usable with a simulator market feed and blocks live orders until login succeeds.

### API

- `GET  /api/broker/status`
- `POST /api/broker/mode` `{ "mode":"LIVE" }`
- `POST /api/broker/login`
- `POST /api/broker/stop` — logout Jainam, stop live feed, return to SIM
- `POST /api/system/shutdown` — halt API process (host may restart the service)
- `POST /api/portfolios/{id}/execute-live`

## Features

Portfolio builder, predefined strategies, relative/premium/Greek strikes, Wait & Trade, leg & combined Tgt/SL, ReEntry/ReExecute, range breakout, dynamic hedges, strategy tags, part entry/exit, order slicing.

## Tests

```bash
cd options-trading/backend
export PYTHONPATH=. TRADING_MODE=SIM
pytest -q
```
