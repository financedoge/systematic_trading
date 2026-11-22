"""Offline audit of the frozen nine SEC sources; never publishes holdings."""

import argparse
import gzip
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from qualify_p424_filings import ROOT, digest, feed_line, read, save
from systematic_trading.live.trading_calendar import next_us_trading_day

DEFAULT = ROOT / "research/p424-filings-20261122-v2"
NS = "{http://www.sec.gov/edgar/nport}"


def canonical(node, omit=()):
    """Retain namespaces, attributes, child order and values; ignore indentation."""
    if node is None:
        return None
    return (node.tag, tuple(sorted(node.attrib.items())), (node.text or "").strip(),
            tuple(canonical(c, omit) for c in node if c.tag not in omit),
            (node.tail or "").strip())


def fields(node, path="", omit=()):
    """Indexed paths retain duplicate elements, missing fields and attributes."""
    if node is None:
        return {}
    result = {path + "/#text": (node.text or "").strip(),
              path + "/#tail": (node.tail or "").strip()}
    result.update({path + "/@" + k: v for k, v in node.attrib.items()})
    counts = Counter()
    for child in node:
        if child.tag in omit:
            continue
        counts[child.tag] += 1
        name = child.tag.removeprefix(NS)
        result.update(fields(child, f"{path}/{name}[{counts[child.tag]}]", omit))
    return result


def differences(left, right):
    return {key: [left.get(key), right.get(key)] for key in sorted(left.keys() | right.keys())
            if left.get(key) != right.get(key)}


def positions(root):
    return root.findall(f"{NS}formData/{NS}invstOrSecs/{NS}invstOrSec")


def compare_positions(original, amended):
    groups = []
    for rows in (original, amended):
        grouped = defaultdict(list)
        for i, row in enumerate(rows, 1):
            grouped[canonical(row, (NS + "securityLending",))].append((i, row))
        groups.append(grouped)
    left, right = groups
    base_equal = Counter({k: len(v) for k, v in left.items()}) == Counter({k: len(v) for k, v in right.items()})
    result = dict(original_count=len(original), amended_count=len(amended),
                  exact_multiset_equal=Counter(map(canonical, original)) == Counter(map(canonical, amended)),
                  non_lending_multiset_equal=base_equal, lending_changes=[], ambiguous_groups=[])
    if not base_equal:
        # Never join changed economics by ticker or a non-unique identifier.
        result["unmatched_non_lending_original"] = sum((Counter(map(lambda p: canonical(p, (NS + "securityLending",)), original)) -
                                                        Counter(map(lambda p: canonical(p, (NS + "securityLending",)), amended))).values())
        return result
    for key, before in left.items():
        after = right[key]
        if Counter(canonical(p) for _, p in before) == Counter(canonical(p) for _, p in after):
            continue
        if len(before) != 1:
            result["ambiguous_groups"].append(dict(original_lines=[i for i, _ in before],
                                                  amended_lines=[i for i, _ in after]))
            continue
        old_i, old = before[0]
        new_i, new = after[0]
        result["lending_changes"].append(dict(
            original_line=old_i, amended_line=new_i, name=old.findtext(NS + "name"),
            cusip=old.findtext(NS + "cusip"),
            changes=differences(fields(old.find(NS + "securityLending")), fields(new.find(NS + "securityLending")))))
    return result


def conservative_dates(filed):
    close_day = next_us_trading_day(date.fromisoformat(filed))
    return dict(public_index_day=filed, first_eligible_close_date=close_day.isoformat(),
                first_eligible_next_open_date=next_us_trading_day(close_day).isoformat(),
                exact_intraday_dissemination=None, historical_available_at=None,
                status="conditional_source_rule_not_runtime_publication")


def verified_source(out, key, expected=None):
    receipt = read(out / "sources" / (key + ".json"))
    raw = gzip.decompress((out / "sources" / (key + ".gz")).read_bytes())
    if (receipt["status"] != 200 or receipt["sha256"] != digest(raw)
            or receipt["bytes"] != len(raw) or (expected is not None and receipt != expected)):
        raise ValueError("Source integrity mismatch: " + key)
    return raw


def validate_xml(raw, record, fund, metadata):
    root = ET.fromstring(raw)
    if root.tag != NS + "edgarSubmission":
        raise ValueError("Unexpected XML namespace/root")
    gen = root.find(NS + "formData/" + NS + "genInfo")
    header = root.find(NS + "headerData")
    classes = [e.text for e in header.findall(f"{NS}filerInfo/{NS}seriesClassInfo/{NS}classId")]
    expected_classes = [fund["share_class"]] if fund["share_class"] else []
    if (gen is None or int(gen.findtext(NS + "regCik", "-1")) != record["cik"]
            or header.findtext(f"{NS}filerInfo/{NS}filer/{NS}issuerCredentials/{NS}cik") != gen.findtext(NS + "regCik")
            or gen.findtext(NS + "regFileNumber") != record["file_number"]
            or gen.findtext(NS + "seriesId") != record["series"]
            or header.findtext(f"{NS}filerInfo/{NS}seriesClassInfo/{NS}seriesId") != record["series"]
            or gen.findtext(NS + "repPdDate") != record["as_of"]
            or gen.findtext(NS + "regName") != record["registrant_name"]
            or header.findtext(NS + "submissionType") != record["filing"]
            or classes != expected_classes or fund["cik"] != record["cik"]
            or fund["file"] != record["file_number"] or fund["series"] != record["series"]):
        raise ValueError("XML identity/form/period mismatch: " + record["accession"])
    if gen.findtext(NS + "regLei") != metadata["REGISTRANT.tsv"]["LEI"]:
        raise ValueError("Registrant LEI mismatch")
    reported_end = date.fromisoformat(gen.findtext(NS + "repPdEnd"))
    # repPdDate is the holdings observation; repPdEnd is fiscal year end.
    bulk_end = datetime.strptime(metadata["SUBMISSION.tsv"]["REPORT_ENDING_PERIOD"], "%d-%b-%Y").date()
    if reported_end != bulk_end:
        raise ValueError("Fiscal reporting period mismatch")
    info = root.find(f"{NS}formData/{NS}fundInfo")
    metrics = {}
    for key, bulk_key in (("totAssets", "TOTAL_ASSETS"), ("totLiabs", "TOTAL_LIABILITIES"),
                          ("netAssets", "NET_ASSETS"), ("cshNotRptdInCorD", "CASH_NOT_RPTD_IN_C_OR_D")):
        value = Decimal(info.findtext(NS + key))
        if value != Decimal(metadata["FUND_REPORTED_INFO.tsv"][bulk_key]):
            raise ValueError("XML/bulk accounting mismatch: " + key)
        metrics[key] = value
    rows = positions(root)
    value = sum((Decimal(p.findtext(NS + "valUSD")) for p in rows), Decimal(0))
    pct = sum((Decimal(p.findtext(NS + "pctVal")) for p in rows), Decimal(0))
    residual = metrics["totAssets"] - metrics["totLiabs"] - metrics["netAssets"]
    if metrics["netAssets"] <= 0:
        raise ValueError("Nonpositive NAV")
    weight_residual = pct - 100 * value / metrics["netAssets"]
    if abs(residual) > Decimal(".02") or abs(weight_residual) > Decimal(".02"):
        raise ValueError("Accounting diagnostic failed")
    categories = Counter()
    loans = []
    for row in rows:
        category = row.findtext(NS + "assetCat")
        conditional = row.find(NS + "assetConditional")
        categories[category or (conditional.get("assetCat") if conditional is not None else "MISSING")] += 1
        loan = row.find(f"{NS}securityLending/{NS}loanByFundCondition")
        if loan is not None:
            loans.append(loan.attrib)
    return root, dict(
        symbol=record["symbol"], as_of=record["as_of"], form=record["filing"],
        reg_name=gen.findtext(NS + "regName"), reg_lei=gen.findtext(NS + "regLei"),
        fiscal_period_end=reported_end.isoformat(), positions=len(rows), categories=dict(categories),
        accounting={k: str(v) for k, v in metrics.items()}, balance_residual_usd=str(residual),
        positions_usd=str(value), filed_position_pct_nav=str(pct), weight_residual_percentage_points=str(weight_residual),
        other_net_assets_usd=str(metrics["netAssets"] - value - metrics["cshNotRptdInCorD"]),
        lending_positions=len(loans), lending_reported_value_sum=str(sum((Decimal(x["loanVal"]) for x in loans), Decimal(0))),
        notes=[dict(e.attrib) for e in root.findall(f"{NS}formData/{NS}explntrNotes/{NS}explntrNote")],
        availability=conservative_dates(record["filed"]), status="bounded_source_checks_passed_not_published")


def audit(out):
    if (out / "artifact-manifest.json").exists():
        for name, expected in read(out / "artifact-manifest.json").items():
            if digest((out / name).read_bytes()) != expected:
                raise ValueError("Changed sealed evidence: " + name)
    protocol = read(out / "protocol.json")
    parent = ROOT / "research/p424-filings-20261122-v1"
    for name, expected in protocol["inputs"].items():
        if digest((ROOT / name).read_bytes()) != expected:
            raise ValueError("Changed frozen input: " + name)
    for name in ("protocol", "artifact-manifest"):
        pin = "parent_protocol_sha256" if name == "protocol" else "parent_manifest_sha256"
        if digest((parent / (name + ".json")).read_bytes()) != protocol[pin]:
            raise ValueError("Changed parent seal")
    for name, expected in read(parent / "artifact-manifest.json").items():
        if digest((parent / name).read_bytes()) != expected:
            raise ValueError("Changed parent evidence: " + name)
    status = read(out / "capture-status.json")
    if not status["complete"] or status["failures"] or status["protocol_sha256"] != digest((out / "protocol.json").read_bytes()):
        raise ValueError("Incomplete capture")
    funds = read(ROOT / "research/p421-quarter-20261104-v1/funds.json")
    metadata = read(parent / "retained-metadata.json")
    roots, reports = {}, {}
    for record in protocol["filings"]:
        accession = record["accession"]
        filing = read(out / "filings" / (accession + ".json"))
        if any(filing[k] != v for k, v in record.items()):
            raise ValueError("Changed frozen filing")
        base = f"https://www.sec.gov/Archives/edgar/data/{record['cik']}/{accession.replace('-', '')}/"
        day = record["filed"]
        quarter = (int(day[5:7]) - 1) // 3 + 1
        expected_urls = dict(xml=base + "primary_doc.xml", index=base + accession + "-index.htm",
                             daily=f"https://www.sec.gov/Archives/edgar/daily-index/{day[:4]}/QTR{quarter}/master.{day.replace('-', '')}.idx")
        if {k: v["url"] for k, v in filing["sources"].items()} != expected_urls:
            raise ValueError("Wrong source URL or missing receipt")
        bodies = {kind: verified_source(out, "daily-" + record["filed"] if kind == "daily" else accession + "-" + kind, receipt)
                  for kind, receipt in filing["sources"].items()}
        if feed_line(bodies["daily"], record) != filing["dissemination_row"]:
            raise ValueError("Changed public feed row")
        accepted = re.search(rb"Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", bodies["index"])
        if accepted is None or accepted[1].decode() != filing["accepted_new_york"]:
            raise ValueError("Changed acceptance evidence")
        roots[accession], reports[accession] = validate_xml(bodies["xml"], record, funds[record["symbol"]], metadata[accession])
        reports[accession]["accepted_new_york"] = filing["accepted_new_york"]
    pairs = {}
    for record in protocol["filings"]:
        if record["filing"] != "NPORT-P/A":
            continue
        amended = roots[record["accession"]]
        original_accession = amended.findtext(f"{NS}headerData/{NS}accessionNumber")
        original = roots[original_accession]
        if reports[original_accession]["symbol"] != record["symbol"] or reports[original_accession]["as_of"] != record["as_of"]:
            raise ValueError("Amendment reference mismatch")
        pairs[record["symbol"]] = dict(
            original_accession=original_accession, amended_accession=record["accession"],
            holdings=compare_positions(positions(original), positions(amended)),
            semantic_trees_equal_except_lending_notes_and_amendment_headers=(
                canonical(original, (NS + "securityLending", NS + "explntrNotes", NS + "submissionType", NS + "accessionNumber")) ==
                canonical(amended, (NS + "securityLending", NS + "explntrNotes", NS + "submissionType", NS + "accessionNumber"))),
            non_position_changes=differences(fields(original, omit=(NS + "invstOrSecs",)), fields(amended, omit=(NS + "invstOrSecs",))))
    for notice in ("spy-sponsor-notice", "spy-sgx-notice"):
        verified_source(out, notice, read(parent / "identity-review.json")["sources"][notice])
    return dict(filings=reports, amendment_pairs=pairs, historical_runtime_publications=0,
                status="nine_source_checks_complete_strategy_prerequisites_still_open",
                calendar_recipe_sha256=digest((ROOT / "src/systematic_trading/live/trading_calendar.py").read_bytes()),
                calendar_limit="Project recurring NYSE calendar; conditional date gate, not an intraday dissemination claim.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT)
    args = parser.parse_args()
    result = audit(args.output)
    target = args.output / "assessment.json"
    if (args.output / "artifact-manifest.json").exists():
        if read(target) != result:
            raise ValueError("Sealed assessment differs")
    else:
        save(target, result)
    print("Verified", len(result["filings"]), "filings and", len(result["amendment_pairs"]), "amendment pairs")
