"""Standalone analytics compute worker process, decoupled from the FastAPI web server."""
from __future__ import annotations

import argparse
import os
import signal
import sys
from pathlib import Path
from threading import Event


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from systematic_trading.config import AppSettings
from systematic_trading.market_data.analytics_store import AnalyticsStore
from systematic_trading.research.analytics_service import AnalyticsService
from systematic_trading.storage import create_trading_store


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the standalone analytical calculation and projection worker.")
    parser.add_argument("--pid-path", default="var/run/analytics_worker.pid")
    parser.add_argument("--state-path", default="var/run/analytics_worker.state.json")
    args = parser.parse_args()

    settings = AppSettings()
    pid_path = Path(args.pid_path)
    if not pid_path.is_absolute():
        pid_path = REPO_ROOT / pid_path
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(os.getpid()), encoding="ascii")

    stop = Event()

    def _request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, _request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _request_stop)

    store = create_trading_store(settings)
    store.initialize()
    analytics = AnalyticsStore.from_settings(settings)
    store.analytics = analytics
    worker = AnalyticsService(settings, store, analytics)
    worker.start()
    try:
        while not stop.wait(1.0):
            pass
    finally:
        worker.stop()
        try:
            if pid_path.exists() and pid_path.read_text(encoding="ascii").strip() == str(os.getpid()):
                pid_path.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
