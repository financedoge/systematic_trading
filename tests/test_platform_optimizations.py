from copy import deepcopy
from datetime import UTC, date, datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from systematic_trading.config import AppSettings
from systematic_trading.domain.pnl import PnLBaseline
from systematic_trading.market_data.analytics_store import AnalyticsStore, encode
from systematic_trading.research.analytics_projection import import_account_histories
from systematic_trading.research.calculation_reuse import numerical_revision, reusable_publication
from systematic_trading.web import api
from test_analytics_projection import MemoryAnalytics
from test_dashboard_performance import snapshot
from test_execution_recovery import isolated_postgres  # noqa: F401


@pytest.mark.parametrize('reset', [None, 'reset.json', 'backdated.json'])
@pytest.mark.parametrize('episode', [None, date(2026, 7, 15)])
def test_compact_account_reads_match_full_history_with_reset_and_funding(tmp_path, monkeypatch, reset, episode):
    settings = AppSettings(data_dir=tmp_path, analytics_enabled=False)
    snapshot(tmp_path, 'early.json', captured='2026-07-14T14:00:00Z', positions=[dict(symbol='SPY', quantity=1)])
    snapshot(tmp_path, 'reset.json', captured='2026-07-14T16:00:00Z', cash='101')
    snapshot(tmp_path, 'last.json', captured='2026-07-14T18:00:00Z', cash='103')
    snapshot(tmp_path, 'backdated.json', day='2026-07-15', captured='2026-07-14T17:00:00Z', cash='109')
    snapshot(tmp_path, 'new.json', day='2026-07-16', captured='2026-07-16T17:00:00Z', cash='111')
    # Invalid dates are still disclosed, not quietly turned into observations.
    snapshot(tmp_path, 'undated.json', day=None, captured=None)
    root = tmp_path/'live/account_snapshots'
    (root/'invalid.json').write_text('{"positions":[{"symbol":"SPY","quantity":-1}]}')
    baseline = PnLBaseline(cutoff_at=datetime(2026, 7, 14, 16, tzinfo=UTC),
        account_reset_at=datetime(2026, 7, 14, 16, tzinfo=UTC), account_snapshot_path=str(root/reset)) if reset else None
    store = SimpleNamespace(latest_pnl_baseline=lambda: baseline)
    monkeypatch.setattr(api, 'portfolio_context', lambda _: SimpleNamespace(start_date=episode))
    monkeypatch.setattr(api, '_value_account_snapshot', lambda **kw: (SimpleNamespace(
        nav_cnh=sum(p.amount for p in kw['account_snapshot'].cash)), None, None))
    expected_warnings, expected_gaps = [], []
    expected = api._account_nav_points(settings, store, expected_warnings, expected_gaps, date(2026, 7, 17))
    latest = api._latest_account_snapshot(settings, [])
    analytics = MemoryAnalytics()
    assert import_account_histories(settings, analytics)
    def pinned(table, source, version, key=None):
        assert analytics.latest(source)['version'] == version
        rows = analytics.docs[source] if table == 'documents' else analytics.rows[source]
        return [row for row in rows if key is None or row['point_key'] == key]
    analytics.pinned_rows = pinned
    analytics.current_observations = lambda *a, **kw: pytest.fail('Compact serving must not scan captures')
    monkeypatch.setattr(AnalyticsStore, 'from_settings', lambda _: analytics)
    projected = settings.model_copy(update=dict(analytics_enabled=True, market_data_store_backend='parquet'))
    warnings, gaps = [], []
    assert api._account_nav_points(projected, store, warnings, gaps, date(2026, 7, 17)) == expected
    assert gaps == expected_gaps
    assert [w for w in warnings if w.startswith('Excluded ')] == [w for w in expected_warnings if w.startswith('Excluded ')]
    assert any('Could not infer' in w for w in warnings)
    assert any('quantity' in w for w in warnings)
    assert api._latest_account_snapshot(projected, []) == latest
    assert len(json.loads(analytics.document('account-history', 'daily')[0]['payload'])['snapshots']) == 3


def test_compact_projection_corruption_fails_closed(tmp_path, monkeypatch):
    settings = AppSettings(data_dir=tmp_path, analytics_enabled=True, market_data_store_backend='parquet')
    analytics = MemoryAnalytics()
    analytics.publish('account-history', 'v1', [], [dict(point_key='latest', payload='invalid')])
    monkeypatch.setattr(AnalyticsStore, 'from_settings', lambda _: analytics)
    monkeypatch.setattr(api, '_account_snapshots', lambda *a: pytest.fail('No stale fallback after a corrupt publication'))
    warnings = []
    assert api._latest_account_snapshot(settings, warnings) == (None, None)
    assert 'unavailable' in warnings[0]


def test_native_startup_builds_compact_accounts_before_dashboard_reads(tmp_path, monkeypatch):
    from systematic_trading.research import analytics_service as service
    analytics = MemoryAnalytics()
    analytics.initialize = lambda: None
    calls = []
    monkeypatch.setattr(service, 'publish_dashboard', lambda *a: calls.append('dashboard'))
    monkeypatch.setattr(service, 'import_account_histories', lambda *a: calls.append('account'))
    for name in ('import_json_group', 'import_transactional_histories'):
        monkeypatch.setattr(service, name, lambda *a: False)
    worker = service.AnalyticsService(AppSettings(data_dir=tmp_path, market_data_store_backend='parquet'), object(), analytics)
    worker.refresh('operations')
    assert calls == ['account', 'dashboard']


def test_reuse_identity_ignores_only_catalog_ids_and_is_sensitive_to_all_inputs():
    definition = SimpleNamespace(to_dict=lambda: {'key': 'v1'})
    inputs = dict(batch='old', governed_files={'price': 'hash'}, price_through='2026-11-16',
                  m1_14={'batch': 'old', 'governed_files': {'raw': 'rawhash'}},
                  broadtrend={'batch': 'old', 'models': 'frozen'}, usd={'batch': 'usd-vintage', 'available_at': '2026-11-16'})
    key = lambda value, **kw: numerical_revision(kw.get('config', {'start': '2016'}), value,
        [definition], definition, kw.get('fx', 'fx1'), kw.get('code', {'code': 'hash'}))
    expected = key(inputs)
    changed = deepcopy(inputs)
    changed['batch'] = changed['m1_14']['batch'] = changed['broadtrend']['batch'] = 'new'
    assert key(changed) == expected
    assert inputs['batch'] == 'old'
    for group, field in [(None, 'price_through'), ('governed_files', 'price'), ('m1_14', 'governed_files'),
                         ('broadtrend', 'models'), ('usd', 'batch'), ('usd', 'available_at')]:
        value = deepcopy(changed)
        (value[group] if group else value)[field] = 'changed'
        assert key(value) != expected
    for kw in [dict(config={'start': '2017'}), dict(fx='fx2'), dict(code={'code': 'new'})]:
        assert key(changed, **kw) != expected


def test_reuse_keeps_original_evidence_and_availability_and_checks_completeness(tmp_path):
    inputs = {'batch': 'old', 'governed_files': {'file': 'hash'}}
    prior = dict(inputs=inputs, numerical_revision='key', native_runs={'strategy': 'validated'}, config={})
    documents = [dict(point_key='detail/x', payload=encode(dict(artifact_path=str(tmp_path), input_provenance=inputs))),
                 dict(point_key='report/x', payload=encode(dict(monitoring={'computedAt': 'original'})))]
    rows = [dict(point_key='signal', available_at='original', payload='123.0000', version='v1', workspace='fixture')]
    current = dict(version='v1', provenance=encode(prior), document_count=2, observation_count=1)
    analytics = SimpleNamespace(pinned_rows=lambda table, *a: deepcopy(documents if table == 'documents' else rows))
    value = reusable_publication(analytics, 'source', current, 'key', dict(inputs, batch='new'), ['x'])
    observations, copied, provenance, receipt = value
    assert observations == [dict(point_key='signal', available_at='original', payload='123.0000')]
    assert copied[:2] == documents
    assert provenance['native_runs'] == prior['native_runs']
    assert receipt['original_batch'] == 'old' and receipt['verified_batch'] == 'new'
    assert receipt['calculated_revision'] == 'v1'
    assert reusable_publication(analytics, 'source', current, 'changed', inputs, ['x']) is None
    assert reusable_publication(analytics, 'source', current, 'key', inputs, ['missing']) is None
    current['observation_count'] = 2
    with pytest.raises(ValueError, match='observation count'):
        reusable_publication(analytics, 'source', current, 'key', inputs, ['x'])


def test_calendar_cache_cannot_be_mutated_by_callers():
    from systematic_trading.live.trading_calendar import us_market_holidays, is_us_trading_day
    holidays = us_market_holidays(2026)
    holidays.clear()
    assert not is_us_trading_day(date(2026, 12, 25))
    assert is_us_trading_day(date(2026, 12, 24))
    assert not is_us_trading_day(date(2025, 1, 9))


def test_summary_status_retains_rollback_and_dates_without_shipping_preview_evidence(monkeypatch):
    from systematic_trading.web import strategy_control as controls
    from systematic_trading.execution import reconciliation
    history = [dict(at='now', kind='allocation_activated', operator='operator', reason='reviewed',
                    previous={'allocations': [{'strategy_key': 'x', 'weight': '1'}]},
                    state={'pending': {'change': {'effective_close': '2026-11-16'}}},
                    preview={'evidence': 'large result'})]
    monkeypatch.setattr(controls, 'control_state', lambda _: dict(active={'version': 'v1'}, pending=None))
    monkeypatch.setattr(controls, 'membership', lambda *a: {'monitored': []})
    monkeypatch.setattr(controls, 'control_events', lambda _: deepcopy(history))
    monkeypatch.setattr(controls, 'activation_issues', lambda *a: [])
    monkeypatch.setattr(reconciliation, 'submission_reconciliation_issues', lambda *a, **kw: [])
    store = SimpleNamespace(list_proposals=lambda: [], list_broker_order_records=lambda: [])
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(store=store, settings=AppSettings())))
    full, compact = controls.status(request), controls.status(request, summary=True)
    assert compact['history'][0]['previous'] == full['history'][0]['previous']
    assert compact['history'][0]['state'] == full['history'][0]['state']
    assert 'preview' not in compact['history'][0]
    assert full['history'][0]['preview'] == history[0]['preview']
    assert compact['calculation_status'] == full['calculation_status']


def test_operational_pool_reuses_connections_and_rolls_back_failed_transactions(isolated_postgres):
    import psycopg
    from systematic_trading.storage.postgres import PostgresConnectionConfig, PostgresStore, operational_pool
    config = PostgresConnectionConfig(database='postgres', **isolated_postgres)
    store = PostgresStore(config)
    with store._connect() as connection:
        backend = connection.info.backend_pid
        connection.execute('CREATE TABLE rollback_check(value integer)')
        connection.execute('INSERT INTO rollback_check VALUES (1)')
    with pytest.raises(RuntimeError):
        with store._connect() as connection:
            connection.execute('INSERT INTO rollback_check VALUES (2)')
            raise RuntimeError('fail transaction')
    with store._connect() as connection:
        assert connection.execute('SELECT value FROM rollback_check').fetchall() == [{'value': 1}]
    backends = set()
    for _ in range(20):
        with store._connect() as connection:
            backends.add(connection.info.backend_pid)
    assert len(backends) <= 4  # bounded reuse, not a new login for every request
    # A dead idle backend is discarded before the next transaction begins.
    with psycopg.connect(**isolated_postgres, dbname='postgres', autocommit=True) as connection:
        connection.execute('SELECT pg_terminate_backend(%s)', (backend,))
    with store._connect() as connection:
        assert connection.info.backend_pid != backend
        assert connection.execute("SHOW timezone").fetchone()['TimeZone'] == 'UTC'
    assert operational_pool(config).max_size == 4
    operational_pool(config).close()


@pytest.mark.parametrize('changed_during_verification', [False, True])
def test_refresh_reuses_complete_publication_but_rejects_a_new_batch_race(tmp_path, monkeypatch, changed_during_verification):
    from systematic_trading.research import tracked_runtime as runtime, calculation_reuse, strategy_lifecycle, strategy_dependencies, strategy_assets
    from systematic_trading.portfolio import strategy_allocation
    definition = SimpleNamespace(key='fixture', universe_key='multi_asset', scheduler='static_monthly', overlays=[],
                                 to_dict=lambda: {'key': 'fixture'})
    config = dict(schema_version=2, calculation={}, monitored_strategy_ids=['fixture'])
    plan = dict(dependency_only=[], receipt={'pins': 'unchanged'})
    assets = dict(jobs=[])
    inputs = dict(batch='new', governed_files={'price': 'hash'}, dependencies=plan['receipt'], strategy_assets=assets)
    prior = dict(inputs=dict(inputs, batch='old'), numerical_revision='key', native_runs={'fixture': 'verified'})
    current = dict(version='v1', provenance=encode(prior), document_count=2, observation_count=0)
    docs = [dict(point_key='detail/fixture', payload=encode(dict(artifact_path=str(tmp_path)))),
            dict(point_key='report/fixture', payload=encode(dict(monitoring={'computedAt': 'original'})))]
    published = []
    analytics = SimpleNamespace(
        latest=lambda source: current if source == runtime.SOURCE else {'version': 'raced' if changed_during_verification else 'new'},
        pinned_rows=lambda table, *a: docs if table == 'documents' else [],
        publish=lambda *args, **kw: published.append((args, kw)) or True)
    monkeypatch.setattr(strategy_lifecycle, 'effective_config', lambda *a: config)
    monkeypatch.setattr(strategy_dependencies, 'calculation_plan', lambda *a: plan)
    monkeypatch.setattr(strategy_assets, 'live_plan', lambda *a: assets)
    monkeypatch.setattr(strategy_allocation, 'sota_definition', lambda *a: definition)
    monkeypatch.setattr(runtime, 'registered_strategy_definition', lambda *a: definition)
    monkeypatch.setattr(runtime, 'load_tracked_inputs', lambda *a: {'provenance': deepcopy(inputs)})
    monkeypatch.setattr(calculation_reuse, 'numerical_revision', lambda *a: 'key')
    monkeypatch.setattr(runtime, 'prepare_model_schedule', lambda *a: pytest.fail('Must not refit identical inputs'))
    if changed_during_verification:
        with pytest.raises(ValueError, match='Audited batch changed'):
            runtime._refresh_tracked_strategies(AppSettings(data_dir=tmp_path), object(), analytics)
        assert not published
    else:
        assert runtime._refresh_tracked_strategies(AppSettings(data_dir=tmp_path), object(), analytics)
        assert published[0][1]['provenance']['inputs']['batch'] == 'new'
        assert published[0][1]['provenance']['native_runs'] == prior['native_runs']
        assert json.loads((tmp_path/'run/strategy-compute.json').read_text())['reused']
