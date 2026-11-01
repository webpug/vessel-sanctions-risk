from datetime import date

from vrisk.ingest.ofac_changes import first_added, parse_changes

SAMPLE = """
01/05/23:

The following [IRAN] entries have been added to OFAC's SDN List:

TANKER ONE Crude Oil Tanker Panama flag; Vessel Registration
Identification IMO 9253325 (vessel) [IRAN].

The following [SDGT] entries have been removed:

OLD SHIP Vessel Registration Identification IMO 9546722 (vessel) [SDGT].

02/10/23:

The following [RUSSIA-EO14024] entries have been added to OFAC's
SDN List:

TANKER ONE Vessel Registration Identification IMO 9253325 (vessel) [RUSSIA-EO14024].
"""


def test_parse_changes_sections_and_dates():
    df = parse_changes(SAMPLE)
    added = df[df.action == "added"]
    assert set(added.imo) == {9253325}
    assert df[df.action == "removed"].imo.tolist() == [9546722]
    assert first_added(df)[9253325] == date(2023, 1, 5)
    assert set(added.program) == {"IRAN", "RUSSIA-EO14024"}


PDF_SAMPLE = """
• 01/10/25
The following [RUSSIA-EO14024] entries have been added
to OFAC's SDN List:
NURKEZ Crude Oil Tanker Panama flag; Vessel Registration Identification IMO
9253325; MMSI 352002470 (vessel) [RUSSIA-EO14024].
"""


def test_parse_changes_pdf_layout():
    df = parse_changes(PDF_SAMPLE)
    assert df.to_dict("records")[0] == {"imo": 9253325, "action": "added", "action_date": date(2025, 1, 10),
                                        "program": "RUSSIA-EO14024"}
