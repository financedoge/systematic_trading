# P4.24 dated identity refresh and source discovery

The restored login worked. All 40 frozen CUSIP batches completed, returning
10,262 distinct identity intervals for 3,270 of the 3,904 requested CUSIPs.
All 232 original holdings snapshots across 29 funds were rechecked. No price,
return or event observations were downloaded, and no strategy was tested.

## What improved

| Common-equity holding observations | Earlier capture | Refreshed capture |
| --- | ---: | ---: |
| Matched identity at report and conditional decision dates | 16,401 | 17,444 |
| Missing identity at report date | 11,591 | 10,108 |
| Report matched, decision identity not confirmed | 3,220 | 3,660 |
| Foreign ISIN requiring an explicit bridge | 33,733 | 33,733 |

These are repeated position observations across snapshots, not unique tradable
securities, portfolio weights or qualified returns. The larger decision-date
gap category includes cases newly resolved at the report date. Six lines still
lack usable identifiers; the one public Marqeta CUSIP/ISIN contradiction remains
excluded. Of the paired matches, 435 also carry a foreign ISIN not reconciled to
the captured CUSIP mapping; listing/currency equivalence is not established.
VGK remains a pooled-series diagnostic, with pooled NAV and all classes preserved.

## Why recent dates still fail

Every returned CRSP interval ends by December 31, 2025; 3,038 requested keys have
that as their latest captured end date. Consequently no 2026 report/decision
can match these records. This is a statement about this cohort and capture,
not a measured maximum date or release claim for the entire database.

Independent replay decomposes the 10,108 report-date gaps into 3,186 observations
whose key returned no records, 6,919 after the key's latest returned interval,
and three before its earliest interval. All 3,660 decision-date gaps are after
the key's last returned interval. There are no internal interval gaps, ambiguous
matches or changed-PERMNO matches in this captured result. Every fund still has
at least one snapshot with zero paired matched weight; none is research-ready.

## Usable source routes discovered

CRSP CIZ daily-return, distribution and delisting tables passed constant-only
read checks. Compustat Global daily security, price, currency and return-factor
tables also passed those access checks. Six probes against the old global
schema were denied and retained; all identity queries succeeded.

A separately frozen [metadata follow-up](../p424-global-metadata-20261122-v1/report.md)
confirmed that `comp_global_daily.g_sec_history` is readable and exposes `gvkey`,
`iid`, `item`, `itemvalue`, `effdate` and `thrudate`, labelled as historical
identifiers with effective-from/through dates. This corrects the first bounded
catalog pass, which selected static masters and missed this table. No historical
identifier rows have yet been captured; null intervals, mnemonic meanings and
multiple listings still need qualification.

The follow-up also found readable global component-price, total-return-factor,
adjustment, dividend and split tables. Their names and field descriptions do not
establish the return formula, quotation-unit conversion, currency treatment,
carry-forward semantics or historical publication availability. Monthly and
quarterly CRSP alias read checks were denied. The visible `crsp_a_stock_new`
namespace returned no eligible table objects; its name does not prove fresher data.

## Evidence and next step

The primary capture retained 107 query receipts and 101 payloads, including six
permission failures. The follow-up retained 40 receipts and 32 payloads, including
eight permission failures. All source hashes and failed receipts remain local;
Git contains aggregate findings, catalog metadata and recipes only. The failed
login attempt remains unchanged.

Next, capture dated global identifier candidates for all 3,559 frozen foreign
ISINs using this observed historical table, retaining null and ambiguous cases.
Qualify identifier types, intervals and listing/currency identity before any
price admission. In parallel, establish the usable U.S. coverage horizon and
prepare a bounded return/event diagnostic with positive split, dividend,
security-change and delisting cases. The exact proposed recipe and unresolved
semantics are recorded in the next-capture plan; no large price extract follows
automatically from an identity match.

Replay the aggregate identity audit with:

```powershell
.\.venv\Scripts\python.exe scripts/capture_p424_identity_v2.py audit
```

This delegates to the pinned original auditor with its output set to the new
version. Independent checks and validation are retained alongside the report.
No publication, runtime strategy change or performance outcome occurred; a
weakest-ETF performance chart is not applicable to this source prerequisite.

Validation: all 110 focused tests and Ruff pass, including 14 new metadata
capture/audit checks. Both aggregate assessments replay from retained inputs.
Source receipts, input hashes and the earlier failed attempt remain unchanged.
