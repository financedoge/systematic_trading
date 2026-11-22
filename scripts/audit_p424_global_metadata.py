"""Offline replay of bounded catalog metadata and constant-only access probes."""
import argparse
import json
from collections import Counter
from pathlib import Path

from audit_p424_stock_sources import digest, read, save, verified_query
from extend_p424_holdings import check_manifest
from inspect_p424_global_metadata import ALIASES, COLUMNS, CONNECTION, GLOBAL, STOCK_TABLES, TABLES

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/p424-global-metadata-20261122-v1"
PRIOR = ROOT / "research/p424-identity-capture-20261122-v2"
COLUMN_FIELDS = ["ordinal", "name", "type", "not_null", "description"]
TABLE_FIELDS = ["schema", "relation", "kind", "schema_usage", "table_select", "description"]


def checked(path, expected):
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError("Changed frozen input: " + str(path))
    return raw


def require(condition, message):
    if not condition:
        raise ValueError(message)


def constant_probe(schema, table):
    parts = ['"' + value.replace('"', '""') + '"' for value in [schema, table]]
    return "SELECT 1 AS row_present FROM " + ".".join(parts) + " LIMIT 1"


def validate_query(query, expected, archive):
    sql, params, bound, columns = expected
    require((query["query"], query.get("parameters"), query.get("max_rows")) == (sql, params, bound), "Changed query recipe or bound")
    if query["status"] == "failed":
        require(not query.get("path") and query.get("error_type") and query.get("ended_at"), "Invalid failed-query receipt")
        return None
    require(query["status"] == "captured" and query.get("path") and query.get("response_sha256"), "Unsuccessful or missing source payload")
    data = verified_query(archive, query)
    require(data["columns"] == columns and len(data["postgres_type_oids"]) == len(columns), "Unexpected catalog response schema")
    require(len(data["rows"]) <= bound, "Catalog response exceeded bound")
    if columns == ["row_present"]:
        require(all(row == [1] for row in data["rows"]), "Nonconstant probe response")
    return data


def catalog_rows(data):
    return [dict(zip(data["columns"], values, strict=True)) for values in data["rows"]]


def retain_result(path, result, sealed):
    if path.exists():
        require(read(path) == result, "Existing assessment differs; preserve it and introduce a new version")
    else:
        require(not sealed, "Sealed assessment missing")
        save(path, result)


def audit():
    p, receipt = read(OUT / "protocol.json"), read(OUT / "capture.json")
    sealed = (OUT / "artifact-manifest.json").exists()
    if sealed:
        check_manifest(OUT)
    for name, sha in p["input_hashes"].items():
        checked(ROOT / name, sha)
    expected_plan = dict(global_schema="comp_global_daily", global_tables=GLOBAL, alias_schemas=ALIASES,
                         alias_table_names=STOCK_TABLES, tables_sql=TABLES, columns_sql=COLUMNS,
                         connection_sql=CONNECTION, max_queries=56, max_alias_tables=20,
                         max_table_rows=10000, max_columns=500, statement_timeout_seconds=90,
                         read_only=True, tls="verify-full")
    require(all(p.get(k) == value for k, value in expected_plan.items()), "Unexpected frozen metadata plan")
    protocol_hash = digest((OUT / "protocol.json").read_bytes())
    require(receipt["protocol_sha256"] == protocol_hash, "Capture protocol mismatch")
    checked(ROOT / "scripts/inspect_p424_global_metadata.py", receipt["runner_sha256"])
    archive = Path(receipt["archive"])
    manifest = json.loads(checked(archive / "manifest.json", receipt["manifest_sha256"]))
    require(manifest["protocol_sha256"] == protocol_hash and manifest["status"] == receipt["status"]
            and manifest["status"] in {"captured_pending_qualification", "captured_with_gaps"}, "Incomplete or mismatched capture")
    require(manifest["read_only"] is True and manifest["tls"] == "verify-full", "Capture connection policy mismatch")
    for name, sha in manifest["files"].items():
        checked(archive / name, sha)
    parent = read(PRIOR / "capture.json")
    require(parent["manifest_sha256"] == p["parent_capture_manifest_sha256"], "Changed observed parent capture")
    parent_archive = Path(parent["archive"])
    parent_manifest = json.loads(checked(parent_archive / "manifest.json", parent["manifest_sha256"]))
    parent_catalog = {q["name"]: catalog_rows(verified_query(parent_archive, q)) for q in parent_manifest["queries"]
                      if q["name"] in {"metadata-schemas", "metadata-tables"}}
    require(set(ALIASES) <= {r["schema"] for r in parent_catalog["metadata-schemas"]}, "Unobserved alias schema")
    require(set(GLOBAL) <= {r["relation"] for r in parent_catalog["metadata-tables"] if r["schema"] == p["global_schema"]}, "Unobserved global target")
    queries = {q["name"]: q for q in manifest["queries"]}
    require(len(queries) == len(manifest["queries"]) <= p["max_queries"], "Repeated or excessive queries")
    connection = validate_query(queries["connection"], (CONNECTION, None, 1, ["read_only", "statement_timeout"]), archive)
    require(connection is not None and connection["rows"] == [["on", "90s"]], "Missing read-only 90-second receipt")
    aliases = validate_query(queries["alias-tables"], (TABLES, [ALIASES], p["max_table_rows"], TABLE_FIELDS), archive)
    require(aliases is not None, "Missing alias selection evidence")
    alias_catalog = catalog_rows(aliases)
    require(all(r["schema"] in ALIASES for r in alias_catalog), "Alias catalog outside requested schemas")
    selected = sorted([r["schema"], r["relation"]] for r in alias_catalog if r["relation"] in STOCK_TABLES)
    require(selected == manifest["selected_alias_tables"] and len(selected) <= p["max_alias_tables"], "Changed alias target selection")
    require(len(selected) == len({tuple(pair) for pair in selected}), "Duplicate selected alias")
    targets = [(f"global-{i:02d}", p["global_schema"], table, "global") for i, table in enumerate(GLOBAL)]
    targets += [(f"alias-{i:02d}", schema, table, "alias") for i, (schema, table) in enumerate(selected)]
    expected_names = {"connection", "alias-tables"} | {label + suffix for label, _, _, _ in targets for suffix in ["-columns", "-read"]}
    require(set(queries) == expected_names, "Missing or unexpected metadata queries")
    summaries, receipts = [], []
    for label, schema, table, group in targets:
        columns_query, read_query = queries[label + "-columns"], queries[label + "-read"]
        columns = validate_query(columns_query, (COLUMNS, [schema, table], p["max_columns"], COLUMN_FIELDS), archive)
        probe = validate_query(read_query, (constant_probe(schema, table), None, 1, ["row_present"]), archive)
        observed = catalog_rows(columns) if columns is not None else []
        require(not observed or (len({r["name"] for r in observed}) == len(observed)
                and [r["ordinal"] for r in observed] == sorted({r["ordinal"] for r in observed})), "Repeated or unordered catalog columns")
        summaries.append(dict(group=group, schema=schema, table=table, column_count=len(observed), columns=observed,
                              column_query_status=columns_query["status"], constant_read_status=read_query["status"],
                              constant_read_succeeded=probe is not None, constant_rows_returned=None if probe is None else len(probe["rows"]),
                              error_type=read_query.get("error_type"), sqlstate=read_query.get("sqlstate")))
    for query in manifest["queries"]:
        receipts.append({k: query[k] for k in ["name", "status", "rows", "max_rows", "sha256", "response_sha256", "error_type", "sqlstate"] if k in query})
    statuses = Counter(q["status"] for q in manifest["queries"])
    require((manifest["status"] == "captured_with_gaps") == bool(statuses["failed"]), "Manifest query-status summary mismatch")
    result = dict(status="catalog_metadata_review_complete_no_source_admission", protocol_sha256=protocol_hash,
                  capture_manifest_sha256=receipt["manifest_sha256"], capture_runner_sha256=receipt["runner_sha256"],
                  audit_runner_sha256=digest(Path(__file__).read_bytes()), source_capture_status=manifest["status"],
                  parent_capture_manifest_sha256=parent["manifest_sha256"], source_archive=str(archive),
                  query_count=len(queries), query_status_counts=dict(statuses), query_receipts=receipts,
                  connection_policy=dict(read_only="on", statement_timeout="90s", tls="verify-full"),
                  global_targets=len(GLOBAL), global_constant_reads_succeeded=sum(r["constant_read_succeeded"] for r in summaries if r["group"] == "global"),
                  alias_targets=len(selected), alias_constant_reads_succeeded=sum(r["constant_read_succeeded"] for r in summaries if r["group"] == "alias"),
                  alias_constant_reads_failed=sum(not r["constant_read_succeeded"] for r in summaries if r["group"] == "alias"),
                  alias_schemas_without_selected_tables=sorted(set(ALIASES) - {schema for schema, _ in selected}),
                  tables=summaries, historical_availability_certified=False, licensed_observation_rows_exported=0,
                  market_or_identity_rows_downloaded=0, publications=0, backtests=0,
                  limits=["Exported values are PostgreSQL catalog metadata; constant probes return only the literal 1.",
                          "A successful constant read proves access at capture time, not cohort coverage, historical availability or return qualification.",
                          "Column descriptions are exact provider catalog labels, not independently established financial formulas.",
                          "Historical identifier item meanings, interval joins, listing/currency/quotation units and return-factor formulas need a separately declared audit.",
                          "Current descriptive name tables cannot silently substitute for dated identifier intervals.",
                          "Absent selected alias tables and denied probes are distinct; no claim about unqueried tables or alternative access is made."])
    retain_result(OUT / "assessment.json", result, sealed)
    print(json.dumps({key: result[key] for key in ["status", "query_count", "query_status_counts", "global_constant_reads_succeeded", "alias_constant_reads_succeeded", "alias_constant_reads_failed"]}))


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    audit()
