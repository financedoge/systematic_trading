"""Operator progress reflects actual queue transitions without altering readiness."""
from datetime import UTC, datetime, timedelta
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from systematic_trading.config import AppSettings
from systematic_trading.research import analytics_service as module
from systematic_trading.research.analytics_progress import progress_snapshot


def worker(tmp_path, monkeypatch):
    service = module.AnalyticsService(AppSettings(data_dir=tmp_path), None,
        SimpleNamespace(initialize=lambda: None), alert_notifier=SimpleNamespace(notify=lambda event: None))
    service._performance_payload = {'warm': True}
    service._thread = SimpleNamespace(is_alive=lambda: True)
    monkeypatch.setattr(service, '_load_strategy_freshness', lambda: None)
    monkeypatch.setattr(service, '_check_readiness', lambda: None)
    for name in ('_refresh_governed', '_refresh_research_etfs', '_refresh_listed_daily',
                 '_refresh_economics', '_refresh_positioning', '_refresh_energy', '_refresh_issuer_etfs'):
        monkeypatch.setattr(service, name, lambda: False)
    for name in ('refresh_tracked_fx', 'refresh_tracked_strategies', 'publish_strategies', 'refresh_signal_decay'):
        monkeypatch.setattr(module, name, lambda *args: False)
    return service


def test_live_queue_shows_completed_active_and_upcoming_then_finishes(tmp_path, monkeypatch):
    service = worker(tmp_path, monkeypatch)
    entered, release = Event(), Event()
    def blocked(*args):
        entered.set()
        assert release.wait(10)
        return True
    monkeypatch.setattr(module, 'refresh_tracked_strategies', blocked)
    thread = Thread(target=service.refresh, args=('research',))
    thread.start()
    try:
        assert entered.wait(5)
        state = service.status()['progress']
        lane = state['lanes']['research']
        assert lane['state'] == 'running'
        assert lane['completed'] == 4 and lane['total'] == 11
        assert lane['active'] == ['tracked-strategies:4']
        assert lane['queued'][0] == 'strategy-serving:5'
        assert lane['elapsed_seconds'] >= 0
        assert 'Calculate tracked strategies' in state['summary']
        service.request_refresh()
        assert service.status()['progress']['refresh_pending']
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    final = service.status()['progress']['lanes']['research']
    assert final['state'] == 'completed' and final['completed'] == final['total']
    assert not final['active'] and not final['queued']
    assert lane['state'] == 'running' and lane['completed'] == 4  # detached snapshot


@pytest.mark.parametrize('exception,expected', [(ValueError('Bad audited input'), 'failed'),
    (module.CalculationDeferred('Backup artifact lock is busy'), 'waiting')])
def test_failure_and_lock_wait_are_explicit_without_claiming_success(tmp_path, monkeypatch, exception, expected):
    service = worker(tmp_path, monkeypatch)
    def fail(*args):
        raise exception
    monkeypatch.setattr(module, 'refresh_tracked_strategies', fail)
    result = service.refresh('research')
    lane = result['progress']['lanes']['research']
    assert lane['state'] == expected
    assert lane['steps'][4]['state'] == expected
    assert lane['steps'][4]['message'] == str(exception)
    assert lane['completed'] < lane['total']
    if expected == 'failed':
        assert lane['steps'][5]['state'] == 'skipped'
        assert result['errors']['tracked-strategies'] == str(exception)
    else:
        assert result['deferred']['tracked-strategies'] == str(exception)


def test_initialization_failure_and_stop_do_not_leave_phantom_running_work(tmp_path, monkeypatch):
    service = worker(tmp_path, monkeypatch)
    def fail():
        raise OSError('Database unavailable')
    service.analytics.initialize = fail
    with pytest.raises(OSError):
        service.refresh('research')
    lane = service.status()['progress']['lanes']['research']
    assert lane['state'] == 'failed' and lane['message'] == 'Database unavailable'
    service.analytics.initialize = lambda: None
    service._stop.set()
    lane = service.refresh('research')['progress']['lanes']['research']
    assert lane['state'] == 'stopped' and not lane['active'] and not lane['queued']
    assert all(s['state'] == 'cancelled' for s in lane['steps'])


def test_attempt_identity_restart_and_worker_stop_never_reanimate_old_queue():
    now = datetime.now(UTC)
    started = (now - timedelta(seconds=100)).isoformat()
    lanes = {'research': dict(state='running', started_at=started, updated_at=started,
        steps=[dict(id='tracked-strategies:4', name='Calculate tracked strategies', state='running', started_at=started)])}
    compute = dict(phase='running_backtests', started_at=(now-timedelta(seconds=90)).isoformat(), updated_at=started,
        jobs=[dict(key='a', label='Strategy A', status='running', started_at=started),
              dict(key='b', label='Strategy B', status='queued')])
    def snapshot(lanes, running=True):
        return progress_snapshot(lanes, compute, now=now, running={'research': running})
    result = snapshot(lanes)
    assert result['calculation']['current'] and result['calculation']['state'] == 'running'
    assert result['calculation']['total'] == 2 and result['calculation']['completed_count'] == 0
    assert 'Strategy A' in result['summary']
    restarted = snapshot({})['calculation']
    assert not restarted['current'] and restarted['state'] == 'interrupted'
    assert restarted['jobs'][0]['status'] == 'interrupted'
    stopped = snapshot(lanes, False)
    assert stopped['lanes']['research']['state'] == 'stopped'
    assert stopped['calculation']['state'] == 'interrupted'
    assert compute['jobs'][0]['status'] == 'running'
    compute['started_at'] = (now-timedelta(days=1)).isoformat()
    assert not snapshot(lanes)['calculation']['current']


@pytest.mark.parametrize('bad_start', [None, 'not-a-date', '2026-12-01T00:00:00', '2099-01-01T00:00:00+00:00'])
def test_legacy_or_invalid_receipt_timestamp_cannot_be_current(bad_start):
    now = datetime.now(UTC)
    result = progress_snapshot({}, dict(phase='running_backtests', started_at=bad_start), now=now, running={})
    assert not result['calculation']['current']
    assert result['calculation']['state'] == 'interrupted'


def test_completed_attempt_elapsed_is_frozen_and_zero_jobs_have_no_percentage():
    now = datetime.now(UTC)
    compute = dict(phase='complete', outcome='unchanged', started_at=(now-timedelta(seconds=100)).isoformat(),
        updated_at=(now-timedelta(seconds=80)).isoformat(), jobs=[])
    result = progress_snapshot({}, compute, now=now, running={})['calculation']
    assert result['elapsed_seconds'] == 20
    assert result['total'] == 0 and result['completed_count'] == 0
    assert 'percent' not in result


@pytest.mark.parametrize('receipt', [[], {'jobs': ['bad']}, {'jobs': {}},
    {'jobs': [{'status': [], 'finished_at': 'invalid'}], 'phase': []},
    {'jobs': [{'status': 'running', 'finished_at': 'invalid'}], 'phase': 'running_backtests'}])
def test_corrupt_but_parseable_compute_receipt_cannot_break_health(tmp_path, monkeypatch, receipt):
    service = worker(tmp_path, monkeypatch)
    path = tmp_path / 'run/strategy-compute.json'
    path.parent.mkdir()
    path.write_text(json.dumps(receipt), encoding='utf8')
    state = service.status()
    assert state['progress']['summary']
    if state['progress']['calculation']:
        assert not state['progress']['calculation']['current']
