"""Reputation scoring for MCP servers.

Pure functions over metadata the crawler collects, so scores are reproducible and testable.
Each signal contributes points; the total maps to a risk level shown as a colored badge.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

OSI_LICENSES = {
    "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0",
    "GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "AGPL-3.0", "Unlicense",
}

# Points per signal. Total is 100.
WEIGHTS = {"https": 20, "license": 20, "release": 25, "health": 35}


@dataclass
class ServerMeta:
    name: str
    endpoint: str | None = None          # remote URL, if the server is hosted
    repo_url: str | None = None
    license: str | None = None           # SPDX id
    last_release: datetime | None = None
    last_commit: datetime | None = None
    stars: int = 0
    open_issues: int = 0
    archived: bool = False
    has_readme: bool = True
    has_security_policy: bool = False
    contributors: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Score:
    total: int
    level: str                           # "low" | "medium" | "high" risk
    breakdown: dict[str, int]
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"total": self.total, "level": self.level, "breakdown": self.breakdown, "reasons": self.reasons}


def _days_since(dt: datetime | None, now: datetime) -> float | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds() / 86400


def score_https(meta: ServerMeta) -> tuple[int, list[str]]:
    if meta.endpoint is None:
        return WEIGHTS["https"], []  # local stdio server: no transport to secure
    if meta.endpoint.startswith("https://"):
        return WEIGHTS["https"], []
    return 0, [f"Remote endpoint is not HTTPS: {meta.endpoint}"]


def score_license(meta: ServerMeta) -> tuple[int, list[str]]:
    if not meta.license or meta.license.upper() in {"NOASSERTION", "NONE"}:
        return 0, ["No license detected"]
    if meta.license in OSI_LICENSES:
        return WEIGHTS["license"], []
    return WEIGHTS["license"] // 2, [f"Non-standard license: {meta.license}"]


def score_release(meta: ServerMeta, now: datetime) -> tuple[int, list[str]]:
    days = _days_since(meta.last_release or meta.last_commit, now)
    w = WEIGHTS["release"]
    if days is None:
        return 0, ["No releases or commits found"]
    if days <= 90:
        return w, []
    if days <= 180:
        return int(w * 0.7), [f"Last activity {int(days)} days ago"]
    if days <= 365:
        return int(w * 0.4), [f"Last activity {int(days)} days ago"]
    return 0, [f"Stale: last activity {int(days)} days ago"]


def score_health(meta: ServerMeta) -> tuple[int, list[str]]:
    if meta.archived:
        return 0, ["Repository is archived"]
    pts, reasons = 0, []
    if meta.repo_url:
        pts += 5
    else:
        reasons.append("No public source repository")
    pts += 5 if meta.has_readme else 0
    if meta.has_security_policy:
        pts += 5
    else:
        reasons.append("No SECURITY.md")
    pts += 10 if meta.stars >= 100 else 6 if meta.stars >= 20 else 3 if meta.stars >= 5 else 0
    pts += 5 if meta.contributors >= 3 else 2 if meta.contributors >= 1 else 0
    # Issue load relative to popularity: many open issues on a tiny project is a warning sign.
    ratio = meta.open_issues / max(meta.stars, 1)
    if ratio <= 0.2:
        pts += 5
    else:
        reasons.append(f"High open-issue ratio ({meta.open_issues} open / {meta.stars} stars)")
    return min(pts, WEIGHTS["health"]), reasons


def score_server(meta: ServerMeta, now: datetime | None = None) -> Score:
    now = now or datetime.now(timezone.utc)
    parts = {
        "https": score_https(meta),
        "license": score_license(meta),
        "release": score_release(meta, now),
        "health": score_health(meta),
    }
    breakdown = {k: v[0] for k, v in parts.items()}
    reasons = [r for _, rs in parts.values() for r in rs]
    total = sum(breakdown.values())
    # A plain-HTTP remote endpoint is high risk regardless of everything else.
    if breakdown["https"] == 0 and meta.endpoint is not None:
        level = "high"
    else:
        level = "low" if total >= 75 else "medium" if total >= 50 else "high"
    return Score(total, level, breakdown, reasons)
