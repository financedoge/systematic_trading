# P4.24 bounded identity capture — awaiting local WRDS login

The frozen capture attempt stopped before the first query. The standard saved
WRDS password file and standard alternative locations are absent. A separate
connection diagnostic verified that the existing local proxy accepts a tunnel
to WRDS (HTTP 200); that does not verify authentication or dataset permissions.
The original OperationalError receipt remains retained without credentials.

## Frozen scope

- All 3,904 public checksum-valid CUSIPs, split into 40 batches of at most 100.
- Preparation envelope: August 31, 2023 through November 20, 2026; this is not a
  selected signal horizon or performance period.
- At most 20,000 identity rows per batch, with a retained overflow sentinel and
  a 90-second query timeout; read-only access and verified TLS required.
- Bounded schema/table/column discovery for CRSP and observed global-provider
  candidates, plus constant-only access probes. Selection is capped at 32
  tables; discovery is not an exhaustive global entitlement claim.
- Offline comparison prepared for all 232 original holdings snapshots across
  29 funds. Foreign ISINs, missing/ambiguous identities, changed permanent IDs
  and the public Marqeta identifier conflict remain explicit.

## Outcome and retained evidence

Zero data or metadata queries ran. No new identity coverage, dataset access,
corporate-action coverage or price/return availability has been established.
There is no refreshed assessment. Earlier source findings remain unchanged.
The incomplete source archive, exact protocol and runner hashes are recorded
in [capture.json](capture.json); connection checks are in
[connection-diagnostic.json](connection-diagnostic.json). No licensed rows or
credentials are included in Git. The audit refuses incomplete source captures.

The prepared capture and audit checks cover query limits, immutable inputs,
read-only access, failure isolation, identifier/date matching and exclusion of
licensed observations from aggregate output. All 96 focused tests and Ruff pass; 141 documents / 994 local links verify.
Validation and code/test hashes are in [validation.json](validation.json).
No strategy calculation or performance finding occurred, so a weakest-ETF chart
is not applicable to this source prerequisite. Paper/live controls are unchanged.

## Resume

Restore the local saved WRDS login using the existing interactive setup from a
PowerShell terminal in the project directory. Enter the password only in that
terminal and complete a WRDS authentication prompt if shown:

```powershell
.\.venv\Scripts\python.exe scripts/setup_wrds_access.py --username wudf26 --proxy http://127.0.0.1:7892
```

After setup succeeds, create a new versioned capture attempt with the same
cohort and limits; retain this failed attempt unchanged. Then complete the dated
identity and metadata assessment before freezing a bounded return/action pilot.
Do not start a bulk price extract or performance study from this failed capture.
