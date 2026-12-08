# Strategy calculation progress

Strategies and System share a read-only progress panel, refreshed every five
seconds from `/api/v1/analytics/status`. Refresh status reads telemetry only; the
existing calculation refresh action requests application-owned work separately.

The research queue shows the current price acquisition/publication, FX,
calculation, report and monitoring steps, with completed, running, queued,
waiting, failed and skipped states. Account calculations and archive imports
have separate queues in the expandable service section. Elapsed time, last
update and pending refresh requests explain what the service is doing.

The calculation queue shows actual base replays and shared USD, M1/FR25,
conditional and BroadTrend family calls. Shared family members and required
dependencies are named explicitly. Long family calls report their input/model,
signal, native validation and report stages. Counts measure completed work,
not elapsed-time percentages or predicted completion times. Reports and atomic
publication follow replay completion. Reused and unchanged results are labelled
without claiming a replay happened.

Progress is independent of readiness. Old publications remain available while
inputs are stale, work waits for backup/retention or a new calculation fails.
No progress percentage changes publication checks, monitoring membership,
allocation readiness, approval, reconciliation or paper/live authority.

The service holds refresh queues in memory and stores one compact atomic
`var/run/strategy-compute.json` receipt. A separate telemetry ownership lock
prevents a second calculator overwriting the active owner's receipt. Status
matches the receipt to its refresh attempt; old unfinished work is interrupted,
never revived as running after restart. A damaged receipt cannot break health
reporting. Polling failure explicitly marks the last displayed snapshot unconfirmed.

After a code update, restart the operator service to load both the panel and
worker instrumentation. Existing calculation code-hash guards remain enforced;
a process retaining an older loaded implementation cannot publish newer code.
