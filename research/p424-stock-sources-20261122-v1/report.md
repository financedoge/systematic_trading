# P4.24 — stock-source, dated identity and return-convention audit

Completed November 22, 2026. This is source qualification, with no strategy test,
new price download, runtime publication or licensed-row export.

The retained archives do not establish a long, qualified constituent total-return
panel for this cohort. The audit checks all 232 original snapshots across all
29 equity funds and retains the three amendments through the prior sealed review.
The resulting source request contains 3,904 checksum-valid CUSIPs and 3,559
checksum-valid non-US ISINs. They are public SEC identifiers, not a licensed
security crosswalk or 7,463 necessarily distinct/tradable stocks.

## What is actually retained

Eight WRDS archive manifests and 74 retained query responses verify, including
supporting files, compressed hashes, available decoded hashes, row counts and
row shape. Two older access-probe manifests did not record decoded hashes;
those are computed now and explicitly distinguished from original receipts.
Failed queries and an incomplete Alpha33 capture remain labelled as such.
Their source rows are not used to fill the completed capture.

- Broad completed CRSP extract: 28 chunks covering February 28–May 30, 2025,
  with raw open/close and identifiers/flags. The published Alpha33 projection
  has 173,702 stock rows for 2,734 securities and 64 sessions. Its readback receipt
  is historical; this step did not rerun the native publication readback.
  The extract lacks actual total-return and corporate-action fields.
- Full-field CRSP pilot: 2,783 rows for 11 securities, February 27, 2024–February
  28, 2025. Return, dividend, factor and delisting flags exist, but all sampled
  delisting flags are N. This does not validate a positive delisting/payoff case.
- Older governed batch: 5,356 catalog entries, with 1,071 audited with limitations,
  3,482 requiring review and 803 unavailable. A bounded GovernedInputs read verified
  the catalog, policy and three sample audits; no bar histories were swept.
  The union date range 1962–2026 is not full-cohort continuous coverage. No catalog
  entry certifies historical availability or full listing history. Its policy
  distinguishes dividend/split-back-adjusted prices from a reinvestment total-return
  index; neither that nor reconstructed raw bars establishes execution-ready stock
  action accounting.

Exact fields, hashes, timestamps, source-release limitations and metadata references
are retained in [assessment](assessment.json) and
[governed catalog inventory](governed-catalog-inventory.json). No existing archive
was deleted, copied wholesale, or promoted by this inspection.

## Dated identity coverage

A direct valid CUSIP or consistent US-ISIN embedded CUSIP must match exactly one
retained CRSP identity interval at the holdings report date, and the same permanent
identifier at the conditional decision date. Exact duplicate records across extracts
are deduplicated; competing records remain ambiguous. A foreign ISIN alone cannot
be converted into an assumed CUSIP. No ticker-only matching is used.
Matching identifiers alone does not establish trading venue, currency, FX or an
interchangeable dual-listed price series; those remain qualification requirements.

| Fund | Minimum / maximum matched % of reported NAV across eight observations |
| --- | ---: |
| EEM | 0.000% / 0.054% |
| EFA | 0.000% / 0.000% |
| EWA | 0.000% / 0.000% |
| EWC | 0.000% / 0.873% |
| EWG | 0.000% / 0.000% |
| EWH | 0.000% / 0.000% |
| EWJ | 0.000% / 0.000% |
| EWT | 0.000% / 0.000% |
| EWU | 0.000% / 0.000% |
| EWY | 0.000% / 0.000% |
| IAT | 0.000% / 99.525% |
| IBB | 0.000% / 97.008% |
| INDA | 0.000% / 0.000% |
| ITA | 0.000% / 99.956% |
| IWM | 0.000% / 93.128% |
| MCHI | 0.000% / 0.224% |
| MDY | 0.000% / 95.360% |
| SOXX | 0.000% / 96.200% |
| SPY | 0.000% / 97.155% |
| VGK | 0.000% / 0.000% |
| XLB | 0.000% / 75.377% |
| XLC | 0.000% / 99.908% |
| XLE | 0.000% / 99.746% |
| XLI | 0.000% / 93.400% |
| XLK | 0.000% / 96.315% |
| XLP | 0.000% / 98.948% |
| XLU | 0.000% / 99.802% |
| XLV | 0.000% / 97.409% |
| XLY | 0.000% / 97.052% |

These are conditional source-identity diagnostics, not qualified return weights or
coverage of an investable basket. The zero minimum for every fund reflects gaps in
the retained dated identity evidence; it is not proof that a vendor has no data.
Across repeated fund/report observations, 64,952 common-equity lines include
33,733 requiring a foreign-ISIN bridge, 11,591 without a retained dated identity,
and 3,220 whose identity cannot be confirmed through the decision date. These
are overlapping-fund/time observation counts, not unique-stock counts.
All original weights, cash/residuals and 1,584 non-common-equity lines remain
explicit. Any prior raw-price observation is deliberately not labelled long or
complete coverage. No retained CRSP raw-price series reaches both endpoints of
the preparation envelope, August 31, 2023–November 20, 2026; this envelope is not
a selected signal horizon or performance evaluation period.

One public identity conflict is actionable: IWM's June 30, 2026 filing reports
Marqeta CUSIP 57142B203 alongside ISIN US57142B1044, embedding a different CUSIP.
Both pass their own checksums. The line is 0.044048870609% of NAV and remains
excluded pending dated corporate-action/security-class evidence. Six additional
common-equity lines have missing identifiers. Exact public line references are
retained in assessment.json; nothing was silently corrected.

## VGK pooled-series review

The independent versioned review passes all eight original VGK filings. Each has
five unique reported share classes in the same registered series, with VGK class
C000015906 present once. Balance residuals are zero; maximum weight discrepancy
is 6.133158660247164E-10 percentage points. The denominator remains pooled-series
NAV, and all non-equity positions and residual net assets remain present.

This resolves the source-structure question that triggered the earlier single-class
validator. The earlier frozen exclusion is preserved. This new diagnostic is not
ETF-class NAV, fees, daily returns, runtime asset registration or data admission.
Class-tagged monthly-return disclosures exist, but do not supply a qualified daily
return history. [Exact review and contract proposal](vgk-pooled-source-review.json).

## Return and event rules for the next extract

CRSP CIZ DlyRet is already a total return. Dividend amounts support reconciliation;
they must not be paid a second time in a return-index replay. A DlyDelFlg=Y row
identifies a delisting return; appending legacy DLRET again would double count it.
Retain return missingness/duration flags and distinguish trade, bid/ask and total
return observations. An Alpha33 trade-close filter is not a valid blanket filter
for these return rows. [CRSP CIZ guide](https://www.crsp.org/wp-content/uploads/guides/CRSP_US_Stock_%26_Indexes_Database_Guide_Flat_File_Format_2.0.pdf).

CIZ daily delisting fields can be recorded on the next trading day after delisting,
which need not be the payment date. Preserve terminal-event rows and reconcile
cash timing separately for raw-share accounting; never truncate at the final
exchange price or substitute zero for a missing delisting return.
[CRSP mapping conventions](https://www.crsp.org/wp-content/uploads/appendix/FlagType_MU.html).

## Next concrete step and validation

[next-capture-plan.json](next-capture-plan.json) fixes the next read-only identity
query, the public identifier input hash, 100-key partitions, a 20,000-row per-chunk
bound, 90-second statement timeout and explicit stop conditions. It also calls for
metadata discovery of global sources and distribution/delisting tables before
writing event queries. Earlier CRSP/TAQ-only probes do not establish global
entitlement or lack of coverage. Retain exact SQL/parameters, release or unknown
release, capture time, schema, row counts and compressed/decoded hashes locally.

Refresh dated identities and discover schemas first. Then freeze bounded daily
return/event capture with split, ordinary/nonordinary dividend, security-change
and positive delisting cases; verify terminal handling and independent overlap.
Audit and publish a supported continuous version before any portfolio calculation.
Older holdings availability across multiple eras remains a separate gap.

Validation: 67 focused tests (15 new), Ruff and documentation links pass. The
source audit can be rerun offline with
`.venv\Scripts\python.exe scripts/audit_p424_stock_sources.py audit`.
The catalog and VGK review runners require a fresh output path and retain input
hashes. This source-only round has no trained policy or portfolio outcomes, so
there is no weakest-performance ETF chart to produce. No strategy, allocation,
broker guard or frozen executable version changed.
