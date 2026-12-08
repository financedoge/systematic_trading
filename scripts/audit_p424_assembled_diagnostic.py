"""Reconcile vendor assembled rows with retained components, never infer intervals."""
from collections import Counter,defaultdict
from decimal import Decimal
import json
import p424_bounded_source_gate as b
from audit_p424_return_diagnostic import positive
OUT=b.ROOT/'research/p424-data-gates-20261122-v1'

def indexed(rows):
    result={}
    for r in rows:
        key=tuple(r[k] for k in ['gvkey','iid','anchor_date','datadate'])
        if key in result:raise ValueError('Duplicate diagnostic key')
        result[key]=r
    return result

def compare(left,right):
    x=indexed(left);y=indexed(right);mismatches=Counter()
    for k in x.keys() & y.keys():
        for field in ['curcdd','prccd','ajexdi','prcstd']:
            if x[k][field]!=y[k][field]:mismatches[field]+=1
    return dict(component_rows=len(x),assembled_rows=len(y),component_only_keys=len(x.keys()-y.keys()),assembled_only_keys=len(y.keys()-x.keys()),field_mismatches=dict(mismatches),assembled_positive_factors=sum(positive(v['trfd']) for v in y.values()),assembled_missing_or_invalid_factors=sum(not positive(v['trfd']) for v in y.values()))

def audit():
    native=b.verified(OUT/'assembled');orig=b.verified(OUT/'returns');recovery=b.verified(OUT/'returns-recovery');results={}
    for feed in ['global','counterpart']:
        rows=[r for k,rs in native.items() if k.startswith(feed+'-assembled-') for r in rs]
        old=orig['global-price'] if feed=='global' else [r for k,rs in recovery.items() if k.startswith('counterpart-price-') for r in rs]
        result=compare(old,rows)
        factors=orig['global-factor'] if feed=='global' else recovery['counterpart-factor'];by=defaultdict(list)
        for r in factors:by[r['gvkey'],r['iid']].append(r)
        outcomes=Counter()
        for r in rows:
            matches=[v for v in by[r['gvkey'],r['iid']] if v['datadate'] is not None and v['thrudate'] is not None and v['datadate']<=r['datadate']<=v['thrudate']]
            if len(matches)==1 and positive(matches[0]['trfd']) and positive(r['trfd']):outcomes['finite_interval_equal' if Decimal(str(matches[0]['trfd']))==Decimal(str(r['trfd'])) else 'finite_interval_differs']+=1
            else:outcomes['no_unambiguous_positive_finite_component']+=1
        result['factor_reconciliation']=dict(outcomes);result['reference_status_rows']=len(native[feed+'-price-status']);results[feed]=result
    results.update(publications=0,research_returns_computed=0,limitation='Native assembled factors can be audited directly as a distinct source recipe; agreement here does not certify NULL interval semantics, total-return tax basis, listing identity, terminal coverage or FX.')
    b.save(OUT/'assembled-assessment.json',results);print(json.dumps(results))
if __name__=='__main__':audit()
