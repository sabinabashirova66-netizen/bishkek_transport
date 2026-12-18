"""Capture comparable seed-42 behavior against either API implementation."""
from argparse import ArgumentParser
import json
from os import getenv
from pathlib import Path


def capture(call):
    dispatcher = call("POST", "/session", {
        "username": "dispatcher", "password": getenv("AKZHAR_DISPATCHER_PASSWORD", "Akzhar-dispatch-demo"),
    })[1]
    headers = {"Cookie": dispatcher.split(";", 1)[0]}

    def api(method, path, body=None, status=200, extra=None):
        return call(method, path, body, status, headers | (extra or {}))[0]

    def start(scenario, **overrides):
        run = api("POST", "/runs", dict(scenario_id=scenario, policy="FIXED", seed=42, overrides=overrides), 201)
        path = "/runs/" + run["id"]
        api("POST", path + "/control", {"action": "run"})
        api("POST", path + "/control", {"action": "pause"})
        return path

    def step(path, seconds):
        return api("POST", path + "/advance", {"simulation_seconds": seconds})

    def events(path):
        cursor = 0
        while True:
            page = api("GET", f"{path}/events?after={cursor}&limit=500")
            yield from page["items"]
            cursor = page["next_after"]
            if cursor is None:
                return

    def stable_event(event):
        payload = event["payload"]
        return [event["sequence"], event["occurred_at"], event["kind"],
                {key: payload[key] for key in ("vehicle_id", "stop_id", "trip_id", "count", "route_id",
                  "execution_status", "source_route_id", "destination_route_id") if key in payload}]

    def fleets(snapshot):
        return [[line["route_id"], line["active_vehicle_count"], line["target_headway_seconds"]]
                for line in snapshot["lines"]]

    def roster(snapshot):
        return {line["route_id"]: sorted(v["vehicle_id"] for v in snapshot["vehicles"]
                                         if v["route_id"] == line["route_id"])
                for line in snapshot["lines"]}

    result = {}
    for name, overrides in (("normal", {"alternating_delay_seconds": 0}), ("traffic", {})):
        path = start("a7-headway", **overrides)
        snapshot = step(path, 720)
        result[name] = {
            "time": snapshot["simulation_time"], "delays": snapshot["road_delays"],
            "arrivals": [[m["trip_id"], m["arrival_at"], m["headway_minutes"]["value"]]
                         for m in snapshot["measurements"] if m["stop_id"] == "stop-akzhar-3rd-street"],
            "journal": [stable_event(e) for e in events(path)],
        }

    for scenario, action in (("a7-headway", "HOLD"), ("a7-overload", "DISPATCH_RESERVE")):
        path = start(scenario)
        for _ in range(90):
            snapshot = step(path, 60)
            options = api("GET", path + "/recommendations")["items"]
            option = next((o for o in options if o["kind"] == action and o["status"] == "available"
                           and (action == "HOLD" or any(set(a["evidence_ids"]) & set(o["evidence_ids"])
                                                        for a in snapshot["alerts"]))), None)
            if option:
                break
        assert option, action
        decision = api("POST", path + "/decisions", dict(recommendation_id=option["id"], choice="accept",
                       actor="dispatcher"), 201, {"Idempotency-Key": "seed42-reference"})
        after = step(path, 360)
        result[action] = dict(time=snapshot["simulation_time"], initial=decision["execution_status"],
                              fleet=[snapshot["active_vehicle_count"], after["active_vehicle_count"]],
                              reserves=[snapshot["available_reserve_count"], after["available_reserve_count"]],
                              alerts=[[a["kind"], a["stop_id"], a["evidence_ids"]] for a in snapshot["alerts"]],
                              limited_boardings=sum(m["boardings"]["censored"] for m in snapshot["measurements"]),
                              execution=[stable_event(e) for e in events(path) if e["kind"] == "DECISION_EXECUTION"])

    for mode, scenario, bus, seconds in (("manual_hold", "dispatch-transfer", "bus-02", 240),
                                         ("transfer", "dispatch-transfer", "bus-01", 60),
                                         ("forbidden", "dispatch-no-transfer-point", "bus-01", 60)):
        holding = mode == "manual_hold"
        path = start(scenario)
        snapshot = step(path, seconds)
        vehicle = next(v for v in snapshot["vehicles"] if v["vehicle_id"] == bus)
        availability = next(v for v in snapshot["command_availability"] if v["vehicle_id"] == bus)
        stop = availability["hold_stop_id"] if holding else "stop-vitebskaya"
        payload = dict(kind="HOLD" if holding else "TRANSFER", vehicle_id=bus, trip_id=vehicle["trip_id"],
                       stop_id=stop)
        initial_fleets = fleets(snapshot)
        initial_roster = roster(snapshot)
        if mode == "forbidden":
            error = api("POST", path + "/driver-commands", payload, 409)
            unchanged = api("GET", path + "/snapshot")
            result[mode] = dict(error=error, fleets=fleets(unchanged), roster=roster(unchanged),
                                decision_events=[stable_event(e) for e in events(path) if "DECISION" in e["kind"]])
            continue

        decision = api("POST", path + "/driver-commands", payload, 201)
        api("PUT", "/driver-assignments/" + bus, {"run_id": snapshot["run_id"]}, 204)
        number = bus[-2:]
        cookie = call("POST", "/session", {
            "username": "driver-" + number,
            "password": getenv(f"AKZHAR_DRIVER_{number}_PASSWORD", f"Akzhar-driver{number}-demo"),
        })[1].split(";", 1)[0]
        if holding:
            for _ in range(60):
                snapshot = step(path, 5)
                if any(v["hold_departure_seconds"] for v in snapshot["vehicles"] if v["vehicle_id"] == bus):
                    break
            else:
                raise AssertionError("HOLD did not reach its stop")
        receipt = api("PUT", f'{path}/driver-commands/{decision["id"]}/receipt/{bus}',
                      extra={"Cookie": cookie})
        after = step(path, 360)
        view = api("GET", "/driver/snapshot", extra={"Cookie": cookie})
        journal = list(events(path))
        detail = dict(initial=decision["execution_status"], receipt=receipt["execution_status"],
                      acknowledged_at=receipt["acknowledged_at"], fleets=[initial_fleets, fleets(snapshot), fleets(after)],
                      roster=[initial_roster, roster(snapshot), roster(after)],
                      route_after=view["route_id"], trip_after=view["vehicle"]["trip_id"],
                      journal=[stable_event(e) for e in journal if e["kind"].startswith(("DRIVER_COMMAND", "DECISION"))])
        if holding:
            held = next(v for v in snapshot["vehicles"] if v["vehicle_id"] == bus)
            detail["seconds_until_departure"] = held["hold_departure_seconds"]
        else:
            applied = next(i for i, e in enumerate(journal) if e["kind"] == "DECISION_EXECUTION")
            detail["activation_events"] = [stable_event(e) for e in journal[applied:applied + 4]]
        result[mode] = detail
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-in-process", action="store_true")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.legacy_in_process:
        from fastapi.testclient import TestClient
        from apps.api.main import app

        def call(method, path, body, status=200, headers=None):
            with TestClient(app) as client:
                response = client.request(method, "/api/v1" + path, json=body, headers=headers)
                assert response.status_code == status, (path, response.status_code, response.text)
                return response.json() if response.content else None, response.headers.get("set-cookie")
    else:
        from scripts.a7_smoke import request

        def call(method, path, body, status=200, headers=None):
            data, response_headers = request(args.base_url, path, body, status, headers, method=method)
            return data, next((value for name, value in response_headers.items() if name.lower() == "set-cookie"), None)

    report = json.dumps(capture(call), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
