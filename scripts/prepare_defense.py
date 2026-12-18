"""Create fresh paused runs and assign the two test drivers for the defense."""

from argparse import ArgumentParser
import json
from time import monotonic, sleep
from uuid import uuid4

from scripts.a7_smoke import request


def prepare(base):
    def call(path, body=None, status=200, headers=None, *, method=None):
        return request(base, path, body, status, headers, method=method)[0]

    def start(scenario, overrides=None):
        run = call("/runs", {
            "scenario_id": scenario, "policy": "FIXED", "seed": 42, "overrides": overrides or {},
        }, 201)
        path = f'/runs/{run["id"]}'
        call(path + "/control", {"action": "run"})
        call(path + "/control", {"action": "pause"})
        return path

    def advance(path, seconds):
        return call(path + "/advance", {"simulation_seconds": seconds})

    def open_run(path):
        return f'{base}/?run_id={path.rsplit("/", 1)[1]}'

    normal = start("a7-headway", {"alternating_delay_seconds": 0})
    advance(normal, 720)
    traffic = start("a7-headway")
    advance(traffic, 720)
    headway = start("a7-headway")
    for _ in range(90):
        advance(headway, 60)
        if any(option["kind"] == "HOLD" and option["status"] == "available"
               for option in call(headway + "/recommendations")["items"]):
            break
    else:
        raise RuntimeError("Симуляция не предложила удержание")

    overload = start("a7-overload")
    for _ in range(90):
        snapshot = advance(overload, 60)
        options = call(overload + "/recommendations")["items"]
        if any(option["kind"] == "DISPATCH_RESERVE" and option["status"] == "available"
               and any(set(alert["evidence_ids"]) & set(option["evidence_ids"]) for alert in snapshot["alerts"])
               for option in options):
            break
    else:
        raise RuntimeError("Симуляция не предложила выпуск резерва")

    hold = start("dispatch-transfer")
    snapshot = advance(hold, 240)
    bus = next(item for item in snapshot["vehicles"] if item["vehicle_id"] == "bus-02")
    availability = next(item for item in snapshot["command_availability"] if item["vehicle_id"] == "bus-02")
    call(hold + "/driver-commands", {
        "kind": "HOLD", "vehicle_id": "bus-02", "trip_id": bus["trip_id"],
        "stop_id": availability["hold_stop_id"],
    }, 201)
    for _ in range(60):
        snapshot = advance(hold, 5)
        bus = next(item for item in snapshot["vehicles"] if item["vehicle_id"] == "bus-02")
        if bus["hold_departure_seconds"]:
            break
    else:
        raise RuntimeError("Автобус не прибыл к остановке удержания")
    call("/driver-assignments/bus-02", {"run_id": snapshot["run_id"]}, 204, method="PUT")

    transfer = start("dispatch-transfer")
    snapshot = advance(transfer, 60)
    call("/driver-assignments/bus-01", {"run_id": snapshot["run_id"]}, 204, method="PUT")
    forbidden = start("dispatch-no-transfer-point")
    advance(forbidden, 60)

    group = call("/experiment-groups", {"scenario_id": "a7-overload", "seed": 42}, 202,
                 {"Idempotency-Key": str(uuid4())})
    deadline = monotonic() + 120
    while group["status"] in ("created", "running") and monotonic() < deadline:
        sleep(1)
        group = call("/experiment-groups/" + group["id"])
    if group["status"] != "completed":
        raise RuntimeError(f'Статус сравнения: {group["status"]}')
    return {
        "normal": open_run(normal), "traffic": open_run(traffic), "headway": open_run(headway),
        "overload": open_run(overload),
        "hold": open_run(hold), "driver": base + "/driver", "transfer": open_run(transfer),
        "transfer_forbidden": open_run(forbidden), "comparison": base + "/?group_id=" + group["id"],
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:5173")
    args = parser.parse_args()
    print(json.dumps(prepare(args.base_url.rstrip("/")), ensure_ascii=False, indent=2))
