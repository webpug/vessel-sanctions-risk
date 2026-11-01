"""Download cache: every raw fetch lands in data/raw/<source>/<download_date>/ and is never re-fetched
unless force=True. Requests are rate-limited per host and respect robots.txt."""

from __future__ import annotations

import json
import threading
import time
import urllib.robotparser
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import requests

from vrisk.config import RAW, USER_AGENT

RETRY_STATUS = {429, 500, 502, 503, 504}
_last_request: dict[str, float] = {}
_throttle_lock = threading.Lock()
_robots: dict[str, urllib.robotparser.RobotFileParser] = {}

# URL prefixes whose publisher documents scripted bulk download even though robots.txt disallows crawling.
# Each entry needs a citation; see LICENSES.md and STATUS.md.
ROBOTS_EXEMPT = {
    # https://www.opensanctions.org/docs/bulk/updates/ documents data.opensanctions.org/datasets/<ver>/<ds>/<fmt>
    # for scheduled fetching ("re-fetch at most every 6 hours"); robots.txt there is `Disallow: /` for crawlers.
    "https://data.opensanctions.org/datasets/",
}


def latest_dir(source: str, root: Path = RAW) -> Path | None:
    """Most recent download_date directory for a source, or None."""
    src = root / source
    if not src.exists():
        return None
    dirs = sorted(d for d in src.iterdir() if d.is_dir())
    return dirs[-1] if dirs else None


def find_cached(source: str, filename: str, root: Path = RAW) -> Path | None:
    """Latest cached copy of filename under any download_date for source."""
    src = root / source
    if not src.exists():
        return None
    hits = sorted(src.glob(f"*/{filename}"))
    return hits[-1] if hits else None


def allowed_by_robots(url: str) -> bool:
    if any(url.startswith(prefix) for prefix in ROBOTS_EXEMPT):
        return True
    parts = urlparse(url)
    base = f"{parts.scheme}://{parts.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            resp = requests.get(f"{base}/robots.txt", headers={"User-Agent": USER_AGENT}, timeout=30)
            rp.parse(resp.text.splitlines() if resp.status_code == 200 else [])
        except requests.RequestException:
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(USER_AGENT, url)


def throttle(host: str, min_interval: float) -> None:
    """Thread-safe: reserve the next slot for host, then sleep until it."""
    with _throttle_lock:
        now = time.monotonic()
        slot = max(now, _last_request.get(host, 0.0) + min_interval)
        _last_request[host] = slot
    if slot > now:
        time.sleep(slot - now)


def fetch(
    url: str,
    source: str,
    filename: str,
    *,
    force: bool = False,
    min_interval: float = 1.0,
    headers: dict | None = None,
    params: dict | None = None,
    root: Path = RAW,
    today: date | None = None,
    retries: int = 4,
    json_body: dict | None = None,
) -> Path:
    """Return a cached path for url, downloading into root/source/<today>/filename if not cached."""
    if not force:
        cached = find_cached(source, filename, root)
        if cached is not None:
            return cached
    if not allowed_by_robots(url):
        raise PermissionError(f"robots.txt disallows {url}")
    out_dir = root / source / (today or date.today()).isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / filename
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        throttle(urlparse(url).netloc, min_interval)
        method = "POST" if json_body is not None else "GET"
        with requests.request(method, url, headers=hdrs, params=params, json=json_body, stream=True,
                              timeout=300) as resp:
            if resp.status_code in RETRY_STATUS and attempt < retries:
                wait = float(resp.headers.get("Retry-After") or min_interval * 2 ** (attempt + 2))
                time.sleep(min(wait, 300))
                continue
            resp.raise_for_status()
            tmp = out.with_suffix(out.suffix + ".part")
            try:
                with open(tmp, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1 << 20):
                        fh.write(chunk)
            except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError):
                tmp.unlink(missing_ok=True)  # connection dropped mid-stream: start over
                if attempt == retries:
                    raise
                time.sleep(min(min_interval * 2 ** (attempt + 2), 300))
                continue
            tmp.rename(out)
            break
    _write_manifest(out, url, params if json_body is None else {**(params or {}), "_body": json_body})
    return out


def _write_manifest(path: Path, url: str, params: dict | None) -> None:
    manifest = path.parent / "_manifest.jsonl"
    with open(manifest, "a") as fh:
        fh.write(json.dumps({"file": path.name, "url": url, "params": params, "fetched_at": time.time()}) + "\n")
