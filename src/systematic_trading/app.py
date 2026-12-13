from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from systematic_trading import __version__
from systematic_trading.config import AppSettings, get_settings
from systematic_trading.data.providers import ProviderRegistry
from systematic_trading.execution.broker import InteractiveBrokersAdapter
from systematic_trading.execution.twap_benchmark import TwapBenchmarkService
from systematic_trading.execution.benchmark_collection import ExecutionBenchmarkCollector
from systematic_trading.live import TradingManagementService
from systematic_trading.live.broker_pnl import BrokerPnlService
from systematic_trading.services import (
    OperationalLogger,
    PlatformHealthState,
    ServiceRuntimeSnapshot,
    build_platform_health,
    default_operational_log_path,
)
from systematic_trading.storage import create_trading_store
from systematic_trading.web.api import router
from systematic_trading.web.market_data_audit import router as market_data_audit_router
from systematic_trading.web.research_data import router as research_data_router
from systematic_trading.web.governed_data import router as governed_data_router
from systematic_trading.web.usd_data import router as usd_data_router
from systematic_trading.web.economic_data import router as economic_data_router
from systematic_trading.web.positioning_data import router as positioning_data_router
from systematic_trading.web.energy_data import router as energy_data_router
from systematic_trading.web.issuer_data import router as issuer_data_router
from systematic_trading.web.operator import router as operator_router
from systematic_trading.web.platform_actions import router as platform_actions_router
from systematic_trading.web.platform import router as platform_router


def create_app(settings: AppSettings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    store = create_trading_store(resolved_settings)
    provider_registry = ProviderRegistry(resolved_settings)
    broker = InteractiveBrokersAdapter(resolved_settings)
    operation_logger = OperationalLogger(
        path=default_operational_log_path(resolved_settings),
        service_id="operator_dashboard",
    )
    trading_management_service = (
        TradingManagementService(settings=resolved_settings, store=store)
        if resolved_settings.automation_enabled
        else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        operation_logger.info(
            "operator_lifespan_starting",
            message="Operator dashboard API lifespan starting.",
            automation_enabled=resolved_settings.automation_enabled,
            database_path=resolved_settings.database_path,
            data_dir=resolved_settings.data_dir,
            default_environment=resolved_settings.default_environment.value,
        )
        store.initialize()
        app.state.settings = resolved_settings
        app.state.store = store
        app.state.analytics = None
        app.state.analytics_service = None
        if resolved_settings.analytics_enabled and resolved_settings.market_data_store_backend in {"clickhouse", "parquet"}:
            from systematic_trading.market_data.analytics_store import AnalyticsStore
            from systematic_trading.research.analytics_service import AnalyticsService, RemoteAnalyticsServiceProxy
            app.state.analytics = AnalyticsStore.from_settings(resolved_settings)
            store.analytics = app.state.analytics
            if resolved_settings.analytics_worker_mode == "external":
                app.state.analytics_service = RemoteAnalyticsServiceProxy(resolved_settings, app.state.analytics)
            else:
                app.state.analytics_service = AnalyticsService(resolved_settings, store, app.state.analytics)
                app.state.analytics_service.start()
        app.state.provider_registry = provider_registry
        app.state.broker_health = None
        if resolved_settings.health_monitor_enabled:
            from systematic_trading.services.broker_monitor import BrokerHealthMonitor
            def broker_available(result):
                if app.state.analytics_service is not None:
                    app.state.analytics_service.request_refresh(reason="broker_reconnected")
                if trading_management_service is not None:
                    trading_management_service.request_broker_recovery(result.checked_at)
            app.state.broker_health = BrokerHealthMonitor(
                resolved_settings,
                on_available=broker_available,
                alert_notifier=getattr(app.state.analytics_service, "alert_notifier", None),
            )
        app.state.broker = broker
        app.state.twap_benchmarks = TwapBenchmarkService(resolved_settings)
        app.state.benchmark_collector = ExecutionBenchmarkCollector(
            resolved_settings, store, app.state.twap_benchmarks, app.state.analytics)
        app.state.benchmark_collector.start()
        app.state.broker_pnl = BrokerPnlService(resolved_settings)
        app.state.broker_pnl.start()
        app.state.trading_management_service = trading_management_service
        if trading_management_service is not None:
            trading_management_service.start()
            operation_logger.info(
                "automation_loop_started",
                message="Trading management automation loop started.",
            )
        if app.state.broker_health is not None:
            app.state.broker_health.start()
        yield
        if app.state.broker_health is not None:
            app.state.broker_health.close()
        app.state.benchmark_collector.close()
        if app.state.analytics_service is not None:
            app.state.analytics_service.stop()
        app.state.broker_pnl.close()
        app.state.twap_benchmarks.close()
        if trading_management_service is not None:
            trading_management_service.stop()
            operation_logger.info(
                "automation_loop_stopped",
                message="Trading management automation loop stopped.",
            )
        operation_logger.info(
            "operator_lifespan_stopped",
            message="Operator dashboard API lifespan stopped.",
        )

    app = FastAPI(
        title="Systematic Trading",
        version=__version__,
        description="Operator-focused research, backtesting, and execution toolkit.",
        lifespan=lifespan,
    )

    @app.get("/health", response_model=PlatformHealthState)
    def health() -> PlatformHealthState:
        checked_at = datetime.now(tz=UTC)
        service_overrides = {
            "operator_dashboard": ServiceRuntimeSnapshot(
                running=True,
                heartbeat_at=checked_at,
                message="Operator dashboard API responded.",
            )
        }
        service = getattr(app.state, "trading_management_service", None)
        broker_health = getattr(app.state, "broker_health", None)
        if broker_health is not None and broker_health.snapshot() is not None:
            service_overrides["ib_tws_api"] = broker_health.snapshot()
        if service is not None:
            status = service.status()
            service_overrides["trading_management_loop"] = ServiceRuntimeSnapshot(
                running=status.running,
                started_at=status.started_at,
                heartbeat_at=status.heartbeat_at,
                last_error=status.worker_last_error or status.alert_delivery_error or status.last_error
                    or (status.strategy_change_status if status.strategy_change_phase == 'blocked' else None)
                    or (status.portfolio_alignment_message if status.portfolio_alignment_status == "blocked" else None),
                message="Trading management loop status loaded from embedded worker.",
                details={
                    "pending_eod_date": status.pending_eod_date.isoformat() if status.pending_eod_date else None,
                    "pending_eod_count": len(status.pending_eod_dates),
                    "last_eod_date": status.last_eod_date.isoformat() if status.last_eod_date else None,
                    "ib_automation_consecutive_errors": status.ib_automation_consecutive_errors,
                    "ib_automation_circuit_open_until": status.ib_automation_circuit_open_until.isoformat()
                    if status.ib_automation_circuit_open_until
                    else None,
                },
            )
        result = build_platform_health(
            settings=resolved_settings,
            service_overrides=service_overrides,
            now=checked_at,
        )
        from systematic_trading.services.health import ServiceHealthState, _overall_status, benchmark_health
        collector = getattr(app.state, "benchmark_collector", None)
        if collector is not None:
            state = collector.status()
            status, message = benchmark_health(state)
            result.services.append(ServiceHealthState(service_id="execution_benchmarks", display_name="Post-trade benchmarks",
                service_type="embedded", implementation_status="active", required=False, checked_at=checked_at,
                status=status, message=message,
                details=state))
        analytics = getattr(app.state, "analytics_service", None)
        result.services = [s for s in result.services if s.service_id not in {"analytics", "alert_delivery"}]
        if analytics is not None:
            state = analytics.status()
            coverage = state.get('market_data_coverage') or dict(status='unknown',
                message='Data coverage has not been checked yet; process liveness does not establish freshness.')
            coverage_status = coverage['status']
            if coverage.get('checked_at') and (checked_at-datetime.fromisoformat(coverage['checked_at'])).total_seconds() > 180:
                coverage_status = 'error'
                coverage = dict(coverage, message='Market-data coverage monitor is stale. ' + coverage['message'])
            result.services.append(ServiceHealthState(service_id='market_data_coverage', display_name='Market data freshness and coverage',
                service_type='embedded', implementation_status='active', required=True, checked_at=checked_at,
                status=coverage_status, message=coverage['message'], details=coverage))
            if isinstance(coverage.get('daily'), dict):
                daily_detail = coverage['daily']
                result.services.append(ServiceHealthState(
                    service_id='catalog_backfill_coverage',
                    display_name='Background listed catalog backfill',
                    service_type='embedded',
                    implementation_status='active',
                    required=False,
                    checked_at=checked_at,
                    status=daily_detail.get('status', 'unknown'),
                    message=daily_detail.get('message', 'Catalog backfill status unavailable.'),
                    details=daily_detail,
                ))
            if isinstance(coverage.get('intraday'), dict):
                intraday_detail = coverage['intraday']
                result.services.append(ServiceHealthState(
                    service_id='intraday_recovery_coverage',
                    display_name='Intraday 5s recovery coverage',
                    service_type='embedded',
                    implementation_status='active',
                    required=False,
                    checked_at=checked_at,
                    status=intraday_detail.get('status', 'unknown'),
                    message=intraday_detail.get('message', 'Intraday recovery status unavailable.'),
                    details=intraday_detail,
                ))
            from systematic_trading.web.strategy_control import calculation_readiness
            readiness = calculation_readiness(state)
            result.services.append(ServiceHealthState(service_id="analytics", display_name="Strategy and account calculations",
                service_type="embedded", implementation_status="active", required=True, checked_at=checked_at,
                status="degraded" if readiness['severity'] != 'ok' else "ok",
                message=readiness['message'] + ' ' + state.get('progress', {}).get('summary', ''), details=state))
        notifiers = [
            s.alert_notifier
            for s in (service, analytics)
            if s is not None and getattr(s, "alert_notifier", None) is not None
        ]
        if notifiers:
            deliveries = [notifier.delivery_status() for notifier in notifiers]
            delivery = next((d for d in deliveries if d['status'] == 'failed'), deliveries[0])
            result.services.append(ServiceHealthState(service_id="alert_delivery", display_name="Operator alert delivery",
                service_type="embedded", implementation_status="active", required=False, checked_at=checked_at,
                status="error" if delivery["status"] == "failed" else "ok" if delivery["configured"] else "disabled",
                message=delivery.get("error") or delivery.get("configuration_issue") or "Delivery channel configured; see delivery receipts.", details=delivery))
        result.status = _overall_status(result.services)
        return result

    @app.exception_handler(Exception)
    async def api_unhandled_exception_handler(request: Request, exc: Exception):
        if not request.url.path.startswith("/api/"):
            raise exc
        operation_logger.error(
            "api_unhandled_exception",
            message=f"{type(exc).__name__}: {exc}",
            path=request.url.path,
            method=request.method,
        )
        return JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}"})

    from systematic_trading.web.strategy_control import router as strategy_control_router
    app.include_router(strategy_control_router)
    from systematic_trading.web.strategy_assets_api import router as strategy_assets_router
    app.include_router(strategy_assets_router)
    app.include_router(operator_router)
    app.include_router(platform_router)
    app.include_router(router)
    app.include_router(market_data_audit_router)
    app.include_router(research_data_router)
    app.include_router(governed_data_router)
    app.include_router(usd_data_router)
    app.include_router(economic_data_router)
    app.include_router(positioning_data_router)
    app.include_router(energy_data_router)
    app.include_router(issuer_data_router)
    app.include_router(platform_actions_router)
    return app


app = create_app()
