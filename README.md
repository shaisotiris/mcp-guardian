# MCP Guardian

Reputation scores for [Model Context Protocol](https://modelcontextprotocol.io) servers. MCP Guardian crawls the MCP registry, pulls each server's GitHub metadata, and scores it on four signals, so people and AI agents can check a server before connecting to it.

| Signal | Points | What counts |
| --- | --- | --- |
| HTTPS | 20 | Remote endpoints must use HTTPS. Local stdio servers get full points. A plain-HTTP endpoint is always high risk. |
| License | 20 | OSI-approved license (MIT, Apache-2.0, ...) gets full points, unknown licenses half, none zero. |
| Release activity | 25 | Last release or commit within 90 days gets full points, decaying to zero after a year. |
| Repo health | 35 | Public repo, README, SECURITY.md, stars, contributors, open-issue ratio. Archived repos get zero. |

Total of 75 or more is **low risk**, 50 to 74 **medium**, under 50 **high**. Every score comes with the reasons that cost points.

## Architecture

```
Next.js dashboard ──REST + SSE──▶ FastAPI backend ──▶ Supabase (Postgres)
                                     │      ▲              or SQLite locally
AI agents ────────MCP (JSON-RPC)─────┘      │
                                   crawler: MCP registry + GitHub API
```

- **backend/** FastAPI app. `app/scoring.py` holds the scoring rules as pure functions, `app/crawler.py` pages through the registry and enriches servers from GitHub with bounded concurrency, `app/store.py` writes to Supabase through its REST API (or SQLite when no Supabase credentials are set).
- **frontend/** Next.js dashboard with search, risk filters, color-coded badges, a per-server score breakdown, and a live progress bar while a crawl runs (server-sent events from `/crawl/stream`).
- **supabase/schema.sql** table, indexes, and a read-only row-level-security policy.
- Containerized with Docker. `render.yaml` deploys the API to Render.

## Run it locally

```bash
docker compose up --build
# dashboard: http://localhost:3000   API: http://localhost:8000/docs
```

Or without Docker:

```bash
cd backend && pip install -r requirements.txt && uvicorn app.main:app --reload
cd frontend && npm install && npm run dev
```

Click **Crawl registry** in the dashboard, or `curl -X POST localhost:8000/crawl`. Set `GITHUB_TOKEN` to avoid GitHub's unauthenticated rate limit (60 requests an hour).

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/servers?level=high&q=github` | List scored servers, best first |
| GET | `/servers/{name}` | One server with breakdown and reasons |
| POST | `/crawl?limit=200` | Start a background crawl |
| GET | `/crawl/status` | Current crawl progress |
| GET | `/crawl/stream` | Progress as server-sent events |
| POST | `/mcp` | MCP endpoint for agents (JSON-RPC 2.0) |

## For agents: the MCP endpoint

`POST /mcp` speaks MCP's JSON-RPC methods `initialize`, `tools/list`, and `tools/call`, and exposes one tool, `check_server_reputation`:

```bash
curl -s localhost:8000/mcp -H 'content-type: application/json' -d '{
  "jsonrpc": "2.0", "id": 1, "method": "tools/call",
  "params": {"name": "check_server_reputation", "arguments": {"name": "io.github.owner/server"}}
}'
```

An agent can call it before adding a new server and refuse anything rated high risk. Servers not in the registry can be checked by `endpoint`, scored on transport alone.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | unset | Use Supabase. Without them, SQLite at `SQLITE_PATH`. |
| `SQLITE_PATH` | `mcp_guardian.db` | Local database file |
| `GITHUB_TOKEN` | unset | GitHub API token for higher rate limits |
| `MCP_REGISTRY_URL` | official registry | Registry to crawl |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated dashboard origins |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | API URL the dashboard calls |

## Tests

```bash
cd backend && pip install -r requirements.txt -r requirements-dev.txt && pytest
```

Tests cover the scoring rules, the registry parser, a full crawl against a mocked registry and GitHub API, the REST endpoints, and the MCP endpoint.

## License

MIT
