"""Phase 3: port state control (PSC) detentions and the vessel→company links observed at them.

Source: the OpenSanctions statements export (non-commercial). The per-dataset bulk files carry detentions, but the
enrichment-only inspection datasets (ext_*_psc) exist only in statements.
- psc: one row per detention (Tokyo MoU 2019+, Black Sea MoU 2019+, Abuja MoU 2015+), with the detention date and
  the grounds (deficiency codes). Only detentions are covered historically; ext_*_psc inspections start 2025-10.
- psc_links: (imo, party, role, observed_date) for ISM company, classification society, recognised organisation
  and P&I club at each dated PSC event. A link observed at a detention is a dated fact: pit_risk low, subject
  to the publication lag below.
- paris_banned: Paris MoU banning orders with start date.

PIT: detention lists are published with a lag, so every PSC fact is treated as known PUBLICATION_LAG_DAYS
after its date.
"""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pandas as pd

from vrisk.build.labels import normalize_imo
from vrisk.cache import find_cached
from vrisk.config import PROCESSED

PSC_DATASETS = {
    "tokyo_mou_detention": "tokyo", "black_sea_mou_detention": "black_sea", "abuja_mou_detention": "abuja",
    "ext_tokyo_mou_psc": "tokyo", "ext_black_sea_mou_psc": "black_sea", "ext_abuja_mou_psc": "abuja",
    "paris_mou_banned": "paris",
}
PUBLICATION_LAG_DAYS = 14
CODE_RE = re.compile(r"^(\d{5})\s*-\s*([^-]+?)\s*-")
CERT_PREFIXES = ("01",)          # 01xxx = certificates & documentation
ISM_PREFIXES = ("15",)           # 15xxx = ISM


def extract(statements_csv: Path, out_dir: Path = PROCESSED) -> Path:
    """Filter the multi-GB statements export once to PSC datasets and cache it as parquet."""
    out = out_dir / "os_psc_statements.parquet"
    ds = ",".join(f"'{d}'" for d in PSC_DATASETS)
    con = duckdb.connect()
    con.execute(f"""
        COPY (SELECT canonical_id, entity_id, prop, "schema" AS ftm_schema, value, dataset, first_seen
              FROM read_csv_auto('{statements_csv}', header=true, all_varchar=true)
              WHERE dataset IN ({ds}))
        TO '{out}' (FORMAT parquet)""")
    return out


def parse_reason(reason: str) -> tuple[str | None, str | None]:
    m = CODE_RE.match(reason or "")
    return (m.group(1), m.group(2).strip()) if m else (None, None)


def build(out_dir: Path = PROCESSED, statements: Path | None = None) -> dict[str, pd.DataFrame]:
    path = out_dir / "os_psc_statements.parquet"
    if not path.exists():
        src = statements or find_cached("opensanctions", "default.statements.csv")
        extract(src, out_dir)
    st = pd.read_parquet(path)

    imo_by_id = (st[(st.ftm_schema == "Vessel") & (st.prop == "imoNumber")]
                 .assign(imo=lambda d: d["value"].map(normalize_imo)).dropna(subset=["imo"])
                 .groupby("canonical_id")["imo"].first().astype(int))
    names = (st[(st.prop == "name") & st.ftm_schema.isin(["Company", "Organization", "LegalEntity", "Person"])]
             .groupby("canonical_id")["value"].first())
    jurisdiction = (st[st.prop.isin(["jurisdiction", "mainCountry", "country"])
                       & st.ftm_schema.isin(["Company", "Organization", "LegalEntity"])]
                    .groupby("canonical_id")["value"].first())

    # --- detentions (Sanction entities in the *_detention datasets)
    san = st[(st.ftm_schema == "Sanction") & st.dataset.str.endswith("_detention")]
    rows = []
    for (cid, dset), g in san.groupby(["canonical_id", "dataset"]):
        vessel = g.loc[g.prop == "entity", "value"]
        start = g.loc[g.prop == "startDate", "value"]
        if vessel.empty or start.empty or vessel.iloc[0] not in imo_by_id.index:
            continue
        codes = [c for c, _ in map(parse_reason, g.loc[g.prop == "reason", "value"]) if c]
        cats = sorted({cat for _, cat in map(parse_reason, g.loc[g.prop == "reason", "value"]) if cat})
        end = g.loc[g.prop == "endDate", "value"]
        rows.append({
            "imo": int(imo_by_id[vessel.iloc[0]]), "inspection_date": pd.to_datetime(start.min()),
            "release_date": pd.to_datetime(end.max()) if not end.empty else pd.NaT,
            "mou": PSC_DATASETS[dset], "detained": True, "n_deficiencies": len(codes),
            "deficiency_codes": "|".join(sorted(set(codes))), "deficiency_categories": "|".join(cats),
            "has_ism_deficiency": any(c.startswith(ISM_PREFIXES) for c in codes),
            "has_certificate_deficiency": any(c.startswith(CERT_PREFIXES) for c in codes),
            "source": dset,
        })
    psc = pd.DataFrame(rows).drop_duplicates(["imo", "inspection_date", "mou"])
    psc["known_from"] = psc["inspection_date"] + pd.Timedelta(days=PUBLICATION_LAG_DAYS)

    # --- links observed at PSC events (UnknownLink: subject = party, object = vessel)
    ul = st[st.ftm_schema == "UnknownLink"]
    piv = ul[ul.prop.isin(["subject", "object", "role"])].pivot_table(
        index=["canonical_id", "dataset"], columns="prop", values="value", aggfunc="first").reset_index()
    dates = ul[ul.prop == "date"][["canonical_id", "dataset", "value"]].rename(columns={"value": "observed_date"})
    links = piv.merge(dates, on=["canonical_id", "dataset"])
    links = links[links["object"].isin(imo_by_id.index)]
    links = links.assign(
        imo=links["object"].map(imo_by_id).astype(int), party_id=links["subject"],
        party_name=links["subject"].map(names), party_jurisdiction=links["subject"].map(jurisdiction),
        role=links["role"].fillna("unknown"), observed_date=pd.to_datetime(links["observed_date"], errors="coerce"),
        mou=links["dataset"].map(PSC_DATASETS), source=links["dataset"])
    links = links.dropna(subset=["observed_date"])
    links["known_from"] = links["observed_date"] + pd.Timedelta(days=PUBLICATION_LAG_DAYS)
    links = links[["imo", "party_id", "party_name", "party_jurisdiction", "role", "observed_date", "known_from",
                   "mou", "source"]].drop_duplicates()

    # --- Paris MoU banning orders
    ban = st[(st.ftm_schema == "Sanction") & (st.dataset == "paris_mou_banned")]
    bans = []
    for cid, g in ban.groupby("canonical_id"):
        vessel = g.loc[g.prop == "entity", "value"]
        start = g.loc[g.prop == "startDate", "value"]
        if not vessel.empty and vessel.iloc[0] in imo_by_id.index and not start.empty:
            bans.append({"imo": int(imo_by_id[vessel.iloc[0]]), "ban_date": pd.to_datetime(start.min()),
                         "reason": "|".join(g.loc[g.prop == "reason", "value"])})
    bans = pd.DataFrame(bans)

    for name, df in (("psc", psc), ("psc_links", links), ("paris_banned", bans)):
        df.to_parquet(out_dir / f"{name}.parquet", index=False)
    return {"psc": psc, "psc_links": links, "paris_banned": bans}
