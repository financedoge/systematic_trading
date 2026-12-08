import json
import os
from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from systematic_trading.config import AppSettings
from systematic_trading.domain import Currency, FXRate, PriceBar
from systematic_trading.market_data.analytics_store import AnalyticsStore, digest, encode
from systematic_trading.research.analytics_projection import extract_series, import_json_group, observation
from systematic_trading.research.market_data_view import StrategyMarketDataView
from systematic_trading.web.api import strategy_catalog, strategy_report, dashboard_performance


class MemoryAnalytics:
    def __init__(self):
        self.versions = {}
        self.rows = {}
        self.docs = {}
        self.writes = 0

    def latest(self, source):
        return self.versions.get(source)

    def publish(self, source, version, observations, documents=(), provenance=None):
        if (self.latest(source) or {}).get("version") == version:
            return False
        self.writes += 1
        self.rows[source] = observations
        self.docs[source] = documents
        self.versions[source] = dict(version=version, provenance=encode(provenance or {}),
                                     published_at="2026-09-26 00:00:00")
        return True

    def document(self, source, key):
        doc = next((d for d in self.docs.get(source, []) if d["point_key"] == key), None)
        return (doc, self.latest(source)) if doc else None

    def publication_index(self, prefix):
        return {key: value for key, value in self.versions.items() if key.startswith(prefix)}

    def publish_batch(self, sources):
        changed = False
        for source, version, rows, provenance in sources:
            changed |= self.publish(source, version, rows, provenance=provenance)
        return changed


def test_dashboard_cache_warms_before_capture_import_and_recovers_initial_failure(tmp_path, monkeypatch):
    from systematic_trading.research import analytics_service as module
    analytics = MemoryAnalytics()
    analytics.initialize = lambda: None
    calls = []
    def dashboard(*args):
        calls.append('dashboard')
        if 'account' not in calls:
            raise ValueError('Awaiting first account publication')
        return analytics.publish('dashboard-serving', 'v1', [], [dict(point_key='performance', payload='{"spot_basis":{"id":"verified"}}')])
    monkeypatch.setattr(module, 'publish_dashboard', dashboard)
    monkeypatch.setattr(module, 'import_account_histories', lambda *args: calls.append('account'))
    for name in ('import_json_group', 'import_transactional_histories'):
        monkeypatch.setattr(module, name, lambda *args: False)
    service = module.AnalyticsService(AppSettings(data_dir=tmp_path), object(), analytics)
    result = service.refresh('operations')
    assert calls == ['dashboard', 'account', 'dashboard']
    assert result['errors'] == {}
    analytics.document = lambda *args: (_ for _ in ()).throw(AssertionError('HTTP must not query storage'))
    assert service.performance_payload()['spot_basis']['id'] == 'verified'


def request(analytics, store=None):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(analytics=analytics, store=store, settings=AppSettings())))


def test_strategy_http_reads_publication_without_touching_sources(monkeypatch):
    from systematic_trading.research import strategy_lifecycle
    monkeypatch.setattr(strategy_lifecycle,"membership",lambda *args:dict(revision=0,overrides={},monitored=[]))
    analytics = MemoryAnalytics()
    analytics.publish("strategy-serving", "v1", [], [
        dict(point_key="catalog", payload=encode({"strategies": [{"strategy_id": "x"}]})),
        dict(point_key="report/x", payload="<html><body>saved result</body></html>"),
    ])
    # Membership is read separately; no broker or price-history reads are available.
    catalog = strategy_catalog(request(analytics))
    assert catalog["strategies"][0]["strategy_id"] == "x"
    assert catalog["strategies"][0]["lifecycle"] == "archived"
    assert catalog["strategies"][0]["allocation_ready"] is False
    assert catalog["analytics"]["storage"] == "clickhouse"
    report = strategy_report("x", request(analytics))
    assert b"saved result" in report.body
    assert b"/api/v1/analytics/status" in report.body
    assert b'const version="v1"' in report.body
    assert report.headers["x-analytics-version"] == "v1"
    with pytest.raises(HTTPException) as error:
        strategy_report("missing", request(analytics))
    assert error.value.status_code == 404


def test_initial_publication_missing_is_retryable_not_on_demand_recalculation():
    with pytest.raises(HTTPException) as error:
        strategy_catalog(request(MemoryAnalytics()))
    assert error.value.status_code == 503
    assert error.value.headers["Retry-After"] == "5"


def test_strategy_publication_adds_period_returns_from_existing_tracked_nav(tmp_path, monkeypatch):
    from systematic_trading.research import analytics_projection, tracked_runtime, strategy_lifecycle
    from systematic_trading.web import api

    analytics = MemoryAnalytics()
    details = {
        key: dict(strategy_id=key, lifecycle=lifecycle, report_available=False,
                  accounting_currency="USD", benchmark_series=[], nav_series=[
                      dict(trade_date=day, nav_cnh=nav) for day, nav in [
                          ("2025-10-08", "100"), ("2025-12-31", "120"),
                          ("2026-09-08", "150"), ("2026-10-08", "180")]])
        for key, lifecycle in (("tracked", "monitored"), ("paused", "archived"))
    }
    monkeypatch.setattr(analytics_projection, "strategy_inputs", lambda *args: "periods-v1")
    monkeypatch.setattr(tracked_runtime, "published_strategies", lambda *args: {
        key: (detail, {}) for key, detail in details.items()})
    monkeypatch.setattr(strategy_lifecycle, "membership", lambda *args: {"monitored": ["tracked"]})
    monkeypatch.setattr(api, "strategy_catalog", lambda *args: {"strategies": []})
    monkeypatch.setattr(tracked_runtime, "refresh_tracked_strategies",
                        lambda *args: pytest.fail("Period summaries must not replay strategies"))

    assert analytics_projection.publish_strategies(AppSettings(data_dir=tmp_path), object(), analytics)
    catalog = json.loads(analytics.document("strategy-serving", "catalog")[0]["payload"])
    for row in catalog["strategies"]:
        assert row["return_1m"] == pytest.approx(.2)
        assert row["return_ytd"] == pytest.approx(.5)
        assert row["return_1y"] == pytest.approx(.8)
        assert "nav_series" not in row
        detail = json.loads(analytics.document("strategy-serving", "detail/"+row["strategy_id"])[0]["payload"])
        assert detail["return_1m"] == row["return_1m"]
        assert detail["accounting_currency"] == "USD"
    assert "return_1m" not in details["tracked"]  # Preserve the source publication.
    assert not analytics_projection.publish_strategies(AppSettings(data_dir=tmp_path), object(), analytics)


def test_saved_strategy_reports_expose_stale_dates_even_without_job_errors():
    analytics = MemoryAnalytics()
    analytics.publish("strategy-serving", "v1", [], [
        dict(point_key="catalog", payload=encode({"strategies": []})),
        dict(point_key="report/x", payload="<html><body>saved result</body></html>"),
    ])
    req = request(analytics)
    req.app.state.analytics_service = SimpleNamespace(status=lambda: {
        "strategy_stale": True, "strategy_freshness_message": "Expected 2026-09-29; NAV 2026-09-25", "errors": {}})
    assert "NAV 2026-09-25" in strategy_catalog(req)["warnings"][0]
    assert b"Expected 2026-09-29; NAV 2026-09-25" in strategy_report("x", req).body


def test_account_reset_rejects_previously_published_performance():
    analytics = MemoryAnalytics()
    analytics.publish("dashboard-serving", "v1", [], [dict(point_key="performance", payload="{}")],
                      provenance={"baseline": "old-reset"})
    req = request(analytics, SimpleNamespace(latest_pnl_baseline=lambda: None))
    req.app.state.settings = AppSettings()
    with pytest.raises(HTTPException) as error:
        dashboard_performance(req)
    assert error.value.status_code == 503
    assert "baseline" in error.value.detail


def test_stale_performance_publication_requests_a_rebuild_and_a_short_retry(monkeypatch):
    from systematic_trading.portfolio import allocation_analytics
    analytics = MemoryAnalytics()
    analytics.publish("dashboard-serving", "v1", [], [dict(point_key="performance", payload="{}")],
                      provenance={"baseline": "none", "allocation": "allocation-a", "allocation_ledger": "old-ledger"})
    calls = []
    request_ = request(analytics, SimpleNamespace(latest_pnl_baseline=lambda: None))
    request_.app.state.analytics_service = SimpleNamespace(request_refresh=lambda **kw: calls.append(kw))
    monkeypatch.setattr(allocation_analytics, "allocation_revision", lambda store: "allocation-a")
    monkeypatch.setattr(allocation_analytics, "allocation_ledger_revision", lambda store: "new-ledger")
    with pytest.raises(HTTPException) as error:
        dashboard_performance(request_)
    assert error.value.status_code == 503
    assert error.value.headers["Retry-After"] == "2"
    assert calls == [{"reason": "performance_publication_stale"}]


def test_dated_rows_preserve_unknown_availability_and_nested_identities():
    data = {"nav_series": [{"trade_date": "2023-01-03", "nav_cnh": "100.000000000001"}],
            "features": {"SPY": {"2023-01-03": 7}},
            "fundamental": {"available_date": "2023-01-04", "period_end": "2022-12-31", "value": 5}}
    rows = extract_series(data, family="research", entity="strategy")
    assert len(rows) == 3
    nav = next(row for row in rows if row["point_key"] == "/nav_series/0")
    assert nav["available_at"] is None
    assert json.loads(nav["payload"])["nav_cnh"] == "100.000000000001"
    fundamental = next(row for row in rows if row["point_key"] == "/fundamental")
    assert fundamental["available_at"].startswith("2023-01-04")
    periods = extract_series([{"period": "2023"}, {"period": "2023-Q2"}, {"period": "2023-05"}],
                             family="metrics", entity="strategy")
    assert [row["observed_at"][:10] for row in periods] == ["2023-01-01", "2023-04-01", "2023-05-01"]


def test_dashboard_accepts_app_calculated_nav_without_legacy_extension(tmp_path, monkeypatch):
    from systematic_trading.web import api
    analytics = MemoryAnalytics()
    detail = dict(nav_series=[dict(trade_date="2026-09-25", nav_cnh="1250000")],
                  artifact_end_date="2026-09-25", warnings=[])
    analytics.publish("strategy-serving", "v1", [], [dict(
        point_key="detail/" + api.current_sota_definition().key, payload=encode(detail))])
    monkeypatch.setattr(api, "_account_nav_points", lambda *a: ([], None, None))
    monkeypatch.setattr(api, "_latest_market_data_date", lambda *a: date(2026, 9, 25))
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        settings=AppSettings(data_dir=tmp_path), store=SimpleNamespace(latest_pnl_baseline=lambda:None), strategy_analytics=analytics)))
    result = dashboard_performance(req)
    assert result.latest_strategy_data_date == date(2026, 9, 25)
    assert result.latest_strategy_nav_cnh == 1250000
    assert result.strategy_extension_count == 0


def test_failed_strategy_calculation_preserves_reports_and_other_projections(tmp_path, monkeypatch):
    from systematic_trading.research import analytics_service as module
    calls = []
    def failure(*args):
        raise ValueError("Invalid audited inputs")
    monkeypatch.setattr(module, "refresh_tracked_strategies", failure)
    for name in ("publish_strategies", "publish_dashboard", "import_json_group", "import_account_histories",
                 "import_transactional_histories", "import_lean_histories", "import_raw_market_data"):
        monkeypatch.setattr(module, name, lambda *args, label=name: calls.append(label))
    monkeypatch.setattr(module, "refresh_tracked_fx", lambda *args: False)
    service = module.AnalyticsService(AppSettings(data_dir=tmp_path), object(), SimpleNamespace(initialize=lambda: None, latest=lambda _: None, document=lambda *_: None))
    status = service.refresh()
    assert status["errors"] == {"tracked-strategies": "Invalid audited inputs"}
    alerts = [json.loads(line) for line in (tmp_path/'log/automation_alerts.jsonl').read_text().splitlines()]
    assert any(event['event_type'] == 'analytics_tracked-strategies' and event['status'] == 'error'
               and 'Invalid audited inputs' in event['message'] for event in alerts)
    assert "publish_strategies" not in calls and "publish_dashboard" in calls
    assert "import_account_histories" in calls and "import_transactional_histories" in calls


def test_deferred_strategy_calculation_is_waiting_not_an_error(tmp_path, monkeypatch):
    from systematic_trading.research import analytics_service as module
    from systematic_trading.research.tracked_runtime import CalculationDeferred

    def deferred(*args):
        raise CalculationDeferred("waiting for the backup/retention artifact lock")
    monkeypatch.setattr(module, "refresh_tracked_strategies", deferred)
    calls = []
    for name in ("publish_strategies", "publish_dashboard", "import_json_group", "import_account_histories",
                 "import_transactional_histories", "import_lean_histories", "import_raw_market_data"):
        monkeypatch.setattr(module, name, lambda *args, label=name: calls.append(label))
    monkeypatch.setattr(module, "refresh_tracked_fx", lambda *args: False)
    service = module.AnalyticsService(AppSettings(data_dir=tmp_path), object(), SimpleNamespace(
        initialize=lambda: None, latest=lambda _: None, document=lambda *_: None))
    status = service.refresh()
    assert status["errors"] == {}
    assert list(status["deferred"]) == ["tracked-strategies"]
    assert "backup/retention" in status["deferred"]["tracked-strategies"]
    alerts_path = tmp_path/'log/automation_alerts.jsonl'
    alerts = [json.loads(line) for line in alerts_path.read_text().splitlines()] if alerts_path.exists() else []
    assert not any(event['event_type'] == 'analytics_tracked-strategies' for event in alerts)
    assert "publish_strategies" in calls  # Serving is not blocked by a waiting calculation.
    # An interrupted service must still complete actual post-resume work. A
    # deferred calculation is neither an error nor successful verification.
    from datetime import UTC, datetime, timedelta
    service._status['interruption'] = dict(detected_at=(datetime.now(UTC)-timedelta(seconds=1)).isoformat(),
        pending_lanes=['research'], verified_lanes={})
    service._lane_errors['watchdog'] = {'host-interruption': 'Monitoring paused'}
    status = service.refresh('research')
    assert status['interruption']['pending_lanes'] == ['research']
    assert not status['interruption']['verified_lanes']
    assert 'host-interruption' in status['errors']
    # A later successful refresh clears the waiting marker.
    monkeypatch.setattr(module, "refresh_tracked_strategies", lambda *args: False)
    status = service.refresh('research')
    assert status["deferred"] == {} and status["errors"] == {}
    assert status['interruption']['pending_lanes'] == []
    assert status['interruption']['recovered_at']


def test_file_import_is_idempotent_and_removed_rows_disappear(tmp_path):
    analytics = MemoryAnalytics()
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    first.write_text('{"nav_series":[{"trade_date":"2023-01-03","nav_cnh":"1"}]}')
    second.write_text('{"nav_series":[{"trade_date":"2023-01-04","nav_cnh":"2"}]}')
    assert import_json_group(analytics, "test", [first, second], "research")
    assert len(analytics.rows["test"]) == 2
    assert not import_json_group(analytics, "test", [first, second], "research")
    first.write_text('{"nav_series":[{"trade_date":"2023-01-03","nav_cnh":"100"}]}')
    assert import_json_group(analytics, "test", [first], "research")
    assert len(analytics.rows["test"]) == 1
    assert "100" in analytics.rows["test"][0]["payload"]
    assert import_json_group(analytics, "test", [], "research")
    assert analytics.rows["test"] == []


def test_invalid_file_does_not_replace_previous_publication(tmp_path):
    analytics = MemoryAnalytics()
    path = tmp_path / "a.json"
    path.write_text('{"trade_date":"2023-01-03","nav_cnh":"1"}')
    import_json_group(analytics, "test", [path], "research")
    previous = analytics.latest("test")
    path.write_text('{"trade_date":')
    with pytest.raises(json.JSONDecodeError):
        import_json_group(analytics, "test", [path], "research")
    assert analytics.latest("test") == previous


def test_account_import_only_writes_new_captures_and_handles_deletion(tmp_path):
    from systematic_trading.research.analytics_projection import import_account_histories
    settings = AppSettings(data_dir=tmp_path)
    root = tmp_path / "live" / "account_snapshots"
    root.mkdir(parents=True)
    first = root / "one.json"
    first.write_text('{"as_of":"2026-09-24","cash":[],"positions":[]}')
    analytics = MemoryAnalytics()
    assert import_account_histories(settings, analytics)
    previous = analytics.writes
    assert not import_account_histories(settings, analytics)
    assert analytics.writes == previous
    (root / "two.json").write_text('{"as_of":"2026-09-25","cash":[],"positions":[]}')
    assert import_account_histories(settings, analytics)
    assert analytics.writes == previous + 2  # one capture plus readiness marker
    first.unlink()
    assert import_account_histories(settings, analytics)
    assert analytics.rows["account-history/one.json"] == []


def test_fast_account_inventory_matches_signature_contract_and_detects_changes(tmp_path):
    from systematic_trading.research.analytics_projection import account_capture_inventory, file_signature
    paths=[tmp_path/'a.json',tmp_path/'b.json']
    for path in paths:
        path.write_text('{}')
    (tmp_path/'ignored.txt').write_text('unrelated')
    (tmp_path/'directory.json').mkdir()
    inventory=account_capture_inventory(tmp_path)
    assert [p for p,_ in inventory]==paths
    assert [tuple(row) for _,row in inventory]==file_signature(paths)
    paths[0].write_text('{"changed":true}')
    assert account_capture_inventory(tmp_path)!=inventory


def test_account_changed_during_import_cannot_publish(tmp_path,monkeypatch):
    from systematic_trading.research import analytics_projection as projection
    settings=AppSettings(data_dir=tmp_path)
    root=tmp_path/'live/account_snapshots';root.mkdir(parents=True)
    path=root/'one.json';path.write_text('{"as_of":"2026-10-30"}')
    analytics=MemoryAnalytics()
    assert projection.import_account_histories(settings,analytics)
    writes=analytics.writes
    original=projection.account_capture_inventory
    calls=0
    def inventory(folder):
        nonlocal calls
        calls+=1
        if calls==2:
            path.write_text('{"as_of":"2026-10-29"}')
        return original(folder)
    monkeypatch.setattr(projection,'account_capture_inventory',inventory)
    with pytest.raises(RuntimeError,match='changed during import'):
        projection.import_account_histories(settings,analytics)
    assert analytics.writes==writes


def test_request_market_view_preserves_date_and_pair_bounds_and_refresh():
    day = date(2023, 1, 3)
    rates = [FXRate(rate_date=day + timedelta(days=i), base_currency=Currency.USD, rate=str(7 + i)) for i in range(3)]
    bars = [PriceBar(trade_date=r.rate_date, open=100, high=100, low=100, close=100, volume=1) for r in rates]
    calls = []

    def fx(base, **kwargs):
        calls.append((base, kwargs["quote_currency"]))
        return rates

    market = SimpleNamespace(list_fx_rates=fx, list_price_bars=lambda symbol: bars)
    view = StrategyMarketDataView(market)
    assert view.list_fx_rates(Currency.USD, end_date=day) == rates[:1]
    assert view.list_fx_rates(Currency.USD, start_date=day + timedelta(days=1)) == rates[1:]
    assert view.list_fx_rates(Currency.USD, end_date=day - timedelta(days=1)) == []
    assert len(calls) == 1
    view.list_fx_rates(Currency.USD, quote_currency=Currency.HKD)
    assert len(calls) == 2
    assert view.list_price_bars("spy", start_date=day, end_date=day) == bars[:1]
    rates = [FXRate(rate_date=day, base_currency=Currency.USD, rate="9")]
    assert StrategyMarketDataView(market).list_fx_rates(Currency.USD)[0].rate == 9
    assert view.list_fx_rates(Currency.USD)[0].rate == 7


def test_completed_session_cache_never_caches_current_time():
    from systematic_trading.daily_quality import completed_session, session_available_at
    day = date(2026, 9, 25)
    close = session_available_at(day)
    assert not completed_session(day, now=close - timedelta(seconds=1))
    assert completed_session(day, now=close)


@pytest.mark.skipif(os.getenv("ST_TEST_CLICKHOUSE") != "1", reason="Explicit disposable ClickHouse workspace required")
def test_clickhouse_verified_publication_replay_and_failure_isolation():
    analytics = AnalyticsStore.from_settings(AppSettings())
    analytics.workspace = "test-analytics-" + uuid4().hex
    analytics.initialize()
    rows = [observation("one", "strategy_nav", "test", {"trade_date": "2023-01-03", "nav_cnh": "100"}, "2023-01-03")]
    docs = [dict(point_key="catalog", media_type="application/json", payload='{"ok":true}')]
    execute = analytics.client.execute
    try:
        assert analytics.publish("test", "v1", rows, docs)
        assert not analytics.publish("test", "v1", rows, docs)
        assert json.loads(analytics.document("test", "catalog")[0]["payload"]) == {"ok": True}
        assert len(analytics.observations("test")) == 1

        def fail_commit(sql):
            if sql.startswith("INSERT INTO analytics.publications"):
                raise RuntimeError("simulated interrupted publication")
            return execute(sql)

        analytics.client.execute = fail_commit
        with pytest.raises(RuntimeError, match="interrupted"):
            analytics.publish("test", "v2", rows, docs)
        assert analytics.latest("test")["version"] == "v1"
        analytics.client.execute = execute
        assert analytics.publish("test", "v2", rows, docs)
        assert analytics.latest("test")["version"] == "v2"
        actual = analytics.query("SELECT lower(hex(SHA256(payload))) AS hash FROM analytics.observations FINAL WHERE "
                                 + analytics._where("test", "v2"))
        assert actual[0]["hash"] == digest(rows[0]["payload"])
        assert analytics.publish("test", "v3", [])
        assert analytics.observations("test") == []
        assert analytics.current_observations("test") == []
        query = analytics.query

        def corrupt_readback(sql):
            if "SHA256(payload)" in sql:
                return [{"point_key": "one", "hash": "wrong"}]
            return query(sql)

        analytics.query = corrupt_readback
        with pytest.raises(ValueError, match="readback mismatch"):
            analytics.publish("test", "v4", rows)
        analytics.query = query
        assert analytics.latest("test")["version"] == "v3"
        assert analytics.publish_batch([("batch/a", "v1", rows, {}), ("batch/b", "v1", [], {})])
        assert len(analytics.current_observations("batch/")) == 1
        assert analytics.latest("batch/b")["observation_count"] == 0
        older = observation("z", "pnl_snapshot", "account", {"created_at": "2026-09-25T10:00:00Z"}, "2026-09-25")
        newer = observation("a", "pnl_snapshot", "account", {"created_at": "2026-09-25T11:00:00Z"}, "2026-09-25")
        analytics.publish("pnl", "v1", [older, newer])
        assert [r["point_key"] for r in analytics.observations("pnl", family="pnl_snapshot", limit=1)] == ["a"]
    finally:
        analytics.client.execute = execute
        for table in ("observations", "documents", "publications"):
            analytics.client.execute(f"ALTER TABLE analytics.{table} DELETE WHERE workspace='{analytics.workspace}' SETTINGS mutations_sync=1")
