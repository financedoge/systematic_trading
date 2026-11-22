"""Bounded full-cohort SEC source qualification; no holdings publication or returns."""

import argparse
import gzip
import re
import shutil
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

import qualify_p424_filings as capture
from acquire_p421_quarter import TABLES, members
from audit_p424_filings import NS, conservative_dates, positions, validate_xml
from inspect_p424_bulk_notes import selected_rows, validate_metadata
from qualify_p424_filings import ROOT, digest, feed_line, read, save

OUT = ROOT / "research/p424-holdings-20261122-v1"
CACHE = ROOT / "var/research/p424-holdings-20261122-v1"
READINESS = ROOT / "research/p424-readiness-20261122-v1"
PRIOR = ROOT / "research/p421-quarter-20261104-v1"
V2 = ROOT / "research/p424-filings-20261122-v2"
PREVIOUS_CACHE = ROOT / "var/research/p421-quarter-20261104-v1"


def relative(path):
    return path.relative_to(ROOT).as_posix()


def check_manifest(folder):
    for name, expected in read(folder / "artifact-manifest.json").items():
        if digest((folder / name).read_bytes()) != expected:
            raise ValueError("Changed sealed evidence: " + str(folder / name))


def protocol():
    item = read(OUT / "protocol.json")
    for name, expected in item["inputs"].items():
        if digest((ROOT / name).read_bytes()) != expected:
            raise ValueError("Changed frozen input: " + name)
    for source in item["metadata_sources"]:
        if digest((ROOT / source["path"]).read_bytes()) != source["compressed_sha256"]:
            raise ValueError("Changed retained metadata prefix: " + source["path"])
    for folder in (READINESS, PRIOR, V2):
        check_manifest(folder)
    return item


def freeze():
    if (OUT / "protocol.json").exists():
        raise FileExistsError("Protocol already frozen")
    for folder in (READINESS, PRIOR, V2):
        check_manifest(folder)
    records = read(READINESS / "sec-filing-candidates.json")
    funds = read(PRIOR / "funds.json")
    if len(records) != 235 or len(funds) != 29 or {r["symbol"] for r in records} != set(funds):
        raise ValueError("Unexpected inventory scope")
    metadata, metadata_sources = {}, []
    for source in read(READINESS / "assessment.json")["verified_sources"]:
        path = Path(source["path"])
        packed = path.read_bytes()
        raw = gzip.decompress(packed)
        if digest(packed) != source["compressed_sha256"] or digest(raw) != source["receipt"]["sha256"]:
            raise ValueError("Changed retained ZIP prefix")
        tables = members(raw)
        if {k: digest(v) for k, v in tables.items()} != source["member_sha256"]:
            raise ValueError("Changed retained metadata tables")
        selected = {r["accession"] for r in records if source["quarter"] in r["releases"]}
        for name in TABLES:
            for row in selected_rows(tables[name], selected):
                old = metadata.setdefault(row["ACCESSION_NUMBER"], {}).get(name)
                if old is not None and old != row:
                    raise ValueError("Conflicting cross-release metadata")
                metadata[row["ACCESSION_NUMBER"]][name] = row
        metadata_sources.append(dict(path=relative(path), compressed_sha256=digest(packed),
                                     decoded_sha256=digest(raw), quarter=source["quarter"]))
    for record in records:
        validate_metadata(record, metadata[record["accession"]])
    save(OUT / "metadata.json", metadata)
    reused = read(READINESS / "reuse-review.json")
    save(OUT / "reuse-review.json", dict(
        inspected_registry_sha256=digest((ROOT / "src/systematic_trading/research/strategy_assets.json").read_bytes()),
        prior_review_sha256=digest((READINESS / "reuse-review.json").read_bytes()),
        inspected_versions=reused["contracts"], searches={"holdings": {}, "corporate": {}},
        decisions={"source_capture": "Reuse qualify_p424_filings.source and immutable earlier receipts by reference.",
                   "xml_audit": "Reuse audit_p424_filings.validate_xml without changing its identity/accounting tolerances.",
                   "holdings_asset": "No registered provider; this is source qualification, not a new runtime asset.",
                   "prices_and_corporate_actions": "No inputs used; retain existing reuse decisions for subsequent qualification."}))
    inputs = [READINESS / "artifact-manifest.json", READINESS / "sec-filing-candidates.json",
              READINESS / "assessment.json", PRIOR / "artifact-manifest.json", PRIOR / "funds.json",
              V2 / "artifact-manifest.json", V2 / "assessment.json", OUT / "metadata.json", OUT / "reuse-review.json",
              ROOT / "scripts/qualify_p424_filings.py", ROOT / "scripts/audit_p424_filings.py",
              ROOT / "scripts/acquire_p421_quarter.py", ROOT / "scripts/inspect_p424_bulk_notes.py",
              ROOT / "src/systematic_trading/live/trading_calendar.py"]
    save(OUT / "protocol.json", dict(
        id=OUT.name, frozen_at=datetime.now(UTC).isoformat(),
        scope="All 235 frozen candidates, 29 equity funds, eight dates each; source checks only.",
        inputs={relative(p): digest(p.read_bytes()) for p in inputs},
        filings=sorted(records, key=lambda r: (r["filed"], r["symbol"], r["accession"])),
        metadata_sources=metadata_sources, source_archive=relative(CACHE),
        rules=["No cherry-picking funds or dates; failures and non-equity holdings remain visible.",
               "Reuse exact prior source bytes by reference; retain new raw responses, URLs, capture times and hashes.",
               "CIK/file/series/class/report/form/LEI and Decimal accounting checks retain the prior .02 USD/.02 percentage-point tolerances.",
               "Only the two previously reviewed SPY accession-specific name exceptions are accepted as scoped source identity.",
               "Keep originals and amendments separate. Latest report date wins before amendment order; later-filed old amendments cannot roll holdings back.",
               "Public-day rule: later session close then following open. No intraday dissemination or historical application availability inference.",
               "Report observed common-equity identifier gaps and duplicates; no ticker joins, renormalization, price drift or unseen monthly holdings inferred.",
               "Source checks do not establish corporate-action accounting, cross-era robustness, stock return coverage or publication authority."],
        acquisition=dict(serial=True, minimum_seconds_between_new_requests=1, max_response_bytes=20000000,
                         stop_on_http=[403, 429], retries=0, max_unique_sources=520),
        authority=dict(publication=False, strategy=False, execution=False),
        next_gate="Long stock total-return, corporate-action, delisting and stable-identifier qualification."))
    print("Frozen", len(records), "filings across", len(funds), "funds", flush=True)


def source_urls(record):
    accession, day = record["accession"], record["filed"]
    base = f"https://www.sec.gov/Archives/edgar/data/{record['cik']}/{accession.replace('-', '')}/"
    q = (int(day[5:7]) - 1) // 3 + 1
    return {accession + "-xml": base + "primary_doc.xml",
            accession + "-index": base + accession + "-index.htm",
            "daily-" + day: f"https://www.sec.gov/Archives/edgar/daily-index/{day[:4]}/QTR{q}/master.{day.replace('-', '')}.idx"}


def source_reference(folder, key, url, origin):
    body_path, receipt_path = folder / (key + ".gz"), folder / (key + ".json")
    receipt = read(receipt_path)
    packed = body_path.read_bytes()
    raw = gzip.decompress(packed)
    if (receipt["url"] != url or receipt["sha256"] != digest(raw) or receipt["bytes"] != len(raw)
            or receipt.get("prefix") is not None or receipt.get("status", 200) != 200):
        raise ValueError("Source reference mismatch: " + key)
    return dict(body_path=relative(body_path), body_sha256=digest(packed),
                receipt_path=relative(receipt_path), receipt_sha256=digest(receipt_path.read_bytes()),
                origin=origin, receipt=receipt)


def source_bytes(reference, url):
    body, receipt = ROOT / reference["body_path"], ROOT / reference["receipt_path"]
    if digest(body.read_bytes()) != reference["body_sha256"] or digest(receipt.read_bytes()) != reference["receipt_sha256"]:
        raise ValueError("Changed source reference")
    if read(receipt) != reference["receipt"] or reference["receipt"]["url"] != url:
        raise ValueError("Changed receipt or wrong URL")
    raw = gzip.decompress(body.read_bytes())
    if digest(raw) != reference["receipt"]["sha256"] or len(raw) != reference["receipt"]["bytes"]:
        raise ValueError("Changed decoded source")
    return raw


def acquire():
    p = protocol()
    if (OUT / "artifact-manifest.json").exists():
        raise FileExistsError("Sealed evidence; use a new revision")
    if shutil.disk_usage(ROOT).free < 2 * 1024**3:
        raise OSError("Less than 2 GiB actual free headroom")
    capture.SOURCES = CACHE
    path = OUT / "capture.json"
    state = read(path) if path.exists() else dict(sources={}, failures=[], complete=False)
    state["protocol_sha256"] = digest((OUT / "protocol.json").read_bytes())
    state["failures"] = []
    failed_keys = set()
    last_request = 0.0
    for i, record in enumerate(p["filings"], 1):
        for key, url in source_urls(record).items():
            if key in failed_keys:
                continue
            if key in state["sources"]:
                source_bytes(state["sources"][key], url)
                continue
            try:
                for folder, origin in ((V2 / "sources", "prior_nine_file_check"),
                                       (PREVIOUS_CACHE, "retained_p421_source"), (CACHE, "new_cohort_capture")):
                    if (folder / (key + ".json")).exists():
                        state["sources"][key] = source_reference(folder, key, url, origin)
                        break
                else:
                    time.sleep(max(0, p["acquisition"]["minimum_seconds_between_new_requests"] - (time.monotonic() - last_request)))
                    last_request = time.monotonic()
                    capture.source(key, url)
                    state["sources"][key] = source_reference(CACHE, key, url, "new_cohort_capture")
            except requests.RequestException as exc:
                failed_keys.add(key)
                status = exc.response.status_code if exc.response is not None else None
                state["failures"].append(dict(key=key, url=url, status=status, error=str(exc)))
                save(path, state)
                print("Source failure", key, status, flush=True)
                if status in p["acquisition"]["stop_on_http"]:
                    return
        save(path, state)
        if i == 1 or i % 10 == 0 or i == len(p["filings"]):
            print(i, "/", len(p["filings"]), "filings;", len(state["sources"]), "unique sources;", len(state["failures"]), "failures", flush=True)
    state["complete"] = not state["failures"]
    save(path, state)


def latest_vintage(records, decision_open):
    eligible = [r for r in records if conservative_dates(r["filed"])["first_eligible_next_open_date"] <= decision_open]
    if not eligible:
        return None
    report = max(r["as_of"] for r in eligible)
    candidates = [r for r in eligible if r["as_of"] == report]
    last_day = max(r["filed"] for r in candidates)
    latest = [r for r in candidates if r["filed"] == last_day]
    if len(latest) != 1:
        raise ValueError("Ambiguous same-day vintage")
    return latest[0]


def recover_transport():
    """One documented post-pass recovery for transient transport failures only."""
    protocol()
    amendment = OUT / "transport-recovery-amendment.json"
    if amendment.exists() or (OUT / "artifact-manifest.json").exists():
        raise FileExistsError("Recovery already attempted or evidence sealed")
    state = read(OUT / "capture.json")
    eligible = [f for f in state["failures"] if f["status"] is None and any(
        text in f["error"] for text in ("UNEXPECTED_EOF", "Read timed out", "Connection reset", "ConnectTimeout"))]
    if not eligible:
        raise ValueError("No eligible transient failures")
    save(OUT / "capture-first-pass.json", state)
    save(amendment, dict(protocol_sha256=digest((OUT / "protocol.json").read_bytes()),
                         first_pass_sha256=digest((OUT / "capture-first-pass.json").read_bytes()),
                         declared_at=datetime.now(UTC).isoformat(), keys=[f["key"] for f in eligible],
                         max_additional_attempts_per_key=1,
                         reason="One bounded recovery after the no-retry first pass; preserve TLS verification and all initial failures. No HTTP access-denial retries or audit-gate changes."))
    capture.SOURCES = CACHE
    for failure in eligible:
        key, url = failure["key"], failure["url"]
        try:
            time.sleep(1)
            capture.source(key, url)
            state["sources"][key] = source_reference(CACHE, key, url, "new_cohort_capture")
            state["failures"].remove(failure)
            print("Recovered", key, flush=True)
        except requests.RequestException as exc:
            failure["recovery_error"] = str(exc)
            print("Recovery failed", key, flush=True)
            if exc.response is not None and exc.response.status_code in (403, 429):
                break
        finally:
            state["complete"] = not state["failures"]
            save(OUT / "capture.json", state)


def equity_diagnostics(root):
    rows, keys = [], Counter()
    for i, node in enumerate(positions(root), 1):
        if node.findtext(NS + "assetCat") != "EC":
            conditional = node.find(NS + "assetConditional")
            if conditional is None or conditional.get("assetCat") != "EC":
                continue
        cusip = node.findtext(NS + "cusip", "")
        isin = [e.get("value", "") for e in node.findall(f"{NS}identifiers/{NS}isin")]
        identifiers = set()
        if re.fullmatch(r"[A-Z0-9]{9}", cusip) and cusip not in {"000000000", "999999999"}:
            identifiers.add(("CUSIP", cusip))
        identifiers.update(("ISIN", s) for s in isin if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", s))
        identifiers = tuple(sorted(identifiers))
        if identifiers:
            keys[identifiers] += 1
        rows.append(dict(line=i, identifiers=identifiers, pct=Decimal(node.findtext(NS + "pctVal")),
                         country=node.findtext(NS + "invCountry"), currency=node.findtext(NS + "curCd")))
    return dict(common_equity_lines=len(rows), common_equity_pct_nav=str(sum((r["pct"] for r in rows), Decimal(0))),
                identifier_missing_lines=[r["line"] for r in rows if not r["identifiers"]],
                identifier_missing_pct_nav=str(sum((r["pct"] for r in rows if not r["identifiers"]), Decimal(0))),
                repeated_identifier_groups=sum(count > 1 for count in keys.values()),
                country_counts=dict(Counter(r["country"] or "MISSING" for r in rows)),
                currency_counts=dict(Counter(r["currency"] or "MISSING" for r in rows)),
                identifier_limit="Syntactic source identifiers only; no checksum, dated crosswalk or tradable-stock admission.")


def audit():
    p = protocol()
    if (OUT / "artifact-manifest.json").exists():
        check_manifest(OUT)
    review = read(OUT / "vgk-class-review.json")
    registry_body = ROOT / review["registry_body_path"]
    if (digest(registry_body.read_bytes()) != review["registry_body_sha256"]
            or digest(registry_body.with_suffix(".json").read_bytes()) != review["registry_receipt_sha256"]):
        raise ValueError("Changed pooled-class registry source")
    state = read(OUT / "capture.json")
    if state["protocol_sha256"] != digest((OUT / "protocol.json").read_bytes()):
        raise ValueError("Capture protocol mismatch")
    metadata, funds = read(OUT / "metadata.json"), read(PRIOR / "funds.json")
    reviewed = read(V2 / "assessment.json")["filings"]
    results, failures = {}, []
    for record in p["filings"]:
        acc = record["accession"]
        try:
            if record["identity_issues"] and not (record["symbol"] == "SPY" and acc in reviewed and record["registrant_name"] == reviewed[acc]["reg_name"]):
                raise ValueError("Unresolved inventory identity exception")
            bodies = {key: source_bytes(state["sources"][key], url) for key, url in source_urls(record).items()}
            line = feed_line(bodies["daily-" + record["filed"]], record)
            match = re.search(rb"Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", bodies[acc + "-index"])
            if match is None:
                raise ValueError("Missing acceptance timestamp")
            validate_metadata(record, metadata[acc])
            root, result = validate_xml(bodies[acc + "-xml"], record, funds[record["symbol"]], metadata[acc])
            result.update(equity_diagnostics(root))
            result.update(dissemination_row=line, accepted_new_york=match[1].decode(), filed=record["filed"],
                          original_accession=root.findtext(f"{NS}headerData/{NS}accessionNumber"))
            if record["filing"] == "NPORT-P/A":
                originals = [r for r in p["filings"] if r["accession"] == result["original_accession"]]
                if len(originals) != 1 or (originals[0]["symbol"], originals[0]["as_of"]) != (record["symbol"], record["as_of"]):
                    raise ValueError("Amendment original-reference mismatch")
            results[acc] = result
        except (ValueError, KeyError, TypeError, AttributeError, ET.ParseError, InvalidOperation) as exc:
            failures.append(dict(accession=acc, symbol=record["symbol"], as_of=record["as_of"], error=str(exc)))
    matrix, transitions = {}, {}
    for symbol in funds:
        planned = [r for r in p["filings"] if r["symbol"] == symbol]
        passed = [r for r in planned if r["accession"] in results]
        dates = sorted({r["as_of"] for r in passed})
        originals = [r for r in passed if r["filing"] == "NPORT-P"]
        observations = [results[r["accession"]] for r in originals]
        transition = []
        for day in sorted({conservative_dates(r["filed"])["first_eligible_next_open_date"] for r in passed}):
            selected = latest_vintage(passed, day)
            if not transition or transition[-1]["accession"] != selected["accession"]:
                transition.append(dict(decision_open=day, accession=selected["accession"], as_of=selected["as_of"], form=selected["filing"]))
        transitions[symbol] = transition
        matrix[symbol] = dict(planned_filings=len(planned), passed_filings=len(passed), report_dates=dates,
                              complete=len(planned) == len(passed),
                              min_common_equity_pct_nav=min((Decimal(r["common_equity_pct_nav"]) for r in observations), default=Decimal(0)).to_eng_string(),
                              max_identifier_missing_pct_nav=max((Decimal(r["identifier_missing_pct_nav"]) for r in observations), default=Decimal(0)).to_eng_string(),
                              max_common_equity_lines=max((r["common_equity_lines"] for r in observations), default=0),
                              p424_ready=False)
    result = dict(status="source_checks_complete" if len(results) == len(p["filings"]) else "source_checks_with_exclusions",
                  planned_filings=len(p["filings"]), checked_filings=len(results), failures=failures,
                  fund_matrix=matrix, filings=results, conditional_transitions=transitions,
                  unique_sources=len(state["sources"]), source_origins=dict(Counter(v["origin"] for v in state["sources"].values())),
                  historical_runtime_publications=0, strategy_replays=0,
                  limitation="Quarterly source snapshots with conditional day-level gates; not an admitted or monthly continuous holdings history.")
    if (OUT / "artifact-manifest.json").exists():
        if result != read(OUT / "assessment.json"):
            raise ValueError("Sealed assessment differs")
    else:
        save(OUT / "assessment.json", result)
    print("Checked", len(results), "/", len(p["filings"]), "filings;", len(failures), "exclusions", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "capture", "recover-transport", "audit"])
    args = parser.parse_args()
    {"freeze": freeze, "capture": acquire, "recover-transport": recover_transport, "audit": audit}[args.stage]()
