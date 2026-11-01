"""First Wayback Machine capture of each Ukraine War & Sanctions vessel page (CDX API).

OpenSanctions re-keyed ua_war_sanctions in 2026-06, so its first_seen carries no listing history. The earliest
archive.org capture of a vessel's portal page is an upper bound on when that listing was public: using it as the
"known by" date can only under-credit the UA list (late), never leak it early.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from vrisk.cache import fetch
from vrisk.config import PROCESSED

SOURCE = "wayback"
CDX = "https://web.archive.org/cdx/search/cdx"
HOST = "war-sanctions.gur.gov.ua"
SECTIONS = ["ships", "shadow-fleet"]
LANGS = ["en", "uk", "ru"]
PAGE_RE = re.compile(r"/transport/(ships|shadow-fleet)/(\d+)")


def download(force: bool = False) -> list[Path]:
    paths = []
    for lang in LANGS:
        for section in SECTIONS:
            params = {"url": f"{HOST}/{lang}/transport/{section}/", "matchType": "prefix",
                      "fl": "original,timestamp,statuscode", "collapse": "urlkey", "limit": "50000"}
            paths.append(fetch(CDX, SOURCE, f"cdx_{lang}_{section}.txt", force=force, params=params,
                               min_interval=5.0))
    return paths


def parse_cdx(text: str) -> pd.DataFrame:
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        m = PAGE_RE.search(parts[0])
        if m and (len(parts) < 3 or parts[2] in {"200", "-"}):
            rows.append({"section": m.group(1), "page_id": int(m.group(2)),
                         "captured": pd.to_datetime(parts[1][:8], format="%Y%m%d").date()})
    return pd.DataFrame(rows, columns=["section", "page_id", "captured"])


def build(out_dir: Path = PROCESSED, paths: list[Path] | None = None) -> pd.DataFrame:
    frames = [parse_cdx(p.read_text()) for p in (paths or download())]
    df = pd.concat(frames, ignore_index=True)
    first = df.groupby(["section", "page_id"], as_index=False)["captured"].min().rename(
        columns={"captured": "first_capture"})
    out_dir.mkdir(parents=True, exist_ok=True)
    first.to_parquet(out_dir / "ua_wayback_first_capture.parquet", index=False)
    return first
