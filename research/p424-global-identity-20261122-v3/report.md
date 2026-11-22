# P4.24 global historical identifiers captured

The replacement WRDS history table returned 4,339 distinct records covering
3,527 of the 3,559 requested non-U.S. ISINs (99.1%). All 36 frozen batches passed
and all 232 original holdings snapshots across 29 funds were audited. The
licensed records and exact queries are retained locally for reuse.

## What the holdings check found

Of 37,508 common-equity holding observations with a valid foreign ISIN:

| Dated mapping diagnostic | Observations |
| --- | ---: |
| One consistent issue at both report and conditional decision dates | 27,888 |
| Multiple issues at the report date | 9,430 |
| Multiple issues at the decision date | 8 |
| Date gap at the report date | 15 |
| Date gap at the decision date | 48 |
| No returned history for the identifier | 119 |

These are repeated holdings observations, not unique securities or portfolio
weights. All returned item codes are exactly `ISIN`. There are no exact duplicate
records, NULL endpoints or reversed intervals. In 4,218 rows the provider records
an explicit ending date of `2900-01-01`; the diagnostic preserves that date as
recorded, using ISO/Python date comparisons. It does not replace NULL with that
date or certify historical publication availability.

The 32 requested ISINs without returned history and all ambiguous cases remain
unresolved. Multiple issue IDs often represent different listings; we have not
selected an arbitrary first issue, current primary issue or best-returning line.
The 435 earlier CRSP-matched observations with an unreconciled foreign ISIN stay
an explicit overlap, without automatically combining the providers' coverage.
The public Marqeta contradiction and six missing-identifier lines remain excluded.
VGK retains pooled-series accounting and its original fund scope.

Independent review found that all 9,438 first ambiguity exclusions involve one
company with multiple issue IDs. The affected weight is substantial in several
funds. The following figures are arithmetic averages of unresolved source NAV
percentages across each fund's eight snapshots, not portfolio allocations:

| Fund | Average NAV with ambiguous issue mapping |
| --- | ---: |
| EWC | 99.69% |
| EWG | 92.15% |
| EWU | 81.99% |
| VGK (pooled series) | 74.21% |
| EFA | 69.07% |

Across the 2026 reports, 8,069 of 11,184 foreign holding observations have a
consistent candidate at both dates; 3,055 have issue ambiguity, 45 lack history
and 15 have date gaps. This adds global-source evidence for 2026 while leaving
the separate U.S. CRSP coverage gap unresolved.

## Why the source changed

The first connection failed before SQL; a credential-free check confirmed the
saved login file and a verified TLS route. A separately retained attempt then
completed the original plan but returned zero matches from `g_sec_history`.

A frozen aggregate/catalog diagnosis showed that this older table contains
EPF, MKTLIST and PRIHISTROW items, with no ISIN item. It also verified the
replacement `comp_na_daily_all.sec_idhist` table and its raw `efffrom`/`effthru`
fields. The new capture explicitly uses that observed route with the same
3,559 identifiers, date envelope and query bounds. Its schema name is not used
as a geographic filter. The provider's [identifier migration notice](https://www.support.marketplace.spglobal.com/content/dam/spglobal/mi/en/documents/marketplace/datasets/compustat/naandglobal/cusip-migration-notice.pdf)
supports using SEC_IDHIST for historical identifier changes; the observed WRDS
catalog and query receipts establish the actual route used here.

Current-master aggregate overlap was 3,239 identifiers. That count helped diagnose
the old route but was never used to fill historical mappings. Failed, empty,
routing and successful captures are separate retained archives. The original
frozen results and all prior evidence hashes remain unchanged.

## Next source qualification

Resolve competing issue/listing choices using dated primary-issue and market
information, listing currency, quotation units and the instrument actually held.
Inspect exact provider item definitions before applying a primary-listing rule;
keep the full candidate pool and unresolved observations visible. Then freeze
bounded price/return/action cases, with split, dividend and delisting treatment
and FX separately qualified. U.S. 2026 coverage remains a separate open gap.

The successful mapping diagnostics are source evidence only. No price or FX rows
were downloaded, no continuous history was published, and no strategy was tested.
A weakest-ETF performance chart is not applicable to this source prerequisite.

Replay the retained-source audit with:

```powershell
.\.venv\Scripts\python.exe scripts/capture_p424_global_identity_v3.py audit
```

Independent capture and aggregate reviews, source interpretation notes, the next
capture plan and validation records accompany this report.

Validation: all 157 focused tests and Ruff pass, including 47 global-identity
capture/audit tests. Primary and independent count/weight assessments replay
unchanged; 39 pinned capture inputs and all predecessor seals verify.
