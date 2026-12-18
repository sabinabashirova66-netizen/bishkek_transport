"""Regenerate or verify the frozen API contract from FastAPI DTOs."""

import argparse
import json
from pathlib import Path

import yaml

from apps.api.main import app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "contracts" / "openapi.yaml"
EXAMPLES = ROOT / "contracts" / "examples"


def render() -> str:
    spec = app.openapi()
    spec["info"]["description"] = (
        "A8. Ручные прогоны, наблюдения, решения и сравнения. "
        "При неполной регистрации без дверных счётчиков lower задаёт нижнюю границу потока. "
        "Время передаётся в UTC, интерфейс показывает Asia/Bishkek. "
        "Скрытая очередь и пассажиры симулятора отсутствуют в оперативных DTO."
    )
    spec["x-contract-rules"] = {
        "sse": "id — монотонный sequence; Last-Event-ID продолжает после него; после разрыва допустим snapshot/polling",
        "idempotency": "POST decisions требует Idempotency-Key; повтор с тем же ключом возвращает прежний результат",
        "comparability": "Сравнение только завершённых прогонов с одинаковыми scenario, seed и manifest_hash",
        "missing-data": "unavailable означает null, никогда не 0; censored означает нижнюю границу посадки",
        "run-states": "created → running ↔ paused → completed; ошибка → failed",
    }
    spec["x-examples"] = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(EXAMPLES.glob("*.json"))
    }
    return yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, width=120)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = render()
    if args.check:
        if not TARGET.exists() or yaml.safe_load(TARGET.read_text(encoding="utf-8")) != yaml.safe_load(output):
            raise SystemExit("contracts/openapi.yaml не совпадает с DTO; обновите: python -m contracts.build_openapi")
        print("OpenAPI contract: OK")
    else:
        TARGET.write_text(output, encoding="utf-8")
        print(f"Wrote {TARGET}")
