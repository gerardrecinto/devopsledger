"""Redelivered, retried and oversized input, and GitHub's CODEOWNERS rules."""
import pytest

from app.db import get_db
from app.integrations.github.parser import check_codeowners_approval
from app.main import app

PLAN = {"resource_changes": [{"address": "aws_db_instance.a", "type": "aws_db_instance",
                              "change": {"actions": ["delete"]}}]}


def pr(sha="a" * 40, body="x", updated="2027-01-01T00:00:00Z", **extra):
    return {"repository": {"full_name": "a/b"}, **extra,
            "pull_request": {"title": "t", "number": 1, "body": body, "updated_at": updated,
                             "head": {"sha": sha}, "user": {"login": "dev"}}}


def create(client, **fields):
    return client.post("/api/v1/decision-records", json={"title": "r", **fields}).json()["id"]


def record(client, record_id):
    return client.get(f"/api/v1/decision-records/{record_id}").json()


def test_non_pull_request_event_creates_nothing(client):
    resp = client.post("/api/v1/ingest/github/pr", json={"zen": "hi", "hook_id": 1})
    assert resp.status_code == 200 and "ignored" in resp.json()
    assert client.get("/api/v1/decision-records").json() == []


def test_redelivered_pull_request_keeps_one_record(client):
    first = client.post("/api/v1/ingest/github/pr", json=pr())
    again = client.post("/api/v1/ingest/github/pr", json=pr())
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert len(client.get("/api/v1/decision-records").json()) == 1


def test_redelivery_keeps_ledger_edits_and_new_commits_apply(client):
    rid = client.post("/api/v1/ingest/github/pr", json=pr()).json()["id"]
    client.patch(f"/api/v1/decision-records/{rid}",
                 json={"description": "rollback: revert", "environment": "production"})
    assert client.post("/api/v1/ingest/github/pr", json=pr()).json()["description"] == (
        "rollback: revert")
    pushed = client.post("/api/v1/ingest/github/pr",
                         json=pr(sha="b" * 40, updated="2027-01-02T00:00:00Z")).json()
    assert (pushed["commit_sha"], pushed["environment"]) == ("b" * 40, "production")


def test_out_of_order_delivery_is_ignored(client):
    client.post("/api/v1/ingest/github/pr", json=pr(sha="b" * 40, updated="2027-01-02T00:00:00Z"))
    late = client.post("/api/v1/ingest/github/pr", json=pr()).json()
    assert late["commit_sha"] == "b" * 40


def test_new_commit_voids_codeowners_approval(client):
    owners = {"codeowners": "* @lead", "changed_files": ["a.tf"],
              "reviews": [{"state": "APPROVED", "user": {"login": "lead"}}]}
    first = client.post("/api/v1/ingest/github/pr", json=pr(**owners)).json()
    assert [a["approved"] for a in first["approval_evidence"]] == [True]
    pushed = client.post("/api/v1/ingest/github/pr",
                         json=pr(sha="b" * 40, updated="2027-01-02T00:00:00Z")).json()
    assert [a["approved"] for a in pushed["approval_evidence"]] == [False]


def test_argocd_event_picks_newest_record_when_commits_collide(client):
    create(client, commit_sha="c" * 40)
    newest = create(client, commit_sha="c" * 40)
    event = {"app": {"metadata": {"name": "svc"}, "status": {
        "sync": {"revision": "c" * 40}, "operationState": {"phase": "Succeeded"}}}}
    for _ in range(2):
        resp = client.post("/api/v1/ingest/argocd", json=event)
        assert resp.status_code == 201, resp.text
    assert resp.json()["id"] == newest
    assert len(resp.json()["deployment_events"]) == 1
    event["app"]["status"]["operationState"]["phase"] = "Failed"
    assert len(client.post("/api/v1/ingest/argocd", json=event).json()["deployment_events"]) == 2


@pytest.mark.parametrize("record_id", [5, "not-a-uuid", ["x"]])
def test_argocd_bad_record_id_is_not_a_server_error(client, record_id):
    resp = client.post("/api/v1/ingest/argocd", json={"decision_record_id": record_id})
    assert resp.status_code == 404


def test_github_changed_files_count_does_not_crash(client):
    payload = pr(codeowners="* @lead")
    payload["pull_request"]["changed_files"] = 3
    assert client.post("/api/v1/ingest/github/pr", json=payload).status_code == 201


@pytest.mark.parametrize("fields", [
    {"title": "x" * 501}, {"title": "r", "pr_number": 2**40}, {"title": "r", "pr_number": -1},
    {"title": "r", "commit_sha": "a" * 41}, {"title": "r", "author": "a" * 201}])
def test_values_the_database_cannot_hold_are_rejected(client, fields):
    assert client.post("/api/v1/decision-records", json=fields).status_code == 422


def test_long_third_party_text_is_truncated(client):
    create(client, service_name="svc")
    resp = client.post("/api/v1/ingest/incidents/generic",
                       json={"title": "x" * 600, "service": "svc"})
    assert len(resp.json()["correlations"][0]["incident_title"]) == 500


def test_latest_plan_replaces_resources_and_retries_add_nothing(client):
    rid = create(client)
    url = f"/api/v1/decision-records/{rid}/terraform-plan"
    for _ in range(2):
        assert len(client.post(url, json=PLAN).json()["changed_resources"]) == 1
    other = {"resource_changes": [{"address": "null_resource.b", "type": "null_resource",
                                   "change": {"actions": ["create"]}}]}
    replaced = client.post(url, json=other).json()
    assert [r["address"] for r in replaced["changed_resources"]] == ["null_resource.b"]


def test_unrelated_body_does_not_wipe_resources(client):
    rid = create(client)
    url = f"/api/v1/decision-records/{rid}/terraform-plan"
    client.post(url, json=PLAN)
    assert client.post(url, json={}).status_code == 422
    assert len(record(client, rid)["changed_resources"]) == 1


def test_editing_a_record_rescores_it(client):
    rid = create(client)
    client.post(f"/api/v1/decision-records/{rid}/terraform-plan", json=PLAN)
    assert record(client, rid)["risk_assessment"]["severity"] == "high"
    client.patch(f"/api/v1/decision-records/{rid}",
                 json={"environment": "production", "description": "rollback: snapshot"})
    got = record(client, rid)
    assert got["risk_assessment"]["severity"] == "critical"
    assert got["rollback_assessment"]["score"] == 100


def test_pagerduty_v3_event_links_once(client):
    create(client, service_name="svc")
    event = {"event": {"event_type": "incident.triggered", "data": {
        "title": "down", "html_url": "https://pd/i/1", "urgency": "high",
        "service": {"summary": "svc"}}}}
    first = client.post("/api/v1/ingest/pagerduty", json=event).json()
    event["event"]["event_type"] = "incident.resolved"
    again = client.post("/api/v1/ingest/pagerduty", json=event).json()
    assert first["correlated_count"] == again["correlated_count"] == 1
    assert first["correlations"][0]["id"] == again["correlations"][0]["id"]
    assert first["correlations"][0]["severity"] == "high"
    event["event"]["event_type"] = "service.updated"
    assert client.post("/api/v1/ingest/pagerduty", json=event).json()["correlated_count"] == 0


def approved(owners, files, *reviews):
    return check_codeowners_approval(
        files, owners, [{"user": {"login": u}, "state": s} for u, s in reviews])["approved"]


OWNERS = "* @lead\n/infra/ @ops\ndocs/* @writer\n"


@pytest.mark.parametrize(("files", "reviews", "expected"), [
    (["infra/db/main.tf"], [("lead", "APPROVED")], False),  # the last matching line wins
    (["infra/db/main.tf"], [("Ops", "APPROVED")], True),
    (["docs/a.md"], [("writer", "APPROVED")], True),
    (["docs/sub/a.md"], [("writer", "APPROVED")], False),  # docs/* is one level only
    (["infra/a.tf", "b.txt"], [("ops", "APPROVED")], False),  # every file needs an owner
    (["b.txt"], [("lead", "APPROVED"), ("lead", "CHANGES_REQUESTED")], False),
    (["b.txt"], [("lead", "APPROVED"), ("lead", "COMMENTED")], True),
])
def test_codeowners_follows_github_rules(files, reviews, expected):
    assert approved(OWNERS, files, *reviews) is expected


def test_plans_that_differ_only_in_a_hidden_value_are_not_the_same(client):
    rid = create(client)

    def plan(value):
        return {"resource_changes": [{"address": "x.y", "type": "x", "change": {
            "actions": ["update"], "after": {"v": value}, "after_sensitive": {"v": True}}}]}

    url = f"/api/v1/decision-records/{rid}/terraform-plan"
    ids = [client.post(url, json=plan(v)).json()["changed_resources"][0]["id"] for v in "ab"]
    assert ids[0] != ids[1]


def test_late_delivery_cannot_restore_a_withdrawn_approval(client):
    def review(state, minute):
        return pr(updated=f"2027-01-01T00:0{minute}:00Z", codeowners="* @lead",
                  changed_files=["a"], reviews=[{"state": state, "user": {"login": "lead"}}])

    url = "/api/v1/ingest/github/pr"
    client.post(url, json=pr())
    approved_then = review("APPROVED", 1)
    client.post(url, json=approved_then)
    client.post(url, json=review("CHANGES_REQUESTED", 2))
    late = client.post(url, json=approved_then).json()
    assert [a["approved"] for a in late["approval_evidence"]] == [False]


def test_first_webhook_does_not_overwrite_a_hand_written_record(client):
    rid = create(client, repository="a/b", pr_number=1, jira_issues=["OPS-1"],
                 description="rollback: revert")
    for _ in range(2):
        got = client.post("/api/v1/ingest/github/pr", json=pr()).json()
    assert (got["id"], got["title"], got["description"], got["jira_issues"], got["commit_sha"]) == (
        rid, "r", "rollback: revert", ["OPS-1"], "a" * 40)


def test_incidents_sharing_a_dashboard_url_stay_separate(client):
    create(client, service_name="svc")
    for title, month in (("disk full", "01"), ("outage", "02"), ("outage", "02")):
        client.post("/api/v1/ingest/incidents/generic", json={
            "title": title, "url": "https://dash", "service": "svc",
            "started_at": f"2027-{month}-01T00:00:00Z"})
    assert client.get("/api/v1/dashboard").json()["incident_correlations"] == 2


def test_codeowners_reads_file_objects_and_directory_globs():
    owners = "* @dev\n/infra/ @sec\n"
    assert not approved(owners, [{"filename": "infra/main.tf"}], ("dev", "APPROVED"))
    assert approved(owners, [{"filename": "infra/main.tf"}], ("sec", "APPROVED"))
    assert not approved(owners, ["a", 3], ("dev", "APPROVED"))
    assert not approved("* @dev\n/infra-* @sec\n", ["infra-prod/main.tf"], ("dev", "APPROVED"))


def test_list_pages_without_repeats(client):
    ids = {create(client) for _ in range(5)}
    url = "/api/v1/decision-records"
    pages = [client.get(url, params={"limit": 2, "offset": n}).json() for n in (0, 2, 4)]
    assert [len(p) for p in pages] == [2, 2, 1]
    assert {r["id"] for p in pages for r in p} == ids
    assert client.get(url, params={"limit": 1001}).status_code == 422


def test_ready_reports_the_database(client):
    assert client.get("/ready").status_code == 200

    async def broken():
        class Down:
            async def execute(self, *_):
                raise OSError("connection refused")
        yield Down()

    app.dependency_overrides[get_db] = broken
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200
