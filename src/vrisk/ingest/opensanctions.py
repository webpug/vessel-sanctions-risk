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
ALL_DATASETS = [*OS_LABEL_DATASETS, *OS_FEATURE_DATASETS, *OS_PSC_DATASETS]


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


def iter_entities(path: Path) -> Iterator[dict]:
    with open(path) as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)
