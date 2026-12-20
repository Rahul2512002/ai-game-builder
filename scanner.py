import asyncio
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

DATA_URL = (
    "https://raw.githubusercontent.com/sherlock-project/sherlock/master/"
    "sherlock_project/resources/data.json"
)


@dataclass
class CandidateHit:
    site: str
    url: str
    status: int
    confidence: float
    signals: list[str]
    body_sha256: str


def init_db(path: str = "identity_graph.db") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_id TEXT NOT NULL DEFAULT '',
            username TEXT NOT NULL,
            site TEXT NOT NULL,
            url TEXT NOT NULL,
            confidence REAL NOT NULL,
            signals TEXT NOT NULL,
            body_sha256 TEXT NOT NULL,
            seen_at TEXT NOT NULL
        )
        """
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(observations)").fetchall()}
    if "scan_id" not in cols:
        conn.execute("ALTER TABLE observations ADD COLUMN scan_id TEXT NOT NULL DEFAULT ''")
    conn.commit()
    return conn


def extract_signals(html: str, username: str) -> tuple[float, list[str]]:
    score = 0.35
    signals = ["reachable_200"]
    lower = html.lower()

    soft_404_markers = [
        "page not found",
        "user does not exist",
        "account suspended",
        "profile isn't available",
        "this account doesn't exist",
    ]
    if any(m in lower for m in soft_404_markers) and len(html) < 25000:
        return 0.05, ["soft_404_suspected"]

    if re.search(rf"@?{re.escape(username.lower())}", lower):
        score += 0.25
        signals.append("handle_in_body")

    rel_me = re.findall(
        r'href=["\'](https?://[^"\']+)["\'][^>]*rel=["\'][^"\']*me',
        html,
        re.I,
    )
    if rel_me:
        score += 0.25
        signals.append(f"rel_me:{len(rel_me)}")

    if 'property="og:type"' in lower and "profile" in lower:
        score += 0.15
        signals.append("og_profile")

    return min(score, 1.0), signals


def format_profile_url(tmpl: str, username: str) -> str | None:
    if not isinstance(tmpl, str) or not tmpl:
        return None
    if "{}" in tmpl:
        return tmpl.replace("{}", username, 1)
    if "{username}" in tmpl:
        return tmpl.replace("{username}", username)
    return None


class DomainLimiter:
    def __init__(self, per_domain_delay: float = 0.6):
        self.delay = per_domain_delay
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}

    async def wait(self, url: str):
        host = urlparse(url).netloc
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            prev = self._last.get(host, 0.0)
            if now - prev < self.delay:
                await asyncio.sleep(self.delay - (now - prev))
            self._last[host] = loop.time()


async def probe_site(
    client: httpx.AsyncClient,
    limiter: DomainLimiter,
    site: str,
    cfg: dict,
    username: str,
) -> CandidateHit | None:
    if not isinstance(cfg, dict):
        return None
    url = format_profile_url(cfg.get("url", ""), username)
    if not url:
        return None

    await limiter.wait(url)

    try:
        resp = await client.get(url, follow_redirects=True)
    except httpx.HTTPError:
        return None

    if resp.status_code in (404, 410):
        return None
    if resp.status_code in (403, 429, 503):
        return CandidateHit(site, url, resp.status_code, 0.1, ["waf_or_ratelimit"], "")

    body = resp.text[:200_000]
    digest = hashlib.sha256(body.encode("utf-8", errors="ignore")).hexdigest()[:16]
    score, signals = extract_signals(body, username)

    if resp.status_code != 200:
        score *= 0.5
        signals.append(f"status_{resp.status_code}")

    return CandidateHit(site, url, resp.status_code, round(score, 2), signals, digest)


def diff_against_previous_scan(
    conn: sqlite3.Connection,
    username: str,
    hits: list[CandidateHit],
):
    prev_scan = conn.execute(
        "SELECT scan_id FROM observations WHERE username = ? ORDER BY id DESC LIMIT 1",
        (username,),
    ).fetchone()

    prev_map: dict[str, tuple[float, str]] = {}
    if prev_scan:
        rows = conn.execute(
            """
            SELECT site, confidence, body_sha256
            FROM observations
            WHERE username = ? AND scan_id = ?
            """,
            (username, prev_scan[0]),
        ).fetchall()
        prev_map = {site: (conf, digest) for site, conf, digest in rows}

    current_map = {h.site: h for h in hits if h.confidence >= 0.4}
    prev_sites = {s for s, (conf, _) in prev_map.items() if conf >= 0.4}
    curr_sites = set(current_map.keys())

    appeared = sorted(curr_sites - prev_sites)
    disappeared = sorted(prev_sites - curr_sites)
    mutated = sorted(
        site
        for site in (curr_sites & prev_sites)
        if prev_map[site][1]
        and current_map[site].body_sha256
        and prev_map[site][1] != current_map[site].body_sha256
    )
    return appeared, disappeared, mutated


async def run_scan(username: str, concurrency: int = 35):
    conn = init_db()
    limiter = DomainLimiter(per_domain_delay=0.5)
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; IdentityGraphScanner/0.1)",
        "Accept-Language": "en-US,en;q=0.9",
    }

    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        manifest_resp = await client.get(DATA_URL)
        manifest_resp.raise_for_status()
        manifest = manifest_resp.json()

        site_items = [
            (site, cfg)
            for site, cfg in manifest.items()
            if isinstance(cfg, dict) and not site.startswith("$") and "url" in cfg
        ]
        sem = asyncio.Semaphore(concurrency)

        async def task(item):
            site, cfg = item
            async with sem:
                return await probe_site(client, limiter, site, cfg, username)

        raw = await asyncio.gather(*(task(i) for i in site_items))

    hits = [h for h in raw if h is not None]
    hits.sort(key=lambda h: h.confidence, reverse=True)

    appeared, disappeared, mutated = diff_against_previous_scan(conn, username, hits)

    now = datetime.now(timezone.utc).isoformat()
    scan_id = f"{username}:{now}"
    for h in hits:
        conn.execute(
            """
            INSERT INTO observations (scan_id, username, site, url, confidence, signals, body_sha256, seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (scan_id, username, h.site, h.url, h.confidence, ",".join(h.signals), h.body_sha256, now),
        )
    conn.commit()

    print(f"High-confidence hits (>= 0.60): {sum(1 for h in hits if h.confidence >= 0.6)}")
    for h in hits[:25]:
        print(f"[{h.confidence:.2f}] {h.site}: {h.url} ({', '.join(h.signals)})")

    print(f"\nDiff vs previous scan -> New: {appeared} | Missing: {disappeared} | Changed: {mutated}")


if __name__ == "__main__":
    target = input("Enter username: ").strip()
    if not target:
        raise SystemExit("Username cannot be empty.")
    try:
        asyncio.run(run_scan(target))
    except RuntimeError as exc:
        if "running event loop" not in str(exc):
            raise
        try:
            import nest_asyncio

            nest_asyncio.apply()
            asyncio.run(run_scan(target))
        except Exception:
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(asyncio.run, run_scan(target)).result()