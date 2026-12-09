from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import os
from types import SimpleNamespace

from fastapi.testclient import TestClient

from systematic_trading.config import AppSettings
from systematic_trading.research import analytics_service as module
from systematic_trading.runtime_io import atomic_json


def test_remote_analytics_proxy_reads_live_state_and_detects_stale_or_dead_worker(tmp_path):
    settings = AppSettings(data_dir=tmp_path, analytics_worker_mode="external")
    proxy = module.RemoteAnalyticsServiceProxy(settings, analytics=None)

    assert proxy.status()["running"] is False
    assert "analytics_worker" in proxy.status()["errors"]

    state_path = tmp_path / "run/analytics_worker.state.json"
    atomic_json(
        state_path,
        {
            "running": True,
            "research_running": True,
            "operations_running": True,
            "archives_running": True,
            "watchdog_running": True,
            "worker_pid": os.getpid(),
            "updated_at": datetime.now(UTC).isoformat(),
            "errors": {},
        },
    )
    live = proxy.status()
    assert live["running"] is True
    assert live["worker_mode"] == "external"
    assert "analytics_worker" not in live["errors"]

    # Stale heartbeat marks worker unavailable even if file says running=True.
    atomic_json(
        state_path,
        {
            "running": True,
            "worker_pid": os.getpid(),
            "updated_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
            "errors": {},
        },
    )
    stale = proxy.status()
    assert stale["running"] is False
    assert "analytics_worker" in stale["errors"]

    # Dead/nonexistent PID also marks worker unavailable.
    atomic_json(
        state_path,
        {
            "running": True,
            "worker_pid": 99999999,
            "updated_at": datetime.now(UTC).isoformat(),
            "errors": {},
        },
    )
    dead = proxy.status()
    assert dead["running"] is False
    assert "analytics_worker" in dead["errors"]


def test_external_refresh_request_triggers_analytics_worker_once(tmp_path):
    settings = AppSettings(data_dir=tmp_path)
    worker = module.AnalyticsService(settings, object(), None)
    proxy = module.RemoteAnalyticsServiceProxy(settings, analytics=None)

    assert proxy.request_refresh(reason="ui_button") == {"queued": True, "owner": "application"}
    worker._poll_external_refresh_request()
    assert worker._wake.is_set()
    assert worker.status()["refresh_reason"] == "ui_button"

    worker._wake.clear()
    worker._poll_external_refresh_request()
    assert not worker._wake.is_set()


def test_remote_proxy_performance_payload_caches_and_applies_spot_cash(tmp_path, monkeypatch):
    from systematic_trading.research import spot_performance

    settings = AppSettings(data_dir=tmp_path, analytics_worker_mode="external")
    calls = []
    monkeypatch.setattr(
        spot_performance,
        "refresh_spot_cash",
        lambda _settings, payload: calls.append(payload) or {**payload, "spot_applied": True},
    )
    analytics = SimpleNamespace(
        latest=lambda source: {"version": "v1"} if source == "dashboard-serving" else None,
        document=lambda source, key: ({"payload": json.dumps({"nav": "100"})}, {"version": "v1"}),
    )
    proxy = module.RemoteAnalyticsServiceProxy(settings, analytics)
    first = proxy.performance_payload()
    second = proxy.performance_payload()
    assert first == {"nav": "100", "spot_applied": True}
    assert second == first
    assert len(calls) == 1


def test_create_app_uses_remote_proxy_in_external_mode(tmp_path, monkeypatch):
    from systematic_trading.app import create_app
    from systematic_trading.market_data.analytics_store import AnalyticsStore

    monkeypatch.setattr(AnalyticsStore, "from_settings", lambda _s: SimpleNamespace(latest=lambda *a: None))
    settings = AppSettings(
        data_dir=tmp_path,
        transactional_store_backend="sqlite",
        database_path=tmp_path / "app.db",
        market_data_store_backend="parquet",
        analytics_enabled=True,
        analytics_worker_mode="external",
        ib_pnl_enabled=False,
        health_monitor_enabled=False,
        execution_benchmark_collection_enabled=False,
        automation_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        assert isinstance(client.app.state.analytics_service, module.RemoteAnalyticsServiceProxy)
        health_res = client.get("/health")
        assert health_res.status_code == 200
        assert "alert_delivery" in [s["service_id"] for s in health_res.json()["services"]]
        res = client.post("/api/v1/strategies/refresh")
        assert res.status_code == 200
        assert res.json() == {"queued": True, "owner": "application"}
        assert (tmp_path / "run/analytics_refresh_request.json").exists()


def test_native_analytics_heals_receipted_retired_governed_head_only(tmp_path):
    from systematic_trading.lean.contracts import sha256
    from systematic_trading.market_data.native_analytics import NativeAnalyticsStore
    from systematic_trading.storage.artifact_retention import record_retirement

    gov_dir = tmp_path / "governance"
    fallback_dir = gov_dir / "listed-2026-12-07-aaaaaaaaaaaa"
    fallback_dir.mkdir(parents=True)
    (fallback_dir / "manifest.json").write_text("{}", encoding="utf-8")
    fallback_version = sha256(fallback_dir / "manifest.json")

    retired_dir = gov_dir / "listed-2026-12-07-bbbbbbbbbbbb"
    missing_head_row = {
        "source_id": "governance/catalog",
        "version": "1" * 64,
        "provenance": json.dumps({"root": str(retired_dir)}),
    }
    fallback_row = {
        "source_id": "governance/catalog",
        "version": fallback_version,
        "provenance": json.dumps({"root": str(fallback_dir)}),
    }

    published_calls = []

    class FakeStore(NativeAnalyticsStore):
        def __init__(self):
            self.workspace = "ws"

        def publications(self, source_id):
            assert source_id == "governance/catalog"
            return [missing_head_row, fallback_row]

        def publish(self, source_id, version, observations, documents=(), *, provenance=None):
            published_calls.append((source_id, version, observations))
            return True

        def publication(self, source_id, version=None, *, connection=None):
            if version == fallback_version:
                return fallback_row
            return missing_head_row

    store = FakeStore()

    # Without a retirement receipt, unreceipted missing directory is never masked.
    assert store._heal_retired_governed_head(missing_head_row) is missing_head_row
    assert published_calls == []

    # With a valid retirement receipt, the head advances atomically to the verified fallback.
    record_retirement(
        tmp_path,
        {"manifest_sha256": "c" * 64, "guard": {}},
        {"path": str(retired_dir), "reason": "retired test head", "inventory": {}},
        status="retired",
    )
    healed = store._heal_retired_governed_head(missing_head_row)
    assert healed is fallback_row
    assert published_calls == [("governance/catalog", fallback_version, [])]
