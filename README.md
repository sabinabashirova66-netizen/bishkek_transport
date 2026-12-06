# Диспетчерская · Ак-Жар

Прототип по [ТЗ](TZ_AkZhar_TOPIS_Prototype_Codex.md). FastAPI реализует каталог сценариев, симуляцию, решения диспетчера и сравнение прогонов по [OpenAPI](contracts/openapi.yaml). Русский интерфейс React использует локальную векторную карту MapLibre. Связь учебной сети API с коридором OpenStreetMap и сквозная проверка относятся к этапу A7.

## Версии

Python 3.12, Node 20, PostgreSQL 16, Docker Compose v2+. Точные версии Python-зависимостей закреплены в `apps/api/requirements*.txt`, npm — в `apps/web/package-lock.json`.

## Docker

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Открыть http://localhost:5173 и http://localhost:8000/docs. API при старте выполняет Alembic и идемпотентный seed. Проверка: `curl http://localhost:8000/api/v1/health`. Остановка: `docker compose down`. Том БД сохраняется.

## Локально

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r apps/api/requirements-dev.txt
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python -m alembic -c db/alembic.ini upgrade head
.\.venv\Scripts\python -m apps.api.seed
.\.venv\Scripts\python -m uvicorn apps.api.main:app --reload
```

Локально API использует SQLite-файл `akzhar.db`, если `DATABASE_URL` не задан. Во втором терминале:

```powershell
cd apps/web
npm ci
npm run dev
```

В development по умолчанию загружается локальный контрактный fixture вместе с `public/data/map/network.json`. Для проверки реального API задайте `VITE_DATA_SOURCE=api`. Карта не обращается к растровым OSM-тайлам и остаётся видимой без интернета. Происхождение, лицензия и статус остановок описаны в [data/SOURCES.md](data/SOURCES.md).

## Проверки

Из корня репозитория с активным `PYTHONPATH`:

```powershell
.\.venv\Scripts\python -m contracts.build_openapi --check
.\.venv\Scripts\python -m pytest tests/backend
.\.venv\Scripts\python -m ruff check apps/api contracts tests/backend db
.\.venv\Scripts\python -m mypy -p apps.api --ignore-missing-imports
cd apps/web
npm run check
```

Проверка `smoke:map` отдельно валидирует GeoJSON, стабильные ID, порядок остановок, дорожную непрерывность и направление `oneway`.

При согласованном изменении DTO обновить контракт `python -m contracts.build_openapi`, затем проверить diff и согласовать его с Б. Примеры в `contracts/examples/` содержат синтетические значения для проверки формата API.

## Данные учебного сценария

Команда `python -m apps.api.seed` загружает `akzhar-demo` после миграции. На базе S0 она дополняет существующую запись параметрами и внешней ссылкой на маршрут. Повторный запуск сохраняет уже загруженный каталог.

| Величина | Значение | Происхождение |
|---|---:|---|
| Вместимость автобуса | 70 чел. | Учебный пример ТЗ, §4.5 |
| Сценарный спрос | 400 чел./ч | Учебный пример ТЗ, §4.5 |
| Время оборота | 84 мин | Учебный пример ТЗ, §4.5 |
| Автобусы на линии | 7 | Учебный пример ТЗ, §4.5 |
| Плановая доля заполнения | 0,85 | Учебный пример ТЗ, §4.5 |
| Резерв | 1 автобус | Допущение A1 для первого сценария |
| Остановки и порядок | 3 точки, позиции 0–2 | Условные координаты и порядок заданы вручную в seed |

Числа — параметры модели. Они хранятся в [конфиге сценария](apps/api/scenario.json). `GET /api/v1/scenarios` отдаёт признак `illustrative`, версию конфига и подписи параметров по контракту. `GET /api/v1/network` отдаёт временные ID с суффиксом `-provisional` и статус `scenario`. Геометрия учебного коридора Б хранится в [data/map](data/map/SCHEMA.md). Seed API пока загружает отдельную трёхостановочную сеть. Импорт коридора Б и согласование допустимых действий запланированы на A7.

## Совместная работа

См. [порядок работы](docs/WORKFLOW.md) и [отчёт S0](docs/S0_REPORT.md). Разработчик Б получает доступ к общему репозиторию, клонирует ветку `main` и начинает B1 в отдельной ветке.

```powershell
git clone --branch main https://github.com/sabinabashirova66-netizen/bishkek_transport.git
cd bishkek_transport
git switch -c b/b1
```
