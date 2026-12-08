# P4.24 issue/listing evidence diagnostic

Completed the prepared deterministic 32-case diagnostic: two historical
cross-company transition controls, 24 actual same-company ambiguity cases and
six unique-issue controls. The sample retains every competing issue: 58 pairs,
34 companies and 232 unique report/decision date requests. It does not narrow
the full 29-fund / 3,559-ISIN research cohort.

All six frozen read-only queries completed. Source rows: 112 dated descriptor
history, 33 current security contexts, 33 current name contexts, 198 identifier
histories and 814 currency/quotation/status projection rows. No OHLCV or return
values were selected. Every extract and private query parameter is retained
outside Git with exact SQL, times, schema, counts and both checksums.

## What the evidence resolves—and what remains

Only 33 of the 58 requested issue pairs appear in the current global descriptor
tables. Of 232 date requests, 120 have an observation in the declared seven-day
backward window and 112 have none. Missing competing-feed observations cannot
be treated as proof that a listing is invalid or was not held.

For the 24 ambiguous cases' 96 report/decision contexts, 80 have exactly one
observed issue whose raw currency matches the SEC holding currency; 16 have no
raw match. Eight issue/date comparisons have an observed currency differing
from the SEC value. Both control categories have one raw match in each context,
although competing historical transition issues can lack observations.

The 702 non-null dated projection rows all carry quotation unit 1.0000; raw
price-status values are 10 (648 rows) and 5 (54 rows). These are provider values,
not independently qualified trading/quotation interpretations. Primary/market
history returns EPF, PRIHISTROW and MKTLIST with unresolved NULL boundaries and
code semantics. No listing or price series was admitted from these observations.

## Currency-parser correction

The frozen private preparation read direct SEC curCd only. Many public filings
instead store currencyConditional@curCd. Sample selection, pairs, dates and SQL
never depended on that field, so the capture remains valid. The initial diagnostic
is preserved in assessment.json. The versioned audit rereads the original hashed
SEC XML, supports both forms and rejects conflicting currencies; the corrected
result is assessment-v2.json. No query was rerun or source receipt changed.

## Next step

Inspect the observed counterpart daily-security feed's metadata and access, then
freeze the same pair/date currency-unit-status projection for the missing issue
contexts. Compare both feeds without selecting the one with available data by
default. Establish vendor primary-issue, exchange, currency and quotation-unit
semantics before a dated listing-selection contract. Keep the existing 32 missing
ISINs, full-cohort ambiguities, U.S. 2026 gap and CRSP/global overlap explicit.

The source gate is complete; mapping admission, audited price publication and
performance work remain separate. No strategy, broker or allocation changed.
No weakest-ETF performance chart applies to this source-only diagnostic.

Replay: `python scripts/audit_p424_listing_cases_v2.py` from the project virtual
environment. Four new boundary tests plus 19 related identity tests pass.
