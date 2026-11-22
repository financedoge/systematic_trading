"""Validation, controls, attribution and inspection for the sealed FR25 stop study."""
from __future__ import annotations
import argparse
from collections import deque
from datetime import date
from decimal import Decimal as D
import html
import shutil

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

import research_fr25_stops as st
from research_cash_relative_retest import clean
from systematic_trading.backtest.accounting import quantize_money as qm
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance
from systematic_trading.research.momentum_replay import freeze_usd_bundle, native_parity, run_usd_reference, usd_instruments


def selected(name, cost=5, delay=0):
    return st.gzread(st.WORK/'selected'/f'{name}-c{cost}d{delay}.json.gz')


def targets_for_orders(result):
    """Encode exact requested orders, for independent accounting (not signal validation)."""
    positions, cash, decisions = {}, D(1_000_000), {}
    fills = {}
    for f in result['fills']:
        fills.setdefault(f['date'],[]).append(f)
    for row in result['paths']:
        day = row['date']
        if day in result['schedule']:
            r = result['schedule'][day]
            ref = {s:D(v) for s,v in r['reference'].items()}
            nav = cash+sum(qm(q*ref[s]) for s,q in positions.items())
            targets = []
            for s in sorted(positions.keys()|r['desired'].keys()):
                q = positions.get(s,0); desired = r['desired'].get(s,0)
                delta = desired-q
                price = qm(ref[s]); current = qm(q*price)
                target = D(0) if not desired else current+(D(delta)+(D('.25') if delta>0 else D('-.25') if delta<0 else D(0)))*price
                targets.append(dict(symbol=s,target_weight=str(target/nav),sleeve='fr25-stop-research',rationale='Exact requested-order accounting validation'))
            if sum(D(r['target_weight']) for r in targets)>1:
                raise ValueError('Encoded order targets exceed account budget')
            decisions[day] = dict(signal_session=day,known_through=r['known_through'],targets=targets)
        for f in fills.get(day,[]):
            q=f['quantity'];s=f['symbol']
            positions[s]=positions.get(s,0)+q
            cash-=qm(abs(q)*D(f['price']))*(1 if q>0 else -1)+D(f['fee'])
            if positions[s]==0:
                del positions[s]
    return decisions


def native():
    p=st.validate();study=st.Study()
    from systematic_trading.config import AppSettings
    if AppSettings().lean_runtime_backend!='native':
        raise ValueError('Native Windows LEAN required')
    contract=st.WORK/'native-contract'
    if not contract.exists():
        contract.mkdir()
        shutil.copytree(st.REPO/'src/systematic_trading',contract/'source/systematic_trading',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        st.write(contract/'protocol.json',dict(initial_cash_usd=1_000_000,limitations=p['limitations']))
        st.write(contract/'input_manifest.json',{f.relative_to(contract).as_posix():st.digest(f) for f in sorted(contract.rglob('*')) if f.is_file()})
    days=study.days[study.start:]
    quotes={s:{d:dict(open=str(study.prices['open'][i][s]),close=str(study.prices['close'][i][s]),
                    reference=str(study.prices['close'][i-1][s])) for i,d in enumerate(study.days) if i>=study.start} for s in study.symbols}
    receipts=[]
    for name,cost,delay in [('monthly',5,0),('adaptive',5,0),('adaptive',20,1)]:
        result=selected(name,cost,delay); key=f'{name}-c{cost}d{delay}'
        decisions=targets_for_orders(result)
        bundle=st.WORK/'native-bundles'/key
        freeze_usd_bundle(bundle,contract,st.read(st.WORK/'recipe.json'),decisions,quotes,days,cost)
        oracle=run_usd_reference(bundle)
        expected=[{k:v for k,v in f.items() if k in ('date','symbol','quantity','price','fee')} for f in result['fills']]
        if oracle['fills']!=expected:
            first=next((i for i,(a,b) in enumerate(zip(oracle['fills'],expected)) if a!=b),None)
            raise ValueError(f'Independent Python order replay mismatch {key}: {first}')
        error=max(abs(float(a['nav'])-b['nav']) for a,b in zip(oracle['nav'],result['paths'],strict=True))
        if error>.011:
            raise ValueError('Unexpected NAV valuation discrepancy '+str(error))
        receipt=native_parity(bundle,st.WORK/'native'/key,None,cpus='2')
        receipts.append(dict(case=key,status=receipt['status'],exact_fills_fees=True,
                             max_nav_aggregation_rounding_usd=error,
                             receipt_sha256=st.digest(st.WORK/'native'/key/'run.json')))
        print('Native',key,receipt['status'],'aggregation rounding',error,flush=True)
    st.write(st.OUT/'native-validation.json',dict(cases=receipts,scope='Independent native orders, fills, fees, cash and cent-rounded NAV. Also verifies exact requested fills against the standard app engine. Does not independently establish correctness of stop signals.'))


def replay_targets(study, decisions, removed=()):
    """Matched app replay for benchmarks and fixed-event leader-withholding stresses."""
    members={**study.members,'URTH':usd_instruments()['URTH']}
    ix=range(study.start,len(study.days));days=[date.fromisoformat(study.days[i]) for i in ix]
    close={d:{**study.prices['close'][i],'URTH':qm(D(str(study.a['urth_close'][i])))} for i,d in zip(ix,days)}
    opens={d:{**study.prices['open'][i],'URTH':qm(D(str(study.a['urth_open'][i])))} for i,d in zip(ix,days)}
    reference={d:{**study.prices['close'][i-1],'URTH':qm(D(str(study.a['urth_close'][i-1])))} for i,d in zip(ix,days)}
    schedule={date.fromisoformat(day):[AllocationTarget.model_validate(t) for t in row['targets'] if t['symbol'] not in removed]
              for day,row in decisions.items()}
    result=st.DailyBacktestEngine().run(trade_dates=days,instruments=members,
        initial_cash=[CashBalance(currency='USD',amount=D(1_000_000))],daily_prices=close,
        daily_execution_prices=opens,daily_rebalance_prices=reference,
        daily_fx_to_cnh={d:{'USD':D(1)} for d in days},target_schedule=schedule,transaction_cost_bps=D(5))
    return dict(paths=[dict(date=str(r.trade_date),nav=float(r.nav_cnh),fees=0,turnover=0,
                           exposure=float(r.gross_exposure_cnh/r.nav_cnh)) for r in result.nav_series])


def lots(fills,symbol):
    queue=deque();out=[]
    for f in fills:
        if f['symbol']!=symbol:
            continue
        q=f['quantity'];price=float(f['price']);fee=float(f['fee'])/abs(q)
        if q>0:
            queue.append([q,price,fee,f['date']])
        else:
            left=-q
            while left:
                lot=queue[0];n=min(left,lot[0])
                out.append(dict(entry=lot[3],exit=f['date'],quantity=n,entry_price=lot[1],exit_price=price,
                                net_pnl=n*(price-lot[1]-fee-lot[2]),net_return=(price-fee)/(lot[1]+lot[2])-1))
                left-=n;lot[0]-=n
                if not lot[0]:queue.popleft()
    return out


def report():
    p=st.validate();study=st.Study();summary=st.read(st.OUT/'summary.json');selection=st.read(st.OUT/'selection.json')
    curves={n:selected(n) for n in ('monthly','fixed','adaptive','adaptive_cash')}
    windows={'evaluation':('2021-01-01',p['end']),'pre2023':('2021-01-01','2022-12-31'),
             'since2023':('2023-01-01',p['end']),'recent':('2026-10-01',p['end']),
             **{str(y):(f'{y}-01-01',min(f'{y}-12-31',p['end'])) for y in range(2021,2027)}}
    # Complete fixed-grid surfaces, explicitly diagnostic and never selected on evaluation.
    grid={}
    for name in ['monthly',*st.FIXED,*st.ADAPTIVE]:
        grid[name]={}
        for c,d in ((5,0),(10,0),(5,1)):
            r=st.gzread(st.WORK/'grid'/f'{name}-c{c}d{d}.json.gz')
            grid[name][f'{c}-{d}']={w:st.stats(r,*bounds) for w,bounds in windows.items()}
    st.write(st.OUT/'grid-evaluation.json',grid)
    # Forward candidate uses the exact original selector on trailing three calendar years.
    latest={}
    for name in grid:
        latest[name]={}
        for c,d in ((5,0),(10,0),(5,1)):
            r=st.gzread(st.WORK/'grid'/f'{name}-c{c}d{d}.json.gz')
            latest[name][f'{c}-{d}']=st.stats(r,'2023-11-22',p['end'])
    st.write(st.OUT/'latest-selection.json',{family:st.select(g,latest) for family,g in [('fixed',st.FIXED),('adaptive',st.ADAPTIVE)]})
    controls={}
    for s in [*study.symbols,'URTH','cash']:
        dec={st.START:dict(targets=[] if s=='cash' else [dict(symbol=s,target_weight='0.98',sleeve='context',rationale='Buy and hold context')])}
        r=replay_targets(study,dec)
        controls[s]={w:st.stats(r,*bounds) for w,bounds in windows.items()}
    # Simple six-slot positive 126-session momentum, equal weights, calendar monthly.
    dec={}
    for d in study.monthly:
        if st.START<=d<=p['end']:
            i=study.days.index(d); mom=study.a['close'][i-1]/study.a['close'][i-127]-1
            chosen=sorted((j for j in range(len(mom)) if mom[j]>0),key=lambda j:(-mom[j],study.symbols[j]))[:6]
            dec[d]=dict(targets=[dict(symbol=study.symbols[j],target_weight=str(.98/6),sleeve='context',rationale='Simple 126-session momentum') for j in chosen])
    r=replay_targets(study,dec);controls['simple_momentum']={w:st.stats(r,*b) for w,b in windows.items()}
    for by_window in controls.values():
        for values in by_window.values():
            values['fees_usd']=None
            values['annual_turnover']=None
    st.write(st.OUT/'controls.json',controls)
    attribution={};weakest=[];stress={}
    for name in ('monthly','adaptive'):
        result=curves[name];rows=result['paths'];days=np.array([r['date'] for r in rows]);nav=np.array([r['nav'] for r in rows])
        pnl=np.array([r['contribution'] for r in rows]);attribution[name]={}
        for era,(start,end) in windows.items():
            ix=np.flatnonzero((days>=start)&(days<=end));base=nav[ix[0]-1] if ix[0] else 1e6
            values=pnl[ix].sum(axis=0);positive=np.maximum(values,0).sum();net=values.sum()
            leaders=np.argsort(-values)
            attribution[name][era]=[dict(symbol=study.symbols[j],net_pnl=float(values[j]),opening_nav_pp=float(values[j]/base*100),
                share_positive=float(max(values[j],0)/positive) if positive else None,
                share_net=float(values[j]/net) if abs(net)>1 else None) for j in leaders]
        decisions=targets_for_orders(result)
        train_ix=np.flatnonzero((days>='2018-01-01')&(days<='2020-12-31'))
        train_leaders=[study.symbols[j] for j in np.argsort(-pnl[train_ix].sum(axis=0))[:3]]
        eval_leaders=[r['symbol'] for r in attribution[name]['evaluation'][:3]]
        stress[name]={}
        for label,leaders in [('training',train_leaders),('retrospective',eval_leaders)]:
            for n in (1,3):
                r=replay_targets(study,decisions,removed=leaders[:n])
                stress[name][f'{label}_top{n}']=dict(excluded=leaders[:n],metrics={w:st.stats(r,*b) for w,b in windows.items()})
                for values in stress[name][f'{label}_top{n}']['metrics'].values():
                    values['fees_usd']=None
                    values['annual_turnover']=None
        if name!='adaptive':
            continue
        for era in [str(y) for y in range(2021,2027)]:
            symbol=min(attribution[name][era],key=lambda r:r['net_pnl'])['symbol'];j=study.symbols.index(symbol)
            start,end=windows[era];ix=np.flatnonzero((days>=start)&(days<=end));ai=np.searchsorted(study.a['days'],days[ix])
            dates=np.array([date.fromisoformat(d) for d in days[ix]])
            fig,axes=plt.subplots(4,1,figsize=(13,9),sharex=True,gridspec_kw={'height_ratios':[3,1,1,1]})
            axes[0].plot(dates,study.a['close'][ai,j],label='Adjusted close',lw=1.2)
            levels=[result['audit'][i]['stops'].get(symbol,np.nan) if result['audit'][i]['policy']!='monthly' else np.nan for i in ix]
            if np.isfinite(levels).any():
                axes[0].plot(dates,levels,label='Trailing stop',color='#d97706',lw=1)
            else:
                axes[0].text(.02,.04,'Training selected monthly: no active stop',transform=axes[0].transAxes,fontsize=10)
            f=[f for f in result['fills'] if f['symbol']==symbol and start<=f['date']<=end]
            for side,color,marker in [(1,'#008080','^'),(-1,'#c2414b','v')]:
                fs=[x for x in f if x['quantity']*side>0]
                axes[0].scatter([date.fromisoformat(x['date']) for x in fs],[float(x['price']) for x in fs],c=color,marker=marker,s=40,label='Buy fills' if side>0 else 'Sell fills')
            axes[1].bar(dates,study.a['volume'][ai,j]/1e6,color='#94a3b8');axes[1].set_ylabel('Raw vol (m)')
            axes[2].step(dates,[result['audit'][i]['quantities'].get(symbol,0) for i in ix],where='post');axes[2].set_ylabel('Held units')
            axes[3].plot(dates,pnl[ix,j].cumsum());axes[3].axhline(0,color='gray',lw=.5);axes[3].set_ylabel('Net P&L USD')
            axes[0].legend(ncol=4,fontsize=8);fig.suptitle(f'{era}: {symbol} — lowest net contribution, selected adaptive policy')
            for ax in axes:ax.grid(alpha=.15)
            fig.tight_layout();file=f'weakest-{era}-{symbol}.png';fig.savefig(st.OUT/file,dpi=140);plt.close(fig)
            outcomes=[r for r in lots(result['fills'],symbol) if start<=r['exit']<=end]
            record=dict(era=era,symbol=symbol,criterion='Lowest net contribution / opening NAV; risky ETFs only',
                contribution=next(r for r in attribution[name][era] if r['symbol']==symbol),chart=file,fills=f,outcomes=outcomes,
                daily=[dict(date=days[i],close=float(study.a['close'][k,j]),volume=int(study.a['volume'][k,j]),
                   stop=result['audit'][i]['stops'].get(symbol),quantity=result['audit'][i]['quantities'].get(symbol,0),
                   excluded=symbol in result['audit'][i]['excluded'],policy=result['audit'][i]['policy']) for i,k in zip(ix,ai)])
            st.write(st.OUT/f'weakest-{era}.json',clean(record));weakest.append({k:v for k,v in record.items() if k not in ('daily','fills','outcomes')})
    st.write(st.OUT/'attribution.json',attribution);st.write(st.OUT/'winner-stress.json',stress);st.write(st.OUT/'weakest.json',weakest)
    # Conditional, paired block uncertainty; no claim of correcting the family search.
    rng=np.random.default_rng(20261122);base=curves['monthly']['paths'];alt=curves['adaptive']['paths']
    days=np.array([r['date'] for r in base]);rs=[]
    for result in (base,alt):
        nav=np.r_[1e6,[r['nav'] for r in result]];rs.append((nav[1:]/nav[:-1]-1)[days>='2021-01-01'])
    rs=np.column_stack(rs);n=len(rs);diff=[]
    for _ in range(2000):
        starts=rng.integers(n,size=(n+20)//21);ix=((starts[:,None]+np.arange(21))%n).ravel()[:n]
        sample=rs[ix];sh=sample.mean(axis=0)/sample.std(axis=0,ddof=1)*np.sqrt(252);diff.append(sh[1]-sh[0])
    st.write(st.OUT/'uncertainty.json',dict(conditional_adaptive_minus_monthly_sharpe_95=np.quantile(diff,[.025,.975]).tolist(),
        draws=2000,block_sessions=21,selection_corrected=False,interpretation='Descriptive conditional interval; no formal superiority claim.'))
    # Three main policies only in the leading figure.
    fig,axes=plt.subplots(2,1,figsize=(13,7),sharex=True)
    for name,color in [('monthly','#334155'),('fixed','#0d9488'),('adaptive','#d97706')]:
        rows=curves[name]['paths'];days=np.array([r['date'] for r in rows]);nav=np.array([r['nav'] for r in rows]);ix=np.flatnonzero(days>='2021-01-01')
        path=nav[ix]/nav[ix[0]-1];dates=[date.fromisoformat(x) for x in days[ix]]
        axes[0].plot(dates,path,label=name,color=color,lw=1.3,linestyle='--' if name=='fixed' else '-')
        draw=np.r_[1,path];dd=draw/np.maximum.accumulate(draw)-1
        axes[1].plot(dates,dd[1:]*100,color=color,lw=1)
    axes[0].set_ylabel('Net wealth, 2021 = 1');axes[1].set_ylabel('Drawdown %');axes[0].legend()
    for ax in axes:ax.grid(alpha=.2)
    fig.suptitle('FR25 close-tested stops — chronological selection, 5 bp / next open');fig.tight_layout()
    fig.savefig(st.OUT/'comparison.png',dpi=150);plt.close(fig)
    # Inspect the requested mechanism during the correction, without selecting on it.
    diagnostic=study.run('fixed-0.03')
    symbol='XLB';j=study.symbols.index(symbol)
    rows=diagnostic['paths'];days=np.array([r['date'] for r in rows]);ix=np.flatnonzero(days>='2026-10-01')
    ai=np.searchsorted(study.a['days'],days[ix]);dates=[date.fromisoformat(d) for d in days[ix]]
    fig,axes=plt.subplots(3,1,figsize=(13,8),sharex=True)
    for n,label,color in [('monthly','Monthly FR25','#334155'),('fixed-0.03','3% fixed, diagnostic','#0d9488'),('fixed-0.05','5% fixed, diagnostic','#d97706')]:
        r=st.gzread(st.WORK/'grid'/f'{n}-c5d0.json.gz')['paths'];nav=np.array([x['nav'] for x in r]);path=nav[ix]/nav[ix[0]-1]-1
        axes[0].plot(dates,path*100,label=label,color=color)
    axes[0].set_ylabel('Portfolio return %');axes[0].legend(fontsize=9)
    axes[1].plot(dates,study.a['close'][ai,j],label='XLB adjusted close')
    axes[1].plot(dates,[diagnostic['audit'][i]['stops'].get(symbol,np.nan) for i in ix],label='3% trailing level',color='#d97706')
    for sign,color,marker in [(1,'#0d9488','^'),(-1,'#c2414b','v')]:
        fs=[f for f in diagnostic['fills'] if f['symbol']==symbol and f['date']>='2026-10-01' and f['quantity']*sign>0]
        axes[1].scatter([date.fromisoformat(f['date']) for f in fs],[float(f['price']) for f in fs],c=color,marker=marker,s=45,label='Buy' if sign>0 else 'Sell')
    axes[1].legend(fontsize=9,ncol=4);axes[1].set_ylabel('Adjusted USD')
    axes[2].bar(dates,study.a['volume'][ai,j]/1e6,color='#94a3b8');axes[2].set_ylabel('Raw volume (m)')
    for ax in axes:ax.grid(alpha=.2)
    fig.suptitle('October–November correction: fixed-stop diagnostics, not selected thresholds');fig.tight_layout()
    fig.savefig(st.OUT/'recent-correction.png',dpi=150);plt.close(fig)
    st.write(st.OUT/'recent-stop-inspection.json',dict(policy='fixed-0.03',selection_status='Diagnostic only; failed chronological selection',
        events=[r for r in diagnostic['events'] if r['date']>='2026-10-01'],
        fills=[r for r in diagnostic['fills'] if r['date']>='2026-10-01'],
        xlb_fifo=[r for r in lots(diagnostic['fills'],'XLB') if r['exit']>='2026-10-01']))
    st.write(st.OUT/'current-adaptive-distances.json',{s:{str(h):float(study.levels[f'adaptive-{h}-1'][-1,j]) for h in (21,63,252,1260)} for j,s in enumerate(study.symbols)})
    def table(headers,rows):
        return '<table><tr>'+''.join('<th>'+html.escape(h)+'</th>' for h in headers)+'</tr>'+''.join('<tr>'+''.join('<td>'+html.escape(str(c))+'</td>' for c in row)+'</tr>' for row in rows)+'</table>'
    def metrics_table(era):
        measure='cumulative' if era=='recent' else 'cagr'
        return table(['Policy','Net return' if era=='recent' else 'Net CAGR','Sharpe','Max DD','Turnover / yr','Exposure'],[
            [n,f"{summary[n]['5-0'][era][measure]:.2%}",f"{summary[n]['5-0'][era]['sharpe']:.3f}",f"{summary[n]['5-0'][era]['max_drawdown']:.2%}",
             f"{summary[n]['5-0'][era]['annual_turnover']:.2f}x",f"{summary[n]['5-0'][era]['mean_exposure']:.1%}"] for n in summary])
    parts=['<!doctype html><meta charset="utf-8"><title>FR25 stop rotation research</title><style>body{font:16px system-ui;max-width:1150px;margin:45px auto;color:#172c3c;line-height:1.55}table{border-collapse:collapse;width:100%;margin:18px 0}td,th{text-align:left;border-bottom:1px solid #ccd5db;padding:8px}th{background:#eff5f7}img{width:100%}details{margin:20px 0}a{color:#006e83}</style>',
        '<h1>FR25: do per-holding stops improve the portfolio?</h1>',
        f'<p>Frozen November 22, 2026 · Audited data through {p["end"]} · 14-ETF allocated recipe · Research only</p>',
        '<p><b>The selected stop policies do not establish an improvement.</b> Fixed stops fail the training gates in every fold. Adaptive protection is selected only for 2021. These histories have been inspected before; this is chronological development evidence.</p>',
        '<p>Decision flow: completed close → prior trailing-stop breach → quarantine ETF → refresh price ranks with monthly macro forecasts → replace vacated slot or hold cash → next-open fill with full gap and costs. Monthly targets continue; protection on continuous holdings never resets downward.</p>',
        '<img src="comparison.png" alt="Net wealth and drawdown">','<h2>2021–2026 chronological evaluation</h2>',metrics_table('evaluation'),
        '<h2>Annual frozen selections</h2>',table(['Year','Fixed','Adaptive'],[[y,r['fixed']['selected'],r['adaptive']['selected']] for y,r in selection['folds'].items()]),
        '<h2>Recent correction: October 1–November 20, 2026</h2>',metrics_table('recent'),
        '<img src="recent-correction.png" alt="Recent correction and stop fills"><p><a href="recent-stop-inspection.json">Exact recent stop decisions, replacements and fills</a></p>',
        '<p>The selected policies retain monthly in 2026. The following fixed-grid recent outcomes are diagnostic; choosing them after this correction would be retrospective tuning.</p>',
        table(['Policy','Recent net return','Recent drawdown','2021–2026 CAGR','2021–2026 Sharpe'],[[n,f"{grid[n]['5-0']['recent']['cumulative']:.2%}",f"{grid[n]['5-0']['recent']['max_drawdown']:.2%}",f"{grid[n]['5-0']['evaluation']['cagr']:.2%}",f"{grid[n]['5-0']['evaluation']['sharpe']:.3f}"] for n in grid]),
        '<h2>Winner dependence</h2>',table(['Policy','Excluded, to cash','CAGR','Sharpe','Max DD'],[[n,','.join(r['excluded'])+' ('+label+')',f"{r['metrics']['evaluation']['cagr']:.2%}",f"{r['metrics']['evaluation']['sharpe']:.3f}",f"{r['metrics']['evaluation']['max_drawdown']:.2%}"] for n,cases in stress.items() for label,r in cases.items()]),
        '<p>Exclusions preserve original target weights/adoption dates for remaining assets, leaving removed weights in cash. Retrospective exclusions are sensitivity tests. ETF contribution does not identify an AI-bubble cause.</p>',
        '<h2>Context controls</h2>',table(['Control','CAGR','Sharpe','Max DD'],[[n,f"{r['evaluation']['cagr']:.2%}",f"{r['evaluation']['sharpe']:.3f}",f"{r['evaluation']['max_drawdown']:.2%}"] for n,r in controls.items()]),
        '<h2>Weakest holding in each chronological evaluation</h2><p>Training-selected adaptive policy; lowest net contribution divided by opening NAV. Each downloadable JSON includes exact dates, states, fills and FIFO trade outcomes.</p>']
    for r in weakest:
        parts.append(f'<details><summary>{r["era"]}: {r["symbol"]}, {r["contribution"]["opening_nav_pp"]:.2f} percentage points</summary><img src="{r["chart"]}"><a href="weakest-{r["era"]}.json">Exact observations and trades</a></details>')
    parts.append('<h2>Costs, delays and chronological detail</h2>')
    for era in windows:
        parts.append(f'<details><summary>{era}</summary>{metrics_table(era)}</details>')
    parts.append(table(['Scenario','Monthly Sharpe','Adaptive Sharpe','Adaptive CAGR'],[[s,f"{summary['monthly'][s]['evaluation']['sharpe']:.3f}",f"{summary['adaptive'][s]['evaluation']['sharpe']:.3f}",f"{summary['adaptive'][s]['evaluation']['cagr']:.2%}"] for s in summary['monthly']]))
    parts+=['<h2>Limits and artifacts</h2><ul>'+''.join('<li>'+html.escape(x)+'</li>' for x in p['limitations'])+'</ul>',
       '<p>Daily close stops cannot cap overnight losses. No allocation or broker rules changed. Automatic policy selection is not promotion. Cash earns zero; context control fee/turnover totals are not separately reconstructed.</p>',
       '<p><a href="protocol.json">Sealed inputs and sources</a> · <a href="selection.json">Full training surface</a> · <a href="grid-evaluation.json">Evaluation grid</a> · <a href="summary.json">All results</a> · <a href="attribution.json">All constituent attribution</a> · <a href="uncertainty.json">Conditional uncertainty</a> · <a href="native-validation.json">Native validation</a></p>']
    (st.OUT/'index.html').write_text('\n'.join(parts),encoding='utf-8')
    st.write(st.OUT/'report-manifest.json',{f.name:st.digest(f) for f in st.OUT.iterdir() if f.is_file() and f.name!='report-manifest.json'})
    print('Report',st.OUT/'index.html',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['report','native']);args=parser.parse_args()
    globals()[args.stage]()
