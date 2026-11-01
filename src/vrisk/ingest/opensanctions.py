"""OpenSanctions bulk FtM downloads (non-commercial licence: CC BY-NC 4.0)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import requests

from vrisk.cache import fetch, find_cached
from vrisk.config import OS_FEATURE_DATASETS, OS_LABEL_DATASETS, OS_PSC_DATASETS, USER_AGENT

BASE = "https://data.opensanctions.org/datasets/latest"
SOURCE = "opensanctions"
# EU vessel listings live in eu_journal_sanctions / eu_sanctions_map (eu_fsf has ~2 vessels); press releases date
# the OFAC fallback; both feed labels and the universe.
EXTRA_DATASETS = ["eu_journal_sanctions", "eu_sanctions_map", "us_ofac_press_releases"]
ALL_DATASETS = [*OS_LABEL_DATASETS, *OS_FEATURE_DATASETS, *OS_PSC_DATASETS, *EXTRA_DATASETS]


def has_ftm_export(dataset: str) -> bool:
    resp = requests.get(f"{BASE}/{dataset}/index.json", headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    return any(r["name"] == "entities.ftm.json" for r in resp.json().get("resources", []))


def download(datasets: list[str] | None = None, force: bool = False) -> dict[str, Path]:
    paths = {}
    for ds in datasets or ALL_DATASETS:
        name = f"{ds}.entities.ftm.json"
        cached = find_cached(SOURCE, name)
        if cached is not None and not force:
            paths[ds] = cached
        elif has_ftm_export(ds):
            paths[ds] = fetch(f"{BASE}/{ds}/entities.ftm.json", SOURCE, name, force=force)
        else:
            print(f"[opensanctions] {ds}: no entities.ftm.json export, skipped")
    return paths


def download_statements(force: bool = False) -> Path:
    """The `default` collection statements export (~9.4 GB CSV). Phase 3 reads PSC inspections and dated
    vessel-company relations from it; neither has a per-dataset bulk file."""
    return fetch(f"{BASE}/default/statements.csv", SOURCE, "default.statements.csv", force=force)


def iter_entities(path: Path) -> Iterator[dict]:
    with open(path) as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)
