from datetime import date

from vrisk import cache


def test_find_cached_returns_latest_download(tmp_path):
    for d in ["2026-01-01", "2026-02-01"]:
        (tmp_path / "src" / d).mkdir(parents=True)
        (tmp_path / "src" / d / "f.json").write_text(d)
    assert cache.find_cached("src", "f.json", root=tmp_path).read_text() == "2026-02-01"
    assert cache.find_cached("src", "missing.json", root=tmp_path) is None


def test_fetch_uses_cache_without_network(tmp_path, monkeypatch):
    (tmp_path / "src" / "2026-01-01").mkdir(parents=True)
    (tmp_path / "src" / "2026-01-01" / "f.json").write_text("cached")

    def boom(*a, **k):
        raise AssertionError("network called")

    monkeypatch.setattr(cache.requests, "get", boom)
    monkeypatch.setattr(cache.requests, "request", boom)
    out = cache.fetch("https://example.org/f.json", "src", "f.json", root=tmp_path, today=date(2026, 3, 1))
    assert out.read_text() == "cached"


def test_robots_exemption_only_for_documented_prefix():
    assert cache.allowed_by_robots("https://data.opensanctions.org/datasets/latest/x/entities.ftm.json")
