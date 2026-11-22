"""Independent aggregate replay of finite intervals and issue ambiguity; no mappings exported."""
import argparse
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

import audit_p424_global_identity_v2 as a

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/p424-global-identity-20261122-v3"
CANDIDATE = "same_finite_issue_candidate_at_report_and_decision"


def active(rows, day):
    return [r for r in rows if r["efffrom"] <= day <= r["effthru"]]


def point_status(rows):
    if not rows:
        return None, "finite_interval_date_gap"
    pairs = {(r["gvkey"], r["iid"]) for r in rows}
    if len(pairs) > 1:
        return None, "multiple_issues"
    if len(rows) > 1:
        return None, "overlapping_interval_ambiguity"
    return next(iter(pairs)), None


def classify(rows, report, decision):
    if not rows:
        return "no_history_for_item"
    left, error = point_status(active(rows, report))
    if error:
        return error + "_at_report"
    right, error = point_status(active(rows, decision))
    if error:
        return error + "_at_decision"
    return CANDIDATE if left == right else "changed_issue_at_decision"


def bucket():
    return dict(snapshots=0, foreign_occurrences=0, counts=Counter(), weights=defaultdict(Decimal),
                ambiguity_company_counts=Counter(), ambiguity_company_weights=defaultdict(Decimal),
                candidate_snapshot_weights=[], ambiguity_snapshot_weights=[])


def summarize(group):
    return dict(snapshots=group["snapshots"], foreign_position_occurrences=group["foreign_occurrences"],
                exclusion_and_candidate_counts=dict(group["counts"]),
                weights_pct_nav_summed_across_snapshots={k: str(v) for k, v in group["weights"].items()},
                first_ambiguity_company_counts=dict(group["ambiguity_company_counts"]),
                first_ambiguity_company_weights_pct_nav_summed={k: str(v) for k, v in group["ambiguity_company_weights"].items()},
                candidate_min_snapshot_pct_nav=str(min(group["candidate_snapshot_weights"])),
                candidate_max_snapshot_pct_nav=str(max(group["candidate_snapshot_weights"])),
                ambiguity_min_snapshot_pct_nav=str(min(group["ambiguity_snapshot_weights"])),
                ambiguity_max_snapshot_pct_nav=str(max(group["ambiguity_snapshot_weights"])))


def review():
    # Re-run the pinned full source/holdings audit. Existing-result comparison never rewrites it.
    a.audit()
    assessment = a.read(OUT / "assessment.json")
    protocol, receipt = a.read(OUT / "protocol.json"), a.read(OUT / "capture.json")
    archive = Path(receipt["archive"])
    manifest = json.loads(a.checked(archive / "manifest.json", receipt["manifest_sha256"]))
    histories, endings, starts = defaultdict(list), Counter(), Counter()
    for query in manifest["queries"]:
        if query["name"] == "connection":
            continue
        data = a.verified_query(archive, query)
        for values in data["rows"]:
            row = dict(zip(data["columns"], values, strict=True))
            a.require(row["item"] == "ISIN" and row["efffrom"] is not None and row["effthru"] is not None
                      and row["efffrom"] <= row["effthru"], "Review scope requires the observed finite ISIN records")
            histories[row["itemvalue"]].append(row)
            endings[row["effthru"]] += 1
            starts[row["efffrom"]] += 1
    a.require(sum(endings.values()) == assessment["source_profile"]["source_rows"] == 4339, "Changed captured row count")
    for key, rows in histories.items():
        a.require(len(a.unique_rows(rows)) == len(rows), "Unexpected exact duplicates")
    historical_pairs = {key: {(r["gvkey"], r["iid"]) for r in rows} for key, rows in histories.items()}
    historical_multi = Counter()
    for pairs in historical_pairs.values():
        if len(pairs) > 1:
            historical_multi["same_company_multiple_issues" if len({p[0] for p in pairs}) == 1 else "multiple_companies"] += 1
    snapshots = {r["accession"]: r for r in assessment["snapshots"]}
    capture = a.read(a.HOLDINGS / "capture.json")
    filings = [r for r in a.read(a.HOLDINGS / "protocol.json")["filings"] if r["filing"] == "NPORT-P"]
    total, funds, years = bucket(), defaultdict(bucket), defaultdict(bucket)
    first_ambiguity_keys = defaultdict(set)
    date_ambiguity_counts, date_ambiguity_weights, pair_counts = Counter(), defaultdict(Decimal), Counter()
    for filing in filings:
        snapshot = snapshots[filing["accession"]]
        decision = snapshot["conditional_decision_open"]
        source_key = filing["accession"] + "-xml"
        root = ET.fromstring(a.source_bytes(capture["sources"][source_key], a.source_urls(filing)[source_key]))
        counts, weights = Counter(), defaultdict(Decimal)
        groups = [total, funds[filing["symbol"]], years[filing["as_of"][:4]]]
        for group in groups:
            group["snapshots"] += 1
        for node in a.positions(root):
            conditional = node.find(a.NS + "assetConditional")
            category = node.findtext(a.NS + "assetCat") or (conditional.get("assetCat") if conditional is not None else None)
            if category != "EC":
                continue
            isins = [v.get("value", "") for v in node.findall(f"{a.NS}identifiers/{a.NS}isin")]
            key, _ = a.foreign_key(node.findtext(a.NS + "cusip"), isins)
            if key is None:
                continue
            weight = Decimal(node.findtext(a.NS + "pctVal"))
            rows = histories.get(key, [])
            reason = classify(rows, filing["as_of"], decision)
            counts[reason] += 1
            weights[reason] += weight
            for group in groups:
                group["foreign_occurrences"] += 1
                group["counts"][reason] += 1
                group["weights"][reason] += weight
            for label, day in [("report", filing["as_of"]), ("decision", decision)]:
                matches = active(rows, day)
                pairs = {(r["gvkey"], r["iid"]) for r in matches}
                if len(pairs) <= 1:
                    continue
                company_class = "same_company_multiple_issues" if len({pair[0] for pair in pairs}) == 1 else "multiple_companies"
                metric = label + ":" + company_class
                date_ambiguity_counts[metric] += 1
                date_ambiguity_weights[metric] += weight
                pair_counts[label + ":" + str(len(pairs))] += 1
                if reason == "multiple_issues_at_" + label:
                    first_ambiguity_keys[company_class].add(key)
                    for group in groups:
                        group["ambiguity_company_counts"][company_class] += 1
                        group["ambiguity_company_weights"][company_class] += weight
        expected = snapshot["item_diagnostics"]
        a.require(len(expected) == 1 and expected[0]["item"] == "ISIN" and expected[0]["taxonomy_qualified"] is False, "Changed item scope")
        a.require(counts == Counter(expected[0]["counts"]), "Independent count replay differs")
        a.require(dict(weights) == {k: Decimal(v) for k, v in expected[0]["weights_pct_nav"].items()}, "Independent weight replay differs")
        a.require(sum(counts.values()) == snapshot["counts"].get("foreign_identifier_present", 0), "Foreign position partition differs")
        for group in groups:
            group["candidate_snapshot_weights"].append(weights[CANDIDATE])
            group["ambiguity_snapshot_weights"].append(weights["multiple_issues_at_report"] + weights["multiple_issues_at_decision"])
    a.require(total["snapshots"] == 232 and len(funds) == 29 and all(v["snapshots"] == 8 for v in funds.values()), "Changed cohort")
    result = dict(status="independent_finite_interval_and_ambiguity_review_passed_no_admission",
                  assessment_sha256=a.digest((OUT / "assessment.json").read_bytes()), protocol_sha256=a.digest((OUT / "protocol.json").read_bytes()),
                  capture_manifest_sha256=receipt["manifest_sha256"], capture_runner_sha256=receipt["runner_sha256"],
                  audit_runner_sha256=assessment["audit_runner_sha256"], review_runner_sha256=a.digest(Path(__file__).read_bytes()),
                  source_table=protocol["capture_plan"]["table"], source_rows=sum(endings.values()), distinct_returned_isins=len(histories),
                  earliest_recorded_start_date=min(starts), latest_recorded_end_date=max(endings),
                  recorded_end_date_2900_01_01_rows=endings["2900-01-01"], common_recorded_end_dates=[list(pair) for pair in endings.most_common(8)],
                  all_history_multiple_pair_isin_counts=dict(historical_multi),
                  first_exclusion_ambiguity_unique_isin_counts={k: len(v) for k, v in first_ambiguity_keys.items()},
                  point_in_time_ambiguity_counts=dict(date_ambiguity_counts),
                  point_in_time_ambiguity_weights_pct_nav_summed={k: str(v) for k, v in date_ambiguity_weights.items()},
                  point_in_time_active_pair_count_histogram=dict(pair_counts), aggregate=summarize(total),
                  by_report_year={k: summarize(v) for k, v in sorted(years.items())},
                  by_fund={k: {**summarize(v), "pooled_series_only": k == "VGK"} for k, v in sorted(funds.items())},
                  public_identifier_conflicts_retained=len(assessment["public_identifier_conflicts"]),
                  unresolved_prior_crsp_foreign_isin_overlap=assessment["prior_crsp_matched_with_foreign_isin_unreconciled"],
                  licensed_rows_exported=0, mappings_exported=0, admitted_global_identities=0, publications=0,
                  limits=["Weights are sums of source NAV percentages across repeated fund snapshots, not portfolio weights or return estimates.",
                          "Per-year groupings use report year; decision dates remain separately checked at each snapshot.",
                          "The literal 2900-01-01 endpoint is treated as a finite recorded date by the declared diagnostic. Its vendor sentinel meaning is unqualified and no real-world lifetime is inferred.",
                          "Historical multi-pair ISIN counts are distinct from actual-date ambiguity; point-in-time report and decision totals overlap and must not be summed as unique positions.",
                          "Same company with multiple issues suggests issue/listing disambiguation is needed; it does not establish interchangeable listings, currencies or a primary issue.",
                          "Cross-company ambiguity requires separate company/issue reconciliation. No first-issue selection, current-master fallback or CRSP/global union was applied.",
                          "All candidate matches remain taxonomy-unqualified and unadmitted; source intervals do not certify historical publication availability."])
    a.retain_result(OUT / "independent-review.json", result, (OUT / "artifact-manifest.json").exists())
    print(json.dumps({"status": result["status"], "ambiguity_company_counts": result["aggregate"]["first_ambiguity_company_counts"],
                      "ambiguity_unique_isins": result["first_exclusion_ambiguity_unique_isin_counts"], "by_report_year": result["by_report_year"]}))


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    review()
