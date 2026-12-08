"""Seven-month CPI pressure is independent of old thirteen-row context."""
from datetime import datetime
from decimal import Decimal
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location('macro_weather_prep',
    Path(__file__).resolve().parents[1]/'scripts/prepare_macro_weather_study.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
AT = datetime.fromisoformat('2026-08-31T16:00:00-04:00')


def snapshot(series='CPIAUCSL'):
    return dict(series=dict(id=series, max_age_days=90), vintage='2026-08-30',
        first_seen_at='2026-08-31T15:00:00-04:00',
        archive_available_at='2026-08-30T23:59:59-04:00',
        last='2026-07-01', usable=True,
        observations=[dict(date=f'2026-{month:02d}-01', value=str(100+month))
                      for month in range(1,8)])


def test_exact_same_vintage_pressure_and_prior_missing_does_not_enter_window():
    data = snapshot()
    data['observations'].insert(0, dict(date='2025-12-01', value=None))
    result = MODULE.inflation_pressure(data, AT, availability='archive_daily')
    assert result['ready']
    assert len(result['observations']) == 7
    expected = (Decimal(107)/104)**4 - (Decimal(104)/101)**4
    assert abs(Decimal(result['acceleration'])-expected) < Decimal('1e-25')


def test_hole_inside_required_window_abstains_without_fill():
    data = snapshot()
    data['observations'][2]['value'] = None
    result = MODULE.inflation_pressure(data, AT, availability='archive_daily')
    assert not result['ready']
    assert result['acceleration'] is None
    assert result['observations'][2]['value'] is None
    assert result['reason'] == 'missing_required_cpi_observation'


def test_first_capture_and_archive_are_distinct_strict_cutoffs():
    data = snapshot()
    data['first_seen_at'] = AT.isoformat()
    assert not MODULE.inflation_pressure(data, AT, availability='first_seen')['ready']
    assert MODULE.inflation_pressure(data, AT, availability='archive_daily')['ready']
    data['archive_available_at'] = AT.isoformat()
    assert not MODULE.inflation_pressure(data, AT, availability='archive_daily')['ready']


def test_noncontiguous_or_future_observation_rejected():
    data = snapshot()
    data['observations'][2]['date'] = '2026-02-01'
    with pytest.raises(ValueError, match='Noncontiguous'):
        MODULE.inflation_pressure(data, AT, availability='archive_daily')
    data = snapshot()
    data['vintage'] = '2026-06-30'
    with pytest.raises(ValueError, match='cutoff'):
        MODULE.inflation_pressure(data, AT, availability='archive_daily')


def test_pair_requires_both_inputs_same_endpoint():
    pair = {s:MODULE.inflation_pressure(snapshot(s), AT, availability='archive_daily')
            for s in ('CPIAUCSL','CPILFESL')}
    assert MODULE.paired_pressure(pair)['ready']
    pair['CPILFESL']['endpoint'] = '2026-06-01'
    assert not MODULE.paired_pressure(pair)['ready']
    pair['CPILFESL']['endpoint'] = '2026-07-01'
    pair['CPILFESL']['ready'] = False
    pair['CPILFESL']['acceleration'] = None
    assert MODULE.paired_pressure(pair)['mean_acceleration'] is None


def test_staleness_and_units():
    result = MODULE.inflation_pressure(snapshot(),
        datetime.fromisoformat('2026-12-01T16:00:00-05:00'), availability='archive_daily')
    assert not result['ready']
    assert result['reason'] == 'stale_or_missing_endpoint'
    with pytest.raises(ValueError, match='timezone'):
        MODULE.inflation_pressure(snapshot(), datetime(2026,8,31), availability='archive_daily')
