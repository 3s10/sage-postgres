# Hermes Client — SAGE Memory Connector

**Install / update:** see **[INSTALL.md](INSTALL.md)** for step-by-step Linux, Windows, and update flows.

Connects a Hermes agent to a running SAGE server. The connector is a small CLI
(`sage-memory`) plus a Hermes plugin manifest and an agent-facing skill; the
agent calls the CLI through its terminal tool. Embeddings are computed
**client-side** (all-MiniLM-L6-v2, 384-dim), so the client machine needs the
model — the server never embeds.

| File | Installs to | Purpose |
|:---|:---|:---|
| `sage-memory` | `~/.hermes/bin/` | CLI: `health` / `store` / `search` |
| `plugin.yaml`, `sage_memory_skill.yaml` | `~/.hermes/plugins/sage-memory/` | Hermes plugin discovery |
| `SKILL.md` | `~/.hermes/skills/memory/sage-memory/` | Teaches the agent when/how to use it |
| `sage.env.example` | `~/.hermes/sage.env` (mode 600) | Endpoint + API key |
| `install_connector.sh` | — | One-shot installer (Linux/macOS) |

## Requirements

- Python 3.10+ with `requests` and `sentence-transformers`
  (`pip install requests sentence-transformers`; ~90 MB model download on first use,
  cached under `~/.cache/huggingface/`)
- Network reach to the SAGE endpoint (`:8743` TLS for remote agents;
  `:8744` loopback if the agent runs on the SAGE host itself)
- An API key — agents that should **share** memory use the **same** key/profile

## Linux / macOS install

```bash
git clone https://github.com/3s10/sage-postgres.git
bash sage-postgres/client/hermes/install_connector.sh
# then edit ~/.hermes/sage.env: SAGE_BASE_URL, SAGE_API_KEY, SAGE_AGENT_ID
~/.hermes/bin/sage-memory health     # → {"status":"healthy","version":"2.0.0"}
```

Set `PYTHON=/path/to/python` before the installer to pick a specific interpreter;
it defaults to the repo `.venv` if present.

Optional keepalive: if the agent runs on the SAGE host and you use a
session-start hook script (e.g. `check_mcp_servers.sh`), add `sage-mcp.service`
to its service list so Hermes revives the server on session start.

## Windows install

1. **Name resolution + TLS**: with a self-signed cert, connect by a hostname in
   the cert's SAN. If the SAGE host isn't in DNS, add a hosts entry
   (admin PowerShell):
   ```powershell
   Add-Content C:\Windows\System32\drivers\etc\hosts "<sage-ip> <sage-hostname>"
   ```
2. **Pin the cert**: copy it from the server:
   ```powershell
   scp user@<sage-ip>:.hermes/certs/sage-mcp.crt $env:USERPROFILE\.hermes\certs\
   ```
3. **Credentials**: create `%USERPROFILE%\.hermes\sage.env` from
   `sage.env.example` with:
   ```
   SAGE_BASE_URL=https://<sage-hostname>:8743
   SAGE_API_KEY=<key — transfer over a secure channel, never a repo>
   SAGE_AGENT_ID=hermes-windows
   SAGE_CA_CERT=C:\Users\<you>\.hermes\certs\sage-mcp.crt
   ```
4. **CLI**: copy `sage-memory` to `%USERPROFILE%\.hermes\bin\` and run it with a
   Python that has the requirements: `python %USERPROFILE%\.hermes\bin\sage-memory health`
5. **Plugin/skill**: copy `plugin.yaml` + `sage_memory_skill.yaml` to
   `%USERPROFILE%\.hermes\plugins\sage-memory\` and `SKILL.md` to
   `%USERPROFILE%\.hermes\skills\memory\sage-memory\`.

## Usage

```bash
sage-memory health
sage-memory store "Decision: gateway retries capped at 3" --type agent_memory
sage-memory store "User prefers compact JSON output" --type user_profile --confidence 0.9
sage-memory search "retry policy" --top-k 5
sage-memory search "user preferences" --type user_profile
```

Output is compact JSON. Fact types: `agent_memory` (default), `user_profile`,
`evidence`, `concept`, `document`. `--metadata '{"k":"v"}'` attaches JSON;
`agent_id` is stamped automatically from `SAGE_AGENT_ID`.

## Behavior notes

- The server **rejects PII** (emails, SSNs, JWTs) with HTTP 422 by policy — not an
  error to retry.
- Facts deduplicate per profile by content hash; re-storing identical text updates
  rather than duplicates.
- Lower `distance` = closer match; above ~0.7 is usually noise.
- The full HTTP API (conversations, attachments, feedback, batch store) is
  available on `SAGE_BASE_URL` with `Authorization: Bearer ***` —
  see the repo README and `docs/`.

## MemoryProvider (automatic ingestion)

The `sage-memory` CLI is for manual store/search. For **automatic**
turn-by-turn memory ingestion by Hermes, use the MemoryProvider plugin:

```bash
# Linux/macOS: copy plugin to Hermes plugins dir, or use install script in memory_provider/
# Windows:
powershell -File client/hermes/memory_provider/install_memory_provider.ps1
hermes config set memory.provider sage-postgres
```

**Credentials:** `~/.hermes/sage.env` (Unix mode **600**; on Windows restrict with `icacls`).
Required keys: `SAGE_BASE_URL`, `SAGE_API_KEY`, `SAGE_AGENT_ID`. Optional:
`SAGE_CA_CERT` (self-signed TLS), `SAGE_TOOL_TIER=full` (memory tools).

**What it does:**
- `prefetch()` — searches SAGE for relevant context before each turn
- `sync_turn()` — auto-ingests every user/assistant pair into SAGE
- `on_memory_write()` — mirrors built-in memory writes into the shared backend

Both the CLI and MemoryProvider can coexist. The MemoryProvider requires
`sentence-transformers` (same as the CLI).

## Moving to a new server

Only `SAGE_BASE_URL` (and the pinned cert, for self-signed TLS) change on
clients. Keys live in the database, so restoring a `pg_dump` on the new server
preserves them.
