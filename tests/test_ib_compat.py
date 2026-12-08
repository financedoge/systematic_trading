from __future__ import annotations

import sys
from types import ModuleType

import pytest

from systematic_trading.execution.ib_compat import (
    IbGatewayCooldownError,
    ib_check_gate_and_connect,
    ib_record_handshake,
    safe_ib_run,
)


def test_safe_ib_run_suppresses_aborted_handshake_none_server_version_only():
    class AbortedApp:
        def __init__(self) -> None:
            self.disconnected = False

        def serverVersion(self):
            return None

        def run(self) -> None:
            raise TypeError("'>=' not supported between instances of 'NoneType' and 'int'")

        def disconnect(self) -> None:
            self.disconnected = True

    aborted = AbortedApp()
    safe_ib_run(aborted)
    assert aborted.disconnected is True

    class RealBugApp:
        def serverVersion(self):
            return 176

        def run(self) -> None:
            raise TypeError("real bug")

        def disconnect(self) -> None:
            pass

    with pytest.raises(TypeError, match="real bug"):
        safe_ib_run(RealBugApp())


def test_ib_handshake_gate_opens_cooldown_and_clears_on_probe_recovery(monkeypatch):
    fake_client = ModuleType("ibapi.client")

    class FakeClient:
        pass

    fake_client.EClient = FakeClient
    monkeypatch.setitem(sys.modules, "ibapi.client", fake_client)

    connects: list[tuple[str, int, int]] = []

    class App(FakeClient):
        def connect(self, host: str, port: int, client_id: int) -> None:
            connects.append((host, port, client_id))

    app = App()
    ib_check_gate_and_connect(app, "127.0.0.1", 4002, 121)
    ib_record_handshake(app, "127.0.0.1", 4002, ok=False, cooldown_seconds=30.0, failure_threshold=2)
    # First failure does not trigger cooldown yet.
    ib_check_gate_and_connect(app, "127.0.0.1", 4002, 131)
    ib_record_handshake(app, "127.0.0.1", 4002, ok=False, cooldown_seconds=30.0, failure_threshold=2)

    # Second failure opens cooldown for normal clients.
    with pytest.raises(IbGatewayCooldownError):
        ib_check_gate_and_connect(app, "127.0.0.1", 4002, 141)
    assert len(connects) == 2

    # Health probe bypasses cooldown and clears it on success.
    ib_check_gate_and_connect(app, "127.0.0.1", 4002, 151, bypass_cooldown=True)
    ib_record_handshake(app, "127.0.0.1", 4002, ok=True)
    ib_check_gate_and_connect(app, "127.0.0.1", 4002, 141)
    assert len(connects) == 4
