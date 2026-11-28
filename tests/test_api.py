from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from ab_metrics.api import create_app
from ab_metrics.database import make_engine
from ab_metrics.metrics import refresh_metrics

EXPERIMENT = {"slug": "checkout", "name": "Checkout button"}
BASE = "/experiments/checkout"
EXPOSED_AT = "2026-01-01T00:00:00Z"
CONVERTED_AT = "2026-01-01T00:01:00Z"


def event(participant, kind="exposure", occurred_at=EXPOSED_AT):
    return {
        "event_id": str(uuid4()),
        "participant_id": participant,
        "kind": kind,
        "occurred_at": occurred_at,
    }


def create_experiment(client):
    response = client.post("/experiments", json=EXPERIMENT)
    assert response.status_code == 201
    assert response.json() == EXPERIMENT


def test_experiment_and_openapi(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/openapi.json").status_code == 200
    assert client.get(f"{BASE}/metrics").status_code == 404
    assert client.get(f"{BASE}/assignment?participant_id=visitor").status_code == 404
    assert client.post(f"{BASE}/events", json=event("visitor")).status_code == 404

    create_experiment(client)
    assert client.post("/experiments", json=EXPERIMENT).status_code == 409
    assert client.post("/experiments", json={"slug": "Bad Slug", "name": "Example"}).status_code == 422


def test_health_reports_missing_schema(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'empty.sqlite3'}")
    try:
        with TestClient(create_app(engine)) as client:
            assert client.get("/health").status_code == 503
    finally:
        engine.dispose()


def test_event_replay_and_conflict(client, database):
    create_experiment(client)
    data = event("visitor")
    assignment = client.get(f"{BASE}/assignment?participant_id=visitor")
    assert assignment.status_code == 200
    assigned = assignment.json()["variant"]
    assert assigned in ("A", "B")
    first = client.post(f"{BASE}/events", json=data)
    assert first.status_code == 201
    assert first.json() == {"event_id": data["event_id"], "variant": assigned, "replayed": False}

    same_instant = {**data, "occurred_at": "2026-01-01T03:00:00+03:00"}
    replay = client.post(f"{BASE}/events", json=same_instant)
    assert replay.status_code == 200
    assert replay.json() == {**first.json(), "replayed": True}
    for change in (
        {"kind": "conversion"},
        {"participant_id": "different"},
        {"occurred_at": CONVERTED_AT},
    ):
        assert client.post(f"{BASE}/events", json={**data, **change}).status_code == 409

    assert refresh_metrics(database) == 1
    assert client.get(f"{BASE}/metrics").json()["events_processed"] == 1
    assert refresh_metrics(database) == 0

    other = {"slug": "second", "name": "Separate experiment"}
    assert client.post("/experiments", json=other).status_code == 201
    assert client.post("/experiments/second/events", json=data).status_code == 201
    assert refresh_metrics(database) == 1
    for slug in ("checkout", "second"):
        assert client.get(f"/experiments/{slug}/metrics").json()["events_processed"] == 1


def test_invalid_event(client):
    create_experiment(client)
    for data in (
        event("visitor", occurred_at="2026-01-01T00:00:00"),
        event("visitor", occurred_at="0001-01-01T00:00:00+03:00"),
        event("visitor", kind="click"),
        event("invalid id"),
        {**event("visitor"), "event_id": "not-a-uuid"},
    ):
        assert client.post(f"{BASE}/events", json=data).status_code == 422
    assert client.get(f"{BASE}/metrics").json()["events_received"] == 0


def test_metrics_count_participants_and_late_exposures(client, database):
    create_experiment(client)
    pending = client.get(f"{BASE}/metrics").json()
    assert pending["status"] == "pending"
    assert pending["variants"] == []
    assert pending["calculated_at"] is None

    groups = {"A": [], "B": []}
    for index in range(30):
        participant = f"visitor-{index}"
        result = client.get(f"{BASE}/assignment?participant_id={participant}").json()
        groups[result["variant"]].append(participant)
    first_a, second_a = groups["A"][:2]
    first_b, second_b = groups["B"][:2]

    initial = [
        event(first_a, "conversion", CONVERTED_AT),
        event(first_a, "conversion", CONVERTED_AT),
        event(second_a),
        event(second_a, occurred_at=CONVERTED_AT),
        event(first_b, occurred_at=CONVERTED_AT),
        event(first_b, "conversion", EXPOSED_AT),
        event(second_b, "conversion", CONVERTED_AT),
    ]
    for data in initial:
        assert client.post(f"{BASE}/events", json=data).status_code == 201

    assert refresh_metrics(database) == 1
    before = client.get(f"{BASE}/metrics").json()
    assert before["status"] == "ready"
    assert before["events_received"] == before["events_processed"] == len(initial)
    assert before["calculated_at"]
    assert before["variants"] == [
        {"variant": "A", "exposed": 1, "converted": 0, "conversion_rate": 0},
        {"variant": "B", "exposed": 1, "converted": 0, "conversion_rate": 0},
    ]

    assert client.post(f"{BASE}/events", json=event(first_a)).status_code == 201
    stale = client.get(f"{BASE}/metrics").json()
    assert stale == {**before, "status": "stale", "events_received": len(initial) + 1}
    assert refresh_metrics(database) == 1
    after = client.get(f"{BASE}/metrics").json()
    assert after["status"] == "ready"
    assert after["events_received"] == after["events_processed"] == len(initial) + 1
    assert after["variants"] == [
        {"variant": "A", "exposed": 2, "converted": 1, "conversion_rate": 0.5},
        {"variant": "B", "exposed": 1, "converted": 0, "conversion_rate": 0},
    ]


def test_empty_snapshot(client, database):
    create_experiment(client)
    assert refresh_metrics(database) == 1
    result = client.get(f"{BASE}/metrics").json()
    assert result["status"] == "ready"
    assert result["events_received"] == result["events_processed"] == 0
    assert result["variants"] == [
        {"variant": "A", "exposed": 0, "converted": 0, "conversion_rate": None},
        {"variant": "B", "exposed": 0, "converted": 0, "conversion_rate": None},
    ]


def test_concurrent_ingestion(client, database):
    create_experiment(client)
    repeated = event("repeated")
    payloads = [repeated] * 8 + [event(f"visitor-{index}") for index in range(8)]

    def send(payload):
        return client.post(f"{BASE}/events", json=payload).status_code

    with ThreadPoolExecutor(max_workers=6) as executor:
        statuses = list(executor.map(send, payloads))
    assert statuses.count(201) == 9
    assert statuses.count(200) == 7

    assert refresh_metrics(database) == 1
    result = client.get(f"{BASE}/metrics").json()
    assert result["events_processed"] == 9
    assert sum(group["exposed"] for group in result["variants"]) == 9
