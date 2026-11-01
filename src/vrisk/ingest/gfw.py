"""Global Fishing Watch API v3 client (free token, non-commercial use only).

Verified against the live API on 2026-10-18:
- /vessels/search accepts `where` (imo/ssvid/shipname/flag/callsign; OR-combinable) and pages with `since`
  (max 50 entries). Identities are split per MMSI/flag period, so one IMO maps to several entries.
- 4Wings /report on `public-global-presence` groups by VESSEL_ID and returns the AIS-reported IMO. Its
  vessel_type has no TANKER class (tankers are mostly OTHER, a few CARGO); tanker status comes from
  registryInfo.geartypes in the identity API.
- Quotas: 50,000 requests/day, 1,500,000/month; one active 4Wings report per user.
Every response is cached under data/raw/gfw/<date>/ keyed by request, so re-runs never re-fetch without --force.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from vrisk.cache import fetch, find_cached
from vrisk.config import GFW_API_TOKEN

BASE = "https://gateway.api.globalfishingwatch.org/v3"
SOURCE = "gfw"
IDENTITY_DATASET = "public-global-vessel-identity:latest"
PRESENCE_DATASET = "public-global-presence:latest"
EVENT_DATASETS = {
    "encounter": "public-global-encounters-events:latest",
    "loiter": "public-global-loitering-events:latest",
    "port_visit": "public-global-port-visits-events:latest",
    "gap": "public-global-gaps-events:latest",
}
MIN_INTERVAL_S = 0.5  # shared across threads: <= 2 requests/s, far below the 50k/day quota
WORLD = {"type": "Polygon", "coordinates": [[[-180, -80], [180, -80], [180, 85], [-180, 85], [-180, -80]]]}


class MissingToken(RuntimeError):
    pass


def _headers() -> dict:
    if not GFW_API_TOKEN:
        raise MissingToken("GFW_API_TOKEN not set; add it to .env (see .env.example)")
    return {"Authorization": f"Bearer {GFW_API_TOKEN}"}


def _cache_name(path: str, params: dict, body: dict | None = None) -> str:
    key = hashlib.sha1(json.dumps([path, params, body], sort_keys=True).encode()).hexdigest()[:16]
    return f"{path.strip('/').replace('/', '_')}_{key}.json"


def get(path: str, params: dict, force: bool = False, body: dict | None = None) -> dict:
    name = _cache_name(path, params, body)
    cached = None if force else find_cached(SOURCE, name)
    out = cached or fetch(f"{BASE}{path}", SOURCE, name, force=force, headers=_headers(), params=params,
                          min_interval=MIN_INTERVAL_S, json_body=body)
    return json.loads(Path(out).read_text())


def search_vessels(query: str, force: bool = False) -> dict:
    """Free-text identity search (IMO/MMSI/name)."""
    return get("/vessels/search", {"query": query, "datasets[0]": IDENTITY_DATASET,
                                   "includes[0]": "MATCH_CRITERIA", "includes[1]": "OWNERSHIP"}, force)


def identities_for_imos(imos: list[int], force: bool = False) -> list[dict]:
    """All identity entries whose self-reported or registry IMO is in `imos` (follows `since` paging)."""
    where = " OR ".join(f"imo='{i}'" for i in sorted(imos))
    params = {"where": where, "datasets[0]": IDENTITY_DATASET, "limit": 50, "includes[0]": "OWNERSHIP"}
    entries, since = [], None
    for _ in range(40):
        page = get("/vessels/search", {**params, **({"since": since} if since else {})}, force)
        entries += page.get("entries", [])
        since = page.get("since")
        if not since or not page.get("entries"):
            break
    return entries


def presence_by_vessel(start: date, end: date, vessel_types: tuple[str, ...] = ("other", "cargo"),
                       force: bool = False) -> list[dict]:
    """One row per GFW vessel id present anywhere in [start, end), with AIS-reported IMO/MMSI/flag/name."""
    types = ",".join(f"'{t}'" for t in vessel_types)
    params = {"datasets[0]": PRESENCE_DATASET, "date-range": f"{start},{end}", "format": "JSON",
              "temporal-resolution": "ENTIRE", "spatial-aggregation": "true", "spatial-resolution": "LOW",
              "group-by": "VESSEL_ID", "filters[0]": f"vessel_type in ({types})"}
    data = get("/4wings/report", params, force, body={"geojson": WORLD})
    entries = data.get("entries") or [{}]
    return next(iter(entries[0].values()), [])


def vessel_events(vessel_id: str, event_type: str, start: str, end: str, force: bool = False) -> dict:
    params = {"vessels[0]": vessel_id, "datasets[0]": EVENT_DATASETS[event_type],
              "start-date": start, "end-date": end, "limit": 1000, "offset": 0}
    return get("/events", params, force)


def download_sample(imos: list[int], force: bool = False) -> list[dict]:
    """Phase-0 smoke test: resolve a handful of IMOs. Skips cleanly without a token."""
    if not GFW_API_TOKEN:
        print("[gfw] GFW_API_TOKEN not set; skipping GFW sample")
        return []
    return [search_vessels(str(imo), force) for imo in imos]
