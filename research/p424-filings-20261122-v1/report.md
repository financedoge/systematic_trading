# P4.24: filing vintages and SPY identity

November 22, 2026. **SPY's name transition is corroborated. The original/amended
holdings comparison remains incomplete because SEC raw-file access is blocked.**
No holdings publication or strategy replay follows from this check.

## What was established

The frozen scope is three September 30, 2025 original/amended pairs for IBB,
IWM and SOXX, plus SPY's December 2025, March 2026 and June 2026 identity controls.
These are source-quality controls drawn from the prior full-pool inventory,
not a selected strategy universe.

Reverified the retained SEC source hashes and metadata-member hashes for four
release quarters. All nine accessions match their CIK, investment-company file,
series, report date, filing date and form. Assets less liabilities equals NAV
exactly for all nine. All 47 columns of each original/amended fund-information
row match except the accession key. This comparison does not include the
separate holdings or securities-lending tables.

| Fund | Original accession | Amended accession | Unchanged reported NAV |
| --- | --- | --- | ---: |
| IBB | 0002071691-25-007626 | 0002071691-26-015779 | $5,940,781,360.84 |
| IWM | 0002071691-25-007652 | 0002071691-26-015814 | $70,946,292,252.29 |
| SOXX | 0002071691-25-007653 | 0002071691-26-015796 | $14,727,819,251.01 |

The originals were filed November 26, 2025; amendments were filed July 13, 2026,
229 days later. A later amendment cannot be assigned to the original filing's
information set. Acceptance timestamps observed on SEC filing pages are distinct
from public dissemination and this session's capture time. Daily dissemination
feeds were not retained successfully, so no historical `available_at` is assigned.
[IBB original](https://www.sec.gov/Archives/edgar/data/1100663/000207169125007626/0002071691-25-007626-index.htm) ·
[IBB amendment](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015779/0002071691-26-015779-index.htm) ·
[SOXX amendment](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015796/0002071691-26-015796-index.htm) ·
[IWM amendment](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015814/0002071691-26-015814-index.htm).

IBB's rendered amendment explicitly identifies corrected securities-on-loan
reporting in Item C.12.c. That is the issuer's stated reason, not an independently
completed position comparison. The complete original/amended positions, lending
values and weights have not been compared. The same explanation must not be
assumed for SOXX or IWM without inspecting their own evidence.
[IBB explanatory note](https://www.sec.gov/Archives/edgar/data/1100663/000207169126015779/xslFormNPORT-P_X01/primary_doc.xml).

## SPY's dated identity

The sponsor's December 25, 2025 announcement states that the name changes to
State Street SPDR S&P 500 ETF Trust effective January 26, 2026, with existing
unitholdings unaffected. It distinguishes the December 19 trust-deed amendment
from the effective name date. The January 13 NYSE/PDR notice corroborates
January 26 and retains ticker SPY. Exact response bytes and hashes for both
notices are saved locally.
[Sponsor announcement on SGX](https://links.sgx.com/FileOpen/v4%20SP500%20-%20Change%20of%20Name%20Announcement.ashx?App=Announcement&FileID=870585) ·
[NYSE/PDR announcement](https://ir.theice.com/press/news-details/2026/NYSE-and-PDR-Services-LLC-Announce-Name-Change-for-Three-Exchange-Traded-Funds/default.aspx).

All three SEC metadata controls retain CIK 884394, file 811-06125 and LEI
549300NZAMSJ8FXPQQ63. The December report retains the earlier name; the March
and June reports carry the new name. The December report was filed in February,
after the effective change; report-period names and acceptance dates must remain
separate. Current EDGAR filer headings may still show the earlier name.

The two flagged March/June names are therefore corroborated as the same trust
within these dated controls. The [identity review](identity-review.json) does not
introduce a global string alias, modify the frozen inventory, certify price
identity through earlier eras or admit a holdings snapshot. Original XML and
dissemination evidence remain separate requirements.

## Access limitation and fallback

All 27 direct archive requests returned HTTP 403: nine XMLs, nine filing indexes
and nine daily-index attempts, including repeated dates. Error bodies, requested
URLs, hashes and capture times are retained. A browser attempt timed out.
Web retrieval exposed selected rendered filing/index pages, but raw XML is not
available through that text interface and the large IWM rendering exceeded its
content limit. Saved web-tool results are explicitly labelled rendered excerpts;
they are not substituted for original XML bytes.

A bounded official bulk-data probe returned a 64 KiB ZIP suffix. Subsequent
range requests for explanatory notes returned HTTP 403. The ZIP directory shows
that the original-quarter holdings table alone is about 264 MB compressed;
no whole ZIP or large holdings bundle was downloaded. The
[fallback amendment](bulk-fallback-amendment.json) preserves the narrower scope.
The reproducible offline assessment uses only already verified metadata.

## Remaining work and validation

The immediate gate is successful acquisition of the nine original XMLs and
dated dissemination feeds, then the exact position, lending and weight comparison.
The six IBB/IWM/SOXX XMLs must be kept as separate accessions; no overwrite or
backdating. Full-cohort holdings across eras, long stock total returns/actions,
delistings and stock-basket accounting remain later prerequisites. P4.24 is still
deferred and no fund is newly research-ready from this session.

The capture recipe is `scripts/qualify_p424_filings.py capture`. The offline
metadata check is `scripts/inspect_p424_bulk_notes.py`; its explicit
`--capture-notes` option retries the bounded alternative, without downloading
the holdings table. Network capture requires accessible SEC source endpoints;
there is no background agent retry or calculation job.

Twelve new regressions cover mixed identities/accessions, wrong dates/forms,
unreviewed names, decimal balances, missing/added comparison fields, feed
backdating, duplicate public-feed rows, ZIP identity and CRC corruption.
Together with the previous inventory suite, 21 tests pass; focused Ruff passes.
No shared service, executable pin, asset registry, active publication, allocation,
approval or broker state changed. No weakest-performance chart applies because
no portfolio outcome was calculated.

Retain compact source evidence, failures, recipe and findings. There are no
large generated portfolios or model fits. Sole WRDS archives were neither read
anew nor modified in this session.

[Frozen scope](protocol.json) · [Verified metadata and provenance](bulk-evidence.json) ·
[Pair assessment](metadata-assessment.json) · [Capture failures](capture-status.json) ·
[Identity review](identity-review.json) · [Artifact hashes](artifact-manifest.json).
