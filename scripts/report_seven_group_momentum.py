"""Report a frozen within-group momentum sweep; never fit or reselect models."""
from __future__ import annotations

from datetime import UTC, date, datetime
import html
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from scipy.stats import rankdata

import research_seven_group_momentum_v2 as st
from report_macro_weather import adapter, load_result, periods, write_csv
from report_sota_budget import HEADERS, attribution, metric_row, number, pct, table, trade_outcomes
from seven_group_momentum_models import FACTORS, GROUPS

COLORS = ['#264762', '#168479', '#b16b32']
LABELS = {'baseline': 'Unfiltered seven groups', 'rank': 'Training-selected rank', 'linear': 'Training-selected linear'}


def selected_names(selection):
    return {arm: selection['arms'][arm]['selected'] for arm in ('baseline', 'rank', 'linear')}


def paired_guards(surface, candidate, control, era='evaluation'):
    rows = {}
    for scenario in ('5-0', '10-0', '5-1'):
        a, b = [surface[n][scenario]['windows'][era] for n in (candidate, control)]
        delta = {k: a[k]-b[k] for k in ('sharpe', 'cagr', 'max_drawdown', 'annual_turnover')}
        sr = a['sharpe'] >= b['sharpe']+.05 if scenario == '5-0' else a['sharpe'] > b['sharpe']
        rows[scenario] = dict(differences=delta, passed=bool(sr and a['cagr'] >= b['cagr']-.005 and a['max_drawdown'] <= b['max_drawdown']+.02))
    return dict(candidate=candidate, control=control, cases=rows, passed=all(r['passed'] for r in rows.values()),
        chronology={era: {k: surface[candidate]['5-0']['windows'][era][k]-surface[control]['5-0']['windows'][era][k]
            for k in ('sharpe', 'cagr', 'max_drawdown')} for era in ('early','later','2023','2024','2025','2026')})


def overfit_audit(protocol, calibration, surface, selected):
    rows = []
    for name, spec in protocol['cells'].items():
        train = calibration[name]['5-0']['windows']['calibration']
        later = surface[name]['5-0']['windows']['evaluation']
        rows.append(dict(cell=name, model=spec['model'], timing=spec['timing'],
            training_sharpe=train['sharpe'], evaluation_sharpe=later['sharpe'],
            training_cagr=train['cagr'], evaluation_cagr=later['cagr'],
            training_drawdown=train['max_drawdown'], evaluation_drawdown=later['max_drawdown'],
            training_turnover=train['annual_turnover'], evaluation_turnover=later['annual_turnover']))
    for field, output in [('training_sharpe','training_rank'),('evaluation_sharpe','evaluation_rank')]:
        for i, row in enumerate(sorted(rows, key=lambda r: (-r[field], r['cell'])), 1):
            row[output] = i
    families = {}
    for arm, prefix in [('rank','rank_'),('linear','ridge_')]:
        family = [r for r in rows if r['model'].startswith(prefix)]
        best = min(family, key=lambda r: (-r['evaluation_sharpe'], r['evaluation_turnover'], r['cell']))
        chosen = next(r for r in rows if r['cell'] == selected[arm])
        families[arm] = dict(training_selected=chosen, hindsight_evaluation_winner=best,
            evaluation_sharpe_gap=best['evaluation_sharpe']-chosen['evaluation_sharpe'])
    rank_corr = float(np.corrcoef(rankdata([r['training_sharpe'] for r in rows],method='average'),
        rankdata([r['evaluation_sharpe'] for r in rows],method='average'))[0,1])
    output = dict(cells=len(rows), leaderboard=rows, families=families, train_later_rank_correlation=rank_corr,
        claim='Hindsight winners are non-deployable diagnostics. This gap mixes selection optimism and changing regimes; not an unbiased estimate of overfit bias. All history was previously inspected; cells are dependent.')
    st.write(st.OUT/'overfit-audit.json', output)
    write_csv(st.OUT/'rank-leaderboard.csv', sorted(rows, key=lambda r:r['training_rank']))
    fig, ax = plt.subplots(figsize=(9,6))
    for prefix, color, label in [('rank_', COLORS[1], 'Fixed ranks'), ('ridge_', COLORS[2], 'Partially pooled ridge'), ('', COLORS[0], 'Controls')]:
        points = [r for r in rows if r['model'].startswith(prefix)] if prefix else [r for r in rows if not r['model'].startswith(('rank_','ridge_'))]
        ax.scatter([r['training_sharpe'] for r in points],[r['evaluation_sharpe'] for r in points],c=color,label=label,alpha=.6,s=28)
    for arm, name in selected.items():
        row=next(r for r in rows if r['cell']==name)
        ax.annotate(arm,(row['training_sharpe'],row['evaluation_sharpe']),xytext=(5,6),textcoords='offset points')
    ax.set(xlabel='2020–2022 net Sharpe', ylabel='2023–Nov 2026 net Sharpe', title='Eighty frozen cells: training fit versus later performance')
    ax.grid(alpha=.2);ax.legend();fig.tight_layout();fig.savefig(st.OUT/'fit-versus-later.png',dpi=150);plt.close(fig)
    return output


def comparison_chart(curves, selected, window):
    fig, axes = plt.subplots(2,1,figsize=(13,7),sharex=True,gridspec_kw={'height_ratios':[2,1]})
    for (arm,name),color in zip(selected.items(),COLORS):
        paths=curves[name]['paths'];days=np.array([r['date'] for r in paths]);nav=np.array([r['nav'] for r in paths])
        ix=np.flatnonzero((days>=window[0])&(days<=window[1]));opening=nav[ix[0]-1] if ix[0] else 1e6
        wealth=np.r_[1,nav[ix]/opening];dates=[date.fromisoformat(d) for d in days[ix]]
        axes[0].plot(dates,wealth[1:],color=color,label=LABELS[arm])
        axes[1].plot(dates,100*(wealth/np.maximum.accumulate(wealth)-1)[1:],color=color)
    axes[0].legend(fontsize=8);axes[0].set_ylabel('Net wealth, start = 1');axes[1].set_ylabel('Drawdown %')
    for ax in axes:ax.grid(alpha=.15)
    fig.suptitle('Frozen training-selected challengers | 5 bp per side, next-open execution')
    fig.tight_layout();fig.savefig(st.OUT/'comparison.png',dpi=145);plt.close(fig)


def uncertainty(curves, pairs, window):
    output={}
    for candidate,control in dict.fromkeys(pairs):
        paths=[curves[n]['paths'] for n in (control,candidate)]
        dates=[[r['date'] for r in p] for p in paths]
        if dates[0]!=dates[1]:raise ValueError('Paired dates differ')
        mask=(np.array(dates[0])>=window[0])&(np.array(dates[0])<=window[1])
        ret=np.array([np.array([r['nav'] for r in p])/np.r_[1e6,[r['nav'] for r in p[:-1]]]-1 for p in paths]).T[mask]
        rng=np.random.default_rng(20261203);samples=[]
        for _ in range(2000):
            indices=((rng.integers(0,len(ret),int(np.ceil(len(ret)/20)))[:,None]+np.arange(20))%len(ret)).ravel()[:len(ret)]
            x=ret[indices];mean=x.mean(axis=0);std=x.std(axis=0,ddof=1)
            sr=np.divide(mean,std,out=np.zeros(2),where=std>1e-12)*np.sqrt(252)
            samples.append([sr[1]-sr[0],252*(mean[1]-mean[0])])
        output[candidate+' minus '+control]=dict(sharpe_difference_95=np.quantile(np.array(samples)[:,0],[.025,.975]),
            annualized_mean_return_difference_95=np.quantile(np.array(samples)[:,1],[.025,.975]))
    result=dict(comparisons=output,window=window,block_sessions=20,draws=2000,seed=20261203,circular=True,paired=True,
        limitation='Conditional on frozen choices and reused observations. No lifetime-search or cell-independence adjustment.')
    st.write(st.OUT/'uncertainty.json',result);return result


def withholding(arrays,replay,tapes,selected,attributes,bounds):
    output={}
    for name in selected.values():
        model,timing=name.split('__');original=np.column_stack([tapes[model],np.zeros(len(arrays['days']))])
        indices,events=st.adoption_indices(original,arrays['days'].tolist(),st.START,timing)
        cases={'mixed_funds':['AGG','DBC','DBA']}
        for label,era in [('training','calibration'),('retrospective','evaluation')]:
            leaders=[r['symbol'] for r in attributes[name][era] if r['invested_sessions'] and r['symbol'] not in ('BIL','URTH')][:3]
            cases[label+'_top1']=leaders[:1];cases[label+'_top3']=leaders
        output[name]={}
        for label,removed in cases.items():
            weights=original.copy()
            for symbol in removed:weights[:,replay.symbols.index(symbol)]=0
            compact,economic,_=replay.run(weights,indices,5,0,detailed=True)
            result=st.result_audit(compact,economic,weights,indices,events,replay,0)
            output[name][label]=dict(removed=removed,windows={era:st.stats(result,*period) for era,period in bounds.items()},
                rule='Unchanged other targets and adoption dates; removed capital in cash. No refit, rerank or rescale.')
    st.write(st.OUT/'winner-stress.json',output);return output


def states(data,result,model,tapes,qualified,score_panel,target_audit):
    rows=[];adopted=np.zeros(len(data.symbols)-1);names=data.symbols[:-1]
    score_days={d:i for i,d in enumerate(score_panel['days'].astype(str))}
    for i,path in enumerate(result['paths']):
        day=path['date'];t=data.day_index[day];q=t-1;target=tapes[model][q]
        if day in result['schedule']:
            adopted=np.array([next((float(r['target_weight']) for r in result['schedule'][day]['targets'] if r['symbol']==s),0.) for s in names])
        held=np.array([result['audit'][i]['held_weights'].get(s,0) for s in names]);bonds=qualified['bond_mask']
        known=bonds & qualified['duration_ready'][t];norm=np.nan_to_num(qualified['duration_norm'][t])
        rows.append(dict(date=day,source_close=data.days[q],target=target,adopted=adopted.copy(),held=held,
            group_target=qualified['exposures'][q].T@target,group_held=qualified['exposures'][t].T@held,
            group_risk=target_audit[q]['models'][model]['achieved_group_risk'],
            projected_group_risk=target_audit[q]['models'][model].get('projection',{}).get('projected_group_risk'),
            held_unmapped=float(held[~qualified['mapping_ready'][t]].sum()),held_cash=1-float(held.sum()),
            known_held_rate_norm=float(held[known]@norm[known]),missing_held_duration=float(held[bonds & ~known].sum()),
            feature_index=score_days[data.days[q]]))
    return rows


def weakest(data,name,result,attributes,bounds,daily,qualified,score_panel,model_spec):
    records=[];days=np.array([r['date'] for r in result['paths']]);recipe=model_spec['score']
    scores=score_panel[recipe];ready=score_panel['ready'];features=score_panel['features']
    for era,(start,end) in bounds.items():
        candidates=[r for r in attributes[era] if r['invested_sessions'] and r['symbol'] not in ('BIL','URTH')]
        if not candidates:continue
        weak=min(candidates,key=lambda r:(r['invested_sleeve_return'],r['symbol']));symbol=weak['symbol'];j=data.index[symbol]
        rows=[]
        for i in np.flatnonzero((days>=start)&(days<=end)):
            state=daily[i];day=str(days[i]);t=data.day_index[day];f=state['feature_index'];q=t-1
            group_scores={GROUPS[g]:float(scores[f,j,g]) for g in range(7) if ready[f,j,g]}
            group_rank={}
            for g,group in enumerate(GROUPS):
                members=sorted(np.flatnonzero(ready[f,:,g]),key=lambda k:(-scores[f,k,g],data.symbols[k]))
                if j in members:group_rank[group]=members.index(j)+1
            rows.append(dict(date=day,adjusted_close=float(data.a['close'][t,j]),raw_volume=float(data.a['raw_volume'][t,j]),
                theoretical_weight=float(state['target'][j]),adopted_weight=float(state['adopted'][j]),held_weight=float(state['held'][j]),
                held_quantity=result['audit'][i]['quantities'].get(symbol,0),admitted=bool(data.a['admitted_at_close'][q,j]),
                mapping_ready=bool(qualified['mapping_ready'][q,j]),feature_ready=bool(ready[f,j].any()),
                feature_values=dict(zip(FACTORS,features[f,j].tolist())),group_scores=group_scores,group_ranks=group_rank,
                exposure_row=qualified['exposures'][q,j].tolist(),duration_ready=bool(qualified['duration_ready'][q,j]),
                duration_norm=float(qualified['duration_norm'][q,j]) if qualified['duration_ready'][q,j] else None,
                portfolio_known_held_rate_norm=state['known_held_rate_norm'],portfolio_missing_duration=state['missing_held_duration'],
                net_contribution=path_value(result,i,'contribution',j),actual_execution=result['schedule'].get(day)))
        fills=[f for f in result['fills'] if f['symbol']==symbol and start<=f['date']<=end]
        outcomes=trade_outcomes(result['fills'],symbol,start,end,rows[-1]['adjusted_close'])
        fig,axes=plt.subplots(6,1,figsize=(14,13),sharex=True,gridspec_kw={'height_ratios':[3,1,1.6,1.5,1,1]})
        dates=[date.fromisoformat(r['date']) for r in rows]
        axes[0].plot(dates,[r['adjusted_close'] for r in rows],lw=1,color=COLORS[0],label='Audited adjusted close')
        for side,marker,color in [(1,'^',COLORS[1]),(-1,'v','#b64747')]:
            ff=[f for f in fills if side*f['quantity']>0]
            axes[0].scatter([date.fromisoformat(f['date']) for f in ff],[float(f['price']) for f in ff],s=22,marker=marker,color=color,label='Buy' if side>0 else 'Sell')
        axes[0].legend(fontsize=8);axes[0].set_ylabel('Adjusted USD')
        axes[1].bar(dates,[r['raw_volume']/1e6 for r in rows],color='#a4b7c8',width=1.1);axes[1].set_ylabel('Raw volume m')
        for key,label,style in [('theoretical_weight','Theoretical','-'),('adopted_weight','Last adopted',':'),('held_weight','Held','--')]:
            axes[2].plot(dates,[100*r[key] for r in rows],label=label,ls=style,lw=1)
        axes[2].legend(fontsize=8,ncol=3);axes[2].set_ylabel('ETF weight %')
        for factor in FACTORS:axes[3].plot(dates,[100*r['feature_values'][factor] for r in rows],label=factor,lw=.7)
        axes[3].legend(fontsize=7,ncol=3);axes[3].set_ylabel('Features %')
        for key in ('admitted','mapping_ready','feature_ready'):axes[4].step(dates,[int(r[key]) for r in rows],where='post',label=key,lw=.8)
        axes[4].legend(fontsize=7,ncol=3);axes[4].set_ylabel('Input states')
        axes[5].step(dates,[r['held_quantity'] for r in rows],where='post',color=COLORS[0]);axes[5].set_ylabel('Adjusted units')
        for ax in axes:ax.grid(alpha=.15)
        fig.suptitle(f'{symbol} | {era} | {name}\nWeakest net invested-sleeve proxy {pct(weak["invested_sleeve_return"])}; contribution {weak["opening_nav_pp"]:.2f} NAV pp | no stop overlay',fontsize=11)
        fig.tight_layout();filename=f'weakest-{era}.png';fig.savefig(st.OUT/filename,dpi=140);plt.close(fig)
        st.write(st.OUT/f'weakest-{era}.json',dict(policy=name,window=[start,end],criterion=weak,daily=rows,fills=fills,trade_outcomes=outcomes,
            protection='Uncapped research challenger. No stop, intraday protection or emergency override. Original calendar/target-change adoption only; durations informational here.'))
        write_csv(st.OUT/f'weakest-{era}.csv',[{k:v for k,v in r.items() if k!='actual_execution'} for r in rows])
        records.append(dict(era=era,chart=filename,policy=name,**weak))
    st.write(st.OUT/'weakest.json',records);return records


def path_value(result,index,field,column):
    return result['paths'][index][field][column]


def risk_summary(daily,bounds):
    return {era:dict(sessions=len(rows),mean_group_capital=np.mean([r['group_held'] for r in rows],axis=0),
        mean_theoretical_group_risk=np.mean([r['group_risk'] for r in rows],axis=0),
        mean_cash=float(np.mean([r['held_cash'] for r in rows])),mean_unmapped=float(np.mean([r['held_unmapped'] for r in rows])),
        mean_known_bond_rate_norm=float(np.mean([r['known_held_rate_norm'] for r in rows])),
        mean_unknown_bond_weight=float(np.mean([r['missing_held_duration'] for r in rows])))
        for era,window in bounds.items() if (rows:=[r for r in daily if window[0]<=r['date']<=window[1]])}


def paired_duration_risk(data,qualified,duration,window):
    output={}
    for name,cases in duration['results'].items():
        result=st.gzread(st.ROOT/cases['5-0']['path']);rows=[]
        for point,audit in zip(result['paths'],result['audit'],strict=True):
            day=point['date']
            if not window[0]<=day<=window[1]:continue
            t=data.day_index[day]
            held=np.array([audit['held_weights'].get(s,0) for s in data.symbols[:-1]])
            bonds=qualified['bond_mask'];known=bonds & qualified['duration_ready'][t]
            norm=float(held[known]@qualified['duration_norm'][t,known])
            rows.append(dict(norm=norm,unknown=float(held[bonds & ~known].sum()),cash=1-float(held.sum())))
        output[name]=dict(sessions=len(rows),mean_known_held_norm=float(np.mean([r['norm'] for r in rows])),
            maximum_known_held_norm=max(r['norm'] for r in rows),held_cap_breach_sessions=sum(r['norm']>.02+1e-12 for r in rows),
            mean_unknown_bond_weight=float(np.mean([r['unknown'] for r in rows])),mean_cash=float(np.mean([r['cash'] for r in rows])))
    st.write(st.OUT/'paired-duration-held-risk.json',dict(values=output,window=window,
        interpretation='Targets capped at original uncapped-policy adoption dates; held current-close-known risk can drift. Norm excludes spread/FX/convexity/nonbond exposure.'))
    return output


def evidence(protocol,selection,findings):
    policy=st.ROOT/'config/research-evidence-policy-v1.json'
    refs={'protocol.json':['protocol','strategy_recipe'],'model-input-receipt.json':['published_input_verification'],
        'selection.json':['selection'],'grid-results.json':['net_results','cost_delay','chronology'],
        'controls.json':['matched_controls'],'uncertainty.json':['uncertainty'],'model-diagnostics-summary.json':['decay_stability'],
        'weakest.json':['weakest_inspections'],'native-validation.json':['independent_validation']}
    dossier=dict(schema_version=1,policy_version='research-evidence-v1',policy_sha256=st.digest(policy),study_id=st.STUDY,
        candidate_id=selected_names(selection)['linear'],purpose='retain_research',
        sample=dict(windows=[dict(role=k,start=protocol[k][0],end=protocol[k][1],prior_use='previously_inspected') for k in ('calibration','evaluation')],
            selection_basis='training_only',claim='retrospective_development',recipe_frozen_at=protocol['frozen_at'],observations_captured_after_freeze=False,
            trial_count=80,prior_search_and_multiplicity='80 correlated cells and six cost/delay cases;18 paired duration diagnostics. Previous related rounds inspected the history; lifetime trial count unknown.',
            label_boundary_and_overlap='Monthly21-session open-to-open labels,21 additional embargo sessions,60calendar-month origins; rolling refits after maturity; mixed rows/overlapping labels dependent.'),
        inputs=dict(publication_batch=protocol['price_pin']['batch'],price_basis='dividend_split_adjusted',activity_basis='audited_raw',
            historical_availability='reconstructed_or_unknown',historical_membership='retrospective_or_unknown',full_supported_pool=True,
            limitations_and_missing_policy='Full52currentcohort,51riskycandidates; audited histories not historical vintages. Dated fractionalfilings, sparsecommoditycrosssections, unknownforeignbondDV01. Missingfeature/mapping excludes; missingduration cash only in pairedcapdiagnostic.'),
        fixed_and_dynamic_evaluated=True,preregistered_net_rule=str(protocol['selection']),
        net_verdict='guarded_advantage' if findings['linear_incremental_guard']['passed'] and findings['training_eligibility']['linear'] else 'not_established',
        decay=[dict(signal='Within-group momentum and partially pooled ridge',status='unidentifiable',horizons=[21,63,126,252],half_life_sessions=None,
            method_uncertainty_and_caveats='Per-group chronological rankIC/order diagnostics, monthly coefficient drift, modeltrain/forwarderrors, fixed/dynamic cadence and cost/delay stability. A single forward-label horizon cannot identify an alpha half-life; no independent-cell significance.',
            cadence_and_delay_interpretation='Same daily score and target tapes under4adoptionpolicies; nextopen/extra-session execution.')],
        coverage_gaps=['No prospective sample or app-owned monitored composite.','Small commodity crosssections and overlapping mixedfund exposures.','Audited sourcecapture not historical dissemination certification.'],
        prospective_plan_or_gap='Any future tracked implementation needs separately governed app-owned composite/providers and prospective evidence before promotion.',
        operator_disposition='Research only; no promotion, tracking, allocation or broker authorization.',
        artifacts=[dict(path=str((st.OUT/name).relative_to(st.ROOT)),sha256=st.digest(st.OUT/name),roles=roles) for name,roles in refs.items() if (st.OUT/name).exists()])
    st.write(st.OUT/'evidence-dossier.json',dossier)
    from systematic_trading.research.evidence_review import assess
    st.write(st.OUT/'evidence-assessment.json',assess(dossier,st.ROOT,policy))


def report():
    protocol=st.verify();st.verify_targets()
    selection=st.read(st.OUT/'selection.json');selected=selected_names(selection)
    if selection['calibration_sha256']!=st.digest(st.OUT/'calibration.json') or selection['protocol_sha256']!=st.digest(st.OUT/'protocol.json'):
        raise ValueError('Training selection lineage changed')
    surface=st.read(st.OUT/'grid-results.json');calibration=st.read(st.OUT/'calibration.json')
    if set(surface)!=set(protocol['cells']) or any(set(cases)!={f'{a}-{b}' for a,b in st.SCENARIOS} for cases in surface.values()):
        raise ValueError('Complete480-case evaluation required')
    for cases in surface.values():
        for row in cases.values():
            if st.digest(st.ROOT/row['path'])!=row['sha256']:raise ValueError('Saved result changed')
    duration=st.read(st.OUT/'paired-duration.json')
    duration_context=st.read(st.OUT/'prior-duration-context.json')
    for path,expected in duration_context['source_hashes'].items():
        if st.digest(st.ROOT/path)!=expected:raise ValueError('Prior duration context source changed')
    if duration['selection_sha256']!=st.digest(st.OUT/'selection.json') or sum(map(len,duration['results'].values()))!=18:
        raise ValueError('Complete selected-policy duration diagnostics required')
    for cases in duration['results'].values():
        for row in cases.values():
            if st.digest(st.ROOT/row['path'])!=row['sha256']:raise ValueError('Paired duration result changed')
    pairs=[]
    for arm in ('rank','linear'):
        timing=selected[arm].split('__')[1]
        pairs.append((selected[arm],'score_available__'+timing))
    linear_model,linear_timing=selected['linear'].split('__')
    mean_cell='rank_mean5_'+protocol['models'][linear_model]['width']+'__'+linear_timing
    pairs.append((selected['linear'],mean_cell))
    names=list(dict.fromkeys([*selected.values(),*[n for p in pairs for n in p]]))
    curves={name:load_result(surface,name) for name in names}
    st.initialize();arrays,tapes,replay=st._WORKER
    data=adapter(arrays,replay);bounds=periods(protocol)
    attributes={name:attribution(data,curves[name],bounds) for name in selected.values()}
    st.write(st.OUT/'attribution.json',attributes)
    parent_controls=st.parent.parent.OUT/'controls.json';controls=st.read(parent_controls)
    if any(k not in controls['current_SOTA']['windows'] for k in bounds):raise ValueError('Benchmark windows differ')
    st.write(st.OUT/'controls.json',dict(source=str(parent_controls.relative_to(st.ROOT)),source_sha256=st.digest(parent_controls),
        reuse='Exact same-price-batch/calendar/start/window controls; SOTA carried positions and empirical context only, not a universal gold standard.',values=controls))
    overfit=overfit_audit(protocol,calibration,surface,selected)
    comparison_chart(curves,selected,protocol['evaluation'])
    intervals=uncertainty(curves,pairs,protocol['evaluation'])
    stresses=withholding(arrays,replay,tapes,selected,attributes,bounds)
    qualified=dict(np.load(st.parent.WORK/'qualified-inputs.npz',allow_pickle=False))
    duration['held_risk']=paired_duration_risk(data,qualified,duration,protocol['evaluation'])
    score_panel=dict(np.load(st.WORK/'scores.npz',allow_pickle=False))
    target_audit=st.gzread(st.WORK/'target-audit.json.gz')
    risks={};linear_daily=None
    for arm,name in selected.items():
        model=name.split('__')[0]
        daily=states(data,curves[name],model,tapes,qualified,score_panel,target_audit)
        risks[name]=risk_summary(daily,bounds)
        if arm=='linear':linear_daily=daily
    st.write(st.OUT/'risk-summary.json',dict(groups=GROUPS,values=risks,
        limitation='Current-close-known group capital and qualified bond norm; missing bond exposure separately reported. Norm not effective duration or complete risk.'))
    weak=weakest(data,selected['linear'],curves[selected['linear']],attributes[selected['linear']],bounds,linear_daily,qualified,score_panel,protocol['models'][linear_model])
    from report_seven_group_momentum_models import report_model_diagnostics
    model_report=report_model_diagnostics(st)
    guards={candidate+' minus '+control:paired_guards(surface,candidate,control) for candidate,control in pairs}
    native=st.read(st.OUT/'native-validation.json') if (st.OUT/'native-validation.json').exists() else dict(status='pending')
    findings=dict(generated_at=datetime.now(UTC).isoformat(),selected=selected,validation=native['status'],guards=guards,
        rank_incremental_guard=guards[pairs[0][0]+' minus '+pairs[0][1]],
        linear_incremental_guard=guards[pairs[1][0]+' minus '+pairs[1][1]],
        linear_vs_mean_guard=guards[pairs[2][0]+' minus '+pairs[2][1]],
        selected_primary={arm:surface[name]['5-0']['windows']['evaluation'] for arm,name in selected.items()},
        training_eligibility={arm:selection['families'][arm]['eligible_for_incremental_claim'] for arm in ('rank','linear')},
        overfit=overfit['families'],sample_claim='Previously inspected historical development; no fresh holdout or prospective alpha claim.',
        secondary_duration_context=dict(classification=duration_context['classification'],
            primary=duration_context['cases']['5-0']['differences'],
            all_guard_cases_passed=duration_context['all_declared_guard_cases_passed'],changed_primary_verdict=False,
            source='prior-duration-context.json',sha256=st.digest(st.OUT/'prior-duration-context.json')),
        deployment_authority=False,report_source_sha256=st.digest(Path(__file__)))
    st.write(st.OUT/'findings.json',findings)
    write_csv(st.OUT/'all-results.csv',[dict(cell=name,scenario=scenario,window=era,**metric)
        for name,cases in surface.items() for scenario,row in cases.items() for era,metric in row['windows'].items()])
    for name in selected.values():write_csv(st.OUT/f'fills-{name}.csv',curves[name]['fills'])
    evidence(protocol,selection,findings)
    build_html(protocol,selection,surface,calibration,selected,controls,overfit,intervals,stresses,weak,duration,risks,findings,model_report)
    files=[p for p in st.OUT.iterdir() if p.is_file() and p.name not in ('report-manifest.json','completion-manifest.json')]
    st.write(st.OUT/'report-manifest.json',dict(generated_at=datetime.now(UTC).isoformat(),artifacts={p.name:st.digest(p) for p in files}))
    print('Research report complete:',st.OUT/'index.html',native['status'],flush=True)


def build_html(protocol,selection,surface,calibration,selected,controls,overfit,intervals,stresses,weak,duration,risks,findings,model_report):
    esc=html.escape
    duration_context=st.read(st.OUT/'prior-duration-context.json')
    effectiveness=st.read(st.OUT/'selection-effectiveness.json')
    effectiveness_rows=[]
    for arm in ('rank','linear'):
        summary=effectiveness['results'][arm]['summaries']['adopted_decision']['evaluation']
        for group,row in summary['groups'].items():
            effectiveness_rows.append([LABELS[arm],group,summary['decisions'],number(row['mean_common_candidate_count'],2),
                number(row['mean_nominal_winners'],2),number(row['mean_whole_union_members'],2),pct(row['binding_fraction'])])
    verdict='Later net-performance guards pass' if findings['linear_incremental_guard']['passed'] else 'Later net-performance advantage not established'
    sections=[f'<p class="eyebrow">RESEARCH · 3 DECEMBER 2026 · FROZEN 80-CELL SWEEP</p><h1>Within-group momentum: fit versus later performance</h1><p class="lead">{verdict}. Training-selected challengers are compared with the same seven-group risk-budget engine.</p>',
        '<div class="note">Research only. Previously inspected historical sample; no fresh holdout or deployment authority. Current SOTA and live-disabled controls remain unchanged.</div>',
        '<h2>Three main policies</h2><p>2023-01-03–2026-11-30, 5 bp per side, next-open execution. Net USD returns; Sharpe uses zero risk-free rate. Cash earns zero. Policy choices were fixed using 2020–2022.</p>',
        table(HEADERS,[metric_row(LABELS[arm],surface[name]['5-0']['windows']['evaluation']) for arm,name in selected.items()]),
        table(['Role','Frozen recipe and cadence','Passed training guards'],[[LABELS[arm],name,'control' if arm=='baseline' else selection['families'][arm]['eligible_for_incremental_claim']] for arm,name in selected.items()]),
        '<img src="comparison.png" alt="Net wealth and drawdown of three training-selected policies">',
        '<h2>What was tested</h2><p>Five factors: 21-, 63- and 126-session returns; 12-minus-1-month momentum; and 1-month minus 12-month return. The last is a reversal diagnostic algebraically tied to skip-month momentum. Six rank recipes (five singles plus their equal mean) compete with a partially pooled linear ridge at three penalties: 0.001, 0.01, 0.1.</p>',
        '<p>Each group selects its top two or top half. Whole ETFs are unioned across groups, then feasible equal group-risk budgets, maximum-entropy asset budgets and risk parity allocate capital. Mixed DBC/DBA/AGG exposure stays inseparable. Missing groups, 98% gross and 45% name caps can leave cash. Energy commonly has only two funds; food and industrial sets are often small. Those groups supply limited independent evidence.</p>',
        '<p>The linear model has five shared plus 35 group-deviation coefficients, monthly refits and daily inference. It uses trailing 60 calendar months of monthly origins, 21-session next-open labels and an additional 21-session embargo after maturity. Labels never change original ranking membership. Earlier 2012–2019 history comes from the same audited publication; all model fits need at least 24 informative origins, with explicit equal-rank fallback if unready.</p>',
        '<p>Twenty target tapes × four timings: monthly, quarterly, or quarterly plus cash-inclusive target L1 changes above 10% or 20%. Triggers compare theoretical targets with last adopted targets. No emergency/news trigger or stop overlay is included.</p>',
        '<h2>Does selection add value?</h2><p>Matched-cadence comparisons distinguish ranking from simple data availability and distinguish learning from the fixed five-rank mean. Primary guard: +0.05 Sharpe, at most 0.5 percentage point CAGR loss and 2 points drawdown worsening; 10 bp and extra-delay cases also require higher Sharpe.</p>',
        table(['Candidate minus control','Later guard','Δ net CAGR','Δ Sharpe','Δ max drawdown'],[[key,value['passed'],pct(value['cases']['5-0']['differences']['cagr']),number(value['cases']['5-0']['differences']['sharpe']),pct(value['cases']['5-0']['differences']['max_drawdown'])] for key,value in findings['guards'].items()]),
        '<h2>Overfit and hindsight audit</h2><p>The later-period winner below is explicitly selected with hindsight. It is not the policy used for the main comparison. Training/later divergence combines selection optimism and changed market conditions; it is not a clean estimate of statistical overfit bias.</p>',
        table(['Family','Training-selected policy','Train Sharpe','Later Sharpe','Hindsight later winner','Later winner Sharpe'],[[arm,row['training_selected']['cell'],number(row['training_selected']['training_sharpe']),number(row['training_selected']['evaluation_sharpe']),row['hindsight_evaluation_winner']['cell'],number(row['hindsight_evaluation_winner']['evaluation_sharpe'])] for arm,row in overfit['families'].items()]),
        f'<p>Rank correlation between the 80 cells’ training and later performance: {number(overfit["train_later_rank_correlation"])}. Cells share assets, factors, targets and observations; they are not independent experiments.</p>',
        '<img src="fit-versus-later.png" alt="Training versus later net Sharpe across the frozen parameter surface">',
        '<details><summary>All 80 training and later ranks</summary>'+table(['Train rank','Cell','Train Sharpe','Later rank','Later Sharpe','Later CAGR'],[[r['training_rank'],r['cell'],number(r['training_sharpe']),r['evaluation_rank'],number(r['evaluation_sharpe']),pct(r['evaluation_cagr'])] for r in sorted(overfit['leaderboard'],key=lambda r:r['training_rank'])])+'</details>',
        '<h2>Group evidence and learned coefficients</h2>',
        '<p>Both training-selected policies use top two. Energy has only two candidates, so both remain: these policies do not demonstrate energy-selection alpha. Whole-ETF union also carries mixed-fund exposure into groups where that ETF lost its local ranking. The table measures whether screening actually excludes any ready group member after union; it is a construction diagnostic, not a profitability statistic.</p>',
        table(['Policy','Group','Adoptions','Mean candidates','Nominal winners','Whole-union members','Screen excludes ≥1 member'],effectiveness_rows),model_report['html'],
        '<h2>Chronology, costs and execution delay</h2>',
        '<details open><summary>Calendar years and two evaluation eras</summary>'+table(HEADERS,[metric_row(era+' | '+LABELS[arm],surface[name]['5-0']['windows'][era]) for era in ('calibration','early','later','2023','2024','2025','2026') for arm,name in selected.items()])+'</details>',
        '<details><summary>All six cost/delay cases for the three policies</summary>'+table(HEADERS,[metric_row(LABELS[arm]+' | '+scenario,surface[name][scenario]['windows']['evaluation']) for arm,name in selected.items() for scenario in surface[name]])+'</details>',
        '<p>Conditional paired bootstrap intervals use 20-session circular blocks and 2,000 draws. They do not correct for lifetime research search or make this reused sample prospective.</p>',
        table(['Candidate minus control','95% Δ Sharpe interval','95% annual mean return difference'],[[key,' to '.join(number(x) for x in row['sharpe_difference_95']),' to '.join(pct(x) for x in row['annualized_mean_return_difference_95'])] for key,row in intervals['comparisons'].items()]),
        '<h2>Duration-adjusted paired diagnostic</h2><p>Apply the existing 2% bond sensitivity norm cap using each selected policy’s original adoption dates. Missing foreign-bond sensitivity becomes cash; this combines availability and capping effects. No new cap or trigger is optimized. The norm is 100 × absolute USD key-rate DV01 sum / NAV, not effective duration or a signed parallel-shock loss. Spread, convexity, currency and nonbond rate exposure remain outside this measure. This constrains targets; held risk can drift between adoptions.</p>',
        table(HEADERS,[metric_row(LABELS[arm]+' + 2% norm cap',duration['results'][name]['5-0']['evaluation']) for arm,name in selected.items()]),
        '<p><strong>Matched quarterly context:</strong> the capped rank blend should also be compared with the previous study’s already-frozen quarterly capped baseline. This comparison was added after seeing the results as context only; it does not replace the frozen primary test or select a new policy. Sharpe improves by only 0.012 at 5 bp, and turns worse at 10 bp and with an extra execution session. The apparent improvement over the monthly capped baseline mixes cadence and selection.</p>',
        table(HEADERS,[metric_row('Prior unfiltered quarterly + 2% cap',duration_context['cases']['5-0']['control']),metric_row('Selected rank quarterly + 2% cap',duration_context['cases']['5-0']['candidate'])]),
        table(['Capped policy','Mean held norm','Maximum held norm','Sessions above 2%','Mean cash','Mean unknown bond weight'],[[LABELS[arm],pct(duration['held_risk'][name]['mean_known_held_norm']),pct(duration['held_risk'][name]['maximum_known_held_norm']),duration['held_risk'][name]['held_cap_breach_sessions'],pct(duration['held_risk'][name]['mean_cash']),pct(duration['held_risk'][name]['mean_unknown_bond_weight'])] for arm,name in selected.items()]),
        '<details><summary>Duration cap: all cost/delay cases</summary>'+table(HEADERS,[metric_row(LABELS[arm]+' | '+scenario,row['evaluation']) for arm,name in selected.items() for scenario,row in duration['results'][name].items()])+'</details>',
        '<h2>Exposures and winner dependence</h2>',
        table(['Policy',*GROUPS,'Cash','Unknown bond sensitivity'],[[LABELS[arm],*[pct(v) for v in risks[name]['evaluation']['mean_group_capital']],pct(risks[name]['evaluation']['mean_cash']),pct(risks[name]['evaluation']['mean_unknown_bond_weight'])] for arm,name in selected.items()]),
        '<p>Mean theoretical group risk contributions below differ from equal requested 1/7 budgets when the selected whole-ETF exposures make those quotas infeasible or capital caps bind. The exact daily projection/certificate is retained in the target audit.</p>',
        table(['Policy',*GROUPS],[[LABELS[arm],*[pct(v) for v in risks[name]['evaluation']['mean_theoretical_group_risk']]] for arm,name in selected.items()]),
        '<p>Withholding keeps all other weights and adoption dates unchanged and parks removed capital in cash. Training contributors were identified only in calibration; retrospective contributors are labeled stress diagnostics.</p>',
        table(HEADERS,[metric_row(LABELS[arm]+' | '+label+' ('+', '.join(row['removed'])+')',row['windows']['evaluation']) for arm,name in selected.items() for label,row in stresses[name].items()]),
        '<h2>Weakest ETF inspection</h2><p>Under the training-selected linear research challenger, rank risky held ETFs by lowest net invested-sleeve cumulative return proxy at 5 bp/next open. Cash/BIL/URTH and never-held ETFs are excluded. This is a capital-denominator proxy, not exact unitized TWR. No stop or intraday protection is present. Charts show original targets, adopted targets and actual holdings separately.</p>',
        table(['Period','ETF','Net invested-sleeve proxy','Contribution, NAV pp','Chart'],[[r['era'],r['symbol'],pct(r['invested_sleeve_return']),number(r['opening_nav_pp'],2),r['chart']] for r in weak])]
    for r in weak:
        opened=' open' if r['era']=='evaluation' else ''
        sections.append(f'<details{opened}><summary>{esc(r["era"])} — {esc(r["symbol"])}</summary><img src="{esc(r["chart"])}" alt="Dated weakest ETF price volume signals weights and trade inspection"><p><a href="weakest-{esc(r["era"])}.json">Exact states, fills and trade outcomes</a> · <a href="weakest-{esc(r["era"])}.csv">Daily CSV</a></p></details>')
    sections.extend(['<h2>Benchmarks and evidence limits</h2><p>Cash, BIL, global equities, every supported ETF buy-and-hold, a simple full-pool control and current SOTA are empirical context. SOTA has a different recipe and original universe, so its return is not a causal measure of these factors. All accounts retain their pre-evaluation holdings.</p>',
        table(HEADERS,[metric_row(name,controls[name]['windows']['evaluation']) for name in ('cash','BIL','URTH','current_SOTA')]),
        '<details><summary>All matched controls and individual ETF buy-and-hold</summary>'+table(HEADERS,[metric_row(name,row['windows']['evaluation']) for name,row in controls.items()])+'</details>',
        '<p>Audited price histories and qualified filings constrain what may enter a decision. They do not certify historical price dissemination or remove current-cohort survivorship. Static mandates are classification conventions; AGG/DBC/DBA use historically public, age-gated filings. Sparse commodity groups and correlated mixed exposures limit interpretation of group-level estimates.</p>',
        f'<p>Independent native accounting status: <strong>{esc(findings["validation"])}</strong>. Four bounded cases compare unchanged targets through standard application and native Windows engines. See the separate artifact checks for factor timing, ranks, selection and risk arithmetic.</p>',
        '<p>A separately sealed numerical refinement resolved an entropy-solver certificate failure before portfolio outcomes were calculated. It retained the original projected quotas, feasible support, objective and acceptance thresholds; previously successful solutions stayed unchanged. The original protocol, code, failure and score artifacts are preserved.</p>',
        '<p>Method references: <a href="https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library/det_mom_factor.html">French momentum construction</a> motivates excluding the latest month; stock results do not establish ETF alpha. <a href="https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.Ridge.html">Ridge objective</a> supplies the regularization convention; this study uses explicitly normalized weights.</p>',
        '<h2>Open the evidence</h2><p>'+ ' · '.join(f'<a href="{file}">{label}</a>' for file,label in [('protocol.json','Frozen protocol'),('selection.json','Training selection'),('latest-rank-table.csv','Latest group rank table'),('rank-leaderboard.csv','80-cell rank table'),('all-results.csv','All scenarios'),('findings.json','Findings'),('native-validation.json','Native validation'),('artifact-validation.json','Artifact validation'),('implementation-amendment-v2.json','Numerical amendment'),('prior-duration-context.json','Matched capped context'),('evidence-assessment.json','Evidence review')])+'</p>',
        '<footer>Finite research only. No registered strategy, recurring calculation, promotion or execution authority changed.</footer>'])
    css='''body{margin:0;background:#f5f7fa;color:#1e3042;font:16px/1.55 system-ui,Segoe UI,sans-serif}main{max-width:1160px;margin:auto;padding:42px 28px}h1{font-size:40px;line-height:1.16;max-width:900px}h2{margin-top:44px;font-size:25px}.eyebrow{color:#167a79;font-size:12px;letter-spacing:.1em;font-weight:700}.lead{font-size:21px;max-width:940px}.note{border-left:4px solid #b87934;padding:16px;background:#fff6e8}.scroll{overflow:auto;margin:16px 0;background:white;border:1px solid #dbe3eb;border-radius:7px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:10px 12px;border-bottom:1px solid #e2e8ed;text-align:right;white-space:nowrap}th{background:#e8eff5}th:first-child,td:first-child{text-align:left}img{display:block;width:100%;height:auto;margin:20px 0;background:white}details{background:#fff;padding:14px 18px;margin:16px 0;border:1px solid #dbe3eb;border-radius:8px;min-width:0}summary{cursor:pointer;font-weight:650}a{color:#126e8b;overflow-wrap:anywhere}footer{border-top:1px solid #ccd6df;margin-top:36px;padding-top:20px;font-size:13px;color:#5f7181}@media(max-width:600px){main{padding:22px 14px}h1{font-size:29px}.lead{font-size:18px}h2{font-size:22px}details{padding:12px 10px}}'''
    document='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Within-group momentum research</title><style>'+css+'</style></head><body><main>'+''.join(sections)+'</main></body></html>'
    (st.OUT/'index.html').write_text(document,encoding='utf8')


if __name__=='__main__':
    report()
