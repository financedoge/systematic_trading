"""Capture and inspect frozen public holdings vintages, without strategy admission."""

import argparse
import gzip
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

from systematic_trading.config import AppSettings

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/p424-filings-20261122-v1"
SOURCES = OUT / "sources"
IDENTITY_URLS = {
    "spy-sponsor-notice": "https://ir.theice.com/press/news-details/2026/NYSE-and-PDR-Services-LLC-Announce-Name-Change-for-Three-Exchange-Traded-Funds/default.aspx",
    "spy-sgx-notice": "https://links.sgx.com/FileOpen/v4%20SP500%20-%20Change%20of%20Name%20Announcement.ashx?App=Announcement&FileID=870585",
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf8")


def request_user_agent(url):
    host = urlsplit(url).hostname or ""
    # The operator authorized this contact declaration to SEC, not other hosts.
    return AppSettings().sec_user_agent if host == "sec.gov" or host.endswith(".sec.gov") else "systematic-trading/0.1"


def source(key, url):
    receipt_path, data_path = SOURCES / f"{key}.json", SOURCES / f"{key}.gz"
    if receipt_path.exists():
        receipt = read(receipt_path)
        raw = gzip.decompress(data_path.read_bytes())
        if receipt["url"] != url or digest(raw) != receipt["sha256"]:
            raise ValueError(f"Changed source: {key}")
        return raw, receipt
    SOURCES.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC).isoformat()
    time.sleep(0.25)
    with requests.get(url, headers={"User-Agent": request_user_agent(url)},
                      timeout=(15, 40), stream=True) as response:
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > 20_000_000:
                raise ValueError("Frozen response size exceeded")
            chunks.append(chunk)
        raw = b"".join(chunks)
        receipt = dict(url=url, requested_at=started, retrieved_at=datetime.now(UTC).isoformat(),
                       status=response.status_code, bytes=len(raw), sha256=digest(raw),
                       content_type=response.headers.get("Content-Type"),
                       content_encoding=response.headers.get("Content-Encoding"),
                       byte_basis="decoded HTTP entity body")
        if response.status_code != 200:
            suffix = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            (SOURCES / f"{key}-failed-{suffix}.gz").write_bytes(gzip.compress(raw, mtime=0))
            save(SOURCES / f"{key}-failed-{suffix}.json", receipt)
            response.raise_for_status()
        data_path.write_bytes(gzip.compress(raw, mtime=0))
        save(receipt_path, receipt)
    return raw, receipt


def feed_line(raw, record):
    lines = [line for line in raw.decode("latin1").splitlines()
             if line.endswith("/" + record["accession"] + ".txt")]
    if len(lines) != 1:
        raise ValueError("Accession missing or duplicated in public feed")
    fields = lines[0].split("|")
    if fields[0] != str(record["cik"]) or fields[2:4] != [record["filing"], record["filed"].replace("-", "")]:
        raise ValueError("Public-feed identity/form/date mismatch")
    return lines[0]


def capture():
    if (OUT / "artifact-manifest.json").exists():
        raise FileExistsError("Sealed evidence; use a new output revision")
    protocol = read(OUT / "protocol.json")
    for name, expected in protocol["inputs"].items():
        if digest((ROOT / name).read_bytes()) != expected:
            raise ValueError(f"Changed frozen input: {name}")
    failures = []
    for record in protocol["filings"]:
        accession, day = record["accession"], record["filed"]
        base = f"https://www.sec.gov/Archives/edgar/data/{record['cik']}/{accession.replace('-', '')}/"
        q = (int(day[5:7])-1)//3+1
        urls = {
            "xml": base + "primary_doc.xml",
            "index": base + accession + "-index.htm",
            "daily": f"https://www.sec.gov/Archives/edgar/daily-index/{day[:4]}/QTR{q}/master.{day.replace('-', '')}.idx",
        }
        receipts, bodies = {}, {}
        for kind, url in urls.items():
            key = "daily-" + day if kind == "daily" else accession + "-" + kind
            try:
                bodies[kind], receipts[kind] = source(key, url)
            except (requests.RequestException, ValueError) as exc:
                failures.append(dict(accession=accession, kind=kind, url=url, error=str(exc)))
                print(record["symbol"], accession, kind, type(exc).__name__, flush=True)
        if set(bodies) == set(urls):
            line = feed_line(bodies["daily"], record)
            accepted = re.search(rb"Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", bodies["index"])
            if not accepted:
                raise ValueError("Missing original EDGAR acceptance timestamp")
            save(OUT / "filings" / f"{accession}.json", {
                **record, "sources": receipts, "accepted_new_york": accepted[1].decode(),
                "dissemination_row": line, "exact_intraday_dissemination": None,
                "historical_available_at": None})
            print(record["symbol"], accession, "captured", flush=True)
    for key, url in IDENTITY_URLS.items():
        try:
            source(key, url)
            print(key, "captured", flush=True)
        except requests.RequestException as exc:
            failures.append(dict(kind=key, url=url, error=str(exc)))
    save(OUT / "capture-status.json", dict(failures=failures, complete=not failures,
                                           protocol_sha256=digest((OUT / "protocol.json").read_bytes())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["capture"])
    parser.add_argument("--output", type=Path, default=OUT, help="Unsealed revision with its own frozen protocol")
    args = parser.parse_args()
    OUT = args.output.resolve()
    SOURCES = OUT / "sources"
    capture()
