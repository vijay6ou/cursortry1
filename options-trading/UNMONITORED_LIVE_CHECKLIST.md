# Unmonitored LIVE readiness checklist

Goal: leave Apex FO running LIVE without a human watching, with auto
entry / tgt / SL / re-entry still safe when Jainam blips, the process
restarts, or fills are late.

## Definition of done

Unmonitored LIVE is allowed only when all **P0** items are green and a
supervised soak has passed. Until then: **supervised LIVE only**.

| Gate | Meaning |
|---|---|
| P0 | Must ship before any unattended LIVE book |
| P1 | Required before multi-strategy / full-day unattended |
| P2 | Hardening / ops maturity |

---

## P0 — must have

### 1. Session keepalive & truthful health
- [x] Background keepalive (not only UI `/broker/ping`) repairs `e-session-0005/0007`
- [x] Successful market poll clears stale `last_error`
- [x] Connection state never reports LIVE when quotes/orders fail auth
- [x] Stacked logins cannot invalidate a good session (single-flight login)
- [x] After repair, feed + books resume without human click

### 2. Fail-closed risk freeze
- [x] When connection ≠ LIVE: block **new** risk (entry, re-entry, chain, adjust)
- [x] Auto tgt/SL/exit placement also frozen until feed healthy (or explicit override)
- [x] Manual emergency SqOff still allowed if interactive session is up
- [x] UI shows **ARMED / FROZEN** clearly

### 3. Restart reconcile (exists — tighten)
- [x] Symbol/qty NetWise reconcile → `RecoveryRequired`
- [x] Durable broker AppOrderID ↔ leg mapping persisted
- [x] Idempotency key on every LIVE place (no double punch after retry) — deterministic `(portfolio,leg,intent,slice,gen)`, persisted before HTTP
- [x] Ambiguous matches stay parked (no silent auto-exit)
- [x] Stop LIVE / Halt flatten-or-refuse (force parks RecoveryRequired; never SIM-manage LIVE legs)

### 4. Fill truth
- [x] Engine path polls history ~4s
- [x] Pending OPEN fills continue polling in monitor (not one-shot)
- [x] Chain / position actions either wait fill or attach async fill watcher
- [x] Partial fills update engine qty before further risk

### 5. No blocking sleep under global risk lock
- [x] Monitor ticks per portfolio lock (partial)
- [x] Entry/exit/SL delays are scheduled state transitions (no `time.sleep` in locked path)
- [x] One slow square-off cannot stall other books' risk checks
- [x] LIVE place uses `wait_fill=False` + fill watchers; broker I/O releases engine RLock

### 6. Operator visibility
- [x] Deploy commit / history banner
- [x] Day PnL from fills when NetWise empty
- [x] Persistent **desk health** strip: mode, feed, armed, last repair, snapshot age
- [x] Activity event on freeze / repair / reconcile park

---

## P1 — before full-day unattended

- [x] Persist-failure fail-closed (disk full → reject mutations)
- [x] Explicit engine-only SL warning (LIVE desk + flags) + max-loss kill switch (`loss_kill` / clear API)
- [x] Off-host alert hook (webhook) on LOGIN_REQUIRED / FROZEN / reconcile park (`ALERT_WEBHOOK_URL`)
- [x] SSL verify posture documented (`docs/SSL_POSTURE.md`; VPS currently verify-off exception)
- [x] Account-flat emergency (`POST /api/broker/account-flat` — engine + NetWise residuals)
- [x] Single-worker enforced via file lease + docs (`docs/SINGLE_WORKER.md`)
- [x] Crash/retry idempotency + stop-with-open-risk tests (Wave C/D + E suites)

## P2 — maturity

- [ ] Metrics: missed ticks, repair count, order reject rate, lock wait
- [ ] Encrypted backup / restore UI
- [ ] Websocket snapshot instead of heavy polling
- [ ] CORS / cookie hardening for public HTTPS

---

## Architecture target (P0)

```
UI ──► API gates (_require_live_ready + armed flag)
         │
         ▼
   Runtime keepalive thread ──► Jainam interactive + market
         │                         │
         │                         ▼
         │                    Live feed (clears errors on OK)
         ▼
    Engine monitor
     • if not armed/LIVE → freeze new risk + auto exits
     • scheduled actions queue (no sleep under lock)
     • fill watchers for OPEN orders
     • reconcile on boot → RecoveryRequired
```

## Soak criteria (before claiming unmonitored)

1. 1 full market session supervised with keepalive repairs observed
2. Process restart mid-session → reconcile parks or resumes correctly
3. Forced token kill → auto-repair within 60s without duplicate orders
4. Disk persist failure test → mutations rejected
5. No unexplained orphan positions vs Jainam NetWise

## Re-evaluation (after this P0 ship)

**Code readiness for unmonitored LIVE: improved, still not green for soak.**

Shipped: keepalive, fail-closed freeze, durable AppOrderID map + client
idempotency keys, pending/orphan fill watchers, scheduled delays, desk
ARMED/FROZEN strip, emergency SqOff on interactive-only.

Still required before unattended claim: supervised market soak (criteria
1–3), prefer SSL verify-on (see `docs/SSL_POSTURE.md`), and exchange SL
or continued acceptance of engine-only SL under supervision.
