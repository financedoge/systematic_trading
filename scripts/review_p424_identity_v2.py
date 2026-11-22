"""Independent bounded review; aggregate output only, never licensed identity rows."""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path("D:/projects/systematic_trading")
sys.path.insert(0, str(ROOT / "scripts"))
import audit_p424_identity_capture as audit
import capture_p424_identity_v2 as capture


def main(output):
    out = ROOT / "research/p424-identity-capture-20261122-v2"
    protocol = audit.read(out / "protocol.json")
    receipt = audit.read(out / "capture.json")
    assessment = audit.read(out / "assessment.json")
    archive = Path(receipt["archive"])
    manifest = json.loads(audit.checked(archive / "manifest.json", receipt["manifest_sha256"]))
    protocol_hash = audit.digest((out / "protocol.json").read_bytes())
    assert receipt["protocol_sha256"] == assessment["protocol_sha256"] == protocol_hash
    assert receipt["manifest_sha256"] == assessment["capture_manifest_sha256"]
    audit.validate_capture_state(receipt, manifest, protocol_hash)
    audit.checked(ROOT / protocol["capture_runner"], receipt["runner_sha256"])
    audit.checked(ROOT / "scripts/audit_p424_identity_capture.py", assessment["audit_runner_sha256"])
    for name, sha in protocol["input_hashes"].items():
        audit.checked(ROOT / name, sha)
    audit.check_manifest(ROOT / "research/p424-identity-capture-20261122-v1")
    audit.check_manifest(audit.HOLDINGS)
    audit.check_manifest(audit.PRIOR)
    for name, sha in manifest["files"].items():
        audit.checked(archive / name, sha)
    keys = audit.read(audit.PRIOR / "public-identifier-demand.json")["cusip9"]
    chunks = {f"identity-{n:04d}": keys[n:n + 100] for n in range(0, len(keys), 100)}
    assert {q["name"] for q in manifest["queries"] if q["name"].startswith("identity-")} == set(chunks)
    assert len(manifest["queries"]) == len({q["name"] for q in manifest["queries"]}) <= 108
    histories, payloads = defaultdict(list), {}
    endpoints, starts, row_count = Counter(), Counter(), 0
    for query in manifest["queries"]:
        name = query["name"]
        if name in chunks:
            audit.require_captured_query(query)
            assert query["max_rows"] == 20000
        else:
            audit.validate_metadata_query(query, protocol["metadata"], manifest)
        if not query.get("path"):
            assert name.startswith("metadata-") and query["status"] == "failed"
            continue
        data = audit.verified_query(archive, query)
        assert len(data["columns"]) == len(data["postgres_type_oids"])
        assert len(data["rows"]) <= query["max_rows"]
        payloads[name] = data
        if name in chunks:
            rows = audit.validate_identity_query(query, data, chunks[name], protocol["preparation_window"], protocol["identity_query"]["sql"])
            for row in rows:
                histories[row["cusip9"]].append(row)
                endpoints[row["secinfoenddt"]] += 1
                starts[row["secinfostartdt"][:4]] += 1
            row_count += len(rows)
    shapes = {tuple(zip(d["columns"], d["postgres_type_oids"])) for n, d in payloads.items() if n in chunks}
    assert len(shapes) == 1 and len(next(iter(shapes))) == 36
    schema_rows = [dict(zip(payloads["metadata-schemas"]["columns"], r, strict=True)) for r in payloads["metadata-schemas"]["rows"]]
    schemas = sorted(r["schema"] for r in schema_rows if r["schema"] == "crsp_a_stock" or re.search(capture.SCHEMA_PATTERN, r["schema"]))
    assert schemas == manifest["candidate_schemas"] and len(schemas) <= 100
    table_rows = [dict(zip(payloads["metadata-tables"]["columns"], r, strict=True)) for r in payloads["metadata-tables"]["rows"]]
    selected, candidates = capture.selected_tables(table_rows)
    assert [[r["schema"], r["relation"]] for r in selected] == manifest["selected_tables"]
    assert len(selected) <= 32 and candidates == manifest["column_candidate_count"]
    assert all(r["schema"] in schemas for r in table_rows)
    assert len(manifest["queries"]) == 43 + 2 * len(selected)
    expected_metadata = {"connection", "metadata-schemas", "metadata-tables"}
    expected_metadata |= {f"metadata-{kind}-{i:02d}" for i in range(len(selected)) for kind in ["columns", "read"]}
    assert {q["name"] for q in manifest["queries"] if q["name"] not in chunks} == expected_metadata
    bounds = {key: (min(r["secinfostartdt"] for r in rows), max(r["secinfoenddt"] for r in rows)) for key, rows in histories.items()}

    def gap_reason(key, day):
        if key not in bounds:
            return "no_returned_record_for_requested_key"
        first, last = bounds[key]
        if day < first:
            return "before_earliest_returned_interval"
        if day > last:
            return "after_latest_returned_interval"
        return "internal_gap_between_returned_intervals"

    snapshots = {r["accession"]: r for r in assessment["snapshots"]}
    captured_holdings = audit.read(audit.HOLDINGS / "capture.json")
    filings = [r for r in audit.read(audit.HOLDINGS / "protocol.json")["filings"] if r["filing"] == "NPORT-P"]
    totals, gap_counts, by_year = Counter(), Counter(), defaultdict(Counter)
    gap_weights = defaultdict(Decimal)
    for filing in filings:
        row = snapshots[filing["accession"]]
        name = filing["accession"] + "-xml"
        root = ET.fromstring(audit.source_bytes(captured_holdings["sources"][name], audit.source_urls(filing)[name]))
        counts = Counter()
        weights = defaultdict(Decimal)
        for node in audit.positions(root):
            conditional = node.find(audit.NS + "assetConditional")
            category = node.findtext(audit.NS + "assetCat") or (conditional.get("assetCat") if conditional is not None else None)
            weight = Decimal(node.findtext(audit.NS + "pctVal"))
            if category != "EC":
                counts["non_common_equity_lines"] += 1
                weights["non_common_equity_pct_nav"] += weight
                continue
            counts["common_equity_lines"] += 1
            weights["common_equity_pct_nav"] += weight
            isins = [e.get("value", "") for e in node.findall(f"{audit.NS}identifiers/{audit.NS}isin")]
            key, reason = audit.stock_key(node.findtext(audit.NS + "cusip"), isins)
            if key is not None:
                report, reason = audit.dated_identity(histories, key, filing["as_of"])
                if reason:
                    reason += "_at_report"
                else:
                    decision, reason = audit.dated_identity(histories, key, row["conditional_decision_open"])
                    reason = (reason + "_at_decision") if reason else ("report_and_decision_identity_match" if report["permno"] == decision["permno"] else "changed_permno_at_decision")
                if reason.startswith("missing_dated_identity"):
                    event = "report" if reason.endswith("_report") else "decision"
                    day = filing["as_of"] if event == "report" else row["conditional_decision_open"]
                    gap = event + ":" + gap_reason(key, day)
                    gap_counts[gap] += 1
                    gap_weights[gap] += weight
                if reason == "report_and_decision_identity_match" and any(s and not s.startswith("US") for s in isins):
                    counts["matched_cusip_with_foreign_isin_unreconciled"] += 1
                    weights["matched_cusip_with_foreign_isin_unreconciled"] += weight
            counts[reason] += 1
            weights[reason] += weight
            by_year[filing["as_of"][:4]][reason] += 1
        for field, value in counts.items():
            assert row["counts"].get(field, 0) == value
        for field, value in weights.items():
            assert Decimal(row["weights_pct_nav"].get(field, "0")) == value
        totals.update(counts)
    assert len(filings) == len(snapshots) == 232 and len(assessment["fund_matrix"]) == 29
    assert all(r["snapshots"] == 8 and not r["p424_ready"] for r in assessment["fund_matrix"].values())
    assert all(r["pooled_series_only"] == (r["symbol"] == "VGK") for r in assessment["snapshots"])
    assert len(assessment["public_identifier_conflicts"]) == 1
    conflict = assessment["public_identifier_conflicts"][0]
    assert (conflict["symbol"], conflict["as_of"], conflict["cusip"], conflict["isins"], conflict["weight_pct_nav"]) == ("IWM", "2026-06-30", "57142B203", ["US57142B1044"], "0.044048870609")
    assert all(assessment[n] == 0 for n in ["licensed_rows_exported", "prices_downloaded", "publications", "backtests"])
    assert len(histories) == assessment["matched_source_cusips"] and row_count == assessment["identity_source_rows"]
    key_ends = Counter(end for _, end in bounds.values())
    result = dict(status="independent_aggregate_review_passed_no_return_admission", protocol_sha256=audit.digest((out / "protocol.json").read_bytes()),
        assessment_sha256=audit.digest((out / "assessment.json").read_bytes()), capture_manifest_sha256=receipt["manifest_sha256"],
        review_runner_sha256=audit.digest(Path(__file__).read_bytes()),
        checks=dict(v1_seal_unchanged=True, all_protocol_inputs_and_archive_files_verified=True,
                    all_successful_payload_compressed_decoded_hashes_counts_and_shapes_verified=True,
                    exact_identity_partitions_query_membership_dates_and_bounds=True, identity_schema_and_postgres_oids_consistent=True,
                    deterministic_metadata_schema_and_table_selection_recomputed=True, full_232_snapshot_29_fund_count_and_weight_replay=True,
                    vgk_pooled_only_and_public_conflict_preserved=True, no_admission_or_licensed_rows_exported=True),
        query_count=len(manifest["queries"]), query_status_counts=dict(Counter(q["status"] for q in manifest["queries"])),
        source_rows=row_count, requested_keys=len(keys), returned_keys=len(histories), keys_without_returned_records=len(keys)-len(histories),
        latest_returned_end_date=max(endpoints), returned_row_end_year_counts=dict(sorted(Counter({year: sum(n for day, n in endpoints.items() if day.startswith(year)) for year in {d[:4] for d in endpoints}}).items())),
        most_common_returned_end_dates=endpoints.most_common(8), key_latest_end_year_counts=dict(sorted(Counter(last[:4] for _, last in bounds.values()).items())),
        key_latest_end_date_counts=key_ends.most_common(8), source_start_year_counts=dict(sorted(starts.items())),
        snapshot_counts=dict(totals), counts_by_report_year={year: dict(values) for year, values in sorted(by_year.items())},
        ambiguous_report_occurrences=totals["ambiguous_dated_identity_at_report"], ambiguous_decision_occurrences=totals["ambiguous_dated_identity_at_decision"],
        changed_permno_occurrences=totals["changed_permno_at_decision"], internal_interval_gap_occurrences=sum(n for k, n in gap_counts.items() if k.endswith("internal_gap_between_returned_intervals")),
        missing_identity_decomposition=dict(gap_counts), missing_identity_weights_pct_nav_summed_across_snapshots={k: str(v) for k, v in gap_weights.items()},
        relevant_schema_catalog_metadata=[r for r in schema_rows if "crsp" in r["schema"] and "stock" in r["schema"]],
        failed_constant_read_metadata=[dict(table=manifest["selected_tables"][int(q["name"].rsplit("-", 1)[1])], sqlstate=q.get("sqlstate")) for q in manifest["queries"] if q["status"] == "failed" and q["name"].startswith("metadata-read-")],
        conclusions=["Every captured identity interval ends by 2025-12-31; no 2026 report or decision date can match these returned records.",
                     "This is a coverage statement about the requested cohort, query window and retained capture, not a global maximum or release-date claim about the entire table.",
                     "Schema usage alone does not establish table SELECT entitlement, data recency or interchangeable identity semantics for unqueried schemas.",
                     "Missing report/decision identities are separated into absent requested keys, dates before or after captured intervals, and internal interval gaps.",
                     "Metadata privilege failures, foreign identifier reconciliation, public conflict, conditional historical availability and return qualification remain unresolved."])
    audit.save(output, result)
    print(json.dumps({"status": result["status"], "missing_identity_decomposition": result["missing_identity_decomposition"], "counts_by_report_year": result["counts_by_report_year"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    main(parser.parse_args().output)
