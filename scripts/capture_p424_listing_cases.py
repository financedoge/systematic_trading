"""Frozen issue/listing source diagnostic; private mappings remain outside Git."""
import argparse
import json
import subprocess
from collections import defaultdict, Counter
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET
import audit_p424_global_identity_v2 as a
from setup_wrds_access import WrdsProxyTunnel, connect, default_passfile, write_ca_bundle
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'research/p424-listing-cases-20261122-v1'
PARENT=ROOT/'research/p424-global-identity-20261122-v3'
PRIVATE=ROOT/'var/research/p424-global-identity-20261122-v3/next-capture-identifiers.json'

def stratified(keys,n):
    groups=defaultdict(list)
    for key in sorted(keys): groups[key[:2]].append(key)
    selected=[]
    while len(selected)<n and any(groups.values()):
        for prefix in sorted(groups):
            if groups[prefix] and len(selected)<n: selected.append(groups[prefix].pop(0))
    return selected

def prepare():
    if (OUT/'protocol.json').exists() or PRIVATE.exists(): raise FileExistsError('Preserve frozen preparation')
    a.check_manifest(PARENT)
    plan=a.read(PARENT/'next-capture-plan.json')
    for name,h in plan['input_hashes'].items(): a.checked(ROOT/name,h)
    subprocess.run(['git','check-ignore','--quiet',str(PRIVATE)],check=True)
    c=a.read(PARENT/'capture.json'); archive=Path(c['archive']);m=json.loads(a.checked(archive/'manifest.json',c['manifest_sha256']))
    hist=defaultdict(list)
    for q in m['queries']:
        if q['name'].startswith('global-identity-'):
            d=a.verified_query(archive,q)
            for values in d['rows']:
                r=dict(zip(d['columns'],values,strict=True));hist[r['itemvalue']].append(r)
    pairs={k:sorted({(r['gvkey'],r['iid']) for r in rs}) for k,rs in hist.items()}
    cross={k for k,ps in pairs.items() if len({v[0] for v in ps})>1}
    contexts=defaultdict(list); outcomes=defaultdict(set)
    hc=a.read(a.HOLDINGS/'capture.json')
    for f in a.read(a.HOLDINGS/'protocol.json')['filings']:
        if f['filing']!='NPORT-P': continue
        sk=f['accession']+'-xml';root=ET.fromstring(a.source_bytes(hc['sources'][sk],a.source_urls(f)[sk]));decision=a.conservative_dates(f['filed'])['first_eligible_next_open_date']
        for node in a.positions(root):
            conditional=node.find(a.NS+'assetConditional');cat=node.findtext(a.NS+'assetCat') or (conditional.get('assetCat') if conditional is not None else None)
            if cat!='EC': continue
            key,_=a.foreign_key(node.findtext(a.NS+'cusip'),[e.get('value','') for e in node.findall(f'{a.NS}identifiers/{a.NS}isin')])
            if key not in hist: continue
            outcome=a.classify_item(hist[key],f['as_of'],decision);outcomes[key].add(outcome)
            contexts[key].append(dict(report=f['as_of'],decision=decision,symbol=f['symbol'],accession=f['accession'],currency=node.findtext(a.NS+'curCd')))
    ambiguous={k for k,v in outcomes.items() if any(x.startswith('multiple_issues') for x in v)}-cross
    controls={k for k,v in outcomes.items() if v=={'same_finite_issue_candidate_at_report_and_decision'} and len(pairs[k])==1}-cross-ambiguous
    categories={'historical_transition':sorted(cross),'same_company_ambiguity':stratified(ambiguous,24),'unique_control':stratified(controls,6)}
    selected=[k for values in categories.values() for k in values];assert len(selected)==len(set(selected))==32
    cases=[];anchors=set()
    for category,keys in categories.items():
        for key in keys:
            cs=sorted(contexts[key],key=lambda r:(r['report'],r['decision'],r['symbol'],r['accession']))
            if not cs: raise ValueError('Selected case has no public filing context')
            chosen=[cs[0]] if cs[0]==cs[-1] else [cs[0],cs[-1]]
            cases.append(dict(isin=key,category=category,pairs=pairs[key],contexts=chosen))
            for g,i in pairs[key]:
                for context in chosen:
                    for day in [context['report'],context['decision']]:anchors.add((g,i,day))
    fullpairs=sorted({v for ps in pairs.values() for v in ps});fullcompanies=sorted({g for g,i in fullpairs})
    selectedpairs=sorted({v for k in selected for v in pairs[k]});companies=sorted({g for g,i in selectedpairs});anchors=sorted(anchors)
    assert len(fullpairs)==4260 and len(fullcompanies)==3359
    assert len(selectedpairs)<=96 and len(companies)<=96 and len(anchors)<=384
    private=dict(full_pairs=fullpairs,full_companies=fullcompanies,cases=cases,pairs=selectedpairs,companies=companies,anchors=anchors)
    a.save(PRIVATE,private)
    names=['scripts/capture_p424_listing_cases.py','scripts/audit_p424_global_identity_v2.py','scripts/setup_wrds_access.py','research/p424-global-identity-20261122-v3/artifact-manifest.json','research/p424-global-identity-20261122-v3/next-capture-plan.json','research/p424-holdings-20261122-v1/artifact-manifest.json']
    a.save(OUT/'protocol.json',dict(id=OUT.name,frozen_at=datetime.now(UTC).isoformat(),input_hashes={n:a.digest((ROOT/n).read_bytes()) for n in names},private_path=str(PRIVATE),private_sha256=a.digest(PRIVATE.read_bytes()),plan=plan,category_counts={k:len(v) for k,v in categories.items()},pairs=len(selectedpairs),companies=len(companies),anchors=len(anchors),historical_availability_certified=False,publication=False))
    print('Frozen cases',len(cases),'pairs',len(selectedpairs),'companies',len(companies),'anchors',len(anchors))

def capture():
    import gzip
    if (OUT/'capture.json').exists():raise FileExistsError('Capture already retained')
    p=a.read(OUT/'protocol.json')
    for n,h in p['input_hashes'].items():a.checked(ROOT/n,h)
    private=json.loads(a.checked(Path(p['private_path']),p['private_sha256']))
    gs=[v[0] for v in private['pairs']];ids=[v[1] for v in private['pairs']];anchors=private['anchors']
    params=[[private['companies'],'2026-11-20','2023-08-31'],[gs,ids],[gs,ids],[gs,ids,'2026-11-20','2023-08-31'],[[v[0] for v in anchors],[v[1] for v in anchors],[v[2] for v in anchors]]]
    specs=[dict(name='connection',sql=a.CONNECTION,max_rows=1)]+p['plan']['queries'];params=[None]+params
    assert len(specs)==6
    root=Path('D:/systematic_trading_data/source-archives/wrds')/('p424-listing-cases-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'));root.mkdir(parents=True,exist_ok=False)
    files=[Path(__file__),ROOT/'scripts/setup_wrds_access.py',OUT/'protocol.json',PRIVATE]
    for f in files:(root/f.name).write_bytes(f.read_bytes())
    m=dict(status='in_progress',queries=[],started_at=datetime.now(UTC).isoformat(),files={f.name:a.digest(f.read_bytes()) for f in files},protocol_sha256=a.digest((OUT/'protocol.json').read_bytes()),source_release=None,read_only=True,tls='verify-full',historical_availability_certified=False)
    tunnel=None
    try:
        ca=root/'trusted-ca.pem';write_ca_bundle(ca);m['files'][ca.name]=a.digest(ca.read_bytes());a.save(root/'manifest.json',m)
        tunnel=WrdsProxyTunnel('http://127.0.0.1:7892');tunnel.start()
        with connect('wudf26',default_passfile(),ca,via_proxy=True) as conn:
            conn.autocommit=True;conn.execute('SET statement_timeout=90000')
            for spec,par in zip(specs,params,strict=True):
                q=dict(name=spec['name'],query=spec['sql'],parameters=par,max_rows=spec['max_rows'],status='in_progress',started_at=datetime.now(UTC).isoformat());m['queries'].append(q);a.save(root/'manifest.json',m)
                try:
                    with conn.cursor() as cur:
                        cur.execute(q['query'],par);cols=[v.name for v in cur.description];oids=[v.type_code for v in cur.description];rows=cur.fetchmany(q['max_rows']+1)
                except Exception as e:
                    q.update(status='failed',error_type=type(e).__name__,sqlstate=getattr(e,'sqlstate',None));a.save(root/'manifest.json',m)
                    if q['name']=='connection':raise ValueError('Connection policy unavailable') from None
                    continue
                raw=json.dumps(dict(columns=cols,postgres_type_oids=oids,rows=rows),default=str,allow_nan=False).encode();target=root/(q['name']+'.json.gz');target.write_bytes(gzip.compress(raw,mtime=0))
                q.update(status='captured' if len(rows)<=q['max_rows'] else 'overflow',path=target.name,sha256=a.digest(target.read_bytes()),response_sha256=a.digest(raw),rows=len(rows),captured_at=datetime.now(UTC).isoformat());a.save(root/'manifest.json',m)
                if len(rows)>q['max_rows']:raise ValueError('Frozen row bound exceeded')
                if q['name']=='connection' and (cols!=['read_only','statement_timeout'] or rows!=[('on','90s')]):raise ValueError('Connection guard failed')
                print(q['name'],len(rows),'retained',flush=True)
        m.update(status='captured_with_gaps' if any(q['status']!='captured' for q in m['queries']) else 'captured_pending_qualification',completed_at=datetime.now(UTC).isoformat())
    except Exception as e:m.update(status='incomplete',error_type=type(e).__name__,sqlstate=getattr(e,'sqlstate',None))
    finally:
        if tunnel:tunnel.close()
        a.save(root/'manifest.json',m);a.save(OUT/'capture.json',dict(archive=str(root),manifest_sha256=a.digest((root/'manifest.json').read_bytes()),protocol_sha256=m['protocol_sha256'],status=m['status']))
    print(m['status'],str(root),flush=True)
    if m['status']=='incomplete':raise SystemExit(1)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('stage',choices=['prepare','capture']);args=parser.parse_args();{'prepare':prepare,'capture':capture}[args.stage]()
