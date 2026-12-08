"""Inspectable report for the frozen full-pool macro-weather experiment.

Reporting never selects a strategy, fits a model or writes application state.
Run only after the calibration selection and all 54 evaluation cases are sealed.
"""
from __future__ import annotations

import argparse
import csv
from datetime import UTC, date, datetime
from decimal import Decimal as D
import html
from pathlib import Path
from types import SimpleNamespace

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

import research_macro_weather as st
from macro_weather_models import ZONES, month_id
from report_sota_budget import HEADERS, attribution, metric_row, number, pct, table, trade_outcomes
from systematic_trading.backtest.accounting import quantize_money as qm

COLORS = ['#24364b', '#087e8b', '#bb7423', '#9a62a3']
LABELS = {'strategic': 'Strategic group risk parity', 'momentum': 'Momentum + group risk parity',
          'macro': 'Macro tilt + momentum + group risk parity'}
ZONE_LABELS = ['Stronger growth / rising inflation pressure', 'Stronger growth / falling inflation pressure',
               'Weaker growth / rising inflation pressure', 'Weaker growth / falling inflation pressure']


def periods(protocol):
    return dict(calibration=protocol['calibration'], evaluation=protocol['evaluation'],
                early=['2023-01-03', '2024-12-31'], later=['2025-01-01', protocol['end']],
                **{str(y): [f'{y}-01-01', min(protocol['end'], f'{y}-12-31')] for y in range(2023, 2027)})


def load_result(surface, name, scenario='5-0'):
    receipt = surface[name][scenario]
    path = st.ROOT/receipt['path']
    if st.digest(path) != receipt['sha256']:
        raise ValueError('Changed result '+str(path))
    result = st.gzread(path)
    for fill in result['fills']:
        fill.setdefault('reason', 'Scheduled target rebalance')
    return result


def adapter(arrays, replay):
    """Reuse the phase-one denominator/FIFO implementation with verified data."""
    a = dict(arrays)
    for field in ('close', 'open', 'raw_volume'):
        a[field] = np.column_stack([arrays[field], arrays['urth_'+field]])
    symbols, days = replay.symbols, arrays['days'].tolist()
    prices = {'close': [{s: qm(D(str(v))) for s, v in zip(symbols, row, strict=True)} for row in a['close']]}
    return SimpleNamespace(a=a, symbols=symbols, days=days, index={s:j for j,s in enumerate(symbols)},
        day_index={d:i for i,d in enumerate(days)}, prices=prices, initial_cash=D(1_000_000))


def write_csv(path, rows):
    if not rows:
        path.write_text('', encoding='utf8')
        return
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', newline='', encoding='utf8') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def zone(row):
    if not row or not row['state_ready']:
        return None
    return ZONES[(0 if row['growth_label'] else 2)+(0 if row['inflation_label'] else 1)]


def forecast_diagnostics(states, forecasts, bounds, through):
    """Same-case probability comparisons with only matured adjacent-month labels."""
    bymonth = {month_id(d): d for d in states}
    rows = []
    for origin in sorted(forecasts):
        forecast = forecasts[origin]
        target = bymonth.get(month_id(origin)+1)
        if not forecast['ready'] or target is None or states[target]['known_through'] > through:
            continue
        current, actual = zone(states[origin]), zone(states[target])
        if current is None or actual is None:
            continue
        truth = np.array([int(z == actual) for z in ZONES])
        row = dict(origin=origin, target=target, label_known_through=states[target]['known_through'],
                   current=current, actual=actual, actual_transition=actual != current,
                   training_rows=forecast['training_rows'])
        for name, field in [('model', 'probabilities'), ('persistence', 'persistence_probabilities'),
                            ('frequency', 'training_frequency_probabilities')]:
            probabilities = forecast[field]
            if probabilities is None:
                raise ValueError('A matched baseline is missing for a ready forecast')
            values = np.array([probabilities[z] for z in ZONES])
            if not np.isclose(values.sum(), 1) or (values < 0).any():
                raise ValueError('Invalid forecast distribution')
            row[name+'_brier'] = float(np.square(values-truth).sum())
            row[name+'_correct'] = ZONES[int(np.argmax(values))] == actual
            row[name+'_transition_probability'] = 1-probabilities[current]
            row[name+'_alarm'] = row[name+'_transition_probability'] >= .5
        rows.append(row)
    output = {}
    for label, (start, end) in bounds.items():
        selected = [r for r in rows if start <= r['origin'] <= end]
        output[label] = {}
        for name in ('model', 'persistence', 'frequency'):
            tp = sum(r[name+'_alarm'] and r['actual_transition'] for r in selected)
            fp = sum(r[name+'_alarm'] and not r['actual_transition'] for r in selected)
            fn = sum(not r[name+'_alarm'] and r['actual_transition'] for r in selected)
            tn = sum(not r[name+'_alarm'] and not r['actual_transition'] for r in selected)
            output[label][name] = dict(count=len(selected), brier=float(np.mean([r[name+'_brier'] for r in selected])) if selected else None,
                accuracy=float(np.mean([r[name+'_correct'] for r in selected])) if selected else None,
                true_positive=tp, false_positive=fp, false_negative=fn, true_negative=tn,
                false_alarm_fraction=fp/(tp+fp) if tp+fp else None,
                false_positive_rate=fp/(fp+tn) if fp+tn else None,
                precision=tp/(tp+fp) if tp+fp else None, recall=tp/(tp+fn) if tp+fn else None)
    return dict(windows=output, rows=rows, scoring='Multiclass Brier=sum of four squared probability errors; range 0–2. Same ready forecasts for every comparator.',
        transition_alarm='P(next zone differs from current zone) >= 0.5; fixed report diagnostic, not a portfolio rule.',
        label_contract='Exact next calendar month only; next-state known_through must be <= final research close; no gap bridging.',
        caveat='Expanding estimates, reused historical sample, dependent monthly observations and untested marginal independence; probability calibration is not established.')


def macro_chart(states, forecasts, start, end):
    days = [d for d in sorted(states) if start <= d <= end]
    dates = [date.fromisoformat(d) for d in days]
    fig, axes = plt.subplots(4, 1, figsize=(14, 10), sharex=True,
                            gridspec_kw={'height_ratios':[1.3, 1.3, .8, 1.8]})
    for field, axis, title in [('growth_score', 0, 'Prior-window growth score'),
                              ('inflation_acceleration', 1, 'Inflation acceleration, pp')]:
        scale=100 if axis==1 else 1
        values = [scale*states[d][field] if states[d][field] is not None else np.nan for d in days]
        axes[axis].plot(dates, values, color=COLORS[axis], lw=1.2)
        axes[axis].axhline(0, color='#687a8a', lw=.7)
        axes[axis].set_ylabel(title)
    level = [100*states[d]['inflation_3m_annualized_mean'] if states[d]['inflation_3m_annualized_mean'] is not None else np.nan for d in days]
    axes[1].plot(dates, level, color='#b87238', lw=.8, ls=':', label='Latest 3m annualized CPI rate, %')
    axes[1].legend(fontsize=8)
    z = np.array([ZONES.index(zone(states[d])) if zone(states[d]) is not None else np.nan for d in days])
    axes[2].scatter(dates, z, c=np.nan_to_num(z, nan=0), cmap='viridis', s=20, vmin=0, vmax=3)
    axes[2].set_yticks(range(4), ['G+ I+', 'G+ I−', 'G− I+', 'G− I−'])
    axes[2].set_ylabel('Observed state')
    for k, zone_name in enumerate(ZONES):
        values = [forecasts[d]['probabilities'][zone_name] if forecasts.get(d, {}).get('ready') else np.nan for d in days]
        axes[3].plot(dates, values, color=COLORS[k], label=ZONE_LABELS[k], lw=1)
    axes[3].legend(ncol=2, fontsize=8)
    axes[3].set_ylim(-.03, 1.03)
    axes[3].set_ylabel('Next-month probability')
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle('Causal economic states and expanding forecasts | gaps are unavailable observations', fontsize=13)
    fig.tight_layout()
    fig.savefig(st.OUT/'macro-states.png', dpi=150)
    plt.close(fig)


def comparison_chart(curves, bounds):
    fig, axes = plt.subplots(2, 1, figsize=(14, 7.5), sharex=True, gridspec_kw={'height_ratios':[2,1]})
    for color, arm in zip(COLORS, st.ARMS):
        result = curves[arm+'__monthly']
        days = np.array([r['date'] for r in result['paths']])
        nav = np.array([r['nav'] for r in result['paths']])
        ix = np.flatnonzero((days >= bounds[0]) & (days <= bounds[1]))
        opening = nav[ix[0]-1] if ix[0] else 1e6
        wealth = np.r_[1., nav[ix]/opening]
        dates = [date.fromisoformat(d) for d in days[ix]]
        axes[0].plot(dates, wealth[1:], color=color, label=LABELS[arm])
        axes[1].plot(dates, 100*(wealth/np.maximum.accumulate(wealth)-1)[1:], color=color)
    axes[0].legend(fontsize=9)
    axes[0].set_ylabel('Net wealth, evaluation start=1')
    axes[1].set_ylabel('Drawdown %')
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle('Three monthly controls | 5 bp per side, next-open execution')
    fig.tight_layout()
    fig.savefig(st.OUT/'comparison.png', dpi=150)
    plt.close(fig)


def replay_target(replay, weights, indices, events=None):
    compact, economic, _ = replay.run(weights, indices, 5, 0, detailed=True)
    if events is None:
        events = [dict(index=i, known_through=str(replay.a['days'][i]), signal_session=str(replay.a['days'][i+1])) for i in indices if i+1 < len(replay.a['days'])]
        indices = [e['index'] for e in events]
    return st.result_audit(compact, economic, weights, indices, events, replay, 0)


def benchmarks(arrays, replay, bounds):
    first = int(np.flatnonzero(arrays['days'] == st.START)[0])-1
    n, m = len(arrays['days']), len(replay.symbols)
    output = {}
    for symbol in [*replay.symbols, 'cash']:
        weights = np.zeros((n, m))
        if symbol != 'cash':
            weights[:, replay.symbols.index(symbol)] = 1.
        result = replay_target(replay, weights, [first])
        output[symbol] = dict(recipe='Single initial 100% target; affordability and 5bp costs retain residual cash.' if symbol != 'cash' else 'Zero-yield uninvested USD cash.',
                             windows={key:st.stats(result, *period) for key,period in bounds.items()})
    admitted = arrays['admitted_at_close'].copy()
    admitted[:, arrays['symbols'].tolist().index('BIL')] = False
    weights = np.column_stack([.98*admitted/np.maximum(1, admitted.sum(axis=1))[:, None], np.zeros(n)])
    indices, events = st.adoption_indices(weights, arrays['days'].tolist(), st.START, 'monthly')
    result = replay_target(replay, weights, indices, events)
    output['equal_weight'] = dict(recipe='Dated admitted risky pool, equal weights, monthly, 98% gross ceiling; no BIL.',
                                  windows={key:st.stats(result,*period) for key,period in bounds.items()})
    parent_surface = st.read(st.ROOT/'research/sota-budget-20261201-v1/grid-results.json')
    parent = load_result(parent_surface, 'parent__scheduled__treasury_exempt__monthly')
    output['current_SOTA'] = dict(recipe='Exactly validated phase-one current SOTA path, USD ledger; common date slices with opening NAV normalization. Historical incumbent positions are carried into the common window, not liquidated/restarted.',
                                  windows={key:st.stats(parent,*period) for key,period in bounds.items()})
    st.write(st.OUT/'controls.json', output)
    return output


def bootstrap(curves, selected, bounds):
    comparisons = [('momentum__monthly','strategic__monthly'),('macro__monthly','momentum__monthly')]
    comparisons += [(selected[arm], arm+'__monthly') for arm in st.ARMS if selected[arm] != arm+'__monthly']
    payload = {}
    for candidate, baseline in comparisons:
        paths = [curves[name]['paths'] for name in (baseline, candidate)]
        days = [[r['date'] for r in rows] for rows in paths]
        if days[0] != days[1]:
            raise ValueError('Bootstrap days differ')
        mask = (np.array(days[0]) >= bounds[0]) & (np.array(days[0]) <= bounds[1])
        returns = np.array([np.array([r['nav'] for r in rows])/np.r_[1e6,[r['nav'] for r in rows[:-1]]]-1 for rows in paths]).T[mask]
        values = {}
        for block in (21, 63, 126):
            rng = np.random.default_rng(20261202+block)
            differences = []
            for _ in range(2000):
                starts = rng.integers(0, len(returns), int(np.ceil(len(returns)/block)))
                indices = ((starts[:,None]+np.arange(block)) % len(returns)).ravel()[:len(returns)]
                sample = returns[indices]
                mean, std = sample.mean(axis=0), sample.std(axis=0, ddof=1)
                sr = np.divide(mean, std, out=np.zeros(2), where=std > 1e-12)*np.sqrt(252)
                differences.append([sr[1]-sr[0], 252*(mean[1]-mean[0])])
            values[str(block)] = dict(sharpe_difference_95=np.quantile(np.array(differences)[:,0],[.025,.975]).tolist(),
                annualized_mean_return_difference_95=np.quantile(np.array(differences)[:,1],[.025,.975]).tolist(), draws=2000, seed=20261202+block)
        payload[candidate+' minus '+baseline] = values
    result = dict(comparisons=payload, window=bounds, paired=True, circular=True,
                  caveat='Conditional on frozen choices; serial dependence sensitivity, not lifetime-search-adjusted or untouched-holdout confidence.')
    st.write(st.OUT/'uncertainty.json', result)
    return result


def winner_stress(arrays, replay, tapes, names, attributes, bounds):
    output = {}
    for name in names:
        arm, timing = name.split('__')
        original = np.column_stack([tapes[arm], np.zeros(len(arrays['days']))])
        indices, events = st.adoption_indices(original, arrays['days'].tolist(), st.START, timing)
        output[name] = {}
        for label, window in [('training','calibration'),('retrospective','evaluation')]:
            leaders = [r['symbol'] for r in attributes[name][window] if r['invested_sessions'] and r['symbol'] not in ('BIL','URTH')][:3]
            for count in (1,3):
                removed = leaders[:count]
                weights = original.copy()
                for symbol in removed:
                    weights[:, replay.symbols.index(symbol)] = 0
                result = replay_target(replay, weights, indices, events)
                output[name][f'{label}_top{count}'] = dict(removed=removed, adoption_indices_preserved=True,
                    rule='Set removed target weights to zero and leave all remaining target weights and adoption dates unchanged; no reranking, risk refit or rescaling.',
                    windows={key:st.stats(result,*period) for key,period in bounds.items()})
    st.write(st.OUT/'winner-stress.json', output)
    return output


def inspected_groups(symbols):
    from macro_weather_portfolio import GROUPS
    return {group:[s for s in members if s in symbols] for group,members in GROUPS.items()}


def declare_denominator():
    path = st.OUT/'denominator-method.json'
    if path.exists():
        return
    source = st.ROOT/'research/sota-budget-20261201-v1/denominator-method.json'
    payload = st.read(source)
    payload.update(declared_at=datetime.now(UTC).isoformat(),
        phase1_source=str(source.relative_to(st.ROOT)),phase1_source_sha256=st.digest(source),
        eligibility='Require positive invested denominator; exclude CASH, BIL and URTH; alphabetical tie break',
        declaration_scope='Exact phase-one proxy carried into the phase-two hypothesis before fitting; no ranking or selection tuning.')
    st.write(path,payload)


def response_diagnostics(responses, target_audit, start, end):
    rows,availability = [],[]
    for day,monthly in sorted(responses.items()):
        if not start <= day <= end:
            continue
        response=monthly['response']
        members=response['symbols']
        first=monthly.get('first_target')
        multipliers=first['macro_tilt'].get('multipliers',{}) if first else {}
        availability.append(dict(decision=day,forecast_ready=monthly['forecast_ready'],
            response_ready_assets=sum(r['ready'] for r in members.values()),
            forecast_and_response_ready_assets=sum(r['ready'] and monthly['forecast_ready'] for r in members.values()),
            first_target_close=monthly['first_target_close'],
            nonuniform_group_quotas=bool(multipliers and max(multipliers.values())-min(multipliers.values())>1e-12)))
        for symbol,r in members.items():
            ridge=r['ridge']
            coefficients=ridge.get('coefficients_per_training_std')
            if coefficients is not None and (not isinstance(coefficients,list) or len(coefficients)!=2):
                raise ValueError('Ridge schema changed: expected growth/inflation coefficient pair')
            rows.append(dict(decision=day,symbol=symbol,ready=r['ready'],count=r['count'],
                unconditional_mean=r['unconditional_mean'],active_excess_return=r['active_excess_return'],
                expected_excess_return=r['expected_excess_return'],
                growth_beta=coefficients[0] if coefficients is not None else None,
                inflation_beta=coefficients[1] if coefficients is not None else None,
                ridge_count=ridge['count'],ridge_r_squared=ridge.get('r_squared'),
                **{f'count_{z}':r['zone_counts'][z] for z in ZONES},
                **{f'episodes_{z}':r['zone_episode_counts'][z] for z in ZONES},
                **{f'mean_{z}':r['shrunk_zone_means'][z] if r['shrunk_zone_means'] else None for z in ZONES}))
    write_csv(st.OUT/'asset-response.csv',rows)
    st.write(st.OUT/'response-availability.json',availability)
    fig,axes=plt.subplots(3,1,figsize=(14,9),sharex=True)
    dates=[date.fromisoformat(r['decision']) for r in availability]
    axes[0].step(dates,[r['response_ready_assets'] for r in availability],where='post',label='Response-ready assets (>=24 months)',color=COLORS[0])
    axes[0].step(dates,[r['forecast_and_response_ready_assets'] for r in availability],where='post',label='Forecast and response ready',color=COLORS[1])
    axes[0].legend(fontsize=8);axes[0].set_ylabel('Asset count')
    for symbol,color in zip(('SPY','TLT','GLD'),COLORS):
        selected=[r for r in rows if r['symbol']==symbol]
        dates=[date.fromisoformat(r['decision']) for r in selected]
        for ax,field in zip(axes[1:],('growth_beta','inflation_beta')):
            ax.plot(dates,[100*r[field] if r[field] is not None else np.nan for r in selected],label=symbol,color=color,lw=1)
            ax.axhline(0,color='#738496',lw=.6)
    axes[1].set_ylabel('Growth beta, pp / SD');axes[2].set_ylabel('Inflation beta, pp / SD')
    axes[1].legend(fontsize=8,ncol=3)
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle('Readiness is separate from portfolio performance | descriptive expanding ridge coefficients')
    fig.tight_layout();fig.savefig(st.OUT/'response-readiness-betas.png',dpi=150);plt.close(fig)
    return dict(rows=rows,availability=availability)


def allocation_chart(data, result, tapes, groups, name):
    arm=name.split('__')[0]
    days=[r['date'] for r in result['paths']]
    dates=[date.fromisoformat(d) for d in days]
    theoretical=[];held=[]
    for i,day in enumerate(days):
        t=data.day_index[day]-1
        a=[sum(tapes[arm][t,data.index[s]] for s in members) for members in groups.values()]
        b=[sum(result['audit'][i]['held_weights'].get(s,0) for s in members) for members in groups.values()]
        theoretical.append([*a,1-sum(a)]);held.append([*b,1-sum(b)])
    fig,axes=plt.subplots(2,1,figsize=(14,8),sharex=True)
    labels=[*groups,'cash']
    colors=['#27435b','#458aad','#52a6a0','#9dc7b2','#cab460','#bf8154','#995d7f','#d8dfe6']
    for ax,values,title in zip(axes,(theoretical,held),('Latest theoretical group capital','Actual held group capital')):
        ax.stackplot(dates,100*np.array(values).T,labels=labels,colors=colors,linewidth=0)
        ax.set_ylim(0,100);ax.set_ylabel(title+' %')
    axes[0].legend(ncol=4,fontsize=8,loc='upper center',bbox_to_anchor=(.5,1.22))
    fig.suptitle(name+' | group capital is distinct from group risk quota',y=.995)
    fig.tight_layout();fig.savefig(st.OUT/'group-allocations.png',dpi=150);plt.close(fig)


def weakest_inspections(data, name, result, attributes, bounds, tapes, target_audit, states, forecasts, groups):
    arm = name.split('__')[0]
    days = np.array([r['date'] for r in result['paths']])
    source_days = sorted(states)
    group_for = {s:g for g,members in groups.items() for s in members}
    record = []
    last_target = np.zeros(len(data.symbols))
    adopted = {}
    for day in days:
        if day in result['schedule']:
            last_target = np.array([float(next((r['target_weight'] for r in result['schedule'][day]['targets'] if r['symbol'] == s), 0)) for s in data.symbols])
        adopted[day] = last_target.copy()
    for era in ('calibration','evaluation',*(str(y) for y in range(2023,2027))):
        candidates = [r for r in attributes[era] if r['invested_sessions'] and r['symbol'] not in ('BIL','URTH')]
        if not candidates:
            record.append(dict(era=era, symbol=None, reason='No exposed risky sleeve'))
            continue
        weak = min(candidates,key=lambda r:(r['invested_sleeve_return'],r['symbol']))
        symbol = weak['symbol']
        j = data.index[symbol]
        start,end = bounds[era]
        ix = np.flatnonzero((days >= start)&(days <= end))
        rows = []
        for i in ix:
            day = str(days[i]); absolute = data.day_index[day]
            diagnostic = target_audit[absolute-1]
            source = diagnostic.get('macro_source')
            state = states.get(source)
            if state is None:
                prior = [d for d in source_days if d <= day]
                source = prior[-1] if prior else None
                state = states.get(source)
            group = group_for.get(symbol)
            peers = [data.index[s] for s in groups.get(group,[]) if s in data.index]
            target = tapes[arm][absolute-1]
            probability = forecasts.get(source,{}).get('probabilities')
            held = result['audit'][i]['held_weights']
            rows.append(dict(date=day, adjusted_close=float(data.a['close'][absolute,j]), raw_volume=float(data.a['raw_volume'][absolute,j]),
                macro_source=source, state=zone(state), forecast_probabilities=probability,
                theoretical_weight=float(target[j]), adopted_weight=float(adopted[day][j]),
                held_weight=float(held.get(symbol,0)), held_quantity=result['audit'][i]['quantities'].get(symbol,0),
                group=group, group_theoretical_weight=float(target[peers].sum()),
                group_held_weight=float(sum(held.get(data.symbols[k],0) for k in peers)),
                selected=float(target[j])>0, admitted=bool(data.a['admitted_at_close'][absolute-1,j]),
                net_contribution=result['paths'][i]['contribution'][j], actual_execution=result['schedule'].get(day)))
        fills = [f for f in result['fills'] if f['symbol']==symbol and start <= f['date'] <= end]
        outcomes = trade_outcomes(result['fills'], symbol, start, end, rows[-1]['adjusted_close'])
        fig, axes = plt.subplots(7,1,figsize=(14,15.5),sharex=True,gridspec_kw={'height_ratios':[3,1,1.4,.7,1.5,1.2,1]})
        dates = [date.fromisoformat(r['date']) for r in rows]
        axes[0].plot(dates,[r['adjusted_close'] for r in rows],color=COLORS[0],lw=1.1,label='Audited adjusted close')
        for side,marker,color in [(1,'^',COLORS[1]),(-1,'v','#b64143')]:
            selected = [f for f in fills if side*f['quantity']>0]
            axes[0].scatter([date.fromisoformat(f['date']) for f in selected],[float(f['price']) for f in selected],marker=marker,color=color,s=30,label='Buy fill' if side>0 else 'Sell fill',zorder=4)
        axes[0].legend(fontsize=8,ncol=3); axes[0].set_ylabel('Adjusted USD')
        axes[1].bar(dates,[r['raw_volume']/1e6 for r in rows],color='#a1b2c3',width=1.1); axes[1].set_ylabel('Raw volume, m')
        for k,z in enumerate(ZONES):
            axes[2].plot(dates,[r['forecast_probabilities'][z] if r['forecast_probabilities'] else np.nan for r in rows],color=COLORS[k],lw=.9,label=['G+ I+','G+ I−','G− I+','G− I−'][k])
        axes[2].legend(fontsize=8,ncol=4); axes[2].set_ylabel('Next zone probability'); axes[2].set_ylim(-.03,1.03)
        axes[3].step(dates,[ZONES.index(r['state']) if r['state'] else np.nan for r in rows],where='post',color='#6454a4',lw=1)
        axes[3].set_yticks(range(4),['G+ I+','G+ I−','G− I+','G− I−']);axes[3].set_ylabel('Causal state')
        for field,label,style in [('theoretical_weight','Latest theoretical','-'),('adopted_weight','Last adopted',':'),('held_weight','Actual held','--')]:
            axes[4].plot(dates,[100*r[field] for r in rows],label=label,ls=style,lw=1)
        axes[4].legend(fontsize=8,ncol=3); axes[4].set_ylabel('ETF weight %')
        axes[5].plot(dates,[100*r['group_theoretical_weight'] for r in rows],label='Group theoretical',color=COLORS[1])
        axes[5].plot(dates,[100*r['group_held_weight'] for r in rows],label='Group held',color=COLORS[2],ls='--')
        axes[5].legend(fontsize=8); axes[5].set_ylabel('Group weight %')
        axes[6].step(dates,[r['held_quantity'] for r in rows],where='post',color=COLORS[0]); axes[6].set_ylabel('Adjusted units')
        for ax in axes:
            ax.grid(alpha=.15)
        fig.suptitle(f'{symbol} | {era} | {name}\nWeakest exposed sleeve: {pct(weak["invested_sleeve_return"])} proxy; net contribution {weak["opening_nav_pp"]:.2f} NAV pp | no stop/protection overlay',fontsize=12)
        fig.tight_layout(); filename=f'weakest-{era}.png'; fig.savefig(st.OUT/filename,dpi=150); plt.close(fig)
        st.write(st.OUT/f'weakest-{era}.json',dict(policy=name,window=[start,end],criterion=weak,daily=rows,fills=fills,trade_outcomes=outcomes,
            protection='None. Holdings change only at frozen monthly/target-distance rebalances; no daily momentum gate or stop.'))
        write_csv(st.OUT/f'weakest-{era}.csv',[{k:v for k,v in r.items() if k not in ('forecast_probabilities','actual_execution')} for r in rows])
        record.append(dict(era=era,symbol=symbol,chart=filename,policy=name,**{k:v for k,v in weak.items() if k!='symbol'}))
    st.write(st.OUT/'weakest.json',record)
    return record


def evidence(protocol, selection, findings, full_pool):
    policy = st.ROOT/'config/research-evidence-policy-v1.json'
    references = {'protocol.json':['protocol','strategy_recipe'], 'input-receipt.json':['published_input_verification'],
        'selection.json':['selection'], 'grid-results.json':['net_results','cost_delay','chronology'],
        'controls.json':['matched_controls'], 'uncertainty.json':['uncertainty'],
        'forecast-diagnostics.json':['decay_stability'], 'weakest.json':['weakest_inspections'],
        'native-validation.json':['independent_validation']}
    dossier = dict(schema_version=1,policy_version='research-evidence-v1',policy_sha256=st.digest(policy),
        study_id=protocol['study'],candidate_id=selection['arms']['macro']['selected'],purpose='retain_research',
        sample=dict(windows=[dict(role=k,start=protocol[k][0],end=protocol[k][1],prior_use='previously_inspected') for k in ('calibration','evaluation')],
            selection_basis='training_only',claim='retrospective_development',recipe_frozen_at=protocol['frozen_at'],
            observations_captured_after_freeze=False,trial_count=9,
            prior_search_and_multiplicity='Nine cells, six cost/delay cases; prior research history and current SOTA have been inspected. Lifetime search count unknown.',
            label_boundary_and_overlap='Forecast exact next-calendar-month labels mature before each fit cutoff. Asset response monthly open-to-open endpoints complete before fit. Continuous ledger across split; bootstrap conditional on fixed choices.'),
        inputs=dict(publication_batch=protocol['price_pin']['batch'],price_basis='dividend_split_adjusted',activity_basis='audited_raw',
            historical_availability='reconstructed_or_unknown',historical_membership='retrospective_or_unknown',full_supported_pool=full_pool,
            limitations_and_missing_policy='Published 52-symbol pool including BIL benchmark, 51 risky candidates; BWX/XOP excluded for identity discrepancies. Dated liquidity/duplicate admission. Macro original-vintage archive until actual-first-seen cutover; missing observations remain missing.'),
        fixed_and_dynamic_evaluated=True,preregistered_net_rule=str(protocol['selection']),net_verdict=findings['net_verdict'],
        decay=[dict(signal='Monthly economic transition forecast and conditional response allocation',status='not_applicable',horizons=[1,21,63,126],half_life_sessions=None,
            method_uncertainty_and_caveats='Monthly matured-label Brier/accuracy and fixed-threshold transitions, asset-response sample/episode counts, annual portfolio outcomes and paired block bootstrap. No exponential alpha half-life asserted.',
            cadence_and_delay_interpretation='Monthly versus full-target L1 0.10/0.20; next open versus one extra session, 5/10/20bp; no timing-selected macro signal refresh.')],
        coverage_gaps=['No prospective data or app-owned monitored composite; short evaluation sample and uncertain conditional state responses.'],
        prospective_plan_or_gap='A future tracked model requires a newly frozen registered app-owned implementation and prospective validation under normal promotion controls.',
        operator_disposition='Finite research only; no strategy promotion, tracking, funding or broker authorization.',
        artifacts=[dict(path=str((st.OUT/name).relative_to(st.ROOT)),sha256=st.digest(st.OUT/name),roles=roles) for name,roles in references.items() if (st.OUT/name).exists()])
    st.write(st.OUT/'evidence-dossier.json',dossier)
    from systematic_trading.research.evidence_review import assess
    st.write(st.OUT/'evidence-assessment.json',assess(dossier,st.ROOT,policy))


def report():
    protocol = st.verify()
    st.verify_targets()
    if not (st.OUT/'denominator-method.json').exists():
        raise ValueError('Declare denominator before examining outcomes')
    selection = st.read(st.OUT/'selection.json')
    surface = st.read(st.OUT/'grid-results.json')
    if selection['calibration_sha256'] != st.digest(st.OUT/'calibration.json'):
        raise ValueError('Calibration selection identity changed')
    if set(surface) != set(protocol['cells']) or any(set(v) != {f'{c}-{d}' for c,d in st.SCENARIOS} for v in surface.values()):
        raise ValueError('All 54 cases must finish before report')
    for cases in surface.values():
        for receipt in cases.values():
            if st.digest(st.ROOT/receipt['path']) != receipt['sha256']:
                raise ValueError('An evaluation artifact changed')
    st.initialize()
    arrays,tapes,replay = st._WORKER
    data = adapter(arrays,replay)
    bounds = periods(protocol)
    selected = {arm:selection['arms'][arm]['selected'] for arm in st.ARMS}
    names = list(dict.fromkeys([arm+'__monthly' for arm in st.ARMS]+list(selected.values())))
    curves = {name:load_result(surface,name) for name in names}
    attributes = {name:attribution(data,result,bounds) for name,result in curves.items()}
    st.write(st.OUT/'attribution.json',attributes)
    states,forecasts = st.gzread(st.WORK/'states.json.gz'),st.gzread(st.WORK/'forecasts.json.gz')
    responses,target_audit = st.gzread(st.WORK/'monthly-response.json.gz'),st.gzread(st.WORK/'target-audit.json.gz')
    diagnostics = forecast_diagnostics(states,forecasts,bounds,protocol['end'])
    st.write(st.OUT/'forecast-diagnostics.json',diagnostics)
    write_csv(st.OUT/'forecast-scores.csv',diagnostics['rows'])
    macro_chart(states,forecasts,protocol['start'],protocol['end'])
    comparison_chart(curves,protocol['evaluation'])
    controls = benchmarks(arrays,replay,bounds)
    uncertainty = bootstrap(curves,selected,protocol['evaluation'])
    stresses = winner_stress(arrays,replay,tapes,list(dict.fromkeys(selected.values())),attributes,bounds)
    groups = inspected_groups(arrays['symbols'].tolist())
    response_diagnostics(responses,target_audit,protocol['start'],protocol['end'])
    allocation_chart(data,curves[selected['macro']],tapes,groups,selected['macro'])
    st.write(st.OUT/'latest-allocation.json',target_audit[-1])
    weakest = weakest_inspections(data,selected['macro'],curves[selected['macro']],attributes[selected['macro']],bounds,tapes,target_audit,states,forecasts,groups)
    grid_rows = [dict(cell=name,scenario=scenario,window=window,**metric) for name,cases in surface.items() for scenario,r in cases.items() for window,metric in r['windows'].items()]
    write_csv(st.OUT/'all-results.csv',grid_rows)
    for name,result in curves.items():
        write_csv(st.OUT/f'fills-{name}.csv',result['fills'])
    native = st.read(st.OUT/'native-validation.json') if (st.OUT/'native-validation.json').exists() else {'status':'pending'}
    validated = native.get('status') == 'passed'
    comparisons = {}
    for candidate,control in [('momentum__monthly','strategic__monthly'),('macro__monthly','momentum__monthly'),(selected['macro'],selected['momentum'])]:
        comparisons[candidate+' minus '+control] = {scenario:dict(delta_sharpe=surface[candidate][scenario]['windows']['evaluation']['sharpe']-surface[control][scenario]['windows']['evaluation']['sharpe'],
            delta_cagr=surface[candidate][scenario]['windows']['evaluation']['cagr']-surface[control][scenario]['windows']['evaluation']['cagr'],
            delta_drawdown=surface[candidate][scenario]['windows']['evaluation']['max_drawdown']-surface[control][scenario]['windows']['evaluation']['max_drawdown']) for scenario in surface[candidate]}
    guards = {}
    for candidate,control in [('momentum__monthly','strategic__monthly'),('macro__monthly','momentum__monthly')]:
        cases={scenario:st.guarded(surface[candidate][scenario]['windows']['evaluation'],surface[control][scenario]['windows']['evaluation'],.05 if scenario=='5-0' else 0.)
               and (scenario=='5-0' or surface[candidate][scenario]['windows']['evaluation']['sharpe']>surface[control][scenario]['windows']['evaluation']['sharpe']) for scenario in ('5-0','10-0','5-1')}
        guards[candidate+' minus '+control]=dict(cases=cases,passed=all(cases.values()))
    macro_advantage=guards['macro__monthly minus momentum__monthly']['passed']
    findings = dict(generated_at=datetime.now(UTC).isoformat(),validation='passed' if validated else 'pending',
        net_verdict=('guarded_advantage' if macro_advantage else 'not_established') if validated else 'inconclusive',headlines=[arm+'__monthly' for arm in st.ARMS],
        selected_timing=selected,comparisons=comparisons,preregistered_cross_arm_guards=guards,weakest_policy=selected['macro'],
        interpretation='Controlled monthly contrasts and training-selected timing are separate. No broad superiority or probability calibration established by this finite retrospective development sample.',
        deployment_authority=False,report_source_sha256=st.digest(Path(__file__)))
    findings['validation_environment_incident']='Initial native strategic case could not create an AppContainer profile (80070057). The unchanged case was retried under approved execution and passed; no data, parameters or protocol changed.'
    st.write(st.OUT/'findings.json',findings)
    receipt = st.read(st.OUT/'input-receipt.json')
    full_pool = len(arrays['symbols']) == 52 and set(arrays['symbols']) == set(st.read(st.WORK/'recipe.json')['supported_symbols'])
    evidence(protocol,selection,findings,full_pool)
    build_html(protocol,selection,surface,curves,attributes,controls,uncertainty,stresses,weakest,diagnostics,responses,findings,receipt,full_pool,target_audit[-1])
    files = [p for p in st.OUT.iterdir() if p.is_file() and p.name != 'report-manifest.json']
    st.write(st.OUT/'report-manifest.json',dict(generated_at=datetime.now(UTC).isoformat(),artifacts={p.name:st.digest(p) for p in files}))
    print('Report complete:',st.OUT/'index.html',findings['validation'],findings['net_verdict'],flush=True)


def build_html(protocol,selection,surface,curves,attributes,controls,uncertainty,stresses,weakest,diagnostics,responses,findings,receipt,full_pool,latest_allocation):
    css = 'body{font:15px/1.6 system-ui,sans-serif;margin:0;background:#f3f5f7;color:#172b41}main{max-width:1400px;margin:auto;padding:36px}h1{font-size:34px;line-height:1.2}h2{margin-top:38px;border-top:1px solid #cdd5df;padding-top:20px}p{max-width:1100px}.status{background:#e8eef5;padding:16px;border-left:5px solid #087e8b}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #dce3ea;text-align:left;padding:9px;white-space:nowrap}th{background:#e9eef4}img{max-width:100%;height:auto}details{background:white;padding:12px;margin:10px 0;border:1px solid #dce3ea}summary{cursor:pointer;font-weight:600}a{color:#096e8a}.flow{display:flex;gap:10px;flex-wrap:wrap}.flow span{background:#e9f3f4;padding:12px;flex:1;min-width:160px}.small{color:#52677d;font-size:13px}'
    parts = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Macro weather research</title><style>{css}</style></head><body><main>',
        '<p class="small">SYSTEMATIC TRADING · FINITE RESEARCH · FULL SUPPORTED ETF POOL</p><h1>Economic states, momentum and group risk parity</h1>',
        f'<p>Frozen {html.escape(protocol["frozen_at"])}. Calibration 2020–2022; evaluation {protocol["evaluation"][0]} through {protocol["end"]}. All history was previously inspected.</p>',
        f'<div class="status"><strong>Independent accounting: {findings["validation"]}.</strong> Research verdict: {findings["net_verdict"]}. No strategy tracking, promotion, allocation or broker authority changed.</div>',
        '<p>Neither the momentum addition nor the incremental macro tilt passed the declared net improvement guards in evaluation. The forecast diagnostics and the portfolio result answer different questions: improved state prediction in part of this sample did not produce better portfolio returns.</p>',
        '<h2>Three controlled monthly choices</h2><p>The monthly comparison isolates positive momentum selection and the incremental macro group tilt. Training-selected rebalance timing is shown separately; no evaluation winner replaces these choices.</p>',
        table(HEADERS,[metric_row(LABELS[arm],surface[arm+'__monthly']['5-0']['windows']['evaluation']) for arm in st.ARMS]),
        '<img src="comparison.png" alt="Monthly strategy evaluation wealth and drawdown">',
        '<h2>Decision flow and causal boundaries</h2><div class="flow"><span>Published price/raw activity histories → dated admission</span><span>Original-vintage growth + inflation acceleration → four causal states</span><span>Matured next-month labels → expanding probabilities</span><span>Seven groups → optional positive momentum → optional small macro risk tilt</span><span>Past63 covariance → caps + cash → monthly/target-distance adoption → next-open fills</span></div>',
        '<p>Growth means relative strength in four leading indicators; inflation means acceleration of headline/core CPI, not a positive-versus-negative price level. Falling pressure can coexist with high positive inflation. These are operational states, not official recession labels. The two marginal forecasts are multiplied using an untested conditional-independence assumption. Insufficient data abstains to equal strategic risk quotas. Dynamic dates carry the exact latest monthly forecast, including its unready status.</p>',
        '<p>Within-group ERC and group-basket covariance allocate seven risk quotas. Momentum uses the top two positive126-session assets per group. Macro only tilts group risk quotas by fixed rank multipliers0.75–1.25. Empty groups park cash. Gross is capped98%, single ETF45%; realized risk contributions can differ from equal quotas. No daily stop or section5.2 exit/restoration overlay is used here.</p>',
        '<p>Frozen design limits: tiny score differences can still span the full ±25% rank tilt. Scores average all admitted group members while actual holdings use the momentum subset. US macro states are applied to foreign assets; bond-group exposures overlap. These are research assumptions, not established advantages.</p>',
        '<h2>Training-selected timing</h2>',
        table(['Arm','Frozen timing cell','Eligible dynamic cells','Monthly fallback'],[[LABELS[arm],selection['arms'][arm]['selected'],', '.join(selection['arms'][arm]['eligible']) or 'none',selection['arms'][arm]['fallback']] for arm in st.ARMS]),
        table(HEADERS,[metric_row(selection['arms'][arm]['selected'],surface[selection['arms'][arm]['selected']]['5-0']['windows']['evaluation']) for arm in st.ARMS]),
        '<p>Strict L1 distance compares the latest theoretical target with the last adopted target, including cash. Thresholds0.10 and0.20 supplement monthly dates. Calibration requires +0.05Sharpe, CAGR loss≤0.5pp and drawdown deterioration≤2pp, with positive Sharpe differences and the same guards at10bp and one extra session. This timing rule is not a cross-arm superiority test.</p>',
        '<h2>Economic states and forecast evidence</h2><img src="macro-states.png" alt="Growth inflation states and causal next-month probability history">',
        '<p>Unavailable CPI observations remain gaps, including the documented2026 gap. Brier uses the sum of four squared errors, range0–2, so lower is better. All forecast comparisons use identical ready cases and labels that matured by the research cutoff; unmatched or missing next-calendar-month states are excluded.</p>']
    for window in ('calibration','evaluation','early','later','2023','2024','2025','2026'):
        parts += [f'<h3>{window}</h3>',table(['Forecast','Cases','Brier ↓','Accuracy','Transition precision','Transition recall','False alarms / alarms','FPR'],
            [[name,r['count'],number(r['brier']),pct(r['accuracy']),pct(r['precision']),pct(r['recall']),pct(r['false_alarm_fraction']),pct(r['false_positive_rate'])] for name,r in diagnostics['windows'][window].items()])]
    parts += ['<p>Transition alarm: predicted probability of leaving the current zone≥0.5, a fixed diagnostic with no trading effect. Small dependent monthly samples and probabilities assembled from marginal models prevent claims of reliable calibration. <a href="forecast-diagnostics.json">Exact cases and scores</a>.</p>',
        '<p>The model underperforms persistence on calibration Brier and accuracy, despite improving the aggregate evaluation scores. Only four2026 forecasts have matured usable next-month labels. Forecast discrimination and portfolio value are separate tests.</p>',
        '<h3>Group targets versus actual holdings</h3><img src="group-allocations.png" alt="Seven group theoretical and actual held capital including cash">',
        f'<details><summary>Latest theoretical allocation: known through {latest_allocation["known_through"]}, intended next session {latest_allocation["signal_session"]}</summary><p>This is a close-time theoretical target, including any pending execution beyond the price batch; it is not a statement of filled holdings.</p>']
    for arm in st.ARMS:
        allocation=latest_allocation['arms'][arm]
        parts += [f'<h4>{LABELS[arm]}</h4>',table(['Group','Risk quota','Planned capital','Actual target capital','Actual risk fraction','Selected ETFs','Parked / cap cash'],
            [[group,pct(r['risk_quota']),pct(r['planned_capital']),pct(r['actual_target_weight']),pct(r['actual_risk_fraction']),', '.join(r['selected']),pct(r['parked_momentum_cash']+r['cap_cash']+r['reserved_missing_cash'])] for group,r in allocation['groups'].items()]),
            f'<p>Total cash {pct(allocation["cash"])}; base {pct(allocation["base_cash"])}, empty momentum slots {pct(allocation["parked_momentum_cash"])}, missing groups {pct(allocation["reserved_missing_group_cash"])}, caps {pct(allocation["cap_cash"])}.</p>']
    parts += ['<p><a href="latest-allocation.json">Exact target, covariance risk fractions, member selections and cash decomposition</a></p></details>',
        '<h2>Chronology, costs and execution delay</h2>']
    for window in periods(protocol):
        parts += [f'<details{" open" if window in ("calibration","evaluation") else ""}><summary>{window}</summary>',
            table(HEADERS,[metric_row(LABELS[arm],surface[arm+'__monthly']['5-0']['windows'][window]) for arm in st.ARMS]),'</details>']
    parts += ['<details><summary>All nine cells × six friction scenarios</summary>',table(['Cell','Cost bp / extra delay',*HEADERS[1:]],
        [[name,scenario,*metric_row('',r['windows']['evaluation'])[1:]] for name,cases in surface.items() for scenario,r in cases.items()]),'</details>',
        '<p>Targets are frozen at original decision close, then sized with actual cash and the last completed close before execution. Costs are5/10/20bp per side; delay0/1 means next open/one extra session. <a href="all-results.csv">All cases and windows CSV</a>; <a href="grid-results.json">Hashed result inventory</a>.</p>',
        '<h2>Matched controls and asset dependence</h2>',table(HEADERS,[metric_row(name,controls[name]['windows']['evaluation']) for name in ('current_SOTA','URTH','BIL','cash','equal_weight')]),
        '<p>Current SOTA is the independently validated phase-one USD path sliced to the same dates and normalized by preceding NAV. Its established holdings carry into the common window. Controls use the shared app engine and5bp fills. Cash earns zero; BIL captures the audited bill ETF return. Sharpe uses a zero cash hurdle; the large BIL ratio reflects its low daily volatility. Individual buy-and-hold controls below are retrospective references, not a survivor-selected strategy.</p>',
        '<details><summary>Every supported ETF buy-and-hold control</summary>',table(HEADERS,[metric_row(name,r['windows']['evaluation']) for name,r in controls.items() if name not in ('current_SOTA','cash','equal_weight','URTH')]),'</details>',
        '<h3>Winner withholding</h3><p>Positive net-P&amp;L leaders are ranked on calibration or, explicitly retrospectively, evaluation. Their target weights move to cash; adoption dates and all other target weights stay unchanged. No reranking or covariance refit.</p>']
    for name,cases in stresses.items():
        parts += [f'<details><summary>{html.escape(name)}</summary>',table(['Withholding','Removed',*HEADERS[1:]],[[case,', '.join(r['removed']),*metric_row('',r['windows']['evaluation'])[1:]] for case,r in cases.items()]),'</details>']
    parts += ['<h2>Paired uncertainty</h2><p>2,000 circular paired block resamples at21/63/126 sessions; intervals condition on fixed choices. These are serial-dependence diagnostics, not untouched-holdout or lifetime-search-adjusted confidence.</p>',
        table(['Comparison','Block sessions','95% ΔSharpe','95% annualized mean Δreturn'],[[name,block,' to '.join(number(x) for x in r['sharpe_difference_95']),' to '.join(pct(x) for x in r['annualized_mean_return_difference_95'])] for name,cases in uncertainty['comparisons'].items() for block,r in cases.items()]),
        '<h2>Constituent attribution and weakest sleeves</h2><p>The weakest exposed risky ETF minimizes compounded daily invested-sleeve return proxy. Denominator: previous-close held value plus actual buy notional; numerator: exact daily net contribution including fees. This is a capital-weighted proxy, not exact time-weighted return. Zero-exposure sleeves, BIL and URTH are excluded. Negative ETF contribution is not a causal claim about an economic theme.</p>']
    for name in dict.fromkeys(selection['arms'][arm]['selected'] for arm in st.ARMS):
        parts += [f'<details><summary>Full ETF attribution: {html.escape(name)}</summary>',table(['ETF','Net P&L USD','Opening NAV pp','Net P&L share','Invested sessions','Net invested proxy'],[[r['symbol'],number(r['net_pnl'],0),number(r['opening_nav_pp'],2),pct(r['share_net']),r['invested_sessions'],pct(r['invested_sleeve_return'])] for r in attributes[name]['evaluation']]),'</details>']
    parts += [f'<p>Inspection policy: {html.escape(findings["weakest_policy"])} — its timing was selected on training only. Charts show theoretical/adopted/held weights, actual units, raw volume, macro state probabilities and exact fills. Protection: none; no daily exits or stop.</p>']
    for row in weakest:
        if row['symbol'] is None:
            continue
        era = row['era']
        parts += [f'<details{" open" if era=="evaluation" else ""}><summary>{era}: {row["symbol"]}, invested proxy {pct(row["invested_sleeve_return"])}, NAV contribution {row["opening_nav_pp"]:.2f}pp</summary><img src="{row["chart"]}" alt="{era} weakest ETF inspection"><p><a href="weakest-{era}.json">Exact daily states, fills and FIFO trade outcomes</a> · <a href="weakest-{era}.csv">Daily CSV</a></p></details>']
    parts += ['<h2>Asset response and beta diagnostics</h2><p>Response fits use completed monthly open-to-open excess returns over observed BIL and matching next-month states. Min24 total examples does not ensure observations in every zone: an absent zone shrinks exactly to the asset unconditional mean. Each zone mean uses12 pseudo-observations. Ridge coefficients measure a one-training-SD change in growth or inflation acceleration. They are descriptive conditional associations, not causal betas or future realizable returns. Monthly counts are not independent economic episodes; no confidence interval or precise reliability claim is warranted.</p>',
        '<p>Forecast readiness and response readiness differ. A forecast can be ready while the ETF lacks24 completed response examples; that member contributes zero active tilt. Missing adjacent months can keep a forecast query unavailable after the underlying CPI state recovers. The fixed SPY/TLT/GLD beta panels below illustrate coefficient stability; they were not chosen by performance.</p>',
        '<p>Effective macro tilting begins October1,2021, so much of calibration initially matches momentum. The full forecast gap lasts November3,2025 through July1,2026: stale growth inputs first, then missing CPI, then an unavailable one-month change. Forecasts resume August3. All seven groups remain available; IBND never passes dated admission. At the final monthly snapshot,45 of51 risky assets have sufficient response history.</p>',
        '<img src="response-readiness-betas.png" alt="Forecast versus asset response readiness and descriptive beta history">',
        '<p><a href="asset-response.csv">Every asset, monthly cutoff, zone count/episode count, response and beta</a> · <a href="response-availability.json">Monthly readiness</a>. Zone order in the tables is G+ I+, G+ I−, G− I+, G− I−.</p>']
    for cutoff in [max((d for d in responses if d <= '2022-12-31'),default=None),max(responses,default=None)]:
        if cutoff:
            rows=[]
            for symbol,r in responses[cutoff]['response']['symbols'].items():
                beta=r['ridge'].get('coefficients_per_training_std')
                if beta is not None and (not isinstance(beta,list) or len(beta)!=2):
                    raise ValueError('Ridge coefficient schema changed')
                rows.append([symbol,r['count'],' / '.join(str(r['zone_counts'][z]) for z in ZONES),
                    ' / '.join(str(r['zone_episode_counts'][z]) for z in ZONES),
                    ' / '.join(pct(r['shrunk_zone_means'][z]) for z in ZONES) if r['shrunk_zone_means'] else 'not ready',
                    pct(r['active_excess_return']),pct(beta[0]) if beta is not None else 'n/a',pct(beta[1]) if beta is not None else 'n/a'])
            parts += [f'<details><summary>Frozen response diagnostics at {cutoff}</summary>',table(['ETF','Months','Zone counts','Zone episodes','Shrunk monthly excess means','Active forecast','Growth beta / SD','Inflation beta / SD'],rows),'</details>']
    parts += ['<h2>Provenance, limitations and evidence</h2>',
        f'<p>Full supported pool verified: {full_pool}. Input inventory:54 candidates,52 supported histories including BIL. This is the current supported cohort, not a historical security master of all ETFs; survivorship, closures and retrospectively observed taxonomy remain limitations. BWX/XOP remain excluded for identity discrepancies. Price publication auditing does not establish contemporaneous market-data capture. Only the Nov2/Dec1 2026 monthly snapshots here use actual first-seen evidence; prior macro archives provide reconstructed date-level availability. This remains a retrospective development study.</p>',
        '<p>No prospective sample, probability calibration, full economic-cycle robustness or production suitability is established. Promotion still requires an app-owned versioned composite, monitoring, paper evidence and operator approval. The existing SOTA remains an empirical incumbent, not a universal truth.</p>',
        '<p>Validation environment incident: the first native strategic-case launch failed to create an AppContainer profile (80070057). The unchanged bundle passed on its approved retry. This was an execution-environment retry; no research thresholds, source, data or parameters changed.</p>',
        '<p><a href="protocol.json">Frozen protocol</a> · <a href="../../docs/macro-weather-research-20261202.md">Readable hypothesis</a> · <a href="input-receipt.json">Published input verification</a> · <a href="selection.json">Frozen timing selection</a> · <a href="target-receipt.json">Model/target identities</a> · <a href="findings.json">Compact findings</a> · <a href="evidence-dossier.json">Evidence dossier</a> · <a href="evidence-assessment.json">Evidence assessment</a></p>']
    if (st.OUT/'native-validation.json').exists():
        parts += ['<p><a href="native-validation.json">Independent Windows LEAN validation</a></p>']
    parts += ['<p><a href="attribution.json">Every ETF/window attribution</a> · <a href="controls.json">All controls/windows</a> · <a href="winner-stress.json">Winner dependence</a> · <a href="uncertainty.json">Paired uncertainty</a> · <a href="denominator-method.json">Weakest denominator declaration</a> · <a href="../../scripts/report_macro_weather.py">Report source</a> · <a href="../../var/research/macro-weather-20261202-v1/monthly-response.json.gz">Frozen raw response context</a> · <a href="report-manifest.json">Report file hashes</a></p></main></body></html>']
    (st.OUT/'index.html').write_text('\n'.join(parts),encoding='utf8')


def self_test():
    states = {d:dict(known_through=k,state_ready=True,growth_label=g,inflation_label=i) for d,k,g,i in [('2023-01-03','2022-12-30',1,1),('2023-02-01','2023-01-31',0,1),('2023-03-01','2023-02-28',1,0)]}
    p = {z:float(k==2) for k,z in enumerate(ZONES)}
    forecasts = {'2023-01-03':dict(ready=True,probabilities=p,persistence_probabilities={z:float(k==0) for k,z in enumerate(ZONES)},training_frequency_probabilities={z:.25 for z in ZONES},training_rows=40)}
    result = forecast_diagnostics(states,forecasts,{'evaluation':['2023-01-01','2023-12-31']},'2023-01-31')
    assert result['windows']['evaluation']['model']['brier']==0
    assert result['windows']['evaluation']['persistence']['brier']==2
    assert result['windows']['evaluation']['model']['true_positive']==1
    assert not forecast_diagnostics(states,forecasts,{'evaluation':['2023-01-01','2023-12-31']},'2023-01-30')['rows']
    del states['2023-02-01']
    assert not forecast_diagnostics(states,forecasts,{'evaluation':['2023-01-01','2023-12-31']},'2023-12-31')['rows']
    print('Report synthetic matured-label and Brier checks passed; no real data loaded.')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test',action='store_true')
    parser.add_argument('--declare',action='store_true')
    args=parser.parse_args()
    if args.declare:
        declare_denominator()
    elif args.self_test:
        self_test()
    else:
        report()
