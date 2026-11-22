# P4.24 — full equity-cohort holdings source check

Completed November 22, 2026. Acquired or reused all 235 frozen filings
across all 29 equity funds in the prior 52-candidate pool: 232 original fund/report
dates and three later amendments. Each fund has eight quarterly observations,
with cohort-specific dates from August 31, 2024 through July 31, 2026.

The existing identity/accounting contract passes 227 filings
for 28 funds. 8 filings remain explicit exclusions;
see the exception review below. No fund is ready for a P4.24 performance test:
long audited stock returns, corporate actions, delistings and the stock-basket
accounting contract are still outstanding.

## Source coverage and accounting

All 235 XML documents, 235 filing indexes and 50 distinct public daily indexes
are retained by hash (520 unique sources). Reused sources:
23 from the nine-file check and
34 from the P4.21 archive.
New sources: 463, approximately
8.97 MiB including compressed bodies and receipts. Prior
sources are referenced without copying or overwriting them. The new raw archive
is local under var/research/p424-holdings-20261122-v1; compact findings, source
references and hashes are retained here.

Every passing filing verifies CIK, file, series/class, report date, form, LEI,
fiscal year end, the public-index accession row and original acceptance timestamp.
The existing Decimal tolerances remain 0.02 USD for assets minus liabilities minus
NAV, and 0.02 percentage points for reported position weights versus line values
divided by NAV. Cash outside positions, negative residual net assets, collateral,
derivatives and non-equity positions are retained. No equity-weight normalization
or substitution of an ETF price for its holdings is performed.

| Fund | Observed report range | XMLs passing / captured | Minimum common-equity % NAV | Largest missing-identifier % NAV |
| --- | --- | ---: | ---: | ---: |
| EEM | 2024-08-31–2026-05-31 | 8 / 8 | 96.7701 | 0.000000 |
| EFA | 2024-10-31–2026-07-31 | 8 / 8 | 97.8610 | 0.000000 |
| EWA | 2024-08-31–2026-05-31 | 8 / 8 | 90.1221 | 0.000000 |
| EWC | 2024-08-31–2026-05-31 | 8 / 8 | 99.6484 | 0.000000 |
| EWG | 2024-08-31–2026-05-31 | 8 / 8 | 95.5393 | 0.000000 |
| EWH | 2024-08-31–2026-05-31 | 8 / 8 | 88.1312 | 0.000000 |
| EWJ | 2024-08-31–2026-05-31 | 8 / 8 | 98.8924 | 0.000000 |
| EWT | 2024-08-31–2026-05-31 | 8 / 8 | 98.9464 | 0.000000 |
| EWU | 2024-08-31–2026-05-31 | 8 / 8 | 98.9125 | 0.000000 |
| EWY | 2024-08-31–2026-05-31 | 8 / 8 | 96.4631 | 0.000000 |
| IAT | 2024-09-30–2026-06-30 | 8 / 8 | 99.4755 | 0.000000 |
| IBB | 2024-09-30–2026-06-30 | 9 / 9 | 99.8036 | 0.014010 |
| INDA | 2024-08-31–2026-05-31 | 8 / 8 | 99.3015 | 0.000000 |
| ITA | 2024-09-30–2026-06-30 | 8 / 8 | 99.8529 | 0.000000 |
| IWM | 2024-09-30–2026-06-30 | 9 / 9 | 99.5006 | 0.001837 |
| MCHI | 2024-08-31–2026-05-31 | 8 / 8 | 95.9013 | 0.000000 |
| MDY | 2024-09-30–2026-06-30 | 8 / 8 | 99.3350 | 0.000000 |
| SOXX | 2024-09-30–2026-06-30 | 9 / 9 | 99.7956 | 0.000000 |
| SPY | 2024-09-30–2026-06-30 | 8 / 8 | 99.9534 | 0.000000 |
| VGK | 2024-10-31–2026-07-31 | 0 / 8 | withheld | withheld |
| XLB | 2024-09-30–2026-06-30 | 8 / 8 | 99.6886 | 0.000000 |
| XLC | 2024-09-30–2026-06-30 | 8 / 8 | 99.7680 | 0.000000 |
| XLE | 2024-09-30–2026-06-30 | 8 / 8 | 99.6976 | 0.000000 |
| XLI | 2024-09-30–2026-06-30 | 8 / 8 | 99.8107 | 0.000000 |
| XLK | 2024-09-30–2026-06-30 | 8 / 8 | 99.8930 | 0.000000 |
| XLP | 2024-09-30–2026-06-30 | 8 / 8 | 99.5530 | 0.000000 |
| XLU | 2024-09-30–2026-06-30 | 8 / 8 | 99.6652 | 0.000000 |
| XLV | 2024-09-30–2026-06-30 | 8 / 8 | 99.6820 | 0.000000 |
| XLY | 2024-09-30–2026-06-30 | 8 / 8 | 99.8900 | 0.000000 |

The percentages above describe original source observations, excluding later
amendment duplicates. They are not stock-price coverage or portfolio performance.
The prior pool is today's declared research cohort, not a reconstructed historical
population of all ETFs. Quarterly snapshots do not establish monthly holdings,
continuous membership, between-filing share changes or several market eras.

Among passing originals, 3 filings have at least one common-equity
line without a syntactically usable CUSIP or ISIN. The largest affected weight is 0.014009661725% of NAV for IBB at 2025-12-31. All such lines remain present and flagged. Identifier checks are syntactic;
they do not validate checksums, share-class crosswalks, historical listings or
market-specific stock-price availability. Foreign securities and currencies
remain explicit in the detailed assessment. Duplicate identifier groups are not
collapsed or silently joined by ticker.

## VGK pooled-series exception

VGK's XML header lists multiple share classes of Vanguard European Stock Index
Fund, including ETF class C000015906. The retained SEC registry corroborates the
five classes in the first inspected XML as belonging to series S000005787.
This is a pooled-series scope difference, not evidence of the wrong ETF.
The frozen nine-file validator expects a single class, so the VGK filings remain
withheld under that contract. Neither the other classes nor their pooled NAV
were removed to force a pass. A separately versioned multi-class contract must
distinguish common portfolio holdings from ETF-class NAV, expenses and returns
before VGK is admitted. See [class review](vgk-class-review.json).

## Original vintages and knowledge dates

The [nine-file review](../p424-filings-20261122-v2/report.md) remains unchanged:
IBB/IWM/SOXX amendments correct securities-lending disclosures without changing
non-lending holdings. Original and amended source bytes remain distinct.
The two SPY name exceptions use only the already-reviewed accession-specific
identity evidence; there is no universal alias.

Conditional decision dates retain the frozen rule: public-index day, then a
later session close, then the following session open. Exact intraday public
dissemination remains unknown, and application capture time is separate.
All historical runtime available_at values remain null. These are source-audit
timelines, not a published or backtest-ready data service.

The diagnostic timeline chooses the latest eligible **report date** before
choosing its latest eligible revision. Thus a July 2026 amendment of September
2025 holdings cannot replace an already eligible March 2026 report. The amendment
is preserved as later correction evidence for its own observation date. Same-day
revision ambiguity fails explicitly; accession sorting cannot invent priority.

## Validation and next work

The exact frozen scope, metadata and helper recipes are pinned in
[protocol.json](protocol.json). [Assessment](assessment.json) retains all passing
filings, exclusions, unnormalized accounting, identifier diagnostics and conditional
timelines. [Capture receipt](capture.json) binds every source URL and both compressed
and decoded hashes. First-pass connection errors and any bounded transport recovery
are retained separately. The SEC contact remains local configuration.

Replay offline with `.venv\Scripts\python.exe scripts/extend_p424_holdings.py audit`.
Test and documentation results are recorded in [validation.json](validation.json).
The sealed assessment is compared rather than overwritten on replay. Source
archives remain retained inputs for the next qualification; there are no fitted
models, price extracts or performance outputs from this step.

Next: qualify the existing long stock-return/action/delisting sources against
these dated constituents, starting with source inventory, identifiers, return
conventions and coverage. Address VGK's pooled-series contract separately; preserve
the full cohort and named exclusions. Ingest and publish qualified histories
before any ETF / untilted stock clone / tilted clone performance protocol.
No horizon, tilt, rebalancing threshold, cost model or allocation has been chosen.
No portfolio outcomes were calculated, so no weakest-performance ETF chart applies.
