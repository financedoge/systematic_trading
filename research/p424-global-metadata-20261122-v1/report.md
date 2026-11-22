# P4.24 historical-identifier metadata follow-up

A bounded follow-up of observed catalog names completed: seven global tables
and twelve CRSP alias tables were inspected, with verified TLS, read-only access
and a 90-second timeout. All forty receipts and thirty-two payloads are retained;
eight constant-only access probes were denied. No market or identifier rows were
requested.

`comp_global_daily.g_sec_history` passed a read check and has `gvkey`, `iid`,
`item`, `itemvalue`, `effdate` and `thrudate`. The final two columns are labelled
Effective From Date and Effective Thru Date. This establishes a candidate dated
identity source, not actual cohort coverage or historical availability.

The seven readable global targets are `g_sec_history`, `g_secnamesd`,
`g_sec_dprc`, `g_sec_dtrt`, `g_sec_adjfact`, `g_sec_divid` and `g_sec_split`.
The daily price table explicitly includes currency, quotation unit, price status
and adjustment-factor fields; the return-factor table includes carry-forward
and through-date fields. Their meanings and formulas must be qualified before
using them in a return calculation. Static name-file identifiers are not a
replacement for dated historical identifier rows.

The four inspected `crsp` CIZ aliases passed read checks. All four corresponding
`crspm` and four `crspq` probes failed with SQLSTATE 42501. Schema visibility alone
is insufficient for data access. No eligible table objects were returned for
`crsp_a_stock_new`; no fresher data was established by this metadata inspection.

See the [combined findings](../p424-identity-capture-20261122-v2/report.md), the
[exact protocol](protocol.json), and the verified metadata assessment. All prior
source versions remain unchanged; no publication, allocation or live controls
were modified.

Validation: all 110 focused tests and Ruff pass, including 14 new metadata
capture/audit checks. Both aggregate assessments replay from retained inputs.
Source receipts, input hashes and the earlier failed attempt remain unchanged.
