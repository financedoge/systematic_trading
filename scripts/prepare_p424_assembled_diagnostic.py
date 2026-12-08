"""Freeze native assembled-record reconciliation using observed schemas."""
from pathlib import Path
import p424_bounded_source_gate as b
base=b.ROOT/'research/p424-data-gates-20261122-v1';out=base/'assembled';out.mkdir(exist_ok=True)
assert not (out/'protocol.json').exists()
sem=b.verified(base/'semantics');prior=b.read(base/'returns/protocol.json');par=b.read(Path(prior['private_parameters']));queries=[];params={}
for label,schema,table in [('global','comp_global_daily','g_secd'),('counterpart','comp_na_daily_all','secd')]:
    fields=['gvkey','iid','datadate','curcdd','prccd','ajexdi','trfd','prcstd']+(['qunit'] if label=='global' else [])
    assert set(fields)<={r['name'] for r in sem['source-columns'] if r['schema']==schema and r['table_name']==table}
    for j in range(0,len(par['global-price'][0]),32):
        n=f'{label}-assembled-{j//32:02d}';sql=f'WITH requests AS (SELECT * FROM unnest(%s::text[],%s::text[],%s::date[]) AS k(gvkey,iid,anchor_date)) SELECT k.anchor_date,'+','.join('p.'+v for v in fields)+f' FROM requests k JOIN {schema}.{table} p ON p.gvkey=k.gvkey AND p.iid=k.iid AND p.datadate BETWEEN k.anchor_date-14 AND k.anchor_date ORDER BY k.gvkey,k.iid,k.anchor_date,p.datadate LIMIT 2001'
        queries.append(dict(name=n,sql=sql,max_rows=2000));params[n]=[v[j:j+32] for v in par['global-price']]
    n=label+'-price-status';queries.append(dict(name=n,sql=f'SELECT prcstdcd,prcstddesc FROM {schema}.r_prc_stat ORDER BY prcstdcd LIMIT 101',max_rows=100))
pp=b.ROOT/'var/research/p424-data-gates-20261122-v1/assembled-parameters.json';b.save(pp,params)
b.save(out/'protocol.json',dict(purpose='Same diagnostic anchors, vendor assembled daily price/factor reconciliation and price-status reference. North American assembled schema has no QUNIT; no imputation. No current identity fields selected; no publication or return computation.',queries=queries,max_queries=len(queries)+1,private_parameters=str(pp),private_parameters_sha256=b.digest(pp.read_bytes()),input_hashes={p.relative_to(b.ROOT).as_posix():b.digest(p.read_bytes()) for p in [Path(__file__),base/'semantics/capture.json',base/'returns/protocol.json',b.ROOT/'scripts/p424_bounded_source_gate.py']}))
