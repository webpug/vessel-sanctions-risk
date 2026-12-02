"""Our own dated OpenSanctions archive (#16).

OpenSanctions only serves the `latest` exports anonymously; dated history needs a paid licence we declined (#4).
So we keep our own copy, starting 2026-12-02:

- daily: `entities.ftm.json` for every dataset the pipeline reads, plus its `index.json` (version, checksums) and
  the `maritime` collection CSV. A dataset whose content checksum hasn't changed since the last save is not stored again.
- weekly: the `default` collection statements export (9.6 GB), filtered to the same datasets plus the PSC
  inspection datasets and saved as zstd parquet. Statements carry `first_seen`/`last_seen`, so a weekly copy
  loses nothing the daily FtM files don't already hold; the daily files catch values that disappear.

Layout: data/raw/opensanctions_archive/<YYYY-MM-DD>/ with a _manifest.jsonl per day and a top-level
_versions.json that records the last saved version per dataset. Kept apart from data/raw/opensanctions/ so the
`latest`-based cache lookups (find_cached / latest_dir) are unaffected.

Licence: CC BY-NC 4.0. For our own analysis only; never redistributed (the S3 bucket is private).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import duckdb
import requests

from vrisk.build.company_links import REL_DATASETS
from vrisk.build.psc import PSC_DATASETS
from vrisk.cache import allowed_by_robots, throttle
from vrisk.config import RAW, USER_AGENT
from vrisk.ingest.opensanctions import ALL_DATASETS, BASE

ROOT = RAW / "opensanctions_archive"
ARCHIVE_DATASETS = sorted({*ALL_DATASETS, "eu_sanctions", "un_1718_vessels"})
STATEMENT_DATASETS = sorted({*ARCHIVE_DATASETS, *PSC_DATASETS, *REL_DATASETS})
STATEMENTS_EVERY_DAYS = 7
HOST = "data.opensanctions.org"


def _get(url: str, *, stream: bool = False) -> requests.Response:
    if not allowed_by_robots(url):
        raise PermissionError(f"robots.txt disallows {url}")
    for attempt in range(5):
        throttle(HOST, 2.0)
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, stream=stream, timeout=300)
        if resp.status_code in {429, 500, 502, 503, 504} and attempt < 4:
            time.sleep(min(float(resp.headers.get("Retry-After") or 2 ** (attempt + 3)), 300))
            continue
        resp.raise_for_status()
        return resp
    raise RuntimeError(f"unreachable: {url}")


def _stream_to(url: str, out: Path, *, compress: bool) -> tuple[str, int]:
    """Stream url to out (gzip if compress); return (sha1 of the uncompressed bytes, uncompressed size)."""
    sha1, size = hashlib.sha1(), 0
    tmp = out.with_suffix(out.suffix + ".part")
    with _get(url, stream=True) as resp:
        opener = gzip.open(tmp, "wb", compresslevel=6) if compress else open(tmp, "wb")
        with opener as fh:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                sha1.update(chunk)
                size += len(chunk)
                fh.write(chunk)
    tmp.rename(out)
    return sha1.hexdigest(), size


def _load_versions(root: Path) -> dict:
    p = root / "_versions.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _log(day_dir: Path, record: dict) -> None:
    with open(day_dir / "_manifest.jsonl", "a") as fh:
        fh.write(json.dumps({**record, "logged_at": time.time()}) + "\n")


def archive_ftm(day_dir: Path, versions: dict, force: bool = False) -> list[dict]:
    """Save each dataset's entities.ftm.json (gzipped) and index.json when its version changed."""
    out = []
    for ds in ARCHIVE_DATASETS:
        idx = _get(f"{BASE}/{ds}/index.json").json()
        version = idx.get("version")
        res = next((r for r in idx.get("resources", []) if r["name"] == "entities.ftm.json"), None)
        rec = {"dataset": ds, "version": version, "last_change": idx.get("last_change")}
        if res is None:
            rec["status"] = "no_ftm_export"
        elif not force and res.get("checksum") and versions.get(ds, {}).get("checksum") == res["checksum"]:
            # OpenSanctions bumps `version` on every export run, so compare content checksums instead.
            rec |= {"status": "unchanged", "saved_on": versions[ds]["saved_on"]}
        else:
            (day_dir / f"{ds}.index.json").write_text(json.dumps(idx, indent=1))
            sha1, size = _stream_to(f"{BASE}/{ds}/entities.ftm.json", day_dir / f"{ds}.entities.ftm.json.gz",
                                    compress=True)
            # If OpenSanctions published a new version mid-download, the checksum won't match the index we read;
            # keep the file (it is still a real published state) and flag it.
            rec |= {"status": "saved", "sha1": sha1, "bytes": size,
                    "checksum_ok": res.get("checksum") in (None, sha1)}
            versions[ds] = {"version": version, "checksum": sha1, "saved_on": day_dir.name}
        _log(day_dir, rec)
        out.append(rec)
    return out


def archive_maritime(day_dir: Path) -> dict:
    idx = _get(f"{BASE}/maritime/index.json").json()
    (day_dir / "maritime.index.json").write_text(json.dumps(idx, indent=1))
    sha1, size = _stream_to(f"{BASE}/maritime/maritime.csv", day_dir / "maritime.csv.gz", compress=True)
    rec = {"dataset": "maritime", "version": idx.get("version"), "status": "saved", "sha1": sha1, "bytes": size}
    _log(day_dir, rec)
    return rec


def statements_due(root: Path, today: date) -> bool:
    saved = sorted(root.glob("*/default.statements.filtered.parquet"))
    if not saved:
        return True
    return (today - date.fromisoformat(saved[-1].parent.name)) >= timedelta(days=STATEMENTS_EVERY_DAYS)


def archive_statements(day_dir: Path) -> dict:
    """Download the full statements CSV to a temp file, keep only our datasets as zstd parquet, delete the CSV."""
    idx = _get(f"{BASE}/default/index.json").json()
    tmp = day_dir / "default.statements.csv.tmp"
    try:
        _, size = _stream_to(f"{BASE}/default/statements.csv", tmp, compress=False)
        out = day_dir / "default.statements.filtered.parquet"
        ds = ",".join(f"'{d}'" for d in STATEMENT_DATASETS)
        con = duckdb.connect()
        con.execute(f"""
            COPY (SELECT * FROM read_csv_auto('{tmp}', header=true, all_varchar=true) WHERE dataset IN ({ds}))
            TO '{out}' (FORMAT parquet, COMPRESSION zstd)""")
        rows = con.execute(f"SELECT count(*) FROM '{out}'").fetchone()[0]
    finally:
        tmp.unlink(missing_ok=True)
        Path(str(tmp) + ".part").unlink(missing_ok=True)
    rec = {"dataset": "default/statements", "version": idx.get("version"), "status": "saved",
           "source_bytes": size, "rows": rows, "datasets": STATEMENT_DATASETS}
    _log(day_dir, rec)
    return rec


def run(today: date | None = None, root: Path = ROOT, statements: bool | None = None,
        force: bool = False) -> dict:
    """One archive pass. statements=None means 'only if the last filtered copy is 7+ days old'."""
    today = today or date.today()
    day_dir = root / today.isoformat()
    day_dir.mkdir(parents=True, exist_ok=True)
    versions = _load_versions(root)
    summary = {"date": today.isoformat(), "ftm": archive_ftm(day_dir, versions, force=force)}
    (root / "_versions.json").write_text(json.dumps(versions, indent=1, sort_keys=True))
    summary["maritime"] = archive_maritime(day_dir)
    if statements or (statements is None and statements_due(root, today)):
        if shutil.disk_usage(day_dir).free < 25e9:
            summary["statements"] = {"status": "skipped_low_disk"}
            _log(day_dir, {"dataset": "default/statements", **summary["statements"]})
        else:
            summary["statements"] = archive_statements(day_dir)
    return summary
