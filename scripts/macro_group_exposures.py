"""Qualified point-in-time economic group assignment; no prices or portfolio fit.

A row is a declared normalized economic-risk assignment, not ownership or a
claim that groups have independent return factors. Static mandates retain the
current-cohort taxonomy limitation. Dated mixed-fund facts require public filing
evidence and use only strictly later US-close dates.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import UTC, datetime
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
import re
import warnings
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research/macro-budget-duration-20261202-v1"
GROUPS = ("rate", "credit", "equity", "precious_metals_inflation_linked",
          "industrial_commodities", "energy_commodities", "food_commodities")
DEFAULT_PUBLICATION = ROOT / "var/published/macro-group-exposures-v1/batch-20261202"
NPORT = "{http://www.sec.gov/edgar/nport}"
MAX_AGE_DAYS = 180
MAX_PUBLIC_AGE_DAYS = 120


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")


def verify_reference(ref):
    body, receipt = ROOT/ref["body"], ROOT/ref["receipt"]
    if digest(body.read_bytes()) != ref["body_sha256"] or digest(receipt.read_bytes()) != ref["receipt_sha256"]:
        raise ValueError("Changed captured source or receipt")
    raw = gzip.decompress(body.read_bytes())
    if digest(raw) != ref["metadata"]["sha256"]:
        raise ValueError("Changed decoded source")
    return raw


def commodity_group(name):
    value = name.lower()
    tests = {
        "precious_metals_inflation_linked": ("gold", "silver", "platinum"),
        "industrial_commodities": ("aluminum", "aluminium", "zinc", "copper", "lead", "nickel", "cotton"),
        "energy_commodities": ("crude", "gasoil", "gas oil", "sulphur", "sulfur", "ulsd", "heating oil", "gasoline", "natural gas"),
        "food_commodities": ("corn", "soybean", "wheat", "sugar", "cocoa", "coffee", "cattle", "hogs"),
    }
    matches = [group for group, words in tests.items() if any(w in value for w in words)]
    if len(matches) != 1:
        raise ValueError("Unknown or ambiguous commodity: "+name)
    return matches[0]


def expanded_cells(row):
    out = []
    for c in row.find_all(["td", "th"], recursive=False):
        out.extend([" ".join(c.get_text(" ", strip=True).split())]*int(c.get("colspan", 1)))
    return out


def numeric_values(cells):
    return [float(v.replace(",", "")) for v in cells if re.fullmatch(r"-?[0-9][0-9,]*(?:\.[0-9]+)?", v)]


def schedule_date(table):
    prior = " ".join(reversed([str(s).strip() for s in table.find_all_previous(string=True) if str(s).strip()]))
    prior = " ".join(prior.split())
    matches = list(re.finditer(r"Schedules? of Investments.{0,60}?([A-Z][a-z]+ \d{1,2}, \d{4})", prior, re.I))
    if not matches:
        raise ValueError("No dated investment-schedule heading")
    return datetime.strptime(matches[-1][1], "%B %d, %Y").date().isoformat()


def parse_commodity(raw, record):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(raw, "lxml")
    tables = soup.find_all("table")
    candidates = [t for t in tables if "Open Commodity Futures Contracts" in t.get_text(" ", strip=True)
                  and "Notional Value" in t.get_text(" ", strip=True)]
    dated = [(t, schedule_date(t)) for t in candidates]
    current = [t for t, day in dated if day == record["as_of"]]
    if len(current) != 1:
        raise ValueError("Require one futures schedule matching report as-of; found "+str(len(current)))
    table = current[0]
    header = next(expanded_cells(r) for r in table.find_all("tr") if "Notional Value" in r.get_text(" ", strip=True))
    indices = [i for i, v in enumerate(header) if v == "Notional Value"]
    if not indices:
        raise ValueError("Missing explicit notional column")
    contracts, skipped = [], []
    for r in table.find_all("tr"):
        cells = expanded_cells(r)
        if not cells or not cells[0] or cells[0].startswith(("Open Commodity", "Long Futures", "Total Commodity")):
            continue
        if "Short Futures" in " ".join(cells):
            raise ValueError("Short futures require separate signed-exposure policy")
        if not any(re.search(r"\b20\d\d\b", v) for v in cells):
            skipped.append(cells)
            continue
        numbers = numeric_values([cells[i] for i in indices])
        if len(numbers) != 1 or numbers[0] <= 0:
            raise ValueError("Require one positive long notional for "+cells[0])
        contracts.append(dict(name=cells[0], group=commodity_group(cells[0]), notional_usd=numbers[0],
                              raw_cells=cells))
    if not contracts or skipped:
        raise ValueError("Unparsed futures row: "+repr(skipped))
    nav, balance = None, []
    for t in tables:
        rows = [expanded_cells(r) for r in t.find_all("tr")]
        navrows = [r for r in rows if r and r[0].lower().replace("’", "'") == "total shareholders' equity"]
        if navrows and "Total assets" in t.get_text(" ", strip=True):
            if nav is not None:
                raise ValueError("Multiple balance sheets")
            nums = numeric_values(navrows[0][1:])
            if not nums or nums[0] <= 0:
                raise ValueError("Missing positive fund NAV")
            nav = nums[0]
            for r in rows:
                vals = numeric_values(r[1:])
                if r and r[0] and vals:
                    balance.append(dict(label=r[0], current_value=vals[0], cells=r))
    if nav is None:
        raise ValueError("No current shareholder NAV")
    totals = defaultdict(float)
    for c in contracts:
        totals[c["group"]] += c["notional_usd"]
    gross = sum(totals.values())
    by_label = {r["label"].lower():r["current_value"] for r in balance}
    assets, liabilities = by_label.get("total assets"), by_label.get("total liabilities")
    if assets is None or liabilities is None or abs(assets-liabilities-nav)>1.5:
        raise ValueError("Commodity balance-sheet accounting does not reconcile to dollar rounding")
    return dict(symbol=record["symbol"], as_of=record["as_of"], accession=record["accession"],
        ready=True, basis="positive long futures notional normalized across complete classified schedule",
        fractions={g:totals[g]/gross for g in GROUPS}, group_exposure_usd=dict(totals),
        nav_usd=nav, classified_exposure_usd=gross, gross_notional_to_nav=gross/nav,
        unknown_exposure_usd=0., collateral_allocated_as_rate=False,
        collateral_balance_sheet=balance, contracts=contracts,
        available_schedule_dates=[day for _,day in dated],
        caveats=["Futures collateral/cash yield is retained separately, not an extra rate budget.",
                 "Cotton is industrial fiber; food includes food/feed/livestock.",
                 "Notional-normalized fractions are economic assignments, not cash ownership or volatility shares."])


def classify_nport_position(asset, issuer, description="", fixed_rate_debt=False):
    if asset == "STIV":
        return "excluded_cash_collateral"
    if asset == "SN" and issuer == "CORP" and fixed_rate_debt:
        return "credit"
    if asset not in ("DBT", "ABS-MBS", "ABS-O"):
        return "unclassified"
    if issuer in ("UST", "USGA", "USGSE"):
        return "rate"
    if issuer in ("CORP", "MUN", "NUSS") or (issuer == "OTHER" and (description.lower().strip() == "corporate" or (asset == "DBT" and description.lower().strip() == "reit"))):
        return "credit"
    return "unclassified"


def parse_agg(raw, record):
    tree = ET.fromstring(raw)
    info = tree.find(".//"+NPORT+"genInfo")
    fund = tree.find(".//"+NPORT+"fundInfo")
    if (info.findtext(NPORT+"seriesId") != "S000004362" or
        int(info.findtext(NPORT+"regCik")) != record["cik"] or
        info.findtext(NPORT+"repPdDate") != record["as_of"]):
        raise ValueError("AGG filing identity/date mismatch")
    nav = float(fund.findtext(NPORT+"netAssets"))
    assets, liabilities = float(fund.findtext(NPORT+"totAssets")), float(fund.findtext(NPORT+"totLiabs"))
    if nav != float(record["nav"]) or abs(assets-liabilities-nav) > .015:
        raise ValueError("AGG NAV/accounting mismatch")
    positions = tree.findall(".//"+NPORT+"invstOrSec")
    vals = defaultdict(float)
    categories = defaultdict(lambda: dict(count=0, value_usd=0.))
    unresolved, short_rows, excluded, structured_notes = [], [], [], []
    for p in positions:
        def val(name):
            return p.findtext(NPORT+name)
        conditional = p.find(NPORT+"issuerConditional")
        issuer = val("issuerCat")
        desc = ""
        if conditional is not None:
            issuer, desc = conditional.get("issuerCat"), conditional.get("desc", "")
        amount = float(val("valUSD"))
        debt = p.find(NPORT+"debtSec")
        fixed_debt = bool(debt is not None and debt.findtext(NPORT+"couponKind") == "Fixed"
                          and debt.findtext(NPORT+"maturityDt")
                          and debt.findtext(NPORT+"annualizedRt") is not None
                          and np.isfinite(float(debt.findtext(NPORT+"annualizedRt"))))
        group = classify_nport_position(val("assetCat"), issuer, desc, fixed_debt)
        collateral = any(p.findtext(NPORT+"securityLending/"+NPORT+key) == "Y"
                         for key in ("isCashCollateral", "isNonCashCollateral"))
        if collateral:
            group = "excluded_cash_collateral"
        key = "/".join([val("assetCat") or "", issuer or "", desc, group])
        categories[key]["count"] += 1
        categories[key]["value_usd"] += amount
        row = dict(name=val("name"), title=val("title"), cusip=val("cusip"), asset=val("assetCat"),
                   issuer=issuer, description=desc, value_usd=amount,
                   payoff=val("payoffProfile"), classification=group)
        if val("assetCat") == "SN":
            structured_notes.append(dict(**row, debt_terms_xml=ET.tostring(debt,encoding="unicode") if debt is not None else None,
                fixed_rate_debt=fixed_debt, residual="Structured-payoff/embedded-option residual remains; no unobserved underlying inferred"))
        if amount < 0 or val("payoffProfile") not in ("Long", None):
            short_rows.append(row)
        if group == "unclassified":
            unresolved.append(row)
        elif group == "excluded_cash_collateral":
            excluded.append(row)
        vals[group] += amount
    gross = vals["rate"]+vals["credit"]
    # Exact recorded cents: an unknown positive amount greater than zero cannot
    # be rounded silently into another bucket. Zero-valued rows are retained.
    unknown_abs = sum(abs(r["value_usd"]) for r in unresolved)
    ready = bool(gross > 0 and all(abs(r["value_usd"]) <= 0.005 for r in unresolved) and not short_rows)
    return dict(symbol="AGG", as_of=record["as_of"], accession=record["accession"], ready=ready,
        basis="classified positive debt market value, excluding STIV cash/collateral, normalized as economic assignment",
        fractions={g:vals[g]/gross if ready and g in ("rate", "credit") else 0. for g in GROUPS},
        group_exposure_usd={g:vals[g] for g in GROUPS}, classified_exposure_usd=gross,
        total_holdings_value_usd=sum(vals.values()), nav_usd=nav,
        total_assets_usd=assets, total_liabilities_usd=liabilities,
        unreported_cash_usd=float(fund.findtext(NPORT+"cshNotRptdInCorD") or "0"),
        unknown_rounding_tolerance_per_position_usd=.005,
        excluded_cash_collateral_usd=vals["excluded_cash_collateral"],
        unknown_exposure_usd=unknown_abs, unresolved=unresolved, short_rows=short_rows,
        excluded_positions=excluded, structured_notes=structured_notes, categories=dict(categories), holdings_count=len(positions),
        caveats=["UST/USGA/USGSE map to rate; corporate/nonagency ABS/MUN/NUSS to credit by declared policy.",
                 "NUSS includes foreign sovereign and supranational spread exposure; this is a conservative budget convention.",
                 "Agency MBS retains option/prepayment/spread residual; debt categories still overlap rate sensitivity.",
                 "Holdings may exceed NAV due to liabilities/collateral; normalized fractions are not cash ownership."])


def verify_publication(publication_path=DEFAULT_PUBLICATION):
    path = Path(publication_path).resolve()
    if path.is_file():
        path = path.parent
    manifest = read(path/"manifest.json")
    if manifest["status"] != "published" or manifest["groups"] != list(GROUPS):
        raise ValueError("Invalid exposure publication")
    for name, sha in manifest["files"].items():
        if digest((path/name).read_bytes()) != sha:
            raise ValueError("Exposure publication hash mismatch: "+name)
    return dict(path=str(path), batch=manifest["batch"], manifest_sha256=digest((path/"manifest.json").read_bytes()),
                files=manifest["files"], groups=manifest["groups"], rows=manifest["rows"])


@lru_cache(maxsize=4)
def _load_publication(publication_path):
    receipt = verify_publication(publication_path)
    path = Path(receipt["path"])
    data = read(path/"observations.json")
    index = defaultdict(list)
    for row in data["dated"]:
        index[row["symbol"]].append(row)
    for rows in index.values():
        rows.sort(key=lambda r:(r["public_date"], r["as_of"], r.get("accepted_new_york", ""), r["accession"]))
    return data, index, receipt


def resolve_exposures(symbols, decision_at, publication_path=DEFAULT_PUBLICATION):
    data, index, receipt = _load_publication(str(Path(publication_path).resolve()))
    dt = datetime.fromisoformat(str(decision_at).replace("Z", "+00:00")) if not isinstance(decision_at, datetime) else decision_at
    if dt.tzinfo is None:
        raise ValueError("Exposure decision must be a timezone-aware close timestamp")
    day = dt.astimezone(ZoneInfo("America/New_York")).date()
    A, ready, provenance = np.zeros((len(symbols), len(GROUPS))), np.zeros(len(symbols), dtype=bool), []
    for i, symbol in enumerate(symbols):
        row = data["static"].get(symbol)
        reason = "static mandate policy" if row else "no historically public dated mapping"
        if row is None:
            eligible = [r for r in index.get(symbol, []) if r["public_date"] < day.isoformat()]
            # A late amendment to an older report must not displace a newer as-of.
            row = max(eligible, key=lambda r:(r["as_of"], r["public_date"], r.get("accepted_new_york", ""), r["accession"])) if eligible else None
            if row:
                age = (day-datetime.fromisoformat(row["as_of"]).date()).days
                public_age = (day-datetime.fromisoformat(row["public_date"]).date()).days
                stale = age > data["maximum_as_of_age_days"] or public_age > data["maximum_public_age_days"]
                reason = "stale dated mapping" if stale else "dated mapping"
                if stale:
                    row = dict(row, ready=False)
        if row and row["ready"]:
            values = np.array([row["fractions"].get(g, 0.) for g in GROUPS])
            if not np.isfinite(values).all() or np.min(values)<0 or abs(values.sum()-1)>1e-12:
                raise ValueError("Invalid qualified group assignment")
            A[i], ready[i] = values, True
        elif row and reason == "dated mapping":
            reason = "latest dated mapping failed source classification"
        provenance.append(dict(symbol=symbol, ready=bool(ready[i]), reason=reason,
            accession=row.get("accession") if row else None, as_of=row.get("as_of") if row else None,
            public_date=row.get("public_date") if row else None,
            observation_sha256=row.get("observation_sha256") if row else None,
            batch=receipt["batch"]))
    return A, ready, provenance


def qualify(publication_path=DEFAULT_PUBLICATION, publish=True):
    """Offline source qualification followed by one immutable local publication."""
    destination = Path(publication_path)
    if destination.exists():
        raise FileExistsError("Never overwrite an existing qualified batch")
    proposal_path = OUT/"mapping-proposal.json"
    proposal = read(proposal_path)
    commodity_inventory_path = OUT/"commodity-source-inventory.json"
    commodity_inventory = read(commodity_inventory_path)
    duration_inventory_path = ROOT/"research/macro-duration-feasibility-20261202-v1/inventory.json"
    duration_inventory = read(duration_inventory_path)
    records = [row for group in commodity_inventory["records"].values() for row in group]
    records += [row for row in duration_inventory["records"] if row["symbol"] == "AGG"]
    # Current-quarter verified capture can precede the SEC bulk quarterly index.
    for path in (ROOT/"research/macro-duration-feasibility-20261202-v1/filings").glob("*.json"):
        r = read(path)["record"]
        if r["symbol"] == "AGG" and not any(x["accession"] == r["accession"] for x in records):
            records.append(r)
    audits, compact, source_files = [], [], {}
    for row in sorted(records, key=lambda x:(x["symbol"], x["as_of"], x["filed"], x["accession"])):
        folder = OUT/"commodity-filings" if row["symbol"] != "AGG" else ROOT/"research/macro-duration-feasibility-20261202-v1/filings"
        path = folder/(row["accession"]+".json")
        evidence = None
        try:
            evidence = read(path)
            source_files[str(path.relative_to(ROOT))] = digest(path.read_bytes())
            if any(evidence["record"][k] != row[k] for k in ("symbol", "as_of", "accession", "filed", "cik")):
                raise ValueError("Inventory/captured identity mismatch")
            bodies = {kind:verify_reference(ref) for kind,ref in evidence["references"].items()}
            result = parse_agg(bodies["xml"], row) if row["symbol"] == "AGG" else parse_commodity(bodies["document"], row)
            result["references"] = evidence["references"]
            result["public_date"] = evidence["public_date"]
            result["accepted_new_york"] = evidence["accepted_new_york"]
            result["source_status"] = "identity/publication/hash/arithmetic/classification qualified" if result["ready"] else "captured but unsupported exposure"
        except Exception as exc:
            result = dict(symbol=row["symbol"], as_of=row["as_of"], accession=row["accession"],
                ready=False, public_date=row["filed"], fractions={g:0. for g in GROUPS},
                failure=type(exc).__name()+": "+str(exc),
                source_status="Known filing blocks fallback; source could not be qualified",
                accepted_new_york=evidence.get("accepted_new_york", "") if evidence else "",
                references=evidence.get("references") if evidence else None)
        result["captured_at"] = max((x["metadata"]["retrieved_at"] for x in (result.get("references") or {}).values()), default=None)
        result["observation_sha256"] = digest(json.dumps(result,sort_keys=True,allow_nan=False).encode())
        audits.append(result)
        compact.append({key:result[key] for key in ("symbol", "as_of", "accession", "public_date", "accepted_new_york", "ready", "fractions", "observation_sha256")})
        print(row["symbol"], row["as_of"], result["ready"], result.get("failure", ""), flush=True)
    static = {}
    for symbol, row in proposal["symbols"].items():
        if row["static_budget_fractions"] is not None:
            static[symbol] = dict(ready=True, fractions=row["static_budget_fractions"],
                mapping_kind=row["mapping_kind"], role=row.get("portfolio_role"),
                basis="Fixed ex-ante mandate taxonomy over current governed cohort; not historically reconstructed holdings")
    data = dict(schema_version="macro-economic-group-observations-v1", groups=list(GROUPS),
        maximum_as_of_age_days=MAX_AGE_DAYS, maximum_public_age_days=MAX_PUBLIC_AGE_DAYS,
        availability="Public filing date strictly before decision US-close date; latest report then latest revision; unready latest blocks fallback",
        static=static, dated=compact)
    # Validate fractions before publication. No failed row is silently discarded.
    for row in list(static.values())+compact:
        fractions = np.array([row["fractions"].get(g,0.) for g in GROUPS])
        if not np.isfinite(fractions).all() or (fractions<0).any() or (row["ready"] and abs(fractions.sum()-1)>1e-12):
            raise ValueError("Invalid qualified assignment")
    counts = {symbol:dict(total=sum(r["symbol"]==symbol for r in compact), ready=sum(r["symbol"]==symbol and r["ready"] for r in compact)) for symbol in ("AGG", "DBC", "DBA")}
    receipt = dict(qualified_at=datetime.now(UTC).isoformat(), source_files=source_files,
        inventory_hashes={str(p.relative_to(ROOT)):digest(p.read_bytes()) for p in (proposal_path, commodity_inventory_path, duration_inventory_path)},
        counts=counts,
        structured_note_observations=[dict(symbol=r["symbol"], as_of=r["as_of"], accession=r["accession"],
            positions=r["structured_notes"]) for r in audits if r.get("structured_notes")],
        unknown_policy="Unknown absolute exposure <= $0.005 per position only for recorded rounding; larger values fail readiness; preserve amounts",
        classification_policy="UST/USGA/USGSE rate; CORP/MUN/NUSS and explicit corporate or DBT REIT conditional issuers credit; SN/CORP only with explicit fixed-rate debtSec terms is broad credit with structured-payoff residual; STIV and flagged lending collateral excluded",
        notes=["Immutable local research publication; source archives are not direct research inputs.",
               "Current-cohort static mandate classification retains survivorship/taxonomy limitations.",
               "AGG normalizes debt market value; DBC/DBA normalize long futures notional. These are economic budget assignments, not raw capital weights.",
               "Commodity cash/Treasury collateral remains in source ledger and is not assigned a second rate budget.",
               "Historical public dates use SEC evidence; actual capture occurred in December 2026.",
               "Government agency MBS and TIP retain option/real-rate/inflation and spread residuals; credit retains rate risk."],
        portfolio_fitted=False)
    if not publish:
        write(OUT/"group-exposure-prequalification.json", dict(counts=counts,
            failures=[{k:r.get(k) for k in ("symbol", "as_of", "accession", "failure", "unknown_exposure_usd", "unresolved", "short_rows")} for r in audits if not r["ready"]],
            audited_at=datetime.now(UTC).isoformat(), portfolio_fitted=False))
        return counts
    destination.mkdir(parents=True)
    write(destination/"observations.json", data)
    (destination/"audit.json.gz").write_bytes(gzip.compress(json.dumps(audits,sort_keys=True,allow_nan=False).encode(),mtime=0))
    write(destination/"qualification.json", receipt)
    manifest = dict(schema_version="qualified-local-publication-v1", status="published", batch=destination.name,
        published_at=datetime.now(UTC).isoformat(), groups=list(GROUPS), rows=len(compact),
        static_symbols=len(static), full_pool_symbols=len(proposal["symbols"]),
        counts=counts, files={p.name:digest(p.read_bytes()) for p in destination.iterdir() if p.is_file()},
        code={str(Path(__file__).relative_to(ROOT)):digest(Path(__file__).read_bytes())})
    write(destination/"manifest.json", manifest)
    verify_publication(destination)
    write(OUT/"group-exposure-publication.json", dict(**verify_publication(destination), counts=counts, qualified_at=receipt["qualified_at"]))
    return manifest


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["qualify", "audit", "verify"])
    parser.add_argument("--publication", type=Path, default=DEFAULT_PUBLICATION)
    args = parser.parse_args()
    print(json.dumps(qualify(args.publication, publish=args.stage == "qualify") if args.stage != "verify" else verify_publication(args.publication), indent=2))
