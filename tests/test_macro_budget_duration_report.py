"""Risk reporting must preserve held exposure when inputs/targets change."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from report_macro_budget_duration import daily_states, duration_candidate_verdict


def fixture_values():
    data = SimpleNamespace(symbols=['BOND', 'MIXED', 'URTH'], day_index={'2020-01-02': 1, '2020-01-03': 2})
    result = dict(paths=[dict(date='2020-01-02'), dict(date='2020-01-03')],
        schedule={'2020-01-02': dict(targets=[dict(symbol='BOND', target_weight='.2')])},
        audit=[dict(held_weights={'BOND': .21, 'MIXED': .3}), dict(held_weights={'BOND': .22, 'MIXED': .3})])
    common = dict(mapping_ready=[True, False], exposure_matrix=[[1, 0, 0, 0, 0, 0, 0], [0]*7],
        duration_ready=[True, False], bond_mask=[True, True], duration_norm=[.1, None],
        models={'duration_2pct': dict(achieved_group_risk=[1, 0, 0, 0, 0, 0, 0],
            duration=dict(scaling=.5, cap_cash=.2, missing_duration_cash=.3))})
    audit = [dict(common, day='2019-12-31'), dict(common, day='2020-01-02'), dict(common, day='2020-01-03')]
    tapes = {'duration_2pct': np.array([[.2, 0], [.1, 0], [0, 0]])}
    return data, result, tapes, audit


def test_held_unmapped_exposure_is_not_misreported_as_cash_and_cap_drift_is_visible():
    data, result, tapes, audit = fixture_values()
    rows = daily_states(data, result, 'duration_2pct', tapes, audit)
    first, second = rows
    assert first['held_unmapped_weight'] == .3
    assert first['held_cash'] == pytest.approx(.49)
    assert sum(first['group_held'])+first['held_unmapped_weight']+first['held_cash'] == pytest.approx(1)
    assert first['held_stress100bp_norm'] == pytest.approx(.021)
    assert first['held_cap_breach'] and first['known_rate_norm_is_partial']
    assert first['held_missing_duration_weight'] == .3
    assert second['target'] == [.1, 0]
    assert second['adopted'] == [.2, 0]
    assert second['held'] == [.22, .3]


def test_newly_unavailable_duration_is_reported_as_partial_not_zero_risk():
    data, result, tapes, audit = fixture_values()
    audit[2] = dict(audit[2], duration_ready=[False, False], duration_norm=[None, None])
    rows = daily_states(data, result, 'duration_2pct', tapes, audit)
    assert rows[1]['held_stress100bp_norm'] == 0
    assert rows[1]['held_missing_duration_weight'] == pytest.approx(.52)
    assert rows[1]['known_rate_norm_is_partial']
    assert rows[1]['target_missing_duration_weight'] == 0
    assert rows[1]['held_prior_close_stress100bp_norm'] == pytest.approx(.022)
    assert rows[1]['held_risk_known_through'] == '2020-01-03'


def test_duration_candidate_cannot_inherit_another_hypothesis_or_cadence_advantage():
    guards = {'seven_sleeves__quarterly minus old_strategic__quarterly': {'passed': True},
        'duration_2pct__monthly minus availability_only__monthly': {'passed': True},
        'duration_2pct__quarterly minus availability_only__quarterly': {'passed': False}}
    comparison, verdict = duration_candidate_verdict(guards, {'duration_2pct': 'duration_2pct__quarterly'})
    assert comparison == 'duration_2pct__quarterly minus availability_only__quarterly'
    assert verdict == 'not_established'
