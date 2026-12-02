"""vrisk command line: `uv run vrisk <command>`."""

from __future__ import annotations

import json

import typer

app = typer.Typer(no_args_is_help=True)

# A few publicly designated tankers for the GFW smoke test (OFAC/UK/EU-listed, so naming them is fine).
GFW_SAMPLE_IMOS = [9253325, 9546722]


@app.command()
def data(force: bool = typer.Option(False, "--force", help="Re-download even if cached")) -> None:
    """Download raw sources into data/raw/<source>/<date>/ (cached)."""
    from vrisk.ingest import gfw, ofac_changes, opensanctions, wayback

    opensanctions.download(force=force)
    opensanctions.download_statements(force=force)
    ofac_changes.download(force=force)
    wayback.download(force=force)
    gfw.download_sample(GFW_SAMPLE_IMOS, force=force)


@app.command()
def labels() -> None:
    """Build listings, labels, first_designation (Phase 1)."""
    from vrisk.build import labels as lb
    from vrisk.ingest import ofac_changes, wayback

    ofac_changes.build()
    wayback.build()
    tables = lb.build()
    typer.echo(json.dumps(lb.summary(tables), indent=2))


@app.command()
def universe(resolve: bool = typer.Option(True, help="Run GFW identity lookups (slow; cached)")) -> None:
    """Build the tanker universe (Phase 2)."""
    import pandas as pd

    from vrisk.build import universe as uv
    from vrisk.config import FIGURES, PROCESSED

    tables = uv.build(resolve=resolve)
    if "vessels" in tables:
        rep = uv.coverage_report(tables["vessels"], pd.read_parquet(PROCESSED / "first_designation.parquet"),
                                 tables["candidates"])
        FIGURES.mkdir(parents=True, exist_ok=True)
        (FIGURES / "universe_coverage.json").write_text(json.dumps(rep, indent=2, default=str))
        rep.pop("missing_labeled_imos")
        typer.echo(json.dumps(rep, indent=2, default=str))


@app.command()
def static() -> None:
    """Phase 3: identity history, PSC, company links, flag reference and flag_risk."""
    from vrisk.build import company_links, flags, identity, psc

    vi = identity.build()
    typer.echo(f"vessel_identity: {len(vi):,} rows")
    p = psc.build()
    typer.echo(f"psc: {len(p['psc']):,} detentions, psc_links: {len(p['psc_links']):,}")
    cl = company_links.build()
    typer.echo(f"company_links: {len(cl):,}")
    f = flags.build()
    typer.echo(f"flags: {len(f['flags'])}, paris_mou_wgb: {len(f['wgb'])}, flag_risk: {len(f['flag_risk']):,}")


@app.command()
def behav(download: bool = typer.Option(False, "--download", help="Fetch missing GFW events/presence and DMA days"),
          force: bool = typer.Option(False, "--force", help="Re-download even if cached")) -> None:
    """Phase 4: GFW events and presence, DMA strait-transit sample -> events, ais_presence, dma_quality."""
    from datetime import date

    from vrisk.build import events
    from vrisk.ingest import dma, gfw

    if download:
        gfw.download_events(events.gfw_vessel_ids()["vessel_id"].tolist(), force=force)
        month = date(2022, 1, 1)
        while month < date.today().replace(day=1):
            nxt = date(month.year + month.month // 12, month.month % 12 + 1, 1)
            gfw.presence_by_vessel(month, nxt, force=force)
            month = nxt
        dma.download_sample(force=force)
    out = events.build()
    ev = out["events"]
    typer.echo(ev.groupby(["source", "event_type"]).size().to_string())
    typer.echo(f"ais_presence: {len(out['ais_presence']):,} imo-months, dma_quality: {len(out['dma_quality']):,}")


@app.command()
def gisis(limit: int = 10) -> None:
    """Manual, logged GISIS lookups against the approved list."""
    from vrisk.ingest import gisis_manual

    gisis_manual.run(limit)


@app.command("archive-os")
def archive_os(
    statements: bool = typer.Option(None, "--statements/--no-statements",
                                    help="Force or skip the weekly filtered statements copy (default: if due)"),
    force: bool = typer.Option(False, "--force", help="Save every dataset even if its version is unchanged"),
) -> None:
    """Daily dated OpenSanctions archive (#16): FtM per dataset, maritime CSV, weekly filtered statements."""
    from vrisk.ingest import os_archive

    s = os_archive.run(statements=statements, force=force)
    saved = [r["dataset"] for r in s["ftm"] if r["status"] == "saved"]
    typer.echo(f"{s['date']}: saved {len(saved)}/{len(s['ftm'])} datasets ({', '.join(saved) or 'none changed'}); "
               f"statements: {s.get('statements', {}).get('status', 'not due')}")


if __name__ == "__main__":
    app()
