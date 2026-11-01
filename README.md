# vrisk: pre-designation vessel sanctions risk (research demo)

> **Disclaimer.** This is a non-commercial research demo. Scores rank vessels by similarity to vessels that were
> later sanctioned, using public data. A score is **not** an allegation of wrongdoing, and designation is a
> political act that the model cannot predict exactly. Do not use these outputs for compliance decisions.

The question: can public data identify old crude/product/chemical tankers **before** OFAC, the EU or the UK first
designate them? The target is first designation within 180 days of a monthly snapshot, evaluated strictly
point-in-time with rolling-origin folds. See [SPEC.md](SPEC.md) for the full design and [STATUS.md](STATUS.md) for
progress, blockers and the leakage checklist.

## Setup
```bash
uv sync                      # Python 3.12, pinned deps
cp .env.example .env         # add GFW_API_TOKEN, COMPANIES_HOUSE_API_KEY
make data                    # cached downloads into data/raw/<source>/<date>/ (FORCE=1 to re-fetch)
make labels                  # Phase 1 tables in data/processed/
make figures                 # label charts in reports/figures/
make test
```

## Layout
```
src/vrisk/ingest/    downloaders (OpenSanctions, OFAC changes, GFW, manual GISIS tool)
src/vrisk/build/     processed tables (labels, ...)
src/vrisk/features/  per-(imo, as_of) features            [Phase 3+]
src/vrisk/model/     LightGBM + baselines                   [Phase 6]
src/vrisk/eval/      rolling-origin evaluation, figures
src/vrisk/app/       Streamlit app                          [Phase 7]
data/reference/      hand-curated flags, ports, STS zones, choke points (with citations)
data/manual/         hand-entered GISIS / Equasis spot-checks
```

## Data licences
See [LICENSES.md](LICENSES.md). Several sources are non-commercial only.
