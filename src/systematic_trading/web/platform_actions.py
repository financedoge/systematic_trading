from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from systematic_trading.config import AppSettings
from systematic_trading.domain.enums import OrderEnvironment
from systematic_trading.execution.ib_gateway_launcher import gateway_readiness

router = APIRouter(prefix="/api/v1")
REPO_ROOT = Path(__file__).resolve().parents[3]


class ServiceActionInfo(BaseModel):
    service_id: str
    restartable: bool
    reason: str | None = None


class ServiceActionCatalog(BaseModel):
    services: list[ServiceActionInfo] = Field(default_factory=list)


class ServiceActionResult(BaseModel):
    service_id: str
    action: str
    status: str
    started_at: datetime
    completed_at: datetime
    commands: list[str] = Field(default_factory=list)
    stdout: list[str] = Field(default_factory=list)
    stderr: list[str] = Field(default_factory=list)


_RESTARTABLE_SERVICES = {
    "nats_jetstream": {
        "commands": [
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO_ROOT / "scripts" / "stop_nats_jetstream.ps1")],
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO_ROOT / "scripts" / "start_nats_jetstream.ps1")],
            [sys.executable, str(REPO_ROOT / "scripts" / "configure_nats_stream.py"), "--nats-url", "nats://127.0.0.1:4222"],
        ]
    },
    "market_data_recorder": {
        "commands": [
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO_ROOT / "scripts" / "stop_market_data_recorder.ps1")],
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO_ROOT / "scripts" / "start_market_data_recorder_service.ps1")],
        ]
    },
}

_DISABLED_REASONS = {
    "native_analytics": "Parquet/DuckDB runs inside the application; there is no analytical server to restart.",
    "postgres_transactional": "Postgres is an external database service; restart it outside the trading API.",
    "operator_dashboard": "The operator API cannot safely restart its own hosting process from inside a request.",
    "event_outbox_dispatcher": "Dispatcher lifecycle is tied to the operator dashboard startup script.",
    "trading_management_loop": "The management loop is embedded in the operator API; restart the operator supervisor instead.",
    "ib_tws_api": "TWS/Gateway login and 2FA recovery must be handled by the operator.",
}


def _active_settings(request: Request | None = None) -> AppSettings:
    if request is not None:
        state = getattr(getattr(request, "app", None), "state", None)
        found = getattr(state, "settings", None)
        if found is not None:
            return found
    return AppSettings()


def _ib_gateway_restart_spec(settings: AppSettings) -> dict[str, Any] | None:
    if settings.default_environment != OrderEnvironment.PAPER or not settings.ib_gateway_auto_reload_enabled:
        return None
    if not gateway_readiness(settings)["ready_to_reload"]:
        return None
    return {
        "commands": [
            [sys.executable, str(REPO_ROOT / "scripts" / "start_ib_paper_gateway.py"), "--reload", "--json"],
        ]
    }


@router.get("/platform/service-actions", response_model=ServiceActionCatalog)
def platform_service_actions(request: Request) -> ServiceActionCatalog:
    settings = _active_settings(request)
    ib_spec = _ib_gateway_restart_spec(settings)
    service_ids = [
        "nats_jetstream",
        "postgres_transactional",
        "ib_tws_api",
        "native_analytics",
        "operator_dashboard",
        "event_outbox_dispatcher",
        "trading_management_loop",
        "market_data_recorder",
    ]
    return ServiceActionCatalog(
        services=[
            ServiceActionInfo(
                service_id=service_id,
                restartable=(service_id in _RESTARTABLE_SERVICES) or (service_id == "ib_tws_api" and ib_spec is not None),
                reason=(
                    None
                    if (service_id in _RESTARTABLE_SERVICES or (service_id == "ib_tws_api" and ib_spec is not None))
                    else _DISABLED_REASONS.get(service_id, "No local restart action is configured.")
                ),
            )
            for service_id in service_ids
        ]
    )


@router.post("/platform/services/{service_id}/restart", response_model=ServiceActionResult)
def restart_platform_service(service_id: str, request: Request) -> ServiceActionResult:
    if service_id=='clickhouse_columnar':
        raise HTTPException(status_code=400,detail='ClickHouse is retired in the native platform profile.')
    settings = _active_settings(request)
    spec = _RESTARTABLE_SERVICES.get(service_id)
    if service_id == "ib_tws_api":
        spec = _ib_gateway_restart_spec(settings)
    if spec is None:
        reason = _DISABLED_REASONS.get(service_id, "No local restart action is configured.")
        raise HTTPException(status_code=400, detail=reason)
    started_at = datetime.now(tz=UTC)
    stdout: list[str] = []
    stderr: list[str] = []
    commands: list[str] = []
    for command in spec["commands"]:
        commands.append(" ".join(command))
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if result.stdout:
            stdout.append(result.stdout.strip())
        if result.stderr:
            stderr.append(result.stderr.strip())
        if result.returncode != 0:
            completed_at = datetime.now(tz=UTC)
            raise HTTPException(
                status_code=500,
                detail={
                    "service_id": service_id,
                    "command": " ".join(command),
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                },
            )
    completed_at = datetime.now(tz=UTC)
    return ServiceActionResult(
        service_id=service_id,
        action="restart",
        status="completed",
        started_at=started_at,
        completed_at=completed_at,
        commands=commands,
        stdout=stdout,
        stderr=stderr,
    )


@router.get("/broker/gateway-status")
def broker_gateway_status(request: Request) -> dict[str, Any]:
    return gateway_readiness(_active_settings(request))


@router.get("/experiments/ledger")
def experiment_ledger_status(request: Request, limit: int = 50) -> dict[str, Any]:
    settings = _active_settings(request)
    try:
        from systematic_trading.experiments.ledger import ExperimentLedger

        ledger = ExperimentLedger.from_settings(settings)
        capped = max(1, min(limit, 200))
        return {
            "available": True,
            "backend": ledger.backend,
            "runs": ledger.list_runs()[:capped],
            "promotions": ledger.list_states(),
        }
    except Exception as exc:
        return {
            "available": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "runs": [],
            "promotions": [],
        }
