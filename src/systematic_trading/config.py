from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from decimal import Decimal
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from systematic_trading.domain.enums import Currency, OrderEnvironment


class AppSettings(BaseSettings):
    require_governed_decision_inputs: bool = True
    governed_refresh_enabled: bool = True
    research_etf_recorder_config_path: Path = Path("config/research-etf-recorders.json")
    economic_recorder_config_path: Path = Path("config/economic-recorders.json")
    positioning_recorder_config_path: Path = Path("config/positioning-recorders.json")
    energy_recorder_config_path: Path = Path("config/energy-recorders.json")
    issuer_etf_recorder_config_path: Path = Path("config/issuer-etf-recorders.json")
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="ST_",
        extra="ignore",
    )

    app_name: str = "systematic-trading"
    base_currency: Currency = Currency.CNH
    default_environment: OrderEnvironment = OrderEnvironment.PAPER

    ib_host: str = "127.0.0.1"
    ib_paper_port: int = 7497
    ib_live_port: int = 7496
    ib_paper_username: str | None = None
    ib_gateway_auto_reload_enabled: bool = False
    ib_gateway_path: Path | None = None
    ib_ibc_path: Path = Path("C:/IBC")
    ib_gateway_reload_cooldown_seconds: int = Field(default=300, ge=60)
    ib_gateway_max_reloads_per_hour: int = Field(default=3, ge=1, le=6)
    ib_gateway_startup_timeout_seconds: int = Field(default=90, ge=15, le=300)
    ib_gateway_auto_restart_time: str = "23:45"
    ib_client_id: int = 101
    ib_market_data_client_id: int | None = None
    ib_execution_sync_client_id: int | None = None
    ib_account_snapshot_client_id: int | None = None
    ib_health_client_id: int | None = None
    ib_reconciliation_client_id: int | None = None
    ib_fx_client_id: int | None = None
    ib_benchmark_client_id: int | None = None
    execution_benchmark_collection_enabled: bool = True
    execution_benchmark_refresh_seconds: int = Field(default=30, ge=15)
    execution_benchmark_max_pending: int = Field(default=4, ge=1, le=8)
    ib_pnl_enabled: bool = True
    health_monitor_enabled: bool = True
    ib_pnl_client_id: int | None = None
    ib_pnl_account: str | None = None
    ib_pnl_stale_seconds: int = Field(default=15, ge=2)
    ib_pnl_reconnect_seconds: int = Field(default=30, ge=5)

    data_dir: Path = Path("var")
    database_path: Path = Path("var/systematic_trading.db")
    transactional_store_backend: str = "postgres"
    market_data_store_backend: str = "parquet"
    lean_runtime_backend: str = "native"
    market_data_storage_policy_path: Path = Path("config/market-data-storage.json")
    strategy_monitoring_config_path: Path = Path("config/strategy-monitoring.json")
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_database: str = "systematic_trading"
    postgres_app_user: str = "st_app"
    postgres_app_password: str | None = None
    postgres_migrator_user: str = "st_migrator"
    postgres_migrator_password: str | None = None
    postgres_owner_role: str = "st_owner"
    postgres_sslmode: str = "prefer"
    app_postgre_db_password: str | None = None
    migrator_postgre_db_password: str | None = None
    owner_postgre_db_password: str | None = None
    readonly_postgre_db_password: str | None = None
    clickhouse_http_url: str = "http://127.0.0.1:8123"
    clickhouse_database: str = "systematic_trading"
    clickhouse_user: str = "st_app"
    clickhouse_password: str = "local-dev-change-me"
    analytics_enabled: bool = True
    analytics_worker_mode: Literal["embedded", "external"] = "embedded"
    native_analytics_root: Path = Path("D:/systematic_trading_data/analytics")
    external_data_root: Path = Path("D:/systematic_trading_data")
    analytics_workspace: str | None = None
    analytics_refresh_seconds: int = Field(default=60, ge=15)

    automation_enabled: bool = False
    automation_timezone: str = "America/New_York"
    automation_after_close_time: str = "16:20"
    automation_loop_interval_seconds: int = 15
    automation_execution_poll_seconds: int = 60
    automation_eod_retry_seconds: int = 300
    automation_ib_error_breaker_threshold: int = 3
    automation_ib_error_breaker_cooldown_seconds: int = 1800
    automation_queue_rebalance: bool = True
    automation_rebalance_drift_threshold: Decimal = Field(default=Decimal("0.02"), ge=0, le=1)
    automation_market_data_carry_forward: bool = False
    automation_market_data_carry_forward_max_calendar_days: int = 4
    execution_twap_start_time: str = "09:30"
    execution_twap_end_time: str = "10:00"
    execution_rebalance_timeout_minutes: int = 30
    automation_alert_dedupe_seconds: int = 3600
    automation_alert_smtp_host: str | None = None
    automation_alert_smtp_port: int = 587
    automation_alert_smtp_username: str | None = None
    automation_alert_smtp_password: str | None = None
    automation_alert_smtp_use_tls: bool = True
    automation_alert_smtp_timeout_seconds: int = 25
    automation_alert_email_from: str | None = None
    automation_alert_email_to: str | None = None

    primary_eod_provider: str = "UNSET"
    primary_eod_api_key: str | None = None
    tushare_token_path: Path = Path("tushare_token.txt")
    openai_api_key: str | None = None
    sec_user_agent: str = "systematic-trading/0.1"


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    return AppSettings()
