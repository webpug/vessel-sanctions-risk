"""Project-wide paths and constants."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
REFERENCE = DATA / "reference"
MANUAL = DATA / "manual"
REPORTS = ROOT / "reports"
FIGURES = REPORTS / "figures"

USER_AGENT = "vrisk-research-demo/0.1 (non-commercial research; contact via repo owner)"

# Label authorities: first designation = min listing date across these.
LABEL_AUTHORITIES = {"OFAC", "EU", "UK"}

# OpenSanctions dataset ID -> authority code. IDs verified against the catalog on 2026-10-18
# (gb_hmt_sanctions was retired; the UK list is now gb_fcdo_sanctions).
OS_LABEL_DATASETS = {
    "us_ofac_sdn": "OFAC",
    "eu_fsf": "EU",
    "gb_fcdo_sanctions": "UK",
}
OS_FEATURE_DATASETS = {
    "ca_dfatd_sema_sanctions": "CA",
    "au_dfat_sanctions": "AU",
    "ch_seco_sanctions": "CH",
    "nz_russia_sanctions": "NZ",
    "ua_war_sanctions": "UA",  # Ukraine War & Sanctions shadow-fleet list: feature, never a label
}
# The ext_*_psc inspection datasets (Tokyo/Abuja/Black Sea) are enrichment-only and publish no bulk export
# (checked 2026-10-18), so only the detention/banned lists are downloadable.
OS_PSC_DATASETS = [
    "tokyo_mou_detention",
    "abuja_mou_detention",
    "black_sea_mou_detention",
    "paris_mou_banned",
]

SNAPSHOT_START = date(2023, 1, 1)
TRAIN_END = date(2023, 12, 1)
HORIZON_DAYS = 180
MIN_AGE_YEARS = 12

GFW_API_TOKEN = os.getenv("GFW_API_TOKEN")
COMPANIES_HOUSE_API_KEY = os.getenv("COMPANIES_HOUSE_API_KEY")
