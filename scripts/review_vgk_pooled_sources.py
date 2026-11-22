"""Read-only, versioned VGK pooled-series review; never changes source admission."""

import argparse
import csv
import gzip
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET


def class_scope_checks(reported, target, registry_rows, *, cik, file_number, series):
    mapping = defaultdict(list)
    for row in registry_rows:
        mapping[row["Class ID"]].append((int(row["CIK Number"]), row["Reporting File Number"], row["Series ID"]))
    identity = (cik, file_number, series)
    return dict(target_class_exactly_once=reported.count(target) == 1,
                classes_unique=len(reported) == len(set(reported)),
                all_classes_in_same_registry_series=all(mapping[c] == [identity] for c in reported))


def pooled_accounting(metrics, position_value, filed_pct):
    values = list(metrics.values()) + [position_value, filed_pct]
    if not all(value.is_finite() for value in values) or metrics["netAssets"] <= 0:
        raise ValueError("Nonfinite accounting or nonpositive pooled NAV")
    balance_residual = metrics["totAssets"] - metrics["totLiabs"] - metrics["netAssets"]
    weight_residual = filed_pct - 100 * position_value / metrics["netAssets"]
    return dict(balance_residual_usd=str(balance_residual), weight_residual_percentage_points=str(weight_residual),
                cash_outside_positions_usd=str(metrics["cshNotRptdInCorD"]),
                other_net_assets_usd=str(metrics["netAssets"] - position_value - metrics["cshNotRptdInCorD"]),
                checks=dict(positive_series_nav=True, balance_within_two_cents=abs(balance_residual) <= Decimal(".02"),
                            weights_within_point_zero_two_pp=abs(weight_residual) <= Decimal(".02")))


def review(root):
    sys.path.insert(0, str(root / "src"))
    sys.path.insert(0, str(root / "scripts"))
    from audit_p424_filings import NS, conservative_dates, positions
    from extend_p424_holdings import check_manifest, protocol, source_bytes, source_urls
    from inspect_p424_bulk_notes import validate_metadata
    from qualify_p424_filings import digest, feed_line, read

    folder = root / "research/p424-holdings-20261122-v1"
    check_manifest(folder)
    frozen = protocol()
    capture = read(folder / "capture.json")
    metadata = read(folder / "metadata.json")
    prior_review = read(folder / "vgk-class-review.json")
    registry_path = root / prior_review["registry_body_path"]
    packed = registry_path.read_bytes()
    registry_receipt = read(registry_path.with_suffix(".json"))
    if (digest(packed) != prior_review["registry_body_sha256"] or
            digest(registry_path.with_suffix(".json").read_bytes()) != prior_review["registry_receipt_sha256"]):
        raise ValueError("Changed registry archive")
    registry_raw = gzip.decompress(packed)
    if digest(registry_raw) != registry_receipt["sha256"]:
        raise ValueError("Changed decoded registry")
    rows = list(csv.DictReader(io.StringIO(registry_raw.decode("utf-8-sig"))))
    allowed = [r for r in rows if r["Series ID"] == "S000005787" and int(r["CIK Number"]) == 857489
               and r["Reporting File Number"] == "811-05972"]
    class_ids = [r["Class ID"] for r in allowed]
    if len(set(class_ids)) != len(class_ids):
        raise ValueError("Ambiguous registry class mapping")
    if [r["Class ID"] for r in allowed if r["Class Ticker"] == "VGK"] != ["C000015906"]:
        raise ValueError("ETF class is not uniquely identified")
    results = []
    for record in frozen["filings"]:
        if record["symbol"] != "VGK":
            continue
        accession = record["accession"]
        bodies = {key: source_bytes(capture["sources"][key], url) for key, url in source_urls(record).items()}
        dissemination = feed_line(bodies["daily-" + record["filed"]], record)
        accepted = re.search(rb"Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", bodies[accession + "-index"])
        if accepted is None:
            raise ValueError("Missing acceptance evidence")
        md = metadata[accession]
        validate_metadata(record, md)
        xml = ET.fromstring(bodies[accession + "-xml"])
        header = xml.find(NS + "headerData")
        gen = xml.find(NS + "formData/" + NS + "genInfo")
        info = xml.find(NS + "formData/" + NS + "fundInfo")
        classes = [e.text for e in header.findall(f"{NS}filerInfo/{NS}seriesClassInfo/{NS}classId")]
        monthly = [dict(class_id=e.get("classId"), disclosed_fields=sorted(e.attrib))
                   for e in info.iter() if e.tag == NS + "monthlyTotReturn"]
        expected = dict(regCik="0000857489", regFileNumber="811-05972", seriesId="S000005787",
                        repPdDate=record["as_of"], regName=record["registrant_name"],
                        regLei=md["REGISTRANT.tsv"]["LEI"],
                        repPdEnd=datetime.strptime(md["SUBMISSION.tsv"]["REPORT_ENDING_PERIOD"], "%d-%b-%Y").date().isoformat())
        actual = {key: gen.findtext(NS + key) for key in expected}
        checks = {key: actual[key] == value for key, value in expected.items()}
        checks.update(root_namespace=xml.tag == NS + "edgarSubmission",
                      header_cik=header.findtext(f"{NS}filerInfo/{NS}filer/{NS}issuerCredentials/{NS}cik") == actual["regCik"],
                      header_series=header.findtext(f"{NS}filerInfo/{NS}seriesClassInfo/{NS}seriesId") == actual["seriesId"],
                      form=header.findtext(NS + "submissionType") == record["filing"],
                      one_series_group=len(header.findall(f"{NS}filerInfo/{NS}seriesClassInfo")) == 1)
        checks.update(class_scope_checks(classes, "C000015906", rows, cik=857489, file_number="811-05972", series="S000005787"))
        metrics = {}
        for xml_key, bulk_key in [("totAssets", "TOTAL_ASSETS"), ("totLiabs", "TOTAL_LIABILITIES"),
                                  ("netAssets", "NET_ASSETS"), ("cshNotRptdInCorD", "CASH_NOT_RPTD_IN_C_OR_D")]:
            metrics[xml_key] = Decimal(info.findtext(NS + xml_key))
            checks["bulk_" + xml_key] = metrics[xml_key].is_finite() and metrics[xml_key] == Decimal(md["FUND_REPORTED_INFO.tsv"][bulk_key])
        holdings = positions(xml)
        values = sum(Decimal(e.findtext(NS + "valUSD")) for e in holdings)
        percentages = sum(Decimal(e.findtext(NS + "pctVal")) for e in holdings)
        accounting = pooled_accounting(metrics, values, percentages)
        checks.update(accounting.pop("checks"))
        categories = Counter(e.findtext(NS + "assetCat") or e.find(NS + "assetConditional").get("assetCat") for e in holdings)
        results.append(dict(accession=accession, as_of=record["as_of"], source_sha256=capture["sources"][accession + "-xml"]["receipt"]["sha256"],
                            identity=actual, reported_classes=classes, all_checks=checks,
                            monthly_class_return_disclosures=monthly,
                            passed=all(checks.values()), position_count=len(holdings), categories=dict(categories),
                            series_accounting={k: str(v) for k, v in metrics.items()},
                            positions_usd=str(values), filed_positions_pct_series_nav=str(percentages),
                            **accounting,
                            accepted_new_york=accepted[1].decode(), public_index_row=dissemination,
                            availability=conservative_dates(record["filed"])))
    if len(results) != 8:
        raise ValueError("Unexpected scope")
    return dict(id="p424-vgk-pooled-source-review-20261122-v1", reviewed_at=datetime.now(UTC).isoformat(),
                review_type="independent_diagnostic_not_source_admission", scope="eight frozen VGK accessions only",
                source_manifest_sha256=digest((folder / "artifact-manifest.json").read_bytes()),
                input_hashes={path.relative_to(root).as_posix(): digest(path.read_bytes()) for path in
                              [folder / name for name in ("artifact-manifest.json", "protocol.json", "capture.json", "metadata.json", "vgk-class-review.json")]
                              + [registry_path, registry_path.with_suffix(".json")]},
                runner_sha256=digest(Path(__file__).read_bytes()), registry_source=registry_receipt,
                observed_classes=sorted({c for r in results for c in r["reported_classes"]}),
                registered_classes_not_observed=sorted(set(class_ids) - {c for r in results for c in r["reported_classes"]}),
                all_eight_pass_pooled_series_diagnostic=all(r["passed"] for r in results), filings=results,
                retained_exclusion="The frozen single-class qualification remains unchanged. This review does not admit VGK.",
                contract_proposal=dict(identity_unit="CIK + investment-company file + series; retain all reported class IDs",
                                       target_class="C000015906", denominator="series net assets, never ETF-class NAV",
                                       class_order="irrelevant; duplicates and unknown classes fail",
                                       runtime_publication=False, historical_available_at=None, etf_class_nav=None,
                                       etf_class_expenses=None, qualified_daily_etf_return_series=None),
                limitations=["Registry association is corroboration, not certification of all historical class availability.",
                             "Absent registry class C000038995 is not assumed active or retired; only reported classes are reviewed.",
                             "No ETF-class NAV, fee or return reconstruction. Non-equities and residual net assets remain explicit.",
                             "Class-tagged monthly return disclosures exist and may support later reconciliation; they are not a qualified daily ETF or constituent-return history.",
                             "No prices, returns, strategy admission, backtest, publication or execution authority."])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Review output exists; choose a new output path')
    result = review(args.root.resolve())
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf8")
    print("Reviewed eight VGK sources; pooled-series checks:", result["all_eight_pass_pooled_series_diagnostic"])
