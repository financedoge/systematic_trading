from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from systematic_trading.lean.contracts import sha256
from systematic_trading.recorders import research_etfs as recorder
from systematic_trading.research import governed_refresh as producer
from systematic_trading.research.governed_inputs import GovernedInputs
from test_governed_refresh import governed  # noqa: F401


@pytest.fixture
def setup(governed):
    settings, analytics, fetch, written = governed
    fund = dict(symbol="BIL", name="BIL Example ETF", isin="TESTID", inception="2026-01-02", required_start="2026-01-02",
                purpose="test admission", issuer_url="https://issuer.example/BIL", issuer_required_text=["TESTID", "BIL"])
    path = settings.data_dir / "research-recorders.json"
    producer._write(path.parent, path.name, dict(enabled=True, funds=[fund]))
    settings = settings.model_copy(update=dict(research_etf_recorder_config_path=path, governed_refresh_enabled=True))
    return settings, analytics, fetch, written


def run(setup, **kwargs):
    settings, analytics, fetch, _ = setup
    return recorder.refresh_research_etfs(settings, analytics, fetch=fetch, issuer_fetch=lambda u:b"<p>BIL TESTID</p>",
                                         now=datetime(2026,8,4,22,tzinfo=UTC), **kwargs)


def test_admission_publishes_and_repeated_capture_is_noop(setup):
    settings, analytics, _, written = setup
    assert run(setup)
    p = analytics.latest("governance/catalog")
    reader = GovernedInputs(Path(json.loads(p["provenance"])["root"]), p["version"])
    assert reader.rows("BIL", "2026-01-02", "2026-08-04")[-1]["trade_date"] == "2026-08-04"
    assert reader.rows("X", "2026-01-02", "2026-08-04")[-1]["trade_date"] < "2026-08-04"
    assert recorder.recorder_status(settings)["funds"][0]["status"] == "published"
    assert any(d["point_key"] == "issuer_reference" for d in analytics.docs["governance-batch/"+p["version"]+"/BIL"])
    assert len(written) == 2
    assert not run(setup)


def test_active_refresh_preserves_new_research_series_and_source_hashes(setup):
    settings, analytics, fetch, _ = setup
    run(setup)
    first = analytics.latest("governance/catalog")
    reader = GovernedInputs(Path(json.loads(first["provenance"])["root"]), first["version"])
    expected = reader.rows("BIL", "2026-01-02", "2026-08-04")
    assert producer.refresh_governed_etfs(settings, analytics, fetch=fetch, now=datetime(2026,8,4,22,tzinfo=UTC))
    p = analytics.latest("governance/catalog")
    after = GovernedInputs(Path(json.loads(p["provenance"])["root"]), p["version"])
    assert after.rows("BIL", "2026-01-02", "2026-08-04") == expected
    assert after.parent.parent is None
    assert after.audit("BIL")["research_recorder"]["isin"] == "TESTID"
    assert next(json.loads(r["payload"]) for r in analytics.rows["governance/catalog"] if r["entity"]=="BIL")["storage_batch"] == first["version"]


def test_active_refresh_revalidates_and_preserves_shared_fund_admission(setup, monkeypatch):
    settings, analytics, fetch, _ = setup
    run(setup)
    first = analytics.latest("governance/catalog")
    reader = GovernedInputs(Path(json.loads(first["provenance"])["root"]), first["version"])
    admission = reader.audit("BIL")["research_recorder"]
    monkeypatch.setattr(producer, "instruments_for_definition", lambda _: {"BIL": None, "X": None})
    assert producer.refresh_governed_etfs(settings, analytics, fetch=fetch, now=datetime(2026,8,4,22,tzinfo=UTC))
    p = analytics.latest("governance/catalog")
    after = GovernedInputs(Path(json.loads(p["provenance"])["root"]), p["version"])
    assert after.audit("BIL")["research_recorder"] == admission
    old_rows = reader.rows("BIL", "2026-01-02", "2026-08-04")
    new_rows = after.rows("BIL", "2026-01-02", "2026-08-04")
    assert [{k:v for k,v in r.items() if k != "source_id"} for r in new_rows] == [
        {k:v for k,v in r.items() if k != "source_id"} for r in old_rows]
    assert new_rows[0]["source_id"] != old_rows[0]["source_id"]


def test_active_refresh_cannot_carry_admission_over_changed_listing(setup, monkeypatch):
    settings, analytics, fetch, _ = setup
    run(setup)
    before = analytics.latest("governance/catalog")
    monkeypatch.setattr(producer, "instruments_for_definition", lambda _: {"BIL": None, "X": None})
    def bad(symbol, now):
        obj = json.loads(fetch(symbol, now))
        if symbol == "BIL":
            obj["chart"]["result"][0]["meta"]["firstTradeDate"] -= 86400 * 30
        return json.dumps(obj).encode()
    with pytest.raises(ValueError, match="listing boundary"):
        producer.refresh_governed_etfs(settings, analytics, fetch=bad, now=datetime(2026,8,4,22,tzinfo=UTC))
    assert analytics.latest("governance/catalog") == before


def test_current_prices_and_local_success_do_not_hide_missing_published_admission(setup, monkeypatch):
    settings, analytics, fetch, _ = setup
    run(setup)
    original = GovernedInputs.audit
    def missing(self, symbol):
        audit = dict(original(self, symbol))
        audit.pop("research_recorder", None)
        return audit
    monkeypatch.setattr(GovernedInputs, "audit", missing)
    seen = []
    def issuer(url):
        seen.append(url)
        return b"BIL TESTID"
    assert recorder.refresh_research_etfs(settings, analytics, fetch=fetch, issuer_fetch=issuer,
        now=datetime(2026,8,4,22,6,tzinfo=UTC))
    assert len(seen) == 1


def test_issuer_failure_is_visible_and_does_not_commit(setup):
    settings, analytics, fetch, written = setup
    before = analytics.latest("governance/catalog")
    now = datetime(2026,8,4,22,tzinfo=UTC)
    with pytest.raises(ValueError, match="Issuer reference"):
        recorder.refresh_research_etfs(settings, analytics, fetch=fetch, issuer_fetch=lambda u:b"blocked", now=now)
    assert analytics.latest("governance/catalog") == before and not written
    status = recorder.recorder_status(settings)["funds"][0]
    assert status["status"] == "quarantined"
    assert (Path(status["evidence_root"])/"issuer/BIL.html").read_bytes() == b"blocked"
    with pytest.raises(ValueError, match="Issuer reference"):
        run(setup)
    assert recorder.refresh_research_etfs(settings, analytics, fetch=fetch, issuer_fetch=lambda u:b"BIL TESTID",
                                          now=now+timedelta(seconds=301))


@pytest.mark.parametrize("mutation", ["currency", "name", "gap", "factor", "listing"])
def test_unsupported_sources_remain_quarantined(setup, mutation):
    settings, analytics, fetch, _ = setup
    before = analytics.latest("governance/catalog")
    def bad(symbol, now):
        obj = json.loads(fetch(symbol, now));r = obj["chart"]["result"][0]
        if mutation == "currency": r["meta"]["currency"] = "EUR"
        if mutation == "name": r["meta"]["longName"] = "Unrelated Gold Securities"
        if mutation == "gap": r["indicators"]["quote"][0]["close"][70] = None
        if mutation == "factor": r["indicators"]["adjclose"][0]["adjclose"][70] *= .9
        if mutation == "listing": r["meta"]["firstTradeDate"] -= 86400 * 30
        return json.dumps(obj).encode()
    with pytest.raises(ValueError):
        recorder.refresh_research_etfs(settings, analytics, fetch=bad, issuer_fetch=lambda u:b"BIL TESTID",
                                      now=datetime(2026,8,4,22,tzinfo=UTC))
    assert analytics.latest("governance/catalog") == before
    assert recorder.recorder_status(settings)["funds"][0]["status"] == "quarantined"


def test_status_endpoint_reads_local_recorder_without_acquisition(setup):
    from systematic_trading.web.governed_data import recorders
    settings, _, _, _ = setup
    assert recorders(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings))))["funds"][0]["status"] == "pending"


def test_carry_forward_hash_failure_stops_publication(setup):
    _, analytics, _, _ = setup
    run(setup)
    p = analytics.latest("governance/catalog")
    root = Path(json.loads(p["provenance"])["root"])
    r = GovernedInputs(root, p["version"])
    (root/"bars/BIL.jsonl.gz").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed or unmanifested"):
        producer.inherit_series(r, root.parent/"bad-copy", [dict(symbol="BIL")])
    assert sha256(root/"manifest.json") == p["version"]


def test_explicit_issuer_listing_date_rejects_later_provider_boundary(setup):
    settings, analytics, _, written = setup
    path = settings.research_etf_recorder_config_path
    config = json.loads(path.read_text(encoding="utf8"))
    # Both dates satisfy the old inception/required-start bounds, but the
    # independently captured issuer listing date must still agree exactly.
    config["funds"][0].update(inception="2025-12-01", listing_date="2025-12-31")
    producer._write(path.parent, path.name, config)
    before = analytics.latest("governance/catalog")
    with pytest.raises(ValueError, match="listing date disagreement"):
        run(setup)
    assert analytics.latest("governance/catalog") == before and not written
    assert recorder.recorder_status(settings)["funds"][0]["status"] == "quarantined"


def test_explicit_issuer_listing_date_can_be_published(setup):
    settings, _, _, _ = setup
    path = settings.research_etf_recorder_config_path
    config = json.loads(path.read_text(encoding="utf8"))
    config["funds"][0]["listing_date"] = "2026-01-02"
    producer._write(path.parent, path.name, config)
    assert run(setup)


def test_explicit_admission_hold_preserves_evidence_and_other_funds_progress(setup):
    settings, _, fetch, _ = setup
    path = settings.research_etf_recorder_config_path
    config = json.loads(path.read_text(encoding="utf8"))
    config["funds"].append(dict(config["funds"][0], symbol="XOP", admission_hold="Unresolved listing boundary"))
    producer._write(path.parent, path.name, config)
    state = settings.data_dir / "governance/research-recorder-state.json"
    producer._write(state.parent, state.name, {"XOP": {"evidence_root": "immutable-failed-attempt"}})
    seen = []
    def checked_fetch(symbol, now):
        seen.append(symbol)
        assert symbol != "XOP"
        return fetch(symbol, now)
    assert recorder.refresh_research_etfs(settings, setup[1], fetch=checked_fetch,
        issuer_fetch=lambda u:b"BIL TESTID", now=datetime(2026,8,4,22,tzinfo=UTC))
    assert seen == ["BIL"]
    held = recorder.recorder_status(settings)["funds"][1]
    assert held["status"] == "quarantined" and held["admission_held"]
    assert held["evidence_root"] == "immutable-failed-attempt"


def test_code_level_admission_hold_survives_configuration_removal(setup):
    """A recorded hold is enforced in code; deleting the config key cannot release it."""
    from systematic_trading.research.etf_admission import ADMISSION_HOLDS, admission_hold
    assert "XOP" in ADMISSION_HOLDS
    assert admission_hold("XOP") == ADMISSION_HOLDS["XOP"]["reason"]
    assert admission_hold("XOP", "configured reason") == ADMISSION_HOLDS["XOP"]["reason"]
    assert admission_hold("BIL", "configured reason") == "configured reason"
    assert admission_hold("BIL") is None


def test_configuration_only_admission_hold_still_quarantines(setup):
    """A configuration hold with no code entry keeps its earlier behaviour."""
    settings, analytics, fetch, _ = setup
    path = settings.research_etf_recorder_config_path
    config = json.loads(path.read_text(encoding="utf8"))
    config["funds"].append(dict(config["funds"][0], symbol="XLE", admission_hold="Unresolved evidence"))
    producer._write(path.parent, path.name, config)
    seen = []
    def checked_fetch(symbol, now):
        seen.append(symbol)
        return fetch(symbol, now)
    assert recorder.refresh_research_etfs(settings, analytics, fetch=checked_fetch,
        issuer_fetch=lambda u: b"BIL TESTID", now=datetime(2026, 8, 4, 22, tzinfo=UTC))
    assert seen == ["BIL"]
    held = recorder.recorder_status(settings)["funds"][1]
    assert held["status"] == "quarantined" and held["admission_held"]
    assert held["message"] == "Unresolved evidence"


def test_recorder_state_records_code_level_hold_evidence(setup):
    """The quarantined state carries the recorded evidence for the code-level hold."""
    settings, analytics, fetch, _ = setup
    path = settings.research_etf_recorder_config_path
    config = json.loads(path.read_text(encoding="utf8"))
    config["funds"].append(dict(config["funds"][0], symbol="XOP"))
    producer._write(path.parent, path.name, config)
    assert recorder.refresh_research_etfs(settings, analytics, fetch=fetch,
        issuer_fetch=lambda u: b"<p>BIL TESTID</p>", now=datetime(2026, 8, 4, 22, tzinfo=UTC))
    held = recorder.recorder_status(settings)["funds"][1]
    assert held["status"] == "quarantined" and held["admission_held"]
    assert held["hold_record"]["evidence"].startswith("var/governance/")


def test_fetch_issuer_uses_sec_fair_access_user_agent(monkeypatch):
    seen_headers = []

    def fake_read_bytes(request, **kwargs):
        del kwargs
        seen_headers.append(dict(request.header_items()))
        return b"ok"

    monkeypatch.setattr(recorder, "read_bytes", fake_read_bytes)
    recorder.fetch_issuer("https://www.sec.gov/Archives/edgar/data/1020425/d773687d497k.htm")
    recorder.fetch_issuer("https://www.ishares.com/us/products/314116/ishares-0-3-month-treasury-bond-etf")
    assert seen_headers[0]["User-agent"] != "Mozilla/5.0"
    assert "@" in seen_headers[0]["User-agent"]
    assert seen_headers[1]["User-agent"] == "Mozilla/5.0"


def test_refresh_research_etfs_symbols_filter_and_unknown_rejection(setup):
    settings, analytics, fetch, _ = setup
    path = settings.research_etf_recorder_config_path
    config = json.loads(path.read_text(encoding="utf8"))
    config["funds"].append(dict(config["funds"][0], symbol="OTHER"))
    producer._write(path.parent, path.name, config)

    with pytest.raises(ValueError, match="Unknown research ETF symbols"):
        recorder.refresh_research_etfs(
            settings,
            analytics,
            fetch=fetch,
            issuer_fetch=lambda u: b"<p>BIL TESTID</p>",
            symbols=["MISSING"],
            now=datetime(2026, 8, 4, 22, tzinfo=UTC),
        )

    assert recorder.refresh_research_etfs(
        settings,
        analytics,
        fetch=fetch,
        issuer_fetch=lambda u: b"<p>BIL TESTID</p>",
        symbols=["BIL"],
        now=datetime(2026, 8, 4, 22, tzinfo=UTC),
    )
    statuses = {f["symbol"]: f["status"] for f in recorder.recorder_status(settings)["funds"]}
    assert statuses["BIL"] == "published"
    assert statuses["OTHER"] == "pending"


def test_repo_research_etf_recorder_config_schema_and_onboarded_etfs():
    import re
    config_path = Path("config/research-etf-recorders.json")
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    funds = cfg["funds"]
    symbols = [f["symbol"] for f in funds]
    assert len(symbols) == len(set(symbols))
    by_sym = {f["symbol"]: f for f in funds}
    for f in funds:
        isin = f["isin"]
        digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in isin[:11].upper())
        total = 0
        for idx, ch in enumerate(reversed(digits)):
            val = int(ch) * (2 if idx % 2 == 0 else 1)
            total += val // 10 + val % 10
        expected_cd = str((10 - (total % 10)) % 10)
        assert isin[-1] == expected_cd, f"Invalid ISO 6166 check digit for {f['symbol']}: {isin}"
    for sym in ("CTA", "DBMF", "KMLM", "QUAL", "SGOV", "USMV"):
        assert sym in by_sym
        entry = by_sym[sym]
        assert re.fullmatch(r"US[A-Z0-9]{10}", entry["isin"])
        assert entry["inception"] <= entry["required_start"]
        assert entry["issuer_url"].startswith("https://")
        assert len(entry["issuer_required_text"]) >= 2
    from systematic_trading.research.etf_admission import admission_hold
    assert "admission_hold" in by_sym["XOP"]
    assert admission_hold("XOP", by_sym["XOP"].get("admission_hold")) is not None
    assert admission_hold("BWX", by_sym["BWX"].get("admission_hold")) is not None
