"""Phase 3: company_links (imo, company_id, company_name, jurisdiction, role, valid_from, valid_to, source, pit_risk).

Sources and point-in-time treatment:
- gfw_registry  registered_owner from GFW registryOwners. Dates come from the MMSI transmission window; GFW keeps
                essentially one (latest) owner per hull, so this is not an owner history. pit_risk medium.
- os_ua         owner / commercial manager / ISM ("security") manager from the Ukraine War & Sanctions portal via
                the OpenSanctions statements export, with the relation's startDate. The change is a real-world
                registry event that was observable then; our copy was published later. pit_risk medium.
- os_psc        ISM company ("Company") and classification society seen at a dated PSC detention or inspection.
                valid_from = observation date + publication lag. pit_risk low.
- os_sanctions  OFAC/UK sanctions ownership links (owner → vessel). Known from the owner's or vessel's listing; dated
                by statement first_seen, which is censored at dataset re-keys. pit_risk high; used only for the graph.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from vrisk.build.labels import normalize_imo
from vrisk.cache import find_cached
from vrisk.config import PROCESSED

REL_DATASETS = ("ua_war_sanctions", "us_ofac_sdn", "gb_fcdo_sanctions")
ROLE_MAP = {
    "owner": "registered_owner", "commerce manager": "commercial_manager", "security manager": "ism_manager",
    "Company": "ism_manager", "Classification society": "class_society",
    "Related Recognised Organization": "recognised_org", "P&I Club": "pi_club",
    "Property in the interest of": "beneficial_owner", "Owned or Controlled By": "beneficial_owner",
    "Owns, controls, or operates": "beneficial_owner",
}
PIT_RISK = {"gfw_registry": "medium", "os_ua": "medium", "os_psc": "low", "os_sanctions": "high"}


def extract_relations(statements_csv: Path, out_dir: Path = PROCESSED) -> Path:
    """Vessel relations + party names/jurisdictions for the sanctions/UA datasets, cached as parquet."""
    out = out_dir / "os_relation_statements.parquet"
    ds = ",".join(f"'{d}'" for d in REL_DATASETS)
    con = duckdb.connect()
    con.execute(f"""
        CREATE TABLE s AS SELECT canonical_id, prop, "schema" AS ftm_schema, value, dataset, first_seen
        FROM read_csv_auto('{statements_csv}', header=true, all_varchar=true) WHERE dataset IN ({ds})""")
    con.execute(f"""
        COPY (SELECT * FROM s WHERE ftm_schema IN ('Vessel','Ownership','UnknownLink','Directorship')
              OR (ftm_schema IN ('Company','Organization','LegalEntity','Person')
                  AND prop IN ('name','jurisdiction','country','mainCountry','address','incorporationDate','imoNumber')))
        TO '{out}' (FORMAT parquet)""")
    return out


def _relations(st: pd.DataFrame) -> pd.DataFrame:
    imo_by_id = (st[(st.ftm_schema == "Vessel") & (st.prop == "imoNumber")]
                 .assign(imo=lambda d: d["value"].map(normalize_imo)).dropna(subset=["imo"])
                 .groupby("canonical_id")["imo"].first().astype(int))
    names = st[st.prop == "name"].groupby("canonical_id")["value"].first()
    juris = (st[st.prop.isin(["jurisdiction", "country", "mainCountry"])
                & st.ftm_schema.isin(["Company", "Organization", "LegalEntity"])]
             .groupby("canonical_id")["value"].first())
    out = []
    for schema, vessel_prop, party_prop in (("Ownership", "asset", "owner"), ("UnknownLink", "object", "subject")):
        r = st[st.ftm_schema == schema]
        piv = r.pivot_table(index=["canonical_id", "dataset"], columns="prop", values="value",
                            aggfunc="first").reset_index()
        fs = r[r.prop == vessel_prop].groupby(["canonical_id", "dataset"])["first_seen"].min().rename("first_seen")
        piv = piv.join(fs, on=["canonical_id", "dataset"])
        piv = piv[piv.get(vessel_prop).isin(imo_by_id.index)]
        for c in ("role", "startDate", "endDate"):
            if c not in piv:
                piv[c] = None
        out.append(pd.DataFrame({
            "imo": piv[vessel_prop].map(imo_by_id), "company_id": piv[party_prop],
            "company_name": piv[party_prop].map(names), "jurisdiction": piv[party_prop].map(juris),
            "raw_role": piv["role"].fillna("owner" if schema == "Ownership" else "unknown"),
            "start_date": piv["startDate"], "end_date": piv["endDate"], "first_seen": piv["first_seen"],
            "dataset": piv["dataset"],
        }))
    return pd.concat(out, ignore_index=True)


def _date(s: pd.Series) -> pd.Series:
    """Partial dates ('2003', '2024-11') resolve to the first day of the period."""
    def fix(x):
        if not isinstance(x, str) or not x:
            return None
        x = x[:10]
        return x if len(x) == 10 else (x + "-01" if len(x) == 7 else x + "-01-01")
    return pd.to_datetime(s.map(fix), errors="coerce", utc=True)


def build(out_dir: Path = PROCESSED) -> pd.DataFrame:
    rel_path = out_dir / "os_relation_statements.parquet"
    if not rel_path.exists():
        extract_relations(find_cached("opensanctions", "default.statements.csv"), out_dir)
    rel = _relations(pd.read_parquet(rel_path))
    rel["role"] = rel["raw_role"].map(ROLE_MAP).fillna("other_" + rel["raw_role"].str.lower().str.replace(" ", "_"))
    ua = rel[rel["dataset"] == "ua_war_sanctions"]
    sanc = rel[rel["dataset"] != "ua_war_sanctions"]
    frames = [
        pd.DataFrame({"imo": ua["imo"], "company_id": ua["company_id"], "company_name": ua["company_name"],
                      "jurisdiction": ua["jurisdiction"], "role": ua["role"], "valid_from": _date(ua["start_date"]),
                      "valid_to": _date(ua["end_date"]), "source": "os_ua"}),
        pd.DataFrame({"imo": sanc["imo"], "company_id": sanc["company_id"], "company_name": sanc["company_name"],
                      "jurisdiction": sanc["jurisdiction"], "role": "beneficial_owner",
                      "valid_from": pd.to_datetime(sanc["first_seen"], utc=True, errors="coerce"),
                      "valid_to": pd.NaT, "source": "os_sanctions"}),
    ]
    links = pd.read_parquet(out_dir / "psc_links.parquet")
    links = links[links["role"].isin(["Company", "Classification society", "Related Recognised Organization"])]
    frames.append(pd.DataFrame({
        "imo": links["imo"], "company_id": links["party_id"], "company_name": links["party_name"],
        "jurisdiction": links["party_jurisdiction"], "role": links["role"].map(ROLE_MAP),
        "valid_from": pd.to_datetime(links["known_from"], utc=True), "valid_to": pd.NaT, "source": "os_psc"}))
    vi = pd.read_parquet(out_dir / "vessel_identity.parquet")
    own = vi[vi["attr"] == "owner"]
    frames.append(pd.DataFrame({
        "imo": own["imo"], "company_id": "gfw:" + own["value"], "company_name": own["value"],
        "jurisdiction": own["jurisdiction"], "role": "registered_owner", "valid_from": own["valid_from"],
        "valid_to": own["valid_to"], "source": "gfw_registry"}))
    cl = pd.concat(frames, ignore_index=True).dropna(subset=["imo", "company_id"])
    cl["imo"] = cl["imo"].astype(int)
    cl["pit_risk"] = cl["source"].map(PIT_RISK)
    vessels = pd.read_parquet(out_dir / "vessels.parquet")
    cl = cl[cl["imo"].isin(vessels["imo"])].drop_duplicates()
    cl.to_parquet(out_dir / "company_links.parquet", index=False)
    return cl
