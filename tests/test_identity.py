import json

import pandas as pd

from vrisk.build import identity as idn


def ts(s):
    return pd.Timestamp(s, tz="UTC")


def _ident():
    return pd.DataFrame([
        # AIS identity changes MMSI/flag/name in 2024-06
        {"imo": 1, "source": "self", "ssvid": "636000001", "flag": "LBR", "shipname": "GOLD SUN", "callsign": "D5A",
         "valid_from": ts("2020-01-01"), "valid_to": ts("2024-05-31"), "owners_json": None},
        {"imo": 1, "source": "self", "ssvid": "352000001", "flag": "PAN", "shipname": "NURKEZ", "callsign": "3E1",
         "valid_from": ts("2024-06-15"), "valid_to": ts("2026-09-01"), "owners_json": None},
        {"imo": 1, "source": "registry", "ssvid": "352000001", "flag": "PAN", "shipname": "NURKEZ", "callsign": None,
         "valid_from": ts("2024-06-15"), "valid_to": ts("2026-09-01"),
         "owners_json": json.dumps([{"name": "Shell Co A", "flag": "ARE", "dateFrom": "2024-06-15T00:00:00Z",
                                     "dateTo": "2026-09-01T00:00:00Z"},
                                    {"name": "Old Owner", "flag": "GRC", "dateFrom": "2020-01-01T00:00:00Z",
                                     "dateTo": "2024-05-31T00:00:00Z"}])},
    ])


def test_from_gfw_builds_attrs_and_owner_jurisdiction():
    vi = idn.from_gfw(_ident())
    owners = vi[vi.attr == "owner"].set_index("value")
    assert owners.loc["SHELL CO A", "jurisdiction"] == "ARE"
    assert set(vi.attr) == {"mmsi", "flag", "name", "callsign", "owner"}
    assert not ((vi.source == "gfw_registry") & (vi.attr == "mmsi")).any()
    assert set(vi.pit_risk) <= {"low", "medium"}


def test_value_as_of_respects_time():
    vi = idn.from_gfw(_ident())
    assert idn.value_as_of(vi, "2023-01-01", "flag", ("gfw_ais",))[1] == "LBR"
    assert idn.value_as_of(vi, "2025-01-01", "flag", ("gfw_ais",))[1] == "PAN"
    assert 1 not in idn.value_as_of(vi, "2024-06-01", "flag", ("gfw_ais",))  # gap between periods
    assert idn.value_as_of(vi, "2023-01-01", "owner")[1] == "OLD OWNER"


def test_changes_in_window_never_sees_the_future():
    vi = idn.from_gfw(_ident())
    # before the switch: no change visible, even though it happens later
    assert idn.changes_in_window(vi, "2024-06-01", "flag", 365, ("gfw_ais",)).get(1, 0) == 0
    # after the switch: one change within 365 days, none within 30 days of 2025-06-01
    assert idn.changes_in_window(vi, "2024-12-01", "flag", 365, ("gfw_ais",))[1] == 1
    assert idn.changes_in_window(vi, "2025-06-01", "flag", 30, ("gfw_ais",)).get(1, 0) == 0
    assert idn.changes_in_window(vi, "2024-12-01", "owner", 365)[1] == 1


def test_first_value_is_not_a_change():
    vi = idn.from_gfw(_ident())
    assert idn.changes_in_window(vi, "2020-06-01", "name", 365, ("gfw_ais",)).get(1, 0) == 0
