import gzip
import hashlib
import json
from datetime import date

from vrisk.ingest import os_archive

FTM = b'{"id": "v1", "schema": "Vessel"}\n'


class FakeResp:
    def __init__(self, body: bytes):
        self.body = body

    def json(self):
        return json.loads(self.body)

    def iter_content(self, chunk_size):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_get(version_by_ds, content_by_ds=None):
    content_by_ds = content_by_ds or {}

    def _get(url, *, stream=False):
        ds = url.split("/latest/")[1].split("/")[0]
        body = content_by_ds.get(ds, FTM)
        if url.endswith("index.json"):
            return FakeResp(json.dumps({"version": version_by_ds.get(ds, "v1"), "resources": [
                {"name": "entities.ftm.json", "checksum": hashlib.sha1(body).hexdigest()}]}).encode())
        return FakeResp(body)
    return _get


def test_saves_changed_content_only_and_records_it(tmp_path, monkeypatch):
    monkeypatch.setattr(os_archive, "ARCHIVE_DATASETS", ["a", "b"])
    monkeypatch.setattr(os_archive, "_get", fake_get({"a": "v1", "b": "v1"}))
    s1 = os_archive.run(today=date(2026, 12, 2), root=tmp_path, statements=False)
    assert [r["status"] for r in s1["ftm"]] == ["saved", "saved"]
    assert all(r["checksum_ok"] for r in s1["ftm"])
    saved = tmp_path / "2026-12-02" / "a.entities.ftm.json.gz"
    assert gzip.decompress(saved.read_bytes()) == FTM

    # a: new version number but identical content -> skipped; b: content changed -> saved
    monkeypatch.setattr(os_archive, "_get", fake_get({"a": "v2", "b": "v2"}, {"b": FTM + FTM}))
    s2 = os_archive.run(today=date(2026, 12, 3), root=tmp_path, statements=False)
    assert {r["dataset"]: r["status"] for r in s2["ftm"]} == {"a": "unchanged", "b": "saved"}
    assert not (tmp_path / "2026-12-03" / "a.entities.ftm.json.gz").exists()
    versions = json.loads((tmp_path / "_versions.json").read_text())
    assert versions["a"] == {"version": "v1", "checksum": hashlib.sha1(FTM).hexdigest(), "saved_on": "2026-12-02"}
    assert versions["b"]["saved_on"] == "2026-12-03"
    assert len((tmp_path / "2026-12-03" / "_manifest.jsonl").read_text().splitlines()) == 3  # a, b, maritime


def test_statements_due_weekly(tmp_path):
    assert os_archive.statements_due(tmp_path, date(2026, 12, 2))
    (tmp_path / "2026-12-02").mkdir()
    (tmp_path / "2026-12-02" / "default.statements.filtered.parquet").write_bytes(b"")
    assert not os_archive.statements_due(tmp_path, date(2026, 12, 8))
    assert os_archive.statements_due(tmp_path, date(2026, 12, 9))
