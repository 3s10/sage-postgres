# SAGE MCP Server
## SAGE v2.0 PostgreSQL + MCP HTTP Upgrade

FastAPI MCP-compatible HTTP server for SAGE memory access.

## Architecture

- Uvicorn runs plain HTTP on `localhost:8744`
- nginx terminates TLS on `0.0.0.0:8743` (handles cert hot-reload)
- PostgreSQL with pgvector + RLS on Dell R740

## Endpoints

| Method | Path | Description |
|:---|:---|:---|
| POST | `/api/v1/memory/search` | Vector + keyword hybrid search |
| POST | `/api/v1/memory/store` | Store fact/node/edge |
| POST | `/api/v1/memory/retrieve` | Retrieve by ID or vector |
| GET | `/api/v1/memory/context` | Get conversation context |
| POST | `/api/v1/memory/feedback` | Submit retrieval miss |
| GET | `/health` | Liveness probe (uncached) |

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env
# Edit .env with your PostgreSQL DSN and API key

# 3. Run
python -m uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744

# 4. Behind nginx (TLS termination)
# See nginx.conf example in docs/
```

## Environment Variables

| Variable | Default | Description |
|:---|:---|:---|
| `SAGE_DSN` | `postgresql://sage_app:***@localhost/sage_memory` | PostgreSQL connection string |
| `SAGE_API_KEY` | `change-me` | Bearer token for API access |
| `SAGE_RATE_LIMIT_RPM` | `100` | Requests per minute per profile |

## Schema

See `schema/` directory for PostgreSQL DDL.

## License

MIT
