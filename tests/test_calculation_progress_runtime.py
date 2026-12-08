"""Runtime telemetry reflects actual work without granting publication authority."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
from types import SimpleNamespace

import pytest

from systematic_trading.research.compute import CalculationProgress
from systematic_trading.research import tracked_runtime as runtime
from systematic_trading.runtime_io import exclusive_lock


def state(tmp_path):
    return json.loads((tmp_path / 'run/strategy-compute.json').read_text())


def test_queue_transitions_are_atomic_and_replay_completion_is_not_publication(tmp_path):
    progress = CalculationProgress(tmp_path / 'run/strategy-compute.json')
    progress.queue([dict(key=k, label=k, strategy_keys=[k]) for k in ('first', 'second')])
    progress('running_backtests')
    started, release = Barrier(3), Barrier(3)
    def replay(key):
        progress.job(key, 'running')
        started.wait(timeout=10)
        release.wait(timeout=10)
        progress.job(key, 'completed')
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(replay, k) for k in ('first', 'second')]
        started.wait(timeout=10)
        active = state(tmp_path)
        assert active['running_count'] == 2 and active['queued_count'] == 0
        assert all(j['started_at'] and not j['finished_at'] for j in active['jobs'])
        release.wait(timeout=10)
        for future in futures:
            future.result()
    progress('publishing')
    pending = state(tmp_path)
    assert pending['completed_count'] == 2 and pending['phase'] == 'publishing'
    assert 'finished_at' not in pending
    progress.finish('published')
    assert state(tmp_path)['finished_at']
    progress.fail(OSError('Retention receipt unavailable'))
    result = state(tmp_path)
    assert result['phase'] == 'complete' and result['outcome'] == 'published'
    assert result['post_completion_error'] == 'Retention receipt unavailable'


def test_preflight_failure_replaces_previous_complete_attempt(tmp_path, monkeypatch):
    from systematic_trading.research import strategy_lifecycle
    old = CalculationProgress(tmp_path / 'run/strategy-compute.json')
    old.finish('published', revision='old')
    def broken(*args):
        assert state(tmp_path)['phase'] == 'preflight'
        raise ValueError('Invalid monitoring configuration')
    monkeypatch.setattr(strategy_lifecycle, 'effective_config', broken)
    with pytest.raises(ValueError, match='Invalid monitoring'):
        runtime.refresh_tracked_strategies(SimpleNamespace(data_dir=tmp_path), None, None)
    failed = state(tmp_path)
    assert failed['phase'] == 'failed' and failed['error'] == 'Invalid monitoring configuration'
    assert failed['attempt_id'] != old.data['attempt_id']
    assert 'revision' not in failed


def test_backup_wait_is_explicit_but_second_calculator_cannot_replace_owner(tmp_path):
    settings = SimpleNamespace(data_dir=tmp_path)
    with exclusive_lock(tmp_path / 'run/research-retention.lock'):
        with pytest.raises(runtime.CalculationDeferred, match='backup/retention'):
            runtime.refresh_tracked_strategies(settings, None, None)
    assert state(tmp_path)['phase'] == 'waiting'
    owner = CalculationProgress(tmp_path / 'run/strategy-compute.json')
    owner('preparing_models')
    with exclusive_lock(tmp_path / 'run/strategy-compute.lock'):
        with pytest.raises(runtime.CalculationDeferred, match='Another strategy calculation'):
            runtime.refresh_tracked_strategies(settings, None, None)
    assert state(tmp_path) == owner.data


def test_failure_does_not_leave_queue_or_active_work_claimed_running(tmp_path):
    progress = CalculationProgress(tmp_path / 'run/strategy-compute.json')
    progress.queue([dict(key=k, label=k) for k in ('active', 'later')])
    progress.job('active', 'running')
    progress.fail(ValueError('Missing audited input'))
    failed = state(tmp_path)
    assert failed['running_count'] == failed['queued_count'] == 0
    assert [r['status'] for r in failed['jobs']] == ['failed', 'waiting']
    assert failed['jobs'][1]['started_at'] is None


@pytest.mark.parametrize('outcome', ['unchanged', 'reused'])
def test_reuse_and_unchanged_are_explicit_and_do_not_invent_replay_times(tmp_path, outcome):
    progress = CalculationProgress(tmp_path / 'run/strategy-compute.json')
    progress.queue([dict(key='family', label='Strategy family')])
    progress.finish(outcome)
    result = state(tmp_path)
    assert result['outcome'] == outcome and result['phase'] == 'complete'
    assert result['jobs'][0]['started_at'] is None
    assert 'no replay required' in result['jobs'][0]['message']


def test_families_show_real_order_and_publication_failure_retains_finished_replays(tmp_path, monkeypatch):
    from systematic_trading.research import (
        calculation_reuse, m1_monitoring, strategy_assets, strategy_asset_monitoring,
        strategy_dependencies, strategy_lifecycle, usd_monitored, tracked_inputs,
    )
    from systematic_trading.portfolio import strategy_allocation
    from systematic_trading.storage import artifact_budget
    usd = SimpleNamespace(key='research_fallback_f3_v1', name='Defensive ETFs',
        universe_key='multi_asset', scheduler='static_monthly', overlays=[])
    m1 = SimpleNamespace(key='research_m1_14_v1', name='M1',
        universe_key='multi_asset_14', scheduler='static_monthly', overlays=[])
    for definition in (usd, m1):
        definition.to_dict = lambda definition=definition: {'key': definition.key}
    config = dict(schema_version=2, monitored_strategy_ids=[m1.key],
        calculation={'start': '2026-11-30', 'engine': 'python'})
    plan = dict(dependency_only=[usd.key], receipt={})
    assets = dict(jobs=[])
    inputs = dict(bars={'SPY': [dict(trade_date=d) for d in ('2026-11-27', '2026-11-30')]},
        provenance={'batch': 'audited', 'usd': 'usd-input'})
    monkeypatch.setattr(strategy_lifecycle, 'effective_config', lambda *a: config)
    monkeypatch.setattr(strategy_dependencies, 'calculation_plan', lambda *a: plan)
    monkeypatch.setattr(strategy_assets, 'live_plan', lambda *a: assets)
    monkeypatch.setattr(strategy_allocation, 'sota_definition', lambda *a: m1)
    monkeypatch.setattr(runtime, 'registered_strategy_definition', lambda k: {usd.key: usd, m1.key: m1}[k])
    monkeypatch.setattr(runtime, 'calculation_revision', lambda *a: 'recipe')
    monkeypatch.setattr(runtime, '_LOADED_CODE_HASHES', {})
    monkeypatch.setattr(runtime, 'calculation_code_hashes', lambda: {})
    monkeypatch.setattr(usd_monitored, 'load_inputs', lambda *a: inputs)
    monkeypatch.setattr(m1_monitoring, 'load_inputs', lambda *a: dict(provenance={'batch': 'audited'}))
    monkeypatch.setattr(tracked_inputs, 'publish_observed_fx', lambda *a: None)
    monkeypatch.setattr(calculation_reuse, 'numerical_revision', lambda *a: 'numeric')
    monkeypatch.setattr(calculation_reuse, 'reusable_publication', lambda *a: None)
    monkeypatch.setattr(artifact_budget, 'admit', lambda *a: {})
    monkeypatch.setattr(runtime, 'available_resources', lambda *a: dict(preparation_workers=1, workers=1))
    monkeypatch.setattr(runtime, 'published_strategies', lambda *a: {})
    monkeypatch.setattr(strategy_asset_monitoring, 'retain_idle_assets', lambda *a: [])
    def replay_usd(*args, **kwargs):
        snapshot = state(tmp_path)
        assert [(r['key'], r['status']) for r in snapshot['jobs']] == [('usd', 'running'), ('m1', 'queued')]
        assert snapshot['jobs'][0]['dependency_only']
        kwargs['progress']('Fitting USD and rolling models')
        assert state(tmp_path)['jobs'][0]['message'] == 'Fitting USD and rolling models'
        return {'inputs': {'provenance': {'usd': 'usd-input'}}}
    def replay_m1(*args, **kwargs):
        assert [r['status'] for r in state(tmp_path)['jobs']] == ['completed', 'running']
        return [], [], {'usd': 'usd-input'}
    monkeypatch.setattr(usd_monitored, 'calculate', replay_usd)
    monkeypatch.setattr(m1_monitoring, 'calculate', replay_m1)
    monkeypatch.setattr(usd_monitored, 'complete_cross_pool_reports', lambda *a: ([], [], {}))
    def publish(*args, **kwargs):
        assert state(tmp_path)['phase'] == 'publishing'
        assert state(tmp_path)['completed_count'] == 2
        raise ValueError('Publication refused')
    analytics = SimpleNamespace(latest=lambda s: None if s == runtime.SOURCE else {'version': 'audited'}, publish=publish)
    with pytest.raises(ValueError, match='Publication refused'):
        runtime.refresh_tracked_strategies(SimpleNamespace(data_dir=tmp_path), None, analytics)
    snapshot = state(tmp_path)
    assert snapshot['phase'] == 'failed' and snapshot['completed_count'] == 2
    assert 'outcome' not in snapshot
