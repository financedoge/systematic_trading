"""Versioned numerical amendment; original study/score/source seals remain intact."""
from __future__ import annotations
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
import time
import numpy as np
import research_seven_group_momentum as original
import seven_group_momentum_portfolio_v2 as portfolio
from systematic_trading.live.trading_calendar import next_us_trading_day

ROOT, OUT, WORK, STUDY = original.ROOT, original.OUT, original.WORK, original.STUDY
START, END, TIMINGS, SCENARIOS, TRAIN_SCENARIOS = original.START, original.END, original.TIMINGS, original.SCENARIOS, original.TRAIN_SCENARIOS
SURFACE, MODELS, ARMS, RECIPES = original.SURFACE, original.MODELS, original.ARMS, original.RECIPES
RANK_RECIPES, LINEAR_RECIPES = original.RANK_RECIPES, original.LINEAR_RECIPES
read, write, gzread, gzwrite, digest, clean, stats = original.read, original.write, original.gzread, original.gzwrite, original.digest, original.clean, original.stats
parent = original.parent
IMPLEMENTATION_SEAL = OUT/'implementation-seal-v2.json'
AMENDMENT = OUT/'implementation-amendment-v2.json'
verify_inputs, verify_protocol, verify_scores = original.verify_inputs, original.verify_protocol, original.verify_scores
validate_common_scores, _target_risk = original.validate_common_scores, original._target_risk
covariance_returns, compact_audit = original.covariance_returns, original.compact_audit
select_family, result_audit, adoption_indices = original.select_family, original.result_audit, original.adoption_indices
compile_surface = original.compile_surface
job = original.job
_WORKER = None


def amend():
    original.verify_scores()
    if AMENDMENT.exists():
        raise FileExistsError('Never replace the recorded implementation amendment')
    if any((OUT/name).exists() for name in ('target-receipt.json', 'baseline-validation.json', 'calibration.json', 'grid-results.json', 'selection.json')):
        raise ValueError('Numerical amendment is only allowed before targets/outcomes')
    validation = read(OUT/'independent-entropy-validation.json')
    if validation['status'] != 'passed':
        raise ValueError('Independent entropy regression review must pass first')
    for path, expected in validation['sources'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Independently reviewed numerical source changed: '+path)
    sources = [ROOT/'scripts'/name for name in ('seven_group_momentum_projection_v2.py',
        'seven_group_momentum_portfolio_v2.py', 'research_seven_group_momentum_v2.py')]
    evidence = [OUT/'projection-failure.json', WORK/'diagnostics/projection-failure.npz',
        OUT/'independent-entropy-validation.json', ROOT/'scripts/validate_seven_group_entropy.py',
        ROOT/'scripts/diagnose_seven_group_projection.py']
    tests = [ROOT/'tests/test_seven_group_momentum_numerics_v2.py', ROOT/'tests/test_seven_group_entropy_review.py']
    write(AMENDMENT, dict(recorded_at=datetime.now(UTC).isoformat(), study=STUDY,
        protocol_sha256=digest(OUT/'protocol.json'), original_implementation_seal_sha256=digest(original.IMPLEMENTATION_SEAL),
        original_score_receipt_sha256=digest(OUT/'score-receipt.json'),
        replacement_sources={str(p.relative_to(ROOT)):digest(p) for p in sources},
        failure_evidence={str(p.relative_to(ROOT)):digest(p) for p in evidence},
        test_sources={str(p.relative_to(ROOT)):digest(p) for p in tests},
        numerical_contract=portfolio.projection.CONTRACT,
        reason='Original SLSQP objective termination left stationarity marginally above the unchanged KKT limit.',
        invariants=['Original protocol and source seals remain valid', 'Original score/model artifacts reused without refitting',
            'Original successful entropy solutions remain bitwise unchanged', 'Same projected group vector and feasible profile support',
            'Same maximum-entropy objective and all original acceptance certificates', 'Same selection recipes, widths, readiness, cadences, caps and outcome guards'],
        targets_written_before_amendment=False, portfolio_outcomes=False, runtime_mutation=False))
    print('Numerical-only amendment recorded before targets or portfolio outcomes.', flush=True)


def verify_amendment():
    original.verify_scores()
    amendment = read(AMENDMENT)
    if (amendment['protocol_sha256'] != digest(OUT/'protocol.json')
        or amendment['original_implementation_seal_sha256'] != digest(original.IMPLEMENTATION_SEAL)
        or amendment['original_score_receipt_sha256'] != digest(OUT/'score-receipt.json')):
        raise ValueError('Original protocol/source/score lineage changed')
    for group in ('replacement_sources', 'failure_evidence', 'test_sources'):
        for path, expected in amendment[group].items():
            if digest(ROOT/path) != expected:
                raise ValueError('Amendment evidence/source changed: '+path)
    return amendment


def seal():
    if IMPLEMENTATION_SEAL.exists():
        raise FileExistsError('Never replace the versioned source seal')
    amendment = verify_amendment()
    old = read(original.IMPLEMENTATION_SEAL)
    write(IMPLEMENTATION_SEAL, dict(sealed_at=datetime.now(UTC).isoformat(),
        protocol_sha256=digest(OUT/'protocol.json'), amendment_sha256=digest(AMENDMENT),
        original_implementation_seal_sha256=digest(original.IMPLEMENTATION_SEAL),
        original_score_receipt_sha256=digest(OUT/'score-receipt.json'),
        sources={**old['sources'], **amendment['replacement_sources']},
        runtime_sources=old['runtime_sources'], numerical_environment=old['numerical_environment']))
    print('Versioned implementation seal recorded; original seal preserved.', flush=True)


def verify():
    verify_amendment()
    receipt = read(IMPLEMENTATION_SEAL)
    if (receipt['amendment_sha256'] != digest(AMENDMENT)
        or receipt['protocol_sha256'] != digest(OUT/'protocol.json')
        or receipt['original_implementation_seal_sha256'] != digest(original.IMPLEMENTATION_SEAL)
        or receipt['original_score_receipt_sha256'] != digest(OUT/'score-receipt.json')):
        raise ValueError('Versioned implementation lineage changed')
    for path, expected in receipt['sources'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Versioned source changed: '+path)
    return read(OUT/'protocol.json')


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



def targets():
    verify();verify_scores()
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
        if index % 100 == 0:
            print(dict(day=day,cache_hits=cache.hits,cache_misses=cache.misses,polished_geometries=cache.polished_geometries),flush=True)
    for model,values in tapes.items():
        if (not np.isfinite(values).all() or np.any(values<0) or np.max(values)>.45+1e-12
            or np.any(values.sum(axis=1)>.98+1e-12) or np.any(values[~a['admitted_at_close']]>1e-12)
            or np.any(values[:,symbols.index('BIL')]>0)):
            raise ValueError('Target/admission/cap invariant failed: '+model)
    if not np.array_equal(tapes['unfiltered'],saved):
        raise ValueError('Exact saved unfiltered control changed')
    np.savez_compressed(WORK/'targets.npz',**tapes);gzwrite(WORK/'target-audit.json.gz',audit)
    verify();verify_scores()
    write(OUT/'target-receipt.json',dict(completed_at=datetime.now(UTC).isoformat(),
        implementation_seal_sha256=digest(IMPLEMENTATION_SEAL),score_receipt_sha256=digest(OUT/'score-receipt.json'),
        artifacts={str(p.relative_to(ROOT)):digest(p) for p in (WORK/'targets.npz',WORK/'target-audit.json.gz')},
        models=MODELS,decisions=len(days),symbols=len(symbols),exact_unfiltered_target=True,
        cache=dict(hits=cache.hits,misses=cache.misses,entries=len(cache.entries),polished_geometries=cache.polished_geometries),elapsed_seconds=time.perf_counter()-started,
        portfolio_outcomes=False))
    print('20causal target tapes sealed; no portfolio outcomes.',flush=True)



def verify_targets():
    verify();verify_scores();receipt=read(OUT/'target-receipt.json')
    if (receipt['implementation_seal_sha256']!=digest(IMPLEMENTATION_SEAL)
        or receipt['score_receipt_sha256']!=digest(OUT/'score-receipt.json')):
        raise ValueError('Target lineage changed')
    for path,expected in receipt['artifacts'].items():
        if digest(ROOT/path)!=expected:
            raise ValueError('Target artifact changed: '+path)
    return receipt



def initialize(until=None):
    global _WORKER
    original.initialize(until)
    _WORKER = original._WORKER


def replay_case(name, cost, delay, *, override_tape=None, adoption_override=None, removed=()):
    return original.replay_case(name, cost, delay, override_tape=override_tape,
        adoption_override=adoption_override, removed=removed)




def baseline():
    verify_targets();initialize()
    result,_=replay_case('unfiltered__monthly',5,0)
    previous=read(parent.OUT/'grid-results.json')['seven_sleeves__monthly']['5-0']
    if digest(ROOT/previous['path'])!=previous['sha256']:
        raise ValueError('Baseline oracle changed')
    from validate_sota_budget import equal_account
    comparison=equal_account(result,gzread(ROOT/previous['path'])['economic'])
    write(OUT/'baseline-validation.json',dict(status='passed',completed_at=datetime.now(UTC).isoformat(),
        comparison=comparison,parent_result=previous,implementation_seal_sha256=digest(IMPLEMENTATION_SEAL)))
    print('Exact saved seven-group monthly baseline passed.',flush=True)



def run_grid(stage,workers):
    protocol=verify();verify_targets()
    proof=read(OUT/'baseline-validation.json')
    if proof['status']!='passed' or proof['implementation_seal_sha256']!=digest(IMPLEMENTATION_SEAL):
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('amend','seal','verify','scores','targets','baseline','calibration','evaluation','duration'))
    parser.add_argument('--workers', type=int, default=2)
    args = parser.parse_args()
    if args.stage in ('calibration','evaluation'):
        run_grid(args.stage,args.workers)
    else:
        {'amend':amend,'seal':seal,'verify':verify,'scores':verify_scores,
         'targets':targets,'baseline':baseline,'duration':paired_duration}[args.stage]()
