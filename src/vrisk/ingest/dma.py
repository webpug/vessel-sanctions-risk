"""Danish Maritime Authority historical AIS (free; DMA terms: data provided as-is, no liability).

The archive moved from web.ais.dk/aisdata to an S3 website at http://aisdata.ais.dk/ (bucket aisdata.ais.dk,
eu-central-1). As of 2026-10-18 it only holds a rolling window of daily files (2025-02-27 onward); DMA's data
policy says older data is published "for a limited period of time".
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import requests

from vrisk.cache import fetch, find_cached
from vrisk.config import PROCESSED, USER_AGENT

SOURCE = "dma"
BASE = "http://aisdata.ais.dk"
LIST_URL = "http://aisdata.ais.dk.s3.eu-central-1.amazonaws.com/"


def available_days(year: int) -> list[date]:
    keys, token = [], None
    while True:
        params = {"list-type": "2", "prefix": f"aisdk-{year}"}
        if token:
            params["continuation-token"] = token
        xml = requests.get(LIST_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=60).text
        keys += re.findall(r"<Key>aisdk-(\d{4}-\d{2}-\d{2})\.zip</Key>", xml)
        m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", xml)
        if not m:
            break
        token = m.group(1)
    return [date.fromisoformat(k) for k in keys]


def download_day(day: date, force: bool = False) -> Path:
    name = f"aisdk-{day.isoformat()}.zip"
    cached = None if force else find_cached(SOURCE, name)
    return cached or fetch(f"{BASE}/{name}", SOURCE, name, force=force, min_interval=2.0)


def static_by_vessel(zip_path: Path) -> pd.DataFrame:
    """One row per (MMSI, IMO, ship type, name, callsign) seen in a daily file, with max draught and message count."""
    import zipfile

    with zipfile.ZipFile(zip_path) as zf:
        csv_name = next(n for n in zf.namelist() if n.endswith(".csv"))
        out = zip_path.with_suffix(".csv")
        if not out.exists():
            zf.extract(csv_name, zip_path.parent)
            (zip_path.parent / csv_name).rename(out)
    con = duckdb.connect()
    try:
        return _static_query(con, out)
    finally:
        out.unlink(missing_ok=True)  # ~3 GB per day uncompressed; the zip stays as the cache


def _static_query(con, out: Path) -> pd.DataFrame:
    return con.execute(f"""
        SELECT MMSI AS mmsi, IMO AS imo_raw, "Ship type" AS ship_type, Name AS name, Callsign AS callsign,
               max(TRY_CAST(Draught AS DOUBLE)) AS max_draught, count(*) AS n_msgs
        FROM read_csv_auto('{out}', header=true, ignore_errors=true, all_varchar=true)
        WHERE "Type of mobile" = 'Class A'
        GROUP BY ALL
    """).df()


DAILY = PROCESSED / "dma_daily"  # one small parquet per sampled day: universe tankers only, 10-minute resolution
BUCKET_MIN = 10


def sample_days(days: list[date], every: int = 3) -> list[date]:
    """Every `every`-th available day, ordered coarse-to-fine (every 2*every-th day first, then the days in
    between) so a run stopped early still covers the whole period evenly."""
    picked = sorted(days)[::every]
    return picked[::2] + picked[1::2]


def positions_query(csv: Path, mmsis: list[int], imos: list[int]) -> str:
    mm = ",".join(map(str, mmsis))
    im = ",".join(f"'{i}'" for i in imos)
    return f"""
        WITH raw AS (
            SELECT strptime("# Timestamp", '%d/%m/%Y %H:%M:%S') AS ts, TRY_CAST(MMSI AS BIGINT) AS mmsi,
                   TRY_CAST(Latitude AS DOUBLE) AS lat, TRY_CAST(Longitude AS DOUBLE) AS lon,
                   TRY_CAST(SOG AS DOUBLE) AS sog, TRY_CAST(Draught AS DOUBLE) AS draught,
                   "Navigational status" AS nav_status, IMO AS imo_raw, Name AS name, Callsign AS callsign,
                   "Ship type" AS ship_type, Destination AS destination
            FROM read_csv('{csv}', header=true, all_varchar=true, ignore_errors=true, auto_detect=true)
            WHERE "Type of mobile" = 'Class A'
              AND (TRY_CAST(MMSI AS BIGINT) IN ({mm}) OR IMO IN ({im}))
        )
        SELECT time_bucket(INTERVAL '{BUCKET_MIN} minutes', ts) AS bucket, mmsi,
               arg_min(ts, ts) AS ts,
               arg_min(lat, ts) FILTER (WHERE lat BETWEEN -90 AND 90) AS lat,
               arg_min(lon, ts) FILTER (WHERE lat BETWEEN -90 AND 90) AS lon,
               avg(sog) AS sog, max(draught) AS draught, any_value(nav_status) AS nav_status,
               count(*) FILTER (WHERE lat NOT BETWEEN -90 AND 90 OR lat IS NULL) AS n_bad_pos,
               max(imo_raw) FILTER (WHERE imo_raw <> 'Unknown') AS imo_raw, max(name) AS name,
               max(callsign) AS callsign, max(ship_type) AS ship_type, max(destination) AS destination,
               count(DISTINCT name) AS n_names, count(DISTINCT imo_raw) FILTER (WHERE imo_raw <> 'Unknown') AS n_imos,
               count(*) AS n_msgs
        FROM raw GROUP BY ALL
    """


def process_day(zip_path: Path, mmsis: list[int], imos: list[int], out_dir: Path = DAILY) -> Path:
    """Filter one daily file to universe tankers and write data/processed/dma_daily/<day>.parquet."""
    import zipfile

    out = out_dir / (zip_path.stem.removeprefix("aisdk-") + ".parquet")
    if out.exists():
        return out
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        csv_name = next(n for n in zf.namelist() if n.endswith(".csv"))
        tmp = zip_path.with_suffix(".csv")
        if not tmp.exists():
            zf.extract(csv_name, zip_path.parent)
            (zip_path.parent / csv_name).rename(tmp)
    try:
        con = duckdb.connect()
        con.execute(f"COPY ({positions_query(tmp, mmsis, imos)}) TO '{out}' (FORMAT parquet)")
    finally:
        tmp.unlink(missing_ok=True)  # ~3 GB uncompressed; the zip stays as the cache
    return out


def universe_keys() -> tuple[list[int], list[int]]:
    """Every MMSI ever reported by a universe tanker (GFW identity) and the universe IMOs."""
    g = pd.read_parquet(PROCESSED / "gfw_identity.parquet", columns=["imo", "source", "ssvid"])
    imos = pd.read_parquet(PROCESSED / "vessels.parquet", columns=["imo"])["imo"]
    mm = pd.to_numeric(g.loc[g["source"].eq("self") & g["imo"].isin(imos), "ssvid"], errors="coerce").dropna()
    return sorted(mm.astype("int64").unique().tolist()), sorted(imos.astype(int).tolist())


def download_sample(start: date = date(2025, 2, 27), end: date | None = None, every: int = 3,
                    force: bool = False) -> None:
    days = [d for y in range(start.year, (end or date.today()).year + 1) for d in available_days(y)]
    days = [d for d in days if d >= start and (end is None or d <= end)]
    mmsis, imos = universe_keys()
    todo = sample_days(days, every)
    print(f"[dma] {len(todo)} of {len(days)} available days, {len(mmsis):,} MMSIs", flush=True)
    for k, d in enumerate(todo):
        if (DAILY / f"{d.isoformat()}.parquet").exists() and not force:
            continue
        try:
            out = process_day(download_day(d, force=force), mmsis, imos)
        except (requests.RequestException, OSError) as e:  # skip the day; a re-run picks it up
            print(f"[dma] {k + 1}/{len(todo)} {d} FAILED: {e!r:.200}", flush=True)
            continue
        print(f"[dma] {k + 1}/{len(todo)} {d} -> {len(pd.read_parquet(out)):,} rows", flush=True)
