"""Render the completed source-qualification findings without portfolio outcomes."""

from collections import Counter
from decimal import Decimal

from extend_p424_holdings import OUT, ROOT, read


def report():
    a = read(OUT / "assessment.json")
    p = read(OUT / "protocol.json")
    c = read(OUT / "capture.json")
    if (OUT / "artifact-manifest.json").exists():
        raise FileExistsError("Sealed findings")
    if not c["complete"]:
        raise ValueError("Finish or explicitly disposition incomplete capture first")
    planned = p["filings"]
    completed = sum(f["complete"] for f in a["fund_matrix"].values())
    categories = Counter()
    for filing in a["filings"].values():
        categories.update(filing["categories"])
    observed = [r for r in a["filings"].values() if r["form"] == "NPORT-P"]
    missing = [r for r in observed if r["identifier_missing_lines"]]
    missing_max = max(missing, key=lambda r: Decimal(r["identifier_missing_pct_nav"]), default=None)
    source_origins = a["source_origins"]
    new_bytes = sum((ROOT / v["body_path"]).stat().st_size + (ROOT / v["receipt_path"]).stat().st_size
                    for v in c["sources"].values() if v["origin"] == "new_cohort_capture")
    text = f"""# P4.24 — full equity-cohort holdings source check

Completed November 22, 2026. Acquired or reused all {len(planned)} frozen filings
across all 29 equity funds in the prior 52-candidate pool: 232 original fund/report
dates and three later amendments. Each fund has eight quarterly observations,
with cohort-specific dates from August 31, 2024 through July 31, 2026.

The existing identity/accounting contract passes {a['checked_filings']} filings
for {completed} funds. {len(a['failures'])} filings remain explicit exclusions;
see the exception review below. No fund is ready for a P4.24 performance test:
long audited stock returns, corporate actions, delistings and the stock-basket
accounting contract are still outstanding.

## Source coverage and accounting

All 235 XML documents, 235 filing indexes and 50 distinct public daily indexes
are retained by hash ({a['unique_sources']} unique sources). Reused sources:
{source_origins.get('prior_nine_file_check', 0)} from the nine-file check and
{source_origins.get('retained_p421_source', 0)} from the P4.21 archive.
New sources: {source_origins.get('new_cohort_capture', 0)}, approximately
{new_bytes / 1024**2:.2f} MiB including compressed bodies and receipts. Prior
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
"""
    for symbol, fund in sorted(a["fund_matrix"].items()):
        dates = sorted({r["as_of"] for r in planned if r["symbol"] == symbol})
        if fund["passed_filings"]:
            equity = f"{Decimal(fund['min_common_equity_pct_nav']):.4f}"
            missing_pct = f"{Decimal(fund['max_identifier_missing_pct_nav']):.6f}"
        else:
            equity, missing_pct = "withheld", "withheld"
        text += f"| {symbol} | {dates[0]}–{dates[-1]} | {fund['passed_filings']} / {fund['planned_filings']} | {equity} | {missing_pct} |\n"
    text += f"""
The percentages above describe original source observations, excluding later
amendment duplicates. They are not stock-price coverage or portfolio performance.
The prior pool is today's declared research cohort, not a reconstructed historical
population of all ETFs. Quarterly snapshots do not establish monthly holdings,
continuous membership, between-filing share changes or several market eras.

Among passing originals, {len(missing)} filings have at least one common-equity
line without a syntactically usable CUSIP or ISIN. """
    if missing_max:
        text += (f"The largest affected weight is {missing_max['identifier_missing_pct_nav']}% "
                 f"of NAV for {missing_max['symbol']} at {missing_max['as_of']}. ")
    text += """All such lines remain present and flagged. Identifier checks are syntactic;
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

Replay offline with `.venv\\Scripts\\python.exe scripts/extend_p424_holdings.py audit`.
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
"""
    (OUT / "report.md").write_text(text, encoding="utf8")
    print("Wrote source findings for", len(a["fund_matrix"]), "funds")


if __name__ == "__main__":
    report()
