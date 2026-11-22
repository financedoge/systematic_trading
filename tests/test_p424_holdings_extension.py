"""Guard full-cohort source reuse, missing instruments and report-vintage ordering."""

import gzip
import importlib.util
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("p424_extension", SCRIPTS / "extend_p424_holdings.py")
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)
sys.path.remove(str(SCRIPTS))


def vintages():
    return [dict(accession="original", as_of="2025-09-30", filed="2025-11-26", filing="NPORT-P"),
            dict(accession="newer", as_of="2026-03-31", filed="2026-05-28", filing="NPORT-P"),
            dict(accession="amendment", as_of="2025-09-30", filed="2026-07-13", filing="NPORT-P/A")]


def test_late_amendment_never_rolls_current_holdings_back_to_an_old_report():
    records = vintages()
    assert ext.latest_vintage(records, "2025-11-28") is None
    assert ext.latest_vintage(records, "2025-12-01")["accession"] == "original"
    assert ext.latest_vintage(records, "2026-06-01")["accession"] == "newer"
    assert ext.latest_vintage(records, "2026-07-15")["accession"] == "newer"
    older_only = [r for r in records if r["accession"] != "newer"]
    assert ext.latest_vintage(older_only, "2026-07-14")["accession"] == "original"
    assert ext.latest_vintage(older_only, "2026-07-15")["accession"] == "amendment"


def test_same_day_revision_ambiguity_is_not_resolved_by_accession_sort_order():
    records = vintages()
    records.append({**records[-1], "accession": "z-amendment"})
    with pytest.raises(ValueError, match="Ambiguous"):
        ext.latest_vintage([r for r in records if r["accession"] != "newer"], "2026-07-15")


def test_source_reuse_checks_url_receipt_and_exact_compressed_and_decoded_bytes(monkeypatch, tmp_path):
    monkeypatch.setattr(ext, "ROOT", tmp_path)
    folder = tmp_path / "archive"
    folder.mkdir()
    packed = folder / "xml.gz"
    packed.write_bytes(gzip.compress(b"<source/>", mtime=0))
    receipt = dict(url="https://www.sec.gov/example.xml", bytes=9, sha256=ext.digest(b"<source/>"), prefix=None)
    ext.save(folder / "xml.json", receipt)
    ref = ext.source_reference(folder, "xml", receipt["url"], "retained")
    assert ext.source_bytes(ref, receipt["url"]) == b"<source/>"
    with pytest.raises(ValueError, match="URL"):
        ext.source_bytes(ref, "https://www.sec.gov/wrong.xml")
    packed.write_bytes(gzip.compress(b"<source/>", mtime=1))
    with pytest.raises(ValueError, match="Changed source"):
        ext.source_bytes(ref, receipt["url"])


@pytest.mark.parametrize("field,value", [("prefix", 100), ("status", 403), ("bytes", 10), ("sha256", "wrong")])
def test_partial_rejected_or_changed_sources_cannot_be_reused(monkeypatch, tmp_path, field, value):
    monkeypatch.setattr(ext, "ROOT", tmp_path)
    (tmp_path / "x.gz").write_bytes(gzip.compress(b"source"))
    receipt = dict(url="https://www.sec.gov/x", bytes=6, sha256=ext.digest(b"source"), prefix=None, status=200)
    receipt[field] = value
    ext.save(tmp_path / "x.json", receipt)
    with pytest.raises(ValueError, match="mismatch"):
        ext.source_reference(tmp_path, "x", receipt["url"], "retained")


def test_diagnostics_preserve_missing_ids_duplicates_and_unnormalized_equity_weight():
    def row(category, cusip, pct, isin=""):
        return f'<invstOrSec><assetCat>{category}</assetCat><cusip>{cusip}</cusip><pctVal>{pct}</pctVal>' \
               f'<identifiers><isin value="{isin}"/></identifiers><invCountry>US</invCountry><curCd>USD</curCd></invstOrSec>'

    xml = f'<edgarSubmission xmlns="{ext.NS[1:-1]}"><formData><invstOrSecs>' + \
          row("EC", "123456789", "40") + row("EC", "123456789", "30") + \
          row("EC", "000000000", "1", "000000000000") + row("DE", "987654321", "5") + \
          '</invstOrSecs></formData></edgarSubmission>'
    result = ext.equity_diagnostics(ET.fromstring(xml))
    assert result["common_equity_pct_nav"] == "71"
    assert result["identifier_missing_lines"] == [3]
    assert result["identifier_missing_pct_nav"] == "1"
    assert result["common_equity_lines"] == 3 and result["repeated_identifier_groups"] == 1


def test_sealed_evidence_check_detects_modified_files(tmp_path):
    (tmp_path / "source").write_bytes(b"original")
    ext.save(tmp_path / "artifact-manifest.json", {"source": ext.digest(b"original")})
    ext.check_manifest(tmp_path)
    (tmp_path / "source").write_bytes(b"modified")
    with pytest.raises(ValueError, match="Changed sealed"):
        ext.check_manifest(tmp_path)


def test_transport_recovery_is_once_only_and_does_not_retry_access_denials_or_certificates(monkeypatch, tmp_path):
    monkeypatch.setattr(ext, "OUT", tmp_path)
    monkeypatch.setattr(ext, "CACHE", tmp_path / "archive")
    monkeypatch.setattr(ext, "protocol", lambda: {})
    monkeypatch.setattr(ext.time, "sleep", lambda _: None)
    monkeypatch.setattr(ext.capture, "SOURCES", tmp_path)
    calls = []
    monkeypatch.setattr(ext.capture, "source", lambda key, url: calls.append(key))
    monkeypatch.setattr(ext, "source_reference", lambda *args: {"verified": True})
    ext.save(tmp_path / "protocol.json", {})
    failures = [dict(key="eof", url="https://www.sec.gov/eof", status=None, error="UNEXPECTED_EOF"),
                dict(key="blocked", url="https://www.sec.gov/blocked", status=403, error="Forbidden"),
                dict(key="cert", url="https://www.sec.gov/cert", status=None, error="CERTIFICATE_VERIFY_FAILED")]
    ext.save(tmp_path / "capture.json", dict(sources={}, complete=False, failures=failures))
    ext.recover_transport()
    assert calls == ["eof"]
    assert ext.read(tmp_path / "capture-first-pass.json")["failures"] == failures
    assert len(ext.read(tmp_path / "capture.json")["failures"]) == 2
    with pytest.raises(FileExistsError, match="already attempted"):
        ext.recover_transport()


def test_http_access_denial_stops_the_remaining_capture(monkeypatch, tmp_path):
    monkeypatch.setattr(ext, "OUT", tmp_path)
    monkeypatch.setattr(ext, "CACHE", tmp_path / "new")
    monkeypatch.setattr(ext, "V2", tmp_path / "prior")
    monkeypatch.setattr(ext, "PREVIOUS_CACHE", tmp_path / "older")
    monkeypatch.setattr(ext.capture, "SOURCES", tmp_path)
    monkeypatch.setattr(ext.time, "sleep", lambda _: None)
    ext.save(tmp_path / "protocol.json", {})
    record = dict(accession="X", cik=123, filed="2026-07-13")
    monkeypatch.setattr(ext, "protocol", lambda: dict(filings=[record], acquisition=dict(
        minimum_seconds_between_new_requests=1, stop_on_http=[403, 429])))
    calls = []

    def denied(key, url):
        calls.append(key)
        response = ext.requests.Response()
        response.status_code = 403
        raise ext.requests.HTTPError("Forbidden", response=response)

    monkeypatch.setattr(ext.capture, "source", denied)
    ext.acquire()
    assert calls == ["X-xml"]
    result = ext.read(tmp_path / "capture.json")
    assert not result["complete"] and result["failures"][0]["status"] == 403
