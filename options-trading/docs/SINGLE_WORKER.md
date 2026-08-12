# Single-worker requirement

Apex FO keeps portfolio risk state, the monitor loop, and Jainam sessions in
**one process**. Running multiple uvicorn workers (or replicas) would start
multiple monitors and can duplicate LIVE orders.

## Enforcement

- On startup the API acquires an exclusive file lease at
  `$APEX_DATA_DIR/worker.lease` (default `options-trading/data/worker.lease`).
- A second process that cannot take the lease **refuses to start**.
- Disable only for local experiments: `ENFORCE_SINGLE_WORKER=false`.

## systemd (VPS)

```ini
ExecStart=/usr/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# Do NOT add --workers N
```

Keep a single `apex-fo.service` unit. Do not put the app behind a multi-replica
orchestrator without a distributed lease redesign.

## Alerts

Set `ALERT_WEBHOOK_URL` to a Slack/Discord/etc. incoming webhook. The desk POSTs
JSON on `freeze`, `repair`, `park`, `fill_timeout`, `disarm`, `persist`, and
other warn/err activity kinds.
