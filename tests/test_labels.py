from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from vrisk.build import labels as lb

FIX = Path(__file__).parent / "fixtures"


def test_normalize_imo_checks_digit():
    assert lb.normalize_imo("IMO9253325") == 9253325
    assert lb.normalize_imo("9253325") == 9253325
    assert lb.normalize_imo("IMO9253326") is None  # bad check digit
    assert lb.normalize_imo("123") is None
    assert lb.normalize_imo(None) is None


@pytest.mark.parametrize("types,expected", [
    (["Crude Oil Tanker"], "crude"),
    (["Chemical/Oil Products Tanker"], "chem_product"),
    (["Oil Tanker", "Oil tanker"], "product"),
    (["LNG Tanker"], "non_tanker"),
    (["General Cargo"], "non_tanker"),
    ([], "unknown"),
    (["pétrolier"], "product"),
])
def test_tanker_category(types, expected):
    assert lb.tanker_category(types) == expected


def test_vessel_imo_falls_back_to_notes():
    assert lb.vessel_imo({"notes": ["IMO number: 9253325", "other"]}) == 9253325
    assert lb.vessel_imo({"notes": ["IMO number: 9253326"]}) is None  # bad check digit
    assert lb.vessel_imo({"imoNumber": ["IMO9546722"], "notes": ["IMO 9253325"]}) == 9546722


def test_program_group_uses_press_title_for_sdgt():
    assert lb.program_group(["US-RUSHAR"]) == "russia"
    assert lb.program_group(["US-TERR"], ["Treasury Targets Houthi Oil Smuggling"]) == "iran"
    assert lb.program_group(["US-TERR"], ["Unrelated"]) == "other"


def test_bulk_load_floor_ignores_isolated_early_record():
    days = [date(2025, 10, 16)] + [date(2026, 6, 9)] * 50 + [date(2026, 8, 1)] * 3
    assert lb.bulk_load_floor(days) == date(2026, 6, 9)


@pytest.fixture
def tables(tmp_path):
    (tmp_path / "ofac_changes.parquet").parent.mkdir(exist_ok=True)
    pd.DataFrame([{"imo": 9486910, "action": "added", "action_date": date(2023, 3, 1), "program": "VENEZUELA"}]) \
        .to_parquet(tmp_path / "ofac_changes.parquet")
    return lb.build(out_dir=tmp_path, raw_root=FIX)


def test_date_precedence(tables):
    L = tables["listings"].set_index(["imo", "authority"])
    assert L.loc[(9253325, "OFAC"), "date_source"] == "press_release"
    assert L.loc[(9253325, "OFAC"), "listing_date"] == date(2023, 2, 9)
    assert L.loc[(9546722, "OFAC"), "date_source"] == "first_seen"
    assert L.loc[(9486910, "OFAC"), "date_source"] == "ofac_changes"
    assert L.loc[(9253325, "UK"), "listing_date"] == date(2024, 12, 17)


def test_first_designation_takes_earliest_label_authority(tables):
    fd = tables["first_designation"].set_index("imo")
    assert fd.loc[9253325, "first_listed_date"] == date(2023, 2, 9)
    assert fd.loc[9253325, "first_authority"] == "OFAC"
    assert fd.loc[9253325, "authorities"] == "OFAC,UK"


def test_records_without_valid_imo_are_counted_not_dropped(tables):
    assert len(tables["labels_no_imo"]) == 2  # bad checksum + no IMO


def test_listings_as_of_is_point_in_time(tables):
    L = tables["listings"]
    before = lb.listings_as_of(L, date(2023, 2, 8))
    on = lb.listings_as_of(L, date(2023, 2, 9))
    assert 9253325 not in set(before["imo"])
    assert 9253325 in set(on["imo"])
    # UK listing of the same hull is not visible until its own date
    assert not ((on["imo"] == 9253325) & (on["authority"] == "UK")).any()


def test_left_censored_rows_visible_only_after_floor():
    L = pd.DataFrame([{"imo": 1, "authority": "OFAC", "listing_date": None, "listed_before": date(2023, 4, 20)}])
    assert lb.listings_as_of(L, date(2023, 4, 19)).empty
    assert len(lb.listings_as_of(L, date(2023, 4, 20))) == 1


def test_wayback_capture_dates_ua_listing(tmp_path):
    import json
    raw = tmp_path / "raw" / "opensanctions" / "2026-10-18"
    raw.mkdir(parents=True)
    bulk = "2026-06-09T00:00:00"
    ents = [{"id": f"pad{i}", "schema": "Vessel", "referents": [], "first_seen": bulk,
             "properties": {"imoNumber": [], "type": ["Tug"]}} for i in range(4)]
    ents += [{"id": "ua1", "schema": "Vessel", "referents": [], "first_seen": bulk,
              "properties": {"imoNumber": ["IMO9253325"], "type": ["Crude Oil Tanker"]}},
             {"id": "s1", "schema": "Sanction", "referents": [], "first_seen": bulk,
              "properties": {"entity": ["ua1"], "programId": ["UA-WS-MARE"],
                             "programUrl": ["https://war-sanctions.gur.gov.ua/en/transport/ships/42"]}}]
    (raw / "ua_war_sanctions.entities.ftm.json").write_text("\n".join(json.dumps(e) for e in ents))
    out = tmp_path / "processed"
    out.mkdir()
    pd.DataFrame([{"section": "ships", "page_id": 42, "first_capture": date(2025, 2, 14)}]) \
        .to_parquet(out / "ua_wayback_first_capture.parquet")
    L = lb.build(out_dir=out, raw_root=tmp_path / "raw")["listings"]
    row = L[L.authority == "UA"].iloc[0]
    assert (row.listing_date, row.date_source) == (date(2025, 2, 14), "wayback_capture")
