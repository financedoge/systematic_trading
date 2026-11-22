# P4.24 — original XML and amendment qualification

Completed November 22, 2026. The operator supplied an authorized SEC contact;
the ignored local request header now declares it. A single frozen XML probe
returned HTTP 200, followed by successful acquisition of all nine XMLs, nine
filing indexes and five distinct daily indexes. Previous failed responses and
the [v1 findings](../p424-filings-20261122-v1/report.md) remain sealed unchanged.
This resolves the observed access block for this bounded capture; it does not
establish a general guarantee about SEC access from this network.

## Amendment result

All three amendments identify corrections to Item C.12.c securities-on-loan
reporting. Exact semantic comparison confirms unchanged non-lending position
fields, including identifiers, shares, USD values and filed NAV percentages.
Position matching uses the entire non-lending XML multiset, preserves duplicate
lines, and does not join on ticker. All changed positions have unique matches.
The remaining semantic trees are identical after excluding lending disclosures,
explanatory notes and amendment form/reference headers. All field differences
are retained in [assessment.json](assessment.json).

| Fund | Position lines, each vintage | Lending corrections | Amended reported loan value, USD |
| --- | ---: | ---: | ---: |
| IBB | 254 | 184 | 713,805,024.389196 |
| IWM | 1,981 | 975 | 11,051,965,387.608084 |
| SOXX | 33 | 10 | 252,245,919.050000 |

The originals report no securities on loan at position level; those amended
lines replace the original N flag with Y and a loan value. These are corrections
to the same September 30, 2025 observation, not new holdings acquired in July.
The unchanged fund-level fields do not validate the erroneous original lending
disclosures or make the amendments historically known sooner.

Original [IBB](https://www.sec.gov/Archives/edgar/data/1100663/000207169125007626/primary_doc.xml),
[IWM](https://www.sec.gov/Archives/edgar/data/1100663/000207169125007652/primary_doc.xml) and
[SOXX](https://www.sec.gov/Archives/edgar/data/1100663/000207169125007653/primary_doc.xml)
were filed November 26, 2025. Amended
[IBB](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015779/primary_doc.xml),
[IWM](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015814/primary_doc.xml) and
[SOXX](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015796/primary_doc.xml)
were filed July 13, 2026, 229 days later. Exact decoded response bytes, hashes,
acceptance timestamps and matching public-index rows are retained under sources/
and filings/; acquisition time is recorded separately.

## Identity, accounting and availability

All nine XMLs agree with frozen CIK, investment-company file, series/class where
applicable, form, report date and registrant metadata. Fiscal year end is checked
separately from holdings observation date. Assets minus liabilities minus NAV
equals zero for every filing; summed filed position percentages agree with line
values/NAV within the existing 0.02-percentage-point tolerance (maximum absolute
residual below 0.000000001 percentage points). Cash outside the position list,
liabilities, negative residual net assets, derivatives, short-term investment
vehicles and other non-equity lines are retained without renormalization.

SPY's December 2025, March 2026 and June 2026 XMLs corroborate the scoped
[dated identity review](../p424-filings-20261122-v1/identity-review.json): CIK
884394, file 811-06125 and LEI 549300NZAMSJ8FXPQQ63 remain constant across the
January 26 name transition. December/March have 503 equity lines; June has 503
equity lines and one debt line. The older report-period name remains distinct
from current labels. No global alias or price-identity approval follows.

The public daily index supplies day-level dissemination evidence; filing
acceptance is not substituted for exact public intraday dissemination. Under
the frozen rule, require a later trading-session close and then the following
session open. The conditional earliest opens are December 1, 2025 for the three
originals and July 15, 2026 for their amendments. SPY controls yield March 2,
June 1 and September 1, 2026. The project NYSE calendar recipe is hash-recorded;
these are source-rule dates, not runtime publication or historical availability
claims. All historical_available_at values remain null. The capture today
does not prove that this application possessed the documents historically.

## Validation and next gate

The offline audit rechecks parent seals, every retained source hash, frozen
metadata, identity, accounting, amendment references and public-index rows.
Forty-one focused regressions and Ruff pass. Tests cover source corruption,
identity/vintage mismatches, attribute/share changes, reordered duplicate
positions, delayed amendment use, the successful capture path and sealed-output
protection. The contact header is scoped to SEC hosts in this capture runner.
Local email configuration and probe details are not copied into tracked recipes.

Replay: `.venv\Scripts\python.exe scripts/audit_p424_filings.py`. Once sealed,
the runner verifies the existing assessment instead of overwriting it. Source
capture requires a new output revision if an artifact manifest already exists.
The bounded protocol and source receipts are compact prerequisite evidence;
there are no model fits, price extracts or disposable performance outputs.

Next: declare the full 29-equity-fund holdings extension and qualify longer
stock total-return, corporate-action and delisting inputs through existing
audited publication contracts. Identify coverage and identity exclusions before
freezing an ETF / untilted stock clone / momentum-tilted clone experiment.
P4.24 strategy design/backtesting remains deferred. This check grants no source
publication, strategy admission, monitoring, promotion or execution authority.
No performance study occurred, so there is no weakest-ETF outcome to chart.
