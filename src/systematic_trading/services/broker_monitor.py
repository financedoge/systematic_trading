"""Application-owned read-only transport probe with opt-in paper gateway reload; no order operations."""
from datetime import UTC, datetime
import logging
from threading import Event, Lock, Thread
from types import SimpleNamespace

from systematic_trading.execution.ib_health import probe_ib_tws_health


class BrokerHealthMonitor:
    AUTO_RELOAD_FAILURE_THRESHOLD = 3

    def __init__(self, settings, *, on_available=None, alert_notifier=None, reload_fn=None):
        self.settings = settings
        self.on_available = on_available
        self.alert_notifier = alert_notifier
        self.reload_fn = reload_fn
        self._stop, self._lock = Event(), Lock()
        self._result = None
        self._error = None
        self._notify_pending = False
        self._consecutive_failures = 0
        self._thread = Thread(target=self._run, name="broker-health", daemon=True)

    def start(self):
        self._thread.start()

    def close(self):
        self._stop.set()
        self._thread.join(timeout=12)

    def snapshot(self):
        with self._lock:
            if self._error:
                from systematic_trading.services.health import ServiceRuntimeSnapshot
                return ServiceRuntimeSnapshot(running=False, heartbeat_at=datetime.now(UTC), last_error=self._error,
                                              message="Broker health worker will retry.")
            return self._result.to_service_snapshot() if self._result else None

    def _run(self):
        while not self._stop.is_set():
            try:
                self.probe_once()
            except Exception as exc:
                with self._lock:
                    self._error = str(exc)
                logging.getLogger(__name__).exception("Broker health iteration failed; retrying")
            self._stop.wait(60)

    def _emit_alert(self, *, event_type: str, status: str, message: str, details: dict | None = None):
        if self.alert_notifier is None:
            return
        try:
            self.alert_notifier.notify(SimpleNamespace(
                timestamp=datetime.now(UTC),
                event_type=event_type,
                status=status,
                message=message,
                details=details or {},
            ))
        except Exception:
            logging.getLogger(__name__).exception("Failed to emit broker health alert")

    def probe_once(self):
        result = probe_ib_tws_health(self.settings)
        with self._lock:
            failures = 0 if result.ok else self._consecutive_failures + 1
            self._consecutive_failures = failures
            recovered = result.ok and (self._result is None or not self._result.ok or self._notify_pending or self._error)
            self._result = result
            self._error = None
            self._notify_pending = bool(recovered)

        if not result.ok and getattr(self.settings, "ib_gateway_auto_reload_enabled", False) and failures >= self.AUTO_RELOAD_FAILURE_THRESHOLD:
            reload_callable = self.reload_fn
            if reload_callable is None:
                from systematic_trading.execution.ib_gateway_launcher import reload_paper_gateway
                reload_callable = reload_paper_gateway
            try:
                outcome = reload_callable(self.settings)
                outcome_status = outcome.get("status")
                if outcome.get("reloaded") or outcome_status == "already_healthy":
                    self._emit_alert(
                        event_type="ib_paper_gateway_reloaded",
                        status="warning",
                        message=f"Paper IB Gateway recovered via IBC reload ({outcome_status}).",
                        details=outcome,
                    )
                    reprobed = probe_ib_tws_health(self.settings)
                    if reprobed.ok:
                        result = reprobed
                        with self._lock:
                            self._consecutive_failures = 0
                            recovered = self._result is None or not self._result.ok or self._notify_pending or self._error
                            self._result = result
                            self._error = None
                            self._notify_pending = bool(recovered)
                else:
                    self._emit_alert(
                        event_type="ib_paper_gateway_reload_deferred",
                        status="warning",
                        message=str(outcome.get("message") or f"Paper IB Gateway reload skipped ({outcome_status})."),
                        details=outcome,
                    )
            except Exception as exc:
                logging.getLogger(__name__).exception("Automatic paper IB Gateway reload failed")
                self._emit_alert(
                    event_type="ib_paper_gateway_reload_failed",
                    status="error",
                    message=f"Automatic paper IB Gateway reload failed: {exc}",
                    details={"error": str(exc)},
                )

        if recovered and self.on_available is not None:
            self.on_available(result)
        with self._lock:
            self._notify_pending = False
        return result
