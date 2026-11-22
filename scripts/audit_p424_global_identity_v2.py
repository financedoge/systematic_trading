"""Aggregate-only, taxonomy-unqualified global identifier interval diagnostics."""
import argparse
import json
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from audit_holdings_identity import valid_isin
from audit_p424_filings import NS, conservative_dates, positions
from audit_p424_stock_sources import digest, read, save, stock_key, verified_query
from extend_p424_holdings import check_manifest, source_bytes, source_urls

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/p424-global-identity-20261122-v3"
PRIOR = ROOT / "research/p424-identity-capture-20261122-v2"
HOLDINGS = ROOT / "research/p424-holdings-20261122-v1"
COLUMNS = ["gvkey", "iid", "item", "itemvalue", "efffrom", "effthru"]
OIDS = [1043, 1043, 1043, 1043, 1082, 1082]
CONNECTION = "SELECT current_setting('transaction_read_only') AS read_only, current_setting('statement_timeout') AS statement_timeout"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked(path, expected):
    raw = path.read_bytes()
    require(digest(raw) == expected, "Changed frozen input: " + str(path))
    return raw


def iso_day(value):
    require(isinstance(value, str), "Date must be an explicit ISO day")
    require(date.fromisoformat(value).isoformat() == value, "Noncanonical date")
    return value


def validate_query(query, data, keys, plan):
    start, end = map(iso_day, plan["preparation_window"])
    bound = plan["bounds"]["rows_per_chunk"]
    require(start <= end and (query["query"], query.get("parameters"), query.get("max_rows"))
            == (plan["sql"], [keys, end, start], bound), "Changed query recipe, partition or bound")
    require(data["columns"] == COLUMNS and data["postgres_type_oids"] == OIDS, "Unexpected six-column source schema/OIDs")
    require(len(data["rows"]) == query.get("rows") and len(data["rows"]) <= bound, "Source count or row bound mismatch")
    rows = []
    for values in data["rows"]:
        require(len(values) == len(COLUMNS), "Ragged global identity row")
        row = dict(zip(COLUMNS, values, strict=True))
        require(row["itemvalue"] in keys, "Source row outside requested chunk")
        require(all(isinstance(row[k], str) and row[k] for k in ["gvkey", "iid"]), "Issue identifiers must retain nonempty strings")
        require(row["item"] is None or isinstance(row["item"], str), "Unexpected item taxonomy type")
        first, last = row["efffrom"], row["effthru"]
        for value in [first, last]:
            if value is not None:
                iso_day(value)
        require((first is None or first <= end) and (last is None or last >= start), "Row violates overlap-or-NULL query predicates")
        # Reversed finite endpoints remain retained invalid evidence, never repaired.
        rows.append(row)
    return rows


def unique_rows(rows):
    return list({json.dumps(row, sort_keys=True): row for row in rows}.values())


def at_date(rows, day):
    if any(r["efffrom"] is not None and r["effthru"] is not None and r["efffrom"] > r["effthru"] for r in rows):
        return None, "reversed_interval_evidence_excluded"
    possible_null = [r for r in rows if (r["efffrom"] is None or r["effthru"] is None)
                     and (r["efffrom"] is None or r["efffrom"] <= day)
                     and (r["effthru"] is None or r["effthru"] >= day)]
    if possible_null:
        return None, "null_boundary_unresolved"
    matches = [r for r in rows if r["efffrom"] is not None and r["effthru"] is not None
               and r["efffrom"] <= day <= r["effthru"]]
    if not matches:
        return None, "finite_interval_date_gap"
    pairs = {(r["gvkey"], r["iid"]) for r in matches}
    if len(pairs) > 1:
        return None, "multiple_issues"
    if len(matches) > 1:
        return None, "overlapping_interval_ambiguity"
    return next(iter(pairs)), None


def classify_item(rows, report, decision):
    rows = unique_rows(rows)
    if not rows:
        return "no_history_for_item"
    earlier, reason = at_date(rows, report)
    if reason:
        return reason + "_at_report"
    later, reason = at_date(rows, decision)
    if reason:
        return reason + "_at_decision"
    return "changed_issue_at_decision" if earlier != later else "same_finite_issue_candidate_at_report_and_decision"


def foreign_key(cusip, isins):
    _, error = stock_key(cusip, isins)
    if error not in {None, "foreign_isin_requires_bridge"}:
        return None, error
    actual = set(isins) - {"", "N/A", "NA"}
    if not actual or next(iter(actual)).startswith("US"):
        return None, "no_foreign_identifier"
    value = next(iter(actual))
    require(valid_isin(value) and not value.startswith("US"), "Invalid foreign diagnostic key")
    return value, "foreign_identifier_present"


def retain_result(path, result, sealed):
    if path.exists():
        require(read(path) == result, "Existing assessment differs; preserve it and use a new version")
    else:
        require(not sealed, "Sealed assessment missing")
        save(path, result)


def validate_capture_state(receipt, manifest, protocol_hash):
    require(manifest["status"] == receipt["status"] and manifest["status"] in {"captured_pending_qualification", "captured_with_gaps"}
            and manifest["protocol_sha256"] == protocol_hash, "Incomplete or wrong-protocol capture")


def require_successful_query(query):
    require(query["status"] == "captured" and query.get("path") and query.get("response_sha256"), "Required query lacks successful original evidence")


def audit():
    p, receipt = read(OUT / "protocol.json"), read(OUT / "capture.json")
    sealed = (OUT / "artifact-manifest.json").exists()
    if sealed:
        check_manifest(OUT)
    for name, sha in p["input_hashes"].items():
        checked(ROOT / name, sha)
    for folder in [PRIOR, HOLDINGS, ROOT / "research/p424-global-metadata-20261122-v1"]:
        check_manifest(folder)
    plan = p["capture_plan"]
    parent_plan = read(ROOT / p["capture_plan_source"])
    require(plan == parent_plan["immediate_next_step"] and p["preparation_window"] == plan["preparation_window"], "Changed predeclared capture plan")
    require(plan["required_columns"] == COLUMNS and plan["bounds"] == dict(identity_queries=36, keys_per_chunk=100,
            rows_per_chunk=10000, statement_timeout_seconds=90, total_query_receipts_including_connection=37), "Unexpected fixed capture bounds")
    demand_path = ROOT / plan["demand_path"]
    checked(demand_path, parent_plan["public_identifier_demand_sha256"])
    keys = read(demand_path)[plan["demand_field"]]
    require(keys == sorted(set(keys)) and len(keys) == plan["demand_count"] == 3559
            and all(valid_isin(k) and not k.startswith("US") for k in keys), "Changed foreign identifier demand")
    protocol_hash = digest((OUT / "protocol.json").read_bytes())
    require(receipt["protocol_sha256"] == protocol_hash, "Capture protocol mismatch")
    checked(ROOT / p["capture_runner"], receipt["runner_sha256"])
    archive = Path(receipt["archive"])
    manifest = json.loads(checked(archive / "manifest.json", receipt["manifest_sha256"]))
    validate_capture_state(receipt, manifest, protocol_hash)
    require(manifest["read_only"] is True and manifest["tls"] == "verify-full", "Wrong archive connection policy")
    for name, sha in manifest["files"].items():
        checked(archive / name, sha)
    chunks = {f"global-identity-{offset:04d}": keys[offset:offset + 100] for offset in range(0, len(keys), 100)}
    queries = {q["name"]: q for q in manifest["queries"]}
    require(len(queries) == len(manifest["queries"]) == 37 and set(queries) == {"connection"} | set(chunks), "Missing or repeated source partitions")
    histories, profile, item_profiles, query_summaries = defaultdict(list), Counter(dict.fromkeys(["source_rows", "exact_duplicate_rows", "null_start", "null_end", "both_null", "reversed_finite_interval"], 0)), defaultdict(Counter), []
    distinct = set()
    for name, query in queries.items():
        require_successful_query(query)
        data = verified_query(archive, query)
        if name == "connection":
            require((query["query"], query.get("parameters"), query["max_rows"]) == (CONNECTION, None, 1), "Wrong connection query")
            require(data["columns"] == ["read_only", "statement_timeout"] and data["postgres_type_oids"] == [25, 25]
                    and data["rows"] == [["on", "90s"]], "Read-only timeout receipt missing")
        else:
            rows = validate_query(query, data, chunks[name], plan)
            for row in rows:
                histories[row["itemvalue"]].append(row)
                encoded = json.dumps(row, sort_keys=True)
                profile["source_rows"] += 1
                profile["exact_duplicate_rows"] += encoded in distinct
                distinct.add(encoded)
                item = json.dumps(row["item"])
                item_profiles[item]["source_rows"] += 1
                for metric, condition in [("null_start", row["efffrom"] is None), ("null_end", row["effthru"] is None),
                                          ("both_null", row["efffrom"] is None and row["effthru"] is None),
                                          ("reversed_finite_interval", row["efffrom"] is not None and row["effthru"] is not None and row["efffrom"] > row["effthru"])]:
                    profile[metric] += condition
                    item_profiles[item][metric] += condition
        query_summaries.append(dict(name=name, rows=len(data["rows"]), columns=data["columns"], postgres_type_oids=data["postgres_type_oids"],
                                    sha256=query["sha256"], response_sha256=query["response_sha256"]))
    item_keys = sorted(item_profiles)
    grouped = {(key, item): [r for r in rows if json.dumps(r["item"]) == item] for key, rows in histories.items() for item in {json.dumps(r["item"]) for r in rows}}
    prior = read(PRIOR / "assessment.json")
    baseline = {r["accession"]: r for r in prior["snapshots"]}
    capture = read(HOLDINGS / "capture.json")
    filings = [r for r in read(HOLDINGS / "protocol.json")["filings"] if r["filing"] == "NPORT-P"]
    require(len(filings) == 232 and len({r["symbol"] for r in filings}) == 29, "Changed full-cohort scope")
    snapshots, total_counts, item_totals = [], Counter(), defaultdict(Counter)
    for filing in filings:
        accession = filing["accession"]
        source_key = accession + "-xml"
        root = ET.fromstring(source_bytes(capture["sources"][source_key], source_urls(filing)[source_key]))
        decision = conservative_dates(filing["filed"])["first_eligible_next_open_date"]
        old = baseline[accession]
        require((old["symbol"], old["as_of"], old["conditional_decision_open"]) == (filing["symbol"], filing["as_of"], decision), "Comparison vintage mismatch")
        counts, weights = Counter(), defaultdict(Decimal)
        per_item_counts, per_item_weights = defaultdict(Counter), defaultdict(lambda: defaultdict(Decimal))
        for node in positions(root):
            conditional = node.find(NS + "assetConditional")
            category = node.findtext(NS + "assetCat") or (conditional.get("assetCat") if conditional is not None else None)
            weight = Decimal(node.findtext(NS + "pctVal"))
            if category != "EC":
                counts["non_common_equity_lines"] += 1
                weights["non_common_equity_pct_nav"] += weight
                continue
            counts["common_equity_lines"] += 1
            weights["common_equity_pct_nav"] += weight
            isins = [e.get("value", "") for e in node.findall(f"{NS}identifiers/{NS}isin")]
            key, reason = foreign_key(node.findtext(NS + "cusip"), isins)
            counts[reason] += 1
            weights[reason] += weight
            if key is None:
                continue
            require(key in keys, "Foreign holding outside frozen demand")
            presence = "history_present_taxonomy_unqualified" if key in histories else "no_returned_history"
            counts[presence] += 1
            weights[presence] += weight
            for item in item_keys:
                outcome = classify_item(grouped.get((key, item), []), filing["as_of"], decision)
                per_item_counts[item][outcome] += 1
                per_item_weights[item][outcome] += weight
        for key in ["common_equity_lines", "non_common_equity_lines"]:
            require(counts[key] == old["counts"].get(key, 0), "Changed frozen holdings line counts")
        for key in ["common_equity_pct_nav", "non_common_equity_pct_nav"]:
            require(weights[key] == Decimal(old["weights_pct_nav"].get(key, "0")), "Changed frozen holdings weight totals")
        total_counts.update(counts)
        for item in item_keys:
            item_totals[item].update(per_item_counts[item])
        snapshots.append(dict(symbol=filing["symbol"], as_of=filing["as_of"], accession=accession, conditional_decision_open=decision,
                              pooled_series_only=filing["symbol"] == "VGK", counts=dict(counts), weights_pct_nav={k: str(v) for k, v in weights.items()},
                              item_diagnostics=[dict(item=json.loads(item), taxonomy_qualified=False, counts=dict(per_item_counts[item]),
                                                     weights_pct_nav={k: str(v) for k, v in per_item_weights[item].items()}) for item in item_keys],
                              prior_crsp_matched_with_foreign_isin_unreconciled=old["counts"].get("matched_cusip_with_foreign_isin_unreconciled", 0),
                              prior_crsp_matched_with_foreign_isin_weight_pct_nav=old["weights_pct_nav"].get("matched_cusip_with_foreign_isin_unreconciled", "0"),
                              admitted_global_identities=0, qualified_total_return_inputs=0))
    funds = {symbol: dict(snapshots=sum(r["symbol"] == symbol for r in snapshots), pooled_series_only=symbol == "VGK", p424_ready=False)
             for symbol in sorted({r["symbol"] for r in snapshots})}
    require(all(r["snapshots"] == 8 for r in funds.values()), "Changed per-fund scope")
    result = dict(status="global_identifier_item_diagnostic_complete_taxonomy_unqualified_no_admission", protocol_sha256=protocol_hash,
                  capture_manifest_sha256=receipt["manifest_sha256"], capture_runner_sha256=receipt["runner_sha256"], audit_runner_sha256=digest(Path(__file__).read_bytes()),
                  source_archive=str(archive), query_receipts=query_summaries, source_profile=dict(profile), distinct_source_rows=len(distinct),
                  requested_isins=len(keys), returned_isins=len(histories), item_profiles=[dict(item=json.loads(item), counts=dict(item_profiles[item]),
                      snapshot_diagnostic_counts=dict(item_totals[item]), taxonomy_qualified=False) for item in item_keys],
                  aggregate_counts=dict(total_counts), snapshots=snapshots, fund_matrix=funds, public_identifier_conflicts=prior["public_identifier_conflicts"],
                  prior_crsp_matched_with_foreign_isin_unreconciled=sum(r["prior_crsp_matched_with_foreign_isin_unreconciled"] for r in snapshots),
                  global_taxonomy_qualified=False, historical_availability_certified=False, licensed_rows_exported=0, issue_mappings_exported=0,
                  admitted_global_identities=0, prices_downloaded=0, publications=0, backtests=0,
                  limits=["Every exact observed item value is diagnosed separately; no guessed ISIN taxonomy or cross-item union.",
                          "Finite dates use inclusive intervals for diagnostics only. NULL intervals that could include a target date block a finite candidate; reversed intervals exclude that key/item.",
                          "Exact repeats are deduplicated; competing intervals and company/issue pairs remain distinct.",
                          "Candidate issue pairs are not admitted identities, historical publication evidence or return qualification.",
                          "The prior CRSP/foreign-ISIN overlap remains an unresolved cross-market overlay; no automatic CRSP/global bridge or coverage union.",
                          "VGK weights remain pooled-series diagnostics. All 29 funds remain candidates without return admission."])
    retain_result(OUT / "assessment.json", result, sealed)
    print(json.dumps({"status": result["status"], "source_profile": result["source_profile"], "returned_isins": len(histories),
                      "snapshots": len(snapshots), "funds": len(funds), "item_profiles": result["item_profiles"]}))


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    audit()
