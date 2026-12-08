from copy import deepcopy
import gzip
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import macro_duration_inputs as provider
import probe_macro_duration_sources as probe


def row(**changes):
    item = dict(symbol='IEF',accession='original',as_of='2020-01-31',public_date='2020-03-27',
        available_at='2020-03-28T03:59:59.999999+00:00',accepted_new_york='2020-03-27 12:00:00',
        normalization_ready=True,normalization_reason='qualified',monetary_unit_verified=True,
        stress100bp_norm='0.07',curve_stress100bp_norm={'USD_reported_fund_rate':'0.07'},
        source_sha256='source',normalization_version=provider.NORMALIZATION_VERSION)
    item.update(changes)
    return item


def test_public_date_cannot_enter_that_days_close():
    got = provider.prepare_from_observations(['2020-03-27','2020-03-30'],['IEF'],[row()])
    assert got['ready'][:,0].tolist()==[False,True]
    assert np.isnan(got['stress100bp_norm'][0,0])
    assert got['stress100bp_norm'][1,0]==.07


def test_amendment_never_changes_earlier_target():
    original = row()
    amendment = row(accession='amendment',public_date='2020-04-01',
        accepted_new_york='2020-04-01 12:00:00',available_at='2020-04-02T03:59:59+00:00',
        stress100bp_norm='.08',curve_stress100bp_norm={'USD_reported_fund_rate':'.08'})
    days = ['2020-03-30','2020-04-01','2020-04-02']
    got = provider.prepare_from_observations(days,['IEF'],[amendment,original])
    assert got['stress100bp_norm'][:,0].tolist()==[.07,.07,.08]


def test_later_amendment_of_old_report_does_not_displace_newer_report():
    newest = row(as_of='2020-02-29')
    old_amendment = row(accession='old',public_date='2020-04-01',
        accepted_new_york='2020-04-01 12:00:00',available_at='2020-04-02T03:59:59+00:00')
    got = provider.prepare_from_observations(['2020-04-02'],['IEF'],[old_amendment,newest])
    assert got['diagnostics'][0]['per_symbol']['IEF']['accession']=='original'


def test_report_age_gate_inclusive_then_missing():
    source = row(as_of='2020-01-01',public_date='2020-06-01',available_at='2020-06-02T03:59:59+00:00')
    got = provider.prepare_from_observations(['2020-06-29','2020-06-30'],['IEF'],[source])
    assert got['ready'][:,0].tolist()==[True,False]
    assert got['diagnostics'][1]['per_symbol']['IEF']['reason']=='report_age_exceeds_180_days'


def test_publication_age_gate_inclusive_then_missing():
    source = row(as_of='2020-01-01',public_date='2020-01-02',available_at='2020-01-03T04:59:59+00:00')
    got = provider.prepare_from_observations(['2020-05-01','2020-05-02'],['IEF'],[source])
    assert got['ready'][:,0].tolist()==[True,False]
    assert got['diagnostics'][1]['per_symbol']['IEF']['reason']=='publication_age_exceeds_120_days'


def test_foreign_unverified_never_falls_back_to_old_qualified():
    foreign = row(as_of='2020-02-29',normalization_ready=False,
        normalization_reason='foreign_units_unverified',monetary_unit_verified=False,
        stress100bp_norm=None,curve_stress100bp_norm={})
    got = provider.prepare_from_observations(['2020-03-30'],['IEF'],[row(),foreign])
    assert not got['ready'][0,0]
    assert got['diagnostics'][0]['per_symbol']['IEF']['reason']=='foreign_units_unverified'


def test_curve_reconciliation_is_required():
    with pytest.raises(ValueError,match='Curve norm'):
        provider.prepare_from_observations(['2020-03-30'],['IEF'],[row(curve_stress100bp_norm={'USD_reported_fund_rate':'.08'})])


def fixture_filing(currency='USD'):
    attrs = ' '.join(f'{tenor}="{value}"' for tenor,value in zip(probe.TENORS,[10,-10,0,0,0],strict=True))
    xml = f'<curMetrics xmlns="{probe.NS[1:-1]}"><curMetric><curCd>{currency}</curCd><intrstRtRiskdv01 {attrs}/><intrstRtRiskdv100 {attrs}/></curMetric></curMetrics>'
    return dict(record=dict(symbol='IEF',accession='a',as_of='2020-01-31'),public_date='2020-03-27',
        accepted_new_york='2020-03-27 12:00:00',availability_rule='after public day',net_assets_usd='100000',
        risk_nodes={'curMetrics':xml},explanatory_notes=[],references={})


def test_non_cancelling_norm_is_not_signed_parallel_risk():
    result = probe.normalize_filing(fixture_filing())
    assert float(result['stress100bp_norm'])==.02
    assert float(result['signed_dv01_times100_over_nav'])==0
    assert float(result['raw_signed_risk_by_currency_tenor']['USD']['intrstRtRiskdv01']['period1Yr'])==-10


def test_foreign_currency_values_are_retained_without_scalar():
    result = probe.normalize_filing(fixture_filing('EUR'))
    assert not result['normalization_ready']
    assert result['stress100bp_norm'] is None
    assert 'EUR' in result['raw_signed_risk_by_currency_tenor']


def test_missing_tenor_rejected():
    item = deepcopy(fixture_filing())
    item['risk_nodes']['curMetrics'] = item['risk_nodes']['curMetrics'].replace('period3Mon="10"','')
    with pytest.raises(ValueError,match='Incomplete reported risk tenor'):
        probe.normalize_filing(item)


def test_publication_checksum_rejects_modified_rows(tmp_path):
    body = gzip.compress(provider.encoded([row()]),mtime=0)
    manifest = dict(contract=provider.CONTRACT,files={'observations.json.gz':provider.digest(body)},audit={})
    manifest['batch_id'] = provider.digest(provider.encoded(manifest))
    (tmp_path/'observations.json.gz').write_bytes(body)
    (tmp_path/'manifest.json').write_bytes(provider.encoded(manifest))
    (tmp_path/'publication-receipt.json').write_bytes(provider.encoded(dict(
        manifest_sha256=provider.digest(provider.encoded(manifest)),batch_id=manifest['batch_id'])))
    assert provider.verify_publication(tmp_path)['batch_id']==manifest['batch_id']
    (tmp_path/'observations.json.gz').write_bytes(body+b'changed')
    with pytest.raises(ValueError,match='observation hash'):
        provider.prepare_duration(['2020-03-30'],['IEF'],tmp_path)
