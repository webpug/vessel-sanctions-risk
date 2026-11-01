"""behav_ features per (imo, as_of), windows 90/180/365 d. Point in time: an event counts at t only if
observed_at <= t and it started inside [t - window, t); a presence month counts only once it is observable."""

from __future__ import annotations

import duckdb
import pandas as pd

WINDOWS = (90, 180, 365)
LOW_AIS_HOURS = 72  # a month with < 72 h of AIS (10%) after the vessel was first seen counts as "dark"


def event_features(events: pd.DataFrame, grid: pd.DataFrame, first_designation: pd.DataFrame,
                   windows: tuple[int, ...] = WINDOWS) -> pd.DataFrame:
    """Counts over the events table. `grid` has imo, as_of (tz-naive dates)."""
    con = duckdb.connect()
    ev = events.copy()
    ev["laden"] = ev["detail"].str.extract(r'"laden": (true|false)')[0].map({"true": True, "false": False})
    ev["northbound"] = ev["detail"].str.contains('"northbound": true', na=False)
    con.register("ev", ev.assign(start_ts=ev["start_ts"].dt.tz_localize(None),
                                 observed_at=ev["observed_at"].dt.tz_localize(None)))
    con.register("grid", grid[["imo", "as_of"]].assign(as_of=pd.to_datetime(grid["as_of"])))
    con.register("fd", first_designation[["imo", "first_listed_date"]]
                 .assign(first_listed_date=pd.to_datetime(first_designation["first_listed_date"])))
    parts = []
    for w in windows:
        parts.append(f"""
          count(*) FILTER (WHERE src = 'gfw' AND et = 'loiter' AND d <= {w}) AS behav_n_loitering_{w}d,
          coalesce(sum(dur) FILTER (WHERE src = 'gfw' AND et = 'loiter' AND d <= {w}), 0) AS behav_loitering_hours_{w}d,
          count(*) FILTER (WHERE src = 'gfw' AND et = 'loiter' AND zone LIKE 'STS_%' AND d <= {w})
              AS behav_n_loitering_in_sts_zone_{w}d,
          count(*) FILTER (WHERE et = 'encounter' AND src = 'derived_coloiter' AND d <= {w}) AS behav_n_encounters_{w}d,
          count(*) FILTER (WHERE et = 'encounter' AND src = 'derived_coloiter' AND zone LIKE 'STS_%' AND d <= {w})
              AS behav_n_encounters_in_sts_zone_{w}d,
          count(DISTINCT partner) FILTER (WHERE src = 'derived_coloiter' AND d <= {w})
              AS behav_n_distinct_encounter_partners_{w}d,
          count(DISTINCT partner) FILTER (WHERE src = 'derived_coloiter' AND d <= {w} AND partner_listed <= as_of)
              / nullif(count(DISTINCT partner) FILTER (WHERE src = 'derived_coloiter' AND d <= {w}), 0)
              AS behav_share_partners_already_designated_{w}d,
          count(*) FILTER (WHERE src = 'gfw' AND et = 'gap' AND d <= {w}) AS behav_n_ais_gaps_{w}d,
          coalesce(sum(dur) FILTER (WHERE src = 'gfw' AND et = 'gap' AND d <= {w}), 0) AS behav_ais_gap_hours_{w}d,
          coalesce(max(dur) FILTER (WHERE src = 'gfw' AND et = 'gap' AND d <= {w}), 0) AS behav_max_gap_hours_{w}d,
          count(*) FILTER (WHERE src = 'gfw' AND et = 'gap' AND zone LIKE 'STS_%' AND d <= {w})
              AS behav_gap_near_sts_zone_{w}d,
          count(*) FILTER (WHERE et = 'port_visit' AND d <= {w}) AS behav_n_port_visits_{w}d,
          count(*) FILTER (WHERE et = 'port_visit' AND prog = 'russia' AND d <= {w}) AS behav_n_port_visits_russia_{w}d,
          count(*) FILTER (WHERE et = 'port_visit' AND prog = 'iran' AND d <= {w}) AS behav_n_port_visits_iran_{w}d,
          count(*) FILTER (WHERE et = 'port_visit' AND prog = 'venezuela' AND d <= {w})
              AS behav_n_port_visits_venezuela_{w}d,
          count(*) FILTER (WHERE et = 'strait_transit' AND d <= {w}) AS behav_n_danish_strait_transits_{w}d,
          count(*) FILTER (WHERE et = 'strait_transit' AND laden AND northbound AND d <= {w})
              AS behav_n_laden_outbound_transits_{w}d,
          avg(CASE WHEN laden THEN 1.0 WHEN NOT laden THEN 0.0 END) FILTER (WHERE et = 'strait_transit' AND d <= {w})
              AS behav_share_transits_laden_{w}d""")
    return con.execute(f"""
        WITH j AS (
          SELECT g.imo, g.as_of, ev.event_type AS et, ev.source AS src, ev.zone_id AS zone, ev.duration_h AS dur,
                 ev.port_program AS prog, ev.partner_imo AS partner, ev.laden, ev.northbound,
                 fd.first_listed_date AS partner_listed,
                 date_diff('day', ev.start_ts, g.as_of) AS d
          FROM grid g
          JOIN ev ON ev.imo = g.imo AND ev.observed_at <= g.as_of AND ev.start_ts < g.as_of
                 AND ev.start_ts >= g.as_of - INTERVAL {max(windows)} DAY
          LEFT JOIN fd ON fd.imo = ev.partner_imo
        )
        SELECT g.imo, g.as_of, {",".join(parts)}
        FROM grid g LEFT JOIN j USING (imo, as_of)
        GROUP BY g.imo, g.as_of
    """).df()


def presence_features(presence: pd.DataFrame, grid: pd.DataFrame, windows: tuple[int, ...] = WINDOWS) -> pd.DataFrame:
    """AIS hours and dark months over the last observable months. Months with no presence row count as 0 h
    once the vessel has been seen before (a newly built or renamed hull is not 'dark' before it first appears)."""
    p = presence.groupby(["imo", "month"], as_index=False)[["ais_hours"]].sum()
    first = p.groupby("imo")["month"].min()
    months = pd.date_range(p["month"].min(), p["month"].max(), freq="MS")
    full = pd.MultiIndex.from_product([first.index, months], names=["imo", "month"]).to_frame(index=False)
    full = full.merge(p, how="left").fillna({"ais_hours": 0})
    full = full[full["month"] >= full["imo"].map(first)]
    full["low"] = full["ais_hours"] < LOW_AIS_HOURS
    g = grid[["imo", "as_of"]].copy()
    g["as_of"] = pd.to_datetime(g["as_of"])
    # month m is observable from m + 1 month + GFW lag (4 d), so on the 1st the latest usable month is t - 2 months
    g["last_month"] = (g["as_of"] - pd.Timedelta(days=4)).dt.to_period("M").dt.to_timestamp() - pd.offsets.MonthBegin(1)
    con = duckdb.connect()
    con.register("pm", full)
    con.register("g", g)
    parts = []
    for w in windows:
        n = round(w / 30.4)
        parts.append(f"""
          sum(ais_hours) FILTER (WHERE k < {n}) AS behav_ais_hours_{w}d,
          count(*) FILTER (WHERE k < {n} AND low) AS behav_n_dark_months_{w}d,
          count(*) FILTER (WHERE k < {n}) AS behav_n_ais_months_{w}d""")
    out = con.execute(f"""
        SELECT g.imo, g.as_of, {",".join(parts)}
        FROM g LEFT JOIN (
            SELECT g.imo, g.as_of, f.ais_hours, f.low,
                   date_diff('month', f.month, g.last_month) AS k
            FROM g JOIN pm f ON f.imo = g.imo AND f.month <= g.last_month
                               AND f.month > g.last_month - INTERVAL 12 MONTH
        ) x USING (imo, as_of)
        GROUP BY g.imo, g.as_of
    """).df()
    return out


def dma_features(quality: pd.DataFrame, grid: pd.DataFrame, windows: tuple[int, ...] = WINDOWS) -> pd.DataFrame:
    """DMA sampling coverage and AIS data-quality flags. DMA covers only 2025-02-27 onward and the Danish
    straits: behav_dma_days_* is the number of sampled days in the window (0 means 'not observable')."""
    if quality.empty:
        return grid[["imo", "as_of"]].copy()
    q = quality.assign(day=pd.to_datetime(quality["day"]))
    all_days = pd.DataFrame({"day": sorted(q["day"].unique())})
    con = duckdb.connect()
    con.register("q", q)
    con.register("days", all_days)
    con.register("g", grid[["imo", "as_of"]].assign(as_of=pd.to_datetime(grid["as_of"])))
    parts, cov = [], []
    for w in windows:
        cov.append(f"count(*) FILTER (WHERE day >= as_of - INTERVAL {w} DAY) AS behav_dma_days_{w}d")
        parts.append(f"""
          count(*) FILTER (WHERE d <= {w}) AS behav_dma_days_seen_{w}d,
          count(*) FILTER (WHERE d <= {w} AND imo_mismatch) AS behav_dma_imo_mismatch_days_{w}d,
          count(*) FILTER (WHERE d <= {w} AND multi_name) AS behav_dma_multi_name_days_{w}d""")
    # sampled days are observable the day after (DMA_LAG)
    return con.execute(f"""
        WITH c AS (SELECT g.imo, g.as_of, {",".join(cov)} FROM g LEFT JOIN days
                   ON days.day < g.as_of - INTERVAL 1 DAY AND days.day >= g.as_of - INTERVAL {max(windows)} DAY
                   GROUP BY g.imo, g.as_of),
             s AS (SELECT g.imo, g.as_of, {",".join(parts)} FROM g LEFT JOIN (
                     SELECT g.imo, g.as_of, q.imo_mismatch, q.multi_name, date_diff('day', q.day, g.as_of) AS d
                     FROM g JOIN q ON q.imo = g.imo AND q.day < g.as_of - INTERVAL 1 DAY
                                  AND q.day >= g.as_of - INTERVAL {max(windows)} DAY) x USING (imo, as_of)
                   GROUP BY g.imo, g.as_of)
        SELECT * FROM c JOIN s USING (imo, as_of)
    """).df()


def behav_features(events, presence, quality, first_designation, grid) -> pd.DataFrame:
    out = event_features(events, grid, first_designation)
    out = out.merge(presence_features(presence, grid), on=["imo", "as_of"], how="left")
    out = out.merge(dma_features(quality, grid), on=["imo", "as_of"], how="left")
    return out.sort_values(["as_of", "imo"], ignore_index=True)  # DuckDB GROUP BY order is arbitrary
