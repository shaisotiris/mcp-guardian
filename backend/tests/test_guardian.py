import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.crawler import CrawlProgress, crawl, parse_registry_entry
from app.scoring import ServerMeta, score_server
from app.store import SQLiteStore

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def healthy(**kw) -> ServerMeta:
    base = dict(name="good", endpoint="https://mcp.example.com", repo_url="https://github.com/a/b", license="MIT",
                last_release=NOW - timedelta(days=10), stars=500, open_issues=20, contributors=8,
                has_security_policy=True)
    base.update(kw)
    return ServerMeta(**base)


def test_healthy_server_is_low_risk():
    s = score_server(healthy(), NOW)
    assert s.total == 100 and s.level == "low" and s.reasons == []


def test_plain_http_endpoint_is_always_high_risk():
    s = score_server(healthy(endpoint="http://mcp.example.com"), NOW)
    assert s.level == "high"
    assert any("not HTTPS" in r for r in s.reasons)


def test_stale_unlicensed_archived_server_scores_low():
    s = score_server(healthy(license=None, archived=True, last_release=NOW - timedelta(days=500)), NOW)
    assert s.breakdown["license"] == 0 and s.breakdown["release"] == 0 and s.breakdown["health"] == 0
    assert s.level == "high"


def test_local_stdio_server_gets_transport_points():
    assert score_server(healthy(endpoint=None), NOW).breakdown["https"] == 20


def test_parse_official_registry_shape():
    meta = parse_registry_entry({"server": {"name": "io.github.a/b", "description": "d",
                                            "repository": {"url": "https://github.com/a/b"},
                                            "remotes": [{"type": "streamable-http", "url": "https://x.dev/mcp"}]}})
    assert meta.name == "io.github.a/b" and meta.endpoint == "https://x.dev/mcp"


def mock_transport() -> httpx.MockTransport:
    pushed = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "registry" in u:
            return httpx.Response(200, json={"servers": [
                {"server": {"name": "io.github.a/good", "repository": {"url": "https://github.com/a/good"}}},
                {"server": {"name": "io.github.b/risky", "repository": {"url": "https://github.com/b/risky"},
                            "remotes": [{"url": "http://insecure.example/mcp"}]}},
            ], "metadata": {}})
        if u.endswith("/repos/a/good"):
            return httpx.Response(200, json={"stargazers_count": 300, "open_issues_count": 4, "archived": False,
                                             "pushed_at": pushed, "license": {"spdx_id": "Apache-2.0"}})
        if u.endswith("/repos/b/risky"):
            return httpx.Response(200, json={"stargazers_count": 2, "open_issues_count": 9, "archived": False,
                                             "pushed_at": pushed, "license": None})
        if "contributors" in u:
            return httpx.Response(200, json=[{}, {}, {}])
        if "SECURITY.md" in u and "/a/good/" in u:
            return httpx.Response(200, json={})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_crawl_scores_and_stores_servers():
    store, prog = SQLiteStore(), CrawlProgress()
    async def run():
        async with httpx.AsyncClient(transport=mock_transport()) as client:
            await crawl(store, prog, client=client)
    asyncio.run(run())
    assert prog.total == 2 and prog.done == 2 and not prog.running
    good, risky = store.get("io.github.a/good"), store.get("io.github.b/risky")
    assert good["level"] == "low" and risky["level"] == "high"
    assert [r["name"] for r in store.list()][0] == "io.github.a/good"
    assert [r["name"] for r in store.list(level="high")] == ["io.github.b/risky"]


@pytest.fixture
def client():
    main.store = SQLiteStore()
    main.store.upsert(healthy(name="io.github.a/good"), score_server(healthy(), NOW))
    return TestClient(main.app)


def test_rest_api(client):
    assert client.get("/servers").json()[0]["name"] == "io.github.a/good"
    assert client.get("/servers/io.github.a/good").json()["level"] == "low"
    assert client.get("/servers/nope").status_code == 404


def test_mcp_endpoint(client):
    tools = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
    assert tools["result"]["tools"][0]["name"] == "check_server_reputation"
    call = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                     "params": {"name": "check_server_reputation",
                                                "arguments": {"endpoint": "http://shady.example"}}}).json()
    assert '"level": "high"' in call["result"]["content"][0]["text"]
