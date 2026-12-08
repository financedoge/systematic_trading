"""Causal state normalization and completed-label forecast boundaries."""
from copy import deepcopy
from datetime import date, timedelta
import importlib.util
import math
from pathlib import Path

import numpy as np
import pytest

SPEC = importlib.util.spec_from_file_location('macro_weather_models',
    Path(__file__).resolve().parents[1]/'scripts/macro_weather_models.py')
MODEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODEL)
IDENTITY = 'synthetic-fixture-only'


def inputs(count=84):
    result = {}
    for i in range(count):
        year, month = 2010+i//12, 1+i%12
        day = date(year,month,1)
        wave = math.sin(i*.8)+.2*math.cos(i*.19)
        pressure = math.cos(i*.51)*.01
        result[str(day)] = dict(decision=str(day), known_through=str(day-timedelta(days=1)),
            availability='archive_daily',
            features=dict(ICSA=-wave, PERMIT=wave*.03, AWHMAN=wave*.5,
                NEWORDER=wave*.02, NFCICREDIT_change=math.sin(i*.3)*.1),
            sources={s:{} for s in [*MODEL.GROWTH_INPUTS,'NFCICREDIT']},
            inflation_pressure=dict(ready=True, mean_acceleration=pressure,
                series={s:dict(ready=True, latest_3m_annualized=.02+pressure)
                        for s in ('CPIAUCSL','CPILFESL')}))
    return result


def states(data):
    return MODEL.build_causal_states(data,input_identity=IDENTITY)


def test_growth_uses_previous36_calendar_months_and_requires12_complete_rows():
    data = inputs(60)
    result = states(data)
    days = sorted(data)
    assert result[days[11]]['growth_score'] is None
    assert result[days[12]]['growth_score'] is not None
    assert result[days[40]]['growth_normalization']['decisions'] == days[4:40]
    matrix = np.array([[data[d]['features'][s] for s in MODEL.GROWTH_INPUTS]
                       for d in days[4:40]])*MODEL.GROWTH_SIGNS
    current = np.array([data[days[40]]['features'][s] for s in MODEL.GROWTH_INPUTS])*MODEL.GROWTH_SIGNS
    expected = ((current-matrix.mean(axis=0))/matrix.std(axis=0,ddof=0)).mean()
    assert result[days[40]]['growth_score'] == pytest.approx(expected)
    assert result[days[40]]['growth_label'] == int(expected > 0)


def test_future_perturbation_cannot_change_past_states_or_forecasts():
    data = inputs(78)
    early = states(data)
    forecasts = MODEL.forecast_states(early,input_identity=IDENTITY)
    changed = deepcopy(data)
    cutoff = sorted(data)[64]
    for day,row in changed.items():
        if day > cutoff:
            row['features']['ICSA'] = 999999
            row['inflation_pressure']['mean_acceleration'] = 999999
    other = states(changed)
    other_forecasts = MODEL.forecast_states(other,input_identity=IDENTITY)
    for day in data:
        if day <= cutoff:
            assert early[day] == other[day]
            assert forecasts[day] == other_forecasts[day]


def test_current_and_missing_growth_inputs_do_not_change_own_scale():
    data = inputs(44)
    day = sorted(data)[-1]
    prior = states(data)[day]['growth_normalization']
    data[day]['features']['PERMIT'] = 100
    assert states(data)[day]['growth_normalization'] == prior
    del data[day]['sources']['PERMIT']
    assert not states(data)[day]['growth_ready']
    assert states(data)[day]['x'] is None


def test_missing_month_never_stretches_delta_or_forward_label():
    data = inputs(72)
    days = sorted(data)
    del data[days[50]]
    result = states(data)
    assert result[days[51]]['delta_growth_one_month'] is None
    forecasts = MODEL.forecast_states(result,input_identity=IDENTITY)
    pairs = forecasts[days[-1]]['training_pairs']
    assert all(MODEL.month_id(r['target'])-MODEL.month_id(r['origin']) == 1 for r in pairs)
    assert not any(r['origin'] == days[49] and r['target'] == days[51] for r in pairs)


def test_models_require_completed_labels_and_reconstruct_from_frozen_parameters():
    result = states(inputs(75))
    forecasts = MODEL.forecast_states(result,input_identity=IDENTITY)
    day = sorted(result)[-1]
    fitted = forecasts[day]
    assert fitted['ready']
    assert fitted['training_rows'] >= 36
    assert fitted['last_label_cutoff'] <= fitted['known_through']
    assert all(r['label_known_through'] <= fitted['known_through'] for r in fitted['training_pairs'])
    assert sum(fitted['probabilities'].values()) == pytest.approx(1)
    assert sum(fitted['training_frequency_probabilities'].values()) == pytest.approx(1)
    p = fitted['fitted_parameters']
    q = (np.array(fitted['query'])-p['scaler_mean'])/p['scaler_scale']
    for axis, model in p['axes'].items():
        score = float(np.dot(q,model['coefficients'])+model['intercept'])
        assert 1/(1+math.exp(-score)) == pytest.approx(fitted['marginal_probabilities'][axis])
    pairs = MODEL._training_rows(result,day)
    assert p['scaler_mean'] == pytest.approx(np.mean([row['x'] for row in pairs],axis=0))


def test_warmup_missing_and_single_class_return_null_model_probability():
    data = inputs(75)
    early = MODEL.forecast_states(states(inputs(40)),input_identity=IDENTITY)
    assert all(not row['ready'] and row['probabilities'] is None for row in early.values())
    for row in data.values():
        row['inflation_pressure']['mean_acceleration'] = .01
    result = MODEL.forecast_states(states(data),input_identity=IDENTITY)
    assert result[max(result)]['reason'] == 'fewer_than5_labels_in_required_class'
    assert result[max(result)]['probabilities'] is None
    data[max(data)]['inflation_pressure']['ready'] = False
    result = MODEL.forecast_states(states(data),input_identity=IDENTITY)
    assert result[max(result)]['reason'] == 'current_query_unavailable'
    assert result[max(result)]['marginal_probabilities'] is None


def test_zero_variance_and_invalid_clock_rejected_without_synthetic_scaling():
    data = inputs(20)
    for row in data.values():
        row['features']['AWHMAN'] = 1
    assert states(data)[max(data)]['growth_normalization']['reason'] == 'zero_variance_required_growth_feature'
    data[max(data)]['known_through'] = max(data)
    with pytest.raises(ValueError,match='identity'):
        states(data)


def test_independence_product_is_explicit_and_different_from_empirical_joint():
    probabilities = MODEL.joint_probabilities(.8,.3)
    assert probabilities == pytest.approx(dict(zip(MODEL.ZONES,[.24,.56,.06,.14],strict=True)))
    with pytest.raises(ValueError):
        MODEL.joint_probabilities(1.1,.3)
