# P4.24 data qualification — 2026-11-22

Status: several source gates advanced; **not ready for strategy discovery**.
The full 29-fund scope is retained. No source diagnostic admits a mapping or
publishes prices, FX or returns. No performance selection or backtest occurred.

## Completed checks

- Matched counterpart feed: 97 previously absent date requests now have evidence.
  Combined coverage is 217/232 requests. All 96 ambiguous-case contexts have
  exactly one raw currency match; this is useful context, not held-listing proof.
- Bounded price/action capture: 2,307 price observations (including repeated
  observations across requested windows), 283 factor records, 244 dividend
  records and one global split record. A connection failure was retained;
  a separately frozen recovery partitioned the same failed requests.
- Vendor-assembled reconciliation: all 2,307 price keys and compared price,
  adjustment, currency and status values agree. All global assembled factors
  are positive; 665 North American assembled factors are missing (USD rows).
  Of finite factor comparisons, 1,034 differ and 64 agree. This is evidence of
  an unresolved construction difference, not proof that either source is wrong.
  Do not join NULL-ended intervals by assuming they are open-ended.
- Price-status reference: code 5 represents carried prices. Codes 3/4 describe
  different price constructions and code 10 denotes reported prices. Retain
  those distinctions; a current value does not establish a fresh traded price.
- FX: direct USD queries only found GBP/USD. The explicitly frozen GBP route
  returned all 2,626 expected currency/date records in each feed, with exact
  cross-feed agreement and positive rates. There are 52 CF-coded rows per feed.
  The vendor-authored February 2011 manual documents the GBP cross-rate direction;
  it does not certify current fixing time or historical publication availability.
- U.S. events: 68 distribution records and eight delistings, then 56 daily rows
  in eight predeclared windows. All four selected terminal returns equal the
  already included daily total returns. Adding them again would double-count.
  All sampled returns carry the available flag. Adjustment/security-payment
  examples do not substitute for a clean split or unsupported-terminal control.

## Readiness blockers

The full-cohort listing ambiguities remain unresolved. The 32 diagnostic cases
must not replace the full supported universe. Currency equality alone cannot
select a held listing; current descriptors cannot backfill historical identity.

The retained CRSP annual vintage stops in 2025, while the SEC snapshots extend
into 2026. Prior monthly/quarterly alias probes were denied. A newer licensed,
readable source is needed; no source substitution or reduced study horizon has
been authorized by this diagnostic.

Global factor construction, missing factors, tax basis, quote-unit conventions,
terminal handling and FX timing still need qualification. The assembled source
is a distinct candidate recipe, not a license to bypass these checks. Complete
continuous histories must subsequently pass audit and publication with pinned
input hashes before a strategy study. Eight snapshots per fund do not establish
long chronological holdings coverage.

See [machine-readable readiness](readiness.json),
[listing comparison](counterpart-assessment.json),
[return structure](return-assessment.json),
[assembled reconciliation](assembled-assessment.json),
[FX check](fx-assessment.json), and [U.S. events](us-assessment.json).

## Retention and validation

All WRDS query payloads, private parameters, schemas, capture timestamps and
compressed/decoded hashes remain in local source archives. Preserve the sole
retained WRDS copies. Licensed rows and mappings are excluded from Git; only
compact aggregates, protocols and recipes belong here. Source releases remain
unknown where the provider did not expose a version. These are source archives,
not an audited research publication or proof of point-in-time availability.

51 focused tests passed, including tamper/query/overflow rejection, missing
factor intervals, duplicate records and currency ambiguity. The already frozen
assembled preparer has one harmless F541 redundant f-string prefix; preserve its
bytes rather than rewrite captured provenance. No runtime, strategy, broker or
execution-authority behavior changed. No performance-based weakest-ETF chart
applies to this source-only round.
