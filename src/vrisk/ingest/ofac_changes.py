"""OFAC yearly "SDN Changes" files (US government work, public domain).

https://ofac.treasury.gov/specially-designated-nationals-list-sdn-list/archive-of-changes-to-the-sdn-list
Text files exist through 2023; 2024+ are PDF only. Each file is a sequence of dated blocks
("01/05/23:") containing sections "The following [PROGRAM] entries have been added|changed|removed".
We extract (imo, action, action_date, program) for every vessel IMO mentioned in a section.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from vrisk.cache import fetch, find_cached
from vrisk.config import PROCESSED
from vrisk.build.labels import normalize_imo

SOURCE = "ofac_changes"
BASE = "https://www.treasury.gov/ofac/downloads"
TXT_YEARS = range(2010, 2024)
PDF_YEARS = range(2024, date.today().year + 1)

# Text files: "01/05/23:"; PDF extracts (2024+): "• 01/03/25".
DATE_RE = re.compile(r"^(?:[•\-*]\s*)?(\d{2}/\d{2}/\d{2,4}):?\s*$")
# Case-sensitive "The following" and a bounded gap: a lazy unbounded match latched onto footnotes like
# "the following link: ..." and swallowed whole sections of vessel additions.
SECTION_RE = re.compile(r"The following\s*((?:\[[^\]]*\]\s*)*)[^.:]{0,120}?(?:has|have)\s+been\s+"
                        r"(added|changed|removed|deleted|updated)", re.S)
IMO_RE = re.compile(r"IMO\s*(\d{7})")


def download(force: bool = False) -> list[Path]:
    paths = []
    for y in TXT_YEARS:
        # Older years are published as sdnewYY.txt, newer ones as sdnnewYY.txt.
        cached = None if force else next((c for c in map(lambda n: find_cached(SOURCE, n), txt_names(y)) if c), None)
        if cached:
            paths.append(cached)
            continue
        for name in txt_names(y):
            try:
                paths.append(fetch(f"{BASE}/{name}", SOURCE, name, force=force))
                break
            except Exception as exc:
                print(f"[ofac_changes] {name}: {exc}")
    for y in PDF_YEARS:
        name = f"sdnnew{y % 100:02d}.pdf"
        try:
            paths.append(fetch(f"{BASE}/{name}", SOURCE, name, force=force))
        except Exception as exc:  # current-year file may not exist early in January
            print(f"[ofac_changes] {name}: {exc}")
    return paths


def txt_names(year: int) -> list[str]:
    return [f"sdnnew{year % 100:02d}.txt", f"sdnew{year % 100:02d}.txt"]


def pdf_text(path: Path) -> str:
    """Extract text once and cache it next to the PDF (pypdf; pdfplumber took >15 min on these files)."""
    txt = path.with_suffix(".pdf.txt")
    if txt.exists():
        return txt.read_text()
    from pypdf import PdfReader

    text = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    txt.write_text(text)
    return text


def _parse_date(s: str) -> date:
    fmt = "%m/%d/%y" if len(s.split("/")[-1]) == 2 else "%m/%d/%Y"
    return datetime.strptime(s, fmt).date()


def parse_changes(text: str) -> pd.DataFrame:
    rows = []
    current_date = None
    blocks: list[tuple[date, str]] = []
    buf: list[str] = []
    for line in text.splitlines():
        m = DATE_RE.match(line.strip())
        if m:
            if current_date and buf:
                blocks.append((current_date, "\n".join(buf)))
            current_date, buf = _parse_date(m.group(1)), []
        elif current_date:
            buf.append(line)
    if current_date and buf:
        blocks.append((current_date, "\n".join(buf)))

    for when, block in blocks:
        heads = list(SECTION_RE.finditer(block))
        for i, h in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(block)
            body = block[h.end():end]
            action = h.group(2).lower()
            action = {"deleted": "removed", "updated": "changed"}.get(action, action)
            program = re.sub(r"\s+", "", h.group(1)).strip("[]").replace("][", ",") or None
            for imo_s in IMO_RE.findall(body):
                imo = normalize_imo(imo_s)
                if imo:
                    rows.append({"imo": imo, "action": action, "action_date": when, "program": program})
    return pd.DataFrame(rows, columns=["imo", "action", "action_date", "program"]).drop_duplicates()


def build(out_dir: Path = PROCESSED) -> pd.DataFrame:
    frames = []
    for y in [*TXT_YEARS, *PDF_YEARS]:
        names = txt_names(y) if y in TXT_YEARS else [f"sdnnew{y % 100:02d}.pdf"]
        path = next((p for p in (find_cached(SOURCE, n) for n in names) if p is not None), None)
        ext = path.suffix.lstrip(".") if path else None
        if path is None:
            continue
        text = path.read_text(errors="replace") if ext == "txt" else pdf_text(path)
        df = parse_changes(text)
        df["source_file"] = path.name
        frames.append(df)
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    out_dir.mkdir(parents=True, exist_ok=True)
    out.to_parquet(out_dir / "ofac_changes.parquet", index=False)
    return out


def first_added(changes: pd.DataFrame) -> pd.Series:
    """imo -> earliest date the IMO appears in an 'added' section."""
    return changes[changes["action"] == "added"].groupby("imo")["action_date"].min()
