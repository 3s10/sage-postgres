# Secret compromise runbook (IoC-only key change)

SAGE follows **change secrets only on indication of compromise (IoC)** — not calendar
rotation, not “best practice” hygiene, not pre-merge convenience.

Rotating keys without an IoC increases outage risk (agents 401 until redeployed) and does
not help if the key was never exposed.

---

## When to act (valid IoC)

| IoC | Example |
|:---|:---|
| Key exposure | Found in CI log, git, Slack, ticket, paste site |
| Host compromise | Agent VM or `~/.hermes/sage.env` on stolen/malware machine |
| Abuse signal | pgAudit / nginx logs show memory API abuse from this profile |
| Insider / offboarding | Operator left; key may have been copied |
| Wrong tenant data | Confirmed cross-profile leak tied to a specific key |

## When **not** to act

- Quarterly / annual rotation schedule
- Compliance checkbox without a specific incident
- “Just refreshing” a key that still works
- Load testing (create a **throwaway profile** instead)

---

## Response procedure

All steps run **on the SAGE server** with `SAGE_SCHEMA_DSN` (schema owner). Agents never
run `sage_admin.py`.

### 1. Stop the bleed (optional immediate lockout)

```bash
export SAGE_SCHEMA_DSN='postgresql://sage_schema_owner@localhost/sage'
python scripts/sage_admin.py profiles compromise-response \
  --profile '<uuid>' \
  --reason 'API key found in public CI artifact' \
  --confirm-ioc \
  --revoke-only
```

Every client holding the old key gets **401 immediately**. No new key is printed yet.

### 2. Issue replacement key for redeploy

When agents are ready to update `~/.hermes/sage.env`:

```bash
python scripts/sage_admin.py profiles compromise-response \
  --profile '<uuid>' \
  --reason 'API key found in public CI artifact — reissue after revoke' \
  --confirm-ioc
```

Copy `API_KEY=` to a secure channel. Update each agent host. **Mode 600** on `sage.env`.

### 3. Verify

```bash
# On each agent
sage-memory health
hermes memory status
```

### 4. Record

- Append incident notes to your ticket system
- `profiles.metadata.key_events` holds timestamp + reason (no key material)
- Grep server journal for `ioc_key_response` audit lines

---

## Initial provisioning (not IoC)

New profiles use **create**, not compromise-response:

```bash
python scripts/sage_admin.py profiles create shared-agents
# or: python _create_profile.py shared-agents
```

---

## Related

- [OPERATIONS.md](OPERATIONS.md) — incident runbook
- [DATA_GOVERNANCE.md](DATA_GOVERNANCE.md) — PII incident response (may also require key change)
- [client/hermes/README.md](../client/hermes/README.md) — agent credential layout
