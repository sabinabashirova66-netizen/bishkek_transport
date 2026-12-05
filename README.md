# Диспетчерская · Ак-Жар

Прототип по [ТЗ](TZ_AkZhar_TOPIS_Prototype_Codex.md). Сейчас запускаются PostgreSQL, FastAPI и русский интерфейс React с живой MapLibre-картой. Работает `/api/v1/health`; остальные backend-маршруты уже описаны в [OpenAPI](contracts/openapi.yaml), но честно возвращают 501 до A1–A5. Карта использует локальный OSM-вектор и честно помеченный учебный коридор; демонстрационная загрузка не является статистикой Бишкека.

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
.\.venv\Scripts\python -m mypy apps/api --ignore-missing-imports
cd apps/web
npm run check
```

Проверка `smoke:map` отдельно валидирует GeoJSON, стабильные ID, порядок остановок, дорожную непрерывность и направление `oneway`.

При согласованном изменении DTO обновить контракт `python -m contracts.build_openapi`, затем проверить diff и согласовать его с Б. Примеры в `contracts/examples/` иллюстрируют форму, **не измерения Бишкека**. Единственный seed содержит название учебного сценария и маркер `illustrative`; численные параметры маршрута не заполнены. Допущения будущего сценария описаны в ТЗ, раздел 4.5.

## Совместная работа

См. [порядок работы](docs/WORKFLOW.md) и [отчёт S0](docs/S0_REPORT.md). Для передачи другому разработчику нужен общий Git remote. После его создания владелец проекта выполняет `git remote add origin <URL>` и `git push -u origin main`; Б выполняет `git clone <URL>` и начинает B1 в своей ветке.
