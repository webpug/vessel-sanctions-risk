"""Build sanctions listings, labels and first_designation from OpenSanctions FtM exports.

Listing-date precedence per Sanction record (recorded in date_source):
  1. listingDate / startDate on the Sanction entity (EU, UK, CA, ...)
  2. OFAC only: earliest "added" date for the IMO in OFAC's yearly SDN Changes files (ofac_changes.parquet)
  3. OFAC only: earliest press-release date linked to the vessel (us_ofac_press_releases, via referents)
  4. UA only: first Wayback Machine capture of the vessel's portal page (ua_wayback_first_capture.parquet), an
     upper bound on publication; if first_seen (below) is also usable, the earlier of the two is kept
  5. entity first_seen, if it is clearly after the dataset's re-key floor (OpenSanctions crawl date ~ listing date)
  6. otherwise listing_date is null and listed_before = floor ("left_censored")
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from vrisk.cache import find_cached
from vrisk.config import LABEL_AUTHORITIES, OS_FEATURE_DATASETS, PROCESSED
from vrisk.ingest.opensanctions import SOURCE, iter_entities

# dataset -> authority. EU vessels live in the Official Journal / Sanctions Map extracts, not the FSF.
LISTING_DATASETS = {
    "us_ofac_sdn": "OFAC",
    "eu_journal_sanctions": "EU",
    "eu_sanctions_map": "EU",
    "eu_fsf": "EU",
    "gb_fcdo_sanctions": "UK",
    **OS_FEATURE_DATASETS,
}
LABEL_PROGRAM_GROUPS = {"russia", "iran", "venezuela"}
FIRST_SEEN_GRACE_DAYS = 7
# A day on which >= this share of a dataset's vessels were first seen is a bulk (re-)load, not a listing day.
BULK_LOAD_SHARE = 0.25

PROGRAM_GROUPS = {
    "russia": ("RUS", "UKRRUS", "MARE"),
    "iran": ("IRAN", "IRN"),
    "venezuela": ("VEN",),
    "dprk": ("NK", "PRK", "DPRK"),
}
# OFAC counter-terrorism / Global Magnitsky tanker designations are mostly Iranian-oil networks; resolve them
# from the linked press-release title rather than assuming.
PRESS_TITLE_GROUPS = [
    ("iran", re.compile(r"\b(iran\w*|irgc|houthi\w*|hizballah|hezbollah|ansarallah|sa'?id al-jamal)\b", re.I)),
    ("russia", re.compile(r"\b(russia\w*|shadow fleet)\b", re.I)),
    ("venezuela", re.compile(r"\bvenezuela\w*\b", re.I)),
]

TANKER_EXCLUDE = re.compile(r"\b(lng|lpg|gas|water|asphalt carrier)\b", re.I)
TANKER_CRUDE = re.compile(r"crude", re.I)
TANKER_CHEM = re.compile(r"chemical", re.I)
TANKER_ANY = re.compile(r"tanker|oil|product|p[ée]trolier|citerne", re.I)


def normalize_imo(raw: str | None) -> int | None:
    """'IMO9253325' / '9253325' -> 9253325 if the IMO check digit is valid, else None."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", str(raw))
    if len(digits) != 7:
        return None
    check = sum(int(d) * w for d, w in zip(digits[:6], range(7, 1, -1))) % 10
    return int(digits) if check == int(digits[6]) else None


TEXT_IMO_RE = re.compile(r"\bIMO(?:\s*(?:number|no\.?))?\s*[:#]?\s*(\d{7})\b", re.I)


def vessel_imo(props: dict) -> int | None:
    """imoNumber, else a check-digit-valid IMO quoted in notes/description (SECO puts it in notes)."""
    imo = normalize_imo(_first(props, "imoNumber"))
    if imo:
        return imo
    for text in props.get("notes", []) + props.get("description", []):
        for m in TEXT_IMO_RE.findall(text):
            if normalize_imo(m):
                return normalize_imo(m)
    return None


def tanker_category(types: list[str]) -> str:
    """crude | chem_product | product | non_tanker | unknown, from free-text vessel types."""
    types = [t for t in types if t]
    if not types:
        return "unknown"
    joined = " | ".join(types)
    if TANKER_CRUDE.search(joined):
        return "crude"
    if all(TANKER_EXCLUDE.search(t) for t in types if TANKER_ANY.search(t) or TANKER_EXCLUDE.search(t)) and TANKER_EXCLUDE.search(joined):
        return "non_tanker"
    if TANKER_CHEM.search(joined) and TANKER_ANY.search(joined):
        return "chem_product"
    if TANKER_ANY.search(joined):
        return "product"
    return "non_tanker"


def program_group(program_ids: list[str], press_titles: list[str] = ()) -> str:
    for pid in program_ids:
        code = pid.split("-", 1)[-1].upper()
        for group, keys in PROGRAM_GROUPS.items():
            if any(code.startswith(k) for k in keys):
                return group
    for group, pattern in PRESS_TITLE_GROUPS:
        if any(pattern.search(t) for t in press_titles):
            return group
    return "other"


def _first(props: dict, key: str) -> str | None:
    vals = props.get(key) or []
    return vals[0] if vals else None


def _iso(d: str | None) -> date | None:
    if not d:
        return None
    try:
        return date.fromisoformat(d[:10])
    except ValueError:
        return date.fromisoformat(d[:7] + "-01") if re.match(r"\d{4}-\d{2}", d) else None


def bulk_load_floor(first_seen: list[date]) -> date:
    """Latest day on which a bulk share of entities was first seen (dataset start or ID re-key).
    first_seen on or before this day says nothing about the listing date."""
    counts = pd.Series(first_seen).value_counts()
    bulk = counts[counts >= BULK_LOAD_SHARE * len(first_seen)]
    return max(bulk.index) if len(bulk) else min(first_seen)


def ofac_press_dates(path: Path) -> dict[str, tuple[date, list[str]]]:
    """press-release-local entity id -> (earliest press date, article titles)."""
    articles, docs = {}, []
    for e in iter_entities(path):
        if e["schema"] == "Article":
            articles[e["id"]] = e["properties"]
        elif e["schema"] == "Documentation":
            docs.append(e["properties"])
    out: dict[str, tuple[date, list[str]]] = {}
    for d in docs:
        for art_id in d.get("document", []):
            art = articles.get(art_id, {})
            when = _iso(_first(d, "date") or _first(art, "publishedAt"))
            if when is None:
                continue
            title = _first(art, "title") or ""
            for ent in d.get("entity", []):
                prev = out.get(ent)
                if prev is None:
                    out[ent] = (when, [title])
                else:
                    out[ent] = (min(prev[0], when), prev[1] + [title])
    return out


def extract_dataset(
    dataset: str,
    authority: str,
    path: Path,
    press: dict[str, tuple[date, list[str]]] | None = None,
    added: dict[int, date] | None = None,
    page_captures: dict[tuple[str, int], date] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return (vessel rows, listing rows) for one FtM dataset export."""
    vessels, sanctions = {}, []
    for e in iter_entities(path):
        if e["schema"] == "Vessel":
            vessels[e["id"]] = e
        elif e["schema"] == "Sanction":
            sanctions.append(e)
    if not vessels:
        return [], []
    floor = bulk_load_floor([_iso(v["first_seen"]) for v in vessels.values()])
    press = press or {}
    added = added or {}
    page_captures = page_captures or {}

    vessel_rows = []
    for vid, v in vessels.items():
        p = v["properties"]
        raw_imo = _first(p, "imoNumber")
        vessel_rows.append({
            "os_id": vid,
            "dataset": dataset,
            "imo": vessel_imo(p),
            "imo_raw": raw_imo,
            "name": _first(p, "name"),
            "mmsi": _first(p, "mmsi"),
            "flag": _first(p, "flag"),
            "type": _first(p, "type"),
            "build_year": int(_first(p, "buildDate")[:4]) if _first(p, "buildDate") else None,
            "first_seen": _iso(v["first_seen"]),
        })

    listing_rows = []
    for s in sanctions:
        sp = s["properties"]
        for vid in sp.get("entity", []):
            v = vessels.get(vid)
            if v is None:
                continue
            explicit = _iso(_first(sp, "listingDate") or _first(sp, "startDate"))
            pr_hits = [press[r] for r in v["referents"] if r in press]
            pr_date = min((h[0] for h in pr_hits), default=None)
            titles = [t for h in pr_hits for t in h[1]]
            first_seen = _iso(v["first_seen"])
            imo = vessel_imo(v["properties"])
            if explicit:
                when, source = explicit, "source_date"
            elif imo in added:
                when, source = added[imo], "ofac_changes"
            elif pr_date:
                when, source = pr_date, "press_release"
            elif (cap := _page_capture(sp, page_captures)) is not None:
                usable_fs = first_seen if first_seen > floor + timedelta(days=FIRST_SEEN_GRACE_DAYS) else None
                when, source = (usable_fs, "first_seen") if usable_fs and usable_fs < cap else (cap, "wayback_capture")
            elif first_seen > floor + timedelta(days=FIRST_SEEN_GRACE_DAYS):
                when, source = first_seen, "first_seen"
            else:
                when, source = None, "left_censored"
            listing_rows.append({
                "os_id": vid,
                "imo": imo,
                "authority": authority,
                "program": _first(sp, "programId") or _first(sp, "program"),
                "program_group": program_group(sp.get("programId", []) + sp.get("program", []), titles),
                "listing_date": when,
                "listed_before": floor if when is None else None,
                "end_date": _iso(_first(sp, "endDate")),
                "date_source": source,
                "source_dataset": dataset,
            })
    return vessel_rows, listing_rows


PORTAL_PAGE_RE = re.compile(r"/transport/(ships|shadow-fleet)/(\d+)")


def _page_capture(sanction_props: dict, captures: dict[tuple[str, int], date]) -> date | None:
    for url in sanction_props.get("programUrl", []):
        m = PORTAL_PAGE_RE.search(url)
        if m and (m.group(1), int(m.group(2))) in captures:
            return captures[(m.group(1), int(m.group(2)))]
    return None


def build(out_dir: Path = PROCESSED, raw_root: Path | None = None) -> dict[str, pd.DataFrame]:
    kw = {"root": raw_root} if raw_root else {}
    press_path = find_cached(SOURCE, "us_ofac_press_releases.entities.ftm.json", **kw)
    press = ofac_press_dates(press_path) if press_path else {}
    changes_path = out_dir / "ofac_changes.parquet"
    added = {}
    if changes_path.exists():
        ch = pd.read_parquet(changes_path)
        added = ch[ch["action"] == "added"].groupby("imo")["action_date"].min().to_dict()
    wb_path = out_dir / "ua_wayback_first_capture.parquet"
    captures = {}
    if wb_path.exists():
        wb = pd.read_parquet(wb_path)
        captures = {(r.section, r.page_id): r.first_capture for r in wb.itertuples()}

    vessel_rows, listing_rows = [], []
    for ds, auth in LISTING_DATASETS.items():
        path = find_cached(SOURCE, f"{ds}.entities.ftm.json", **kw)
        if path is None:
            print(f"[labels] missing {ds}; run `make data`")
            continue
        ofac = auth == "OFAC"
        v, l = extract_dataset(ds, auth, path, press if ofac else None, added if ofac else None,
                               captures if auth == "UA" else None)
        vessel_rows += v
        listing_rows += l

    os_vessels = pd.DataFrame(vessel_rows)
    listings = pd.DataFrame(listing_rows)
    tanker_cat = (
        os_vessels.dropna(subset=["imo"]).groupby("imo")["type"].agg(lambda s: tanker_category(list(s.dropna())))
    )

    # Collapse to one row per (imo, authority, program): earliest dated listing wins.
    with_imo = listings.dropna(subset=["imo"]).copy()
    with_imo["imo"] = with_imo["imo"].astype(int)
    with_imo["_sort"] = with_imo["listing_date"].fillna(with_imo["listed_before"])
    labels = (
        with_imo.sort_values(["_sort", "date_source"])
        .groupby(["imo", "authority", "program"], as_index=False)
        .first()
        .drop(columns=["_sort", "os_id"])
    )
    labels["vessel_category"] = labels["imo"].map(tanker_cat).fillna("unknown")

    first = first_designation(labels)
    no_imo = listings[listings["imo"].isna()].merge(
        os_vessels[["os_id", "name", "mmsi", "imo_raw"]].drop_duplicates("os_id"), on="os_id", how="left"
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    tables = {"os_vessels": os_vessels, "listings": labels, "first_designation": first, "labels_no_imo": no_imo}
    tables["labels"] = labels[labels["authority"].isin(LABEL_AUTHORITIES)].reset_index(drop=True)
    for name, df in tables.items():
        df.to_parquet(out_dir / f"{name}.parquet", index=False)
    return tables


def first_designation(labels: pd.DataFrame) -> pd.DataFrame:
    """One row per IMO: earliest OFAC/EU/UK listing in a label program group.

    Vessels whose only label-authority listings are left-censored keep first_listed_date=null and
    listed_before=<floor>; downstream they are treated as already designated before that date.
    """
    lab = labels[labels["authority"].isin(LABEL_AUTHORITIES) & labels["program_group"].isin(LABEL_PROGRAM_GROUPS)].copy()
    lab["_sort"] = lab["listing_date"].fillna(lab["listed_before"])
    lab["_censored"] = lab["listing_date"].isna()
    rows = []
    for imo, g in lab.groupby("imo"):
        dated = g[~g["_censored"]]
        censored_floor = g.loc[g["_censored"], "listed_before"].min() if g["_censored"].any() else None
        best = dated.sort_values("_sort").iloc[0] if len(dated) else None
        # A left-censored listing means "listed on or before floor"; if that floor precedes the earliest dated
        # listing we cannot know the true first date.
        if best is not None and (censored_floor is None or best["listing_date"] <= censored_floor):
            rows.append({
                "imo": imo, "first_listed_date": best["listing_date"], "listed_before": None,
                "first_authority": best["authority"], "first_program_group": best["program_group"],
                "date_source": best["date_source"],
                "authorities": ",".join(sorted(g["authority"].unique())),
                "vessel_category": g["vessel_category"].iloc[0],
            })
        else:
            c = g[g["_censored"]].sort_values("_sort").iloc[0]
            rows.append({
                "imo": imo, "first_listed_date": None, "listed_before": censored_floor,
                "first_authority": c["authority"], "first_program_group": c["program_group"],
                "date_source": "left_censored",
                "authorities": ",".join(sorted(g["authority"].unique())),
                "vessel_category": g["vessel_category"].iloc[0],
            })
    return pd.DataFrame(rows)


def listings_as_of(listings: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Listings publicly known on or before as_of (point-in-time filter). Left-censored rows count as known
    only if as_of is on/after their floor date."""
    known = listings["listing_date"].le(as_of).fillna(False) | listings["listed_before"].le(as_of).fillna(False)
    return listings[known]


def summary(tables: dict[str, pd.DataFrame]) -> dict:
    fd = tables["first_designation"]
    tank = fd[fd["vessel_category"].isin(["crude", "chem_product", "product"])]
    return {
        "listing_rows": len(tables["listings"]),
        "label_imos": int(fd["imo"].nunique()),
        "tanker_imos_with_first_date": int(tank["first_listed_date"].notna().sum()),
        "tanker_imos_left_censored": int(tank["first_listed_date"].isna().sum()),
        "unknown_type_imos": int((fd["vessel_category"] == "unknown").sum()),
        "listing_records_without_imo": int(len(tables["labels_no_imo"])),
    }
