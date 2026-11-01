"""Phase 2: vessel universe of crude/product/chemical tankers that are 12+ years old at some snapshot.

1. Candidates: every valid IMO that AIS reports in GFW global presence (vessel_type OTHER/CARGO), monthly
   2023-01 onward, plus every IMO in OpenSanctions sanctions/PSC data.
2. Build year: a known date (OpenSanctions / Tokyo MoU buildDate) when available, otherwise an isotonic IMO-number ->
   build-year estimate (IMO numbers are issued roughly in build order; CV MAE is reported in STATUS.md). Candidates
   that cannot reach 12 years within the window, allowing a 2-year estimate buffer, are dropped before any lookup.
3. Identity: batched GFW identity lookups give registry geartypes (TANKER), GT, length, flags, owners.
4. Tanker = registry TANKER or a sanctions/PSC tanker type, unless a known specific type says gas/non-tanker.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from vrisk.build.labels import TANKER_EXCLUDE, normalize_imo, tanker_category, vessel_imo
from vrisk.cache import find_cached
from vrisk.config import MIN_AGE_YEARS, PROCESSED
from vrisk.ingest import gfw
from vrisk.ingest.opensanctions import SOURCE as OS_SOURCE
from vrisk.ingest.opensanctions import iter_entities

WINDOW_START = date(2023, 1, 1)
WINDOW_END = date(2026, 10, 1)
LAST_BUILD_YEAR = WINDOW_END.year - MIN_AGE_YEARS  # 12+ years old at some snapshot in the window
ESTIMATE_BUFFER_YEARS = 2
BATCH = 20
WORKERS = 4
TANKER_CATS = {"crude", "chem_product", "product"}
ATTR_DATASETS = ["us_ofac_sdn", "gb_fcdo_sanctions", "eu_journal_sanctions", "eu_sanctions_map", "ua_war_sanctions",
                 "ch_seco_sanctions", "au_dfat_sanctions", "ca_dfatd_sema_sanctions", "nz_russia_sanctions",
                 "tokyo_mou_detention", "abuja_mou_detention", "black_sea_mou_detention", "paris_mou_banned"]


def months(start: date = WINDOW_START, end: date = WINDOW_END):
    m = start
    while m < end:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        yield m, nxt
        m = nxt


# ---------------------------------------------------------------- known attributes (OpenSanctions + PSC lists)

def known_attributes() -> pd.DataFrame:
    """Per IMO: free-text types, modal build year, max GT, and which datasets mention it."""
    rows = []
    for ds in ATTR_DATASETS:
        path = find_cached(OS_SOURCE, f"{ds}.entities.ftm.json")
        if path is None:
            continue
        for e in iter_entities(path):
            if e["schema"] != "Vessel":
                continue
            p = e["properties"]
            imo = vessel_imo(p)
            if imo is None:
                continue
            bd = (p.get("buildDate") or [None])[0]
            gt = (p.get("grossRegisteredTonnage") or p.get("tonnage") or [None])[0]
            rows.append({"imo": imo, "dataset": ds, "type": (p.get("type") or [None])[0],
                         "build_year": int(bd[:4]) if bd and bd[:4].isdigit() else None,
                         "gt": pd.to_numeric(str(gt).replace(",", ""), errors="coerce") if gt else None})
    df = pd.DataFrame(rows)
    by_year = df.dropna(subset=["build_year"])
    by_year = by_year[(by_year.build_year > 1950) & (by_year.build_year <= date.today().year)]
    return pd.DataFrame({
        "types": df.groupby("imo")["type"].agg(lambda s: sorted(set(s.dropna()))),
        "known_category": df.groupby("imo")["type"].agg(lambda s: tanker_category(list(s.dropna()))),
        "known_build_year": by_year.groupby("imo")["build_year"].agg(lambda s: int(s.mode().iloc[0])),
        "known_gt": df.groupby("imo")["gt"].max(),
        "attr_datasets": df.groupby("imo")["dataset"].agg(lambda s: ",".join(sorted(set(s)))),
    })


def fit_build_year_model(known: pd.DataFrame) -> tuple[IsotonicRegression, dict]:
    k = known.dropna(subset=["known_build_year"])
    x, y = k.index.to_numpy(dtype=float), k["known_build_year"].to_numpy(dtype=float)
    rng = np.random.default_rng(0)
    idx = rng.permutation(len(x))
    errs = []
    for f in range(5):
        te = idx[f::5]
        tr = np.setdiff1d(idx, te)
        m = IsotonicRegression(out_of_bounds="clip").fit(x[tr], y[tr])
        errs.append(m.predict(x[te]) - y[te])
    e = np.concatenate(errs)
    stats = {"n": int(len(x)), "cv_mae": float(np.abs(e).mean()), "cv_within_2y": float((np.abs(e) <= 2).mean())}
    return IsotonicRegression(out_of_bounds="clip").fit(x, y), stats


# ---------------------------------------------------------------- candidates from GFW presence

def _cached_gfw_built_years(out_dir: Path) -> pd.Series:
    """Registry builtYear from a previous identity run (GFW carries it for only a few hundred IMOs)."""
    path = out_dir / "gfw_identity.parquet"
    if not path.exists():
        return pd.Series(dtype=float)
    ident = pd.read_parquet(path)
    if "built_year" not in ident:
        return pd.Series(dtype=float)
    return ident.dropna(subset=["built_year"]).groupby("imo")["built_year"].agg(lambda s: s.mode().iloc[0])


def presence_candidates() -> pd.DataFrame:
    frames = []
    for start, end in months():
        rows = gfw.presence_by_vessel(start, end)
        if not rows:
            continue
        df = pd.DataFrame(rows)[["vesselId", "imo", "mmsi", "flag", "shipName", "vesselType"]]
        df["month"] = start
        frames.append(df)
    p = pd.concat(frames, ignore_index=True)
    p["imo"] = p["imo"].map(normalize_imo)
    p = p.dropna(subset=["imo"])
    p["imo"] = p["imo"].astype(int)
    return p


# ---------------------------------------------------------------- identity resolution

def _flatten(entries: list[dict], wanted: set[str]) -> list[dict]:
    rows = []
    for entry in entries:
        owners = entry.get("registryOwners") or []
        for src, recs in (("self", entry.get("selfReportedInfo") or []), ("registry", entry.get("registryInfo") or [])):
            for r in recs:
                if r.get("imo") not in wanted:
                    continue
                rows.append({
                    "imo": int(r["imo"]), "source": src, "record_id": r.get("id"), "ssvid": r.get("ssvid"),
                    "shipname": r.get("shipname"), "flag": r.get("flag"), "callsign": r.get("callsign"),
                    "geartypes": ",".join(r.get("geartypes") or []), "gt": r.get("tonnageGt"),
                    "length_m": r.get("lengthM"), "registry_sources": ",".join(r.get("sourceCode") or []),
                    "valid_from": r.get("transmissionDateFrom"), "valid_to": r.get("transmissionDateTo"),
                    "owners_json": json.dumps(owners) if src == "registry" else None,
                    "built_year": _built_year(r),
                })
    return rows


def _built_year(record: dict) -> int | None:
    for x in record.get("extraFields") or []:
        b = x.get("builtYear")
        b = b.get("value") if isinstance(b, dict) else b
        if b and str(b)[:4].isdigit():
            return int(str(b)[:4])
    return None


def resolve_identities(imos: list[int], force: bool = False, workers: int = WORKERS) -> pd.DataFrame:
    """Flatten GFW identity entries for the given IMOs into one row per (entry, source record).
    Batches run on a small thread pool; the shared per-host throttle in cache.py keeps the request rate polite."""
    from concurrent.futures import ThreadPoolExecutor

    imos = sorted(set(imos))
    batches = [imos[b:b + BATCH] for b in range(0, len(imos), BATCH)]

    def one(batch):
        return _flatten(gfw.identities_for_imos(batch, force=force), {str(i) for i in batch})

    rows = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for k, part in enumerate(pool.map(one, batches)):
            rows += part
            if k % 200 == 0:
                print(f"[universe] identity batches {k + 1}/{len(batches)}", flush=True)
    df = pd.DataFrame(rows)
    for c in ("valid_from", "valid_to"):
        df[c] = pd.to_datetime(df[c], errors="coerce", utc=True)
    return df


# ---------------------------------------------------------------- assemble

def is_tanker(registry_tanker: bool, known_category, types) -> bool:
    """Registry TANKER or a known oil/chemical tanker type, unless every known type is gas/water/non-tanker."""
    types = [t for t in (types if isinstance(types, list) else []) if t]
    if known_category in TANKER_CATS:
        return True
    if types and (known_category == "non_tanker" or all(TANKER_EXCLUDE.search(t) for t in types)):
        return False
    return bool(registry_tanker)


def build(out_dir: Path = PROCESSED, resolve: bool = True) -> dict[str, pd.DataFrame]:
    known = known_attributes()
    model, by_stats = fit_build_year_model(known)

    pres = presence_candidates()
    pres_imos = set(pres["imo"])
    cand = pd.DataFrame({"imo": sorted(pres_imos | set(known.index))})
    cand = cand.join(known, on="imo")
    cand["est_build_year"] = np.round(model.predict(cand["imo"].astype(float))).astype(int)
    gfw_built = _cached_gfw_built_years(out_dir)
    cand["gfw_build_year"] = cand["imo"].map(gfw_built)
    cand["build_year"] = cand["known_build_year"].fillna(cand["gfw_build_year"]).fillna(cand["est_build_year"]).astype(int)
    cand["build_year_source"] = np.select(
        [cand["known_build_year"].notna(), cand["gfw_build_year"].notna()],
        ["opensanctions_or_psc", "gfw_registry"], "imo_estimate")
    exact = cand["known_build_year"].notna() | cand["gfw_build_year"].notna()
    old_enough = np.where(exact, cand["build_year"] <= LAST_BUILD_YEAR,
                          cand["est_build_year"] <= LAST_BUILD_YEAR + ESTIMATE_BUFFER_YEARS)
    not_known_non_tanker = ~cand["known_category"].isin(["non_tanker"])
    to_resolve = cand[old_enough & not_known_non_tanker]
    print(f"[universe] candidates {len(cand)}, to resolve {len(to_resolve)} "
          f"(build-year model n={by_stats['n']}, CV MAE {by_stats['cv_mae']:.2f}y)")

    out_dir.mkdir(parents=True, exist_ok=True)
    if not resolve:
        return {"candidates": cand}
    ident = resolve_identities(to_resolve["imo"].tolist())
    ident.to_parquet(out_dir / "gfw_identity.parquet", index=False)

    reg = ident[ident["source"] == "registry"]
    reg_tanker = reg.groupby("imo")["geartypes"].agg(lambda s: any("TANKER" in g for g in s))
    reg_gt = reg.groupby("imo")["gt"].max()
    latest = ident.sort_values("valid_to").groupby("imo").tail(1).set_index("imo")

    v = to_resolve.set_index("imo").copy()
    gb = ident.dropna(subset=["built_year"]).groupby("imo")["built_year"].agg(lambda s: int(s.mode().iloc[0]))
    use_gfw = (v["build_year_source"] == "imo_estimate") & v.index.isin(gb.index)
    v.loc[use_gfw, "build_year"] = gb.reindex(v.index)[use_gfw].astype(int)
    v.loc[use_gfw, "build_year_source"] = "gfw_registry"
    v["registry_tanker"] = reg_tanker.reindex(v.index).astype("boolean").fillna(False).astype(bool)
    v["known_tanker"] = v["known_category"].isin(TANKER_CATS)
    v["is_tanker"] = [is_tanker(r, k, t) for r, k, t in zip(v["registry_tanker"], v["known_category"], v["types"])]
    v["type"] = np.where(v["known_tanker"], v["known_category"], np.where(v["registry_tanker"], "tanker_unspecified", None))
    v["gt"] = v["known_gt"].combine_first(reg_gt.reindex(v.index))
    v["mmsi_current"] = latest["ssvid"].reindex(v.index)
    v["name_current"] = latest["shipname"].reindex(v.index)
    v["flag_current"] = latest["flag"].reindex(v.index)
    v["in_gfw_presence"] = v.index.isin(pres_imos)
    v["in_gfw_identity"] = v.index.isin(set(ident["imo"]))
    v["universe_source"] = [
        "+".join(s for s, ok in (("gfw_presence", p), ("gfw_registry", r), ("opensanctions_psc", k)) if ok)
        for p, r, k in zip(v["in_gfw_presence"], v["registry_tanker"], v["attr_datasets"].notna())
    ]
    vessels = v[v["is_tanker"] & (v["build_year"] <= LAST_BUILD_YEAR)].reset_index()[[
        "imo", "mmsi_current", "name_current", "flag_current", "type", "build_year", "build_year_source", "gt",
        "universe_source", "in_gfw_presence", "in_gfw_identity", "registry_tanker", "known_tanker"]]
    vessels.to_parquet(out_dir / "vessels.parquet", index=False)
    pd.DataFrame([by_stats]).to_csv(out_dir / "build_year_model_stats.csv", index=False)
    return {"vessels": vessels, "identity": ident, "candidates": cand}


def coverage_report(vessels: pd.DataFrame, first: pd.DataFrame, candidates: pd.DataFrame) -> dict:
    """Overlap is measured on labeled tankers that are in scope by age (build year <= LAST_BUILD_YEAR)."""
    lab = first[first["vessel_category"].isin(TANKER_CATS)].merge(
        candidates[["imo", "build_year"]], on="imo", how="left")
    in_scope = lab[lab["build_year"] <= LAST_BUILD_YEAR]
    in_u = in_scope["imo"].isin(vessels["imo"])
    return {
        "universe_tankers": int(len(vessels)),
        "by_type": vessels["type"].value_counts().to_dict(),
        "by_build_year_source": vessels["build_year_source"].value_counts().to_dict(),
        "by_universe_source": vessels["universe_source"].value_counts().to_dict(),
        "labeled_tankers": int(len(lab)),
        "labeled_tankers_in_age_scope": int(len(in_scope)),
        "labeled_in_scope_in_universe": int(in_u.sum()),
        "labeled_overlap_share": round(float(in_u.mean()), 4),
        "missing_labeled_imos": sorted(in_scope.loc[~in_u, "imo"].astype(int).tolist()),
    }
