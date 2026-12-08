"""Causal macro states and next-month forecasts for the isolated research asset.

Inputs are the separately verified monthly-feature artifact. No price returns,
portfolio construction, source acquisition or application registry writes occur.
The probabilities are model estimates; calibration has not been established.
"""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import math
import warnings

import numpy as np
from sklearn import __version__ as SKLEARN_VERSION
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

VERSION = 'macro-weather-causal-state-logistic-v1'
GROWTH_INPUTS = ['ICSA', 'PERMIT', 'AWHMAN', 'NEWORDER']
GROWTH_SIGNS = np.array([-1., 1., 1., 1.])
FORECAST_FEATURES = ['growth_score', 'inflation_acceleration', 'delta_growth_one_month',
                     'delta_inflation_one_month', 'NFCICREDIT_change']
ZONES = ['growth_up_inflation_up', 'growth_up_inflation_down',
         'growth_down_inflation_up', 'growth_down_inflation_down']
CONTRACT = dict(version=VERSION, growth_inputs=GROWTH_INPUTS, growth_signs=GROWTH_SIGNS.tolist(),
    growth_window_calendar_months=36, growth_minimum_complete_rows=12,
    growth_standardization='Prior rows only, population standard deviation; zero variance abstains.',
    growth_mapping='Equal mean of signed standardized features; positive means stronger growth.',
    inflation_mapping='Prepared paired seven-month CPI acceleration; positive means strengthening pressure.',
    forecast_features=FORECAST_FEATURES, training='Expanding, exact adjacent-month labels, both axes complete.',
    minimum_training_rows=36, minimum_rows_each_class=5,
    classifier=dict(C=1.0, solver='lbfgs', max_iter=1000, random_state=0),
    label_rule='Next state known_through <= current known_through; no gap-stretched labels.',
    joint_probability='Product of two marginal model probabilities; conditional independence assumed.',
    missing='Unready model and null model probabilities; never fill or invent a probability.',
    interpretation='Operational economic states, not official recession or deflation labels; calibration unproven.')


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        allow_nan=False).encode('utf8')).hexdigest()


def month_id(day):
    day = date.fromisoformat(day)
    return day.year * 12 + day.month


def finite(value):
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value):
        raise ValueError('Nonfinite macro observation')
    return value


def _validate_calendar(rows):
    ordered = sorted(rows)
    months = [month_id(day) for day in ordered]
    if len(months) != len(set(months)):
        raise ValueError('At most one decision per calendar month is permitted')
    cutoffs = [rows[day]['known_through'] for day in ordered]
    if any(right <= left for left,right in zip(cutoffs,cutoffs[1:])):
        raise ValueError('Monthly information cutoffs must increase strictly')
    for day in ordered:
        known = rows[day]['known_through']
        date.fromisoformat(known)
        if known >= day or rows[day].get('decision', day) != day:
            raise ValueError('Macro decision/known-through identity violation')
    return ordered


def _source_value(row, feature, series):
    if series not in row.get('sources', {}):
        return None
    return finite(row.get('features', {}).get(feature))


def build_causal_states(monthly_features, *, input_identity):
    """Return per-decision states; each growth scale uses prior36 calendar months.

    input_identity is the caller-verified hash of monthly-features.json.gz. This
    function never reclassifies an earlier state using a later fitted scale.
    """
    if not isinstance(input_identity, str) or not input_identity:
        raise ValueError('Verified input identity is required')
    days = _validate_calendar(monthly_features)
    raw, result = {}, {}
    for day in days:
        row = monthly_features[day]
        values = [_source_value(row, key, key) for key in GROWTH_INPUTS]
        raw[day] = None if any(x is None for x in values) else np.array(values)*GROWTH_SIGNS
        prior = [d for d in days if 0 < month_id(day)-month_id(d) <= 36 and raw.get(d) is not None]
        score, normalization = None, dict(rows=len(prior), decisions=prior,
            means=None, scales=None, reason='insufficient_previous_complete_rows')
        if raw[day] is None:
            normalization['reason'] = 'required_current_growth_feature_unavailable'
        elif len(prior) >= 12:
            matrix = np.array([raw[d] for d in prior])
            means, scales = matrix.mean(axis=0), matrix.std(axis=0, ddof=0)
            normalization.update(means=means.tolist(), scales=scales.tolist())
            if np.any(scales <= 0):
                normalization['reason'] = 'zero_variance_required_growth_feature'
            else:
                score = float(np.mean((raw[day]-means)/scales))
                normalization['reason'] = 'prior_months_only'
        pressure = row['inflation_pressure']
        acceleration = finite(pressure['mean_acceleration']) if pressure['ready'] else None
        if pressure['ready'] and acceleration is None:
            raise ValueError('Ready inflation pressure has no value')
        level = {s:finite(item.get('latest_3m_annualized')) if item['ready'] else None
                 for s,item in pressure['series'].items()}
        average_level = float(np.mean(list(level.values()))) if pressure['ready'] and level and all(
            value is not None for value in level.values()) else None
        growth_label = int(score > 0) if score is not None else None
        inflation_label = int(acceleration > 0) if acceleration is not None else None
        previous = next((d for d in result if month_id(day)-month_id(d) == 1), None)
        old = result[previous] if previous else {}
        delta_growth = score-old['growth_score'] if score is not None and old.get('growth_score') is not None else None
        delta_inflation = acceleration-old['inflation_acceleration'] if acceleration is not None and old.get('inflation_acceleration') is not None else None
        credit = _source_value(row, 'NFCICREDIT_change', 'NFCICREDIT')
        query = [score, acceleration, delta_growth, delta_inflation, credit]
        labels = dict(growth=growth_label, inflation=inflation_label)
        output = dict(version=VERSION, input_identity=input_identity, decision=day,
            known_through=row['known_through'], availability=row.get('availability'),
            growth_score=score, growth_label=growth_label, growth_ready=score is not None,
            growth_normalization=normalization, inflation_acceleration=acceleration,
            inflation_label=inflation_label, inflation_ready=acceleration is not None,
            inflation_3m_annualized_by_series=level, inflation_3m_annualized_mean=average_level,
            delta_growth_one_month=delta_growth, delta_inflation_one_month=delta_inflation,
            NFCICREDIT_change=credit, previous_calendar_month_decision=previous,
            state_ready=all(x is not None for x in labels.values()), labels=labels,
            forecast_features=FORECAST_FEATURES, x=query if all(x is not None for x in query) else None,
            forecast_query_ready=all(x is not None for x in query),
            missing_query_features=[k for k,v in zip(FORECAST_FEATURES,query,strict=True) if v is None])
        output['state_hash'] = digest(output)
        result[day] = output
    return result


def joint_probabilities(growth, inflation):
    if not (0 <= growth <= 1 and 0 <= inflation <= 1):
        raise ValueError('Marginal probabilities must lie in[0,1]')
    values = [growth*inflation, growth*(1-inflation), (1-growth)*inflation,
              (1-growth)*(1-inflation)]
    return dict(zip(ZONES, values, strict=True))


def _training_rows(states, day):
    cutoff = states[day]['known_through']
    known = [d for d in sorted(states) if d <= day and states[d]['known_through'] <= cutoff]
    rows = []
    for origin, target in zip(known, known[1:]):
        if month_id(target)-month_id(origin) != 1:
            continue
        start, end = states[origin], states[target]
        if start['x'] is None or not end['state_ready']:
            continue
        rows.append(dict(origin=origin, target=target, label_known_through=end['known_through'],
            x=start['x'], y=end['labels'], origin_state_hash=start['state_hash'],
            target_state_hash=end['state_hash']))
    return rows


def forecast_states(causal_states, *, input_identity):
    """Expanding regularized next-month forecasts, with all fitted parameters.

    Only completed next-state labels may enter training. The separate persistence
    and empirical-frequency baselines are diagnostics, never fallback model output.
    """
    if not isinstance(input_identity, str) or not input_identity:
        raise ValueError('Verified input identity is required')
    days = _validate_calendar(causal_states)
    if any(row['input_identity'] != input_identity for row in causal_states.values()):
        raise ValueError('State/input identity mismatch')
    outputs = {}
    for day in days:
        current = causal_states[day]
        training = _training_rows(causal_states, day)
        count = len(training)
        counts = {axis:{str(label):sum(row['y'][axis] == label for row in training)
                       for label in (0,1)} for axis in ('growth','inflation')}
        frequency = {axis:counts[axis]['1']/count for axis in counts} if count else None
        joint_frequency = None
        if count:
            joint_frequency = {zone:0. for zone in ZONES}
            for row in training:
                value = joint_probabilities(row['y']['growth'],row['y']['inflation'])
                for zone in ZONES:
                    joint_frequency[zone] += value[zone]/count
        persistence = joint_probabilities(current['growth_label'], current['inflation_label']) if current['state_ready'] else None
        result = dict(version=VERSION, input_identity=input_identity, decision=day,
            known_through=current['known_through'], ready=False, reason=None,
            probabilities=None, marginal_probabilities=None,
            training_rows=count, class_counts=counts,
            training_pairs=[{k:row[k] for k in ('origin','target','label_known_through')} for row in training],
            last_label_cutoff=training[-1]['label_known_through'] if count else None,
            training_sha256=digest(training), query=current['x'], query_state_hash=current['state_hash'],
            persistence_probabilities=persistence, training_frequency_probabilities=joint_frequency,
            training_frequency_marginals=frequency, fitted_parameters=None,
            calibration_status='not_measured', independence_assumption=CONTRACT['joint_probability'],
            sklearn_version=SKLEARN_VERSION, contract_sha256=digest(CONTRACT))
        if current['x'] is None:
            result['reason'] = 'current_query_unavailable'
        elif count < 36:
            result['reason'] = 'fewer_than36_completed_labels'
        elif min(value for axis in counts.values() for value in axis.values()) < 5:
            result['reason'] = 'fewer_than5_labels_in_required_class'
        else:
            x = np.array([row['x'] for row in training], dtype=float)
            if not np.isfinite(x).all():
                raise ValueError('Nonfinite training vector')
            scaler = StandardScaler().fit(x)
            transformed = scaler.transform(x)
            query = scaler.transform(np.array([current['x']], dtype=float))
            parameters, probability = {}, {}
            converged = True
            for axis in ('growth','inflation'):
                labels = np.array([row['y'][axis] for row in training], dtype=int)
                with warnings.catch_warnings(record=True) as emitted:
                    warnings.simplefilter('always', ConvergenceWarning)
                    model = LogisticRegression(**CONTRACT['classifier']).fit(transformed, labels)
                if any(issubclass(item.category, ConvergenceWarning) for item in emitted):
                    converged = False
                parameters[axis] = dict(coefficients=model.coef_[0].tolist(),
                    intercept=float(model.intercept_[0]), classes=model.classes_.tolist(),
                    iterations=int(model.n_iter_[0]))
                if model.classes_.tolist() != [0,1]:
                    raise ValueError('Unexpected fitted class order')
                probability[axis] = float(model.predict_proba(query)[0,1])
            result['fitted_parameters'] = dict(scaler_mean=scaler.mean_.tolist(),
                scaler_scale=scaler.scale_.tolist(), scaler_variance=scaler.var_.tolist(),
                classifier=CONTRACT['classifier'], axes=parameters)
            if converged:
                result.update(ready=True, reason='completed_chronological_labels_only',
                    marginal_probabilities=probability,
                    probabilities=joint_probabilities(probability['growth'],probability['inflation']))
            else:
                result['reason'] = 'optimizer_did_not_converge'
        result['model_hash'] = digest(result)
        outputs[day] = result
    return outputs
