"""Freeze deterministic U.S. event cases within verified retained source horizon."""
from pathlib import Path
from collections import defaultdict
import p424_bounded_source_gate as b
base=b.ROOT/'research/p424-data-gates-20261122-v1';out=base/'us-events';out.mkdir(exist_ok=True);assert not (out/'protocol.json').exists()
source=b.ROOT/'research/p424-identity-capture-20261122-v2/capture.json';c=b.read(source);root=Path(c['archive']);assert b.digest((root/'manifest.json').read_bytes())==c['manifest_sha256'];m=b.read(root/'manifest.json');by=defaultdict(list)
for q in m['queries']:
    if q['name'].startswith('identity-'):
        d=b.verified_query(root,q)
        for v in d['rows']:
            r=dict(zip(d['columns'],v,strict=True))
            if r['secinfostartdt'] and r['secinfoenddt'] and r['secinfostartdt']<='2025-12-31' and r['secinfoenddt']>='2023-08-31':by[r['permno']].append(r)
terminal=sorted(k for k,rs in by.items() if any(r['securityenddt'] and '2023-08-31'<=r['securityenddt']<'2025-12-31' for r in rs))[:8]
controls=[k for k in sorted(by) if k not in terminal][:8];ids=terminal+controls
planpath=b.ROOT/'research/p424-identity-capture-20261122-v2/next-capture-plan.json';plan=b.read(planpath)['follow_on_us_event_and_return_diagnostic']
qs=[dict(name='us-distributions',sql=plan['distribution_sql'],max_rows=2000),dict(name='us-delistings',sql=plan['delisting_sql'],max_rows=256)]
params={'us-distributions':[ids,'2023-08-31','2025-12-31'],'us-delistings':[ids]+['2023-08-31','2025-12-31']*4}
pp=b.ROOT/'var/research/p424-data-gates-20261122-v1/us-event-parameters.json';b.save(pp,params)
b.save(out/'protocol.json',dict(purpose='First8 sorted frozen-demand PERMNOs with source terminal dates within2023-08-31..2025-12-30 plus first8 other sorted overlapping IDs. Source event coverage only, no performance selection or return admission.',terminal_cases=len(terminal),controls=len(controls),queries=qs,max_queries=3,private_parameters=str(pp),private_parameters_sha256=b.digest(pp.read_bytes()),input_hashes={x.relative_to(b.ROOT).as_posix():b.digest(x.read_bytes()) for x in [Path(__file__),source,planpath,b.ROOT/'scripts/p424_bounded_source_gate.py']}))
