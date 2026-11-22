"""Inspect retained constituent sources; no network, publication or performance run."""

import csv
import gzip
import hashlib
import io
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from acquire_p421_quarter import TABLES, members

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/p424-readiness-20261122-v1"
QUARTER = ROOT / "research/p421-quarter-20261104-v1"
CACHE = ROOT / "var/research/p421-quarter-20261104-v1"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf8")


def checked(path, expected):
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError(f"Hash mismatch: {path}")
    return raw


def accession_rows(raw):
    result = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t"):
        key = row["ACCESSION_NUMBER"]
        if key in result:
            raise ValueError(f"Duplicate accession in table: {key}")
        result[key] = row
    return result


def scan_tables(tables, funds):
    """Candidate identities only: a 2024 registry cannot certify every later date."""
    if set(tables) != set(TABLES):
        raise ValueError("Incomplete SEC metadata prefix")
    submissions, registrants, portfolios = [accession_rows(tables[k]) for k in TABLES]
    lookup = {}
    for symbol, fund in funds.items():
        key = (fund["cik"], fund["series"])
        if key in lookup:
            raise ValueError("Ambiguous fund identity")
        lookup[key] = symbol
    result = []
    for accession, fund in portfolios.items():
        issuer = registrants[accession]
        symbol = lookup.get((int(issuer["CIK"]), fund["SERIES_ID"] or None))
        if symbol is None:
            continue
        identity = funds[symbol]
        identity_issues = []
        if issuer["FILE_NUM"] != identity["file"]:
            identity_issues.append("fund_file_number_mismatch")
        if identity["series"] is None and issuer["REGISTRANT_NAME"].upper() != identity["name"].upper():
            identity_issues.append("trust_name_mismatch")
        sub = submissions[accession]
        if sub["SUB_TYPE"] not in {"NPORT-P", "NPORT-P/A"}:
            raise ValueError(f"Unexpected public filing type: {sub['SUB_TYPE']}")
        dates = {
            key: datetime.strptime(sub[field], "%d-%b-%Y").date().isoformat()
            for key, field in [("as_of", "REPORT_DATE"), ("filed", "FILING_DATE")]
        }
        if dates["filed"] < dates["as_of"]:
            raise ValueError("Filing predates portfolio")
        result.append(dict(symbol=symbol, accession=accession, **dates,
                           filing=sub["SUB_TYPE"], cik=int(issuer["CIK"]),
                           series=fund["SERIES_ID"] or None,
                           registrant_name=issuer["REGISTRANT_NAME"],
                           file_number=issuer["FILE_NUM"], identity_issues=identity_issues,
                           historical_available_at=None,
                           status="identity_review_required" if identity_issues else "metadata_candidate_not_admitted"))
    return sorted(result, key=lambda r: (r["symbol"], r["as_of"], r["filed"], r["accession"]))


def verify_archive(capture):
    """Verify local WRDS responses without exporting any licensed rows."""
    root = Path(capture["archive"])
    manifest = json.loads(checked(root / "manifest.json", capture["manifest_sha256"]))
    if manifest["status"] != "captured_pending_qualification":
        raise ValueError("Incomplete WRDS archive")
    for name, expected in manifest["files"].items():
        checked(root / name, expected)
    queries = []
    for query in manifest["queries"]:
        raw = gzip.decompress(checked(root / query["path"], query["sha256"]))
        if sha(raw) != query["response_sha256"]:
            raise ValueError("Changed decoded WRDS response")
        data = json.loads(raw)
        expected_rows = query.get("row_count", query.get("rows"))
        if len(data["rows"]) != expected_rows:
            raise ValueError("WRDS row-count mismatch")
        queries.append(dict(name=query["name"], rows=expected_rows,
                            fields=data["columns"], sha256=query["sha256"]))
    return dict(archive=str(root), manifest_sha256=capture["manifest_sha256"],
                queries=queries, status="source_bytes_verified_not_new_qualification")


def run():
    protocol = read(OUT / "protocol.json")
    if (OUT / "assessment.json").exists():
        raise FileExistsError("Readiness result already exists; create a new version")
    pins = protocol["input_hashes"]
    for name, expected in pins.items():
        checked(ROOT / name, expected)
    funds = read(QUARTER / "funds.json")
    old_manifest = read(QUARTER / "artifact-manifest.json")
    for name, expected in old_manifest.items():
        checked(QUARTER / name, expected)
    records, sources = {}, []
    for quarter in protocol["quarters"]:
        index = read(QUARTER / f"index-{quarter}.json")
        receipt = index["source"]
        path = CACHE / f"zip-{quarter}-{receipt['prefix']}.gz"
        raw = gzip.decompress(path.read_bytes())
        if sha(raw) != receipt["sha256"] or len(raw) != receipt["bytes"]:
            raise ValueError("Changed SEC source prefix")
        tables = members(raw)
        if {k: sha(v) for k, v in tables.items()} != index["member_sha256"]:
            raise ValueError("SEC member hash mismatch")
        found = scan_tables(tables, funds)
        for row in found:
            accession = row["accession"]
            if accession in records and records[accession]["record"] != row:
                raise ValueError("Conflicting accession across releases")
            records.setdefault(accession, dict(record=row, releases=[]))["releases"].append(quarter)
        sources.append(dict(quarter=quarter, path=str(path), compressed_sha256=sha(path.read_bytes()),
                            receipt=receipt, member_sha256=index["member_sha256"],
                            matched_records=len(found), funds=len({r['symbol'] for r in found})))
    rows = [dict(**v["record"], releases=v["releases"]) for _, v in sorted(records.items())]
    wrds_capture = read(ROOT / protocol["wrds_holdings_capture"])
    alpha = read(ROOT / protocol["alpha33_protocol"])
    wrds = verify_archive(wrds_capture)
    stock_archive = verify_archive(alpha["source_capture"])
    wrds_assessment = read(ROOT / protocol["wrds_holdings_assessment"])
    stock = read(ROOT / protocol["alpha33_publication"])
    # This is a source inventory, not requalification or a current native readback.
    coverage = read(ROOT / protocol["alpha33_coverage"])
    matrix = {}
    for symbol, group in alpha["full_candidate_pool"].items():
        matched = [r for r in rows if r["symbol"] == symbol]
        dates = sorted({r["as_of"] for r in matched})
        retained = [read(p) for p in sorted((QUARTER / "filings").glob("*.json"))
                    if read(p)["symbol"] == symbol]
        matrix[symbol] = dict(
            group=group, scope="equity_candidate" if symbol in funds else "outside_stock_constituent_scope",
            sec_index_filings=len(matched), sec_index_report_dates=len(dates),
            first_report=dates[0] if dates else None, last_report=dates[-1] if dates else None,
            amendment_candidates=sum(r["filing"] == "NPORT-P/A" for r in matched),
            identity_review_filings=sum(bool(r["identity_issues"]) for r in matched),
            retained_xml_snapshots=len(retained),
            wrds_candidate_dates=wrds_assessment["by_fund"].get(symbol, {}).get("report_dates", 0),
            prior_alpha33_eligible_sessions=coverage["funds"][symbol]["eligible_sessions"],
            p424_ready=False,
        )
    summary = dict(candidate_pool=len(matrix), equity_funds=len(funds),
                   other_candidates=len(matrix)-len(funds), sec_unique_filings=len(rows),
                   sec_fund_report_dates=len({(r["symbol"], r["as_of"]) for r in rows}),
                   sec_form_counts=dict(Counter(r["filing"] for r in rows)),
                   identity_review_filings=sum(bool(r["identity_issues"]) for r in rows),
                   first_sec_report=min(r["as_of"] for r in rows),
                   last_sec_report=max(r["as_of"] for r in rows),
                   retained_xml_snapshots=sum(r["retained_xml_snapshots"] for r in matrix.values()),
                   wrds_candidate_snapshots=wrds_assessment["distinct_portfolio_report_dates"],
                   stock_sessions=stock["expected_sessions_per_continuing_security"],
                   stock_rows=stock["stock_rows"], p424_ready_funds=0)
    save(OUT / "sec-filing-candidates.json", rows)
    save(OUT / "assessment.json", dict(
        status="retained_source_inventory_complete_strategy_deferred", summary=summary,
        protocol_sha256=sha((OUT / "protocol.json").read_bytes()),
        runner_sha256=sha(Path(__file__).read_bytes()), fund_matrix=matrix,
        verified_sources=sources, wrds_holdings=wrds, wrds_stock=stock_archive,
        stock_publication=dict(source_id=stock["source_id"], version=stock["version"],
                               basis="raw_open_close_not_total_return", native_readback_rerun=False),
        limitations=protocol["limitations"], publications=0, backtests=0,
    ))
    save(OUT / "artifact-manifest.json", {
        name: sha((OUT / name).read_bytes()) for name in
        ("protocol.json", "sec-filing-candidates.json", "assessment.json")
    })
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    run()
