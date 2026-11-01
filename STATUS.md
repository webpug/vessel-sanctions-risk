# STATUS

_Last updated 2026-11-01. Phases 0–4 are done and committed. **Stopped at the Phase 4 gate.** Remaining work and open owner decisions are tracked as GitHub issues._

## Phase 0: scaffold, caching, reference tables (done)
| Criterion | Status |
|---|---|
| `make data` downloads OpenSanctions + GFW sample without manual steps | ✅ for OpenSanctions (17 datasets), OFAC SDN Changes 2010–2026, and Wayback CDX. ⏸ GFW sample is skipped cleanly until `GFW_API_TOKEN` is set. |
| Cache layer `data/raw/<source>/<date>/`, no re-fetch without `--force` | ✅ `src/vrisk/cache.py`, with a `_manifest.jsonl` per download, per-host throttle, retry/backoff on 429/5xx, and robots.txt checks. Tested. |
| Reference tables committed with citations | ✅ draft. `flags.csv`: ITF FOC list verified against itfseafarers.org on 2026-10-18 (48 registries). Fraud-registry rows are **draft** pending IMO LEG documents (Phase 3). `imo_member` and Paris MoU columns are TODO (Phase 3). `ports_of_interest.csv`, `sts_zones.geojson`, `choke_points.geojson`: generous hand-drawn boxes with a citation per feature; coordinates are approximate. |

## Phase 1: labels (done)
| Criterion | Result |
|---|---|
| labels + first_designation built | ✅ `listings.parquet` (6,868 rows, all authorities), `labels.parquet` (OFAC/EU/UK), `first_designation.parquet` (1,678 IMOs, any vessel type) |
| ≥ 800 tanker IMOs with a first designation date | ✅ **1,115** (crude 681, chem/product 246, product 188); **0 left-censored** |
| Counts by authority/year plotted | ✅ `reports/figures/labels_by_authority_year.png`, `first_designation_by_quarter.png` (+ CSVs) |
| IMO-less records counted | ✅ 21 listing records (OFAC 13, UA 3, AU 2, EU/UK/CH 1 each) in `labels_no_imo.parquet`. MMSI/name resolution waits for the Phase 2 universe. |

Label program mix (tankers): Russia 638, Iran 452, Venezuela 25.

### How listing dates are obtained (the main Phase 1 risk)
OpenSanctions does not give a listing date for every authority, and its historical exports older than ~2 weeks return 403. Precedence, recorded per row in `date_source`:

| Authority | Source of date | Rows |
|---|---|---|
| EU, UK, CA, AU, CH | `startDate`/`listingDate` on the Sanction entity | all |
| OFAC | **OFAC's official yearly "SDN Changes" files** (2010–2026; text to 2023, PDF after), earliest "added" date per IMO | 1,534 of 1,556 SDN vessels |
| OFAC fallback | OFAC press-release dates (`us_ofac_press_releases`, joined via referents) → `first_seen` | 5 |
| UA (feature only) | **first Wayback Machine capture** of the vessel's war-sanctions.gur.gov.ua page (an upper bound, so it errs late, never early) | 1,399 of 1,483 |

Validation: OFAC-changes dates match press-release dates exactly for 95% of vessels (n=692). They also fall within 3 days of OpenSanctions `first_seen` for 99.3% of vessels first seen after the dataset re-key (n=849). Gotchas found and handled:
- `gb_hmt_sanctions` is retired → `gb_fcdo_sanctions`.
- `eu_fsf` contains only 2 vessels. EU vessel listings come from `eu_journal_sanctions` and `eu_sanctions_map`.
- OpenSanctions `first_seen` is bulk-reset on re-keys (OFAC 2023-04-20, UA 2026-06-09). `bulk_load_floor()` detects these and never treats them as listing dates.
- SECO puts IMOs in free-text notes, so a notes fallback was added (519 → 21 IMO-less records).
- OFAC SDGT/GLOMAG tanker designations are grouped by press-release title (Iran/Houthi/IRGC → iran).

## Phase 2: universe (done)
| Criterion | Result |
|---|---|
| `vessels` with ≥ 4,000 tankers aged 12+ | ✅ **10,033** hulls built ≤ 2014 (12+ at some snapshot ≤ 2026-10). 2,364 are 1,000–5,000 GT and 670 are under 1,000 GT (see the scope question). |
| Coverage by source documented | ✅ `reports/figures/universe_coverage.json`: GFW presence + GFW registry 8,103; + OpenSanctions/PSC 1,744; registry + OS only 101; presence + OS only 57; OS only 28 |
| Overlap ≥ 90% of labeled tankers | ✅ 1,067 / 1,067 age-eligible labeled tankers (100%). Non-circular check: **97.8%** are tagged TANKER by the GFW registry independently of OpenSanctions, and 97.1% appear in GFW presence |

**How it's built** (`src/vrisk/build/universe.py`; GFW API details verified live and recorded in `ingest/gfw.py`):
1. **Candidates:** 46 monthly global GFW presence reports (2023-01 → 2026-09, vessel_type OTHER/CARGO, grouped by vessel) give 72,390 distinct AIS-reported IMOs, unioned with every IMO in the OpenSanctions sanctions/PSC datasets.
2. **Age pre-filter** before lookups: 56.5k IMOs.
3. **Identity:** batched GFW identity lookups (20 IMOs/call, ~8.5k requests). They give registry geartypes, GT, length, flag history and dated registry owners (`gfw_identity.parquet`, reused in Phase 3).
4. **Tanker** = GFW registry TANKER or a sanctions/PSC tanker type, unless a specific known type says gas/non-tanker.

**Independent recall check (DMA AIS, 2025-06-18):** 158 of 166 age-eligible vessels broadcasting AIS ship type "Tanker" in Danish waters are in the universe (**95.2%**). The 8 misses have no GFW registry record, or a registry type of CARGO/NON_FISHING.

**Known weaknesses:**
- **Build year:** 82% of hulls (8,258) use an IMO-number → build-year isotonic estimate, because GFW has no build year for most vessels (`builtYear` for only 231 IMOs). On held-out tankers with known build dates (n=1,880): MAE 1.75 y, 82% within ±2 y, bias −0.55 y (skews older). 969 estimated hulls fall in 2013–2014, at the eligibility edge. Every row carries `build_year_source`.
- **Subtype:** 8,125 hulls are `tanker_unspecified` (registry only). GFW does not separate crude/product/chemical, or reliably oil from gas.
- **GFW vessel_type** has no TANKER class; tankers are mostly OTHER. Identity is split per MMSI/flag period, and a free-text IMO search can miss the current identity (e.g. Nurkez), so lookups use `where imo=...`.

**Phase 4 heads-up:**
- **DMA:** `web.ais.dk` is unreachable. The archive now lives at `http://aisdata.ais.dk/` (S3) and holds only **2025-02-27 → present**. The 2023–2024 monthly files that used to be listed are not reachable, so the training period has no DMA data.
- **NOAA:** Marine Cadastre still serves all of 2024 (US waters).

## Phase 3: static, identity history, PSC, flag risk (done)
| Item | Status |
|---|---|
| `vessel_identity` (valid_from/valid_to) | ✅ 120,187 rows from GFW AIS identity periods (MMSI/flag/name/callsign, pit_risk low) and GFW registry (flag/name/owner, pit_risk medium). About 900–1,150 tankers a year show an AIS flag change. **GFW keeps essentially one owner per hull**, so owner *history* comes from the other sources below. |
| `psc` | ✅ 9,954 detentions (Tokyo 2019+, Black Sea 2019+, Abuja 2015+) with deficiency codes; **822 universe tankers**. Detentions only: full inspection history (`ext_*_psc`) starts 2025-10. Every PSC fact is known from date + 14 d publication lag. |
| `company_links` | ✅ 18,862 links. Dated ISM manager / class / RO observed at PSC events (~1,000 tankers, pit_risk low). UA owner, commercial and ISM manager with owner-since dates (~910 tankers, pit_risk medium). GFW registered owner + jurisdiction (9,865, pit_risk medium). OFAC/UK beneficial-owner links (graph seed, pit_risk high). |
| Paris MoU bans | ✅ 147 (5 in universe) |
| `flags.csv` | ✅ 214 flags keyed on ISO3 (every flag seen in the universe, every IMO member, every reported false flag): ITF FOC (45; the 3 second registries GIS/FIS/MAR can't be told apart in AIS), IMO membership year (179 members/associates, imo.org), landlocked. GFW's `DIS`/`NIS` second registries map to DNK/NOR. |
| `paris_mou_wgb.csv` | ✅ Paris MoU White/Grey/Black lists for list years 2021–2025 (valid from 2022-07-01 … 2026-07-01). Counts match the published totals each year (e.g. 2021: 40/21/7, 2023: 42/17/12). parismou.org moved its files, so the 2021–2024 copies come from mirrors (maritimecyprus, deutsche-flagge, safety4sea), all cached. The 2023 annex is an image and is **transcribed by hand** in `flags.WGB_2023`. |
| `false_flag_reports.csv` | ✅ 31 flags, hand-curated, each with the **first dated public report** (the PIT date) and a scope: `no_international_registry` (e.g. Malawi, Eswatini, Tonga, Zimbabwe), `fraudulent_registry` (e.g. Guyana, Equatorial Guinea, Gambia), or `misuse_of_real_registry` (e.g. Togo, Comoros, Vanuatu). Sources: IMO LEG 104/106 case reports, the LEG 111/6 Study Group report (Apr 2024, EMSA list), IMO circulars and flag-State notices reported by Lloyd's List (to Feb 2026). |
| `flag_risk.parquet` | ✅ monthly (flag, as_of) table 2022-01 → 2027-01: Paris MoU category in force, `false_flag_known`/`false_flag_scope` (only after the public report date), IMO member, ITF FOC, landlocked. `flag_risk_as_of(t)` helper. |
| Registry consistency | ✅ `flags.registry_consistency(identity, t)`: AIS flag vs GFW registry flag current at t → `registry_inconsistent` (nullable). GFW derives the AIS flag from the MMSI MID, so the MID check is the same check. Callsign-prefix check skipped: it adds nothing over the MID. |
| GISIS approved list | ✅ draft `data/manual/gisis_approved.csv`: 200 vessels (100 on reported false flags, stratified by flag; 50 registry-inconsistent; 50 random controls) at 2026-08-01. **100 slots reserved for graph-hub companies** (Phase 5). Purpose is *validation* of the flag proxy only: GISIS shows current status, so it never feeds features. Run with `uv run vrisk gisis --limit 10`. |

**First look at flag signals** (univariate, unlisted tankers at t, share designated within 180 days; not model results):

| Snapshot | Base rate | False flag known (n) | Paris black / grey / white | ITF FOC Y / N | Registry inconsistent T / F / unknown |
|---|---|---|---|---|---|
| 2024-06-01 | 1.2% | **13.7%** (300) vs 0.8% | 2.0% / 3.1% / 0.1% | 2.3% / 0.1% | 0.3% / 0.8% / 1.7% |
| 2025-06-01 | 2.1% | **9.0%** (212) vs 1.9% | 5.9% / 4.8% / 1.2% | 3.4% / 0.9% | 1.2% / 2.0% / 2.4% |

`registry_inconsistent` carries no signal; vessels with *no* registry flag do (missingness). Keep it, but expect the model to ignore it.

**Coverage caveat:** GFW registry records end 2026-08-31, and registry flag coverage falls from 6.2k tankers (2023-06) to 4.4k (2026-06), because registry periods are tied to MMSI windows. Registry-based features after 2026-08 are all-missing; the last scored snapshot must use AIS-only flag features or stop at 2026-08.

**Source discovered:** the OpenSanctions statements export (9.4 GB, `default` collection) contains the enrichment-only PSC datasets that have no bulk file. Their links carry dated observations, so class society and ISM company at detention time are usable from 2019. P&I club appears only in the UA data (undated): still effectively unavailable.

**Coverage-leakage rule (new):** UA-derived links (owner/manager/P&I) exist only for vessels Ukraine has listed, so their presence alone reveals list membership. They may be used at snapshot t only if that vessel's UA listing was known at t (Wayback first capture ≤ t). They belong to the `lead_` family, not `static_`. The same check applies to sanctions-derived ownership links, which exist only for listed vessels.

## Phase 4: behavioural (done)
| Criterion | Status |
|---|---|
| GFW coverage check written up | ✅ below |
| events populated for the universe | ✅ `events.parquet`: 17,159 GFW vessel ids (9,955 universe tankers), 2022-01 → 2026-10. 623k loitering, 2.6M port visits (99% confidence 4), 5.5k gaps, 2.6k GFW encounters, **34,854 derived co-loitering pairs** (4,191 tankers), DMA transits/anchorage stays. `ais_presence.parquet`: 510k imo-months of AIS hours (9,916 tankers). |
| DMA strait-transit sample ≥ 12 months | ✅ **20 months**: every 3rd day 2025-02-27 → 2026-10-29 (204 days, 126 GB of cached zips), filtered to universe MMSIs/IMOs at 10-minute resolution (`data/processed/dma_daily/`). **9,651 Danish strait transits** (1,627 tankers) and 4,290 anchorage stays (744 tankers); `dma_quality.parquet` 33k tanker-days. |

### GFW coverage check (tankers)
Probed on 20 designated tankers, then confirmed on the full download:

| GFW dataset | Tanker coverage | Used for |
|---|---|---|
| `public-global-encounters-events` | **Effectively none** (13 tankers in total). GFW only pairs fishing / carrier / support / bunker vessels, so tanker–tanker STS is invisible. | Replaced by **co-loitering**: two universe tankers loitering within 1.5 km, overlapping ≥ 2 h, ≥ 5 km from port. 68% fall in an STS polygon (Riau EOPL, Fujairah OPL). Partners outside the universe (younger tankers) are missed. |
| `public-global-gaps-events` | **Sparse**: 5.5k events on 2,008 tankers in 5 years. The AIS-disabling model targets fishing vessels. | Kept, but no signal (AUC ≈ 0.50). The dark-period proxy is **monthly 4Wings AIS hours** instead (months < 72 h after first seen = dark). |
| `public-global-loitering-events` | ✅ 8,497 tankers | loitering counts/hours, in-STS-zone loitering, co-loitering |
| `public-global-port-visits-events` | ✅ 9,917 tankers | port visits by anchorage country (RUS / IRN / VEN) |

**Dataset versions.** Events are `v5.0` (all fetched on 2026-10-31). Presence and identity are pinned to **`v4.0`**: GFW moved `:latest` to v5.0 between 18 and 31 Oct, and v5 renames vessel type OTHER to OTHER_NON_FISHING, so the old filter silently returned cargo ships only (~220 universe tankers instead of ~9,300). Those 16 responses were deleted. The v4 identity vessel ids still resolve in the v5 events.

**PIT.** An event counts at t only if `observed_at = end_ts + 4 d ≤ t` (DMA: + 1 d) and it started in the window. A presence month counts only once published (month end + 4 d), so on the 1st of the month the latest usable month is t − 2 months. GFW re-runs its pipeline over history, so past events reflect today's algorithm: `pit_risk=medium`. Tests: `tests/test_events.py`.

**First look at behavioural signals** (univariate AUC per feature, 365-day window, unlisted tankers 12+ years at 8 quarterly snapshots 2024-01 → 2025-10; 70k vessel-snapshots, 1,614 positive; not model results):

| Feature (365 d) | All | Russia programs | Iran programs |
|---|---|---|---|
| Russian port visits | 0.76 | **0.90** | 0.51 |
| Loitering hours | 0.73 | 0.66 | **0.83** |
| Loitering in an STS zone | 0.66 | 0.58 | **0.80** |
| Co-loitering encounters | 0.65 | 0.58 | **0.76** |
| Share of encounter partners already designated | 0.65 | 0.59 | **0.75** |
| Fewer port visits overall (inverted) | 0.66 | 0.64 | 0.67 |
| Fewer AIS hours (inverted) | 0.56 | 0.59 | 0.51 |
| GFW AIS gaps | 0.51 | 0.51 | 0.51 |
| Iran / Venezuela port visits | ≈ 0.50 | | |
| DMA (snapshots 2025-07 → 2026-04): Danish strait transits | 0.55 | **0.61** (≥ 5,000 GT: 0.64) | 0.50 |
| DMA: laden outbound (northbound) transits | 0.54 | 0.59 (≥ 5,000 GT: 0.61) | 0.50 |
| DMA: several names on one MMSI in a day | 115 tanker-snapshots, 5.2% vs 1.4% designated | | |

The two programs look different: Russia-program vessels show up in Russian ports, while Iran-program vessels almost never show an Iranian port call (AIS off or spoofed at Kharg) but loiter and meet other tankers at Riau and Fujairah. The model should get the program-mix context through these features, not a program flag (which is label-derived).

**Caveats.**
- Co-loitering relies on GFW's loitering centroid. A side-by-side STS gives two centroids within ~1 km, but two tankers anchored in the same OPL queue also qualify. It is a proxy, not proof of a transfer.
- Port visits are by anchorage *country*: Crimean anchorages are coded by GFW, not by us, and terminal-level ports (`ports_of_interest.csv`) are not yet used.
- `behav_dma_days_*` (sampled days in the window) has AUC 0.41 only because it grows with calendar time: it is a clock, so **exclude it from the model**; keep it only to mask DMA features as missing.
- DMA covers only the Danish straits and only from 2025-02-27, so DMA features are missing for every 2023–24 snapshot (`behav_dma_days_*` = 0 means "not observed", not "no transits").

## Blockers
1. ~~GFW API token~~ resolved (in `.env`; used for Phase 2).
2. **OpenSanctions archive quote (owner action, non-blocking).** Reply drafted in `docs/private/opensanctions_quote_reply.md` (local only, not in the repo). Nothing waits on it.
3. **Phase 4 AIS for 2023–24 (owner decision).** DMA's archive starts 2025-02-27. Options: (a) GFW events + presence only for 2023–24, with DMA as a 2025+ add-on (recommended); (b) add NOAA 2024 (US waters only; few shadow-fleet tankers call there).

## Owner decisions (2026-10-18)
- **robots.txt:** keep the documented exemption for `data.opensanctions.org/datasets/` only (`cache.ROBOTS_EXEMPT`, citation inline). Everything else obeys robots.txt.
- **OpenSanctions history:** request drafted (above).
- **Evaluation window:** expanding window with the spec's rule (train on `as_of ≤ T_k − 180d`, test on `T_k`). The 2024 folds are reported as a "cold start" (only ~73 tanker positives in labels through 2024-05). Headline pooled metrics use folds from ~2025-01, when training holds ~300 positives.

- **OpenSanctions archive (2026-10-30):** support says historical exports need a commercial data-delivery token. Owner chose to ask for a low-volume quote (`docs/private/opensanctions_quote_reply.md` (local only, not in the repo)) without waiting on it. Phase 3 uses GFW identity history, the OpenSanctions statements export (first_seen for current values, from July 2021) and UA page dates. If a licence is bought, LICENSES.md must record it (it changes the "non-commercial only" framing for that source).
- **Universe scope (2026-10-30):** keep all 10,033 tankers with GT as a feature; report headline metrics overall **and** for ≥ 5,000 GT.
- **Build year (2026-10-30):** accept the IMO-number estimate with the `build_year_source` flag; report a sensitivity check on exact-build-year hulls plus a ±2-year eligibility band test.

## Leakage checklist (families built so far)
| Family | Could the value change because designation was imminent and known? | PIT handling |
|---|---|---|
| labels / first_designation | n/a (target). Listing dates are official publication dates. | `listings_as_of(t)` filters on `listing_date ≤ t` (tested). OFAC dates are action dates, not crawl dates. |
| lead_ (UK/EU/CA/AU/CH listing before OFAC) | No, these are public acts of other governments. | Official dates; `pit_risk=low`. |
| lead_ (UA War & Sanctions) | Possibly. GUR may add vessels after Western press coverage. | Wayback first capture is an upper bound, so the feature can only fire late. **`pit_risk=medium`**: no observations before 2024-11 (archive coverage starts then), so the feature reads 0 for all 2023–2024Q3 snapshots. That is a regime artefact; ablate it. |
| static_ (identity changes) | Possibly: flag/name changes often happen right before or after designation. Legitimate leading signal | AIS-period dates (low). Run the 30/60-day blind-window ablation. |
| psc_ | Unlikely to be driven by designation, but detention lists may be published late | Known from date + 14 days. Detention-only coverage biases toward the Asia-Pacific and Black Sea regions. |
| company links (UA, sanctions) | Yes: they exist only because of a listing | Gated by listing-known date. Counted as `lead_`. |
| flag_ (Paris MoU, false-flag, ITF, IMO) | False-flag reports may follow designations of ships under that flag (regulators react to the shadow fleet). It is a real public signal at the report date, not a label echo. | Paris list from valid_from; false-flag from first public report; ITF current-list-only (`pit_risk=medium`). Tested: neither switches on before its date. |
| registry consistency | Registry may update a flag after a designation-driven re-flag | Registry dates are tied to MMSI windows (`pit_risk=medium`); rows visible only if valid_from ≤ t. |
| GISIS lookups | Yes: current status, looked up after the fact | **Never used as a feature**; validation of the flag proxy only. |
| behav_ (GFW events, presence, DMA) | Partly: vessels may change routing or go dark once a designation looks likely, which is a real leading signal. Partner-designated share uses only partners listed ≤ t. | `observed_at = end_ts + lag ≤ t`; presence months only after publication; GFW history is re-derived by today's pipeline (`pit_risk=medium`). Run the 30-day-before ablation in Phase 6. |
| graph_ | not built yet | Phase 5 |
