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

from vrisk.cache import fetch
from vrisk.config import USER_AGENT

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
    return fetch(f"{BASE}/{name}", SOURCE, name, force=force, min_interval=2.0)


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
