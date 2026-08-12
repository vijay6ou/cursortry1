# Dashboard logic and durability audit

## Scope

Static control-to-API tracing plus runtime restart, refresh, storage-corruption,
and production-build validation. The audit covers Builder, Portfolios, Orders,
Positions, Strategy Tags, Option Chain, Activity, broker controls, engine
monitoring, and deployment storage.

## What is now wired and durable

| Dashboard promise | Logical implementation |
|---|---|
| Unsaved Builder state survives refresh/restart | `dashboard_workspace` is stored server-side in SQLite; browser storage is only a startup fallback. The top bar reports SAVING/SAVED/ERROR. |
| Running parameters survive process restart | Full `PortfolioRuntime` checkpoints include config, component legs, fills, quantities, average prices, target/SL baselines, status, Greeks and timestamps. |
| Paper orders and positions survive restart | Simulator order/position books are saved after each mutation and restored during broker construction. |
| Every-minute trade detail | One complete IST-minute book stores portfolios and component legs, orders, positions, users, tags, broker status and PnL for 180 days by default. |
| Operators can verify memory | Memory tab shows SQLite integrity, latest capture, retention, deployment-volume readiness, minute summaries, and inspectable portfolio/leg books. |
| Crash-safe local writes | Portfolio/tag checkpoints use write + flush + fsync + atomic rename and retain a previous good backup. Activity/PnL append logs are flushed and fsynced. SQLite uses WAL and `synchronous=FULL`. |
| User risk settings and SIM feed controls survive | Users, pause/speed, and explicit SIM/LIVE mode choice are stored in durable state. |
| Orders → Cancel | The UI already called the endpoint, but the backend code was unreachable and unregistered. The POST route is now registered and tested. |
| Monitoring dropdowns affect behavior | Realtime, MinuteClose, and Interval now gate leg target, leg SL, combined target/SL, and re-entry evaluation at their configured cadence. |
| Pause Feed cannot freeze LIVE prices | The control is hidden in LIVE mode and the backend endpoint now addresses the simulator feed directly rather than the active runtime proxy. |
| Builder cannot execute stale edits | Execute is disabled while the selected portfolio differs from the draft, Save refreshes the draft from the server response, and New clears the old selection. |
| LIVE execution uses one safety gate | Builder and Portfolios controls disable while the feed is unhealthy; backend execute/re-execute/adjust routes also reject non-LIVE feed state. |
| Premium and strategy limits are real | Receive Premium derives from net credit instead of a nonexistent runtime field; Strategy Max Profit/Loss can now be edited, saved, and enforced. |
| Manual Enable ambiguity removed | Manual portfolios show Execute only. Automatic portfolios show the accurately named Arm Auto Entry action. |
| Every mutator checkpoints immediately | Enable/disable, apply strategy, apply tag defaults, strategy square-off, and user square-off persist before returning instead of relying on the 15-second loop. |

## Important deployment truth

Code cannot make an ephemeral container disk survive replacement. Set
`APEX_DATA_DIR` (or `OPTIONS_DATA_DIR`) to a mounted persistent volume. The
Memory tab intentionally reports a red redeployment warning until that is done.
Without a volume, process crashes and browser refreshes recover correctly, but a
host/container replacement can still remove local data.

The durable directory contains:

- `dashboard_memory.sqlite3` plus SQLite WAL files
- `portfolios.json` and `portfolios.json.bak`
- `strategy_tags.json` and its backup
- daily activity and PnL JSONL files

Back up this directory off-host. There is currently no automated remote backup.

## Remaining shortcomings

### Critical

1. **LIVE restart reconciliation is incomplete.** The engine restores its open
   runtime and resumes monitoring, but it does not prove each restored leg
   matches the Jainam net position before allowing automated exits. Jainam's
   position API drops the dashboard portfolio/leg IDs, so reconciliation needs
   a durable broker-order-to-leg mapping and an explicit recovery state for
   ambiguous matches.
2. **No high-availability execution owner.** SQLite and in-process locks assume
   one backend process. Running multiple Uvicorn workers/replicas can start
   multiple monitor loops and duplicate orders. Deployment must remain
   single-worker until a distributed lease/leader lock exists.
3. **Blocking waits run inside the monitor loop lock.** Entry/exit slicing and
   SL waits use `time.sleep`; across many portfolios this can delay risk checks
   and emergency actions. They should become scheduled, non-blocking state
   transitions.

### High

4. **Several saved schema options still have no engine behavior.** These are
   not currently exposed in the main Builder, but Strategy Tag/API payloads can
   save them: `keep_users_in_sync`, positional target/SL windows,
   `leg_day_open_condition`, `leg_min_day_change`,
   `if_leg_condition_fails`, `max_ce_pe_spread`, and Wait-and-Trade monitoring
   cadence. They should be implemented before being added to visible UI.
5. **Persistence failures are logged but trading mutations still return
   success.** A disk-full/read-only filesystem can therefore accept an action
   that is not checkpointed. Mutating APIs need a surfaced durability result,
   alert state, and fail-safe policy.
6. **Activity and PnL history are daily flat files without compaction or remote
   replication.** The minute SQLite history is retained automatically, but
   JSONL files can grow indefinitely and malformed lines are silently skipped.
7. **No restore/import workflow.** There is no operator UI to export an
   encrypted backup, validate it, preview a restore, or roll back to a selected
   checkpoint.

### Medium

8. **Polling is heavy and failures are mostly silent.** Portfolios/orders/
   positions/status poll every four seconds, underlyings every two seconds,
   balance every ten seconds, and tags every fifteen seconds. Most transient
   errors keep stale values without showing data age. Consolidate this into a
   versioned websocket snapshot with stale-age indicators and backoff.
9. **Websocket authentication and browser security need hardening.** The HTTP
   PIN middleware does not establish an explicit websocket authorization
   handshake. CORS is wildcard while credentials are enabled, and the returned
   bearer token is also stored in browser storage. Restrict origins, require
   secure cookies in HTTPS, and authenticate websocket connections.
10. **No schema migrations beyond permissive Pydantic validation.** Portfolio
    JSON has a version number but no migration registry. Future field/enum
    changes can skip an invalid portfolio at boot. Add explicit migrations,
    quarantine, and a recovery alert listing skipped records.
11. **Observability is local logs only.** There are no metrics/alerts for missed
    monitor ticks, snapshot age, persistence failures, broker reconnect loops,
    order rejection rates, or event-loop lock latency.
12. **No end-to-end LIVE sandbox tests.** Simulator tests cover engine paths,
    but Jainam response-shape drift, partial fills, reconnects, duplicate broker
    callbacks, and crash-between-place-and-checkpoint scenarios need a fake XTS
    integration harness before relying on unattended recovery.
13. **Roll preview still has two implementations.** The Positions UI computes
    its first preview locally while the LIVE backend has a broker-aware dry-run.
    Use the backend dry-run as the authoritative preview before punching.
14. **User SqOff does not guarantee account-flat.** It exits active engine
    portfolios but does not necessarily flatten Option Chain quick trades,
    broker-orphan positions, or books no longer linked to an engine portfolio.

## Recommended next sequence

1. Add LIVE reconciliation with `RECOVERY_REQUIRED`, durable broker mappings,
   operator review, and idempotency keys.
2. Replace blocking sleeps with persisted scheduled actions.
3. Make persistence health part of every mutating response and block new risk
   when durable storage is unhealthy.
4. Add export/restore and off-host backups.
5. Implement or remove the remaining unbacked schema options.
6. Consolidate polling and add stale-data/monitor-lag telemetry.
