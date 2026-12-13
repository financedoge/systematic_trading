# Paper IB Gateway Automation (`keyring` + IBC)

This guide covers automated **paper-only** IB Gateway recovery using the OS credential vault (`keyring`) and [IBC](https://github.com/IbcAlpha/IBC). Live trading remains **disabled by default** — live login/ports (`7496`, `4001`) and non-`DU*` accounts are strictly refused by [`ib_gateway_launcher.py`](../src/systematic_trading/execution/ib_gateway_launcher.py).

## 1. Security Model

- Your IB paper **username** lives in git-ignored `.env` (`ST_IB_PAPER_USERNAME`).
- Your IB paper **password** is stored **only** in the OS credential vault (`Windows Credential Manager` on Windows, `Keychain` on macOS) via `keyring` under service `systematic-trading-ib-paper`.
- When [`reload_paper_gateway`](../src/systematic_trading/execution/ib_gateway_launcher.py) restarts IB Gateway via IBC, it writes an ephemeral `TradingMode=paper` `config.ini` under `var/run/ibc_ephemeral/<uuid>/`, locks folder ACLs (`icacls` / `0700`), polls the paper port (`ST_IB_PAPER_PORT`, e.g. `4002`), verifies that only `DU*` paper account(s) connect, and **zero-fills + deletes** `config.ini` in a `finally:` block.

> [!IMPORTANT]
> If IBKR requires IB Key 2FA / mobile push approval on login, the operator still taps Approve on the phone when IBC submits the login (bounded 90s timeout by default, configurable via `ST_IB_GATEWAY_STARTUP_TIMEOUT_SECONDS`).

---

## 2. Windows Setup (Laptop or Mini-PC)

1. **Install `keyring` (included in `[project.optional-dependencies] ib`)**:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install "keyring>=25.0.0"
   ```
2. **Install IBC (3.20+)** into `C:\IBC` (or set `ST_IB_IBC_PATH` in `.env`):
   - Download the Windows zip from `https://github.com/IbcAlpha/IBC/releases` and extract it so `C:\IBC\IBC.jar` and `C:\IBC\scripts\StartIBC.bat` exist.
3. **Verify `.env` keys**:
   ```dotenv
   ST_DEFAULT_ENVIRONMENT=paper
   ST_IB_PAPER_PORT=4002
   ST_IB_PAPER_USERNAME=<your_paper_username>
   ST_IB_IBC_PATH=C:/IBC
   # Keep false until dry-run succeeds:
   ST_IB_GATEWAY_AUTO_RELOAD_ENABLED=false
   ```
4. **Store your paper password in Windows Credential Manager** (interactive hidden prompt — never passes password on the CLI):
   ```powershell
   .\.venv\Scripts\python.exe scripts\manage_ib_paper_credentials.py set
   .\.venv\Scripts\python.exe scripts\manage_ib_paper_credentials.py status
   ```
5. **Dry-run & test paper launch**:
   ```powershell
   .\.venv\Scripts\python.exe scripts\start_ib_paper_gateway.py --check
   .\.venv\Scripts\python.exe scripts\start_ib_paper_gateway.py --reload --dry-run --json
   ```
6. **Enable automatic recovery** once `--reload` succeeds cleanly:
   - Set `ST_IB_GATEWAY_AUTO_RELOAD_ENABLED=true` in `.env`.
   - `BrokerHealthMonitor` will attempt one bounded reload after 3 consecutive probe failures (`cooldown: 300s`, `max_reloads_per_hour: 3`), send a Gmail alert notification, and trigger `analytics_service` + `TradingManagementService` recovery on reconnect.
   - `.\scripts\watch_local_platform.ps1 -Repair` will also attempt `--reload` automatically if IB TWS API is offline.

---

## 3. macOS Setup (Future Mac mini Migration)

The entire Phase 4 stack avoids hardcoded Windows paths when these `.env` overrides are set on macOS:

```dotenv
ST_EXTERNAL_DATA_ROOT=~/systematic_trading_data
ST_NATIVE_ANALYTICS_ROOT=~/systematic_trading_data/analytics
ST_IB_GATEWAY_PATH=~/Jts/ibgateway
ST_IB_IBC_PATH=~/ibc
ST_IB_PAPER_USERNAME=<your_paper_username>
```

1. Install IB Gateway and extract IBC into `~/ibc` (`chmod +x ~/ibc/*.sh ~/ibc/scripts/*.sh`).
2. Store the paper password in **macOS Keychain**:
   ```bash
   .venv/bin/python scripts/manage_ib_paper_credentials.py set
   ```
3. Verify readiness & test reload:
   ```bash
   .venv/bin/python scripts/check_phase4_readiness.py --account DU8959779
   .venv/bin/python scripts/start_ib_paper_gateway.py --reload --dry-run --json
   ```

---

## 4. Paper Execution & Ledger Activation Checklist

Run the read-only checker at any time:

```powershell
.\.venv\Scripts\python.exe scripts\check_phase4_readiness.py --account DU8959779
```

To complete remaining paper activation steps:
1. Apply PostgreSQL migration `008_experiment_ledger.sql` (uses `ST_POSTGRES_MIGRATOR_*` / migrator credentials):
   ```powershell
   .\.venv\Scripts\python.exe scripts\apply_postgres_migrations.py
   ```
2. Admit all 58 ETFs of `phase3_r3_core_mf_ensemble_v1` into paper `ExecutionRegistry` while IB Gateway is connected on `DU8959779`:
   ```powershell
   .\.venv\Scripts\python.exe scripts\admit_paper_execution_registry.py --account DU8959779 --dry-run
   .\.venv\Scripts\python.exe scripts\admit_paper_execution_registry.py --account DU8959779
   ```
3. Inspect `/api/v1/broker/gateway-status` and `/api/v1/experiments/ledger`, then opt in to `PaperAutoApproval` on the Strategy Control / Trading workspace after verifying paper fills and reconciliation.
