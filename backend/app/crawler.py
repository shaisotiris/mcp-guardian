"""Crawls MCP registries and enriches each server with GitHub repository metadata."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from .scoring import ServerMeta, score_server
from .store import Store

REGISTRY_URL = os.getenv("MCP_REGISTRY_URL", "https://registry.modelcontextprotocol.io/v0/servers")
GITHUB_API = "https://api.github.com"
_GH_REPO = re.compile(r"github\.com/([^/]+)/([^/#?]+)")


@dataclass
class CrawlProgress:
    running: bool = False
    total: int = 0
    done: int = 0
    failed: int = 0
    current: str = ""
    started_at: str | None = None
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_registry_entry(entry: dict[str, Any]) -> ServerMeta:
    """Maps one registry record to ServerMeta. Handles the official registry's nested `server` shape."""
    s = entry.get("server", entry)
    repo = s.get("repository") or {}
    remotes = s.get("remotes") or []
    endpoint = remotes[0].get("url") if remotes else None
    return ServerMeta(
        name=s.get("name", "unknown"),
        endpoint=endpoint,
        repo_url=repo.get("url") if isinstance(repo, dict) else repo,
        extra={"description": s.get("description", ""), "version": s.get("version")},
    )


async def fetch_registry(client: httpx.AsyncClient, limit: int = 200) -> list[dict[str, Any]]:
    """Pages through the registry using its cursor until `limit` servers are collected."""
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while len(out) < limit:
        params = {"limit": min(100, limit - len(out))}
        if cursor:
            params["cursor"] = cursor
        r = await client.get(REGISTRY_URL, params=params)
        r.raise_for_status()
        data = r.json()
        out.extend(data.get("servers", []))
        cursor = (data.get("metadata") or {}).get("nextCursor") or (data.get("metadata") or {}).get("next_cursor")
        if not cursor:
            break
    return out


async def enrich_from_github(client: httpx.AsyncClient, meta: ServerMeta) -> ServerMeta:
    m = _GH_REPO.search(meta.repo_url or "")
    if not m:
        return meta
    owner, repo = m.group(1), m.group(2).removesuffix(".git")
    base = f"{GITHUB_API}/repos/{owner}/{repo}"
    r = await client.get(base)
    if r.status_code != 200:
        return meta
    info = r.json()
    meta.stars = info.get("stargazers_count", 0)
    meta.open_issues = info.get("open_issues_count", 0)
    meta.archived = info.get("archived", False)
    meta.last_commit = _dt(info.get("pushed_at"))
    meta.license = (info.get("license") or {}).get("spdx_id")

    rel, sec, contrib = await asyncio.gather(
        client.get(f"{base}/releases/latest"),
        client.get(f"{base}/contents/SECURITY.md"),
        client.get(f"{base}/contributors", params={"per_page": 5}),
    )
    if rel.status_code == 200:
        meta.last_release = _dt(rel.json().get("published_at"))
    meta.has_security_policy = sec.status_code == 200
    if contrib.status_code == 200:
        meta.contributors = len(contrib.json())
    return meta


async def crawl(store: Store, progress: CrawlProgress, limit: int = 200, concurrency: int = 8,
                client: httpx.AsyncClient | None = None,
                on_update: Callable[[CrawlProgress], Awaitable[None]] | None = None) -> None:
    headers = {"Accept": "application/vnd.github+json"}
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=20, headers=headers, follow_redirects=True)
    progress.running, progress.done, progress.failed = True, 0, 0
    progress.started_at, progress.finished_at = datetime.now(timezone.utc).isoformat(), None
    try:
        entries = await fetch_registry(client, limit)
        progress.total = len(entries)
        sem = asyncio.Semaphore(concurrency)

        async def one(entry: dict[str, Any]) -> None:
            async with sem:
                meta = parse_registry_entry(entry)
                progress.current = meta.name
                try:
                    meta = await enrich_from_github(client, meta)
                    store.upsert(meta, score_server(meta))
                except Exception:  # one bad repo should not stop the crawl
                    progress.failed += 1
                progress.done += 1
                if on_update:
                    await on_update(progress)

        await asyncio.gather(*(one(e) for e in entries))
    finally:
        progress.running, progress.current = False, ""
        progress.finished_at = datetime.now(timezone.utc).isoformat()
        if own_client:
            await client.aclose()
