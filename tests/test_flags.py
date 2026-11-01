import pandas as pd

from vrisk.build import flags as F

WGB_TEXT = """RANK FLAG INSPECTIONS
WHITE LIST
1 Denmark 1,143 6 95 65 -1.98
2 Hong Kong (China) 1,617 34 131 96 -1.41
WHITE LIST
GREY LIST
3 Korea, Republic of 75 3 9 1 0.23
GREY LIST
BLACK LIST
4 Tanzania, United Republic of 125 14 14
Medium
1.01
5 Moldova, Republic of 229 38 23 2.92
BLACK LIST
Recognized Organization
1 American Bureau of Shipping ABS 5,633 2 130 95 -1.94
"""


def test_parse_wgb_categories_and_names():
    df = F.parse_wgb(WGB_TEXT, 2021)
    assert df["category"].tolist() == ["white", "white", "grey", "black", "black"]
    assert df["inspections"].iloc[0] == 1143
    assert df["flag_name"].map(F.to_iso3).tolist() == ["DNK", "HKG", "KOR", "TZA", "MDA"]


def test_to_iso3_handles_paris_mou_spellings():
    assert F.to_iso3("Cayman Islands (UK)") == "CYM"
    assert F.to_iso3("Gibraltar, UK") == "GIB"
    assert F.to_iso3("Türkiye") == "TUR"
    assert F.normalize_flag("NIS") == "NOR"


def _flag_risk():
    flags = pd.DataFrame({"flag_iso3": ["PAN", "MWI"], "itf_foc": ["Y", "N"], "imo_joined_year": [1958, 1989],
                          "landlocked": ["N", "Y"]})
    wgb = pd.DataFrame({"flag_iso3": ["PAN", "PAN"], "valid_from": pd.to_datetime(["2023-07-01", "2024-07-01"]),
                        "category": ["grey", "white"], "rank": [46, 36]})
    fraud = pd.DataFrame({"flag_iso3": ["MWI"], "first_public_report": ["2025-06-19"],
                          "scope": ["no_international_registry"]})
    return F.flag_risk(flags, wgb, fraud, start="2023-01-01", end="2026-01-01")


def test_paris_list_switches_only_when_valid():
    fr = _flag_risk()
    assert pd.isna(F.flag_risk_as_of(fr, "2023-06-15").loc["PAN", "paris_mou"])  # no list loaded yet
    assert F.flag_risk_as_of(fr, "2024-06-30").loc["PAN", "paris_mou"] == "grey"
    assert F.flag_risk_as_of(fr, "2024-07-01").loc["PAN", "paris_mou"] == "white"
    assert F.flag_risk_as_of(fr, "2024-07-01").loc["MWI", "paris_mou"] == "not_listed"


def test_false_flag_not_known_before_public_report():
    fr = _flag_risk()
    assert not F.flag_risk_as_of(fr, "2025-06-18").loc["MWI", "false_flag_known"]
    assert pd.isna(F.flag_risk_as_of(fr, "2025-06-18").loc["MWI", "false_flag_scope"])
    assert F.flag_risk_as_of(fr, "2025-07-01").loc["MWI", "false_flag_known"]


def test_registry_consistency():
    ts = lambda s: pd.Timestamp(s, tz="UTC")  # noqa: E731
    vi = pd.DataFrame([
        (1, "flag", "MWI", ts("2025-01-01"), None, "gfw_ais"),
        (1, "flag", "PAN", ts("2020-01-01"), None, "gfw_registry"),
        (2, "flag", "NIS", ts("2020-01-01"), None, "gfw_ais"),
        (2, "flag", "NOR", ts("2020-01-01"), None, "gfw_registry"),
        (3, "flag", "LBR", ts("2020-01-01"), None, "gfw_ais"),
    ], columns=["imo", "attr", "value", "valid_from", "valid_to", "source"])
    vi["valid_to"] = pd.to_datetime(vi["valid_to"], utc=True)
    rc = F.registry_consistency(vi, "2025-06-01")
    assert rc.loc[1, "registry_inconsistent"]
    assert not rc.loc[2, "registry_inconsistent"]  # second registry is not a mismatch
    assert pd.isna(rc.loc[3, "registry_inconsistent"])  # no registry flag: unknown, not consistent
    before = F.registry_consistency(vi, "2024-06-01")  # the MWI AIS flag is not visible yet
    assert pd.isna(before.loc[1, "ais_flag"]) and pd.isna(before.loc[1, "registry_inconsistent"])
