"""Stage 06 (B0.9 Workbench) backend tests: settings, credential vault,
admin auth gate, overview/market/research aggregates, schedules.

Security invariants under test:
- secrets are Fernet-encrypted at rest; plaintext never appears in the
  SQLite file, API responses, or logs;
- API views expose masked hints only;
- connection tests are the only external-auth path and make no call
  when unconfigured/disabled;
- provider disablement blocks collection jobs;
- the admin auth gate protects /api/v1 when a password is configured,
  and non-loopback binding without one is refused.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import check_bind_safety
from app.providers.transport import MockTransport, json_response
from app.security import Vault, hash_password, mask_secret, verify_password
from app.services import AppServices

SECRET = "TESTSECRET-9f8e7d6c5b"
APP_KEY = "TESTKEY-1a2b3c4d5e"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


# -- vault primitives -----------------------------------------------------------


def test_vault_roundtrip_and_masking(tmp_path):
    vault = Vault(tmp_path)
    token = vault.encrypt(SECRET)
    assert SECRET not in token
    assert vault.decrypt(token) == SECRET
    assert (tmp_path / ".vault_key").stat().st_mode & 0o777 == 0o600
    assert mask_secret(SECRET) == "••••" + SECRET[-4:]
    assert mask_secret("ab") == "••••"
    assert mask_secret("") is None


def test_password_hash_and_verify():
    stored = hash_password("correct horse battery")
    assert "correct horse" not in stored
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored)


def test_bind_safety():
    check_bind_safety("127.0.0.1", auth_configured=False)
    check_bind_safety("localhost", auth_configured=False)
    check_bind_safety("0.0.0.0", auth_configured=True)
    with pytest.raises(SystemExit):
        check_bind_safety("0.0.0.0", auth_configured=False)
    with pytest.raises(SystemExit):
        check_bind_safety("192.168.1.10", auth_configured=False)


# -- settings API -----------------------------------------------------------------


def test_settings_view_masks_and_never_echoes_secret(client, caplog):
    with caplog.at_level(logging.DEBUG):
        resp = client.put(
            "/api/v1/settings/providers/kis/credentials",
            json={"fields": {"app_key": APP_KEY, "app_secret": SECRET}},
        )
    assert resp.status_code == 200
    assert SECRET not in resp.text and APP_KEY not in resp.text
    assert SECRET not in caplog.text and APP_KEY not in caplog.text
    body = resp.json()
    assert body["configured"] is True
    fields = {f["field"]: f for f in body["fields"]}
    assert fields["app_secret"]["masked"] == "••••" + SECRET[-4:]
    assert fields["app_secret"]["source"] == "vault"

    view = client.get("/api/v1/settings").json()
    assert SECRET not in str(view) and APP_KEY not in str(view)
    kis = next(p for p in view["providers"] if p["provider"] == "kis")
    assert kis["configured"] is True
    assert kis["credential_source"] == "vault"
    assert kis["health"]["state"] == "configured"  # no network probe
    assert kis["live_verified"] is False
    assert view["active_provider"] == "mock"
    assert view["data_kind"] == "mock"


def test_credentials_encrypted_at_rest_and_deletable(client, tmp_path):
    client.put(
        "/api/v1/settings/providers/dart/credentials",
        json={"fields": {"api_key": SECRET}},
    )
    db_bytes = (tmp_path / "data" / "meta.sqlite").read_bytes()
    assert SECRET.encode() not in db_bytes
    # Replace, then delete via empty string, then delete-all.
    client.put(
        "/api/v1/settings/providers/dart/credentials",
        json={"fields": {"api_key": "REPLACED-1234"}},
    )
    view = client.get("/api/v1/settings").json()
    dart = next(p for p in view["providers"] if p["provider"] == "dart")
    assert dart["fields"][0]["masked"] == "••••1234"
    client.put("/api/v1/settings/providers/dart/credentials", json={"fields": {"api_key": ""}})
    view = client.get("/api/v1/settings").json()
    dart = next(p for p in view["providers"] if p["provider"] == "dart")
    assert dart["configured"] is False
    assert dart["fields"][0]["set"] is False
    resp = client.delete("/api/v1/settings/providers/dart/credentials")
    assert resp.status_code == 200 and resp.json()["configured"] is False


def test_unknown_credential_field_rejected(client):
    resp = client.put(
        "/api/v1/settings/providers/krx/credentials",
        json={"fields": {"app_secret": SECRET}},
    )
    assert resp.status_code == 400
    assert SECRET not in resp.text


def test_connection_test_paths(client):
    # Unconfigured live provider: no external call, explicit state.
    resp = client.post("/api/v1/settings/providers/kiwoom/test").json()
    assert resp["ok"] is False and resp["state"] == "not_configured"
    # Mock: local probe.
    resp = client.post("/api/v1/settings/providers/mock/test").json()
    assert resp["ok"] is True and resp["state"] == "ok"
    # Disabled provider: refused before any probe.
    client.put("/api/v1/settings/providers/mock", json={"enabled": False})
    resp = client.post("/api/v1/settings/providers/mock/test").json()
    assert resp["ok"] is False and resp["state"] == "disabled"


def test_connection_test_configured_uses_transport(tmp_services):
    """Configured KIS probe goes through the (mock) transport only."""
    ss = tmp_services.settings_service
    ss.set_credentials("kis", {"app_key": APP_KEY, "app_secret": SECRET})
    transport = MockTransport().add(
        "POST",
        "/oauth2/tokenP",
        json_response({"access_token": "tok", "token_type": "Bearer", "expires_in": 86400}),
    )
    result = ss.test_connection("kis", transport=transport)
    assert result["ok"] is True and result["state"] == "ok"
    assert result["live_verified"] is False
    assert len(transport.requests) == 1


def test_provider_disable_blocks_collection(client):
    client.put("/api/v1/settings/providers/mock", json={"enabled": False})
    resp = client.post("/api/v1/jobs/collection", json={"day": "2026-09-01"})
    assert resp.status_code == 400
    assert "disabled" in resp.json()["detail"]
    resp = client.post(
        "/api/v1/jobs/backfill",
        json={"provider": "mock", "start": "2026-09-01", "end": "2026-09-02"},
    )
    assert resp.status_code == 400


def test_active_provider_switch_rules(client):
    # Live without credentials: refused.
    resp = client.put("/api/v1/settings/active-provider", json={"provider": "kis"})
    assert resp.status_code == 400
    # With credentials: allowed, data_kind flips, health reflects it.
    client.put(
        "/api/v1/settings/providers/kis/credentials",
        json={"fields": {"app_key": APP_KEY, "app_secret": SECRET}},
    )
    resp = client.put("/api/v1/settings/active-provider", json={"provider": "kis"})
    assert resp.json() == {"active_provider": "kis", "data_kind": "live"}
    assert client.get("/api/v1/health").json()["data_kind"] == "live"
    # Disabled provider cannot become active.
    client.put("/api/v1/settings/providers/krx", json={"enabled": False})
    resp = client.put("/api/v1/settings/active-provider", json={"provider": "krx"})
    assert resp.status_code == 400
    client.put("/api/v1/settings/active-provider", json={"provider": "mock"})


def test_rate_limit_and_paper_mode_overrides(client):
    resp = client.put(
        "/api/v1/settings/providers/kis",
        json={"paper_mode": True, "rate_limit_rps": 2.5},
    ).json()
    assert resp["paper_mode"] is True
    assert resp["rate_limit_rps"] == 2.5
    assert resp["rate_limit_default"] == 20.0  # adapter default (real mode base)
    resp = client.put("/api/v1/settings/providers/kis", json={"clear_rate_limit": True}).json()
    assert resp["rate_limit_rps"] is None
    resp = client.put("/api/v1/settings/providers/krx", json={"paper_mode": True})
    assert resp.status_code == 400  # KRX has no paper mode


def test_rate_limit_override_reaches_adapter(tmp_services):
    ss = tmp_services.settings_service
    ss.update_provider("kis", rate_limit_rps=3.0)
    from app.providers import build_provider

    provider = build_provider("kis", tmp_services.effective_settings())
    assert provider.rate_limit_policy().requests_per_second == 3.0


def test_mock_scenario_settings(client):
    resp = client.put("/api/v1/settings/mock", json={"scenario": "bull", "seed": 7}).json()
    assert resp == {"scenario": "bull", "seed": 7}
    view = client.get("/api/v1/settings").json()
    assert view["mock"]["scenario"] == "bull" and view["mock"]["seed"] == 7
    resp = client.put("/api/v1/settings/mock", json={"scenario": "nope"})
    assert resp.status_code == 400


# -- admin auth gate ----------------------------------------------------------------


def test_auth_gate_with_env_password(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MSP_ADMIN_PASSWORD", "admin-pass-123")
    from app.main import app

    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200  # public
        assert client.get("/api/v1/settings").status_code == 401
        assert client.get("/api/v1/jobs").status_code == 401
        status = client.get("/api/v1/auth/status").json()
        assert status == {"auth_required": True, "authenticated": False}
        bad = client.post("/api/v1/auth/login", json={"password": "wrong"})
        assert bad.status_code == 401
        ok = client.post("/api/v1/auth/login", json={"password": "admin-pass-123"})
        assert ok.status_code == 200
        assert "httponly" in ok.headers["set-cookie"].lower()
        assert client.get("/api/v1/settings").status_code == 200
        assert client.get("/api/v1/auth/status").json()["authenticated"] is True
        client.post("/api/v1/auth/logout")
        assert client.get("/api/v1/settings").status_code == 401


def test_admin_password_set_via_settings(client):
    assert client.get("/api/v1/auth/status").json()["auth_required"] is False
    resp = client.put("/api/v1/settings/admin-password", json={"new_password": "short"})
    assert resp.status_code == 400
    resp = client.put("/api/v1/settings/admin-password", json={"new_password": "long-enough-1"})
    assert resp.status_code == 200
    # Gate is now active for subsequent requests without a session.
    assert client.get("/api/v1/settings").status_code == 401
    ok = client.post("/api/v1/auth/login", json={"password": "long-enough-1"})
    assert ok.status_code == 200
    assert client.get("/api/v1/settings").status_code == 200
    # Change requires current password or session (session present here).
    resp = client.put("/api/v1/settings/admin-password", json={"new_password": "long-enough-2"})
    assert resp.status_code == 200


# -- aggregates / research / schedules -----------------------------------------------


@pytest.fixture()
def seeded_client(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("MSP_DATA_DIR", str(data_dir))
    services = AppServices(Settings(data_dir=data_dir))
    days = []
    day = date(2026, 9, 1)
    while len(days) < 30:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    for d in days:
        services.collect_day(d, "mock", intervals=("1d",))
    services.store.close()
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def test_overview_and_market_summary(seeded_client):
    overview = seeded_client.get("/api/v1/overview").json()
    assert overview["data_kind"] == "mock"
    assert overview["coverage"]["instruments"] == 10
    assert overview["coverage"]["bars_1d"] == 300
    assert overview["strategies"] == 26
    assert len(overview["providers"]) == 5

    summary = seeded_client.get("/api/v1/market/summary?interval=1d").json()
    assert summary["data_kind"] == "mock"
    assert len(summary["rows"]) == 10
    row = summary["rows"][0]
    assert row["close"] > 0 and row["bars"] == 30
    assert row["change_pct"] is not None


def test_research_endpoints(seeded_client):
    desc = seeded_client.get("/api/v1/research/descriptive?instrument_id=005930&interval=1d").json()
    assert desc["data_kind"] == "mock"
    assert desc["returns"]["n"] == 29
    assert desc["returns"]["mean"] is not None

    corr = seeded_client.post(
        "/api/v1/research/correlation",
        json={"instrument_ids": ["005930", "000660", "035420"], "interval": "1d"},
    ).json()
    assert corr["observations"] == 29
    assert len(corr["matrix"]) == 3
    assert corr["matrix"][0][0] == 1.0
    assert corr["matrix"][0][1] == corr["matrix"][1][0]


def test_schedules_list_and_update(client):
    schedules = client.get("/api/v1/schedules").json()
    assert schedules and schedules[0]["schedule_id"] == "mock_daily_collection"
    resp = client.put(
        "/api/v1/schedules/mock_daily_collection",
        json={"enabled": False},
    ).json()
    assert resp["enabled"] is False
    resp = client.put(
        "/api/v1/schedules/mock_daily_collection",
        json={"enabled": True, "cron_expr": "30 16 * * mon-fri"},
    ).json()
    assert resp["enabled"] is True and resp["cron_expr"] == "30 16 * * mon-fri"
    assert resp["applied_live"] is True
    bad = client.put("/api/v1/schedules/mock_daily_collection", json={"cron_expr": "not cron"})
    assert bad.status_code == 400
    missing = client.put("/api/v1/schedules/nope", json={"enabled": True})
    assert missing.status_code == 404
