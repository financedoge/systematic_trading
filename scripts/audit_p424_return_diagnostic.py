"""Qualify bounded source structure without publishing or computing research returns."""
from collections import Counter, defaultdict
from datetime import date,timedelta
from decimal import Decimal
from pathlib import Path
import p424_bounded_source_gate as b
OUT=b.ROOT/'research/p424-data-gates-20261122-v1'

def factor_state(day,rows):
    # NULL boundaries never imply an open interval; ambiguous intervals never pick first.
    applicable=[r for r in rows if r['datadate'] is not None and r['thrudate'] is not None and r['datadate']<=day<=r['thrudate']]
    if len(applicable)!=1:return 'missing' if not applicable else 'overlap'
    v=applicable[0]['trfd']
    if v is None or not Decimal(str(v)).is_finite() or Decimal(str(v))<=0:return 'invalid_factor'
    return 'one_positive_factor'

def positive(value):
    return value is not None and Decimal(str(value)).is_finite() and Decimal(str(value))>0

def audit():
    data=b.verified(OUT/'returns');p=b.read(OUT/'returns/protocol.json');params=b.read(Path(p['private_parameters']))
    recovery=b.verified(OUT/'returns-recovery')
    rp=b.read(OUT/'returns-recovery/protocol.json');rparams=b.read(Path(rp['private_parameters']))
    specs={q['name']:q for q in p['queries']}
    pieces=[]
    for q in rp['queries']:
        name=q['name'];base='counterpart-price' if name.startswith('counterpart-price-') else name
        assert data[base] is None
        assert q['sql']==specs[base]['sql'] and q['max_rows']==specs[base]['max_rows']
        assert recovery[name] is not None
        if base=='counterpart-price':pieces.append((name,rparams[name]))
        else:assert rparams[name]==params[base]
    assert [v for _,ps in sorted(pieces) for v in zip(*ps,strict=True)]==list(zip(*params['counterpart-price'],strict=True))
    for base in ['counterpart-price','counterpart-factor','counterpart-dividend','global-split']:
        data[base]=[r for name,_ in sorted(pieces) for r in recovery[name]] if base=='counterpart-price' else recovery[base]
    anchors=set(zip(*params['global-price'],strict=True));pairs=set(zip(*params['global-factor'][:2],strict=True))
    result={}
    for feed in ['global','counterpart']:
        prices=data[feed+'-price'];factors=data[feed+'-factor'];events=data[feed+'-dividend']
        summary={'price_query_failed':prices is None,'factor_query_failed':factors is None,'dividend_query_failed':events is None}
        indexed=defaultdict(list)
        if factors is not None:
            for r in factors:
                assert (r['gvkey'],r['iid']) in pairs
                indexed[r['gvkey'],r['iid']].append(r)
            summary.update(factor_rows=len(factors),null_factor_boundaries=sum(r['datadate'] is None or r['thrudate'] is None for r in factors),reversed_factor_intervals=sum(r['datadate'] is not None and r['thrudate'] is not None and r['thrudate']<r['datadate'] for r in factors),carryfwd_counts=dict(Counter(str(r['carryfwd']) for r in factors)))
        if prices is not None:
            seen=set();covered=set();states=Counter();invalid=Counter()
            for r in prices:
                k=(r['gvkey'],r['iid'],r['anchor_date']);assert k in anchors
                assert date.fromisoformat(r['anchor_date'])-timedelta(days=14)<=date.fromisoformat(r['datadate'])<=date.fromisoformat(r['anchor_date'])
                pk=(*k,r['datadate']);assert pk not in seen,'Duplicate price key';seen.add(pk);covered.add(k)
                for field in ['prccd','ajexdi','qunit']:
                    if not positive(r[field]):invalid[field]+=1
                if factors is not None:states[factor_state(r['datadate'],indexed[r['gvkey'],r['iid']])]+=1
            summary.update(price_rows=len(prices),covered_anchors=len(covered),invalid_positive_fields=dict(invalid),factor_join_states=dict(states),currencies=dict(Counter(r['curcdd'] for r in prices)),quote_units=dict(Counter(str(r['qunit']) for r in prices)),price_status=dict(Counter(str(r['prcstd']) for r in prices)))
        if events is not None:
            assert all((r['gvkey'],r['iid']) in pairs and '2023-08-31'<=r['datadate']<='2026-11-20' for r in events)
            summary.update(dividend_rows=len(events),dividend_pairs=len({(r['gvkey'],r['iid']) for r in events}),dividend_rows_with_gross_and_net=sum(r['divgross'] is not None and r['divnet'] is not None for r in events))
        result[feed]=summary
    splits=data['global-split']
    if splits is not None:assert all((r['gvkey'],r['iid']) in pairs and '2023-08-31'<=r['datadate']<='2026-11-20' for r in splits)
    result.update(global_split_rows=None if splits is None else len(splits),research_returns_computed=0,publications=0,ready_for_strategy_study=False,limits=['Bounded structural source audit, not full continuous price/action audit.','Finite factor interval matching is diagnostic; interval/carry-forward semantics still need qualification.','Quotation/status conventions, FX, tax basis, terminal returns, historical publication availability and full-cohort identity remain gates.'])
    b.save(OUT/'return-assessment.json',result)
    import json
    print(json.dumps(result))
if __name__=='__main__':audit()
