"""Inspect bounded SEC bulk metadata/notes when original XML access is unavailable."""

import argparse
import csv
import gzip
import io
import struct
import zlib
from datetime import UTC, date, datetime
from decimal import Decimal

import requests

from acquire_p421_quarter import TABLES, members
from qualify_p424_filings import OUT, ROOT, SOURCES, digest, read, save
from systematic_trading.config import AppSettings


def central_directory(raw):
    end = raw.rfind(b"PK\x05\x06")
    if end < 0:
        raise ValueError("Missing ZIP end record")
    eocd = struct.unpack_from("<4s4H2IH", raw, end)
    if eocd[1] or eocd[2] or eocd[3] != eocd[4]:
        raise ValueError("Unsupported split ZIP")
    start = end - eocd[5]
    if start < 0:
        raise ValueError("Central directory exceeds captured tail")
    result = {}
    while start < end:
        h = struct.unpack_from("<4s6H3I5H2I", raw, start)
        if h[0] != b"PK\x01\x02" or h[3] & 8 or h[4] != 8:
            raise ValueError("Unsupported central ZIP header")
        name = raw[start+46:start+46+h[10]].decode()
        if name in result:
            raise ValueError("Duplicate ZIP member")
        result[name] = dict(compressed=h[8], bytes=h[9], offset=h[16], crc=h[7])
        start += 46+h[10]+h[11]+h[12]
    if start != end or len(result) != eocd[4]:
        raise ValueError("ZIP directory count/size mismatch")
    return result


def range_source(key, url, request_range):
    receipt_path, data_path = SOURCES / f"{key}.json", SOURCES / f"{key}.gz"
    if receipt_path.exists():
        meta = read(receipt_path)
        raw = gzip.decompress(data_path.read_bytes())
        if meta["url"] != url or meta["request_range"] != request_range or digest(raw) != meta["sha256"]:
            raise ValueError("Changed range cache")
        return raw, meta
    # Reuse the successful exploratory suffix response rather than downloading it twice.
    if key == "2025q4-zip-tail" and (SOURCES / "bulk-probe.json").exists():
        meta = read(SOURCES / "bulk-probe.json")
        raw = gzip.decompress((SOURCES / "bulk-probe.gz").read_bytes())
        if meta["url"] == url and meta["status"] == 206 and meta["request_range"] == request_range and len(raw) == 65536:
            central_directory(raw)
            return raw, dict(**meta, sha256=digest(raw), reused="bulk-probe.gz",
                             validation="suffix length and ZIP end/directory verified")
    with requests.get(url, headers={"User-Agent": AppSettings().sec_user_agent,
                      "Range": request_range, "Accept-Encoding": "identity"},
                      timeout=(15, 40), stream=True) as response:
        if response.status_code != 206:
            raw = response.raw.read(65536)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            (SOURCES / f"{key}-failed-{stamp}.gz").write_bytes(gzip.compress(raw, mtime=0))
            save(SOURCES / f"{key}-failed-{stamp}.json", dict(url=url, status=response.status_code,
                 request_range=request_range, sha256=digest(raw), bytes_read=len(raw),
                 captured_at=datetime.now(UTC).isoformat()))
            raise ValueError(f"Range response status {response.status_code}")
        raw = response.raw.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Bounded range exceeded")
        content_range = response.headers["Content-Range"]
        bounds, total = content_range.removeprefix("bytes ").split("/")
        start, end = map(int, bounds.split("-"))
        expected = f"bytes={start}-{end}"
        suffix_ok = request_range.startswith("bytes=-") and end == int(total)-1 and len(raw) == int(request_range[7:])
        if end-start+1 != len(raw) or (request_range != expected and not suffix_ok):
            raise ValueError("Returned range mismatch")
        meta = dict(url=url, status=206, request_range=request_range, content_range=content_range,
                    bytes=len(raw), sha256=digest(raw), captured_at=datetime.now(UTC).isoformat())
    data_path.write_bytes(gzip.compress(raw, mtime=0))
    save(receipt_path, meta)
    return raw, meta


def extract_member(raw, name, expected):
    h = struct.unpack_from("<4s5H3I2H", raw)
    if h[0] != b"PK\x03\x04" or h[2] & 8 or h[3] != 8:
        raise ValueError("Unsupported local ZIP header")
    if raw[30:30+h[9]].decode() != name:
        raise ValueError("Wrong member name")
    start = 30+h[9]+h[10]
    if h[6] != expected["crc"] or h[7] != expected["compressed"] or h[8] != expected["bytes"]:
        raise ValueError("Local/central ZIP mismatch")
    data = zlib.decompress(raw[start:start+h[7]], -15)
    if len(data) != h[8] or zlib.crc32(data) != h[6]:
        raise ValueError("Corrupt ZIP member")
    return data


def selected_rows(raw, accessions):
    return [r for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t")
            if r["ACCESSION_NUMBER"] in accessions]


def validate_metadata(record, tables):
    if set(tables).intersection(TABLES) != set(TABLES):
        raise ValueError("Missing filing metadata table")
    sub, reg, fund = [tables[k] for k in TABLES]
    if any(row["ACCESSION_NUMBER"] != record["accession"] for row in (sub, reg, fund)):
        raise ValueError("Mixed accession metadata")
    if int(reg["CIK"]) != record["cik"] or reg["FILE_NUM"] != record["file_number"]:
        raise ValueError("Fund CIK/file identity mismatch")
    if (fund["SERIES_ID"] or None) != record["series"]:
        raise ValueError("Fund series mismatch")
    for field, key in [("REPORT_DATE", "as_of"), ("FILING_DATE", "filed")]:
        if datetime.strptime(sub[field], "%d-%b-%Y").date().isoformat() != record[key]:
            raise ValueError("Filing date mismatch")
    if sub["SUB_TYPE"] != record["filing"]:
        raise ValueError("Filing form mismatch")
    if reg["REGISTRANT_NAME"] != record["registrant_name"]:
        raise ValueError("Unreviewed registrant name")
    residual = Decimal(fund["TOTAL_ASSETS"]) - Decimal(fund["TOTAL_LIABILITIES"]) - Decimal(fund["NET_ASSETS"])
    return dict(assets=fund["TOTAL_ASSETS"], liabilities=fund["TOTAL_LIABILITIES"], nav=fund["NET_ASSETS"],
                balance_residual=str(residual), balance_within_two_cents=abs(residual) <= Decimal("0.02"),
                historical_available_at=None, status="metadata_validated_not_holdings_admission")


def compare_metadata(original, amended):
    keys = set(original) | set(amended)
    return {key: [original.get(key), amended.get(key)] for key in sorted(keys)
            if key != "ACCESSION_NUMBER" and original.get(key) != amended.get(key)}


def run(capture_notes=False):
    protocol = read(OUT / "protocol.json")
    prior = ROOT / "research/p421-quarter-20261104-v1"
    manifest = read(prior / "artifact-manifest.json")
    # Reverify the receipt chain from the frozen readiness inventory.
    readiness = ROOT / "research/p424-readiness-20261122-v1"
    readiness_protocol = read(readiness / "protocol.json")
    for name, expected in protocol["inputs"].items():
        if digest((ROOT / name).read_bytes()) != expected:
            raise ValueError("Changed study input")
    manifest_pin = readiness_protocol["input_hashes"]["research/p421-quarter-20261104-v1/artifact-manifest.json"]
    if digest((prior / "artifact-manifest.json").read_bytes()) != manifest_pin:
        raise ValueError("Changed metadata manifest")
    records, sources = {}, []
    for quarter in ["2025q4", "2026q1", "2026q2", "2026q3"]:
        index_path = prior / f"index-{quarter}.json"
        if digest(index_path.read_bytes()) != manifest[index_path.name]:
            raise ValueError("Changed metadata receipt")
        index = read(index_path)
        path = ROOT / f"var/research/p421-quarter-20261104-v1/zip-{quarter}-{index['source']['prefix']}.gz"
        raw = gzip.decompress(path.read_bytes())
        if digest(raw) != index["source"]["sha256"]:
            raise ValueError("Changed metadata prefix")
        tables = members(raw)
        if {k: digest(v) for k, v in tables.items()} != index["member_sha256"]:
            raise ValueError("Changed metadata tables")
        accessions = {r["accession"] for r in protocol["filings"] if quarter in r["releases"]}
        for table in TABLES:
            for row in selected_rows(tables[table], accessions):
                records.setdefault(row["ACCESSION_NUMBER"], {})[table] = row
        sources.append(dict(quarter=quarter, metadata=index["source"], member_sha256=index["member_sha256"]))
        if not capture_notes or quarter not in {"2025q4", "2026q3"}:
            continue
        url = index["source"]["url"]
        tail, tail_meta = range_source(f"{quarter}-zip-tail", url, "bytes=-65536")
        directory = central_directory(tail)
        name = "EXPLANATORY_NOTE.tsv"
        entry = directory[name]
        if entry["compressed"] > 1_900_000:
            raise ValueError("Notes exceed bounded acquisition")
        # The central record gives the exact compressed length; local extra fields
        # are read in the same bounded range and validated before decompression.
        raw, range_meta = range_source(f"{quarter}-notes-range", url,
                                      f"bytes={entry['offset']}-{entry['offset']+entry['compressed']+1023}")
        data = extract_member(raw, name, entry)
        for accession in accessions:
            records[accession][name] = []
        for row in selected_rows(data, accessions):
            records[row["ACCESSION_NUMBER"]][name].append(row)
        sources[-1].update(tail=tail_meta, notes_range=range_meta,
                           notes_member=dict(**entry, sha256=digest(data)))
    validated = {r["accession"]: validate_metadata(r, records[r["accession"]]) for r in protocol["filings"]}
    pairs = {}
    for symbol in ["IBB", "IWM", "SOXX"]:
        original, = [r for r in protocol["filings"] if r["symbol"] == symbol and r["filing"] == "NPORT-P"]
        amended, = [r for r in protocol["filings"] if r["symbol"] == symbol and r["filing"] == "NPORT-P/A"]
        differences = compare_metadata(records[original["accession"]]["FUND_REPORTED_INFO.tsv"],
                                       records[amended["accession"]]["FUND_REPORTED_INFO.tsv"])
        pairs[symbol] = dict(original=original["accession"], amended=amended["accession"],
                             original_filed=original["filed"], amended_filed=amended["filed"],
                             days_between_filings=(date.fromisoformat(amended["filed"])-date.fromisoformat(original["filed"])).days,
                             fund_field_differences=differences, holdings_equality="not_established",
                             security_lending_equality="not_established")
    save(OUT / "bulk-evidence.json", dict(records=records, sources=sources,
                                          scope="metadata_and_any_captured_notes_only_not_full_xml_or_holdings"))
    save(OUT / "metadata-assessment.json", dict(filings=validated, pairs=pairs,
          status="metadata_complete_full_filing_qualification_access_blocked", admitted_holdings=0,
          protocol_sha256=digest((OUT / "protocol.json").read_bytes()),
          runner_sha256=digest((ROOT / "scripts/inspect_p424_bulk_notes.py").read_bytes())))
    print("Verified filing metadata:", len(validated), "pair differences:", {k: v["fund_field_differences"] for k, v in pairs.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-notes", action="store_true", help="Explicit retry of bounded online notes capture")
    run(parser.parse_args().capture_notes)
