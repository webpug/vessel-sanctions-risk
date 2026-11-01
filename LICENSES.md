# Data sources and terms

This repository is a **non-commercial research demo**. Several sources below forbid commercial use; this exact
pipeline cannot be run as a product without licensing commercial equivalents.

| Source | Used for | Terms (summary) | Access notes |
|---|---|---|---|
| OpenSanctions bulk data (`data.opensanctions.org`) | Labels, lead features, OpenSanctions relations, PSC detention lists | CC BY-NC 4.0; free for non-commercial use, commercial use needs a licence ([licensing](https://www.opensanctions.org/licensing/)) | `robots.txt` on the data host is `Disallow: /` (aimed at crawlers). The publisher's docs ([bulk updates](https://www.opensanctions.org/docs/bulk/updates/)) explicitly describe scripted fetching of `datasets/<version>/<dataset>/<file>`, re-fetching at most every 6 h. That one prefix is exempt in `src/vrisk/cache.py::ROBOTS_EXEMPT`; everything else respects robots.txt. Historical exports older than ~2 weeks return 403 (authenticated access on request). |
| OFAC SDN Changes archive (`treasury.gov/ofac/downloads/sdnnewYY.*`) | Exact OFAC vessel listing dates | US Government work, public domain | Yearly files, fetched once and cached. |
| Global Fishing Watch API v3 | Universe (presence + identity), encounters, loitering, gaps, port visits | Free token; **non-commercial only**; attribution required ([API docs](https://globalfishingwatch.org/our-apis/documentation)) | Quota 50k requests/day, 1.5M/month; one 4Wings report at a time. Cached under `data/raw/gfw/`. |
| IMO GISIS | FALSE-flag status, company particulars for hub nodes | Free public account; **no automated extraction** | Manual, logged lookups only (`vrisk gisis`), ≤ 300 approved entries. |
| IMO Legal Committee documents, IMO Member States page | `false_flag_reports.csv` (dates and scopes), `imo_members.csv` | Public documents | LEG 106/7, LEG 111/6 and imo.org pages cited row by row. Member page cached under `data/raw/imo/`. |
| Press reports (Lloyd's List, Insurance Day, Freight News, Maritime Gateway) | Dates of flag-State fraud notices in `false_flag_reports.csv` | Copyrighted; **cited only**, no text reproduced | Read via web search; only the date and the fact of the notice are recorded. |
| UK Companies House API | Officers, PSC, addresses | Open Government Licence v3; API key; 600 requests / 5 min | Key created by owner. |
| ICIJ Offshore Leaks | Offshore entities and officers | ODbL / CC BY-SA, with attribution [verify] | Bulk CSV (Phase 5). |
| OpenCorporates | Company name/jurisdiction normalisation | Free tier, share-alike open data licence [verify] | Optional. |
| Danish Maritime Authority AIS | Danish-straits transits, laden/ballast; universe recall check | Free re-use under the Danish PSI act; provided as-is, no liability ([DMA AIS data policy](https://www.dma.dk/safety-at-sea/navigational-information/ais-data/ais-data-management-policy-)) | Now at `http://aisdata.ais.dk/` (S3); rolling window from 2025-02-27. |
| NOAA Marine Cadastre AIS | US coastal AIS | Public domain | Low priority. |
| Paris / Tokyo / Abuja / Black Sea MoU | PSC detentions; Paris MoU White/Grey/Black flag lists (`paris_mou_wgb.csv`) | Published lists; per-site terms [verify] | Detentions via OpenSanctions copies. WGB PDFs cached under `data/raw/parismou/`; 2021–2024 from mirror copies (maritimecyprus.com, deutsche-flagge.de, safety4sea.com) because parismou.org moved its files. |
| Equasis | Manual spot-checks only (≤ 50 vessels) | Terms **prohibit automated extraction** | Never scraped; hand-entered CSV in `data/manual/`. |
| ITF flags-of-convenience list | `flags.csv` | Public web page | Current list only (retrieved 2026-10-18). |

Outputs rank risk and do not assert wrongdoing; see the disclaimer in README.md.
