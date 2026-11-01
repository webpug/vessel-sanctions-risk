"""Phase 3: vessel_identity, one row per (imo, attr, value, valid_from, valid_to, source).

Sources so far:
- gfw_ais: GFW self-reported AIS identity periods (MMSI, flag, name, callsign). valid_from/valid_to are AIS
  transmission dates, so a value was observable on the water from valid_from: pit_risk low.
- gfw_registry: GFW registry identity periods (flag, name) and registryOwners (owner name + owner jurisdiction).
  Dates are tied to the MMSI's transmission window, not to when the registry published the record: pit_risk
  medium (publication lag unknown).

Point-in-time rule used everywhere downstream: at snapshot t only rows with valid_from <= t are visible, and a
value counts as current at t if valid_from <= t and (valid_to is null or valid_to >= t).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from vrisk.config import PROCESSED

ATTRS = ("mmsi", "flag", "name", "callsign", "owner")
PIT_RISK = {"gfw_ais": "low", "gfw_registry": "medium"}


def _ts(x) -> pd.Timestamp:
    return pd.to_datetime(x, utc=True, errors="coerce")


def from_gfw(ident: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in ident.itertuples(index=False):
        src = "gfw_ais" if r.source == "self" else "gfw_registry"
        for attr, value in (("mmsi", r.ssvid), ("flag", r.flag), ("name", r.shipname), ("callsign", r.callsign)):
            if src == "gfw_registry" and attr in ("mmsi", "callsign"):
                continue  # registry MMSI/callsign duplicate the AIS layer
            if value:
                rows.append((r.imo, attr, str(value).strip().upper(), r.valid_from, r.valid_to, src, None))
        if r.owners_json:
            for o in json.loads(r.owners_json):
                if o.get("name"):
                    rows.append((r.imo, "owner", o["name"].strip().upper(), _ts(o.get("dateFrom")),
                                 _ts(o.get("dateTo")), "gfw_registry", o.get("flag")))
    df = pd.DataFrame(rows, columns=["imo", "attr", "value", "valid_from", "valid_to", "source", "jurisdiction"])
    return collapse(df)


def collapse(df: pd.DataFrame) -> pd.DataFrame:
    """Merge duplicate/overlapping periods of the same (imo, attr, value, source) into their envelope."""
    keys = ["imo", "attr", "value", "source"]
    out = (df.sort_values("valid_from")
             .groupby(keys, dropna=False, as_index=False)
             .agg(valid_from=("valid_from", "min"), valid_to=("valid_to", "max"),
                  jurisdiction=("jurisdiction", "first")))
    out["pit_risk"] = out["source"].map(PIT_RISK).fillna("high")
    return out.sort_values(["imo", "attr", "valid_from"]).reset_index(drop=True)


def value_as_of(identity: pd.DataFrame, as_of, attr: str, sources: tuple[str, ...] | None = None) -> pd.Series:
    """imo -> the value of attr current at as_of (latest valid_from among periods covering as_of)."""
    t = pd.Timestamp(as_of, tz="UTC")
    d = identity[identity["attr"] == attr]
    if sources:
        d = d[d["source"].isin(sources)]
    d = d[(d["valid_from"] <= t) & (d["valid_to"].isna() | (d["valid_to"] >= t))]
    return d.sort_values("valid_from").groupby("imo")["value"].last()


def changes_in_window(identity: pd.DataFrame, as_of, attr: str, days: int,
                      sources: tuple[str, ...] | None = None) -> pd.Series:
    """imo -> number of new values of attr that first appeared in (as_of - days, as_of].
    A vessel's very first observed value is not a change."""
    t = pd.Timestamp(as_of, tz="UTC")
    d = identity[(identity["attr"] == attr) & (identity["valid_from"] <= t)]
    if sources:
        d = d[d["source"].isin(sources)]
    first_seen = d.groupby(["imo", "value"])["valid_from"].min().reset_index()
    first_seen["rank"] = first_seen.groupby("imo")["valid_from"].rank(method="first")
    new = first_seen[(first_seen["rank"] > 1) & (first_seen["valid_from"] > t - pd.Timedelta(days=int(days)))]
    return new.groupby("imo").size()


def build(out_dir: Path = PROCESSED) -> pd.DataFrame:
    vessels = pd.read_parquet(out_dir / "vessels.parquet")
    ident = pd.read_parquet(out_dir / "gfw_identity.parquet")
    vi = from_gfw(ident[ident["imo"].isin(vessels["imo"])])
    vi.to_parquet(out_dir / "vessel_identity.parquet", index=False)
    return vi
