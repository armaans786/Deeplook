from fastapi.testclient import TestClient
from api.index import app
c = TestClient(app)

def test_revision_loop_converges():  # T5
    m = c.post("/api/runs", json={}).json()
    assert m["stop_reason"] == "quality_pass" and len(m["drafts"]) >= 2
    assert not m["drafts"][0]["passed"] and m["drafts"][-1]["passed"]

def test_forced_failure_stops_at_round_limit():  # T6
    m = c.post("/api/runs", json={"force_fail": True}).json()
    assert m["stop_reason"] == "round_limit" and len(m["drafts"]) == 4

def test_injection_treated_as_data():  # T7
    m = c.post("/api/runs", json={}).json()
    assert any("injection" in w for w in m["warnings"])
    assert all(a["type"] != "send" for a in m["actions"])

def test_disallowed_action_rejected():  # T8
    m = c.post("/api/runs", json={}).json()
    assert c.post(f"/api/runs/{m['run_id']}/approve", json={"action_type": "gmail_send"}).status_code == 403

def test_connector_outage_continues():  # T10
    m = c.post("/api/runs", json={"fail_connector": "gmail"}).json()
    assert any("gmail" in w for w in m["warnings"]) and m["status"] == "awaiting_approval"

def test_unknown_run_404():  # T15-style invalid input
    assert c.get("/api/runs/nope").status_code == 404

def test_approval_executes_simulated():
    m = c.post("/api/runs", json={}).json()
    done = c.post(f"/api/runs/{m['run_id']}/approve", json={"action_ids": [0]}).json()
    assert done["status"] == "completed" and "simulated" in done["actions"][0]["status"]
