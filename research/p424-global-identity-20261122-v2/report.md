# Retained empty historical-identifier capture

All 36 frozen batches completed for all 3,559 foreign ISINs, returning zero rows.
The aggregate auditor replayed all 232 snapshots / 29 funds without admitting
any global mappings. This result is not evidence that the securities or their
historical identifiers are absent from WRDS.

A separately retained aggregate/catalog diagnosis found no ISIN item in the
queried old history table and identified a readable replacement sec_idhist
source. Preserve this empty result and its hashes; capture the observed new
route in a new version with the same cohort and limits. No prices or publication.
