# SAGE Data Governance — PII & Sensitive Data Control

Guide for deployments where **local inference agents** handle sensitive work/customer data and **remote agents** (Ollama on another machine, cloud LLM providers) share a central memory service.

**Goal:** Customer PII and sensitive work data must **not** enter shared memory — or must be **redacted/blocked** before storage.

---

## Threat Model

| Risk | Source | Impact |
|:---|:---|:---|
| PII in semantic facts | Agent stores memory after customer chat | Cloud agent retrieves name/email/SSN via search |
| PII in episodic messages | Conversation sync to SAGE | Full chat history leaked to any agent with same profile |
| Cross-tier bleed | Same API key on local + cloud agents | Sensitive fact visible everywhere |
| Embedding side-channel | Vector of redacted text | Original text gone but semantic neighbors may still leak context |

**Primary rule:** Separation by **profile + API key + network**, with **server-side PII enforcement** on the shared tier.

---

## Recommended Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│  sage-server VM                                                         │
│                                                                         │
│  Profile: general-shared          Profile: local-restricted (optional)  │
│  ─────────────────────          ─────────────────────────────────────   │
│  API key → cloud + remote Ollama  API key → local inference VM ONLY     │
│  SAGE_PII_POLICY=reject           Firewall: IP allowlist                │
│  data_tier: public                data_tier: internal                   │
│  NO customer PII                  Still run PII reject for customer data│
└─────────────────────────────────────────────────────────────────────────┘
         ▲                                    ▲
         │ HTTPS                              │ HTTPS (VLAN only)
         │                                    │
┌────────┴────────────┐              ┌─────────┴──────────────┐
│ Remote agent host   │              │ Local inference VM     │
│ Ollama + cloud APIs │              │ Hermes + local LLMs    │
│ general-shared key  │              │ general-shared OR      │
│                     │              │ local-restricted key   │
└─────────────────────┘              └────────────────────────┘
```

### Profile layout (recommended)

| Profile | Agents | Stores | PII policy |
|:---|:---|:---|:---|
| **general-shared** | Remote Ollama, cloud LLM Hermes | Sanitized facts only | `reject` (hard block) |
| **local-restricted** | Local inference only (optional) | Internal work patterns, no customer PII | `reject` or `redact` |
| **Do not** use one profile for all | — | — | Cloud agents will see everything |

**Simplest safe default:** Local sensitive agents use **local SQLite memory only** (Hermes default). Remote agents use SAGE **general-shared** with PII reject. Only **abstract, non-customer** learnings cross into SAGE.

---

## Enforcement Layers

Apply all applicable layers. One alone is not enough.

### Layer 1 — Profile & key separation (required)

- Issue **different API keys** per data tier.
- Put cloud/remote agent keys in a secrets manager; never on the local sensitive VM.
- Optional: nginx `allow` directive per profile path (future) or separate listener ports per tier.

Create profiles:

```sql
-- Shared tier: remote + cloud agents (NO customer data)
INSERT INTO profiles (name, api_key_prefix, api_key_hash, metadata)
VALUES (
  'general-shared',
  '<prefix16>',
  '<argon2-hash>',
  '{"data_tier": "public", "pii_policy": "reject", "agents": ["ollama-remote", "hermes-cloud"]}'
);

-- Optional: local-only tier (still block customer PII)
INSERT INTO profiles (name, api_key_prefix, api_key_hash, metadata)
VALUES (
  'local-restricted',
  '<prefix16>',
  '<argon2-hash>',
  '{"data_tier": "internal", "pii_policy": "reject", "allowed_ips": ["<SAGE-NET-IP>"]}'
);
```

### Layer 2 — Server-side PII guard (required for shared tier)

SAGE server supports `SAGE_PII_POLICY`:

| Value | Behavior |
|:---|:---|
| `reject` | HTTP 422 if email, phone, SSN, PAN-like, common API secrets detected |
| `redact` | Replace with `[REDACTED-*]` labels before insert |
| `off` | No scan (not recommended for general-shared) |

Set on **sage-server** in `/opt/sage-mcp/.env`:

```ini
SAGE_PII_POLICY=reject
```

Applies to:

- `POST /api/v1/memory/store`
- `POST /api/v1/memory/batch_store`
- `POST /api/v1/conversations/{id}/messages`

Per-profile override (optional): `profiles.metadata.pii_policy` — server reads profile metadata after auth (when implemented; env default applies today).

### Layer 3 — Agent-side sanitization (required)

Agents must **not rely on the server alone**. Before calling SAGE:

1. Strip or summarize customer identifiers locally.
2. Store **patterns**, not **records**:
   - Bad: `"Customer John Smith (john@acme.com) disputed invoice #8842"`
   - OK: `"Customer disputed invoice; resolution pending (retail vertical)"`
3. Set metadata on every write:

```json
{
  "data_classification": "public",
  "contains_customer_data": false,
  "sanitized": true,
  "agent_id": "hermes-cloud"
}
```

Reject at agent layer if `contains_customer_data` would be true.

### Layer 4 — Episodic store discipline

**Messages table is high risk** — full chat content, not just facts.

| Agent type | Episodic to SAGE? |
|:---|:---|
| Cloud / remote Ollama | **No** — disable conversation sync; semantic facts only |
| Local sensitive | **No** for customer sessions; optional for internal dev chats |
| General automation | Sanitized summaries only |

If Hermes syncs sessions today, **disable episodic export** for cloud agents until content is sanitized.

### Layer 5 — Network

- Cloud agent host reaches sage-server on **10GbE VLAN** only.
- PostgreSQL port **never** exposed.
- Consider denying general-shared profile from local sensitive VM IPs if that VM should never write shared memory.

---

## Sensitive Data Categories to Block

| Category | Examples | Detection |
|:---|:---|:---|
| Direct identifiers | Name + account number, employee ID | Agent rules + manual review |
| Contact PII | Email, phone, address | Server regex (`pii_guard.py`) |
| Government IDs | SSN, passport, driver's license | Server regex |
| Financial | Credit card, bank account | Server regex + agent rules |
| Secrets | API keys, tokens, passwords | Server regex |
| Customer content | Ticket bodies, CRM exports | Agent summarization before store |
| Health (HIPAA) | Diagnosis, MRN | Do not store; agent blocklist |

Regex detection is **heuristic** — false positives and misses happen. Combine with agent-side classification.

---

## Hermes Configuration Patterns

### Remote / cloud agent (general-shared only)

```yaml
memory:
  provider: sage_postgres
  base_url: https://<SAGE-NET-IP>:8743
  api_key: "<general-shared-key>"
  # Agent hook: sanitize before store (required)
  store_policy:
    allow_customer_data: false
    max_classification: public
  episodic:
    enabled: false          # do not sync raw conversations
```

### Local sensitive agent

**Option A — safest:** local SQLite memory only, no SAGE.

```yaml
memory:
  provider: sqlite
  path: ~/.hermes/sage-local-sensitive
```

**Option B — internal patterns only:** separate profile + PII reject.

```yaml
memory:
  provider: sage_postgres
  base_url: https://<SAGE-NET-IP>:8743
  api_key: "<local-restricted-key>"
  store_policy:
    allow_customer_data: false
    sanitize: true
  episodic:
    enabled: false
```

---

## Operational Checks

### Daily (automated)

```sql
-- Sample recent facts for manual spot-check (run as superuser, general-shared profile)
SELECT id, left(text, 120), source, created_at
FROM facts
WHERE profile_id = '<general-shared-uuid>'
ORDER BY created_at DESC
LIMIT 20;
```

### Weekly

- Run PII audit script (see below) across `facts.text` and `messages.content`.
- Review agents still using correct API keys (no key rotation drift).
- Confirm cloud agents have episodic sync disabled.

### Audit script (server)

```bash
cd /opt/sage-mcp
.venv/bin/python <<'PY'
import asyncio, os, asyncpg
from pii_guard import pii_kinds

DSN = os.environ["SAGE_DSN"]
PROFILE = os.environ["AUDIT_PROFILE_ID"]

async def main():
    conn = await asyncpg.connect(DSN)
    rows = await conn.fetch(
        "SELECT id, text FROM facts WHERE profile_id = $1 ORDER BY created_at DESC LIMIT 5000",
        PROFILE,
    )
    bad = [(r["id"], pii_kinds(r["text"])) for r in rows if pii_kinds(r["text"])]
    print(f"Scanned {len(rows)} facts, PII hits: {len(bad)}")
    for fid, kinds in bad[:10]:
        print(f"  {fid}: {kinds}")
    await conn.close()

asyncio.run(main())
PY
```

Alert if `PII hits > 0` on **general-shared** profile.

---

## Incident Response

If PII is found in general-shared memory:

1. **Stop writes** — rotate API key or set `SAGE_PII_POLICY=reject` and restart server.
2. **Identify scope** — audit script + `source` / `metadata.agent_id`.
3. **Delete facts** — `DELETE FROM facts WHERE id = ...` (as schema owner, set profile GUC).
4. **Rotate keys** for affected profile; redeploy agent configs.
5. **Root cause** — agent sanitization gap vs episodic sync vs migration import.

---

## Roadmap: Future Hardening

| Priority | Feature |
|:---|:---|
| P0 | Per-profile `pii_policy` from `profiles.metadata` (override env) |
| P0 | Hermes pre-store sanitization hook (official) |
| P1 | Required `data_classification` metadata on store; reject if not `public` on general profile |
| P1 | Episodic sync off by default for cloud profiles |
| P2 | NER-based PII (spaCy/presidio) as optional ingest sidecar |
| P2 | DLP scan on attachment uploads |
| P3 | Automatic quarantine table for rejected store attempts (audit without storing content) |

---

## Related Docs

- **DEPLOYMENT.md** — server install
- **OPERATIONS.md** — monitoring
- **ROADMAP.md** — Phase 8 enhancements
- **src/pii_guard.py** — server-side patterns
