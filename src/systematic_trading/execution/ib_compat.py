"""Compatibility at the IB SDK boundary; broker decisions remain unchanged."""
from functools import wraps
from inspect import signature
import logging
from threading import Lock
import time


class IbGatewayCooldownError(TimeoutError):
    """Raised when recent repeated IB Gateway handshake failures opened a short cooldown."""


_GATE_LOCK = Lock()
_ENDPOINT_STATES: dict[tuple[int, str, int], dict[str, object]] = {}


def _endpoint_key(app, host: str, port: int) -> tuple[int, str, int]:
    try:
        from ibapi.client import EClient

        client_tag = id(EClient)
    except ImportError:
        client_tag = id(type(app))
    return (client_tag, str(host), int(port))


def safe_ib_run(app) -> None:
    """Run ibapi reader loop, guarding against aborted-handshake NoneType serverVersion."""
    try:
        app.run()
    except TypeError as exc:
        server_version = getattr(app, "serverVersion", lambda: None)()
        if server_version is None and "NoneType" in str(exc):
            logging.getLogger(__name__).warning("IB reader aborted before serverVersion handshake: %s", exc)
            try:
                app.disconnect()
            except Exception:
                pass
            return
        raise


def ib_check_gate_and_connect(
    app,
    host: str,
    port: int,
    client_id: int,
    *,
    bypass_cooldown: bool = False,
) -> None:
    """Serialize IB socket handshakes per endpoint and short-circuit during cooldown."""
    key = _endpoint_key(app, host, port)
    now = time.monotonic()
    with _GATE_LOCK:
        entry = _ENDPOINT_STATES.setdefault(
            key,
            {"lock": Lock(), "failures": 0, "cooldown_until": 0.0},
        )
        cooldown_until = float(entry["cooldown_until"])
        if not bypass_cooldown and now < cooldown_until:
            remaining = max(0.1, cooldown_until - now)
            raise IbGatewayCooldownError(
                f"IB Gateway handshake cooldown active for {host}:{port} ({remaining:.1f}s remaining)."
            )
        endpoint_lock: Lock = entry["lock"]  # type: ignore[assignment]
    with endpoint_lock:
        app.connect(host, port, client_id)


def ib_record_handshake(
    app,
    host: str,
    port: int,
    *,
    ok: bool,
    cooldown_seconds: float = 25.0,
    failure_threshold: int = 2,
) -> None:
    """Reset or escalate per-endpoint IB Gateway handshake cooldown."""
    key = _endpoint_key(app, host, port)
    now = time.monotonic()
    with _GATE_LOCK:
        entry = _ENDPOINT_STATES.setdefault(
            key,
            {"lock": Lock(), "failures": 0, "cooldown_until": 0.0},
        )
        if ok:
            entry["failures"] = 0
            entry["cooldown_until"] = 0.0
        else:
            failures = int(entry["failures"]) + 1
            entry["failures"] = failures
            if failures >= failure_threshold:
                entry["cooldown_until"] = max(float(entry["cooldown_until"]), now + cooldown_seconds)


def compatible_ib_errors(callback):
    """Accept legacy errors and current errors with the added errorTime argument."""
    @wraps(callback)
    def receive(self, reqId, *args, **kwargs):
        kwargs.pop("errorTime", None)
        if len(args) >= 3 and isinstance(args[1], int):
            args = args[1:]
        return callback(self, reqId, *args, **kwargs)
    return receive


def cancel_ib_order(client, order_id):
    if "orderCancel" in signature(client.cancelOrder).parameters:
        from ibapi.order_cancel import OrderCancel
        client.cancelOrder(order_id, OrderCancel())
    else:
        client.cancelOrder(order_id)
