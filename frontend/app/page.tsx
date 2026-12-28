"use client";

import { Fragment, useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type Level = "low" | "medium" | "high";

type Server = {
  name: string;
  description: string;
  endpoint: string | null;
  repo_url: string | null;
  license: string | null;
  stars: number;
  score: number;
  level: Level;
  breakdown: Record<string, number>;
  reasons: string[];
};

type Progress = {
  running: boolean;
  total: number;
  done: number;
  failed: number;
  current: string;
};

const BADGE: Record<Level, string> = {
  low: "badge low",
  medium: "badge medium",
  high: "badge high",
};

const LABEL: Record<Level, string> = { low: "Low risk", medium: "Medium risk", high: "High risk" };

export default function Home() {
  const [servers, setServers] = useState<Server[]>([]);
  const [level, setLevel] = useState<Level | "">("");
  const [query, setQuery] = useState("");
  const [progress, setProgress] = useState<Progress | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const params = new URLSearchParams();
    if (level) params.set("level", level);
    if (query) params.set("q", query);
    try {
      const res = await fetch(`${API}/servers?${params}`);
      setServers(await res.json());
      setError(null);
    } catch {
      setError(`Can't reach the API at ${API}`);
    }
  }, [level, query]);

  useEffect(() => {
    load();
  }, [load]);

  const startCrawl = async () => {
    const res = await fetch(`${API}/crawl?limit=200`, { method: "POST" });
    if (!res.ok && res.status !== 409) return;
    const stream = new EventSource(`${API}/crawl/stream`);
    stream.onmessage = (e) => {
      const p: Progress = JSON.parse(e.data);
      setProgress(p);
      if (p.done % 10 === 0) load();
      if (!p.running) {
        stream.close();
        load();
      }
    };
    stream.onerror = () => stream.close();
  };

  const pct = progress && progress.total ? Math.round((progress.done / progress.total) * 100) : 0;

  return (
    <main>
      <header>
        <h1>MCP Guardian</h1>
        <p>Reputation scores for MCP servers: HTTPS, license, release activity, and repository health.</p>
      </header>

      <section className="controls">
        <input placeholder="Search servers" value={query} onChange={(e) => setQuery(e.target.value)} />
        <select value={level} onChange={(e) => setLevel(e.target.value as Level | "")}>
          <option value="">All risk levels</option>
          <option value="low">Low risk</option>
          <option value="medium">Medium risk</option>
          <option value="high">High risk</option>
        </select>
        <button onClick={startCrawl} disabled={progress?.running}>
          {progress?.running ? "Crawling..." : "Crawl registry"}
        </button>
      </section>

      {progress && (progress.running || progress.total > 0) && (
        <section className="progress">
          <div className="bar">
            <div style={{ width: `${pct}%` }} />
          </div>
          <span>
            {progress.done} / {progress.total} scored
            {progress.failed ? `, ${progress.failed} failed` : ""}
            {progress.running && progress.current ? ` · ${progress.current}` : ""}
          </span>
        </section>
      )}

      {error && <p className="error">{error}</p>}

      <table>
        <thead>
          <tr>
            <th>Server</th>
            <th>Risk</th>
            <th>Score</th>
            <th>License</th>
            <th>Stars</th>
          </tr>
        </thead>
        <tbody>
          {servers.map((s) => (
            <Fragment key={s.name}>
              <tr onClick={() => setOpen(open === s.name ? null : s.name)} className="row">
                <td>
                  <strong>{s.name}</strong>
                  <div className="muted">{s.description}</div>
                </td>
                <td>
                  <span className={BADGE[s.level]}>{LABEL[s.level]}</span>
                </td>
                <td>{s.score}</td>
                <td>{s.license ?? "none"}</td>
                <td>{s.stars}</td>
              </tr>
              {open === s.name && (
                <tr className="detail">
                  <td colSpan={5}>
                    <div className="breakdown">
                      {Object.entries(s.breakdown).map(([k, v]) => (
                        <span key={k}>
                          {k}: <b>{v}</b>
                        </span>
                      ))}
                    </div>
                    {s.reasons.length > 0 && (
                      <ul>
                        {s.reasons.map((r) => (
                          <li key={r}>{r}</li>
                        ))}
                      </ul>
                    )}
                    {s.repo_url && (
                      <a href={s.repo_url} target="_blank" rel="noreferrer">
                        Repository
                      </a>
                    )}
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
          {servers.length === 0 && !error && (
            <tr>
              <td colSpan={5} className="muted">
                No servers yet. Run a crawl.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </main>
  );
}
