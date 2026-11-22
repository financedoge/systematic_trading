"""Check source integrity, amendment economics, identity and delayed availability."""

import gzip
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("p424_xml", SCRIPTS / "audit_p424_filings.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
import qualify_p424_filings as capture  # noqa: E402
sys.path.remove(str(SCRIPTS))


@pytest.mark.parametrize("url,contact", [
    ("https://sec.gov/path", True), ("https://www.sec.gov/path", True),
    ("https://data.sec.gov/path", True), ("https://sec.gov.example.org/path", False),
    ("https://example.org/sec.gov", False),
])
def test_contact_declaration_is_limited_to_sec_hosts(monkeypatch, url, contact):
    monkeypatch.setattr(capture, "AppSettings", lambda: SimpleNamespace(sec_user_agent="Research contact@example.org"))
    assert ("contact@example.org" in capture.request_user_agent(url)) == contact


def test_capture_preserves_unknown_availability_and_sealed_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(capture, "OUT", tmp_path)
    monkeypatch.setattr(capture, "IDENTITY_URLS", {})
    record = dict(accession="A", filed="2026-07-13", cik=123, filing="NPORT-P/A", symbol="X", historical_available_at=None)
    capture.save(tmp_path / "protocol.json", dict(inputs={}, filings=[record]))

    def source(key, url):
        body = (b"123|Trust|NPORT-P/A|20260713|edgar/data/123/A.txt" if key.startswith("daily")
                else b"Accepted</div><div>2026-07-13 17:00:00" if key.endswith("index") else b"<root/>")
        return body, {"url": url}

    monkeypatch.setattr(capture, "source", source)
    capture.capture()
    assert capture.read(tmp_path / "capture-status.json")["complete"]
    assert capture.read(tmp_path / "filings/A.json")["historical_available_at"] is None
    capture.save(tmp_path / "artifact-manifest.json", {})
    with pytest.raises(FileExistsError, match="Sealed"):
        capture.capture()


def test_source_integrity_checks_decoded_bytes(tmp_path):
    folder = tmp_path / "sources"
    folder.mkdir()
    (folder / "x.gz").write_bytes(gzip.compress(b"original"))
    capture.save(folder / "x.json", dict(status=200, sha256=capture.digest(b"original"), bytes=8))
    assert audit.verified_source(tmp_path, "x") == b"original"
    (folder / "x.gz").write_bytes(gzip.compress(b"modified"))
    with pytest.raises(ValueError, match="integrity"):
        audit.verified_source(tmp_path, "x")


def position(shares="10", loan=False, currency="USD"):
    lending = '<loanByFundCondition isLoanByFund="Y" loanVal="20.10"/>' if loan else "<isLoanByFund>N</isLoanByFund>"
    return ET.fromstring(f'<invstOrSec xmlns="{audit.NS[1:-1]}"><name>Same</name><cusip>123456789</cusip>'
                         f'<balance>{shares}</balance><identifier currency="{currency}"/><valUSD>100</valUSD>'
                         f'<pctVal>100</pctVal><securityLending>{lending}</securityLending></invstOrSec>')


def test_lending_change_does_not_change_economics_but_shares_and_attributes_do():
    original = [position()]
    result = audit.compare_positions(original, [position(loan=True)])
    assert result["non_lending_multiset_equal"] and not result["exact_multiset_equal"]
    assert len(result["lending_changes"]) == 1
    for changed in (position(shares="11", loan=True), position(loan=True, currency="EUR")):
        assert not audit.compare_positions(original, [changed])["non_lending_multiset_equal"]


def test_multiset_retains_duplicates_without_fabricating_matches():
    original = [position(), position(), position(shares="20")]
    assert audit.compare_positions(original, list(reversed(original)))["exact_multiset_equal"]
    assert not audit.compare_positions(original, original[1:])["non_lending_multiset_equal"]
    changed = [position(loan=True), position(), position(shares="20")]
    result = audit.compare_positions(original, changed)
    assert result["non_lending_multiset_equal"] and result["ambiguous_groups"]
    assert not result["lending_changes"]


def test_amendments_wait_for_later_session_close_and_following_open():
    original = audit.conservative_dates("2025-11-26")
    amended = audit.conservative_dates("2026-07-13")
    assert original["first_eligible_close_date"] == "2025-11-28"
    assert original["first_eligible_next_open_date"] == "2025-12-01"
    assert amended["first_eligible_next_open_date"] == "2026-07-15"
    assert amended["historical_available_at"] is None


def xml_sample():
    record = dict(accession="A", cik=123, file_number="811-1", series="S1", registrant_name="Trust",
                  as_of="2025-09-30", filed="2025-11-26", filing="NPORT-P", symbol="X")
    fund = dict(cik=123, file="811-1", series="S1", share_class="C1")
    metadata = {"REGISTRANT.tsv": {"LEI": "L1"}, "SUBMISSION.tsv": {"REPORT_ENDING_PERIOD": "31-MAR-2026"},
                "FUND_REPORTED_INFO.tsv": dict(TOTAL_ASSETS="102", TOTAL_LIABILITIES="2", NET_ASSETS="100", CASH_NOT_RPTD_IN_C_OR_D="0")}
    xml = f'''<edgarSubmission xmlns="{audit.NS[1:-1]}"><headerData><submissionType>NPORT-P</submissionType>
      <filerInfo><filer><issuerCredentials><cik>123</cik></issuerCredentials></filer>
      <seriesClassInfo><seriesId>S1</seriesId><classId>C1</classId></seriesClassInfo></filerInfo></headerData>
      <formData><genInfo><regCik>123</regCik><regName>Trust</regName><regFileNumber>811-1</regFileNumber>
      <regLei>L1</regLei><seriesId>S1</seriesId><repPdDate>2025-09-30</repPdDate><repPdEnd>2026-03-31</repPdEnd></genInfo>
      <fundInfo><totAssets>102</totAssets><totLiabs>2</totLiabs><netAssets>100</netAssets><cshNotRptdInCorD>0</cshNotRptdInCorD></fundInfo>
      <invstOrSecs>{ET.tostring(position(), encoding="unicode")}</invstOrSecs></formData></edgarSubmission>'''
    return xml, record, fund, metadata


def test_xml_distinguishes_fiscal_end_from_observation_and_preserves_residuals():
    xml, record, fund, metadata = xml_sample()
    _, result = audit.validate_xml(xml, record, fund, metadata)
    assert result["fiscal_period_end"] == "2026-03-31" and result["as_of"] == "2025-09-30"
    assert result["balance_residual_usd"] == "0"
    assert result["categories"] == {"MISSING": 1}
    assert result["availability"]["historical_available_at"] is None


@pytest.mark.parametrize("before,after", [
    ("<regCik>123", "<regCik>124"), ("<classId>C1", "<classId>C2"),
    ("<seriesId>S1", "<seriesId>S2"), ("<repPdDate>2025-09-30", "<repPdDate>2025-12-31"),
    ("<repPdEnd>2026-03-31", "<repPdEnd>2026-09-30"), ("<regName>Trust", "<regName>Unknown"),
    ("<submissionType>NPORT-P", "<submissionType>NPORT-P/A"), ("<netAssets>100", "<netAssets>101"),
    ("<ns0:pctVal>100", "<ns0:pctVal>101"),
])
def test_xml_rejects_wrong_identity_period_and_accounting(before, after):
    xml, record, fund, metadata = xml_sample()
    assert before in xml
    with pytest.raises(ValueError):
        audit.validate_xml(xml.replace(before, after), record, fund, metadata)
