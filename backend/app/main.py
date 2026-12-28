"""FastAPI app: REST API for the dashboard, a live crawl-progress stream, and an MCP endpoint for agents."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .crawler import CrawlProgress, crawl
from .scoring import ServerMeta, score_server
from .store import Store, make_store

app = FastAPI(title="MCP Guardian", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

store: Store = make_store()
progress = CrawlProgress()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/servers")
def list_servers(level: str | None = Query(None, pattern="^(low|medium|high)$"),
                 q: str | None = None, limit: int = Query(100, le=500)) -> list[dict[str, Any]]:
    return store.list(level=level, q=q, limit=limit)


@app.get("/servers/{name:path}")
def get_server(name: str) -> dict[str, Any]:
    row = store.get(name)
    if not row:
        raise HTTPException(404, f"No server named {name}")
    return row


@app.post("/crawl", status_code=202)
def start_crawl(background: BackgroundTasks, limit: int = Query(200, le=2000)) -> dict[str, Any]:
    if progress.running:
        raise HTTPException(409, "A crawl is already running")
    background.add_task(crawl, store, progress, limit)
    return {"started": True, "limit": limit}


@app.get("/crawl/status")
def crawl_status() -> dict[str, Any]:
    return progress.to_dict()


@app.get("/crawl/stream")
async def crawl_stream(request: Request) -> StreamingResponse:
    """Server-sent events with crawl progress, about twice a second until the crawl ends."""

    async def events():
        last = None
        while not await request.is_disconnected():
            snap = progress.to_dict()
            if snap != last:
                yield f"data: {json.dumps(snap)}\n\n"
                last = snap
            if not snap["running"] and snap["finished_at"]:
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(events(), media_type="text/event-stream")


# ------------------------------------------------------------------ MCP endpoint
# A minimal MCP server over HTTP (JSON-RPC 2.0) so an agent can check a server's reputation
# before connecting to it.

MCP_TOOLS = [
    {
        "name": "check_server_reputation",
        "description": "Look up an MCP server's reputation score, risk level, and the reasons behind it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Registry name, e.g. io.github.owner/server"},
                "endpoint": {"type": "string", "description": "Remote URL, if the server is not in the registry"},
            },
        },
    }
]


def _check(args: dict[str, Any]) -> dict[str, Any]:
    if args.get("name") and (row := store.get(args["name"])):
        return {"name": row["name"], "score": row["score"], "level": row["level"], "reasons": row["reasons"]}
    if args.get("endpoint"):  # unknown server: score what we can see
        s = score_server(ServerMeta(name=args["endpoint"], endpoint=args["endpoint"]))
        return {"name": args["endpoint"], "score": s.total, "level": s.level,
                "reasons": s.reasons + ["Not in the registry; scored on transport only"]}
    return {"error": "Server not found. Pass a registry name or an endpoint URL."}


@app.post("/mcp")
async def mcp(request: Request) -> dict[str, Any]:
    msg = await request.json()
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        result: Any = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mcp-guardian", "version": app.version},
        }
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call" and params.get("name") == "check_server_reputation":
        data = _check(params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": json.dumps(data)}], "isError": "error" in data}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}
