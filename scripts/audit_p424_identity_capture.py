"""Aggregate-only audit of refreshed WRDS identities against frozen SEC holdings."""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from audit_p424_stock_sources import dated_identity, digest, read, save, stock_key, verified_query
from audit_p424_filings import NS, conservative_dates, positions
from extend_p424_holdings import check_manifest, source_bytes, source_urls

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/p424-identity-capture-20261122-v1"
HOLDINGS = ROOT / "research/p424-holdings-20261122-v1"
PRIOR = ROOT / "research/p424-stock-sources-20261122-v1"
METADATA_FIELDS = {"schema", "table", "table_name", "relation", "column_name", "data_type", "udt_name",
                   "schema_usage", "table_select", "usage", "kind", "ordinal_position", "is_nullable",
                   "table_schema", "relation_type", "column", "type", "selectable", "description", "ordinal", "name", "not_null"}


def checked(path, expected):
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError("Changed frozen input: " + str(path))
    return raw


def iso_day(value):
    if not isinstance(value, str):
        raise ValueError("Identity date must be an explicit ISO day")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Noncanonical identity date")
    return value


def validate_identity_query(query, data, keys, window, sql, max_rows=20000):
    start, end = map(iso_day, window)
    if start > end or query.get("query") != sql or query.get("parameters") != [keys, end, start]:
        raise ValueError("Identity query recipe/partition mismatch")
    columns = data["columns"]
    required = {"cusip9", "permno", "secinfostartdt", "secinfoenddt"}
    if len(columns) != 36 or len(set(columns)) != len(columns) or not required <= set(columns):
        raise ValueError("Unexpected full identity schema")
    if len(data["rows"]) > max_rows or len(data["rows"]) != query.get("rows", query.get("row_count")):
        raise ValueError("Identity row bound/count mismatch")
    rows = []
    for values in data["rows"]:
        if len(values) != len(columns):
            raise ValueError("Ragged identity source")
        row = dict(zip(columns, values, strict=True))
        if row["cusip9"] not in keys:
            raise ValueError("Identity row outside requested chunk")
        first, last = iso_day(row["secinfostartdt"]), iso_day(row["secinfoenddt"])
        if first > last or first > end or last < start:
            raise ValueError("Invalid or nonoverlapping identity interval")
        if not isinstance(row["permno"], int) or isinstance(row["permno"], bool) or row["permno"] <= 0:
            raise ValueError("Invalid permanent security identifier")
        rows.append(row)
    return rows


def match_report_and_decision(histories, key, report_date, decision_date):
    earlier, error = dated_identity(histories, key, report_date)
    if error:
        return error + "_at_report"
    later, error = dated_identity(histories, key, decision_date)
    if error:
        return error + "_at_decision"
    if earlier["permno"] != later["permno"]:
        return "changed_permno_at_decision"
    return "report_and_decision_identity_match"


def metadata_summary(query, data):
    result = dict(name=query["name"], rows=len(data["rows"]), fields=data["columns"],
                  decoded_sha256=data["_decoded_sha256"])
    # Only catalog schema/table/column metadata can leave the source archive.
    # Unknown response shapes (including connection/identity rows) stay local.
    if data["columns"] and set(data["columns"]) <= METADATA_FIELDS:
        result["catalog_metadata"] = [dict(zip(data["columns"], row, strict=True)) for row in data["rows"]]
        result["metadata_parameters"] = query.get("parameters")
    return result


def validate_metadata_query(query, plan, manifest):
    name = query["name"]
    params = None
    if name == "connection":
        sql = "SELECT current_setting('transaction_read_only') AS read_only, current_setting('statement_timeout') AS statement_timeout"
        bound = 1
    elif name == "metadata-schemas":
        sql, bound = plan["schemas_sql"], plan["max_schemas"]
    elif name == "metadata-tables":
        sql, bound, params = plan["tables_sql"], plan["max_tables"], [manifest["candidate_schemas"]]
    else:
        match = re.fullmatch(r"metadata-(columns|read)-(\d{2})", name)
        if not match:
            raise ValueError("Unexpected nonidentity query")
        pair = manifest["selected_tables"][int(match[2])]
        if match[1] == "columns":
            sql, bound, params = plan["columns_sql"], plan["max_columns_per_table"], pair
        else:
            schema, table = ('"' + part.replace('"', '""') + '"' for part in pair)
            sql, bound = f"SELECT 1 AS row_present FROM {schema}.{table} LIMIT 1", 1
    if query["query"] != sql or query.get("parameters") != params or query.get("max_rows") != bound:
        raise ValueError("Metadata query recipe/bound mismatch")
    return bound


def identify_holding(histories, cusip, isins, report_date, decision_date):
    key, error = stock_key(cusip, isins)
    if error:
        return None, error
    return key, match_report_and_decision(histories, key, report_date, decision_date)


def validate_capture_state(capture, manifest, protocol_hash):
    if (manifest.get("status") not in {"captured_pending_qualification", "captured_with_gaps"}
            or capture.get("status") != manifest.get("status")
            or manifest.get("protocol_sha256") != protocol_hash):
        raise ValueError("Incomplete or wrong-protocol capture")


def require_captured_query(query):
    if query.get("status") != "captured" or not query.get("path") or not query.get("response_sha256"):
        raise ValueError("Required query lacks successful original evidence")


def audit():
    p = read(OUT / "protocol.json")
    for name, expected in p["input_hashes"].items():
        checked(ROOT / name, expected)
    check_manifest(HOLDINGS)
    check_manifest(PRIOR)
    if (OUT / "artifact-manifest.json").exists():
        check_manifest(OUT)
    capture = read(OUT / "capture.json")
    protocol_hash = digest((OUT / "protocol.json").read_bytes())
    if capture["protocol_sha256"] != protocol_hash:
        raise ValueError("Capture protocol mismatch")
    runner = ROOT / p.get("capture_runner", "scripts/capture_p424_identity.py")
    checked(runner, capture["runner_sha256"])
    archive = Path(capture["archive"])
    manifest = json.loads(checked(archive / "manifest.json", capture["manifest_sha256"]))
    validate_capture_state(capture, manifest, protocol_hash)
    for name, expected in manifest.get("files", {}).items():
        checked(archive / name, expected)
    keys = read(PRIOR / "public-identifier-demand.json")["cusip9"]
    if keys != sorted(set(keys)):
        raise ValueError("Public demand is not unique and sorted")
    settings = p["identity_query"]
    prior_plan = read(PRIOR / "next-capture-plan.json")
    original = prior_plan["first_capture"]
    if (settings["sql"] != original["sql"] or settings["chunk_size"] != original["identity_chunk"]
            or settings["max_rows"] != original["max_identity_rows_per_chunk"]
            or settings["statement_timeout_seconds"] != original["statement_timeout_seconds"]
            or p["preparation_window"] != prior_plan["preparation_window"]):
        raise ValueError("Capture differs from predeclared bounded query plan")
    size = settings["chunk_size"]
    expected_chunks = {f"identity-{i:04d}": keys[i:i + size] for i in range(0, len(keys), size)}
    names = [q["name"] for q in manifest["queries"]]
    if (len(names) > p["metadata"]["max_queries"] or len(names) != len(set(names))
            or {n for n in names if n.startswith("identity-")} != set(expected_chunks)):
        raise ValueError("Missing, repeated or unexpected identity partitions")
    if "connection" not in names:
        raise ValueError("Missing connection-policy query")
    histories, query_summary, metadata, metadata_failures = defaultdict(list), [], [], []
    schema = None
    raw_count = 0
    distinct_records = set()
    for query in manifest["queries"]:
        if query["name"] == "connection" or query["name"] in expected_chunks:
            require_captured_query(query)
        metadata_bound = None
        if query["name"] not in expected_chunks:
            metadata_bound = validate_metadata_query(query, p["metadata"], manifest)
        if query["name"] not in expected_chunks and not query.get("path"):
            metadata_failures.append({k: query[k] for k in ("name", "status", "error_type", "sqlstate") if k in query})
            continue
        if not query.get("path") or not query.get("response_sha256"):
            raise ValueError("Refreshed query lacks original compressed/decoded evidence")
        data = verified_query(archive, query)
        if metadata_bound is not None and len(data["rows"]) > metadata_bound:
            raise ValueError("Metadata response exceeds frozen row bound")
        if query["name"] == "connection":
            if len(data["rows"]) != 1:
                raise ValueError("Missing connection policy receipt")
            connection = dict(zip(data["columns"], data["rows"][0], strict=True))
            if connection.get("read_only") != "on" or connection.get("statement_timeout") not in {"90s", "90000ms", "90000"}:
                raise ValueError("Wrong capture connection policy")
        if query["name"] not in expected_chunks:
            metadata.append(metadata_summary(query, data))
            continue
        rows = validate_identity_query(query, data, expected_chunks[query["name"]], p["preparation_window"],
                                       settings["sql"], settings["max_rows"])
        if schema is not None and schema != data["columns"]:
            raise ValueError("Identity schema differs between chunks")
        schema = data["columns"]
        for row in rows:
            histories[row["cusip9"]].append(row)
            distinct_records.add(json.dumps(row, sort_keys=True))
        raw_count += len(rows)
        query_summary.append(dict(name=query["name"], rows=len(rows), requested_keys=len(expected_chunks[query["name"]]),
                                  decoded_sha256=data["_decoded_sha256"]))
    prior = read(PRIOR / "assessment.json")
    baseline = {r["accession"]: r for r in prior["snapshots"]}
    holdings_capture = read(HOLDINGS / "capture.json")
    planned = [r for r in read(HOLDINGS / "protocol.json")["filings"] if r["filing"] == "NPORT-P"]
    if len(planned) != 232 or len({r["symbol"] for r in planned}) != 29:
        raise ValueError("Changed full-cohort scope")
    snapshots, conflicts = [], []
    for filing in planned:
        accession = filing["accession"]
        source_key = accession + "-xml"
        raw = source_bytes(holdings_capture["sources"][source_key], source_urls(filing)[source_key])
        root = ET.fromstring(raw)
        decision = conservative_dates(filing["filed"])["first_eligible_next_open_date"]
        old = baseline[accession]
        if (old["symbol"], old["as_of"], old["conditional_decision_open"]) != (filing["symbol"], filing["as_of"], decision):
            raise ValueError("Comparison vintage mismatch")
        counts, weights = Counter(), defaultdict(Decimal)
        for line, node in enumerate(positions(root), 1):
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
            cusip, outcome = identify_holding(histories, node.findtext(NS + "cusip"), isins, filing["as_of"], decision)
            if cusip is None:
                if outcome == "conflicting_cusip_and_isin":
                    conflicts.append(dict(symbol=filing["symbol"], as_of=filing["as_of"], accession=accession,
                                          position_line=line, name=node.findtext(NS + "name"), cusip=node.findtext(NS + "cusip"),
                                          isins=isins, weight_pct_nav=str(weight), reason=outcome, source="public_SEC_XML",
                                          disposition="excluded_before_provider_matching_no_implicit_demand_change"))
            else:
                if outcome == "report_and_decision_identity_match" and any(v and not v.startswith("US") for v in isins):
                    counts["matched_cusip_with_foreign_isin_unreconciled"] += 1
                    weights["matched_cusip_with_foreign_isin_unreconciled"] += weight
            counts[outcome] += 1
            weights[outcome] += weight
        before = Decimal(old["weights_pct_nav"].get("report_and_decision_identity_match", "0"))
        after = weights["report_and_decision_identity_match"]
        snapshots.append(dict(symbol=filing["symbol"], as_of=filing["as_of"], accession=accession,
                              conditional_decision_open=decision, pooled_series_only=filing["symbol"] == "VGK",
                              counts=dict(counts), weights_pct_nav={key: str(value) for key, value in weights.items()},
                              prior_matched_pct_nav=str(before), refreshed_matched_pct_nav=str(after),
                              matched_delta_percentage_points=str(after - before), qualified_total_return_inputs=0))
    funds = {}
    for symbol in sorted({r["symbol"] for r in snapshots}):
        rows = [r for r in snapshots if r["symbol"] == symbol]
        funds[symbol] = dict(snapshots=len(rows), pooled_series_only=symbol == "VGK", p424_ready=False,
                             prior_min_matched_pct_nav=str(min(Decimal(r["prior_matched_pct_nav"]) for r in rows)),
                             prior_max_matched_pct_nav=str(max(Decimal(r["prior_matched_pct_nav"]) for r in rows)),
                             refreshed_min_matched_pct_nav=str(min(Decimal(r["refreshed_matched_pct_nav"]) for r in rows)),
                             refreshed_max_matched_pct_nav=str(max(Decimal(r["refreshed_matched_pct_nav"]) for r in rows)))
    result = dict(status="refreshed_dated_identity_diagnostic_complete_no_return_admission", protocol_sha256=protocol_hash,
                  capture_manifest_sha256=capture["manifest_sha256"], capture_runner_sha256=capture["runner_sha256"],
                  audit_runner_sha256=digest(Path(__file__).read_bytes()), source_archive=str(archive), identity_queries=query_summary,
                  identity_columns=schema, identity_source_rows=raw_count, distinct_identity_rows=len(distinct_records),
                  exact_duplicate_source_rows=raw_count - len(distinct_records), requested_cusips=len(keys), matched_source_cusips=len(histories),
                  metadata=metadata, metadata_failures=metadata_failures, source_capture_status=manifest["status"],
                  inspected_catalog_tables=manifest.get("selected_tables", []),
                  snapshots=snapshots, fund_matrix=funds, public_identifier_conflicts=conflicts,
                  historical_availability_certified=False, licensed_rows_exported=0, prices_downloaded=0, publications=0, backtests=0,
                  limits=["Current refreshed archive only; earlier source rows are comparison evidence, never a gap-fill union.",
                          "Dated CUSIP/PERMNO matching is not trading-venue, currency, foreign-ISIN or return-series admission.",
                          "Public identifier contradictions remain excluded before any provider matching.",
                          "Metadata discovery proves only reported schema/entitlement, not usable data or positive event coverage.",
                          "Public-day decision gates remain conditional; vendor retrospective capture does not certify historical availability."])
    if (OUT / "artifact-manifest.json").exists():
        if read(OUT / "assessment.json") != result:
            raise ValueError("Sealed identity assessment differs")
    else:
        save(OUT / "assessment.json", result)
    print("Audited", len(query_summary), "identity partitions and", len(snapshots), "snapshots; no licensed rows exported.")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    audit()
