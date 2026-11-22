# Direct-stock momentum: retained-source readiness

November 22, 2026. This completes a bounded data inventory, not a strategy test.
P4.24 remains deferred until its inputs and accounting qualify. The comparison
still intended is the ETF, an untilted basket of its disclosed constituents,
and a momentum-tilted version of that same basket.

## Where the research programme stopped

The ETF net-retest programme is complete: cash-relative momentum, six Alpha101
signals, expanded FR25, breadth/stability and class/volatility construction.
The constituent Alpha33 pilot was set aside after its short sample failed to
establish an edge. The later FR25 stop study is closed; the historical conditional
FR25 sleeve is archived. This session corrected stale queue summaries rather than
reopening those studies. See the [current plan](../../docs/signal-decay-and-alpha-plan.md).

## New source-coverage findings

Re-read eight retained SEC N-PORT release prefixes, 2024 Q4–2026 Q3. Each source
hash, decoded ZIP member hash and CRC verifies against the earlier receipts.
The earlier pilot filtered these releases to one report date; this inventory
retains every matching candidate date without calculating portfolio outcomes.

| Evidence | Verified inventory | What remains unqualified |
| --- | --- | --- |
| Candidate scope | All 52 prior candidates; 29 equity funds and 23 outside stock-constituent scope | Historical membership of the ETF universe |
| SEC metadata | 235 filings, 232 fund/report dates; eight report dates per equity fund | Full holdings, dated identity and dissemination at each decision |
| SEC report-date range | August 31, 2024–July 31, 2026 | Longer chronological coverage across market eras |
| Complete retained filings | 16 original XML snapshots, all December 31, 2024 | Other 219 filing documents, including amendments |
| WRDS holdings archive | 2,012 candidate portfolio/report dates, December 2020–September 2026 | Full positions across dates, revision and dissemination semantics |
| Broad stock-price publication receipt | 173,702 stock observations; 64 raw open/close sessions | Long adjusted/total-return history, actions, delistings and stock costs |
| Governed services | All 15 executable contracts validate; existing adjusted-price/raw-activity assets identified | Separately governed holdings/action inputs and direct-stock momentum contract |

There are **three amendment candidates** for September 30, 2025, all filed
July 13, 2026: IBB `0002071691-26-015779`, SOXX `0002071691-26-015796`, and
IWM `0002071691-26-015814`. A reconstruction must retain originals and amendments
separately. This inventory has not inspected the changed positions and cannot
infer that either version was available before its public dissemination.

Two SPY records, March 31 and June 30, 2026, use
`State Street(R) SPDR(R) S&P 500(R) ETF Trust`, differing from the pinned 2024
trust name. CIK and investment-company file number match, but that alone does
not certify the dated transition. Both remain `identity_review_required`.
The first inventory attempt stopped on this mismatch; the
[recorded amendment](inventory-amendment.json) allows reporting excluded records,
without normalizing the name or changing an admission rule.

All 235 records retain null `historical_available_at`. A release index's filing
date is not a substitute for original documents, public dissemination receipts,
identity validation, amendments and position/balance reconciliation. The 2024
fund registry is only a candidate lookup for later dates. The 13 equity funds
missing from the December-only pilot have eight candidate report dates each;
they are not missing from the retained source indexes altogether.

## Reuse and remaining gates

Both referenced WRDS archives verified: five holdings queries and 31 stock-price/
identity queries, including compressed and decoded hashes and row counts. This
does not requalify their historical availability. Exact SQL, identifiers and
licensed rows remain in their existing local archives; this report contains
only aggregates and public filing references. No source copy was removed.

The Alpha33 publication remains a raw same-session price panel, February 28–May
30, 2025. Its source extract has no return or corporate-action fields. It cannot
be repurposed as a multi-month total-return panel. Other longer stock histories
have not been requalified here. This check reads the retained publication
receipt, not a new native-store readback or a complete audit of all current data.

The [reuse review](reuse-review.json) records asset searches and exact versions.
`prices-adjusted-v1` and `activity-raw-v1` are conditional reuse candidates;
`m1-selection-v1` implements ETF selection, not a stock tilt around parent weights.
No holdings or corporate-action asset matched the catalog searches. Existing
cash/order accounting is a foundation, but direct-share splits, dividend cash,
delistings and cash-in-lieu require their own validated contract. A synthetic
adjusted-unit study must not be described as raw-share execution readiness.

No fund is established as P4.24-ready by this inventory. No momentum horizon,
tilt strength, stock-cost assumptions or selection protocol has been chosen.
Monthly/dynamic adoption, chronological selection, matched net outcomes and
winner-withholding checks remain requirements for the future declared study.

## Next bounded work

1. Inspect original and amended September 2025 IBB/IWM/SOXX XMLs, public release
   receipts and position differences; preserve both vintages. Verify the dated
   SPY identity transition from primary documents. These are source controls,
   not a selected strategy universe or performance sample.
2. Extend dated holdings across the full eligible equity cohort and older eras.
   Freeze an explicit holdings-age/drift policy before constructing any baskets.
3. Qualify and publish long stock returns, corporate actions, exits and required
   raw execution/liquidity fields with stable identities and retained WRDS extracts.
4. Validate stock-basket accounting and freeze the concrete ETF / untilted clone /
   tilted clone experiment before calculating returns. Discuss investment choices
   at that point; data preparation can continue under the existing cadence.

## Validation and retention

Nine focused regressions pass, covering identity exclusions, missing tables,
duplicate accessions, preserved amendments, hash corruption, both WRDS count
schemas and absence of licensed rows from generated receipts. Ruff and all
15 executable contracts pass. No shared service or registered asset changed;
no independent engine run is needed because no portfolio replay occurred.
There is no weakest-performance chart for a data-only inventory.

Runner: `scripts/inventory_p424_readiness.py`. It uses only retained sources and
refuses to overwrite a completed assessment. New evidence requires a new version.
Retain this compact inventory, recipe, source references and validation receipt;
do not duplicate the source archives or create model/output bundles.

[Frozen scope](protocol.json) · [Per-fund matrix and source receipts](assessment.json) ·
[Public filing candidates](sec-filing-candidates.json) ·
[Artifact hashes](artifact-manifest.json).
