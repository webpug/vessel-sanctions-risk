"""Phase 1 label charts: tanker listings per year by authority, and first designations per quarter."""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from vrisk.config import FIGURES, PROCESSED

TANKERS = ["crude", "chem_product", "product"]
AUTHORITIES = ["OFAC", "EU", "UK"]
# Reference palette slots 1-3 (validated light-mode); identity also carried by panel titles.
COLORS = {"OFAC": "#2a78d6", "EU": "#eb6834", "UK": "#1baf7a"}
INK, MUTED, GRID, SURFACE = "#1f1f1e", "#6b6a64", "#e4e3de", "#fcfcfb"
DISCLAIMER = "Research demo. Counts of public designations; not an allegation about any vessel."


def _style(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9, length=0)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def listings_by_year(listings: pd.DataFrame) -> pd.DataFrame:
    tank = listings[listings["vessel_category"].isin(TANKERS) & listings["authority"].isin(AUTHORITIES)]
    tank = tank.dropna(subset=["listing_date"])
    first_per_auth = tank.groupby(["imo", "authority"])["listing_date"].min().reset_index()
    first_per_auth["year"] = pd.to_datetime(first_per_auth["listing_date"]).dt.year
    return first_per_auth.pivot_table(index="year", columns="authority", values="imo", aggfunc="count",
                                      fill_value=0)[AUTHORITIES]


def plot_listings_by_year(table: pd.DataFrame, path) -> None:
    years = [y for y in table.index if y >= 2016]
    table = table.loc[years]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6), sharey=True, facecolor=SURFACE)
    for ax, auth in zip(axes, AUTHORITIES):
        _style(ax)
        vals = table[auth]
        ax.bar(vals.index, vals.values, width=0.72, color=COLORS[auth])
        ax.set_title(auth, loc="left", color=INK, fontsize=11, fontweight="bold")
        peak = vals.idxmax()
        ax.annotate(f"{vals[peak]}", (peak, vals[peak]), xytext=(0, 3), textcoords="offset points",
                    ha="center", color=INK, fontsize=9)
        ax.set_xticks([y for y in years if y % 2 == 0])
    axes[0].set_ylabel("tanker IMOs first listed", color=MUTED, fontsize=9)
    fig.suptitle("Tanker listings per year, by authority (first listing per authority)", x=0.01, ha="left",
                 color=INK, fontsize=12)
    fig.text(0.01, 0.01, DISCLAIMER, color=MUTED, fontsize=8)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95))
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def first_designation_by_quarter(first: pd.DataFrame) -> pd.DataFrame:
    tank = first[first["vessel_category"].isin(TANKERS)].dropna(subset=["first_listed_date"]).copy()
    tank["quarter"] = pd.PeriodIndex(pd.to_datetime(tank["first_listed_date"]), freq="Q")
    return tank.pivot_table(index="quarter", columns="first_authority", values="imo", aggfunc="count",
                            fill_value=0).reindex(columns=AUTHORITIES, fill_value=0)


def plot_first_by_quarter(table: pd.DataFrame, path) -> None:
    table = table[table.index >= pd.Period("2022Q1", "Q")]
    fig, axes = plt.subplots(3, 1, figsize=(10, 6), sharex=True, sharey=True, facecolor=SURFACE)
    x = range(len(table))
    for ax, auth in zip(axes, AUTHORITIES):
        _style(ax)
        ax.bar(x, table[auth].values, width=0.72, color=COLORS[auth])
        ax.set_title(f"First designated by {auth}", loc="left", color=INK, fontsize=10, fontweight="bold")
    axes[-1].set_xticks(list(x)[::2])
    axes[-1].set_xticklabels([str(q) for q in table.index][::2], rotation=0)
    axes[1].set_ylabel("tanker IMOs", color=MUTED, fontsize=9)
    fig.suptitle("Positive events: first OFAC/EU/UK designation of a tanker, by quarter", x=0.01, ha="left",
                 color=INK, fontsize=12)
    fig.text(0.01, 0.01, DISCLAIMER + " Train window ends 2023-12; evaluation window 2024+.", color=MUTED,
             fontsize=8)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95))
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    listings = pd.read_parquet(PROCESSED / "listings.parquet")
    first = pd.read_parquet(PROCESSED / "first_designation.parquet")
    by_year = listings_by_year(listings)
    by_year.to_csv(FIGURES / "labels_by_authority_year.csv")
    plot_listings_by_year(by_year, FIGURES / "labels_by_authority_year.png")
    by_q = first_designation_by_quarter(first)
    by_q.to_csv(FIGURES / "first_designation_by_quarter.csv")
    plot_first_by_quarter(by_q, FIGURES / "first_designation_by_quarter.png")
    print(by_year.to_string())


if __name__ == "__main__":
    main()
