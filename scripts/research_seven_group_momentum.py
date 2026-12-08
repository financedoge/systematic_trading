"""Isolated within-group momentum research; real calculations require frozen pins.

The existing v2 allocator, parent inputs and saved unfiltered control are never
modified. Fit, score, target, selection and replay artifacts have separate seals.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
import sys
import time

import numpy as np

import research_macro_budget_duration_v2 as parent
import seven_group_momentum_portfolio as portfolio
from systematic_trading.live.trading_calendar import next_us_trading_day

ROOT=Path(__file__).resolve().parents[1]
STUDY='seven-group-momentum-20261203-v1'
OUT=ROOT/'research'/STUDY
WORK=ROOT/'var/research'/STUDY
IMPLEMENTATION_SEAL=OUT/'implementation-seal.json'
START='2020-01-02'
END='2026-11-30'
TIMINGS={name:dict(value) for name,value in parent.TIMINGS.items()}
SCENARIOS=tuple(parent.SCENARIOS)
TRAIN_SCENARIOS=tuple(parent.TRAIN_SCENARIOS)
RANK_RECIPES=('rank_r21','rank_r63','rank_r126','rank_skip12_1','rank_short_minus_long','rank_mean5')
LINEAR_RECIPES=('ridge_l001','ridge_l01','ridge_l1')
RECIPES=RANK_RECIPES+LINEAR_RECIPES
read,write,gzread,gzwrite,digest,clean,stats=(parent.read,parent.write,parent.gzread,parent.gzwrite,parent.digest,parent.clean,parent.stats)
result_audit=parent.result_audit
adoption_indices=parent.adoption_indices
_WORKER=None


def compile_surface():
    models={
        'unfiltered':dict(kind='saved_control',parent_model='seven_sleeves',family='control',score=None,width=None),
        'score_available':dict(kind='availability_control',family='control',score=None,width=None)}
    for recipe in RECIPES:
        for width in portfolio.WIDTHS:
            models[recipe+'_'+width]=dict(kind='selected',family='rank' if recipe in RANK_RECIPES else 'linear',score=recipe,width=width)
    cells={name+'__'+timing:dict(model=name,timing=timing) for name in models for timing in TIMINGS}
    return dict(models=models,cells=cells,timings=TIMINGS,
        calibration_cases=len(cells)*len(TRAIN_SCENARIOS),evaluation_cases=len(cells)*len(SCENARIOS),
        paired_duration=dict(cap=.02,cases=18,policies='three training-selected headlines, same original adoption indices'),
        duration_threshold_search=False)


SURFACE=compile_surface()
MODELS=ARMS=tuple(SURFACE['models'])


def verify_inputs():
    pins=read(OUT/'active-input-pins.json')
    if pins['study']!=STUDY:
        raise ValueError('Wrong active study pin')
    for key in ('verified_files','source_pins'):
        for path,expected in pins[key].items():
            if digest(ROOT/path)!=expected:
                raise ValueError('Pinned parent input/source changed: '+path)
    price_root=Path(pins['price_pin']['root'])
    for path,expected in pins['shared_price_histories'].items():
        if digest(price_root/path)!=expected:
            raise ValueError('Published audited price history changed: '+path)
    import prepare_seven_group_momentum as prepared
    prepared.verify()
    return pins


def prepare():
    pins=verify_inputs()
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Preparation cannot rewrite a frozen study')
    write(OUT/'input-receipt.json',dict(prepared_at=datetime.now(UTC).isoformat(),
        active_input_pins_sha256=digest(OUT/'active-input-pins.json'),
        model_input_receipt_sha256=digest(OUT/'model-input-receipt.json'),
        selector_contract=portfolio.CONTRACT,reused_cadence=parent.CADENCE_CONTRACT,
        parent_price_pin=pins['price_pin'],surface=SURFACE,
        new_fits=False,new_targets=False,new_portfolio_outcomes=False,
        runtime_mutation=False,duplicated_inputs=False))
    print('Pinned extended model inputs and exact replay inputs verified; no fits, targets or outcomes.',flush=True)


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Never replace a frozen protocol')
    pins=verify_inputs()
    import seven_group_momentum_models as models
    document=ROOT/'docs/seven-group-momentum-research-20261203.md'
    write(OUT/'protocol.json',dict(schema_version=1,study=STUDY,frozen_at=datetime.now(UTC).isoformat(),
        hypothesis_document=str(document.relative_to(ROOT)),hypothesis_document_sha256=digest(document),
        active_input_pins_sha256=digest(OUT/'active-input-pins.json'),input_receipt_sha256=digest(OUT/'input-receipt.json'),
        model_input_receipt_sha256=digest(OUT/'model-input-receipt.json'),
        price_pin=pins['price_pin'],initial_cash_usd=1_000_000,
        start=START,end=END,calibration=[START,'2022-12-31'],evaluation=['2023-01-03',END],
        models=SURFACE['models'],cells=SURFACE['cells'],timings=TIMINGS,
        scenarios=SCENARIOS,calibration_scenarios=TRAIN_SCENARIOS,
        score_recipes=RECIPES,model_contract=models.CONTRACT,selector=portfolio.CONTRACT,
        test_sources={str(p.relative_to(ROOT)):digest(p) for p in
            [ROOT/'tests'/name for name in ('test_seven_group_momentum_models.py','test_seven_group_momentum_portfolio.py',
             'test_seven_group_momentum_driver.py','test_prepare_seven_group_momentum.py')]},
        cadence=parent.CADENCE_CONTRACT,paired_duration=SURFACE['paired_duration'],
        selection=dict(families=['rank','linear'],comparator='score_available at identical timing',
            primary_sharpe_increment=.05,cagr_sacrifice=.005,max_drawdown_increase=.02,
            stress_scenarios=['10-0','5-1'],stress_sharpe='strict improvement',
            order='Highest primary Sharpe, then lowest primary turnover, then lexical cell identifier',
            no_eligible='Retain raw highest-Sharpe challenger, explicitly unqualified; operational choice remains baseline',
            headline=['unfiltered monthly','training-selected rank challenger','training-selected linear challenger']),
        common_readiness='Admission AND qualified positive group exposure AND all five finite features; identical for every recipe; ridge fallback explicit',
        availability_control='Union of common-ready groups; exact saved baseline copied when same eligible whole-ETF set; otherwise same parent allocator',
        reuse_reviews=pins['reuse_reviews'],limitations=pins['limitations'],
        promotion_eligible=False,runtime_mutation=False))
    print('Frozen80cells,240calibration,480evaluation and18paired-duration diagnostic cases.',flush=True)


def seal():
    if (OUT/'implementation-seal.json').exists():
        raise FileExistsError('Never replace source seal')
    verify_protocol()
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    import scipy
    names=('research_seven_group_momentum.py','seven_group_momentum_portfolio.py',
        'seven_group_momentum_models.py','prepare_seven_group_momentum.py',
        'macro_budget_duration_core_v2.py','research_macro_budget_duration_v2.py',
        'macro_weather_portfolio.py','research_macro_weather.py','run_range_breakout.py')
    write(OUT/'implementation-seal.json',dict(sealed_at=datetime.now(UTC).isoformat(),
        protocol_sha256=digest(OUT/'protocol.json'),
        sources={str((ROOT/'scripts'/name).relative_to(ROOT)):digest(ROOT/'scripts'/name) for name in names},
        runtime_sources=calculation_code_hashes(),
        numerical_environment=dict(python=sys.version,numpy=np.__version__,scipy=scipy.__version__)))


def verify_protocol():
    protocol=read(OUT/'protocol.json')
    if (protocol['study']!=STUDY or protocol['active_input_pins_sha256']!=digest(OUT/'active-input-pins.json')
        or protocol['input_receipt_sha256']!=digest(OUT/'input-receipt.json')
        or protocol['model_input_receipt_sha256']!=digest(OUT/'model-input-receipt.json')
        or protocol['hypothesis_document_sha256']!=digest(ROOT/protocol['hypothesis_document'])):
        raise ValueError('Frozen study/input/document lineage changed')
    for path,expected in protocol['test_sources'].items():
        if digest(ROOT/path)!=expected:
            raise ValueError('Frozen synthetic test source changed: '+path)
    verify_inputs()
    return protocol


def verify():
    protocol=verify_protocol();source_seal=read(OUT/'implementation-seal.json')
    if source_seal['protocol_sha256']!=digest(OUT/'protocol.json'):
        raise ValueError('Frozen source/protocol mismatch')
    for path,expected in source_seal['sources'].items():
        if digest(ROOT/path)!=expected:
            raise ValueError('Frozen source changed: '+path)
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    import scipy
    if source_seal['runtime_sources']!=calculation_code_hashes():
        raise ValueError('Runtime source changed')
    if source_seal['numerical_environment']!=dict(python=sys.version,numpy=np.__version__,scipy=scipy.__version__):
        raise ValueError('Numerical environment changed')
    return protocol


def covariance_returns(close,index):
    prices=np.asarray(close,dtype=float)
    if prices.ndim!=2 or not 63<=index<len(prices):
        raise ValueError('Completed close with63-return warmup required')
    window=prices[index-63:index+1]
    with np.errstate(invalid='ignore',divide='ignore'):
        return window[1:]/window[:-1]-1


def validate_common_scores(scores,ready):
    common=np.asarray(ready,dtype=bool)
    if set(scores)!=set(RECIPES):
        raise ValueError('Every fixed score recipe is required')
    for name,values in scores.items():
        values=np.asarray(values,dtype=float)
        if values.shape!=common.shape or not np.array_equal(np.isfinite(values),common):
            raise ValueError('Recipe readiness differs from the explicit common gate: '+name)


def _target_risk(target,returns,A,eligible):
    indices=np.flatnonzero(eligible)
    cov=portfolio.parent_core.covariance(returns[:,indices]) if len(indices) else np.zeros((0,0))
    rc=portfolio.parent_core.risk_contributions(target[indices],cov) if len(indices) else np.array([])
    return dict(achieved_group_risk=A[indices].T@rc,annualized_variance=float(target[indices]@cov@target[indices]),
        gross=float(target.sum()),cash=float(1-target.sum()))


def build_target_row(symbols,exposures,admitted,mapping_ready,returns,scores,ready,saved_control,*,projection_cache=None):
    validate_common_scores(scores,ready)
    A=np.asarray(exposures,dtype=float)
    eligible=np.asarray(admitted,dtype=bool)&np.asarray(mapping_ready,dtype=bool)&np.array([s not in ('BIL','URTH') for s in symbols])
    common=np.asarray(ready,dtype=bool)
    if np.any(common & ~(eligible[:,None] & (A>0))):
        raise ValueError('Common score gate contradicts dated admission/mapping/group membership')
    available=common.any(axis=1)
    original=portfolio.original_unfiltered_target(saved_control)
    if np.any(original[~eligible]>1e-12):
        raise ValueError('Saved baseline conflicts with common replay admission/mapping')
    targets={'unfiltered':original};audit={'unfiltered':dict(kind='exact_saved_control',**_target_risk(original,returns,A,eligible))}
    if np.array_equal(available,eligible):
        targets['score_available']=original.copy()
        audit['score_available']=dict(audit['unfiltered'],exact_control_copy=True,available_indices=np.flatnonzero(available))
    else:
        targets['score_available'],diagnostics=portfolio.allocate_selected(returns,A,available,projection_cache=projection_cache)
        audit['score_available']=dict(diagnostics,exact_control_copy=False,available_indices=np.flatnonzero(available))
    for model,spec in SURFACE['models'].items():
        if spec['kind']!='selected':
            continue
        selected,selection=portfolio.select_union(symbols,A,scores[spec['score']],common,admitted,mapping_ready,width=spec['width'])
        weights,allocation=portfolio.allocate_selected(returns,A,selected,projection_cache=projection_cache)
        targets[model]=weights
        audit[model]=dict(allocation,selection=selection,score_recipe=spec['score'])
    return targets,audit


def compact_audit(details):
    out={k:v for k,v in details.items() if k not in ('covariance','full_target','selected_exposures','weights_before_cap')}
    if 'selection' in out:
        selection=out['selection']
        out['selection']={k:selection[k] for k in ('width','selected_symbols','available_groups_before','available_groups_after',
            'groups_lost_after_selection','carried_lost_group_exposures','carried_unready_group_exposures')}
        out['selection']['groups']={g:{k:v for k,v in row.items() if k!='score_values'} for g,row in selection['groups'].items()}
        out['selection']['union_carry']=[row for row in selection['assets'] if row['selected']]
    return out


def score_stage():
    verify()
    if (OUT/'score-receipt.json').exists():
        verify_scores();return
    import prepare_seven_group_momentum as prepared
    import seven_group_momentum_models as models
    panel,_=prepared.load_model_inputs()
    result=models.prepare_scores(panel,input_identity=dict(model_receipt_sha256=digest(OUT/'model-input-receipt.json'),active_pins_sha256=digest(OUT/'active-input-pins.json')))
    validate_common_scores(result['scores'],result['ready'])
    if not np.array_equal(result['days'],panel['days']) or not np.array_equal(result['symbols'],panel['symbols']):
        raise ValueError('Scores changed model panel identity')
    WORK.mkdir(parents=True,exist_ok=True)
    arrays=dict(days=result['days'],symbols=result['symbols'],ready=result['ready'],parent_row_index=panel['parent_row_index'],**result['scores'])
    for key in ('features','feature_ready','feature_names'):
        if key in result:
            arrays[key]=result[key]
    arrays.update({'ready_'+name:values for name,values in result['ridge_ready'].items()})
    np.savez_compressed(WORK/'scores.npz',**arrays)
    gzwrite(WORK/'model-audit.json.gz',{key:value for key,value in result.items() if key not in ('scores','ready','days','symbols','features','feature_ready','feature_names','ridge_ready')})
    verify()
    write(OUT/'score-receipt.json',dict(completed_at=datetime.now(UTC).isoformat(),
        implementation_seal_sha256=digest(OUT/'implementation-seal.json'),
        artifacts={str(p.relative_to(ROOT)):digest(p) for p in (WORK/'scores.npz',WORK/'model-audit.json.gz')},
        recipes=RECIPES,common_readiness=True,real_portfolio_targets=False,portfolio_outcomes=False))
    print('Causal score/model artifacts sealed; no portfolio targets or outcomes.',flush=True)


def verify_scores():
    verify();receipt=read(OUT/'score-receipt.json')
    if receipt['implementation_seal_sha256']!=digest(OUT/'implementation-seal.json'):
        raise ValueError('Score source seal differs')
    for path,expected in receipt['artifacts'].items():
        if digest(ROOT/path)!=expected:
            raise ValueError('Score artifact changed: '+path)
    return receipt


def targets():
    verify_scores()
    if (OUT/'target-receipt.json').exists():
        verify_targets();return
    a=dict(np.load(parent.parent.WORK/'inputs.npz',allow_pickle=False))
    inputs=dict(np.load(parent.WORK/'qualified-inputs.npz',allow_pickle=False))
    saved=np.load(parent.WORK/'targets.npz',allow_pickle=False)['seven_sleeves']
    signal=dict(np.load(WORK/'scores.npz',allow_pickle=False))
    if not np.array_equal(a['symbols'],signal['symbols']):
        raise ValueError('Model/replay symbol identity differs')
    score_indices=np.flatnonzero(signal['parent_row_index']>=0)
    if not np.array_equal(signal['parent_row_index'][score_indices],np.arange(len(a['days']))):
        raise ValueError('Model publication parent-row alignment changed')
    if not np.array_equal(signal['days'][score_indices],a['days']):
        raise ValueError('Model/replay date identity differs')
    tapes={model:np.zeros(a['close'].shape) for model in MODELS};tapes['unfiltered'][:]=saved
    audit=[];cache=portfolio.ProjectionCache();started=time.perf_counter()
    symbols=a['symbols'].tolist();days=a['days'].tolist()
    for index,day in enumerate(days):
        nextday=days[index+1] if index+1<len(days) else str(next_us_trading_day(date.fromisoformat(day)))
        row=dict(index=index,known_through=day,signal_session=nextday,score_index=int(score_indices[index]),models={})
        if nextday>=START:
            s=int(score_indices[index]);snapshot={name:signal[name][s] for name in RECIPES}
            weights,details=build_target_row(symbols,inputs['exposures'][index],a['admitted_at_close'][index],
                inputs['mapping_ready'][index],covariance_returns(a['close'],index),snapshot,signal['ready'][s],saved[index],projection_cache=cache)
            for model in MODELS:
                tapes[model][index]=weights[model]
                row['models'][model]=dict(compact_audit(details[model]),target=weights[model])
        audit.append(row)
    for model,values in tapes.items():
        if (not np.isfinite(values).all() or np.any(values<0) or np.max(values)>.45+1e-12
            or np.any(values.sum(axis=1)>.98+1e-12) or np.any(values[~a['admitted_at_close']]>1e-12)
            or np.any(values[:,symbols.index('BIL')]>0)):
            raise ValueError('Target/admission/cap invariant failed: '+model)
    if not np.array_equal(tapes['unfiltered'],saved):
        raise ValueError('Exact saved unfiltered control changed')
    np.savez_compressed(WORK/'targets.npz',**tapes);gzwrite(WORK/'target-audit.json.gz',audit)
    verify_scores()
    write(OUT/'target-receipt.json',dict(completed_at=datetime.now(UTC).isoformat(),
        implementation_seal_sha256=digest(OUT/'implementation-seal.json'),score_receipt_sha256=digest(OUT/'score-receipt.json'),
        artifacts={str(p.relative_to(ROOT)):digest(p) for p in (WORK/'targets.npz',WORK/'target-audit.json.gz')},
        models=MODELS,decisions=len(days),symbols=len(symbols),exact_unfiltered_target=True,
        cache=dict(hits=cache.hits,misses=cache.misses,entries=len(cache.entries)),elapsed_seconds=time.perf_counter()-started,
        portfolio_outcomes=False))
    print('20causal target tapes sealed; no portfolio outcomes.',flush=True)


def verify_targets():
    verify_scores();receipt=read(OUT/'target-receipt.json')
    if (receipt['implementation_seal_sha256']!=digest(OUT/'implementation-seal.json')
        or receipt['score_receipt_sha256']!=digest(OUT/'score-receipt.json')):
        raise ValueError('Target lineage changed')
    for path,expected in receipt['artifacts'].items():
        if digest(ROOT/path)!=expected:
            raise ValueError('Target artifact changed: '+path)
    return receipt


def initialize(until=None):
    global _WORKER
    from run_range_breakout import Replay
    a=dict(np.load(parent.parent.WORK/'inputs.npz',allow_pickle=False))
    tapes=dict(np.load(WORK/'targets.npz',allow_pickle=False))
    if until:
        n=int(np.searchsorted(a['days'],until,side='right'))
        a={k:v[:n] if k!='symbols' and len(v)==len(a['days']) else v for k,v in a.items()}
        tapes={k:v[:n] for k,v in tapes.items()}
    replay=Replay(a,read(parent.parent.WORK/'recipe.json'),START)
    _WORKER=a,tapes,replay


def replay_case(name,cost,delay,*,override_tape=None,adoption_override=None,removed=()):
    a,tapes,replay=_WORKER
    model,timing=name.split('__')
    original=np.column_stack([tapes[model],np.zeros(len(a['days']))])
    indices,events=adoption_indices(original,a['days'].tolist(),START,timing) if adoption_override is None else adoption_override
    weights=original.copy() if override_tape is None else np.column_stack([override_tape,np.zeros(len(a['days']))])
    for symbol in removed:
        weights[:,a['symbols'].tolist().index(symbol)]=0
    compact,economic,count=replay.run(weights,indices,cost,delay,detailed=True)
    result=result_audit(compact,economic,weights,indices,events,replay,delay)
    result.update(arm=model,model=model,timing=timing,cost=cost,delay=delay,initial_cash=1_000_000,
        removed=list(removed),fixed_original_adoption_dates=bool(removed or override_tape is not None))
    return result,count


def baseline():
    verify_targets();initialize()
    result,_=replay_case('unfiltered__monthly',5,0)
    previous=read(parent.OUT/'grid-results.json')['seven_sleeves__monthly']['5-0']
    if digest(ROOT/previous['path'])!=previous['sha256']:
        raise ValueError('Baseline oracle changed')
    from validate_sota_budget import equal_account
    comparison=equal_account(result,gzread(ROOT/previous['path'])['economic'])
    write(OUT/'baseline-validation.json',dict(status='passed',completed_at=datetime.now(UTC).isoformat(),
        comparison=comparison,parent_result=previous,implementation_seal_sha256=digest(OUT/'implementation-seal.json')))
    print('Exact saved seven-group monthly baseline passed.',flush=True)


def job(task):
    name,cost,delay,stage=task
    result,count=replay_case(name,cost,delay)
    file=WORK/('calibration' if stage=='calibration' else 'grid')/f'{name}__c{cost}d{delay}.json.gz'
    gzwrite(file,dict(paths=result['paths']) if stage=='calibration' else result)
    end=result['paths'][-1]['date']
    windows=dict(calibration=(START,'2022-12-31'),**{str(y):(f'{y}-01-01',f'{y}-12-31') for y in range(2020,2023)})
    if stage=='evaluation':
        windows.update(evaluation=('2023-01-03',end),early=('2023-01-03','2024-12-31'),later=('2025-01-01',end),
            **{str(y):(f'{y}-01-01',min(end,f'{y}-12-31')) for y in range(2023,2027)})
    return name,f'{cost}-{delay}',dict(path=str(file.relative_to(ROOT)),sha256=digest(file),fills=count,
        adoptions=len(result['adoptions']),pending=len(result['pending']),windows={k:stats(result,*b) for k,b in windows.items()})


def _guard(candidate,control,increment):
    return (candidate['sharpe']>=control['sharpe']+increment
        and candidate['cagr']>=control['cagr']-.005
        and candidate['max_drawdown']<=control['max_drawdown']+.02)


def select_family(surface,family):
    names=[name for name in surface if SURFACE['models'][name.split('__')[0]]['family']==family]
    if not names:
        raise ValueError('Missing family calibration cases')
    def ordering(name):
        row=surface[name]['5-0']['windows']['calibration']
        return (-row['sharpe'],row['annual_turnover'],name)
    eligible=[];audit={}
    for name in names:
        _,timing=name.split('__');control=surface['score_available__'+timing]
        rows=surface[name]
        primary=_guard(rows['5-0']['windows']['calibration'],control['5-0']['windows']['calibration'],.05)
        stress=all(_guard(rows[key]['windows']['calibration'],control[key]['windows']['calibration'],0)
            and rows[key]['windows']['calibration']['sharpe']>control[key]['windows']['calibration']['sharpe'] for key in ('10-0','5-1'))
        audit[name]=dict(primary_guard=primary,stress_guards=stress,control='score_available__'+timing)
        if primary and stress:
            eligible.append(name)
    raw_best=min(names,key=ordering)
    chosen=min(eligible,key=ordering) if eligible else raw_best
    return dict(selected=chosen,raw_best_training=raw_best,eligible=sorted(eligible,key=ordering),
        eligible_for_incremental_claim=bool(eligible),operational_decision='retain baseline',comparisons=audit)


def run_grid(stage,workers):
    protocol=verify();verify_targets()
    proof=read(OUT/'baseline-validation.json')
    if proof['status']!='passed' or proof['implementation_seal_sha256']!=digest(OUT/'implementation-seal.json'):
        raise ValueError('Exact baseline must pass first')
    destination=OUT/('calibration.json' if stage=='calibration' else 'grid-results.json')
    surface=read(destination) if destination.exists() else {}
    if stage=='calibration' and (OUT/'selection.json').exists():
        raise FileExistsError('Training selection already sealed')
    if stage=='evaluation':
        selection=read(OUT/'selection.json')
        if selection['calibration_sha256']!=digest(OUT/'calibration.json') or selection['protocol_sha256']!=digest(OUT/'protocol.json'):
            raise ValueError('Selection lineage changed')
    scenarios=TRAIN_SCENARIOS if stage=='calibration' else SCENARIOS
    tasks=[]
    for name in protocol['cells']:
        for cost,delay in scenarios:
            old=surface.get(name,{}).get(f'{cost}-{delay}')
            if old:
                if digest(ROOT/old['path'])!=old['sha256']:
                    raise ValueError('Saved scenario changed')
            else:
                tasks.append((name,cost,delay,stage))
    with ProcessPoolExecutor(max_workers=workers,initializer=initialize,initargs=('2022-12-31' if stage=='calibration' else None,)) as pool:
        for i,(name,scenario,row) in enumerate(pool.map(job,tasks),1):
            surface.setdefault(name,{})[scenario]=row;write(destination,surface)
            print(stage,i,'/',len(tasks),name,scenario,flush=True)
    verify()
    if stage=='calibration':
        families={family:select_family(surface,family) for family in ('rank','linear')}
        write(OUT/'selection.json',dict(selected_at=datetime.now(UTC).isoformat(),
            protocol_sha256=digest(OUT/'protocol.json'),calibration_sha256=digest(destination),
            families=families,arms=dict(baseline=dict(selected='unfiltered__monthly',eligible_for_incremental_claim=False),**families),
            headline=['unfiltered__monthly',families['rank']['selected'],families['linear']['selected']],
            weakest_policy=families['linear']['selected'],operational_decision='retain incumbent; research candidates only'))
        print('Training family/recipe/width/timing selections sealed, including raw-best challengers.',flush=True)


def paired_duration():
    verify_targets();selection=read(OUT/'selection.json')
    if selection['calibration_sha256']!=digest(OUT/'calibration.json') or selection['protocol_sha256']!=digest(OUT/'protocol.json'):
        raise ValueError('Selection lineage changed')
    initialize();a,tapes,_=_WORKER
    inputs=dict(np.load(parent.WORK/'qualified-inputs.npz',allow_pickle=False));surface={}
    for name in selection['headline']:
        model,timing=name.split('__');base=tapes[model]
        adjusted=np.zeros_like(base);norms=[]
        for i,row in enumerate(base):
            adjusted[i],audit=portfolio.parent_core.duration_overlay(row,inputs['bond_mask'],inputs['duration_norm'][i],inputs['duration_ready'][i],cap=.02)
            norms.append({key:audit[key] for key in ('stress100bp_norm_before','stress100bp_norm_after','missing_duration_cash','cap_cash','scaling')})
        adoption=adoption_indices(np.column_stack([base,np.zeros(len(base))]),a['days'].tolist(),START,timing)
        for cost,delay in SCENARIOS:
            result,count=replay_case(name,cost,delay,override_tape=adjusted,adoption_override=adoption)
            file=WORK/'duration'/f'{name}__c{cost}d{delay}.json.gz';gzwrite(file,result)
            surface.setdefault(name,{})[f'{cost}-{delay}']=dict(path=str(file.relative_to(ROOT)),sha256=digest(file),fills=count,
                evaluation=stats(result,'2023-01-03',END),same_original_adoption_dates=True)
        gzwrite(WORK/'duration'/(name+'-target-diagnostics.json.gz'),norms)
    write(OUT/'paired-duration.json',dict(completed_at=datetime.now(UTC).isoformat(),selection_sha256=digest(OUT/'selection.json'),
        cap=.02,threshold_selected=False,adoption_dates='Uncapped selected policy preserved',results=surface))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('prepare','verify-inputs','freeze','seal','verify','scores','targets','baseline','calibration','evaluation','duration'))
    parser.add_argument('--workers',type=int,default=2)
    args=parser.parse_args()
    if args.stage in ('calibration','evaluation'):
        run_grid(args.stage,args.workers)
    else:
        {'prepare':prepare,'verify-inputs':verify_inputs,'freeze':freeze,'seal':seal,'verify':verify,
         'scores':score_stage,'targets':targets,'baseline':baseline,'duration':paired_duration}[args.stage]()
