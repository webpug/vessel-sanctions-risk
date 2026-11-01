import json

import pandas as pd

from vrisk.build import events as E
from vrisk.features import behav as B


def ts(s):
    return pd.Timestamp(s, tz="UTC")


def _loiter(imo, start, end, lat, lon, port_km=50.0, zone=None):
    return {"imo": imo, "event_id": f"{imo}-{start}", "start_ts": ts(start), "end_ts": ts(end), "lat": lat,
            "lon": lon, "port_km": port_km, "zone_id": zone}


def test_coloitering_pairs_only_close_overlapping_offshore_loiters():
    lo = pd.DataFrame([
        _loiter(1, "2024-01-01 00:00", "2024-01-02 00:00", 36.500, 22.800, zone="STS_LACONIAN"),
        _loiter(2, "2024-01-01 12:00", "2024-01-03 00:00", 36.505, 22.805),  # ~0.7 km, 12 h overlap
        _loiter(3, "2024-01-01 00:00", "2024-01-02 00:00", 36.600, 22.800),  # 11 km away
        _loiter(4, "2024-01-01 23:00", "2024-01-03 00:00", 36.501, 22.801),  # 1 h overlap with imo 1 only
        _loiter(5, "2024-01-01 00:00", "2024-01-02 00:00", 36.502, 22.802, port_km=1.0),  # port anchorage
    ])
    co = E.coloitering(lo)
    pairs = set(zip(co["imo"], co["partner_imo"]))
    assert (1, 2) in pairs and (2, 1) in pairs  # one row per vessel
    assert not any(3 in p or 5 in p for p in pairs)
    assert (1, 4) not in pairs and (2, 4) in pairs  # 2 and 4 overlap a full day
    assert co.loc[(co["imo"] == 1) & (co["partner_imo"] == 2), "zone_id"].iloc[0] == "STS_LACONIAN"
    assert (co["observed_at"] == co["end_ts"] + E.GFW_LAG).all()


def test_attach_imo_uses_identity_period():
    ids = pd.DataFrame({"vessel_id": ["v", "v"], "imo": [111, 222],
                        "valid_from": [ts("2020-01-01"), ts("2024-01-01")],
                        "valid_to": [ts("2023-12-31"), ts("2026-01-01")]})
    ev = pd.DataFrame({"vessel_id": ["v", "v"], "start_ts": [ts("2022-05-01"), ts("2025-05-01")]})
    assert E.attach_imo(ev, ids)["imo"].tolist() == [111, 222]


def _events():
    rows = [  # (imo, type, source, start, end, zone, program, partner, detail)
        (1, "loiter", "gfw", "2024-05-01", "2024-05-02", "STS_KERCH", None, None, None),
        (1, "loiter", "gfw", "2024-06-25", "2024-06-29", None, None, None, None),  # observed 07-03 > t
        (1, "loiter", "gfw", "2023-06-01", "2023-06-02", None, None, None, None),  # older than 365 d
        (1, "port_visit", "gfw", "2024-03-01", "2024-03-03", None, "russia", None, None),
        (1, "encounter", "derived_coloiter", "2024-04-01", "2024-04-02", "STS_KERCH", None, 2, None),
        (1, "encounter", "derived_coloiter", "2024-04-05", "2024-04-06", None, None, 3, None),
        (1, "strait_transit", "dma", "2024-05-10", "2024-05-11", "DK_GREAT_BELT", None, None,
         json.dumps({"laden": True, "northbound": True})),
    ]
    df = pd.DataFrame(rows, columns=["imo", "event_type", "source", "start_ts", "end_ts", "zone_id",
                                     "port_program", "partner_imo", "detail"])
    for c in ("start_ts", "end_ts"):
        df[c] = pd.to_datetime(df[c]).dt.tz_localize("UTC")
    df["duration_h"] = (df["end_ts"] - df["start_ts"]).dt.total_seconds() / 3600
    df["observed_at"] = df["end_ts"] + E.GFW_LAG
    df["partner_imo"] = df["partner_imo"].astype("Int64")
    return df


def test_event_features_respect_window_and_observation_lag():
    fd = pd.DataFrame({"imo": [2, 3], "first_listed_date": pd.to_datetime(["2024-02-01", "2024-09-01"])})
    grid = pd.DataFrame({"imo": [1], "as_of": [pd.Timestamp("2024-07-01")]})
    f = B.event_features(_events(), grid, fd).iloc[0]
    assert f["behav_n_loitering_365d"] == 1  # late-observed and >365 d events excluded
    assert f["behav_n_loitering_in_sts_zone_90d"] == 1
    assert f["behav_n_port_visits_russia_90d"] == 0 and f["behav_n_port_visits_russia_180d"] == 1
    assert f["behav_n_encounters_365d"] == 2 and f["behav_n_encounters_in_sts_zone_365d"] == 1
    assert f["behav_share_partners_already_designated_365d"] == 0.5  # partner 3 is listed only in Sept
    assert f["behav_n_laden_outbound_transits_90d"] == 1 and f["behav_share_transits_laden_90d"] == 1.0


def test_event_features_zero_for_vessel_without_events():
    fd = pd.DataFrame({"imo": [], "first_listed_date": pd.to_datetime([])})
    grid = pd.DataFrame({"imo": [9], "as_of": [pd.Timestamp("2024-07-01")]})
    f = B.event_features(_events(), grid, fd).iloc[0]
    assert f["behav_n_loitering_365d"] == 0 and pd.isna(f["behav_share_partners_already_designated_365d"])


def test_presence_uses_only_observable_months_and_ignores_months_before_first_seen():
    pres = pd.DataFrame({"imo": [1, 1, 1], "month": pd.to_datetime(["2024-01-01", "2024-02-01", "2024-04-01"]),
                         "ais_hours": [700, 10, 700]})
    grid = pd.DataFrame({"imo": [1, 1], "as_of": pd.to_datetime(["2024-05-01", "2024-06-01"])})
    f = B.presence_features(pres, grid).set_index("as_of")
    # on 2024-05-01 the latest observable month is March (April is published early May + lag)
    may = f.loc["2024-05-01"]
    assert may["behav_n_ais_months_90d"] == 3  # Jan, Feb, Mar (Mar has no row -> 0 h)
    assert may["behav_n_dark_months_90d"] == 2 and may["behav_ais_hours_90d"] == 710
    assert f.loc["2024-06-01", "behav_ais_hours_90d"] == 10 + 0 + 700  # Feb, Mar, Apr


def test_dma_events_split_transits_from_anchorage_stays():
    t0 = pd.Timestamp("2025-06-01 00:00", tz="UTC")
    rows = [(1, t0 + pd.Timedelta(minutes=10 * k), 55.2 + 0.05 * k, 11.0, 12.0, 14.5) for k in range(10)]  # Great Belt
    rows += [(1, t0 + pd.Timedelta(days=3, minutes=10 * k), 57.7, 10.6, 0.2, 9.0) for k in range(40)]  # Skagen
    pos = pd.DataFrame(rows, columns=["imo", "ts", "lat", "lon", "sog", "draught"])
    ev = E.dma_events(pos).set_index("event_type")
    tr = json.loads(ev.loc["strait_transit", "detail"])
    assert ev.loc["strait_transit", "zone_id"] == "DK_GREAT_BELT" and tr["laden"] and tr["northbound"]
    assert ev.loc["loiter", "zone_id"] == "DK_SKAGEN" and json.loads(ev.loc["loiter", "detail"])["laden"] is False
