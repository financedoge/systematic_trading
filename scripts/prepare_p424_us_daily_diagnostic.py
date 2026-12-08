"""Freeze <=8 dated event windows, selected without looking at daily returns."""
from pathlib import Path
import p424_bounded_source_gate as b
base=b.ROOT/'research/p424-data-gates-20261122-v1';out=base/'us-daily';out.mkdir(exist_ok=True);assert not (out/'protocol.json').exists()
x=b.verified(base/'us-events');events=[]
for r in sorted(x['us-delistings'],key=lambda r:(r['deldlydt'],r['permno']))[:4]:events.append(dict(kind='delisting',permno=r['permno'],day=r['deldlydt']))
criteria=[('ordinary',lambda r:r['disordinaryflg']=='Y'),('nonordinary',lambda r:r['disordinaryflg']=='N'),('adjustment',lambda r:r['disfacpr'] not in [None,'0.000000','-1.000000']),('security_payment',lambda r:r['dispaymenttype']=='OS')]
for kind,pred in criteria:
    rows=sorted((r for r in x['us-distributions'] if pred(r)),key=lambda r:(r['disexdt'],r['permno'],r['disseqnbr']))
    if rows:events.append(dict(kind=kind,permno=rows[0]['permno'],day=rows[0]['disexdt']))
fields='permno dlycaldt dlydelflg dlyprc dlyprcflg dlyprevprc dlyprevdt dlyret dlyretx dlyreti dlyretmissflg dlyretdurflg dlyorddivamt dlynonorddivamt dlyfacprc dlydistretflg'.split()
q=dict(name='us-event-daily',max_rows=500,sql='WITH requests AS (SELECT * FROM unnest(%s::bigint[],%s::date[],%s::integer[]) AS k(permno,anchor_date,case_id)) SELECT k.case_id,k.anchor_date,'+','.join('p.'+v for v in fields)+' FROM requests k JOIN crsp_a_stock.dsf_v2 p ON p.permno=k.permno AND p.dlycaldt BETWEEN k.anchor_date-7 AND k.anchor_date+7 ORDER BY k.case_id,p.dlycaldt LIMIT 501')
pp=b.ROOT/'var/research/p424-data-gates-20261122-v1/us-daily-parameters.json';b.save(pp,{'us-event-daily':[[r['permno'] for r in events],[r['day'] for r in events],list(range(len(events)))]})
b.save(out/'protocol.json',dict(purpose='First4 terminal dates plus first ordinary/nonordinary/adjustment/security-payment cases; 7 calendar days each side; no performance selection. Same day may serve multiple categories, retained explicitly. No portfolio return computation.',case_kinds=[r['kind'] for r in events],queries=[q],max_queries=2,private_parameters=str(pp),private_parameters_sha256=b.digest(pp.read_bytes()),input_hashes={p.relative_to(b.ROOT).as_posix():b.digest(p.read_bytes()) for p in [Path(__file__),base/'us-events/capture.json',b.ROOT/'research/p424-stock-sources-20261122-v1/governed-catalog-inventory.json',b.ROOT/'scripts/p424_bounded_source_gate.py']}))
