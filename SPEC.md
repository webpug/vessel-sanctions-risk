# SPEC.md — Pre-Designation Vessel Sanctions Risk Model (Demo)

## Revision log
- **2026-10-18 (owner):** Section 3.2 replaced (GFW Vessel API as the main universe builder; GISIS only through a logged manual tool).
- **2026-10-18 (owner answers to §11):** credentials obtained later (GFW token pending; GISIS and Companies House accounts created); no hard stop date; the public writeup names only already-designated vessels; label programs = Russia + Iran + Venezuela, with program as a stratifier.
- **2026-10-18 (owner, after Phase 1):** keep the OpenSanctions robots.txt exemption for the documented bulk prefix; draft a request for historical exports; §6.2 evaluation runs as an expanding window, with 2024 folds reported as "cold start" and headline metrics pooled from ~2025-01.
- **2026-10-18 (agent, data verification):** OpenSanctions dataset IDs corrected in §3.1 notes below; see STATUS.md for evidence.

---

## 0. Context for the agent
You are building a research demo, not a product. The owner (Baxter) is a senior data scientist exploring maritime sanctions intelligence. The demo's job is to (a) prove that publicly available data can predict which tankers will be sanctioned before they are designated, (b) surface the drivers of that risk in a way a compliance officer or maritime analyst would want to argue with, and (c) be clean enough to write up publicly and show to industry practitioners.

Optimize for: correctness of the point-in-time evaluation, reproducibility, and interpretability. Do not optimize for model accuracy at the expense of leakage hygiene — a leaky 0.95 AUC is worthless here; an honest 0.75 with a clear lead-time story is the goal.

Work in phases (Section 9). Stop at the end of each phase, write a short status note in STATUS.md, and list any blockers before continuing. Prefer boring, well-understood tools.

## 1. Problem statement
**Prediction target.** For each vessel v in the universe and each monthly snapshot date t, predict whether v will receive its first sanctions designation by any of {OFAC, EU, UK} within the next 180 days after t. Secondary target: time-to-first-designation (survival framing), if time permits.

**Universe.** Crude oil tankers, product tankers, and chemical/product tankers (IMO ship-type categories) with build year ≤ (snapshot year − 12), i.e., 12+ years old at snapshot. Expect ~4,000–7,000 hulls. Include vessels already designated (they contribute positives and, after designation, are censored).

**Evaluation window.** Monthly snapshots from 2023-01-01 through the latest feasible month. Train on snapshots with t ≤ 2023-12-01 (outcome windows closing by mid-2024), validate/test on later snapshots in a rolling-origin fashion (Section 6).

**Framing note.** Designation is a political act. The model predicts "designation-eligible by observable behavior and ownership." The gap between model-eligible and actually-designated is itself a finding; the writeup must say this plainly.

## 2. Hard constraints (legal, ethical, practical)
- **Non-commercial use only.** Several sources (OpenSanctions, Global Fishing Watch, Equasis) restrict commercial use. Add a LICENSES.md noting each source's terms.
- **Do not scrape Equasis.** Its terms prohibit automated extraction. It may only be used for manual spot-checks of a small sample (≤ 50 vessels), recorded in a CSV by hand.
- **Respect rate limits and robots.txt everywhere.** Cache every raw download under `data/raw/<source>/<download_date>/` and never re-fetch without a `--force` flag.
- **No accusations.** Outputs rank risk; they do not assert wrongdoing. Every user-facing artifact carries a disclaimer. In the public writeup, show aggregate results and anonymized/obfuscated examples unless the vessel is already publicly designated.
- **Point-in-time discipline.** Every feature must be computable using only information available on or before snapshot date t. Store an `as_of` or `observed_at` column on every feature table. If a source has no reliable "as-of" history (e.g., a registry that only shows current state), either (a) reconstruct history from dated snapshots you collect going forward, (b) use change-log fields where available, or (c) flag the feature as `pit_risk=high` and run the ablation in Section 6.4.

## 3. Data sources
Specifics marked [verify] should be confirmed against current docs before coding against them; APIs change.

### 3.1 Labels — OpenSanctions (free, bulk)
Bulk data: https://data.opensanctions.org/datasets/latest/ — use the default collection or, more efficiently, the per-source datasets. Download the FollowTheMoney JSON (`entities.ftm.json`) which preserves relations; the `targets.simple.csv` flattens too much.

Schema: entities with `schema: "Vessel"` carry `imoNumber`, `mmsi`, `flag`, `name`, `callSign`, `buildDate`, `type`. Sanction entities link to a target via `entity` and carry `authority`, `program`, `listingDate` / `startDate`, `endDate`, and dataset provenance. Ownership links appear as Ownership, Directorship, UnknownLink, Associate entities.

Priority source datasets: `us_ofac_sdn`, `eu_fsf`, `gb_hmt_sanctions`. Secondary (for staggered-listing features and extra labels): `ca_dfatd_sema_sanctions`, `au_dfat_sanctions`, `ch_seco_sanctions`, `nz_russia_sanctions`, `ua_war_sanctions` (Ukraine's "War & Sanctions" portal — includes a shadow-fleet list that frequently precedes Western designation; treat as a feature, not a label). Check the OpenSanctions catalog for PSC detention datasets (Abuja MoU, Tokyo MoU) and any Russian/Iranian oil-trade lists.

> **Verified 2026-10-18:** `gb_hmt_sanctions` is retired → use `gb_fcdo_sanctions`. `eu_fsf` holds only 2 vessels; EU vessel listings (Annex XLII port-ban list) live in `eu_journal_sanctions` and `eu_sanctions_map`. OFAC Sanction records carry no listing date; dates come from OFAC's yearly SDN Changes files and `us_ofac_press_releases`. PSC: `tokyo_mou_detention`, `abuja_mou_detention`, `black_sea_mou_detention`, `paris_mou_banned` are downloadable; `ext_*_psc` inspection datasets have no public export.

Derive: labels table = one row per (imo, authority, first_listing_date, program). Then `first_designation` = min listing date across {OFAC, EU, UK}. Keep all authorities so we can compute "listed by UK but not yet by OFAC as of t" features.

Vessels without an IMO number: attempt to resolve via MMSI/name against the universe; otherwise drop and count them.

### 3.2 Vessel universe & registry particulars (revised 2026-10-18)
Primary builder is the GFW Vessel API (`public-global-vessel-identity`), filtered to tanker ship types with build year ≤ snapshot − 12; take `registryInfo` as the authoritative identity layer and `selfReportedInfo` for AIS-claimed identity (mismatches become a `registry_inconsistent` feature). Supplement with DMA/NOAA AIS static messages for coverage checks. GISIS has no public API and must not be bulk-scraped. Use GISIS only via a human-paced, logged lookup tool (`src/vrisk/ingest/gisis_manual.py`) against a pre-approved IMO/company list ≤ 300 entries, for (a) FALSE-flag status, (b) company particulars for graph hub nodes. Parse IMO Legal Committee PDFs for the published false-flag vessel/registry lists. Owner/manager history comes primarily from PSC inspection records and OpenSanctions relations.

Equasis: manual spot-check only (Section 2).

### 3.3 Behavioral events — Global Fishing Watch API v3 (free token, non-commercial)
Base: https://gateway.api.globalfishingwatch.org/v3/ ; register for a token at GFW's API portal. A Python client (`gfw-api-python-client`) exists. [verify endpoint paths and dataset IDs]

Useful endpoints/datasets:
- `/vessels/search` and `/vessels/{id}` — identity resolution across registries, with `selfReportedInfo` and `registryInfo`, flag/type history.
- `/events` with datasets: `public-global-encounters-events` (two vessels meeting at sea — proxy for STS transfer), `public-global-loitering-events`, `public-global-port-visits-events`, `public-global-gaps-events` (AIS-off / "dark" periods). Query per vessel and date range.
- 4Wings reports for `public-global-sar-presence` (Sentinel-1 SAR detections, matched/unmatched to AIS) — optional, for a "dark vessel nearby" feature. [verify availability and quotas]

Coverage check (do this first in Phase 4): GFW's encounter/loitering detection was built for fishing and carrier vessels; confirm tankers are covered in the current event datasets. If tanker coverage is thin, fall back to computing encounters/loitering yourself from DMA/NOAA AIS in the regions they cover, and note the global gap.

### 3.4 Raw AIS (free, regional)
Danish Maritime Authority: http://web.ais.dk/aisdata/ — daily CSV zips (`aisdk-YYYY-MM-DD.zip`), multi-GB per day uncompressed. Covers the Baltic approaches and Danish straits — the mandatory transit corridor for every tanker loading at Primorsk, Ust-Luga, or Vysotsk. Use for: strait transits, speed/draught at transit (laden vs. ballast), AIS data-quality anomalies, and static-message inconsistencies. Sample, don't ingest everything: e.g., every 3rd day, filter to MMSI/IMO in universe, then aggregate to monthly per-vessel features. Use DuckDB to read CSVs directly.

NOAA Marine Cadastre: https://marinecadastre.gov/ais/ — US coastal AIS; lower priority.

### 3.5 Port State Control
Paris MoU (parismou.org): monthly detention lists; inspection search. Tokyo MoU / APCIS (apcis.tmou.org): per-ship inspection history. USCG PSIX (cgmix.uscg.mil/PSIX). Abuja MoU, Indian Ocean MoU. Check which are ingested by OpenSanctions first (saves scraping). For the rest, download published detention lists (PDF/HTML) rather than per-ship search. Features: detentions, deficiency counts, last inspection date, deficiency categories (ISM, certificates, fire safety). [verify each site's access terms]

### 3.6 Insurance and class (per-vessel lookup only; sample)
The 12 International Group P&I clubs each publish a ship search; IACS class societies publish registers. No bulk access. v1 decision: skip as a global feature. Instead, (a) collect P&I/class for the manual Equasis sample to validate that "no IG cover / non-IACS class" is strongly associated with designation, and (b) use flag + owner-jurisdiction + age as proxies. Document this gap prominently; it's the single most valuable feature the demo can't fully populate.

### 3.7 Corporate ownership graph
- UK Companies House API (free key): officers, persons with significant control, addresses.
- OpenCorporates API (key; limited free tier) — for company name/jurisdiction normalization. [verify terms]
- ICIJ Offshore Leaks database (free bulk CSV/Neo4j dump): entities, officers, intermediaries, addresses across offshore jurisdictions.
- OpenSanctions itself: sanctioned companies and their relations are the graph's seed set.

Jurisdictions commonly used by shadow-fleet shells (Hong Kong, UAE, Marshall Islands, Seychelles, Liberia) have paid or no public registries. Do not attempt to scrape them; the graph will be partial. Record `registry_coverage` per jurisdiction.

### 3.8 Reference tables (hand-curated, committed to repo under data/reference/)
- `flags.csv`: flag → {IMO member state Y/N, flag-of-convenience Y/N (ITF list), fraudulent-registry Y/N with source citation (IMO Legal Committee / GISIS false-flag reports; press reports for registries like those misusing the names of Micronesia, Fiji, Samoa, Gabon, Eswatini, etc. — cite), Paris MoU white/grey/black list status by year}.
- `sts_zones.geojson`: known ship-to-ship transfer areas (Laconian Gulf, off Ceuta/Gibraltar, Gulf of Oman/Fujairah OPL, off Riau/Malaysia EOPL, off Port Said, Kerch area, Primorsk approaches). Draw generous polygons; cite a source per polygon.
- `ports_of_interest.csv`: Russian (Primorsk, Ust-Luga, Vysotsk, Novorossiysk, Tuapse, Kozmino, Murmansk, Taman), Iranian (Kharg, Bandar Abbas, Jask), Venezuelan (Jose, Puerto La Cruz), DPRK, with lat/lon and a port polygon or radius.
- `choke_points.geojson`: Danish straits (Great Belt, Øresund), Bosphorus (for reference), Malacca.

## 4. Data model
Use DuckDB + Parquet for everything analytical; NetworkX (or igraph) for the graph; no database server. Suggested tables (one Parquet file each under `data/processed/`):

```
vessels            imo, mmsi_current, name_current, type, build_year, gt, universe_source
vessel_identity    imo, attr (flag|name|mmsi|owner|manager|class), value, valid_from, valid_to, source
labels             imo, authority, program, listing_date, source_dataset
first_designation  imo, first_listed_date, first_authority
events             imo, event_type (encounter|loiter|gap|port_visit|strait_transit|sar_dark), start_ts, end_ts, lat, lon, zone_id, port_id, partner_imo, source
psc                imo, inspection_date, mou, detained (bool), n_deficiencies, deficiency_codes, source
companies          company_id, name_norm, jurisdiction, incorporation_date, address_norm, source
company_links      company_id, imo, role (registered_owner|ism_manager|beneficial_owner), valid_from, valid_to, source
company_company    src_id, dst_id, relation, valid_from, valid_to, source
snapshots          imo, as_of (monthly), <feature columns...>, label_180d, days_to_designation, censored
```

Every row in events, psc, vessel_identity, company_links has a timestamp that supports point-in-time filtering.

## 5. Feature engineering (computed per (imo, as_of))
Prefix features by family so ablations are easy.

**static_** — age, type, GT, flag_is_foc, flag_is_fraudulent_or_false (from reference + GISIS), flag_mou_list_status, flag_changes_24m, name_changes_24m, mmsi_changes_24m, owner_changes_24m, manager_changes_24m, owner_jurisdiction (one-hot top-N + "opaque_jurisdiction" bool), owner_company_age_months (if known), is_single_ship_company (owner linked to exactly one IMO in our data), owner_registry_coverage.

**behav_** (windows: 90d, 180d, 365d) — n_encounters, n_encounters_in_sts_zone, n_loitering, loitering_hours, n_ais_gaps, ais_gap_hours, max_gap_hours, n_port_visits_russia / _iran / _venezuela, n_danish_strait_transits, share_transits_laden (draught-based; DMA only), gap_near_sts_zone (gap start/end within X nm of an STS polygon), n_distinct_encounter_partners, share_partners_already_designated.

**psc_** — n_inspections_24m, n_detentions_24m, n_deficiencies_24m, months_since_last_inspection, has_ism_deficiency_24m, has_certificate_deficiency_24m.

**graph_** (computed on the ownership/management graph as of t) — shares_owner_with_designated, shares_manager_with_designated, shares_address_with_designated, min_hops_to_designated_entity (cap at 4), n_vessels_under_same_owner, n_designated_vessels_under_same_owner, pagerank_in_designated_subgraph (optional). Designated set is restricted to designations with listing_date ≤ t.

**lead_** (staggered-listing signals; keep separate because they are the strongest and most "obvious") — listed_by_ua_war_sanctions, listed_by_uk_not_ofac, listed_by_eu_not_ofac, listed_by_ca_au_ch_only, months_since_first_any_listing.

**Leakage checklist** (agent must answer in STATUS.md for each family): Could this value have changed because designation was imminent and known in the market? If yes (likely for owner/manager changes, flag changes, P&I), it's still a legitimate leading signal — but report lead-time distributions, and run the "no 30 days before designation" ablation (Section 6.4).

## 6. Modeling and evaluation
### 6.1 Model
Primary: LightGBM binary classifier on label_180d, monotonic constraints where sensible, class weights or focal-ish reweighting given ~1–3% monthly positive rate.

Secondary (optional): Cox or gradient-boosted survival (scikit-survival / lifelines) on days_to_designation with censoring; useful for the "how early" narrative.

Baselines (mandatory): (B1) logistic regression on static_ only; (B2) heuristic score = age>15 & flag_is_foc & (owner opaque jurisdiction); (B3) lead_ features only ("just copy the UK/Ukraine list"). The headline must show the model beats B3 on vessels not yet listed by anyone.

### 6.2 Point-in-time rolling evaluation
Snapshots are monthly. For fold k: train on snapshots with as_of ≤ T_k − 180d (so all training labels are fully observed), test on snapshot as_of = T_k. Roll T_k monthly across the test period. Report metrics per fold and pooled.

No random splits. No vessel-level cross-validation that mixes time.

### 6.3 Metrics
PR-AUC (primary), ROC-AUC, recall@top-100 / top-250 / top-500 vessels per snapshot (what a compliance team would actually review), precision@k, calibration plot, and lead-time distribution (for true positives: days between the snapshot where the vessel first entered the top-k and its designation date).

Report everything twice: (i) all vessels, (ii) excluding vessels with any lead_ listing at t.

### 6.4 Ablations (mandatory)
- Drop each feature family in turn.
- Blind window: remove all events/changes within 30 and 60 days before designation from training features (simulates not knowing the last month).
- Train only on OFAC labels, test on EU/UK first-listings (cross-authority generalization).
- Train on 2023, test on 2025 (regime shift — the shadow fleet professionalized).

### 6.5 Explainability
SHAP global summary and dependence plots for the top 15 features; per-vessel SHAP waterfalls for a handful of (publicly designated) examples; a "what pushed this vessel into the top-100 six months before designation" narrative for 3–5 cases.

## 7. Fraudulent-registry module (lightweight, same graph)
Scope for the demo is a flag-risk table and a per-vessel registry-consistency check, not certificate forensics:
- **flag_risk** per flag per year: counts of vessels, net inflow of 15+ yr tankers in trailing 12 months, share of fleet later designated, GISIS false-flag counts, IMO-member status, Paris/Tokyo MoU list status.
- **registry_consistency** per vessel: flag claimed in AIS static messages vs. flag in GFW registry info vs. GISIS; MMSI country code (MID) consistent with claimed flag; callsign prefix consistent with flag. Any mismatch → registry_inconsistent=1 feature and an entry in a review table.

Include flag_risk features in the main model and report their SHAP importance separately.

## 8. Deliverables
```
README.md              what this is, how to run, disclaimer, data licenses
SPEC.md                this document
STATUS.md              per-phase status, blockers, leakage checklist answers
LICENSES.md            per-source terms
Makefile / justfile    make data, make features, make train, make eval, make app
pyproject.toml         pinned deps
src/vrisk/             ingest/, build/, features/, model/, eval/, app/
data/reference/        hand-curated CSV/GeoJSON with citations
data/raw/ data/processed/   gitignored; include a tiny sample fixture for tests
notebooks/             01_labels.ipynb ... 06_results.ipynb (thin; logic lives in src)
reports/model_card.md  data, assumptions, metrics, ablations, limitations
reports/writeup.md     draft Substack post: problem, data, method, 4–6 charts, what's missing (P&I, global AIS, beneficial ownership), what a real product would need
tests/                 unit tests for point-in-time joins (critical), feature windows, label construction
```

App: a single-page Streamlit app with (1) a ranked table for a chosen snapshot date with SHAP top-3 reasons per vessel, (2) a vessel detail page (timeline of events, flag/owner changes, PSC, designation date if any), (3) a map of the vessel's events, (4) the flag-risk table. Local only.

## 9. Phases, acceptance criteria, rough effort
| Phase | Scope | Done when | Effort |
|---|---|---|---|
| 0 | Repo scaffold, env, caching layer, reference tables drafted | `make data` downloads OpenSanctions and GFW sample without manual steps; reference tables committed with citations | 0.5 day |
| 1 | Labels | labels + first_designation built; counts by authority/year plotted; ≥ 800 tanker IMOs with a first designation date; IMO-less records counted | 0.5–1 day |
| 2 | Universe | vessels with ≥ 4,000 tankers 12+ yrs; coverage by source documented; overlap with labels ≥ 90% of labeled tankers | 1 day |
| 3 | Static + identity history + PSC + flag risk | vessel_identity, psc, flag_risk built with valid_from/valid_to; GISIS false-flag list ingested | 1–2 days |
| 4 | Behavioral | GFW coverage check written up; events populated for the universe; DMA strait-transit sample for ≥ 12 months | 2–3 days |
| 5 | Graph | companies, company_links, company_company; graph features computed as-of monthly; coverage by jurisdiction documented | 1–2 days |
| 6 | Snapshots + model + eval | snapshots table; rolling-origin eval; baselines; ablations; model card | 1–2 days |
| 7 | App + writeup | Streamlit runs; writeup.md drafted with charts exported to reports/figures/ | 1 day |

Total ≈ 8–12 agent-days. If time-boxed, cut Phase 5 to "owner/manager shared with designated vessel" only, and cut DMA AIS to a 6-month sample.

## 10. Decisions delegated to the agent
pandas vs. polars; file layout within src/; exact windowing implementation; LightGBM hyperparameters (keep a small, fixed search; log everything with MLflow or a plain CSV). How to parallelize GFW calls within rate limits. H3 resolution for spatial joins (suggest r5–r6 for zone membership).

## 11. Questions to ask the owner before starting
1. Is there a GFW API token and a GISIS account ready, or should the agent stop and request them? → *Get later; GISIS + Companies House accounts created, GFW pending.*
2. Hard stop date for the demo (affects how much DMA AIS to ingest)? → *No hard date.*
3. Should the public writeup name any vessels at all, even already-designated ones? → *Only already-designated ones.*
4. Include Iran/Venezuela-program designations in the label, or Russia-only for v1? → *All three; program as stratifier.*

## 12. Known limitations to state up front in the writeup
- No global full-resolution AIS; behavioral features depend on GFW's precomputed events plus a Baltic-only raw sample.
- No systematic P&I or class data — the strongest single feature in practitioner lore is a proxy here.
- Beneficial ownership is partial; opaque jurisdictions are observed as "opaque," not resolved.
- Designation is political; the model estimates eligibility, and timing error is expected.
- Non-commercial data terms mean this exact pipeline cannot ship as a product; a product would license S&P/Lloyd's List, Kpler/Spire AIS, and commercial corporate registries.
