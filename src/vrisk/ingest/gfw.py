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
IDENTITY_DATASET = "public-global-vessel-identity:latest"  # resolved to v4.0 when Phase 2 ran (2026-10-18)
# Pinned: `latest` moved to v5.0 by 2026-10-31, which renames OTHER to OTHER_NON_FISHING; the 2023-26
# reports were cached from v4.0, so the whole series stays on v4.0.
PRESENCE_DATASET = "public-global-presence:v4.0"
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
    # reports cached on 2026-10-18 were requested as `:latest` (then v4.0); reuse them rather than re-fetch
    legacy = find_cached(SOURCE, _cache_name("/4wings/report", {**params, "datasets[0]": "public-global-presence:latest"},
                                             {"geojson": WORLD}))
    if legacy and not force and '"public-global-presence:v4.0"' in legacy.read_text()[:300]:
        data = json.loads(legacy.read_text())
    else:
        data = get("/4wings/report", params, force, body={"geojson": WORLD})
    entries = data.get("entries") or [{}]
    return next(iter(entries[0].values()), [])


def vessel_events(vessel_id: str, event_type: str, start: str, end: str, force: bool = False) -> dict:
    params = {"vessels[0]": vessel_id, "datasets[0]": EVENT_DATASETS[event_type],
              "start-date": start, "end-date": end, "limit": 1000, "offset": 0}
    return get("/events", params, force)


EVENTS_START, EVENTS_END = "2022-01-01", "2026-10-31"  # 365 d of history before the first 2023-01 snapshot
EVENTS_BATCH = 20  # /events rejects more than 20 vessels per request (422 "vessels must be an array")


def events_for_vessels(vessel_ids: list[str], event_type: str, start: str = EVENTS_START, end: str = EVENTS_END,
                       force: bool = False) -> list[dict]:
    """All events of one type for up to 20 GFW vessel ids, following offset paging."""
    assert len(vessel_ids) <= EVENTS_BATCH
    params = {"datasets[0]": EVENT_DATASETS[event_type], "start-date": start, "end-date": end, "limit": 1000}
    params.update({f"vessels[{i}]": v for i, v in enumerate(vessel_ids)})
    entries, offset = [], 0
    while offset is not None:
        page = get("/events", {**params, "offset": offset}, force)
        entries += page.get("entries", [])
        offset = page.get("nextOffset")
    return entries


def download_events(vessel_ids: list[str], event_types: tuple[str, ...] = tuple(EVENT_DATASETS),
                    force: bool = False) -> None:
    """Fetch (and cache) every event type for every vessel id, in fixed batches so re-runs hit the cache."""
    ids = sorted(set(vessel_ids))
    batches = [ids[i:i + EVENTS_BATCH] for i in range(0, len(ids), EVENTS_BATCH)]
    for et in event_types:
        n = 0
        for k, b in enumerate(batches):
            n += len(events_for_vessels(b, et, force=force))
            if k % 50 == 0:
                print(f"[gfw] {et}: batch {k + 1}/{len(batches)}, {n:,} events so far", flush=True)
        print(f"[gfw] {et}: {n:,} events", flush=True)


def download_sample(imos: list[int], force: bool = False) -> list[dict]:
    """Phase-0 smoke test: resolve a handful of IMOs. Skips cleanly without a token."""
    if not GFW_API_TOKEN:
        print("[gfw] GFW_API_TOKEN not set; skipping GFW sample")
        return []
    return [search_vessels(str(imo), force) for imo in imos]
