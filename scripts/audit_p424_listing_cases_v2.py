"""Aggregate-only listing diagnostic; source presence does not select a listing."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
import json
import audit_p424_global_identity_v2 as a
from capture_p424_listing_cases import OUT, ROOT, PRIVATE

def currency_evidence(rows, expected):
    observed={r['curcdd'] for r in rows if r['datadate'] is not None and r['curcdd'] is not None}
    if not observed:return 'no_observed_currency'
    if not expected:return 'missing_SEC_currency'
    if len(observed)>1:return 'conflicting_observed_currencies'
    return 'raw_currency_matches_SEC' if observed=={expected} else 'raw_currency_differs_from_SEC'

def currency_values(node):
    direct=node.findtext(a.NS+'curCd')
    conditional=node.find(a.NS+'currencyConditional')
    values={v for v in [direct,conditional.get('curCd') if conditional is not None else None] if v}
    return next(iter(values)) if len(values)==1 else None

def public_currencies():
    from xml.etree import ElementTree as ET
    a.check_manifest(a.HOLDINGS)
    captured=a.read(a.HOLDINGS/'capture.json');result={}
    for f in a.read(a.HOLDINGS/'protocol.json')['filings']:
        if f['filing']!='NPORT-P':continue
        key=f['accession']+'-xml';root=ET.fromstring(a.source_bytes(captured['sources'][key],a.source_urls(f)[key]))
        for node in a.positions(root):
            for isin in node.findall(f"{a.NS}identifiers/{a.NS}isin"):
                k=(f['accession'],isin.get('value'));v=currency_values(node)
                if k in result and result[k]!=v:result[k]=None
                else:result[k]=v
    return result

def audit():
    p=a.read(OUT/'protocol.json');c=a.read(OUT/'capture.json')
    if (OUT/'artifact-manifest.json').exists():a.check_manifest(OUT)
    for n,h in p['input_hashes'].items():a.checked(ROOT/n,h)
    private=json.loads(a.checked(PRIVATE,p['private_sha256']));root=Path(c['archive']);m=json.loads(a.checked(root/'manifest.json',c['manifest_sha256']))
    assert c['status']==m['status']=='captured_pending_qualification'
    assert c['protocol_sha256']==m['protocol_sha256']==a.digest((OUT/'protocol.json').read_bytes())
    for n,h in m['files'].items():a.checked(root/n,h)
    pairs={tuple(v) for v in private['pairs']};anchors={tuple(v) for v in private['anchors']};gs=[v[0] for v in private['pairs']];ids=[v[1] for v in private['pairs']]
    expected_params=[None,[private['companies'],'2026-11-20','2023-08-31'],[gs,ids],[gs,ids],[gs,ids,'2026-11-20','2023-08-31'],[[v[0] for v in private['anchors']],[v[1] for v in private['anchors']],[v[2] for v in private['anchors']]]]
    specs=[dict(name='connection',sql=a.CONNECTION,max_rows=1)]+p['plan']['queries'];assert len(m['queries'])==6
    data={};summaries=[]
    for q,spec,params in zip(m['queries'],specs,expected_params,strict=True):
        assert (q['name'],q['query'],q['max_rows'],q['parameters'],q['status'])==(spec['name'],spec['sql'],spec['max_rows'],params,'captured')
        d=a.verified_query(root,q);assert len(d['rows'])<=q['max_rows'];assert len(d['postgres_type_oids'])==len(d['columns'])
        rs=[dict(zip(d['columns'],v,strict=True)) for v in d['rows']];data[q['name']]=rs
        if q['name']=='connection':assert rs==[dict(read_only='on',statement_timeout='90s')]
        else:
            for r in rs:
                assert r['gvkey'] in private['companies']
                if q['name']!='dated-issue-descriptor-history':assert (r['gvkey'],r['iid']) in pairs
        summaries.append(dict(name=q['name'],rows=len(rs),sha256=q['sha256'],response_sha256=q['response_sha256'],columns=d['columns']))
    quotes=defaultdict(list)
    for r in data['dated-currency-and-quotation-context']:
        k=(r['gvkey'],r['iid'],r['anchor_date']);assert k in anchors
        if r['datadate'] is not None:assert date.fromisoformat(r['anchor_date'])-timedelta(days=7)<=date.fromisoformat(r['datadate'])<=date.fromisoformat(r['anchor_date'])
        quotes[k].append(r)
    assert set(quotes)==anchors
    currencies=public_currencies()
    counts=Counter();category=defaultdict(Counter)
    for case in private['cases']:
        for context in case['contexts']:
            for side in ['report','decision']:
                outcomes=[currency_evidence(quotes[(g,i,context[side])],currencies.get((context['accession'],case['isin']))) for g,i in case['pairs']]
                counts.update(outcomes);category[case['category']].update(outcomes)
                matching=outcomes.count('raw_currency_matches_SEC')
                category[case['category']]['contexts_with_exactly_one_raw_currency_match']+=matching==1
                category[case['category']]['contexts_with_multiple_raw_currency_matches']+=matching>1
                category[case['category']]['contexts_with_no_raw_currency_match']+=matching==0
    current={(r['gvkey'],r['iid']) for r in data['current-security-context']}
    hist=data['dated-issue-descriptor-history'];idhist=data['all-identifier-history-for-cases'];qr=data['dated-currency-and-quotation-context']
    result=dict(status='bounded_listing_source_diagnostic_complete_no_mapping_admission',currency_parser='Public SEC direct curCd or currencyConditional@curCd; conflicting/missing values stay unresolved. Initial private projection did not read conditional attributes; capture selection/queries unchanged.',capture_manifest_sha256=c['manifest_sha256'],protocol_sha256=c['protocol_sha256'],audit_runner_sha256=a.digest(Path(__file__).read_bytes()),queries=summaries,cases=len(private['cases']),category_counts=p['category_counts'],pairs=len(pairs),companies=p['companies'],anchors=len(anchors),current_descriptor_pairs=len(current),pairs_without_current_global_descriptor=len(pairs-current),anchors_without_dated_observation=sum(all(r['datadate'] is None for r in rs) for rs in quotes.values()),anchors_with_dated_observation=sum(any(r['datadate'] is not None for r in rs) for rs in quotes.values()),descriptor_item_counts=dict(Counter(r['item'] for r in hist)),descriptor_null_end_rows=sum(r['thrudate'] is None for r in hist),identifier_item_counts=dict(Counter(r['item'] for r in idhist)),quotation_unit_counts=dict(Counter(str(r['qunit']) for r in qr if r['datadate'] is not None)),price_status_counts=dict(Counter(str(r['prcstd']) for r in qr if r['datadate'] is not None)),raw_currency_comparisons=dict(counts),category_diagnostics={k:dict(v) for k,v in category.items()},licensed_mappings_exported=0,mapping_admissions=0,prices_or_returns_downloaded=0,publications=0,backtests=0,limits=['This32-case diagnostic does not narrow the full29-fund cohort.','Raw currency equality is context only; matching currency and missing competing-feed rows do not identify the held listing.','Current descriptors cannot backfill history. NULL primary-history boundaries and provider item/status/quotation conventions remain unqualified.','No OHLCV or return values were selected; currency/quotation/status rows are retained licensed source context.'])
    a.retain_result(OUT/'assessment-v2.json',result,(OUT/'artifact-manifest.json').exists())
    print(json.dumps({k:result[k] for k in ['cases','pairs','anchors','current_descriptor_pairs','anchors_without_dated_observation','raw_currency_comparisons','category_diagnostics']}))

if __name__=='__main__':audit()
