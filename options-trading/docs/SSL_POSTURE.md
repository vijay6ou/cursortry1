# Jainam TLS / SSL posture

## Default

`JAINAM_DISABLE_SSL_VERIFY` defaults to **`false`** (verify ON). The XTS
HTTP client uses `httpx.Client(verify=…)`.

## Current VPS exception

The Apex FO VPS gateway (`smpa.jainam.in`) has historically been run with:

```bash
JAINAM_DISABLE_SSL_VERIFY=true
```

This is an **explicit, documented exception** — not silent. Startup logs:

- `ssl_verify=False`
- a WARNING pointing at this document

## Why the exception exists

Some Jainam SMPA endpoints present certificates that fail standard CA
verification from the VPS trust store. Disabling verify unblocks login /
orders; it does **not** encrypt less — it only skips authenticity checks
(MITM risk on the path to Jainam).

## Required before unattended LIVE claim

Pick one and record it in the ops runbook:

1. **Preferred:** Install the correct intermediate/CA chain (or Jainam-
   provided cert) into the VPS trust store and set
   `JAINAM_DISABLE_SSL_VERIFY=false`.
2. **Accepted exception:** Keep verify off, but restrict network egress to
   Jainam only, keep `ALERT_WEBHOOK_URL` + single-worker lease on, and
   treat the desk as **supervised LIVE** until (1) is done.

## Checklist

- [ ] Decide verify-on vs documented exception
- [ ] Confirm startup log matches the decision
- [ ] Do not ship `JAINAM_DISABLE_SSL_VERIFY=true` as the silent default
