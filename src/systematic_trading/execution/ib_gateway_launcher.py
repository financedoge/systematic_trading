"""Paper-only IB Gateway launcher and bounded IBC auto-reload guard.

Hard invariants:
- Strictly OrderEnvironment.PAPER and TradingMode=paper only.
- Refuses IB live ports (7496, 4001) and non-DU* managed accounts.
- Never persists plaintext IB credentials on disk; ephemeral IBC config.ini is
  zero-filled and unlinked in a finally block on exit.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Iterator
from uuid import uuid4

from systematic_trading.config import AppSettings
from systematic_trading.domain.enums import OrderEnvironment
from systematic_trading.execution.ib_credentials import (
    credential_status,
    get_paper_password,
    mask_username,
)
from systematic_trading.execution.ib_health import IBTwsHealthProbeResult, probe_ib_tws_health
from systematic_trading.runtime_io import atomic_json, exclusive_lock

LIVE_PORTS = frozenset({7496, 4001})
_VERSION_DIR_RE = re.compile(r"^(\d+)$")


def validate_paper_gateway_settings(settings: AppSettings) -> None:
    """Reject any live environment or live/ambiguous API port before touching IBC."""
    if settings.default_environment != OrderEnvironment.PAPER:
        raise ValueError(
            f"Paper IB Gateway launcher refuses default_environment={settings.default_environment.value!r}; "
            "live auto-login is disabled."
        )
    if settings.ib_paper_port in LIVE_PORTS or settings.ib_paper_port == settings.ib_live_port:
        raise ValueError(
            f"Refusing to launch paper IB Gateway on live/unsafe port {settings.ib_paper_port}."
        )


def _is_valid_gateway_install(path: Path, *, win: bool) -> bool:
    if not path.is_dir():
        return False
    exe = path / ("ibgateway.exe" if win else "ibgateway")
    jars = path / "jars"
    return exe.is_file() or jars.is_dir()


def detect_ib_gateway(settings: AppSettings, *, is_windows: bool | None = None) -> dict[str, Any]:
    """Locate IB Gateway installation across Windows (C:\\Jts\\ibgateway\\*) and POSIX/macOS."""
    win = (os.name == "nt") if is_windows is None else is_windows
    plat = "windows" if win else "posix"
    explicit = settings.ib_gateway_path

    candidates: list[tuple[int, Path, str, Path]] = []

    def _consider(install_dir: Path, tws_path: Path, ver_hint: str | None = None) -> None:
        if not _is_valid_gateway_install(install_dir, win=win):
            return
        ver = ver_hint
        if not ver:
            m = re.search(r"(\d+(?:\.\d+)?)", install_dir.name)
            ver = m.group(1).replace(".", "") if m else ""
        rank = int(ver) if ver.isdigit() else 0
        candidates.append((rank, install_dir, ver, tws_path))

    if explicit is not None:
        target = Path(explicit).expanduser()
        if target.is_dir():
            if _is_valid_gateway_install(target, win=win):
                tws_path = target.parent.parent if target.parent.name.lower() == "ibgateway" else target.parent
                _consider(target, tws_path, target.name if target.name.isdigit() else None)
            else:
                for sub in target.iterdir():
                    if sub.is_dir() and _VERSION_DIR_RE.match(sub.name):
                        tws_path = target.parent if target.name.lower() == "ibgateway" else target
                        _consider(sub, tws_path, sub.name)
    else:
        search_roots = (
            [Path("C:/Jts/ibgateway")]
            if win
            else [Path.home() / "Jts/ibgateway", Path.home() / "Applications", Path("/Applications")]
        )
        for root in search_roots:
            if not root.is_dir():
                continue
            if root.name.lower() == "ibgateway":
                for sub in root.iterdir():
                    if sub.is_dir() and _VERSION_DIR_RE.match(sub.name):
                        _consider(sub, root.parent, sub.name)
            else:
                for sub in root.iterdir():
                    if sub.is_dir() and "ib gateway" in sub.name.lower():
                        _consider(sub, root)

    if not candidates:
        return {
            "found": False,
            "root": None,
            "tws_path": None,
            "settings_path": None,
            "major_version": None,
            "executable": None,
            "platform": plat,
        }

    candidates.sort(key=lambda item: (item[0], str(item[1])), reverse=True)
    _, best_dir, major_ver, tws_path = candidates[0]
    exe_candidate = best_dir / ("ibgateway.exe" if win else "ibgateway")
    if (best_dir / "jts.ini").is_file() and not (tws_path / "jts.ini").is_file():
        settings_path = best_dir
    else:
        settings_path = tws_path
    return {
        "found": True,
        "root": str(best_dir),
        "tws_path": str(tws_path),
        "settings_path": str(settings_path),
        "major_version": major_ver or None,
        "executable": str(exe_candidate) if exe_candidate.is_file() else None,
        "platform": plat,
    }


def detect_ibc(settings: AppSettings, *, is_windows: bool | None = None) -> dict[str, Any]:
    """Locate IBC (IBCAlpha) installation and platform launch script."""
    win = (os.name == "nt") if is_windows is None else is_windows
    root = Path(settings.ib_ibc_path).expanduser()
    script_name = "StartIBC.bat" if win else "ibcstart.sh"
    candidates = [root / "scripts" / script_name, root / script_name]
    script = next((p for p in candidates if p.is_file()), None)
    jar = root / "IBC.jar"
    return {
        "found": bool(root.is_dir() and script is not None and jar.is_file()),
        "root": str(root),
        "script": str(script) if script is not None else None,
        "jar": str(jar) if jar.is_file() else None,
        "platform": "windows" if win else "posix",
    }


def reload_state_path(settings: AppSettings) -> Path:
    return settings.data_dir / "run" / "ib_paper_gateway_reload.state.json"


def _load_reload_state(settings: AppSettings) -> dict[str, Any]:
    path = reload_state_path(settings)
    if not path.exists():
        return {"attempts": [], "last_attempt_at": None, "last_status": None, "last_error": None}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"attempts": [], "last_attempt_at": None, "last_status": None, "last_error": "Corrupt reload state file."}


def _save_reload_state(settings: AppSettings, state: dict[str, Any]) -> None:
    atomic_json(reload_state_path(settings), state)


def gateway_readiness(
    settings: AppSettings,
    *,
    keyring_backend: Any = None,
    is_windows: bool | None = None,
) -> dict[str, Any]:
    """Summarize paper IB Gateway + IBC + keyring readiness without exposing secrets."""
    paper_safe = True
    paper_safety_error: str | None = None
    try:
        validate_paper_gateway_settings(settings)
    except ValueError as exc:
        paper_safe = False
        paper_safety_error = str(exc)

    gw = detect_ib_gateway(settings, is_windows=is_windows)
    ibc = detect_ibc(settings, is_windows=is_windows)
    creds = credential_status(settings, keyring_backend=keyring_backend)
    state = _load_reload_state(settings)

    blocking: list[str] = []
    if not paper_safe and paper_safety_error:
        blocking.append(paper_safety_error)
    if not gw["found"]:
        blocking.append("IB Gateway installation was not detected (install IB Gateway or set ST_IB_GATEWAY_PATH).")
    if not ibc["found"]:
        blocking.append(
            f"IBC installation was not detected at {ibc['root']} (install IBC and/or set ST_IB_IBC_PATH)."
        )
    if not creds["ready"]:
        blocking.append(creds["message"])

    return {
        "environment": settings.default_environment.value,
        "paper_only": True,
        "paper_safe": paper_safe,
        "paper_safety_error": paper_safety_error,
        "host": settings.ib_host,
        "port": settings.ib_paper_port,
        "auto_reload_enabled": bool(settings.ib_gateway_auto_reload_enabled),
        "auto_restart_time": settings.ib_gateway_auto_restart_time,
        "cooldown_seconds": settings.ib_gateway_reload_cooldown_seconds,
        "max_reloads_per_hour": settings.ib_gateway_max_reloads_per_hour,
        "gateway": gw,
        "ibc": ibc,
        "credentials": creds,
        "reload_state": state,
        "ready_to_reload": bool(paper_safe and gw["found"] and ibc["found"] and creds["ready"]),
        "blocking_reasons": blocking,
    }


def _render_paper_ibc_ini(settings: AppSettings, *, username: str, password: str) -> str:
    lines = [
        "# Generated transiently by systematic-trading for PAPER gateway login only.",
        "TradingMode=paper",
        f"IbLoginId={username}",
        f"IbPassword={password}",
        f"OverrideTwsApiPort={settings.ib_paper_port}",
        "AcceptIncomingConnectionAction=accept",
        "ExistingSessionDetectedAction=primary",
        "AcceptNonBrokerageAccountWarning=yes",
        "ReadOnlyApi=no",
        "ReloginAfterSecondFactorAuthenticationTimeout=yes",
        f"AutoRestartTime={settings.ib_gateway_auto_restart_time}",
        "MinimizeMainWindow=yes",
        "",
    ]
    return "\n".join(lines)


def _restrict_ephemeral_acl(directory: Path, cfg_path: Path) -> None:
    if os.name == "nt":
        user = os.environ.get("USERNAME")
        if user:
            subprocess.run(
                ["icacls", str(directory.resolve()), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)(F)", "/Q"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
    else:
        os.chmod(directory, 0o700)
        os.chmod(cfg_path, 0o600)


@contextmanager
def _ephemeral_ibc_config(settings: AppSettings, *, username: str, password: str) -> Iterator[Path]:
    """Write a temporary TradingMode=paper IBC config.ini and scrub/delete it on exit."""
    base_dir = settings.data_dir.resolve() / "run" / "ibc_ephemeral" / uuid4().hex
    base_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = base_dir / "config.ini"
    try:
        cfg_path.write_text(_render_paper_ibc_ini(settings, username=username, password=password), encoding="utf-8")
        _restrict_ephemeral_acl(base_dir, cfg_path)
        yield cfg_path
    finally:
        if cfg_path.exists():
            try:
                size = cfg_path.stat().st_size
                cfg_path.write_bytes(b"\x00" * max(size, 1))
            except OSError:
                pass
            try:
                cfg_path.unlink(missing_ok=True)
            except OSError:
                pass
        shutil.rmtree(base_dir, ignore_errors=True)


def _build_ibc_command(
    gw: dict[str, Any],
    ibc: dict[str, Any],
    cfg_path: Path,
    *,
    is_windows: bool | None = None,
) -> list[str]:
    win = (os.name == "nt") if is_windows is None else is_windows
    major = str(gw.get("major_version") or "")
    if not major:
        raise ValueError("IB Gateway major version could not be determined.")
    settings_path = gw.get("settings_path") or gw["tws_path"]
    if win:
        return [
            "cmd",
            "/c",
            str(ibc["script"]),
            major,
            "/Gateway",
            f"/TwsPath:{gw['tws_path']}",
            f"/TwsSettingsPath:{settings_path}",
            f"/IbcPath:{ibc['root']}",
            f"/Config:{cfg_path}",
            "/Mode:paper",
        ]
    return [
        str(ibc["script"]),
        major,
        "--gateway",
        f"--tws-path={gw['tws_path']}",
        f"--tws-settings-path={settings_path}",
        f"--ibc-path={ibc['root']}",
        f"--ibc-ini={cfg_path}",
        "--mode=paper",
    ]


def _read_log_tail(log_path: Path, *, offset: int = 0, max_chars: int = 600) -> str:
    if not log_path.exists():
        return ""
    try:
        raw = log_path.read_bytes()
        snippet = raw[offset:] if 0 <= offset < len(raw) else raw
        text = snippet.decode("utf-8", errors="replace").strip()
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        joined = " | ".join(lines[-6:])
        return joined[-max_chars:]
    except OSError:
        return ""


def _default_spawn_process(command: list[str], log_path: Path) -> Any:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
        )
    else:
        kwargs["start_new_session"] = True
    with log_path.open("a", encoding="utf-8") as stream:
        kwargs["stdout"] = stream
        kwargs["stderr"] = subprocess.STDOUT
        return subprocess.Popen(command, **kwargs)


def _assert_paper_accounts(result: IBTwsHealthProbeResult) -> None:
    if not result.managed_accounts:
        raise RuntimeError("IB Gateway probe reported OK without managed accounts; refusing unverified session.")
    non_paper = [acct for acct in result.managed_accounts if not str(acct).startswith("DU")]
    if non_paper:
        raise RuntimeError(
            f"Refusing non-paper managed account(s) {non_paper} on paper IB Gateway launcher."
        )


def reload_paper_gateway(
    settings: AppSettings,
    *,
    force: bool = False,
    ignore_cooldown: bool = False,
    dry_run: bool = False,
    keyring_backend: Any = None,
    probe_fn: Callable[[AppSettings], IBTwsHealthProbeResult] | None = None,
    spawn_fn: Callable[[list[str], Path], Any] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    is_windows: bool | None = None,
) -> dict[str, Any]:
    """Ensure the IBKR PAPER Gateway is reachable, launching via IBC with bounded retries."""
    validate_paper_gateway_settings(settings)
    probe = probe_fn or (lambda s: probe_ib_tws_health(s, environment=OrderEnvironment.PAPER))
    spawn = spawn_fn or _default_spawn_process
    sleep = sleep_fn or time.sleep
    now_clock = now_fn or (lambda: datetime.now(UTC))

    with exclusive_lock(settings.data_dir / "run" / "ib_paper_gateway_reload.lock"):
        readiness = gateway_readiness(settings, keyring_backend=keyring_backend, is_windows=is_windows)
        if not readiness["ready_to_reload"]:
            raise ValueError("; ".join(readiness["blocking_reasons"]))

        gw = readiness["gateway"]
        ibc = readiness["ibc"]
        if not force:
            current = probe(settings)
            if current.ok:
                _assert_paper_accounts(current)
                return {
                    "status": "already_healthy",
                    "reloaded": False,
                    "managed_accounts": list(current.managed_accounts),
                    "message": current.message,
                }

        out_log = settings.data_dir.resolve() / "log" / "ib_paper_gateway.out.log"

        if dry_run:
            preview_cfg = settings.data_dir.resolve() / "run" / "ibc_ephemeral" / "<ephemeral>" / "config.ini"
            return {
                "status": "dry_run",
                "reloaded": False,
                "trading_mode": "paper",
                "port": settings.ib_paper_port,
                "username_hint": mask_username(settings.ib_paper_username),
                "command": _build_ibc_command(gw, ibc, preview_cfg, is_windows=is_windows),
                "gateway": gw,
                "ibc": ibc,
            }

        now = now_clock()
        state = _load_reload_state(settings)
        recent_attempts = [
            ts for ts in state.get("attempts", [])
            if (now - datetime.fromisoformat(ts)) < timedelta(hours=1)
        ]

        if not ignore_cooldown:
            last_attempt_at = state.get("last_attempt_at")
            if last_attempt_at:
                elapsed = (now - datetime.fromisoformat(last_attempt_at)).total_seconds()
                if elapsed < settings.ib_gateway_reload_cooldown_seconds:
                    remaining = int(settings.ib_gateway_reload_cooldown_seconds - elapsed)
                    return {
                        "status": "cooldown_active",
                        "reloaded": False,
                        "cooldown_remaining_seconds": max(1, remaining),
                        "message": f"Paper IB Gateway reload cooldown active ({max(1, remaining)}s remaining).",
                    }
            if len(recent_attempts) >= settings.ib_gateway_max_reloads_per_hour:
                return {
                    "status": "hourly_limit_reached",
                    "reloaded": False,
                    "attempts_last_hour": len(recent_attempts),
                    "message": (
                        f"Paper IB Gateway reload hourly limit reached ({len(recent_attempts)}/"
                        f"{settings.ib_gateway_max_reloads_per_hour}); operator check required."
                    ),
                }

        username = str(settings.ib_paper_username).strip()
        password = get_paper_password(username, keyring_backend=keyring_backend)

        recent_attempts.append(now.isoformat())
        state.update(
            {
                "attempts": recent_attempts,
                "last_attempt_at": now.isoformat(),
                "last_status": "reloading",
                "last_error": None,
            }
        )
        _save_reload_state(settings, state)

        try:
            with _ephemeral_ibc_config(settings, username=username, password=password) as cfg_path:
                command = _build_ibc_command(gw, ibc, cfg_path, is_windows=is_windows)
                log_offset = out_log.stat().st_size if out_log.exists() else 0
                proc = spawn(command, out_log)

                deadline = time.monotonic() + settings.ib_gateway_startup_timeout_seconds
                last_probe: IBTwsHealthProbeResult | None = None
                while True:
                    sleep(3.0)
                    last_probe = probe(settings)
                    if last_probe.ok:
                        _assert_paper_accounts(last_probe)
                        finished = now_clock()
                        state.update(
                            {
                                "last_status": "succeeded",
                                "last_error": None,
                                "last_reloaded_at": finished.isoformat(),
                                "managed_accounts": list(last_probe.managed_accounts),
                            }
                        )
                        _save_reload_state(settings, state)
                        return {
                            "status": "reloaded",
                            "reloaded": True,
                            "managed_accounts": list(last_probe.managed_accounts),
                            "port": settings.ib_paper_port,
                            "message": last_probe.message,
                        }
                    if proc is not None and hasattr(proc, "poll"):
                        rc = proc.poll()
                        if rc is not None:
                            tail = _read_log_tail(out_log, offset=log_offset)
                            raise RuntimeError(
                                f"IBC process exited early (code={rc}): {tail or 'see var/log/ib_paper_gateway.out.log'}"
                            )
                    if time.monotonic() >= deadline:
                        detail = last_probe.message if last_probe else "no response"
                        raise TimeoutError(
                            f"Paper IB Gateway did not become healthy within {settings.ib_gateway_startup_timeout_seconds}s "
                            f"(2FA/push confirmation may be required; last probe: {detail})."
                        )
        except Exception as exc:
            state.update({"last_status": "failed", "last_error": str(exc)})
            _save_reload_state(settings, state)
            raise
