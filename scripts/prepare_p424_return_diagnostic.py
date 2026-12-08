"""Prepare bounded counterpart and return source diagnostics; no publication."""
import json
from collections import Counter, defaultdict
from pathlib import Path
import p424_bounded_source_gate as b
import audit_p424_listing_cases_v2 as a
ROOT=b.ROOT
OUT=ROOT/'research/p424-data-gates-20261122-v1'

def prepare():
    c=b.verified(OUT/'counterpart');b.verified(OUT/'metadata')
    old=b.read(a.OUT/'capture.json');root=Path(old['archive'])
    assert b.digest((root/'manifest.json').read_bytes())==old['manifest_sha256']
    m=b.read(root/'manifest.json');q=next(q for q in m['queries'] if q['name']=='dated-currency-and-quotation-context')
    d=b.verified_query(root,q);global_rows=[dict(zip(d['columns'],r,strict=True)) for r in d['rows']]
    private=b.read(a.PRIVATE);anchors={tuple(v) for v in private['anchors']}
    feeds={}
    for name,rows in [('global',global_rows),('counterpart',c['counterpart-currency-quotation'])]:
        indexed=defaultdict(list)
        for r in rows:
            k=(r['gvkey'],r['iid'],r['anchor_date']);assert k in anchors
            indexed[k].append(r)
        assert set(indexed)==anchors
        feeds[name]=indexed
    currencies=a.public_currencies();counts=defaultdict(Counter)
    for case in private['cases']:
        for context in case['contexts']:
            for side in ['report','decision']:
                outcomes=[a.currency_evidence(feeds['global'][g,i,context[side]]+feeds['counterpart'][g,i,context[side]],currencies.get((context['accession'],case['isin']))) for g,i in case['pairs']]
                counts[case['category']].update(outcomes)
                n=outcomes.count('raw_currency_matches_SEC')
                counts[case['category']][f'contexts_{"none" if n==0 else "one" if n==1 else "multiple"}_matching_issues']+=1
    coverage=Counter()
    for k in anchors:
        present=tuple(any(r['datadate'] is not None for r in feeds[f][k]) for f in ['global','counterpart'])
        coverage[str(present)]+=1
    b.save(OUT/'counterpart-assessment.json',dict(anchors=len(anchors),coverage=dict(coverage),categories={k:dict(v) for k,v in counts.items()},mapping_admissions=0,publications=0,limitation='Currency matches are diagnostic only; no primary-listing inference or current-descriptor backfill.'))
    out=OUT/'returns';out.mkdir(exist_ok=True)
    if (out/'protocol.json').exists():raise FileExistsError('Already frozen')
    params={};queries=[]
    gs=[v[0] for v in private['pairs']];ids=[v[1] for v in private['pairs']]
    ag=[v[0] for v in private['anchors']];ai=[v[1] for v in private['anchors']];ad=[v[2] for v in private['anchors']]
    for label,schema,prefix in [('global','comp_global_daily','g_'),('counterpart','comp_na_daily_all','')]:
        for kind in ['price','factor','dividend']:
            name=f'{label}-{kind}'
            if kind=='price':
                sql=f'WITH requests AS (SELECT * FROM unnest(%s::text[],%s::text[],%s::date[]) AS k(gvkey,iid,anchor_date)) SELECT k.anchor_date,p.gvkey,p.iid,p.datadate,p.curcdd,p.prccd,p.ajexdi,p.qunit,p.prcstd,p.cshtrd FROM requests k JOIN {schema}.{prefix}sec_dprc p ON p.gvkey=k.gvkey AND p.iid=k.iid AND p.datadate BETWEEN k.anchor_date-14 AND k.anchor_date ORDER BY k.gvkey,k.iid,k.anchor_date,p.datadate LIMIT 10001';par=[ag,ai,ad]
            elif kind=='factor':
                sql=f'SELECT p.gvkey,p.iid,p.datadate,p.thrudate,p.trfd,p.carryfwd FROM {schema}.{prefix}sec_dtrt p JOIN unnest(%s::text[],%s::text[]) AS k(gvkey,iid) ON p.gvkey=k.gvkey AND p.iid=k.iid WHERE p.datadate<=%s AND (p.thrudate>=%s OR p.thrudate IS NULL) ORDER BY p.gvkey,p.iid,p.datadate,p.thrudate LIMIT 10001';par=[gs,ids,'2026-11-20','2023-08-31']
            else:
                sql=f'SELECT p.gvkey,p.iid,p.datadate,p.curcddv,p.div,p.divgross,p.divnet,p.cheqv,p.anncdate,p.paydate FROM {schema}.{prefix}sec_divid p JOIN unnest(%s::text[],%s::text[]) AS k(gvkey,iid) ON p.gvkey=k.gvkey AND p.iid=k.iid WHERE p.datadate BETWEEN %s AND %s ORDER BY p.gvkey,p.iid,p.datadate LIMIT 10001';par=[gs,ids,'2023-08-31','2026-11-20']
            queries.append(dict(name=name,sql=sql,max_rows=10000));params[name]=par
    name='global-split';queries.append(dict(name=name,sql='SELECT p.gvkey,p.iid,p.datadate,p.split,p.splitf FROM comp_global_daily.g_sec_split p JOIN unnest(%s::text[],%s::text[]) AS k(gvkey,iid) ON p.gvkey=k.gvkey AND p.iid=k.iid WHERE p.datadate BETWEEN %s AND %s ORDER BY p.gvkey,p.iid,p.datadate LIMIT 1001',max_rows=1000));params[name]=[gs,ids,'2023-08-31','2026-11-20']
    pp=ROOT/'var/research/p424-data-gates-20261122-v1/returns-parameters.json';b.save(pp,params)
    inputs=[Path(__file__),ROOT/'scripts/p424_bounded_source_gate.py',OUT/'metadata/capture.json',OUT/'counterpart/capture.json',ROOT/'research/p424-global-metadata-20261122-v1/capture.json',a.PRIVATE]
    b.save(out/'protocol.json',dict(purpose='Same deterministic 58 issue pairs;14-day anchor price windows and bounded event/factor intervals; source diagnosis only, no research returns/publication. NULL factor ends remain unresolved.',input_hashes={p.relative_to(ROOT).as_posix():b.digest(p.read_bytes()) for p in inputs},private_parameters=str(pp),private_parameters_sha256=b.digest(pp.read_bytes()),max_queries=8,queries=queries))
    print(json.dumps(b.read(OUT/'counterpart-assessment.json')))
if __name__=='__main__':prepare()
