# vrisk: pre-designation vessel sanctions risk (research demo)

> **Disclaimer.** This is a non-commercial research demo. Scores rank vessels by similarity to vessels that were
> later sanctioned, using public data. A score is **not** an allegation of wrongdoing, and designation is a
> political act that the model cannot predict exactly. Do not use these outputs for compliance decisions. Only
> vessels that are already designated are ever named.

The question: can public data identify old (12+ years) crude/product/chemical tankers **before** OFAC, the EU or the
UK first designate them? The target is a first designation within 180 days of a monthly snapshot (2023-01 onward),
evaluated strictly point-in-time with expanding-window folds.

- [SPEC.md](SPEC.md): the full design.
- [STATUS.md](STATUS.md): results so far, blockers, owner decisions and the leakage checklist.
- [LICENSES.md](LICENSES.md): terms for every data source. Several are **non-commercial only**.
- GitHub issues: the remaining work (Phases 5–7) and the open decisions.

**Progress:** Phases 0–4 are done (scaffold, labels, tanker universe, static/flag features, behavioural features).
Phases 5 (ownership graph), 6 (snapshots, model, evaluation) and 7 (app, write-up) are open.

## Running it on a new machine

### 1. Requirements
- Linux or macOS, Python 3.12 via [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`).
- **Disk: about 160 GB free** for a full rebuild (the Danish AIS sample is 126 GB of zips, GFW responses 11 GB,
  OpenSanctions 9 GB, processed tables 0.4 GB). Phases 1–3 alone need about 21 GB.
- Time: a full download takes most of a day, mainly the GFW event pulls (~3,400 requests) and the 204 Danish AIS
  days. Every download is cached, so an interrupted run resumes where it stopped.

### 2. Keys you need to provision yourself
No keys are in this repository. Copy the template and fill in your own:

```bash
cp .env.example .env      # .env is gitignored; never commit it
```

| Variable | Needed for | How to get it | Cost / terms |
|---|---|---|---|
| `GFW_API_TOKEN` | Phase 2 universe, Phase 4 events and AIS presence | Register at [globalfishingwatch.org/our-apis](https://globalfishingwatch.org/our-apis/), then request an API access token (approval can take a few days). | Free; **non-commercial use only**; attribution required. Quota 50k requests/day. |
| `COMPANIES_HOUSE_API_KEY` | Phase 5 company graph (UK officers / PSC) | Create an account at [developer.company-information.service.gov.uk](https://developer.company-information.service.gov.uk/), register an application, create a **REST** API key. | Free; Open Government Licence; 600 requests per 5 minutes. |

No key is needed for OpenSanctions bulk files, the OFAC SDN Changes archive, the Wayback Machine, or Danish
Maritime Authority AIS.

Accounts used **manually only** (no key, never scripted):
- **IMO GISIS** (free public account at [gisis.imo.org](https://gisis.imo.org/)): `uv run vrisk gisis --limit 10`
  walks you through logged lookups against `data/manual/gisis_approved.csv` (≤ 300 entries, validation only).
  GISIS forbids automated extraction.
- **Equasis**: manual spot-checks only (≤ 50 vessels), hand-entered into `data/manual/`. Never scrape it.

### 3. Get the data (S3)
`data/raw/` and `data/processed/` are not in git (~156 GB). A full copy lives in a **private** S3 bucket,
`s3://vessel-sanctions-risk-data-032798695459/maritime-analysis/data/` (region **us-east-2 only**; other regions are
denied by account policy). Credentials come from 1Password through `op run --env-file=ops/aws.env`; if you have AWS
keys another way, export `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` and add `OP=` to the commands.

```bash
make pull-data                                   # data/processed (≈0.4 GB): enough for Phase 5+ work
make pull-data PULL="processed raw/opensanctions" # add more prefixes as needed
make pull-raw SRC=gfw                            # one raw source (gfw 11 GB, opensanctions 9.7 GB, dma 126 GB)
make push-data                                   # upload new outputs (never deletes remote files)
```

| Prefix | Size | Needed for |
|---|---|---|
| `processed/` | 0.4 GB | everything after Phase 4 (snapshots, model, app) |
| `raw/opensanctions/` | 9.7 GB | rebuilding labels / PSC / company links |
| `raw/opensanctions_archive/` | grows ~0.1–0.2 GB/week | our own dated OpenSanctions history (#16) |
| `raw/gfw/` | 11 GB | rebuilding the universe and `behav_` features |
| `raw/dma/` | 126 GB | rebuilding the Danish-strait features only |
| `raw/{ofac_changes,wayback,imo,parismou}/` | small | labels, UA lead history, build years, Paris MoU lists |

In a git worktree or fork session on the same machine, `ln -s <main checkout>/data/raw data/raw` (and the same for
`processed`) is faster than pulling.

**Dated OpenSanctions archive.** OpenSanctions only serves its latest exports for free, so we keep our own dated
copies from 2026-12-02: `make archive-os` (run daily by the systemd user timer in `ops/systemd/`, see that folder)
saves every dataset the pipeline reads whenever its version changed, plus a weekly filtered statements copy, into
`data/raw/opensanctions_archive/<date>/`. Install the timer with
`cp ops/systemd/* ~/.config/systemd/user/ && systemctl --user enable --now vrisk-archive-os.timer`.

### 4. Build
```bash
uv sync                 # pinned dependencies from uv.lock
make test               # 42 offline tests, no keys needed

make data               # Phase 0: OpenSanctions, OFAC changes, Wayback CDX, GFW smoke test
make labels             # Phase 1: listings, labels, first_designation
make figures            # label charts in reports/figures/
make universe           # Phase 2: tanker universe (needs GFW_API_TOKEN)
make static             # Phase 3: identity history, PSC, company links, flag risk
make behav              # Phase 4: GFW events + presence, DMA AIS sample, events table (needs GFW_API_TOKEN)
```

Downloads land in `data/raw/<source>/<download_date>/` with a `_manifest.jsonl`, and a cached file is never
re-fetched unless you pass `FORCE=1` (`make data FORCE=1`) or `--force`. Requests are throttled per host and obey
robots.txt, with one documented exemption for the OpenSanctions bulk prefix (see LICENSES.md). Processed tables are
written to `data/processed/`. Neither directory is committed.

### 5. Reproducibility caveats
- **OpenSanctions serves only its latest exports** (archives older than ~2 weeks need a commercial token). A rebuild
  today uses today's lists, so counts will differ slightly from STATUS.md, which was built from the 2026-10-18 export
  (statements export 2026-10-30). From 2026-12-02 our own dated copies in `raw/opensanctions_archive/` remove
  this drift for later dates (#16). Listing dates come from official sources (OFAC SDN Changes, EU/UK listing dates),
  so labels for past designations are stable.
- **GFW dataset versions are pinned** in `src/vrisk/ingest/gfw.py` (presence/identity `v4.0`, events `v5.0`). If GFW
  retires v4.0, the universe filter must be revisited (v5 renames vessel type OTHER to OTHER_NON_FISHING).
- **DMA AIS is a rolling archive** that currently starts 2025-02-27; the sample takes every 3rd day from then.
- Reference tables in `data/reference/` (flags, Paris MoU lists, false-flag reports, STS zones, ports) are hand-curated
  with a citation per row, and are committed so they don't need re-deriving.

## Layout
```
src/vrisk/ingest/    downloaders (OpenSanctions, OFAC changes, Wayback, GFW, DMA, manual GISIS tool)
src/vrisk/build/     processed tables (labels, universe, identity, PSC, company links, flags, events)
src/vrisk/features/  per-(imo, as_of) features (behav_ so far)
src/vrisk/model/     LightGBM + baselines                   [Phase 6]
src/vrisk/eval/      expanding-window evaluation, figures
src/vrisk/app/       Streamlit app                          [Phase 7]
data/reference/      hand-curated flags, ports, STS zones, choke points (with citations)
data/manual/         GISIS approved list; hand-entered spot-checks
tests/               offline unit tests with small fixtures
```

## Data licences
See [LICENSES.md](LICENSES.md). OpenSanctions data is CC BY-NC 4.0 and GFW data is non-commercial: this pipeline
cannot be run as a product without licensing commercial equivalents. The small OpenSanctions extracts under
`tests/fixtures/` are redistributed under CC BY-NC 4.0 with attribution to OpenSanctions.
