"""Phase 3: flag reference tables, the point-in-time flag_risk table, and per-vessel registry consistency.

Reference tables (data/reference, committed with citations):
- flags.csv               one row per flag (ISO3): ITF flag-of-convenience status (current list only, no history),
                          IMO membership year, landlocked.
- paris_mou_wgb.csv       Paris MoU White/Grey/Black list per list year, with the date each list took effect.
- false_flag_reports.csv  hand-curated: the first dated public report that a flag's registry was fraudulent or
                          misused (IMO LEG documents, IMO circulars, flag-State notices reported in the press).

PIT rules:
- A Paris MoU list is visible from its valid_from (1 July after the inspection years it covers).
- A false-flag report is visible from first_public_report.
- ITF FOC status has no history, so it is applied as-is: pit_risk medium (the list changes rarely).
- IMO membership is visible from 1 January of the joining year.

Registry consistency: GFW derives the AIS flag from the MMSI's MID, so "AIS flag vs MID" is the same check. What we
can test is the AIS (MID) flag against the GFW registry flag current at t; a mismatch is `registry_inconsistent`.
"""

from __future__ import annotations

import html as htmllib
import re
from pathlib import Path

import pandas as pd
import pycountry

from vrisk.cache import find_cached
from vrisk.config import PROCESSED, REFERENCE

# Second/international registries GFW reports with their own codes.
REGISTRY_ALIASES = {"DIS": "DNK", "NIS": "NOR"}
NAME_OVERRIDES = {
    "turkey": "TUR", "türkiye": "TUR", "tiirkiye": "TUR", "viet nam": "VNM", "korea, republic of": "KOR",
    "republic of korea": "KOR", "iran, islamic republic of": "IRN", "iran (islamic republic of)": "IRN",
    "moldova, republic of": "MDA", "republic of moldova": "MDA", "tanzania, united republic of": "TZA",
    "united republic of tanzania": "TZA", "russian federation": "RUS", "hong kong (china)": "HKG",
    "hong kong, china": "HKG", "macao, china": "MAC", "faroes": "FRO", "faroe islands": "FRO",
    "curacao": "CUW", "saint kitts and nevis": "KNA", "saint vincent and the grenadines": "VCT",
    "bolivia (plurinational state of)": "BOL", "venezuela (bolivarian republic of)": "VEN",
    "democratic people's republic of korea": "PRK", "democratic republic of the congo": "COD",
    "congo": "COG", "côte d'ivoire": "CIV", "cabo verde": "CPV", "naoero": "NRU", "nauru": "NRU",
    "netherlands (kingdom of the)": "NLD", "syrian arab republic": "SYR", "czechia": "CZE",
    "united kingdom of great britain and northern ireland": "GBR", "united states of america": "USA",
    "micronesia (federated states of)": "FSM", "eswatini": "SWZ", "sierraleone": "SLE",
}
LANDLOCKED = set("""AFG AND ARM AUT AZE BDI BFA BLR BOL BTN BWA CAF CHE CZE ETH HUN KAZ KGZ LAO LIE LSO LUX MDA MKD
MLI MNG MWI NER NPL PRY RWA SMR SRB SSD SVK SWZ TCD TJK TKM UGA UZB VAT ZMB ZWE""".split())

# Paris MoU WGB lists: list year -> (cached text file, date the list took effect, source URL)
WGB_SOURCES = {
    2021: ("wgb_2021_lists.pdf.txt", "2022-07-01",
           "https://maritimecyprus.com/wp-content/uploads/2022/06/Paris-MOU-2021-Performance-Lists.pdf"),
    2022: ("wgb_2022.pdf.txt", "2023-07-01",
           "https://www.deutsche-flagge.de/de/redaktion/dokumente/dokumente-sonstige/jahresberichte-des-paris-mou/"
           "paris-mou-annual-report-2022.pdf"),
    2023: (None, "2024-07-01",
           "https://parismou.org/system/files/2024-06/Press%20Release%20%20-%20Paris%20MoU%20Performance%20Lists%20-"
           "%2017%20June%202024.pdf (annex is an image; transcribed by hand, rank order)"),
    2024: ("wgb_2024.pdf.txt", "2025-07-01",
           "https://safety4sea.com/wp-content/uploads/2025/07/ParisMoU-WGB-Flag-performance-list-2024-2025_07.pdf"),
    2025: ("wgb_2025.pdf.txt", "2026-07-01", "https://parismou.org/download/paris-mou-wgb-flag-performance-list-2025/"),
}
# 2023 list (valid 2024-07-01 .. 2025-06-30). The annexed list is an image, so it is transcribed here in rank order.
WGB_2023 = {
    "white": ["Denmark", "Netherlands", "Norway", "Singapore", "Italy", "Finland", "Japan", "United Kingdom",
              "Ireland", "Bahamas", "France", "Cyprus", "Greece", "Hong Kong (China)", "Sweden", "China",
              "Cayman Islands", "Bermuda", "Luxembourg", "Malta", "Germany", "Portugal", "Marshall Islands",
              "Belgium", "United States", "Gibraltar", "Türkiye", "Estonia", "Faroe Islands", "Liberia", "Barbados",
              "Isle of Man", "Spain", "Lithuania", "Antigua and Barbuda", "Russian Federation", "Croatia",
              "Saudi Arabia", "Thailand", "Poland", "Canada", "Jersey"],
    "grey": ["Latvia", "Korea, Republic of", "Morocco", "Iran, Islamic Republic of",
             "Saint Vincent and the Grenadines", "India", "Lebanon", "Egypt", "Switzerland", "Philippines",
             "Bangladesh", "Cook Islands", "Panama", "Albania", "Tunisia", "Sierra Leone", "Saint Kitts and Nevis"],
    "black": ["Belize", "Palau", "Ukraine", "Algeria", "Togo", "Azerbaijan", "Vanuatu", "Comoros", "Viet Nam",
              "Moldova, Republic of", "Tanzania, United Republic of", "Cameroon"],
}
WGB_ROW = re.compile(r"^(\d{1,2})\s+(.+?)\s+([\d,]+)\s+(\d+)\s+(\d+)")
WGB_HEADER = re.compile(r"^(WHITE|GREY|BLACK) LIST\s*$")
ITF_CODES = {"de-gis": None, "fr-fis": None, "pt-mar": None}  # second registries: not separable in AIS


def to_iso3(name: str) -> str | None:
    n = re.sub(r"\s*\((uk|UK)\)|,\s*UK$", "", name.strip()).strip()
    if n.lower() in NAME_OVERRIDES:
        return NAME_OVERRIDES[n.lower()]
    try:
        return pycountry.countries.lookup(n).alpha_3
    except LookupError:
        try:
            return pycountry.countries.search_fuzzy(n)[0].alpha_3
        except LookupError:
            return None


def normalize_flag(code) -> str | None:
    """GFW flag code -> ISO3 country (second registries collapse to their state)."""
    if not isinstance(code, str) or not code:
        return None
    return REGISTRY_ALIASES.get(code.upper(), code.upper())


def parse_wgb(text: str, list_year: int) -> pd.DataFrame:
    rows, state = [], None
    for line in text.splitlines():
        line = line.strip()
        h = WGB_HEADER.match(line)
        if h:
            state = h.group(1).lower()
            continue
        m = WGB_ROW.match(line)
        if m and state:
            rows.append({"list_year": list_year, "rank": int(m.group(1)), "flag_name": m.group(2),
                         "inspections": int(m.group(3).replace(",", "")), "detentions": int(m.group(4)),
                         "category": state})
    df = pd.DataFrame(rows).drop_duplicates("rank")
    return df[df["rank"].diff().fillna(1).eq(1).cumprod().astype(bool)]  # stop at the first break in rank order


def wgb_table() -> pd.DataFrame:
    frames = []
    for year, (fname, valid_from, url) in WGB_SOURCES.items():
        if fname:
            df = parse_wgb(find_cached("parismou", fname).read_text(), year)
        else:
            names = [(c, n) for c in ("white", "grey", "black") for n in WGB_2023[c]]
            df = pd.DataFrame({"list_year": year, "rank": range(1, len(names) + 1),
                               "flag_name": [n for _, n in names], "category": [c for c, _ in names]})
        df["valid_from"] = pd.Timestamp(valid_from)
        df["source"] = url
        frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    out["flag_iso3"] = out["flag_name"].map(to_iso3)
    out["valid_to"] = out["list_year"].map(
        {y: pd.Timestamp(v[1]) + pd.DateOffset(years=1) - pd.Timedelta(days=1) for y, v in WGB_SOURCES.items()})
    # The latest list stays valid until the next one appears.
    out.loc[out["list_year"] == max(WGB_SOURCES), "valid_to"] = pd.NaT
    return out[["list_year", "valid_from", "valid_to", "rank", "flag_name", "flag_iso3", "category",
                "inspections", "detentions", "source"]]


def imo_members() -> pd.DataFrame:
    html = find_cached("imo", "memberstates.html").read_text(errors="ignore")
    cells = [htmllib.unescape(re.sub(r"<[^>]+>", " ", c)) for c in re.findall(r"<td[^>]*>(.*?)</td>", html, re.S)]
    cells = [re.sub(r"\s+", " ", c).strip() for c in cells]
    rows = []
    for name, year in zip(cells[::2], cells[1::2]):
        if year.isdigit() and name not in ("Country",):
            rows.append({"name": name, "joined_year": int(year)})
    df = pd.DataFrame(rows).drop_duplicates("name")
    df["member_type"] = df["name"].map(lambda n: "associate" if n in ("Faroes", "Hong Kong, China", "Macao, China")
                                       else "member")
    df["flag_iso3"] = df["name"].map(to_iso3)
    return df


def flags_reference(gfw_codes: set[str]) -> pd.DataFrame:
    """flags.csv: every flag seen in the universe + every listed flag, with ITF/IMO/landlocked attributes."""
    old = pd.read_csv(REFERENCE / "flags.csv", dtype=str)
    if "itf_foc" in old and "flag_code" in old:  # first migration from the ISO2 draft
        old = old[~old["flag_code"].isin(ITF_CODES)]
        old["flag_iso3"] = old["flag_code"].str.upper().map(
            lambda c: pycountry.countries.get(alpha_2=c).alpha_3 if pycountry.countries.get(alpha_2=c) else None)
    itf = old.set_index("flag_iso3")["itf_foc"].to_dict()
    members = imo_members().set_index("flag_iso3")
    codes = {normalize_flag(c) for c in gfw_codes} | set(members.index) | set(itf)
    codes |= set(pd.read_csv(REFERENCE / "false_flag_reports.csv")["flag_iso3"])
    rows = []
    for c in sorted(x for x in codes if x):
        country = pycountry.countries.get(alpha_3=c)
        rows.append({
            "flag_iso3": c, "flag_name": country.name if country else c,
            "itf_foc": itf.get(c, "N"),
            "imo_joined_year": members["joined_year"].get(c), "imo_member_type": members["member_type"].get(c),
            "landlocked": "Y" if c in LANDLOCKED else "N",
        })
    df = pd.DataFrame(rows)
    df["imo_joined_year"] = df["imo_joined_year"].astype("Int64")
    df["citation"] = ("itf_foc: https://www.itfseafarers.org/en/issues/flags-of-convenience/current-registries-listed"
                      "-focs (retrieved 2026-10-18; current list only); imo: https://www.imo.org/en/ourwork/ero/pages/"
                      "memberstates.aspx (retrieved 2026-10-31)")
    return df


def flag_risk(flags: pd.DataFrame, wgb: pd.DataFrame, fraud: pd.DataFrame,
              start: str = "2022-01-01", end: str = "2027-01-01") -> pd.DataFrame:
    """Monthly (flag, as_of) table of flag attributes known on as_of."""
    months = pd.date_range(start, end, freq="MS")
    grid = flags[["flag_iso3", "itf_foc", "imo_joined_year", "landlocked"]].merge(
        pd.DataFrame({"as_of": months}), how="cross")
    grid["imo_member"] = grid["imo_joined_year"].notna() & (grid["imo_joined_year"] <= grid["as_of"].dt.year)
    # Paris MoU: latest list with valid_from <= as_of.
    w = wgb.dropna(subset=["flag_iso3"]).sort_values("valid_from")
    lists = sorted(w["valid_from"].unique())
    grid["paris_list_from"] = pd.NaT
    for vf in lists:
        grid.loc[grid["as_of"] >= vf, "paris_list_from"] = vf
    grid = grid.merge(w[["flag_iso3", "valid_from", "category", "rank"]].rename(
        columns={"valid_from": "paris_list_from", "category": "paris_mou", "rank": "paris_rank"}),
        on=["flag_iso3", "paris_list_from"], how="left")
    grid["paris_mou"] = grid["paris_mou"].where(grid["paris_list_from"].isna() | grid["paris_mou"].notna(),
                                                "not_listed")
    f = fraud.assign(first_public_report=pd.to_datetime(fraud["first_public_report"]))
    grid = grid.merge(f[["flag_iso3", "first_public_report", "scope"]], on="flag_iso3", how="left")
    known = grid["first_public_report"].notna() & (grid["first_public_report"] <= grid["as_of"])
    grid["false_flag_known"] = known
    grid["false_flag_scope"] = grid["scope"].where(known)
    grid["pit_risk"] = "medium"  # ITF FOC is current-list-only
    return grid.drop(columns=["scope", "first_public_report", "imo_joined_year"])


def flag_risk_as_of(fr: pd.DataFrame, as_of) -> pd.DataFrame:
    t = pd.Timestamp(as_of)
    month = fr.loc[fr["as_of"] <= t, "as_of"].max()
    return fr[fr["as_of"] == month].set_index("flag_iso3")


def registry_consistency(identity: pd.DataFrame, as_of) -> pd.DataFrame:
    """imo -> AIS (MID) flag, registry flag and registry_inconsistent at as_of, from rows visible at as_of."""
    from vrisk.build.identity import value_as_of
    ais = value_as_of(identity, as_of, "flag", ("gfw_ais",)).rename("ais_flag")
    reg = value_as_of(identity, as_of, "flag", ("gfw_registry",)).rename("registry_flag")
    df = pd.concat([ais, reg], axis=1)
    both = df["ais_flag"].notna() & df["registry_flag"].notna()
    mismatch = both & (df["ais_flag"].map(normalize_flag) != df["registry_flag"].map(normalize_flag))
    df["registry_inconsistent"] = mismatch.astype("boolean").where(both, pd.NA)
    return df


def build(out_dir: Path = PROCESSED) -> dict[str, pd.DataFrame]:
    vi = pd.read_parquet(out_dir / "vessel_identity.parquet")
    codes = set(vi.loc[vi["attr"] == "flag", "value"])
    flags = flags_reference(codes)
    wgb = wgb_table()
    fraud = pd.read_csv(REFERENCE / "false_flag_reports.csv")
    flags.to_csv(REFERENCE / "flags.csv", index=False)
    wgb.to_csv(REFERENCE / "paris_mou_wgb.csv", index=False)
    imo_members().to_csv(REFERENCE / "imo_members.csv", index=False)
    fr = flag_risk(flags, wgb, fraud)
    fr.to_parquet(out_dir / "flag_risk.parquet", index=False)
    return {"flags": flags, "wgb": wgb, "flag_risk": fr}
