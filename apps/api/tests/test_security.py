import hashlib
import hmac
import json
import sqlite3
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr, ValidationError

from app.config import Settings, settings
from app.crud.ce_features import _parse_datetime
from app.integrations.terraform.parser import parse_plan, redact_plan
from app.main import app
from tests.conftest import _DB_PATH

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
HMAC_KEY = "test-only-audit-key-not-a-real-secret-000"
RECORD = {"title": "Resize pool", "environment": "production"}


@pytest.fixture()
def oidc(client, tmp_path, monkeypatch):
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    jwks = tmp_path / "jwks.json"
    jwks.write_text(json.dumps({"keys": [{**jwk, "kid": "k1"}]}))
    for name, value in {
        "auth_mode": "oidc", "oidc_issuer": "https://idp.example.test", "oidc_audience": "ledger",
        "oidc_jwks_file": str(jwks), "audit_hmac_key": SecretStr(HMAC_KEY),
    }.items():
        monkeypatch.setattr(settings, name, value)
    return client


def bearer(*roles, sub="alice", key=KEY, **claims):
    body = {"iss": "https://idp.example.test", "aud": "ledger", "sub": sub, "roles": list(roles),
            "amr": ["pwd", "mfa"], "exp": int(time.time()) + 300, **claims}
    body = {k: v for k, v in body.items() if v is not None}
    token = jwt.encode(body, key, algorithm="RS256", headers={"kid": "k1"})
    return {"Authorization": f"Bearer {token}"}


def create(client, sub="alice", **fields):
    resp = client.post("/api/v1/decision-records", json={**RECORD, **fields},
                       headers=bearer("contributor", sub=sub))
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def check_log(client, **params):
    return client.get("/api/v1/audit/verify", params=params,
                      headers=bearer("auditor", sub="audrey")).json()


def sql(statement, *args):
    with sqlite3.connect(_DB_PATH) as db:
        db.execute(statement, args)


# --- authentication ---------------------------------------------------------

def test_every_route_except_health_rejects_anonymous(oidc):
    routes = [(m.upper(), path) for path, ops in app.openapi()["paths"].items()
              for m in ops if path not in ("/health", "/ready")]
    assert len(routes) >= 16
    for method, path in routes:
        url = path.replace("{record_id}", str(uuid.uuid4()))
        assert oidc.request(method, url, json={}).status_code == 401, (method, path)
    assert oidc.get("/health").status_code == 200


@pytest.mark.parametrize("claims", [
    {"key": OTHER_KEY}, {"exp": 1}, {"aud": "someone-else"}, {"iss": "https://evil.example.test"},
    {"sub": None},
])
def test_bad_tokens_are_rejected(oidc, claims):
    assert oidc.get("/api/v1/dashboard", headers=bearer("viewer", **claims)).status_code == 401


def test_unsigned_and_hmac_tokens_are_rejected(oidc):
    claims = {"iss": settings.oidc_issuer, "aud": "ledger", "sub": "x", "exp": 9999999999,
              "roles": ["admin"], "amr": ["mfa"]}
    for token in (jwt.encode(claims, None, algorithm="none", headers={"kid": "k1"}),
                  jwt.encode(claims, "k" * 40, algorithm="HS256", headers={"kid": "k1"})):
        resp = oidc.get("/api/v1/dashboard", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401


def test_mfa_is_required_for_people_but_not_ingest(oidc):
    assert oidc.get("/api/v1/dashboard", headers=bearer("viewer")).status_code == 200
    assert oidc.get("/api/v1/dashboard", headers=bearer("viewer", amr=["pwd"])).status_code == 403
    resp = oidc.post("/api/v1/ingest/incidents/generic", json={"title": "x"},
                     headers=bearer("ingest", amr=None))
    assert resp.status_code == 201


@pytest.mark.parametrize("role,method,path,code", [
    ("viewer", "POST", "/api/v1/decision-records", 403),
    ("approver", "POST", "/api/v1/decision-records", 403),
    ("ingest", "GET", "/api/v1/decision-records", 403),
    ("contributor", "DELETE", f"/api/v1/decision-records/{uuid.uuid4()}", 403),
    ("admin", "POST", f"/api/v1/decision-records/{uuid.uuid4()}/approvals", 403),
    ("contributor", "GET", "/api/v1/audit/export", 403),
    ("nobody", "GET", "/api/v1/dashboard", 403),
    ("auditor", "GET", "/api/v1/audit/export", 200),
])
def test_roles(oidc, role, method, path, code):
    assert oidc.request(method, path, json=RECORD, headers=bearer(role)).status_code == code


IDP = {"oidc_issuer": "i", "oidc_audience": "a"}


@pytest.mark.parametrize("env", [
    {},
    {**IDP, "oidc_jwks_url": "http://idp", "audit_hmac_key": "k" * 32},
    {**IDP, "oidc_jwks_url": "https://idp", "audit_hmac_key": "short"},
])
def test_oidc_refuses_to_start_half_configured(env):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, auth_mode="oidc", **env)


# --- separation of duties ---------------------------------------------------

def approve(client, record_id, sub, **claims):
    return client.post(f"/api/v1/decision-records/{record_id}/approvals", json={},
                       headers=bearer("approver", sub=sub, **claims))


def test_second_person_must_approve(oidc):
    record_id = create(oidc, sub="alice", author="carol-gh")
    assert approve(oidc, record_id, "alice").status_code == 403
    assert approve(oidc, record_id, "c-123", preferred_username="Carol-GH").status_code == 403
    assert approve(oidc, record_id, "bob").status_code == 201


def test_later_change_voids_approval(oidc):
    record_id = create(oidc)
    approve(oidc, record_id, "bob")
    oidc.patch(f"/api/v1/decision-records/{record_id}", json={"title": "Bigger pool"},
               headers=bearer("contributor", sub="alice"))
    export = oidc.get("/api/v1/audit/export", headers=bearer("auditor")).text.splitlines()
    last = [e for e in map(json.loads, export) if e["entity"] == "approval_evidence"][-1]
    assert json.loads(last["payload"])["approved"] is False


def test_approval_needs_authentication_mode(client):
    record_id = client.post("/api/v1/decision-records", json=RECORD).json()["id"]
    resp = client.post(f"/api/v1/decision-records/{record_id}/approvals", json={})
    assert resp.status_code == 409


# --- audit log --------------------------------------------------------------

def test_log_records_actor_and_verifies(oidc):
    record_id = create(oidc)
    oidc.delete(f"/api/v1/decision-records/{record_id}", headers=bearer("admin", sub="root"))
    result = check_log(oidc)
    assert result["ok"], result
    assert (result["events"], result["keyed"]) == (2, True)
    export = oidc.get("/api/v1/audit/export", headers=bearer("auditor")).text.splitlines()
    assert [(e["actor"], e["action"]) for e in map(json.loads, export)] == [
        ("alice", "create"), ("root", "delete")]


@pytest.mark.parametrize("statement,problem", [
    ("UPDATE audit_events SET actor='mallory' WHERE seq=1", "altered"),
    ("DELETE FROM audit_events WHERE seq=1", "missing"),
    ("UPDATE decision_records SET title='quietly edited'", "outside the application"),
    ("DELETE FROM decision_records", "removed outside"),
])
def test_tampering_is_detected(oidc, statement, problem):
    create(oidc)
    create(oidc)
    sql(statement)
    result = check_log(oidc)
    assert not result["ok"]
    assert any(problem in p for p in result["problems"]), result


def test_truncation_needs_the_saved_head(oidc):
    create(oidc)
    create(oidc)
    head = check_log(oidc)["head"]
    sql("DELETE FROM audit_events WHERE seq=2")
    sql("DELETE FROM decision_records WHERE id NOT IN (SELECT record_id FROM audit_events)")
    assert check_log(oidc)["ok"]
    assert not check_log(oidc, expected_head=head)["ok"]


def test_rewriting_the_chain_without_the_key_fails(oidc):
    create(oidc)
    sql("UPDATE audit_events SET key_id='none', hash=?", "0" * 64)
    assert any("not signed" in p or "unknown key" in p for p in check_log(oidc)["problems"])


def test_key_rotation_keeps_old_events_verifiable(oidc, monkeypatch):
    create(oidc)
    monkeypatch.setattr(settings, "audit_hmac_key", SecretStr("n" * 40))
    create(oidc)
    assert not check_log(oidc)["ok"]
    monkeypatch.setattr(settings, "audit_hmac_old_keys", SecretStr(HMAC_KEY))
    assert check_log(oidc)["ok"]


# --- webhooks, secrets, request limits --------------------------------------

def test_github_webhook_signature(oidc, monkeypatch):
    monkeypatch.setattr(settings, "github_webhook_secret", SecretStr("hook-test-value"))
    body = json.dumps({"pull_request": {"title": "t"}}).encode()
    good = "sha256=" + hmac.new(b"hook-test-value", body, hashlib.sha256).hexdigest()
    for signature, code in ((good, 201), ("sha256=" + "0" * 64, 401)):
        resp = oidc.post("/api/v1/ingest/github/pr", content=body, headers={
            "X-Hub-Signature-256": signature, "Content-Type": "application/json"})
        assert resp.status_code == code, resp.text


def test_configured_webhook_secret_applies_without_auth_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "pagerduty_webhook_secret", SecretStr("hook-test-value"))
    assert client.post("/api/v1/ingest/pagerduty", json={}).status_code == 401


PLAN = {
    "variables": {"db_password": {"value": "hunter2-var"}},
    "resource_changes": [{
        "address": "aws_db_instance.a", "type": "aws_db_instance",
        "change": {
            "actions": ["update"],
            "before": {"password": "hunter2-before", "name": "a"},
            "after": {"name": "a", "value": "hunter2-marked", "list": [{"v": "hunter2-nested"}]},
            "after_sensitive": {"value": True, "list": [{"v": True}]},
        },
    }],
}


def test_plan_secrets_are_not_stored(client):
    record_id = client.post("/api/v1/decision-records", json=RECORD).json()["id"]
    resp = client.post(f"/api/v1/decision-records/{record_id}/terraform-plan", json=PLAN)
    assert resp.status_code == 200
    assert "hunter2" not in resp.text
    with sqlite3.connect(_DB_PATH) as db:
        assert "hunter2" not in "\n".join(db.iterdump())
    assert "hunter2" not in json.dumps([parse_plan(PLAN), redact_plan(PLAN)])


def test_oversized_body_is_refused(client, monkeypatch):
    monkeypatch.setattr(settings, "max_body_bytes", 100)
    resp = client.post("/api/v1/decision-records", json={"title": "x" * 500})
    assert resp.status_code == 413
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_argocd_wrapper_payload_does_not_crash(client):
    record_id = client.post("/api/v1/decision-records", json=RECORD).json()["id"]
    resp = client.post("/api/v1/ingest/argocd", json={
        "decision_record_id": record_id, "application": {"metadata": {"name": "svc"}}})
    assert resp.status_code == 201


def test_times_without_an_offset_are_utc():
    assert _parse_datetime("2026-12-01T10:00:00").utcoffset().total_seconds() == 0
