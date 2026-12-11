"""Two-phase recovery check against a running server.

    python scripts/verify_recovery.py before   # create session + completed turn + a fake 'running' row
    (restart uvicorn)
    python scripts/verify_recovery.py after    # session must still answer; fake running row -> interrupted

Proves the handbook's "important state survives a process restart" requirement.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = "http://127.0.0.1:8000"
STATE_FILE = ROOT / "data" / "_recovery_state.json"


def _client() -> httpx.Client:
    # trust_env=False keeps localhost traffic off any corporate proxy.
    return httpx.Client(timeout=60, trust_env=False)


def stream_events(client: httpx.Client, sid: str, question: str, spec: dict | None) -> list[dict]:
    events: list[dict] = []
    payload: dict = {"session_id": sid, "question": question}
    if spec:
        payload["spec"] = spec
    with client.stream("POST", f"{BASE}/api/chat/stream", json=payload, timeout=120) as response:
        if response.status_code != 200:
            raise SystemExit(f"stream failed: {response.status_code} {response.read()[:200]}")
        name = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: ") and name:
                events.append({"event": name, "data": json.loads(line[6:])})
    return events


def before() -> int:
    from backend.store import STORE

    with _client() as client:
        datasets = client.get(f"{BASE}/api/datasets").json()["datasets"]
        dataset = next(item for item in datasets if item["id"] == "online_retail_ii")
        session = client.post(f"{BASE}/api/sessions", json={"dataset_id": dataset["id"]}).json()
        sid = session["session_id"]
        question = dataset["questions"][0]["text"]
        events = stream_events(client, sid, question, dataset["questions"][0]["spec"])
        assert any(event["event"] == "chart" for event in events), events
        turn_id = next(event["data"]["turn_id"] for event in events if event["event"] == "chart")

        # A turn that never finished, exactly like an interrupted stream.
        STORE.save_turn(
            {
                "turn_id": "recovery-probe",
                "session_id": sid,
                "question": "restart probe",
                "status": "running",
            }
        )

        STATE_FILE.write_text(
            json.dumps({"session_id": sid, "question": question, "turn_id": turn_id}, ensure_ascii=False),
            encoding="utf-8",
        )
        print(json.dumps({"phase": "before", "session_id": sid, "turn_id": turn_id}, ensure_ascii=False))
    return 0


def after() -> int:
    from backend.store import STORE

    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    sid = state["session_id"]
    with _client() as client:
        resumed = client.get(f"{BASE}/api/sessions/{sid}")
        assert resumed.status_code == 200, resumed.text
        events = stream_events(client, sid, state["question"], None)
        assert any(event["event"] in {"chart", "done"} for event in events), events

        probe = STORE.get_turn("recovery-probe")
        assert probe is not None and probe["status"] == "interrupted", probe

        missing = client.get(f"{BASE}/api/turns/does-not-exist")
        envelope = missing.json()
        assert missing.status_code == 404 and envelope["error"]["code"] == "NOT_FOUND", envelope

        print(
            json.dumps(
                {
                    "phase": "after",
                    "session_resumed": True,
                    "followup_events": [event["event"] for event in events][:4],
                    "probe_status": probe["status"],
                    "error_envelope": envelope["error"]["code"],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    phase = sys.argv[1] if len(sys.argv) > 1 else ""
    raise SystemExit(before() if phase == "before" else after() if phase == "after" else 2)
