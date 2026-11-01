"""Phase 4: the `events` table from GFW events, co-loitering derived from them, and DMA strait transits.

GFW coverage check (2026-10-31, see STATUS.md): for tankers the encounter dataset is empty (GFW only pairs
fishing/carrier/support/bunker vessels) and the gap dataset is near-empty (AIS-disabling is modelled for
fishing vessels). Loitering and port visits are well covered, so the STS proxy is tanker-tanker co-loitering,
and AIS darkness comes from monthly 4Wings presence hours (`ais_presence`).

Point in time: an event is usable at t only if `observed_at <= t`, where observed_at = end_ts + GFW_LAG.
GFW re-runs its pipeline over history, so past events reflect today's algorithm: pit_risk medium.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import shapely

from vrisk.config import PROCESSED, RAW, REFERENCE

GFW_LAG = pd.Timedelta(days=4)  # GFW publishes events ~72-96 h after the fact
DMA_LAG = pd.Timedelta(days=1)
PROGRAM_PORT_FLAGS = {"RUS": "russia", "IRN": "iran", "VEN": "venezuela"}
COLOITER_KM = 1.5  # side-by-side STS: the two loitering centroids sit within ~1 km
COLOITER_MIN_OVERLAP_H = 2.0
COLOITER_MIN_PORT_KM = 5.0  # drop pairs waiting at a port anchorage
TRANSIT_MIN_SOG = 4.0  # knots; slower visits to a choke box are anchorage stays, recorded as loitering
VISIT_BREAK = pd.Timedelta(hours=3)
LADEN_RATIO = 0.75  # draught / max draught seen for the vessel
EVENT_COLUMNS = ["imo", "event_type", "start_ts", "end_ts", "observed_at", "lat", "lon", "zone_id", "port_id",
                 "port_flag", "port_program", "partner_imo", "duration_h", "detail", "source", "event_id", "pit_risk"]


def gfw_vessel_ids(start: str = "2022-01-01") -> pd.DataFrame:
    """GFW self-reported vessel ids (one per MMSI/identity period) for universe tankers active since `start`."""
    g = pd.read_parquet(PROCESSED / "gfw_identity.parquet")
    v = pd.read_parquet(PROCESSED / "vessels.parquet", columns=["imo"])
    s = g[(g["source"] == "self") & g["imo"].isin(v["imo"]) & (g["valid_to"] >= pd.Timestamp(start, tz="UTC"))]
    return s[["record_id", "imo", "ssvid", "valid_from", "valid_to"]].rename(columns={"record_id": "vessel_id"})


def _zones(name: str, key: str) -> tuple[list[str], list]:
    feats = json.loads((REFERENCE / name).read_text())["features"]
    return [f["properties"][key] for f in feats], [shapely.geometry.shape(f["geometry"]) for f in feats]


def assign_zone(lat: pd.Series, lon: pd.Series, name: str = "sts_zones.geojson", key: str = "zone_id") -> pd.Series:
    """First polygon containing each point, else NA."""
    out = pd.Series(pd.NA, index=lat.index, dtype="object")
    ok = lat.notna() & lon.notna()
    for zid, poly in zip(*_zones(name, key)):
        hit = ok & out.isna()
        hit[hit] = shapely.contains_xy(poly, lon[hit].to_numpy(), lat[hit].to_numpy())
        out[hit] = zid
    return out


def _parse_event(e: dict) -> dict:
    et = {"loitering": "loiter", "port_visit": "port_visit", "gap": "gap", "encounter": "encounter"}[e["type"]]
    pos = e.get("position") or {}
    row = {"vessel_id": e["vessel"]["id"], "event_type": et, "start_ts": e["start"], "end_ts": e["end"],
           "lat": pos.get("lat"), "lon": pos.get("lon"), "event_id": e["id"],
           "port_km": (e.get("distances") or {}).get("startDistanceFromPortKm")}
    if et == "loiter":
        lo = e.get("loitering", {})
        row.update(duration_h=lo.get("totalTimeHours"), detail=json.dumps({"avg_kn": lo.get("averageSpeedKnots")}))
    elif et == "port_visit":
        pv = e.get("port_visit", {})
        anc = pv.get("intermediateAnchorage") or pv.get("startAnchorage") or {}
        row.update(duration_h=pv.get("durationHrs"), port_id=anc.get("id"), port_flag=anc.get("flag"),
                   detail=json.dumps({"confidence": pv.get("confidence"), "at_dock": anc.get("atDock")}))
    elif et == "gap":
        gp = e.get("gap", {})
        row.update(duration_h=gp.get("durationHours"),
                   detail=json.dumps({"intentional": gp.get("intentionalDisabling"), "km": gp.get("distanceKm")}))
    else:
        row.update(partner_vessel_id=(e.get("encounter") or {}).get("vessel", {}).get("id"),
                   duration_h=(e.get("encounter") or {}).get("durationHours"))
    return row


def load_gfw_events(root: Path = RAW / "gfw") -> pd.DataFrame:
    rows = []
    for f in sorted(root.glob("*/events_*.json")):
        rows += [_parse_event(e) for e in json.loads(f.read_text()).get("entries", [])]
    df = pd.DataFrame(rows).drop_duplicates("event_id")
    for c in ("start_ts", "end_ts"):
        df[c] = pd.to_datetime(df[c], utc=True)
    return df


def attach_imo(df: pd.DataFrame, ids: pd.DataFrame, key: str = "vessel_id", out: str = "imo") -> pd.DataFrame:
    """Map a GFW vessel id to the universe IMO whose identity period covers the event (else any match)."""
    m = df[[key, "start_ts"]].reset_index().merge(ids[["vessel_id", "imo", "valid_from", "valid_to"]],
                                                    left_on=key, right_on="vessel_id")
    m["inside"] = (m["start_ts"] >= m["valid_from"]) & (m["start_ts"] <= m["valid_to"])
    m = m.sort_values(["index", "inside"], ascending=[True, False]).drop_duplicates("index")
    df[out] = m.set_index("index")["imo"].reindex(df.index).astype("Int64")
    return df


def gfw_events(raw: pd.DataFrame, ids: pd.DataFrame) -> pd.DataFrame:
    df = attach_imo(raw.copy(), ids)
    df = df[df["imo"].notna()]
    if "partner_vessel_id" in df:
        df = attach_imo(df, ids, key="partner_vessel_id", out="partner_imo")
    df["port_program"] = df.get("port_flag", pd.Series(index=df.index)).map(PROGRAM_PORT_FLAGS)
    df["zone_id"] = assign_zone(df["lat"], df["lon"])
    df["observed_at"] = df["end_ts"] + GFW_LAG
    df["source"], df["pit_risk"] = "gfw", "medium"
    return df.reindex(columns=EVENT_COLUMNS + ["port_km"])


def coloitering(loiter: pd.DataFrame, km: float = COLOITER_KM, min_overlap_h: float = COLOITER_MIN_OVERLAP_H,
                min_port_km: float = COLOITER_MIN_PORT_KM) -> pd.DataFrame:
    """Tanker-tanker STS proxy: two universe tankers loitering within `km` of each other with overlapping time,
    away from port anchorages. One row per vessel per pair (event_type 'encounter', source 'derived_coloiter')."""
    lo = loiter[(loiter["port_km"].fillna(np.inf) >= min_port_km) & loiter["lat"].notna()].copy()
    lo = lo.reset_index(drop=True)
    lo["cx"], lo["cy"] = np.floor(lo["lon"] / 0.05).astype(int), np.floor(lo["lat"] / 0.05).astype(int)
    con = duckdb.connect()
    con.register("lo", lo[["imo", "event_id", "start_ts", "end_ts", "lat", "lon", "cx", "cy", "zone_id"]])
    pairs = con.execute(f"""
        SELECT a.imo, b.imo AS partner_imo, greatest(a.start_ts, b.start_ts) AS start_ts,
               least(a.end_ts, b.end_ts) AS end_ts, (a.lat + b.lat) / 2 AS lat, (a.lon + b.lon) / 2 AS lon,
               coalesce(a.zone_id, b.zone_id) AS zone_id, a.event_id || '|' || b.event_id AS event_id,
               2 * 6371 * asin(sqrt(pow(sin(radians(b.lat - a.lat) / 2), 2) + cos(radians(a.lat))
                   * cos(radians(b.lat)) * pow(sin(radians(b.lon - a.lon) / 2), 2))) AS km
        FROM lo a JOIN lo b
          ON b.cx BETWEEN a.cx - 1 AND a.cx + 1 AND b.cy BETWEEN a.cy - 1 AND a.cy + 1
         AND a.imo <> b.imo AND a.start_ts < b.end_ts AND b.start_ts < a.end_ts
    """).df()
    pairs["duration_h"] = (pairs["end_ts"] - pairs["start_ts"]).dt.total_seconds() / 3600
    pairs = pairs[(pairs["km"] <= km) & (pairs["duration_h"] >= min_overlap_h)]
    pairs["detail"] = pairs["km"].map(lambda k: json.dumps({"km": round(k, 2)}))
    pairs["event_type"], pairs["source"], pairs["pit_risk"] = "encounter", "derived_coloiter", "medium"
    pairs["observed_at"] = pairs["end_ts"] + GFW_LAG
    pairs["partner_imo"] = pairs["partner_imo"].astype("Int64")
    return pairs.reindex(columns=EVENT_COLUMNS)


def dma_positions(daily_dir: Path, ids: pd.DataFrame) -> pd.DataFrame:
    """Sampled DMA positions mapped to universe IMOs: MMSI within its GFW identity period, else broadcast IMO."""
    files = sorted(daily_dir.glob("*.parquet"))
    if not files:
        return pd.DataFrame()
    pos = pd.concat([pd.read_parquet(f).assign(day=f.stem) for f in files], ignore_index=True)
    pos["ts"] = pd.to_datetime(pos["ts"]).dt.tz_localize("UTC")
    idm = ids.assign(mmsi=pd.to_numeric(ids["ssvid"], errors="coerce")).dropna(subset=["mmsi"])
    m = pos[["mmsi", "ts"]].reset_index().merge(idm[["mmsi", "imo", "valid_from", "valid_to"]], on="mmsi")
    m = m[(m["ts"] >= m["valid_from"]) & (m["ts"] <= m["valid_to"] + pd.Timedelta(days=30))]
    pos["imo"] = m.drop_duplicates("index").set_index("index")["imo"].reindex(pos.index).astype("Int64")
    universe = set(ids["imo"])
    broadcast = pd.to_numeric(pos["imo_raw"], errors="coerce").astype("Int64")
    fill = pos["imo"].isna() & broadcast.isin(universe)
    pos.loc[fill, "imo"] = broadcast[fill]
    pos["imo_broadcast"] = broadcast
    return pos[pos["imo"].notna()].reset_index(drop=True)


def dma_events(pos: pd.DataFrame) -> pd.DataFrame:
    """Visits to the Danish choke boxes: moving visits are strait transits (with laden flag and direction),
    slow ones are anchorage loitering (e.g. Skagen)."""
    if pos.empty:
        return pd.DataFrame(columns=EVENT_COLUMNS)
    pos = pos.copy()
    pos["choke_id"] = assign_zone(pos["lat"], pos["lon"], "choke_points.geojson", "choke_id")
    pos["max_draught"] = pos.groupby("imo")["draught"].transform("max")
    p = pos[pos["choke_id"].astype("string").str.startswith("DK_", na=False)].sort_values(["imo", "ts"])
    new = (p["imo"].ne(p["imo"].shift()) | p["choke_id"].ne(p["choke_id"].shift())
           | (p["ts"] - p["ts"].shift() > VISIT_BREAK))
    p = p.assign(visit=new.cumsum())
    v = p.groupby("visit").agg(imo=("imo", "first"), zone_id=("choke_id", "first"), start_ts=("ts", "min"),
                               end_ts=("ts", "max"), lat=("lat", "mean"), lon=("lon", "mean"),
                               lat0=("lat", "first"), lat1=("lat", "last"), sog=("sog", "median"),
                               draught=("draught", "max"), max_draught=("max_draught", "first"), n=("ts", "size"))
    v["event_type"] = np.where(v["sog"] >= TRANSIT_MIN_SOG, "strait_transit", "loiter")
    v["duration_h"] = (v["end_ts"] - v["start_ts"]).dt.total_seconds() / 3600
    laden = (v["draught"] / v["max_draught"]) >= LADEN_RATIO
    v["detail"] = [json.dumps({"laden": None if pd.isna(d) else bool(lad), "draught": None if pd.isna(d) else d,
                               "northbound": bool(b > a), "sog": None if pd.isna(s) else round(s, 1)})
                   for d, lad, a, b, s in zip(v["draught"], laden, v["lat0"], v["lat1"], v["sog"])]
    v["event_id"] = "dma|" + v["imo"].astype(str) + "|" + v["zone_id"] + "|" + v["start_ts"].astype(str)
    v["observed_at"] = v["end_ts"] + DMA_LAG
    v["source"], v["pit_risk"] = "dma", "low"
    return v.reset_index(drop=True).reindex(columns=EVENT_COLUMNS)


def dma_daily_quality(pos: pd.DataFrame) -> pd.DataFrame:
    """Per (imo, sampled day) AIS data-quality flags from DMA: bad positions, several names/IMOs on one MMSI,
    a broadcast IMO different from the universe IMO, non-tanker ship type."""
    if pos.empty:
        return pd.DataFrame()
    q = pos.assign(imo_mismatch=pos["imo_broadcast"].notna() & (pos["imo_broadcast"] != pos["imo"]),
                   non_tanker=~pos["ship_type"].fillna("").str.contains("Tanker", case=False))
    return q.groupby(["imo", "day"]).agg(n_buckets=("ts", "size"), n_bad_pos=("n_bad_pos", "sum"),
                                         multi_name=("n_names", lambda s: bool((s > 1).any())),
                                         multi_imo=("n_imos", lambda s: bool((s > 1).any())),
                                         imo_mismatch=("imo_mismatch", "any"),
                                         non_tanker_type=("non_tanker", "mean"),
                                         max_draught=("draught", "max")).reset_index()


def ais_presence(root: Path = RAW / "gfw") -> pd.DataFrame:
    """Monthly AIS hours per universe tanker from cached 4Wings presence reports (summed over vessel ids)."""
    ids = gfw_vessel_ids("2000-01-01")
    keep = set(ids["vessel_id"])
    rows = []
    for f in sorted(root.glob("*/4wings_report_*.json")):
        data = json.loads(f.read_text())
        entries = next(iter((data.get("entries") or [{}])[0].values()), [])
        rows += [(e["vesselId"], e["date"].split(",")[0], e["hours"], e["entryTimestamp"], e["exitTimestamp"])
                 for e in entries if e.get("vesselId") in keep]
    df = pd.DataFrame(rows, columns=["vessel_id", "month", "hours", "first_ts", "last_ts"]).drop_duplicates()
    df = df.merge(ids[["vessel_id", "imo"]].drop_duplicates(), on="vessel_id")
    for c in ("first_ts", "last_ts"):
        df[c] = pd.to_datetime(df[c], utc=True)
    out = df.groupby(["imo", "month"]).agg(ais_hours=("hours", "sum"), first_ts=("first_ts", "min"),
                                           last_ts=("last_ts", "max"), n_vessel_ids=("vessel_id", "nunique"))
    out = out.reset_index()
    out["month"] = pd.to_datetime(out["month"])
    out["observed_at"] = (out["month"] + pd.offsets.MonthBegin(1)).dt.tz_localize("UTC") + GFW_LAG
    return out


def build() -> dict[str, pd.DataFrame]:
    ids = gfw_vessel_ids()
    raw = load_gfw_events()
    gfw = gfw_events(raw, ids)
    co = coloitering(gfw[gfw["event_type"] == "loiter"])
    from vrisk.ingest.dma import DAILY

    pos = dma_positions(DAILY, ids)
    dma = dma_events(pos)
    events = pd.concat([gfw.drop(columns="port_km"), co, dma], ignore_index=True)
    events["imo"] = events["imo"].astype("int64")
    out = {"events": events, "dma_quality": dma_daily_quality(pos), "ais_presence": ais_presence()}
    for name, df in out.items():
        df.to_parquet(PROCESSED / f"{name}.parquet", index=False)
    return out
