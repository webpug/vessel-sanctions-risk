"""Human-paced, logged GISIS lookups. GISIS has no public API and must not be bulk-scraped.

This tool never contacts GISIS. It walks a person through a pre-approved list (<= 300 IMO/company entries,
data/manual/gisis_approved.csv), prints what to look up, and records the answers they type, with timestamps,
in data/manual/gisis_lookups.csv. Use it for (a) FALSE-flag status and (b) company particulars of graph hubs.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

import typer

from vrisk.config import MANUAL

MAX_ENTRIES = 300
APPROVED = MANUAL / "gisis_approved.csv"  # columns: kind (imo|company), key, reason
LOG = MANUAL / "gisis_lookups.csv"
FIELDS = ["looked_up_at", "kind", "key", "flag_status", "registered_owner", "owner_company_no", "ism_manager",
          "manager_company_no", "company_name", "company_address", "notes"]

app = typer.Typer(help=__doc__)


def load_approved(path: Path = APPROVED) -> list[dict]:
    with open(path) as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) > MAX_ENTRIES:
        raise ValueError(f"{path} has {len(rows)} entries; the approved cap is {MAX_ENTRIES}")
    return rows


def done_keys(path: Path = LOG) -> set[tuple[str, str]]:
    if not path.exists():
        return set()
    with open(path) as fh:
        return {(r["kind"], r["key"]) for r in csv.DictReader(fh)}


def record(row: dict, path: Path = LOG) -> None:
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in FIELDS})


VESSEL_SLOTS = 200  # the remaining 100 are reserved for graph-hub companies (Phase 5)


def draft_vessels(as_of: str, seed: int = 42, out: Path = APPROVED) -> list[dict]:
    """Draft the vessel part of the approved list: a stratified sample used to *validate* the flag-based false-flag
    proxy, not to build features (GISIS shows current status only, so it is not point-in-time)."""
    import pandas as pd

    from vrisk.build import flags
    from vrisk.config import PROCESSED

    vi = pd.read_parquet(PROCESSED / "vessel_identity.parquet")
    fr = flags.flag_risk_as_of(pd.read_parquet(PROCESSED / "flag_risk.parquet"), as_of)
    rc = flags.registry_consistency(vi, as_of)
    rc = rc[rc["ais_flag"].notna()]
    fflag = rc["ais_flag"].map(flags.normalize_flag).map(fr["false_flag_known"]).fillna(False).astype(bool)
    strata = [
        ("false_flag_known", rc[fflag], 100),
        ("registry_inconsistent", rc[~fflag & rc["registry_inconsistent"].fillna(False).astype(bool)], 50),
        ("control", rc[~fflag & ~rc["registry_inconsistent"].fillna(False).astype(bool)], 50),
    ]
    rows = []
    for name, df, n in strata:
        # stratify the false-flag sample by claimed flag so one registry cannot dominate
        if name == "false_flag_known":
            pick = (df.groupby("ais_flag", group_keys=False)
                      .apply(lambda g: g.sample(min(len(g), max(3, n * len(g) // len(df))), random_state=seed)))
            pick = pick.sample(min(n, len(pick)), random_state=seed)
        else:
            pick = df.sample(min(n, len(df)), random_state=seed)
        rows += [{"kind": "imo", "key": str(imo), "reason": f"{name}; ais_flag={r.ais_flag} at {as_of}"}
                 for imo, r in pick.iterrows()]
    rows = rows[:VESSEL_SLOTS]
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["kind", "key", "reason"])
        w.writeheader()
        w.writerows(rows)
    return rows


@app.command()
def run(limit: int = 10) -> None:
    """Prompt for the next `limit` pending lookups (do them by hand in the GISIS web UI)."""
    pending = [r for r in load_approved() if (r["kind"], r["key"]) not in done_keys()][:limit]
    for r in pending:
        typer.echo(f"\nGISIS lookup: {r['kind']} {r['key']}  ({r.get('reason', '')})")
        typer.echo("  Ship Particulars / Company Particulars module; leave blank if not shown.")
        row = {"looked_up_at": datetime.now(timezone.utc).isoformat(), "kind": r["kind"], "key": r["key"]}
        fields = (["flag_status", "registered_owner", "owner_company_no", "ism_manager", "manager_company_no"]
                  if r["kind"] == "imo" else ["company_name", "company_address"])
        for f in [*fields, "notes"]:
            row[f] = typer.prompt(f"  {f}", default="", show_default=False)
        record(row)
    typer.echo(f"\nlogged {len(pending)} lookups to {LOG}")


if __name__ == "__main__":
    app()
