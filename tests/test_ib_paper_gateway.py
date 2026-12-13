"""Tests for Phase 4 paper-only IB Gateway keyring vault, IBC reload guard, and endpoints."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from systematic_trading.config import AppSettings
from systematic_trading.domain.enums import OrderEnvironment
from systematic_trading.execution import ib_credentials, ib_gateway_launcher
from systematic_trading.execution.ib_health import IBTwsHealthProbeResult
from systematic_trading.services import broker_monitor


class MemoryKeyring:
    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def get_keyring(self) -> object:
        return self

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self._store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self._store:
            raise KeyError("missing")
        del self._store[(service, username)]


def _setup_paper_dirs(tmp_path: Path, *, win: bool = True) -> tuple[Path, Path]:
    gw_base = tmp_path / "Jts" / "ibgateway"
    (gw_base / "1045" / "jars").mkdir(parents=True)
    (gw_base / "1050" / "jars").mkdir(parents=True)
    if win:
        (gw_base / "1045" / "ibgateway.exe").write_text("exe", encoding="utf-8")
        (gw_base / "1050" / "ibgateway.exe").write_text("exe", encoding="utf-8")
    else:
        (gw_base / "1050" / "ibgateway").write_text("bin", encoding="utf-8")

    ibc_dir = tmp_path / "IBC"
    (ibc_dir / "scripts").mkdir(parents=True)
    (ibc_dir / "IBC.jar").write_text("jar", encoding="utf-8")
    (ibc_dir / "scripts" / ("StartIBC.bat" if win else "ibcstart.sh")).write_text("echo ok", encoding="utf-8")
    return gw_base / "1050", ibc_dir


def test_credential_vault_roundtrip_and_masking(tmp_path: Path) -> None:
    kr = MemoryKeyring()
    with pytest.raises(ValueError, match="username"):
        ib_credentials.set_paper_password("  ", "secret", keyring_backend=kr)
    with pytest.raises(ValueError, match="password"):
        ib_credentials.set_paper_password("paperuser", "", keyring_backend=kr)

    ib_credentials.set_paper_password("paperuser", "super-secret-pw", keyring_backend=kr)
    assert ib_credentials.has_paper_password("paperuser", keyring_backend=kr) is True
    assert ib_credentials.get_paper_password("paperuser", keyring_backend=kr) == "super-secret-pw"

    settings = AppSettings(data_dir=tmp_path, ib_paper_username="paperuser")
    status = ib_credentials.credential_status(settings, keyring_backend=kr)
    assert status["ready"] is True
    assert status["username_hint"] == "pa***"
    assert "super-secret-pw" not in json.dumps(status)

    assert ib_credentials.delete_paper_password("paperuser", keyring_backend=kr) is True
    assert ib_credentials.delete_paper_password("paperuser", keyring_backend=kr) is False
    with pytest.raises(ValueError, match="No IB paper password found"):
        ib_credentials.get_paper_password("paperuser", keyring_backend=kr)


def test_paper_gateway_settings_refuses_live_env_and_live_ports(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="live auto-login is disabled"):
        ib_gateway_launcher.validate_paper_gateway_settings(
            AppSettings(data_dir=tmp_path, default_environment=OrderEnvironment.LIVE)
        )
    for port in (7496, 4001):
        with pytest.raises(ValueError, match="live/unsafe port"):
            ib_gateway_launcher.validate_paper_gateway_settings(
                AppSettings(data_dir=tmp_path, ib_paper_port=port)
            )
    with pytest.raises(ValueError, match="live/unsafe port"):
        ib_gateway_launcher.validate_paper_gateway_settings(
            AppSettings(data_dir=tmp_path, ib_paper_port=5000, ib_live_port=5000)
        )


def test_detect_gateway_picks_highest_version_and_supports_posix(tmp_path: Path) -> None:
    gw_dir, ibc_dir = _setup_paper_dirs(tmp_path, win=True)
    settings_win = AppSettings(data_dir=tmp_path, ib_gateway_path=gw_dir.parent, ib_ibc_path=ibc_dir)
    detected_win = ib_gateway_launcher.detect_ib_gateway(settings_win, is_windows=True)
    assert detected_win["found"] is True
    assert detected_win["major_version"] == "1050"
    assert Path(detected_win["tws_path"]) == tmp_path / "Jts"
    assert ib_gateway_launcher.detect_ibc(settings_win, is_windows=True)["found"] is True

    gw_posix, ibc_posix = _setup_paper_dirs(tmp_path / "mac", win=False)
    (gw_posix / "jts.ini").write_text("[IBGateway]\n", encoding="utf-8")
    settings_posix = AppSettings(data_dir=tmp_path, ib_gateway_path=gw_posix, ib_ibc_path=ibc_posix)
    detected_posix = ib_gateway_launcher.detect_ib_gateway(settings_posix, is_windows=False)
    assert detected_posix["found"] is True
    assert detected_posix["major_version"] == "1050"
    assert Path(detected_posix["settings_path"]) == gw_posix
    assert ib_gateway_launcher.detect_ibc(settings_posix, is_windows=False)["found"] is True


def test_ephemeral_ibc_config_writes_paper_mode_and_cleans_up_on_error(tmp_path: Path) -> None:
    settings = AppSettings(data_dir=tmp_path, ib_paper_port=4002, ib_paper_username="paperuser")
    seen_paths: list[Path] = []
    with pytest.raises(RuntimeError, match="boom"):
        with ib_gateway_launcher._ephemeral_ibc_config(settings, username="paperuser", password="secret-pw") as cfg:
            seen_paths.append(cfg)
            text = cfg.read_text(encoding="utf-8")
            assert "TradingMode=paper" in text
            assert "IbLoginId=paperuser" in text
            assert "IbPassword=secret-pw" in text
            assert "OverrideTwsApiPort=4002" in text
            raise RuntimeError("boom")
    assert not seen_paths[0].exists()
    assert not seen_paths[0].parent.exists()


def test_reload_paper_gateway_happy_path_cooldown_cap_and_non_du_rejection(tmp_path: Path) -> None:
    gw_dir, ibc_dir = _setup_paper_dirs(tmp_path, win=True)
    kr = MemoryKeyring()
    ib_credentials.set_paper_password("paperuser", "secret-pw", keyring_backend=kr)
    settings = AppSettings(
        data_dir=tmp_path,
        ib_paper_port=4002,
        ib_paper_username="paperuser",
        ib_gateway_path=gw_dir,
        ib_ibc_path=ibc_dir,
        ib_gateway_reload_cooldown_seconds=300,
        ib_gateway_max_reloads_per_hour=2,
        ib_gateway_startup_timeout_seconds=30,
    )

    # Dry-run never spawns or writes ephemeral config
    dry = ib_gateway_launcher.reload_paper_gateway(settings, force=True, dry_run=True, keyring_backend=kr, is_windows=True)
    assert dry["status"] == "dry_run"
    assert dry["trading_mode"] == "paper"
    assert "/Mode:paper" in dry["command"]
    assert any(part.startswith("/Config:") for part in dry["command"])
    assert any(part.startswith("/TwsSettingsPath:") for part in dry["command"])
    assert not any(part.startswith("/LogPath:") or part.startswith("/IbcIni:") for part in dry["command"])
    assert not (tmp_path / "run" / "ibc_ephemeral").exists()

    # Early-exit IBC process fails fast with log diagnostics instead of waiting full timeout
    def failing_spawn(cmd, log_path):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("Error: Invalid parameter '/Bogus'\n", encoding="utf-8")
        return SimpleNamespace(poll=lambda: 1003)

    with pytest.raises(RuntimeError, match="exited early \\(code=1003\\).*Invalid parameter"):
        ib_gateway_launcher.reload_paper_gateway(
            settings,
            ignore_cooldown=True,
            keyring_backend=kr,
            probe_fn=lambda _: IBTwsHealthProbeResult(
                environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=False, message="down"
            ),
            spawn_fn=failing_spawn,
            sleep_fn=lambda _: None,
            now_fn=lambda: datetime(2026, 12, 13, 14, 0, tzinfo=UTC),
            is_windows=True,
        )
    # Reset reload state so cooldown/cap test starts clean
    ib_gateway_launcher.reload_state_path(settings).unlink(missing_ok=True)

    # Non-DU account on live port is rejected immediately
    bad_probe = lambda s: IBTwsHealthProbeResult(  # noqa: E731
        environment=OrderEnvironment.PAPER, host=s.ib_host, port=s.ib_paper_port, client_id=151,
        ok=True, message="connected", managed_accounts=["U9999999"],
    )
    with pytest.raises(RuntimeError, match="non-paper managed account"):
        ib_gateway_launcher.reload_paper_gateway(settings, probe_fn=bad_probe, keyring_backend=kr, is_windows=True)

    # Already healthy short-circuit
    ok_probe = lambda s: IBTwsHealthProbeResult(  # noqa: E731
        environment=OrderEnvironment.PAPER, host=s.ib_host, port=s.ib_paper_port, client_id=151,
        ok=True, message="connected", managed_accounts=["DU8959779"],
    )
    healthy = ib_gateway_launcher.reload_paper_gateway(settings, probe_fn=ok_probe, keyring_backend=kr, is_windows=True)
    assert healthy["status"] == "already_healthy"
    assert healthy["reloaded"] is False

    # Happy-path reload: probe fails first, then succeeds after spawn
    probes = iter([
        IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=False, message="down"),
        IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=False, message="booting"),
        IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=True, message="ready", managed_accounts=["DU8959779"]),
    ])
    spawned = []
    t0 = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)
    reloaded = ib_gateway_launcher.reload_paper_gateway(
        settings,
        keyring_backend=kr,
        probe_fn=lambda _: next(probes),
        spawn_fn=lambda cmd, log_path: spawned.append((cmd, log_path)),
        sleep_fn=lambda _: None,
        now_fn=lambda: t0,
        is_windows=True,
    )
    assert reloaded["status"] == "reloaded"
    assert reloaded["reloaded"] is True
    assert len(spawned) == 1
    assert list((tmp_path / "run" / "ibc_ephemeral").iterdir()) == []

    # Cooldown prevents immediate retry
    down_probe = lambda _: IBTwsHealthProbeResult(  # noqa: E731
        environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=False, message="down",
    )
    cooled = ib_gateway_launcher.reload_paper_gateway(
        settings,
        keyring_backend=kr,
        probe_fn=down_probe,
        spawn_fn=lambda *a: pytest.fail("Cooldown must prevent spawn"),
        now_fn=lambda: t0 + timedelta(seconds=60),
        is_windows=True,
    )
    assert cooled["status"] == "cooldown_active"

    # Second attempt after cooldown succeeds, third inside same hour hits hourly cap
    ok_after_spawn = iter([
        IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=False, message="down"),
        IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=True, message="ready", managed_accounts=["DU8959779"]),
    ])
    second = ib_gateway_launcher.reload_paper_gateway(
        settings,
        keyring_backend=kr,
        probe_fn=lambda _: next(ok_after_spawn),
        spawn_fn=lambda cmd, log_path: spawned.append((cmd, log_path)),
        sleep_fn=lambda _: None,
        now_fn=lambda: t0 + timedelta(seconds=360),
        is_windows=True,
    )
    assert second["status"] == "reloaded"

    capped = ib_gateway_launcher.reload_paper_gateway(
        settings,
        keyring_backend=kr,
        probe_fn=down_probe,
        spawn_fn=lambda *a: pytest.fail("Hourly cap must prevent spawn"),
        now_fn=lambda: t0 + timedelta(seconds=720),
        is_windows=True,
    )
    assert capped["status"] == "hourly_limit_reached"


def test_broker_health_monitor_auto_reloads_only_when_enabled_after_threshold(tmp_path: Path, monkeypatch) -> None:
    down = IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=False, message="down")
    up = IBTwsHealthProbeResult(environment=OrderEnvironment.PAPER, host="127.0.0.1", port=4002, client_id=151, ok=True, message="up", managed_accounts=["DU8959779"])

    # Disabled: 4 failures trigger zero reloads
    reloads = []
    monkeypatch.setattr(broker_monitor, "probe_ib_tws_health", lambda s: down)
    mon_disabled = broker_monitor.BrokerHealthMonitor(
        AppSettings(data_dir=tmp_path, ib_gateway_auto_reload_enabled=False),
        reload_fn=lambda s: reloads.append(s) or {"status": "reloaded", "reloaded": True},
    )
    for _ in range(4):
        mon_disabled.probe_once()
    assert reloads == []

    # Enabled: triggers on 3rd failure, notifies alert, and wakes on_available once up
    seq = iter([down, down, down, up])
    monkeypatch.setattr(broker_monitor, "probe_ib_tws_health", lambda s: next(seq))
    alerts = []
    available = []
    notifier = SimpleNamespace(notify=lambda ev: alerts.append(ev) or True)
    mon_enabled = broker_monitor.BrokerHealthMonitor(
        AppSettings(data_dir=tmp_path, ib_gateway_auto_reload_enabled=True),
        on_available=available.append,
        alert_notifier=notifier,
        reload_fn=lambda s: reloads.append("reloaded") or {"status": "reloaded", "reloaded": True},
    )
    mon_enabled.probe_once()
    mon_enabled.probe_once()
    assert reloads == []
    mon_enabled.probe_once()
    assert reloads == ["reloaded"]
    assert len(alerts) == 1
    assert alerts[0].status == "warning"
    assert len(available) == 1


def test_platform_actions_and_control_plane_endpoints(tmp_path: Path, monkeypatch) -> None:
    from systematic_trading.app import create_app
    from systematic_trading.web import platform_actions

    gw_dir, ibc_dir = _setup_paper_dirs(tmp_path, win=(platform_actions.sys.platform == "win32"))
    kr = MemoryKeyring()
    ib_credentials.set_paper_password("paperuser", "secret-pw", keyring_backend=kr)
    monkeypatch.setattr(platform_actions, "gateway_readiness", lambda s: ib_gateway_launcher.gateway_readiness(s, keyring_backend=kr, is_windows=(platform_actions.sys.platform == "win32")))

    settings = AppSettings(
        database_path=tmp_path / "p4.db",
        data_dir=tmp_path,
        automation_enabled=False,
        ib_paper_username="paperuser",
        ib_paper_port=4002,
        ib_gateway_path=gw_dir,
        ib_ibc_path=ibc_dir,
        ib_gateway_auto_reload_enabled=True,
    )
    ran = []
    monkeypatch.setattr(
        platform_actions.subprocess,
        "run",
        lambda cmd, **kw: ran.append(cmd) or SimpleNamespace(returncode=0, stdout='{"status": "reloaded"}', stderr=""),
    )

    with TestClient(create_app(settings)) as client:
        actions = client.get("/api/v1/platform/service-actions").json()
        by_id = {s["service_id"]: s for s in actions["services"]}
        assert by_id["ib_tws_api"]["restartable"] is True

        restarted = client.post("/api/v1/platform/services/ib_tws_api/restart")
        assert restarted.status_code == 200
        assert any("start_ib_paper_gateway.py" in part for cmd in ran for part in cmd)

        gw_status = client.get("/api/v1/broker/gateway-status").json()
        assert gw_status["ready_to_reload"] is True
        assert "secret-pw" not in json.dumps(gw_status)

        # Ledger endpoint returns clean JSON even when Postgres 008 migration is absent/offline
        ledger_resp = client.get("/api/v1/experiments/ledger")
        assert ledger_resp.status_code == 200
        body = ledger_resp.json()
        assert set(body) >= {"available", "runs", "promotions"}

    # SQLite-backed ledger reports available=True cleanly
    sqlite_settings = settings.model_copy(update={"transactional_store_backend": "sqlite"})
    with TestClient(create_app(sqlite_settings)) as client:
        ok_ledger = client.get("/api/v1/experiments/ledger")
        assert ok_ledger.status_code == 200
        ok_body = ok_ledger.json()
        assert ok_body["available"] is True
        assert ok_body["backend"] == "sqlite"


def test_check_phase4_readiness_cli(tmp_path: Path) -> None:
    import scripts.check_phase4_readiness as readiness_cli

    report = readiness_cli.collect_phase4_readiness(AppSettings(data_dir=tmp_path), account="DU8959779")
    assert report["account"] == "DU8959779"
    assert len(report["summary"]) == 6
    assert readiness_cli.main(["--account", "U1234567"]) == 2
