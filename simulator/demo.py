"""Demo driver: plays the ground station and, on request, a scripted reviewer, against the running app.

  docker compose exec app python -m simulator.demo survey 1    upload survey 1 (with its faults)
  docker compose exec app python -m simulator.demo review 1    apply survey 1's scripted review decisions
  docker compose exec app python -m simulator.demo status      show the review queue and the public listing

You can review in the console (http://localhost:8000/console) instead of `review`.
"""
import os
import sys

import httpx

from simulator import scenario as sc

URL = os.environ.get("DEMO_URL", "http://localhost:8000")
DEVICE_KEY = os.environ.get("DEMO_DEVICE_KEY", "demo-device-key")
SCRIPT_TOKEN = os.environ.get("DEMO_SCRIPT_TOKEN", "demo-script-token")
SCENARIO = os.environ.get("DEMO_SCENARIO", "scenarios/two_surveys.json")


def status(client):
    items = client.get("/review/queue", headers={"X-Role-Token": SCRIPT_TOKEN}).json()["items"]
    print(f"Review queue: {len(items)} open")
    for i in items:
        ai = "(blind)" if i["blind"] else (f"{i['ai_fields']['make']['value']} {i['ai_fields']['model']['value']}"
                                           if i["ai_fields"] and "make" in i["ai_fields"] else "-")
        print(f"  P{i['priority']} {i['stall_id']:5} {i['classification']:9} {ai:28} {' '.join(i['flags'])}")
    results = client.get("/public/vehicles").json()["results"]
    print(f"Public listing: {len(results)} vehicles")
    for r in results:
        print(f"  {r['location']:16} {r['make']} {r['model']} ({r['year']}), {r['color']}, {r['condition']},"
              f" verified {r['last_verified']}")


def main(argv):
    scenario = sc.load(SCENARIO)
    with httpx.Client(base_url=URL, timeout=600) as client:
        if argv[:1] == ["survey"]:
            log = sc.run_survey(client, scenario, int(argv[1]), DEVICE_KEY)
            bad = [(req, code) for req, code in log if code >= 400]
            print(f"Survey {argv[1]} uploaded and committed: {len(log)} requests, faults answered: {bad}")
            status(client)
        elif argv[:1] == ["review"]:
            for stall, action, result in sc.apply_reviews(client, scenario, int(argv[1]), SCRIPT_TOKEN):
                print(f"  {stall:5} {action:16} -> {result}")
            status(client)
        elif argv[:1] == ["status"]:
            status(client)
        else:
            print(__doc__)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
