# Hermes — install and update SAGE memory plugin

Two pieces ship together:

| Piece | Installs to | Purpose |
|:---|:---|:---|
| **CLI** (`sage-memory`) | `~/.hermes/bin/` | Manual store/search via agent terminal tool |
| **MemoryProvider** (`sage-postgres`) | `~/.hermes/plugins/sage-postgres/` | Automatic prefetch + turn sync each session |

Credentials live in **`~/.hermes/sage.env`** (mode **600**). Never commit API keys.

---

## Requirements

- Python 3.10+ with `requests` and `sentence-transformers`
  ```bash
  pip install requests sentence-transformers
  ```
  First embed call downloads ~90 MB model to `~/.cache/huggingface/`.
- Network to SAGE: `https://<host>:8743` (remote) or `http://127.0.0.1:8744` (agent on SAGE host)
- API key for a profile (agents that **share** memory use the **same** key)

---

## Fresh install — Linux / macOS

Run as the user that runs Hermes (no sudo):

```bash
git clone https://github.com/3s10/sage-postgres.git
cd sage-postgres
bash client/hermes/install_connector.sh
```

Optional: point at a specific Python (must have deps):

```bash
PYTHON=/path/to/python3.11 bash client/hermes/install_connector.sh
```

**Configure credentials** — edit `~/.hermes/sage.env` (created from template if missing):

```bash
chmod 600 ~/.hermes/sage.env
$EDITOR ~/.hermes/sage.env
```

Minimum keys:

```ini
SAGE_BASE_URL=http://127.0.0.1:8744          # or https://sage-host:8743
SAGE_API_KEY=<your-key>
SAGE_AGENT_ID=hermes-main                     # provenance tag on writes
# SAGE_CA_CERT=~/.hermes/certs/sage-mcp.crt   # self-signed TLS only
```

**Enable automatic memory** in Hermes:

```bash
hermes config set memory.provider sage-postgres
```

If your setup uses per-profile config, also add `sage-postgres` under `plugins.memory` in
`~/.hermes/config.yaml` (some installs require both).

**Restart Hermes** so it loads the plugin (service name varies):

```bash
systemctl --user restart hermes-gateway.service   # common on Linux
# or restart however you normally restart the Hermes agent process
```

**Verify:**

```bash
~/.hermes/bin/sage-memory health
hermes memory status    # expect sage-postgres active / available
```

---

## Fresh install — Windows

From PowerShell, in a clone of this repo:

```powershell
# 1. MemoryProvider (automatic turn sync)
powershell -ExecutionPolicy Bypass -File client\hermes\memory_provider\install_memory_provider.ps1

# 2. CLI + skill (manual store/search) — copy from repo
$H = "$env:USERPROFILE\.hermes"
New-Item -ItemType Directory -Force -Path "$H\bin","$H\plugins\sage-memory","$H\skills\memory\sage-memory" | Out-Null
Copy-Item client\hermes\sage-memory "$H\bin\" -Force
Copy-Item client\hermes\plugin.yaml, client\hermes\sage_memory_skill.yaml "$H\plugins\sage-memory\" -Force
Copy-Item client\hermes\SKILL.md "$H\skills\memory\sage-memory\" -Force
if (-not (Test-Path "$H\sage.env")) { Copy-Item client\hermes\sage.env.example "$H\sage.env" }

# 3. Credentials — edit %USERPROFILE%\.hermes\sage.env (see sage.env.example)
icacls "$env:USERPROFILE\.hermes\sage.env" /inheritance:r /grant:r "${env:USERNAME}:(R,W)"

# 4. Hermes config
hermes config set memory.provider sage-postgres
```

TLS with a self-signed cert: copy the server cert to `%USERPROFILE%\.hermes\certs\` and set
`SAGE_CA_CERT` in `sage.env`. Use a hostname from the cert SAN in `SAGE_BASE_URL`, not a bare IP.

Verify:

```powershell
python $env:USERPROFILE\.hermes\bin\sage-memory health
hermes memory status
```

---

## Update — Linux / macOS

After pulling new server **or** client code from git, re-run the installer. It overwrites
plugin files in `~/.hermes/` and **does not** touch an existing `sage.env`.

```bash
cd ~/sage-postgres          # your clone path
bash client/hermes/update_connector.sh
```

Or manually:

```bash
cd ~/sage-postgres
git pull origin main
bash client/hermes/install_connector.sh
systemctl --user restart hermes-gateway.service   # reload MemoryProvider code
```

**When to update**

| Changed | Action |
|:---|:---|
| `client/hermes/memory_provider/__init__.py` | Re-run installer + restart Hermes |
| `client/hermes/sage-memory`, skill, plugin yaml | Re-run installer (CLI/skill only; Hermes restart optional) |
| SAGE server `src/` only | Restart `sage-mcp` on server — **no** client update needed |
| API key / URL | Edit `~/.hermes/sage.env` only |

---

## Update — Windows

```powershell
cd C:\path\to\sage-postgres
git pull origin main
powershell -ExecutionPolicy Bypass -File client\hermes\memory_provider\install_memory_provider.ps1
# Re-copy CLI/skill files if you use sage-memory CLI (same Copy-Item block as fresh install)
```

Restart the Hermes agent process after updating the MemoryProvider.

---

## What gets installed

`install_connector.sh` writes:

```
~/.hermes/
├── bin/sage-memory                          # CLI (shebang → chosen Python)
├── plugins/sage-memory/                     # CLI plugin manifest + skill yaml
├── plugins/sage-postgres/                   # MemoryProvider
│   ├── __init__.py
│   └── plugin.yaml
├── skills/memory/sage-memory/SKILL.md       # Agent instructions for CLI
├── sage.env                                 # Created once from template; never overwritten
└── certs/                                   # Directory created; you add sage-mcp.crt if needed
```

---

## Troubleshooting

| Symptom | Fix |
|:---|:---|
| `hermes memory status` shows plugin missing | Re-run installer; check `~/.hermes/plugins/sage-postgres/__init__.py` exists |
| Provider installed but not active | `hermes config set memory.provider sage-postgres`; restart Hermes |
| `sage-memory health` connection error | Check `SAGE_BASE_URL`, firewall, nginx TLS; try curl to `/health` |
| TLS verify failed | Set `SAGE_CA_CERT` to pinned cert; use cert hostname in URL |
| Store/search 401 | Wrong `SAGE_API_KEY` for profile |
| Store 422 PII | Expected — rephrase without emails/SSN/JWT patterns |
| Memory empty after turns | New Hermes **session** required after first enable; confirm provider active |
| Stale behavior after server deploy | Restart `sage-mcp` on server (`systemctl --user restart sage-mcp.service`) |

---

## Optional: CLI-only (no automatic sync)

Skip `memory.provider` and use only the skill + `sage-memory` CLI. The agent stores/searches
manually when the skill triggers. Lower automation, same shared backend.

---

## See also

- `client/hermes/README.md` — usage examples and behavior notes
- `docs/DEPLOYMENT.md` §8 — server-side Hermes setup
- `docs/HOST_VERIFICATION.md` Tier 4 — end-to-end recall test
