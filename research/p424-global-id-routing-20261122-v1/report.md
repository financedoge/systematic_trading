# Historical-identifier routing diagnosis

All seven aggregate/catalog queries succeeded. The old global history table
contains only EPF (91,686 rows), MKTLIST (5,121) and PRIHISTROW (85,604); no ISIN
item was returned by the complete item-group profile. This explains the empty
exact-ISIN cohort capture. The diagnostic is time-limited, but its aggregates
scan underlying table rows; the output remains bounded to 100 item groups.

The current global master has 3,239 exact matches to the 3,559 requested ISINs.
This count is source-presence evidence only and cannot backfill history.

The already-observed comp_na_daily_all.sec_idhist table is readable and exposes
gvkey, iid, item, itemvalue, efffrom and effthru. Its source label is not a claim
that all rows are North American. The new recipe preserves the entire foreign
ISIN cohort and raw date column names, with NULL endpoints unresolved. The
current identifier table is readable too, but is not a substitute for history.

All source/supporting hashes, exact query text/parameters and output bounds were
checked. No identifier mapping or price rows were requested in this diagnosis.
The prepared replacement capture and prior empty attempt remain separately
versioned. No historical-availability, listing/currency or return admission.
