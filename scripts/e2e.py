"""End-to-end check through the real HTTP app: session -> SSE turn -> board -> monitor."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import app  # noqa: E402


def stream_turn(client: TestClient, session_id: str, question: str, spec: dict | None = None) -> dict:
    events: dict[str, list] = {}
    payload = {"session_id": session_id, "question": question}
    if spec:
        payload["spec"] = spec
    with client.stream("POST", "/api/chat/stream", json=payload) as response:
        event_name = None
        for line in response.iter_lines():
            if not line:
                continue
            if line.startswith("event: "):
                event_name = line[7:]
            elif line.startswith("data: ") and event_name:
                events.setdefault(event_name, []).append(json.loads(line[6:]))
    return events


def main() -> int:
    client = TestClient(app)
    health = client.get("/api/health").json()
    print("health:", health["status"], "| llm:", health["llm"]["mode"], "| datasets:", [(d["id"], d["ready"], d["rows"]) for d in health["datasets"]])

    datasets = client.get("/api/datasets").json()["datasets"]
    by_id = {dataset["id"]: dataset for dataset in datasets}

    for dataset_id in ("customer_personality", "online_retail_ii"):
        dataset = by_id[dataset_id]
        print(f"\n### {dataset['name']} rows={dataset['rows']} anchor={dataset['anchor']} questions={len(dataset['questions'])}")
        session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
        sid = session["session_id"]
        first = dataset["questions"][0]
        events = stream_turn(client, sid, first["text"], first["spec"])
        stages = [(e["stage"], e["status"]) for e in events.get("stage", [])]
        print("stages:", stages)
        if "error" in events:
            print("ERROR:", events["error"][0])
            continue
        chart = events["chart"][0]
        insight = events["insight"][0]
        print("sql:", chart["sql"].replace("\n", " ")[:120])
        print("rows:", chart["row_count"], "| chart:", chart["chart"]["type"])
        print("headline:", insight["headline"])
        print("bullets:", [b["text"][:60] for b in insight["bullets"]])
        print("caveats:", insight["caveats"][:2])

        turn_id = events["done"][0]["turn_id"]
        pin = client.post("/api/boards", json={"turn_id": turn_id, "title": first["text"]})
        print("pin:", pin.status_code, pin.json())
        card_id = pin.json()["card_id"]
        refresh = client.post(f"/api/boards/{card_id}/refresh")
        print("refresh:", refresh.status_code, refresh.json().get("row_count"))
        export = client.get(f"/api/boards/{card_id}/export.md")
        print("export:", export.status_code, len(export.text), "chars")

    # multi-turn patch on the retail session
    session = client.post("/api/sessions", json={"dataset_id": "online_retail_ii"}).json()
    sid = session["session_id"]
    base = by_id["online_retail_ii"]["questions"][3]  # repurchase kpi
    stream_turn(client, sid, base["text"], base["spec"])
    events = stream_turn(client, sid, "只看近三个月有复购的用户")
    if "error" in events:
        print("\nmulti-turn ERROR:", events["error"][0])
    else:
        chart = events["chart"][0]
        print("\nmulti-turn sql:", chart["sql"].replace("\n", " ")[:200])
        print("multi-turn rows:", chart["row_count"]) 

    # upload
    csv = ROOT / "data" / "_smoke" / "mini.csv"
    csv.parent.mkdir(parents=True, exist_ok=True)
    csv.write_text(
        "日期,渠道,订单数,销售额\n2026-01-01,抖音,10,1200\n2026-01-02,抖音,12,1500\n"
        "2026-01-01,搜索,8,900\n2026-01-02,搜索,11,1300\n2026-02-01,抖音,15,1800\n2026-02-02,搜索,9,1000\n",
        encoding="utf-8",
    )
    with csv.open("rb") as handle:
        upload = client.post("/api/uploads", files={"file": ("mini.csv", handle, "text/csv")})
    print("\nupload:", upload.status_code)
    if upload.status_code == 200:
        upload_id = upload.json()["upload_id"]
        session = client.post("/api/sessions", json={"dataset_id": upload_id}).json()
        question = session["dataset"]["questions"][0]
        events = stream_turn(client, session["session_id"], question["text"], question["spec"])
        if "error" in events:
            print("upload turn ERROR:", events["error"][0])
        else:
            print("upload chart:", events["chart"][0]["chart"]["type"], "rows:", events["chart"][0]["row_count"])
            print("upload headline:", events["insight"][0]["headline"])

    monitor = client.get("/api/monitor/summary?days=7").json()
    print(
        "\nmonitor:",
        json.dumps(
            {
                "turns": monitor["total_turns"],
                "p50": monitor["latency"]["p50"],
                "first_pass": monitor["first_pass_rate"],
                "self_heal": monitor["self_heal_rate"],
                "stages": list(monitor["stage_latency"]),
                "errors": monitor["errors"],
            },
            ensure_ascii=False,
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
