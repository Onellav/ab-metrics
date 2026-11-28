import argparse
import json
from datetime import UTC, datetime
from itertools import count
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4


def call_api(base_url: str, path: str, payload: dict | None = None):
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(base_url + path, data=body, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=5) as response:
        return response.status, json.load(response)


def run_demo(base_url: str) -> None:
    slug = f"checkout-{uuid4().hex[:12]}"
    call_api(base_url, "/experiments", {"slug": slug, "name": "Checkout button"})
    experiment = f"/experiments/{slug}"
    event_path = f"{experiment}/events"

    participants = {"A": [], "B": []}
    for index in count(1):
        participant = f"visitor-{index}"
        _, assignment = call_api(base_url, f"{experiment}/assignment?participant_id={participant}")
        group = participants[assignment["variant"]]
        if len(group) < 2:
            group.append(participant)
        if all(len(group) == 2 for group in participants.values()):
            break

    exposed_at = datetime.now(UTC).isoformat()
    for participant in participants["A"] + participants["B"]:
        exposure = {
            "event_id": str(uuid4()),
            "participant_id": participant,
            "kind": "exposure",
            "occurred_at": exposed_at,
        }
        call_api(base_url, event_path, exposure)

    conversion = {
        "event_id": str(uuid4()),
        "participant_id": participants["B"][0],
        "kind": "conversion",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    call_api(base_url, event_path, conversion)
    status, _ = call_api(base_url, event_path, conversion)
    print(f"Repeated event HTTP status: {status}")

    deadline = monotonic() + 20
    while monotonic() < deadline:
        _, metrics = call_api(base_url, f"{experiment}/metrics")
        if metrics["status"] == "ready":
            print(f"GET {experiment}/metrics")
            print(json.dumps(metrics, indent=2))
            return
        sleep(0.3)
    raise SystemExit("Metrics did not refresh. Check that the worker is running.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Send a sample experiment to a running A/B Metrics API")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    run_demo(parser.parse_args().url.rstrip("/"))
