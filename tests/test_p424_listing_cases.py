import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from capture_p424_listing_cases import stratified
from audit_p424_listing_cases_v2 import currency_evidence, currency_values

def test_selection_is_deterministic_prefix_round_robin():
    assert stratified({"GB2","GB1","CA2","CA1","JP1"},4)==["CA1","GB1","JP1","CA2"]
    assert stratified(set(),5)==[]

def test_missing_rows_never_become_a_currency_match():
    assert currency_evidence([dict(datadate=None,curcdd=None)],"USD")=="no_observed_currency"

def test_currency_conflicts_and_missing_sec_context_stay_explicit():
    rows=[dict(datadate="2026-01-01",curcdd="USD"),dict(datadate="2026-01-02",curcdd="CAD")]
    assert currency_evidence(rows,"USD")=="conflicting_observed_currencies"
    assert currency_evidence(rows,None)=="missing_SEC_currency"
    assert currency_evidence(rows[:1],"USD")=="raw_currency_matches_SEC"
    assert currency_evidence(rows[:1],"CAD")=="raw_currency_differs_from_SEC"


def test_public_sec_currency_attribute_and_conflicts():
    from xml.etree.ElementTree import fromstring
    import audit_p424_global_identity_v2 as a
    ns=a.NS[1:-1]
    assert currency_values(fromstring(f'<p xmlns="{ns}"><currencyConditional curCd="JPY"/></p>'))=="JPY"
    assert currency_values(fromstring(f'<p xmlns="{ns}"><curCd>USD</curCd><currencyConditional curCd="JPY"/></p>')) is None
