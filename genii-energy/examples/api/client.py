"""Use a running GENII Energy server from a script: build a network, change it, study it, and read the result.

    GENII_EMAIL=you@example.org GENII_PASSWORD=... python examples/api/client.py [http://127.0.0.1:8440]

Needs only httpx, which comes with GENII Energy.
"""

import os
import sys
import time

import httpx


def main(server: str = "http://127.0.0.1:8440") -> None:
    with httpx.Client(base_url=f"{server}/api", timeout=60) as api:
        # Sign in. "token" asks for a bearer token instead of a cookie.
        got = done(api.post("/auth/login", json={"email": os.environ["GENII_EMAIL"], "password": os.environ["GENII_PASSWORD"], "token": True}))
        if got["next"]:
            sys.exit(f"The account needs another step first: {got['next']}. Do it in the browser.")
        api.headers["Authorization"] = f"Bearer {got['token']}"

        # A model from the synthetic reference region.
        opened = done(api.post("/models", json={"name": "Region, from a script", "template": "british_region"}))
        model = f"/models/{opened['model']['id']}"

        # Change it. All operations are made or none, and only on the version they were written for.
        change = {"base_version": opened["version"]["number"], "summary": "Second battery at Midvale", "operations": [
            {"op": "add", "kind": "storage", "id": "battery-2", "values": {"name": "Midvale battery 2", "bus": "midvale-132", "p_discharge_mw": 40, "p_charge_mw": 40, "e_mwh": 160}},
        ]}  # fmt: skip
        opened = done(api.post(f"{model}/operations", json=change))
        print(f"{opened['model']['name']}, version {opened['version']['number']}")

        # Study it. The work happens in the background.
        run = done(api.post("/runs", json={"study": "grid.contingency", "model_id": opened["model"]["id"], "inputs": {"load_percent": 100}}))
        while run["state"] in ("queued", "running"):
            time.sleep(1)
            run = done(api.get(f"/runs/{run['id']}"))
        if run["state"] != "done":
            sys.exit(f"{run['state']}: {run['error']}")
        result = run["result"]
        print(result["summary"])
        for kpi in result["kpis"]:
            print(f"  {kpi['label']}: {kpi['value']} {kpi['unit']}")
        for check in result["checks"]:
            print(f"  [{check['status']}] {check['label']}: {check['detail']}")

        # The same in words. The answer arrives under the identifier of the instruction.
        talk = f"/conversations/{done(api.post('/conversations', json={'model_id': opened['model']['id']}))['id']}/messages"
        said = done(api.post(talk, json={"text": "What happens if we lose the Northmoor to Midvale line?"}))
        while said["state"] in ("queued", "running"):
            time.sleep(1)
            said = next(m for m in done(api.get(talk)) if m["id"] == said["id"])
        print(f"> {said['text']}\n{said['reply']}")


def done(answer: httpx.Response) -> dict:
    """The answer, or the reason why there is none."""
    if answer.is_error:
        sys.exit(f"{answer.status_code}: {answer.json()['detail']['message']}")
    return answer.json()


if __name__ == "__main__":
    main(*sys.argv[1:2])
