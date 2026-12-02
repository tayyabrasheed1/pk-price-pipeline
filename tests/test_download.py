import httpx
import pytest

from pkprices import download as dl


def test_manifest_writer_header_once(tmp_path):
    m = tmp_path / "manifest.csv"
    row = dict(url="u", local_path="p", sha256="s", size_bytes=1,
               downloaded_at="2026-01-01T00:00:00+00:00", http_status=200)
    dl.append_manifest(row, m)
    dl.append_manifest({**row, "url": "u2"}, m)
    rows = dl.read_manifest(m)
    assert [r["url"] for r in rows] == ["u", "u2"]
    assert list(rows[0].keys()) == dl.MANIFEST_FIELDS
    assert m.read_text().count("sha256") == 1


def _mock_client(content: bytes, status=200, ctype="application/octet-stream"):
    def handler(request):
        return httpx.Response(status, content=content, headers={"content-type": ctype})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_writes_file_and_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "SLEEP_S", 0)
    m = tmp_path / "manifest.csv"
    with _mock_client(b"%PDF-1.4 fake") as http:
        p = dl.fetch("https://x.test/a/rates.pdf", tmp_path / "raw", http, m)
        assert p.read_bytes() == b"%PDF-1.4 fake"
        # second call is a cache hit: no new manifest row
        dl.fetch("https://x.test/a/rates.pdf", tmp_path / "raw", http, m)
    rows = dl.read_manifest(m)
    assert len(rows) == 1
    assert rows[0]["sha256"] == dl.sha256_bytes(b"%PDF-1.4 fake")
    assert rows[0]["size_bytes"] == str(len(b"%PDF-1.4 fake"))


def test_fetch_rejects_html_error_page(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "SLEEP_S", 0)
    with _mock_client(b"<!DOCTYPE html><html>", ctype="text/html") as http:
        with pytest.raises(dl.DownloadError, match="HTML"):
            dl.fetch("https://x.test/Annex.xlsx", tmp_path, http, tmp_path / "m.csv")
    assert not (tmp_path / "Annex.xlsx").exists()
    assert not (tmp_path / "m.csv").exists()


def test_azure_upload_skips_existing(tmp_path):
    from pkprices.azure_upload import files_to_upload
    (tmp_path / "pbs_spi").mkdir()
    (tmp_path / "sbp_fx").mkdir()
    (tmp_path / "pbs_spi" / "Annex_12.11.2026.xlsx").write_bytes(b"x")
    (tmp_path / "pbs_spi" / "3.-SPI-Report-12.11.2026.xlsx").write_bytes(b"x")  # not an Annex
    (tmp_path / "sbp_fx" / "a.pdf").write_bytes(b"x")
    (tmp_path / "sbp_fx" / "_index.json").write_bytes(b"x")  # not a PDF
    todo = files_to_upload(tmp_path, existing={"sbp_fx/a.pdf"})
    assert [name for _, name in todo] == ["pbs_spi/Annex_12.11.2026.xlsx"]
