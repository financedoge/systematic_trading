"""Independent read-only identities for the frozen within-group momentum study.

This checker does not import the signal/model provider or solve a fitted model.
It reconstructs causal features and training rows, then checks saved coefficients
against their normal equations and saved selections against literal score order.
"""
from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
from hashlib import sha256
import importlib
from pathlib import Path
import json

import numpy as np
from scipy.stats import rankdata

from systematic_trading.live.trading_calendar import next_us_trading_day

GROUPS=('rate','credit','equity','precious_metals_inflation_linked',
        'industrial_commodities','energy_commodities','food_commodities')
FACTORS=('r21','r63','r126','skip12_1','short_minus_long')
RANKS=tuple('rank_'+name for name in FACTORS)+('rank_mean5',)
LAMBDAS={'ridge_l001':.001,'ridge_l01':.01,'ridge_l1':.1}
RECIPES=RANKS+tuple(LAMBDAS)


def _same(actual,expected,*,atol=1e-12):
    np.testing.assert_allclose(actual,expected,atol=atol,rtol=0,equal_nan=True)


def _month(day):
    value=date.fromisoformat(str(day))
    return value.year*12+value.month-1


def _origins(days):
    following=list(days[1:])+[str(next_us_trading_day(date.fromisoformat(str(days[-1]))))]
    return [i for i,(left,right) in enumerate(zip(days,following,strict=True)) if str(left)[:7]!=str(right)[:7]]


def reference_features(panel):
    """Independent endpoint formula, internal-window validity and SciPy tie ranks."""
    close=np.asarray(panel['close'],float)
    n,s=close.shape
    raw=np.full((n,s,5),np.nan)
    raw_ready=np.zeros(raw.shape,bool)
    for t in range(n):
        for k,lag in enumerate((21,63,126,252,252)):
            if t<lag:
                continue
            history=close[t-lag:t+1]
            valid=np.all(np.isfinite(history)&(history>0),axis=0)
            if k<3:
                raw[t,valid,k]=close[t,valid]/close[t-lag,valid]-1
            elif k==3:
                raw[t,valid,k]=close[t-21,valid]/close[t-252,valid]-1
            else:
                raw[t,valid,k]=(close[t,valid]/close[t-21,valid]-1)-(close[t,valid]/close[t-252,valid]-1)
            raw_ready[t,:,k]=valid&np.isfinite(raw[t,:,k])
    eligible=raw_ready.all(axis=2)&panel['admitted_at_close']&panel['mapping_ready']
    eligible[:,np.isin(panel['symbols'],['BIL','URTH'])]=False
    ready=eligible[:,:,None]&(panel['exposures']>0)
    ranked=np.full((n,s,7,5),np.nan)
    centered=np.full_like(ranked,np.nan)
    for t,g in np.ndindex(n,7):
        ids=np.flatnonzero(ready[t,:,g])
        if len(ids)==0:
            continue
        values=np.zeros((1,5)) if len(ids)==1 else (rankdata(raw[t,ids],axis=0,method='average')-1)/(len(ids)-1)-.5
        weights=panel['exposures'][t,ids,g]
        weights=weights/weights.sum()
        ranked[t,ids,g]=values
        centered[t,ids,g]=values-weights@values
    return dict(raw=raw,raw_ready=raw_ready,ready=ready,ranked=ranked,centered=centered,
                origins=_origins(panel['days']))


def reference_rows(panel,features,fit_index):
    """Build only previously matured, embargoed origin rows; no fitting occurs."""
    days=panel['days'];prices=panel['open'];exposure=panel['exposures']
    bil=list(panel['symbols']).index('BIL')
    first=_month(days[fit_index])-59
    candidates=[t for t in features['origins'] if first<=_month(days[t])<=_month(days[fit_index]) and t+22<=fit_index-21]
    informative=[];excluded={'fewer_than2_origin_members':0,'incomplete_origin_group_labels':0}
    for origin in candidates:
        window=prices[origin+1:origin+23]
        valid=np.all(np.isfinite(window)&(window>0),axis=0)
        if not valid[bil]:
            valid[:]=False
        rows=[]
        for g in range(7):
            ids=np.flatnonzero(features['ready'][origin,:,g])
            if len(ids)<2:
                excluded['fewer_than2_origin_members']+=1
                continue
            if not valid[ids].all():
                excluded['incomplete_origin_group_labels']+=1
                continue
            w=exposure[origin,ids,g];w=w/w.sum()
            x=features['ranked'][origin,ids,g]
            x=x-w@x
            y=prices[origin+22,ids]/prices[origin+1,ids]-1
            y=y-(prices[origin+22,bil]/prices[origin+1,bil]-1)
            y=y-w@y
            design=np.zeros((len(ids),40));design[:,:5]=x;design[:,5+5*g:10+5*g]=x
            rows.append((g,ids,design,y,w))
        if rows:
            informative.append((origin,rows))
    x=[];y=[];w=[];observations=[]
    for origin,rows in informative:
        for g,ids,design,label,member_weights in rows:
            x.append(design);y.append(label);w.append(member_weights/len(rows)/len(informative))
            observations.extend((origin,int(s),g) for s in ids)
    return dict(x=np.vstack(x) if x else np.empty((0,40)),y=np.concatenate(y) if y else np.empty(0),
        weights=np.concatenate(w) if w else np.empty(0),observations=observations,
        origins=[origin for origin,_ in informative],candidate_count=len(candidates),exclusions=excluded)


def inspect_scores(panel,scores,audit):
    days=list(panel['days'].astype(str));symbols=panel['symbols'];n=len(days)
    np.testing.assert_array_equal(scores['days'],panel['days'])
    np.testing.assert_array_equal(scores['symbols'],symbols)
    np.testing.assert_array_equal(scores['feature_names'],FACTORS)
    ref=reference_features(panel)
    _same(scores['features'],ref['raw'])
    np.testing.assert_array_equal(scores['ready'],ref['ready'])
    np.testing.assert_array_equal(scores['feature_ready'],ref['raw_ready'])
    if 'parent_row_index' in panel:
        np.testing.assert_array_equal(scores['parent_row_index'],panel['parent_row_index'])
    for k,name in enumerate(RANKS[:5]):
        _same(scores[name],ref['ranked'][:,:,:,k])
    mean=ref['ranked'].mean(axis=3)
    _same(scores['rank_mean5'],mean)
    for name in RECIPES:
        np.testing.assert_array_equal(np.isfinite(scores[name]),ref['ready'])
    monthly=audit['monthly']
    if set(monthly)!={days[t] for t in ref['origins']}:
        raise ValueError('Monthly fit calendar differs from previous-close schedule')
    fit_count=0;max_residual=0.;first_ready=None;latest=None
    for t,day in enumerate(days):
        if day in monthly:
            latest=day
            rows=reference_rows(panel,ref,t)
            count=len(rows['origins']);expected_ready=count>=24
            if expected_ready and first_ready is None:
                first_ready=day
            if set(monthly[day])!=set(LAMBDAS):
                raise ValueError('Saved monthly penalty inventory differs')
            for name,lam in LAMBDAS.items():
                fit=monthly[day][name]
                if (fit['ready']!=expected_ready or fit['training_dates']!=count or fit['row_count']!=len(rows['y'])
                        or fit['candidate_origin_count']!=rows['candidate_count'] or fit['known_through']!=day
                        or fit['maturity_cutoff_index']!=t-21 or fit['lambda_value']!=lam
                        or fit['window_first_month_id']!=_month(day)-59 or fit['window_last_month_id']!=_month(day)
                        or fit['origins']!=[days[o] for o in rows['origins']]
                        or fit['label_ends']!=[days[o+22] for o in rows['origins']]):
                    raise ValueError('Causal training membership/window/embargo metadata failed: '+day+' '+name)
                if fit['excluded_origin_group_counts']!=rows['exclusions']:
                    raise ValueError('Whole-origin group missingness accounting failed')
                unique=len({(o,s) for o,s,_ in rows['observations']})
                if fit['unique_etf_dates']!=unique:
                    raise ValueError('Duplicated group observations misreported as unique ETF dates')
                for g,group in enumerate(GROUPS):
                    obs=[(o,s) for o,s,k in rows['observations'] if k==g]
                    if fit['group_rows'][group]!=len(obs) or fit['group_distinct_dates'][group]!=len({o for o,_ in obs}):
                        raise ValueError('Effective group sample count failed')
                if not expected_ready:
                    if fit['fallback']!='rank_mean5' or 'coefficients' in fit:
                        raise ValueError('Unready model did not use explicit fixed-rank fallback')
                    continue
                x,y,w=rows['x'],rows['y'],rows['weights'];beta=np.asarray(fit['coefficients'])
                if beta.shape!=(40,) or not np.isfinite(beta).all():
                    raise ValueError('Expected forty finite partial-pooling coefficients')
                residual=x.T@(w*(x@beta-y))+lam*beta
                maximum=float(np.max(np.abs(residual)));max_residual=max(max_residual,maximum)
                if maximum>1e-10:
                    raise ValueError('Saved ridge coefficients fail independent normal equations')
                _same(fit['shared_coefficients'],beta[:5]);_same(fit['group_deviations'],beta[5:].reshape(7,5))
                _same(fit['effective_group_coefficients'],beta[:5]+beta[5:].reshape(7,5))
                mse=float(w@((y-x@beta)**2))
                _same(fit['training_mse'],mse);_same(fit['training_weight_sum'],w.sum())
                _same(fit['training_objective'],mse+lam*float(beta@beta))
                fit_count+=1
        if audit['diagnostics']['model_known_through'][t]!=latest:
            raise ValueError('Daily model uses a future or stale monthly fitting date')
        for name in LAMBDAS:
            fit=monthly[latest][name] if latest else dict(ready=False)
            if bool(scores['ready_'+name][t])!=fit['ready']:
                raise ValueError('Daily learned readiness differs from latest monthly fit')
            if not fit['ready']:
                _same(scores[name][t],mean[t])
                continue
            beta=np.asarray(fit['effective_group_coefficients'])
            expected=np.sum(ref['centered'][t]*beta[None,:,:],axis=2)
            _same(scores[name][t],expected)
    return dict(days=n,symbols=len(symbols),monthly_fit_dates=len(monthly),qualified_fits=fit_count,
        first_qualified_fit=first_ready,maximum_normal_equation_residual=max_residual,
        checks=['Independent endpoint factors/internal gaps/tie ranks/common readiness',
            'Origin-fixed whole-group labels and exposure-weighted centering',
            'Trailing60 calendar months and21-session post-maturity embargo',
            'Exact distinct-date/group/ETF sample counts and fallback',
            'Saved40-coefficient ridge normal equations without refitting',
            'Daily fixed monthly coefficients and causal inference'])


def _selected(symbols,A,score,ready,width):
    chosen=np.zeros_like(ready,bool);groups={}
    for g,group in enumerate(GROUPS):
        members=sorted(np.flatnonzero(ready[:,g]),key=lambda j:(-score[j,g],str(symbols[j])))
        count=min(2,len(members)) if width=='top2' else (len(members)+1)//2
        chosen[members[:count],g]=True
        groups[group]=dict(ranked_symbols=[str(symbols[j]) for j in members],
                           selected_symbols=[str(symbols[j]) for j in members[:count]],
                           candidate_count=len(members),selected_count=count)
    union=chosen.any(axis=1)
    carried=union[:,None]&(A>0)&~chosen
    return union,groups,carried&ready,carried&~ready


def inspect_targets(panel,replay,qualified,scores,tapes,audit,surface,baseline):
    days=replay['days'];symbols=replay['symbols'];n,s=replay['close'].shape
    np.testing.assert_array_equal(symbols,panel['symbols'])
    if len(audit)!=n or set(tapes)!=set(surface['models']):
        raise ValueError('Target inventory differs from frozen surface')
    np.testing.assert_array_equal(tapes['unfiltered'],baseline)
    model_index={str(day):i for i,day in enumerate(panel['days'])}
    checks=0;max_risk_error=0.;exact_available=0
    for t,day in enumerate(days):
        row=audit[t];si=model_index[str(day)];A=qualified['exposures'][t]
        if row['known_through']!=day or row['index']!=t or row['score_index']!=si:
            raise ValueError('Target/model close alignment failed')
        following=str(days[t+1]) if t+1<n else str(next_us_trading_day(date.fromisoformat(str(day))))
        if row['signal_session']!=following:
            raise ValueError('Target cannot execute before the next session')
        for field in ('open','high','low','close','raw_open','raw_high','raw_low','raw_close','raw_volume'):
            if field in replay:
                np.testing.assert_array_equal(replay[field][t],panel[field][si])
        np.testing.assert_array_equal(A,panel['exposures'][si])
        np.testing.assert_array_equal(qualified['mapping_ready'][t],panel['mapping_ready'][si])
        if day>='2019-12-31':
            np.testing.assert_array_equal(replay['admitted_at_close'][t],panel['admitted_at_close'][si])
        eligible=replay['admitted_at_close'][t]&qualified['mapping_ready'][t]&~np.isin(symbols,['BIL','URTH'])
        available=scores['ready'][si].any(axis=1)
        active=row['signal_session']>='2020-01-02'
        for name,spec in surface['models'].items():
            w=tapes[name][t]
            if (not np.isfinite(w).all() or np.any(w<0) or w.max()>.45+1e-12 or w.sum()>.98+1e-12
                    or np.any(w[~eligible]>1e-12)):
                raise ValueError('Target admission/mapping/name/gross gate failed')
            if not active:
                if name!='unfiltered' and np.any(w):
                    raise ValueError('Candidate portfolio enters pre-replay warmup')
                continue
            details=row['models'][name]
            _same(details['target'],w)
            if spec['kind']=='availability_control':
                if np.any(w[~available]>1e-12):
                    raise ValueError('Availability-only control holds feature-unready asset')
                if np.array_equal(available,eligible):
                    np.testing.assert_array_equal(w,baseline[t]);exact_available+=1
            if spec['kind']=='selected':
                selected,groups,carry_lost,carry_unready=_selected(symbols,A,scores[spec['score']][si],scores['ready'][si],spec['width'])
                selection=details['selection']
                if selection['selected_symbols']!=symbols[selected].tolist() or np.any(w[~selected]>1e-12):
                    raise ValueError('Whole-ETF selection union or zero-unselected target failed')
                for group,expected in groups.items():
                    for key,value in expected.items():
                        if selection['groups'][group][key]!=value:
                            raise ValueError('Exact descending score/lexical tie/width ranking failed')
                if (selection['carried_lost_group_exposures']!=int(carry_lost.sum())
                        or selection['carried_unready_group_exposures']!=int(carry_unready.sum())):
                    raise ValueError('Mixed-fund carry-through not faithfully recorded')
            ids=np.flatnonzero(w>0)
            if len(ids):
                history=replay['close'][t-62:t+1,ids]/replay['close'][t-63:t,ids]-1
                cov=np.atleast_2d(np.cov(history,rowvar=False,ddof=1))*252
                cov=.9*cov+.1*np.diag(np.diag(cov))+1e-10*np.eye(len(ids))
                variance=float(w[ids]@cov@w[ids])
                rc=w[ids]*(cov@w[ids])/variance if variance>0 else np.zeros(len(ids))
                risk=A[ids].T@rc
            else:
                variance=0.;risk=np.zeros(7)
            max_risk_error=max(max_risk_error,float(np.max(np.abs(risk-details['achieved_group_risk']))))
            _same(risk,details['achieved_group_risk'],atol=1e-9)
            _same(variance,details['annualized_variance'])
            _same(details['gross'],w.sum());_same(details['cash'],1-w.sum())
            checks+=1
    return dict(decisions=n,symbols=s,models=len(tapes),active_target_checks=checks,
        exact_saved_baseline=True,exact_availability_control_dates=exact_available,maximum_group_risk_error=max_risk_error,
        checks=['Full52 exact parent target and overlap identities','Dated admission and common feature readiness',
            'Independent group ranking/width/lexical ties and whole-ETF union',
            'Mixed fund carry-through audit','Independent63-return covariance/Euler group risk/cash/caps'])


def main(stage):
    import prepare_seven_group_momentum as prepared
    name='research_seven_group_momentum_v2' if Path(__file__).with_name('research_seven_group_momentum_v2.py').is_file() else 'research_seven_group_momentum'
    study=importlib.import_module(name)
    study.verify_scores()
    panel,_=prepared.load_model_inputs()
    scores=dict(np.load(study.WORK/'scores.npz',allow_pickle=False))
    result={}
    if stage in ('scores','all'):
        result['scores']=inspect_scores(panel,scores,study.gzread(study.WORK/'model-audit.json.gz'))
    if stage in ('targets','all'):
        study.verify_targets()
        replay=dict(np.load(study.parent.parent.WORK/'inputs.npz',allow_pickle=False))
        qualified=dict(np.load(study.parent.WORK/'qualified-inputs.npz',allow_pickle=False))
        baseline=np.load(study.parent.WORK/'targets.npz',allow_pickle=False)['seven_sleeves']
        tapes=dict(np.load(study.WORK/'targets.npz',allow_pickle=False))
        result['targets']=inspect_targets(panel,replay,qualified,scores,tapes,
            study.gzread(study.WORK/'target-audit.json.gz'),study.SURFACE,baseline)
    receipt=dict(status='passed',completed_at=datetime.now(UTC).isoformat(),stage=stage,
        validator_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        score_receipt_sha256=study.digest(study.OUT/'score-receipt.json'),results=result)
    if stage in ('targets','all'):
        receipt['target_receipt_sha256']=study.digest(study.OUT/'target-receipt.json')
    study.write(study.OUT/('independent-'+stage+'-validation.json'),receipt)
    print(json.dumps(receipt,sort_keys=True),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('scores','targets','all'))
    main(parser.parse_args().stage)
