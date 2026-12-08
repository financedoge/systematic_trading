"""Aggregate-only audits for bounded FX and U.S. event receipts."""
from collections import Counter
from datetime import date,timedelta
from decimal import Decimal
from pathlib import Path
import json
import p424_bounded_source_gate as b
from audit_p424_return_diagnostic import positive
OUT=b.ROOT/'research/p424-data-gates-20261122-v1'

def unique(rows,fields):
    result={}
    for r in rows:
        key=tuple(r[f] for f in fields)
        if key in result:raise ValueError('Duplicate source key')
        result[key]=r
    return result

def audit():
    f=b.verified(OUT/'fx-gbp-route');p=b.read(OUT/'fx-gbp-route/protocol.json');params=b.read(Path(p['private_parameters']))
    fx={};indexed={}
    for feed in ['global','counterpart']:
        n=feed+'-fx-gbp';rows=f[n];dates,base,ccys=params[n];keys={(base,c,d) for c in ccys for d in dates}
        idx=unique(rows,['fromcurd','tocurd','datadate']);assert set(idx)<=keys;indexed[feed]=idx
        fx[feed]=dict(rows=len(rows),expected_keys=len(keys),missing_keys=len(keys-set(idx)),invalid_rates=sum(not positive(r['exratd']) for r in rows),type_counts=dict(Counter(r['exrattpd'] for r in rows)))
    fx['cross_feed_mismatched_records']=sum(indexed['global'][k]!=indexed['counterpart'][k] for k in indexed['global'].keys() & indexed['counterpart'].keys())
    fx['limitation']='Source coverage only. GBP cross-rate direction, rate type, fixing time and historical availability require documented qualification before any FX conversion.'
    b.save(OUT/'fx-assessment.json',fx)
    e=b.verified(OUT/'us-events');daily=b.verified(OUT/'us-daily')['us-event-daily'];dp=b.read(OUT/'us-daily/protocol.json');par=b.read(Path(dp['private_parameters']))['us-event-daily'];expected={i:(perm,day) for perm,day,i in zip(*par,strict=True)}
    unique(daily,['case_id','dlycaldt']);cases=[]
    for r in daily:
        perm,day=expected[r['case_id']];assert r['permno']==perm and r['anchor_date']==day
        assert date.fromisoformat(day)-timedelta(days=7)<=date.fromisoformat(r['dlycaldt'])<=date.fromisoformat(day)+timedelta(days=7)
    for i,kind in enumerate(dp['case_kinds']):
        perm,day=expected[i];rs=[r for r in daily if r['case_id']==i];anchor=[r for r in rs if r['dlycaldt']==day]
        result=dict(case_id=i,kind=kind,rows=len(rs),anchor_rows=len(anchor),return_available_anchor_rows=sum(r['dlyretmissflg']=='NA' and r['dlyret'] is not None for r in anchor),delisting_flag_anchor_rows=sum(r['dlydelflg']=='Y' for r in anchor))
        if kind=='delisting':
            ev=[r for r in e['us-delistings'] if r['permno']==perm and r['deldlydt']==day]
            assert len(ev)==1
            result['event_and_daily_return_equal']=len(anchor)==1 and anchor[0]['dlyret'] is not None and Decimal(anchor[0]['dlyret'])==Decimal(ev[0]['delret'])
        cases.append(result)
    us=dict(distribution_rows=len(e['us-distributions']),delisting_rows=len(e['us-delistings']),daily_rows=len(daily),ordinary_distribution_rows=sum(r['disordinaryflg']=='Y' for r in e['us-distributions']),nonordinary_distribution_rows=sum(r['disordinaryflg']=='N' for r in e['us-distributions']),cases=cases,price_flags=dict(Counter(r['dlyprcflg'] for r in daily)),return_missing_flags=dict(Counter(r['dlyretmissflg'] for r in daily)),return_duration_flags=dict(Counter(r['dlyretdurflg'] for r in daily)),publications=0,backtests=0,limits=['Window ends2025-12-31; no2026 coverage inferred.','Diagnostic adjustment/security-payment cases are not proof of a clean split case.','Do not append event delisting returns or dividends to CIZ daily total returns a second time.','Event/daily equality is tested, not assumed; source capture does not audit full histories or establish point-in-time availability.'])
    b.save(OUT/'us-assessment.json',us);print(json.dumps(dict(fx=fx,us=us)))
if __name__=='__main__':audit()
