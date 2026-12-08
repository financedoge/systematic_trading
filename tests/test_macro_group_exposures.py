import json
from datetime import datetime
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from macro_group_exposures import (GROUPS, commodity_group, classify_nport_position,
    parse_commodity, resolve_exposures, verify_publication, digest, _load_publication)
from capture_macro_group_sources import public_feed


def publication(tmp_path, rows):
    data = dict(static={}, dated=rows, maximum_as_of_age_days=180, maximum_public_age_days=120)
    raw=json.dumps(data).encode();(tmp_path/"observations.json").write_bytes(raw)
    (tmp_path/"manifest.json").write_text(json.dumps(dict(status="published",groups=list(GROUPS),
        files={"observations.json":digest(raw)},batch="test",rows=len(rows))))
    _load_publication.cache_clear()
    return tmp_path


def row(as_of="2025-01-31", public="2025-03-10", accession="a", ready=True, rate=.7):
    return dict(symbol="AGG",as_of=as_of,public_date=public,accession=accession,ready=ready,
        accepted_new_york=public+" 10:00:00",fractions={"rate":rate,"credit":1-rate},observation_sha256="x")


def close(day):
    return datetime.fromisoformat(day+"T16:00:00-04:00")


def test_public_day_not_available_same_close_and_future_never_changes_past(tmp_path):
    p=publication(tmp_path,[row(),row(as_of="2025-04-30",public="2025-06-01",accession="b",rate=.1)])
    assert not resolve_exposures(["AGG"],close("2025-03-10"),p)[1][0]
    A,ready,_=resolve_exposures(["AGG"],close("2025-03-11"),p)
    assert ready[0] and A[0,0]==.7


def test_new_unready_blocks_old_and_late_old_amendment_does_not_replace_new(tmp_path):
    p=publication(tmp_path,[row(),row(as_of="2025-02-28",public="2025-04-10",accession="b",ready=False),
        row(public="2025-04-11",accession="c",rate=.9)])
    A,ready,provenance=resolve_exposures(["AGG"],close("2025-04-12"),p)
    assert not ready[0] and A.sum()==0 and provenance[0]["accession"]=="b"


def test_latest_same_report_revision_and_date_expiry(tmp_path):
    p=publication(tmp_path,[row(),row(public="2025-03-11",accession="b",rate=.6)])
    A,ready,_=resolve_exposures(["AGG"],close("2025-03-12"),p)
    assert ready[0] and A[0,0]==.6
    assert not resolve_exposures(["AGG"],close("2025-07-11"),p)[1][0]
    p=publication(tmp_path,[row(as_of="2025-01-01",public="2025-06-01")])
    assert not resolve_exposures(["AGG"],close("2025-07-02"),p)[1][0]


def test_missing_never_rescaled_and_naive_date_rejected(tmp_path):
    p=publication(tmp_path,[row()]);A,ready,_=resolve_exposures(["AGG","UNKNOWN"],close("2025-03-12"),p)
    np.testing.assert_allclose(A.sum(axis=1),[1,0]);assert list(ready)==[True,False]
    with pytest.raises(ValueError,match="timezone"):
        resolve_exposures(["AGG"],datetime(2025,3,12),p)


def test_hash_mismatch_rejected(tmp_path):
    p=publication(tmp_path,[row()]);(p/"observations.json").write_text("{}");
    with pytest.raises(ValueError,match="hash mismatch"):verify_publication(p)


def test_explicit_debt_classification_and_unknown_preserved():
    assert classify_nport_position("ABS-MBS","USGSE")=="rate"
    assert classify_nport_position("DBT","OTHER","REIT")=="credit"
    assert classify_nport_position("DBT","OTHER","corporate")=="credit"
    assert classify_nport_position("ABS-O","CORP")=="credit"
    assert classify_nport_position("STIV","RF")=="excluded_cash_collateral"
    assert classify_nport_position("DBT","OTHER","unidentified")=="unclassified"
    assert classify_nport_position("EC","OTHER","REIT")=="unclassified"
    assert classify_nport_position("SN","CORP",fixed_rate_debt=True)=="credit"
    assert classify_nport_position("SN","CORP",fixed_rate_debt=False)=="unclassified"
    assert classify_nport_position("SN","OTHER",fixed_rate_debt=True)=="unclassified"


def test_commodity_semantics():
    assert commodity_group("ICE Cotton")=="industrial_commodities"
    assert commodity_group("CME Lean Hogs")=="food_commodities"
    assert commodity_group("NYMEX NY Harbor ULSD")=="energy_commodities"
    assert commodity_group("NYMEX Platinum")=="precious_metals_inflation_linked"
    with pytest.raises(ValueError):commodity_group("Mystery future")


def test_notional_column_not_mark_to_market_and_dated_schedule():
    body="""<html><table><tr><td>Assets</td></tr><tr><td>Total assets</td><td>1100</td></tr>
    <tr><td>Total liabilities</td><td>100</td></tr><tr><td>Total shareholders' equity</td><td>1000</td></tr></table>
    <p>Schedule of Investments March 31, 2025</p><table>
    <tr><td>Open Commodity Futures Contracts</td><td>Number of Contracts</td><td>Expiration Date</td><td>Notional Value</td><td>Value</td></tr>
    <tr><td>Long Futures Contracts</td></tr>
    <tr><td>ICE Cotton</td><td>10</td><td>June - 2025</td><td>200</td><td>90</td></tr>
    <tr><td>CBOT Corn</td><td>40</td><td>June - 2025</td><td>800</td><td>10</td></tr></table></html>"""
    r=parse_commodity(body,dict(symbol="DBA",as_of="2025-03-31",accession="x"))
    assert r["fractions"]["industrial_commodities"]==.2
    assert r["gross_notional_to_nav"]==1
    with pytest.raises(ValueError,match="matching report"):
        parse_commodity(body,dict(symbol="DBA",as_of="2024-03-31",accession="x"))


def test_shared_trust_filing_feed_selects_exact_fund():
    record=dict(cik=1383082,accession="0001564590-19-017401",filing="10-Q",filed="2019-05-09")
    raw=("1367306|Parent|10-Q|20190509|edgar/data/1367306/0001564590-19-017401.txt\n"
         "1383082|Fund|10-Q|20190509|edgar/data/1383082/0001564590-19-017401.txt").encode()
    selected,allrows=public_feed(raw,record)
    assert selected.startswith("1383082|") and len(allrows)==2
