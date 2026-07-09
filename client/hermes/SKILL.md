---
name: sage-memory
description: Store and search shared multi-agent memory in the SAGE PostgreSQL service via the sage-memory CLI. Use for cross-session or cross-agent memory ("remember this for other agents", "what do the other agents know about X").
triggers:
  - "sage memory"
  - "shared memory"
  - "sage search"
  - "sage store"
  - "remember across agents"
  - "what do other agents know"
---

# SAGE Shared Memory Connector

SAGE is the centralized PostgreSQL memory service shared by all Hermes agents.
Use the `sage-memory` CLI — never psql — to interact with it. Credentials live
in `~/.hermes/sage.env` (mode 600, do not print or edit).

## Commands

```bash
# Liveness (unauthenticated)
~/.hermes/bin/sage-memory health

# Store a fact into shared memory (embeds locally, ~2s model load)
~/.hermes/bin/sage-memory store "Tristen prefers compact JSON output" \
    --type user_profile --confidence 0.9

# Semantic search (returns compact JSON: id, text, distance, fact_type, source)
~/.hermes/bin/sage-memory search "output format preferences" --top-k 5
```

`--type` is one of: `agent_memory` (default), `user_profile`, `evidence`,
`concept`, `document`. `--metadata '{"k":"v"}'` attaches JSON; `agent_id` is
added automatically from `SAGE_AGENT_ID`.

## When to use

- **Store**: durable facts other agents/sessions should see — decisions,
  user preferences, environment facts. Not scratch state or session-local detail.
- **Search**: before answering questions about prior work, user preferences,
  or what another agent did. Lower `distance` = closer match; results > ~0.7
  are usually noise.

## Constraints

- The server rejects PII (emails, SSNs, JWTs) with HTTP 422 — expected, not an error to retry.
- Text is deduplicated per profile by content hash; re-storing identical text updates instead of duplicating.
- All agents share the `shared-agents` tenant; write `source`/`agent_id` honestly so provenance stays useful.

## Endpoints beyond the CLI

The full HTTP API (conversations, attachments, feedback, batch store) is on
`SAGE_BASE_URL` with `Authorization: Bearer $SAGE_API_KEY` — see
the repo README. Remote agents connect to `https://<sage-host>:8743`
(nginx TLS); with a self-signed cert, connect by a hostname listed in the
cert's SAN and set `SAGE_CA_CERT` — see `client/hermes/README.md`.
